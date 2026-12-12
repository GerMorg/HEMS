from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.home_energy_manager.hem_core.learning import (
    aggregate_load_forecast,
    predict_hourly_load,
    predict_quarter_hour_load,
)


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
    assert prediction[0]["source"] == "day_class_season"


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
    assert prediction[0]["source"] == "workday_class_season"


def test_calendar_day_off_uses_its_own_seasonal_analogue_pool() -> None:
    zone = ZoneInfo("Europe/Vienna")
    samples = [
        {
            "timestamp": datetime(2024, 7, 12, 12, 15, tzinfo=zone).isoformat(),
            "house_load_w": 1450,
        },
        {
            "timestamp": datetime(2025, 7, 12, 12, 15, tzinfo=zone).isoformat(),
            "house_load_w": 1550,
        },
        {
            "timestamp": datetime(2025, 7, 19, 12, 15, tzinfo=zone).isoformat(),
            "house_load_w": 500,
        },
    ]
    special_days = {
        date(2024, 7, 12): "Summer holidays",
        date(2025, 7, 12): "Summer holidays",
        date(2026, 7, 12): "Summer holidays",
    }
    forecast = predict_quarter_hour_load(
        samples,
        datetime(2026, 7, 11, 0, 0, tzinfo=UTC),
        slots=672,
        timezone_name="Europe/Vienna",
        state="vorarlberg",
        calendar_days_off=special_days,
    )
    target = next(
        item
        for item in forecast
        if datetime.fromisoformat(item["datetime"]).astimezone(zone).date()
        == date(2026, 7, 12)
        and datetime.fromisoformat(item["datetime"]).astimezone(zone).hour == 12
        and datetime.fromisoformat(item["datetime"]).astimezone(zone).minute == 15
    )
    assert target["day_class"] == "calendar_day_off"
    assert target["source"] == "day_class_season"
    assert target["power_w"] > 1400


def test_seven_day_forecast_has_672_quarter_hour_steps_and_exposes_calendar_data() -> None:
    zone = ZoneInfo("Europe/Vienna")
    samples = []
    for day_offset in range(35):
        timestamp = datetime(2026, 6, 1, 12, 15, tzinfo=zone) - timedelta(
            days=day_offset
        )
        samples.append(
            {
                "timestamp": timestamp.isoformat(),
                "house_load_w": 700 + timestamp.weekday() * 40,
            }
        )
    forecast = predict_quarter_hour_load(
        samples,
        datetime(2026, 7, 5, 8, 0, tzinfo=UTC),
        slots=672,
        timezone_name="Europe/Vienna",
    )
    assert len(forecast) == 672
    assert all("season" in item and "day_class" in item for item in forecast)
    hourly = aggregate_load_forecast(
        forecast[:288], timezone_name="Europe/Vienna", bucket="hour"
    )
    daily = aggregate_load_forecast(
        forecast, timezone_name="Europe/Vienna", bucket="day"
    )
    assert len(hourly) >= 70
    assert all(item["coverage_pct"] == 100 for item in hourly[1:-1])
    assert hourly[0]["coverage_pct"] == 75.0
    assert hourly[-1]["coverage_pct"] == 25.0
    assert 6 <= len(daily) <= 8
    assert sum(item["energy_kwh"] for item in daily) > 0


def test_daily_aggregation_handles_the_25_hour_autumn_clock_change() -> None:
    start = datetime(2026, 10, 24, 22, 0, tzinfo=UTC)
    quarter_hours = [
        {
            "datetime": (start + timedelta(minutes=15 * index)).isoformat(),
            "power_w": 1000,
            "p10_w": 800,
            "p90_w": 1200,
            "confidence_pct": 80,
            "support_days": 10,
            "day_class": "sunday",
        }
        for index in range(100)
    ]
    daily = aggregate_load_forecast(
        quarter_hours, timezone_name="Europe/Vienna", bucket="day"
    )
    assert len(daily) == 1
    assert daily[0]["slot_count"] == 100
    assert daily[0]["coverage_pct"] == 100
    assert daily[0]["energy_kwh"] == 25.0



def test_lower_austria_school_breaks_feed_the_existing_analogue_learner() -> None:
    samples = [
        {
            "timestamp": "2025-07-07T08:15:00+00:00",
            "house_load_w": 1450,
        },
        {
            "timestamp": "2026-07-06T08:15:00+00:00",
            "house_load_w": 1550,
        },
    ]
    forecast = predict_quarter_hour_load(
        samples,
        datetime(2027, 7, 5, 8, 0, tzinfo=UTC),
        slots=1,
        timezone_name="Europe/Vienna",
        state="niederoesterreich",
    )
    assert len(forecast) == 1
    assert forecast[0]["day_class"] == "school_holiday"
    assert forecast[0]["source"] == "day_class_season"
    assert 1450 <= forecast[0]["power_w"] <= 1550
    assert forecast[0]["is_day_off"] is True
