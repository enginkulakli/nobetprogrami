import logging
import os

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

import deps
from auth import hash_password
from models import User
from routers import (
    admin_router,
    auth_router,
    exports_router,
    holidays_router,
    personnel_router,
    schedules_router,
)
from version import get_version_info

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

_vinfo = get_version_info()
app = FastAPI(title="112 Nöbet Listesi API", version=_vinfo["version"])

app.include_router(auth_router.router)
app.include_router(admin_router.router)
app.include_router(personnel_router.router)
app.include_router(schedules_router.router)
app.include_router(exports_router.router)
app.include_router(holidays_router.router)

_raw_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
_wildcard = "*" in _raw_origins or not _raw_origins
app.add_middleware(
    CORSMiddleware,
    allow_credentials=not _wildcard,
    allow_origins=["*"] if _wildcard else _raw_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


async def ensure_indexes(db) -> None:
    """Create MongoDB indexes idempotently for station-scoped performance and uniqueness."""
    await db.users.create_index("kullanici_adi", unique=True)
    await db.users.create_index("id", unique=True)
    await db.stations.create_index("id", unique=True)
    await db.personnel.create_index([("istasyon_id", 1), ("id", 1)])
    await db.leaves.create_index([("istasyon_id", 1), ("personel_id", 1), ("tarih", 1)])
    await db.leaves.create_index([("istasyon_id", 1), ("tarih", 1)])
    await db.schedules.create_index([("istasyon_id", 1), ("yil", 1), ("ay", 1)], unique=True)
    await db.carryover.create_index([("istasyon_id", 1), ("yil", 1), ("ay", 1)], unique=True)
    await db.templates.create_index([("istasyon_id", 1), ("created_at", -1)])
    await db.scheduler_settings.create_index("istasyon_id", unique=True)
    await db.holidays.create_index([("istasyon_id", 1), ("tarih", 1)])


@app.on_event("startup")
async def _startup():
    await ensure_indexes(deps.db)
    admin_user = os.environ.get("ADMIN_KULLANICI_ADI", "admin").strip()
    admin_pass = os.environ.get("ADMIN_SIFRE", "").strip()
    admin_email = os.environ.get("ADMIN_EMAIL")
    existing = await deps.db.users.find_one({"kullanici_adi": admin_user})
    if not existing:
        if not admin_pass:
            logger.warning(
                "ADMIN_SIFRE ortam değişkeni tanımlı değil; ilk admin hesabı varsayılan şifreyle oluşturuldu. "
                "Üretimde ADMIN_SIFRE ayarlayın ve şifreyi derhal değiştirin!"
            )
            admin_pass = "admin123"
        elif admin_pass in ("admin123", "CHANGE_ME_STRONG_ADMIN_PASSWORD"):
            logger.warning("Varsayılan/zayıf ADMIN_SIFRE kullanılıyor! Üretimde mutlaka değiştirin.")
        u = User(kullanici_adi=admin_user, role="admin", email=admin_email, sifre_degistirildi=False)
        doc = u.model_dump()
        doc["password_hash"] = hash_password(admin_pass)
        await deps.db.users.insert_one(doc)
        logger.info("Admin kullanıcısı oluşturuldu: %s", admin_user)


@app.on_event("shutdown")
async def shutdown_db_client():
    deps.client.close()
