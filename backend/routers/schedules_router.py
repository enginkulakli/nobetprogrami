import asyncio
from calendar import monthrange
from collections import defaultdict
from datetime import date
from typing import List, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

import deps
from deps import current_station
from helpers import (
    build_leaves_map,
    build_targets,
    card_text,
    find_conflicts,
    get_active_personnel_list,
    get_carryover,
    get_holidays,
    now_iso_helper,
    personnel_card_data,
)
from models import (
    CarryoverSet,
    GenerateRequest,
    LeaveRequest,
    ManualUpdateRequest,
    ShiftDay,
    MonthlySchedule,
    SchedulerSettings,
    SchedulerSettingsUpdate,
    Template,
    TemplateApply,
    TemplateCreate,
)
from scheduler import (
    DEFAULT_MAX_GUN_ASIRI,
    DEFAULT_SAGLIKCI_MAX_GAP,
    SLOT_TO_TASK,
    SLOTS_ORDER,
    TWENTY_FOUR_TASKS,
    build_assignments_from_days,
    compute_violations,
    evaluate_manual_candidates,
    solve_monthly_schedule,
)

router = APIRouter(prefix="/api", tags=["schedules"])

DEFAULT_SCHEDULER_SETTINGS = {
    "saglikci_max_nobet_araligi": DEFAULT_SAGLIKCI_MAX_GAP,
    "max_gun_asiri": DEFAULT_MAX_GUN_ASIRI,
}


async def _get_scheduler_settings(istasyon_id: str) -> dict:
    doc = await deps.db.scheduler_settings.find_one({"istasyon_id": istasyon_id}, {"_id": 0})
    return {**DEFAULT_SCHEDULER_SETTINGS, **(doc or {})}


@router.get("/scheduler-settings", response_model=SchedulerSettings)
async def get_scheduler_settings(istasyon_id: str = Depends(current_station)):
    settings = await _get_scheduler_settings(istasyon_id)
    return SchedulerSettings(
        saglikci_max_nobet_araligi=int(settings["saglikci_max_nobet_araligi"]),
        max_gun_asiri=int(settings["max_gun_asiri"]),
    )


@router.patch("/scheduler-settings", response_model=SchedulerSettings)
async def update_scheduler_settings(
    data: SchedulerSettingsUpdate,
    istasyon_id: str = Depends(current_station),
):
    """İstasyon bazlı nöbet ayarlarını günceller; mevcut listeleri kendiliğinden değiştirmez."""
    current = await _get_scheduler_settings(istasyon_id)
    upd: dict = {"istasyon_id": istasyon_id}

    if data.saglikci_max_nobet_araligi is not None:
        if data.saglikci_max_nobet_araligi < 1:
            raise HTTPException(400, "Maksimum dinlenme süresi en az 1 gün olmalıdır")
        upd["saglikci_max_nobet_araligi"] = int(data.saglikci_max_nobet_araligi)
    else:
        upd["saglikci_max_nobet_araligi"] = int(current["saglikci_max_nobet_araligi"])

    if data.max_gun_asiri is not None:
        if data.max_gun_asiri < 0:
            raise HTTPException(400, "Aylık maksimum gün aşırı nöbet sayısı 0 veya daha büyük olmalıdır")
        upd["max_gun_asiri"] = int(data.max_gun_asiri)
    else:
        upd["max_gun_asiri"] = int(current["max_gun_asiri"])

    await deps.db.scheduler_settings.update_one(
        {"istasyon_id": istasyon_id},
        {"$set": upd},
        upsert=True,
    )
    return SchedulerSettings(
        saglikci_max_nobet_araligi=upd["saglikci_max_nobet_araligi"],
        max_gun_asiri=upd["max_gun_asiri"],
    )


@router.get("/schedule/{yil}/{ay}")
async def get_schedule(yil: int, ay: int, istasyon_id: str = Depends(current_station)):
    doc = await deps.db.schedules.find_one({"yil": yil, "ay": ay, "istasyon_id": istasyon_id}, {"_id": 0})
    if not doc:
        return {"exists": False, "yil": yil, "ay": ay}
    # Tek doğruluk kaynağı: gunler mevcutsa assignments daima onunla tutarlı döner
    if doc.get("gunler"):
        doc["assignments"] = [a.model_dump() for a in build_assignments_from_days(doc["gunler"])]
    return {"exists": True, **doc}


@router.delete("/schedule")
async def delete_schedule(yil: int, ay: int, istasyon_id: str = Depends(current_station)):
    """İlgili ayın istasyon nöbet listesini tamamen siler (idempotent)."""
    res = await deps.db.schedules.delete_one({"yil": yil, "ay": ay, "istasyon_id": istasyon_id})
    return {
        "success": True,
        "yil": yil,
        "ay": ay,
        "silindi": bool(res.deleted_count),
        "mesaj": "Bu aya ait nöbet listesi silindi" if res.deleted_count else "Bu aya ait silinecek nöbet listesi bulunamadı",
    }


@router.post("/schedule/generate")
async def legacy_generate(req: GenerateRequest, istasyon_id: str = Depends(current_station)):
    # Cached older clients expect a successful response to mean a live save.
    raise HTTPException(409, "Nöbet listesi artık önizleme ile hazırlanıyor. Lütfen sayfayı yenileyin.")


@router.post("/schedule/preview")
async def do_generate(req: GenerateRequest, istasyon_id: str = Depends(current_station)):
    if not (1 <= req.ay <= 12 and 1900 <= req.yil <= 9998):
        raise HTTPException(422, "Geçersiz yıl veya ay")
    key = {"yil": req.yil, "ay": req.ay, "istasyon_id": istasyon_id}
    original = await deps.db.schedules.find_one(key, {"updated_at": 1})
    baseline = {
        "exists": original is not None,
        "updated_at": original.get("updated_at") if original else None,
        "record_id": str(original["_id"]) if original else None,
    }
    personnel = await get_active_personnel_list(istasyon_id)
    active = [p for p in personnel if p.get("aktif", True)]
    pmap = {p["id"]: p for p in personnel}
    holidays = {h["tarih"] for h in await get_holidays(req.yil, istasyon_id=istasyon_id)}
    carry = await get_carryover(req.yil, req.ay, istasyon_id)
    settings = await _get_scheduler_settings(istasyon_id)

    saglikci_gap = int(req.saglikci_max_nobet_araligi if req.saglikci_max_nobet_araligi is not None else settings["saglikci_max_nobet_araligi"])
    max_gun_asiri = int(req.max_gun_asiri if req.max_gun_asiri is not None else settings["max_gun_asiri"])
    time_limit = float(req.time_limit_seconds if req.time_limit_seconds is not None else 8.0)

    # Yıllık izinler hiçbir koşulda yoksayılamaz; ignore_leave_ids yalnızca yumuşak tercih kayıtlarına izin verir
    raw_ignored = list(req.ignore_leave_ids or [])
    safe_ignored: List[str] = []
    if raw_ignored:
        docs_ign = await deps.db.leaves.find(
            {"istasyon_id": istasyon_id, "id": {"$in": raw_ignored}},
            {"_id": 0},
        ).to_list(1000)
        safe_ignored = [d["id"] for d in docs_ign if d.get("durum") != "yillik_izin"]

    leaves = await build_leaves_map(istasyon_id, safe_ignored)
    tinfo = await build_targets(req.yil, req.ay, active, leaves, istasyon_id=istasyon_id)
    targets = {k: t["normal_hedef"] for k, t in tinfo.items()}

    # CP-SAT çözücüsünü event loop'u bloklamadan iş parçacığında çalıştır
    result = await asyncio.to_thread(
        solve_monthly_schedule,
        req.yil,
        req.ay,
        active,
        leaves,
        max_gun_asiri,
        holidays,
        carry["gunler"],
        targets,
        saglikci_gap,
        time_limit,
    )

    conflicts = await find_conflicts(result.errors, safe_ignored, pmap, istasyon_id) if result.errors else []

    if result.status in ("optimal", "feasible") and result.schedule is not None:
        is_valid = bool(result.validation["valid"]) if result.validation else (len(result.errors) == 0)
        doc = result.schedule.model_dump()
        doc["assignments"] = [a.model_dump() for a in build_assignments_from_days(doc["gunler"])]
        doc["istasyon_id"] = istasyon_id
        doc["updated_at"] = now_iso_helper()
        doc["yoksayilan_istekler"] = safe_ignored
        doc["gecis_kaynagi"] = carry["kaynak"]
        doc["solver_status"] = result.status
        doc["solve_time_ms"] = round(result.solve_time_ms, 1)

        return {
            "success": is_valid,
            "solver_status": result.status,
            "solve_time_ms": round(result.solve_time_ms, 1),
            "errors": result.errors,
            "warnings": result.warnings,
            "diagnostics": result.diagnostics,
            "alternatives": result.alternatives,
            "schedule": doc,
            "baseline": baseline,
            "conflicts": conflicts,
            "ignored": safe_ignored,
            "carryover": carry,
            "ipucu": None,
        }

    # Çözücü sonuç bulamadığında düzenlenebilir boş önizleme ver; canlı listeye dokunma.
    blank = MonthlySchedule(
        yil=req.yil,
        ay=req.ay,
        gunler=[ShiftDay(tarih=date(req.yil, req.ay, n).isoformat())
                for n in range(1, monthrange(req.yil, req.ay)[1] + 1)],
    ).model_dump()
    blank.update(istasyon_id=istasyon_id, yoksayilan_istekler=safe_ignored)
    return {
        "success": False,
        "solver_status": result.status,
        "solve_time_ms": round(result.solve_time_ms, 1),
        "errors": result.errors,
        "warnings": result.warnings,
        "diagnostics": result.diagnostics,
        "alternatives": result.alternatives,
        "schedule": blank,
        "baseline": baseline,
        "conflicts": conflicts,
        "ignored": safe_ignored,
        "carryover": carry,
        "ipucu": (
            "Çözücü zaman aşımına uğradı; daha uzun süre ile tekrar deneyin."
            if result.status == "timeout"
            else "Kesin kurallar kendiliğinden gevşetilmedi. Aşağıdaki gerekçeleri ve doğrulanmış çözüm alternatiflerini inceleyin."
        ),
    }


class DraftPayload(BaseModel):
    yil: int = Field(ge=1900, le=9998)
    ay: int = Field(ge=1, le=12)
    istasyon_id: str
    gunler: List[ShiftDay] = Field(min_length=28, max_length=31)
    yoksayilan_istekler: List[str] = Field(default_factory=list, max_length=1000)


class DraftBaseline(BaseModel):
    exists: bool
    updated_at: str | None = None
    record_id: str | None = None


class DraftSave(DraftPayload):
    baseline: DraftBaseline
    replace_existing: bool = False


class DraftCandidates(DraftPayload):
    tarih: str
    slot: Literal["saglikci_1", "saglikci_2", "surucu_gunduz", "surucu_gece", "surucu_24"]


async def _draft_context(req: DraftPayload, istasyon_id: str):
    if req.istasyon_id != istasyon_id:
        raise HTTPException(403, "Bu önizleme seçili istasyona ait değil.")
    expected = [date(req.yil, req.ay, n).isoformat()
                for n in range(1, monthrange(req.yil, req.ay)[1] + 1)]
    if [day.tarih for day in req.gunler] != expected:
        raise HTTPException(422, "Önizleme seçili ayın günlerini sırasıyla içermeli.")

    personnel = await get_active_personnel_list(istasyon_id)
    ids = {p["id"] for p in personnel}
    for day in req.gunler:
        if any(pid is not None and pid not in ids
               for pid in (getattr(day, slot) for slot in SLOTS_ORDER)):
            raise HTTPException(422, "Atanan personel seçili istasyonda bulunamadı.")
    ignored = []
    if req.yoksayilan_istekler:
        leave_docs = await deps.db.leaves.find(
            {"istasyon_id": istasyon_id, "id": {"$in": req.yoksayilan_istekler}}, {"_id": 0}
        ).to_list(1000)
        ignored = [d["id"] for d in leave_docs if d["durum"] != "yillik_izin"]
    doc = MonthlySchedule(yil=req.yil, ay=req.ay, gunler=req.gunler).model_dump()
    doc.update(istasyon_id=istasyon_id, yoksayilan_istekler=ignored)
    doc["assignments"] = [a.model_dump() for a in build_assignments_from_days(doc["gunler"])]
    leaves = await build_leaves_map(istasyon_id, ignored)
    carry = await get_carryover(req.yil, req.ay, istasyon_id)
    doc.update(gecis_kaynagi=carry["kaynak"], solve_time_ms=None)
    tinfo = await build_targets(req.yil, req.ay, personnel, leaves, istasyon_id=istasyon_id)
    settings = await _get_scheduler_settings(istasyon_id)
    options = dict(
        carryover_days=carry["gunler"],
        targets={k: t["normal_hedef"] for k, t in tinfo.items()},
        saglikci_max_nobet_araligi=int(settings["saglikci_max_nobet_araligi"]),
        max_gun_asiri=int(settings["max_gun_asiri"]),
    )
    return doc, personnel, leaves, options


def _draft_feedback(doc, personnel, leaves, options):
    violations = compute_violations(doc, personnel, leaves, **options)
    doc["ihlaller"] = [v["mesaj"] for v in violations if v["tur"] == "hard"]
    return {"schedule": doc, "violations": violations, "valid": not doc["ihlaller"]}


@router.post("/schedule/draft/validate")
async def validate_draft(req: DraftPayload, istasyon_id: str = Depends(current_station)):
    return _draft_feedback(*await _draft_context(req, istasyon_id))


@router.post("/schedule/draft/candidates")
async def draft_candidates(req: DraftCandidates, istasyon_id: str = Depends(current_station)):
    doc, personnel, leaves, options = await _draft_context(req, istasyon_id)
    if not any(day.tarih == req.tarih for day in req.gunler):
        raise HTTPException(422, "Gün önizlemede bulunamadı.")
    return {"adaylar": evaluate_manual_candidates(doc, req.tarih, req.slot, personnel, leaves, **options)}


@router.post("/schedule/draft/save")
async def save_draft(req: DraftSave, istasyon_id: str = Depends(current_station)):
    doc, personnel, leaves, options = await _draft_context(req, istasyon_id)
    feedback = _draft_feedback(doc, personnel, leaves, options)
    key = {"yil": req.yil, "ay": req.ay, "istasyon_id": istasyon_id}
    conflict = "Kayıt önizleme açıldıktan sonra değişti. Mevcut liste korunuyor."
    if req.baseline.exists:
        if not req.replace_existing:
            raise HTTPException(409, "Var olan listenin üzerine yazmak için onay gerekli.")
        original = await deps.db.schedules.find_one(key)
        if (not original or str(original["_id"]) != req.baseline.record_id
                or original.get("updated_at") != req.baseline.updated_at):
            raise HTTPException(409, conflict)
        doc["id"] = original.get("id") or doc["id"]
        doc["created_at"] = original.get("created_at") or doc["created_at"]
        result = await deps.db.schedules.update_one(
            {**key, "_id": original["_id"], "updated_at": req.baseline.updated_at}, {"$set": doc}
        )
        if not result.matched_count:
            raise HTTPException(409, conflict)
    else:
        # A unique station/year/month index also protects the concurrent first-save case.
        try:
            await deps.db.schedules.insert_one(dict(doc))
        except DuplicateKeyError:
            raise HTTPException(409, conflict) from None
    return {"success": True, **feedback}


@router.post("/schedule/manual")
async def manual_update(req: ManualUpdateRequest, istasyon_id: str = Depends(current_station)):
    """Tam manuel düzenleme özgürlüğü: nöbet kuralları atamayı ASLA engellemez.

    - Kimlik doğrulama ve istasyon izolasyonu korunur.
    - Yalnızca seçilen (tarih, slot) güncellenir; diğer sütunlar asla silinmez.
    - `assignments` tek doğruluk kaynağı olan `gunler` üzerinden yeniden üretilir.
    - Değişiklik sonrası tüm ay yeniden doğrulanır ve ihlalli taslaklar kaydedilebilir.
    """
    doc = await deps.db.schedules.find_one({"yil": req.yil, "ay": req.ay, "istasyon_id": istasyon_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Nöbet listesi bulunamadı")

    personnel = await get_active_personnel_list(istasyon_id)
    if req.personel_id is not None:
        selected = next((p for p in personnel if p["id"] == req.personel_id), None)
        if not selected:
            raise HTTPException(404, "Personel bulunamadı")

    updated = False
    for day in doc.get("gunler", []):
        if day["tarih"] == req.tarih:
            day[req.slot] = req.personel_id
            updated = True
            break

    if not updated:
        raise HTTPException(404, "Gün bulunamadı")

    # Tek doğruluk kaynağı: gunler -> assignments deterministik yeniden oluşturma
    doc["assignments"] = [a.model_dump() for a in build_assignments_from_days(doc["gunler"])]

    leaves = await build_leaves_map(istasyon_id, doc.get("yoksayilan_istekler"))
    carry = await get_carryover(req.yil, req.ay, istasyon_id)
    tinfo = await build_targets(req.yil, req.ay, personnel, leaves, istasyon_id=istasyon_id)
    targets = {k: t["normal_hedef"] for k, t in tinfo.items()}
    settings = await _get_scheduler_settings(istasyon_id)

    viols = compute_violations(
        doc,
        personnel,
        leaves,
        carryover_days=carry["gunler"],
        targets=targets,
        saglikci_max_nobet_araligi=int(settings["saglikci_max_nobet_araligi"]),
        max_gun_asiri=int(settings["max_gun_asiri"]),
    )
    hard_msgs = [v["mesaj"] for v in viols if v["tur"] == "hard"]
    doc["ihlaller"] = hard_msgs
    doc["updated_at"] = now_iso_helper()

    await deps.db.schedules.update_one(
        {"yil": req.yil, "ay": req.ay, "istasyon_id": istasyon_id},
        {"$set": doc},
    )
    return {
        "success": True,
        "valid": len(hard_msgs) == 0,
        "violations": viols,
        "schedule": doc,
    }


@router.get("/schedule/{yil}/{ay}/violations")
async def get_violations(yil: int, ay: int, istasyon_id: str = Depends(current_station)):
    doc = await deps.db.schedules.find_one({"yil": yil, "ay": ay, "istasyon_id": istasyon_id}, {"_id": 0})
    if not doc:
        return {"violations": []}
    personnel = await get_active_personnel_list(istasyon_id)
    leaves = await build_leaves_map(istasyon_id, doc.get("yoksayilan_istekler"))
    carry = await get_carryover(yil, ay, istasyon_id)
    tinfo = await build_targets(yil, ay, personnel, leaves, istasyon_id=istasyon_id)
    targets = {k: t["normal_hedef"] for k, t in tinfo.items()}
    settings = await _get_scheduler_settings(istasyon_id)
    return {
        "violations": compute_violations(
            doc,
            personnel,
            leaves,
            carryover_days=carry["gunler"],
            targets=targets,
            saglikci_max_nobet_araligi=int(settings["saglikci_max_nobet_araligi"]),
            max_gun_asiri=int(settings["max_gun_asiri"]),
        )
    }


@router.get("/schedule/{yil}/{ay}/personnel/{pid}/card")
async def personnel_card(yil: int, ay: int, pid: str, istasyon_id: str = Depends(current_station)):
    p, items, toplam = await personnel_card_data(yil, ay, pid, istasyon_id)
    return {
        "personel": p,
        "nobetler": items,
        "toplam_saat": toplam,
        "toplam_nobet": len(items),
        "mesaj": card_text(p, yil, ay, items, toplam),
    }


class CandidatesRequest(BaseModel):
    yil: int
    ay: int
    tarih: str
    slot: Literal["saglikci_1", "saglikci_2", "surucu_gunduz", "surucu_gece", "surucu_24"]


@router.post("/schedule/candidates")
async def slot_candidates(req: CandidatesRequest, istasyon_id: str = Depends(current_station)):
    """İstasyonun BÜTÜN aktif personellerini yeşil (uygun) / kırmızı (ihlal) ve saat bilgisiyle döndürür."""
    doc = await deps.db.schedules.find_one({"yil": req.yil, "ay": req.ay, "istasyon_id": istasyon_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Nöbet listesi bulunamadı")
    personnel = await get_active_personnel_list(istasyon_id)
    leaves = await build_leaves_map(istasyon_id, doc.get("yoksayilan_istekler"))
    carry = await get_carryover(req.yil, req.ay, istasyon_id)
    tinfo = await build_targets(req.yil, req.ay, personnel, leaves, istasyon_id=istasyon_id)
    targets = {k: t["normal_hedef"] for k, t in tinfo.items()}
    settings = await _get_scheduler_settings(istasyon_id)

    out = evaluate_manual_candidates(
        schedule_doc=doc,
        tarih=req.tarih,
        slot=req.slot,
        personnel=personnel,
        leaves=leaves,
        carryover_days=carry["gunler"],
        targets=targets,
        saglikci_max_nobet_araligi=int(settings["saglikci_max_nobet_araligi"]),
        max_gun_asiri=int(settings["max_gun_asiri"]),
    )
    return {"adaylar": out}


@router.get("/schedule/{yil}/{ay}/summary")
async def schedule_summary(yil: int, ay: int, istasyon_id: str = Depends(current_station)):
    doc = await deps.db.schedules.find_one({"yil": yil, "ay": ay, "istasyon_id": istasyon_id}, {"_id": 0})
    if not doc:
        return {"exists": False}
    personnel = await get_active_personnel_list(istasyon_id)
    leaves = await build_leaves_map(istasyon_id, doc.get("yoksayilan_istekler"))
    carry = await get_carryover(yil, ay, istasyon_id)
    tinfo = await build_targets(yil, ay, personnel, leaves, istasyon_id=istasyon_id)
    settings = await _get_scheduler_settings(istasyon_id)
    viol = compute_violations(
        doc,
        personnel,
        leaves,
        carryover_days=carry["gunler"],
        targets={k: t["normal_hedef"] for k, t in tinfo.items()},
        saglikci_max_nobet_araligi=int(settings["saglikci_max_nobet_araligi"]),
        max_gun_asiri=int(settings["max_gun_asiri"]),
    )
    empty = []
    for g in doc.get("gunler", []):
        if not g.get("saglikci_1"):
            empty.append({"tarih": g["tarih"], "slot": "saglikci_1", "label": "Paramedik"})
        if not g.get("saglikci_2"):
            empty.append({"tarih": g["tarih"], "slot": "saglikci_2", "label": "ATT"})
        if not g.get("surucu_24"):
            if not g.get("surucu_gunduz"):
                empty.append({"tarih": g["tarih"], "slot": "surucu_gunduz", "label": "Gündüz Sürücü (09-21)"})
            if not g.get("surucu_gece"):
                empty.append({"tarih": g["tarih"], "slot": "surucu_gece", "label": "Gece Sürücü (21-09)"})
    return {
        "exists": True,
        "gun_sayisi": len(doc.get("gunler", [])),
        "hard": [v for v in viol if v["tur"] == "hard"],
        "soft": [v for v in viol if v["tur"] == "soft"],
        "info": [v for v in viol if v["tur"] == "info"],
        "bos_gorevler": empty,
        "yoksayilan_istek_sayisi": len(doc.get("yoksayilan_istekler", [])),
        "solver_status": doc.get("solver_status"),
        "updated_at": doc.get("updated_at"),
    }


@router.get("/schedule/{yil}/{ay}/stats")
async def get_stats(yil: int, ay: int, istasyon_id: str = Depends(current_station)):
    doc = await deps.db.schedules.find_one({"yil": yil, "ay": ay, "istasyon_id": istasyon_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Liste yok")
    personnel = await get_active_personnel_list(istasyon_id)
    pmap = {p["id"]: p for p in personnel}
    holidays = {h["tarih"] for h in await get_holidays(yil, istasyon_id=istasyon_id)}
    leaves = await build_leaves_map(istasyon_id, doc.get("yoksayilan_istekler"))
    carry = await get_carryover(yil, ay, istasyon_id)
    tinfo = await build_targets(yil, ay, personnel, leaves, istasyon_id=istasyon_id)

    # Tek doğruluk kaynağı: gunler'den türet
    assignments = [a.model_dump() for a in build_assignments_from_days(doc.get("gunler", []))]

    stats = {}
    dates_24_by_pid: dict = defaultdict(list)
    for cday in carry.get("gunler", []):
        try:
            cd = date.fromisoformat(cday["tarih"])
        except (KeyError, ValueError, TypeError):
            continue
        for sl in SLOTS_ORDER:
            cpid = cday.get(sl)
            if cpid and SLOT_TO_TASK[sl] in TWENTY_FOUR_TASKS:
                dates_24_by_pid[cpid].append(cd)

    for pid, p in pmap.items():
        t = tinfo[pid]
        stats[pid] = {
            "personel_id": pid,
            "ad_soyad": p["ad_soyad"],
            "personel_turu": p["personel_turu"],
            "renk": p.get("renk", ""),
            "hedef_saat": t["normal_hedef"],
            "normal_hedef": t["normal_hedef"],
            "hafta_ici_gun": t["hafta_ici_gun"],
            "tatil_gun": t["tatil_gun"],
            "yarim_gun_tatil_gun": t.get("yarim_gun_tatil_gun", 0),
            "tatil_saat": t.get("tatil_saat", t["tatil_gun"] * 8),
            "izin_gun": t["izin_gun"],
            "izin_saat": t.get("izin_saat", t["izin_gun"] * 8),
            "yillik_izin_toplam_gun": t.get("yillik_izin_toplam_gun", 0),
            "fazla_mesai_secili": p.get("fazla_mesai", False),
            "nobet_1_15": 0,
            "nobet_16_son": 0,
            "nobet_hedef_1_15": p.get("nobet_hedef_1_15") if p["personel_turu"] == "surucu" else None,
            "nobet_hedef_16_son": p.get("nobet_hedef_16_son") if p["personel_turu"] == "surucu" else None,
            "toplam_saat": 0,
            "toplam_nobet": 0,
            "cumartesi": 0,
            "pazar": 0,
            "hafta_sonu": 0,
            "tatil": 0,
            "gunduz": 0,
            "gece": 0,
            "surucu_24": 0,
            "saglikci_24": 0,
            "gun_asiri": 0,
        }

    month_start = date(yil, ay, 1)
    _, dim = monthrange(yil, ay)
    month_end = date(yil, ay, dim)

    for a in assignments:
        pid = a["personel_id"]
        if pid not in stats:
            continue
        s = stats[pid]
        s["toplam_saat"] += a["saat"]
        s["toplam_nobet"] += 1
        d = date.fromisoformat(a["tarih"])
        if d.day <= 15:
            s["nobet_1_15"] += 1
        else:
            s["nobet_16_son"] += 1
        if a["tarih"] in holidays:
            s["tatil"] += 1
        if d.weekday() == 5:
            s["cumartesi"] += 1
            s["hafta_sonu"] += 1
        elif d.weekday() == 6:
            s["pazar"] += 1
            s["hafta_sonu"] += 1
        if a["gorev"] == "surucu_gunduz":
            s["gunduz"] += 1
        elif a["gorev"] == "surucu_gece":
            s["gece"] += 1
        elif a["gorev"] == "surucu_24":
            s["surucu_24"] += 1
            dates_24_by_pid[pid].append(d)
        elif a["gorev"] == "saglikci_24":
            s["saglikci_24"] += 1
            dates_24_by_pid[pid].append(d)

    for pid, s in stats.items():
        d24 = sorted(set(dates_24_by_pid.get(pid, [])))
        s["gun_asiri"] = sum(
            1 for a_d, b_d in zip(d24, d24[1:])
            if (b_d - a_d).days == 2 and month_start <= b_d <= month_end
        )
        s["fark"] = s["toplam_saat"] - s["hedef_saat"]
        s["gerceklesen"] = s["toplam_saat"]
        s["eksik_saat"] = max(0, s["normal_hedef"] - s["toplam_saat"])
        s["fazla_mesai"] = max(0, s["toplam_saat"] - s["normal_hedef"])

    return {"yil": yil, "ay": ay, "stats": list(stats.values())}


@router.get("/schedule/{yil}/{ay}/targets")
async def get_targets(yil: int, ay: int, istasyon_id: str = Depends(current_station)):
    personnel = await get_active_personnel_list(istasyon_id)
    leaves = await build_leaves_map(istasyon_id)
    tinfo = await build_targets(yil, ay, personnel, leaves, istasyon_id=istasyon_id)
    return {
        "yil": yil,
        "ay": ay,
        "targets": [{"personel_id": p["id"], "ad_soyad": p["ad_soyad"], **tinfo[p["id"]]} for p in personnel],
    }


# ------------- carryover -------------
@router.get("/carryover/{yil}/{ay}")
async def carryover_get(yil: int, ay: int, istasyon_id: str = Depends(current_station)):
    return await get_carryover(yil, ay, istasyon_id)


@router.put("/carryover/{yil}/{ay}")
async def carryover_set(yil: int, ay: int, data: CarryoverSet, istasyon_id: str = Depends(current_station)):
    gunler = [
        g.model_dump()
        for g in data.gunler
        if g.saglikci_1 or g.saglikci_2 or g.surucu_gunduz or g.surucu_gece or g.surucu_24
    ]
    await deps.db.carryover.update_one(
        {"yil": yil, "ay": ay, "istasyon_id": istasyon_id},
        {"$set": {"yil": yil, "ay": ay, "istasyon_id": istasyon_id, "gunler": gunler, "updated_at": now_iso_helper()}},
        upsert=True,
    )
    return await get_carryover(yil, ay, istasyon_id)


# ------------- templates -------------
@router.get("/templates", response_model=List[Template])
async def list_templates(istasyon_id: str = Depends(current_station)):
    return await deps.db.templates.find({"istasyon_id": istasyon_id}, {"_id": 0}).sort("created_at", -1).to_list(100)


@router.post("/templates", response_model=Template)
async def create_template(data: TemplateCreate, istasyon_id: str = Depends(current_station)):
    personnel = await get_active_personnel_list(istasyon_id)
    personel = [
        {"personel_id": p["id"], "ad_soyad": p["ad_soyad"], "aktif": p.get("aktif", True), "hedef_saat": p.get("hedef_saat", 180)}
        for p in personnel
    ]
    tercihler = []
    if data.kaynak_yil and data.kaynak_ay:
        prefix = f"{data.kaynak_yil:04d}-{data.kaynak_ay:02d}"
        docs = await deps.db.leaves.find(
            {"istasyon_id": istasyon_id, "durum": "nobet_istemiyor", "tarih": {"$regex": f"^{prefix}"}},
            {"_id": 0},
        ).to_list(10000)
        counter = {}
        for d in docs:
            key = (d["personel_id"], date.fromisoformat(d["tarih"]).weekday())
            counter[key] = counter.get(key, 0) + 1
        tercihler = [{"personel_id": k[0], "haftanin_gunu": k[1]} for k, v in counter.items() if v >= 2]
    obj = Template(ad=data.ad, aciklama=data.aciklama, personel=personel, tercihler=tercihler)
    doc = obj.model_dump()
    doc["istasyon_id"] = istasyon_id
    await deps.db.templates.insert_one(doc)
    return obj


@router.delete("/templates/{tid}")
async def delete_template(tid: str, istasyon_id: str = Depends(current_station)):
    res = await deps.db.templates.delete_one({"id": tid, "istasyon_id": istasyon_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Şablon bulunamadı")
    return {"deleted": True}


@router.post("/templates/{tid}/apply")
async def apply_template(tid: str, data: TemplateApply, istasyon_id: str = Depends(current_station)):
    tpl = await deps.db.templates.find_one({"id": tid, "istasyon_id": istasyon_id}, {"_id": 0})
    if not tpl:
        raise HTTPException(404, "Şablon bulunamadı")
    updated = 0
    for tp in tpl.get("personel", []):
        res = await deps.db.personnel.update_one(
            {"id": tp["personel_id"], "istasyon_id": istasyon_id},
            {"$set": {"aktif": tp["aktif"], "hedef_saat": tp["hedef_saat"]}},
        )
        updated += res.matched_count
    _, dim = monthrange(data.yil, data.ay)
    added = 0
    for pref in tpl.get("tercihler", []):
        for dnum in range(1, dim + 1):
            d = date(data.yil, data.ay, dnum)
            if d.weekday() != pref["haftanin_gunu"]:
                continue
            exists = await deps.db.leaves.find_one(
                {"istasyon_id": istasyon_id, "personel_id": pref["personel_id"], "tarih": d.isoformat()}
            )
            if exists:
                continue
            await deps.db.leaves.insert_one(
                LeaveRequest(
                    istasyon_id=istasyon_id,
                    personel_id=pref["personel_id"],
                    tarih=d.isoformat(),
                    durum="nobet_istemiyor",
                ).model_dump()
            )
            added += 1
    return {"success": True, "personel_guncellendi": updated, "tercih_eklendi": added}
