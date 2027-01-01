"""Tests for coordinated battery/EV dispatch decisions."""

from datetime import datetime, timedelta

from custom_components.home_energy_manager.hem_core.global_optimizer import (
    fronius_limit_percentage,
    recommend_global_dispatch,
)


def _profiles(*, surplus: bool = False):
    pv = []
    load = []
    for index in range(96):
        pv_w = 2600.0 if surplus else 500.0
        load_w = 1200.0
        timestamp = (
            f"2026-12-25T{index // 4:02d}:"
            f"{(index % 4) * 15:02d}:00+01:00"
        )
        pv.append({"datetime": timestamp, "watts": pv_w, "p10": pv_w * 0.85})
        load.append({
            "datetime": timestamp,
            "watts": load_w,
            "p90_w": load_w * 1.1,
            "confidence_pct": 90.0,
        })
    return pv, load



def _reserve_profiles(
    *,
    slots: int = 96,
    pv_w: float = 0.0,
    pv_p10_w: float | None = None,
    load_w: float = 200.0,
    load_p90_w: float | None = None,
):
    start = datetime.fromisoformat("2026-12-25T00:00:00+01:00")
    pv = []
    load = []
    for index in range(slots):
        timestamp = (start + timedelta(minutes=15 * index)).isoformat()
        pv.append({
            "datetime": timestamp,
            "watts": pv_w,
            "p10": pv_w * 0.85 if pv_p10_w is None else pv_p10_w,
        })
        load.append({
            "datetime": timestamp,
            "watts": load_w,
            "p90_w": load_w * 1.10 if load_p90_w is None else load_p90_w,
            "confidence_pct": 90.0,
        })
    return pv, load

def _recommend(**overrides):
    pv, load = _profiles(surplus=overrides.pop("surplus", False))
    args = {
        "battery_soc_pct": 35.0,
        "battery_soc_age_seconds": 30,
        "battery_power_w": 0.0,
        "battery_power_age_seconds": 10,
        "house_base_load_power_w": None,
        "load_data_age_seconds": 120,
        "pv_forecast_age_seconds": 300,
        "pv_profile": pv,
        "load_profile": load,
        "projected_quarter_import_kw": 2.0,
        "quarter_import_status": "ready",
        "grid_limit_kw": 10.0,
        "safety_margin_pct": 10.0,
        "battery_capacity_kwh": 10.0,
        "max_charge_kw": 5.0,
        "max_discharge_kw": 5.0,
        "reserve_soc_pct": 20.0,
        "target_soc_pct": 55.0,
        "ev_connected": True,
        "ev_charge_shortfall_wh": 0.0,
        "ev_priority": False,
    }
    args.update(overrides)
    return recommend_global_dispatch(**args)


def test_fronius_pv_charge_setpoint_uses_wchamax_and_rounds_down():
    assert fronius_limit_percentage(
        requested_power_kw=1.19,
        reference_power_w=10_000,
        maximum_power_kw=4.0,
    ) == (11, 40)


def test_fronius_peak_discharge_rounds_up_but_respects_configured_cap():
    assert fronius_limit_percentage(
        requested_power_kw=2.01,
        reference_power_w=10_000,
        maximum_power_kw=4.0,
        round_up=True,
    ) == (21, 40)


def test_fronius_setpoint_below_one_percent_is_not_forced():
    assert fronius_limit_percentage(
        requested_power_kw=0.05,
        reference_power_w=10_000,
        maximum_power_kw=4.0,
    ) is None


def test_connected_ev_cannot_drain_low_reserva_during_cloud_gaps():
    result = _recommend()
    assert result["action"] == "protect_battery"
    assert result["protected_house_load_kw"] == 0.0


def test_reserva_can_still_supply_household_base_load_while_ev_is_connected():
    result = _recommend(house_base_load_power_w=800.0)
    assert result["action"] == "protect_battery"
    assert result["protected_house_load_kw"] == 1.0


def test_invalid_household_base_load_fails_closed_to_zero_battery_discharge():
    result = _recommend(house_base_load_power_w=150_000.0)
    assert result["action"] == "protect_battery"
    assert result["protected_house_load_kw"] == 0.0


def test_pv_surplus_is_reserved_for_battery_before_unneeded_ev_charge():
    result = _recommend(surplus=True)
    assert result["action"] == "force_pv_charge"
    assert 1 <= abs(result["limit_pct"]) <= 40
    assert "grid charging must remain disabled" in result["reason"]


def test_low_battery_protection_is_held_until_soc_clears_hysteresis():
    result = _recommend(
        battery_soc_pct=55.5,
        previous_action="protect_battery",
        projected_quarter_import_kw=2.0,
    )
    assert result["action"] == "protect_battery"


def test_battery_protection_releases_above_hysteresis_band():
    result = _recommend(
        battery_soc_pct=56.1,
        previous_action="protect_battery",
        projected_quarter_import_kw=2.0,
    )
    assert result["action"] == "native_self_consumption"


def test_manual_ev_priority_wins_over_global_dispatch():
    result = _recommend(ev_priority=True, projected_quarter_import_kw=12.0)
    assert result["action"] == "native_ev_priority"


def test_grid_peak_can_force_discharge_only_above_target_soc():
    result = _recommend(
        battery_soc_pct=75.0,
        projected_quarter_import_kw=9.8,
        battery_power_w=0.0,
    )
    assert result["action"] == "force_discharge"
    assert result["limit_pct"] < 0


def test_grid_peak_requires_clear_entry_and_holds_with_wider_release_band():
    not_yet = _recommend(
        battery_soc_pct=75.0,
        projected_quarter_import_kw=9.2,
        battery_power_w=0.0,
    )
    assert not_yet["action"] == "native_self_consumption"

    entered = _recommend(
        battery_soc_pct=75.0,
        projected_quarter_import_kw=9.5,
        battery_power_w=0.0,
    )
    assert entered["action"] == "force_discharge"

    held = _recommend(
        battery_soc_pct=75.0,
        projected_quarter_import_kw=8.7,
        battery_power_w=0.0,
        previous_action="force_discharge",
        previous_requested_power_kw=1.5,
    )
    assert held["action"] == "force_discharge"
    assert held["requested_power_kw"] <= 0.2


def test_peak_discharge_request_reduces_in_bounded_steps():
    result = _recommend(
        battery_soc_pct=75.0,
        projected_quarter_import_kw=9.5,
        battery_power_w=0.0,
        previous_action="force_discharge",
        previous_requested_power_kw=3.0,
    )
    assert result["action"] == "force_discharge"
    assert result["requested_power_kw"] == 2.0


def test_no_forced_discharge_below_target_soc():
    result = _recommend(
        battery_soc_pct=53.0,
        projected_quarter_import_kw=9.8,
        battery_power_w=0.0,
    )
    assert result["action"] == "protect_battery"


def test_stale_battery_power_blocks_forced_peak_discharge():
    result = _recommend(
        battery_soc_pct=75.0,
        projected_quarter_import_kw=9.8,
        battery_power_age_seconds=61,
    )
    assert result["action"] == "native_self_consumption"


def test_missing_cost_schedule_does_not_block_pv_priority():
    result = _recommend(surplus=True, dispatch_plan={"status": "import_price_not_configured"})
    assert result["action"] == "force_pv_charge"
    assert result["optimizer_schedule_status"] == "not_ready"
    assert result["optimizer_scheduled_charge_kw"] is None


def test_low_household_load_confidence_blocks_forced_pv_charge():
    pv, load = _profiles(surplus=True)
    for point in load[:8]:
        point["confidence_pct"] = 20.0
    result = _recommend(pv_profile=pv, load_profile=load)
    assert result["action"] == "protect_battery"


def test_missing_forecast_still_protects_connected_ev_battery():
    pv, load = _profiles(surplus=True)
    result = _recommend(pv_profile=pv[:4], load_profile=load)
    assert result["action"] == "protect_battery"
    assert result["protected_house_load_kw"] == 0.0
    assert result["ev_pv_reserve_first"] is True
    assert result["ev_pv_allocation_action"] == "reserve_first"



def test_two_hour_pv_forecast_uses_exact_overlapping_timestamps():
    pv, load = _profiles(surplus=True)
    for point in pv:
        point["datetime"] = (
            datetime.fromisoformat(point["datetime"]) + timedelta(minutes=15)
        ).isoformat()

    result = _recommend(pv_profile=pv, load_profile=load)

    assert result["forecast_alignment_status"] == "aligned"
    assert result["solar_surplus_next_2h_kwh"] > 1.7
    assert result["action"] == "force_pv_charge"


def test_misaligned_pv_and_load_forecasts_block_forced_pv_charge() -> None:
    pv, load = _profiles(surplus=True)
    for point in pv[:8]:
        point["datetime"] = (
            datetime.fromisoformat(point["datetime"]) + timedelta(minutes=15)
        ).isoformat()

    result = _recommend(pv_profile=pv, load_profile=load)

    assert result["action"] == "protect_battery"
    assert result["solar_surplus_next_2h_kwh"] == 0.0
    assert result["forecast_alignment_status"] == "unavailable_or_misaligned"


def test_misaligned_forecasts_are_unavailable_when_battery_protection_is_inactive() -> None:
    pv, load = _profiles(surplus=True)
    for point in pv[:8]:
        point["datetime"] = (
            datetime.fromisoformat(point["datetime"]) + timedelta(minutes=15)
        ).isoformat()

    result = _recommend(
        pv_profile=pv,
        load_profile=load,
        battery_soc_pct=70.0,
    )

    assert result["status"] == "forecast_unavailable"
    assert result["action"] == "none"
    assert result["forecast_alignment_status"] == "unavailable_or_misaligned"


def test_forecast_with_internal_quarter_hour_gap_blocks_forced_pv_charge() -> None:
    pv, load = _profiles(surplus=True)
    pv[3]["datetime"] = (
        datetime.fromisoformat(pv[3]["datetime"]) + timedelta(minutes=15)
    ).isoformat()

    result = _recommend(pv_profile=pv, load_profile=load)

    assert result["action"] == "protect_battery"
    assert result["solar_surplus_next_2h_kwh"] == 0.0
    assert result["forecast_alignment_status"] == "unavailable_or_misaligned"


def test_inverted_conservative_bands_block_forced_pv_charge() -> None:
    pv, load = _profiles(surplus=True)
    pv[0]["p10"] = pv[0]["watts"] + 1

    result = _recommend(pv_profile=pv, load_profile=load)

    assert result["action"] == "protect_battery"
    assert result["solar_surplus_next_2h_kwh"] == 0.0
    assert result["forecast_alignment_status"] == "unavailable_or_misaligned"


def test_naive_forecast_timestamps_are_rejected() -> None:
    pv, load = _profiles(surplus=True)
    pv[0]["datetime"] = "2026-12-25T00:00:00"

    result = _recommend(pv_profile=pv, load_profile=load)

    assert result["action"] == "protect_battery"
    assert result["solar_surplus_next_2h_kwh"] == 0.0
    assert result["forecast_alignment_status"] == "unavailable_or_misaligned"




def _quarter_hour_schedule(pv: list[dict], charge_w: float) -> list[dict]:
    return [
        {
            "datetime": point["datetime"],
            "battery_charge_power_w": charge_w,
            "battery_discharge_power_w": 0.0,
            "grid_import_power_w": 0.0,
            "stress_grid_import_power_w": 0.0,
        }
        for point in pv
    ]


def test_explicit_zero_dispatch_charge_is_respected_over_pv_surplus() -> None:
    pv, load = _profiles(surplus=True)
    dispatch_plan = {
        "status": "ready",
        "quarter_hour_schedule": _quarter_hour_schedule(pv, 0.0),
    }
    result = _recommend(
        pv_profile=pv, load_profile=load, dispatch_plan=dispatch_plan
    )
    assert result["action"] == "protect_battery"
    assert result["optimizer_schedule_status"] == "used"
    assert result["optimizer_scheduled_charge_kw"] == 0.0
    assert result["solar_surplus_next_2h_kwh"] > 0.20


def test_positive_dispatch_charge_caps_pv_priority_power() -> None:
    pv, load = _profiles(surplus=True)
    dispatch_plan = {
        "status": "ready",
        "quarter_hour_schedule": _quarter_hour_schedule(pv, 400.0),
    }
    result = _recommend(
        pv_profile=pv, load_profile=load, dispatch_plan=dispatch_plan
    )
    assert result["action"] == "force_pv_charge"
    assert result["optimizer_schedule_status"] == "used"
    assert result["optimizer_scheduled_charge_kw"] == 0.4
    assert result["requested_power_kw"] == 0.4


def test_dispatch_schedule_from_another_quarter_hour_is_not_applied() -> None:
    pv, load = _profiles(surplus=True)
    dispatch_plan = {
        "status": "ready",
        "quarter_hour_schedule": [
            {
                **item,
                "datetime": (
                    datetime.fromisoformat(item["datetime"])
                    + timedelta(minutes=15)
                ).isoformat(),
            }
            for item in _quarter_hour_schedule(pv, 400.0)
        ],
    }
    result = _recommend(
        pv_profile=pv, load_profile=load, dispatch_plan=dispatch_plan
    )
    assert result["action"] == "force_pv_charge"
    assert result["optimizer_schedule_status"] == "timestamp_mismatch"
    assert result["optimizer_scheduled_charge_kw"] is None
    assert result["requested_power_kw"] > 0.4


def test_dispatch_schedule_with_invalid_charge_power_is_not_applied() -> None:
    pv, load = _profiles(surplus=True)
    dispatch_plan = {
        "status": "ready",
        "quarter_hour_schedule": _quarter_hour_schedule(pv, -100.0),
    }
    result = _recommend(
        pv_profile=pv, load_profile=load, dispatch_plan=dispatch_plan
    )
    assert result["action"] == "force_pv_charge"
    assert result["optimizer_schedule_status"] == "invalid_schedule_power"
    assert result["optimizer_scheduled_charge_kw"] is None



def test_hourly_average_is_not_used_as_current_quarter_hour_target() -> None:
    pv, load = _profiles(surplus=True)
    dispatch_plan = {
        "status": "ready",
        "hourly_schedule": [
            {"datetime": pv[0]["datetime"], "battery_charge_power_w": 400.0}
        ],
    }
    result = _recommend(
        pv_profile=pv, load_profile=load, dispatch_plan=dispatch_plan
    )
    assert result["action"] == "force_pv_charge"
    assert result["optimizer_schedule_status"] == "schedule_unavailable"
    assert result["optimizer_scheduled_charge_kw"] is None
    assert result["requested_power_kw"] > 0.4


def test_dispatch_schedule_validates_all_quarter_hour_timestamps_and_powers() -> None:
    pv, load = _profiles(surplus=True)
    schedule = _quarter_hour_schedule(pv, 400.0)
    for item in schedule:
        item["battery_discharge_power_w"] = 0.0
        item["grid_import_power_w"] = 1000.0
        item["stress_grid_import_power_w"] = 1200.0
    schedule[24]["datetime"] = (
        datetime.fromisoformat(schedule[24]["datetime"]) + timedelta(minutes=15)
    ).isoformat()
    result = _recommend(
        pv_profile=pv,
        load_profile=load,
        dispatch_plan={"status": "ready", "quarter_hour_schedule": schedule},
    )
    assert result["optimizer_schedule_status"] == "invalid_schedule_timeline"
    assert result["optimizer_scheduled_charge_kw"] is None
    assert result["optimizer_schedule_validated_slots"] == 0


def test_dispatch_schedule_rejects_simultaneous_battery_charge_and_discharge() -> None:
    pv, load = _profiles(surplus=True)
    schedule = _quarter_hour_schedule(pv, 400.0)
    for item in schedule:
        item["battery_discharge_power_w"] = 0.0
        item["grid_import_power_w"] = 1000.0
        item["stress_grid_import_power_w"] = 1200.0
    schedule[7]["battery_discharge_power_w"] = 500.0
    result = _recommend(
        pv_profile=pv,
        load_profile=load,
        dispatch_plan={"status": "ready", "quarter_hour_schedule": schedule},
    )
    assert result["optimizer_schedule_status"] == "simultaneous_charge_discharge"
    assert result["optimizer_scheduled_charge_kw"] is None


def test_dispatch_schedule_exposes_current_discharge_and_grid_targets() -> None:
    pv, load = _profiles(surplus=True)
    schedule = _quarter_hour_schedule(pv, 0.0)
    for item in schedule:
        item["battery_discharge_power_w"] = 0.0
        item["grid_import_power_w"] = 1800.0
        item["stress_grid_import_power_w"] = 2400.0
    schedule[0]["battery_discharge_power_w"] = 750.0
    result = _recommend(
        pv_profile=pv,
        load_profile=load,
        dispatch_plan={"status": "ready", "quarter_hour_schedule": schedule},
    )
    assert result["optimizer_schedule_status"] == "used"
    assert result["optimizer_schedule_validated_slots"] == 96
    assert result["optimizer_scheduled_charge_kw"] == 0.0
    assert result["optimizer_scheduled_discharge_kw"] == 0.75
    assert result["optimizer_scheduled_grid_import_kw"] == 1.8
    assert result["optimizer_scheduled_stress_grid_import_kw"] == 2.4


def test_active_peak_dispatch_has_release_hysteresis() -> None:
    held = _recommend(
        battery_soc_pct=75.0,
        projected_quarter_import_kw=9.15,
        previous_action="force_discharge",
    )
    released = _recommend(
        battery_soc_pct=75.0,
        projected_quarter_import_kw=8.45,
        previous_action="force_discharge",
    )
    fresh = _recommend(
        battery_soc_pct=75.0,
        projected_quarter_import_kw=9.15,
    )

    assert held["action"] == "force_discharge"
    assert released["action"] == "native_self_consumption"
    assert fresh["action"] == "native_self_consumption"


def test_pv_charge_action_has_separate_entry_and_release_thresholds() -> None:
    pv, load = _profiles()
    for point in pv:
        point["watts"] = 1_200.0
        point["p10"] = 1_080.0
    for point in load:
        point["watts"] = 900.0
        point["p90_w"] = 1_000.0

    fresh = _recommend(
        battery_soc_pct=53.0,
        pv_profile=pv,
        load_profile=load,
    )
    held_pv = [dict(point) for point in pv]
    for point in held_pv:
        point["p10"] = 1_200.0
    held = _recommend(
        battery_soc_pct=55.5,
        previous_action="force_pv_charge",
        pv_profile=held_pv,
        load_profile=load,
    )

    assert fresh["action"] == "protect_battery"
    assert held["action"] == "force_pv_charge"

def test_forecast_based_reserve_target_pauses_ev_when_vehicle_energy_is_sufficient():
    reserve_pv, reserve_load = _reserve_profiles(
        slots=96, pv_w=0.0, pv_p10_w=0.0, load_w=200.0, load_p90_w=220.0
    )
    result = _recommend(
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=0.0,
    )

    assert result["reserve_forecast_status"] == "ready"
    assert result["battery_target_source"] == "forecast"
    assert result["battery_target_soc_pct"] > 55.0
    assert result["ev_pv_reserve_first"] is True
    assert result["ev_pv_allocation_action"] == "reserve_first"


def test_dynamic_reserve_target_uses_up_to_72_hours_of_aligned_forecast():
    reserve_pv, reserve_load = _reserve_profiles(
        slots=288, pv_w=0.0, pv_p10_w=0.0, load_w=200.0, load_p90_w=220.0
    )
    for index in range(96, 192):
        reserve_pv[index]["watts"] = 3500.0
        reserve_pv[index]["p10"] = 3000.0
    result = _recommend(
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=0.0,
    )

    assert result["reserve_forecast_status"] == "ready"
    assert result["reserve_forecast_horizon_hours"] == 72.0
    assert result["battery_target_source"] == "forecast"
    assert result["battery_target_soc_pct"] < 95.0


def test_dynamic_reserve_target_truncates_after_later_low_confidence_slot():
    reserve_pv, reserve_load = _reserve_profiles(
        slots=288, pv_w=0.0, pv_p10_w=0.0, load_w=200.0, load_p90_w=220.0
    )
    reserve_load[200]["confidence_pct"] = 20.0

    result = _recommend(
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=0.0,
    )

    assert result["reserve_forecast_status"] == "capacity_limited"
    assert result["battery_target_source"] == "forecast"
    assert result["reserve_forecast_valid_slots"] == 200
    assert result["reserve_forecast_horizon_hours"] == 50.0
    assert result["reserve_forecast_truncated_reason"] == "insufficient_load_confidence"


def test_dynamic_reserve_target_reports_low_confidence_in_initial_window():
    reserve_pv, reserve_load = _reserve_profiles(
        slots=288, pv_w=0.0, pv_p10_w=0.0, load_w=200.0, load_p90_w=220.0
    )
    reserve_load[40]["confidence_pct"] = 20.0

    result = _recommend(
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=0.0,
    )

    assert result["reserve_forecast_status"] == "insufficient_confidence"
    assert result["reserve_forecast_valid_slots"] == 40
    assert result["reserve_forecast_horizon_hours"] == 10.0
    assert result["reserve_forecast_reason"] == "insufficient_load_confidence"
    assert result["battery_target_soc_pct"] == 55.0


def test_dynamic_reserve_target_reports_timestamp_misalignment():
    reserve_pv, reserve_load = _reserve_profiles(
        slots=288, pv_w=0.0, pv_p10_w=0.0, load_w=200.0, load_p90_w=220.0
    )
    reserve_pv[20]["datetime"] = (
        datetime.fromisoformat(reserve_pv[20]["datetime"]) + timedelta(minutes=15)
    ).isoformat()

    result = _recommend(
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=0.0,
    )

    assert result["reserve_forecast_status"] == "invalid_or_misaligned"
    assert result["reserve_forecast_valid_slots"] == 20
    assert result["reserve_forecast_horizon_hours"] == 5.0
    assert result["reserve_forecast_reason"] == "non_chronological_pv_timeline"


def test_dynamic_reserve_target_uses_exact_overlapping_forecast_start():
    reserve_pv, reserve_load = _reserve_profiles(
        slots=288, pv_w=0.0, pv_p10_w=0.0, load_w=200.0, load_p90_w=220.0
    )
    for point in reserve_pv:
        point["datetime"] = (
            datetime.fromisoformat(point["datetime"]) + timedelta(minutes=15)
        ).isoformat()

    result = _recommend(
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=0.0,
    )

    assert result["reserve_forecast_status"] == "capacity_limited"
    assert result["battery_target_source"] == "forecast"
    assert result["reserve_forecast_valid_slots"] == 287
    assert result["reserve_forecast_horizon_hours"] == 71.8
    assert result["battery_target_source"] == "forecast"


def test_incomplete_storage_forecast_falls_back_to_configured_target():
    reserve_pv, reserve_load = _reserve_profiles(
        slots=48, pv_w=0.0, pv_p10_w=0.0
    )
    result = _recommend(
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=0.0,
    )

    assert result["reserve_forecast_status"] == "insufficient_coverage"
    assert result["battery_target_soc_pct"] == 55.0


def test_ev_charge_shortfall_keeps_vehicle_priority_over_reserve_first():
    reserve_pv, reserve_load = _reserve_profiles(
        slots=96, pv_w=0.0, pv_p10_w=0.0
    )
    result = _recommend(
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=500.0,
    )

    assert result["ev_pv_reserve_first"] is False
    assert result["ev_pv_allocation_action"] == "vehicle_needs_energy"


def test_unknown_vehicle_energy_does_not_trigger_a_wallbox_pause():
    reserve_pv, reserve_load = _reserve_profiles(
        slots=96, pv_w=0.0, pv_p10_w=0.0
    )
    result = _recommend(
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=None,
    )

    assert result["ev_pv_reserve_first"] is False
    assert result["ev_pv_allocation_action"] == "vehicle_energy_unknown"


def test_strong_pv_surplus_does_not_release_wallbox_before_reserva_target():
    pv, load = _profiles(surplus=True)
    for point in pv[:8]:
        point["watts"] = 3500.0
        point["p10"] = 2975.0
    reserve_pv, reserve_load = _reserve_profiles(
        slots=96, pv_w=3500.0, pv_p10_w=2975.0
    )
    result = _recommend(
        pv_profile=pv,
        load_profile=load,
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=0.0,
    )

    assert result["solar_surplus_next_2h_kwh"] > 2.75
    assert result["ev_pv_reserve_first"] is True
    assert result["ev_pv_allocation_action"] == "reserve_first"


def test_reserve_first_releases_only_after_measured_soc_clears_target_hysteresis():
    reserve_pv, reserve_load = _reserve_profiles(
        slots=96, pv_w=3500.0, pv_p10_w=2975.0
    )
    result = _recommend(
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=99.0,
        ev_charge_shortfall_wh=0.0,
        previous_ev_pv_reserve_first=True,
    )

    assert result["ev_pv_reserve_first"] is False
    assert result["ev_pv_allocation_action"] == "reserve_target_satisfied"


def test_reserve_first_wallbox_pause_has_entry_and_release_hysteresis():
    pv, load = _profiles()
    for point in pv[:8]:
        point["watts"] = 3200.0
        point["p10"] = 2600.0
    for point in load[:8]:
        point["watts"] = 1000.0
        point["p90_w"] = 1100.0
    reserve_pv, reserve_load = _reserve_profiles(
        slots=96, pv_w=3200.0, pv_p10_w=2600.0
    )
    fresh = _recommend(
        pv_profile=pv,
        load_profile=load,
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=0.0,
    )
    held = _recommend(
        pv_profile=pv,
        load_profile=load,
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=0.0,
        previous_ev_pv_reserve_first=True,
    )

    assert fresh["solar_surplus_next_2h_kwh"] > 2.75
    assert fresh["ev_pv_reserve_first"] is True
    assert held["ev_pv_reserve_first"] is True


def test_manual_trip_priority_never_sets_ev_pv_reserve_first():
    reserve_pv, reserve_load = _reserve_profiles(
        slots=96, pv_w=0.0, pv_p10_w=0.0
    )
    result = _recommend(
        reserve_pv_profile=reserve_pv,
        reserve_house_load_profile=reserve_load,
        battery_soc_pct=35.0,
        ev_charge_shortfall_wh=1000.0,
        ev_priority=True,
    )

    assert result["action"] == "native_ev_priority"
    assert result["ev_pv_reserve_first"] is False
    assert result["ev_pv_allocation_action"] == "manual_trip_priority"



def test_unconfirmed_ev_control_blocks_battery_pv_priority_even_with_surplus():
    result = _recommend(
        surplus=True,
        ev_control_confirmed=False,
        house_base_load_power_w=800.0,
    )
    assert result["status"] == "control_unconfirmed"
    assert result["action"] == "protect_battery"
    assert result["protected_house_load_kw"] == 1.0
    assert result["ev_control_confirmed"] is False
    assert result["ev_pv_reserve_first"] is False


def test_unconfirmed_ev_control_blocks_peak_discharge_and_fails_closed():
    result = _recommend(
        battery_soc_pct=75.0,
        projected_quarter_import_kw=9.8,
        ev_control_confirmed=False,
        house_base_load_power_w=None,
    )
    assert result["status"] == "control_unconfirmed"
    assert result["action"] == "protect_battery"
    assert result["protected_house_load_kw"] == 0.0


def test_unconfirmed_ev_control_cannot_claim_manual_trip_priority():
    result = _recommend(
        ev_priority=True,
        ev_control_confirmed=False,
        projected_quarter_import_kw=12.0,
    )
    assert result["status"] == "control_unconfirmed"
    assert result["action"] == "protect_battery"
