"""Sağlık personeli zorunlu mesai ve fazla mesai dağıtım kuralları testleri (v2.0.0 CP-SAT)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scheduler import generate_schedule


def _mk_person(pid: str, ad: str, tur: str, hedef: int, fazla: bool = True, **extra):
    base = {
        "id": pid,
        "ad_soyad": ad,
        "personel_turu": tur,
        "aktif": True,
        "hedef_saat": hedef,
        "fazla_mesai": fazla,
        "surucu_yapabilir": False,
    }
    base.update(extra)
    return base


def _overtime_hours(schedule, personnel, targets):
    hours = {p["id"]: 0 for p in personnel}
    for a in schedule.assignments:
        hours[a.personel_id] += int(a.saat)
    overtime = {pid: max(0, hours[pid] - int(targets.get(pid, 0))) for pid in hours}
    return overtime, hours


def _base_personnel(hedef=168):
    return [
        _mk_person("p1", "Paramedik 1", "paramedik", hedef, True),
        _mk_person("p2", "Paramedik 2", "paramedik", hedef, True),
        _mk_person("p3", "Paramedik 3", "paramedik", hedef, True),
        _mk_person("p4", "Paramedik 4", "paramedik", hedef, True),
        _mk_person("a1", "ATT 1", "att", hedef, True),
        _mk_person("a2", "ATT 2", "att", hedef, True),
        _mk_person("a3", "ATT 3", "att", hedef, True),
        _mk_person("a4", "ATT 4", "att", hedef, True),
        _mk_person("d1", "Sürücü 1", "surucu", hedef, True),
        _mk_person("d2", "Sürücü 2", "surucu", hedef, True),
        _mk_person("d3", "Sürücü 3", "surucu", hedef, True),
        _mk_person("d4", "Sürücü 4", "surucu", hedef, True),
    ]


def test_mandatory_hours_prioritized_and_reached_when_feasible():
    personnel = _base_personnel(hedef=168)
    targets = {p["id"]: 168 for p in personnel}

    schedule, errors = generate_schedule(
        2027, 3, personnel, leaves={}, max_gun_asiri=3, holidays=set(), carryover_days=[], targets=targets
    )

    assert errors == []
    assert len(schedule.gunler) == 31
    _ot, hours = _overtime_hours(schedule, personnel, targets)
    for p in personnel:
        assert hours[p["id"]] >= targets[p["id"]], f"{p['id']} zorunlu saatini dolduramadı: {hours[p['id']]}/{targets[p['id']]}"


def test_overtime_equal_distribution_for_overtime_wanting_health_staff():
    personnel = _base_personnel(hedef=168)
    targets = {p["id"]: 168 for p in personnel}

    schedule, errors = generate_schedule(
        2027, 3, personnel, leaves={}, max_gun_asiri=3, holidays=set(), carryover_days=[], targets=targets
    )
    assert errors == []

    overtime, _hours = _overtime_hours(schedule, personnel, targets)
    p_ot = [overtime[f"p{i}"] for i in range(1, 5)]
    a_ot = [overtime[f"a{i}"] for i in range(1, 5)]
    assert sum(p_ot) > 0 and sum(a_ot) > 0
    assert max(p_ot) - min(p_ot) <= 24, f"Paramedik fazla mesai adaleti bozuk: {p_ot}"
    assert max(a_ot) - min(a_ot) <= 24, f"ATT fazla mesai adaleti bozuk: {a_ot}"


def test_non_overtime_wanting_protected_when_wanting_can_cover():
    personnel = _base_personnel(hedef=168)
    for p in personnel:
        p["fazla_mesai"] = p["id"] in ("p1", "p2", "a1", "a2", "d1", "d2")
    targets = {p["id"]: 168 for p in personnel}

    schedule, errors = generate_schedule(
        2027, 3, personnel, leaves={}, max_gun_asiri=3, holidays=set(), carryover_days=[], targets=targets
    )
    assert errors == []

    overtime, _hours = _overtime_hours(schedule, personnel, targets)
    for pid in ("p3", "p4", "a3", "a4", "d3", "d4"):
        assert overtime[pid] == 0, f"Fazla mesai istemeyen {pid} fazla mesai aldı: {overtime[pid]}s"
