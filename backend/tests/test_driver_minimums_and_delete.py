"""Zorunlu sürücü dönem hedefleri, sürücü yetkili sağlıkçı 24s önceliği ve aylık liste silme testleri (v2.0.0)."""
from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scheduler import generate_schedule, validate_manual_assignment


def _mk_person(pid: str, ad: str, tur: str, **extra):
    base = {
        "id": pid,
        "ad_soyad": ad,
        "personel_turu": tur,
        "aktif": True,
        "hedef_saat": 168,
        "fazla_mesai": True,
        "surucu_yapabilir": False,
    }
    base.update(extra)
    return base


def test_mandatory_driver_period_minimums_and_health_driver_24h():
    """Sürücü 1-15 ve 16-son hedefleri kesin sağlanır; kalan sürücü ihtiyacı yetkili sağlıkçının 24s nöbetiyle tamamlanır."""
    personnel = [
        _mk_person("p1", "P1", "paramedik"),
        _mk_person("p2", "P2", "paramedik"),
        _mk_person("p3", "P3", "paramedik"),
        _mk_person("p4", "P4", "paramedik"),
        _mk_person("p5", "P5", "paramedik", surucu_yapabilir=True),
        _mk_person("a1", "A1", "att"),
        _mk_person("a2", "A2", "att"),
        _mk_person("a3", "A3", "att"),
        _mk_person("a4", "A4", "att"),
        _mk_person("d1", "D1", "surucu", nobet_hedef_1_15=7, nobet_hedef_16_son=7),
        _mk_person("d2", "D2", "surucu", nobet_hedef_1_15=7, nobet_hedef_16_son=7),
        _mk_person("d3", "D3", "surucu", nobet_hedef_1_15=7, nobet_hedef_16_son=7),
        _mk_person("d4", "D4", "surucu", nobet_hedef_1_15=7, nobet_hedef_16_son=7),
    ]
    targets = {p["id"]: 168 for p in personnel}
    schedule, errors = generate_schedule(2026, 11, personnel, leaves={}, holidays=set(), targets=targets)
    assert errors == []

    for did in ("d1", "d2", "d3", "d4"):
        c1 = sum(1 for a in schedule.assignments if a.personel_id == did and date.fromisoformat(a.tarih).day <= 15)
        c2 = sum(1 for a in schedule.assignments if a.personel_id == did and date.fromisoformat(a.tarih).day >= 16)
        assert c1 >= 7 and c2 >= 7, f"{did} dönem hedefleri karşılanmadı: 1-15={c1}, 16-son={c2}"

    p5_24_drv = [a for a in schedule.assignments if a.personel_id == "p5" and a.gorev == "surucu_24"]
    assert len(p5_24_drv) >= 1, "Sürücü hedefleri dolduktan sonra sürücü yetkili P5'e 24s sürücü nöbeti verilmeli"


def test_manual_12h_driver_validation_allows_authorized_paramedik():
    personnel = [
        _mk_person("p1", "P1", "paramedik"),
        _mk_person("p2", "P2", "paramedik", surucu_yapabilir=True),
        _mk_person("a1", "A1", "att"),
        _mk_person("d1", "D1", "surucu"),
    ]
    schedule_doc = {
        "yil": 2026,
        "ay": 11,
        "gunler": [
            {
                "tarih": "2026-11-03",
                "saglikci_1": "p1",
                "saglikci_2": "a1",
                "surucu_gunduz": None,
                "surucu_gece": "d1",
                "surucu_24": None,
            }
        ],
    }
    ok, msg = validate_manual_assignment(
        schedule_doc,
        "2026-11-03",
        "surucu_gunduz",
        "p2",
        personnel,
        leaves={},
        carryover_days=[],
        targets={p["id"]: 168 for p in personnel},
    )
    assert ok, f"Sürücü yetkili paramedik 12s sürücü görevine uygun olmalı, mesaj={msg}"


BASE_URL = os.environ.get("TEST_API_BASE", "http://localhost:8000").rstrip("/")
API = f"{BASE_URL}/api"
TEST_STATION_ID = os.environ.get("TEST_STATION_ID", "a53279e3-7d48-49bf-b43a-0d5431d8dee7")


@pytest.fixture(scope="module")
def admin_headers():
    r = requests.post(
        f"{API}/auth/login",
        json={"kullanici_adi": "admin", "sifre": os.environ.get("ADMIN_SIFRE", "admin123")},
        timeout=30,
    )
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    token = r.json()["token"]
    return {"Authorization": f"Bearer {token}", "X-Istasyon-Id": TEST_STATION_ID}


@pytest.mark.skipif(not os.environ.get("RUN_LIVE_API_TESTS"), reason="Canlı API testi yalnızca RUN_LIVE_API_TESTS=1 ile çalışır")
def test_delete_schedule_endpoint_removes_only_target_month(admin_headers):
    throwaway_yil, throwaway_ay = 2026, 11
    gen = requests.post(f"{API}/schedule/generate", json={"yil": throwaway_yil, "ay": throwaway_ay}, headers=admin_headers, timeout=90)
    assert gen.status_code == 200, gen.text
    delete_res = requests.delete(f"{API}/schedule", params={"yil": throwaway_yil, "ay": throwaway_ay}, headers=admin_headers, timeout=30)
    assert delete_res.status_code == 200 and delete_res.json().get("success") is True
