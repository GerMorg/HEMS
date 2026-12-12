"""Calendar-aware, seasonal and multi-horizon household load forecasting."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from math import exp, isfinite, log
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .calendar_features import austrian_day_context


def _parse_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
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
    if not ordered:
        return 0.0
    total_weight = sum(weight for _, weight in ordered)
    if total_weight <= 0:
        return median(value for value, _ in ordered)
    threshold = _clamp(quantile, 0.0, 1.0) * total_weight
    cumulative = 0.0
    for value, weight in ordered:
        cumulative += weight
        if cumulative >= threshold:
            return value
    return ordered[-1][0]


def _day_bucket(context: dict[str, object]) -> str:
    """Group weekends and explicitly non-working days without assuming their demand."""
    return (
        "non_working"
        if context.get("is_day_off") or context.get("is_weekend")
        else "working_day"
    )


def predict_quarter_hour_load(
    samples: list[dict[str, Any]],
    now: datetime,
    *,
    slots: int = 288,
    timezone_name: str = "Europe/Vienna",
    retention_days: int = 730,
    state: str = "unknown",
    calendar_days_off: dict[date, str] | None = None,
) -> list[dict[str, Any]]:
    """Forecast 15-minute household load from timestamped, measured analogues.

    Preference order is same day class and season, same day class, work/non-work
    class and season, weekday/season, same weekday, work/non-work class, then
    all observations for the same quarter-hour. Rare holidays therefore fall
    back to weekend-like data until enough local examples exist.

    Seasonal analogues use a 120-day recency half-life; broad fallbacks use
    45 days. Quantiles are empirical ranges, not calibrated probabilities.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        zone = ZoneInfo("UTC")

    cutoff = now.timestamp() - max(1, retention_days) * 86400
    by_class_season_slot: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
    by_class_slot: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    by_bucket_season_slot: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
    by_weekday_season_slot: dict[tuple[int, str, int], list[dict[str, Any]]] = defaultdict(list)
    by_weekday_slot: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    by_bucket_slot: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    by_slot: dict[int, list[dict[str, Any]]] = defaultdict(list)
    all_rows: list[dict[str, Any]] = []

    for sample in samples:
        timestamp = _parse_timestamp(sample.get("timestamp"))
        raw = sample.get("house_load_w")
        if timestamp is None or raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            continue
        if not isfinite(value) or not 0 <= value <= 100_000:
            continue
        age_seconds = now.timestamp() - timestamp.timestamp()
        if age_seconds < -300 or timestamp.timestamp() < cutoff:
            continue

        local = timestamp.astimezone(zone)
        local_day = local.date()
        context = austrian_day_context(local_day, state, calendar_days_off)
        slot = local.hour * 4 + local.minute // 15
        day_class = str(context["day_class"])
        season = str(context["season"])
        bucket = _day_bucket(context)
        row = {
            "value": value,
            "timestamp": timestamp,
            "day_key": local_day.isoformat(),
            "day_class": day_class,
            "season": season,
            "bucket": bucket,
            "weekday": local.weekday(),
        }
        by_class_season_slot[(day_class, season, slot)].append(row)
        by_class_slot[(day_class, slot)].append(row)
        by_bucket_season_slot[(bucket, season, slot)].append(row)
        by_weekday_season_slot[(local.weekday(), season, slot)].append(row)
        by_weekday_slot[(local.weekday(), slot)].append(row)
        by_bucket_slot[(bucket, slot)].append(row)
        by_slot[slot].append(row)
        all_rows.append(row)

    if not all_rows:
        return []

    unique_days = len({row["day_key"] for row in all_rows})
    start_epoch = int(now.timestamp() // 900) * 900 + 900
    predictions: list[dict[str, Any]] = []

    def support_days(rows: list[dict[str, Any]]) -> int:
        return len({row["day_key"] for row in rows})

    for index in range(max(1, min(slots, 672))):
        timestamp = datetime.fromtimestamp(start_epoch + index * 900, UTC).astimezone(zone)
        local_day = timestamp.date()
        slot = timestamp.hour * 4 + timestamp.minute // 15
        context = austrian_day_context(local_day, state, calendar_days_off)
        day_class = str(context["day_class"])
        season = str(context["season"])
        bucket = _day_bucket(context)
        weekday = timestamp.weekday()

        if day_class == "weekday":
            options = [
                (by_weekday_season_slot[(weekday, season, slot)], "weekday_season"),
                (by_weekday_slot[(weekday, slot)], "weekday_quarter_hour"),
                (
                    by_bucket_season_slot[(bucket, season, slot)],
                    "workday_class_season",
                ),
                (by_bucket_slot[(bucket, slot)], "workday_class"),
                (by_slot[slot], "all_days_quarter_hour"),
                (all_rows, "global_fallback"),
            ]
        else:
            options = [
                (by_class_season_slot[(day_class, season, slot)], "day_class_season"),
                (by_class_slot[(day_class, slot)], "day_class"),
                (
                    by_bucket_season_slot[(bucket, season, slot)],
                    "workday_class_season",
                ),
                (by_weekday_season_slot[(weekday, season, slot)], "weekday_season"),
                (by_weekday_slot[(weekday, slot)], "weekday_quarter_hour"),
                (by_bucket_slot[(bucket, slot)], "workday_class"),
                (by_slot[slot], "all_days_quarter_hour"),
                (all_rows, "global_fallback"),
            ]
        candidates: list[dict[str, Any]] = []
        source = "global_fallback"
        for rows, candidate_source in options:
            # At least two separate days are required for specialised day classes.
            required_days = 2 if candidate_source in {
                "day_class_season",
                "day_class",
                "workday_class_season",
                "weekday_season",
            } else 1
            if rows and support_days(rows) >= required_days:
                candidates = rows
                source = candidate_source
                break
        if not candidates:
            candidates = all_rows

        use_seasonal_half_life = source in {
            "day_class_season",
            "workday_class_season",
            "weekday_season",
        }
        half_life_days = 120 if use_seasonal_half_life else 45
        weighted: list[tuple[float, float]] = []
        for row in candidates:
            age_days = max(
                0.0, (now.timestamp() - row["timestamp"].timestamp()) / 86400
            )
            weight = max(0.01, exp(-log(2) * age_days / half_life_days))
            weighted.append((float(row["value"]), weight))

        p10 = _weighted_quantile(weighted, 0.10)
        p50 = _weighted_quantile(weighted, 0.50)
        p90 = _weighted_quantile(weighted, 0.90)

        # A capped 7-day level correction adapts to changing occupancy/season.
        recent_cutoff = now.timestamp() - 7 * 86400
        recent = [
            (float(row["value"]), weight)
            for row, (_, weight) in zip(candidates, weighted, strict=True)
            if row["timestamp"].timestamp() >= recent_cutoff
        ]
        correction = 1.0
        if len(recent) >= 4 and p50 > 50:
            correction = _clamp(_weighted_quantile(recent, 0.50) / p50, 0.80, 1.20)

        p10 = max(0.0, p10 * correction)
        p50 = max(0.0, p50 * correction)
        p90 = max(p50, p90 * correction)
        days = support_days(candidates)
        support_factor = min(1.0, days / 8.0)
        expected_samples = max(1, days)
        sample_factor = min(1.0, len(candidates) / expected_samples)
        spread_factor = 1.0
        if p50 > 50:
            spread_factor = _clamp(1.0 - ((p90 - p10) / p50) * 0.7, 0.2, 1.0)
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
                "support_days": days,
                "confidence_pct": confidence,
                "source": source,
                "status": status,
                "day_class": day_class,
                "season": season,
                "holiday_name": context.get("holiday_name"),
                "is_day_off": bool(context.get("is_day_off")),
            }
        )
    return predictions


def aggregate_load_forecast(
    quarter_hour_forecast: list[dict[str, Any]],
    *,
    timezone_name: str = "Europe/Vienna",
    bucket: str = "hour",
) -> list[dict[str, Any]]:
    """Aggregate quarter-hour forecast values to local-hour or local-day energy."""
    if bucket not in {"hour", "day"}:
        raise ValueError("bucket must be 'hour' or 'day'")
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        zone = ZoneInfo("UTC")

    grouped: dict[str, dict[str, Any]] = {}
    for item in quarter_hour_forecast:
        timestamp = _parse_timestamp(item.get("datetime"))
        if timestamp is None:
            continue
        local = timestamp.astimezone(zone)
        if bucket == "hour":
            key = local.strftime("%Y-%m-%dT%H") + f"[fold={local.fold}]"
            expected_slots = 4
        else:
            key = local.date().isoformat()
            day_start = datetime.combine(local.date(), datetime.min.time(), tzinfo=zone)
            next_start = datetime.combine(
                local.date() + timedelta(days=1), datetime.min.time(), tzinfo=zone
            )
            expected_slots = round(
                (next_start.astimezone(UTC) - day_start.astimezone(UTC)).total_seconds()
                / 900
            )
        row = grouped.setdefault(
            key,
            {
                "timestamp": timestamp.isoformat(),
                "energy_kwh": 0.0,
                "p10_kwh": 0.0,
                "p90_kwh": 0.0,
                "slot_count": 0,
                "expected_slots": expected_slots,
                "confidence": [],
                "support_days": [],
                "day_classes": set(),
            },
        )
        row["energy_kwh"] += max(0.0, float(item.get("power_w") or 0.0)) * 0.25 / 1000
        row["p10_kwh"] += max(0.0, float(item.get("p10_w") or 0.0)) * 0.25 / 1000
        row["p90_kwh"] += max(0.0, float(item.get("p90_w") or 0.0)) * 0.25 / 1000
        row["slot_count"] += 1
        row["confidence"].append(float(item.get("confidence_pct") or 0.0))
        row["support_days"].append(int(item.get("support_days") or 0))
        row["day_classes"].add(str(item.get("day_class") or "unknown"))

    result = []
    for row in sorted(grouped.values(), key=lambda item: item["timestamp"]):
        expected = max(1, int(row["expected_slots"]))
        count = int(row["slot_count"])
        result.append(
            {
                "timestamp": row["timestamp"],
                "energy_kwh": round(row["energy_kwh"], 3),
                "p10_kwh": round(row["p10_kwh"], 3),
                "p90_kwh": round(max(row["p10_kwh"], row["p90_kwh"]), 3),
                "coverage_pct": round(min(100.0, 100.0 * count / expected), 1),
                "confidence_pct": round(
                    sum(row["confidence"]) / len(row["confidence"]), 1
                ),
                "support_days": min(row["support_days"]) if row["support_days"] else 0,
                "slot_count": count,
                "day_classes": sorted(row["day_classes"]),
                "range_method": (
                    "sum_of_empirical_interval_quantiles_not_calibrated"
                ),
            }
        )
    return result


def predict_hourly_load(
    samples: list[dict[str, Any]],
    now: datetime,
    *,
    hours: int = 24,
    timezone_name: str = "Europe/Vienna",
    state: str = "unknown",
) -> list[dict[str, int | float | str | None]]:
    """Compatibility wrapper aggregating successive four-quarter blocks."""
    quarter_hour = predict_quarter_hour_load(
        samples,
        now,
        slots=max(1, min(hours, 168)) * 4,
        timezone_name=timezone_name,
        state=state,
    )
    result: list[dict[str, int | float | str | None]] = []
    for index in range(0, len(quarter_hour), 4):
        chunk = quarter_hour[index : index + 4]
        if len(chunk) < 4:
            break
        result.append(
            {
                "timestamp": str(chunk[0]["datetime"]),
                "power_w": round(
                    sum(float(item["power_w"]) for item in chunk) / 4, 1
                ),
                "source": str(chunk[0]["source"]),
                "sample_count": sum(int(item["sample_count"]) for item in chunk),
            }
        )
    return result
