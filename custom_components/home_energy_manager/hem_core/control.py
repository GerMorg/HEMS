"""Pure, bounded decisions for the optional active energy controller."""

from __future__ import annotations

from datetime import datetime
from math import floor, isfinite
from typing import Any

from .mobility import required_charge_energy_wh, stop_time_seconds


def recommend_battery_discharge_limit(
    *,
    projected_quarter_import_kw: float | None,
    grid_limit_kw: float,
    safety_margin_pct: float,
    battery_soc_pct: float | None,
    pv_next_24h_kwh: float | None,
    load_next_24h_kwh: float | None,
    protect_soc_pct: float,
    saver_discharge_pct: float,
) -> dict[str, Any]:
    """Conserve battery energy in a forecast deficit, but release it for grid peaks.

    This only selects the Fronius battery discharge power cap. The native
    minimum reserve, backup reserve, battery charge policy and AC power limit
    are deliberately outside this controller.
    """
    required = (
        projected_quarter_import_kw,
        battery_soc_pct,
        pv_next_24h_kwh,
        load_next_24h_kwh,
    )
    if any(value is None for value in required):
        return {"status": "insufficient_data", "limit_pct": None, "reason": "Grid, SoC, PV and load forecasts are all required."}
    try:
        projected = float(projected_quarter_import_kw)
        soc = float(battery_soc_pct)
        pv = float(pv_next_24h_kwh)
        load = float(load_next_24h_kwh)
        limit = float(grid_limit_kw)
        margin = float(safety_margin_pct)
        protect = float(protect_soc_pct)
        saver = float(saver_discharge_pct)
    except (TypeError, ValueError, OverflowError):
        return {"status": "invalid_input", "limit_pct": None, "reason": "A control input is not numeric."}
    if not all(isfinite(value) for value in (projected, soc, pv, load, limit, margin, protect, saver)):
        return {"status": "invalid_input", "limit_pct": None, "reason": "A control input is not finite."}
    if projected < 0 or not 1 <= limit <= 100 or not 0 <= soc <= 100:
        return {"status": "invalid_input", "limit_pct": None, "reason": "Grid or battery values are outside valid ranges."}

    peak_threshold_kw = limit * (1 - max(0.0, min(50.0, margin)) / 100)
    if projected >= peak_threshold_kw:
        return {
            "status": "peak_support",
            "limit_pct": 100,
            "reason": "The projected 15-minute grid import is within the safety margin; full native battery discharge capability is released.",
        }

    energy_deficit = pv < load
    if energy_deficit and soc < max(20.0, min(90.0, protect)):
        return {
            "status": "preserve_battery",
            "limit_pct": int(max(0.0, min(100.0, saver))),
            "reason": "The next-24-hour PV forecast is below expected household demand and battery SoC is below the protection target.",
        }
    return {
        "status": "normal",
        "limit_pct": 100,
        "reason": "The PV outlook and battery state do not require a discharge cap.",
    }


def plan_ev_charge(
    *,
    connected: bool,
    ev_soc_pct: float | None,
    target_soc_pct: float | None,
    departure_at: datetime | None,
    now: datetime,
    timezone_name: str,
    battery_capacity_kwh: float,
    projected_quarter_import_kw: float | None,
    current_ev_power_w: float | None,
    grid_limit_kw: float,
    safety_margin_pct: float,
    max_current_a: int,
    phases: int,
    schedule_lead_hours: int,
) -> dict[str, Any]:
    """Choose ECO or bounded go-e Automatic Stop mode for an imminent departure."""
    eco = {
        "mode": "eco",
        "reason": "Keep native go-e PV-surplus charging active.",
        "target_soc_pct": target_soc_pct,
        "energy_wh": None,
        "current_a": None,
        "stop_time_seconds": None,
    }
    if not connected:
        return {**eco, "reason": "No vehicle is connected."}
    if now.tzinfo is None or ev_soc_pct is None or target_soc_pct is None or departure_at is None:
        return {**eco, "reason": "Vehicle SoC or departure plan is not available."}
    if departure_at.tzinfo is None or departure_at <= now:
        return {**eco, "reason": "The planned departure is not in the future."}

    try:
        soc = float(ev_soc_pct)
        target = float(target_soc_pct)
        capacity = float(battery_capacity_kwh)
        limit = float(grid_limit_kw)
        margin = float(safety_margin_pct)
        current_limit = int(max_current_a)
        phase_count = int(phases)
        lead_hours = int(schedule_lead_hours)
    except (TypeError, ValueError, OverflowError):
        return {**eco, "reason": "A vehicle charging parameter is invalid."}

    if not all(isfinite(value) for value in (soc, target, capacity, limit, margin)):
        return {**eco, "reason": "A vehicle charging parameter is not finite."}
    if not 0 <= soc <= 100 or not 0 <= target <= 100 or target <= soc + 0.5:
        return {**eco, "reason": "The vehicle already has the required charge."}
    if not 0 < capacity <= 120 or not 1 <= limit <= 100 or phase_count not in {1, 3}:
        return {**eco, "reason": "Battery capacity, grid limit or charging phases are not configured."}

    seconds_to_departure = (departure_at - now).total_seconds()
    if seconds_to_departure > lead_hours * 3600:
        return {**eco, "reason": "There is still enough time to prefer PV-surplus charging."}
    local_now = now.astimezone(departure_at.tzinfo)
    local_departure = departure_at.astimezone(departure_at.tzinfo)
    if local_now.date() != local_departure.date():
        return {**eco, "reason": "Scheduled grid top-up is deferred until the local departure day; PV-surplus charging remains active."}

    energy_wh = required_charge_energy_wh(
        current_soc_pct=soc,
        target_soc_pct=target,
        battery_capacity_kwh=capacity,
    )
    stop_at = stop_time_seconds(departure_at, timezone_name)
    if energy_wh is None or stop_at is None or energy_wh < 100:
        return {**eco, "reason": "A valid remaining energy target and stop time are required."}

    if projected_quarter_import_kw is None or current_ev_power_w is None:
        return {**eco, "reason": "Fresh quarter-hour grid projection and EV power are required before scheduled charging."}
    try:
        projected_w = float(projected_quarter_import_kw) * 1000
        ev_power_w = max(0.0, float(current_ev_power_w))
    except (TypeError, ValueError, OverflowError):
        return {**eco, "reason": "Grid projection or EV power is invalid."}
    if not isfinite(projected_w) or not isfinite(ev_power_w) or projected_w < 0:
        return {**eco, "reason": "Grid projection or EV power is invalid."}

    safe_import_w = limit * 1000 * (1 - max(0.0, min(50.0, margin)) / 100)
    non_ev_import_w = max(0.0, projected_w - ev_power_w)
    available_w = max(0.0, safe_import_w - non_ev_import_w)
    amps_available = floor(available_w / (230.0 * phase_count))
    safe_amps = min(max(6, current_limit), amps_available)
    if safe_amps < 6:
        return {
            **eco,
            "reason": "Not enough verified 15-minute grid headroom for the minimum charging current; stay in PV-surplus mode.",
        }

    return {
        "mode": "automatic_stop",
        "reason": "Departure is approaching; go-e Automatic Stop will deliver the required energy by the planned time within the measured grid headroom.",
        "target_soc_pct": round(target, 1),
        "energy_wh": energy_wh,
        "current_a": int(safe_amps),
        "stop_time_seconds": stop_at,
        "headroom_w": round(available_w, 0),
    }
