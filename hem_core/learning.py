"""Small, transparent baseline learner for household load profiles."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo


def _parse_timestamp(value: str | datetime) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=ZoneInfo("UTC"))
    return parsed


def predict_hourly_load(
    samples: list[dict],
    now: datetime,
    *,
    hours: int = 24,
    timezone_name: str = "Europe/Vienna",
) -> list[dict[str, int | float | str | None]]:
    """Predict hourly house load from weekday/hour medians of observed samples.

    A weekday/hour profile is used after three observations. Until then, the
    learner falls back to the same hour across all weekdays, then to the global
    median. Missing or invalid observations are ignored.
    """
    zone = ZoneInfo(timezone_name)
    by_weekday_hour: dict[tuple[int, int], list[float]] = defaultdict(list)
    by_hour: dict[int, list[float]] = defaultdict(list)
    all_values: list[float] = []

    for sample in samples:
        raw = sample.get("house_load_w")
        timestamp = _parse_timestamp(sample.get("timestamp", ""))
        if raw is None or timestamp is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value < 0:
            continue
        local = timestamp.astimezone(zone)
        by_weekday_hour[(local.weekday(), local.hour)].append(value)
        by_hour[local.hour].append(value)
        all_values.append(value)

    if not all_values:
        return []

    start = now.astimezone(zone).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    predictions: list[dict[str, int | float | str | None]] = []
    for offset in range(hours):
        target = start + timedelta(hours=offset)
        weekday_hour_values = by_weekday_hour[(target.weekday(), target.hour)]
        hour_values = by_hour[target.hour]

        if len(weekday_hour_values) >= 3:
            chosen = weekday_hour_values
            source = "weekday_hour_median"
        elif hour_values:
            chosen = hour_values
            source = "hour_median"
        else:
            chosen = all_values
            source = "global_median"

        predictions.append(
            {
                "timestamp": target.isoformat(),
                "power_w": round(median(chosen), 1),
                "source": source,
                "sample_count": len(chosen),
            }
        )
    return predictions
