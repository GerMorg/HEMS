"""Austrian public-holiday and school-calendar features for load learning."""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache


def easter_sunday(year: int) -> date:
    """Return Gregorian Easter Sunday using the Meeus/Jones/Butcher algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    weekday_correction = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday_correction) // 451
    month, day = divmod(h + weekday_correction - 7 * m + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=64)
def austrian_public_holidays(year: int) -> dict[date, str]:
    """Return nationwide Austrian statutory public holidays for a calendar year."""
    easter = easter_sunday(year)
    fixed = {
        date(year, 1, 1): "New Year's Day",
        date(year, 1, 6): "Epiphany",
        date(year, 5, 1): "State Holiday",
        date(year, 8, 15): "Assumption Day",
        date(year, 10, 26): "National Day",
        date(year, 11, 1): "All Saints' Day",
        date(year, 12, 8): "Immaculate Conception",
        date(year, 12, 25): "Christmas Day",
        date(year, 12, 26): "St Stephen's Day",
    }
    movable = {
        easter + timedelta(days=1): "Easter Monday",
        easter + timedelta(days=39): "Ascension Day",
        easter + timedelta(days=50): "Whit Monday",
        easter + timedelta(days=60): "Corpus Christi",
    }
    return {**fixed, **movable}


def _first_weekday_on_or_after(day: date, weekday: int) -> date:
    """Return the first requested weekday on or after a date (Monday=0)."""
    return day + timedelta(days=(weekday - day.weekday()) % 7)


def _nth_weekday_of_month(
    year: int, month: int, weekday: int, occurrence: int
) -> date:
    """Return the nth weekday in a month (Monday=0)."""
    first = date(year, month, 1)
    return _first_weekday_on_or_after(first, weekday) + timedelta(
        weeks=occurrence - 1
    )


def _academic_year_holidays(
    start_year: int, region_code: str
) -> dict[date, str]:
    """Return date classes for one academic year starting in September."""
    result: dict[date, str] = {}

    def add_range(first: date, last: date, label: str = "school_holiday") -> None:
        current = first
        while current <= last:
            result[current] = label
            current += timedelta(days=1)

    early_summer = region_code in {"AT-11", "AT-12", "AT-13"}
    summer_start_anchor = (
        date(start_year, 6, 28)
        if early_summer
        else date(start_year, 7, 5)
    )
    summer_start = _first_weekday_on_or_after(summer_start_anchor, 5)
    school_start_week = 1 if early_summer else 2
    next_school_year = _nth_weekday_of_month(
        start_year + 1, 9, 0, school_start_week
    )
    add_range(summer_start, next_school_year - timedelta(days=1))

    # Autumn, Christmas, Easter and Pentecost holidays shared across Austria.
    add_range(date(start_year, 10, 27), date(start_year, 10, 31))
    add_range(date(start_year, 12, 24), date(start_year + 1, 1, 6))

    if region_code in {"AT-12", "AT-13"} and (
        date(start_year, 12, 23).weekday() == 0
    ):
        result[date(start_year, 12, 23)] = "school_holiday"

    all_souls = date(start_year, 11, 2)
    result[all_souls] = "school_free_day"

    patron_days = {
        "AT-11": (11, 11),  # St Martin, Burgenland
        "AT-12": (11, 15),  # St Leopold, Lower Austria
        "AT-13": (11, 15),  # St Leopold, Vienna
        "AT-21": (3, 19),   # St Joseph, Carinthia
        "AT-22": (3, 19),   # St Joseph, Styria
        "AT-31": (5, 4),    # St Florian, Upper Austria
        "AT-32": (9, 24),   # St Rupert, Salzburg
        "AT-33": (3, 19),   # St Joseph, Tyrol
        "AT-34": (3, 19),   # St Joseph, Vorarlberg
    }
    if region_code in patron_days:
        month, day = patron_days[region_code]
        result[date(start_year, month, day)] = "regional_school_holiday"

    semester_offset = (
        0
        if region_code in {"AT-12", "AT-13"}
        else 7
        if region_code in {"AT-11", "AT-21"}
        else 14
    )
    semester_start = _nth_weekday_of_month(
        start_year + 1, 2, 0, 1
    ) + timedelta(days=semester_offset)
    add_range(semester_start, semester_start + timedelta(days=5))

    easter = easter_sunday(start_year + 1)
    add_range(easter - timedelta(days=8), easter + timedelta(days=1))
    add_range(easter + timedelta(days=48), easter + timedelta(days=50))
    return result


@lru_cache(maxsize=64)
def austrian_school_holidays(
    year: int, region_code: str = "AT-12"
) -> dict[date, str]:
    """Return regular school-free days for a calendar year and Austrian region.

    Period dates follow the standard Austrian school calendar. Local one-off
    school closures and school-type exceptions may be announced separately.
    """
    result: dict[date, str] = {}
    for start_year in (year - 1, year):
        result.update(_academic_year_holidays(start_year, region_code))
    return {day: label for day, label in result.items() if day.year == year}


def is_austrian_bridge_day(
    day: date, region_code: str = "AT-12"
) -> bool:
    """Detect common Friday/Monday bridge days near public or regional holidays."""
    holidays = austrian_public_holidays(day.year)
    school_days = austrian_school_holidays(day.year, region_code)
    one_day_holidays = {
        date_value
        for date_value, label in school_days.items()
        if label in {"school_free_day", "regional_school_holiday"}
    }
    holiday_dates = set(holidays) | one_day_holidays
    if day.weekday() == 4:
        return day - timedelta(days=1) in holiday_dates
    if day.weekday() == 0:
        return day + timedelta(days=1) in holiday_dates
    return False


def classify_austrian_day(day: date, region_code: str = "AT-12") -> str:
    """Classify a date for household-load analogues."""
    if day in austrian_public_holidays(day.year):
        return "public_holiday"

    school_class = austrian_school_holidays(day.year, region_code).get(day)
    if school_class in {"school_free_day", "regional_school_holiday"}:
        return school_class
    if school_class == "school_holiday" and day.weekday() < 5:
        return "school_holiday"
    if is_austrian_bridge_day(day, region_code):
        return "bridge_day"
    if day.weekday() >= 5:
        return "weekend"
    return "weekday"


def season_for_date(day: date) -> str:
    """Return a simple meteorological season suitable for load-profile grouping."""
    if day.month in {12, 1, 2}:
        return "winter"
    if day.month in {3, 4, 5}:
        return "spring"
    if day.month in {6, 7, 8}:
        return "summer"
    return "autumn"
