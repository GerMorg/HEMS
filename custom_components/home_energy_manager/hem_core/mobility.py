"""Small, transparent EV mobility learner and charging schedule helpers."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _timestamp(value: Any) -> datetime | None:
    """Parse an aware ISO timestamp; naive values are not safe for scheduling."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else None
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _soc(value: Any) -> float | None:
    """Return a valid state-of-charge percentage."""
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if 0 <= parsed <= 100 else None


def _is_weekday(value: date) -> bool:
    return value.weekday() < 5


def infer_next_trip_plan(
    samples: list[dict[str, Any]],
    *,
    now: datetime,
    timezone_name: str,
    buffer_pct: float = 5.0,
    retention_days: int = 56,
    minimum_support: int = 3,
) -> dict[str, Any]:
    """Infer trips from plug transitions and genuinely timestamped SoC snapshots.

    The ID.4 cloud value may remain unchanged for hours. Sampling that cached
    value repeatedly must not make it look like a new measurement. At departure
    the learner keeps the last valid snapshot from before unplugging; after
    reconnect it waits until the SoC entity reports a snapshot newer than the
    reconnect event before calculating the trip's SoC drop.
    """
    if now.tzinfo is None:
        return {"status": "timezone_unavailable"}

    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        zone = ZoneInfo("UTC")

    cutoff = now.astimezone(UTC) - timedelta(days=retention_days)
    ordered: list[tuple[datetime, bool, float | None, datetime | None]] = []
    for sample in samples:
        stamp = _timestamp(sample.get("timestamp"))
        connected = sample.get("ev_connected")
        state_of_charge = _soc(sample.get("ev_soc_pct"))
        # Legacy samples did not retain the entity's report timestamp. Treat
        # their own sample timestamp as the best available historical evidence;
        # all newly recorded samples carry ev_soc_updated_at explicitly.
        soc_stamp = _timestamp(sample.get("ev_soc_updated_at"))
        if soc_stamp is None and "ev_soc_updated_at" not in sample:
            soc_stamp = stamp
        if (
            stamp is None
            or stamp.astimezone(UTC) < cutoff
            or not isinstance(connected, bool)
        ):
            continue
        ordered.append(
            (
                stamp.astimezone(UTC),
                connected,
                state_of_charge,
                soc_stamp.astimezone(UTC) if soc_stamp is not None else None,
            )
        )
    ordered.sort(key=lambda item: item[0])

    departures: list[tuple[datetime, float | None]] = []
    trip_drops: list[tuple[datetime, float]] = []
    previous_connected: bool | None = None
    latest_soc: float | None = None
    latest_soc_at: datetime | None = None
    open_departure: tuple[datetime, float | None, datetime | None] | None = None
    reconnect_at: datetime | None = None

    for stamp, connected, state_of_charge, soc_stamp in ordered:
        if (
            state_of_charge is not None
            and soc_stamp is not None
            and (latest_soc_at is None or soc_stamp > latest_soc_at)
        ):
            latest_soc = state_of_charge
            latest_soc_at = soc_stamp

        if previous_connected is True and not connected:
            departure_soc = latest_soc
            departure_soc_at = latest_soc_at
            if (
                departure_soc_at is None
                or departure_soc_at > stamp
                or stamp - departure_soc_at > timedelta(hours=24)
            ):
                departure_soc = None
            departures.append((stamp, departure_soc))
            open_departure = (stamp, departure_soc, departure_soc_at)
            reconnect_at = None
        elif previous_connected is False and connected and open_departure is not None:
            if timedelta(0) < stamp - open_departure[0] <= timedelta(days=3):
                reconnect_at = stamp
            else:
                open_departure = None
                reconnect_at = None

        # The return SoC must be a valid report at or after the physical
        # reconnect. An old pre-trip value cannot close or score the journey.
        if (
            connected
            and reconnect_at is not None
            and open_departure is not None
            and state_of_charge is not None
            and soc_stamp is not None
            and soc_stamp >= reconnect_at
        ):
            departure_stamp, departure_soc, _ = open_departure
            if departure_soc is not None:
                drop = departure_soc - state_of_charge
                if 1.0 <= drop <= 80.0:
                    trip_drops.append((departure_stamp, drop))
            open_departure = None
            reconnect_at = None

        previous_connected = connected

    now_local = now.astimezone(zone)
    next_departure: datetime | None = None
    departure_support = 0
    departure_group: str | None = None

    for day_offset in range(8):
        candidate_date = now_local.date() + timedelta(days=day_offset)
        group = "weekday" if _is_weekday(candidate_date) else "weekend"
        matching = [
            stamp.astimezone(zone)
            for stamp, _ in departures
            if ("weekday" if _is_weekday(stamp.astimezone(zone).date()) else "weekend") == group
        ]
        if len(matching) < minimum_support:
            continue
        minutes = [stamp.hour * 60 + stamp.minute for stamp in matching[-28:]]
        typical_minute = int(median(minutes))
        hour, minute = divmod(typical_minute, 60)
        candidate = datetime.combine(
            candidate_date, time(hour=hour, minute=minute), tzinfo=zone
        )
        if candidate > now_local + timedelta(minutes=15):
            next_departure = candidate
            departure_support = len(matching)
            departure_group = group
            break

    if next_departure is None:
        return {
            "status": "warming_up",
            "departure_at": None,
            "target_soc_pct": None,
            "departure_support": len(departures),
            "completed_trip_support": len(trip_drops),
            "minimum_support": minimum_support,
            "reason": (
                "HEMS is still collecting repeated plug/unplug transitions. "
                "A stable departure pattern needs at least "
                f"{minimum_support} matching departures."
            ),
        }

    matching_drops = [
        drop
        for stamp, drop in trip_drops
        if ("weekday" if _is_weekday(stamp.astimezone(zone).date()) else "weekend")
        == departure_group
    ]
    if len(matching_drops) < minimum_support:
        matching_drops = [drop for _, drop in trip_drops[-12:]]
    if len(matching_drops) < minimum_support:
        return {
            "status": "warming_up",
            "departure_at": next_departure.isoformat(),
            "target_soc_pct": None,
            "departure_support": departure_support,
            "completed_trip_support": len(trip_drops),
            "minimum_support": minimum_support,
            "reason": (
                "HEMS has seen a departure pattern but needs at least "
                f"{minimum_support} completed trips with a valid SoC report "
                "after reconnecting before estimating trip energy."
            ),
        }

    typical_trip_soc = float(median(matching_drops[-12:]))
    return {
        "status": "learned",
        "source": "mobility_history",
        "departure_at": next_departure.isoformat(),
        "target_soc_delta_pct": round(typical_trip_soc, 1),
        "target_soc_buffer_pct": round(max(0.0, min(20.0, buffer_pct)), 1),
        "departure_support": departure_support,
        "completed_trip_support": len(matching_drops),
        "minimum_support": minimum_support,
        "day_group": departure_group,
    }

def manual_trip_target_soc(
    *,
    current_soc_pct: float,
    distance_km: float,
    battery_capacity_kwh: float,
    consumption_kwh_per_100km: float,
    buffer_pct: float = 5.0,
) -> float:
    """Convert a manually planned distance into a conservative target SoC."""
    values = (
        current_soc_pct,
        distance_km,
        battery_capacity_kwh,
        consumption_kwh_per_100km,
        buffer_pct,
    )
    if any(not isinstance(value, (int, float)) for value in values):
        raise ValueError("Trip-planning inputs must be numeric.")
    if not 0 <= current_soc_pct <= 100:
        raise ValueError("Current EV SoC must be between 0 and 100 percent.")
    if not 0 < distance_km <= 2000:
        raise ValueError("Trip distance must be between 0 and 2000 km.")
    if not 0 < battery_capacity_kwh <= 120:
        raise ValueError("A valid usable EV battery capacity is required.")
    if not 10 <= consumption_kwh_per_100km <= 40:
        raise ValueError("Consumption must be between 10 and 40 kWh/100 km.")
    if not 0 <= buffer_pct <= 20:
        raise ValueError("The trip buffer must be between 0 and 20 percent.")

    energy_kwh = distance_km * consumption_kwh_per_100km / 100
    required_pct = energy_kwh / battery_capacity_kwh * 100
    target_pct = required_pct + buffer_pct
    if target_pct > 100:
        raise ValueError(
            "The planned distance exceeds the estimated full-battery range "
            "including the configured safety buffer. Reduce the distance or "
            "split the journey into multiple legs."
        )
    # The target is the SoC needed at departure, not current SoC plus trip
    # energy. Never silently clamp an impossible trip to 100 percent.
    return round(max(current_soc_pct, target_pct), 1)


def required_charge_energy_wh(
    *,
    current_soc_pct: float,
    target_soc_pct: float,
    battery_capacity_kwh: float,
    charging_efficiency_pct: float = 90.0,
) -> float | None:
    """Return AC wallbox energy required to reach a target vehicle SoC."""
    if not 0 <= current_soc_pct <= 100 or not 0 <= target_soc_pct <= 100:
        return None
    if not 0 < battery_capacity_kwh <= 120 or not 80 <= charging_efficiency_pct <= 100:
        return None
    stored_energy_wh = (
        max(0.0, target_soc_pct - current_soc_pct)
        / 100
        * battery_capacity_kwh
        * 1000
    )
    return round(stored_energy_wh / (charging_efficiency_pct / 100), 0)


def stop_time_seconds(departure: datetime, timezone_name: str) -> int | None:
    """Convert a departure to go-e's seconds-since-local-midnight representation."""
    if departure.tzinfo is None:
        return None
    try:
        local = departure.astimezone(ZoneInfo(timezone_name))
    except (ZoneInfoNotFoundError, TypeError):
        local = departure.astimezone(UTC)
    return local.hour * 3600 + local.minute * 60 + local.second
