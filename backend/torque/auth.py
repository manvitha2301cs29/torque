"""
Sign-in and sign-up for three roles: manager, mechanic, customer.

Accounts live in the user database (users.py); tokens are HMAC-signed (no extra dependency).
Only customers can sign up.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Optional

from fastapi import Header, HTTPException

from .settings import production, require_secret_in_production
from .users import UserDB, default_path

require_secret_in_production()
SECRET = (os.getenv("TORQUE_SECRET") or secrets.token_hex(32)).encode()
TOKEN_TTL = 12 * 3600
DEMO_PASSWORD = os.getenv("TORQUE_DEMO_PASSWORD", "torque123")
DEMO = not production()
USERS = UserDB(default_path(), DEMO_PASSWORD, os.getenv("TORQUE_STAFF_PASSWORD"), demo=DEMO)


def public(u: dict) -> dict:
    return {k: v for k, v in u.items() if k not in ("salt", "pw")}


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(username: str) -> str:
    body = _b64(json.dumps({"u": username, "exp": int(time.time()) + TOKEN_TTL}).encode())
    sig = _b64(hmac.new(SECRET, body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def read_token(token: Optional[str]) -> Optional[dict]:
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    good = _b64(hmac.new(SECRET, body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, good):
        return None
    try:
        data = json.loads(_unb64(body))
    except Exception:
        return None
    if data.get("exp", 0) < time.time():
        return None
    return USERS.get(data.get("u"))


def session(u: dict) -> dict:
    return {"token": make_token(u["username"]), "user": public(u)}


def login(username: str, password: str) -> Optional[dict]:
    u = USERS.verify(username, password)
    return session(u) if u else None


def signup_customer(username: str, password: str, name: str, phone: str, car: str) -> dict:
    return session(USERS.create_customer(username, password, name, phone, car))


# ---------------------------------------------------------------- FastAPI dependencies
def current_user(authorization: Optional[str] = Header(None)) -> dict:
    token = authorization.split(" ", 1)[1] if authorization and authorization.lower().startswith("bearer ") else None
    u = read_token(token)
    if not u:
        raise HTTPException(401, "Please sign in")
    return u


def require(*roles: str):
    def dep(authorization: Optional[str] = Header(None)) -> dict:
        u = current_user(authorization)
        if u["role"] not in roles:
            raise HTTPException(403, f"This needs a {' or '.join(roles)} account")
        return u
    return dep
