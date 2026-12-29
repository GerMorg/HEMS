"""Mileage-based, GO-E-boundary mobility learning and energy helpers."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from math import ceil, isfinite
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _timestamp(value: Any) -> datetime | None:
    """Parse an aware ISO timestamp; naive values are not safe for learning."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else None
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _odometer(value: Any) -> float | None:
    """Return a finite, non-negative kilometre reading."""
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if isfinite(parsed) and 0 <= parsed <= 2_000_000 else None


def _is_weekday(value: date) -> bool:
    return value.weekday() < 5


def _trip_distance(start: float | None, end: float | None) -> float | None:
    """Reject missing, reversed, implausible or effectively unchanged mileage."""
    if start is None or end is None:
        return None
    distance = end - start
    if not 0.5 <= distance <= 1000:
        return None
    return round(distance, 1)


def infer_next_trip_plan(
    samples: list[dict[str, Any]],
    *,
    now: datetime,
    timezone_name: str,
    buffer_pct: float = 5.0,
    retention_days: int = 45,
    minimum_support: int = 3,
) -> dict[str, Any]:
    """Learn departure patterns and journey distance from GO-E plug events + odometer.

    Vehicle SoC is intentionally ignored. A journey starts when the GO-E
    connection signal changes from connected to disconnected and ends when it
    reconnects. Only a genuinely newer, monotonically increasing odometer
    reading can label the travelled distance. Delayed mileage reports may
    arrive during the unplugged interval or after reconnecting.
    """
    diagnostics = {
        "connection_sample_count": 0,
        "departure_transition_count": 0,
        "departure_odometer_support_count": 0,
        "departures_without_odometer_count": 0,
        "reconnect_transition_count": 0,
        "odometer_update_count": 0,
        "completed_trip_support": 0,
        "pending_return_odometer_count": 0,
        "rejected_trip_distances_count": 0,
        "matching_completed_trip_support": 0,
    }
    if now.tzinfo is None:
        return {
            "status": "timezone_unavailable",
            "departure_at": None,
            "target_distance_km": None,
            "departure_support": 0,
            "minimum_support": minimum_support,
            "reason": "A timezone-aware current time is required.",
            **diagnostics,
        }

    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        zone = ZoneInfo("UTC")

    cutoff = now.astimezone(UTC) - timedelta(days=retention_days)
    ordered: list[
        tuple[datetime, bool, float | None, datetime | None, datetime]
    ] = []
    for sample in samples:
        stamp = _timestamp(sample.get("timestamp"))
        connected = sample.get("ev_connected")
        mileage = _odometer(sample.get("ev_odometer_km"))
        mileage_stamp = _timestamp(sample.get("ev_odometer_updated_at"))
        if (
            stamp is None
            or stamp.astimezone(UTC) < cutoff
            or not isinstance(connected, bool)
        ):
            continue
        stamp_utc = stamp.astimezone(UTC)
        mileage_stamp_utc = (
            mileage_stamp.astimezone(UTC) if mileage_stamp is not None else None
        )
        if (
            mileage_stamp_utc is not None
            and mileage_stamp_utc > stamp_utc + timedelta(seconds=60)
        ):
            mileage_stamp_utc = None
        connection_stamp = _timestamp(sample.get("ev_connected_updated_at"))
        connection_stamp_utc = (
            connection_stamp.astimezone(UTC)
            if connection_stamp is not None
            else stamp_utc
        )
        if connection_stamp_utc > stamp_utc + timedelta(seconds=60):
            connection_stamp_utc = stamp_utc
        ordered.append((
            stamp_utc,
            connected,
            mileage,
            mileage_stamp_utc,
            connection_stamp_utc,
        ))
    ordered.sort(key=lambda item: item[0])
    diagnostics["connection_sample_count"] = len(ordered)

    departures: list[datetime] = []
    completed_trips: list[tuple[datetime, float]] = []
    previous_connected: bool | None = None
    latest_odometer: float | None = None
    latest_odometer_at: datetime | None = None
    open_trip: dict[str, Any] | None = None

    def finish_trip() -> None:
        nonlocal open_trip
        if open_trip is None:
            return
        distance = _trip_distance(
            open_trip.get("start_odometer_km"),
            open_trip.get("end_odometer_km"),
        )
        if distance is None:
            diagnostics["rejected_trip_distances_count"] += 1
        else:
            completed_trips.append((open_trip["departure_at"], distance))
        open_trip = None

    for _stamp, connected, mileage, mileage_at, connection_at in ordered:
        new_odometer = False
        if mileage is not None and mileage_at is not None:
            if latest_odometer_at is None or mileage_at > latest_odometer_at:
                if latest_odometer is None or mileage >= latest_odometer - 0.1:
                    latest_odometer = mileage
                    latest_odometer_at = mileage_at
                    diagnostics["odometer_update_count"] += 1
                    new_odometer = True

        if previous_connected is True and not connected:
            # A return odometer can arrive late. If the car has already
            # reconnected and the newer report is first observed at the next
            # unplug boundary, close that pending previous trip before
            # replacing open_trip with the new departure.
            if (
                open_trip is not None
                and open_trip.get("reconnect_at") is not None
                and new_odometer
                and open_trip.get("start_odometer_at") is not None
                and latest_odometer_at is not None
                and latest_odometer_at > open_trip["start_odometer_at"]
                # A report timestamp after the next physical unplug cannot be
                # assigned to the previous journey: it may already include
                # distance from the newly started trip.
                and latest_odometer_at <= connection_at + timedelta(seconds=60)
            ):
                open_trip["end_odometer_km"] = latest_odometer
                open_trip["end_odometer_at"] = latest_odometer_at
                finish_trip()

            # A stale odometer remains a useful total mileage value while the
            # car is parked. Bound it to the retained history, not to the VW
            # cloud's short live-control freshness window.
            start_is_valid = (
                latest_odometer is not None
                and latest_odometer_at is not None
                and latest_odometer_at <= connection_at + timedelta(seconds=60)
                and connection_at - latest_odometer_at <= timedelta(days=retention_days)
            )
            start_value = latest_odometer if start_is_valid else None
            start_at = latest_odometer_at if start_is_valid else None
            departures.append(connection_at)
            diagnostics["departure_transition_count"] += 1
            if start_value is None:
                diagnostics["departures_without_odometer_count"] += 1
            else:
                diagnostics["departure_odometer_support_count"] += 1
            open_trip = {
                "departure_at": connection_at,
                "start_odometer_km": start_value,
                "start_odometer_at": start_at,
                "reconnect_at": None,
                "end_odometer_km": None,
                "end_odometer_at": None,
            }
        elif previous_connected is False and connected and open_trip is not None:
            duration = connection_at - open_trip["departure_at"]
            if timedelta(0) < duration <= timedelta(days=3):
                open_trip["reconnect_at"] = connection_at
                diagnostics["reconnect_transition_count"] += 1
                if (
                    latest_odometer is not None
                    and latest_odometer_at is not None
                    and open_trip.get("start_odometer_at") is not None
                    and latest_odometer_at > open_trip["start_odometer_at"]
                ):
                    open_trip["end_odometer_km"] = latest_odometer
                    open_trip["end_odometer_at"] = latest_odometer_at
                if open_trip.get("end_odometer_km") is not None:
                    finish_trip()
            else:
                open_trip = None

        # Odometer may be reported while unplugged or several hours after
        # reconnect. Store the latest genuine increment and close exactly once.
        if (
            open_trip is not None
            and new_odometer
            and open_trip.get("start_odometer_at") is not None
            and latest_odometer_at is not None
            and latest_odometer_at > open_trip["start_odometer_at"]
        ):
            open_trip["end_odometer_km"] = latest_odometer
            open_trip["end_odometer_at"] = latest_odometer_at
            if open_trip.get("reconnect_at") is not None and connected:
                finish_trip()

        previous_connected = connected

    if open_trip is not None and open_trip.get("reconnect_at") is not None:
        diagnostics["pending_return_odometer_count"] = 1
    diagnostics["completed_trip_support"] = len(completed_trips)

    now_local = now.astimezone(zone)
    next_departure: datetime | None = None
    departure_support = 0
    departure_group: str | None = None
    matching_departures: list[datetime] = []
    for day_offset in range(8):
        candidate_date = now_local.date() + timedelta(days=day_offset)
        group = "weekday" if _is_weekday(candidate_date) else "weekend"
        matching_departures = [
            stamp.astimezone(zone)
            for stamp in departures
            if ("weekday" if _is_weekday(stamp.astimezone(zone).date()) else "weekend")
            == group
        ]
        if len(matching_departures) < minimum_support:
            continue
        minutes = [stamp.hour * 60 + stamp.minute for stamp in matching_departures[-28:]]
        typical_minute = int(median(minutes))
        hour, minute = divmod(typical_minute, 60)
        candidate = datetime.combine(
            candidate_date, time(hour=hour, minute=minute), tzinfo=zone
        )
        if candidate > now_local + timedelta(minutes=15):
            next_departure = candidate
            departure_support = len(matching_departures)
            departure_group = group
            break

    if next_departure is None:
        return {
            "status": "warming_up",
            "departure_at": None,
            "target_distance_km": None,
            "departure_support": len(departures),
            "minimum_support": minimum_support,
            "reason": (
                "Mobility learning uses GO-E plug/unplug events and the ID.4 "
                "odometer only. A stable departure pattern needs at least "
                f"{minimum_support} matching departures."
            ),
            **diagnostics,
        }

    matching_distances = [
        distance
        for stamp, distance in completed_trips
        if (
            "weekday" if _is_weekday(stamp.astimezone(zone).date()) else "weekend"
        )
        == departure_group
    ]
    if len(matching_distances) < minimum_support:
        matching_distances = [distance for _, distance in completed_trips[-12:]]
    diagnostics["matching_completed_trip_support"] = len(matching_distances)
    if len(matching_distances) < minimum_support:
        return {
            "status": "warming_up",
            "departure_at": next_departure.isoformat(),
            "target_distance_km": None,
            "departure_support": departure_support,
            "minimum_support": minimum_support,
            "reason": (
                "A departure pattern is available, but mobility learning needs "
                f"at least {minimum_support} completed trips with newer odometer "
                "readings after GO-E reconnect."
            ),
            **diagnostics,
        }

    typical_distance = float(median(matching_distances[-12:]))
    return {
        "status": "learned",
        "source": "mobility_history",
        "departure_at": next_departure.isoformat(),
        "target_distance_km": round(typical_distance, 1),
        "median_trip_distance_km": round(typical_distance, 1),
        "departure_support": departure_support,
        "minimum_support": minimum_support,
        "day_group": departure_group,
        "target_energy_buffer_pct": round(max(0.0, min(20.0, buffer_pct)), 1),
        **diagnostics,
    }


def required_trip_charge_energy_wh(
    *,
    distance_km: float,
    consumption_kwh_per_100km: float,
    charging_efficiency_pct: float = 90.0,
    buffer_pct: float = 5.0,
) -> float | None:
    """Convert journey distance to conservative AC wallbox energy, without SoC."""
    try:
        distance = float(distance_km)
        consumption = float(consumption_kwh_per_100km)
        efficiency = float(charging_efficiency_pct)
        buffer = float(buffer_pct)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(isfinite(value) for value in (distance, consumption, efficiency, buffer)):
        return None
    if (
        not 0 < distance <= 2000
        or not 10 <= consumption <= 40
        or not 80 <= efficiency <= 100
        or not 0 <= buffer <= 20
    ):
        return None
    battery_energy_wh = distance * consumption * 10.0
    ac_energy_wh = battery_energy_wh * (1.0 + buffer / 100.0) / (
        efficiency / 100.0
    )
    return float(ceil(ac_energy_wh - 1e-9))


def required_ev_charge_shortfall_wh(
    *,
    journey_energy_wh: float,
    available_energy_wh: float | None,
    charging_efficiency_pct: float = 90.0,
) -> float | None:
    """Convert the battery-side journey shortfall into bounded GO-E AC energy.

    Inputs are a planned journey's battery energy and the planning-only ID.4
    battery snapshot. The caller must persist the result and never recalculate
    it from vehicle telemetry during a live charging session.
    """
    values = (journey_energy_wh, available_energy_wh, charging_efficiency_pct)
    if any(value is None or isinstance(value, bool) for value in values):
        return None
    try:
        journey, available, efficiency = (float(value) for value in values)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(isfinite(value) for value in (journey, available, efficiency)):
        return None
    if (
        not 0 < journey <= 200_000
        or not 0 <= available <= 120_000
        or not 80 <= efficiency <= 100
    ):
        return None
    battery_shortfall_wh = max(0.0, journey - available)
    return float(ceil(battery_shortfall_wh / (efficiency / 100.0) - 1e-9))


def required_ev_charge_shortfall_ac_wh(
    *,
    journey_ac_energy_wh: float,
    available_battery_energy_wh: float | None,
    charging_efficiency_pct: float,
    minimum_battery_energy_wh: float = 0.0,
    battery_capacity_wh: float = 120_000.0,
) -> float | None:
    """Return wallbox energy for a trip plus an independent minimum SoC floor.

    Journey AC energy is converted to battery-side energy first. The minimum
    battery energy is then added to that journey requirement, so a trip target
    is always calculated on top of the configured reserve floor. A zero
    journey is valid for a baseline-only recovery plan. The caller persists
    the resulting Wh target and never recalculates it from live vehicle cloud
    telemetry during a charging session.
    """
    values = (
        journey_ac_energy_wh,
        available_battery_energy_wh,
        charging_efficiency_pct,
        minimum_battery_energy_wh,
        battery_capacity_wh,
    )
    if any(isinstance(value, bool) for value in values):
        return None
    try:
        journey_ac, available, efficiency, minimum, capacity = (
            float(value) for value in values
        )
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(
        isfinite(value)
        for value in (journey_ac, available, efficiency, minimum, capacity)
    ):
        return None
    if (
        not 0 <= journey_ac <= 200_000
        or (0 < journey_ac < 100)
        or not 0 <= available <= 120_000
        or not 80 <= efficiency <= 100
        or not 0 <= minimum <= 120_000
        or not 1_000 <= capacity <= 120_000
        or (journey_ac == 0 and minimum <= 0)
    ):
        return None
    # The combined target can never exceed the configured usable battery
    # capacity. If trip plus baseline do not fit, the physical maximum is
    # planned and the caller reports that the requested trip reserve was
    # capacity-limited.
    required_battery_wh = min(
        capacity,
        journey_ac * efficiency / 100.0 + minimum,
    )
    battery_shortfall_wh = max(0.0, required_battery_wh - available)
    return float(ceil(battery_shortfall_wh / (efficiency / 100.0) - 1e-9))


def stop_time_seconds(departure: datetime, timezone_name: str) -> int | None:
    """Convert a departure to go-e's seconds-since-local-midnight representation."""
    if departure.tzinfo is None:
        return None
    try:
        local = departure.astimezone(ZoneInfo(timezone_name))
    except (ZoneInfoNotFoundError, TypeError):
        local = departure.astimezone(UTC)
    return local.hour * 3600 + local.minute * 60 + local.second
