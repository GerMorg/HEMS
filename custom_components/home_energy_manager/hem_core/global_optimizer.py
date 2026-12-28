"""Coordinated Reserva/EV dispatch decisions for the global HEMS optimizer.

The planner is deliberately pure. It proposes bounded actions; the actuator
layer validates Fronius entity ownership, native ranges, baselines and mode
before any write is made.
"""

from __future__ import annotations

from datetime import datetime
from math import ceil, floor, isfinite
from typing import Any

MAX_SOC_AGE_SECONDS = 15 * 60
MAX_BATTERY_POWER_AGE_SECONDS = 60
MAX_LOAD_AGE_SECONDS = 60 * 60
MAX_PV_AGE_SECONDS = 6 * 60 * 60
FORECAST_LOOKAHEAD_SLOTS = 8  # two hours at 15-minute resolution
FORECAST_SLOT_SECONDS = 15 * 60
FORECAST_SLOT_TOLERANCE_SECONDS = 1
FORECAST_ALIGNMENT_TOLERANCE_SECONDS = 60


def _finite(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if isfinite(result) else None


def fronius_limit_percentage(
    requested_power_kw: float,
    reference_power_w: float,
    maximum_power_kw: float,
    *,
    round_up: bool = False,
) -> tuple[int, int] | None:
    """Scale a requested battery power to Fronius' native WChaMax percentage.

    The first item is the signed setpoint magnitude; the second is the positive
    counterpart limit. PV-only charging rounds down to avoid demanding more
    than the conservative solar surplus. Grid-peak discharge rounds up so the
    requested support is not rounded away. Both directions remain bounded by
    the configured AC power cap and the inverter's 100% reference.
    """
    requested = _finite(requested_power_kw)
    reference = _finite(reference_power_w)
    maximum = _finite(maximum_power_kw)
    if (
        requested is None
        or reference is None
        or maximum is None
        or requested <= 0
        or reference < 100
        or maximum <= 0
        or round_up not in {True, False}
    ):
        return None
    maximum_pct = min(
        100,
        floor(maximum * 1000.0 / reference * 100.0 + 1e-9),
    )
    requested_raw = requested * 1000.0 / reference * 100.0
    requested_pct = (
        ceil(requested_raw - 1e-9)
        if round_up
        else floor(requested_raw + 1e-9)
    )
    requested_pct = min(maximum_pct, requested_pct)
    if maximum_pct < 1 or requested_pct < 1:
        return None
    return requested_pct, maximum_pct


def _forecast_timestamp(value: Any) -> float | None:
    """Parse an aware forecast timestamp into an epoch, rejecting ambiguous time."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return None
    try:
        timestamp = parsed.timestamp()
    except (OverflowError, OSError, ValueError):
        return None
    return timestamp if isfinite(timestamp) else None


def _forecast_band(
    profile: list[dict[str, Any]],
    *,
    band_key: str,
    fallback_key: str,
    fallback_factor: float,
    conservative_high: bool,
    min_confidence_pct: float | None = None,
) -> list[tuple[float, float]] | None:
    """Read a timestamped conservative band without inventing or shifting intervals."""
    if not isinstance(profile, list) or len(profile) < FORECAST_LOOKAHEAD_SLOTS:
        return None
    values: list[tuple[float, float]] = []
    previous_timestamp: float | None = None
    for item in profile[:FORECAST_LOOKAHEAD_SLOTS]:
        if not isinstance(item, dict):
            return None
        timestamp = _forecast_timestamp(item.get("datetime"))
        if timestamp is None:
            return None
        if previous_timestamp is not None and (
            abs(timestamp - previous_timestamp - FORECAST_SLOT_SECONDS)
            > FORECAST_SLOT_TOLERANCE_SECONDS
        ):
            return None
        previous_timestamp = timestamp

        if min_confidence_pct is not None:
            confidence = _finite(item.get("confidence_pct"))
            if (
                confidence is None
                or confidence < min_confidence_pct
                or confidence > 100
            ):
                return None

        base = _finite(item.get(fallback_key))
        if base is None or not 0 <= base <= 100_000:
            return None
        raw_band = item.get(band_key)
        if raw_band is None:
            value = base * fallback_factor
        else:
            value = _finite(raw_band)
            if value is None or (
                conservative_high and value + 1e-6 < base
            ) or (
                not conservative_high and value - 1e-6 > base
            ):
                return None
        if value is None or value < 0 or value > 100_000:
            return None
        values.append((timestamp, value))
    return values


def _forecast_bands_aligned(
    pv_band: list[tuple[float, float]] | None,
    load_band: list[tuple[float, float]] | None,
) -> bool:
    """Require each PV and load value to refer to the same quarter-hour."""
    return (
        pv_band is not None
        and load_band is not None
        and len(pv_band) == FORECAST_LOOKAHEAD_SLOTS
        and len(load_band) == FORECAST_LOOKAHEAD_SLOTS
        and all(
            abs(pv_timestamp - load_timestamp)
            <= FORECAST_ALIGNMENT_TOLERANCE_SECONDS
            for (pv_timestamp, _), (load_timestamp, _) in zip(
                pv_band, load_band, strict=True
            )
        )
    )


def _dispatch_schedule_diagnostics(
    dispatch_plan: dict[str, Any] | None,
    *,
    pv_low: list[tuple[float, float]] | None,
    load_high: list[tuple[float, float]] | None,
    max_charge_kw: float,
    max_discharge_kw: float,
) -> dict[str, Any]:
    """Validate all 96 DP slots before accepting the current quarter-hour target."""
    diagnostics: dict[str, Any] = {
        "optimizer_schedule_status": "not_available",
        "optimizer_scheduled_charge_kw": None,
        "optimizer_scheduled_discharge_kw": None,
        "optimizer_scheduled_grid_import_kw": None,
        "optimizer_scheduled_stress_grid_import_kw": None,
        "optimizer_schedule_validated_slots": 0,
    }
    if dispatch_plan is None:
        return diagnostics
    if not isinstance(dispatch_plan, dict) or dispatch_plan.get("status") != "ready":
        diagnostics["optimizer_schedule_status"] = "not_ready"
        return diagnostics
    slots = dispatch_plan.get("quarter_hour_schedule")
    if not isinstance(slots, list) or len(slots) != 96:
        diagnostics["optimizer_schedule_status"] = "schedule_unavailable"
        return diagnostics
    if not pv_low or not load_high:
        diagnostics["optimizer_schedule_status"] = "forecast_unavailable"
        return diagnostics

    previous_timestamp: float | None = None
    first_timestamp: float | None = None
    validated: list[dict[str, float]] = []
    for slot in slots:
        if not isinstance(slot, dict):
            diagnostics["optimizer_schedule_status"] = "invalid_schedule_slot"
            return diagnostics
        timestamp = _forecast_timestamp(slot.get("datetime"))
        if timestamp is None:
            diagnostics["optimizer_schedule_status"] = "invalid_schedule_timestamp"
            return diagnostics
        if previous_timestamp is not None and (
            abs(timestamp - previous_timestamp - FORECAST_SLOT_SECONDS)
            > FORECAST_SLOT_TOLERANCE_SECONDS
        ):
            diagnostics["optimizer_schedule_status"] = "invalid_schedule_timeline"
            return diagnostics
        if first_timestamp is None:
            first_timestamp = timestamp
        previous_timestamp = timestamp
        charge_w = _finite(slot.get("battery_charge_power_w"))
        discharge_w = _finite(slot.get("battery_discharge_power_w"))
        grid_w = _finite(slot.get("grid_import_power_w"))
        stress_grid_w = _finite(slot.get("stress_grid_import_power_w"))
        if (
            charge_w is None
            or discharge_w is None
            or grid_w is None
            or stress_grid_w is None
            or not 0 <= charge_w <= max_charge_kw * 1000.0 + 1.0
            or not 0 <= discharge_w <= max_discharge_kw * 1000.0 + 1.0
            or not 0 <= grid_w <= 100_000
            or not 0 <= stress_grid_w <= 100_000
        ):
            diagnostics["optimizer_schedule_status"] = "invalid_schedule_power"
            return diagnostics
        if charge_w > 1.0 and discharge_w > 1.0:
            diagnostics["optimizer_schedule_status"] = "simultaneous_charge_discharge"
            return diagnostics
        validated.append(
            {
                "charge_kw": charge_w / 1000.0,
                "discharge_kw": discharge_w / 1000.0,
                "grid_import_kw": grid_w / 1000.0,
                "stress_grid_import_kw": stress_grid_w / 1000.0,
            }
        )

    if (
        first_timestamp is None
        or abs(first_timestamp - pv_low[0][0]) > FORECAST_ALIGNMENT_TOLERANCE_SECONDS
        or abs(first_timestamp - load_high[0][0]) > FORECAST_ALIGNMENT_TOLERANCE_SECONDS
    ):
        diagnostics["optimizer_schedule_status"] = "timestamp_mismatch"
        return diagnostics
    current = validated[0]
    diagnostics.update(
        {
            "optimizer_schedule_status": "used",
            "optimizer_scheduled_charge_kw": round(current["charge_kw"], 3),
            "optimizer_scheduled_discharge_kw": round(current["discharge_kw"], 3),
            "optimizer_scheduled_grid_import_kw": round(current["grid_import_kw"], 3),
            "optimizer_scheduled_stress_grid_import_kw": round(
                current["stress_grid_import_kw"], 3
            ),
            "optimizer_schedule_validated_slots": len(validated),
        }
    )
    return diagnostics


def house_load_discharge_cap_kw(
    house_base_load_power_w: float | None,
    max_discharge_kw: float,
    *,
    headroom_factor: float = 1.25,
) -> float:
    """Allow the Reserva to serve household base load, but not EV charging.

    The live house-base-load measurement excludes the EVSE when its mapping
    option is configured correctly. A modest margin covers short household
    load changes; the result remains hard-capped by the configured battery
    discharge power. Missing or invalid load data fail closed to 0 kW.
    """
    load_w = _finite(house_base_load_power_w)
    maximum_kw = _finite(max_discharge_kw)
    margin = _finite(headroom_factor)
    if (
        load_w is None
        or maximum_kw is None
        or margin is None
        or load_w < 0
        or load_w > 100_000
        or maximum_kw < 0
        or maximum_kw > 50
        or not 1.0 <= margin <= 2.0
    ):
        return 0.0
    return round(min(maximum_kw, load_w / 1000.0 * margin), 3)


def recommend_global_dispatch(
    *,
    battery_soc_pct: float | None,
    battery_soc_age_seconds: float | None,
    battery_power_w: float | None,
    battery_power_age_seconds: float | None,
    house_base_load_power_w: float | None = None,
    load_data_age_seconds: float | None,
    pv_forecast_age_seconds: float | None,
    pv_profile: list[dict[str, Any]],
    load_profile: list[dict[str, Any]],
    dispatch_plan: dict[str, Any] | None = None,
    projected_quarter_import_kw: float | None,
    quarter_import_status: str | None,
    grid_limit_kw: float,
    safety_margin_pct: float,
    battery_capacity_kwh: float,
    max_charge_kw: float,
    max_discharge_kw: float,
    reserve_soc_pct: float,
    target_soc_pct: float,
    ev_connected: bool | None,
    ev_charge_shortfall_wh: float | None,
    ev_priority: bool = False,
    previous_action: str | None = None,
) -> dict[str, Any]:
    """Choose one conservative, explainable battery/EV dispatch action.

    Policy order:
    1. A manual/urgent EV departure is not overridden by battery optimization.
    2. A genuine quarter-hour grid peak may use stored energy above the target.
    3. Below the target SoC, prevent the EVSE from silently using the Reserva
       as a cloud buffer. When conservative PV surplus is forecast, force a
       minimum PV-only battery charge so the battery gets first access to it.
    4. Otherwise return control to the inverter's native self-consumption logic.

    Forced charging uses a negative Fronius discharge limit. It is only safe
    when grid charging is confirmed OFF; the actuator enforces that gate.
    """
    soc = _finite(battery_soc_pct)
    soc_age = _finite(battery_soc_age_seconds)
    battery_w = _finite(battery_power_w)
    battery_age = _finite(battery_power_age_seconds)
    load_age = _finite(load_data_age_seconds)
    pv_age = _finite(pv_forecast_age_seconds)
    grid_limit = _finite(grid_limit_kw)
    margin = _finite(safety_margin_pct)
    capacity = _finite(battery_capacity_kwh)
    charge_limit = _finite(max_charge_kw)
    discharge_limit = _finite(max_discharge_kw)
    reserve = _finite(reserve_soc_pct)
    target = _finite(target_soc_pct)
    projected = _finite(projected_quarter_import_kw)

    required = (
        soc, soc_age, load_age, pv_age, grid_limit, margin, capacity,
        charge_limit, discharge_limit, reserve, target,
    )
    if any(value is None for value in required):
        return {
            "status": "insufficient_data",
            "action": "none",
            "reason": (
                "Fresh battery telemetry and a complete optimizer "
                "configuration are required."
            ),
        }
    if (
        soc < 0 or soc > 100 or soc_age > MAX_SOC_AGE_SECONDS
        or load_age > MAX_LOAD_AGE_SECONDS or pv_age > MAX_PV_AGE_SECONDS
        or not 1 <= grid_limit <= 100 or not 0 <= margin <= 50
        or not 0.1 <= capacity <= 100
        or not 0.1 <= charge_limit <= 50
        or not 0.1 <= discharge_limit <= 50
        or not 0 <= reserve <= 80 or not reserve <= target <= 95
        or (projected is not None and (projected < -100 or projected > 100))
    ):
        return {
            "status": "invalid_or_stale_data",
            "action": "none",
            "reason": (
                "One or more battery, forecast or grid inputs are outside their "
                "safe range or stale."
            ),
        }

    pv_low = _forecast_band(
        pv_profile,
        band_key="p10",
        fallback_key="watts",
        fallback_factor=0.85,
        conservative_high=False,
    )
    load_high = _forecast_band(
        load_profile,
        band_key="p90_w",
        fallback_key="watts",
        fallback_factor=1.10,
        conservative_high=True,
        min_confidence_pct=40.0,
    )
    forecast_bands_aligned = _forecast_bands_aligned(pv_low, load_high)
    if not forecast_bands_aligned:
        # Never combine values from different quarter-hours. Battery protection
        # remains available, but forced PV charging must fail closed.
        pv_low = None
        load_high = None
    forecast_alignment_status = (
        "aligned" if forecast_bands_aligned else "unavailable_or_misaligned"
    )
    # Positive battery_power_w means charging, negative means discharging.
    battery_power_fresh = (
        battery_w is not None
        and battery_age is not None
        and 0 <= battery_age <= MAX_BATTERY_POWER_AGE_SECONDS
    )
    battery_power_kw = battery_w / 1000.0 if battery_power_fresh else 0.0
    safe_grid_kw = grid_limit * (1.0 - margin / 100.0)
    base_grid_without_battery_kw = (
        projected - battery_power_kw if projected is not None else None
    )
    ev_shortfall = _finite(ev_charge_shortfall_wh)
    ev_has_known_shortfall = ev_shortfall is not None
    ev_needs_energy = ev_has_known_shortfall and ev_shortfall > 100.0
    schedule_diagnostics = _dispatch_schedule_diagnostics(
        dispatch_plan,
        pv_low=pv_low,
        load_high=load_high,
        max_charge_kw=charge_limit,
        max_discharge_kw=discharge_limit,
    )
    optimizer_charge_kw = schedule_diagnostics["optimizer_scheduled_charge_kw"]

    if ev_priority:
        return {
            "status": "ev_priority",
            "action": "native_ev_priority",
            **schedule_diagnostics,
            "reason": (
                "An urgent manual departure takes precedence; the global optimizer "
                "will not force battery dispatch."
            ),
            "battery_soc_pct": round(soc, 1),
            "safe_grid_import_kw": round(safe_grid_kw, 3),
        }

    # A peak override is permitted only above the HEMS target, never below the
    # configured HEMS reserve. This is separate from the inverter's native reserve.
    required_discharge_kw = (
        base_grid_without_battery_kw - safe_grid_kw
        if base_grid_without_battery_kw is not None
        else 0.0
    )
    # Add hysteresis around the peak trigger. Once the inverter is already
    # supporting a peak, keep the action through small 0.10–0.25 kW projection
    # fluctuations instead of releasing and re-applying the Fronius limits.
    peak_release_threshold_kw = 0.10 if previous_action == "force_discharge" else 0.25
    if (
        quarter_import_status == "ready"
        and battery_power_fresh
        and projected is not None
        and required_discharge_kw > peak_release_threshold_kw
        and soc > max(reserve, target + 2.0)
    ):
        desired_kw = min(discharge_limit, required_discharge_kw)
        percent = min(100, max(1, ceil(desired_kw / discharge_limit * 100.0)))
        return {
            "status": "ready",
            "action": "force_discharge",
            "limit_pct": -percent,
            "requested_power_kw": round(desired_kw, 3),
            "required_discharge_kw": round(required_discharge_kw, 3),
            "power_limited": desired_kw + 1e-6 < required_discharge_kw,
            "battery_soc_pct": round(soc, 1),
            "safe_grid_import_kw": round(safe_grid_kw, 3),
            **schedule_diagnostics,
            "reason": (
                "The projected 15-minute grid import exceeds the safety target. "
                "The Reserva may discharge only the additional power required "
                "and only above the target SoC."
            ),
        }

    battery_protection_active = soc < target - 1.0 or (
        previous_action in {"protect_battery", "force_pv_charge"}
        and soc <= target + 1.0
    )
    if battery_protection_active and ev_connected is True:
        # Battery protection does not depend on a working forecast. This is
        # the cloud-gap safety gate for a connected EV and a low Reserva.
        solar_surplus_kwh = (
            sum(
                max(0.0, pv_value - load_value) * 0.25 / 1000.0
                for (_, pv_value), (_, load_value) in zip(
                    pv_low, load_high, strict=True
                )
            )
            if pv_low is not None and load_high is not None
            else 0.0
        )
        solar_surplus_release_threshold = (
            0.10 if previous_action == "force_pv_charge" else 0.20
        )
        if solar_surplus_kwh >= solar_surplus_release_threshold and not ev_needs_energy:
            average_surplus_kw = solar_surplus_kwh / 2.0
            # A ready, time-matched DP result is authoritative, including 0 kW.
            # Without a usable schedule, conservative PV surplus remains the fallback.
            desired_kw = min(
                charge_limit,
                average_surplus_kw,
                (
                    optimizer_charge_kw
                    if optimizer_charge_kw is not None
                    else average_surplus_kw
                ),
            )
            if desired_kw > 0.0:
                percent = min(40, max(1, ceil(desired_kw / charge_limit * 100.0)))
                return {
                    "status": "ready",
                    "action": "force_pv_charge",
                    "limit_pct": -percent,
                    "requested_power_kw": round(desired_kw, 3),
                    "solar_surplus_next_2h_kwh": round(solar_surplus_kwh, 3),
                    "forecast_alignment_status": forecast_alignment_status,
                    **schedule_diagnostics,
                    "battery_soc_pct": round(soc, 1),
                    "target_soc_pct": round(target, 1),
                    "reason": (
                        "The vehicle is connected but has no planned energy shortfall. "
                        "The Reserva receives forecast PV surplus first; grid charging "
                        "must remain disabled."
                    ),
                }
        protected_house_load_kw = house_load_discharge_cap_kw(
            house_base_load_power_w,
            discharge_limit,
        )
        return {
            "status": "ready",
            "action": "protect_battery",
            "protected_house_load_kw": protected_house_load_kw,
            "solar_surplus_next_2h_kwh": round(solar_surplus_kwh, 3),
            "forecast_alignment_status": forecast_alignment_status,
            **schedule_diagnostics,
            "battery_soc_pct": round(soc, 1),
            "target_soc_pct": round(target, 1),
            "reason": (
                "The Reserva is below its target while the vehicle is connected. "
                "Battery discharge is capped to household base load plus a small "
                "margin, so the house can still use the battery without letting "
                "the EV treat it as a charging buffer."
            ),
        }

    if soc < target - 1.0 and ev_needs_energy:
        protected_house_load_kw = house_load_discharge_cap_kw(
            house_base_load_power_w,
            discharge_limit,
        )
        return {
            "status": "ready",
            "action": "protect_battery",
            "protected_house_load_kw": protected_house_load_kw,
            "battery_soc_pct": round(soc, 1),
            "target_soc_pct": round(target, 1),
            "ev_charge_shortfall_wh": round(ev_shortfall, 0),
            **schedule_diagnostics,
            "reason": (
                "The vehicle has a planned energy shortfall, but the Reserva "
                "is below its target. "
                "The Reserva may serve household base load while the EV remains "
                "a higher-priority "
                "load only when the trip plan requires energy."
            ),
        }

    if pv_low is None or load_high is None:
        return {
            "status": "forecast_unavailable",
            "action": "none",
            "forecast_alignment_status": forecast_alignment_status,
            **schedule_diagnostics,
            "reason": (
                "The conservative PV P10 and household-load P90 forecasts must both "
                "cover the next two hours with valid, matching quarter-hour timestamps."
            ),
        }

    return {
        "status": "ready",
        "action": "native_self_consumption",
        "battery_soc_pct": round(soc, 1),
        "target_soc_pct": round(target, 1),
        "safe_grid_import_kw": round(safe_grid_kw, 3),
        **schedule_diagnostics,
        "reason": (
            "No forced action is justified; Fronius native self-consumption "
            "remains in control."
        ),
    }
