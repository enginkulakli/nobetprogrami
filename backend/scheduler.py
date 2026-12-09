"""Nöbet motoru dış arayüzü (Google OR-Tools CP-SAT motoruna temiz cephe / facade)."""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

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
    build_assignments_from_days,
    contrast_text_color,
    default_color_for_index,
    is_driver_eligible,
    is_health_role,
    iter_days,
    normalize_hex_color,
    task_time_window,
)
from engine.cpsat_solver import SolveResult, solve_monthly_schedule
from engine.leave_rules import (
    block_calendar_days,
    compute_normal_target,
    derive_leave_constraints,
    extract_annual_leave_blocks,
)
from engine.validator import (
    compute_violations,
    evaluate_manual_candidates,
    validate_manual_assignment,
    validate_schedule,
)
from models import MonthlySchedule


def generate_schedule(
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
) -> Tuple[MonthlySchedule, List[str]]:
    """Geriye dönük uyumlu arayüz: (MonthlySchedule, errors) döndürür."""
    result = solve_monthly_schedule(
        yil=yil,
        ay=ay,
        personnel=personnel,
        leaves=leaves,
        max_gun_asiri=max_gun_asiri,
        holidays=holidays,
        carryover_days=carryover_days,
        targets=targets,
        saglikci_max_nobet_araligi=saglikci_max_nobet_araligi,
        time_limit_seconds=time_limit_seconds,
    )
    if result.schedule is not None:
        return result.schedule, result.errors
    empty = MonthlySchedule(yil=yil, ay=ay, gunler=[], assignments=[], ihlaller=result.errors[:], solver_status=result.status)
    return empty, result.errors


__all__ = [
    "DEFAULT_MAX_GUN_ASIRI",
    "DEFAULT_SAGLIKCI_MAX_GAP",
    "DRIVER_SLOTS",
    "DRIVER_TASKS",
    "PERIOD_LABELS",
    "SLOT_LABELS",
    "SLOT_TO_TASK",
    "SLOTS_ORDER",
    "TASKS",
    "TWELVE_TASKS",
    "TWENTY_FOUR_TASKS",
    "SolveResult",
    "block_calendar_days",
    "build_assignments_from_days",
    "compute_normal_target",
    "compute_violations",
    "contrast_text_color",
    "default_color_for_index",
    "derive_leave_constraints",
    "evaluate_manual_candidates",
    "extract_annual_leave_blocks",
    "generate_schedule",
    "is_driver_eligible",
    "is_health_role",
    "iter_days",
    "normalize_hex_color",
    "solve_monthly_schedule",
    "task_time_window",
    "validate_manual_assignment",
    "validate_schedule",
]
