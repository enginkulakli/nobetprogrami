"""Ortak, çift yönlü kural doğrulama motoru (otomatik üretim sonrası ve manuel düzenleme)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional, Set, Tuple

from engine.constants import (
    DEFAULT_MAX_GUN_ASIRI,
    DEFAULT_SAGLIKCI_MAX_GAP,
    DRIVER_SLOTS,
    DRIVER_TASKS,
    PERIOD_LABELS,
    SLOT_LABELS,
    SLOT_TO_TASK,
    SLOTS_ORDER,
    TASKS,
    TWELVE_TASKS,
    TWENTY_FOUR_TASKS,
    is_driver_eligible,
    is_health_role,
    iter_days,
    task_time_window,
)
from engine.leave_rules import (
    derive_leave_constraints,
    get_person_annual_leave_dates,
)


def _is_legacy_station(personnel: List[dict]) -> bool:
    active = [p for p in personnel if p.get("aktif", True)]
    has_new = any(p.get("personel_turu") in ("paramedik", "att") for p in active)
    has_old = any(p.get("personel_turu") in ("saglikci", "saglikci_surucu") for p in active)
    return (not has_new) and has_old


def _check_slot_role_compatibility(person: dict, slot: str, legacy_mode: bool) -> Optional[str]:
    tur = person.get("personel_turu")
    if slot == "saglikci_1":
        if legacy_mode:
            if tur not in ("saglikci", "saglikci_surucu"):
                return "Rol uyumsuzluğu (Sağlık personeli gerekli)"
        else:
            if tur != "paramedik":
                return "Rol uyumsuzluğu (Paramedik gerekli)"
    elif slot == "saglikci_2":
        if legacy_mode:
            if tur not in ("saglikci", "saglikci_surucu"):
                return "Rol uyumsuzluğu (Sağlık personeli gerekli)"
        else:
            if tur != "att":
                return "Rol uyumsuzluğu (ATT gerekli)"
    elif slot in DRIVER_SLOTS:
        if not is_driver_eligible(person):
            return "Sürücü yetkisi uyumsuzluğu (Sürücü veya sürücü yetkili Paramedik/ATT gerekli)"
    return None


def _collect_person_shifts(
    gunler: List[dict],
    carryover_days: Optional[List[dict]],
) -> Dict[str, List[Tuple[date, str, str, int, int, bool]]]:
    """Kişi bazında (tarih, slot, task, start_h, end_h, is_current_month) listesi toplar."""
    by_pid: Dict[str, List[Tuple[date, str, str, int, int, bool]]] = defaultdict(list)

    for day in carryover_days or []:
        try:
            d = date.fromisoformat(day["tarih"])
        except (KeyError, ValueError, TypeError):
            continue
        for slot in SLOTS_ORDER:
            pid = day.get(slot)
            if not pid:
                continue
            task = SLOT_TO_TASK[slot]
            s, e = task_time_window(d, task)
            by_pid[pid].append((d, slot, task, s, e, False))

    for day in gunler:
        try:
            d = date.fromisoformat(day["tarih"])
        except (KeyError, ValueError, TypeError):
            continue
        for slot in SLOTS_ORDER:
            pid = day.get(slot)
            if not pid:
                continue
            task = SLOT_TO_TASK[slot]
            s, e = task_time_window(d, task)
            by_pid[pid].append((d, slot, task, s, e, True))

    for pid in by_pid:
        by_pid[pid].sort(key=lambda item: (item[3], item[4], item[1]))
    return by_pid


def _check_person_shift_cell(
    pid: str,
    target_date: date,
    target_slot: str,
    target_task: str,
    person: Optional[dict],
    all_shifts: List[Tuple[date, str, str, int, int, bool]],
    leaves: Dict[str, Dict[str, str]],
    month_start: date,
    month_end: date,
    legacy_mode: bool,
    max_gun_asiri: int,
    saglikci_max_gap: int,
) -> Tuple[List[str], List[str]]:
    """Tek bir hücredeki atama için (hard_errors, soft_warnings) listesini çift yönlü kontrol eder."""
    hard: List[str] = []
    soft: List[str] = []

    if not person or not person.get("aktif", True):
        hard.append("Personel pasif veya silinmiş")
        return hard, soft

    role_err = _check_slot_role_compatibility(person, target_slot, legacy_mode)
    if role_err:
        hard.append(role_err)

    # Yıllık izin ve izin öncesi 3 boş gün kuralları
    leave_dates = get_person_annual_leave_dates(leaves, pid)
    lc = derive_leave_constraints(leave_dates, month_start, month_end, person.get("ad_soyad", pid))
    if target_date in lc.leave_days:
        hard.append("Yıllık izin çakışması")
    elif target_date in lc.pre_empty_days:
        hard.append("Yıllık izin öncesi 3 boş gün kuralı ihlali")

    # Çakışma ve gerçek başlangıç/bitiş saatleri üzerinden çift yönlü dinlenme kontrolü
    s_new, e_new = task_time_window(target_date, target_task)
    is_new_24 = target_task in TWENTY_FOUR_TASKS

    for d_old, s_slot, t_old, s_old, e_old, is_cur in all_shifts:
        if is_cur and d_old == target_date and s_slot == target_slot:
            continue
        # Çakışma kontrolü
        if not (e_new <= s_old or s_new >= e_old):
            hard.append("Vardiya çakışması")
            continue
        # Aynı gün ikinci görev
        if d_old == target_date:
            hard.append("Aynı gün birden fazla görev atanamaz")
            continue

        # Yeni görev önce, eski görev sonra
        if s_old >= e_new:
            gap_h = s_old - e_new
            min_req = 24 if is_new_24 else 12
            if gap_h < min_req:
                if target_task == "surucu_gece" and t_old == "surucu_gunduz" and gap_h == 0:
                    hard.append("Gece nöbetinden hemen sonra gündüz nöbeti yazılamaz")
                else:
                    hard.append(f"Minimum dinlenme süresi ihlali ({gap_h}s < {min_req}s)")
        # Eski görev önce, yeni görev sonra
        elif s_new >= e_old:
            gap_h = s_new - e_old
            min_req = 24 if (t_old in TWENTY_FOUR_TASKS) else 12
            if gap_h < min_req:
                if t_old == "surucu_gece" and target_task == "surucu_gunduz" and gap_h == 0:
                    hard.append("Gece nöbetinden hemen sonra gündüz nöbeti yazılamaz")
                else:
                    hard.append(f"Minimum dinlenme süresi ihlali ({gap_h}s < {min_req}s)")

    # Sürücü 12s ardışık max 3 gün kuralı (çift yönlü 4'lü pencere)
    if target_task in TWELVE_TASKS:
        twelve_dates = {
            d_old for (d_old, _sl, t_old, _s, _e, _c) in all_shifts if t_old in TWELVE_TASKS
        }
        twelve_dates.add(target_date)
        violates_consec = False
        for start_off in range(-3, 1):
            window = [target_date + timedelta(days=start_off + k) for k in range(4)]
            if all(wd in twelve_dates for wd in window):
                violates_consec = True
                break
        if violates_consec:
            hard.append("Sürücü en fazla 3 gün üst üste 12 saatlik nöbet tutabilir")

    # Gün aşırı 24s limiti (ay geçişi dahil)
    if is_new_24:
        twenty_four_dates = sorted({
            d_old for (d_old, _sl, t_old, _s, _e, _c) in all_shifts if t_old in TWENTY_FOUR_TASKS
        } | {target_date})
        ga_pairs = [
            (a, b) for a, b in zip(twenty_four_dates, twenty_four_dates[1:])
            if (b - a).days == 2 and month_start <= b <= month_end
        ]
        if len(ga_pairs) > max_gun_asiri and any(target_date in pair for pair in ga_pairs):
            hard.append(f"Gün aşırı nöbet limiti aşıldı ({len(ga_pairs)}/{max_gun_asiri})")

    # Tercih uyarısı (yumuşak)
    if leaves.get(pid, {}).get(target_date.isoformat()) == "nobet_istemiyor":
        soft.append('"Nöbet istemiyorum" tercihi ihlal edildi')

    # Tekrarlanan mesajları sırayı koruyarak tekilleştir
    hard_unique = list(dict.fromkeys(hard))
    soft_unique = list(dict.fromkeys(soft))
    return hard_unique, soft_unique


def _count_gun_asiri_for_month(
    shifts: List[Tuple[date, str, str, int, int, bool]],
    month_start: date,
    month_end: date,
) -> int:
    dates_24 = sorted({d for (d, _sl, t, _s, _e, _c) in shifts if t in TWENTY_FOUR_TASKS})
    return sum(
        1 for a, b in zip(dates_24, dates_24[1:])
        if (b - a).days == 2 and month_start <= b <= month_end
    )


def _check_max_gap_violations(
    pid: str,
    person: dict,
    shifts: List[Tuple[date, str, str, int, int, bool]],
    gap_exempt_days: Set[date],
    month_start: date,
    month_end: date,
    saglikci_max_gap: int,
) -> List[Tuple[date, str]]:
    """Sağlık personeli için maksimum dinlenme süresi ihlallerini gerçek vardiya bitiş/başlangıç
    saatleri (`s_cur - e_prev <= saglikci_max_gap * 24`) üzerinden (yıllık izin hariç) denetler.
    """
    if not is_health_role(person):
        return []
    max_rest_hours = max(1, int(saglikci_max_gap)) * 24
    name = person.get("ad_soyad", pid)

    ordered = sorted(shifts, key=lambda item: (item[3], item[4]))
    if not ordered:
        normal_run = 0
        cur = month_start
        while cur <= month_end:
            if cur in gap_exempt_days:
                normal_run = 0
            else:
                normal_run += 1
                if normal_run > saglikci_max_gap:
                    return [(cur, f"{name}: Maksimum dinlenme süresi ({saglikci_max_gap} gün / {max_rest_hours} saat) aşıldı — ay içinde hiç nöbet atanmamış")]
            cur += timedelta(days=1)
        return []

    violations: List[Tuple[date, str]] = []

    # Ardışık iki nöbet arasındaki GERÇEK dinlenme saati: sonraki başlangıç - önceki bitiş
    for (prev_d, _sl1, _t1, _s1, e1, _c1), (cur_d, _sl2, _t2, s2, _e2, _c2) in zip(ordered, ordered[1:]):
        if cur_d < month_start or prev_d > month_end:
            continue
        span_days = [prev_d + timedelta(days=k) for k in range(1, max(1, (cur_d - prev_d).days))]
        if any(gd in gap_exempt_days for gd in span_days):
            continue
        rest_hours = s2 - e1
        if rest_hours > max_rest_hours:
            rest_days_str = f"{rest_hours / 24:.1f}".rstrip("0").rstrip(".")
            violations.append((
                cur_d,
                f"{name}: {prev_d.isoformat()} nöbeti bitişinden {cur_d.isoformat()} başlangıcına kadar {rest_hours} saat "
                f"({rest_days_str} gün) dinlenme var (maksimum izin verilen: {max_rest_hours} saat / {saglikci_max_gap} gün)",
            ))

    # Ay başında ilk nöbete kadar geçen süre (carryover yoksa; ayın 1'i 09:00 baz alınır)
    month_shifts = [s for s in ordered if month_start <= s[0] <= month_end]
    has_carryover = any(s[0] < month_start for s in ordered)
    if month_shifts and not has_carryover:
        first_d, _sl, _t, first_s, _first_e, _c = month_shifts[0]
        leading_days = [month_start + timedelta(days=k) for k in range((first_d - month_start).days)]
        leading_hours = first_s - (month_start.toordinal() * 24 + 9)
        if not any(ld in gap_exempt_days for ld in leading_days) and leading_hours > max_rest_hours:
            violations.append((
                first_d,
                f"{name}: Ay başından {first_d.isoformat()} başlangıcına kadar {leading_hours} saat boşluk var "
                f"(maksimum izin verilen: {max_rest_hours} saat / {saglikci_max_gap} gün)",
            ))

    # Ay sonunda son nöbet bitişinden ay bitimine (ertesi ayın 1'i 09:00) kadar geçen süre
    if month_shifts:
        last_d, _sl, _t, _last_s, last_e, _c = month_shifts[-1]
        trailing_days = [last_d + timedelta(days=k) for k in range(1, (month_end - last_d).days + 1)]
        month_close_h = (month_end + timedelta(days=1)).toordinal() * 24 + 9
        trailing_hours = month_close_h - last_e
        if not any(td in gap_exempt_days for td in trailing_days) and trailing_hours > max_rest_hours:
            violations.append((
                month_end,
                f"{name}: {last_d.isoformat()} nöbeti bitişinden ay sonuna kadar {trailing_hours} saat boşluk var "
                f"(maksimum izin verilen: {max_rest_hours} saat / {saglikci_max_gap} gün)",
            ))

    return violations


def compute_violations(
    schedule_doc: dict,
    personnel: List[dict],
    leaves: Dict[str, Dict[str, str]],
    carryover_days: Optional[List[dict]] = None,
    targets: Optional[Dict[str, int]] = None,
    saglikci_max_nobet_araligi: int = DEFAULT_SAGLIKCI_MAX_GAP,
    max_gun_asiri: int = DEFAULT_MAX_GUN_ASIRI,
) -> List[dict]:
    """Bütün aylık liste için hücre bazlı ve genel kural ihlallerini üretir."""
    gunler = schedule_doc.get("gunler", [])
    if not gunler:
        return []

    yil = int(schedule_doc.get("yil") or date.fromisoformat(gunler[0]["tarih"]).year)
    ay = int(schedule_doc.get("ay") or date.fromisoformat(gunler[0]["tarih"]).month)
    month_days = iter_days(yil, ay)
    month_start, month_end = month_days[0], month_days[-1]

    pmap = {p["id"]: p for p in personnel}
    active_map = {p["id"]: p for p in personnel if p.get("aktif", True)}
    legacy_mode = _is_legacy_station(personnel)
    by_pid = _collect_person_shifts(gunler, carryover_days)
    out: List[dict] = []

    # 1) Günlük ekip yapısı & hücre bazlı sert/yumuşak kontroller
    for day in gunler:
        tarih = day["tarih"]
        d = date.fromisoformat(tarih)
        p1 = day.get("saglikci_1")
        p2 = day.get("saglikci_2")
        dg = day.get("surucu_gunduz")
        dn = day.get("surucu_gece")
        d24 = day.get("surucu_24")

        # İki Paramedik / İki ATT ekip yapısı kontrolü
        if not legacy_mode and p1 and p2 and p1 in pmap and p2 in pmap:
            t1, t2 = pmap[p1].get("personel_turu"), pmap[p2].get("personel_turu")
            if t1 == "paramedik" and t2 == "paramedik":
                out.append({"tarih": tarih, "slot": "saglikci_2", "tur": "hard", "mesaj": "Zorunlu ekip yapısı ihlali: Aynı gün iki Paramedik görevlendirilemez"})
            elif t1 == "att" and t2 == "att":
                out.append({"tarih": tarih, "slot": "saglikci_1", "tur": "hard", "mesaj": "Zorunlu ekip yapısı ihlali: Aynı gün iki ATT görevlendirilemez"})

        # 24s sürücü ile 12s sürücü aynı günde çakışıyorsa uyar
        if d24 and (dg or dn):
            out.append({
                "tarih": tarih,
                "slot": "surucu_24",
                "tur": "hard",
                "mesaj": "Zorunlu ekip yapısı ihlali: 24 saat sürücü ile 12 saat sürücü aynı günde birlikte atanamaz",
            })

        # Boş zorunlu slot kontrolleri (kullanılmayan alternatif sürücü hücresi eksik sayılmaz!)
        if not p1:
            out.append({"tarih": tarih, "slot": "saglikci_1", "tur": "hard", "mesaj": "Paramedik nöbeti boş bırakılmış"})
        if not p2:
            out.append({"tarih": tarih, "slot": "saglikci_2", "tur": "hard", "mesaj": "ATT nöbeti boş bırakılmış"})
        if not d24:
            if not dg:
                out.append({"tarih": tarih, "slot": "surucu_gunduz", "tur": "hard", "mesaj": "Gündüz sürücü (09:00-21:00) boş bırakılmış"})
            if not dn:
                out.append({"tarih": tarih, "slot": "surucu_gece", "tur": "hard", "mesaj": "Gece sürücü (21:00-09:00) boş bırakılmış"})

        # Dolu hücrelerin kişi bazlı kural kontrolü
        for slot in SLOTS_ORDER:
            pid = day.get(slot)
            if not pid:
                continue
            task = SLOT_TO_TASK[slot]
            hard_msgs, soft_msgs = _check_person_shift_cell(
                pid=pid,
                target_date=d,
                target_slot=slot,
                target_task=task,
                person=pmap.get(pid),
                all_shifts=by_pid.get(pid, []),
                leaves=leaves,
                month_start=month_start,
                month_end=month_end,
                legacy_mode=legacy_mode,
                max_gun_asiri=max_gun_asiri,
                saglikci_max_gap=saglikci_max_nobet_araligi,
            )
            if hard_msgs:
                out.append({
                    "tarih": tarih,
                    "slot": slot,
                    "tur": "hard",
                    "mesaj": "; ".join(hard_msgs),
                    "nedenler": hard_msgs,
                })
            elif soft_msgs:
                out.append({
                    "tarih": tarih,
                    "slot": slot,
                    "tur": "soft",
                    "mesaj": "; ".join(soft_msgs),
                    "nedenler": soft_msgs,
                })

    # 2) Kişi bazlı aylık kurallar (yıllık izin öncesi/sonrası zorunlu nöbet, maks aralık, gün aşırı, sürücü dönem, mesai)
    for pid, person in active_map.items():
        name = person.get("ad_soyad", pid)
        shifts = by_pid.get(pid, [])
        month_shifts = [s for s in shifts if s[5]]
        month_work_dates = {s[0] for s in month_shifts}

        # Yıllık izin öncesi (-4) ve sonrası (+1) zorunlu nöbetler
        leave_dates = get_person_annual_leave_dates(leaves, pid)
        lc = derive_leave_constraints(leave_dates, month_start, month_end, name)
        for req_d in sorted(lc.mandatory_pre_days):
            if req_d not in month_work_dates:
                out.append({
                    "tarih": req_d.isoformat(),
                    "slot": f"izin_oncesi_{pid}",
                    "tur": "hard",
                    "mesaj": f"{name}: Yıllık izin öncesi zorunlu nöbet eksik ({req_d.isoformat()})",
                })
        for req_d in sorted(lc.mandatory_post_days):
            if req_d not in month_work_dates:
                out.append({
                    "tarih": req_d.isoformat(),
                    "slot": f"izin_sonrasi_{pid}",
                    "tur": "hard",
                    "mesaj": f"{name}: Yıllık izin sonrası zorunlu nöbet eksik ({req_d.isoformat()})",
                })

        # Maksimum dinlenme aralığı (sağlık personeli, yıllık izin dönemleri hariç)
        for gap_date, gap_msg in _check_max_gap_violations(
            pid, person, shifts, lc.gap_exempt_days, month_start, month_end, saglikci_max_nobet_araligi
        ):
            out.append({
                "tarih": gap_date.isoformat(),
                "slot": f"max_aralik_{pid}",
                "tur": "hard",
                "mesaj": gap_msg,
            })

        # Aylık gün aşırı toplamı
        ga_count = _count_gun_asiri_for_month(shifts, month_start, month_end)
        if ga_count > max_gun_asiri:
            out.append({
                "tarih": month_start.isoformat(),
                "slot": f"gun_asiri_{pid}",
                "tur": "hard",
                "mesaj": f"{name}: Aylık gün aşırı nöbet limiti aşıldı ({ga_count}/{max_gun_asiri})",
            })

        # Sürücü 1-15 / 16-son zorunlu minimum nöbet hedefleri
        if person.get("personel_turu") == "surucu":
            drv_h1 = sum(1 for s in month_shifts if s[0].day <= 15 and s[2] in DRIVER_TASKS)
            drv_h2 = sum(1 for s in month_shifts if s[0].day >= 16 and s[2] in DRIVER_TASKS)
            h1 = person.get("nobet_hedef_1_15")
            h2 = person.get("nobet_hedef_16_son")
            if h1 is not None and drv_h1 < int(h1):
                out.append({
                    "tarih": f"{yil:04d}-{ay:02d}-01",
                    "slot": f"surucu_minimum_1_{pid}",
                    "tur": "hard",
                    "mesaj": f"{name}: {PERIOD_LABELS[1]} dönemi zorunlu sürücü nöbeti tamamlanamadı ({drv_h1}/{int(h1)})",
                })
            if h2 is not None and drv_h2 < int(h2):
                out.append({
                    "tarih": f"{yil:04d}-{ay:02d}-16",
                    "slot": f"surucu_minimum_2_{pid}",
                    "tur": "hard",
                    "mesaj": f"{name}: {PERIOD_LABELS[2]} dönemi zorunlu sürücü nöbeti tamamlanamadı ({drv_h2}/{int(h2)})",
                })

        # Aylık zorunlu mesai ve fazla mesai (tüm personel türleri — sürücü ve sağlıkçı dahil)
        total_hours = sum(TASKS[s[2]]["hours"] for s in month_shifts)
        target_hours = max(0, int((targets or {}).get(pid, person.get("hedef_saat", 0) or 0)))
        if target_hours > 0 and total_hours < target_hours:
            out.append({
                "tarih": month_start.isoformat(),
                "slot": f"eksik_mesai_{pid}",
                "tur": "info",
                "mesaj": f"{name}: Zorunlu mesai eksik ({total_hours}/{target_hours} saat, eksik: {target_hours - total_hours} saat)",
            })
        elif total_hours > target_hours and not person.get("fazla_mesai", False):
            out.append({
                "tarih": month_start.isoformat(),
                "slot": f"fazla_mesai_uyari_{pid}",
                "tur": "soft",
                "mesaj": f"{name}: Fazla mesai istemeyen personele fazla mesai yazıldı ({total_hours}/{target_hours} saat, +{total_hours - target_hours} saat)",
            })

    return out


def validate_schedule(
    schedule_doc: dict,
    personnel: List[dict],
    leaves: Dict[str, Dict[str, str]],
    carryover_days: Optional[List[dict]] = None,
    targets: Optional[Dict[str, int]] = None,
    saglikci_max_nobet_araligi: int = DEFAULT_SAGLIKCI_MAX_GAP,
    max_gun_asiri: int = DEFAULT_MAX_GUN_ASIRI,
) -> dict:
    """Bağımsız doğrulama özeti döndürür."""
    viols = compute_violations(
        schedule_doc,
        personnel,
        leaves,
        carryover_days=carryover_days,
        targets=targets,
        saglikci_max_nobet_araligi=saglikci_max_nobet_araligi,
        max_gun_asiri=max_gun_asiri,
    )
    hard = [v for v in viols if v["tur"] == "hard"]
    soft = [v for v in viols if v["tur"] == "soft"]
    info = [v for v in viols if v["tur"] == "info"]
    return {
        "valid": len(hard) == 0,
        "hard": hard,
        "soft": soft,
        "info": info,
        "all": viols,
    }


def validate_manual_assignment(
    schedule_doc: dict,
    tarih: str,
    slot: str,
    new_pid: Optional[str],
    personnel: List[dict],
    leaves: Dict[str, Dict[str, str]],
    carryover_days: Optional[List[dict]] = None,
    targets: Optional[Dict[str, int]] = None,
    saglikci_max_nobet_araligi: int = DEFAULT_SAGLIKCI_MAX_GAP,
    max_gun_asiri: int = DEFAULT_MAX_GUN_ASIRI,
) -> Tuple[bool, str]:
    """Tek bir slot değişikliğinin kural uygunluğunu (engellemeden, bilgilendirme için) değerlendirir."""
    if new_pid is None:
        return True, ""
    reasons = evaluate_single_candidate_violations(
        schedule_doc=schedule_doc,
        tarih=tarih,
        slot=slot,
        candidate_pid=new_pid,
        personnel=personnel,
        leaves=leaves,
        carryover_days=carryover_days,
        targets=targets,
        saglikci_max_nobet_araligi=saglikci_max_nobet_araligi,
        max_gun_asiri=max_gun_asiri,
    )
    if reasons["hard"]:
        return False, "; ".join(reasons["hard"])
    return True, ""


def evaluate_single_candidate_violations(
    schedule_doc: dict,
    tarih: str,
    slot: str,
    candidate_pid: str,
    personnel: List[dict],
    leaves: Dict[str, Dict[str, str]],
    carryover_days: Optional[List[dict]] = None,
    targets: Optional[Dict[str, int]] = None,
    saglikci_max_nobet_araligi: int = DEFAULT_SAGLIKCI_MAX_GAP,
    max_gun_asiri: int = DEFAULT_MAX_GUN_ASIRI,
) -> dict:
    """Bir adayın (tarih, slot) hücresine atanması halinde doğacak tüm ihlalleri ve uyarıları hesaplar."""
    gunler = [dict(g) for g in schedule_doc.get("gunler", [])]
    if not gunler:
        return {"hard": ["Liste bulunamadı"], "soft": []}

    yil = int(schedule_doc.get("yil") or date.fromisoformat(tarih).year)
    ay = int(schedule_doc.get("ay") or date.fromisoformat(tarih).month)
    month_days = iter_days(yil, ay)
    month_start, month_end = month_days[0], month_days[-1]

    pmap = {p["id"]: p for p in personnel}
    legacy_mode = _is_legacy_station(personnel)
    person = pmap.get(candidate_pid)

    target_day = None
    for g in gunler:
        if g["tarih"] == tarih:
            g[slot] = candidate_pid
            target_day = g
            break

    if target_day is None:
        return {"hard": ["Tarih listede bulunamadı"], "soft": []}

    by_pid = _collect_person_shifts(gunler, carryover_days)
    d = date.fromisoformat(tarih)
    task = SLOT_TO_TASK[slot]

    hard, soft = _check_person_shift_cell(
        pid=candidate_pid,
        target_date=d,
        target_slot=slot,
        target_task=task,
        person=person,
        all_shifts=by_pid.get(candidate_pid, []),
        leaves=leaves,
        month_start=month_start,
        month_end=month_end,
        legacy_mode=legacy_mode,
        max_gun_asiri=max_gun_asiri,
        saglikci_max_gap=saglikci_max_nobet_araligi,
    )

    # Ekip yapısı çakışması (aynı gün iki Paramedik / iki ATT veya 24s + 12s sürücü birlikte)
    if not legacy_mode and person:
        other_health_slot = "saglikci_2" if slot == "saglikci_1" else ("saglikci_1" if slot == "saglikci_2" else None)
        if other_health_slot:
            other_pid = target_day.get(other_health_slot)
            if other_pid and other_pid in pmap:
                if person.get("personel_turu") == pmap[other_pid].get("personel_turu") == "paramedik":
                    hard.append("Zorunlu ekip yapısı: Aynı gün iki Paramedik")
                elif person.get("personel_turu") == pmap[other_pid].get("personel_turu") == "att":
                    hard.append("Zorunlu ekip yapısı: Aynı gün iki ATT")

    if slot == "surucu_24" and (target_day.get("surucu_gunduz") or target_day.get("surucu_gece")):
        hard.append("Zorunlu ekip yapısı: Aynı gün 12s sürücü varken 24s sürücü")
    elif slot in ("surucu_gunduz", "surucu_gece") and target_day.get("surucu_24"):
        hard.append("Zorunlu ekip yapısı: Aynı gün 24s sürücü varken 12s sürücü")

    # Fazla mesai istemeyen personele fazla mesai oluşuyorsa açıkça bildir
    if person:
        month_shifts = [s for s in by_pid.get(candidate_pid, []) if s[5]]
        projected_hours = sum(TASKS[s[2]]["hours"] for s in month_shifts)
        target_hours = max(0, int((targets or {}).get(candidate_pid, person.get("hedef_saat", 0) or 0)))
        if projected_hours > target_hours and not person.get("fazla_mesai", False):
            soft.append(f"Fazla mesai istemiyor ({projected_hours}/{target_hours}s)")

    return {
        "hard": list(dict.fromkeys(hard)),
        "soft": list(dict.fromkeys(soft)),
    }


def evaluate_manual_candidates(
    schedule_doc: dict,
    tarih: str,
    slot: str,
    personnel: List[dict],
    leaves: Dict[str, Dict[str, str]],
    carryover_days: Optional[List[dict]] = None,
    targets: Optional[Dict[str, int]] = None,
    saglikci_max_nobet_araligi: int = DEFAULT_SAGLIKCI_MAX_GAP,
    max_gun_asiri: int = DEFAULT_MAX_GUN_ASIRI,
) -> List[dict]:
    """Manuel personel seçim ekranı için istasyonun BÜTÜN personellerini döndürür.
    Hiçbir personel gizlenmez veya devre dışı bırakılmaz; yeşil (uygun) / kırmızı (ihlal) ve saat bilgisi verilir.
    """
    gunler = schedule_doc.get("gunler", [])
    current_pid = next((g.get(slot) for g in gunler if g["tarih"] == tarih), None)

    # Mevcut çalışma saatlerini doğrudan tek kaynak olan `gunler`'den hesapla
    current_hours: Dict[str, int] = defaultdict(int)
    for g in gunler:
        for sl in SLOTS_ORDER:
            pid = g.get(sl)
            if pid:
                current_hours[pid] += TASKS[SLOT_TO_TASK[sl]]["hours"]

    out: List[dict] = []
    for p in personnel:
        pid = p["id"]
        if not p.get("aktif", True) and pid != current_pid:
            continue
        eval_res = evaluate_single_candidate_violations(
            schedule_doc=schedule_doc,
            tarih=tarih,
            slot=slot,
            candidate_pid=pid,
            personnel=personnel,
            leaves=leaves,
            carryover_days=carryover_days,
            targets=targets,
            saglikci_max_nobet_araligi=saglikci_max_nobet_araligi,
            max_gun_asiri=max_gun_asiri,
        )
        hard_reasons = eval_res["hard"]
        soft_reasons = eval_res["soft"]
        uygun = len(hard_reasons) == 0
        hedef_saat = max(0, int((targets or {}).get(pid, p.get("hedef_saat", 0) or 0)))
        mevcut_saat = int(current_hours.get(pid, 0))
        all_reasons = hard_reasons + soft_reasons
        out.append({
            "personel_id": pid,
            "ad_soyad": p["ad_soyad"],
            "personel_turu": p["personel_turu"],
            "surucu_yapabilir": bool(p.get("surucu_yapabilir", False)),
            "renk": p.get("renk", ""),
            "uygun": uygun,
            "durum_renk": "green" if uygun else "red",
            "mesaj": "; ".join(all_reasons) if all_reasons else "Uygun",
            "ihlaller": hard_reasons,
            "uyarilar": soft_reasons,
            "mevcut": pid == current_pid,
            "tercih_uyarisi": leaves.get(pid, {}).get(tarih) == "nobet_istemiyor",
            "saat": mevcut_saat,
            "mevcut_saat": mevcut_saat,
            "hedef_saat": hedef_saat,
            "fazla_mesai": bool(p.get("fazla_mesai", False)),
        })

    # Önce uygunlar (yeşil), sonra tercih uyarısı olmayanlar, sonra hedeften en uzak olanlar;
    # kırmızılar da en sonda tam liste olarak seçilebilir kalır.
    out.sort(key=lambda c: (not c["uygun"], c["tercih_uyarisi"], c["saat"] - c["hedef_saat"], c["ad_soyad"]))
    rank = 0
    for c in out:
        if c["uygun"] and not c["tercih_uyarisi"] and not c["mevcut"] and rank < 3:
            c["onerilen"] = True
            rank += 1
        else:
            c["onerilen"] = False
    return out
