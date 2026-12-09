from datetime import date

from fastapi import APIRouter, Depends, HTTPException

import deps
from deps import current_station, get_current_user
from helpers import get_holidays
from models import Holiday, HolidayCreate

router = APIRouter(prefix="/api", tags=["holidays"])


@router.get("/holidays/{yil}")
async def list_holidays(yil: int, istasyon_id: str = Depends(current_station)):
    return await get_holidays(yil, istasyon_id=istasyon_id)


@router.post("/holidays")
async def add_holiday(
    data: HolidayCreate,
    istasyon_id: str = Depends(current_station),
):
    """İstasyona özel tatil/idari izin ekler (diğer istasyonları etkilemez)."""
    try:
        date.fromisoformat(data.tarih)
    except ValueError:
        raise HTTPException(400, "Geçersiz tarih formatı (YYYY-AA-GG bekleniyor)")
    ad = data.ad.strip()
    if not ad:
        raise HTTPException(400, "Tatil adı gerekli")
    await deps.db.holidays.delete_many({"istasyon_id": istasyon_id, "tarih": data.tarih})
    saat = 4 if data.yarim_gun else 8
    obj = Holiday(
        istasyon_id=istasyon_id,
        tarih=data.tarih,
        ad=ad,
        kaynak="ozel",
        yarim_gun=bool(data.yarim_gun),
        saat=saat,
    )
    await deps.db.holidays.insert_one(obj.model_dump())
    return obj


@router.delete("/holidays/{hid}")
async def delete_holiday(
    hid: str,
    user: dict = Depends(get_current_user),
    istasyon_id: str = Depends(current_station),
):
    """Yalnızca kendi istasyonuna ait özel tatili siler (eski global tatilleri yalnızca admin silebilir)."""
    doc = await deps.db.holidays.find_one({"id": hid})
    if not doc:
        raise HTTPException(404, "Tatil bulunamadı")
    doc_station = doc.get("istasyon_id")
    if doc_station is None:
        if user.get("role") != "admin":
            raise HTTPException(403, "Genel özel tatilleri yalnızca yönetici silebilir")
    elif doc_station != istasyon_id:
        raise HTTPException(403, "Başka bir istasyona ait tatili silemezsiniz")
    await deps.db.holidays.delete_one({"id": hid})
    return {"deleted": True}
