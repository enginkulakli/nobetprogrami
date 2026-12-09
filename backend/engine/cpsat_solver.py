"""Google OR-Tools CP-SAT tabanlı 112 Aylık Nöbet Optimizasyon Motoru."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional, Set, Tuple

from ortools.sat.python import cp_model

from engine.constants import (
    DEFAULT_MAX_GUN_ASIRI,
    DEFAULT_SAGLIKCI_MAX_GAP,
    SLOT_TO_TASK,
    SLOTS_ORDER,
    TASKS,
    TWELVE_TASKS,
    TWENTY_FOUR_TASKS,
    build_assignments_from_days,
    is_driver_eligible,
    is_health_driver,
    is_health_role,
    iter_days,
)
from engine.leave_rules import (
    AnnualLeaveConstraints,
    derive_leave_constraints,
    get_person_annual_leave_dates,
)
from engine.validator import validate_schedule
from models import MonthlySchedule, ShiftDay


# Matematiksel olarak ayrıştırılmış hiyerarşik amaç fonksiyonu ağırlıkları.
# Her üst katmanın 1 birimlik (12s/24s) iyileşmesi, tüm alt katmanların toplam worst-case değerini
# kesin olarak aşar (int64 taşma sınırının çok altında: < 1e12 << 9e18).
# Katman sırası:
#   1a) Sürücü zorunlu mesai açığı  > 1b) Sağlık personeli zorunlu mesai açığı
#   2)  Fazla mesai istemeyen personele fazla mesai yazılmaması
#   3)  Fazla mesai isteyenler arası adil dağıtım + sağlıkçı sürücüde 24s > 12s ve sürücü önceliği
#   4)  Personel tercihleri (nöbet istemiyor / nöbet istiyor)
#   5)  Aylık adalet (resmi tatil, hafta sonu, Cts/Paz, gündüz/gece, 3 seri, gün aşırı)
W_DRIVER_DEFICIT_HR = 50_000_000     # 12s = 600M, 24s = 1.2B
W_DRIVER_DEFICIT_QUAD = 100_000      # Maks 14 blok toplamı ~10.5M << 600M
W_HEALTH_DEFICIT_HR = 10_000_000     # 24s = 240M >> sürücü OT (2.4M) ve istemeyen OT (24M)
W_HEALTH_DEFICIT_QUAD = 50_000       # Maks 14 blok toplamı ~5.25M << 240M
W_OT_NON_WANTING_HR = 1_000_000      # 12s = 12M, 24s = 24M >> isteyen OT (2.4M)
W_OT_NON_WANTING_QUAD = 20_000       # Maks 14 blok toplamı ~2.1M << 12M
W_OT_WANTING_HR = 100_000            # 12s = 1.2M, 24s = 2.4M
W_OT_WANTING_QUAD = 5_000            # Maks 14 blok toplamı ~525K << 1.2M
W_HEALTH_DRIVER_24 = 50_000          # Sürücü yetkili sağlıkçı 24s sürücü (24s > 12s, sürücü OT > sağlıkçı OT)
W_HEALTH_DRIVER_12 = 150_000         # Sürücü yetkili sağlıkçı 12s sürücü (24s mümkün değilse)
W_UNWANTED_DAY = 10_000              # "Nöbet istemiyorum" gününe atama cezası
W_WANTED_DAY_MISS = 5_000            # "Nöbet tutmak istiyorum" gününü kaçırma cezası
W_HOLIDAY_QUAD = 400                 # Resmi tatil adaleti (dışbükey)
W_WEEKEND_QUAD = 300                 # Hafta sonu toplam adaleti (dışbükey)
W_SAT_SUN_QUAD = 120                 # Cumartesi ve Pazar ayrı ayrı adalet (dışbükey)
W_DRIVER_DN_IMBALANCE = 250          # Sürücü gündüz/gece farkı |gündüz - gece|
W_DRIVER_STREAK_3 = 100              # Aynı 12s vardiyada 3 gün üst üste yumuşak ceza
W_GUN_ASIRI_UNIT = 80                # Gereksiz gün aşırı nöbetleri azaltma
W_GUN_ASIRI_QUAD = 90                # Gün aşırı dışbükey denge
W_NORMAL_DRIVER_24_TIE = 15          # Eşit koşullarda normal sürücülerde 12s vardiya dengesini koruma


@dataclass
class SolveResult:
    status: str  # "optimal" | "feasible" | "infeasible" | "timeout"
    schedule: Optional[MonthlySchedule] = None
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    diagnostics: List[dict] = field(default_factory=list)
    alternatives: List[dict] = field(default_factory=list)
    solve_time_ms: float = 0.0
    objective_value: Optional[float] = None
    validation: Optional[dict] = None


def _parse_carryover(
    carryover_days: Optional[List[dict]],
    month_start: date,
) -> Dict[str, Dict[date, str]]:
    """Önceki ayın taşınan günlerinden kişi -> {tarih: task} haritası çıkarır."""
    out: Dict[str, Dict[date, str]] = {}
    for day in carryover_days or []:
        try:
            d = date.fromisoformat(day["tarih"])
        except (KeyError, ValueError, TypeError):
            continue
        if d >= month_start:
            continue
        for slot in SLOTS_ORDER:
            pid = day.get(slot)
            if pid:
                out.setdefault(pid, {})[d] = SLOT_TO_TASK[slot]
    return out


def _add_convex_cost(
    model: cp_model.CpModel,
    var: cp_model.IntVar,
    max_val: int,
    weight: int,
    prefix: str,
    terms: List[cp_model.LinearExpr],
) -> None:
    """var ∈ [0..max_val] için dışbükey ceza: sum_{k=1..max_val} weight * k * (var >= k).
    Bu yöntem doğrusal gevşetmesi sıkı olduğundan CP-SAT'ta çok hızlıdır ve
    müsaitlik farklı olsa dahi yükü mevcut kişiler arasında adil eşitler.
    """
    if max_val <= 0 or weight <= 0:
        return
    for k in range(1, max_val + 1):
        b = model.NewBoolVar(f"{prefix}_ge_{k}")
        model.Add(var >= k).OnlyEnforceIf(b)
        model.Add(var <= k - 1).OnlyEnforceIf(b.Not())
        terms.append(b * (weight * k))


def _build_and_solve_core(
    yil: int,
    ay: int,
    personnel: List[dict],
    leaves: Dict[str, Dict[str, str]],
    holidays: Set[str],
    carryover_days: Optional[List[dict]],
    targets: Dict[str, int],
    saglikci_max_nobet_araligi: int,
    max_gun_asiri: int,
    time_limit_seconds: float,
    relax_max_gap: bool = False,
    relax_gun_asiri: bool = False,
    relax_driver_minimums: bool = False,
    allow_all_health_as_driver: bool = False,
) -> Tuple[str, Optional[MonthlySchedule], float, Optional[float]]:
    """CP-SAT modelini kurar ve çözer. (status, schedule, elapsed_ms, objective) döndürür."""
    t0 = time.perf_counter()
    days = iter_days(yil, ay)
    num_days = len(days)
    month_start, month_end = days[0], days[-1]

    active = [p for p in personnel if p.get("aktif", True)]
    pmap = {p["id"]: p for p in active}
    pids = [p["id"] for p in active]

    paramedik_ids = [p["id"] for p in active if p.get("personel_turu") == "paramedik"]
    att_ids = [p["id"] for p in active if p.get("personel_turu") == "att"]
    legacy_health_ids = [p["id"] for p in active if p.get("personel_turu") in ("saglikci", "saglikci_surucu")]
    legacy_mode = (not paramedik_ids) and (not att_ids) and bool(legacy_health_ids)

    p1_pool = list(legacy_health_ids) if legacy_mode else list(paramedik_ids)
    p2_pool = list(legacy_health_ids) if legacy_mode else list(att_ids)
    driver_pool = [
        p["id"] for p in active
        if is_driver_eligible(p) or (allow_all_health_as_driver and is_health_role(p))
    ]
    surucu_ids = [p["id"] for p in active if p.get("personel_turu") == "surucu"]

    if not p1_pool or not p2_pool or not driver_pool:
        return "infeasible", None, (time.perf_counter() - t0) * 1000.0, None

    carry_map = _parse_carryover(carryover_days, month_start)

    # Kişi bazlı yıllık izin kısıtlarını hesapla
    leave_constraints: Dict[str, AnnualLeaveConstraints] = {}
    for p in active:
        pid = p["id"]
        ldates = get_person_annual_leave_dates(leaves, pid)
        lc = derive_leave_constraints(ldates, month_start, month_end, p.get("ad_soyad", pid))
        if lc.internal_conflicts:
            return "infeasible", None, (time.perf_counter() - t0) * 1000.0, None
        leave_constraints[pid] = lc

    model = cp_model.CpModel()

    # Karar değişkenleri
    x_p1: Dict[Tuple[str, int], cp_model.IntVar] = {}
    x_p2: Dict[Tuple[str, int], cp_model.IntVar] = {}
    x_dg: Dict[Tuple[str, int], cp_model.IntVar] = {}
    x_dn: Dict[Tuple[str, int], cp_model.IntVar] = {}
    x_d24: Dict[Tuple[str, int], cp_model.IntVar] = {}
    use_d24: Dict[int, cp_model.IntVar] = {}

    for d_idx in range(num_days):
        use_d24[d_idx] = model.NewBoolVar(f"use_d24_{d_idx}")
        for pid in p1_pool:
            x_p1[(pid, d_idx)] = model.NewBoolVar(f"p1_{pid}_{d_idx}")
        for pid in p2_pool:
            x_p2[(pid, d_idx)] = model.NewBoolVar(f"p2_{pid}_{d_idx}")
        for pid in driver_pool:
            x_dg[(pid, d_idx)] = model.NewBoolVar(f"dg_{pid}_{d_idx}")
            x_dn[(pid, d_idx)] = model.NewBoolVar(f"dn_{pid}_{d_idx}")
            x_d24[(pid, d_idx)] = model.NewBoolVar(f"d24_{pid}_{d_idx}")

    # Yardımcı günlük özet değişkenleri (is_24, is_12, works)
    is_24: Dict[Tuple[str, int], cp_model.IntVar] = {}
    is_12: Dict[Tuple[str, int], cp_model.IntVar] = {}
    works: Dict[Tuple[str, int], cp_model.IntVar] = {}

    for pid in pids:
        for d_idx in range(num_days):
            terms_24 = [v for v in (x_p1.get((pid, d_idx)), x_p2.get((pid, d_idx)), x_d24.get((pid, d_idx))) if v is not None]
            terms_12 = [v for v in (x_dg.get((pid, d_idx)), x_dn.get((pid, d_idx))) if v is not None]

            v24 = model.NewBoolVar(f"is24_{pid}_{d_idx}")
            v12 = model.NewBoolVar(f"is12_{pid}_{d_idx}")
            vw = model.NewBoolVar(f"works_{pid}_{d_idx}")

            if terms_24:
                model.Add(sum(terms_24) == v24)
            else:
                model.Add(v24 == 0)

            if terms_12:
                model.Add(sum(terms_12) == v12)
            else:
                model.Add(v12 == 0)

            # H2: Aynı personel aynı günde en fazla 1 görev alabilir (çakışma yok, 2x12s=24s hilesi yok)
            model.Add(v24 + v12 == vw)
            is_24[(pid, d_idx)] = v24
            is_12[(pid, d_idx)] = v12
            works[(pid, d_idx)] = vw

    # H1: Zorunlu ambulans ekip yapısı (her gün 1 Paramedik + 1 ATT + (1x24s veya 1x12s gündüz + 1x12s gece))
    for d_idx in range(num_days):
        model.Add(sum(x_p1[(pid, d_idx)] for pid in p1_pool) == 1)
        model.Add(sum(x_p2[(pid, d_idx)] for pid in p2_pool) == 1)
        model.Add(sum(x_d24[(pid, d_idx)] for pid in driver_pool) == use_d24[d_idx])
        model.Add(sum(x_dg[(pid, d_idx)] for pid in driver_pool) == 1 - use_d24[d_idx])
        model.Add(sum(x_dn[(pid, d_idx)] for pid in driver_pool) == 1 - use_d24[d_idx])

    # H3: Gerçek 09:00 / 21:00 saatleri üzerinden dinlenme kuralları
    for pid in pids:
        p_carry = carry_map.get(pid, {})
        prev_day_task = p_carry.get(month_start - timedelta(days=1))
        if prev_day_task in TWENTY_FOUR_TASKS:
            # Önceki ayın son günü 24s tuttuysa (ayın 1'i 09:00 biter) -> 24s dinlenme -> gün 0 boş
            model.Add(works[(pid, 0)] == 0)
        elif prev_day_task == "surucu_gece":
            # Önceki ayın son günü gece (21:00-09:00) -> gün 0'da 09:00 başlayan görev alamaz (gündüz veya 24s yasak)
            model.Add(is_24[(pid, 0)] == 0)
            if (pid, 0) in x_dg:
                model.Add(x_dg[(pid, 0)] == 0)

        for d_idx in range(num_days - 1):
            # 24s nöbet sonrası en az 24 saat dinlenme -> ertesi gün hiçbir nöbet başlayamaz
            model.Add(is_24[(pid, d_idx)] + works[(pid, d_idx + 1)] <= 1)
            # Gece nöbetinden (21:00-09:00) sonra ertesi gün 09:00 başlayan görev (gündüz veya 24s) yasak
            if (pid, d_idx) in x_dn:
                next_09_terms = [is_24[(pid, d_idx + 1)]]
                if (pid, d_idx + 1) in x_dg:
                    next_09_terms.append(x_dg[(pid, d_idx + 1)])
                model.Add(x_dn[(pid, d_idx)] + sum(next_09_terms) <= 1)

    # H4: Sürücü en fazla 3 gün üst üste 12 saatlik nöbet tutabilir (carryover dahil)
    for pid in driver_pool:
        p_carry = carry_map.get(pid, {})

        def _is_12_at(offset_from_start: int):
            if offset_from_start < 0:
                dt = month_start + timedelta(days=offset_from_start)
                return 1 if p_carry.get(dt) in TWELVE_TASKS else 0
            return is_12[(pid, offset_from_start)]

        for start_off in range(-3, num_days - 3):
            window = [_is_12_at(start_off + k) for k in range(4)]
            # Sabit + değişken toplamı <= 3
            if any(not isinstance(w, int) for w in window):
                model.Add(sum(window) <= 3)

    # H5: Aylık maksimum gün aşırı 24s nöbet limiti (ay geçişleri dahil)
    ga_totals: Dict[str, cp_model.IntVar] = {}
    for pid in pids:
        p_carry = carry_map.get(pid, {})
        ga_vars: List[cp_model.IntVar] = []
        for d_idx in range(num_days):
            if d_idx >= 2:
                ga = model.NewBoolVar(f"ga_{pid}_{d_idx}")
                model.Add(ga >= is_24[(pid, d_idx)] + is_24[(pid, d_idx - 2)] - 1)
                model.Add(ga <= is_24[(pid, d_idx)])
                model.Add(ga <= is_24[(pid, d_idx - 2)])
                ga_vars.append(ga)
            else:
                prev_dt = days[d_idx] - timedelta(days=2)
                if p_carry.get(prev_dt) in TWENTY_FOUR_TASKS:
                    # prev_dt zaten 24s ise d_idx günü 24s olması doğrudan 1 gün aşırı sayılır
                    ga_vars.append(is_24[(pid, d_idx)])
        ga_sum = model.NewIntVar(0, num_days, f"ga_total_{pid}")
        model.Add(ga_sum == sum(ga_vars))
        ga_totals[pid] = ga_sum
        if not relax_gun_asiri:
            model.Add(ga_sum <= max(0, int(max_gun_asiri)))

    # H6: Yıllık izin kuralları (kesin, istisnasız)
    for pid in pids:
        lc = leave_constraints[pid]
        for d_idx, dt in enumerate(days):
            if dt in lc.leave_days or dt in lc.pre_empty_days:
                model.Add(works[(pid, d_idx)] == 0)
            if dt in lc.mandatory_pre_days or dt in lc.mandatory_post_days:
                model.Add(works[(pid, d_idx)] == 1)

    # H7: 24s sağlık personeli için maksimum dinlenme süresi (yıllık izin dönemleri hariç)
    max_gap = max(1, int(saglikci_max_nobet_araligi))
    if not relax_max_gap:
        for pid in pids:
            if not is_health_role(pmap[pid]):
                continue
            lc = leave_constraints[pid]
            p_carry = carry_map.get(pid, {})
            carry_dates = sorted(p_carry.keys())

            # Ay geçişi devamlılığı: son carryover nöbetinden itibaren max_gap + 1 gün içinde nöbet
            if carry_dates:
                last_c = carry_dates[-1]
                days_already_off = (month_start - last_c).days - 1
                if 0 <= days_already_off <= max_gap:
                    win_len = max_gap + 1 - days_already_off
                    span_dates = [last_c + timedelta(days=k) for k in range(1, (month_start - last_c).days + win_len)]
                    if not any(sd in lc.gap_exempt_days for sd in span_dates):
                        end_idx = min(num_days, win_len)
                        if end_idx > 0:
                            model.Add(sum(works[(pid, i)] for i in range(0, end_idx)) >= 1)

            # Ay içi tüm (max_gap + 1) uzunluklu normal pencereler (09:00 bitiş -> 09:00 başlangıç = M*24 saat)
            window_size = max_gap + 1
            for start_idx in range(0, num_days - window_size + 1):
                win_dates = days[start_idx:start_idx + window_size]
                if any(wd in lc.gap_exempt_days for wd in win_dates):
                    continue
                model.Add(sum(works[(pid, i)] for i in range(start_idx, start_idx + window_size)) >= 1)

            # Gerçek vardiya bitiş saati hassasiyeti: sağlık personeli gündüz (09:00-21:00) tuttuysa
            # 21:00'de biter; M+1 gün sonraki 09:00'a kadar geçen süre M*24+12 > M*24 saat olur.
            # Bu nedenle gündüz vardiyası sonrası en geç M gün içinde yeni nöbet başlamalıdır.
            if pid in driver_pool:
                for d_idx in range(0, num_days - max_gap):
                    win_dates = days[d_idx + 1:d_idx + max_gap + 1]
                    if any(wd in lc.gap_exempt_days for wd in win_dates):
                        continue
                    model.Add(
                        sum(works[(pid, i)] for i in range(d_idx + 1, d_idx + max_gap + 1)) >= x_dg[(pid, d_idx)]
                    )

    # H8: Sürücü 1-15 ve 16-son zorunlu dönem nöbet hedefleri (yalnızca `surucu` kadrosu)
    if not relax_driver_minimums:
        for pid in surucu_ids:
            p = pmap[pid]
            h1 = p.get("nobet_hedef_1_15")
            h2 = p.get("nobet_hedef_16_son")
            if h1 is not None and int(h1) > 0:
                h1_vars = [
                    x_dg[(pid, i)] + x_dn[(pid, i)] + x_d24[(pid, i)]
                    for i, dt in enumerate(days) if dt.day <= 15
                ]
                model.Add(sum(h1_vars) >= int(h1))
            if h2 is not None and int(h2) > 0:
                h2_vars = [
                    x_dg[(pid, i)] + x_dn[(pid, i)] + x_d24[(pid, i)]
                    for i, dt in enumerate(days) if dt.day >= 16
                ]
                model.Add(sum(h2_vars) >= int(h2))

    # ==================== AMAÇ FONKSİYONU (HİYERARŞİK ADALET & ÖNCELİKLER) ====================
    obj_terms: List[cp_model.LinearExpr] = []

    for pid in pids:
        p = pmap[pid]
        tur = p.get("personel_turu")
        target_h = max(0, int(targets.get(pid, p.get("hedef_saat", 0) or 0)))
        wants_ot = bool(p.get("fazla_mesai", False))
        max_possible_h = num_days * 24

        # Toplam aylık çalışma saati (sağlıkçının sürücü saatleri dahil!)
        hours_var = model.NewIntVar(0, max_possible_h, f"hours_{pid}")
        model.Add(
            hours_var == sum(24 * is_24[(pid, i)] + 12 * is_12[(pid, i)] for i in range(num_days))
        )

        # Zorunlu mesai açığı (deficit) ve fazla mesai (overtime)
        deficit_var = model.NewIntVar(0, max(target_h, 1), f"deficit_{pid}")
        overtime_var = model.NewIntVar(0, max_possible_h, f"ot_{pid}")
        model.Add(hours_var + deficit_var - overtime_var == target_h)

        # Tier 1: Zorunlu mesai tamamlama (sürücü zorunlu mesaisi > sağlık zorunlu mesaisi > sürücü fazla mesaisi)
        def_blocks = model.NewIntVar(0, (target_h // 12) + 1, f"def_blk_{pid}")
        model.Add(def_blocks * 12 >= deficit_var)
        if tur == "surucu":
            obj_terms.append(deficit_var * W_DRIVER_DEFICIT_HR)
            _add_convex_cost(model, def_blocks, min(14, (target_h // 12) + 1), W_DRIVER_DEFICIT_QUAD, f"defq_{pid}", obj_terms)
        else:
            obj_terms.append(deficit_var * W_HEALTH_DEFICIT_HR)
            _add_convex_cost(model, def_blocks, min(14, (target_h // 12) + 1), W_HEALTH_DEFICIT_QUAD, f"defq_{pid}", obj_terms)

        # Tier 2 & 3: Fazla mesai (istemeyenler korunur, isteyenler arasında adil dağıtılır)
        ot_blocks = model.NewIntVar(0, (max_possible_h // 12) + 1, f"ot_blk_{pid}")
        model.Add(ot_blocks * 12 >= overtime_var)
        if wants_ot:
            obj_terms.append(overtime_var * W_OT_WANTING_HR)
            _add_convex_cost(model, ot_blocks, 14, W_OT_WANTING_QUAD, f"otwq_{pid}", obj_terms)
        else:
            obj_terms.append(overtime_var * W_OT_NON_WANTING_HR)
            _add_convex_cost(model, ot_blocks, 14, W_OT_NON_WANTING_QUAD, f"otnq_{pid}", obj_terms)

        # Tier 3b: Sürücü yetkili sağlık personeli sürücü görevlerinde 24s öncelikli; normal sürücü öncelikli
        if pid in driver_pool:
            if is_health_role(p):
                hd24_cnt = sum(x_d24[(pid, i)] for i in range(num_days))
                hd12_cnt = sum(x_dg[(pid, i)] + x_dn[(pid, i)] for i in range(num_days))
                obj_terms.append(hd24_cnt * W_HEALTH_DRIVER_24)
                obj_terms.append(hd12_cnt * W_HEALTH_DRIVER_12)
            else:
                # Normal sürücüde kişisel 12/24s tercihi KULLANILMAZ (Bölüm 4.1).
                # Küçük bir eşitlik bozucu ile normal şartlarda dengeli 12s vardiyaları destekler,
                # ihtiyaç veya mesai dengesi gerektirdiğinde 24s'ye serbestçe geçer.
                drv24_cnt = sum(x_d24[(pid, i)] for i in range(num_days))
                obj_terms.append(drv24_cnt * W_NORMAL_DRIVER_24_TIE)

        # Tier 4: Personel tercihleri ("nöbet istemiyorum" ve "nöbet tutmak istiyorum")
        p_leaves = leaves.get(pid, {})
        lc = leave_constraints[pid]
        for i, dt in enumerate(days):
            st = p_leaves.get(dt.isoformat())
            if st == "nobet_istemiyor":
                obj_terms.append(works[(pid, i)] * W_UNWANTED_DAY)
            elif st == "nobet_istiyor" and dt not in lc.leave_days and dt not in lc.pre_empty_days:
                obj_terms.append((1 - works[(pid, i)]) * W_WANTED_DAY_MISS)

        # Tier 5: Aylık adalet — Hafta sonu (Cts + Paz + toplam), resmi tatil, gündüz/gece, gün aşırı
        sat_indices = [i for i, dt in enumerate(days) if dt.weekday() == 5]
        sun_indices = [i for i, dt in enumerate(days) if dt.weekday() == 6]
        wk_indices = sat_indices + sun_indices
        hol_indices = [i for i, dt in enumerate(days) if dt.isoformat() in holidays]

        if wk_indices:
            wk_cnt = model.NewIntVar(0, len(wk_indices), f"wk_{pid}")
            model.Add(wk_cnt == sum(works[(pid, i)] for i in wk_indices))
            _add_convex_cost(model, wk_cnt, len(wk_indices), W_WEEKEND_QUAD, f"wkq_{pid}", obj_terms)

        if sat_indices:
            sat_cnt = model.NewIntVar(0, len(sat_indices), f"sat_{pid}")
            model.Add(sat_cnt == sum(works[(pid, i)] for i in sat_indices))
            _add_convex_cost(model, sat_cnt, len(sat_indices), W_SAT_SUN_QUAD, f"satq_{pid}", obj_terms)

        if sun_indices:
            sun_cnt = model.NewIntVar(0, len(sun_indices), f"sun_{pid}")
            model.Add(sun_cnt == sum(works[(pid, i)] for i in sun_indices))
            _add_convex_cost(model, sun_cnt, len(sun_indices), W_SAT_SUN_QUAD, f"sunq_{pid}", obj_terms)

        if hol_indices:
            hol_cnt = model.NewIntVar(0, len(hol_indices), f"hol_{pid}")
            model.Add(hol_cnt == sum(works[(pid, i)] for i in hol_indices))
            _add_convex_cost(model, hol_cnt, len(hol_indices), W_HOLIDAY_QUAD, f"holq_{pid}", obj_terms)

        # Sürücü gündüz/gece dengesi ve 3 aynı vardiya serisi yumuşak dengesi
        if pid in driver_pool and tur == "surucu":
            g_cnt = model.NewIntVar(0, num_days, f"gcnt_{pid}")
            n_cnt = model.NewIntVar(0, num_days, f"ncnt_{pid}")
            model.Add(g_cnt == sum(x_dg[(pid, i)] for i in range(num_days)))
            model.Add(n_cnt == sum(x_dn[(pid, i)] for i in range(num_days)))
            dn_diff = model.NewIntVar(0, num_days, f"dndiff_{pid}")
            model.AddAbsEquality(dn_diff, g_cnt - n_cnt)
            obj_terms.append(dn_diff * W_DRIVER_DN_IMBALANCE)

            for i in range(num_days - 2):
                s_g = model.NewBoolVar(f"sg3_{pid}_{i}")
                model.Add(s_g >= x_dg[(pid, i)] + x_dg[(pid, i + 1)] + x_dg[(pid, i + 2)] - 2)
                obj_terms.append(s_g * W_DRIVER_STREAK_3)
                s_n = model.NewBoolVar(f"sn3_{pid}_{i}")
                model.Add(s_n >= x_dn[(pid, i)] + x_dn[(pid, i + 1)] + x_dn[(pid, i + 2)] - 2)
                obj_terms.append(s_n * W_DRIVER_STREAK_3)

        # Gün aşırı sayısını makul seviyede tut ve adil dağıt
        obj_terms.append(ga_totals[pid] * W_GUN_ASIRI_UNIT)
        _add_convex_cost(model, ga_totals[pid], min(6, max(1, max_gun_asiri)), W_GUN_ASIRI_QUAD, f"gaq_{pid}", obj_terms)

    model.Minimize(sum(obj_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(0.0001, float(time_limit_seconds))
    solver.parameters.num_search_workers = min(4, max(1, os.cpu_count() or 2))
    solver.parameters.random_seed = 42
    # Göreli boşluk kapatılır; yalnızca en alt katman eşitlik bozucusundan küçük mutlak boşluk kullanılır,
    # böylece üst öncelik katmanları (mesai, fazla mesai, tercihler) hiçbir zaman feda edilmez.
    solver.parameters.relative_gap_limit = 0.0
    solver.parameters.absolute_gap_limit = 50.0

    raw_status = solver.Solve(model)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    if raw_status == cp_model.OPTIMAL:
        status_str = "optimal"
    elif raw_status == cp_model.FEASIBLE:
        status_str = "feasible"
    elif raw_status == cp_model.INFEASIBLE:
        return "infeasible", None, elapsed_ms, None
    else:
        return "timeout", None, elapsed_ms, None

    gunler: List[ShiftDay] = []
    for i, dt in enumerate(days):
        p1 = next((pid for pid in p1_pool if solver.Value(x_p1[(pid, i)]) == 1), None)
        p2 = next((pid for pid in p2_pool if solver.Value(x_p2[(pid, i)]) == 1), None)
        d24 = next((pid for pid in driver_pool if solver.Value(x_d24[(pid, i)]) == 1), None)
        dg = None if d24 else next((pid for pid in driver_pool if solver.Value(x_dg[(pid, i)]) == 1), None)
        dn = None if d24 else next((pid for pid in driver_pool if solver.Value(x_dn[(pid, i)]) == 1), None)
        gunler.append(
            ShiftDay(
                tarih=dt.isoformat(),
                saglikci_1=p1,
                saglikci_2=p2,
                surucu_gunduz=dg,
                surucu_gece=dn,
                surucu_24=d24,
            )
        )

    assignments = build_assignments_from_days(gunler)
    schedule = MonthlySchedule(
        yil=yil,
        ay=ay,
        gunler=gunler,
        assignments=assignments,
        ihlaller=[],
        solver_status=status_str,
    )
    return status_str, schedule, elapsed_ms, float(solver.ObjectiveValue())


def solve_monthly_schedule(
    yil: int,
    ay: int,
    personnel: List[dict],
    leaves: Dict[str, Dict[str, str]],
    max_gun_asiri: int = DEFAULT_MAX_GUN_ASIRI,
    holidays: Optional[set] = None,
    carryover_days: Optional[List[dict]] = None,
    targets: Optional[Dict[str, int]] = None,
    saglikci_max_nobet_araligi: int = DEFAULT_SAGLIKCI_MAX_GAP,
    time_limit_seconds: float = 8.0,
) -> SolveResult:
    """Tam aylık CP-SAT optimizasyonunu yürütür, bağımsız doğrular ve çözümsüzlükte gerekçe/alternatif üretir."""
    from engine.explainer import diagnose_infeasibility

    hol_set = set(holidays or set())
    active = [p for p in personnel if p.get("aktif", True)]
    eff_targets = {
        p["id"]: max(0, int((targets or {}).get(p["id"], p.get("hedef_saat", 0) or 0)))
        for p in active
    }

    status, schedule, elapsed_ms, obj_val = _build_and_solve_core(
        yil=yil,
        ay=ay,
        personnel=personnel,
        leaves=leaves,
        holidays=hol_set,
        carryover_days=carryover_days,
        targets=eff_targets,
        saglikci_max_nobet_araligi=saglikci_max_nobet_araligi,
        max_gun_asiri=max_gun_asiri,
        time_limit_seconds=time_limit_seconds,
    )

    if status == "timeout":
        return SolveResult(
            status="timeout",
            schedule=None,
            errors=[
                f"Çözücü belirlenen süre ({time_limit_seconds:.1f} sn) içinde geçerli bir sonuca ulaşamadı (zaman aşımı). "
                "Bu durum çözüm olmadığı anlamına gelmez; süreyi artırarak tekrar deneyebilirsiniz."
            ],
            diagnostics=[{
                "kod": "solver_timeout",
                "tur": "timeout",
                "mesaj": "Çözücü zaman aşımına uğradı; problemin çözümsüz olduğu kanıtlanmadı.",
            }],
            alternatives=[{
                "id": "increase_timeout",
                "baslik": "Çözüm süresini artırarak yeniden dene",
                "aciklama": "Daha uzun zaman limiti ile aynı kesin kurallar korunarak yeniden çözüm aranır.",
                "etkilenen_kurallar": [],
                "onerilen_parametreler": {"time_limit_seconds": min(30.0, max(15.0, time_limit_seconds * 2))},
            }],
            solve_time_ms=elapsed_ms,
        )

    if status == "infeasible" or schedule is None:
        diag = diagnose_infeasibility(
            yil=yil,
            ay=ay,
            personnel=personnel,
            leaves=leaves,
            holidays=hol_set,
            carryover_days=carryover_days,
            targets=eff_targets,
            saglikci_max_nobet_araligi=saglikci_max_nobet_araligi,
            max_gun_asiri=max_gun_asiri,
        )
        return SolveResult(
            status="infeasible",
            schedule=None,
            errors=diag["errors"],
            diagnostics=diag["diagnostics"],
            alternatives=diag["alternatives"],
            solve_time_ms=elapsed_ms,
        )

    # Bağımsız doğrulama motorundan geçir (Bölüm 10)
    validation = validate_schedule(
        schedule_doc=schedule.model_dump(),
        personnel=personnel,
        leaves=leaves,
        carryover_days=carryover_days,
        targets=eff_targets,
        saglikci_max_nobet_araligi=saglikci_max_nobet_araligi,
        max_gun_asiri=max_gun_asiri,
    )

    hard_msgs = [v["mesaj"] for v in validation["hard"]]
    soft_msgs = [v["mesaj"] for v in validation["soft"]]
    info_msgs = [v["mesaj"] for v in validation["info"]]

    # Karma eski/yeni rol varsa bilgilendir
    has_new = any(p.get("personel_turu") in ("paramedik", "att") for p in active)
    legacy_leftovers = [p for p in active if has_new and p.get("personel_turu") in ("saglikci", "saglikci_surucu")]
    for lp in legacy_leftovers:
        soft_msgs.append(
            f"{lp['ad_soyad']} eski personel türünde ('{lp['personel_turu']}') olduğu için otomatik planlamaya dahil edilmedi; "
            "Personeller sayfasından Paramedik veya ATT olarak güncelleyin."
        )

    schedule.ihlaller = hard_msgs[:]
    return SolveResult(
        status=status,
        schedule=schedule,
        errors=hard_msgs,
        warnings=soft_msgs + info_msgs,
        solve_time_ms=elapsed_ms,
        objective_value=obj_val,
        validation=validation,
    )
