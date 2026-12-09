"""Sabit 09:00 vardiya tanımları, rol yardımcıları, tek doğruluk kaynağı ve renk araçları."""
from __future__ import annotations

import colorsys
from calendar import monthrange
from datetime import date
from typing import Dict, List, Optional, Tuple

from models import Assignment, ShiftDay

# Sütun sıralaması (soldan sağa): Paramedik, ATT, Gündüz sürücü, Gece sürücü, 24 saat sürücü
SLOTS_ORDER = (
    "saglikci_1",
    "saglikci_2",
    "surucu_gunduz",
    "surucu_gece",
    "surucu_24",
)

SLOT_LABELS = {
    "saglikci_1": "Paramedik",
    "saglikci_2": "ATT",
    "surucu_gunduz": "Gündüz Sürücü (09:00-21:00)",
    "surucu_gece": "Gece Sürücü (21:00-09:00)",
    "surucu_24": "24 Saat Sürücü (09:00-09:00)",
}

SLOT_TO_TASK = {
    "saglikci_1": "saglikci_24",
    "saglikci_2": "saglikci_24",
    "surucu_gunduz": "surucu_gunduz",
    "surucu_gece": "surucu_gece",
    "surucu_24": "surucu_24",
}

# Sabit 09:00 başlangıçlı vardiya tanımları (istisnasız)
TASKS = {
    "saglikci_24":   {"start": "09:00", "end": "09:00", "hours": 24, "start_offset_h": 9,  "end_offset_h": 33},
    "surucu_24":     {"start": "09:00", "end": "09:00", "hours": 24, "start_offset_h": 9,  "end_offset_h": 33},
    "surucu_gunduz": {"start": "09:00", "end": "21:00", "hours": 12, "start_offset_h": 9,  "end_offset_h": 21},
    "surucu_gece":   {"start": "21:00", "end": "09:00", "hours": 12, "start_offset_h": 21, "end_offset_h": 33},
}

DRIVER_TASKS = {"surucu_gunduz", "surucu_gece", "surucu_24"}
DRIVER_SLOTS = {"surucu_gunduz", "surucu_gece", "surucu_24"}
TWENTY_FOUR_TASKS = {"saglikci_24", "surucu_24"}
TWELVE_TASKS = {"surucu_gunduz", "surucu_gece"}
HEALTH_ROLES = {"paramedik", "att", "saglikci", "saglikci_surucu"}
PERIOD_LABELS = {1: "1-15", 2: "16-son"}

DEFAULT_SAGLIKCI_MAX_GAP = 4
DEFAULT_MAX_GUN_ASIRI = 3


def iter_days(yil: int, ay: int) -> List[date]:
    _, days_in_month = monthrange(yil, ay)
    return [date(yil, ay, d) for d in range(1, days_in_month + 1)]


def task_time_window(d: date, task: str) -> Tuple[int, int]:
    """Vardiyanın gerçek saat başlangıç/bitiş değerini (ordinal*24 + saat) döndürür."""
    t = TASKS.get(task)
    if not t:
        raise ValueError(f"Bilinmeyen görev türü: {task}")
    base = d.toordinal() * 24
    return base + t["start_offset_h"], base + t["end_offset_h"]


def is_health_role(person: dict) -> bool:
    return person.get("personel_turu") in HEALTH_ROLES


def is_driver_eligible(person: dict) -> bool:
    """Sürücü kadrosu veya sürücü yetkisi işaretli Paramedik/ATT (veya eski saglikci_surucu)."""
    tur = person.get("personel_turu")
    return tur in ("surucu", "saglikci_surucu") or (
        tur in ("paramedik", "att") and bool(person.get("surucu_yapabilir", False))
    )


def is_health_driver(person: dict) -> bool:
    """Sürücü yetkili sağlık personeli (Paramedik/ATT + surucu_yapabilir, veya eski saglikci_surucu)."""
    tur = person.get("personel_turu")
    return tur == "saglikci_surucu" or (
        tur in ("paramedik", "att") and bool(person.get("surucu_yapabilir", False))
    )


def build_assignments_from_days(gunler: List[dict | ShiftDay]) -> List[Assignment]:
    """Tek doğruluk kaynağı olan `gunler` listesinden `assignments` dizisini deterministik üretir."""
    out: List[Assignment] = []
    for day in gunler:
        if isinstance(day, ShiftDay):
            day_dict = day.model_dump()
        else:
            day_dict = day
        tarih = day_dict["tarih"]
        for slot in SLOTS_ORDER:
            pid = day_dict.get(slot)
            if not pid:
                continue
            task = SLOT_TO_TASK[slot]
            t = TASKS[task]
            out.append(
                Assignment(
                    tarih=tarih,
                    personel_id=pid,
                    gorev=task,
                    slot=slot,
                    baslangic=t["start"],
                    bitis=t["end"],
                    saat=t["hours"],
                )
            )
    return out


def default_color_for_index(index: int) -> str:
    """Okunabilir, birbirinden ayrışan varsayılan HEX renk üretir."""
    hue = (index * 0.618033988749895) % 1.0
    red, green, blue = colorsys.hsv_to_rgb(hue, 0.55, 0.85)
    return "#{:02X}{:02X}{:02X}".format(round(red * 255), round(green * 255), round(blue * 255))


def normalize_hex_color(color: Optional[str]) -> Optional[str]:
    if not isinstance(color, str):
        return None
    c = color.strip()
    if len(c) == 7 and c.startswith("#"):
        try:
            int(c[1:], 16)
            return c.upper()
        except ValueError:
            return None
    return None


def contrast_text_color(hex_color: Optional[str]) -> str:
    """Arka plan rengine göre WCAG uyumlu okunabilir yazı rengi (#111827 veya #FFFFFF) döndürür."""
    norm = normalize_hex_color(hex_color)
    if not norm:
        return "#111827"
    r = int(norm[1:3], 16)
    g = int(norm[3:5], 16)
    b = int(norm[5:7], 16)
    # Perceived luminance (YIQ)
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    return "#111827" if luminance > 0.58 else "#FFFFFF"
