"""Conservative 24-hour battery dispatch planner used only for Shadow estimates.

This module is deliberately independent of Home Assistant and never sends commands.
It solves a small deterministic dynamic-programming problem in 15-minute steps.
"""

from __future__ import annotations

from datetime import datetime
from math import ceil, floor, isfinite, sqrt
from typing import Any

HORIZON_SLOTS = 96
SLOT_HOURS = 0.25
MAX_BATTERY_STATE_BINS = 400
MIN_BATTERY_STATE_BINS = 20
MAX_DISPATCH_SOC_AGE_SECONDS = 15 * 60
MAX_DISPATCH_LOAD_SAMPLE_AGE_SECONDS = 60 * 60
MAX_DISPATCH_PV_FORECAST_AGE_SECONDS = 6 * 60 * 60


def _parse_aware(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else None
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return result if result.tzinfo is not None else None


def reanchor_load_dispatch_profile(
    profile: list[dict[str, Any]],
    *,
    now: datetime,
    slots: int = 120,
) -> list[dict[str, Any]]:
    """Align a cached learned-load profile to the current rolling quarter-hour grid.

    The learner refreshes less frequently than the PV provider. Reusing its old
    first timestamp after a quarter-hour boundary creates an avoidable
    forecast_time_mismatch even though both sources cover the same future period.
    Values are matched by absolute timestamp only; no data is shifted or invented.
    """
    if now.tzinfo is None or not isinstance(profile, list) or slots < 1:
        return []
    by_epoch: dict[int, dict[str, Any]] = {}
    for item in profile:
        if not isinstance(item, dict):
            continue
        stamp = _parse_aware(item.get("datetime"))
        if stamp is None:
            continue
        epoch = int(round(stamp.timestamp()))
        by_epoch[epoch] = item

    start_epoch = int(now.timestamp() // 900) * 900 + 900
    aligned: list[dict[str, Any]] = []
    for index in range(min(max(1, slots), 672)):
        epoch = start_epoch + index * 900
        source = by_epoch.get(epoch)
        if source is None:
            break
        watts = _finite_nonnegative(source.get("power_w"))
        confidence = _finite_nonnegative(source.get("confidence_pct"))
        if watts is None or confidence is None or confidence > 100:
            break
        aligned_point = {
            "datetime": datetime.fromtimestamp(epoch, now.tzinfo).isoformat(),
            "watts": watts,
            "confidence_pct": confidence,
        }
        # Preserve empirical load quantiles; the optimizer validates them before use.
        for band_key in ("p10_w", "p90_w"):
            if source.get(band_key) is not None:
                aligned_point[band_key] = source[band_key]
        aligned.append(aligned_point)
    return aligned


def _finite_nonnegative(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if isfinite(result) and result >= 0 else None


def _validate_profile(
    profile: list[dict[str, Any]], *, name: str
) -> tuple[list[datetime], list[float]] | dict[str, Any]:
    # Providers refresh independently. Accept a longer rolling horizon so the
    # optimizer can select a common 96-slot window when one cached profile starts
    # a few quarter-hours earlier than the freshly calculated load profile.
    if not isinstance(profile, list) or len(profile) < HORIZON_SLOTS:
        return {
            "status": f"insufficient_{name}_forecast",
            "reason": (
                f"{name.capitalize()} forecast must cover at least "
                f"{HORIZON_SLOTS} contiguous quarter-hour values."
            ),
        }
    if len(profile) > 672:
        return {
            "status": f"invalid_{name}_forecast",
            "reason": f"{name.capitalize()} forecast exceeds the seven-day validation horizon.",
        }
    usable_profile = list(profile)
    # A provider may expose a longer time axis than its native forecast coverage.
    # Trailing null slots are not part of the covered horizon; internal gaps are
    # still rejected because they would break a valid 24-hour overlap.
    while usable_profile and usable_profile[-1].get("watts") is None:
        usable_profile.pop()
    if len(usable_profile) < HORIZON_SLOTS:
        return {
            "status": f"insufficient_{name}_forecast",
            "reason": (
                f"{name.capitalize()} forecast has fewer than 96 contiguous "
                "covered quarter-hour values after trimming its uncovered tail."
            ),
        }
    timestamps: list[datetime] = []
    values: list[float] = []
    for index, item in enumerate(usable_profile):
        stamp = _parse_aware(item.get("datetime"))
        watts = _finite_nonnegative(item.get("watts"))
        if stamp is None or watts is None:
            return {
                "status": f"invalid_{name}_forecast",
                "reason": f"{name.capitalize()} forecast slot {index + 1} is missing or invalid.",
            }
        timestamps.append(stamp)
        values.append(watts)
    for previous, current in zip(timestamps, timestamps[1:], strict=False):
        interval_seconds = current.timestamp() - previous.timestamp()
        if abs(interval_seconds - 900) > 1:
            return {
                "status": f"invalid_{name}_timeline",
                "reason": (
                    f"{name.capitalize()} forecast must be chronological and "
                    "contiguous in 15-minute intervals."
                ),
            }
    if any(value > 100_000 for value in values):
        return {
            "status": f"invalid_{name}_forecast",
            "reason": f"{name.capitalize()} forecast exceeds the 100 kW plausibility limit.",
        }
    return timestamps, values


def _build_stress_forecast(
    profile: list[dict[str, Any]],
    *,
    offset: int,
    name: str,
    band_key: str,
    fallback_factor: float,
    conservative_high: bool,
) -> dict[str, Any]:
    """Build a transparent conservative series from empirical forecast bands."""
    values: list[float] = []
    explicit_slots = 0
    fallback_slots = 0
    for index, item in enumerate(profile[offset : offset + HORIZON_SLOTS]):
        base = _finite_nonnegative(item.get("watts"))
        if base is None or base > 100_000:
            return {
                "status": f"invalid_{name}_forecast_band",
                "reason": (
                    f"{name.capitalize()} stress input at slot {index + 1} "
                    "has no valid point forecast."
                ),
            }
        raw_band = item.get(band_key)
        if raw_band is None:
            value = base * fallback_factor
            fallback_slots += 1
        else:
            value = None if isinstance(raw_band, bool) else _finite_nonnegative(raw_band)
            if (
                value is None
                or value > 100_000
                or (conservative_high and value + 1e-6 < base)
                or (not conservative_high and value - 1e-6 > base)
            ):
                return {
                    "status": f"invalid_{name}_forecast_band",
                    "reason": (
                        f"{name.capitalize()} {band_key} at slot {index + 1} "
                        "must be finite, within 0..100 kW and on the conservative "
                        "side of the point forecast."
                    ),
                }
            explicit_slots += 1
        if not isfinite(value) or value < 0 or value > 100_000:
            return {
                "status": f"invalid_{name}_forecast_band",
                "reason": (
                    f"The {name} fallback at slot {index + 1} exceeds the "
                    "100 kW plausibility limit."
                ),
            }
        values.append(value)
    if len(values) != HORIZON_SLOTS:
        return {
            "status": f"insufficient_{name}_forecast",
            "reason": f"{name.capitalize()} stress forecast does not cover 96 quarter-hour slots.",
        }
    return {
        "status": "ready",
        "values": values,
        "explicit_slots": explicit_slots,
        "fallback_slots": fallback_slots,
    }




def _grid_charge_fits_target(
    net_grid_kwh: float,
    stress_net_grid_kwh: float,
    grid_import_target_kw: float | None,
) -> bool:
    """Return whether charging stays below the conservative 15-minute grid target."""
    if grid_import_target_kw is None:
        return True
    target_energy_kwh = grid_import_target_kw * SLOT_HOURS
    return (
        max(0.0, net_grid_kwh, stress_net_grid_kwh)
        <= target_energy_kwh + 1e-9
    )


def optimize_battery_dispatch(
    load_profile: list[dict[str, Any]],
    pv_profile: list[dict[str, Any]],
    *,
    battery_soc_pct: float | None,
    battery_soc_age_seconds: float | None,
    load_data_age_seconds: float | None,
    pv_forecast_age_seconds: float | None,
    battery_capacity_kwh: float,
    max_charge_kw: float,
    max_discharge_kw: float,
    reserve_soc_pct: float,
    round_trip_efficiency_pct: float,
    import_price_eur_kwh: float,
    export_price_eur_kwh: float,
    variable_grid_fee_eur_kwh: float = 0.0,
    battery_wear_cost_eur_kwh: float = 0.0,
    min_learning_confidence_pct: float = 40.0,
    uncertainty_weight_pct: float = 25.0,
    grid_import_target_kw: float | None = None,
) -> dict[str, Any]:
    """Estimate a minimum-cost 24-hour battery schedule with no device actuation.

    Prices are constant across the horizon in this first model. Import price
    must be the all-in supplier energy price; variable grid charges can be
    entered separately. Wear cost is charged per kWh of battery-side throughput.
    The objective blends the point-forecast scenario and a conservative
    P90-load/P10-PV stress scenario. Its weight is a risk preference, not a
    calibrated probability. Missing quantiles use explicit, reported fallbacks.
    Terminal SoC cannot fall below the initial SoC, preventing the planner from
    treating energy stored at the start of the horizon as free energy.
    """
    if isinstance(uncertainty_weight_pct, bool):
        return {
            "status": "invalid_uncertainty_weight",
            "reason": "Forecast uncertainty weight must be a finite value between 0 and 100%.",
        }
    uncertainty_weight = _finite_nonnegative(uncertainty_weight_pct)
    if uncertainty_weight is None or uncertainty_weight > 100:
        return {
            "status": "invalid_uncertainty_weight",
            "reason": "Forecast uncertainty weight must be a finite value between 0 and 100%.",
        }
    risk_weight = uncertainty_weight / 100.0
    if isinstance(grid_import_target_kw, bool):
        return {
            "status": "invalid_grid_import_target",
            "reason": (
                "The conservative 15-minute grid import target must be between 0.1 and 100 kW."
            ),
        }
    grid_target = (
        _finite_nonnegative(grid_import_target_kw)
        if grid_import_target_kw is not None
        else None
    )
    if grid_import_target_kw is not None and (
        grid_target is None or not 0.1 <= grid_target <= 100
    ):
        return {
            "status": "invalid_grid_import_target",
            "reason": (
                "The conservative 15-minute grid import target must be between 0.1 and 100 kW."
            ),
        }
    load_valid = _validate_profile(load_profile, name="load")
    if isinstance(load_valid, dict):
        return load_valid
    pv_valid = _validate_profile(pv_profile, name="pv")
    if isinstance(pv_valid, dict):
        return pv_valid

    load_times_all, load_watts_all = load_valid
    pv_times_all, pv_watts_all = pv_valid
    load_offset = pv_offset = None
    # Find a shared, contiguous 24-hour horizon. A one- or two-slot start-time
    # difference is expected when the PV provider cache and the load learner
    # refresh on different schedules; a real minute-level offset is not.
    for load_index in range(len(load_times_all) - HORIZON_SLOTS + 1):
        for pv_index in range(len(pv_times_all) - HORIZON_SLOTS + 1):
            if abs(
                (load_times_all[load_index] - pv_times_all[pv_index]).total_seconds()
            ) > 60:
                continue
            aligned = all(
                abs(
                    (
                        load_times_all[load_index + slot]
                        - pv_times_all[pv_index + slot]
                    ).total_seconds()
                ) <= 60
                for slot in range(HORIZON_SLOTS)
            )
            if aligned:
                load_offset = load_index
                pv_offset = pv_index
                break
        if load_offset is not None:
            break

    if load_offset is None or pv_offset is None:
        return {
            "status": "forecast_time_mismatch",
            "reason": (
                "Load and PV profiles have no common contiguous 96-slot "
                "quarter-hour horizon within 60 seconds. Check source timestamps "
                "or forecast coverage; no values were shifted or interpolated."
            ),
        }

    load_times = load_times_all[load_offset : load_offset + HORIZON_SLOTS]
    load_watts = load_watts_all[load_offset : load_offset + HORIZON_SLOTS]
    pv_watts = pv_watts_all[pv_offset : pv_offset + HORIZON_SLOTS]

    confidence_values = []
    for item in load_profile[load_offset : load_offset + HORIZON_SLOTS]:
        confidence = _finite_nonnegative(item.get("confidence_pct"))
        if confidence is None or confidence > 100:
            return {
                "status": "invalid_load_confidence",
                "reason": "The load forecast contains an invalid confidence value.",
            }
        confidence_values.append(confidence)
    min_confidence = min(confidence_values)
    if min_confidence < min_learning_confidence_pct:
        return {
            "status": "learning_warming_up",
            "reason": (
                "The learned household-load forecast is not sufficiently established "
                "for an economic dispatch estimate. This confidence gate concerns "
                "household electricity demand, not the ID.4 mobility learner."
            ),
            "minimum_learning_confidence_pct": round(min_confidence, 1),
        }

    load_stress = _build_stress_forecast(
        load_profile,
        offset=load_offset,
        name="load",
        band_key="p90_w",
        fallback_factor=1.10,
        conservative_high=True,
    )
    if load_stress.get("status") != "ready":
        return load_stress
    pv_stress = _build_stress_forecast(
        pv_profile,
        offset=pv_offset,
        name="pv",
        band_key="p10",
        fallback_factor=0.85,
        conservative_high=False,
    )
    if pv_stress.get("status") != "ready":
        return pv_stress
    load_stress_watts = load_stress["values"]
    pv_stress_watts = pv_stress["values"]

    soc = _finite_nonnegative(battery_soc_pct)
    soc_age = _finite_nonnegative(battery_soc_age_seconds)
    load_age = _finite_nonnegative(load_data_age_seconds)
    pv_age = _finite_nonnegative(pv_forecast_age_seconds)
    if soc_age is None:
        return {
            "status": "battery_soc_age_unavailable",
            "reason": "A timestamped battery SoC reading is required for economic planning.",
        }
    if soc_age > MAX_DISPATCH_SOC_AGE_SECONDS:
        return {
            "status": "battery_soc_stale",
            "reason": "The battery SoC reading is older than the 15-minute dispatch safety limit.",
            "battery_soc_age_seconds": round(soc_age),
        }
    if load_age is None:
        return {
            "status": "load_data_age_unavailable",
            "reason": "A timestamped, valid household-load measurement is required.",
        }
    if load_age > MAX_DISPATCH_LOAD_SAMPLE_AGE_SECONDS:
        return {
            "status": "load_data_stale",
            "reason": "The latest valid household-load sample is older than one hour.",
            "load_data_age_seconds": round(load_age),
        }
    if pv_age is None:
        return {
            "status": "pv_forecast_age_unavailable",
            "reason": "The PV forecast retrieval time is missing or invalid.",
        }
    if pv_age > MAX_DISPATCH_PV_FORECAST_AGE_SECONDS:
        return {
            "status": "pv_forecast_stale",
            "reason": "The PV forecast is older than the six-hour dispatch safety limit.",
            "pv_forecast_age_seconds": round(pv_age),
        }

    capacity = _finite_nonnegative(battery_capacity_kwh)
    charge_limit = _finite_nonnegative(max_charge_kw)
    discharge_limit = _finite_nonnegative(max_discharge_kw)
    reserve = _finite_nonnegative(reserve_soc_pct)
    efficiency = _finite_nonnegative(round_trip_efficiency_pct)
    import_price = _finite_nonnegative(import_price_eur_kwh)
    export_price = _finite_nonnegative(export_price_eur_kwh)
    grid_fee = _finite_nonnegative(variable_grid_fee_eur_kwh)
    wear_cost = _finite_nonnegative(battery_wear_cost_eur_kwh)

    if soc is None or soc > 100:
        return {
            "status": "battery_soc_unavailable",
            "reason": "A valid battery SoC is required.",
        }
    if capacity is None or not 0.1 <= capacity <= 100:
        return {
            "status": "battery_capacity_not_configured",
            "reason": "Configure battery usable capacity between 0.1 and 100 kWh.",
        }
    if charge_limit is None or not 0.1 <= charge_limit <= 50:
        return {
            "status": "battery_charge_limit_not_configured",
            "reason": "Configure the battery's permitted AC charge power.",
        }
    if discharge_limit is None or not 0.1 <= discharge_limit <= 50:
        return {
            "status": "battery_discharge_limit_not_configured",
            "reason": "Configure the battery's permitted AC discharge power.",
        }
    if reserve is None or reserve > 80 or reserve > soc:
        return {
            "status": "invalid_battery_reserve",
            "reason": (
                "The soft HEMS reserve must be between 0% and 80% "
                "and not exceed current SoC."
            ),
        }
    if efficiency is None or not 60 <= efficiency <= 100:
        return {
            "status": "invalid_battery_efficiency",
            "reason": "Round-trip efficiency must be between 60% and 100%.",
        }
    if import_price is None or import_price <= 0:
        return {
            "status": "import_price_not_configured",
            "reason": "Configure the all-in variable import energy price above zero.",
        }
    if export_price is None or grid_fee is None or wear_cost is None:
        return {
            "status": "invalid_tariff",
            "reason": "Tariff and battery wear costs must be finite non-negative values.",
        }
    if export_price > 2 or import_price > 2 or grid_fee > 1 or wear_cost > 1:
        return {
            "status": "tariff_out_of_range",
            "reason": "One or more price inputs exceed the supported plausibility range.",
        }

    charge_efficiency = sqrt(efficiency / 100.0)
    discharge_efficiency = charge_efficiency
    state_bins = max(
        MIN_BATTERY_STATE_BINS,
        min(MAX_BATTERY_STATE_BINS, ceil(capacity / 0.1)),
    )
    state_step_kwh = capacity / state_bins
    initial_bin = round((soc / 100.0 * capacity) / state_step_kwh)
    initial_bin = max(0, min(state_bins, initial_bin))
    reserve_bin = ceil((reserve / 100.0 * capacity) / state_step_kwh)

    max_charge_bins = floor(
        charge_limit * SLOT_HOURS * charge_efficiency / state_step_kwh + 1e-9
    )
    max_discharge_bins = floor(
        discharge_limit * SLOT_HOURS / discharge_efficiency / state_step_kwh + 1e-9
    )
    max_charge_bins = max(0, max_charge_bins)
    max_discharge_bins = max(0, max_discharge_bins)
    if max_charge_bins == 0 or max_discharge_bins == 0:
        return {
            "status": "battery_power_below_state_resolution",
            "reason": (
                "The configured battery power limits are smaller than the "
                "optimizer's 15-minute state resolution can represent."
            ),
            "state_step_kwh": round(state_step_kwh, 4),
        }

    all_in_import_price = import_price + grid_fee
    baseline_cost = 0.0
    baseline_import_kwh = 0.0
    baseline_export_kwh = 0.0
    baseline_stress_cost = 0.0
    baseline_stress_import_kwh = 0.0
    baseline_stress_export_kwh = 0.0
    for load_w, pv_w, stress_load_w, stress_pv_w in zip(
        load_watts, pv_watts, load_stress_watts, pv_stress_watts, strict=True
    ):
        net_kwh = (load_w - pv_w) * SLOT_HOURS / 1000.0
        imported = max(0.0, net_kwh)
        exported = max(0.0, -net_kwh)
        baseline_import_kwh += imported
        baseline_export_kwh += exported
        baseline_cost += imported * all_in_import_price - exported * export_price

        stress_net_kwh = (stress_load_w - stress_pv_w) * SLOT_HOURS / 1000.0
        stress_imported = max(0.0, stress_net_kwh)
        stress_exported = max(0.0, -stress_net_kwh)
        baseline_stress_import_kwh += stress_imported
        baseline_stress_export_kwh += stress_exported
        baseline_stress_cost += (
            stress_imported * all_in_import_price - stress_exported * export_price
        )

    # Dynamic programming: every state is stored battery energy in a 15-minute step.
    infinity = float("inf")
    costs = [infinity] * (state_bins + 1)
    costs[initial_bin] = 0.0
    parents: list[list[int]] = []

    for load_w, pv_w, stress_load_w, stress_pv_w in zip(
        load_watts, pv_watts, load_stress_watts, pv_stress_watts, strict=True
    ):
        next_costs = [infinity] * (state_bins + 1)
        parent_for_state = [-1] * (state_bins + 1)
        base_net_kwh = (load_w - pv_w) * SLOT_HOURS / 1000.0
        stress_base_net_kwh = (
            (stress_load_w - stress_pv_w) * SLOT_HOURS / 1000.0
        )
        for current_bin, accumulated_cost in enumerate(costs):
            if not isfinite(accumulated_cost):
                continue
            low_bin = max(reserve_bin, current_bin - max_discharge_bins)
            high_bin = min(state_bins, current_bin + max_charge_bins)
            for next_bin in range(low_bin, high_bin + 1):
                battery_delta_kwh = (next_bin - current_bin) * state_step_kwh
                if battery_delta_kwh > 0:
                    charge_from_bus_kwh = battery_delta_kwh / charge_efficiency
                    discharge_to_bus_kwh = 0.0
                elif battery_delta_kwh < 0:
                    charge_from_bus_kwh = 0.0
                    discharge_to_bus_kwh = -battery_delta_kwh * discharge_efficiency
                else:
                    charge_from_bus_kwh = 0.0
                    discharge_to_bus_kwh = 0.0

                net_grid_kwh = (
                    base_net_kwh + charge_from_bus_kwh - discharge_to_bus_kwh
                )
                imported = max(0.0, net_grid_kwh)
                exported = max(0.0, -net_grid_kwh)
                central_energy_cost = (
                    imported * all_in_import_price - exported * export_price
                )
                stress_net_grid_kwh = (
                    stress_base_net_kwh + charge_from_bus_kwh - discharge_to_bus_kwh
                )
                stress_imported = max(0.0, stress_net_grid_kwh)
                stress_exported = max(0.0, -stress_net_grid_kwh)
                if battery_delta_kwh > 0 and not _grid_charge_fits_target(
                    net_grid_kwh,
                    stress_net_grid_kwh,
                    grid_target,
                ):
                    continue
                stress_energy_cost = (
                    stress_imported * all_in_import_price
                    - stress_exported * export_price
                )
                slot_cost = (
                    central_energy_cost * (1.0 - risk_weight)
                    + stress_energy_cost * risk_weight
                    + abs(battery_delta_kwh) * wear_cost
                )
                candidate = accumulated_cost + slot_cost
                if candidate < next_costs[next_bin]:
                    next_costs[next_bin] = candidate
                    parent_for_state[next_bin] = current_bin
        costs = next_costs
        parents.append(parent_for_state)

    feasible_terminal_bins = [
        index
        for index, cost in enumerate(costs)
        if isfinite(cost) and index >= initial_bin
    ]
    if not feasible_terminal_bins:
        return {
            "status": "no_feasible_schedule",
            "reason": (
                "No 24-hour battery schedule satisfies the configured reserve "
                "and terminal SoC constraints."
            ),
        }
    terminal_bin = min(feasible_terminal_bins, key=lambda index: costs[index])
    chosen_bins = [terminal_bin]
    cursor = terminal_bin
    for parent_for_state in reversed(parents):
        cursor = parent_for_state[cursor]
        if cursor < 0:
            return {
                "status": "optimizer_path_error",
                "reason": "The dispatch path could not be reconstructed.",
            }
        chosen_bins.append(cursor)
    chosen_bins.reverse()

    slot_results: list[dict[str, Any]] = []
    optimized_import_kwh = 0.0
    optimized_export_kwh = 0.0
    charge_bus_total = 0.0
    discharge_bus_total = 0.0
    battery_throughput = 0.0
    total_wear_cost = 0.0
    peak_import_kw = 0.0
    stress_peak_import_kw = 0.0
    optimized_stress_import_kwh = 0.0
    optimized_stress_export_kwh = 0.0
    for index, (load_w, pv_w, stress_load_w, stress_pv_w) in enumerate(
        zip(load_watts, pv_watts, load_stress_watts, pv_stress_watts, strict=True)
    ):
        delta = (chosen_bins[index + 1] - chosen_bins[index]) * state_step_kwh
        charge_bus = delta / charge_efficiency if delta > 0 else 0.0
        discharge_bus = -delta * discharge_efficiency if delta < 0 else 0.0
        base_net = (load_w - pv_w) * SLOT_HOURS / 1000.0
        net = base_net + charge_bus - discharge_bus
        imported = max(0.0, net)
        exported = max(0.0, -net)
        optimized_import_kwh += imported
        optimized_export_kwh += exported

        stress_base_net = (stress_load_w - stress_pv_w) * SLOT_HOURS / 1000.0
        stress_net = stress_base_net + charge_bus - discharge_bus
        stress_imported = max(0.0, stress_net)
        stress_exported = max(0.0, -stress_net)
        optimized_stress_import_kwh += stress_imported
        optimized_stress_export_kwh += stress_exported
        stress_peak_import_kw = max(stress_peak_import_kw, stress_imported / SLOT_HOURS)

        central_slot_cost = imported * all_in_import_price - exported * export_price
        stress_slot_cost = stress_imported * all_in_import_price - stress_exported * export_price
        risk_adjusted_slot_cost = (
            central_slot_cost * (1.0 - risk_weight)
            + stress_slot_cost * risk_weight
        )
        charge_bus_total += charge_bus
        discharge_bus_total += discharge_bus
        battery_throughput += abs(delta)
        slot_wear_cost = abs(delta) * wear_cost
        total_wear_cost += slot_wear_cost
        peak_import_kw = max(peak_import_kw, imported / SLOT_HOURS)
        slot_results.append(
            {
                "datetime": load_times[index].isoformat(),
                "battery_charge_power_w": round(charge_bus * 1000 / SLOT_HOURS, 1),
                "battery_discharge_power_w": round(discharge_bus * 1000 / SLOT_HOURS, 1),
                "grid_import_power_w": round(imported * 1000 / SLOT_HOURS, 1),
                "grid_export_power_w": round(exported * 1000 / SLOT_HOURS, 1),
                "stress_grid_import_power_w": round(stress_imported * 1000 / SLOT_HOURS, 1),
                "stress_grid_export_power_w": round(stress_exported * 1000 / SLOT_HOURS, 1),
                "soc_start_pct": round(chosen_bins[index] * state_step_kwh / capacity * 100, 1),
                "soc_end_pct": round(chosen_bins[index + 1] * state_step_kwh / capacity * 100, 1),
                "energy_cost_eur": round(central_slot_cost, 5),
                "stress_energy_cost_eur": round(stress_slot_cost, 5),
                "risk_adjusted_energy_cost_eur": round(risk_adjusted_slot_cost, 5),
                "battery_wear_cost_eur": round(slot_wear_cost, 5),
            }
        )

    optimized_energy_cost = (
        optimized_import_kwh * all_in_import_price - optimized_export_kwh * export_price
    )
    optimized_stress_energy_cost = (
        optimized_stress_import_kwh * all_in_import_price
        - optimized_stress_export_kwh * export_price
    )
    optimized_total_cost = optimized_energy_cost + total_wear_cost
    baseline_risk_adjusted_cost = (
        baseline_cost * (1.0 - risk_weight) + baseline_stress_cost * risk_weight
    )
    optimized_risk_adjusted_total_cost = (
        optimized_energy_cost * (1.0 - risk_weight)
        + optimized_stress_energy_cost * risk_weight
        + total_wear_cost
    )
    hourly: list[dict[str, Any]] = []
    for hour in range(24):
        quarter_hours = slot_results[hour * 4 : hour * 4 + 4]
        hourly.append(
            {
                "datetime": quarter_hours[0]["datetime"],
                "grid_import_kwh": round(
                    sum(item["grid_import_power_w"] for item in quarter_hours)
                    * SLOT_HOURS
                    / 1000.0,
                    3,
                ),
                "grid_export_kwh": round(
                    sum(item["grid_export_power_w"] for item in quarter_hours)
                    * SLOT_HOURS
                    / 1000.0,
                    3,
                ),
                "stress_grid_import_kwh": round(
                    sum(item["stress_grid_import_power_w"] for item in quarter_hours)
                    * SLOT_HOURS / 1000.0,
                    3,
                ),
                "stress_grid_export_kwh": round(
                    sum(item["stress_grid_export_power_w"] for item in quarter_hours)
                    * SLOT_HOURS / 1000.0,
                    3,
                ),
                "risk_adjusted_energy_cost_eur": round(
                    sum(item["risk_adjusted_energy_cost_eur"] for item in quarter_hours),
                    4,
                ),
                "battery_charge_power_w": round(
                    sum(item["battery_charge_power_w"] for item in quarter_hours) / 4,
                    1,
                ),
                "battery_discharge_power_w": round(
                    sum(item["battery_discharge_power_w"] for item in quarter_hours) / 4,
                    1,
                ),
                "soc_start_pct": quarter_hours[0]["soc_start_pct"],
                "soc_end_pct": quarter_hours[-1]["soc_end_pct"],
                "energy_cost_eur": round(
                    sum(item["energy_cost_eur"] for item in quarter_hours), 4
                ),
            }
        )

    return {
        "status": "ready",
        "reason": "24-hour Shadow schedule calculated; no device commands were sent.",
        "horizon_hours": 24,
        "slot_minutes": 15,
        "battery_state_bins": state_bins,
        "battery_state_step_kwh": round(state_step_kwh, 4),
        "battery_soc_age_seconds": round(soc_age),
        "load_data_age_seconds": round(load_age),
        "pv_forecast_age_seconds": round(pv_age),
        "freshness_limits_seconds": {
            "battery_soc": MAX_DISPATCH_SOC_AGE_SECONDS,
            "household_load": MAX_DISPATCH_LOAD_SAMPLE_AGE_SECONDS,
            "pv_forecast": MAX_DISPATCH_PV_FORECAST_AGE_SECONDS,
        },
        "load_forecast_confidence_min_pct": round(min_confidence, 1),
        "forecast_uncertainty_weight_pct": round(uncertainty_weight, 1),
        "forecast_stress_model": "empirical_load_p90_and_pv_p10",
        "forecast_stress_is_probability": False,
        "load_p90_explicit_slots": load_stress["explicit_slots"],
        "load_p90_fallback_slots": load_stress["fallback_slots"],
        "pv_p10_explicit_slots": pv_stress["explicit_slots"],
        "pv_p10_fallback_slots": pv_stress["fallback_slots"],
        "stress_fallback_factors": {
            "load_p90_from_point_forecast": 1.10,
            "pv_p10_from_point_forecast": 0.85,
        },
        "battery_soc_start_pct": round(soc, 1),
        "battery_soc_end_pct": round(
            chosen_bins[-1] * state_step_kwh / capacity * 100, 1
        ),
        "battery_reserve_soc_pct": round(reserve, 1),
        "battery_charge_energy_kwh": round(charge_bus_total, 3),
        "battery_discharge_energy_kwh": round(discharge_bus_total, 3),
        "battery_throughput_kwh": round(battery_throughput, 3),
        "battery_wear_cost_eur": round(total_wear_cost, 3),
        "baseline_import_kwh": round(baseline_import_kwh, 3),
        "baseline_export_kwh": round(baseline_export_kwh, 3),
        "optimized_import_kwh": round(optimized_import_kwh, 3),
        "optimized_export_kwh": round(optimized_export_kwh, 3),
        "baseline_energy_cost_eur": round(baseline_cost, 3),
        "optimized_energy_cost_eur": round(optimized_energy_cost, 3),
        "optimized_total_cost_eur": round(optimized_total_cost, 3),
        "estimated_savings_eur": round(baseline_cost - optimized_total_cost, 3),
        "baseline_stress_import_kwh": round(baseline_stress_import_kwh, 3),
        "baseline_stress_export_kwh": round(baseline_stress_export_kwh, 3),
        "optimized_stress_import_kwh": round(optimized_stress_import_kwh, 3),
        "optimized_stress_export_kwh": round(optimized_stress_export_kwh, 3),
        "baseline_stress_energy_cost_eur": round(baseline_stress_cost, 3),
        "optimized_stress_energy_cost_eur": round(optimized_stress_energy_cost, 3),
        "stress_peak_grid_import_kw": round(stress_peak_import_kw, 3),
        "baseline_risk_adjusted_cost_eur": round(baseline_risk_adjusted_cost, 3),
        "optimized_risk_adjusted_total_cost_eur": round(
            optimized_risk_adjusted_total_cost, 3
        ),
        "estimated_risk_adjusted_savings_eur": round(
            baseline_risk_adjusted_cost - optimized_risk_adjusted_total_cost, 3
        ),
        "peak_grid_import_kw": round(peak_import_kw, 3),
        "grid_import_target_kw": (
            round(grid_target, 3) if grid_target is not None else None
        ),
        "grid_limit_exceedance_slots": (
            sum(
                1 for item in slot_results
                if grid_target is not None
                and item["grid_import_power_w"] / 1000.0 > grid_target + 1e-6
            )
            if grid_target is not None else None
        ),
        "stress_grid_limit_exceedance_slots": (
            sum(
                1 for item in slot_results
                if grid_target is not None
                and item["stress_grid_import_power_w"] / 1000.0 > grid_target + 1e-6
            )
            if grid_target is not None else None
        ),
        "grid_limit_status": (
            "not_configured"
            if grid_target is None
            else "within_target"
            if all(
                item["grid_import_power_w"] / 1000.0 <= grid_target + 1e-6
                and item["stress_grid_import_power_w"] / 1000.0 <= grid_target + 1e-6
                for item in slot_results
            )
            else "forecast_above_target"
        ),
        "hourly_schedule": hourly,
        "quarter_hour_schedule": slot_results,
        "price_assumptions": {
            "all_in_import_price_eur_kwh": round(import_price, 4),
            "variable_grid_fee_eur_kwh": round(grid_fee, 4),
            "export_compensation_eur_kwh": round(export_price, 4),
            "battery_wear_cost_eur_kwh_throughput": round(wear_cost, 4),
            "round_trip_efficiency_pct": round(efficiency, 1),
        },
        "model_limitations": [
            (
                "Constant energy prices over the 24-hour horizon; time-varying "
                "tariffs are not yet modelled."
            ),
            "No monthly capacity-charge or tax bracket optimization is included.",
            (
                "P10/P90 are empirical historical ranges, not calibrated probability guarantees; "
                "the configured stress weight is a planning preference."
            ),
            (
                "Missing PV P10 and load P90 slots use explicit 85%/110% point-forecast "
                "fallbacks; fallback counts are reported."
            ),
            "Stress forecasts are scenarios, not guaranteed worst-case bounds.",
            "Forecast and battery constraints are planning inputs, not verified actuator limits.",
            (
                "The grid-import target blocks additional battery charging above the target; "
                "it does not force forecast discharge. Live peak support remains "
                "measurement-driven."
            ),
        ],
    }
