"""Pure energy calculations. This module intentionally has no Home Assistant dependency."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from math import isfinite


def to_watts(value: float | int | None, unit: str | None) -> float | None:
    """Convert supported power units to watts; reject unknown units."""
    if value is None:
        return None
    numeric = float(value)
    normalized = (unit or "").strip().lower()
    if normalized in {"w", "watt", "watts"}:
        pass
    elif normalized in {"kw", "kilowatt", "kilowatts"}:
        numeric *= 1000
    elif normalized in {"mw", "megawatt", "megawatts"}:
        numeric *= 1_000_000
    else:
        return None
    return numeric if isfinite(numeric) else None


def to_kwh(value: float | int | None, unit: str | None) -> float | None:
    """Convert supported energy units to kWh; reject unknown units."""
    if value is None:
        return None
    numeric = float(value)
    normalized = (unit or "").strip().lower()
    if normalized in {"kwh", "kilowatt-hour", "kilowatt hours"}:
        pass
    elif normalized in {"wh", "watt-hour", "watt hours"}:
        numeric /= 1000
    elif normalized in {"mwh", "megawatt-hour", "megawatt hours"}:
        numeric *= 1000
    else:
        return None
    return numeric if isfinite(numeric) else None


def to_percent(value: float | int | None, unit: str | None) -> float | None:
    """Normalize state of charge without hiding invalid values by clamping."""
    if value is None:
        return None
    numeric = float(value)
    normalized = (unit or "").strip().lower()
    if normalized in {"1", "ratio", "fraction"}:
        numeric *= 100
    elif normalized in {"", "%", "percent", "percentage"}:
        if not normalized and 0 <= numeric <= 1:
            numeric *= 100
    else:
        return None
    if not isfinite(numeric) or not 0 <= numeric <= 100:
        return None
    return numeric


def positive_power_w(value_w: float | None, positive_direction: int = 1) -> float | None:
    """Return non-negative power in the configured consumption/flow direction."""
    if value_w is None:
        return None
    if positive_direction not in (-1, 1):
        raise ValueError("positive_direction must be either -1 or 1")
    value = float(value_w) * positive_direction
    if not isfinite(value):
        return None
    return max(0.0, value)


def import_power_w(raw_grid_power_w: float | None, sign: int = 1) -> float | None:
    """Return import-only power as a non-negative value."""
    return positive_power_w(raw_grid_power_w, sign)


def derive_house_load_power_w(
    *,
    inverter_power_w: float | None,
    grid_import_power_w: float | None,
    grid_export_power_w: float | None,
    battery_power_w: float | None = None,
    include_battery_flow: bool = False,
    negative_tolerance_w: float = 50.0,
) -> float | None:
    """Derive house demand from inverter generation and separate grid flows.

    The default balance is inverter AC/PV generation + grid import - grid export.
    When requested, signed battery power is also removed: positive means charging,
    negative means discharging. Invalid/missing inputs are not treated as zero.
    """
    required = (inverter_power_w, grid_import_power_w, grid_export_power_w)
    if any(value is None for value in required):
        return None
    values = [float(value) for value in required]
    if not all(isfinite(value) for value in values):
        return None

    house_load = values[0] + values[1] - values[2]
    if include_battery_flow:
        if battery_power_w is None or not isfinite(float(battery_power_w)):
            return None
        house_load -= float(battery_power_w)

    if house_load < -abs(negative_tolerance_w):
        return None
    return max(0.0, house_load)


def quarter_hour_start(timestamp: datetime) -> int:
    """Return the UTC epoch of the containing 15-minute interval."""
    return int(timestamp.timestamp() // 900) * 900


def average_power_kw(sum_w: float, samples: int) -> float | None:
    """Calculate an average power from accumulated watt samples."""
    if samples <= 0:
        return None
    result = sum_w / samples / 1000
    return result if isfinite(result) else None


def monthly_peak_kw(
    intervals: Iterable[dict[str, float | int | str]], month_key: str
) -> float | None:
    """Return the peak from verified time-weighted quarter-hour intervals only."""
    values = [
        float(item["average_import_kw"])
        for item in intervals
        if str(item.get("month_key", "")) == month_key
        and item.get("aggregation_method") == "time_weighted_v1"
        and int(item.get("sample_count", 0)) > 0
        and isfinite(float(item["average_import_kw"]))
    ]
    return max(values) if values else None


def shadow_peak_recommendation(
    *,
    grid_import_power_w: float | None,
    ev_charging_power_w: float | None,
    grid_limit_kw: float,
    safety_margin_pct: float = 10.0,
    battery_soc_pct: float | None = None,
    backup_reserve_pct: float | None = None,
    projected_quarter_import_kw: float | None = None,
) -> dict[str, str | float | None]:
    """Suggest conservative actions from the projected 15-minute grid-import mean.

    The instantaneous meter remains a compatibility fallback for callers that
    do not yet provide a quarter-hour projection. HEMS itself passes the
    time-weighted projection and deliberately supplies no instantaneous fallback.
    """
    if projected_quarter_import_kw is not None:
        import_kw = float(projected_quarter_import_kw)
    elif grid_import_power_w is not None:
        import_kw = max(0.0, float(grid_import_power_w)) / 1000
    else:
        return {
            "action": "insufficient_data",
            "reason": (
                "No valid time-weighted 15-minute grid-import estimate is available."
            ),
            "headroom_kw": None,
        }

    if not isfinite(import_kw) or import_kw < 0:
        return {
            "action": "insufficient_data",
            "reason": "The projected 15-minute grid-import value is invalid.",
            "headroom_kw": None,
        }
    if grid_limit_kw <= 0 or not isfinite(float(grid_limit_kw)):
        return {
            "action": "not_configured",
            "reason": "The grid import reference limit must be greater than zero.",
            "headroom_kw": None,
        }

    headroom_kw = grid_limit_kw - import_kw
    warning_limit_kw = grid_limit_kw * (
        1 - max(0.0, min(50.0, safety_margin_pct)) / 100
    )
    ev_is_charging = ev_charging_power_w is not None and ev_charging_power_w > 200

    if import_kw >= grid_limit_kw and ev_is_charging:
        action = "pause_ev_candidate"
        reason = (
            "The projected 15-minute grid import is at or above the configured "
            "reference limit."
        )
    elif import_kw >= warning_limit_kw and ev_is_charging:
        action = "reduce_ev_candidate"
        reason = (
            "The projected 15-minute grid import is inside the configured safety margin "
            "while the EV is charging."
        )
    elif import_kw >= grid_limit_kw:
        action = "battery_support_review"
        if battery_soc_pct is None:
            reason = "The grid limit is projected to be reached; battery SoC is unavailable."
        elif backup_reserve_pct is None:
            reason = (
                "The grid limit is projected to be reached; confirm the native Fronius "
                "backup reserve before considering battery support."
            )
        elif battery_soc_pct <= backup_reserve_pct:
            reason = (
                "The grid limit is projected to be reached, but the battery is at or "
                "below its configured backup reserve."
            )
        else:
            action = "battery_support_candidate"
            reason = (
                "Battery support may be evaluated above the confirmed backup reserve."
            )
    else:
        action = "no_action"
        reason = "The projected 15-minute mean remains below the warning threshold."

    return {
        "action": action,
        "reason": reason,
        "headroom_kw": round(headroom_kw, 3),
    }
