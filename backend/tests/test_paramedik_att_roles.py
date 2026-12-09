"""Paramedik, ATT ve Sürücü rol ayrımı + sürücü yetkili sağlık personeli birim testleri (v2.0.0 CP-SAT)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scheduler import generate_schedule


def _person(pid, role, surucu_yapabilir=False):
    return {
        "id": pid,
        "ad_soyad": pid,
        "personel_turu": role,
        "aktif": True,
        "hedef_saat": 168,
        "fazla_mesai": True,
        "surucu_yapabilir": surucu_yapabilir,
        "nobet_hedef_1_15": None,
        "nobet_hedef_16_son": None,
    }


def test_each_day_has_paramedic_att_and_driver_from_driver_pool():
    """Standart kadroda her gün 1 Paramedik, 1 ATT ve sürücü kadrosu atanır; yetkisiz sağlıkçı sürücü olamaz."""
    personnel = (
        [_person(f"p{i}", "paramedik", surucu_yapabilir=False) for i in range(1, 5)]
        + [_person(f"a{i}", "att", surucu_yapabilir=False) for i in range(1, 5)]
        + [_person(f"d{i}", "surucu") for i in range(1, 5)]
    )
    schedule, errors = generate_schedule(
        2026,
        2,
        personnel,
        leaves={},
        targets={p["id"]: 160 for p in personnel},
        saglikci_max_nobet_araligi=4,
    )
    roles = {p["id"]: p["personel_turu"] for p in personnel}

    assert errors == []
    assert len(schedule.gunler) == 28
    for day in schedule.gunler:
        assert day.saglikci_1 is not None
        assert day.saglikci_2 is not None
        assert roles[day.saglikci_1] == "paramedik"
        assert roles[day.saglikci_2] == "att"
        driver_ids = [day.surucu_24] if day.surucu_24 else [day.surucu_gunduz, day.surucu_gece]
        assert all(pid is not None and roles[pid] == "surucu" for pid in driver_ids)
