from datetime import date

from custom_components.home_energy_manager.hem_core.calendar_features import (
    austrian_day_context,
    austrian_public_holidays,
    calendar_event_day_map,
    easter_sunday,
)


def test_easter_related_austrian_holidays_are_calculated_for_each_year() -> None:
    assert easter_sunday(2026) == date(2026, 4, 5)
    assert easter_sunday(2027) == date(2027, 3, 28)
    assert austrian_public_holidays(2027)[date(2027, 3, 29)] == "Easter Monday"
    assert austrian_public_holidays(2027)[date(2027, 5, 6)] == "Ascension Day"


def test_nationwide_public_holiday_has_precedence_over_weekday_pattern() -> None:
    context = austrian_day_context(date(2027, 10, 26), "vorarlberg")
    assert context["day_class"] == "public_holiday"
    assert context["holiday_name"] == "National Day"
    assert context["is_day_off"] is True


def test_regional_patron_day_is_state_specific_and_not_a_national_holiday() -> None:
    vorarlberg = austrian_day_context(date(2027, 3, 19), "vorarlberg")
    salzburg = austrian_day_context(date(2027, 3, 19), "salzburg")
    assert vorarlberg["day_class"] == "regional_school_free"
    assert vorarlberg["holiday_name"] == "St. Joseph"
    assert salzburg["day_class"] == "weekday"
    assert vorarlberg["is_public_holiday"] is False


def test_bridge_day_after_thursday_holiday_is_classified_separately() -> None:
    # Ascension Day 2026 is Thursday, 14 May.
    context = austrian_day_context(date(2026, 5, 15), "vorarlberg")
    assert context["day_class"] == "bridge_day"
    assert context["is_bridge_day"] is True
    assert context["is_day_off"] is False


def test_all_day_calendar_events_expand_until_but_not_including_end_date() -> None:
    day_map = calendar_event_day_map(
        [
            {
                "start": "2027-07-10",
                "end": "2027-07-17",
                "summary": "Summer holidays",
            },
            {
                "start": "2027-07-20T08:00:00+02:00",
                "end": "2027-07-20T09:00:00+02:00",
                "summary": "Ordinary appointment",
            },
            {
                "start": "2027-07-21T22:00:00+02:00",
                "end": "2027-07-22T06:00:00+02:00",
                "summary": "Overnight appointment",
            },
            {
                "start": "2027-07-23T00:00:00+02:00",
                "end": "2027-07-24T00:00:00+02:00",
                "summary": "All-day event with timestamps",
            },
        ],
        timezone_name="Europe/Vienna",
    )
    assert len(day_map) == 8
    assert day_map[date(2027, 7, 10)] == "Summer holidays"
    assert day_map[date(2027, 7, 16)] == "Summer holidays"
    assert date(2027, 7, 17) not in day_map
    assert date(2027, 7, 20) not in day_map
    assert date(2027, 7, 21) not in day_map
    assert date(2027, 7, 22) not in day_map
    assert day_map[date(2027, 7, 23)] == "All-day event with timestamps"
