"""Local persistence for raw measurements, long-term load profiles and PV verification."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    DOMAIN,
    HISTORY_RETENTION_DAYS,
    MIN_QUARTER_HOUR_SAMPLES,
    PROFILE_RETENTION_DAYS,
    STORAGE_VERSION,
)
from .hem_core.energy import quarter_hour_start
from .hem_core.forecast_metrics import (
    calculate_pv_forecast_metrics,
    verify_pv_forecast_snapshots,
)

MAX_SAMPLE_GAP_SECONDS = 120
MIN_PROFILE_SAMPLES = 2
MIN_PROFILE_COVERAGE_SECONDS = 240
MAX_PROFILE_SAMPLE_GAP_SECONDS = 600
RAW_HISTORY_SAVE_INTERVAL_SECONDS = 60 * 60
PROFILE_SAVE_INTERVAL_SECONDS = 6 * 60 * 60
_PROFILE_VALUE_FIELDS = (
    "house_load_w",
    "total_house_load_w",
    "pv_power_w",
    "ev_charging_power_w",
)


def _valid_power(value: Any) -> float | None:
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return numeric if isfinite(numeric) and 0 <= numeric <= 100_000 else None


def _valid_signed_power(value: Any) -> float | None:
    """Return a finite signed net-grid power sample within the physical range."""
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return numeric if isfinite(numeric) and abs(numeric) <= 100_000 else None


class EnergyHistory:
    """Keep short raw history and compact, two-year quarter-hour load profiles."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._entry_id = entry_id
        self._hass = hass
        self._store = Store(
            hass,
            STORAGE_VERSION,
            f"{DOMAIN}_{entry_id}_history",
            serialize_in_event_loop=False,
        )
        self.samples: list[dict[str, Any]] = []
        self.mobility_samples: list[dict[str, Any]] = []
        self._mobility_dirty = False
        self._mobility_store = Store(
            hass,
            STORAGE_VERSION,
            f"{DOMAIN}_{entry_id}_mobility",
            serialize_in_event_loop=False,
        )
        self.intervals: list[dict[str, Any]] = []
        self.pv_forecasts: list[dict[str, Any]] = []
        self.load_profiles: list[dict[str, Any]] = []
        self.current_interval: dict[str, Any] | None = None
        self.current_load_interval: dict[str, Any] | None = None
        self.control_baselines: dict[str, dict[str, Any]] = {}
        self.trip_plan: dict[str, Any] | None = None
        self.trip_draft: dict[str, Any] | None = None
        self.ev_energy_plan: dict[str, Any] | None = None
        self._profile_month_stores: dict[str, Store] = {}
        self._profile_months: set[str] = set()
        self._dirty_profile_months: set[str] = set()
        self._removed_profile_months: set[str] = set()
        self._last_save: datetime | None = None
        self._last_profile_save: datetime | None = None

    def _profile_store(self, month_key: str) -> Store:
        """Return the versioned Store for one UTC calendar month."""
        store = self._profile_month_stores.get(month_key)
        if store is None:
            store = Store(
                self._hass,
                STORAGE_VERSION,
                f"{DOMAIN}_{self._entry_id}_profiles_{month_key}",
                serialize_in_event_loop=False,
            )
            self._profile_month_stores[month_key] = store
        return store

    async def async_load(self) -> None:
        """Load the rolling raw store and month-partitioned long-term load profiles."""
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            stored = {}
        self.samples = (
            stored.get("samples", []) if isinstance(stored.get("samples"), list) else []
        )
        # Migrate old five-minute mobility observations and merge the dedicated
        # event stream without duplicating identical observations.
        legacy_mobility = [
            item for item in self.samples
            if isinstance(item, dict) and isinstance(item.get("ev_connected"), bool)
        ]
        mobility_store = await self._mobility_store.async_load()
        stored_mobility = (
            mobility_store.get("samples", [])
            if isinstance(mobility_store, dict)
            and isinstance(mobility_store.get("samples"), list)
            else []
        )
        def mobility_identity(item: dict[str, Any]) -> tuple[Any, ...]:
            return (
                item.get("timestamp"),
                item.get("ev_connected"),
                item.get("ev_connected_updated_at"),
                item.get("ev_odometer_km"),
                item.get("ev_odometer_updated_at"),
            )

        merged_mobility: dict[tuple[Any, ...], dict[str, Any]] = {}
        for item in [*legacy_mobility, *stored_mobility]:
            if not isinstance(item, dict) or not isinstance(item.get("ev_connected"), bool):
                continue
            timestamp = item.get("timestamp")
            if not isinstance(timestamp, str):
                continue
            merged_mobility[mobility_identity(item)] = dict(item)
        self.mobility_samples = sorted(
            merged_mobility.values(), key=lambda item: str(item.get("timestamp", ""))
        )
        stored_identities = {
            mobility_identity(item)
            for item in stored_mobility
            if isinstance(item, dict) and isinstance(item.get("ev_connected"), bool)
        }
        self._mobility_dirty = set(merged_mobility) != stored_identities
        baselines = stored.get("control_baselines", {})
        self.control_baselines = (
            {str(key): value for key, value in baselines.items() if isinstance(value, dict)}
            if isinstance(baselines, dict)
            else {}
        )
        trip_plan = stored.get("trip_plan")
        self.trip_plan = trip_plan if isinstance(trip_plan, dict) else None
        trip_draft = stored.get("trip_draft")
        self.trip_draft = trip_draft if isinstance(trip_draft, dict) else None
        ev_energy_plan = stored.get("ev_energy_plan")
        self.ev_energy_plan = ev_energy_plan if isinstance(ev_energy_plan, dict) else None
        self.intervals = (
            stored.get("intervals", []) if isinstance(stored.get("intervals"), list) else []
        )
        self.pv_forecasts = (
            stored.get("pv_forecasts", [])
            if isinstance(stored.get("pv_forecasts"), list)
            else []
        )
        current = stored.get("current_interval")
        self.current_interval = (
            current
            if isinstance(current, dict)
            and current.get("aggregation_method") == "time_weighted_net_v2"
            else None
        )

        now = datetime.now(UTC)
        cutoff_month = (now - timedelta(days=PROFILE_RETENTION_DAYS)).strftime("%Y-%m")
        manifest = stored.get("profile_months", [])
        manifest_items = manifest if isinstance(manifest, list) else []
        self._profile_months = {
            str(item)
            for item in manifest_items
            if isinstance(item, str)
            and len(item) == 7
            and item[4] == "-"
            and item >= cutoff_month
        }
        self._removed_profile_months = {
            str(item)
            for item in manifest_items
            if isinstance(item, str)
            and len(item) == 7
            and item[4] == "-"
            and item < cutoff_month
        }

        # Compatibility with an intermediate pre-release store format.
        legacy_profiles = stored.get("load_profiles", [])
        if isinstance(legacy_profiles, list):
            self.load_profiles.extend(
                item for item in legacy_profiles if isinstance(item, dict)
            )
            for item in legacy_profiles:
                if isinstance(item, dict):
                    month_key = _profile_month_key(item.get("timestamp"))
                    if month_key:
                        self._profile_months.add(month_key)
                        self._dirty_profile_months.add(month_key)

        for month_key in sorted(self._profile_months):
            month_data = await self._profile_store(month_key).async_load()
            if isinstance(month_data, dict) and isinstance(
                month_data.get("profiles"), list
            ):
                self.load_profiles.extend(
                    item
                    for item in month_data["profiles"]
                    if isinstance(item, dict)
                )

        # Merge/deduplicate profiles and reconstruct everything newer than the
        # last durable quarter from the short raw history. This recovers the
        # most recent unsaved profile buckets after a restart.
        by_timestamp = {
            str(item.get("timestamp")): item
            for item in self.load_profiles
            if item.get("timestamp")
        }
        self.load_profiles = [
            by_timestamp[key] for key in sorted(by_timestamp)
        ]
        latest_profile_epoch = None
        if self.load_profiles:
            try:
                latest_profile_epoch = datetime.fromisoformat(
                    str(self.load_profiles[-1]["timestamp"]).replace("Z", "+00:00")
                ).timestamp()
            except (KeyError, TypeError, ValueError):
                latest_profile_epoch = None

        self.current_load_interval = None
        for sample in sorted(self.samples, key=lambda row: str(row.get("timestamp", ""))):
            try:
                sample_dt = datetime.fromisoformat(
                    str(sample["timestamp"]).replace("Z", "+00:00")
                )
            except (KeyError, TypeError, ValueError):
                continue
            if sample_dt.tzinfo is None:
                sample_dt = sample_dt.replace(tzinfo=UTC)
            sample_bucket = int(sample_dt.timestamp() // 900) * 900
            if latest_profile_epoch is None or sample_bucket > latest_profile_epoch:
                self._record_load_profile(sample)
        self._trim()

    def add_mobility_sample(
        self,
        timestamp: datetime,
        *,
        ev_connected: bool | None,
        ev_connected_updated_at: str | None = None,
        ev_odometer_km: float | None,
        ev_odometer_updated_at: str | None,
    ) -> bool:
        """Record changed GO-E connection and odometer evidence separately."""
        if timestamp.tzinfo is None or not isinstance(ev_connected, bool):
            return False
        try:
            odometer = float(ev_odometer_km) if ev_odometer_km is not None else None
        except (TypeError, ValueError, OverflowError):
            odometer = None
        if odometer is not None and (
            not isfinite(odometer) or not 0 <= odometer <= 2_000_000
        ):
            odometer = None
        sample = {
            "timestamp": timestamp.astimezone(UTC).isoformat(),
            "ev_connected": ev_connected,
            "ev_connected_updated_at": ev_connected_updated_at,
            "ev_odometer_km": odometer,
            "ev_odometer_updated_at": ev_odometer_updated_at,
        }
        if self.mobility_samples:
            previous = self.mobility_samples[-1]
            signature = (
                sample["ev_connected"],
                sample["ev_connected_updated_at"],
                sample["ev_odometer_km"],
                sample["ev_odometer_updated_at"],
            )
            previous_signature = (
                previous.get("ev_connected"),
                previous.get("ev_connected_updated_at"),
                previous.get("ev_odometer_km"),
                previous.get("ev_odometer_updated_at"),
            )
            if signature == previous_signature:
                return False
        self.mobility_samples.append(sample)
        self._mobility_dirty = True
        self._trim()
        return True

    async def async_save_mobility(self) -> None:
        """Persist trip-boundary evidence immediately in its own compact store."""
        if not self._mobility_dirty:
            return
        await self._mobility_store.async_save({"samples": self.mobility_samples})
        self._mobility_dirty = False

    def capture_control_baseline(
        self, role: str, *, entity_id: str, domain: str, value: Any
    ) -> None:
        """Persist the original device value before HEMS takes write ownership."""
        current = self.control_baselines.get(role)
        if current is None or current.get("entity_id") != entity_id:
            self.control_baselines[role] = {
                "entity_id": entity_id,
                "domain": domain,
                "value": value,
            }

    def control_baseline(self, role: str, entity_id: str) -> dict[str, Any] | None:
        """Return a baseline only when it belongs to the currently mapped entity."""
        baseline = self.control_baselines.get(role)
        return baseline if baseline and baseline.get("entity_id") == entity_id else None

    def clear_control_baselines(self) -> None:
        """Forget restored setpoints after the controller is disabled."""
        self.control_baselines.clear()

    def remove_control_baselines(self, roles: set[str]) -> None:
        """Forget only the baselines that were successfully restored."""
        for role in roles:
            self.control_baselines.pop(role, None)

    def set_trip_plan(self, plan: dict[str, Any]) -> None:
        """Persist the next exceptional journey plan."""
        self.trip_plan = dict(plan)

    def clear_trip_plan(self) -> None:
        """Remove an expired or completed one-off journey plan."""
        self.trip_plan = None

    def set_ev_energy_plan(self, plan: dict[str, Any]) -> None:
        """Persist the frozen ID.4 planning snapshot and GO-E energy shortfall."""
        self.ev_energy_plan = dict(plan)

    def clear_ev_energy_plan(self) -> None:
        """Discard the frozen energy estimate when its trip is no longer active."""
        self.ev_energy_plan = None

    def set_trip_draft(self, draft: dict[str, Any]) -> None:
        """Persist editable dashboard inputs for the next one-off journey."""
        self.trip_draft = dict(draft)

    def record_grid_sample(self, timestamp: datetime, net_import_power_w: float) -> None:
        """Integrate signed net import (import minus export) over elapsed time."""
        power_w = _valid_signed_power(net_import_power_w)
        if power_w is None:
            return
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=UTC)
        sample_ts = timestamp.timestamp()
        bucket = quarter_hour_start(timestamp)
        current = self.current_interval

        if (
            current is None
            or current.get("aggregation_method") != "time_weighted_net_v2"
            or int(current.get("start", -1)) != bucket
        ):
            if current is not None and current.get("aggregation_method") == "time_weighted_net_v2":
                self._finalize_current_interval()
            self.current_interval = {
                "aggregation_method": "time_weighted_net_v2",
                "start": bucket,
                "energy_ws": 0.0,
                "sample_count": 1,
                "first_sample": sample_ts,
                "first_power_w": power_w,
                "last_sample": sample_ts,
                "last_power_w": power_w,
                "max_sample_gap": 0.0,
                "has_gap": False,
            }
            return

        last_ts = float(current.get("last_sample", sample_ts))
        gap_seconds = sample_ts - last_ts
        if gap_seconds <= 0:
            return

        current["max_sample_gap"] = max(
            float(current.get("max_sample_gap", 0.0)), gap_seconds
        )
        if gap_seconds > MAX_SAMPLE_GAP_SECONDS:
            current["has_gap"] = True
        else:
            previous_power_w = float(current.get("last_power_w", power_w))
            current["energy_ws"] = float(current.get("energy_ws", 0.0)) + (
                (previous_power_w + power_w) * 0.5 * gap_seconds
            )

        current["last_sample"] = sample_ts
        current["last_power_w"] = power_w
        current["sample_count"] = int(current.get("sample_count", 0)) + 1

    def _finalize_current_interval(self) -> None:
        """Store only complete, gap-free quarter-hours using time-weighted energy."""
        current = self.current_interval
        if current is None:
            return

        start = int(current.get("start", 0))
        end = start + 900
        first_sample = float(current.get("first_sample", start))
        last_sample = float(current.get("last_sample", end))
        first_gap = first_sample - start
        last_gap = end - last_sample
        sample_count = int(current.get("sample_count", 0))
        valid_edges = (
            0 <= first_gap <= MAX_SAMPLE_GAP_SECONDS
            and 0 <= last_gap <= MAX_SAMPLE_GAP_SECONDS
        )

        if (
            current.get("aggregation_method") == "time_weighted_net_v2"
            and not current.get("has_gap", False)
            and valid_edges
            and sample_count >= MIN_QUARTER_HOUR_SAMPLES
        ):
            energy_ws = (
                float(current.get("energy_ws", 0.0))
                + float(current.get("first_power_w", 0.0)) * first_gap
                + float(current.get("last_power_w", 0.0)) * last_gap
            )
            average_kw = energy_ws / 900 / 1000
            if isfinite(average_kw):
                self.intervals.append(
                    {
                        "timestamp": datetime.fromtimestamp(start, UTC).isoformat(),
                        "average_import_kw": round(max(0.0, average_kw), 4),
                        "average_net_import_kw": round(average_kw, 4),
                        "sample_count": sample_count,
                        "coverage_seconds": 900,
                        "aggregation_method": "time_weighted_net_v2",
                    }
                )
        self.current_interval = None
        self._trim()

    def current_quarter_metrics(self, now: datetime) -> dict[str, Any]:
        """Return elapsed and projected quarter-hour import only with fresh, gap-free data."""
        empty = {
            "status": "warming_up",
            "average_import_kw": None,
            "projected_import_kw": None,
            "average_net_import_kw": None,
            "projected_net_import_kw": None,
            "elapsed_seconds": 0,
            "interval_elapsed_pct": 0.0,
            "sample_count": 0,
            "last_sample_age_seconds": None,
            "max_sample_gap_seconds": None,
        }
        current = self.current_interval
        if current is None or current.get("aggregation_method") != "time_weighted_net_v2":
            return empty

        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        start = int(current.get("start", 0))
        now_ts = now.timestamp()
        elapsed = min(900.0, max(0.0, now_ts - start))
        sample_count = int(current.get("sample_count", 0))
        first_sample = float(current.get("first_sample", start))
        last_sample = float(current.get("last_sample", now_ts))
        first_gap = first_sample - start
        last_age = now_ts - last_sample
        max_gap = float(current.get("max_sample_gap", 0.0))

        result = {
            **empty,
            "elapsed_seconds": round(elapsed),
            "interval_elapsed_pct": round(elapsed / 900 * 100, 1),
            "sample_count": sample_count,
            "last_sample_age_seconds": round(last_age, 1) if last_age >= 0 else None,
            "max_sample_gap_seconds": round(max_gap, 1),
        }
        if current.get("has_gap", False):
            result["status"] = "data_gap"
            return result
        if (
            first_gap < 0
            or first_gap > MAX_SAMPLE_GAP_SECONDS
            or last_age < 0
            or last_age > MAX_SAMPLE_GAP_SECONDS
        ):
            result["status"] = "stale"
            return result
        if now_ts >= start + 900:
            result["status"] = "interval_elapsed"
            return result
        if elapsed < 60 or sample_count < 3:
            return result

        energy_ws = (
            float(current.get("energy_ws", 0.0))
            + float(current.get("first_power_w", 0.0)) * first_gap
            + float(current.get("last_power_w", 0.0)) * last_age
        )
        average_kw = energy_ws / elapsed / 1000
        projected_kw = (
            energy_ws
            + float(current.get("last_power_w", 0.0)) * max(0.0, 900 - elapsed)
        ) / 900 / 1000
        if not isfinite(average_kw) or not isfinite(projected_kw):
            result["status"] = "invalid"
            return result

        result.update(
            {
                "status": "ready",
                "average_import_kw": round(max(0.0, average_kw), 4),
                "projected_import_kw": round(max(0.0, projected_kw), 4),
                "average_net_import_kw": round(average_kw, 4),
                "projected_net_import_kw": round(projected_kw, 4),
            }
        )
        return result

    def add_learning_sample(self, sample: dict[str, Any]) -> None:
        """Add one raw five-minute sample and fold it into a compact quarter-hour."""
        self.samples.append(sample)
        self._record_load_profile(sample)
        self._trim()

    def _record_load_profile(self, sample: dict[str, Any]) -> None:
        """Accumulate base/total demand and ancillary power separately per UTC quarter."""
        raw_timestamp = sample.get("timestamp")
        try:
            timestamp = datetime.fromisoformat(str(raw_timestamp).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=UTC)
        sample_ts = timestamp.timestamp()
        bucket = int(sample_ts // 900) * 900
        current = self.current_load_interval
        if current is None or int(current.get("start", -1)) != bucket:
            self._finalize_current_load_interval()
            current = {
                "start": bucket,
                "first_sample": sample_ts,
                "last_sample": sample_ts,
                "max_sample_gap": 0.0,
                "sample_count": 0,
                "sums": {field: 0.0 for field in _PROFILE_VALUE_FIELDS},
                "counts": {field: 0 for field in _PROFILE_VALUE_FIELDS},
                "normalization_version": sample.get("normalization_version"),
            }
            self.current_load_interval = current
        last_sample = float(current.get("last_sample", sample_ts))
        current["max_sample_gap"] = max(
            float(current.get("max_sample_gap", 0.0)),
            max(0.0, sample_ts - last_sample),
        )
        current["last_sample"] = sample_ts
        current["sample_count"] = int(current.get("sample_count", 0)) + 1
        for field in _PROFILE_VALUE_FIELDS:
            value = _valid_power(sample.get(field))
            if value is not None:
                current["sums"][field] += value
                current["counts"][field] += 1

    def _finalize_current_load_interval(self) -> None:
        """Store valid averages only; missing channels remain null."""
        current = self.current_load_interval
        if current is None:
            return
        coverage = float(current.get("last_sample", 0)) - float(
            current.get("first_sample", 0)
        )
        max_gap = float(current.get("max_sample_gap", 0))
        counts = current.get("counts", {})
        valid_load_count = max(
            int(counts.get("house_load_w", 0)),
            int(counts.get("total_house_load_w", 0)),
        )
        if (
            valid_load_count >= MIN_PROFILE_SAMPLES
            and coverage >= MIN_PROFILE_COVERAGE_SECONDS
            and max_gap <= MAX_PROFILE_SAMPLE_GAP_SECONDS
        ):
            start = datetime.fromtimestamp(int(current["start"]), UTC)
            profile: dict[str, Any] = {
                "timestamp": start.isoformat(),
                "sample_count": int(current.get("sample_count", 0)),
                "coverage_seconds": round(coverage),
                "normalization_version": current.get("normalization_version", 3),
            }
            for field in _PROFILE_VALUE_FIELDS:
                count = int(counts.get(field, 0))
                profile[field] = (
                    round(float(current["sums"][field]) / count, 1)
                    if count >= MIN_PROFILE_SAMPLES
                    else None
                )
                profile[f"{field}_sample_count"] = count
            self.load_profiles.append(profile)
            month_key = _profile_month_key(profile["timestamp"])
            if month_key:
                self._profile_months.add(month_key)
                self._dirty_profile_months.add(month_key)
        self.current_load_interval = None

    def record_pv_forecast_snapshots(self, snapshots: list[dict[str, Any]]) -> None:
        """Store fixed-lead forecast samples, replacing unverified older forecasts."""
        for source_snapshot in snapshots:
            snapshot = {**source_snapshot, "normalization_version": 4}
            identity = (
                snapshot.get("source"),
                snapshot.get("lead_hours"),
                snapshot.get("valid_at"),
            )
            existing = next(
                (
                    item
                    for item in self.pv_forecasts
                    if (
                        item.get("source"),
                        item.get("lead_hours"),
                        item.get("valid_at"),
                    )
                    == identity
                ),
                None,
            )
            if existing is None:
                self.pv_forecasts.append(dict(snapshot))
            elif existing.get("normalization_version") != 4:
                # Replace a legacy record wholesale; do not retain its old
                # actual/error values from incompatible PV source semantics.
                existing.clear()
                existing.update(snapshot)
            elif existing.get("actual_w") is None:
                if str(snapshot.get("issued_at", "")) > str(existing.get("issued_at", "")):
                    existing.update(snapshot)
        self._trim()

    def verify_pv_forecasts(self, now: datetime) -> int:
        """Settle forecasts only against measurements with current PV semantics."""
        valid_pv_samples = [
            sample
            for sample in self.samples
            if sample.get("normalization_version") == 4
        ]
        current_forecasts = [
            snapshot
            for snapshot in self.pv_forecasts
            if snapshot.get("normalization_version") == 4
        ]
        return verify_pv_forecast_snapshots(
            current_forecasts, valid_pv_samples, now=now
        )

    def pv_forecast_metrics(self) -> list[dict[str, Any]]:
        """Return verified source and lead-time accuracy metrics."""
        return calculate_pv_forecast_metrics(self.pv_forecasts)

    def _trim(self) -> None:
        """Apply separate retention windows to raw telemetry and long-term profiles."""
        now = datetime.now(UTC)
        raw_cutoff_ts = (now - timedelta(days=HISTORY_RETENTION_DAYS)).timestamp()
        self.samples = [
            sample
            for sample in self.samples
            if _timestamp_in_range(sample.get("timestamp"), raw_cutoff_ts)
        ][-20_000:]
        self.intervals = [
            interval
            for interval in self.intervals
            if _timestamp_in_range(interval.get("timestamp"), raw_cutoff_ts)
        ][-5000:]
        self.pv_forecasts = [
            forecast
            for forecast in self.pv_forecasts
            if _timestamp_in_range(forecast.get("issued_at"), raw_cutoff_ts)
        ][-5000:]
        mobility_samples = getattr(self, "mobility_samples", [])
        retained_mobility = [
            sample for sample in mobility_samples
            if _timestamp_in_range(sample.get("timestamp"), raw_cutoff_ts)
        ][-20_000:]
        if len(retained_mobility) != len(mobility_samples):
            self._mobility_dirty = True
        self.mobility_samples = retained_mobility

        profile_cutoff_ts = (
            now - timedelta(days=PROFILE_RETENTION_DAYS)
        ).timestamp()
        self.load_profiles = [
            profile
            for profile in self.load_profiles
            if _timestamp_in_range(profile.get("timestamp"), profile_cutoff_ts)
        ][-PROFILE_RETENTION_DAYS * 96 :]
        retained_months = {
            month_key
            for profile in self.load_profiles
            if (month_key := _profile_month_key(profile.get("timestamp")))
        }
        expired_months = self._profile_months - retained_months
        self._removed_profile_months.update(expired_months)
        self._profile_months = retained_months
        self._dirty_profile_months.intersection_update(retained_months)

    async def async_save(self, *, force: bool = False) -> None:
        """Persist raw data hourly and dirty monthly profiles every six hours."""
        now = datetime.now(UTC)
        main_due = (
            force
            or self._last_save is None
            or (now - self._last_save).total_seconds()
            >= RAW_HISTORY_SAVE_INTERVAL_SECONDS
        )
        profiles_due = (
            force
            or self._last_profile_save is None
            or (now - self._last_profile_save).total_seconds()
            >= PROFILE_SAVE_INTERVAL_SECONDS
        )
        if not main_due and not (
            profiles_due
            and (self._dirty_profile_months or self._removed_profile_months)
        ):
            return

        if profiles_due:
            for month_key in sorted(self._dirty_profile_months):
                monthly_profiles = [
                    profile
                    for profile in self.load_profiles
                    if _profile_month_key(profile.get("timestamp")) == month_key
                ]
                store = self._profile_store(month_key)
                if monthly_profiles:
                    await store.async_save({"profiles": monthly_profiles})
                else:
                    await store.async_remove()
                    self._profile_months.discard(month_key)
            for month_key in sorted(self._removed_profile_months):
                await self._profile_store(month_key).async_remove()
                self._profile_months.discard(month_key)
            self._dirty_profile_months.clear()
            self._removed_profile_months.clear()
            self._last_profile_save = now

        if main_due:
            await self._store.async_save(
                {
                    "samples": self.samples,
                    "intervals": self.intervals,
                    "pv_forecasts": self.pv_forecasts,
                    "current_interval": self.current_interval,
                    "profile_months": sorted(self._profile_months),
                    "control_baselines": self.control_baselines,
                    "trip_plan": self.trip_plan,
                    "trip_draft": self.trip_draft,
                    "ev_energy_plan": self.ev_energy_plan,
                }
            )
            self._last_save = now


def _profile_month_key(value: Any) -> str | None:
    """Return a UTC YYYY-MM partition key for an ISO timestamp."""
    try:
        timestamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(UTC).strftime("%Y-%m")


def _timestamp_in_range(value: Any, cutoff_ts: float) -> bool:
    try:
        timestamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    return timestamp.timestamp() >= cutoff_ts
