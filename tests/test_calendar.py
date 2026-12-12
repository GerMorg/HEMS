from datetime import UTC, date, datetime, timedelta

from custom_components.home_energy_manager.hem_core.calendar import (
    austrian_public_holidays,
    classify_austrian_day,
    easter_sunday,
    is_austrian_bridge_day,
)
from custom_components.home_energy_manager.hem_core.learning import (
    predict_quarter_hour_load,
    summarise_daily_forecast,
    summarise_hourly_forecast,
)


def test_austrian_easter_and_movable_public_holidays() -> None:
    assert easter_sunday(2026) == date(2026, 4, 5)
    holidays = austrian_public_holidays(2026)
    assert holidays[date(2026, 4, 6)] == "Easter Monday"
    assert holidays[date(2026, 5, 14)] == "Ascension Day"
    assert holidays[date(2026, 6, 4)] == "Corpus Christi"


def test_lower_austria_st_leopold_and_bridge_day_classification() -> None:
    assert classify_austrian_day(date(2026, 11, 15), "AT-12") == (
        "regional_school_holiday"
    )
    assert classify_austrian_day(date(2026, 11, 15), "AT-21") == "weekend"
    assert classify_austrian_day(date(2026, 11, 2), "AT-12") == "school_free_day"
    assert classify_austrian_day(date(2027, 2, 1), "AT-12") == "school_holiday"
    assert classify_austrian_day(date(2027, 3, 22), "AT-12") == "school_holiday"
    assert classify_austrian_day(date(2027, 5, 15), "AT-12") == "school_holiday"
    assert classify_austrian_day(date(2027, 5, 16), "AT-12") == "weekend"
    assert classify_austrian_day(date(2027, 5, 17), "AT-12") == "public_holiday"
    assert classify_austrian_day(date(2027, 7, 5), "AT-12") == "school_holiday"
    assert classify_austrian_day(date(2027, 9, 6), "AT-12") == "weekday"
    assert classify_austrian_day(date(2027, 10, 28), "AT-12") == "school_holiday"
    assert is_austrian_bridge_day(date(2026, 5, 15), "AT-12")
    assert classify_austrian_day(date(2026, 5, 15), "AT-12") == "bridge_day"


def test_archive_uses_previous_year_same_season_weekday_profile() -> None:
    daily_profiles = []
    for day_key, power in (
        ("2026-12-07", 500.0),
        ("2026-12-14", 600.0),
        ("2026-12-21", 700.0),
    ):
        slots = [[0.0, 0, 0.0, 0, 0.0, 0] for _ in range(96)]
        slots[53] = [power, 1, power, 1, 0.0, 1]
        daily_profiles.append({"date": day_key, "slots": slots})

    now = datetime(2027, 12, 6, 12, 0, tzinfo=UTC)  # Monday 13:00 in Vienna
    result = predict_quarter_hour_load(
        [],
        now,
        slots=1,
        timezone_name="Europe/Vienna",
        daily_profiles=daily_profiles,
        region_code="AT-12",
    )
    assert len(result) == 1
    assert result[0]["source"] == "season_weekday_quarter_hour"
    assert result[0]["support_days"] == 3
    assert 500 <= result[0]["power_w"] <= 700


def test_daily_summary_respects_23_hour_dst_day() -> None:
    start = datetime(2026, 3, 28, 23, 0, tzinfo=UTC)  # midnight before spring DST change
    rows = []
    for index in range(92):
        stamp = start + timedelta(minutes=15 * index)
        rows.append(
            {
                "datetime": stamp.isoformat(),
                "power_w": 1000,
                "p10_w": 800,
                "p90_w": 1200,
                "confidence_pct": 80,
            }
        )
    summary = summarise_daily_forecast(rows, timezone_name="Europe/Vienna")
    spring_day = next(item for item in summary if item["date"] == "2026-03-29")
    assert spring_day["forecast_hours"] == 23
    assert spring_day["energy_kwh"] == 23



def test_hourly_forecast_has_72_complete_hourly_slots() -> None:
    quarter_hour = [
        {
            "datetime": (datetime(2026, 12, 12, 0, 0, tzinfo=UTC)
            + timedelta(minutes=15 * index)).isoformat(),
            "power_w": 1000,
            "p10_w": 800,
            "p90_w": 1200,
            "confidence_pct": 75,
            "support_days": 6,
            "source": "weekday_quarter_hour",
        }
        for index in range(672)
    ]
    hourly = summarise_hourly_forecast(quarter_hour)
    assert len(hourly) == 72
    assert hourly[0]["power_w"] == 1000
    assert hourly[-1]["p10_w"] == 800
