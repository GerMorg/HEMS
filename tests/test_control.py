from datetime import UTC, datetime, timedelta

from custom_components.home_energy_manager.hem_core.control import (
    plan_ev_baseline_recovery,
    plan_ev_charge,
    plan_ev_charge_with_phase_control,
    recommend_battery_discharge_limit,
)


def test_battery_discharge_limit_preserves_energy_during_forecast_deficit() -> None:
    plan = recommend_battery_discharge_limit(
        projected_quarter_import_kw=5.0,
        grid_limit_kw=10.0,
        safety_margin_pct=10.0,
        battery_soc_pct=25.0,
        pv_next_24h_kwh=10.0,
        load_next_24h_kwh=20.0,
        protect_soc_pct=30.0,
        saver_discharge_pct=20.0,
    )
    assert plan["status"] == "preserve_battery"
    assert plan["limit_pct"] == 20


def test_battery_discharge_limit_releases_power_for_grid_peak() -> None:
    plan = recommend_battery_discharge_limit(
        projected_quarter_import_kw=9.5,
        grid_limit_kw=10.0,
        safety_margin_pct=10.0,
        battery_soc_pct=25.0,
        pv_next_24h_kwh=10.0,
        load_next_24h_kwh=20.0,
        protect_soc_pct=30.0,
        saver_discharge_pct=20.0,
    )
    assert plan["status"] == "peak_support"
    assert plan["limit_pct"] == 100

def test_battery_discharge_peak_support_has_separate_release_threshold() -> None:
    held = recommend_battery_discharge_limit(
        projected_quarter_import_kw=8.7,
        grid_limit_kw=10.0,
        safety_margin_pct=10.0,
        battery_soc_pct=60.0,
        pv_next_24h_kwh=20.0,
        load_next_24h_kwh=15.0,
        protect_soc_pct=30.0,
        saver_discharge_pct=20.0,
        previous_status="peak_support",
        previous_limit_pct=100.0,
    )
    assert held["status"] == "peak_support"
    assert held["peak_release_threshold_kw"] == 8.5

    released = recommend_battery_discharge_limit(
        projected_quarter_import_kw=8.4,
        grid_limit_kw=10.0,
        safety_margin_pct=10.0,
        battery_soc_pct=60.0,
        pv_next_24h_kwh=20.0,
        load_next_24h_kwh=15.0,
        protect_soc_pct=30.0,
        saver_discharge_pct=20.0,
        previous_status="peak_support",
        previous_limit_pct=100.0,
    )
    assert released["status"] == "normal"


def test_battery_discharge_reserve_release_is_ramped_in_ten_point_steps() -> None:
    plan = recommend_battery_discharge_limit(
        projected_quarter_import_kw=5.0,
        grid_limit_kw=10.0,
        safety_margin_pct=10.0,
        battery_soc_pct=32.0,
        pv_next_24h_kwh=20.0,
        load_next_24h_kwh=15.0,
        protect_soc_pct=30.0,
        saver_discharge_pct=20.0,
        previous_status="preserve_battery",
        previous_limit_pct=25.0,
    )
    assert plan["status"] == "release_ramp"
    assert plan["limit_pct"] == 35


def _phase_plan_args(now: datetime, departure_hours: float, **overrides):
    args = {
        "connected": True,
        "required_energy_wh": 25_667.0,
        "departure_at": now + timedelta(hours=departure_hours),
        "now": now,
        "timezone_name": "Europe/Vienna",
        "projected_quarter_net_import_kw": 7.0,
        "current_ev_power_w": 0.0,
        "grid_limit_kw": 10.0,
        "safety_margin_pct": 10.0,
        "max_current_a": 16,
        "min_current_a": 6,
        "current_step_a": 1,
        "phases": 1,
        "schedule_lead_hours": 6.0,
        "priority_override": False,
    }
    args.update(overrides)
    return args


def test_ev_planner_requires_a_confident_hems_energy_shortfall() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge(
        connected=True,
        required_energy_wh=None,
        departure_at=now + timedelta(hours=8),
        now=now,
        timezone_name="Europe/Vienna",
        schedule_lead_hours=6.0,
        projected_quarter_net_import_kw=7.0,
        current_ev_power_w=0.0,
        grid_limit_kw=10.0,
        safety_margin_pct=10.0,
        max_current_a=16,
        min_current_a=6,
        current_step_a=1,
        phases=1,
    )
    assert plan["mode"] == "eco"
    assert "HEMS-owned EV energy shortfall" in plan["reason"]


def test_ev_prefers_pv_surplus_until_departure_window() -> None:
    now = datetime(2026, 12, 21, 20, 0, tzinfo=UTC)
    plan = plan_ev_charge(
        **_phase_plan_args(
            now,
            12.0,
            required_energy_wh=25_667.0,
            projected_quarter_net_import_kw=4.0,
        )
    )
    assert plan["mode"] == "eco"
    assert "grid top-up window has not started" in plan["reason"]


def test_ev_uses_next_trip_with_verified_grid_headroom() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge(
        **_phase_plan_args(now, 4.0, required_energy_wh=25_667.0)
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["current_a"] == 8
    assert plan["energy_wh"] == 25_667.0
    assert plan["stop_time_seconds"] == 10_800
    assert plan["deadline_feasible"] is False


def test_ev_does_not_schedule_grid_charging_without_minimum_headroom() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge(
        **_phase_plan_args(
            now,
            4.0,
            required_energy_wh=25_667.0,
            projected_quarter_net_import_kw=8.8,
        )
    )
    assert plan["mode"] == "eco"
    assert "below the wallbox minimum" in plan["reason"]


def test_ev_requires_fresh_quarter_hour_projection() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge(
        **_phase_plan_args(
            now, 4.0, required_energy_wh=25_667.0,
            projected_quarter_net_import_kw=None,
        )
    )
    assert plan["mode"] == "eco"
    assert "Fresh quarter-hour grid projection" in plan["reason"]


def test_ev_schedules_next_morning_across_midnight() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge(
        **_phase_plan_args(
            now,
            8.5,
            required_energy_wh=29_944.0,
            departure_at=datetime(2026, 12, 22, 6, 30, tzinfo=UTC),
            schedule_lead_hours=10.0,
            phases=3,
            projected_quarter_net_import_kw=4.0,
        )
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["crosses_midnight"] is True
    assert plan["stop_time_seconds"] == 27_000


def test_ev_uses_live_minimum_and_rounds_current_down() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge(
        **_phase_plan_args(
            now,
            4.0,
            required_energy_wh=8_500.0,
            projected_quarter_net_import_kw=7.5,
            max_current_a=16,
            min_current_a=6,
            current_step_a=2,
        )
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["current_a"] == 6
    assert plan["current_a"] % 2 == 0


def test_ev_stays_eco_when_safe_current_is_below_live_minimum() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge(
        **_phase_plan_args(
            now,
            4.0,
            required_energy_wh=8_500.0,
            projected_quarter_net_import_kw=8.0,
            min_current_a=10,
        )
    )
    assert plan["mode"] == "eco"
    assert "minimum of 10 A" in plan["reason"]


def test_ev_starts_earlier_when_energy_requirement_exceeds_lead_time() -> None:
    now = datetime(2026, 12, 21, 20, 0, tzinfo=UTC)
    plan = plan_ev_charge(
        **_phase_plan_args(
            now,
            10.0,
            required_energy_wh=59_889.0,
            projected_quarter_net_import_kw=4.0,
        )
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["estimated_charge_hours"] > 10


def test_ev_uses_default_charge_only_when_next_trip_deadline_is_infeasible() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=False,
        **_phase_plan_args(
            now,
            1.0,
            required_energy_wh=25_667.0,
            phases=3,
            priority_override=True,
            projected_quarter_net_import_kw=9.0,
        ),
    )
    assert plan["mode"] == "default_charge"
    assert plan["deadline_feasible"] is False


def test_manual_trip_uses_three_phases_only_when_one_phase_is_too_slow() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(
            now,
            4.0,
            required_energy_wh=25_667.0,
            priority_override=True,
            projected_quarter_net_import_kw=9.8,
        ),
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["phases"] == 3
    assert plan["current_a"] == 12
    assert plan["phase_mode"] == "2"
    assert plan["grid_limit_overridden"] is True


def test_small_manual_energy_shortfall_keeps_one_phase_at_minimum_current() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(
            now,
            4.0,
            required_energy_wh=4_000.0,
            priority_override=True,
            projected_quarter_net_import_kw=9.8,
        ),
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["phases"] == 1
    assert plan["current_a"] == 6


def test_manual_trip_stays_eco_until_calculated_charge_window() -> None:
    now = datetime(2026, 12, 21, 20, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(
            now,
            12.0,
            required_energy_wh=25_667.0,
            priority_override=True,
        ),
    )
    assert plan["mode"] == "eco"
    assert plan["phase_mode"] == "0"


def test_manual_trip_uses_supervised_fallback_in_final_fifteen_minutes() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(
            now,
            0.1,
            required_energy_wh=25_667.0,
            priority_override=True,
        ),
    )
    assert plan["mode"] == "default_charge"
    assert plan["deadline_feasible"] is False


def test_manual_trip_respects_live_hardware_current_ceiling_and_step() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(
            now,
            4.0,
            required_energy_wh=25_667.0,
            priority_override=True,
            max_current_a=13,
            current_step_a=2,
            projected_quarter_net_import_kw=9.8,
        ),
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["current_a"] == 12
    assert plan["current_a"] <= 13
    assert plan["current_a"] % 2 == 0


def test_phase_planner_prefers_one_phase_when_it_can_meet_deadline() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(
            now,
            8.0,
            required_energy_wh=25_667.0,
            projected_quarter_net_import_kw=4.0,
        ),
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["phases"] == 1
    assert plan["deadline_feasible"] is True


def test_phase_planner_uses_three_phases_only_when_needed() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(
            now,
            4.0,
            required_energy_wh=25_667.0,
            projected_quarter_net_import_kw=1.0,
        ),
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["phases"] == 3
    assert plan["deadline_feasible"] is True


def test_phase_planner_keeps_eco_if_neither_phase_plan_has_headroom() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(
            now,
            4.0,
            required_energy_wh=25_667.0,
            projected_quarter_net_import_kw=9.0,
        ),
    )
    assert plan["mode"] == "eco"


def test_baseline_recovery_uses_minimum_current_and_no_trip_stop_time() -> None:
    plan = plan_ev_baseline_recovery(
        connected=True,
        required_energy_wh=12_000,
        pv_forecast_next_hour_w=100,
        pv_forecast_age_seconds=300,
        pv_forecast_coverage_pct=100,
        household_load_forecast_p90_w=500,
        grid_export_power_w=0,
        grid_export_age_seconds=10,
        projected_quarter_net_import_kw=3.0,
        current_ev_power_w=0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        max_current_a=16,
        min_current_a=6,
        current_step_a=1,
        phases=3,
        phase_control_available=True,
    )
    assert plan["mode"] == "default_charge"
    assert plan["current_a"] == 6
    assert plan["phases"] == 1
    assert plan["phase_mode"] == "1"
    assert plan["energy_wh"] == 12_000
    assert plan["stop_time_seconds"] is None
    assert plan["priority_override"] is False


def test_baseline_recovery_keeps_pv_eco_when_surplus_is_expected() -> None:
    plan = plan_ev_baseline_recovery(
        connected=True,
        required_energy_wh=12_000,
        pv_forecast_next_hour_w=1_000,
        pv_forecast_age_seconds=300,
        pv_forecast_coverage_pct=100,
        household_load_forecast_p90_w=500,
        grid_export_power_w=0,
        grid_export_age_seconds=10,
        projected_quarter_net_import_kw=3.0,
        current_ev_power_w=0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        max_current_a=16,
        min_current_a=6,
        current_step_a=1,
        phases=3,
        phase_control_available=True,
    )
    assert plan["mode"] == "eco"
    assert "forecast indicates" in plan["reason"]


def test_baseline_recovery_waits_when_grid_headroom_is_below_minimum() -> None:
    plan = plan_ev_baseline_recovery(
        connected=True,
        required_energy_wh=12_000,
        pv_forecast_next_hour_w=100,
        pv_forecast_age_seconds=300,
        pv_forecast_coverage_pct=100,
        household_load_forecast_p90_w=500,
        grid_export_power_w=0,
        grid_export_age_seconds=10,
        projected_quarter_net_import_kw=9.0,
        current_ev_power_w=0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        max_current_a=16,
        min_current_a=6,
        current_step_a=1,
        phases=1,
        phase_control_available=True,
    )
    assert plan["mode"] == "eco"
    assert "below the wallbox minimum" in plan["reason"]


def test_baseline_recovery_fails_closed_on_stale_pv_or_grid_export() -> None:
    base = {
        "connected": True,
        "required_energy_wh": 12_000,
        "pv_forecast_next_hour_w": 100,
        "pv_forecast_age_seconds": 300,
        "pv_forecast_coverage_pct": 100,
        "household_load_forecast_p90_w": 500,
        "grid_export_power_w": 0,
        "grid_export_age_seconds": 10,
        "projected_quarter_net_import_kw": 3.0,
        "current_ev_power_w": 0,
        "grid_limit_kw": 10,
        "safety_margin_pct": 10,
        "max_current_a": 16,
        "min_current_a": 6,
        "current_step_a": 1,
        "phases": 1,
        "phase_control_available": True,
    }
    stale_forecast = plan_ev_baseline_recovery(
        **{**base, "pv_forecast_age_seconds": 7 * 60 * 60}
    )
    stale_export = plan_ev_baseline_recovery(
        **{**base, "grid_export_age_seconds": 180}
    )
    assert stale_forecast["mode"] == "eco"
    assert stale_export["mode"] == "eco"
    assert stale_forecast["planning_status"] == "baseline_recovery_invalid_telemetry"
    assert stale_export["planning_status"] == "baseline_recovery_invalid_telemetry"


def test_automatic_trip_never_falls_back_to_default_when_deadline_is_infeasible() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=False,
        **_phase_plan_args(
            now,
            0.1,
            required_energy_wh=25_667.0,
            phases=3,
            priority_override=False,
            projected_quarter_net_import_kw=4.0,
        ),
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["deadline_feasible"] is False
    assert plan["deadline_at_risk"] is True


def test_automatic_trip_with_phase_control_never_uses_default_fallback() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(
            now,
            0.1,
            required_energy_wh=25_667.0,
            priority_override=False,
            projected_quarter_net_import_kw=4.0,
        ),
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["deadline_feasible"] is False
    assert plan["deadline_at_risk"] is True


def test_phase_planner_retains_previously_selected_feasible_phase() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        preferred_phases=3,
        **_phase_plan_args(
            now,
            6.0,
            required_energy_wh=12_000.0,
            projected_quarter_net_import_kw=3.0,
        ),
    )
    assert plan["mode"] == "automatic_stop"
    assert plan["deadline_feasible"] is True
    assert plan["phases"] == 3
    assert plan["phase_mode"] == "2"


def test_manual_trip_keeps_explicit_default_fallback_for_true_emergency() -> None:
    now = datetime(2026, 12, 21, 22, 0, tzinfo=UTC)
    plan = plan_ev_charge_with_phase_control(
        phase_control_available=False,
        **_phase_plan_args(
            now,
            0.1,
            required_energy_wh=25_667.0,
            phases=3,
            priority_override=True,
            projected_quarter_net_import_kw=4.0,
        ),
    )
    assert plan["mode"] == "default_charge"
    assert plan["deadline_feasible"] is False
