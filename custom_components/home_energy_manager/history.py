"""Local persistence for recent samples, long-term profiles and PV verification."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from functools import partial
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    DOMAIN,
    HISTORY_RETENTION_DAYS,
    MIN_QUARTER_HOUR_SAMPLES,
    STORAGE_VERSION,
)
from .hem_core.energy import average_power_kw, quarter_hour_start
from .hem_core.forecast_metrics import (
    calculate_pv_forecast_metrics,
    verify_pv_forecast_snapshots,
)

MIN_INTERVAL_COVERAGE_SECONDS = 720
MAX_SAMPLE_GAP_SECONDS = 120
HISTORY_PROFILE_RETENTION_DAYS = 400
PROFILE_SLOT_COUNT = 96
# Each 15-minute slot stores [base_sum_w, base_count, total_sum_w, total_count,
# EV_sum_w, EV_count]. This keeps year-scale history compact and local.

def _as_finite_power(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if isfinite(result) and 0 <= result <= 100_000 else None


class EnergyHistory:
    """Keep five-minute recent data and compact 15-minute long-term profiles locally."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry_id}_history")
        self.samples: list[dict[str, Any]] = []
        self.intervals: list[dict[str, Any]] = []
        self.pv_forecasts: list[dict[str, Any]] = []
        self.daily_profiles: list[dict[str, Any]] = []
        self.current_interval: dict[str, Any] | None = None
        self._daily_profile_index: dict[str, dict[str, Any]] = {}
        self._daily_profiles_migrated = False
        self._last_save: datetime | None = None

    async def async_load(
        self,
        *,
        timezone_name: str = "Europe/Vienna",
        region_code: str = "AT-12",
    ) -> None:
        """Load history and backfill the compact archive from recent v0.4.5 samples."""
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            return
        self.samples = stored.get("samples", []) if isinstance(stored.get("samples"), list) else []
        self.intervals = (
            stored.get("intervals", []) if isinstance(stored.get("intervals"), list) else []
        )
        self.pv_forecasts = (
            stored.get("pv_forecasts", [])
            if isinstance(stored.get("pv_forecasts"), list)
            else []
        )
        self.daily_profiles = (
            stored.get("daily_profiles", [])
            if isinstance(stored.get("daily_profiles"), list)
            else []
        )
        self._daily_profiles_migrated = bool(
            stored.get("daily_profiles_migrated", "daily_profiles" in stored)
        )
        current = stored.get("current_interval")
        self.current_interval = current if isinstance(current, dict) else None
        self._rebuild_daily_profile_index()
        if not self._daily_profiles_migrated:
            await self._hass.async_add_executor_job(
                partial(
                    self._backfill_daily_profiles,
                    timezone_name=timezone_name,
                    region_code=region_code,
                )
            )
            self._daily_profiles_migrated = True
        self._trim()

    def _backfill_daily_profiles(
        self, *, timezone_name: str, region_code: str
    ) -> None:
        """Build the archive once from recent normalized samples on upgrade."""
        samples = self.samples
        self.samples = []
        for sample in samples:
            if sample.get("normalization_version") != 3:
                continue
            self._accumulate_learning_sample(
                sample,
                timezone_name=timezone_name,
                region_code=region_code,
            )
        self.samples = samples

    def _rebuild_daily_profile_index(self) -> None:
        """Index valid loaded profiles; malformed entries are ignored."""
        self._daily_profile_index = {}
        valid = []
        for profile in self.daily_profiles:
            if not isinstance(profile, dict):
                continue
            day_key = str(profile.get("date", ""))
            try:
                date.fromisoformat(day_key)
            except ValueError:
                continue
            slots = profile.get("slots")
            if not isinstance(slots, list) or len(slots) != PROFILE_SLOT_COUNT:
                continue
            self._daily_profile_index[day_key] = profile
            valid.append(profile)
        self.daily_profiles = valid

    def _daily_profile_for(
        self, local_day: date, *, region_code: str
    ) -> dict[str, Any]:
        """Return the rolling aggregate for one local calendar day."""
        day_key = local_day.isoformat()
        profile = self._daily_profile_index.get(day_key)
        if profile is None:
            profile = {
                "date": day_key,
                "region_code": region_code,
                "slots": [[0.0, 0, 0.0, 0, 0.0, 0] for _ in range(PROFILE_SLOT_COUNT)],
            }
            self.daily_profiles.append(profile)
            self._daily_profile_index[day_key] = profile
        return profile

    def _accumulate_learning_sample(
        self,
        sample: dict[str, Any],
        *,
        timezone_name: str,
        region_code: str,
    ) -> None:
        """Fold one compatible sample into its local-day quarter-hour profile."""
        raw_timestamp = sample.get("timestamp")
        try:
            timestamp = (
                raw_timestamp
                if isinstance(raw_timestamp, datetime)
                else datetime.fromisoformat(str(raw_timestamp).replace("Z", "+00:00"))
            )
        except (TypeError, ValueError):
            return
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=UTC)
        try:
            zone = ZoneInfo(timezone_name)
        except Exception:  # noqa: BLE001 - malformed/missing timezone falls back safely
            zone = ZoneInfo("UTC")
        local = timestamp.astimezone(zone)
        profile = self._daily_profile_for(local.date(), region_code=region_code)
        slot_index = local.hour * 4 + local.minute // 15
        slot = profile["slots"][slot_index]
        base = _as_finite_power(sample.get("house_load_w"))
        total = _as_finite_power(sample.get("total_house_load_w"))
        ev = _as_finite_power(sample.get("ev_charging_power_w"))
        if base is not None:
            slot[0] = float(slot[0]) + base
            slot[1] = int(slot[1]) + 1
        if total is not None:
            slot[2] = float(slot[2]) + total
            slot[3] = int(slot[3]) + 1
        if ev is not None:
            slot[4] = float(slot[4]) + ev
            slot[5] = int(slot[5]) + 1

    def add_learning_sample(
        self,
        sample: dict[str, Any],
        *,
        timezone_name: str = "Europe/Vienna",
        region_code: str = "AT-12",
    ) -> None:
        """Store a recent sample and fold valid values into its 15-minute archive slot."""
        self.samples.append(sample)
        self._accumulate_learning_sample(
            sample,
            timezone_name=timezone_name,
            region_code=region_code,
        )
        self._daily_profiles_migrated = True
        self._trim()

    def record_grid_sample(self, timestamp: datetime, import_power_w: float) -> None:
        """Accumulate live samples into exact UTC quarter-hour buckets."""
        sample_ts = timestamp.timestamp()
        bucket = quarter_hour_start(timestamp)
        current = self.current_interval
        if current is None or int(current.get("start", -1)) != bucket:
            self._finalize_current_interval()
            self.current_interval = {
                "start": bucket,
                "sum_w": 0.0,
                "sample_count": 0,
                "first_sample": sample_ts,
                "last_sample": sample_ts,
                "max_sample_gap": 0.0,
            }
        assert self.current_interval is not None
        last_sample = float(self.current_interval.get("last_sample", sample_ts))
        self.current_interval["max_sample_gap"] = max(
            float(self.current_interval.get("max_sample_gap", 0.0)),
            max(0.0, sample_ts - last_sample),
        )
        self.current_interval["last_sample"] = sample_ts
        self.current_interval["sum_w"] = float(self.current_interval["sum_w"]) + max(
            0.0, import_power_w
        )
        self.current_interval["sample_count"] = int(self.current_interval["sample_count"]) + 1

    def _finalize_current_interval(self) -> None:
        """Store only intervals with sufficient coverage and no material data gap."""
        current = self.current_interval
        if current is None:
            return
        count = int(current.get("sample_count", 0))
        coverage = float(current.get("last_sample", 0)) - float(
            current.get("first_sample", 0)
        )
        max_gap = float(current.get("max_sample_gap", 0))
        if (
            count >= MIN_QUARTER_HOUR_SAMPLES
            and coverage >= MIN_INTERVAL_COVERAGE_SECONDS
            and max_gap <= MAX_SAMPLE_GAP_SECONDS
        ):
            average = average_power_kw(float(current.get("sum_w", 0.0)), count)
            if average is not None:
                start = datetime.fromtimestamp(int(current["start"]), UTC)
                self.intervals.append(
                    {
                        "timestamp": start.isoformat(),
                        "average_import_kw": round(average, 4),
                        "sample_count": count,
                        "coverage_seconds": round(coverage),
                    }
                )
        self.current_interval = None
        self._trim()

    def current_average_kw(self) -> float | None:
        """Return the average of samples collected in the current quarter-hour."""
        current = self.current_interval
        if current is None:
            return None
        return average_power_kw(
            float(current.get("sum_w", 0.0)), int(current.get("sample_count", 0))
        )

    def record_pv_forecast_snapshots(self, snapshots: list[dict[str, Any]]) -> None:
        """Store fixed-lead forecast samples, replacing unverified older forecasts."""
        for snapshot in snapshots:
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
            elif existing.get("actual_w") is None:
                if str(snapshot.get("issued_at", "")) > str(existing.get("issued_at", "")):
                    existing.update(snapshot)
        self._trim()

    def verify_pv_forecasts(self, now: datetime) -> int:
        """Settle due forecasts against retained five-minute PV measurements."""
        return verify_pv_forecast_snapshots(self.pv_forecasts, self.samples, now=now)

    def pv_forecast_metrics(self) -> list[dict[str, Any]]:
        """Return verified source and lead-time accuracy metrics."""
        return calculate_pv_forecast_metrics(self.pv_forecasts)

    def _trim(self) -> None:
        """Apply separate retention windows to raw samples and compact daily profiles."""
        now = datetime.now(UTC)
        cutoff_ts = (now - timedelta(days=HISTORY_RETENTION_DAYS)).timestamp()
        kept_samples: list[dict[str, Any]] = []
        for sample in self.samples:
            try:
                stamp = datetime.fromisoformat(
                    str(sample["timestamp"]).replace("Z", "+00:00")
                ).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            if stamp >= cutoff_ts:
                kept_samples.append(sample)
        self.samples = kept_samples

        if not hasattr(self, "daily_profiles"):
            self.daily_profiles = []
        if not hasattr(self, "_daily_profile_index"):
            self._daily_profile_index = {}
        profile_cutoff = now.date() - timedelta(days=HISTORY_PROFILE_RETENTION_DAYS)
        self.daily_profiles = [
            profile
            for profile in self.daily_profiles
            if isinstance(profile, dict)
            and _valid_profile_date(profile.get("date"), profile_cutoff)
        ]
        self._rebuild_daily_profile_index()

        kept_intervals: list[dict[str, Any]] = []
        for interval in self.intervals:
            try:
                stamp = datetime.fromisoformat(
                    str(interval["timestamp"]).replace("Z", "+00:00")
                ).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            if stamp >= cutoff_ts:
                kept_intervals.append(interval)
        self.intervals = kept_intervals[-5000:]

        kept_forecasts: list[dict[str, Any]] = []
        for forecast in self.pv_forecasts:
            try:
                stamp = datetime.fromisoformat(
                    str(forecast["issued_at"]).replace("Z", "+00:00")
                ).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            if stamp >= cutoff_ts:
                kept_forecasts.append(forecast)
        self.pv_forecasts = kept_forecasts[-5000:]

    async def async_save(self, *, force: bool = False) -> None:
        """Persist the compact store at most once per minute unless forced."""
        now = datetime.now(UTC)
        if (
            not force
            and self._last_save is not None
            and (now - self._last_save).total_seconds() < 60
        ):
            return
        await self._store.async_save(
            {
                "samples": self.samples,
                "intervals": self.intervals,
                "pv_forecasts": self.pv_forecasts,
                "daily_profiles": self.daily_profiles,
                "daily_profiles_migrated": self._daily_profiles_migrated,
                "current_interval": self.current_interval,
            }
        )
        self._last_save = now


def _valid_profile_date(value: Any, cutoff: date) -> bool:
    """Return whether a stored profile has a valid date inside its retention window."""
    try:
        return date.fromisoformat(str(value)) >= cutoff
    except ValueError:
        return False
