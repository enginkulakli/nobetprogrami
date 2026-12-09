"""Shared DB client and auth/authorization dependencies."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Request
from motor.motor_asyncio import AsyncIOMotorClient

from auth import decode_token

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
DB_NAME = os.environ.get("DB_NAME", "nobetprogrami")

client = AsyncIOMotorClient(MONGO_URL)
db = client[DB_NAME]


async def get_current_user_allow_pw_change(request: Request) -> dict:
    """Authenticates Bearer token (used by /auth/me and /auth/change-password)."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(401, "Giriş gerekli")
    payload = decode_token(auth_header[7:])
    user = await db.users.find_one({"id": payload["sub"]}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(401, "Kullanıcı bulunamadı")
    if int(payload.get("tv", 0)) != int(user.get("token_version", 0)):
        raise HTTPException(401, "Oturum geçersiz kılındı, lütfen tekrar giriş yapın")
    return user


async def get_current_user(user: dict = Depends(get_current_user_allow_pw_change)) -> dict:
    """Enforces first-login password change on all operational endpoints for station managers."""
    if user.get("role") == "istasyon_sorumlusu" and not user.get("sifre_degistirildi", False):
        raise HTTPException(
            403,
            "İlk girişte şifrenizi değiştirmeniz gerekmektedir",
        )
    return user


async def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(403, "Bu işlem için yetkiniz yok")
    return user


async def current_station(request: Request, user: dict = Depends(get_current_user)) -> str:
    """Resolve the station the request operates on and enforce strict station isolation."""
    if user.get("role") == "istasyon_sorumlusu":
        if not user.get("istasyon_id"):
            raise HTTPException(403, "Hesabınıza bir istasyon atanmamış")
        return user["istasyon_id"]
    # admin: station chosen via header
    sid = request.headers.get("X-Istasyon-Id")
    if not sid:
        raise HTTPException(400, "Lütfen üst menüden bir istasyon seçin")
    st = await db.stations.find_one({"id": sid})
    if not st:
        raise HTTPException(404, "İstasyon bulunamadı")
    return sid
