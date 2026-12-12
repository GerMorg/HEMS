from datetime import UTC, datetime

from custom_components.home_energy_manager.hem_core.learning import predict_hourly_load


def test_weekday_quarter_hour_analogues_use_recency_weighted_median() -> None:
    samples = [
        {"timestamp": "2026-12-06T12:15:00+00:00", "house_load_w": 900},
        {"timestamp": "2026-12-13T12:15:00+00:00", "house_load_w": 500},
        {"timestamp": "2026-12-20T12:15:00+00:00", "house_load_w": 700},
        {"timestamp": "2026-12-27T12:15:00+00:00", "house_load_w": 600},
    ]
    now = datetime(2027, 1, 3, 12, 0, tzinfo=UTC)
    prediction = predict_hourly_load(samples, now, hours=1, timezone_name="UTC")
    assert prediction[0]["power_w"] == 600
    assert prediction[0]["source"] == "season_weekday_quarter_hour"


def test_learner_returns_empty_without_house_load_data() -> None:
    samples = [
        {"timestamp": "2026-12-06T12:05:00+00:00", "house_load_w": None},
        {"timestamp": "invalid", "house_load_w": 900},
    ]
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    assert predict_hourly_load(samples, now, hours=24, timezone_name="UTC") == []


def test_learner_falls_back_to_available_quarter_hour_profile() -> None:
    samples = [
        {"timestamp": "2026-12-09T13:15:00+00:00", "house_load_w": 800},
        {"timestamp": "2026-12-10T13:15:00+00:00", "house_load_w": 400},
    ]
    now = datetime(2026, 12, 11, 13, 0, tzinfo=UTC)
    prediction = predict_hourly_load(samples, now, hours=1, timezone_name="UTC")
    assert prediction[0]["power_w"] == 400
    assert prediction[0]["source"] == "all_days_quarter_hour"
