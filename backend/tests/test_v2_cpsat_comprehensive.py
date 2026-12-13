"""Kapsamlı v2.0.0 CP-SAT, Yıllık İzin, Manuel Düzenleme, Renk, Export ve Güvenlik Test Paketi.

Bölüm 20'de tanımlanan tüm 56 senaryoyu sentetik verilerle ve bellek içi MongoDB (mongomock-motor)
üzerinden üretim veritabanına dokunmadan doğrular.
"""
from __future__ import annotations

import io
import os
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("JWT_SECRET", "test-only-strong-secret-key-for-v2-automated-suite-32chars")
os.environ.setdefault("ADMIN_KULLANICI_ADI", "admin")
os.environ.setdefault("ADMIN_SIFRE", "AdminStrong123!")

import deps
import holidays as holidays_mod
import server
from engine.constants import (
    SLOTS_ORDER,
    TASKS,
    build_assignments_from_days,
    contrast_text_color,
    task_time_window,
)
from engine.leave_rules import (
    block_calendar_days,
    compute_normal_target,
    derive_leave_constraints,
    extract_annual_leave_blocks,
)
from engine.validator import compute_violations, evaluate_manual_candidates, validate_schedule
from scheduler import solve_monthly_schedule


def _p(pid, role, fazla=True, surucu_yapabilir=False, h1=None, h2=None, renk="#2563EB", legacy_pref="yok"):
    return {
        "id": pid,
        "ad_soyad": f"Personel {pid}",
        "personel_turu": role,
        "aktif": True,
        "hedef_saat": 168,
        "fazla_mesai": fazla,
        "surucu_yapabilir": surucu_yapabilir,
        "surucu_tercihi": legacy_pref,
        "nobet_hedef_1_15": h1,
        "nobet_hedef_16_son": h2,
        "renk": renk,
    }


def _std_staff(np=4, na=4, nd=4, fazla=True, health_driver_ids=()):
    out = []
    for i in range(1, np + 1):
        pid = f"P{i}"
        out.append(_p(pid, "paramedik", fazla=fazla, surucu_yapabilir=(pid in health_driver_ids), renk="#2563EB"))
    for i in range(1, na + 1):
        pid = f"A{i}"
        out.append(_p(pid, "att", fazla=fazla, surucu_yapabilir=(pid in health_driver_ids), renk="#16A34A"))
    for i in range(1, nd + 1):
        pid = f"D{i}"
        out.append(_p(pid, "surucu", fazla=fazla, renk="#EA580C"))
    return out


def _targets(yil, ay, staff, leaves, hols):
    return {p["id"]: compute_normal_target(yil, ay, p["id"], leaves, hols)["normal_hedef"] for p in staff}


def _hours_by_pid(schedule):
    c = Counter()
    for a in schedule.assignments:
        c[a.personel_id] += a.saat
    return c


def _gun_asiri_count(schedule, yil, ay, carryover=None):
    ms = date(yil, ay, 1)
    me = date.fromisoformat(schedule.gunler[-1].tarih)
    by_pid = {}
    for cd in carryover or []:
        d = date.fromisoformat(cd["tarih"])
        for sl in ("saglikci_1", "saglikci_2", "surucu_24"):
            pid = cd.get(sl)
            if pid:
                by_pid.setdefault(pid, set()).add(d)
    for a in schedule.assignments:
        if a.gorev in ("saglikci_24", "surucu_24"):
            by_pid.setdefault(a.personel_id, set()).add(date.fromisoformat(a.tarih))
    out = {}
    for pid, ds in by_pid.items():
        ordered = sorted(ds)
        out[pid] = sum(1 for a, b in zip(ordered, ordered[1:]) if (b - a).days == 2 and ms <= b <= me)
    return out


# ==============================================================================
# 1. NÖBET SAATLERİ VE EKİP YAPISI (Senaryo 1, 14, 19, 20, 30, 31, 48, 49, 50)
# ==============================================================================

def test_01_fixed_0900_shift_hours_and_seamless_driver_coverage():
    """Tüm vardiyalar 09:00 başlangıçlı ve 12s/24s arası kesintisiz 24 saat kapsam sağlar."""
    assert TASKS["saglikci_24"]["start"] == "09:00" and TASKS["saglikci_24"]["end"] == "09:00"
    assert TASKS["surucu_24"]["start"] == "09:00" and TASKS["surucu_24"]["end"] == "09:00"
    assert TASKS["surucu_gunduz"]["start"] == "09:00" and TASKS["surucu_gunduz"]["end"] == "21:00"
    assert TASKS["surucu_gece"]["start"] == "21:00" and TASKS["surucu_gece"]["end"] == "09:00"

    d1, d2 = date(2026, 10, 1), date(2026, 10, 2)
    # 24s sürücü bitiş == ertesi gün gündüz sürücü başlangıç (0 saat boşluk!)
    assert task_time_window(d1, "surucu_24")[1] == task_time_window(d2, "surucu_gunduz")[0]
    # Gece sürücü bitiş == ertesi gün 24s sürücü başlangıç (0 saat boşluk!)
    assert task_time_window(d1, "surucu_gece")[1] == task_time_window(d2, "surucu_24")[0]
    # Gündüz sürücü bitiş == aynı gün gece sürücü başlangıç (0 saat boşluk!)
    assert task_time_window(d1, "surucu_gunduz")[1] == task_time_window(d1, "surucu_gece")[0]
    assert SLOTS_ORDER == ("saglikci_1", "saglikci_2", "surucu_gunduz", "surucu_gece", "surucu_24")


def test_02_normal_staff_crew_structure_and_no_duplicate_roles():
    """Senaryo 1, 30, 31, 49, 50: Normal kadroda her gün 1 Paramedik + 1 ATT + kesintisiz sürücü."""
    staff = _std_staff(4, 4, 4)
    hols = {h["tarih"] for h in holidays_mod.official_holidays(2026)}
    targets = _targets(2026, 10, staff, {}, hols)
    res = solve_monthly_schedule(2026, 10, staff, {}, holidays=hols, targets=targets)

    assert res.status in ("optimal", "feasible")
    assert res.validation["valid"] is True
    assert res.errors == []
    assert len(res.schedule.gunler) == 31

    rmap = {p["id"]: p["personel_turu"] for p in staff}
    for g in res.schedule.gunler:
        assert rmap[g.saglikci_1] == "paramedik"
        assert rmap[g.saglikci_2] == "att"
        assert g.saglikci_1 != g.saglikci_2
        if g.surucu_24:
            # 24s sürücü varken 12s hücreleri boş kalmalı ve eksik sayılmamalı
            assert g.surucu_gunduz is None and g.surucu_gece is None
        else:
            assert g.surucu_gunduz is not None and g.surucu_gece is not None
            assert g.surucu_gunduz != g.surucu_gece
            assert g.surucu_24 is None

    # Kullanılmayan alternatif sürücü hücreleri eksik nöbet veya ihlal sayılmamalı
    viols = compute_violations(res.schedule.model_dump(), staff, {}, targets=targets)
    assert [v for v in viols if v["tur"] == "hard"] == []


# ==============================================================================
# 2. YILLIK İZİN KURALLARI (Senaryo 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15)
# ==============================================================================

def test_03_exact_jan_5_to_15_annual_leave_example_11_days_and_hours():
    """Bölüm 6.4 kesin örneği: 5–15 Ocak = 11 gün, 1 Ocak zorunlu, 2-4 boş, 16 Ocak zorunlu, doğru mesai düşümü."""
    leave_dates = [date(2026, 1, d) for d in range(5, 16)]
    blocks = extract_annual_leave_blocks(leave_dates)
    assert blocks == [(date(2026, 1, 5), date(2026, 1, 15))]
    assert block_calendar_days(*blocks[0]) == 11  # Bitiş - Başlangıç + 1 = 15 - 5 + 1 = 11

    lc = derive_leave_constraints(leave_dates, date(2026, 1, 1), date(2026, 1, 31), "P1")
    assert lc.mandatory_pre_days == {date(2026, 1, 1)}
    assert lc.pre_empty_days == {date(2026, 1, 2), date(2026, 1, 3), date(2026, 1, 4)}
    assert lc.leave_days == set(leave_dates)
    assert lc.mandatory_post_days == {date(2026, 1, 16)}

    # Mesai hesabı: 2026 Ocak'ta 22 hafta içi gün, 1 Ocak resmi tatil (Perşembe) -> normal=21*8=168s.
    # 5-15 Ocak arasında hafta içi günler: 5,6,7,8,9, 12,13,14,15 = 9 gün (10-11 hafta sonu düşülmez!).
    # 2,3,4 Ocak (3 boş gün) yıllık izin değildir, düşülmez!
    # Yeni zorunlu mesai = (22 - 1 - 9) * 8 = 96 saat.
    leaves = {"P1": {d.isoformat(): "yillik_izin" for d in leave_dates}}
    hols = {h["tarih"] for h in holidays_mod.official_holidays(2026)}
    t = compute_normal_target(2026, 1, "P1", leaves, hols)
    assert t["yillik_izin_toplam_gun"] == 11
    assert t["izin_gun"] == 9
    assert t["tatil_gun"] == 1
    assert t["normal_hedef"] == 96

    # CP-SAT gerçek çözümünde 1 Ocak zorunlu, 2-15 boş, 16 Ocak zorunlu doğrula
    staff = _std_staff(4, 4, 4)
    targets = _targets(2026, 1, staff, leaves, hols)
    res = solve_monthly_schedule(2026, 1, staff, leaves, holidays=hols, targets=targets)
    assert res.status in ("optimal", "feasible") and res.validation["valid"]
    p1_dates = {a.tarih for a in res.schedule.assignments if a.personel_id == "P1"}
    assert "2026-01-01" in p1_dates
    for d in range(2, 16):
        assert f"2026-01-{d:02d}" not in p1_dates
    assert "2026-01-16" in p1_dates


def test_04_annual_leave_official_holiday_no_double_deduction_and_multi_month_year_boundary():
    """Senaryo 11, 12, 13, 14, 15: Resmi tatil + yıllık izin mükerrer düşülmez; ay/yıl geçişinde kurallar uygulanır."""
    # 28 Aralık 2026 - 4 Ocak 2027 arası yıllık izin (1 Ocak 2027 resmi tatil — mükerrer düşülmemeli!)
    leave_dates = [
        date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30), date(2026, 12, 31),
        date(2027, 1, 1), date(2027, 1, 2), date(2027, 1, 3), date(2027, 1, 4),
    ]
    leaves = {"P1": {d.isoformat(): "yillik_izin" for d in leave_dates}}
    hols_2026 = {h["tarih"] for h in holidays_mod.official_holidays(2026)}
    hols_2027 = {h["tarih"] for h in holidays_mod.official_holidays(2027)}

    # Aralık 2026: 28-31 Aralık = 4 hafta içi izin günü (Pzt-Per), 24 Aralık zorunlu, 25-27 Aralık 3 boş gün
    t_dec = compute_normal_target(2026, 12, "P1", leaves, hols_2026)
    assert t_dec["yillik_izin_toplam_gun"] == 4
    assert t_dec["izin_gun"] == 4
    lc_dec = derive_leave_constraints(leave_dates, date(2026, 12, 1), date(2026, 12, 31), "P1")
    assert lc_dec.mandatory_pre_days == {date(2026, 12, 24)}
    assert lc_dec.pre_empty_days == {date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 27)}

    # Ocak 2027: 1 Ocak Cuma (RESMİ TATİL!), 2-3 Ocak Cts-Paz, 4 Ocak Pzt -> yalnızca 1 hafta içi non-holiday izin günü!
    t_jan = compute_normal_target(2027, 1, "P1", leaves, hols_2027)
    assert t_jan["yillik_izin_toplam_gun"] == 4
    assert t_jan["tatil_gun"] == 1
    assert t_jan["izin_gun"] == 1  # 1 Ocak mükerrer düşülmedi, 2-3 Ocak hafta sonu düşülmedi!
    assert t_jan["normal_hedef"] == (t_jan["hafta_ici_gun"] - 1 - 1) * 8

    # Gerçek Aralık 2026 -> Ocak 2027 yıl geçişi çözümü
    staff = _std_staff(4, 4, 4)
    res_dec = solve_monthly_schedule(2026, 12, staff, leaves, holidays=hols_2026, targets=_targets(2026, 12, staff, leaves, hols_2026))
    assert res_dec.status in ("optimal", "feasible") and res_dec.validation["valid"]
    p1_dec = {a.tarih for a in res_dec.schedule.assignments if a.personel_id == "P1"}
    assert "2026-12-24" in p1_dec
    assert all(f"2026-12-{d:02d}" not in p1_dec for d in range(25, 32))

    carry_jan = [g.model_dump() for g in res_dec.schedule.gunler[-7:]]
    res_jan = solve_monthly_schedule(
        2027, 1, staff, leaves, holidays=hols_2027, carryover_days=carry_jan,
        targets=_targets(2027, 1, staff, leaves, hols_2027),
    )
    assert res_jan.status in ("optimal", "feasible") and res_jan.validation["valid"]
    p1_jan = {a.tarih for a in res_jan.schedule.assignments if a.personel_id == "P1"}
    assert all(f"2027-01-{d:02d}" not in p1_jan for d in range(1, 5))
    assert "2027-01-05" in p1_jan  # Yıl geçişi sonrası izin bitiminden sonraki ilk gün zorunlu nöbet!


# ==============================================================================
# 3. GÜN AŞIRI, MİN/MAKS DİNLENME, EKSİK/FAZLA PERSONEL (Senaryo 2, 3, 16, 17, 18)
# ==============================================================================

def test_05_gun_asiri_limit_enforced_and_configurable_with_carryover():
    """Senaryo 16, 17, 18: Gün aşırı limiti varsayılan 3 ve ayardan (örn 1) değiştirilince kesin uygulanır."""
    staff = _std_staff(3, 3, 4)
    hols = set()
    targets = _targets(2026, 10, staff, {}, hols)
    # Önceki ayın son-1 günü (29 Eylül) P1 24s tuttuysa 1 Ekim'de tutması 1 gün aşırı sayılır
    carry = [{"tarih": "2026-09-29", "saglikci_1": "P1", "saglikci_2": "A1", "surucu_gunduz": "D1", "surucu_gece": "D2"}]

    res = solve_monthly_schedule(
        2026, 10, staff, {}, max_gun_asiri=1, holidays=hols, carryover_days=carry, targets=targets, saglikci_max_nobet_araligi=4
    )
    assert res.status in ("optimal", "feasible") and res.validation["valid"]
    ga_counts = _gun_asiri_count(res.schedule, 2026, 10, carry)
    for pid, cnt in ga_counts.items():
        assert cnt <= 1, f"{pid} için gün aşırı limiti aşıldı: {cnt} > 1"


def test_06_overstaffed_and_understaffed_scenarios():
    """Senaryo 2 & 3: Eksik personelde geçerli kapsama, fazla personelde dengeli eksik mesai."""
    # Eksik personel (3P + 3A + 3D) -> 24s sürücü ve 12s karma kullanarak 0 boş slotla çözer
    under = _std_staff(3, 3, 3, fazla=True)
    hols = {h["tarih"] for h in holidays_mod.official_holidays(2026)}
    res_u = solve_monthly_schedule(
        2026, 10, under, {}, max_gun_asiri=3, holidays=hols, targets=_targets(2026, 10, under, {}, hols)
    )
    assert res_u.status in ("optimal", "feasible") and res_u.validation["valid"]

    # Fazla personel (5P + 5A + 6D, toplam hedef > 744s kapasite) -> eksik mesai eşit dağılır
    over = _std_staff(5, 5, 6, fazla=False)
    t_over = _targets(2026, 10, over, {}, hols)
    res_o = solve_monthly_schedule(
        2026, 10, over, {}, max_gun_asiri=3, holidays=hols, targets=t_over, saglikci_max_nobet_araligi=4
    )
    assert res_o.status in ("optimal", "feasible") and res_o.validation["valid"]
    hrs = _hours_by_pid(res_o.schedule)
    p_hrs = [hrs[f"P{i}"] for i in range(1, 6)]
    assert max(p_hrs) - min(p_hrs) <= 24  # Eksik mesai kişiler arasında adil (en fazla 1 nöbet fark)


# ==============================================================================
# 4. SÜRÜCÜ YETKİLİ SAĞLIK PERSONELİ & SÜRÜCÜ KURALLARI (Senaryo 21-29, 44-47)
# ==============================================================================

def test_07_driver_capable_health_staff_priority_over_driver_overtime_and_24h_first():
    """Senaryo 21, 22, 23, 46, 47:
    Sürücüler zorunlu saatini doldurduktan sonra sürücü yetkili sağlıkçının eksik mesaisini
    24s sürücü nöbetiyle kapatmak, sürücüye fazla mesai yazmaktan önceliklidir.
    """
    # 5 Paramedik (P5 surucu_yapabilir=True), 4 ATT, 4 Sürücü (hedef 168s x 4 = 672s < 744s -> 72s sürücü alanı var!)
    staff = _std_staff(5, 4, 4, fazla=True, health_driver_ids=("P5",))
    hols = {h["tarih"] for h in holidays_mod.official_holidays(2026)}
    targets = _targets(2026, 10, staff, {}, hols)  # Ekim 2026: 21 iş günü = 168s

    res = solve_monthly_schedule(2026, 10, staff, {}, holidays=hols, targets=targets, saglikci_max_nobet_araligi=4)
    assert res.status in ("optimal", "feasible") and res.validation["valid"]

    hrs = _hours_by_pid(res.schedule)
    # Tüm 4 sürücü zorunlu 168s mesaisini tamamlamış ve fazla mesai almamış olmalı
    for i in range(1, 5):
        assert hrs[f"D{i}"] == 168, f"D{i} fazla mesai aldı veya eksik kaldı: {hrs[f'D{i}']}"
    # P5, kalan 72s sürücü alanını 24s sürücü nöbeti olarak almalı (12s yerine 24s öncelikli!)
    p5_drv_24 = [a for a in res.schedule.assignments if a.personel_id == "P5" and a.gorev == "surucu_24"]
    p5_drv_12 = [a for a in res.schedule.assignments if a.personel_id == "P5" and a.gorev in ("surucu_gunduz", "surucu_gece")]
    assert len(p5_drv_24) >= 2, f"P5'e 24s sürücü nöbeti yazılmalıydı: {p5_drv_24}"
    assert len(p5_drv_12) == 0, f"24s mümkünken P5'e 12s sürücü yazılmamalıydı: {p5_drv_12}"
    # Sağlıkçı sürücü olarak çalışsa bile tüm 31 günde Paramedik ve ATT eksiksiz olmalı
    assert all(g.saglikci_1 and g.saglikci_2 for g in res.schedule.gunler)
    # P5'in sürücü saatleri toplam aylık mesaisine dahil olmalı ve toplam Paramedik saati
    # 744 (Paramedik sütunu) + 72 (sürücü fazlası) = 816 saatlik matematiksel optimuma ulaşmalı
    p5_total_shifts = sum(1 for a in res.schedule.assignments if a.personel_id == "P5")
    assert hrs["P5"] == p5_total_shifts * 24
    assert sum(hrs[f"P{i}"] for i in range(1, 6)) == 816
    assert len(p5_drv_24) == 3


def test_08_health_driver_12h_fallback_when_24h_blocked():
    """Senaryo 47: 24s sürücü mümkün değilse sürücü yetkili sağlıkçı 12s sürücü nöbeti de alabilir."""
    # 3P (P3 sürücü yetkili) + 3A + 2 Sürücü (D1 ve D2; 1-15 döneminde D1=8, D2=8 zorunlu -> 12s kullanılmalı,
    # D1 ve D2 3 ardışık gün kuralına takılınca P3 12s veya 24s destek verir)
    staff = [
        _p("P1", "paramedik"), _p("P2", "paramedik"), _p("P3", "paramedik", surucu_yapabilir=True),
        _p("A1", "att"), _p("A2", "att"), _p("A3", "att"),
        _p("D1", "surucu", h1=10, h2=10),
        _p("D2", "surucu", h1=10, h2=10),
    ]
    hols = set()
    targets = _targets(2026, 10, staff, {}, hols)
    res = solve_monthly_schedule(2026, 10, staff, {}, holidays=hols, targets=targets, saglikci_max_nobet_araligi=4)
    assert res.status in ("optimal", "feasible") and res.validation["valid"]
    # Sürücü dönem hedefleri (10+10) karşılanmış olmalı
    d1_h1 = sum(1 for a in res.schedule.assignments if a.personel_id == "D1" and date.fromisoformat(a.tarih).day <= 15)
    d2_h1 = sum(1 for a in res.schedule.assignments if a.personel_id == "D2" and date.fromisoformat(a.tarih).day <= 15)
    assert d1_h1 >= 10 and d2_h1 >= 10


def test_09_legacy_driver_preference_ignored_and_overtime_fairness_and_day_night_balance():
    """Senaryo 19, 24-29, 44, 45:
    Eski `surucu_tercihi` kayıtları motoru etkilemez; fazla mesai öncelikli olarak isteyenlere eşit dağılır;
    hafta sonu, resmi tatil ve gündüz/gece dengesi sağlanır.
    """
    staff = [
        _p("P1", "paramedik", fazla=True), _p("P2", "paramedik", fazla=True),
        _p("P3", "paramedik", fazla=False), _p("P4", "paramedik", fazla=False),
        _p("A1", "att", fazla=True), _p("A2", "att", fazla=True),
        _p("A3", "att", fazla=False), _p("A4", "att", fazla=False),
        # Eski kayıtlardan kalan surucu_tercihi="24" / "12" alanları yeni motoru etkilememeli
        _p("D1", "surucu", fazla=True, legacy_pref="24"),
        _p("D2", "surucu", fazla=True, legacy_pref="24_saat_surucu"),
        _p("D3", "surucu", fazla=False, legacy_pref="12"),
        _p("D4", "surucu", fazla=False, legacy_pref="yok"),
    ]
    hols = {h["tarih"] for h in holidays_mod.official_holidays(2026)}
    targets = _targets(2026, 10, staff, {}, hols)  # 168s
    res = solve_monthly_schedule(2026, 10, staff, {}, holidays=hols, targets=targets)
    assert res.status in ("optimal", "feasible") and res.validation["valid"]

    hrs = _hours_by_pid(res.schedule)
    # Fazla mesai istemeyenler (P3, P4, A3, A4, D3, D4) 168s hedefini aşmamalı!
    for pid in ("P3", "P4", "A3", "A4", "D3", "D4"):
        assert hrs[pid] == 168, f"Fazla mesai istemeyen {pid} fazla mesai aldı: {hrs[pid]}"
    # Fazla mesai isteyenler arasında adil dağılım
    assert abs(hrs["P1"] - hrs["P2"]) <= 24
    assert abs(hrs["A1"] - hrs["A2"]) <= 24
    assert abs(hrs["D1"] - hrs["D2"]) <= 12

    # Gündüz/gece dengesi
    for d_id in ("D1", "D2", "D3", "D4"):
        g = sum(1 for a in res.schedule.assignments if a.personel_id == d_id and a.gorev == "surucu_gunduz")
        n = sum(1 for a in res.schedule.assignments if a.personel_id == d_id and a.gorev == "surucu_gece")
        assert abs(g - n) <= 2, f"{d_id} gündüz/gece dengesiz: {g}/{n}"

    # Hafta sonu adaleti
    wk = Counter(a.personel_id for a in res.schedule.assignments if date.fromisoformat(a.tarih).weekday() >= 5)
    p_wk = [wk[f"P{i}"] for i in range(1, 5)]
    assert max(p_wk) - min(p_wk) <= 2


# ==============================================================================
# 5. ÇÖZÜMSÜZLÜK ANALİZİ VE ZAMAN AŞIMI (Senaryo 39, 40)
# ==============================================================================

def test_10_infeasible_schedule_diagnostics_and_verified_alternatives():
    """Senaryo 39: 6 Paramedik + max_gap=4 matematiksel çözümsüzlüğü açıklar ve doğrulanmış alternatif sunar."""
    staff = _std_staff(6, 4, 4, fazla=False)
    hols = set()
    targets = _targets(2026, 10, staff, {}, hols)
    res = solve_monthly_schedule(2026, 10, staff, {}, holidays=hols, targets=targets, saglikci_max_nobet_araligi=4)

    assert res.status == "infeasible"
    assert res.schedule is None
    assert len(res.errors) > 0
    assert any("dinlenme" in e.lower() or "aralığı" in e.lower() for e in res.errors)
    assert any(alt.get("onerilen_parametreler", {}).get("saglikci_max_nobet_araligi", 0) >= 5 for alt in res.alternatives)


def test_11_solver_timeout_distinct_from_infeasible():
    """Senaryo 40: Zaman aşımı kesinlikle çözümsüzlük (infeasible) olarak raporlanmaz."""
    staff = _std_staff(4, 4, 4)
    hols = set()
    targets = _targets(2026, 10, staff, {}, hols)
    # 0.0001 sn imkansız zaman limiti -> timeout/unknown (veya çok hızlıysa feasible/optimal)
    res = solve_monthly_schedule(2026, 10, staff, {}, holidays=hols, targets=targets, time_limit_seconds=0.0001)
    assert res.status != "infeasible", "Zaman aşımı asla çözümsüzlük olarak raporlanmamalı"
    if res.status == "timeout":
        assert any("zaman aşımı" in e.lower() for e in res.errors)


# ==============================================================================
# 6. TAM API ENTEGRASYON: MANUEL ÖZGÜRLÜK, RENK, EXPORT, İZOLASYON, SÜRÜM
#    (Senaryo 32-38, 41-43, 51-56)
# ==============================================================================

@pytest.fixture()
def api_client():
    """Üretim DB'sine dokunmadan bellek içi mongomock-motor üzerinde FastAPI TestClient."""
    mock_client = AsyncMongoMockClient()
    mock_db = mock_client["nobet_test_v2"]
    orig_client, orig_db = deps.client, deps.db
    deps.client = mock_client
    deps.db = mock_db
    with TestClient(server.app) as c:
        yield c
    deps.client = orig_client
    deps.db = orig_db


def _login(client, username, password):
    r = client.post("/api/auth/login", json={"kullanici_adi": username, "sifre": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _save_preview(client, headers, preview, replace=False):
    return client.post(
        "/api/schedule/draft/save",
        json={**preview["schedule"], "baseline": preview["baseline"], "replace_existing": replace},
        headers=headers,
    )


def test_preview_with_no_solution_and_explicit_save(api_client):
    from unittest.mock import patch
    from engine.cpsat_solver import SolveResult

    token = _login(api_client, "admin", os.environ["ADMIN_SIFRE"])
    admin = {"Authorization": f"Bearer {token}"}
    a = api_client.post("/api/stations", json={"ad": "Önizleme"}, headers=admin).json()["id"]
    b = api_client.post("/api/stations", json={"ad": "Başka istasyon"}, headers=admin).json()["id"]
    headers = {**admin, "X-Istasyon-Id": a}
    other = {**admin, "X-Istasyon-Id": b}
    person = api_client.post("/api/personnel", json={
        "ad_soyad": "Örnek Paramedik", "personel_turu": "paramedik",
    }, headers=headers).json()["id"]
    month = "/api/schedule/2028/2"
    body = {"yil": 2028, "ay": 2}
    with patch("routers.schedules_router.solve_monthly_schedule",
               return_value=SolveResult(status="infeasible", schedule=None, errors=["Örnek"])):
        first = api_client.post("/api/schedule/preview", json=body, headers=headers)
        assert first.status_code == 200, first.text
        preview = first.json()
        assert not preview["success"]
        assert len(preview["schedule"]["gunler"]) == 29
        assert not api_client.get(month, headers=headers).json()["exists"]
        assert _save_preview(api_client, other, preview).status_code == 403

        # Assign someone to the wrong slot and leave all other slots blank.
        preview["schedule"]["gunler"][0]["saglikci_2"] = person
        candidate = api_client.post("/api/schedule/draft/candidates", json={
            **preview["schedule"], "tarih": "2028-02-01", "slot": "saglikci_2",
        }, headers=headers)
        assert candidate.status_code == 200, candidate.text
        assert candidate.json()["adaylar"][0]["mevcut"]
        feedback = api_client.post("/api/schedule/draft/validate", json=preview["schedule"], headers=headers)
        assert feedback.status_code == 200, feedback.text
        assert not feedback.json()["valid"]
        assert not api_client.get(month, headers=headers).json()["exists"]

        saved = _save_preview(api_client, headers, preview)
        assert saved.status_code == 200, saved.text
        assert saved.json()["success"] and not saved.json()["valid"]
        assert _save_preview(api_client, headers, preview).status_code == 409
        before = api_client.get(month, headers=headers).json()
        assert before["gunler"][0]["saglikci_2"] == person
        assert before["ihlaller"]

        # Even the legacy endpoint never writes. Replacement requires explicit approval.
        legacy = api_client.post("/api/schedule/generate", json=body, headers=headers)
        assert legacy.status_code == 409
        second = api_client.post("/api/schedule/preview", json=body, headers=headers).json()
        assert api_client.get(month, headers=headers).json() == before
        assert _save_preview(api_client, headers, second).status_code == 409
        edit = api_client.post("/api/schedule/manual", json={
            **body, "tarih": "2028-02-01", "slot": "saglikci_1", "personel_id": person,
        }, headers=headers)
        assert edit.status_code == 200, edit.text
        assert _save_preview(api_client, headers, second, replace=True).status_code == 409
        assert api_client.get(month, headers=headers).json()["gunler"][0]["saglikci_1"] == person

        third = api_client.post("/api/schedule/preview", json=body, headers=headers).json()
        assert _save_preview(api_client, headers, third, replace=True).status_code == 200
        replaced = api_client.get(month, headers=headers).json()
        assert replaced["id"] == before["id"]
        assert replaced["gunler"][0]["saglikci_1"] is None
        assert not api_client.get(month, headers=other).json()["exists"]


def test_12_full_api_manual_freedom_colors_exports_isolation_and_version(api_client):
    """Senaryo 32-38, 41-43, 51-56: Uçtan uca HTTP API + MongoMock testi."""
    # 43) Backend sürüm bilgisi & FRONTEND VERSION uyumluluğu
    rv = api_client.get("/api/version")
    assert rv.status_code == 200
    vdata = rv.json()
    expected_semver = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert vdata["version"] == expected_semver
    assert vdata["engine"] == "ortools-cpsat"
    assert f"v{expected_semver}" in vdata["display"]

    # Admin giriş + 2 ayrı istasyon oluştur (İstasyon A ve İstasyon B)
    admin_tok = _login(api_client, "admin", os.environ["ADMIN_SIFRE"])
    ah = {"Authorization": f"Bearer {admin_tok}"}
    st_a = api_client.post("/api/stations", json={"ad": "İstasyon A"}, headers=ah).json()["id"]
    st_b = api_client.post("/api/stations", json={"ad": "İstasyon B"}, headers=ah).json()["id"]

    # İstasyon A sorumlusu oluştur -> ilk girişte şifre değişmeden API engellenmeli!
    u_a = api_client.post("/api/users", json={"kullanici_adi": "sorumlu_a", "sifre": "Gecici123", "istasyon_id": st_a}, headers=ah)
    assert u_a.status_code == 200
    tok_a = _login(api_client, "sorumlu_a", "Gecici123")
    assert api_client.get("/api/personnel", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 403

    # İlk şifreyi değiştir -> eski token geçersiz olmalı, yeni token çalışmalı
    cp = api_client.post(
        "/api/auth/change-password",
        json={"eski_sifre": "Gecici123", "yeni_sifre": "YeniGuclu123"},
        headers={"Authorization": f"Bearer {tok_a}"},
    )
    assert cp.status_code == 200
    new_tok_a = cp.json()["token"]
    assert api_client.get("/api/personnel", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 401
    ha = {"Authorization": f"Bearer {new_tok_a}", "X-Istasyon-Id": st_b}  # Başka istasyon başlığı gönderse bile A'ya sabit!

    # 41) İstasyon izolasyonu: İstasyon A'ya özel tatil ekle -> İstasyon B'de görünmemeli!
    hol_a = api_client.post("/api/holidays", json={"tarih": "2026-10-15", "ad": "A Özel İdari İzin"}, headers=ha)
    assert hol_a.status_code == 200
    hb_admin = {**ah, "X-Istasyon-Id": st_b}
    hols_b = api_client.get("/api/holidays/2026", headers=hb_admin).json()
    assert not any(h["ad"] == "A Özel İdari İzin" for h in hols_b)

    # 51, 52) Tüm personel türlerine özel renk ata ve DB'de kalıcı sakla
    colors_by_role = [
        ("Paramedik 1", "paramedik", "#1D4ED8", True),
        ("Paramedik 2", "paramedik", "#0F766E", False),
        ("Paramedik 3", "paramedik", "#7C3AED", False),
        ("Paramedik 4", "paramedik", "#BE123C", False),
        ("ATT 1", "att", "#15803D", False),
        ("ATT 2", "att", "#B45309", False),
        ("ATT 3", "att", "#0369A1", False),
        ("ATT 4", "att", "#A21CAF", False),
        ("Sürücü 1", "surucu", "#EA580C", False),
        ("Sürücü 2", "surucu", "#334155", False),
        ("Sürücü 3", "surucu", "#0D9488", False),
        ("Sürücü 4", "surucu", "#DC2626", False),
    ]
    created = {}
    for ad, tur, renk, sy in colors_by_role:
        rp = api_client.post(
            "/api/personnel",
            json={"ad_soyad": ad, "personel_turu": tur, "renk": renk, "fazla_mesai": True, "surucu_yapabilir": sy},
            headers=ha,
        )
        assert rp.status_code == 200, rp.text
        body = rp.json()
        assert body["renk"] == renk
        created[ad] = body["id"]

    # Ayarları güncelle (max_gun_asiri=2, max_gap=4)
    rs = api_client.patch("/api/scheduler-settings", json={"saglikci_max_nobet_araligi": 4, "max_gun_asiri": 2}, headers=ha)
    assert rs.status_code == 200 and rs.json()["max_gun_asiri"] == 2

    # Otomatik liste oluştur
    gen = api_client.post("/api/schedule/preview", json={"yil": 2026, "ay": 10}, headers=ha)
    assert gen.status_code == 200, gen.text
    gdata = gen.json()
    assert gdata["success"] is True and gdata["solver_status"] in ("optimal", "feasible")
    assert not api_client.get("/api/schedule/2026/10", headers=ha).json()["exists"]
    saved = _save_preview(api_client, ha, gdata)
    assert saved.status_code == 200, saved.text

    # 33, 34, 56) Manuel seçim ekranı: TÜM 12 personel dönmeli (yeşil + kırmızı + çalışma saatleri)
    cand_r = api_client.post(
        "/api/schedule/candidates",
        json={"yil": 2026, "ay": 10, "tarih": "2026-10-01", "slot": "saglikci_2"},
        headers=ha,
    )
    assert cand_r.status_code == 200
    cands = cand_r.json()["adaylar"]
    assert len(cands) == 12, "Bütün istasyon personelleri listelenmeli (gizleme yok)"
    assert any(c["durum_renk"] == "green" for c in cands)
    assert any(c["durum_renk"] == "red" and len(c["ihlaller"]) > 0 for c in cands)
    for c in cands:
        assert "hedef_saat" in c and "mevcut_saat" in c

    # 32, 37, 38) Manuel ATT düzenlemesinde:
    # (a) Rol ihlali olan Sürücü 1'i ATT sütununa atayabilmeli (ENGELLEME YOK!)
    # (b) Aynı günün Paramedik kaydı (`saglikci_1`) ASLA silinmemeli!
    # (c) İhlalli taslak kaydedilmeli ama `valid: False` dönmeli!
    day1_before = next(g for g in gdata["schedule"]["gunler"] if g["tarih"] == "2026-10-01")
    orig_paramedik_id = day1_before["saglikci_1"]

    man_viol = api_client.post(
        "/api/schedule/manual",
        json={"yil": 2026, "ay": 10, "tarih": "2026-10-01", "slot": "saglikci_2", "personel_id": created["Sürücü 1"]},
        headers=ha,
    )
    assert man_viol.status_code == 200
    mdata = man_viol.json()
    assert mdata["success"] is True
    assert mdata["valid"] is False  # İhlalli taslak geçerli diye gösterilmez!
    day1_after = next(g for g in mdata["schedule"]["gunler"] if g["tarih"] == "2026-10-01")
    assert day1_after["saglikci_1"] == orig_paramedik_id
    assert day1_after["saglikci_2"] == created["Sürücü 1"]
    # assignments dizisinde de Paramedik korunmuş olmalı!
    day1_assign_pids = {a["personel_id"] for a in mdata["schedule"]["assignments"] if a["tarih"] == "2026-10-01" and a["gorev"] == "saglikci_24"}
    assert orig_paramedik_id in day1_assign_pids and created["Sürücü 1"] in day1_assign_pids

    # 35, 36) Boş bırakma seçeneği + anlık istatistik güncellemesi
    stats_before = {s["personel_id"]: s["toplam_saat"] for s in api_client.get("/api/schedule/2026/10/stats", headers=ha).json()["stats"]}
    man_clear = api_client.post(
        "/api/schedule/manual",
        json={"yil": 2026, "ay": 10, "tarih": "2026-10-01", "slot": "saglikci_2", "personel_id": None},
        headers=ha,
    )
    assert man_clear.status_code == 200 and man_clear.json()["success"] is True
    stats_after = {s["personel_id"]: s["toplam_saat"] for s in api_client.get("/api/schedule/2026/10/stats", headers=ha).json()["stats"]}
    assert stats_after[created["Sürücü 1"]] == stats_before[created["Sürücü 1"]] - 24

    # 53, 54) Personel rengini güncelle ve sürücü yetkili Paramedik 1'i sürücü sütununa koy -> rengi korunsun
    api_client.patch(f"/api/personnel/{created['Paramedik 1']}", json={"renk": "#FDE047"}, headers=ha)
    api_client.post(
        "/api/schedule/manual",
        json={"yil": 2026, "ay": 10, "tarih": "2026-10-02", "slot": "surucu_24", "personel_id": created["Paramedik 1"]},
        headers=ha,
    )

    # 42, 48, 55) Excel ve PDF çıktılarında 7 sütun sıralaması ve personel renkleri korunmalı
    rx = api_client.get("/api/schedule/2026/10/export/excel", headers=ha)
    assert rx.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(rx.content))
    ws = wb.active
    headers = [ws.cell(1, col).value for col in range(1, 8)]
    assert headers == [
        "Tarih",
        "Gün",
        "Paramedik",
        "ATT",
        "Gündüz Sürücü (09:00-21:00)",
        "Gece Sürücü (21:00-09:00)",
        "24 Saat Sürücü (09:00-09:00)",
    ]
    # 2 Ekim (satır 3) 24s sürücü sütunu (sütun 7) = Paramedik 1 ve rengi FDE047, kontrast yazı #111827 olmalı!
    c_p1_drv = ws.cell(3, 7)
    assert c_p1_drv.value == "Paramedik 1"
    assert c_p1_drv.fill.fgColor.rgb.endswith("FDE047")
    assert c_p1_drv.font.color.rgb.endswith("111827")
    assert contrast_text_color("#FDE047") == "#111827"
    assert contrast_text_color("#1D4ED8") == "#FFFFFF"

    rp = api_client.get("/api/schedule/2026/10/export/pdf", headers=ha)
    assert rp.status_code == 200 and rp.content.startswith(b"%PDF")


# ==============================================================================
# 7. OTOMATİK RENK YOKLUĞU, GERÇEK VARDİYA BİTİŞ DİNLENMESİ, YARIM GÜN TATİL
#    VE CP-SAT AĞIRLIK ÖNCELİK KANITI (Kullanıcı Takip Maddeleri 4, 5, 6, 8)
# ==============================================================================

def test_13_no_automatic_color_assigned_and_uncolored_excel_pdf(api_client):
    """Madde 4: Personellere kesinlikle otomatik renk atanmaz; renk atanmayanlar renksiz saklanır ve dışa aktarılır."""
    admin_tok = _login(api_client, "admin", os.environ["ADMIN_SIFRE"])
    ah = {"Authorization": f"Bearer {admin_tok}"}
    sid = api_client.post("/api/stations", json={"ad": "Renk Test İstasyonu"}, headers=ah).json()["id"]
    h = {**ah, "X-Istasyon-Id": sid}

    # Demo seed -> tüm 10 personel renksiz ("") oluşmalı
    rs = api_client.post("/api/seed/demo", headers=h)
    assert rs.status_code == 200 and rs.json()["seeded"] is True
    people = api_client.get("/api/personnel", headers=h).json()
    assert len(people) == 10
    assert all(p["renk"] == "" for p in people), f"Otomatik renk atanmış: {[p['renk'] for p in people]}"

    # Renk vermeden yeni personel oluştur -> renk "" kalmalı
    new_p = api_client.post("/api/personnel", json={"ad_soyad": "Renksiz ATT", "personel_turu": "att"}, headers=h).json()
    assert new_p["renk"] == ""

    # Yalnızca bir personele kullanıcı tarafından renk ata
    colored_pid = people[0]["id"]
    upd = api_client.patch(f"/api/personnel/{colored_pid}", json={"renk": "#16A34A"}, headers=h).json()
    assert upd["renk"] == "#16A34A"

    # Renk atanmamış diğer personeller GET sonrası da "" kalmalı
    people_after = api_client.get("/api/personnel", headers=h).json()
    for p in people_after:
        if p["id"] == colored_pid:
            assert p["renk"] == "#16A34A"
        else:
            assert p["renk"] == ""

    # Liste üret -> Excel'de renkli personelde #16A34A dolgusu, renksiz personelde dolgu YOK (patternType is None)
    gen = api_client.post("/api/schedule/preview", json={"yil": 2026, "ay": 10}, headers=h).json()
    assert gen["success"] is True
    saved = _save_preview(api_client, h, gen)
    assert saved.status_code == 200, saved.text
    wb = openpyxl.load_workbook(io.BytesIO(api_client.get("/api/schedule/2026/10/export/excel", headers=h).content))
    ws = wb.active
    colored_name = people[0]["ad_soyad"]
    saw_colored = False
    saw_uncolored = False
    for r in range(2, ws.max_row + 1):
        for c in range(3, 8):
            cell = ws.cell(r, c)
            if not cell.value:
                continue
            if cell.value == colored_name:
                assert cell.fill.fill_type == "solid" and cell.fill.fgColor.rgb.endswith("16A34A")
                saw_colored = True
            else:
                assert cell.fill.fill_type is None
                saw_uncolored = True
    assert saw_colored and saw_uncolored

    # Kullanıcı rengi kaldırabilmeli -> tekrar "" olmalı
    cleared = api_client.patch(f"/api/personnel/{colored_pid}", json={"renk": ""}, headers=h).json()
    assert cleared["renk"] == ""


def test_14_max_rest_calculated_from_real_shift_end_time_and_configurable_in_settings(api_client):
    """Madde 5: Maksimum dinlenme gerçek vardiya bitiş saatinden hesaplanır (örn 21:00 -> 09:00 = 108s > 96s) ve ayardan değişir."""
    staff = [_p("P1", "paramedik", surucu_yapabilir=True)]
    # P1 1 Ekim'de Gündüz Sürücü (09:00-21:00) tutsun, sonraki nöbeti 6 Ekim 09:00 (24s).
    # Gerçek dinlenme = 1 Ekim 21:00 -> 6 Ekim 09:00 = 108 saat (4.5 gün)!
    # max_gap = 4 gün (96 saat) iken ihlal olmalı; max_gap = 5 gün (120 saat) iken ihlal OLMAMALI!
    doc = {
        "yil": 2026,
        "ay": 10,
        "gunler": [
            {"tarih": "2026-10-01", "surucu_gunduz": "P1"},
            {"tarih": "2026-10-06", "saglikci_1": "P1"},
        ],
    }
    v4 = compute_violations(doc, staff, {}, targets={"P1": 36}, saglikci_max_nobet_araligi=4)
    assert any("108 saat" in v["mesaj"] and v["tur"] == "hard" for v in v4), v4

    v5 = compute_violations(doc, staff, {}, targets={"P1": 36}, saglikci_max_nobet_araligi=5)
    assert not any("108 saat" in v["mesaj"] for v in v5), v5

    # 24s nöbet bitişi (2 Ekim 09:00) -> 6 Ekim 09:00 = tam 96 saat = 4 gün -> max_gap=4 için GEÇERLİ!
    doc_24 = {
        "yil": 2026,
        "ay": 10,
        "gunler": [
            {"tarih": "2026-10-01", "saglikci_1": "P1"},
            {"tarih": "2026-10-06", "saglikci_1": "P1"},
        ],
    }
    v24_4 = compute_violations(doc_24, staff, {}, targets={"P1": 48}, saglikci_max_nobet_araligi=4)
    assert not any("max_aralik" in v["slot"] and "2026-10-06" in v["tarih"] for v in v24_4)

    # Ayarlardan max_gap güncellenip geri okunabilmeli
    admin_tok = _login(api_client, "admin", os.environ["ADMIN_SIFRE"])
    ah = {"Authorization": f"Bearer {admin_tok}"}
    sid = api_client.post("/api/stations", json={"ad": "Dinlenme Test İstasyonu"}, headers=ah).json()["id"]
    h = {**ah, "X-Istasyon-Id": sid}
    r_upd = api_client.patch("/api/scheduler-settings", json={"saglikci_max_nobet_araligi": 6, "max_gun_asiri": 2}, headers=h)
    assert r_upd.status_code == 200
    assert r_upd.json() == {"saglikci_max_nobet_araligi": 6, "max_gun_asiri": 2}


def test_15_half_day_official_and_custom_holidays_deduct_4_hours_without_double_deduction(api_client):
    """Madde 6: Yarım günlük resmi tatiller (28 Ekim, Ramazan/Kurban Arefesi) ve özel yarım gün tatiller 4 saat düşer."""
    hols_2026 = holidays_mod.official_holidays(2026)
    hol_map = {h["tarih"]: h for h in hols_2026}

    # 2026'daki 3 yarım gün resmi tatil doğrulanır:
    # 19 Mart (Ramazan Arefesi Perşembe), 26 Mayıs (Kurban Arefesi Salı), 28 Ekim (Cumhuriyet Arefesi Çarşamba)
    for d_iso in ("2026-03-19", "2026-05-26", "2026-10-28"):
        assert d_iso in hol_map, f"Yarım gün tatil eksik: {d_iso}"
        assert hol_map[d_iso]["yarim_gun"] is True
        assert hol_map[d_iso]["saat"] == 4

    # Ekim 2026: 22 hafta içi gün = 176 saat.
    # 28 Ekim Çarşamba (yarım gün = 4s) + 29 Ekim Perşembe (tam gün = 8s) -> 12 saat düşüm -> normal_hedef = 164 saat!
    t_oct = compute_normal_target(2026, 10, "P1", {}, hol_map)
    assert t_oct["hafta_ici_gun"] == 22
    assert t_oct["tatil_gun"] == 1
    assert t_oct["yarim_gun_tatil_gun"] == 1
    assert t_oct["tatil_saat"] == 12
    assert t_oct["normal_hedef"] == 164

    # Yıllık izin 28 Ekim (yarım gün) + 29 Ekim (tam gün) günlerine denk gelirse mükerrer düşüm OLMAMALI:
    # 28 Ekim: 4s tatil + 4s izin = 8s; 29 Ekim: 8s tatil + 0s izin = 8s -> toplam düşüm 16s -> 176 - 16 = 160 saat!
    leaves_overlap = {"P1": {"2026-10-28": "yillik_izin", "2026-10-29": "yillik_izin"}}
    t_ov = compute_normal_target(2026, 10, "P1", leaves_overlap, hol_map)
    assert t_ov["tatil_saat"] == 12
    assert t_ov["izin_saat"] == 4
    assert t_ov["normal_hedef"] == 160

    # API üzerinden özel yarım gün tatil eklenince /targets 4 saat daha düşmeli
    admin_tok = _login(api_client, "admin", os.environ["ADMIN_SIFRE"])
    ah = {"Authorization": f"Bearer {admin_tok}"}
    sid = api_client.post("/api/stations", json={"ad": "Yarım Gün Test"}, headers=ah).json()["id"]
    h = {**ah, "X-Istasyon-Id": sid}
    pid = api_client.post("/api/personnel", json={"ad_soyad": "Test P", "personel_turu": "paramedik"}, headers=h).json()["id"]
    t1 = api_client.get("/api/schedule/2026/10/targets", headers=h).json()["targets"][0]
    assert t1["normal_hedef"] == 164
    r_add = api_client.post("/api/holidays", json={"tarih": "2026-10-16", "ad": "İdari Yarım Gün", "yarim_gun": True}, headers=h)
    assert r_add.status_code == 200 and r_add.json()["saat"] == 4 and r_add.json()["yarim_gun"] is True
    t2 = api_client.get("/api/schedule/2026/10/targets", headers=h).json()["targets"][0]
    assert t2["normal_hedef"] == 160


def test_16_cpsat_objective_weights_mathematically_guarantee_priority_order():
    """Madde 8: CP-SAT ağırlıklarının katman önceliğini hem matematiksel sınırlarla hem advers senaryo ile kanıtlar."""
    from engine import cpsat_solver as cs

    # 1) Matematiksel en kötü durum (worst-case) katman baskınlık kanıtı (31 gün, 14 blok):
    max_driver_quad = cs.W_DRIVER_DEFICIT_QUAD * sum(range(1, 15))
    max_health_quad = cs.W_HEALTH_DEFICIT_QUAD * sum(range(1, 15))
    max_ot_non_quad = cs.W_OT_NON_WANTING_QUAD * sum(range(1, 15))
    max_ot_want_quad = cs.W_OT_WANTING_QUAD * sum(range(1, 15))

    # Tier 1a (12s sürücü açığı) > Tier 1b (12s sağlık açığı + max quad)
    assert 12 * cs.W_DRIVER_DEFICIT_HR > 12 * cs.W_HEALTH_DEFICIT_HR + max_health_quad
    # Tier 1b (24s sağlık açığı) > Tier 2 (24s istemeyen OT + max quad + sağlıkçı sürücü bedeli)
    assert 24 * cs.W_HEALTH_DEFICIT_HR > 24 * cs.W_OT_NON_WANTING_HR + max_ot_non_quad + cs.W_HEALTH_DRIVER_24
    # Tier 2 (12s istemeyen OT) > Tier 3 (24s isteyen OT + max quad + 12s sağlıkçı sürücü bedeli)
    assert 12 * cs.W_OT_NON_WANTING_HR > 24 * cs.W_OT_WANTING_HR + max_ot_want_quad + cs.W_HEALTH_DRIVER_12
    # Sağlıkçı sürücü 24s önceliği > 12s sürücü görevi
    assert cs.W_HEALTH_DRIVER_12 > cs.W_HEALTH_DRIVER_24 > 0
    # Tier 3 (12s isteyen OT) > 10 adet tercih ihlali (Tier 4)
    assert 12 * cs.W_OT_WANTING_HR > 10 * cs.W_UNWANTED_DAY
    # Tier 4 (1 adet tercih) > tek vardiyalık Tier 5 adalet değişimi
    assert cs.W_WANTED_DAY_MISS > cs.W_HOLIDAY_QUAD + cs.W_WEEKEND_QUAD + cs.W_SAT_SUN_QUAD + cs.W_DRIVER_DN_IMBALANCE

    # 2) Advers senaryo: P1 ay boyunca 15 gün "nobet_istemiyor" verse bile zorunlu mesaisi (168s) yine de tamamlanır
    # (Tier 4 tercihler, Tier 1 zorunlu mesainin önüne geçemez!)
    staff = _std_staff(4, 4, 4, fazla=True)
    leaves_adv = {"P1": {f"2026-10-{d:02d}": "nobet_istemiyor" for d in range(1, 16)}}
    targets = {p["id"]: 168 for p in staff}
    res = solve_monthly_schedule(2026, 10, staff, leaves_adv, holidays=set(), targets=targets)
    assert res.status in ("optimal", "feasible") and res.validation["valid"]
    hrs = _hours_by_pid(res.schedule)
    assert hrs["P1"] >= 168, f"Tercihler zorunlu mesainin önüne geçti: P1={hrs['P1']}"

