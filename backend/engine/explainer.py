"""Çözümsüzlük analizi: matematiksel ön kontrol, CP-SAT UNSAT Core ve doğrulanmış çözüm alternatifleri."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional, Set, Tuple

from ortools.sat.python import cp_model

from engine.constants import (
    DEFAULT_MAX_GUN_ASIRI,
    DEFAULT_SAGLIKCI_MAX_GAP,
    SLOT_TO_TASK,
    SLOTS_ORDER,
    TWELVE_TASKS,
    TWENTY_FOUR_TASKS,
    is_driver_eligible,
    is_health_role,
    iter_days,
)
from engine.leave_rules import (
    AnnualLeaveConstraints,
    derive_leave_constraints,
    get_person_annual_leave_dates,
)


def _parse_carryover(carryover_days: Optional[List[dict]], month_start: date) -> Dict[str, Dict[date, str]]:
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


def _run_unsat_core_analysis(
    days: List[date],
    active: List[dict],
    leaves: Dict[str, Dict[str, str]],
    carry_map: Dict[str, Dict[date, str]],
    leave_constraints: Dict[str, AnnualLeaveConstraints],
    saglikci_max_gap: int,
    max_gun_asiri: int,
) -> List[dict]:
    """CP-SAT assumptions ile çelişen kısıt kümesini bulur ve gerekirse tek tek eleme ile daraltır."""
    num_days = len(days)
    month_start = days[0]
    pmap = {p["id"]: p for p in active}
    pids = [p["id"] for p in active]
    paramedik_ids = [p["id"] for p in active if p.get("personel_turu") == "paramedik"]
    att_ids = [p["id"] for p in active if p.get("personel_turu") == "att"]
    legacy_health_ids = [p["id"] for p in active if p.get("personel_turu") in ("saglikci", "saglikci_surucu")]
    legacy_mode = (not paramedik_ids) and (not att_ids) and bool(legacy_health_ids)
    p1_pool = list(legacy_health_ids) if legacy_mode else list(paramedik_ids)
    p2_pool = list(legacy_health_ids) if legacy_mode else list(att_ids)
    driver_pool = [p["id"] for p in active if is_driver_eligible(p)]
    surucu_ids = [p["id"] for p in active if p.get("personel_turu") == "surucu"]

    if not p1_pool or not p2_pool or not driver_pool:
        return []

    model = cp_model.CpModel()
    assumptions: List[cp_model.IntVar] = []
    assumption_meta: Dict[int, dict] = {}

    def _new_assumption(code: str, mesaj: str, tarih: Optional[str] = None, personel_id: Optional[str] = None) -> cp_model.IntVar:
        lit = model.NewBoolVar(f"asm_{len(assumptions)}_{code}")
        assumptions.append(lit)
        assumption_meta[lit.Index()] = {
            "kod": code,
            "tur": "conflict",
            "tarih": tarih,
            "personel_id": personel_id,
            "mesaj": mesaj,
        }
        return lit

    x_p1, x_p2, x_dg, x_dn, x_d24, use_d24 = {}, {}, {}, {}, {}, {}
    for d_idx in range(num_days):
        use_d24[d_idx] = model.NewBoolVar(f"u24_{d_idx}")
        for pid in p1_pool:
            x_p1[(pid, d_idx)] = model.NewBoolVar(f"p1_{pid}_{d_idx}")
        for pid in p2_pool:
            x_p2[(pid, d_idx)] = model.NewBoolVar(f"p2_{pid}_{d_idx}")
        for pid in driver_pool:
            x_dg[(pid, d_idx)] = model.NewBoolVar(f"dg_{pid}_{d_idx}")
            x_dn[(pid, d_idx)] = model.NewBoolVar(f"dn_{pid}_{d_idx}")
            x_d24[(pid, d_idx)] = model.NewBoolVar(f"d24_{pid}_{d_idx}")

    is_24, is_12, works = {}, {}, {}
    for pid in pids:
        for d_idx in range(num_days):
            t24 = [v for v in (x_p1.get((pid, d_idx)), x_p2.get((pid, d_idx)), x_d24.get((pid, d_idx))) if v is not None]
            t12 = [v for v in (x_dg.get((pid, d_idx)), x_dn.get((pid, d_idx))) if v is not None]
            v24 = model.NewBoolVar(f"i24_{pid}_{d_idx}")
            v12 = model.NewBoolVar(f"i12_{pid}_{d_idx}")
            vw = model.NewBoolVar(f"w_{pid}_{d_idx}")
            model.Add(sum(t24) == v24) if t24 else model.Add(v24 == 0)
            model.Add(sum(t12) == v12) if t12 else model.Add(v12 == 0)
            model.Add(v24 + v12 == vw)
            is_24[(pid, d_idx)] = v24
            is_12[(pid, d_idx)] = v12
            works[(pid, d_idx)] = vw

    # Zorunlu günlük ekip kapsamı (gün bazlı assumption ile hangi günün tıkandığını gör)
    for d_idx, dt in enumerate(days):
        t_iso = dt.isoformat()
        a_p1 = _new_assumption("crew_paramedik", f"{t_iso}: Paramedik kadrosu doldurulamıyor", tarih=t_iso)
        a_p2 = _new_assumption("crew_att", f"{t_iso}: ATT kadrosu doldurulamıyor", tarih=t_iso)
        a_dr = _new_assumption("crew_surucu", f"{t_iso}: Sürücü kadrosu (24s veya 12s+12s) doldurulamıyor", tarih=t_iso)
        model.Add(sum(x_p1[(pid, d_idx)] for pid in p1_pool) == 1).OnlyEnforceIf(a_p1)
        model.Add(sum(x_p2[(pid, d_idx)] for pid in p2_pool) == 1).OnlyEnforceIf(a_p2)
        model.Add(sum(x_d24[(pid, d_idx)] for pid in driver_pool) == use_d24[d_idx]).OnlyEnforceIf(a_dr)
        model.Add(sum(x_dg[(pid, d_idx)] for pid in driver_pool) == 1 - use_d24[d_idx]).OnlyEnforceIf(a_dr)
        model.Add(sum(x_dn[(pid, d_idx)] for pid in driver_pool) == 1 - use_d24[d_idx]).OnlyEnforceIf(a_dr)

    # Dinlenme ve 12s ardışık gün (çekirdek sert kurallar)
    for pid in pids:
        p_carry = carry_map.get(pid, {})
        prev_t = p_carry.get(month_start - timedelta(days=1))
        if prev_t in TWENTY_FOUR_TASKS:
            a_c = _new_assumption("carryover_rest", f"{pmap[pid]['ad_soyad']}: Ay geçişi 24s dinlenme kısıtı (ayın 1'i)", tarih=month_start.isoformat(), personel_id=pid)
            model.Add(works[(pid, 0)] == 0).OnlyEnforceIf(a_c)
        elif prev_t == "surucu_gece":
            a_c = _new_assumption("carryover_rest", f"{pmap[pid]['ad_soyad']}: Ay geçişi gece nöbeti sonrası dinlenme kısıtı", tarih=month_start.isoformat(), personel_id=pid)
            model.Add(is_24[(pid, 0)] == 0).OnlyEnforceIf(a_c)
            if (pid, 0) in x_dg:
                model.Add(x_dg[(pid, 0)] == 0).OnlyEnforceIf(a_c)

        for d_idx in range(num_days - 1):
            model.Add(is_24[(pid, d_idx)] + works[(pid, d_idx + 1)] <= 1)
            if (pid, d_idx) in x_dn:
                nxt = [is_24[(pid, d_idx + 1)]]
                if (pid, d_idx + 1) in x_dg:
                    nxt.append(x_dg[(pid, d_idx + 1)])
                model.Add(x_dn[(pid, d_idx)] + sum(nxt) <= 1)

    for pid in driver_pool:
        p_carry = carry_map.get(pid, {})
        a_consec = _new_assumption("driver_consec_3", f"{pmap[pid]['ad_soyad']}: Sürücü max 3 ardışık 12s kuralı", personel_id=pid)

        def _is_12_at(off: int):
            if off < 0:
                return 1 if p_carry.get(month_start + timedelta(days=off)) in TWELVE_TASKS else 0
            return is_12[(pid, off)]

        for start_off in range(-3, num_days - 3):
            win = [_is_12_at(start_off + k) for k in range(4)]
            if any(not isinstance(w, int) for w in win):
                model.Add(sum(win) <= 3).OnlyEnforceIf(a_consec)

    # Gün aşırı limiti
    for pid in pids:
        p_carry = carry_map.get(pid, {})
        ga_vars = []
        for d_idx in range(num_days):
            if d_idx >= 2:
                ga = model.NewBoolVar(f"dga_{pid}_{d_idx}")
                model.Add(ga >= is_24[(pid, d_idx)] + is_24[(pid, d_idx - 2)] - 1)
                model.Add(ga <= is_24[(pid, d_idx)])
                model.Add(ga <= is_24[(pid, d_idx - 2)])
                ga_vars.append(ga)
            else:
                if p_carry.get(days[d_idx] - timedelta(days=2)) in TWENTY_FOUR_TASKS:
                    ga_vars.append(is_24[(pid, d_idx)])
        a_ga = _new_assumption("max_gun_asiri", f"{pmap[pid]['ad_soyad']}: Aylık maksimum gün aşırı limiti ({max_gun_asiri})", personel_id=pid)
        model.Add(sum(ga_vars) <= max(0, int(max_gun_asiri))).OnlyEnforceIf(a_ga)

    # Yıllık izin kısıtları (yalnızca teşhis için assumption ile etiketlenir, asla otomatik gevşetilmez)
    for pid in pids:
        lc = leave_constraints[pid]
        name = pmap[pid]["ad_soyad"]
        if lc.leave_days:
            a_lv = _new_assumption("annual_leave", f"{name}: Yıllık izin günleri ({len(lc.leave_days)} gün)", personel_id=pid)
            for i, dt in enumerate(days):
                if dt in lc.leave_days:
                    model.Add(works[(pid, i)] == 0).OnlyEnforceIf(a_lv)
        if lc.pre_empty_days:
            a_pe = _new_assumption("leave_pre_empty", f"{name}: Yıllık izin öncesi 3 boş gün kuralı", personel_id=pid)
            for i, dt in enumerate(days):
                if dt in lc.pre_empty_days:
                    model.Add(works[(pid, i)] == 0).OnlyEnforceIf(a_pe)
        for req_d in sorted(lc.mandatory_pre_days):
            a_mp = _new_assumption("leave_mandatory_pre", f"{name}: {req_d.isoformat()} yıllık izin öncesi (-4 gün) zorunlu nöbeti", tarih=req_d.isoformat(), personel_id=pid)
            model.Add(works[(pid, (req_d - month_start).days)] == 1).OnlyEnforceIf(a_mp)
        for req_d in sorted(lc.mandatory_post_days):
            a_po = _new_assumption("leave_mandatory_post", f"{name}: {req_d.isoformat()} yıllık izin sonrası (+1 gün) zorunlu nöbeti", tarih=req_d.isoformat(), personel_id=pid)
            model.Add(works[(pid, (req_d - month_start).days)] == 1).OnlyEnforceIf(a_po)

    # Maksimum dinlenme aralığı
    max_gap = max(1, int(saglikci_max_gap))
    window_size = max_gap + 1
    for pid in pids:
        if not is_health_role(pmap[pid]):
            continue
        lc = leave_constraints[pid]
        a_gap = _new_assumption(
            "saglikci_max_gap",
            f"{pmap[pid]['ad_soyad']}: Maksimum dinlenme süresi ({max_gap} gün) kısıtı",
            personel_id=pid,
        )
        p_carry = carry_map.get(pid, {})
        carry_dates = sorted(p_carry.keys())
        if carry_dates:
            last_c = carry_dates[-1]
            off_days = (month_start - last_c).days - 1
            if 0 <= off_days <= max_gap:
                wlen = max_gap + 1 - off_days
                span = [last_c + timedelta(days=k) for k in range(1, (month_start - last_c).days + wlen)]
                if not any(sd in lc.gap_exempt_days for sd in span):
                    end_i = min(num_days, wlen)
                    if end_i > 0:
                        model.Add(sum(works[(pid, i)] for i in range(0, end_i)) >= 1).OnlyEnforceIf(a_gap)
        for s_i in range(0, num_days - window_size + 1):
            w_dates = days[s_i:s_i + window_size]
            if any(wd in lc.gap_exempt_days for wd in w_dates):
                continue
            model.Add(sum(works[(pid, i)] for i in range(s_i, s_i + window_size)) >= 1).OnlyEnforceIf(a_gap)

    # Sürücü dönem hedefleri
    for pid in surucu_ids:
        p = pmap[pid]
        h1 = p.get("nobet_hedef_1_15")
        h2 = p.get("nobet_hedef_16_son")
        if h1 is not None and int(h1) > 0:
            a_h1 = _new_assumption("driver_min_h1", f"{p['ad_soyad']}: 1-15 dönemi sürücü hedefi ({int(h1)} nöbet)", personel_id=pid)
            model.Add(sum(x_dg[(pid, i)] + x_dn[(pid, i)] + x_d24[(pid, i)] for i, dt in enumerate(days) if dt.day <= 15) >= int(h1)).OnlyEnforceIf(a_h1)
        if h2 is not None and int(h2) > 0:
            a_h2 = _new_assumption("driver_min_h2", f"{p['ad_soyad']}: 16-son dönemi sürücü hedefi ({int(h2)} nöbet)", personel_id=pid)
            model.Add(sum(x_dg[(pid, i)] + x_dn[(pid, i)] + x_d24[(pid, i)] for i, dt in enumerate(days) if dt.day >= 16) >= int(h2)).OnlyEnforceIf(a_h2)

    model.AddAssumptions(assumptions)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 3.0
    solver.parameters.num_search_workers = 1  # UNSAT core çıkarımı tek iş parçacığında deterministik çalışır
    status = solver.Solve(model)
    if status != cp_model.INFEASIBLE:
        return []

    core_indices = list(solver.SufficientAssumptionsForInfeasibility())

    # UNSAT Core en küçük olmak zorunda değil; küçük çekirdeklerde tek tek çıkarma ile sadeleştir
    if 1 < len(core_indices) <= 12:
        lit_by_idx = {lit.Index(): lit for lit in assumptions}
        minimal = list(core_indices)
        for candidate_idx in list(core_indices):
            trial = [lit_by_idx[idx] for idx in minimal if idx != candidate_idx]
            model.ClearAssumptions()
            model.AddAssumptions(trial)
            s_try = cp_model.CpSolver()
            s_try.parameters.max_time_in_seconds = 0.5
            s_try.parameters.num_search_workers = 1
            if s_try.Solve(model) == cp_model.INFEASIBLE:
                minimal.remove(candidate_idx)
        core_indices = minimal

    return [assumption_meta[idx] for idx in core_indices if idx in assumption_meta]


def diagnose_infeasibility(
    yil: int,
    ay: int,
    personnel: List[dict],
    leaves: Dict[str, Dict[str, str]],
    holidays: Set[str],
    carryover_days: Optional[List[dict]],
    targets: Dict[str, int],
    saglikci_max_nobet_araligi: int = DEFAULT_SAGLIKCI_MAX_GAP,
    max_gun_asiri: int = DEFAULT_MAX_GUN_ASIRI,
) -> dict:
    """Çözümsüz bir ay için kesin nedenleri, UNSAT Core özetini ve doğrulanmış alternatifleri üretir."""
    from engine.cpsat_solver import _build_and_solve_core

    days = iter_days(yil, ay)
    month_start, month_end = days[0], days[-1]
    active = [p for p in personnel if p.get("aktif", True)]
    pmap = {p["id"]: p for p in active}

    paramedik_ids = [p["id"] for p in active if p.get("personel_turu") == "paramedik"]
    att_ids = [p["id"] for p in active if p.get("personel_turu") == "att"]
    legacy_health_ids = [p["id"] for p in active if p.get("personel_turu") in ("saglikci", "saglikci_surucu")]
    legacy_mode = (not paramedik_ids) and (not att_ids) and bool(legacy_health_ids)
    p1_pool = list(legacy_health_ids) if legacy_mode else list(paramedik_ids)
    p2_pool = list(legacy_health_ids) if legacy_mode else list(att_ids)
    driver_pool = [p["id"] for p in active if is_driver_eligible(p)]
    surucu_ids = [p["id"] for p in active if p.get("personel_turu") == "surucu"]

    diagnostics: List[dict] = []
    errors: List[str] = []
    alternatives: List[dict] = []

    # 1) Temel kadro yeterliliği ön kontrolleri
    if not p1_pool:
        msg = "Paramedik sayısı yetersiz (en az 1 aktif Paramedik gerekli)."
        errors.append(msg)
        diagnostics.append({"kod": "no_paramedik", "tur": "capacity", "mesaj": msg})
    elif len(p1_pool) == 1:
        msg = "Tek Paramedik ile 24 saat nöbet sonrası minimum 24 saat dinlenme kuralı nedeniyle her gün kapsam sağlanamaz (en az 2 Paramedik gerekli)."
        errors.append(msg)
        diagnostics.append({"kod": "insufficient_paramedik", "tur": "capacity", "mesaj": msg})

    if not p2_pool:
        msg = "ATT sayısı yetersiz (en az 1 aktif ATT gerekli)."
        errors.append(msg)
        diagnostics.append({"kod": "no_att", "tur": "capacity", "mesaj": msg})
    elif len(p2_pool) == 1 and not legacy_mode:
        msg = "Tek ATT ile 24 saat nöbet sonrası minimum 24 saat dinlenme kuralı nedeniyle her gün kapsam sağlanamaz (en az 2 ATT gerekli)."
        errors.append(msg)
        diagnostics.append({"kod": "insufficient_att", "tur": "capacity", "mesaj": msg})

    if not driver_pool:
        msg = "Sürücü sayısı yetersiz (en az 1 aktif sürücü veya sürücü yetkili personel gerekli)."
        errors.append(msg)
        diagnostics.append({"kod": "no_driver", "tur": "capacity", "mesaj": msg})
    elif len(driver_pool) == 1:
        msg = "Tek sürücü ile kesintisiz 24 saat ambulans sürücü kapsamı ve dinlenme kuralları sağlanamaz (en az 2 sürücü gerekli)."
        errors.append(msg)
        diagnostics.append({"kod": "insufficient_driver", "tur": "capacity", "mesaj": msg})

    # 2) Yıllık izin iç çakışmaları ve aynı günde zorunlu izin öncesi/sonrası çakışması
    carry_map = _parse_carryover(carryover_days, month_start)
    leave_constraints: Dict[str, AnnualLeaveConstraints] = {}
    for p in active:
        pid = p["id"]
        lc = derive_leave_constraints(get_person_annual_leave_dates(leaves, pid), month_start, month_end, p["ad_soyad"])
        leave_constraints[pid] = lc
        for c_msg in lc.internal_conflicts:
            errors.append(c_msg)
            diagnostics.append({"kod": "leave_internal_conflict", "tur": "leave", "personel_id": pid, "mesaj": c_msg})

    # Günlük müsaitlik (izin + 3 boş gün nedeniyle 0 müsait personel kalan günler)
    for role_label, pool in (("Paramedik", p1_pool), ("ATT", p2_pool), ("Sürücü", driver_pool)):
        if not pool:
            continue
        for dt in days:
            avail = [
                pid for pid in pool
                if dt not in leave_constraints[pid].leave_days and dt not in leave_constraints[pid].pre_empty_days
            ]
            if not avail:
                msg = f"{dt.isoformat()}: Müsait {role_label} kalmadı (tüm kadro yıllık izinde veya izin öncesi 3 boş gün içinde)."
                errors.append(msg)
                diagnostics.append({"kod": "zero_available", "tur": "leave", "tarih": dt.isoformat(), "mesaj": msg})

    # Aynı rolde iki kişinin aynı günde zorunlu izin öncesi/sonrası nöbeti çakışması
    if not legacy_mode:
        for role_label, pool in (("Paramedik", p1_pool), ("ATT", p2_pool)):
            by_day = defaultdict(list)
            for pid in pool:
                lc = leave_constraints[pid]
                for rd in lc.mandatory_pre_days | lc.mandatory_post_days:
                    by_day[rd].append(pid)
            for rd, r_pids in sorted(by_day.items()):
                non_drv = [pid for pid in r_pids if not is_driver_eligible(pmap[pid])]
                if len(non_drv) >= 2:
                    names = ", ".join(pmap[pid]["ad_soyad"] for pid in non_drv)
                    msg = (
                        f"{rd.isoformat()}: Birden fazla {role_label} ({names}) aynı gün yıllık izin öncesi/sonrası zorunlu nöbet "
                        "almak zorunda ancak günde yalnızca 1 {role_label} kadrosu vardır."
                    ).replace("{role_label}", role_label)
                    errors.append(msg)
                    diagnostics.append({"kod": "same_day_mandatory_leave_clash", "tur": "leave", "tarih": rd.isoformat(), "mesaj": msg})

    # Maksimum dinlenme aralığı kapasite uyumu (güvercin yuvası kontrolü)
    if not legacy_mode:
        for role_label, pool in (("Paramedik", p1_pool), ("ATT", p2_pool)):
            non_drv = [pid for pid in pool if not is_driver_eligible(pmap[pid])]
            if len(non_drv) > saglikci_max_nobet_araligi + 1:
                min_needed = len(non_drv) - 1
                msg = (
                    f"{len(non_drv)} aktif {role_label} ile maksimum {saglikci_max_nobet_araligi} gün dinlenme aralığı "
                    f"matematiksel olarak sağlanamaz ({saglikci_max_nobet_araligi + 1} günde en fazla {saglikci_max_nobet_araligi + 1} "
                    f"{role_label} nöbeti bulunur; en az {min_needed} gün aralık gerekir)."
                )
                errors.append(msg)
                diagnostics.append({"kod": "max_gap_pigeonhole", "tur": "capacity", "mesaj": msg})

    # 3) CP-SAT UNSAT Core analizi (ek/derin çakışmaları yakalar)
    if p1_pool and p2_pool and driver_pool and not any(d["kod"] == "leave_internal_conflict" for d in diagnostics):
        core_items = _run_unsat_core_analysis(
            days=days,
            active=active,
            leaves=leaves,
            carry_map=carry_map,
            leave_constraints=leave_constraints,
            saglikci_max_gap=saglikci_max_nobet_araligi,
            max_gun_asiri=max_gun_asiri,
        )
        for item in core_items:
            if item["mesaj"] not in errors:
                errors.append(item["mesaj"])
            diagnostics.append(item)

    if not errors:
        msg = "Belirlenen kesin kurallar (dinlenme süreleri, gün aşırı limiti, yıllık izin ve dönem hedefleri) aynı anda karşılanamadı."
        errors.append(msg)
        diagnostics.append({"kod": "infeasible_general", "tur": "conflict", "mesaj": msg})

    # 4) Doğrulanmış çözüm alternatifleri üret (yıllık izinler ASLA otomatik gevşetilmez!)
    if p1_pool and p2_pool and driver_pool and not any(d["kod"] == "leave_internal_conflict" for d in diagnostics):
        # Alternatif A: Gün aşırı limitini artırma
        for delta in (1, 2):
            cand_ga = max_gun_asiri + delta
            st, _, _, _ = _build_and_solve_core(
                yil, ay, personnel, leaves, holidays, carryover_days, targets,
                saglikci_max_nobet_araligi=saglikci_max_nobet_araligi,
                max_gun_asiri=cand_ga,
                time_limit_seconds=1.5,
            )
            if st in ("optimal", "feasible"):
                alternatives.append({
                    "id": f"increase_gun_asiri_{cand_ga}",
                    "baslik": f"Aylık gün aşırı limitini {max_gun_asiri} → {cand_ga} yap",
                    "aciklama": f"Gün aşırı nöbet limiti {cand_ga} yapıldığında tüm diğer kesin kurallar ve yıllık izinler korunarak geçerli liste oluşuyor.",
                    "etkilenen_kurallar": [f"Aylık maksimum gün aşırı limiti ({max_gun_asiri} → {cand_ga})"],
                    "onerilen_parametreler": {"max_gun_asiri": cand_ga},
                })
                break

        # Alternatif B: Maksimum dinlenme süresini artırma
        for cand_gap in (saglikci_max_nobet_araligi + 1, saglikci_max_nobet_araligi + 2, max(saglikci_max_nobet_araligi + 3, len(p1_pool), len(p2_pool))):
            if cand_gap <= saglikci_max_nobet_araligi:
                continue
            st, _, _, _ = _build_and_solve_core(
                yil, ay, personnel, leaves, holidays, carryover_days, targets,
                saglikci_max_nobet_araligi=cand_gap,
                max_gun_asiri=max_gun_asiri,
                time_limit_seconds=1.5,
            )
            if st in ("optimal", "feasible"):
                alternatives.append({
                    "id": f"increase_max_gap_{cand_gap}",
                    "baslik": f"Maksimum dinlenme süresini {saglikci_max_nobet_araligi} → {cand_gap} güne çıkar",
                    "aciklama": f"24 saat nöbet sonrası maksimum dinlenme aralığı {cand_gap} gün yapıldığında geçerli liste üretilebiliyor.",
                    "etkilenen_kurallar": [f"Maksimum dinlenme süresi ({saglikci_max_nobet_araligi} → {cand_gap} gün)"],
                    "onerilen_parametreler": {"saglikci_max_nobet_araligi": cand_gap},
                })
                break

        # Alternatif C: Her ikisini birden hafifçe esnetme (tek başına yetmediyse)
        if not alternatives:
            st, _, _, _ = _build_and_solve_core(
                yil, ay, personnel, leaves, holidays, carryover_days, targets,
                saglikci_max_nobet_araligi=saglikci_max_nobet_araligi + 2,
                max_gun_asiri=max_gun_asiri + 2,
                time_limit_seconds=1.5,
            )
            if st in ("optimal", "feasible"):
                alternatives.append({
                    "id": "increase_gap_and_gun_asiri",
                    "baslik": f"Maksimum dinlenme ({saglikci_max_nobet_araligi + 2} gün) ve gün aşırı limitini ({max_gun_asiri + 2}) birlikte artır",
                    "aciklama": "Yalnızca bir limiti artırmak yeterli olmadı; iki ayarın birlikte güncellenmesi geçerli çözüm üretiyor.",
                    "etkilenen_kurallar": [
                        f"Maksimum dinlenme süresi ({saglikci_max_nobet_araligi} → {saglikci_max_nobet_araligi + 2} gün)",
                        f"Gün aşırı limiti ({max_gun_asiri} → {max_gun_asiri + 2})",
                    ],
                    "onerilen_parametreler": {
                        "saglikci_max_nobet_araligi": saglikci_max_nobet_araligi + 2,
                        "max_gun_asiri": max_gun_asiri + 2,
                    },
                })

        # Alternatif D: Sürücü dönem hedefleri çakışıyorsa bilgi ver
        has_drv_min = any(
            (p.get("nobet_hedef_1_15") or 0) > 0 or (p.get("nobet_hedef_16_son") or 0) > 0
            for p in active if p.get("personel_turu") == "surucu"
        )
        if has_drv_min:
            st, _, _, _ = _build_and_solve_core(
                yil, ay, personnel, leaves, holidays, carryover_days, targets,
                saglikci_max_nobet_araligi=saglikci_max_nobet_araligi,
                max_gun_asiri=max_gun_asiri,
                time_limit_seconds=1.5,
                relax_driver_minimums=True,
            )
            if st in ("optimal", "feasible"):
                alternatives.append({
                    "id": "adjust_driver_minimums",
                    "baslik": "Ayarlar > Sürücü Nöbet Hedeflerini (1-15 / 16-son) düşür",
                    "aciklama": "Sürücü dönem hedefleri gevşetildiğinde geçerli nöbet listesi oluşuyor. İzinli sürücülerin dönem hedeflerini kontrol edin.",
                    "etkilenen_kurallar": ["Sürücü 1-15 / 16-son zorunlu nöbet hedefleri"],
                    "onerilen_parametreler": {},
                })

        # Alternatif E: Sürücü yetkili sağlık personeli eklenmesi
        non_drv_health = [p for p in active if p.get("personel_turu") in ("paramedik", "att") and not p.get("surucu_yapabilir", False)]
        if non_drv_health:
            st, _, _, _ = _build_and_solve_core(
                yil, ay, personnel, leaves, holidays, carryover_days, targets,
                saglikci_max_nobet_araligi=saglikci_max_nobet_araligi,
                max_gun_asiri=max_gun_asiri,
                time_limit_seconds=1.5,
                allow_all_health_as_driver=True,
            )
            if st in ("optimal", "feasible"):
                alternatives.append({
                    "id": "enable_health_driver_authority",
                    "baslik": "Uygun Paramedik/ATT personeline sürücü yetkisi tanımla",
                    "aciklama": "Sürücü havuzu daraldığı için liste çözülemiyor; Personeller ekranından sürücü yetkisi verilirse çözüm bulunuyor.",
                    "etkilenen_kurallar": ["Sürücü havuzu kapasitesi"],
                    "onerilen_parametreler": {},
                })

    return {
        "errors": list(dict.fromkeys(errors)),
        "diagnostics": diagnostics,
        "alternatives": alternatives,
    }
