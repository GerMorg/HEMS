from datetime import datetime, timezone

from hem_core.learning import predict_hourly_load


def test_weekday_hour_median_is_used_after_three_observations() -> None:
    samples = [
        {"timestamp": "2026-12-06T12:05:00+00:00", "house_load_w": 500},
        {"timestamp": "2026-12-13T12:05:00+00:00", "house_load_w": 700},
        {"timestamp": "2026-12-20T12:05:00+00:00", "house_load_w": 600},
        {"timestamp": "2026-12-27T12:05:00+00:00", "house_load_w": 900},
    ]
    now = datetime(2027, 1, 3, 11, 30, tzinfo=timezone.utc)
    prediction = predict_hourly_load(samples, now, hours=1, timezone_name="UTC")
    assert prediction[0]["power_w"] == 650
    assert prediction[0]["source"] == "weekday_hour_median"


def test_learner_returns_empty_without_house_load_data() -> None:
    samples = [
        {"timestamp": "2026-12-06T12:05:00+00:00", "house_load_w": None},
        {"timestamp": "invalid", "house_load_w": 900},
    ]
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    assert predict_hourly_load(samples, now, hours=24, timezone_name="UTC") == []


def test_learner_falls_back_to_hour_profile() -> None:
    samples = [
        {"timestamp": "2026-12-06T13:05:00+00:00", "house_load_w": 400},
        {"timestamp": "2026-12-07T13:05:00+00:00", "house_load_w": 800},
    ]
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    prediction = predict_hourly_load(samples, now, hours=1, timezone_name="UTC")
    assert prediction[0]["power_w"] == 600
    assert prediction[0]["source"] == "hour_median"
