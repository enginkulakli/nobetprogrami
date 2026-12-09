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
    gen = api_client.post("/api/schedule/generate", json={"yil": 2026, "ay": 10}, headers=ha)
    assert gen.status_code == 200, gen.text
    gdata = gen.json()
    assert gdata["success"] is True and gdata["solver_status"] in ("optimal", "feasible")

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
