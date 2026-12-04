#!/usr/bin/env python3
"""todo — a tiny personal kanban server. Standard library only.

Serves public/ and a JSON API backed by one file. Two tokens:
  TODO_OWNER_TOKEN  full access (the web app)
  TODO_AGENT_TOKEN  may only add cards to Inbox and mark cards Done

Env: TODO_DATA (default ./data/board.json), TODO_HOST (127.0.0.1), TODO_PORT (8787)
"""
import datetime as dt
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

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
DATA = Path(os.environ.get("TODO_DATA", ROOT / "data" / "board.json"))
OWNER = os.environ.get("TODO_OWNER_TOKEN", "")
AGENT = os.environ.get("TODO_AGENT_TOKEN", "")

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
        return None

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
        role = self.role()
        if not role:
            return self.err(401, "token required")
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
        sys.exit("Set TODO_OWNER_TOKEN (and optionally TODO_AGENT_TOKEN).")
    host = os.environ.get("TODO_HOST", "127.0.0.1")
    port = int(os.environ.get("TODO_PORT", "8787"))
    print(f"todo on http://{host}:{port}  data={DATA}", flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
