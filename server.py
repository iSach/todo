#!/usr/bin/env python3
"""todo — a tiny personal kanban server. Standard library only.

Serves public/ and a JSON API backed by one file.
  You sign in with a passkey. The first passkey is registered with TODO_OWNER_TOKEN as a one-time
  setup code; after that, new passkeys can only be added while signed in.
  TODO_OWNER_TOKEN  also works as a Bearer token for scripts (full access)
  TODO_AGENT_TOKEN  Bearer token that may only add cards to Inbox and mark cards Done

Env: TODO_DATA (default ./data/board.json), TODO_HOST (127.0.0.1), TODO_PORT (8787),
     TODO_ORIGIN (e.g. https://todo.example.com; default: taken from the request)
"""
import datetime as dt
import hashlib
import time
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import webauthn as wa

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
DATA = Path(os.environ.get("TODO_DATA", ROOT / "data" / "board.json"))
OWNER = os.environ.get("TODO_OWNER_TOKEN", "")
AGENT = os.environ.get("TODO_AGENT_TOKEN", "")
ORIGIN = os.environ.get("TODO_ORIGIN", "").rstrip("/")
AUTH = DATA.with_name("auth.json")
SESSION_DAYS = 180
CHALLENGES = {}  # challenge -> (kind, expires)

DEFAULT_COLUMNS = [
    {"id": "inbox", "name": "Inbox", "limit": None},
    {"id": "week", "name": "This week", "limit": None},
    {"id": "today", "name": "Today", "limit": 3},
    {"id": "waiting", "name": "Waiting", "limit": None},
    {"id": "done", "name": "Done", "limit": None},
]
HIDDEN = {"dropped"}
PALETTE = ["#7FB2FF", "#5FD4C4", "#FFC56B", "#FF8FB1", "#B9A6FF", "#9BE07A", "#FF9E6B", "#6BD0FF"]
FIELDS = {"title": str, "column": str, "project": str, "due": str, "effort": int, "note": str,
          "waiting_on": str, "checklist": list, "order": float, "energy": str}
LIMITS = {"title": 200, "project": 40, "note": 4000, "waiting_on": 80, "due": 10, "energy": 8}
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LOCK = threading.Lock()
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("font/woff2", ".woff2")


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def load():
    if DATA.exists():
        return json.loads(DATA.read_text(encoding="utf-8"))
    return {"rev": 0, "columns": DEFAULT_COLUMNS, "projects": {}, "cards": []}


def load_auth():
    if AUTH.exists():
        return json.loads(AUTH.read_text(encoding="utf-8"))
    return {"credentials": [], "sessions": {}}


def save_auth(a):
    t = time.time()
    a["sessions"] = {k: v for k, v in a["sessions"].items() if v > t}
    AUTH.parent.mkdir(parents=True, exist_ok=True)
    tmp = AUTH.with_suffix(".tmp")
    tmp.write_text(json.dumps(a, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, AUTH)


def new_challenge(kind):
    t = time.time()
    for k in [k for k, (_, exp) in CHALLENGES.items() if exp < t]:
        del CHALLENGES[k]
    c = wa.b64e(secrets.token_bytes(32))
    CHALLENGES[c] = (kind, t + 300)
    return c


def take_challenge(kind, client_data_b64):
    try:
        c = json.loads(wa.b64d(client_data_b64)).get("challenge", "")
    except (ValueError, TypeError):
        raise wa.AuthError("bad request")
    k, exp = CHALLENGES.pop(c, (None, 0))
    if k != kind or exp < time.time():
        raise wa.AuthError("challenge expired, try again")
    return c


def save(board):
    board["rev"] += 1
    DATA.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA.with_suffix(".tmp")
    tmp.write_text(json.dumps(board, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, DATA)
    snap = DATA.with_name(f"{DATA.stem}.{dt.date.today().isoformat()}.json")
    if not snap.exists():  # one snapshot per day, keep 30
        shutil.copyfile(DATA, snap)
        for old in sorted(DATA.parent.glob(f"{DATA.stem}.????-??-??.json"))[:-30]:
            old.unlink()


def clean(patch, board):
    out = {}
    cols = {c["id"] for c in board["columns"]} | HIDDEN
    for k, v in patch.items():
        if k not in FIELDS:
            continue
        if v is None or v == "":
            out[k] = None
            continue
        t = FIELDS[k]
        if t is float and isinstance(v, (int, float)):
            v = float(v)
        if not isinstance(v, t) or isinstance(v, bool):
            raise ValueError(f"bad type for {k}")
        if isinstance(v, str):
            v = v.strip()[: LIMITS.get(k, 200)]
        if k == "column" and v not in cols:
            raise ValueError("unknown column")
        if k == "due" and not DATE.match(v):
            raise ValueError("due must be YYYY-MM-DD")
        if k == "effort" and not 0 < v <= 24 * 60:
            raise ValueError("effort in minutes")
        if k == "checklist":
            v = [{"text": str(i.get("text", ""))[:200], "done": bool(i.get("done"))}
                 for i in v[:50] if isinstance(i, dict)]
        out[k] = v
    if "title" in out and not out["title"]:
        raise ValueError("title required")
    return out


def color_for(board, project):
    if project and project not in board["projects"]:
        board["projects"][project] = PALETTE[len(board["projects"]) % len(PALETTE)]


def column_count(board, col, skip=None):
    return sum(1 for c in board["cards"] if c["column"] == col and c["id"] != skip)


def check_limit(board, col, skip=None):
    lim = next((c.get("limit") for c in board["columns"] if c["id"] == col), None)
    if lim and column_count(board, col, skip) >= lim:
        raise PermissionError(f"{col} is full ({lim})")


def set_column(card, col):
    if card.get("column") != col:
        card["column"] = col
        card["moved"] = now()
        card["done_at"] = now() if col == "done" else None


class Handler(BaseHTTPRequestHandler):
    server_version = "todo/1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.command, self.path))

    # --- helpers
    def role(self):
        h = self.headers.get("Authorization", "")
        tok = h[7:] if h.startswith("Bearer ") else ""
        if OWNER and tok and hmac.compare_digest(tok, OWNER):
            return "owner"
        if AGENT and tok and hmac.compare_digest(tok, AGENT):
            return "agent"
        sid = self.cookie("todo_s")
        if sid and load_auth()["sessions"].get(hashlib.sha256(sid.encode()).hexdigest(), 0) > time.time():
            # cookie auth: writes need a custom header, which other sites cannot send (CSRF)
            if self.command != "GET" and self.headers.get("X-Todo") != "1":
                return None
            return "owner"
        return None

    def cookie(self, name):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return None

    def origin(self):
        if ORIGIN:
            return ORIGIN
        proto = self.headers.get("X-Forwarded-Proto", "http")
        return f"{proto}://{self.headers.get('Host', 'localhost')}"

    def rp_id(self):
        return urlparse(self.origin()).hostname

    def start_session(self, a):
        sid = secrets.token_urlsafe(32)
        a["sessions"][hashlib.sha256(sid.encode()).hexdigest()] = time.time() + SESSION_DAYS * 86400
        save_auth(a)
        return f"todo_s={sid}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age={SESSION_DAYS * 86400}"

    def auth_api(self, method, path):
        a = load_auth()
        signed_in = self.role() == "owner"
        if method == "GET" and path == "/api/auth":
            return self.send_json({"registered": bool(a["credentials"]), "signed_in": signed_in})
        if method != "POST":
            return self.err(404, "not found")
        data = self.body()
        rp = {"id": self.rp_id(), "name": "todo"}
        if path == "/api/auth/register/begin":
            if a["credentials"] and not signed_in:
                return self.err(403, "sign in first")
            if not a["credentials"] and not (OWNER and hmac.compare_digest(str(data.get("setup", "")), OWNER)):
                time.sleep(1)
                return self.err(403, "wrong setup code")
            return self.send_json({
                "challenge": new_challenge("create"), "rp": rp,
                "user": {"id": wa.b64e(b"todo-owner"), "name": "todo", "displayName": "todo"},
                "pubKeyCredParams": [{"type": "public-key", "alg": -7}],
                "authenticatorSelection": {"residentKey": "required", "userVerification": "preferred"},
                "excludeCredentials": [{"type": "public-key", "id": c["id"]} for c in a["credentials"]],
                "attestation": "none", "timeout": 120000})
        if path == "/api/auth/register/finish":
            cred = data.get("credential") or {}
            ch = take_challenge("create", cred.get("clientDataJSON", ""))
            c = wa.verify_registration(cred, ch, self.origin(), self.rp_id())
            c["created"] = now()
            a["credentials"].append(c)
            return self.send_json({"ok": True}, extra={"Set-Cookie": self.start_session(a)})
        if path == "/api/auth/login/begin":
            return self.send_json({"challenge": new_challenge("get"), "rpId": self.rp_id(),
                                   "allowCredentials": [], "userVerification": "preferred", "timeout": 120000})
        if path == "/api/auth/login/finish":
            cred = data.get("credential") or {}
            ch = take_challenge("get", cred.get("clientDataJSON", ""))
            stored = next((c for c in a["credentials"] if c["id"] == cred.get("id")), None)
            if not stored:
                raise wa.AuthError("unknown passkey")
            stored["count"] = wa.verify_login(cred, stored, ch, self.origin(), self.rp_id())
            return self.send_json({"ok": True}, extra={"Set-Cookie": self.start_session(a)})
        if path == "/api/auth/logout":
            sid = self.cookie("todo_s")
            if sid:
                a["sessions"].pop(hashlib.sha256(sid.encode()).hexdigest(), None)
                save_auth(a)
            return self.send_json({"ok": True}, extra={"Set-Cookie": "todo_s=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0"})
        return self.err(404, "not found")

    def send_json(self, obj, code=200, extra=None):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def err(self, code, msg):
        self.send_json({"error": msg}, code)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 64_000:
            raise ValueError("too large")
        data = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("expected an object")
        return data

    # --- static
    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/api/"):
            return self.api("GET", path)
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        f = (PUBLIC / rel).resolve()
        if PUBLIC not in f.parents or not f.is_file():
            f = PUBLIC / "index.html"
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", (mimetypes.guess_type(f.name)[0] or "application/octet-stream")
                         + ("; charset=utf-8" if f.suffix in (".html", ".js", ".css", ".svg") else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self.api("POST", urlparse(self.path).path)

    def do_PATCH(self):
        self.api("PATCH", urlparse(self.path).path)

    def do_DELETE(self):
        self.api("DELETE", urlparse(self.path).path)

    # --- api
    def api(self, method, path):
        if path == "/api/health":
            return self.send_json({"ok": True})
        if path == "/api/auth" or path.startswith("/api/auth/"):
            try:
                with LOCK:
                    return self.auth_api(method, path)
            except wa.AuthError as e:
                return self.err(403, str(e))
            except (ValueError, KeyError, TypeError, IndexError, json.JSONDecodeError):
                return self.err(400, "bad request")
        role = self.role()
        if not role:
            return self.err(401, "sign in required")
        try:
            with LOCK:
                board = load()
                if method == "GET" and path == "/api/board":
                    since = self.headers.get("If-None-Match", "").strip('"')
                    if since == str(board["rev"]):
                        self.send_response(304)
                        self.end_headers()
                        return
                    return self.send_json(board, extra={"ETag": f'"{board["rev"]}"'})
                if method == "POST" and path == "/api/cards":
                    return self.create(board, role, self.body())
                m = re.fullmatch(r"/api/cards/([A-Za-z0-9_-]{4,32})", path)
                if m:
                    card = next((c for c in board["cards"] if c["id"] == m.group(1)), None)
                    if not card:
                        return self.err(404, "no such card")
                    if method == "PATCH":
                        return self.update(board, role, card, self.body())
                    if method == "DELETE" and role == "owner":
                        board["cards"].remove(card)
                        save(board)
                        return self.send_json({"ok": True, "rev": board["rev"]})
                if method == "PATCH" and path == "/api/columns" and role == "owner":
                    cols = self.body().get("columns")
                    if not isinstance(cols, list) or not all(isinstance(c, dict) and re.fullmatch(r"[a-z0-9_-]{1,24}", str(c.get("id", ""))) for c in cols):
                        raise ValueError("columns: list of {id,name,limit}")
                    board["columns"] = [{"id": c["id"], "name": str(c.get("name") or c["id"])[:30],
                                         "limit": c.get("limit") if isinstance(c.get("limit"), int) else None} for c in cols]
                    save(board)
                    return self.send_json(board)
                return self.err(404 if role == "owner" else 403, "not allowed")
        except PermissionError as e:
            return self.err(409, str(e))
        except (ValueError, json.JSONDecodeError) as e:
            return self.err(400, str(e))

    def create(self, board, role, data):
        fields = clean(data, board)
        if not fields.get("title"):
            raise ValueError("title required")
        if role == "agent":
            fields["column"] = "inbox"
            fields.pop("order", None)
        col = fields.get("column") or "inbox"
        check_limit(board, col)
        card = {"id": secrets.token_urlsafe(6), "title": fields["title"], "column": col,
                "project": None, "due": None, "effort": None, "note": None, "waiting_on": None,
                "checklist": [], "energy": None, "source": "agent" if role == "agent" else "me",
                "created": now(), "updated": now(), "moved": now(), "done_at": None,
                "order": max([c.get("order", 0) for c in board["cards"]] + [0]) + 1}
        card.update({k: v for k, v in fields.items() if k != "column"})
        if col == "done":
            card["done_at"] = now()
        color_for(board, card["project"])
        board["cards"].append(card)
        save(board)
        return self.send_json(card, 201)

    def update(self, board, role, card, data):
        fields = clean(data, board)
        if role == "agent":
            if set(fields) - {"column"} or fields.get("column") != "done":
                raise PermissionError("agents may only set column to done")
        col = fields.pop("column", None)
        if col and col != card["column"]:
            check_limit(board, col, skip=card["id"])
            set_column(card, col)
        card.update(fields)
        card["updated"] = now()
        color_for(board, card.get("project"))
        save(board)
        return self.send_json(card)


def main():
    if not OWNER:
        sys.exit("Set TODO_OWNER_TOKEN (setup code for the first passkey; also a script token).")
    host = os.environ.get("TODO_HOST", "127.0.0.1")
    port = int(os.environ.get("TODO_PORT", "8787"))
    print(f"todo on http://{host}:{port}  data={DATA}", flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
