"""Authentication helpers: bcrypt hashing + JWT (Bearer) tokens with token_version."""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import HTTPException

logger = logging.getLogger(__name__)

JWT_ALG = "HS256"
TOKEN_DAYS = 7
_KNOWN_WEAK_SECRETS = {
    "",
    "test-secret-key-for-development-only-change-in-production",
    "CHANGE_ME_GENERATE_A_STRONG_SECRET_KEY",
    "secret",
    "dev",
}


def _secret() -> str:
    secret = os.environ.get("JWT_SECRET", "").strip()
    if not secret:
        raise RuntimeError("JWT_SECRET ortam değişkeni tanımlı değil")
    if secret in _KNOWN_WEAK_SECRETS or len(secret) < 16:
        logger.warning("Zayıf JWT_SECRET kullanılıyor; üretimde en az 32 karakterli güçlü bir anahtar tanımlayın.")
    return secret


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def create_token(user_id: str, token_version: int = 0) -> str:
    payload = {
        "sub": user_id,
        "tv": int(token_version or 0),
        "type": "access",
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(days=TOKEN_DAYS),
    }
    return jwt.encode(payload, _secret(), algorithm=JWT_ALG)


def decode_token(token: str) -> dict:
    try:
        payload = jwt.decode(token, _secret(), algorithms=[JWT_ALG])
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Oturum süresi doldu, tekrar giriş yapın")
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Geçersiz oturum")
    if payload.get("type") != "access":
        raise HTTPException(401, "Geçersiz oturum türü")
    return payload
