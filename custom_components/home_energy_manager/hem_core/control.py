"""Pure, bounded decisions for the optional active energy controller."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from math import ceil, floor, isfinite
from typing import Any

from .mobility import required_charge_energy_wh, stop_time_seconds


def normalize_number_setpoint(
    value: float,
    minimum: float,
    maximum: float,
    step: float,
    *,
    round_down: bool = False,
    round_up: bool = False,
) -> float | None:
    """Clamp and quantize a requested value to a HA NumberEntity's live range.

    HA exposes native_min_value/native_max_value/native_step as the state
    attributes min/max/step. For go-e amp this range is dynamic: the APIv2
    integration updates it when mca/ama or the 16 A adapter limit changes.
    """
    try:
        requested = float(value)
        lower = float(minimum)
        upper = float(maximum)
        increment = float(step)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(isfinite(item) for item in (requested, lower, upper, increment)):
        return None
    if lower > upper or increment <= 0 or (round_down and round_up):
        return None

    bounded = max(lower, min(upper, requested))
    step_count = (bounded - lower) / increment
    if round_down:
        steps = floor(step_count + 1e-9)
    elif round_up:
        steps = ceil(step_count - 1e-9)
    else:
        steps = floor(step_count + 0.5 + 1e-9)
    normalized = lower + steps * increment
    if normalized > upper + 1e-7:
        if round_up:
            return None
        normalized = lower + floor((upper - lower) / increment + 1e-9) * increment
    return round(normalized, 6)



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
    min_current_a: int = 6,
    current_step_a: int = 1,
    charging_efficiency_pct: float = 90.0,
    required_energy_wh: float | None = None,
    priority_override: bool = False,
) -> dict[str, Any]:
    """Choose PV ECO or a safe, deadline-aware go-e Automatic Stop schedule.

    The native go-e stop-time field contains a local time-of-day, not a date.
    A departure within the next 24 hours may therefore be scheduled across
    midnight; the charger's native Automatic Stop logic owns the next-trip
    rollover. Hardware-in-the-loop validation remains a release requirement.
    """
    eco = {
        "mode": "eco",
        "reason": "Keep native go-e PV-surplus charging active.",
        "target_soc_pct": target_soc_pct if required_energy_wh is None else None,
        "target_energy_wh": required_energy_wh,
        "energy_wh": None,
        "current_a": None,
        "stop_time_seconds": None,
    }
    if not connected:
        return {**eco, "reason": "No vehicle is connected."}
    if now.tzinfo is None or departure_at is None:
        return {**eco, "reason": "A valid departure plan is not available."}
    if departure_at.tzinfo is None or departure_at <= now:
        return {**eco, "reason": "The planned departure is not in the future."}

    try:
        limit = float(grid_limit_kw)
        margin = float(safety_margin_pct)
        current_limit = int(max_current_a)
        phase_count = int(phases)
        lead_hours = int(schedule_lead_hours)
        minimum_current = int(min_current_a)
        current_step = int(current_step_a)
    except (TypeError, ValueError, OverflowError):
        return {**eco, "reason": "A charging parameter is invalid."}

    direct_energy = required_energy_wh is not None
    if direct_energy:
        try:
            energy_wh = float(required_energy_wh)
        except (TypeError, ValueError, OverflowError):
            return {**eco, "reason": "The GO-E energy target is invalid."}
        if not isfinite(energy_wh) or not 100 <= energy_wh <= 200_000:
            return {**eco, "reason": "The GO-E energy target is outside safe bounds."}
        target = None
        capacity = None
    else:
        if ev_soc_pct is None or target_soc_pct is None:
            return {**eco, "reason": "No legacy vehicle charge target is available."}
        try:
            soc = float(ev_soc_pct)
            target = float(target_soc_pct)
            capacity = float(battery_capacity_kwh)
        except (TypeError, ValueError, OverflowError):
            return {**eco, "reason": "A legacy vehicle charging parameter is invalid."}
        if not all(isfinite(value) for value in (soc, target, capacity)):
            return {**eco, "reason": "A legacy vehicle charging parameter is not finite."}
        if not 0 <= soc <= 100 or not 0 <= target <= 100 or target <= soc + 0.5:
            return {**eco, "reason": "The legacy vehicle charge target is already reached."}
        energy_wh = None

    if not all(isfinite(value) for value in (limit, margin)):
        return {**eco, "reason": "A charging parameter is not finite."}
    if (
        not 1 <= limit <= 100
        or phase_count not in {1, 3}
        or not 1 <= minimum_current <= current_limit <= 32
        or not 1 <= current_step <= 32
        or lead_hours < 1
    ):
        return {
            **eco,
            "reason": (
                "Grid limit, charger current range or phases are not configured."
            ),
        }

    seconds_to_departure = (
        departure_at.astimezone(UTC) - now.astimezone(UTC)
    ).total_seconds()
    # Automatic Stop's att value is only a local time-of-day. Restrict its
    # horizon to one day so a date-less command cannot target the wrong trip.
    if seconds_to_departure > 24 * 3600:
        return {
            **eco,
            "reason": "The departure is more than 24 hours away; keep PV charging for now.",
        }

    if not direct_energy:
        energy_wh = required_charge_energy_wh(
            current_soc_pct=soc,
            target_soc_pct=target,
            battery_capacity_kwh=capacity,
            charging_efficiency_pct=charging_efficiency_pct,
        )
    stop_at = stop_time_seconds(departure_at, timezone_name)
    if energy_wh is None or stop_at is None or energy_wh < 100:
        return {**eco, "reason": "A valid remaining energy target and stop time are required."}

    seconds_to_departure = (
        departure_at.astimezone(UTC) - now.astimezone(UTC)
    ).total_seconds()
    remaining_hours = seconds_to_departure / 3600

    if priority_override:
        # A manual trip is important, but it does not justify an immediate
        # maximum-power charge. Calculate the minimum current that can meet the
        # departure deadline with a 15% duration reserve and a 15-minute margin.
        # Only the configured grid-import target may be overridden, and only
        # when the calculated current actually needs that extra headroom.
        safe_import_w = limit * 1000 * (1 - max(0.0, min(50.0, margin)) / 100)
        projected_non_ev_w = None
        available_current_a = None
        if projected_quarter_net_import_kw is not None and current_ev_power_w is not None:
            try:
                projected_w = float(projected_quarter_net_import_kw) * 1000
                ev_power_w = max(0.0, float(current_ev_power_w))
                if isfinite(projected_w) and isfinite(ev_power_w):
                    projected_non_ev_w = projected_w - ev_power_w
                    available_current_a = max(
                        0,
                        floor((safe_import_w - projected_non_ev_w) / (230.0 * phase_count)),
                    )
            except (TypeError, ValueError, OverflowError):
                available_current_a = None

        maximum_supported_current = minimum_current + floor(
            (current_limit - minimum_current) / current_step + 1e-9
        ) * current_step
        max_power_w = 230.0 * phase_count * maximum_supported_current
        max_power_hours = energy_wh / max_power_w
        start_window_hours = min(
            24.0,
            max(float(lead_hours), max_power_hours * 1.15 + 0.25),
        )
        charge_time_budget_hours = max(0.0, (remaining_hours - 0.25) / 1.15)
        required_current = (
            energy_wh / (230.0 * phase_count * charge_time_budget_hours)
            if charge_time_budget_hours > 0
            else float("inf")
        )
        if charge_time_budget_hours <= 0:
            recommended_current_a = maximum_supported_current + current_step
        else:
            step_count = max(
                0,
                ceil((required_current - minimum_current) / current_step - 1e-9),
            )
            recommended_current_a = minimum_current + step_count * current_step
        deadline_feasible = recommended_current_a <= maximum_supported_current
        selected_current_a = (
            min(recommended_current_a, maximum_supported_current)
            if deadline_feasible
            else maximum_supported_current
        )

        common = {
            "target_soc_pct": round(target, 1) if target is not None else None,
            "target_energy_wh": round(energy_wh, 0),
            "energy_wh": energy_wh,
            "current_a": int(selected_current_a),
            "recommended_current_a": int(selected_current_a),
            "available_current_a": available_current_a,
            "safe_current_limit_a": available_current_a,
            "safe_grid_import_limit_w": round(safe_import_w, 0),
            "projected_non_ev_import_w": (
                round(projected_non_ev_w, 0)
                if projected_non_ev_w is not None
                else None
            ),
            "grid_limit_kw": round(limit, 3),
            "safety_margin_pct": round(margin, 1),
            "minimum_current_a": minimum_current,
            "maximum_current_a": maximum_supported_current,
            "current_step_a": current_step,
            "estimated_charge_hours": round(
                energy_wh / (230.0 * phase_count * selected_current_a), 2
            ),
            "maximum_power_charge_hours": round(max_power_hours, 2),
            "grid_top_up_window_hours": round(start_window_hours, 2),
            "deadline_feasible": deadline_feasible,
            "priority_override": True,
            "grid_limit_overridden": (
                available_current_a is not None
                and selected_current_a > available_current_a
            ),
            "crosses_midnight": (
                now.astimezone(departure_at.tzinfo).date()
                != departure_at.astimezone(departure_at.tzinfo).date()
            ),
        }
        if remaining_hours > start_window_hours:
            return {
                **eco,
                **common,
                "current_a": None,
                "reason": (
                    "Manual trip is armed. Keep PV-surplus charging in ECO; "
                    "activate Next Trip only inside the calculated grid top-up window."
                ),
            }

        if deadline_feasible:
            return {
                **common,
                "mode": "automatic_stop",
                "stop_time_seconds": stop_at,
                "reason": (
                    "Manual trip: Next Trip can meet the departure target. "
                    "Use the lowest phase/current combination that meets the "
                    "deadline with reserve; override the configured grid target "
                    "only when the required current exceeds verified headroom."
                ),
            }

        return {
            **common,
            "mode": "default_charge",
            "reason": (
                "Manual trip: even the maximum verified charger current cannot "
                "meet the deadline through Next Trip with the required reserve. "
                "Use supervised Default/Basic as a best-effort fallback, bounded "
                "by the native GO-e DWO energy ceiling."
            ),
            "stop_time_seconds": stop_at,
        }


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
    maximum_safe_current = min(current_limit, amps_available)
    if maximum_safe_current < minimum_current:
        return {
            **eco,
            "reason": (
                f"Grid headroom is below the wallbox minimum of {minimum_current} A; "
                "remain in PV-surplus mode until safe grid capacity is available."
            ),
            "available_current_a": amps_available,
            "minimum_current_a": minimum_current,
        }

    # Quantize down from the live minimum. Never round a safe headroom value
    # upward to a current step that could exceed the grid limit.
    step_count = floor(
        (maximum_safe_current - minimum_current) / current_step + 1e-9
    )
    safe_amps = minimum_current + step_count * current_step
    if safe_amps < minimum_current or safe_amps > current_limit:
        return {**eco, "reason": "No valid current setpoint exists in the live charger range."}

    charge_power_w = 230.0 * phase_count * safe_amps
    estimated_charge_hours = energy_wh / charge_power_w
    start_window_hours = min(
        24.0,
        max(float(lead_hours), estimated_charge_hours * 1.15 + 0.25),
    )
    remaining_hours = seconds_to_departure / 3600
    if remaining_hours > start_window_hours:
        return {
            **eco,
            "reason": (
                "There is still enough time to prefer PV-surplus charging; "
                "the grid top-up window has not started."
            ),
            "estimated_charge_hours": round(estimated_charge_hours, 2),
            "grid_top_up_window_hours": round(start_window_hours, 2),
            "supported_current_a": safe_amps,
        }

    deadline_feasible = estimated_charge_hours <= remaining_hours
    reason = (
        "The next-departure deadline is approaching; use the highest current "
        "supported by the live charger range and verified grid headroom."
    )
    if not deadline_feasible:
        reason = (
            "Start grid charging now at the highest safe supported current. "
            "The remaining time is shorter than the estimated charge duration, "
            "so the target SoC cannot be guaranteed."
        )

    local_now = now.astimezone(departure_at.tzinfo)
    local_departure = departure_at.astimezone(departure_at.tzinfo)
    return {
        "mode": "automatic_stop",
        "reason": reason,
        "target_soc_pct": round(target, 1) if target is not None else None,
        "target_energy_wh": round(energy_wh, 0),
        "energy_wh": energy_wh,
        "current_a": int(safe_amps),
        "stop_time_seconds": stop_at,
        "headroom_w": round(available_w, 0),
        "safe_grid_import_limit_w": round(safe_import_w, 0),
        "projected_non_ev_import_w": round(non_ev_import_w, 0),
        "available_current_a": int(amps_available),
        "safe_current_limit_a": int(maximum_safe_current),
        "grid_limit_kw": round(limit, 3),
        "safety_margin_pct": round(margin, 1),
        "minimum_current_a": minimum_current,
        "maximum_current_a": current_limit,
        "current_step_a": current_step,
        "estimated_charge_hours": round(estimated_charge_hours, 2),
        "grid_top_up_window_hours": round(start_window_hours, 2),
        "deadline_feasible": deadline_feasible,
        "crosses_midnight": local_now.date() != local_departure.date(),
    }


def _use_default_charge_when_deadline_is_infeasible(
    plan: dict[str, Any],
) -> dict[str, Any]:
    """Use go-e Basic/Default only for a safe, immediately supervised best effort."""
    if plan.get("mode") != "automatic_stop" or plan.get("deadline_feasible") is not False:
        return plan
    return {
        **plan,
        "mode": "default_charge",
        "reason": (
            "The native go-e Next Trip calculation says there is not enough time "
            "to reach the requested SoC. Switch to Default/Basic charging now at "
            f"{plan['current_a']} A and keep the verified grid limit; HEMS must "
            "supervise the live vehicle SoC and return to ECO at the target. "
            "The departure target remains at risk."
        ),
    }


def plan_ev_charge_with_phase_control(
    *,
    phase_control_available: bool,
    preferred_phases: int | None = None,
    **plan_kwargs: Any,
) -> dict[str, Any]:
    """Plan a departure charge using native EVSE phase selection where mapped.

    PV charging remains under the go-e firmware's automatic phase logic (psm=0).
    Manual trips select the lowest phase count and current that can meet the
    departure deadline. A previously selected phase count is retained where
    it remains feasible to prevent control oscillation.
    """
    configured_phases = int(plan_kwargs.get("phases", 3))
    if plan_kwargs.get("priority_override"):
        if not phase_control_available:
            plan = plan_ev_charge(**{**plan_kwargs, "phases": configured_phases})
            return {**plan, "phases": configured_phases, "phase_mode": None}

        # Keep the already selected phase count for this same trip where possible.
        # Otherwise prefer one phase and add three phases only when one phase
        # cannot achieve the departure deadline within the live current ceiling.
        candidates = []
        if preferred_phases in {1, 3}:
            candidates.append(int(preferred_phases))
        candidates.extend(phase for phase in (1, 3) if phase not in candidates)

        last_plan = None
        for phase_count in candidates:
            plan = plan_ev_charge(**{**plan_kwargs, "phases": phase_count})
            last_plan = plan
            if plan.get("deadline_feasible") is not False:
                return {
                    **plan,
                    "phases": phase_count,
                    "phase_mode": (
                        "0"
                        if plan.get("mode") == "eco"
                        else "1"
                        if phase_count == 1
                        else "2"
                    ),
                }

        # Neither phase configuration can meet the deadline. The supervised
        # fallback uses three phases (or the configured fixed phase count
        # where phase switching is unavailable).
        fallback_phases = 3
        fallback_plan = (
            last_plan
            if last_plan is not None and last_plan.get("phases") == fallback_phases
            else plan_ev_charge(**{**plan_kwargs, "phases": fallback_phases})
        )
        return {
            **fallback_plan,
            "mode": "default_charge",
            "phases": fallback_phases,
            "phase_mode": "2",
        }

    if not phase_control_available:
        plan = _use_default_charge_when_deadline_is_infeasible(
            plan_ev_charge(**plan_kwargs)
        )
        return {
            **plan,
            "phases": configured_phases,
            "phase_mode": None,
        }

    single_phase = plan_ev_charge(**{**plan_kwargs, "phases": 1})
    if single_phase.get("mode") != "automatic_stop":
        return {**single_phase, "phases": 1, "phase_mode": "0"}

    if single_phase.get("deadline_feasible"):
        return {**single_phase, "phases": 1, "phase_mode": "1"}

    three_phase = plan_ev_charge(**{**plan_kwargs, "phases": 3})
    if three_phase.get("mode") == "automatic_stop":
        return {
            **_use_default_charge_when_deadline_is_infeasible(three_phase),
            "phases": 3,
            "phase_mode": "2",
        }

    # If three phases have enough time to defer grid top-up, keep native PV
    # charging active and let the wallbox choose phases automatically.
    if (
        three_phase.get("estimated_charge_hours") is not None
        and "enough time" in str(three_phase.get("reason", "")).lower()
    ):
        return {**three_phase, "phases": 3, "phase_mode": "0"}

    # Three-phase charging is not currently supported by the verified grid
    # headroom (for example, below its 6 A minimum). Retain the safe one-phase
    # best-effort current; when even that cannot meet the deadline, use the
    # supervised Default/Basic fallback instead of a non-starting Next Trip.
    return {
        **_use_default_charge_when_deadline_is_infeasible(single_phase),
        "phases": 1,
        "phase_mode": "1",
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
