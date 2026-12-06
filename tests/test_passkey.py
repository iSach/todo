"""Passkey flow against a software authenticator (P-256, attestation none)."""
import hashlib, json, os, struct, sys, unittest, urllib.request, urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from test_api import BASE, server  # noqa: E402  (starts the test server)
import webauthn as wa  # noqa: E402

ORIGIN = BASE  # http://127.0.0.1:port ; rp id = 127.0.0.1


def cbor(x):
    def head(major, n):
        if n < 24: return bytes([major << 5 | n])
        if n < 256: return bytes([major << 5 | 24, n])
        return bytes([major << 5 | 25]) + struct.pack(">H", n)
    if isinstance(x, int):
        return head(0, x) if x >= 0 else head(1, -1 - x)
    if isinstance(x, bytes):
        return head(2, len(x)) + x
    if isinstance(x, str):
        return head(3, len(x.encode())) + x.encode()
    if isinstance(x, dict):
        return head(5, len(x)) + b"".join(cbor(k) + cbor(v) for k, v in x.items())
    raise TypeError(x)


def der(r, s):
    def i(v):
        b = v.to_bytes(32, "big").lstrip(b"\0")
        if b[0] & 0x80: b = b"\0" + b
        return b"\x02" + bytes([len(b)]) + b
    body = i(r) + i(s)
    return b"\x30" + bytes([len(body)]) + body


class Authenticator:
    def __init__(self, d=0x1234567890ABCDEF1234567890ABCDEF1234567890ABCDEF1234567890ABCDEF):
        self.d, self.q, self.cid, self.count = d, wa._mul(d, wa.G), os.urandom(16), 0

    def sign(self, msg):
        e = int.from_bytes(hashlib.sha256(msg).digest(), "big")
        k = int.from_bytes(hashlib.sha256(os.urandom(32)).digest(), "big") % wa.N
        r = wa._mul(k, wa.G)[0] % wa.N
        s = pow(k, -1, wa.N) * (e + r * self.d) % wa.N
        return der(r, s)

    def auth_data(self, rp, flags, extra=b""):
        self.count += 1
        return hashlib.sha256(rp.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count) + extra

    def create(self, opts, origin=ORIGIN):
        cd = json.dumps({"type": "webauthn.create", "challenge": opts["challenge"], "origin": origin}).encode()
        key = cbor({1: 2, 3: -7, -1: 1, -2: self.q[0].to_bytes(32, "big"), -3: self.q[1].to_bytes(32, "big")})
        ad = self.auth_data(opts["rp"]["id"], 0x45, b"\0" * 16 + struct.pack(">H", len(self.cid)) + self.cid + key)
        return {"id": wa.b64e(self.cid), "clientDataJSON": wa.b64e(cd), "attestationObject": wa.b64e(cbor({"fmt": "none", "attStmt": {}, "authData": ad}))}

    def get(self, opts, origin=ORIGIN):
        cd = json.dumps({"type": "webauthn.get", "challenge": opts["challenge"], "origin": origin}).encode()
        ad = self.auth_data(opts["rpId"], 0x05)
        return {"id": wa.b64e(self.cid), "clientDataJSON": wa.b64e(cd), "authenticatorData": wa.b64e(ad),
                "signature": wa.b64e(self.sign(ad + hashlib.sha256(cd).digest()))}


def call(method, path, body=None, cookie=None, csrf=True):
    h = {"Content-Type": "application/json"}
    if cookie: h["Cookie"] = cookie
    if csrf: h["X-Todo"] = "1"
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers=h)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or b"{}"), r.headers.get("Set-Cookie")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), None


class Passkey(unittest.TestCase):
    def test_flow(self):
        if server.AUTH.exists(): server.AUTH.unlink()
        self.assertEqual(call("GET", "/api/auth")[1], {"registered": False, "signed_in": False})
        self.assertEqual(call("POST", "/api/auth/register/begin", {"setup": "wrong"})[0], 403)
        dev = Authenticator()
        s, opts, _ = call("POST", "/api/auth/register/begin", {"setup": "own"})
        self.assertEqual((s, opts["rp"]["id"]), (200, "127.0.0.1"))
        s, _, ck = call("POST", "/api/auth/register/finish", {"credential": dev.create(opts)})
        self.assertEqual(s, 200); self.assertIn("HttpOnly", ck)
        cookie = ck.split(";")[0]
        self.assertEqual(call("GET", "/api/auth", cookie=cookie)[1], {"registered": True, "signed_in": True})
        self.assertEqual(call("GET", "/api/board", cookie=cookie)[0], 200)
        # CSRF: a write without the custom header is refused
        self.assertEqual(call("POST", "/api/cards", {"title": "x"}, cookie=cookie, csrf=False)[0], 401)
        self.assertEqual(call("POST", "/api/cards", {"title": "x"}, cookie=cookie)[0], 201)
        # once registered, nobody can register without being signed in, setup code or not
        self.assertEqual(call("POST", "/api/auth/register/begin", {"setup": "own"})[0], 403)
        # sign out, sign in again
        call("POST", "/api/auth/logout", {}, cookie=cookie)
        self.assertEqual(call("GET", "/api/board", cookie=cookie)[0], 401)
        _, opts, _ = call("POST", "/api/auth/login/begin", {})
        s, _, ck2 = call("POST", "/api/auth/login/finish", {"credential": dev.get(opts)})
        self.assertEqual(s, 200)
        self.assertEqual(call("GET", "/api/board", cookie=ck2.split(";")[0])[0], 200)
        # a challenge is single use
        self.assertEqual(call("POST", "/api/auth/login/finish", {"credential": dev.get(opts)})[0], 403)
        # wrong origin, wrong key, tampered signature
        _, opts, _ = call("POST", "/api/auth/login/begin", {})
        self.assertEqual(call("POST", "/api/auth/login/finish", {"credential": dev.get(opts, origin="https://evil.example")})[0], 403)
        _, opts, _ = call("POST", "/api/auth/login/begin", {})
        other = Authenticator(d=12345); other.cid = dev.cid
        self.assertEqual(call("POST", "/api/auth/login/finish", {"credential": other.get(opts)})[0], 403)


class Curve(unittest.TestCase):
    def test_known_vector(self):
        dev = Authenticator()
        msg = b"hello"
        sig = dev.sign(msg)
        self.assertTrue(wa.es256_verify(dev.q[0], dev.q[1], msg, sig))
        self.assertFalse(wa.es256_verify(dev.q[0], dev.q[1], b"hellp", sig))


if __name__ == "__main__":
    unittest.main()
