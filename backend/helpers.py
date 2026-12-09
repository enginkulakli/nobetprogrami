"""Shared scheduling/data helpers used across routers."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException

import deps
from holidays import official_holidays
from models import now_iso as now_iso_helper
from scheduler import (
    DEFAULT_MAX_GUN_ASIRI,
    DEFAULT_SAGLIKCI_MAX_GAP,
    SLOT_LABELS,
    build_assignments_from_days,
    compute_normal_target,
    default_color_for_index,
    normalize_hex_color,
)

GUNLER_TR = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cts", "Paz"]
MONTHS_TR = [
    "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
]


def ensure_person_display_color(person: dict, index: int = 0) -> dict:
    """Personellere otomatik renk ATANMAZ. Yalnızca kullanıcının kaydettiği geçerli HEX rengi korur."""
    color = normalize_hex_color(person.get("renk"))
    return {**person, "renk": color or ""}


async def get_active_personnel_list(istasyon_id: str) -> List[dict]:
    people = await deps.db.personnel.find({"istasyon_id": istasyon_id}, {"_id": 0}).to_list(1000)
    return [ensure_person_display_color(p, idx) for idx, p in enumerate(people)]


async def build_leaves_map(istasyon_id: str, ignore_ids: Optional[List[str]] = None) -> dict:
    ignore = set(ignore_ids or [])
    leaves: dict = {}
    async for d in deps.db.leaves.find({"istasyon_id": istasyon_id}, {"_id": 0}):
        if d.get("id") in ignore:
            continue
        pid = d["personel_id"]
        leaves.setdefault(pid, {})[d["tarih"]] = d["durum"]
    return leaves


async def get_holidays(yil: int, istasyon_id: Optional[str] = None) -> List[dict]:
    """Resmi tatiller + istasyona özel (ve geriye dönük global) özel tatilleri döndürür."""
    out = official_holidays(yil)
    q: dict = {"tarih": {"$regex": f"^{yil:04d}"}}
    if istasyon_id is not None:
        q["$or"] = [
            {"istasyon_id": istasyon_id},
            {"istasyon_id": None},
            {"istasyon_id": {"$exists": False}},
        ]
    custom = await deps.db.holidays.find(q, {"_id": 0}).to_list(1000)
    out += [
        {
            "tarih": c["tarih"],
            "ad": c["ad"],
            "kaynak": "ozel",
            "id": c["id"],
            "istasyon_id": c.get("istasyon_id"),
            "yarim_gun": bool(c.get("yarim_gun", False)),
            "saat": 4 if c.get("yarim_gun") else int(c.get("saat", 8)),
        }
        for c in custom
    ]
    return sorted(out, key=lambda h: (h["tarih"], h["kaynak"] != "resmi"))


async def build_targets(
    yil: int,
    ay: int,
    personnel: List[dict],
    leaves: dict,
    istasyon_id: Optional[str] = None,
) -> dict:
    holidays_map: Dict[str, int] = {}
    for h in await get_holidays(yil, istasyon_id=istasyon_id):
        hrs = 4 if h.get("yarim_gun") else int(h.get("saat", 8))
        # Aynı günde hem tam hem yarım gün varsa 8 saat baskındır (mükerrer düşüm yok)
        holidays_map[h["tarih"]] = max(holidays_map.get(h["tarih"], 0), hrs)
    return {p["id"]: compute_normal_target(yil, ay, p["id"], leaves, holidays_map) for p in personnel}


def prev_month(yil: int, ay: int):
    return (yil - 1, 12) if ay == 1 else (yil, ay - 1)


async def get_carryover(yil: int, ay: int, istasyon_id: str, max_days: int = 7) -> dict:
    """Önceki ayın son günlerini (ay geçişi dinlenme, ardışık 12s, gün aşırı ve maks aralık için) yükler."""
    py, pm = prev_month(yil, ay)
    prev = await deps.db.schedules.find_one({"yil": py, "ay": pm, "istasyon_id": istasyon_id}, {"_id": 0})
    if prev and prev.get("gunler"):
        return {
            "kaynak": "onceki_liste",
            "gunler": prev["gunler"][-max_days:],
            "onceki_yil": py,
            "onceki_ay": pm,
        }
    manual = await deps.db.carryover.find_one({"yil": yil, "ay": ay, "istasyon_id": istasyon_id}, {"_id": 0})
    if manual and manual.get("gunler"):
        return {
            "kaynak": "manuel",
            "gunler": manual["gunler"],
            "onceki_yil": py,
            "onceki_ay": pm,
        }
    return {"kaynak": "yok", "gunler": [], "onceki_yil": py, "onceki_ay": pm}


def _conflict_dates(errors: List[str]) -> set:
    out = set()
    for e in errors:
        try:
            d = date.fromisoformat(e[:10])
        except ValueError:
            continue
        for off in (-1, 0, 1):
            out.add((d + timedelta(days=off)).isoformat())
    return out


async def find_conflicts(errors: List[str], ignored: List[str], pmap: dict, istasyon_id: str) -> List[dict]:
    """Sorunlu günler civarındaki esnetilebilir tercihleri listeler (yıllık izin ayrı işaretlenir)."""
    dates = _conflict_dates(errors)
    if not dates:
        return []
    docs = await deps.db.leaves.find(
        {"istasyon_id": istasyon_id, "tarih": {"$in": sorted(dates)}},
        {"_id": 0},
    ).to_list(1000)
    out = []
    for d in docs:
        if d["id"] in ignored or d["personel_id"] not in pmap:
            continue
        out.append({**d, "ad_soyad": pmap[d["personel_id"]]["ad_soyad"]})
    out.sort(key=lambda x: (x["tarih"], x["durum"] != "nobet_istemiyor"))
    return out


def fmt_task_label(task: str, slot: Optional[str] = None) -> str:
    if slot and slot in SLOT_LABELS:
        return SLOT_LABELS[slot]
    return {
        "saglikci_24": "24 Saat Sağlık Nöbeti (09:00-09:00)",
        "surucu_gunduz": "Gündüz Sürücü (09:00-21:00)",
        "surucu_gece": "Gece Sürücü (21:00-09:00)",
        "surucu_24": "24 Saat Sürücü (09:00-09:00)",
    }.get(task, task)


async def personnel_card_data(
    yil: int,
    ay: int,
    pid: str,
    istasyon_id: str,
    schedule_doc: Optional[dict] = None,
    personnel_map: Optional[Dict[str, dict]] = None,
    holidays_map: Optional[Dict[str, str]] = None,
):
    doc = schedule_doc or await deps.db.schedules.find_one(
        {"yil": yil, "ay": ay, "istasyon_id": istasyon_id}, {"_id": 0}
    )
    if not doc:
        raise HTTPException(404, "Liste yok")
    p = (personnel_map or {}).get(pid) or await deps.db.personnel.find_one(
        {"id": pid, "istasyon_id": istasyon_id}, {"_id": 0}
    )
    if not p:
        raise HTTPException(404, "Personel bulunamadı")
    holidays = holidays_map if holidays_map is not None else {
        h["tarih"]: h["ad"] for h in await get_holidays(yil, istasyon_id=istasyon_id)
    }
    # Tek doğruluk kaynağı: gunler üzerinden türet
    assignments = [a.model_dump() for a in build_assignments_from_days(doc.get("gunler", []))]
    items = []
    for a in sorted(assignments, key=lambda x: (x["tarih"], x["baslangic"])):
        if a["personel_id"] != pid:
            continue
        d = date.fromisoformat(a["tarih"])
        items.append({
            "tarih": a["tarih"],
            "gun": GUNLER_TR[d.weekday()],
            "gorev": fmt_task_label(a["gorev"], a.get("slot")),
            "saat_araligi": f"{a['baslangic']}-{a['bitis']}",
            "saat": a["saat"],
            "tatil": holidays.get(a["tarih"]),
            "hafta_sonu": d.weekday() >= 5,
        })
    toplam = sum(i["saat"] for i in items)
    return p, items, toplam


def card_text(p: dict, yil: int, ay: int, items: List[dict], toplam: int) -> str:
    lines = [f"🚑 112 Nöbet Listesi — {MONTHS_TR[ay - 1]} {yil}", f"👤 {p['ad_soyad']}", ""]
    for i in items:
        d = date.fromisoformat(i["tarih"])
        extra = f" 🏖 {i['tatil']}" if i["tatil"] else ""
        lines.append(f"• {d.day:02d} {MONTHS_TR[ay - 1][:3]} {i['gun']} — {i['gorev']} ({i['saat_araligi']}){extra}")
    lines += ["", f"Toplam: {len(items)} nöbet / {toplam} saat"]
    return "\n".join(lines)
