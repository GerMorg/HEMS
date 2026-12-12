"""Calendar-aware, multi-season household load forecasting."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, time
from math import exp, log
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

from .calendar import classify_austrian_day, season_for_date

RECENT_SAMPLE_RETENTION_DAYS = 45
ARCHIVE_PROFILE_RETENTION_DAYS = 400
RECENT_HALF_LIFE_DAYS = 21
ARCHIVE_HALF_LIFE_DAYS = 365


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


def _archive_training_rows(
    daily_profiles: list[dict[str, Any]],
    *,
    now: datetime,
    zone: ZoneInfo,
    retention_days: int,
    recent_days: set[str],
    load_kind: str,
) -> list[tuple[datetime, float, str, bool]]:
    """Expand compact daily averages into one weighted observation per day/slot."""
    cutoff = now.timestamp() - max(1, retention_days) * 86400
    rows: list[tuple[datetime, float, str, bool]] = []
    for profile in daily_profiles:
        day_key = str(profile.get("date", ""))
        if not day_key or day_key in recent_days:
            continue
        try:
            local_day = date.fromisoformat(day_key)
        except ValueError:
            continue
        slots = profile.get("slots")
        if not isinstance(slots, list):
            continue
        for slot_index, values in enumerate(slots[:96]):
            if not isinstance(values, (list, tuple)) or len(values) < 2:
                continue
            value_index, count_index = (2, 3) if load_kind == "total" else (0, 1)
            if len(values) <= count_index:
                continue
            try:
                total_w = float(values[value_index])
                count = int(values[count_index])
            except (TypeError, ValueError, OverflowError):
                continue
            if count <= 0 or not 0 <= total_w <= 100_000 * count:
                continue
            hour, quarter = divmod(slot_index, 4)
            local_stamp = datetime.combine(
                local_day, time(hour=hour, minute=quarter * 15), tzinfo=zone
            )
            if local_stamp.timestamp() < cutoff:
                continue
            rows.append((local_stamp, total_w / count, day_key, True))
    return rows


def predict_quarter_hour_load(
    samples: list[dict[str, Any]],
    now: datetime,
    *,
    slots: int = 288,
    timezone_name: str = "Europe/Vienna",
    retention_days: int = RECENT_SAMPLE_RETENTION_DAYS,
    daily_profiles: list[dict[str, Any]] | None = None,
    region_code: str = "AT-12",
    load_kind: str = "base",
) -> list[dict[str, Any]]:
    """Forecast 15-minute base load from detailed recent samples and compact history.

    Analogue hierarchy:
      1. Same special calendar class (public holiday, school-free day or bridge day).
      2. Same meteorological season and weekday.
      3. Same weekday.
      4. Weekday/weekend class.
      5. All observations for the same quarter-hour, then global fallback.

    Recent samples use a 21-day half-life. Compact archived daily profiles use
    a 365-day half-life, preserving seasonal analogues without retaining a
    year of five-minute records. Confidence is evidence coverage, not a
    probability guarantee.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    try:
        zone = ZoneInfo(timezone_name)
    except Exception:  # noqa: BLE001 - malformed/missing Home Assistant timezone
        zone = ZoneInfo("UTC")

    cutoff = now.timestamp() - max(1, retention_days) * 86400
    recent_rows: list[tuple[datetime, float, str, bool]] = []
    recent_days: set[str] = set()
    for sample in samples:
        timestamp = _parse_timestamp(sample.get("timestamp"))
        raw = sample.get("house_load_w")
        if timestamp is None or raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            continue
        if not (0 <= value <= 100_000):
            continue
        sample_ts = timestamp.timestamp()
        age_seconds = now.timestamp() - sample_ts
        if age_seconds < -300 or sample_ts < cutoff:
            continue
        day_key = timestamp.astimezone(zone).date().isoformat()
        recent_days.add(day_key)
        recent_rows.append((timestamp, value, day_key, False))

    if load_kind not in {"base", "total"}:
        raise ValueError("load_kind must be 'base' or 'total'")
    archived_rows = _archive_training_rows(
        daily_profiles or [],
        now=now,
        zone=zone,
        retention_days=ARCHIVE_PROFILE_RETENTION_DAYS,
        recent_days=recent_days,
        load_kind=load_kind,
    )
    if not recent_rows and not archived_rows:
        return []

    by_weekday_slot: dict[tuple[int, int], list[tuple[float, float, str]]] = defaultdict(list)
    by_daytype_slot: dict[tuple[int, int], list[tuple[float, float, str]]] = defaultdict(list)
    by_season_weekday_slot: dict[
        tuple[str, int, int], list[tuple[float, float, str]]
    ] = defaultdict(list)
    by_special_day_slot: dict[
        tuple[str, str, int, int], list[tuple[float, float, str]]
    ] = defaultdict(list)
    by_slot: dict[int, list[tuple[float, float, str]]] = defaultdict(list)
    all_rows: list[tuple[float, float, str]] = []

    for timestamp, value, day_key, is_archive in [*recent_rows, *archived_rows]:
        age_seconds = max(0.0, now.timestamp() - timestamp.timestamp())
        half_life = ARCHIVE_HALF_LIFE_DAYS if is_archive else RECENT_HALF_LIFE_DAYS
        weight = exp(-log(2) * age_seconds / (half_life * 86400))
        weight = max(weight, 0.01) * (0.65 if is_archive else 1.0)
        local = timestamp.astimezone(zone)
        slot = local.hour * 4 + local.minute // 15
        day_class = classify_austrian_day(local.date(), region_code)
        season = season_for_date(local.date())
        daytype = 1 if local.weekday() >= 5 else 0
        row = (value, weight, day_key)
        by_weekday_slot[(local.weekday(), slot)].append(row)
        by_daytype_slot[(daytype, slot)].append(row)
        by_season_weekday_slot[(season, local.weekday(), slot)].append(row)
        if day_class in {
            "public_holiday",
            "school_free_day",
            "regional_school_holiday",
            "school_holiday",
            "bridge_day",
        }:
            by_special_day_slot[
                (day_class, season, local.weekday(), slot)
            ].append(row)
        by_slot[slot].append(row)
        all_rows.append(row)

    unique_days = len({row[2] for row in all_rows})
    start_epoch = int(now.timestamp() // 900) * 900 + 900
    predictions: list[dict[str, Any]] = []

    for index in range(max(1, min(slots, 672))):
        timestamp = datetime.fromtimestamp(start_epoch + index * 900, UTC).astimezone(zone)
        slot = timestamp.hour * 4 + timestamp.minute // 15
        weekday = timestamp.weekday()
        daytype = 1 if weekday >= 5 else 0
        day_class = classify_austrian_day(timestamp.date(), region_code)
        season = season_for_date(timestamp.date())

        candidates: list[tuple[float, float, str]] = []
        source = "all_days_quarter_hour"
        if day_class in {
            "public_holiday",
            "school_free_day",
            "regional_school_holiday",
            "school_holiday",
            "bridge_day",
        }:
            special = by_special_day_slot[
                (day_class, season, weekday, slot)
            ]
            if len({row[2] for row in special}) >= 2:
                candidates = special
                source = f"{day_class}_analogue"
        if not candidates:
            seasonal = by_season_weekday_slot[(season, weekday, slot)]
            if len({row[2] for row in seasonal}) >= 3:
                candidates = seasonal
                source = "season_weekday_quarter_hour"
        if not candidates:
            weekday_rows = by_weekday_slot[(weekday, slot)]
            if len({row[2] for row in weekday_rows}) >= 3:
                candidates = weekday_rows
                source = "weekday_quarter_hour"
        if not candidates:
            daytype_rows = by_daytype_slot[(daytype, slot)]
            if len({row[2] for row in daytype_rows}) >= 3:
                candidates = daytype_rows
                source = "weekday_weekend_quarter_hour"
        if not candidates:
            candidates = by_slot[slot]
            source = "all_days_quarter_hour"
        if not candidates:
            candidates = all_rows
            source = "global_fallback"

        weighted_values = [(value, weight) for value, weight, _ in candidates]
        base_p10 = _weighted_quantile(weighted_values, 0.10)
        base_p50 = _weighted_quantile(weighted_values, 0.50)
        base_p90 = _weighted_quantile(weighted_values, 0.90)

        recent_cutoff = now.timestamp() - 7 * 86400
        recent = []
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
        sample_factor = min(1.0, len(candidates) / max(1, support_days))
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
                "support_days": support_days,
                "confidence_pct": confidence,
                "source": source,
                "status": status,
                "calendar_class": day_class,
                "season": season,
            }
        )
    return predictions


def summarise_daily_forecast(
    predictions: list[dict[str, Any]],
    *,
    timezone_name: str = "Europe/Vienna",
) -> list[dict[str, Any]]:
    """Aggregate quarter-hour forecast points into DST-aware local-day summaries."""
    try:
        zone = ZoneInfo(timezone_name)
    except Exception:  # noqa: BLE001
        zone = ZoneInfo("UTC")
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in predictions:
        timestamp = _parse_timestamp(item.get("datetime"))
        if timestamp is None:
            continue
        grouped[timestamp.astimezone(zone).date().isoformat()].append(item)

    result = []
    for day_key, rows in sorted(grouped.items()):
        hours = len(rows) * 0.25
        if hours <= 0:
            continue
        energy_kwh = sum(float(row["power_w"]) for row in rows) * 0.25 / 1000
        result.append(
            {
                "date": day_key,
                "energy_kwh": round(energy_kwh, 3),
                "average_power_w": round(energy_kwh * 1000 / hours, 1),
                "p10_energy_kwh": round(
                    sum(float(row["p10_w"]) for row in rows) * 0.25 / 1000, 3
                ),
                "p90_energy_kwh": round(
                    sum(float(row["p90_w"]) for row in rows) * 0.25 / 1000, 3
                ),
                "confidence_pct": round(
                    min(float(row["confidence_pct"]) for row in rows), 1
                ),
                "calendar_class": rows[0].get("calendar_class"),
                "season": rows[0].get("season"),
                "forecast_slots": len(rows),
                "forecast_hours": round(hours, 2),
            }
        )
    return result


def summarise_hourly_forecast(
    predictions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Aggregate a quarter-hour horizon into complete, consecutive hourly blocks."""
    result: list[dict[str, Any]] = []
    for index in range(0, min(len(predictions), 288), 4):
        rows = predictions[index : index + 4]
        if len(rows) < 4:
            break
        try:
            powers = [float(row["power_w"]) for row in rows]
            p10 = [float(row["p10_w"]) for row in rows]
            p90 = [float(row["p90_w"]) for row in rows]
        except (KeyError, TypeError, ValueError):
            continue
        sources = {str(row.get("source")) for row in rows}
        result.append(
            {
                "datetime": rows[0].get("datetime"),
                "power_w": round(sum(powers) / 4, 1),
                "p10_w": round(sum(p10) / 4, 1),
                "p90_w": round(sum(p90) / 4, 1),
                "confidence_pct": round(
                    min(float(row.get("confidence_pct", 0.0)) for row in rows), 1
                ),
                "support_days": min(int(row.get("support_days", 0)) for row in rows),
                "source": next(iter(sources)) if len(sources) == 1 else "mixed_sources",
            }
        )
    return result


def predict_hourly_load(
    samples: list[dict],
    now: datetime,
    *,
    hours: int = 24,
    timezone_name: str = "Europe/Vienna",
    daily_profiles: list[dict[str, Any]] | None = None,
    region_code: str = "AT-12",
) -> list[dict[str, int | float | str | None]]:
    """Compatibility wrapper using the quarter-hour model and hourly averaging."""
    quarter_hour = predict_quarter_hour_load(
        samples,
        now,
        slots=max(4, min(hours, 168)) * 4,
        timezone_name=timezone_name,
        daily_profiles=daily_profiles,
        region_code=region_code,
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
