#!/usr/bin/env python3
"""Import Obsidian task notes (one note per task, YAML frontmatter) into todo.

  TODO_URL=https://todo.example.com TODO_TOKEN=<owner token> python3 tools/import_obsidian.py ~/path/to/Tasks

Frontmatter keys used: status (Inbox / This week / Today / Waiting / Done), project, due, effort (minutes).
The note's file name becomes the title, its body the note; `- [ ]` lines become a checklist.
"""
import json, os, re, sys, urllib.request
from pathlib import Path

COLS = {"inbox": "inbox", "this week": "week", "week": "week", "today": "today", "waiting": "waiting", "done": "done"}


def parse(p):
    text = p.read_text(encoding="utf-8")
    meta, body = {}, text
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if m:
        body = m.group(2)
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip().strip('"\'')
    checklist = [{"text": t, "done": x.lower() == "x"} for x, t in re.findall(r"^\s*- \[( |x|X)\] (.+)$", body, re.M)]
    note = "\n".join(l for l in body.splitlines() if not re.match(r"^\s*- \[[ xX]\]", l) and not l.startswith("From [[")).strip()
    card = {"title": p.stem, "column": COLS.get(meta.get("status", "inbox").lower(), "inbox"),
            "project": meta.get("project") or None, "due": meta.get("due") or None, "note": note or None}
    if (meta.get("effort") or "").isdigit():
        card["effort"] = int(meta["effort"])
    return card, checklist


def call(method, path, body):
    req = urllib.request.Request(os.environ["TODO_URL"].rstrip("/") + path, method=method, data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + os.environ["TODO_TOKEN"], "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req).read())


def main(folder):
    for p in sorted(Path(folder).expanduser().glob("*.md")):
        card, checklist = parse(p)
        try:
            c = call("POST", "/api/cards", card)
        except urllib.error.HTTPError as e:  # e.g. Today full: put it in This week instead
            if e.code != 409:
                raise
            card["column"] = "week"
            c = call("POST", "/api/cards", card)
        if checklist:
            call("PATCH", f"/api/cards/{c['id']}", {"checklist": checklist})
        print(f"{c['column']:8} {c['title']}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
