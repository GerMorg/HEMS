"""PV forecast verification helpers for chronological, lead-time-aware scoring."""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timedelta
from math import sqrt
from statistics import mean
from typing import Any


def _parse_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else None
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def build_pv_verification_snapshots(
    points: list[dict[str, Any]],
    *,
    issued_at: datetime,
    source: str,
    lead_hours: tuple[int, ...] = (1, 6, 24, 48),
) -> list[dict[str, Any]]:
    """Select forecast values at fixed leads for later comparison with measured PV.

    Forecast timestamps denote the beginning of a model interval. Helios emits
    15-minute buckets; GeoSphere emits one-hour buckets. We preserve that
    interval width so the verifier compares against the matching measured
    interval rather than against an instantaneous reading.
    """
    if issued_at.tzinfo is None:
        return []
    valid_points: list[tuple[datetime, float, int]] = []
    for point in points:
        timestamp = _parse_timestamp(point.get("datetime"))
        try:
            power = float(point.get("watts"))
        except (TypeError, ValueError):
            continue
        if timestamp is None or not 0 <= power <= 100_000:
            continue
        interval_minutes = 15 if point.get("model") == "Helios Forecast" else 60
        valid_points.append((timestamp, power, interval_minutes))

    if not valid_points:
        return []
    valid_points.sort(key=lambda item: item[0])

    snapshots: list[dict[str, Any]] = []
    for lead in lead_hours:
        target = issued_at + timedelta(hours=lead)
        timestamp, power, interval_minutes = min(
            valid_points, key=lambda item: abs((item[0] - target).total_seconds())
        )
        tolerance_minutes = max(8, interval_minutes / 2)
        if abs((timestamp - target).total_seconds()) > tolerance_minutes * 60:
            continue
        snapshots.append(
            {
                "source": source,
                "issued_at": issued_at.isoformat(),
                "valid_at": timestamp.isoformat(),
                "lead_hours": lead,
                "interval_minutes": interval_minutes,
                "predicted_w": round(power, 1),
                "actual_w": None,
                "error_w": None,
                "verified_at": None,
                "normalization_version": 4,
            }
        )
    return snapshots


def verify_pv_forecast_snapshots(
    snapshots: list[dict[str, Any]],
    samples: list[dict[str, Any]],
    *,
    now: datetime,
) -> int:
    """Verify due forecasts using mean measured PV power over the same bucket."""
    if now.tzinfo is None:
        return 0

    observations: list[tuple[float, float]] = []
    for sample in samples:
        timestamp = _parse_timestamp(sample.get("timestamp"))
        raw = sample.get("pv_power_w")
        if timestamp is None or raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if 0 <= value <= 100_000:
            observations.append((timestamp.timestamp(), value))
    observations.sort(key=lambda item: item[0])
    observation_times = [item[0] for item in observations]

    verified = 0
    now_ts = now.timestamp()
    for snapshot in snapshots:
        if snapshot.get("actual_w") is not None:
            continue
        valid_at = _parse_timestamp(snapshot.get("valid_at"))
        if valid_at is None:
            continue
        interval_minutes = int(snapshot.get("interval_minutes", 15))
        start_ts = valid_at.timestamp()
        end_ts = start_ts + interval_minutes * 60
        if now_ts < end_ts + 30:
            continue

        left = bisect_left(observation_times, start_ts)
        right = bisect_left(observation_times, end_ts)
        values = observations[left:right]
        if len(values) < 3:
            continue
        coverage = values[-1][0] - values[0][0]
        if coverage < interval_minutes * 60 * 0.60:
            continue

        actual = sum(value for _, value in values) / len(values)
        predicted = float(snapshot["predicted_w"])
        snapshot["actual_w"] = round(actual, 1)
        snapshot["error_w"] = round(predicted - actual, 1)
        snapshot["verified_at"] = now.isoformat()
        verified += 1
    return verified


def calculate_pv_forecast_metrics(
    snapshots: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return MAE, RMSE, bias and WAPE grouped by source and lead time.

    Scores are omitted until at least four verified model intervals exist.
    WAPE is undefined when all observed production is zero.
    """
    groups: dict[tuple[str, int], list[tuple[float, float]]] = defaultdict(list)
    for snapshot in snapshots:
        # Legacy scores may have been verified against total hybrid-inverter AC
        # output rather than PV-generator production. Keep them out of current
        # source/horizon accuracy metrics.
        if snapshot.get("normalization_version") != 4:
            continue
        if snapshot.get("actual_w") is None or snapshot.get("error_w") is None:
            continue
        try:
            actual = float(snapshot["actual_w"])
            error = float(snapshot["error_w"])
            source = str(snapshot["source"])
            lead = int(snapshot["lead_hours"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= actual <= 100_000 and abs(error) <= 100_000:
            groups[(source, lead)].append((actual, error))

    results: list[dict[str, Any]] = []
    for (source, lead), pairs in sorted(groups.items()):
        if len(pairs) < 4:
            continue
        errors = [error for _, error in pairs]
        actual_sum = sum(actual for actual, _ in pairs)
        results.append(
            {
                "source": source,
                "lead_hours": lead,
                "count": len(pairs),
                "mae_w": round(mean(abs(error) for error in errors), 1),
                "rmse_w": round(sqrt(mean(error * error for error in errors)), 1),
                "bias_w": round(mean(errors), 1),
                "wape_pct": (
                    round(100 * sum(abs(error) for error in errors) / actual_sum, 1)
                    if actual_sum > 0
                    else None
                ),
            }
        )
    return results
