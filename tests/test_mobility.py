from datetime import UTC, datetime, timedelta

import pytest

from custom_components.home_energy_manager.hem_core.mobility import (
    infer_next_trip_plan,
    manual_trip_target_soc,
    required_charge_energy_wh,
    stop_time_seconds,
)


def test_mobility_learner_recognizes_weekday_departure_and_trip_energy() -> None:
    samples = []
    first_day = datetime(2026, 12, 14, 6, 55, tzinfo=UTC)
    for day in range(4):
        base = first_day + timedelta(days=day)
        samples.extend(
            [
                {
                    "timestamp": base.isoformat(),
                    "ev_connected": True,
                    "ev_soc_pct": 80,
                    "ev_soc_updated_at": base.isoformat(),
                },
                {
                    "timestamp": (base + timedelta(minutes=5)).isoformat(),
                    "ev_connected": False,
                    "ev_soc_pct": 80,
                    "ev_soc_updated_at": base.isoformat(),
                },
                {
                    "timestamp": (base + timedelta(hours=10, minutes=5)).isoformat(),
                    "ev_connected": True,
                    "ev_soc_pct": 80,
                    "ev_soc_updated_at": (base + timedelta(minutes=5)).isoformat(),
                },
                {
                    "timestamp": (base + timedelta(hours=10, minutes=20)).isoformat(),
                    "ev_connected": True,
                    "ev_soc_pct": 65,
                    "ev_soc_updated_at": (base + timedelta(hours=10, minutes=20)).isoformat(),
                },
            ]
        )

    plan = infer_next_trip_plan(
        samples,
        now=datetime(2026, 12, 18, 17, 30, tzinfo=UTC),
        timezone_name="UTC",
        buffer_pct=5,
    )

    assert plan["status"] == "learned"
    assert plan["departure_at"] == "2026-12-21T07:00:00+00:00"
    assert plan["target_soc_delta_pct"] == 15
    assert plan["departure_support"] == 4
    assert plan["completed_trip_support"] == 4


def test_mobility_learner_does_not_invent_trip_when_history_is_sparse() -> None:
    samples = [
        {
            "timestamp": "2026-12-17T06:55:00+00:00",
            "ev_connected": True,
            "ev_soc_pct": 80,
        },
        {
            "timestamp": "2026-12-17T07:00:00+00:00",
            "ev_connected": False,
            "ev_soc_pct": 80,
        },
    ]
    plan = infer_next_trip_plan(
        samples,
        now=datetime(2026, 12, 18, 6, 0, tzinfo=UTC),
        timezone_name="UTC",
    )
    assert plan["status"] == "warming_up"
    assert plan["target_soc_pct"] is None


def test_mobility_learner_ignores_cached_legacy_soc_after_reconnect() -> None:
    base = datetime(2026, 12, 14, 6, 55, tzinfo=UTC)
    samples = []
    for day in range(4):
        departure = base + timedelta(days=day)
        samples.extend(
            [
                {
                    "timestamp": departure.isoformat(),
                    "ev_connected": True,
                    "ev_soc_pct": 80,
                    "ev_soc_updated_at": departure.isoformat(),
                },
                {
                    "timestamp": (departure + timedelta(minutes=5)).isoformat(),
                    "ev_connected": False,
                    "ev_soc_pct": 80,
                    "ev_soc_updated_at": departure.isoformat(),
                },
                {
                    "timestamp": (departure + timedelta(hours=10)).isoformat(),
                    "ev_connected": True,
                    "ev_soc_pct": 65,
                },
                {
                    "timestamp": (departure + timedelta(hours=10, minutes=5)).isoformat(),
                    "ev_connected": True,
                    "ev_soc_pct": 65,
                },
            ]
        )

    plan = infer_next_trip_plan(
        samples,
        now=datetime(2026, 12, 18, 17, 30, tzinfo=UTC),
        timezone_name="UTC",
    )

    assert plan["status"] == "warming_up"
    assert plan["departure_support"] == 4
    assert plan["completed_trip_support"] == 0


def test_mobility_learner_counts_one_completed_trip_before_learning_threshold() -> None:
    departure = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    samples = [
        {"timestamp": departure.isoformat(), "ev_connected": True, "ev_soc_pct": 82,
         "ev_soc_updated_at": departure.isoformat()},
        {"timestamp": (departure + timedelta(minutes=5)).isoformat(), "ev_connected": False,
         "ev_soc_pct": 82, "ev_soc_updated_at": departure.isoformat()},
        {"timestamp": (departure + timedelta(hours=8)).isoformat(), "ev_connected": True,
         "ev_soc_pct": 66, "ev_soc_updated_at": (departure + timedelta(hours=8)).isoformat()},
    ]
    plan = infer_next_trip_plan(
        samples, now=departure + timedelta(hours=9), timezone_name="UTC"
    )
    assert plan["status"] == "warming_up"
    assert plan["departure_support"] == 1
    assert plan["completed_trip_support"] == 1
    assert plan["departure_soc_support_count"] == 1
    assert plan["reconnect_transition_count"] == 1
    assert plan["post_reconnect_soc_report_count"] == 1
    assert plan["pending_return_soc_count"] == 0


def test_mobility_learner_exposes_pending_return_when_soc_is_still_cached() -> None:
    departure = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    reconnect = departure + timedelta(hours=8)
    samples = [
        {"timestamp": departure.isoformat(), "ev_connected": True, "ev_soc_pct": 82,
         "ev_soc_updated_at": departure.isoformat()},
        {"timestamp": (departure + timedelta(minutes=5)).isoformat(), "ev_connected": False,
         "ev_soc_pct": 82, "ev_soc_updated_at": departure.isoformat()},
        {"timestamp": reconnect.isoformat(), "ev_connected": True, "ev_soc_pct": 82,
         "ev_soc_updated_at": departure.isoformat()},
        {"timestamp": (reconnect + timedelta(minutes=5)).isoformat(), "ev_connected": True,
         "ev_soc_pct": 82, "ev_soc_updated_at": departure.isoformat()},
    ]
    plan = infer_next_trip_plan(
        samples, now=reconnect + timedelta(hours=1), timezone_name="UTC"
    )
    assert plan["completed_trip_support"] == 0
    assert plan["reconnect_transition_count"] == 1
    assert plan["post_reconnect_soc_report_count"] == 0
    assert plan["pending_return_soc_count"] == 1


def test_mobility_learner_rejects_future_soc_report_timestamp() -> None:
    departure = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    samples = [
        {"timestamp": departure.isoformat(), "ev_connected": True, "ev_soc_pct": 82,
         "ev_soc_updated_at": (departure + timedelta(minutes=5)).isoformat()},
        {"timestamp": (departure + timedelta(minutes=5)).isoformat(), "ev_connected": False,
         "ev_soc_pct": 82, "ev_soc_updated_at": (departure + timedelta(minutes=5)).isoformat()},
        {"timestamp": (departure + timedelta(hours=8)).isoformat(), "ev_connected": True,
         "ev_soc_pct": 66,
         "ev_soc_updated_at": (departure + timedelta(hours=8, minutes=5)).isoformat()},
    ]
    plan = infer_next_trip_plan(
        samples, now=departure + timedelta(hours=9), timezone_name="UTC"
    )
    assert plan["completed_trip_support"] == 0
    assert plan["departure_soc_support_count"] == 1
    assert plan["post_reconnect_soc_report_count"] == 0
    assert plan["pending_return_soc_count"] == 1


def test_manual_distance_converts_to_bounded_target_soc() -> None:
    target = manual_trip_target_soc(
        current_soc_pct=10,
        distance_km=300,
        battery_capacity_kwh=77,
        consumption_kwh_per_100km=20,
        buffer_pct=5,
    )
    assert target == 82.9
    assert manual_trip_target_soc(
        current_soc_pct=60,
        distance_km=300,
        battery_capacity_kwh=77,
        consumption_kwh_per_100km=20,
        buffer_pct=5,
    ) == 82.9
    assert manual_trip_target_soc(
        current_soc_pct=90,
        distance_km=100,
        battery_capacity_kwh=77,
        consumption_kwh_per_100km=20,
        buffer_pct=5,
    ) == 90


def test_manual_distance_rejects_journey_beyond_full_battery_range() -> None:
    with pytest.raises(ValueError, match="full-battery range"):
        manual_trip_target_soc(
            current_soc_pct=20,
            distance_km=2000,
            battery_capacity_kwh=52,
            consumption_kwh_per_100km=40,
            buffer_pct=5,
        )


def test_charge_energy_requires_a_valid_capacity_and_bounds_target() -> None:
    assert required_charge_energy_wh(
        current_soc_pct=50,
        target_soc_pct=80,
        battery_capacity_kwh=77,
    ) == 25667
    assert required_charge_energy_wh(
        current_soc_pct=50,
        target_soc_pct=80,
        battery_capacity_kwh=0,
    ) is None


def test_goe_stop_time_uses_local_seconds_after_midnight() -> None:
    departure = datetime(2026, 12, 18, 7, 30, 15, tzinfo=UTC)
    assert stop_time_seconds(departure, "UTC") == 27015
