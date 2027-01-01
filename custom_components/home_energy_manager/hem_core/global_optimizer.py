"""Coordinated Reserva/EV dispatch decisions for the global HEMS optimizer.

The planner is deliberately pure. It proposes bounded actions; the actuator
layer validates Fronius entity ownership, native ranges, baselines and mode
before any write is made.
"""

from __future__ import annotations

from datetime import datetime
from math import ceil, floor, isfinite, sqrt
from typing import Any

MAX_SOC_AGE_SECONDS = 15 * 60
MAX_BATTERY_POWER_AGE_SECONDS = 60
MAX_LOAD_AGE_SECONDS = 60 * 60
MAX_PV_AGE_SECONDS = 6 * 60 * 60
FORECAST_LOOKAHEAD_SLOTS = 8  # two hours at 15-minute resolution
FORECAST_SLOT_SECONDS = 15 * 60
FORECAST_SLOT_TOLERANCE_SECONDS = 1
FORECAST_ALIGNMENT_TOLERANCE_SECONDS = 60
RESERVE_FORECAST_MIN_SLOTS = 96
RESERVE_FORECAST_MAX_SLOTS = 288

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
    slots: int = FORECAST_LOOKAHEAD_SLOTS,
) -> list[tuple[float, float]] | None:
    """Read a timestamped conservative band without inventing or shifting intervals."""
    if (
        not isinstance(profile, list)
        or isinstance(slots, bool)
        or slots < 1
        or len(profile) < slots
    ):
        return None
    values: list[tuple[float, float]] = []
    previous_timestamp: float | None = None
    for item in profile[:slots]:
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



def _align_forecast_bands(
    pv_band: list[tuple[float, float]] | None,
    load_band: list[tuple[float, float]] | None,
    *,
    required_slots: int,
) -> tuple[list[tuple[float, float]] | None, list[tuple[float, float]] | None]:
    """Return an exact common quarter-hour window without shifting either source."""
    if (
        not pv_band
        or not load_band
        or required_slots < 1
    ):
        return None, None
    pv_by_time: dict[int, float] = {}
    load_by_time: dict[int, float] = {}
    for band, indexed in ((pv_band, pv_by_time), (load_band, load_by_time)):
        for timestamp, value in band:
            slot_epoch = int(round(timestamp / FORECAST_SLOT_SECONDS)) * (
                FORECAST_SLOT_SECONDS
            )
            if (
                abs(timestamp - slot_epoch) > FORECAST_SLOT_TOLERANCE_SECONDS
                or slot_epoch in indexed
            ):
                return None, None
            indexed[slot_epoch] = value
    start_timestamp = max(min(pv_by_time), min(load_by_time))
    aligned_pv: list[tuple[float, float]] = []
    aligned_load: list[tuple[float, float]] = []
    for index in range(required_slots):
        slot_epoch = start_timestamp + index * FORECAST_SLOT_SECONDS
        pv_value = pv_by_time.get(slot_epoch)
        load_value = load_by_time.get(slot_epoch)
        if pv_value is None or load_value is None:
            return None, None
        timestamp = float(slot_epoch)
        aligned_pv.append((timestamp, pv_value))
        aligned_load.append((timestamp, load_value))
    return aligned_pv, aligned_load



def _forecast_bands_aligned(
    pv_band: list[tuple[float, float]] | None,
    load_band: list[tuple[float, float]] | None,
) -> bool:
    """Require each PV and load value to refer to the same quarter-hour."""
    return (
        pv_band is not None
        and load_band is not None
        and bool(pv_band)
        and len(pv_band) == len(load_band)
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




def _forecast_reserve_target(
    pv_profile: list[dict[str, Any]] | None,
    house_load_profile: list[dict[str, Any]] | None,
    *,
    capacity_kwh: float,
    max_charge_kw: float,
    reserve_soc_pct: float,
    configured_target_soc_pct: float,
    round_trip_efficiency_pct: float,
) -> dict[str, Any]:
    """Estimate a battery target from the longest trusted common forecast horizon.

    PV P10 and house-load P90 are matched by their absolute quarter-hour
    timestamps. Different forecast start times are acceptable when their
    exact overlap is contiguous; values are never shifted or interpolated.
    A later weak/missing sample truncates the horizon instead of invalidating
    an otherwise useful first day. At least 24 common valid hours are required.
    """
    base = {
        "battery_target_soc_pct": round(configured_target_soc_pct, 1),
        "battery_target_source": "configured",
        "reserve_forecast_status": "not_available",
        "reserve_forecast_horizon_hours": 0.0,
        "reserve_forecast_deficit_kwh": None,
        "reserve_forecast_target_was_capped": False,
        "reserve_forecast_valid_slots": 0,
        "reserve_forecast_min_load_confidence_pct": None,
        "reserve_forecast_reason": "forecast_profile_unavailable",
        "reserve_forecast_truncated_reason": None,
    }
    if not isinstance(pv_profile, list) or not isinstance(house_load_profile, list):
        return base
    if not pv_profile or not house_load_profile:
        return base

    candidate_slots = min(
        RESERVE_FORECAST_MAX_SLOTS, len(pv_profile), len(house_load_profile)
    )

    def index_profile(
        profile: list[dict[str, Any]], *, name: str
    ) -> tuple[dict[int, dict[str, Any]], str | None]:
        indexed: dict[int, dict[str, Any]] = {}
        previous_timestamp: float | None = None
        for item in profile[:candidate_slots]:
            if not isinstance(item, dict):
                return indexed, f"invalid_{name}_profile_item"
            timestamp = _forecast_timestamp(item.get("datetime"))
            if timestamp is None:
                return indexed, f"invalid_{name}_timestamp"
            quarter_hour_epoch = round(timestamp / FORECAST_SLOT_SECONDS) * (
                FORECAST_SLOT_SECONDS
            )
            if abs(timestamp - quarter_hour_epoch) > FORECAST_SLOT_TOLERANCE_SECONDS:
                return indexed, f"{name}_timestamp_not_on_quarter_hour"
            epoch = int(quarter_hour_epoch)
            if previous_timestamp is not None and timestamp <= previous_timestamp:
                return indexed, f"non_chronological_{name}_timeline"
            previous_timestamp = timestamp
            if epoch in indexed:
                return indexed, f"duplicate_{name}_timestamp"
            indexed[epoch] = item
        return indexed, None

    pv_by_time, pv_index_error = index_profile(pv_profile, name="pv")
    load_by_time, load_index_error = index_profile(
        house_load_profile, name="house_load"
    )
    if not pv_by_time or not load_by_time:
        reason = pv_index_error or load_index_error or "empty_forecast_profile"
        return {
            **base,
            "reserve_forecast_status": "invalid_or_misaligned",
            "reserve_forecast_reason": reason,
        }

    # Begin at the first possible common forecast instant. A source may have
    # refreshed a few minutes earlier than the other; only exact matching
    # quarter-hour values in the overlap are used.
    common_start_epoch = max(min(pv_by_time), min(load_by_time))
    if (
        common_start_epoch not in pv_by_time
        or common_start_epoch not in load_by_time
    ):
        return {
            **base,
            "reserve_forecast_status": "invalid_or_misaligned",
            "reserve_forecast_reason": "no_exact_common_start_timestamp",
        }

    pv_band: list[tuple[float, float]] = []
    load_band: list[tuple[float, float]] = []
    minimum_confidence: float | None = None
    stop_reason: str | None = pv_index_error or load_index_error

    for index in range(candidate_slots):
        epoch = common_start_epoch + index * FORECAST_SLOT_SECONDS
        pv_item = pv_by_time.get(epoch)
        load_item = load_by_time.get(epoch)
        if pv_item is None or load_item is None:
            stop_reason = (
                "missing_common_forecast_slot"
                if stop_reason is None
                else stop_reason
            )
            break

        pv_w = _finite(pv_item.get("watts"))
        load_w = _finite(load_item.get("watts"))
        if (
            pv_w is None
            or load_w is None
            or not 0 <= pv_w <= 100_000
            or not 0 <= load_w <= 100_000
        ):
            stop_reason = "invalid_power_sample"
            break

        confidence = _finite(load_item.get("confidence_pct"))
        if confidence is None or not 40.0 <= confidence <= 100.0:
            stop_reason = "insufficient_load_confidence"
            break

        raw_pv_band = pv_item.get("p10")
        pv_low = pv_w * 0.85 if raw_pv_band is None else _finite(raw_pv_band)
        raw_load_band = load_item.get("p90_w")
        load_high = (
            load_w * 1.10 if raw_load_band is None else _finite(raw_load_band)
        )
        if (
            pv_low is None
            or load_high is None
            or not 0 <= pv_low <= pv_w
            or not load_w <= load_high <= 100_000
        ):
            stop_reason = "invalid_conservative_forecast_band"
            break

        pv_band.append((float(epoch), pv_low))
        load_band.append((float(epoch), load_high))
        minimum_confidence = (
            confidence
            if minimum_confidence is None
            else min(minimum_confidence, confidence)
        )

    valid_slots = len(pv_band)
    valid_horizon_hours = round(valid_slots * 0.25, 1)
    diagnostics = {
        "reserve_forecast_horizon_hours": valid_horizon_hours,
        "reserve_forecast_valid_slots": valid_slots,
        "reserve_forecast_min_load_confidence_pct": (
            round(minimum_confidence, 1) if minimum_confidence is not None else None
        ),
        "reserve_forecast_truncated_reason": (
            stop_reason if valid_slots > 0 else None
        ),
    }

    if valid_slots < RESERVE_FORECAST_MIN_SLOTS:
        if stop_reason == "insufficient_load_confidence":
            status = "insufficient_confidence"
        elif stop_reason and (
            "timestamp" in stop_reason
            or "timeline" in stop_reason
            or "common" in stop_reason
            or "duplicate" in stop_reason
        ):
            status = "invalid_or_misaligned"
        elif stop_reason == "invalid_conservative_forecast_band":
            status = "invalid_forecast_band"
        elif stop_reason == "invalid_power_sample":
            status = "invalid_power_sample"
        else:
            status = "insufficient_coverage"
        return {
            **base,
            **diagnostics,
            "reserve_forecast_status": status,
            "reserve_forecast_reason": stop_reason or "less_than_24h_coverage",
        }

    round_trip = round_trip_efficiency_pct / 100.0
    if not 0.50 <= round_trip <= 1.0:
        return {
            **base,
            **diagnostics,
            "reserve_forecast_status": "invalid_efficiency",
            "reserve_forecast_reason": "round_trip_efficiency_out_of_range",
        }
    one_way_efficiency = sqrt(round_trip)
    running_deficit_kwh = 0.0
    maximum_deficit_kwh = 0.0
    for (_, pv_w), (_, load_w) in zip(pv_band, load_band, strict=True):
        net_energy_kwh = (load_w - pv_w) * 0.25 / 1000.0
        if net_energy_kwh >= 0:
            battery_delta_kwh = net_energy_kwh / one_way_efficiency
        else:
            available_charge_kwh = min(
                -net_energy_kwh, max_charge_kw * 0.25
            )
            battery_delta_kwh = -available_charge_kwh * one_way_efficiency
        running_deficit_kwh = max(
            0.0, running_deficit_kwh + battery_delta_kwh
        )
        maximum_deficit_kwh = max(maximum_deficit_kwh, running_deficit_kwh)

    reserve_floor_kwh = capacity_kwh * reserve_soc_pct / 100.0
    configured_target_kwh = (
        capacity_kwh * configured_target_soc_pct / 100.0
    )
    forecast_required_kwh = reserve_floor_kwh + maximum_deficit_kwh
    requested_target_kwh = max(configured_target_kwh, forecast_required_kwh)
    uncapped_target_pct = requested_target_kwh / capacity_kwh * 100.0
    target_was_capped = uncapped_target_pct > 95.0
    target_pct = min(95.0, uncapped_target_pct)
    return {
        "battery_target_soc_pct": round(target_pct, 1),
        "battery_target_source": (
            "forecast"
            if target_pct > configured_target_soc_pct + 0.1
            else "configured"
        ),
        "reserve_forecast_status": (
            "capacity_limited" if target_was_capped else "ready"
        ),
        **diagnostics,
        "reserve_forecast_deficit_kwh": round(maximum_deficit_kwh, 3),
        "reserve_forecast_target_was_capped": target_was_capped,
        "reserve_forecast_reason": "valid_common_forecast_horizon",
    }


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
    previous_requested_power_kw: float | None = None,
    reserve_pv_profile: list[dict[str, Any]] | None = None,
    reserve_house_load_profile: list[dict[str, Any]] | None = None,
    battery_round_trip_efficiency_pct: float = 90.0,
    previous_ev_pv_reserve_first: bool = False,
    ev_control_confirmed: bool = True,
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

    reserve_target = _forecast_reserve_target(
        reserve_pv_profile,
        reserve_house_load_profile,
        capacity_kwh=capacity,
        max_charge_kw=charge_limit,
        reserve_soc_pct=reserve,
        configured_target_soc_pct=target,
        round_trip_efficiency_pct=(
            _finite(battery_round_trip_efficiency_pct)
            if _finite(battery_round_trip_efficiency_pct) is not None
            else 0.0
        ),
    )
    target = float(reserve_target["battery_target_soc_pct"])

    # Read one extra slot where available so a one-quarter-hour difference
    # between provider refresh anchors can still yield a full two-hour overlap.
    pv_slots = (
        min(FORECAST_LOOKAHEAD_SLOTS + 1, len(pv_profile))
        if isinstance(pv_profile, list)
        else 0
    )
    load_slots = (
        min(FORECAST_LOOKAHEAD_SLOTS + 1, len(load_profile))
        if isinstance(load_profile, list)
        else 0
    )
    pv_low = _forecast_band(
        pv_profile,
        band_key="p10",
        fallback_key="watts",
        fallback_factor=0.85,
        conservative_high=False,
        slots=pv_slots,
    )
    load_high = _forecast_band(
        load_profile,
        band_key="p90_w",
        fallback_key="watts",
        fallback_factor=1.10,
        conservative_high=True,
        min_confidence_pct=40.0,
        slots=load_slots,
    )
    pv_fell_back_to_eight = False
    load_fell_back_to_eight = False
    # If only the ninth (look-ahead) point is unavailable, an already complete
    # eight-slot window is usable only when both sources share the same start.
    if pv_low is None and pv_slots > FORECAST_LOOKAHEAD_SLOTS:
        pv_low = _forecast_band(
            pv_profile,
            band_key="p10",
            fallback_key="watts",
            fallback_factor=0.85,
            conservative_high=False,
            slots=FORECAST_LOOKAHEAD_SLOTS,
        )
        pv_fell_back_to_eight = pv_low is not None
    if load_high is None and load_slots > FORECAST_LOOKAHEAD_SLOTS:
        load_high = _forecast_band(
            load_profile,
            band_key="p90_w",
            fallback_key="watts",
            fallback_factor=1.10,
            conservative_high=True,
            min_confidence_pct=40.0,
            slots=FORECAST_LOOKAHEAD_SLOTS,
        )
        load_fell_back_to_eight = load_high is not None
    fallback_start_matches = (
        not (pv_fell_back_to_eight or load_fell_back_to_eight)
        or (
            pv_low is not None
            and load_high is not None
            and abs(pv_low[0][0] - load_high[0][0])
            <= FORECAST_ALIGNMENT_TOLERANCE_SECONDS
        )
    )
    if fallback_start_matches:
        pv_low, load_high = _align_forecast_bands(
            pv_low,
            load_high,
            required_slots=FORECAST_LOOKAHEAD_SLOTS,
        )
    else:
        pv_low, load_high = None, None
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
    ev_priority = bool(ev_priority and ev_control_confirmed)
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

    solar_surplus_kwh = (
        sum(
            max(0.0, pv_value - load_value) * 0.25 / 1000.0
            for (_, pv_value), (_, load_value) in zip(
                pv_low, load_high, strict=True
            )
        )
        if forecast_bands_aligned and pv_low is not None and load_high is not None
        else 0.0
    )
    round_trip_for_allocation = _finite(battery_round_trip_efficiency_pct)
    one_way_efficiency = sqrt(
        min(1.0, max(0.5, round_trip_for_allocation / 100.0))
        if round_trip_for_allocation is not None
        else 0.5
    )
    solar_surplus_storable_kwh = (
        sum(
            min(max(0.0, pv_value - load_value), charge_limit * 1000.0)
            * 0.25 / 1000.0 * one_way_efficiency
            for (_, pv_value), (_, load_value) in zip(
                pv_low, load_high, strict=True
            )
        )
        if forecast_bands_aligned and pv_low is not None and load_high is not None
        else 0.0
    )
    reserve_gap_kwh = max(0.0, (target - soc) * capacity / 100.0)
    battery_protection_active = soc < target - 1.0 or (
        previous_action in {"protect_battery", "force_pv_charge"}
        and soc <= target + 1.0
    )
    # Once the trip and independent EV baseline are covered, keep PV
    # allocated to the Reserva until its measured SoC reaches the forecast-
    # derived target. A forecast of sufficient future surplus is not proof
    # that the battery has actually received that energy.
    reserve_priority_active = soc < target - 1.0 or (
        previous_ev_pv_reserve_first and soc <= target + 1.0
    )
    ev_pv_reserve_first = bool(
        not ev_priority
        and ev_control_confirmed
        and ev_connected is True
        and ev_has_known_shortfall
        and not ev_needs_energy
        and reserve_priority_active
    )
    if ev_priority:
        ev_pv_allocation_action = "manual_trip_priority"
    elif ev_needs_energy:
        ev_pv_allocation_action = "vehicle_needs_energy"
    elif not ev_has_known_shortfall:
        ev_pv_allocation_action = "vehicle_energy_unknown"
    elif ev_connected is not True:
        ev_pv_allocation_action = "vehicle_not_connected"
    elif ev_pv_reserve_first:
        ev_pv_allocation_action = "reserve_first"
    elif not forecast_bands_aligned:
        ev_pv_allocation_action = "forecast_unavailable"
    elif battery_protection_active:
        ev_pv_allocation_action = "shared_pv_surplus"
    else:
        ev_pv_allocation_action = "reserve_target_satisfied"
    allocation_diagnostics = {
        **reserve_target,
        "battery_target_gap_kwh": round(reserve_gap_kwh, 3),
        "solar_surplus_next_2h_kwh": round(solar_surplus_kwh, 3),
        "solar_surplus_storable_next_2h_kwh": round(
            solar_surplus_storable_kwh, 3
        ),
        "ev_control_confirmed": bool(ev_control_confirmed),
        "ev_pv_reserve_first": ev_pv_reserve_first,
        "ev_pv_allocation_action": ev_pv_allocation_action,
        "ev_pv_surplus_margin_after_reserve_kwh": round(
            solar_surplus_storable_kwh - reserve_gap_kwh, 3
        ),
    }

    if not ev_control_confirmed and ev_connected is not False:
        # A failed or manually overridden GO-E command means the EV may still
        # draw from the Reserva. Do not force PV charging or peak discharge.
        # Keep only enough battery discharge for verified non-EV house load;
        # unknown connection/load state therefore produces a zero-kW cap.
        return {
            "status": "control_unconfirmed",
            "action": "protect_battery",
            "protected_house_load_kw": house_load_discharge_cap_kw(
                house_base_load_power_w, discharge_limit
            ),
            "battery_soc_pct": round(soc, 1),
            "target_soc_pct": round(target, 1),
            **allocation_diagnostics,
            **schedule_diagnostics,
            "reason": (
                "GO-E control or the requested EV/Reserva allocation is not "
                "confirmed. Battery discharge is limited to the independently "
                "measured household base load; forced PV charging and peak "
                "discharge are suppressed until EV control is confirmed."
            ),
        }

    if ev_priority and ev_control_confirmed:
        return {
            "status": "ev_priority",
            "action": "native_ev_priority",
            **allocation_diagnostics,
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
    # Separate entry and release bands prevent noisy quarter-hour projections
    # from toggling the Fronius discharge command. While a peak action is active,
    # keep a small bounded support until there is clear grid headroom again.
    peak_enter_threshold_kw = 0.35
    peak_release_threshold_kw = 0.50
    peak_triggered = (
        required_discharge_kw > -peak_release_threshold_kw
        if previous_action == "force_discharge"
        else required_discharge_kw > peak_enter_threshold_kw
    )
    if (
        quarter_import_status == "ready"
        and battery_power_fresh
        and projected is not None
        and peak_triggered
        and soc > max(reserve, target + 2.0)
    ):
        previous_request = _finite(previous_requested_power_kw)
        if required_discharge_kw > 0:
            desired_kw = min(discharge_limit, required_discharge_kw)
            if (
                previous_action == "force_discharge"
                and previous_request is not None
                and desired_kw < previous_request
            ):
                # Reduce an already active request by at most 1 kW per update.
                desired_kw = min(
                    discharge_limit,
                    max(desired_kw, previous_request - 1.0),
                )
        else:
            # The release band is intentionally narrow in actual power. Keep
            # only a 0.1–0.2 kW tail while waiting for clear recovery.
            desired_kw = min(
                discharge_limit,
                min(max(previous_request or 0.1, 0.1), 0.2),
            )
        percent = min(100, max(1, ceil(desired_kw / discharge_limit * 100.0)))
        return {
            "status": "ready",
            "action": "force_discharge",
            "limit_pct": -percent,
            "requested_power_kw": round(desired_kw, 3),
            "required_discharge_kw": round(required_discharge_kw, 3),
            "peak_enter_threshold_kw": peak_enter_threshold_kw,
            "peak_release_threshold_kw": peak_release_threshold_kw,
            "previous_requested_power_kw": previous_request,
            "power_limited": desired_kw + 1e-6 < required_discharge_kw,
            "battery_soc_pct": round(soc, 1),
            "safe_grid_import_kw": round(safe_grid_kw, 3),
            **allocation_diagnostics,
            **schedule_diagnostics,
            "reason": (
                "The projected 15-minute grid import exceeds the safety target. "
                "The Reserva may discharge only the additional power required "
                "and only above the target SoC."
            ),
        }

    if battery_protection_active and ev_connected is True:
        # Battery protection does not depend on a working forecast. This is
        # the cloud-gap safety gate for a connected EV and a low Reserva.
        solar_surplus_release_threshold = (
            0.20 if previous_action == "force_pv_charge" else 0.40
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
                    **allocation_diagnostics,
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
            **allocation_diagnostics,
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
            **allocation_diagnostics,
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
            **allocation_diagnostics,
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
        **allocation_diagnostics,
        **schedule_diagnostics,
        "reason": (
            "No forced action is justified; Fronius native self-consumption "
            "remains in control."
        ),
    }
