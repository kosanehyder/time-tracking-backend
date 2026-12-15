"""Password hashing (PBKDF2-HMAC-SHA256, stdlib) + signed bearer tokens.

Token = base64url(payload_json) + '.' + base64url(HMAC-SHA256(secret, payload))
Secret comes from env AUTH_SECRET. In production set a long random value;
a dev fallback is used only so local testing works (a warning is printed).
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time

ITERATIONS = 200_000
TOKEN_TTL_SECONDS = 7 * 24 * 3600  # 7 days


def hash_password(password):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return "pbkdf2$%d$%s$%s" % (ITERATIONS, salt.hex(), dk.hex())


def verify_password(password, stored):
    try:
        scheme, iters, salt_hex, hash_hex = stored.split("$")
        if scheme != "pbkdf2":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(),
                                 bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


def _secret():
    s = os.environ.get("AUTH_SECRET", "")
    if not s:
        print("WARNING: AUTH_SECRET not set — using dev fallback secret. "
              "Set AUTH_SECRET in production!")
        s = "dev-only-secret-change-me"
    return s.encode()


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_token(user_id, company_id, role, ttl=TOKEN_TTL_SECONDS, now=None):
    payload = {"uid": user_id, "cid": company_id, "role": role,
               "exp": int((now or time.time()) + ttl)}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
    return body + "." + sig


def parse_token(token, now=None):
    """Return payload dict or None if invalid/expired."""
    try:
        body, sig = token.split(".", 1)
        expected = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        padded = body + "=" * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded))
        if payload.get("exp", 0) < (now or time.time()):
            return None
        return payload
    except Exception:
        return None
