import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request

import deps
from auth import create_token, hash_password, verify_password
from deps import get_current_user_allow_pw_change
from models import ChangePasswordRequest, LoginRequest
from version import get_version_info

router = APIRouter(prefix="/api", tags=["auth"])

# Basit bellek içi brute-force koruması: 5 dakika içinde en fazla 20 başarısız giriş denemesi
_LOGIN_WINDOW_SEC = 300.0
_LOGIN_MAX_FAILS = 20
_failed_logins: dict = defaultdict(deque)


def _check_rate_limit(key: str) -> None:
    now = time.monotonic()
    q = _failed_logins[key]
    while q and now - q[0] > _LOGIN_WINDOW_SEC:
        q.popleft()
    if len(q) >= _LOGIN_MAX_FAILS:
        raise HTTPException(429, "Çok fazla hatalı giriş denemesi. Lütfen birkaç dakika sonra tekrar deneyin.")


def _record_login_failure(key: str) -> None:
    _failed_logins[key].append(time.monotonic())


def _clear_login_failures(key: str) -> None:
    _failed_logins.pop(key, None)


@router.get("/")
async def root():
    v = get_version_info()
    return {"message": "112 Nöbet Listesi API", "ok": True, **v}


@router.get("/health")
async def health():
    v = get_version_info()
    return {"status": "ok", **v}


@router.get("/version")
async def version_endpoint():
    return get_version_info()


@router.post("/auth/login")
async def login(data: LoginRequest, request: Request):
    client_host = request.client.host if request.client else "unknown"
    rate_key = f"{client_host}:{data.kullanici_adi.strip().lower()}"
    _check_rate_limit(rate_key)

    user = await deps.db.users.find_one({"kullanici_adi": data.kullanici_adi})
    if not user or not verify_password(data.sifre, user.get("password_hash", "")):
        _record_login_failure(rate_key)
        raise HTTPException(401, "Kullanıcı adı veya şifre hatalı")

    _clear_login_failures(rate_key)
    token = create_token(user["id"], int(user.get("token_version", 0)))
    user.pop("_id", None)
    user.pop("password_hash", None)
    if user.get("istasyon_id"):
        st = await deps.db.stations.find_one({"id": user["istasyon_id"]}, {"_id": 0})
        user["istasyon_ad"] = st["ad"] if st else None
    return {"token": token, "user": user}


@router.get("/auth/me")
async def auth_me(user: dict = Depends(get_current_user_allow_pw_change)):
    if user.get("istasyon_id"):
        st = await deps.db.stations.find_one({"id": user["istasyon_id"]}, {"_id": 0})
        user["istasyon_ad"] = st["ad"] if st else None
    return user


@router.post("/auth/change-password")
async def change_password(data: ChangePasswordRequest, user: dict = Depends(get_current_user_allow_pw_change)):
    full = await deps.db.users.find_one({"id": user["id"]})
    if not full or not verify_password(data.eski_sifre, full.get("password_hash", "")):
        raise HTTPException(400, "Mevcut şifre hatalı")
    if len(data.yeni_sifre) < 6:
        raise HTTPException(400, "Yeni şifre en az 6 karakter olmalı")
    new_tv = int(full.get("token_version", 0)) + 1
    await deps.db.users.update_one(
        {"id": user["id"]},
        {
            "$set": {
                "password_hash": hash_password(data.yeni_sifre),
                "sifre_degistirildi": True,
                "token_version": new_tv,
            }
        },
    )
    new_token = create_token(user["id"], new_tv)
    return {"success": True, "token": new_token}
