from datetime import UTC, datetime, timedelta

from custom_components.home_energy_manager.hem_core.dispatch import (
    MAX_DISPATCH_LOAD_SAMPLE_AGE_SECONDS,
    MAX_DISPATCH_PV_FORECAST_AGE_SECONDS,
    MAX_DISPATCH_SOC_AGE_SECONDS,
    optimize_battery_dispatch,
    reanchor_load_dispatch_profile,
)


def _profiles(*, weak_confidence: bool = False):
    start = datetime(2026, 12, 12, 0, 0, tzinfo=UTC)
    loads = []
    pv = []
    for index in range(96):
        timestamp = (start + timedelta(minutes=15 * index)).isoformat()
        # Midday PV surplus is followed by a high evening load.
        load_w = 500.0
        pv_w = 2500.0 if 40 <= index < 48 else 0.0
        if 72 <= index < 80:
            load_w = 2500.0
        loads.append(
            {
                "datetime": timestamp,
                "watts": load_w,
                "confidence_pct": 20.0 if weak_confidence else 85.0,
            }
        )
        pv.append({"datetime": timestamp, "watts": pv_w})
    return loads, pv


def _optimize(
    loads,
    pv,
    *,
    soc_age: float = 60,
    load_age: float = 300,
    pv_age: float = 300,
):
    return optimize_battery_dispatch(
        loads,
        pv,
        battery_soc_pct=50,
        battery_soc_age_seconds=soc_age,
        load_data_age_seconds=load_age,
        pv_forecast_age_seconds=pv_age,
        battery_capacity_kwh=4,
        max_charge_kw=4,
        max_discharge_kw=4,
        reserve_soc_pct=20,
        round_trip_efficiency_pct=90,
        import_price_eur_kwh=0.30,
        export_price_eur_kwh=0.08,
        variable_grid_fee_eur_kwh=0.04,
        battery_wear_cost_eur_kwh=0.05,
    )


def test_shadow_dispatch_shifts_pv_surplus_to_evening_load() -> None:
    loads, pv = _profiles()
    result = _optimize(loads, pv)

    assert result["status"] == "ready"
    assert result["horizon_hours"] == 24
    assert len(result["hourly_schedule"]) == 24
    assert len(result["quarter_hour_schedule"]) == 96
    assert result["quarter_hour_schedule"][0]["datetime"] == loads[0]["datetime"]
    assert result["battery_charge_energy_kwh"] > 0
    assert result["battery_discharge_energy_kwh"] > 0
    assert result["battery_soc_end_pct"] >= result["battery_soc_start_pct"] - 0.1
    assert (
        result["optimized_risk_adjusted_total_cost_eur"]
        <= result["baseline_risk_adjusted_cost_eur"]
    )
    assert result["estimated_risk_adjusted_savings_eur"] > 0
    assert "time-varying tariffs" in " ".join(result["model_limitations"])


def test_shadow_dispatch_refuses_unestablished_load_forecast() -> None:
    loads, pv = _profiles(weak_confidence=True)
    result = _optimize(loads, pv)

    assert result["status"] == "learning_warming_up"
    assert result["minimum_learning_confidence_pct"] == 20.0


def test_shadow_dispatch_requires_complete_aligned_profiles() -> None:
    loads, pv = _profiles()
    assert _optimize(loads[:-1], pv)["status"] == "insufficient_load_forecast"

    for point in pv:
        original = datetime.fromisoformat(point["datetime"])
        point["datetime"] = (original + timedelta(minutes=5)).isoformat()
    result = _optimize(loads, pv)
    assert result["status"] == "forecast_time_mismatch"


def test_shadow_dispatch_does_not_run_without_confirmed_battery_model() -> None:
    loads, pv = _profiles()
    result = optimize_battery_dispatch(
        loads,
        pv,
        battery_soc_pct=50,
        battery_soc_age_seconds=60,
        load_data_age_seconds=300,
        pv_forecast_age_seconds=300,
        battery_capacity_kwh=0,
        max_charge_kw=0,
        max_discharge_kw=0,
        reserve_soc_pct=20,
        round_trip_efficiency_pct=90,
        import_price_eur_kwh=0.30,
        export_price_eur_kwh=0.08,
    )
    assert result["status"] == "battery_capacity_not_configured"


def test_low_power_limits_are_represented_by_finer_state_bins() -> None:
    """Sub-kW battery limits must not round every quarter-hour action to zero."""
    loads, pv = _profiles()
    for index in range(32, 40):
        pv[index]["watts"] = 1000.0
    for index in range(72, 80):
        loads[index]["watts"] = 1500.0

    result = optimize_battery_dispatch(
        loads,
        pv,
        battery_soc_pct=50,
        battery_soc_age_seconds=60,
        load_data_age_seconds=300,
        pv_forecast_age_seconds=300,
        battery_capacity_kwh=4,
        max_charge_kw=0.5,
        max_discharge_kw=0.5,
        reserve_soc_pct=20,
        round_trip_efficiency_pct=90,
        import_price_eur_kwh=0.30,
        export_price_eur_kwh=0.08,
        variable_grid_fee_eur_kwh=0.04,
        battery_wear_cost_eur_kwh=0.05,
    )

    assert result["status"] == "ready"
    assert result["battery_charge_energy_kwh"] > 0
    assert result["battery_discharge_energy_kwh"] > 0


def test_shadow_dispatch_rejects_non_contiguous_forecast_timeline() -> None:
    loads, pv = _profiles()
    original = datetime.fromisoformat(loads[20]["datetime"])
    loads[20]["datetime"] = (original + timedelta(minutes=15)).isoformat()

    result = _optimize(loads, pv)

    assert result["status"] == "invalid_load_timeline"


def test_shadow_dispatch_reports_battery_resolution_limit_instead_of_zero_actions() -> None:
    loads, pv = _profiles()
    result = optimize_battery_dispatch(
        loads,
        pv,
        battery_soc_pct=50,
        battery_soc_age_seconds=60,
        load_data_age_seconds=300,
        pv_forecast_age_seconds=300,
        battery_capacity_kwh=100,
        max_charge_kw=0.1,
        max_discharge_kw=0.1,
        reserve_soc_pct=20,
        round_trip_efficiency_pct=90,
        import_price_eur_kwh=0.30,
        export_price_eur_kwh=0.08,
    )
    assert result["status"] == "battery_power_below_state_resolution"
    assert result["state_step_kwh"] > 0


def test_shadow_dispatch_rejects_stale_battery_state_of_charge() -> None:
    loads, pv = _profiles()
    result = _optimize(loads, pv, soc_age=MAX_DISPATCH_SOC_AGE_SECONDS + 1)
    assert result["status"] == "battery_soc_stale"


def test_shadow_dispatch_rejects_stale_pv_forecast() -> None:
    loads, pv = _profiles()
    result = _optimize(
        loads, pv, pv_age=MAX_DISPATCH_PV_FORECAST_AGE_SECONDS + 1
    )
    assert result["status"] == "pv_forecast_stale"


def test_shadow_dispatch_rejects_stale_household_load_training_data() -> None:
    loads, pv = _profiles()
    result = _optimize(
        loads, pv, load_age=MAX_DISPATCH_LOAD_SAMPLE_AGE_SECONDS + 1
    )
    assert result["status"] == "load_data_stale"



def test_cached_load_profile_reanchors_after_quarter_hour_boundary() -> None:
    now = datetime(2026, 12, 23, 20, 15, tzinfo=UTC)
    old_start = datetime(2026, 12, 23, 20, 0, tzinfo=UTC)
    cached = [
        {
            "datetime": (old_start + timedelta(minutes=15 * index)).isoformat(),
            "power_w": 800.0 + index,
            "confidence_pct": 85.0,
        }
        for index in range(120)
    ]

    aligned = reanchor_load_dispatch_profile(cached, now=now, slots=96)

    assert len(aligned) == 96
    assert aligned[0]["datetime"] == "2026-12-23T20:30:00+00:00"
    assert aligned[0]["watts"] == 802.0
    assert aligned[-1]["datetime"] == "2026-12-24T20:15:00+00:00"


def test_reanchor_does_not_invent_missing_load_slots() -> None:
    now = datetime(2026, 12, 23, 20, 14, tzinfo=UTC)
    start = datetime(2026, 12, 23, 20, 0, tzinfo=UTC)
    cached = [
        {
            "datetime": (start + timedelta(minutes=15 * index)).isoformat(),
            "power_w": 800.0,
            "confidence_pct": 85.0,
        }
        for index in range(120)
        if index != 2
    ]

    aligned = reanchor_load_dispatch_profile(cached, now=now, slots=96)

    # The first upcoming quarter-hour exists; the next one is missing and must
    # truncate the profile rather than shift a later value into the gap.
    assert len(aligned) == 1
    assert aligned[0]["datetime"] == "2026-12-23T20:15:00+00:00"



def test_reanchor_preserves_household_quantile_bands() -> None:
    now = datetime(2026, 12, 23, 20, 14, tzinfo=UTC)
    start = datetime(2026, 12, 23, 20, 0, tzinfo=UTC)
    cached = [
        {
            "datetime": (start + timedelta(minutes=15 * index)).isoformat(),
            "power_w": 800.0,
            "p10_w": 650.0,
            "p90_w": 1050.0,
            "confidence_pct": 85.0,
        }
        for index in range(120)
    ]
    aligned = reanchor_load_dispatch_profile(cached, now=now, slots=96)
    assert len(aligned) == 96
    assert aligned[0]["p10_w"] == 650.0
    assert aligned[0]["p90_w"] == 1050.0


def test_dispatch_uses_explicit_pv_p10_and_load_p90_in_risk_scenario() -> None:
    loads, pv = _profiles()
    for item in loads:
        item["p10_w"] = max(0.0, item["watts"] - 100.0)
        item["p90_w"] = item["watts"] + 250.0
    for item in pv:
        item["p10"] = max(0.0, item["watts"] - 500.0)
        item["p90"] = item["watts"] + 500.0
    result = _optimize(loads, pv)
    assert result["status"] == "ready"
    assert result["forecast_uncertainty_weight_pct"] == 25.0
    assert result["forecast_stress_is_probability"] is False
    assert result["load_p90_explicit_slots"] == 96
    assert result["load_p90_fallback_slots"] == 0
    assert result["pv_p10_explicit_slots"] == 96
    assert result["pv_p10_fallback_slots"] == 0
    assert result["optimized_stress_import_kwh"] > result["optimized_import_kwh"]
    assert result["optimized_stress_energy_cost_eur"] > result["optimized_energy_cost_eur"]
    assert result["estimated_risk_adjusted_savings_eur"] is not None
    assert len(result["hourly_schedule"]) == 24
    assert "stress_grid_import_kwh" in result["hourly_schedule"][0]


def test_dispatch_reports_explicit_fallbacks_when_quantiles_are_missing() -> None:
    loads, pv = _profiles()
    result = _optimize(loads, pv)
    assert result["status"] == "ready"
    assert result["load_p90_explicit_slots"] == 0
    assert result["load_p90_fallback_slots"] == 96
    assert result["pv_p10_explicit_slots"] == 0
    assert result["pv_p10_fallback_slots"] == 96
    assert result["stress_fallback_factors"] == {
        "load_p90_from_point_forecast": 1.10,
        "pv_p10_from_point_forecast": 0.85,
    }


def test_dispatch_rejects_inverted_or_non_numeric_forecast_quantiles() -> None:
    loads, pv = _profiles()
    loads[10]["p90_w"] = loads[10]["watts"] - 1
    assert _optimize(loads, pv)["status"] == "invalid_load_forecast_band"


def test_dispatch_rejects_invalid_forecast_uncertainty_weight() -> None:
    loads, pv = _profiles()
    base = {
        "battery_soc_pct": 50,
        "battery_soc_age_seconds": 60,
        "load_data_age_seconds": 300,
        "pv_forecast_age_seconds": 300,
        "battery_capacity_kwh": 4,
        "max_charge_kw": 4,
        "max_discharge_kw": 4,
        "reserve_soc_pct": 20,
        "round_trip_efficiency_pct": 90,
        "import_price_eur_kwh": 0.30,
        "export_price_eur_kwh": 0.08,
    }
    for weight in (True, -1, 100.1, float("nan")):
        result = optimize_battery_dispatch(
            loads, pv, **base, uncertainty_weight_pct=weight
        )
        assert result["status"] == "invalid_uncertainty_weight"


def test_dispatch_accepts_zero_and_full_uncertainty_weights() -> None:
    loads, pv = _profiles()
    base = {
        "battery_soc_pct": 50,
        "battery_soc_age_seconds": 60,
        "load_data_age_seconds": 300,
        "pv_forecast_age_seconds": 300,
        "battery_capacity_kwh": 4,
        "max_charge_kw": 4,
        "max_discharge_kw": 4,
        "reserve_soc_pct": 20,
        "round_trip_efficiency_pct": 90,
        "import_price_eur_kwh": 0.30,
        "export_price_eur_kwh": 0.08,
    }
    central = optimize_battery_dispatch(
        loads, pv, **base, uncertainty_weight_pct=0.0
    )
    stress = optimize_battery_dispatch(
        loads, pv, **base, uncertainty_weight_pct=100.0
    )
    assert central["status"] == "ready"
    assert stress["status"] == "ready"
    assert central["forecast_uncertainty_weight_pct"] == 0.0
    assert stress["forecast_uncertainty_weight_pct"] == 100.0



def test_grid_charge_guard_respects_point_and_stress_import_targets() -> None:
    from custom_components.home_energy_manager.hem_core.dispatch import (
        _grid_charge_fits_target,
    )

    assert _grid_charge_fits_target(2.0, 2.1, 9.0) is True
    assert _grid_charge_fits_target(2.30, 2.0, 9.0) is False
    assert _grid_charge_fits_target(2.0, 2.30, 9.0) is False
    assert _grid_charge_fits_target(2.30, 2.30, None) is True


def test_dispatch_reports_conservative_grid_target_and_peak_coverage() -> None:
    loads, pv = _profiles()
    result = optimize_battery_dispatch(
        loads,
        pv,
        battery_soc_pct=50,
        battery_soc_age_seconds=60,
        load_data_age_seconds=300,
        pv_forecast_age_seconds=300,
        battery_capacity_kwh=4,
        max_charge_kw=4,
        max_discharge_kw=4,
        reserve_soc_pct=20,
        round_trip_efficiency_pct=90,
        import_price_eur_kwh=0.30,
        export_price_eur_kwh=0.08,
        variable_grid_fee_eur_kwh=0.04,
        battery_wear_cost_eur_kwh=0.05,
        grid_import_target_kw=9.0,
    )
    assert result["status"] == "ready"
    assert result["grid_import_target_kw"] == 9.0
    assert result["grid_limit_status"] == "within_target"
    assert result["grid_limit_exceedance_slots"] == 0
    assert result["stress_grid_limit_exceedance_slots"] == 0


def test_dispatch_rejects_invalid_grid_import_target() -> None:
    loads, pv = _profiles()
    result = optimize_battery_dispatch(
        loads,
        pv,
        battery_soc_pct=50,
        battery_soc_age_seconds=60,
        load_data_age_seconds=300,
        pv_forecast_age_seconds=300,
        battery_capacity_kwh=4,
        max_charge_kw=4,
        max_discharge_kw=4,
        reserve_soc_pct=20,
        round_trip_efficiency_pct=90,
        import_price_eur_kwh=0.30,
        export_price_eur_kwh=0.08,
        grid_import_target_kw=0.0,
    )
    assert result["status"] == "invalid_grid_import_target"



def test_grid_target_blocks_profitable_grid_charging_during_high_import_slot() -> None:
    loads, pv = _profiles()
    for point in loads[:4]:
        point["watts"] = 8500.0

    shared = {
        "battery_soc_pct": 50,
        "battery_soc_age_seconds": 60,
        "load_data_age_seconds": 300,
        "pv_forecast_age_seconds": 300,
        "battery_capacity_kwh": 4,
        "max_charge_kw": 4,
        "max_discharge_kw": 4,
        "reserve_soc_pct": 20,
        "round_trip_efficiency_pct": 90,
        "import_price_eur_kwh": 0.10,
        "export_price_eur_kwh": 0.80,
        "variable_grid_fee_eur_kwh": 0.0,
        "battery_wear_cost_eur_kwh": 0.0,
    }
    unconstrained = optimize_battery_dispatch(loads, pv, **shared)
    constrained = optimize_battery_dispatch(
        loads, pv, **shared, grid_import_target_kw=9.0
    )

    assert unconstrained["status"] == "ready"
    assert constrained["status"] == "ready"
    assert (
        constrained["quarter_hour_schedule"][0]["battery_charge_power_w"]
        <= unconstrained["quarter_hour_schedule"][0]["battery_charge_power_w"]
    )
    assert constrained["quarter_hour_schedule"][0]["battery_charge_power_w"] == 0.0
