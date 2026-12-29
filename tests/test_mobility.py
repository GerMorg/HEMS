from datetime import UTC, datetime, timedelta

from custom_components.home_energy_manager.hem_core.mobility import (
    infer_next_trip_plan,
    required_ev_charge_shortfall_wh,
    required_trip_charge_energy_wh,
    stop_time_seconds,
)


def _weekday_commute_samples(days: int = 4) -> list[dict]:
    samples = []
    first_day = datetime(2026, 12, 14, 6, 55, tzinfo=UTC)
    for day in range(days):
        departure = first_day + timedelta(days=day)
        start_km = 10_000.0 + day * 18.0
        start_report = departure - timedelta(minutes=5)
        return_time = departure + timedelta(hours=9)
        end_km = start_km + 18.0
        samples.extend(
            [
                {
                    "timestamp": departure.isoformat(),
                    "ev_connected": True,
                    "ev_odometer_km": start_km,
                    "ev_odometer_updated_at": start_report.isoformat(),
                },
                {
                    "timestamp": (departure + timedelta(minutes=5)).isoformat(),
                    "ev_connected": False,
                    "ev_odometer_km": start_km,
                    "ev_odometer_updated_at": start_report.isoformat(),
                },
                {
                    "timestamp": return_time.isoformat(),
                    "ev_connected": False,
                    "ev_odometer_km": end_km,
                    "ev_odometer_updated_at": return_time.isoformat(),
                },
                {
                    "timestamp": (return_time + timedelta(minutes=5)).isoformat(),
                    "ev_connected": True,
                    "ev_odometer_km": end_km,
                    "ev_odometer_updated_at": return_time.isoformat(),
                },
            ]
        )
    return samples


def test_mobility_learner_recognizes_weekday_departure_and_odometer_distance() -> None:
    plan = infer_next_trip_plan(
        _weekday_commute_samples(),
        now=datetime(2026, 12, 18, 17, 30, tzinfo=UTC),
        timezone_name="UTC",
        buffer_pct=5,
    )

    assert plan["status"] == "learned"
    assert plan["departure_at"] == "2026-12-21T07:00:00+00:00"
    assert plan["target_distance_km"] == 18.0
    assert plan["departure_support"] == 4
    assert plan["completed_trip_support"] == 4
    assert plan["departure_odometer_support_count"] == 4
    assert plan["matching_completed_trip_support"] == 4


def test_mobility_learner_does_not_invent_trip_when_history_is_sparse() -> None:
    departure = datetime(2026, 12, 17, 7, 0, tzinfo=UTC)
    samples = [
        {
            "timestamp": (departure - timedelta(minutes=5)).isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=10)).isoformat(),
        },
        {
            "timestamp": departure.isoformat(),
            "ev_connected": False,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=10)).isoformat(),
        },
    ]
    plan = infer_next_trip_plan(
        samples,
        now=datetime(2026, 12, 18, 6, 0, tzinfo=UTC),
        timezone_name="UTC",
    )
    assert plan["status"] == "warming_up"
    assert plan["target_distance_km"] is None
    assert plan["departure_support"] == 1
    assert plan["completed_trip_support"] == 0


def test_mobility_learner_counts_completed_trip_when_odometer_updates_after_reconnect() -> None:
    departure = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    reconnect = departure + timedelta(hours=8)
    samples = [
        {
            "timestamp": (departure - timedelta(minutes=5)).isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": departure.isoformat(),
            "ev_connected": False,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": reconnect.isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": (reconnect + timedelta(minutes=15)).isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_018,
            "ev_odometer_updated_at": (reconnect + timedelta(minutes=15)).isoformat(),
        },
    ]
    plan = infer_next_trip_plan(
        samples, now=reconnect + timedelta(hours=1), timezone_name="UTC"
    )
    assert plan["completed_trip_support"] == 1
    assert plan["reconnect_transition_count"] == 1
    assert plan["odometer_update_count"] == 2
    assert plan["pending_return_odometer_count"] == 0
    assert plan["rejected_trip_distances_count"] == 0


def test_mobility_learner_exposes_pending_return_when_odometer_is_still_cached() -> None:
    departure = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    reconnect = departure + timedelta(hours=8)
    samples = [
        {
            "timestamp": (departure - timedelta(minutes=5)).isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": departure.isoformat(),
            "ev_connected": False,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": reconnect.isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=5)).isoformat(),
        },
    ]
    plan = infer_next_trip_plan(
        samples, now=reconnect + timedelta(hours=1), timezone_name="UTC"
    )
    assert plan["completed_trip_support"] == 0
    assert plan["reconnect_transition_count"] == 1
    assert plan["pending_return_odometer_count"] == 1


def test_mobility_learner_rejects_future_odometer_report_timestamp() -> None:
    departure = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    samples = [
        {
            "timestamp": (departure - timedelta(minutes=5)).isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": departure.isoformat(),
            "ev_connected": False,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": (departure + timedelta(hours=8)).isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_018,
            "ev_odometer_updated_at": (departure + timedelta(hours=8, minutes=5)).isoformat(),
        },
    ]
    plan = infer_next_trip_plan(
        samples, now=departure + timedelta(hours=9), timezone_name="UTC"
    )
    assert plan["completed_trip_support"] == 0
    assert plan["departure_odometer_support_count"] == 1
    assert plan["odometer_update_count"] == 1
    assert plan["pending_return_odometer_count"] == 1


def test_distance_converts_to_bounded_ac_energy_without_soc_or_capacity() -> None:
    assert required_trip_charge_energy_wh(
        distance_km=18,
        consumption_kwh_per_100km=20,
        charging_efficiency_pct=90,
        buffer_pct=5,
    ) == 4200


def test_trip_energy_rejects_invalid_distance_and_consumption() -> None:
    assert required_trip_charge_energy_wh(
        distance_km=0,
        consumption_kwh_per_100km=20,
    ) is None
    assert required_trip_charge_energy_wh(
        distance_km=18,
        consumption_kwh_per_100km=50,
    ) is None


def test_trip_shortfall_uses_soc_only_for_initial_energy_plan() -> None:
    commute_ac_wh = required_trip_charge_energy_wh(
        distance_km=18,
        consumption_kwh_per_100km=20,
        charging_efficiency_pct=90,
        buffer_pct=5,
    )
    assert commute_ac_wh == 4200
    commute_battery_wh = commute_ac_wh * 0.9

    # 37% of a 77 kWh usable pack is about 28.5 kWh, easily covering an 18 km commute.
    assert required_ev_charge_shortfall_wh(
        journey_energy_wh=commute_battery_wh,
        available_energy_wh=77_000 * 0.37,
        charging_efficiency_pct=90,
    ) == 0

    trip_ac_wh = required_trip_charge_energy_wh(
        distance_km=150,
        consumption_kwh_per_100km=20,
        charging_efficiency_pct=90,
        buffer_pct=5,
    )
    assert trip_ac_wh == 35_000
    assert required_ev_charge_shortfall_wh(
        journey_energy_wh=trip_ac_wh * 0.9,
        available_energy_wh=77_000 * 0.37,
        charging_efficiency_pct=90,
    ) == 3345


def test_trip_shortfall_rejects_invalid_energy_or_efficiency() -> None:
    assert required_ev_charge_shortfall_wh(
        journey_energy_wh=4200,
        available_energy_wh=None,
        charging_efficiency_pct=90,
    ) is None
    assert required_ev_charge_shortfall_wh(
        journey_energy_wh=4200,
        available_energy_wh=2000,
        charging_efficiency_pct=70,
    ) is None


def test_goe_stop_time_uses_local_seconds_after_midnight() -> None:
    departure = datetime(2026, 12, 18, 7, 30, 15, tzinfo=UTC)
    assert stop_time_seconds(departure, "UTC") == 27015


def test_mobility_learner_closes_pending_return_before_next_trip_replaces_it() -> None:
    first_departure = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    reconnect = first_departure + timedelta(hours=8)
    next_departure = first_departure + timedelta(days=1)
    samples = [
        {
            "timestamp": (first_departure - timedelta(minutes=5)).isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (first_departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": first_departure.isoformat(),
            "ev_connected": False,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (first_departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": reconnect.isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (first_departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": next_departure.isoformat(),
            "ev_connected": False,
            "ev_odometer_km": 10_018,
            "ev_odometer_updated_at": (next_departure - timedelta(minutes=10)).isoformat(),
        },
    ]

    plan = infer_next_trip_plan(
        samples,
        now=next_departure + timedelta(hours=1),
        timezone_name="UTC",
    )
    assert plan["departure_transition_count"] == 2
    assert plan["completed_trip_support"] == 1
    assert plan["odometer_update_count"] == 2
    assert plan["pending_return_odometer_count"] == 0


def test_mobility_learner_uses_connection_transition_time_after_delayed_observation() -> None:
    departure = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    reconnect = departure + timedelta(hours=8)
    reconnect_observed = departure + timedelta(days=4)
    samples = [
        {
            "timestamp": (departure - timedelta(minutes=5)).isoformat(),
            "ev_connected": True,
            "ev_connected_updated_at": (departure - timedelta(days=1)).isoformat(),
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=5)).isoformat(),
        },
        {
            # HEMS is unavailable for ten minutes after the actual unplug.
            "timestamp": (departure + timedelta(minutes=10)).isoformat(),
            "ev_connected": False,
            "ev_connected_updated_at": departure.isoformat(),
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (departure - timedelta(minutes=5)).isoformat(),
        },
        {
            # Reconnect is observed four days later, but the binary sensor
            # carries the actual last_changed timestamp from the car plug event.
            "timestamp": reconnect_observed.isoformat(),
            "ev_connected": True,
            "ev_connected_updated_at": reconnect.isoformat(),
            "ev_odometer_km": 10_018,
            "ev_odometer_updated_at": (reconnect + timedelta(minutes=5)).isoformat(),
        },
    ]

    plan = infer_next_trip_plan(
        samples,
        now=reconnect_observed + timedelta(hours=1),
        timezone_name="UTC",
    )
    assert plan["departure_transition_count"] == 1
    assert plan["reconnect_transition_count"] == 1
    assert plan["completed_trip_support"] == 1
    assert plan["pending_return_odometer_count"] == 0


def test_mobility_does_not_assign_odometer_after_next_departure_to_prior_trip() -> None:
    first_departure = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    reconnect = first_departure + timedelta(hours=8)
    next_departure = first_departure + timedelta(days=1)
    report_after_next_departure = next_departure + timedelta(minutes=10)
    samples = [
        {
            "timestamp": (first_departure - timedelta(minutes=5)).isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (first_departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": first_departure.isoformat(),
            "ev_connected": False,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (first_departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": reconnect.isoformat(),
            "ev_connected": True,
            "ev_odometer_km": 10_000,
            "ev_odometer_updated_at": (first_departure - timedelta(minutes=5)).isoformat(),
        },
        {
            "timestamp": (report_after_next_departure + timedelta(minutes=2)).isoformat(),
            "ev_connected": False,
            "ev_connected_updated_at": next_departure.isoformat(),
            "ev_odometer_km": 10_020,
            "ev_odometer_updated_at": report_after_next_departure.isoformat(),
        },
    ]

    plan = infer_next_trip_plan(
        samples,
        now=report_after_next_departure + timedelta(hours=1),
        timezone_name="UTC",
    )
    assert plan["departure_transition_count"] == 2
    assert plan["completed_trip_support"] == 0
