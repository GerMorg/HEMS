"""Data-driven household load forecasting with explicit warm-up and confidence."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from math import exp, log
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo


def _parse_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _clamp(value: float, lower: float, upper: float) -> float:
    return min(upper, max(lower, value))


def _weighted_quantile(values: list[tuple[float, float]], quantile: float) -> float:
    """Compute a deterministic weighted quantile."""
    ordered = sorted(values, key=lambda item: item[0])
    total_weight = sum(weight for _, weight in ordered)
    if not ordered:
        return 0.0
    if total_weight <= 0:
        return median(value for value, _ in ordered)
    threshold = _clamp(quantile, 0.0, 1.0) * total_weight
    cumulative = 0.0
    for value, weight in ordered:
        cumulative += weight
        if cumulative >= threshold:
            return value
    return ordered[-1][0]


def predict_quarter_hour_load(
    samples: list[dict[str, Any]],
    now: datetime,
    *,
    slots: int = 288,
    timezone_name: str = "Europe/Vienna",
    retention_days: int = 45,
) -> list[dict[str, Any]]:
    """Forecast 15-minute household base load from measured historical analogues.

    Preference order:
      1. Same weekday and quarter-hour.
      2. Weekday/weekend class and quarter-hour.
      3. All days at the same quarter-hour.
      4. Global fallback, only if no same-time observations exist.

    Samples receive a 21-day exponential recency half-life. The optional
    seven-day level correction is capped to ±20%. Quantile ranges remain
    empirical sample ranges, not probability guarantees.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    try:
        zone = ZoneInfo(timezone_name)
    except Exception:  # noqa: BLE001 - malformed or missing system timezone
        zone = ZoneInfo("UTC")

    cutoff = now.timestamp() - max(1, retention_days) * 86400
    by_weekday_slot: dict[tuple[int, int], list[tuple[float, float, str]]] = defaultdict(list)
    by_daytype_slot: dict[tuple[int, int], list[tuple[float, float, str]]] = defaultdict(list)
    by_slot: dict[int, list[tuple[float, float, str]]] = defaultdict(list)
    all_rows: list[tuple[float, float, str]] = []

    for sample in samples:
        timestamp = _parse_timestamp(sample.get("timestamp"))
        raw = sample.get("house_load_w")
        if timestamp is None or raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if not (0 <= value <= 100_000):
            continue
        sample_ts = timestamp.timestamp()
        age_seconds = now.timestamp() - sample_ts
        if age_seconds < -300 or sample_ts < cutoff:
            continue

        local = timestamp.astimezone(zone)
        slot = local.hour * 4 + local.minute // 15
        daytype = 1 if local.weekday() >= 5 else 0
        day_key = local.date().isoformat()
        weight = exp(-log(2) * max(0.0, age_seconds) / (21 * 86400))
        row = (value, max(weight, 0.01), day_key)
        by_weekday_slot[(local.weekday(), slot)].append(row)
        by_daytype_slot[(daytype, slot)].append(row)
        by_slot[slot].append(row)
        all_rows.append(row)

    if not all_rows:
        return []

    unique_days = len({row[2] for row in all_rows})
    start_epoch = int(now.timestamp() // 900) * 900 + 900
    predictions: list[dict[str, Any]] = []

    for index in range(max(1, min(slots, 672))):
        timestamp = datetime.fromtimestamp(
            start_epoch + index * 900, UTC
        ).astimezone(zone)
        slot = timestamp.hour * 4 + timestamp.minute // 15
        weekday = timestamp.weekday()
        daytype = 1 if weekday >= 5 else 0

        candidates = by_weekday_slot[(weekday, slot)]
        source = "weekday_quarter_hour"
        if len({row[2] for row in candidates}) < 3:
            candidates = by_daytype_slot[(daytype, slot)]
            source = "weekday_weekend_quarter_hour"
        if len({row[2] for row in candidates}) < 3:
            candidates = by_slot[slot]
            source = "all_days_quarter_hour"
        if not candidates:
            candidates = all_rows
            source = "global_fallback"

        weighted_values = [(value, weight) for value, weight, _ in candidates]
        base_p10 = _weighted_quantile(weighted_values, 0.10)
        base_p50 = _weighted_quantile(weighted_values, 0.50)
        base_p90 = _weighted_quantile(weighted_values, 0.90)

        # A capped 7-day level correction adapts to changed occupancy/season.
        recent_cutoff = now.timestamp() - 7 * 86400
        recent: list[tuple[float, float]] = []
        for value, weight, day_key in candidates:
            try:
                sample_day = datetime.fromisoformat(day_key).replace(
                    tzinfo=zone
                ).timestamp()
            except ValueError:
                continue
            if sample_day >= recent_cutoff:
                recent.append((value, weight))

        correction = 1.0
        if len(recent) >= 4 and base_p50 > 50:
            recent_median = _weighted_quantile(recent, 0.50)
            correction = _clamp(recent_median / base_p50, 0.80, 1.20)

        p10 = max(0.0, base_p10 * correction)
        p50 = max(0.0, base_p50 * correction)
        p90 = max(p50, base_p90 * correction)

        support_days = len({row[2] for row in candidates})
        support_factor = min(1.0, support_days / 8.0)
        # HEMS samples every five minutes: approximately three records/day
        # can fall into each quarter-hour slot. Scale evidence accordingly.
        expected_samples = max(3, support_days * 2)
        sample_factor = min(1.0, len(candidates) / expected_samples)
        spread_factor = 1.0
        if p50 > 50:
            spread_ratio = (p90 - p10) / p50
            spread_factor = _clamp(1.0 - spread_ratio * 0.7, 0.2, 1.0)

        confidence = round(100 * support_factor * sample_factor * spread_factor, 1)
        status = (
            "warming_up"
            if unique_days < 7
            else "learning"
            if confidence < 60
            else "established"
        )

        predictions.append(
            {
                "datetime": timestamp.isoformat(),
                "power_w": round(p50, 1),
                "p10_w": round(p10, 1),
                "p90_w": round(p90, 1),
                "sample_count": len(candidates),
                "support_days": support_days,
                "confidence_pct": confidence,
                "source": source,
                "status": status,
            }
        )
    return predictions


def predict_hourly_load(
    samples: list[dict],
    now: datetime,
    *,
    hours: int = 24,
    timezone_name: str = "Europe/Vienna",
) -> list[dict[str, int | float | str | None]]:
    """Compatibility wrapper using the quarter-hour model and hourly averaging."""
    quarter_hour = predict_quarter_hour_load(
        samples,
        now,
        slots=max(4, min(hours, 168)) * 4,
        timezone_name=timezone_name,
    )
    result: list[dict[str, int | float | str | None]] = []
    for index in range(0, len(quarter_hour), 4):
        chunk = quarter_hour[index : index + 4]
        if len(chunk) < 4:
            break
        result.append(
            {
                "timestamp": chunk[0]["datetime"],
                "power_w": round(
                    sum(float(item["power_w"]) for item in chunk) / 4, 1
                ),
                "source": str(chunk[0]["source"]),
                "sample_count": sum(int(item["sample_count"]) for item in chunk),
            }
        )
    return result
