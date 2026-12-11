"""Local persistence for learned samples and quarter-hour demand intervals."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from hem_core.energy import average_power_kw, quarter_hour_start

from .const import (
    DOMAIN,
    HISTORY_RETENTION_DAYS,
    MIN_QUARTER_HOUR_SAMPLES,
    STORAGE_VERSION,
)

MIN_INTERVAL_COVERAGE_SECONDS = 720
MAX_SAMPLE_GAP_SECONDS = 120


class EnergyHistory:
    """Keep only the compact measurements needed for learning and peak tracking."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry_id}_history")
        self.samples: list[dict[str, Any]] = []
        self.intervals: list[dict[str, Any]] = []
        self.current_interval: dict[str, Any] | None = None
        self._last_save: datetime | None = None

    async def async_load(self) -> None:
        """Load stored history, tolerating an empty or outdated storage file."""
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            return
        self.samples = stored.get("samples", []) if isinstance(stored.get("samples"), list) else []
        self.intervals = (
            stored.get("intervals", []) if isinstance(stored.get("intervals"), list) else []
        )
        current = stored.get("current_interval")
        self.current_interval = current if isinstance(current, dict) else None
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
                start = datetime.fromtimestamp(int(current["start"]), timezone.utc)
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

    def add_learning_sample(self, sample: dict[str, Any]) -> None:
        """Add a compact sample for the load learner."""
        self.samples.append(sample)
        self._trim()

    def _trim(self) -> None:
        """Apply the configured retention window to samples and intervals."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=HISTORY_RETENTION_DAYS)
        cutoff_ts = cutoff.timestamp()
        kept_samples: list[dict[str, Any]] = []
        for sample in self.samples:
            try:
                stamp = datetime.fromisoformat(sample["timestamp"]).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            if stamp >= cutoff_ts:
                kept_samples.append(sample)
        self.samples = kept_samples
        kept_intervals: list[dict[str, Any]] = []
        for interval in self.intervals:
            try:
                stamp = datetime.fromisoformat(interval["timestamp"]).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            if stamp >= cutoff_ts:
                kept_intervals.append(interval)
        self.intervals = kept_intervals[-5000:]

    async def async_save(self, *, force: bool = False) -> None:
        """Persist the compact store at most once per minute unless forced."""
        now = datetime.now(timezone.utc)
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
                "current_interval": self.current_interval,
            }
        )
        self._last_save = now
