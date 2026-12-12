from datetime import date

from custom_components.home_energy_manager.hem_core.calendar_features import (
    austrian_day_context,
    austrian_public_holidays,
    austrian_school_holidays,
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


def test_bridge_day_after_regional_patron_day_is_classified_separately() -> None:
    # St Joseph is a school-free regional day in Vorarlberg on Thursday, 19 March 2026.
    context = austrian_day_context(date(2026, 3, 20), "vorarlberg")
    assert context["day_class"] == "bridge_day"
    assert context["is_bridge_day"] is True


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



def test_lower_austria_standard_school_holidays_cover_2026_2027() -> None:
    holidays = austrian_school_holidays(2027, "niederoesterreich")
    assert holidays[date(2027, 2, 1)] == "school_holiday"
    assert holidays[date(2027, 2, 6)] == "school_holiday"
    assert holidays[date(2027, 3, 20)] == "school_holiday"
    assert holidays[date(2027, 3, 29)] == "school_holiday"
    assert holidays[date(2027, 5, 15)] == "school_holiday"
    assert holidays[date(2027, 5, 17)] == "school_holiday"
    assert holidays[date(2027, 7, 3)] == "school_holiday"
    assert holidays[date(2027, 9, 5)] == "school_holiday"
    assert holidays[date(2027, 10, 28)] == "school_holiday"
    assert holidays[date(2027, 12, 27)] == "school_holiday"
    assert holidays[date(2027, 11, 2)] == "school_free_day"


def test_school_holidays_classify_weekdays_without_replacing_weekends() -> None:
    summer_weekday = austrian_day_context(
        date(2027, 7, 5), "niederoesterreich"
    )
    summer_saturday = austrian_day_context(
        date(2027, 7, 3), "niederoesterreich"
    )
    first_school_day = austrian_day_context(
        date(2027, 9, 6), "niederoesterreich"
    )
    assert summer_weekday["day_class"] == "school_holiday"
    assert summer_weekday["is_school_holiday"] is True
    assert summer_weekday["is_day_off"] is True
    assert summer_saturday["day_class"] == "saturday"
    assert summer_saturday["is_school_holiday"] is True
    assert first_school_day["day_class"] == "weekday"
    assert first_school_day["is_school_holiday"] is False


def test_school_holiday_periods_follow_the_selected_state_group() -> None:
    lower_austria = austrian_day_context(
        date(2027, 7, 5), "niederoesterreich"
    )
    upper_austria = austrian_day_context(
        date(2027, 7, 5), "oberoesterreich"
    )
    assert lower_austria["day_class"] == "school_holiday"
    assert upper_austria["day_class"] == "weekday"


def test_christmas_school_holiday_crosses_calendar_year_boundary() -> None:
    january = austrian_day_context(
        date(2028, 1, 4), "niederoesterreich"
    )
    assert january["day_class"] == "school_holiday"


def test_lower_austria_december_23_monday_is_school_free() -> None:
    # 23 December 2024 was a Monday; the NÖ school act makes it school-free.
    day = austrian_day_context(date(2024, 12, 23), "niederoesterreich")
    assert day["day_class"] == "school_free_day"
    assert day["is_day_off"] is True


def test_default_calendar_region_is_lower_austria_for_wartmannstetten() -> None:
    from custom_components.home_energy_manager.config_flow import normalise_options
    from custom_components.home_energy_manager.const import (
        CONF_AUSTRIAN_STATE,
        DEFAULTS,
    )

    assert DEFAULTS[CONF_AUSTRIAN_STATE] == "niederoesterreich"
    assert normalise_options({})[CONF_AUSTRIAN_STATE] == "niederoesterreich"
    assert normalise_options({CONF_AUSTRIAN_STATE: "unknown"})[
        CONF_AUSTRIAN_STATE
    ] == "niederoesterreich"
    assert normalise_options({CONF_AUSTRIAN_STATE: "vorarlberg"})[
        CONF_AUSTRIAN_STATE
    ] == "vorarlberg"
