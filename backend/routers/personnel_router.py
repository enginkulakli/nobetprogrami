from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException

import deps
from deps import current_station
from helpers import ensure_person_display_color
from models import LeaveBulkSet, LeaveRequest, OvertimeUpdateRequest, Personnel, PersonnelCreate, PersonnelUpdate
from scheduler import default_color_for_index, normalize_hex_color
from seed import DEMO_PERSONNEL

router = APIRouter(prefix="/api", tags=["personnel"])


@router.post("/seed/demo")
async def seed_demo(istasyon_id: str = Depends(current_station)):
    count = await deps.db.personnel.count_documents({"istasyon_id": istasyon_id})
    if count > 0:
        return {"seeded": False, "existing": count}
    inserted = []
    for p in DEMO_PERSONNEL:
        obj = Personnel(istasyon_id=istasyon_id, renk="", **p)
        await deps.db.personnel.insert_one(obj.model_dump())
        inserted.append(obj.id)
    return {"seeded": True, "count": len(inserted), "ids": inserted}


@router.get("/personnel", response_model=List[Personnel])
async def list_personnel(istasyon_id: str = Depends(current_station)):
    """Okuma sırasında DB'ye yazmadan istasyon personellerini döndürür."""
    people = await deps.db.personnel.find({"istasyon_id": istasyon_id}, {"_id": 0}).to_list(1000)
    return [ensure_person_display_color(p, idx) for idx, p in enumerate(people)]


@router.post("/personnel", response_model=Personnel)
async def create_personnel(data: PersonnelCreate, istasyon_id: str = Depends(current_station)):
    payload = data.model_dump()
    # Kişisel 12/24s sürücü tercihi kaldırıldı
    payload["surucu_tercihi"] = "yok"
    # Otomatik renk ATANMAZ; yalnızca kullanıcı geçerli HEX renk seçtiyse kaydedilir
    raw_color = (payload.get("renk") or "").strip()
    if raw_color:
        norm = normalize_hex_color(raw_color)
        if not norm:
            raise HTTPException(400, "Geçersiz renk formatı (#RRGGBB bekleniyor)")
        payload["renk"] = norm
    else:
        payload["renk"] = ""
    obj = Personnel(istasyon_id=istasyon_id, **payload)
    await deps.db.personnel.insert_one(obj.model_dump())
    return obj


@router.patch("/personnel/{pid}", response_model=Personnel)
async def update_personnel(pid: str, data: PersonnelUpdate, istasyon_id: str = Depends(current_station)):
    update = data.model_dump(exclude_unset=True)
    if not update:
        raise HTTPException(400, "Güncellenecek alan yok")
    if "renk" in update:
        norm = normalize_hex_color(update["renk"])
        if update["renk"] and not norm:
            raise HTTPException(400, "Geçersiz renk formatı (#RRGGBB bekleniyor)")
        update["renk"] = norm or ""
    res = await deps.db.personnel.update_one({"id": pid, "istasyon_id": istasyon_id}, {"$set": update})
    if res.matched_count == 0:
        raise HTTPException(404, "Personel bulunamadı")
    doc = await deps.db.personnel.find_one({"id": pid, "istasyon_id": istasyon_id}, {"_id": 0})
    return ensure_person_display_color(doc)


@router.delete("/personnel/{pid}")
async def delete_personnel(pid: str, istasyon_id: str = Depends(current_station)):
    res = await deps.db.personnel.delete_one({"id": pid, "istasyon_id": istasyon_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Personel bulunamadı")
    await deps.db.leaves.delete_many({"personel_id": pid, "istasyon_id": istasyon_id})
    return {"deleted": True}


@router.post("/personnel/fazla-mesai")
async def set_overtime(data: OvertimeUpdateRequest, istasyon_id: str = Depends(current_station)):
    ids = list(set(data.personel_ids))
    await deps.db.personnel.update_many({"istasyon_id": istasyon_id}, {"$set": {"fazla_mesai": False}})
    if ids:
        await deps.db.personnel.update_many(
            {"istasyon_id": istasyon_id, "id": {"$in": ids}},
            {"$set": {"fazla_mesai": True}},
        )
    return {"secili": len(ids)}


# ------------- leaves / requests -------------
@router.get("/leaves")
async def list_leaves(
    istasyon_id: str = Depends(current_station),
    personel_id: Optional[str] = None,
    yil: Optional[int] = None,
    ay: Optional[int] = None,
):
    q: dict = {"istasyon_id": istasyon_id}
    if personel_id:
        q["personel_id"] = personel_id
    if yil and ay:
        q["tarih"] = {"$regex": f"^{yil:04d}-{ay:02d}"}
    return await deps.db.leaves.find(q, {"_id": 0}).to_list(10000)


@router.post("/leaves/bulk")
async def leaves_bulk(data: LeaveBulkSet, istasyon_id: str = Depends(current_station)):
    p = await deps.db.personnel.find_one({"id": data.personel_id, "istasyon_id": istasyon_id})
    if not p:
        raise HTTPException(404, "Personel bulunamadı")
    await deps.db.leaves.delete_many(
        {"istasyon_id": istasyon_id, "personel_id": data.personel_id, "tarih": {"$in": data.tarihler}}
    )
    if data.durum is None:
        return {"cleared": len(data.tarihler)}
    new_docs = [
        LeaveRequest(
            istasyon_id=istasyon_id,
            personel_id=data.personel_id,
            tarih=t,
            durum=data.durum,
        ).model_dump()
        for t in data.tarihler
    ]
    if new_docs:
        await deps.db.leaves.insert_many(new_docs)
    return {"added": len(new_docs)}
