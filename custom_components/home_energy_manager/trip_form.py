"""Shared defaults and validation for the native ID.4 trip form."""

from __future__ import annotations

from datetime import datetime, timedelta
from math import isfinite
from typing import Any

from homeassistant.util import dt as dt_util

DEFAULT_TRIP_DISTANCE_KM = 100.0
MIN_TRIP_DISTANCE_KM = 1.0
MAX_TRIP_DISTANCE_KM = 2000.0


def default_trip_departure(now: datetime) -> datetime:
    """Return a visible but unconfirmed default for the next local morning."""
    return (now + timedelta(days=1)).replace(
        hour=7, minute=0, second=0, microsecond=0
    )


def trip_draft_departure(history: Any, now: datetime) -> datetime:
    """Return the persisted departure or a safe, unconfirmed default."""
    draft = history.trip_draft if isinstance(history.trip_draft, dict) else {}
    stored = dt_util.parse_datetime(str(draft.get("departure_at", "")))
    if stored is None:
        return default_trip_departure(now)
    return dt_util.as_local(stored)


def trip_draft_distance(history: Any) -> float:
    """Return the persisted distance or a valid display default."""
    draft = history.trip_draft if isinstance(history.trip_draft, dict) else {}
    try:
        distance = float(draft.get("distance_km", DEFAULT_TRIP_DISTANCE_KM))
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_TRIP_DISTANCE_KM
    if not isfinite(distance) or not MIN_TRIP_DISTANCE_KM <= distance <= MAX_TRIP_DISTANCE_KM:
        return DEFAULT_TRIP_DISTANCE_KM
    return distance


def trip_draft_is_ready(history: Any) -> bool:
    """Require both inputs to have been explicitly set since the last submission."""
    draft = history.trip_draft if isinstance(history.trip_draft, dict) else {}
    departure = dt_util.parse_datetime(str(draft.get("departure_at", "")))
    try:
        distance = float(draft.get("distance_km"))
    except (TypeError, ValueError, OverflowError):
        return False
    return bool(
        departure is not None
        and departure.tzinfo is not None
        and isfinite(distance)
        and MIN_TRIP_DISTANCE_KM <= distance <= MAX_TRIP_DISTANCE_KM
        and draft.get("departure_confirmed")
        and draft.get("distance_confirmed")
        and not draft.get("submitted")
    )


def update_trip_draft(history: Any, **updates: Any) -> dict[str, Any]:
    """Update a draft and require a fresh submit after either input changes."""
    draft = dict(history.trip_draft) if isinstance(history.trip_draft, dict) else {}
    draft.update(updates)
    draft["submitted"] = False
    history.set_trip_draft(draft)
    return draft
