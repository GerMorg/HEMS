from datetime import UTC, datetime

import pytest

from custom_components.home_energy_manager.hem_core.energy import (
    average_power_kw,
    derive_house_load_power_w,
    import_power_w,
    monthly_peak_kw,
    positive_power_w,
    quarter_hour_start,
    shadow_peak_recommendation,
    to_kwh,
    to_percent,
    to_watts,
)


def test_power_unit_conversion() -> None:
    assert to_watts(2.5, "kW") == 2500
    assert to_watts(1200, "W") == 1200
    assert to_watts(None, "W") is None


def test_state_of_charge_normalization() -> None:
    assert to_percent(0.75, "1") == 75
    assert to_percent(75, "%") == 75
    assert to_percent(130, "%") is None
    assert to_percent(-2, "%") is None
    assert to_percent(None, "%") is None


def test_energy_unit_conversion() -> None:
    assert to_kwh(1500, "Wh") == 1.5
    assert to_kwh(2.5, "kWh") == 2.5
    assert to_kwh(2, "W") is None


def test_configured_power_direction_normalization() -> None:
    assert positive_power_w(-3200, -1) == 3200
    assert positive_power_w(3200, 1) == 3200
    assert positive_power_w(-3200, 1) == 0


def test_import_sign_conventions() -> None:
    assert import_power_w(4000, 1) == 4000
    assert import_power_w(-4000, -1) == 4000
    assert import_power_w(-4000, 1) == 0
    with pytest.raises(ValueError):
        import_power_w(100, 0)


def test_house_load_is_derived_from_inverter_and_separate_grid_flows() -> None:
    assert (
        derive_house_load_power_w(
            inverter_power_w=4200,
            grid_import_power_w=1800,
            grid_export_power_w=300,
        )
        == 5700
    )


def test_house_load_battery_adjustment_handles_charge_and_discharge() -> None:
    assert (
        derive_house_load_power_w(
            inverter_power_w=4200,
            grid_import_power_w=1800,
            grid_export_power_w=300,
            battery_power_w=700,
            include_battery_flow=True,
        )
        == 5000
    )
    assert (
        derive_house_load_power_w(
            inverter_power_w=4200,
            grid_import_power_w=1800,
            grid_export_power_w=300,
            battery_power_w=-500,
            include_battery_flow=True,
        )
        == 6200
    )


def test_house_load_does_not_assume_missing_inputs_are_zero() -> None:
    assert (
        derive_house_load_power_w(
            inverter_power_w=4200,
            grid_import_power_w=None,
            grid_export_power_w=300,
        )
        is None
    )
    assert (
        derive_house_load_power_w(
            inverter_power_w=4200,
            grid_import_power_w=0,
            grid_export_power_w=5000,
        )
        is None
    )


def test_quarter_hour_bucket_is_utc_aligned() -> None:
    stamp = datetime(2026, 12, 11, 12, 14, 59, tzinfo=UTC)
    assert quarter_hour_start(stamp) == int(
        datetime(2026, 12, 11, 12, 0, tzinfo=UTC).timestamp()
    )


def test_average_power_requires_samples() -> None:
    assert average_power_kw(900, 3) == 0.3
    assert average_power_kw(900, 0) is None


def test_monthly_peak_uses_only_requested_month() -> None:
    intervals = [
        {
            "month_key": "2026-12",
            "average_import_kw": 8.2,
            "sample_count": 45,
            "aggregation_method": "time_weighted_v1",
        },
        {
            "month_key": "2026-12",
            "average_import_kw": 9.1,
            "sample_count": 60,
            "aggregation_method": "time_weighted_v1",
        },
        {
            "month_key": "2026-11",
            "average_import_kw": 12.0,
            "sample_count": 60,
            "aggregation_method": "time_weighted_v1",
        },
        {
            "month_key": "2026-12",
            "average_import_kw": 99.0,
            "sample_count": 60,
            "aggregation_method": "sample_mean_legacy",
        },
    ]
    assert monthly_peak_kw(intervals, "2026-12") == 9.1


def test_shadow_mode_suggests_ev_reduction_inside_margin() -> None:
    result = shadow_peak_recommendation(
        grid_import_power_w=9300,
        ev_charging_power_w=7000,
        grid_limit_kw=10,
        safety_margin_pct=10,
    )
    assert result["action"] == "reduce_ev_candidate"


def test_shadow_mode_never_treats_missing_meter_as_zero() -> None:
    result = shadow_peak_recommendation(
        grid_import_power_w=None,
        ev_charging_power_w=5000,
        grid_limit_kw=10,
    )
    assert result["action"] == "insufficient_data"


def test_battery_support_requires_confirmed_backup_reserve() -> None:
    result = shadow_peak_recommendation(
        grid_import_power_w=10500,
        ev_charging_power_w=0,
        grid_limit_kw=10,
        battery_soc_pct=90,
    )
    assert result["action"] == "battery_support_review"



def test_peak_shaving_uses_projected_quarter_hour_mean_over_instantaneous_power() -> None:
    result = shadow_peak_recommendation(
        grid_import_power_w=4000,
        ev_charging_power_w=5000,
        grid_limit_kw=10,
        safety_margin_pct=10,
        projected_quarter_import_kw=9.6,
    )
    assert result["action"] == "reduce_ev_candidate"
    assert result["headroom_kw"] == 0.4


def test_monthly_peak_ignores_legacy_unweighted_intervals() -> None:
    assert monthly_peak_kw(
        [
            {
                "month_key": "2026-12",
                "average_import_kw": 12.0,
                "sample_count": 60,
                "aggregation_method": "sample_mean_legacy",
            }
        ],
        "2026-12",
    ) is None
