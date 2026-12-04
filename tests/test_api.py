"""Run: python3 -m unittest discover tests"""
import json, os, tempfile, threading, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer

TMP = tempfile.mkdtemp()
os.environ.update(TODO_OWNER_TOKEN="own", TODO_AGENT_TOKEN="agt", TODO_DATA=os.path.join(TMP, "board.json"))
import sys; sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import server  # noqa: E402

srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


def call(method, path, body=None, tok="own"):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"} if tok else {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class Api(unittest.TestCase):
    def test_flow(self):
        self.assertEqual(call("GET", "/api/board", tok=None)[0], 401)
        self.assertEqual(call("GET", "/api/board", tok="nope")[0], 401)
        s, c = call("POST", "/api/cards", {"title": "Write letter", "column": "today", "project": "admin", "effort": 15, "due": "2026-12-07"})
        self.assertEqual(s, 201); self.assertEqual(c["column"], "today"); self.assertEqual(c["source"], "me")
        b = call("GET", "/api/board")[1]
        self.assertIn("admin", b["projects"])
        # today limit 3
        for i in range(2):
            self.assertEqual(call("POST", "/api/cards", {"title": f"t{i}", "column": "today"})[0], 201)
        self.assertEqual(call("POST", "/api/cards", {"title": "4th", "column": "today"})[0], 409)
        # agents: inbox only, done only
        s, a = call("POST", "/api/cards", {"title": "Agent card", "column": "today", "project": "lpm"}, tok="agt")
        self.assertEqual((s, a["column"], a["source"]), (201, "inbox", "agent"))
        self.assertEqual(call("PATCH", f"/api/cards/{a['id']}", {"column": "week"}, tok="agt")[0], 409)
        self.assertEqual(call("PATCH", f"/api/cards/{a['id']}", {"title": "x"}, tok="agt")[0], 409)
        s, d = call("PATCH", f"/api/cards/{a['id']}", {"column": "done"}, tok="agt")
        self.assertEqual((s, d["column"]), (200, "done")); self.assertTrue(d["done_at"])
        self.assertEqual(call("DELETE", f"/api/cards/{a['id']}", tok="agt")[0], 403)
        # validation
        self.assertEqual(call("POST", "/api/cards", {"title": ""})[0], 400)
        self.assertEqual(call("PATCH", f"/api/cards/{c['id']}", {"due": "monday"})[0], 400)
        self.assertEqual(call("PATCH", f"/api/cards/{c['id']}", {"column": "nope"})[0], 400)
        # owner moves, drop, delete
        s, m = call("PATCH", f"/api/cards/{c['id']}", {"column": "done"})
        self.assertEqual(m["column"], "done")
        self.assertEqual(call("PATCH", f"/api/cards/{c['id']}", {"column": "dropped"})[1]["column"], "dropped")
        self.assertEqual(call("DELETE", f"/api/cards/{c['id']}")[0], 200)
        self.assertEqual(call("GET", "/api/health", tok=None)[0], 200)

    def test_static(self):
        with urllib.request.urlopen(BASE + "/") as r:
            self.assertIn(b"todo", r.read())
        with urllib.request.urlopen(BASE + "/../server.py") as r:
            self.assertNotIn(b"OWNER", r.read())


if __name__ == "__main__":
    unittest.main()
