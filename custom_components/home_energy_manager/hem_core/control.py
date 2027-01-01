"""Pure, bounded decisions for the optional active energy controller."""

from __future__ import annotations

from datetime import UTC, datetime
from math import ceil, floor, isfinite
from typing import Any

from .mobility import stop_time_seconds

MAX_BASELINE_FORECAST_AGE_SECONDS = 6 * 60 * 60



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
    previous_status: str | None = None,
    previous_limit_pct: float | None = None,
) -> dict[str, Any]:
    """Select a bounded discharge cap with hysteresis and a gentle release ramp.

    Grid-peak support is an emergency override and may enter immediately.
    It is released only after the projected import has recovered below the
    normal trigger by a separate margin. Reserve protection enters below the
    SoC target and remains active through a small SoC/forecast deadband. When
    the reserve is safe again, the discharge cap is raised in 10-point steps.
    The native Fronius reserve and backup reserve are never changed here.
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
        previous_limit = (
            float(previous_limit_pct)
            if previous_limit_pct is not None
            else None
        )
    except (TypeError, ValueError, OverflowError):
        return {
            "status": "invalid_input",
            "limit_pct": None,
            "reason": "A control input is not numeric.",
        }
    numeric_values = (projected, soc, pv, load, limit, margin, protect, saver)
    if previous_limit is not None:
        numeric_values = (*numeric_values, previous_limit)
    if not all(isfinite(value) for value in numeric_values):
        return {
            "status": "invalid_input",
            "limit_pct": None,
            "reason": "A control input is not finite.",
        }
    if (
        projected < 0
        or not 1 <= limit <= 100
        or not 0 <= soc <= 100
        or pv < 0
        or load < 0
        or not 0 <= protect <= 100
        or not 0 <= saver <= 100
        or (previous_limit is not None and not 0 <= previous_limit <= 100)
    ):
        return {
            "status": "invalid_input",
            "limit_pct": None,
            "reason": "Grid, forecast or battery values are outside valid ranges.",
        }

    peak_threshold_kw = limit * (
        1 - max(0.0, min(50.0, margin)) / 100
    )
    peak_release_hysteresis_kw = max(0.5, limit * 0.05)
    was_peak_support = previous_status == "peak_support"
    peak_active = (
        projected >= peak_threshold_kw - peak_release_hysteresis_kw
        if was_peak_support
        else projected >= peak_threshold_kw
    )
    if peak_active:
        return {
            "status": "peak_support",
            "limit_pct": 100,
            "peak_enter_threshold_kw": round(peak_threshold_kw, 3),
            "peak_release_threshold_kw": round(
                peak_threshold_kw - peak_release_hysteresis_kw, 3
            ),
            "previous_status": previous_status,
            "previous_limit_pct": previous_limit,
            "reason": (
                "The projected 15-minute grid import is at the peak threshold; "
                "full native battery discharge capability is released. Once active, "
                "peak support remains until the projection clears a wider release band."
            ),
        }

    energy_gap_kwh = load - pv
    was_preserving = (
        previous_status in {"preserve_battery", "release_ramp"}
        and previous_limit is not None
        and previous_limit < 100
    )
    energy_deficit = (
        energy_gap_kwh > -0.5 if was_preserving else energy_gap_kwh > 0.5
    )
    reserve_is_low = (
        soc <= protect + 1.0 if was_preserving else soc < protect - 1.0
    )
    if energy_deficit and reserve_is_low:
        return {
            "status": "preserve_battery",
            "limit_pct": int(max(0.0, min(100.0, saver))),
            "energy_gap_kwh": round(energy_gap_kwh, 3),
            "previous_status": previous_status,
            "previous_limit_pct": previous_limit,
            "reason": (
                "The 24-hour PV outlook indicates a material energy deficit and "
                "the battery is below its protection band. The configured saver "
                "discharge limit remains active through the hysteresis band."
            ),
        }

    if (
        previous_status in {"preserve_battery", "release_ramp"}
        and previous_limit is not None
        and previous_limit < 100
    ):
        next_limit = min(100.0, previous_limit + 10.0)
        return {
            "status": "release_ramp" if next_limit < 100 else "normal",
            "limit_pct": int(round(next_limit)),
            "energy_gap_kwh": round(energy_gap_kwh, 3),
            "previous_status": previous_status,
            "previous_limit_pct": previous_limit,
            "release_step_pct": 10,
            "reason": (
                "Reserve protection is no longer required. The discharge limit "
                "is being returned to native Fronius control in bounded 10-point steps."
            ),
        }

    return {
        "status": "normal",
        "limit_pct": 100,
        "energy_gap_kwh": round(energy_gap_kwh, 3),
        "peak_enter_threshold_kw": round(peak_threshold_kw, 3),
        "peak_release_threshold_kw": round(
            peak_threshold_kw - peak_release_hysteresis_kw, 3
        ),
        "previous_status": previous_status,
        "previous_limit_pct": previous_limit,
        "reason": "The PV outlook and battery state do not require a discharge cap.",
    }

def plan_ev_baseline_recovery(
    *,
    connected: bool,
    required_energy_wh: float | None,
    pv_forecast_next_hour_w: float | None,
    pv_forecast_age_seconds: float | None,
    pv_forecast_coverage_pct: float | None,
    household_load_forecast_p90_w: float | None,
    grid_export_power_w: float | None,
    grid_export_age_seconds: float | None,
    projected_quarter_net_import_kw: float | None,
    current_ev_power_w: float | None,
    grid_limit_kw: float,
    safety_margin_pct: float,
    max_current_a: int,
    min_current_a: int,
    current_step_a: int,
    phases: int,
    phase_control_available: bool,
    baseline_charge_active: bool = False,
) -> dict[str, Any]:
    """Plan a gentle baseline top-up without a synthetic departure or time stop.

    Native PV ECO remains in charge whenever measured export or the
    conservative near-term forecast indicates surplus. When no surplus is
    expected, the planner may allow a low-current maintenance tranche only
    when fresh grid telemetry verifies enough quarter-hour headroom. The
    caller bounds the session with the native GO-E DWO energy ceiling and WH
    session meter; this function never writes Next Trip's stop-time field.
    """
    eco = {
        "mode": "eco",
        "planning_status": "baseline_recovery",
        "reason": "Keep native go-e PV-surplus charging active during baseline recovery.",
        "target_energy_wh": required_energy_wh,
        "energy_wh": None,
        "current_a": None,
        "stop_time_seconds": None,
        "priority_override": False,
        "phases": phases,
        "phase_mode": "0" if phase_control_available else None,
    }
    if not connected:
        return {**eco, "reason": "No vehicle is connected."}
    if required_energy_wh is None:
        return {
            **eco,
            "planning_status": "waiting_for_energy_estimate",
            "reason": "A frozen ID.4 planning snapshot is required.",
        }
    try:
        energy_wh = float(required_energy_wh)
        pv_w = float(pv_forecast_next_hour_w)
        pv_age = float(pv_forecast_age_seconds)
        coverage = float(pv_forecast_coverage_pct)
        load_p90_w = float(household_load_forecast_p90_w)
        export_w = float(grid_export_power_w)
        export_age = float(grid_export_age_seconds)
        projected_w = float(projected_quarter_net_import_kw) * 1000.0
        ev_power_w = float(current_ev_power_w)
        limit_kw = float(grid_limit_kw)
        margin_pct = float(safety_margin_pct)
        max_a = int(max_current_a)
        min_a = int(min_current_a)
        step_a = int(current_step_a)
        phase_count = 1 if phase_control_available else int(phases)
    except (TypeError, ValueError, OverflowError):
        return {
            **eco,
            "planning_status": "baseline_recovery_waiting_for_telemetry",
            "reason": (
                "Fresh PV forecast, household load, GO-E power and grid-flow "
                "telemetry are required before a baseline grid top-up can be authorised."
            ),
        }
    numeric = (
        energy_wh, pv_w, pv_age, coverage, load_p90_w, export_w, export_age,
        projected_w, ev_power_w, limit_kw, margin_pct,
    )
    if not all(isfinite(value) for value in numeric):
        return {
            **eco,
            "planning_status": "baseline_recovery_waiting_for_telemetry",
            "reason": "A baseline recovery input is not finite.",
        }
    if (
        not 100 <= energy_wh <= 200_000
        or not 0 <= pv_w <= 100_000
        or not 0 <= pv_age <= MAX_BASELINE_FORECAST_AGE_SECONDS
        or not 50 <= coverage <= 100
        or not 0 <= load_p90_w <= 100_000
        or not 0 <= export_w <= 100_000
        or not 0 <= export_age <= 120
        or not 0 <= ev_power_w <= 100_000
        or not 1 <= limit_kw <= 100
        or not 0 <= margin_pct <= 50
        or phase_count not in {1, 3}
        or not 1 <= min_a <= max_a <= 32
        or not 1 <= step_a <= 32
    ):
        return {
            **eco,
            "planning_status": "baseline_recovery_invalid_telemetry",
            "reason": "Baseline recovery telemetry or charger limits are outside safe bounds.",
        }

    # Let the wallbox use genuine PV surplus first. A conservative household
    # load band, not the point estimate, is used to avoid opportunistic grid
    # charging when cloud cover may briefly lift generation.
    if export_w > 150.0 or pv_w > load_p90_w + 150.0:
        return {
            **eco,
            "reason": (
                "Measured export or the conservative next-hour PV forecast indicates "
                "surplus; retain native ECO and let the wallbox use solar energy."
            ),
        }
    if ev_power_w > 150.0 and not baseline_charge_active:
        return {
            **eco,
            "reason": (
                "A charging session is already active. Keep PV ECO until the "
                "existing session has stopped; do not take over a live charge."
            ),
        }

    safe_import_w = limit_kw * 1000.0 * (1.0 - margin_pct / 100.0)
    non_ev_import_w = projected_w - max(0.0, ev_power_w)
    available_w = max(0.0, safe_import_w - non_ev_import_w)
    available_a = floor(available_w / (230.0 * phase_count))
    supported_max_a = min(max_a, available_a)
    if supported_max_a < min_a:
        return {
            **eco,
            "reason": (
                f"Grid headroom is below the wallbox minimum of {min_a} A; "
                "wait for a safer quarter-hour and keep PV ECO."
            ),
            "available_current_a": available_a,
            "minimum_current_a": min_a,
        }

    # Baseline restoration is a maintenance task, not a deadline charge:
    # select the minimum live current instead of maximising charging speed.
    return {
        **eco,
        "mode": "default_charge",
        "planning_status": "baseline_recovery",
        "reason": (
            "No conservative near-term PV surplus is expected. Restore the "
            "ID.4 baseline at the lowest supported current, bounded by the "
            "native GO-E DWO/WH session-energy limit. No Next Trip stop time is used."
        ),
        "energy_wh": round(energy_wh),
        "current_a": min_a,
        "phases": phase_count,
        "phase_mode": "1" if phase_control_available else None,
        "available_headroom_w": round(available_w),
        "available_current_a": available_a,
        "safe_current_limit_a": supported_max_a,
        "safe_grid_import_limit_w": round(safe_import_w),
        "projected_non_ev_import_w": round(non_ev_import_w),
        "grid_limit_kw": round(limit_kw, 3),
        "safety_margin_pct": round(margin_pct, 1),
        "minimum_current_a": min_a,
        "maximum_current_a": max_a,
        "current_step_a": step_a,
    }


def plan_ev_charge(
    *,
    connected: bool,
    departure_at: datetime | None,
    now: datetime,
    timezone_name: str,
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

    if required_energy_wh is None:
        return {
            **eco,
            "reason": (
                "A confident HEMS-owned EV energy shortfall is required before "
                "scheduled grid charging can be planned."
            ),
        }
    try:
        energy_wh = float(required_energy_wh)
    except (TypeError, ValueError, OverflowError):
        return {**eco, "reason": "The GO-E energy shortfall is invalid."}
    if not isfinite(energy_wh) or not 100 <= energy_wh <= 200_000:
        return {**eco, "reason": "The GO-E energy shortfall is outside safe bounds."}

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
            "so the planned journey-energy shortfall cannot be delivered in time."
        )

    local_now = now.astimezone(departure_at.tzinfo)
    local_departure = departure_at.astimezone(departure_at.tzinfo)
    return {
        "mode": "automatic_stop",
        "reason": reason,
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
            "to deliver the required journey-energy shortfall. Switch to "
            "Default/Basic only as a supervised fallback, bounded by the native "
            "DWO limit and fresh GO-E WH session counter. No vehicle-cloud SoC "
            "is used; the departure target remains at risk."
        ),
    }


def plan_ev_charge_with_phase_control(
    *,
    phase_control_available: bool,
    preferred_phases: int | None = None,
    **plan_kwargs: Any,
) -> dict[str, Any]:
    """Plan a departure charge without oscillating phases or escalating auto trips.

    A confirmed phase choice is preferred for the same trip. Automatic/learned
    trips always remain in the native Next Trip mode when a safe setpoint exists;
    Default/Basic is reserved for an explicitly prioritised manual departure.
    """
    configured_phases = int(plan_kwargs.get("phases", 3))
    priority_override = bool(plan_kwargs.get("priority_override"))

    if not phase_control_available:
        plan = plan_ev_charge(**plan_kwargs)
        if priority_override:
            plan = _use_default_charge_when_deadline_is_infeasible(plan)
        elif plan.get("mode") == "automatic_stop" and plan.get("deadline_feasible") is False:
            plan = {
                **plan,
                "deadline_at_risk": True,
                "reason": (
                    f"{plan.get('reason', '')} The automatic/learned trip remains in "
                    "Next Trip at the highest safe supported current; HEMS will not "
                    "escalate it to Default/Basic."
                ).strip(),
            }
        return {
            **plan,
            "phases": configured_phases,
            "phase_mode": None,
        }

    # Keep a confirmed phase for this trip. For a new trip, begin with one phase
    # and add three phases only when that is required to meet the deadline or
    # when one-phase charging cannot start but three-phase safely can.
    candidates: list[int] = []
    if preferred_phases in {1, 3}:
        candidates.append(int(preferred_phases))
    candidates.extend(phase for phase in (1, 3) if phase not in candidates)

    plans: dict[int, dict[str, Any]] = {
        phase: plan_ev_charge(**{**plan_kwargs, "phases": phase})
        for phase in candidates
    }

    def with_phase(plan: dict[str, Any], phase_count: int) -> dict[str, Any]:
        phase_mode = (
            "0"
            if plan.get("mode") == "eco"
            else "1"
            if phase_count == 1
            else "2"
        )
        return {
            **plan,
            "phases": phase_count,
            "phase_mode": phase_mode,
        }

    if priority_override:
        # Manual user-entered trips may use the explicit emergency fallback,
        # but only after checking both phase configurations.
        for phase_count in candidates:
            plan = plans[phase_count]
            if plan.get("deadline_feasible") is not False:
                return with_phase(plan, phase_count)

        fallback = plans.get(3) or plan_ev_charge(
            **{**plan_kwargs, "phases": 3}
        )
        return {
            **fallback,
            "mode": "default_charge",
            "phases": 3,
            "phase_mode": "2",
            "deadline_at_risk": True,
            "reason": (
                "Manual trip: neither supported phase configuration can meet the "
                "deadline with the required reserve. Use supervised Default/Basic "
                "as a best-effort emergency fallback, bounded by the native GO-E "
                "DWO energy ceiling."
            ),
        }

    # Prefer a phase that can actually meet the departure requirement. If the
    # previously selected phase remains feasible, keep it even if the other
    # phase is marginally faster; changing a working phase has no benefit.
    feasible = [
        phase for phase in candidates
        if plans[phase].get("mode") == "automatic_stop"
        and plans[phase].get("deadline_feasible") is True
    ]
    if preferred_phases in feasible:
        chosen_phase = int(preferred_phases)
        return with_phase(plans[chosen_phase], chosen_phase)
    if feasible:
        chosen_phase = feasible[0]
        return with_phase(plans[chosen_phase], chosen_phase)

    # If the deadline is already at risk, choose the best safe native Next Trip
    # plan. A prior phase wins to avoid switching an ongoing session; otherwise
    # choose the phase with the shortest estimated charge duration.
    active = [
        phase for phase in candidates
        if plans[phase].get("mode") == "automatic_stop"
    ]
    if active:
        if preferred_phases in active:
            chosen_phase = int(preferred_phases)
        else:
            chosen_phase = min(
                active,
                key=lambda phase: float(
                    plans[phase].get("estimated_charge_hours") or float("inf")
                ),
            )
        plan = with_phase(plans[chosen_phase], chosen_phase)
        if plan.get("deadline_feasible") is False:
            plan = {
                **plan,
                "deadline_at_risk": True,
                "reason": (
                    f"{plan.get('reason', '')} The automatic/learned trip remains "
                    "in Next Trip at the highest safe supported current; HEMS will "
                    "not escalate it to Default/Basic."
                ).strip(),
            }
        return plan

    # No safe grid top-up window or no minimum-current headroom yet. Keep the
    # previously selected phase; for a new plan, the native automatic phase mode
    # stays responsible for opportunistic PV charging.
    chosen_phase = (
        int(preferred_phases)
        if preferred_phases in plans
        else candidates[0]
    )
    plan = with_phase(plans[chosen_phase], chosen_phase)
    if plan.get("mode") == "eco":
        plan["phase_mode"] = "0"
    return plan
