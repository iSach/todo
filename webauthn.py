"""Minimal passkey (WebAuthn) verification, standard library only.

Supports what passkeys use in practice: ES256 (ECDSA P-256 + SHA-256), attestation "none".
Only public-key verification happens here, so plain Python integer math is fine
(no secret is ever processed, so timing does not leak anything).
"""
import base64
import hashlib
import json
import struct

# ---------- base64url
def b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---------- CBOR (decode only the subset WebAuthn uses)
def cbor_decode(data: bytes, i: int = 0):
    ib = data[i]; i += 1
    major, info = ib >> 5, ib & 31
    if info < 24:
        val = info
    elif info == 24:
        val = data[i]; i += 1
    elif info == 25:
        val = struct.unpack(">H", data[i:i + 2])[0]; i += 2
    elif info == 26:
        val = struct.unpack(">I", data[i:i + 4])[0]; i += 4
    elif info == 27:
        val = struct.unpack(">Q", data[i:i + 8])[0]; i += 8
    else:
        raise ValueError("unsupported CBOR length")
    if major == 0:
        return val, i
    if major == 1:
        return -1 - val, i
    if major == 2:
        return data[i:i + val], i + val
    if major == 3:
        return data[i:i + val].decode(), i + val
    if major == 4:
        out = []
        for _ in range(val):
            x, i = cbor_decode(data, i); out.append(x)
        return out, i
    if major == 5:
        out = {}
        for _ in range(val):
            k, i = cbor_decode(data, i); v, i = cbor_decode(data, i); out[k] = v
        return out, i
    if major == 7:
        return {20: False, 21: True, 22: None}.get(info), i
    raise ValueError("unsupported CBOR type")


# ---------- P-256 ECDSA verification
P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
A = P - 3
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
     0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def on_curve(pt):
    x, y = pt
    return 0 <= x < P and 0 <= y < P and (y * y - (x * x * x + A * x + B)) % P == 0


def _add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    (x1, y1), (x2, y2) = p1, p2
    if x1 == x2 and (y1 + y2) % P == 0:
        return None
    if p1 == p2:
        lam = (3 * x1 * x1 + A) * pow(2 * y1, -1, P) % P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, P) % P
    x3 = (lam * lam - x1 - x2) % P
    return x3, (lam * (x1 - x3) - y1) % P


def _mul(k, pt):
    acc = None
    while k:
        if k & 1:
            acc = _add(acc, pt)
        pt = _add(pt, pt)
        k >>= 1
    return acc


def der_sig(sig: bytes):
    if len(sig) < 8 or sig[0] != 0x30:
        raise ValueError("bad signature")
    i = 2
    out = []
    for _ in range(2):
        if sig[i] != 0x02:
            raise ValueError("bad signature")
        ln = sig[i + 1]
        out.append(int.from_bytes(sig[i + 2:i + 2 + ln], "big"))
        i += 2 + ln
    return out


def es256_verify(x: int, y: int, msg: bytes, sig: bytes) -> bool:
    try:
        r, s = der_sig(sig)
    except (ValueError, IndexError):
        return False
    q = (x, y)
    if not (1 <= r < N and 1 <= s < N) or not on_curve(q):
        return False
    e = int.from_bytes(hashlib.sha256(msg).digest(), "big")
    w = pow(s, -1, N)
    pt = _add(_mul(e * w % N, G), _mul(r * w % N, q))
    return pt is not None and pt[0] % N == r


# ---------- WebAuthn ceremonies
class AuthError(Exception):
    pass


def _client_data(b64: str, kind: str, challenge: str, origin: str):
    raw = b64d(b64)
    cd = json.loads(raw)
    if cd.get("type") != kind:
        raise AuthError("wrong ceremony")
    if cd.get("challenge") != challenge:
        raise AuthError("stale challenge")
    if cd.get("origin") != origin:
        raise AuthError("wrong origin")
    return raw


def _auth_data(ad: bytes, rp_id: str):
    if len(ad) < 37 or ad[:32] != hashlib.sha256(rp_id.encode()).digest():
        raise AuthError("wrong site")
    flags = ad[32]
    if not flags & 0x01:
        raise AuthError("user not present")
    return flags, struct.unpack(">I", ad[33:37])[0]


def verify_registration(resp: dict, challenge: str, origin: str, rp_id: str) -> dict:
    _client_data(resp["clientDataJSON"], "webauthn.create", challenge, origin)
    att, _ = cbor_decode(b64d(resp["attestationObject"]))
    ad = att["authData"]
    flags, count = _auth_data(ad, rp_id)
    if not flags & 0x40:
        raise AuthError("no credential")
    n = struct.unpack(">H", ad[53:55])[0]
    cred_id = ad[55:55 + n]
    key, _ = cbor_decode(ad, 55 + n)
    if key.get(1) != 2 or key.get(3) != -7 or key.get(-1) != 1:
        raise AuthError("only ES256 passkeys are supported")
    x, y = int.from_bytes(key[-2], "big"), int.from_bytes(key[-3], "big")
    if not on_curve((x, y)):
        raise AuthError("bad key")
    return {"id": b64e(cred_id), "x": format(x, "x"), "y": format(y, "x"), "count": count}


def verify_login(resp: dict, cred: dict, challenge: str, origin: str, rp_id: str) -> int:
    cd = _client_data(resp["clientDataJSON"], "webauthn.get", challenge, origin)
    ad = b64d(resp["authenticatorData"])
    _, count = _auth_data(ad, rp_id)
    msg = ad + hashlib.sha256(cd).digest()
    if not es256_verify(int(cred["x"], 16), int(cred["y"], 16), msg, b64d(resp["signature"])):
        raise AuthError("bad signature")
    if count and cred.get("count") and count <= cred["count"]:
        raise AuthError("cloned key?")
    return count
