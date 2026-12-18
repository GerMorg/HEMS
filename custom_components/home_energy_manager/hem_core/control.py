"""Pure, bounded decisions for the optional active energy controller."""

from __future__ import annotations

from datetime import datetime, timedelta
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
        return {
            "status": "insufficient_data",
            "limit_pct": None,
            "reason": "Grid, SoC, PV and load forecasts are all required.",
        }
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
        return {
            "status": "invalid_input",
            "limit_pct": None,
            "reason": "A control input is not numeric.",
        }
    if not all(
        isfinite(value)
        for value in (projected, soc, pv, load, limit, margin, protect, saver)
    ):
        return {
            "status": "invalid_input",
            "limit_pct": None,
            "reason": "A control input is not finite.",
        }
    if projected < 0 or not 1 <= limit <= 100 or not 0 <= soc <= 100:
        return {
            "status": "invalid_input",
            "limit_pct": None,
            "reason": "Grid or battery values are outside valid ranges.",
        }

    peak_threshold_kw = limit * (1 - max(0.0, min(50.0, margin)) / 100)
    if projected >= peak_threshold_kw:
        return {
            "status": "peak_support",
            "limit_pct": 100,
            "reason": (
                "The projected 15-minute grid import is within the safety margin; "
                "full native battery discharge capability is released."
            ),
        }

    energy_deficit = pv < load
    if energy_deficit and soc < max(20.0, min(90.0, protect)):
        return {
            "status": "preserve_battery",
            "limit_pct": int(max(0.0, min(100.0, saver))),
            "reason": (
                "The next-24-hour PV forecast is below household demand and "
                "battery SoC is below its protection target."
            ),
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
    projected_quarter_net_import_kw: float | None,
    current_ev_power_w: float | None,
    grid_limit_kw: float,
    safety_margin_pct: float,
    max_current_a: int,
    phases: int,
    schedule_lead_hours: int,
    charging_efficiency_pct: float = 90.0,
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
        return {
            **eco,
            "reason": "Battery capacity, grid limit or charging phases are not configured.",
        }

    seconds_to_departure = (departure_at - now).total_seconds()
    if seconds_to_departure > lead_hours * 3600:
        return {**eco, "reason": "There is still enough time to prefer PV-surplus charging."}
    local_now = now.astimezone(departure_at.tzinfo)
    local_departure = departure_at.astimezone(departure_at.tzinfo)
    if local_now.date() != local_departure.date():
        return {
            **eco,
            "reason": (
                "Scheduled top-up is deferred until the local departure day; "
                "PV-surplus charging remains active."
            ),
        }

    energy_wh = required_charge_energy_wh(
        current_soc_pct=soc,
        target_soc_pct=target,
        battery_capacity_kwh=capacity,
        charging_efficiency_pct=charging_efficiency_pct,
    )
    stop_at = stop_time_seconds(departure_at, timezone_name)
    if energy_wh is None or stop_at is None or energy_wh < 100:
        return {**eco, "reason": "A valid remaining energy target and stop time are required."}

    if projected_quarter_net_import_kw is None or current_ev_power_w is None:
        return {
            **eco,
            "reason": "Fresh quarter-hour grid projection and EV power are required.",
        }
    try:
        projected_w = float(projected_quarter_net_import_kw) * 1000
        ev_power_w = max(0.0, float(current_ev_power_w))
    except (TypeError, ValueError, OverflowError):
        return {**eco, "reason": "Grid projection or EV power is invalid."}
    if not isfinite(projected_w) or not isfinite(ev_power_w):
        return {**eco, "reason": "Grid projection or EV power is invalid."}

    safe_import_w = limit * 1000 * (1 - max(0.0, min(50.0, margin)) / 100)
    non_ev_import_w = projected_w - ev_power_w
    available_w = max(0.0, safe_import_w - non_ev_import_w)
    amps_available = floor(available_w / (230.0 * phase_count))
    safe_amps = min(max(6, current_limit), amps_available)
    if safe_amps < 6:
        return {
            **eco,
            "reason": (
                "Not enough verified 15-minute grid headroom for minimum current; "
                "stay in PV-surplus mode."
            ),
        }

    return {
        "mode": "automatic_stop",
        "reason": (
            "The departure deadline is approaching; go-e Automatic Stop uses "
            "the remaining signed net-grid headroom."
        ),
        "target_soc_pct": round(target, 1),
        "energy_wh": energy_wh,
        "current_a": int(safe_amps),
        "stop_time_seconds": stop_at,
        "headroom_w": round(available_w, 0),
    }


def plan_solar_overflow_absorption(
    *,
    pv_profile: list[dict[str, Any]],
    load_profile: list[dict[str, Any]],
    battery_soc_pct: float | None,
    battery_capacity_kwh: float,
    battery_reserve_soc_pct: float,
    ev_soc_pct: float | None,
    ev_battery_capacity_kwh: float,
    ev_charging_efficiency_pct: float = 90.0,
    ev_max_target_soc_pct: float = 90.0,
    minimum_overflow_kwh: float = 0.8,
) -> dict[str, Any]:
    """Estimate future PV export and shift recoverable battery energy into a connected EV.

    The simulation uses a conservative PV P10 where available, otherwise an
    85% haircut to the median PV estimate. Household demand uses P90 where
    available, otherwise a 110% uplift. This deliberately underestimates
    exportable surplus. It does not change the Fronius reserve or request
    grid charging: it only schedules the EV as a flexible household load
    before the battery is forecast to fill.
    """
    if (
        battery_soc_pct is None
        or ev_soc_pct is None
        or len(pv_profile) < 90
        or len(load_profile) < 90
    ):
        return {"status": "insufficient_data", "shift_kwh": 0.0}

    try:
        battery_soc = float(battery_soc_pct)
        ev_soc = float(ev_soc_pct)
        battery_capacity = float(battery_capacity_kwh)
        ev_capacity = float(ev_battery_capacity_kwh)
        charging_efficiency = float(ev_charging_efficiency_pct)
        reserve_pct = float(battery_reserve_soc_pct)
        max_ev_soc = float(ev_max_target_soc_pct)
        minimum_overflow = float(minimum_overflow_kwh)
    except (TypeError, ValueError, OverflowError):
        return {"status": "invalid_input", "shift_kwh": 0.0}

    numeric = (
        battery_soc,
        ev_soc,
        battery_capacity,
        ev_capacity,
        charging_efficiency,
        reserve_pct,
        max_ev_soc,
        minimum_overflow,
    )
    if not all(isfinite(value) for value in numeric):
        return {"status": "invalid_input", "shift_kwh": 0.0}
    if not 0 <= battery_soc <= 100 or not 0 <= ev_soc <= 100:
        return {"status": "invalid_input", "shift_kwh": 0.0}
    if not 0 < battery_capacity <= 100 or not 0 < ev_capacity <= 120:
        return {"status": "capacity_unavailable", "shift_kwh": 0.0}
    if (
        not 0 <= reserve_pct < 100
        or not 80 <= charging_efficiency <= 100
        or not ev_soc < max_ev_soc <= 100
    ):
        return {"status": "target_unavailable", "shift_kwh": 0.0}

    reserve_kwh = battery_capacity * reserve_pct / 100
    battery_kwh = battery_capacity * battery_soc / 100
    available_battery_kwh = max(0.0, battery_kwh - reserve_kwh)
    ev_remaining_kwh = max(0.0, ev_capacity * (max_ev_soc - ev_soc) / 100)
    if available_battery_kwh < minimum_overflow or ev_remaining_kwh < minimum_overflow:
        return {"status": "no_flexible_capacity", "shift_kwh": 0.0}

    overflow_kwh = 0.0
    first_overflow_at: datetime | None = None
    battery_energy_at_first_overflow_kwh: float | None = None
    slots = min(96, len(pv_profile), len(load_profile))
    for index in range(slots):
        pv = pv_profile[index]
        load = load_profile[index]
        try:
            pv_median = float(pv["watts"])
            load_median = float(load["watts"])
            pv_p10 = pv.get("p10")
            load_p90 = load.get("p90_w")
            pv_power = (
                float(pv_p10)
                if pv_p10 is not None
                else pv_median * 0.85
            )
            load_power = (
                float(load_p90)
                if load_p90 is not None
                else load_median * 1.10
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            return {"status": "forecast_incomplete", "shift_kwh": 0.0}
        if (
            not all(isfinite(value) for value in (pv_power, load_power))
            or not 0 <= pv_power <= 100_000
            or not 0 <= load_power <= 100_000
        ):
            return {"status": "forecast_invalid", "shift_kwh": 0.0}

        net_energy_kwh = (pv_power - load_power) * 0.25 / 1000
        if net_energy_kwh >= 0:
            room_kwh = max(0.0, battery_capacity - battery_kwh)
            stored_kwh = min(room_kwh, net_energy_kwh)
            battery_kwh += stored_kwh
            overflow = net_energy_kwh - stored_kwh
            if overflow > 0:
                overflow_kwh += overflow
                if first_overflow_at is None:
                    try:
                        first_overflow_at = datetime.fromisoformat(
                            str(pv["datetime"]).replace("Z", "+00:00")
                        )
                    except (KeyError, TypeError, ValueError):
                        return {"status": "forecast_invalid", "shift_kwh": 0.0}
                    if first_overflow_at.tzinfo is None:
                        return {"status": "forecast_invalid", "shift_kwh": 0.0}
                    battery_energy_at_first_overflow_kwh = battery_kwh
        else:
            battery_kwh = max(reserve_kwh, battery_kwh + net_energy_kwh)

    # Only energy still available above reserve when forecast export begins
    # may be shifted; initial SoC alone would overstate headroom after
    # intervening household discharge.
    battery_headroom_at_overflow_kwh = max(
        0.0,
        (battery_energy_at_first_overflow_kwh or reserve_kwh) - reserve_kwh,
    )
    shift_kwh = min(
        overflow_kwh,
        available_battery_kwh,
        battery_headroom_at_overflow_kwh,
        ev_remaining_kwh,
    )
    if shift_kwh < minimum_overflow or first_overflow_at is None:
        return {
            "status": "no_forecast_export",
            "overflow_kwh": round(overflow_kwh, 3),
            "shift_kwh": 0.0,
        }

    deadline = first_overflow_at - timedelta(minutes=15)
    target_soc = min(
        max_ev_soc,
        ev_soc + shift_kwh * (charging_efficiency / 100) / ev_capacity * 100,
    )
    return {
        "status": "shift_available",
        "source": "forecast_battery_headroom",
        "overflow_kwh": round(overflow_kwh, 3),
        "shift_kwh": round(shift_kwh, 3),
        "target_soc_pct": round(target_soc, 1),
        "deadline_at": deadline.isoformat(),
        "battery_reserve_soc_pct": round(reserve_pct, 1),
    }
