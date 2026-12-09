"""Yıllık izin tarih blokları, izin öncesi/sonrası zorunlu nöbet ve mesai düşümü kuralları."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, Iterable, List, Set, Tuple

from engine.constants import iter_days


def extract_annual_leave_blocks(leave_dates: Iterable[date]) -> List[Tuple[date, date]]:
    """Ardışık yıllık izin tarihlerini kapsayıcı (başlangıç, bitiş) bloklarına ayırır."""
    ordered = sorted(set(leave_dates))
    if not ordered:
        return []
    blocks: List[Tuple[date, date]] = []
    start = ordered[0]
    prev = ordered[0]
    for cur in ordered[1:]:
        if cur == prev + timedelta(days=1):
            prev = cur
        else:
            blocks.append((start, prev))
            start = cur
            prev = cur
    blocks.append((start, prev))
    return blocks


def block_calendar_days(start: date, end: date) -> int:
    """Yıllık izin gün sayısı = Bitiş tarihi − Başlangıç tarihi + 1 (hafta sonu ve tatiller dahil)."""
    if end < start:
        return 0
    return (end - start).days + 1


@dataclass
class AnnualLeaveConstraints:
    blocks: List[Tuple[date, date]] = field(default_factory=list)
    leave_days: Set[date] = field(default_factory=set)
    pre_empty_days: Set[date] = field(default_factory=set)
    mandatory_pre_days: Set[date] = field(default_factory=set)
    mandatory_post_days: Set[date] = field(default_factory=set)
    # Normal dinlenme aralığı (max_gap) hesabından hariç tutulacak tüm günler (ay sınırları dahil)
    gap_exempt_days: Set[date] = field(default_factory=set)
    # Aynı kişinin iki yıllık izin bloğu kendi içinde çakışıyorsa hata mesajları
    internal_conflicts: List[str] = field(default_factory=list)


def derive_leave_constraints(
    all_annual_leave_dates: Iterable[date],
    month_start: date,
    month_end: date,
    person_name: str = "",
) -> AnnualLeaveConstraints:
    """Bir personelin tüm yıllık izin tarihlerinden ilgili ay için kesin kısıtları üretir.

    Kurallar:
    - İzin bloğu [L_start, L_end] (başlangıç ve bitiş dahil, süre = L_end - L_start + 1).
    - İzin öncesi zorunlu nöbet: L_start - 4 gün.
    - İzin öncesi 3 boş gün (nöbet başlangıcı yok): L_start - 3, L_start - 2, L_start - 1.
    - İzin süresince nöbet yok: L_start .. L_end.
    - İzin sonrası zorunlu nöbet: L_end + 1 gün.
    Ay ve yıl geçişlerinde önceki/sonraki aydaki izinler de dikkate alınır.
    """
    all_dates = set(all_annual_leave_dates)
    blocks = extract_annual_leave_blocks(all_dates)
    res = AnnualLeaveConstraints()

    all_leave_set: Set[date] = set()
    all_pre_empty_set: Set[date] = set()
    all_mandatory_pre: List[Tuple[date, Tuple[date, date]]] = []
    all_mandatory_post: List[Tuple[date, Tuple[date, date]]] = []

    relevant_margin_start = month_start - timedelta(days=10)
    relevant_margin_end = month_end + timedelta(days=10)

    for b_start, b_end in blocks:
        if b_end < relevant_margin_start or b_start > relevant_margin_end:
            continue
        res.blocks.append((b_start, b_end))
        cur = b_start
        while cur <= b_end:
            all_leave_set.add(cur)
            res.gap_exempt_days.add(cur)
            if month_start <= cur <= month_end:
                res.leave_days.add(cur)
            cur += timedelta(days=1)

        for off in (1, 2, 3):
            empty_d = b_start - timedelta(days=off)
            all_pre_empty_set.add(empty_d)
            res.gap_exempt_days.add(empty_d)
            if month_start <= empty_d <= month_end:
                res.pre_empty_days.add(empty_d)

        pre_mand = b_start - timedelta(days=4)
        post_mand = b_end + timedelta(days=1)
        all_mandatory_pre.append((pre_mand, (b_start, b_end)))
        all_mandatory_post.append((post_mand, (b_start, b_end)))

        if month_start <= pre_mand <= month_end:
            res.mandatory_pre_days.add(pre_mand)
        if month_start <= post_mand <= month_end:
            res.mandatory_post_days.add(post_mand)

    label = person_name or "Personel"
    for pre_mand, (b_start, _b_end) in all_mandatory_pre:
        if month_start <= pre_mand <= month_end:
            if pre_mand in all_leave_set:
                res.internal_conflicts.append(
                    f"{label}: {b_start.isoformat()} yıllık izni öncesi zorunlu nöbet günü ({pre_mand.isoformat()}) başka bir yıllık izin gününe denk geliyor"
                )
            elif pre_mand in all_pre_empty_set:
                res.internal_conflicts.append(
                    f"{label}: {b_start.isoformat()} yıllık izni öncesi zorunlu nöbet günü ({pre_mand.isoformat()}) başka bir iznin 3 boş gün aralığıyla çakışıyor"
                )

    for post_mand, (_b_start, b_end) in all_mandatory_post:
        if month_start <= post_mand <= month_end:
            if post_mand in all_leave_set:
                res.internal_conflicts.append(
                    f"{label}: {b_end.isoformat()} yıllık izni sonrası zorunlu nöbet günü ({post_mand.isoformat()}) başka bir yıllık izin gününe denk geliyor"
                )
            elif post_mand in all_pre_empty_set:
                res.internal_conflicts.append(
                    f"{label}: {b_end.isoformat()} yıllık izni sonrası zorunlu nöbet günü ({post_mand.isoformat()}) sonraki iznin 3 boş gün aralığıyla çakışıyor"
                )

    return res


def get_person_annual_leave_dates(leaves: Dict[str, Dict[str, str]], pid: str) -> Set[date]:
    """Personelin tüm tarihlerdeki `yillik_izin` kayıtlarını date kümesi olarak döndürür."""
    out: Set[date] = set()
    for tarih_iso, durum in leaves.get(pid, {}).items():
        if durum == "yillik_izin":
            try:
                out.add(date.fromisoformat(tarih_iso))
            except ValueError:
                continue
    return out


def compute_normal_target(
    yil: int,
    ay: int,
    pid: str,
    leaves: Dict[str, Dict[str, str]],
    holidays: set,
) -> dict:
    """Aylık zorunlu mesai hesabı:
    hafta içi gün × 8 − hafta içi resmi tatil × 8 − resmi tatil olmayan hafta içi yıllık izin × 8.
    - Cumartesi ve pazar günleri mesai düşümüne dahil edilmez.
    - Resmi tatillerle çakışan yıllık izinler mükerrer düşülmez.
    - İzin öncesi 3 boş gün yıllık izin değildir, mesaiden düşülmez.
    - Birden fazla aya yayılan izinlerde her ay kendi takvim günlerine göre ayrı hesaplanır.
    """
    month_days = iter_days(yil, ay)
    weekdays = [d for d in month_days if d.weekday() < 5]
    tatil = [d for d in weekdays if d.isoformat() in holidays]
    person_leaves = leaves.get(pid, {})
    izin_hafta_ici = [
        d for d in weekdays
        if d.isoformat() not in holidays and person_leaves.get(d.isoformat()) == "yillik_izin"
    ]
    izin_toplam_takvim = [
        d for d in month_days
        if person_leaves.get(d.isoformat()) == "yillik_izin"
    ]
    return {
        "hafta_ici_gun": len(weekdays),
        "tatil_gun": len(tatil),
        "izin_gun": len(izin_hafta_ici),
        "yillik_izin_toplam_gun": len(izin_toplam_takvim),
        "normal_hedef": max(0, (len(weekdays) - len(tatil) - len(izin_hafta_ici)) * 8),
    }
