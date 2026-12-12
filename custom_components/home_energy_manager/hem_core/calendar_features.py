"""Austrian statutory, regional and calendar-driven special-day features."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

AUSTRIAN_STATES = (
    "burgenland",
    "kaernten",
    "niederoesterreich",
    "oberoesterreich",
    "salzburg",
    "steiermark",
    "tirol",
    "vorarlberg",
    "wien",
)

_STATE_PATRON_DAYS = {
    "burgenland": ((11, 11, "St. Martin"),),
    "kaernten": ((3, 19, "St. Joseph"),),
    "niederoesterreich": ((11, 15, "St. Leopold"),),
    "oberoesterreich": ((5, 4, "St. Florian"),),
    "salzburg": ((9, 24, "St. Rupert"),),
    "steiermark": ((3, 19, "St. Joseph"),),
    "tirol": ((3, 19, "St. Joseph"),),
    "vorarlberg": ((3, 19, "St. Joseph"),),
    "wien": ((11, 15, "St. Leopold"),),
}


def easter_sunday(year: int) -> date:
    """Return Gregorian Easter Sunday using the Meeus/Jones/Butcher algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    weekday_offset = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday_offset) // 451
    month, day = divmod(h + weekday_offset - 7 * m + 114, 31)
    return date(year, month, day + 1)


def austrian_public_holidays(year: int) -> dict[date, str]:
    """Return Austria-wide statutory public holidays for a Gregorian year."""
    easter = easter_sunday(year)
    fixed = {
        date(year, 1, 1): "New Year's Day",
        date(year, 1, 6): "Epiphany",
        date(year, 5, 1): "Labour Day",
        date(year, 8, 15): "Assumption of Mary",
        date(year, 10, 26): "National Day",
        date(year, 11, 1): "All Saints' Day",
        date(year, 12, 8): "Immaculate Conception",
        date(year, 12, 25): "Christmas Day",
        date(year, 12, 26): "St. Stephen's Day",
    }
    fixed.update(
        {
            easter + timedelta(days=1): "Easter Monday",
            easter + timedelta(days=39): "Ascension Day",
            easter + timedelta(days=50): "Whit Monday",
            easter + timedelta(days=60): "Corpus Christi",
        }
    )
    return fixed


def calendar_event_day_map(
    events: list[dict[str, Any]], *, timezone_name: str
) -> dict[date, str]:
    """Expand all-day or multi-day calendar events to local dates.

    Configure the selected calendar specifically for school holidays, household
    holidays or absences. Event end dates follow the calendar convention: exclusive.
    """
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        zone = ZoneInfo("UTC")

    result: dict[date, str] = {}
    for event in events:
        if not isinstance(event, dict):
            continue
        raw_start = event.get("start")
        raw_end = event.get("end")
        if not isinstance(raw_start, str) or not isinstance(raw_end, str):
            continue
        try:
            if "T" in raw_start:
                start_dt = datetime.fromisoformat(raw_start.replace("Z", "+00:00"))
                start_local = (
                    start_dt.replace(tzinfo=zone)
                    if start_dt.tzinfo is None
                    else start_dt.astimezone(zone)
                )
                if start_local.time().replace(tzinfo=None) != datetime.min.time():
                    continue
                start_day = start_local.date()
            else:
                start_day = date.fromisoformat(raw_start)
            if "T" in raw_end:
                end_dt = datetime.fromisoformat(raw_end.replace("Z", "+00:00"))
                end_local = (
                    end_dt.replace(tzinfo=zone)
                    if end_dt.tzinfo is None
                    else end_dt.astimezone(zone)
                )
                if end_local.time().replace(tzinfo=None) != datetime.min.time():
                    continue
                end_day = end_local.date()
            else:
                end_day = date.fromisoformat(raw_end)
        except (TypeError, ValueError, OverflowError):
            continue
        # Timestamp-form all-day events must still use local midnight boundaries;
        # ordinary timed appointments (including overnight events) are ignored.
        summary = str(event.get("summary") or "Calendar day off")[:120]
        cursor = start_day
        while cursor < end_day:
            result[cursor] = summary
            cursor += timedelta(days=1)
    return result


def austrian_day_context(
    day: date,
    state: str | None = None,
    calendar_days_off: dict[date, str] | None = None,
) -> dict[str, object]:
    """Classify a day without assuming that special days have lower demand."""
    state_key = (state or "").strip().lower()
    public_holiday = austrian_public_holidays(day.year).get(day)
    regional_name = next(
        (
            name
            for month, day_of_month, name in _STATE_PATRON_DAYS.get(state_key, ())
            if day.month == month and day.day == day_of_month
        ),
        None,
    )
    calendar_name = (calendar_days_off or {}).get(day)

    next_day = day + timedelta(days=1)
    previous_day = day - timedelta(days=1)
    bridge_day = (
        day.weekday() == 0
        and next_day in austrian_public_holidays(next_day.year)
    ) or (
        day.weekday() == 4
        and previous_day in austrian_public_holidays(previous_day.year)
    )

    if public_holiday:
        day_class = "public_holiday"
        holiday_name = public_holiday
    elif calendar_name:
        day_class = "calendar_day_off"
        holiday_name = calendar_name
    elif regional_name:
        day_class = "regional_school_free"
        holiday_name = regional_name
    elif bridge_day:
        day_class = "bridge_day"
        holiday_name = None
    elif day.weekday() == 5:
        day_class = "saturday"
        holiday_name = None
    elif day.weekday() == 6:
        day_class = "sunday"
        holiday_name = None
    else:
        day_class = "weekday"
        holiday_name = None

    if day.month in {12, 1, 2}:
        season = "winter"
    elif day.month in {3, 4, 5}:
        season = "spring"
    elif day.month in {6, 7, 8}:
        season = "summer"
    else:
        season = "autumn"

    is_day_off = day_class in {
        "public_holiday",
        "calendar_day_off",
        "regional_school_free",
    }
    return {
        "day_class": day_class,
        "season": season,
        "holiday_name": holiday_name,
        "is_public_holiday": public_holiday is not None,
        "is_regional_school_free": regional_name is not None,
        "is_calendar_day_off": calendar_name is not None,
        "is_weekend": day.weekday() >= 5,
        "is_bridge_day": bridge_day,
        "is_day_off": is_day_off,
    }
