from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace

from custom_components.home_energy_manager.const import ROLE_EV_SOC
from custom_components.home_energy_manager.sensor import _ev_trip_plan_status
from custom_components.home_energy_manager.trip_form import (
    DEFAULT_TRIP_DISTANCE_KM,
    default_trip_departure,
    trip_draft_departure,
    trip_draft_distance,
    trip_draft_is_ready,
    update_trip_draft,
    update_trip_draft_date,
    update_trip_draft_time,
)


class DraftHistory:
    def __init__(self) -> None:
        self.trip_draft = None
        self.trip_plan = None

    def set_trip_draft(self, draft: dict) -> None:
        self.trip_draft = dict(draft)


def test_default_trip_departure_is_next_day_at_seven() -> None:
    now = datetime(2026, 12, 18, 18, 45, tzinfo=UTC)
    assert default_trip_departure(now) == datetime(2026, 12, 19, 7, 0, tzinfo=UTC)


def test_dashboard_trip_draft_defaults_are_not_submittable() -> None:
    history = DraftHistory()
    now = datetime(2026, 12, 18, 18, 45, tzinfo=UTC)

    assert trip_draft_departure(history, now) == default_trip_departure(now)
    assert trip_draft_distance(history) == DEFAULT_TRIP_DISTANCE_KM
    assert not trip_draft_is_ready(history)


def test_date_and_time_inputs_update_one_local_departure_independently() -> None:
    history = DraftHistory()
    now = datetime(2026, 12, 18, 18, 45, tzinfo=UTC)

    after_date = update_trip_draft_date(history, date(2026, 12, 22), now)
    assert after_date.date() == date(2026, 12, 22)
    assert after_date.time().hour == 7
    assert history.trip_draft["date_confirmed"] is True
    assert "time_confirmed" not in history.trip_draft
    assert not trip_draft_is_ready(history)

    after_time = update_trip_draft_time(history, time(8, 35), now)
    assert after_time.date() == date(2026, 12, 22)
    assert after_time.time().hour == 8
    assert after_time.time().minute == 35
    assert history.trip_draft["date_confirmed"] is True
    assert history.trip_draft["time_confirmed"] is True
    assert not trip_draft_is_ready(history)

    update_trip_draft(
        history,
        distance_km=250,
        distance_confirmed=True,
    )
    assert trip_draft_is_ready(history)


def test_time_input_keeps_the_existing_date_and_date_keeps_existing_time() -> None:
    history = DraftHistory()
    now = datetime(2026, 12, 18, 18, 45, tzinfo=UTC)

    first = update_trip_draft_time(history, time(6, 40), now)
    assert first.date() == date(2026, 12, 19)
    assert first.time().hour == 6
    assert first.time().minute == 40

    second = update_trip_draft_date(history, date(2026, 12, 23), now)
    assert second.date() == date(2026, 12, 23)
    assert second.time().hour == 6
    assert second.time().minute == 40


def test_dashboard_trip_draft_requires_all_inputs_and_resets_after_submission() -> None:
    history = DraftHistory()
    now = datetime(2026, 12, 18, 18, 45, tzinfo=UTC)
    update_trip_draft_date(history, date(2026, 12, 20), now)
    update_trip_draft_time(history, time(7, 30), now)
    update_trip_draft(history, distance_km=245, distance_confirmed=True)

    assert trip_draft_is_ready(history)
    history.set_trip_draft({**history.trip_draft, "submitted": True})
    assert not trip_draft_is_ready(history)

    update_trip_draft_time(history, time(8, 0), now)
    assert trip_draft_is_ready(history)
    assert history.trip_draft["submitted"] is False
    assert history.trip_draft["date_confirmed"] is True
    assert history.trip_draft["time_confirmed"] is True
    assert history.trip_draft["distance_confirmed"] is True


def test_dashboard_trip_draft_rejects_invalid_persisted_distance() -> None:
    history = DraftHistory()
    history.trip_draft = {
        "departure_at": "2026-12-20T07:00:00+00:00",
        "distance_km": 0,
        "date_confirmed": True,
        "time_confirmed": True,
        "distance_confirmed": True,
    }
    assert not trip_draft_is_ready(history)
    assert trip_draft_distance(history) == DEFAULT_TRIP_DISTANCE_KM


def test_trip_plan_status_explains_active_mode_gate() -> None:
    history = DraftHistory()
    history.trip_plan = {
        "departure_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        "distance_km": 120,
        "target_soc_pct": 45,
    }
    coordinator = SimpleNamespace(
        data={
            "mode": "shadow",
            "ev_soc_pct": 70,
            "sensor_age_seconds": {"ev_soc": 5},
            "control_status": {},
        },
        history=history,
        entity_map={ROLE_EV_SOC: "sensor.id4_soc"},
    )

    assert _ev_trip_plan_status(coordinator) == (
        "Plan gespeichert – Active für Ladesteuerung erforderlich"
    )


def test_trip_plan_status_waits_for_fresh_vehicle_soc() -> None:
    history = DraftHistory()
    history.trip_plan = {
        "departure_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        "distance_km": 120,
    }
    coordinator = SimpleNamespace(
        data={
            "mode": "active",
            "ev_soc_pct": 70,
            "sensor_age_seconds": {"ev_soc": 1801},
            "control_status": {"ev": {"planning_status": "manual"}},
        },
        history=history,
        entity_map={ROLE_EV_SOC: "sensor.id4_soc"},
    )

    assert _ev_trip_plan_status(coordinator) == "Warte auf aktuellen ID.4-Ladestand"
