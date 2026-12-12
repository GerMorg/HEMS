"""Austrian public-holiday and seasonal calendar features for load learning."""

from __future__ import annotations

from datetime import date, timedelta


def easter_sunday(year: int) -> date:
    """Return Gregorian Easter Sunday using the Meeus/Jones/Butcher algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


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


def is_austrian_bridge_day(day: date, region_code: str = "AT-12") -> bool:
    """Detect common Friday/Monday bridge days next to a Tuesday/Thursday holiday."""
    holidays = austrian_public_holidays(day.year)
    if day.weekday() == 4:
        return day - timedelta(days=1) in holidays
    if day.weekday() == 0:
        return day + timedelta(days=1) in holidays
    return False


def classify_austrian_day(day: date, region_code: str = "AT-12") -> str:
    """Classify a date for household-load analogues.

    AT-12 is Niederösterreich; AT-13 is Wien. St Leopold (15 November) is
    treated as a regional school-free day in those two states, not as a
    nationwide statutory public holiday.
    """
    if day in austrian_public_holidays(day.year):
        return "public_holiday"
    if region_code in {"AT-12", "AT-13"} and (day.month, day.day) == (11, 15):
        return "regional_school_holiday"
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
