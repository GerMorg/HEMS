from datetime import UTC, datetime, timedelta

from custom_components.home_energy_manager.hem_core.control import (
    plan_ev_charge,
    plan_ev_charge_with_phase_control,
    recommend_battery_discharge_limit,
)


def test_fronius_limits_normal_discharge_when_battery_must_be_preserved() -> None:
    result = recommend_battery_discharge_limit(
        projected_quarter_import_kw=4.0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        battery_soc_pct=40,
        pv_next_24h_kwh=2,
        load_next_24h_kwh=12,
        protect_soc_pct=55,
        saver_discharge_pct=25,
    )
    assert result["status"] == "preserve_battery"
    assert result["limit_pct"] == 25


def test_fronius_releases_discharge_limit_for_a_quarter_hour_peak() -> None:
    result = recommend_battery_discharge_limit(
        projected_quarter_import_kw=9.2,
        grid_limit_kw=10,
        safety_margin_pct=10,
        battery_soc_pct=35,
        pv_next_24h_kwh=1,
        load_next_24h_kwh=15,
        protect_soc_pct=55,
        saver_discharge_pct=25,
    )
    assert result["status"] == "peak_support"
    assert result["limit_pct"] == 100


def test_fronius_requires_complete_forecast_and_soc_inputs() -> None:
    result = recommend_battery_discharge_limit(
        projected_quarter_import_kw=5,
        grid_limit_kw=10,
        safety_margin_pct=10,
        battery_soc_pct=50,
        pv_next_24h_kwh=None,
        load_next_24h_kwh=10,
        protect_soc_pct=55,
        saver_discharge_pct=25,
    )
    assert result["status"] == "insufficient_data"
    assert result["limit_pct"] is None


def test_ev_prefers_pv_surplus_until_the_departure_window() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    result = plan_ev_charge(
        connected=True,
        ev_soc_pct=50,
        target_soc_pct=80,
        departure_at=now + timedelta(hours=8),
        now=now,
        timezone_name="UTC",
        battery_capacity_kwh=77,
        projected_quarter_net_import_kw=3,
        current_ev_power_w=0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        max_current_a=16,
        phases=3,
        schedule_lead_hours=6,
    )
    assert result["mode"] == "eco"


def test_ev_uses_goe_automatic_stop_only_with_verified_grid_headroom() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    result = plan_ev_charge(
        connected=True,
        ev_soc_pct=50,
        target_soc_pct=80,
        departure_at=now + timedelta(hours=4),
        now=now,
        timezone_name="UTC",
        battery_capacity_kwh=77,
        projected_quarter_net_import_kw=7,
        current_ev_power_w=0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        max_current_a=16,
        phases=1,
        schedule_lead_hours=6,
    )
    assert result["mode"] == "automatic_stop"
    assert result["energy_wh"] == 25667
    assert result["current_a"] == 8
    assert result["stop_time_seconds"] == 11 * 3600


def test_ev_does_not_start_scheduled_grid_charging_without_headroom() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    result = plan_ev_charge(
        connected=True,
        ev_soc_pct=50,
        target_soc_pct=80,
        departure_at=now + timedelta(hours=4),
        now=now,
        timezone_name="UTC",
        battery_capacity_kwh=77,
        projected_quarter_net_import_kw=8.8,
        current_ev_power_w=0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        max_current_a=16,
        phases=3,
        schedule_lead_hours=6,
    )
    assert result["mode"] == "eco"
    assert "headroom" in result["reason"]


def test_ev_requires_fresh_quarter_hour_projection_for_scheduled_charge() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    result = plan_ev_charge(
        connected=True,
        ev_soc_pct=50,
        target_soc_pct=80,
        departure_at=now + timedelta(hours=4),
        now=now,
        timezone_name="UTC",
        battery_capacity_kwh=77,
        projected_quarter_net_import_kw=None,
        current_ev_power_w=0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        max_current_a=16,
        phases=1,
        schedule_lead_hours=6,
    )
    assert result["mode"] == "eco"
    assert "Fresh" in result["reason"]


def test_solar_overflow_plan_only_uses_energy_above_reserve() -> None:
    from custom_components.home_energy_manager.hem_core.control import (
        plan_solar_overflow_absorption,
    )

    start = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
    pv_profile = [
        {
            "datetime": (start + timedelta(minutes=15 * index)).isoformat(),
            "watts": 5000,
            "p10": 4000,
        }
        for index in range(96)
    ]
    load_profile = [
        {
            "datetime": (start + timedelta(minutes=15 * index)).isoformat(),
            "watts": 500,
            "p90_w": 600,
        }
        for index in range(96)
    ]

    result = plan_solar_overflow_absorption(
        pv_profile=pv_profile,
        load_profile=load_profile,
        battery_soc_pct=90,
        battery_capacity_kwh=10,
        battery_reserve_soc_pct=55,
        ev_soc_pct=40,
        ev_battery_capacity_kwh=77,
        ev_charging_efficiency_pct=90,
        ev_max_target_soc_pct=90,
    )

    assert result["status"] == "shift_available"
    assert result["shift_kwh"] <= 3.5
    expected_soc_increase = result["shift_kwh"] * 0.9 / 77 * 100
    assert result["target_soc_pct"] == round(40 + expected_soc_increase, 1)
    assert result["deadline_at"] == start.isoformat()


def test_solar_overflow_plan_refuses_to_cross_the_battery_protection_reserve() -> None:
    from custom_components.home_energy_manager.hem_core.control import (
        plan_solar_overflow_absorption,
    )

    start = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
    pv_profile = [
        {
            "datetime": (start + timedelta(minutes=15 * index)).isoformat(),
            "watts": 5000,
            "p10": 4000,
        }
        for index in range(96)
    ]
    load_profile = [
        {
            "datetime": (start + timedelta(minutes=15 * index)).isoformat(),
            "watts": 500,
            "p90_w": 600,
        }
        for index in range(96)
    ]
    result = plan_solar_overflow_absorption(
        pv_profile=pv_profile,
        load_profile=load_profile,
        battery_soc_pct=50,
        battery_capacity_kwh=10,
        battery_reserve_soc_pct=55,
        ev_soc_pct=40,
        ev_battery_capacity_kwh=77,
    )
    assert result["status"] == "no_flexible_capacity"
    assert result["shift_kwh"] == 0



def test_ev_schedules_a_next_morning_departure_before_midnight() -> None:
    now = datetime(2026, 12, 18, 22, 0, tzinfo=UTC)
    result = plan_ev_charge(
        connected=True,
        ev_soc_pct=45,
        target_soc_pct=80,
        departure_at=now + timedelta(hours=9, minutes=30),
        now=now,
        timezone_name="UTC",
        battery_capacity_kwh=77,
        projected_quarter_net_import_kw=3,
        current_ev_power_w=0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        max_current_a=16,
        min_current_a=6,
        current_step_a=1,
        phases=3,
        schedule_lead_hours=10,
    )
    assert result["mode"] == "automatic_stop"
    assert result["crosses_midnight"] is True
    assert result["stop_time_seconds"] == 7 * 3600 + 30 * 60


def test_ev_uses_live_minimum_and_rounds_current_down_to_supported_step() -> None:
    now = datetime(2026, 12, 18, 22, 0, tzinfo=UTC)
    result = plan_ev_charge(
        connected=True,
        ev_soc_pct=70,
        target_soc_pct=80,
        departure_at=now + timedelta(hours=4),
        now=now,
        timezone_name="UTC",
        battery_capacity_kwh=77,
        projected_quarter_net_import_kw=7.5,
        current_ev_power_w=0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        max_current_a=16,
        min_current_a=6,
        current_step_a=2,
        phases=1,
        schedule_lead_hours=6,
    )
    assert result["mode"] == "automatic_stop"
    assert result["current_a"] == 6
    assert result["current_step_a"] == 2


def test_ev_stays_in_eco_when_grid_headroom_is_below_live_wallbox_minimum() -> None:
    now = datetime(2026, 12, 18, 22, 0, tzinfo=UTC)
    result = plan_ev_charge(
        connected=True,
        ev_soc_pct=70,
        target_soc_pct=80,
        departure_at=now + timedelta(hours=4),
        now=now,
        timezone_name="UTC",
        battery_capacity_kwh=77,
        projected_quarter_net_import_kw=8,
        current_ev_power_w=0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        max_current_a=16,
        min_current_a=10,
        current_step_a=1,
        phases=3,
        schedule_lead_hours=6,
    )
    assert result["mode"] == "eco"
    assert "minimum of 10 A" in result["reason"]


def test_ev_starts_earlier_when_required_energy_needs_more_time_than_lead_setting() -> None:
    now = datetime(2026, 12, 18, 21, 0, tzinfo=UTC)
    result = plan_ev_charge(
        connected=True,
        ev_soc_pct=20,
        target_soc_pct=90,
        departure_at=now + timedelta(hours=10),
        now=now,
        timezone_name="UTC",
        battery_capacity_kwh=77,
        projected_quarter_net_import_kw=7,
        current_ev_power_w=0,
        grid_limit_kw=10,
        safety_margin_pct=10,
        max_current_a=16,
        min_current_a=6,
        current_step_a=1,
        phases=1,
        schedule_lead_hours=2,
    )
    assert result["mode"] == "automatic_stop"
    assert result["estimated_charge_hours"] > 10
    assert result["deadline_feasible"] is False


def test_ev_uses_default_charge_when_next_trip_deadline_is_infeasible() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    result = plan_ev_charge_with_phase_control(
        phase_control_available=False,
        **_phase_plan_args(now, 1),
    )
    assert result["mode"] == "default_charge"
    assert result["deadline_feasible"] is False
    assert result["phase_mode"] is None
    assert "Default/Basic" in result["reason"]
    assert result["current_a"] <= result["maximum_current_a"]


def test_ev_uses_three_phase_default_charge_for_urgent_best_effort() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(now, 1),
    )
    assert result["mode"] == "default_charge"
    assert result["deadline_feasible"] is False
    assert result["phases"] == 3
    assert result["phase_mode"] == "2"
    assert result["current_a"] == result["safe_current_limit_a"]


def test_manual_trip_uses_three_phase_only_when_one_phase_is_too_slow() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    args = _phase_plan_args(now, 4)
    args["projected_quarter_net_import_kw"] = 9.8

    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        priority_override=True,
        **args,
    )

    assert result["mode"] == "automatic_stop"
    assert result["priority_override"] is True
    assert result["grid_limit_overridden"] is True
    assert result["current_a"] == 12
    assert result["maximum_current_a"] == 16
    assert result["phases"] == 3
    assert result["phase_mode"] == "2"
    assert result["deadline_feasible"] is True


def test_manual_trip_uses_supervised_fallback_inside_final_fifteen_minutes() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        priority_override=True,
        **_phase_plan_args(now, 0.1),
    )

    assert result["mode"] == "default_charge"
    assert result["deadline_feasible"] is False
    assert result["phases"] == 3


def test_manual_trip_uses_only_a_supported_current_step_at_hardware_ceiling() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    args = _phase_plan_args(now, 1)
    args["max_current_a"] = 13
    args["current_step_a"] = 2

    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        priority_override=True,
        **args,
    )

    assert result["mode"] == "default_charge"
    assert result["phases"] == 3
    assert result["current_a"] == 12
    assert result["maximum_current_a"] == 12
    assert result["current_step_a"] == 2


def test_manual_trip_uses_single_phase_minimum_current_for_small_energy_target() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    args = _phase_plan_args(now, 6)
    args["target_soc_pct"] = 56

    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        priority_override=True,
        **args,
    )

    assert result["mode"] == "automatic_stop"
    assert result["phases"] == 1
    assert result["phase_mode"] == "1"
    assert result["current_a"] == 6
    assert result["deadline_feasible"] is True


def test_manual_trip_keeps_pv_eco_until_calculated_charge_window() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    args = _phase_plan_args(now, 12)

    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        priority_override=True,
        **args,
    )

    assert result["mode"] == "eco"
    assert result["priority_override"] is True
    assert result["grid_limit_overridden"] is False
    assert result["phase_mode"] == "0"
    assert result["deadline_feasible"] is True


def test_manual_trip_priority_keeps_pv_eco_before_the_full_power_window() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        priority_override=True,
        **_phase_plan_args(now, 12),
    )

    assert result["mode"] == "eco"
    assert result["priority_override"] is True
    assert result["grid_limit_overridden"] is False
    assert result["phase_mode"] == "0"


def test_manual_trip_priority_respects_hardware_cap_when_grid_limit_is_exceeded() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    args = _phase_plan_args(now, 4)
    args["max_current_a"] = 13
    args["projected_quarter_net_import_kw"] = 9.8

    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        priority_override=True,
        **args,
    )

    assert result["mode"] == "automatic_stop"
    assert result["current_a"] == 12
    assert result["maximum_current_a"] == 13
    assert result["grid_limit_overridden"] is True


def test_ev_current_ceiling_respects_grid_limit_and_safety_margin() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    args = _phase_plan_args(now, 4)
    args["projected_quarter_net_import_kw"] = 0.0
    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **args,
    )
    assert result["current_a"] == 13
    assert result["available_current_a"] == 13
    assert result["safe_grid_import_limit_w"] == 9000
    assert result["current_a"] * 230 * result["phases"] <= 9000


def test_number_setpoint_is_clamped_and_quantized_to_the_live_step() -> None:
    from custom_components.home_energy_manager.hem_core.control import (
        normalize_number_setpoint,
    )

    assert normalize_number_setpoint(9, 6, 16, 2, round_down=True) == 8
    assert normalize_number_setpoint(9, 6, 16, 2) == 10
    assert normalize_number_setpoint(9, 6, 16, 2, round_up=True) == 10
    assert normalize_number_setpoint(15, 1, 15, 3, round_up=True) is None
    assert normalize_number_setpoint(14, 1, 16, 3, round_up=True) == 16
    assert normalize_number_setpoint(9, 6, 16, 2, round_down=True, round_up=True) is None
    assert normalize_number_setpoint(99, 6, 16, 2) == 16
    assert normalize_number_setpoint(7, 6, 16, 0) is None


def _phase_plan_args(now: datetime, departure_hours: int) -> dict:
    return {
        "connected": True,
        "ev_soc_pct": 50,
        "target_soc_pct": 80,
        "departure_at": now + timedelta(hours=departure_hours),
        "now": now,
        "timezone_name": "UTC",
        "battery_capacity_kwh": 77,
        "projected_quarter_net_import_kw": 1.0,
        "current_ev_power_w": 0,
        "grid_limit_kw": 10,
        "safety_margin_pct": 10,
        "max_current_a": 16,
        "phases": 3,
        "schedule_lead_hours": 6,
        "min_current_a": 6,
        "current_step_a": 1,
    }


def test_ev_phase_planner_prefers_single_phase_when_deadline_is_feasible() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(now, 8),
    )
    assert result["mode"] == "automatic_stop"
    assert result["deadline_feasible"] is True
    assert result["phases"] == 1
    assert result["phase_mode"] == "1"


def test_ev_phase_planner_uses_three_phases_when_single_phase_is_too_slow() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(now, 4),
    )
    assert result["mode"] == "automatic_stop"
    assert result["deadline_feasible"] is True
    assert result["phases"] == 3
    assert result["phase_mode"] == "2"


def test_ev_phase_planner_keeps_pv_eco_in_automatic_phase_mode_until_needed() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **_phase_plan_args(now, 20),
    )
    assert result["mode"] == "eco"
    assert result["phase_mode"] == "0"


def test_ev_phase_planner_does_not_force_three_phases_without_minimum_headroom() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    args = _phase_plan_args(now, 4)
    args["projected_quarter_net_import_kw"] = 7.0
    result = plan_ev_charge_with_phase_control(
        phase_control_available=True,
        **args,
    )
    assert result["mode"] == "default_charge"
    assert result["deadline_feasible"] is False
    assert result["phases"] == 1
    assert result["phase_mode"] == "1"
    assert result["current_a"] <= result["safe_current_limit_a"]


def test_ev_phase_planner_keeps_fixed_phase_fallback_without_psm_mapping() -> None:
    now = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
    args = _phase_plan_args(now, 4)
    result = plan_ev_charge_with_phase_control(
        phase_control_available=False,
        **args,
    )
    assert result["phases"] == 3
    assert result["phase_mode"] is None

