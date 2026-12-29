import asyncio
from datetime import UTC, datetime, timedelta

from custom_components.home_energy_manager.history import EnergyHistory


def _history() -> EnergyHistory:
    history = object.__new__(EnergyHistory)
    history.samples = []
    history.mobility_samples = []
    history._mobility_dirty = False
    history.intervals = []
    history.pv_forecasts = []
    history.load_profiles = []
    history.current_interval = None
    history.current_load_interval = None
    history.trip_plan = None
    history.trip_draft = None
    history._profile_month_stores = {}
    history._profile_months = set()
    history._dirty_profile_months = set()
    history._removed_profile_months = set()
    history._last_save = None
    history._last_profile_save = None
    return history


def test_mobility_event_stream_records_only_changed_evidence() -> None:
    history = _history()
    start = datetime.now(UTC)
    assert history.add_mobility_sample(
        start,
        ev_connected=True,
        ev_connected_updated_at=(start - timedelta(hours=2)).isoformat(),
        ev_odometer_km=10_000,
        ev_odometer_updated_at=(start - timedelta(minutes=5)).isoformat(),
    )
    assert not history.add_mobility_sample(
        start + timedelta(seconds=15),
        ev_connected=True,
        ev_connected_updated_at=(start - timedelta(hours=2)).isoformat(),
        ev_odometer_km=10_000,
        ev_odometer_updated_at=(start - timedelta(minutes=5)).isoformat(),
    )
    assert history.add_mobility_sample(
        start + timedelta(seconds=30),
        ev_connected=False,
        ev_connected_updated_at=(start - timedelta(seconds=30)).isoformat(),
        ev_odometer_km=10_000,
        ev_odometer_updated_at=(start - timedelta(minutes=5)).isoformat(),
    )
    assert history.add_mobility_sample(
        start + timedelta(seconds=45),
        ev_connected=False,
        ev_odometer_km=10_018,
        ev_odometer_updated_at=(start + timedelta(seconds=45)).isoformat(),
    )
    assert len(history.mobility_samples) == 3
    assert history.samples == []
    assert history._mobility_dirty is True
    assert history.mobility_samples[0]["ev_connected_updated_at"] == (
        start - timedelta(hours=2)
    ).isoformat()
    assert history.mobility_samples[1]["ev_connected_updated_at"] == (
        start - timedelta(seconds=30)
    ).isoformat()


def test_legacy_mobility_samples_migrate_to_dedicated_persistent_store(monkeypatch) -> None:
    from custom_components.home_energy_manager import history as history_module

    persisted: dict[str, dict] = {}
    legacy = {
        "timestamp": datetime.now(UTC).isoformat(),
        "ev_connected": False,
        "ev_odometer_km": 10_018.0,
        "ev_odometer_updated_at": datetime.now(UTC).isoformat(),
    }

    class FakeStore:
        def __init__(self, hass, version, key, **kwargs):
            self.key = key

        async def async_load(self):
            return persisted.get(self.key)

        async def async_save(self, data):
            persisted[self.key] = dict(data)

        async def async_remove(self):
            persisted.pop(self.key, None)

    monkeypatch.setattr(history_module, "Store", FakeStore)

    async def exercise() -> None:
        persisted["home_energy_manager_mobility-migration_history"] = {
            "samples": [legacy]
        }
        history = EnergyHistory(object(), "mobility-migration")
        await history.async_load()
        assert history.mobility_samples == [legacy]
        assert history._mobility_dirty is True
        await history.async_save_mobility()
        assert persisted["home_energy_manager_mobility-migration_mobility"] == {
            "samples": [legacy]
        }

        restored = EnergyHistory(object(), "mobility-migration")
        await restored.async_load()
        assert restored.mobility_samples == [legacy]
        assert restored._mobility_dirty is False

    asyncio.run(exercise())


def test_raw_samples_are_aggregated_to_valid_quarter_hour_profiles() -> None:
    history = _history()
    start = datetime.now(UTC).replace(second=0, microsecond=0)
    start = start.replace(minute=(start.minute // 15) * 15)
    for offset, base, total in (
        (0, 900, 1100),
        (300, 1000, 1200),
        (600, 1100, 1300),
    ):
        history.add_learning_sample(
            {
                "timestamp": (start + timedelta(seconds=offset)).isoformat(),
                "house_load_w": base,
                "total_house_load_w": total,
                "pv_power_w": 1800,
                "ev_charging_power_w": 200,
                "normalization_version": 3,
            }
        )
    # The first sample of the next quarter closes the previous one.
    history.add_learning_sample(
        {
            "timestamp": (start + timedelta(seconds=900)).isoformat(),
            "house_load_w": 1000,
            "total_house_load_w": 1200,
            "pv_power_w": 0,
            "ev_charging_power_w": 0,
            "normalization_version": 3,
        }
    )
    assert len(history.load_profiles) == 1
    profile = history.load_profiles[0]
    assert profile["house_load_w"] == 1000
    assert profile["total_house_load_w"] == 1200
    assert profile["pv_power_w"] == 1800
    assert profile["ev_charging_power_w"] == 200
    assert profile["sample_count"] == 3
    assert profile["coverage_seconds"] == 600
    assert profile["normalization_version"] == 3
    assert len(history._profile_months) == 1
    assert history._profile_months == history._dirty_profile_months
    assert profile["timestamp"][:7] in history._profile_months


def test_invalid_or_inadequately_covered_quarters_are_not_learned() -> None:
    history = _history()
    start = datetime.now(UTC).replace(second=0, microsecond=0)
    start = start.replace(minute=(start.minute // 15) * 15)
    for offset in (0, 700):
        history.add_learning_sample(
            {
                "timestamp": (start + timedelta(seconds=offset)).isoformat(),
                "house_load_w": 1000,
                "total_house_load_w": 1100,
                "normalization_version": 3,
            }
        )
    history.add_learning_sample(
        {
            "timestamp": (start + timedelta(seconds=900)).isoformat(),
            "house_load_w": 1000,
            "total_house_load_w": 1100,
            "normalization_version": 3,
        }
    )
    assert history.load_profiles == []



def test_manual_trip_dashboard_draft_survives_restart(monkeypatch) -> None:
    from custom_components.home_energy_manager import history as history_module

    persisted: dict[str, dict] = {}

    class FakeStore:
        def __init__(self, hass, version, key, **kwargs):
            self.key = key

        async def async_load(self):
            return persisted.get(self.key)

        async def async_save(self, data):
            persisted[self.key] = dict(data)

        async def async_remove(self):
            persisted.pop(self.key, None)

    monkeypatch.setattr(history_module, "Store", FakeStore)

    async def exercise() -> None:
        history = EnergyHistory(object(), "trip-draft")
        draft = {
            "departure_at": "2026-12-20T07:30:00+01:00",
            "distance_km": 245.0,
            "departure_confirmed": True,
            "distance_confirmed": True,
            "submitted": False,
        }
        history.set_trip_draft(draft)
        await history.async_save(force=True)

        restored = EnergyHistory(object(), "trip-draft")
        await restored.async_load()
        assert restored.trip_draft == draft

    asyncio.run(exercise())


def test_frozen_ev_energy_plan_survives_restart(monkeypatch) -> None:
    from custom_components.home_energy_manager import history as history_module

    persisted: dict[str, dict] = {}

    class FakeStore:
        def __init__(self, hass, version, key, **kwargs):
            self.key = key

        async def async_load(self):
            return persisted.get(self.key)

        async def async_save(self, data):
            persisted[self.key] = dict(data)

        async def async_remove(self):
            persisted.pop(self.key, None)

    monkeypatch.setattr(history_module, "Store", FakeStore)

    async def exercise() -> None:
        history = EnergyHistory(object(), "frozen-energy")
        plan = {
            "status": "ready",
            "trip_key": "mobility_history|2026-12-24T07:00:00+01:00|18.0",
            "planning_soc_pct": 37.0,
            "charge_energy_shortfall_wh": 0,
            "created_at": "2026-12-23T20:00:00+01:00",
        }
        history.set_ev_energy_plan(plan)
        await history.async_save(force=True)

        restored = EnergyHistory(object(), "frozen-energy")
        await restored.async_load()
        assert restored.ev_energy_plan == plan

    asyncio.run(exercise())


def test_month_partitioned_profiles_survive_restart_without_rewriting_raw_store(
    monkeypatch,
) -> None:
    from custom_components.home_energy_manager import history as history_module

    persisted: dict[str, dict] = {}

    class FakeStore:
        def __init__(self, hass, version, key, **kwargs):
            self.key = key

        async def async_load(self):
            return persisted.get(self.key)

        async def async_save(self, data):
            persisted[self.key] = dict(data)

        async def async_remove(self):
            persisted.pop(self.key, None)

    monkeypatch.setattr(history_module, "Store", FakeStore)

    async def exercise() -> None:
        history = EnergyHistory(object(), "partition-test")
        await history.async_load()
        start = datetime.now(UTC).replace(second=0, microsecond=0)
        start = start.replace(minute=(start.minute // 15) * 15)
        for offset in (0, 300, 600, 900):
            history.add_learning_sample(
                {
                    "timestamp": (start + timedelta(seconds=offset)).isoformat(),
                    "house_load_w": 900 + offset / 10,
                    "total_house_load_w": 1100 + offset / 10,
                    "normalization_version": 3,
                }
            )
        await history.async_save(force=True)

        month_key = start.strftime("%Y-%m")
        profile_store_key = (
            f"home_energy_manager_partition-test_profiles_{month_key}"
        )
        assert profile_store_key in persisted
        assert "load_profiles" not in persisted["home_energy_manager_partition-test_history"]
        assert month_key in persisted[
            "home_energy_manager_partition-test_history"
        ]["profile_months"]

        restored = EnergyHistory(object(), "partition-test")
        await restored.async_load()
        assert len(restored.load_profiles) == 1
        assert restored.load_profiles[0]["house_load_w"] == 930.0
        assert restored.load_profiles[0]["total_house_load_w"] == 1130.0

    asyncio.run(exercise())



def test_grid_import_interval_uses_time_weighted_integration_and_projection() -> None:
    history = _history()
    start = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    offsets = [0, 15, 30, 45, 60, 75, 90, 105, 120, 210, 300, 390, 480, 570, 660, 750, 840, 885]
    powers = [1000 + index * 250 for index in range(len(offsets))]

    for offset, power in zip(offsets[:14], powers[:14], strict=True):
        history.record_grid_sample(start + timedelta(seconds=offset), power)

    elapsed_energy_ws = sum(
        (powers[index] + powers[index + 1]) * 0.5 * (offsets[index + 1] - offsets[index])
        for index in range(13)
    ) + powers[13] * 30
    metrics = history.current_quarter_metrics(start + timedelta(seconds=600))

    assert metrics["status"] == "ready"
    assert metrics["average_import_kw"] == round(elapsed_energy_ws / 600 / 1000, 4)
    assert metrics["projected_import_kw"] == round(
        (elapsed_energy_ws + powers[13] * 300) / 900 / 1000, 4
    )
    assert metrics["interval_elapsed_pct"] == 66.7

    for offset, power in zip(offsets[14:], powers[14:], strict=True):
        history.record_grid_sample(start + timedelta(seconds=offset), power)

    full_energy_ws = sum(
        (powers[index] + powers[index + 1]) * 0.5 * (offsets[index + 1] - offsets[index])
        for index in range(len(offsets) - 1)
    ) + powers[-1] * 15
    history.record_grid_sample(start + timedelta(seconds=900), 2000)

    assert len(history.intervals) == 1
    interval = history.intervals[0]
    assert interval["aggregation_method"] == "time_weighted_net_v2"
    assert interval["coverage_seconds"] == 900
    assert interval["sample_count"] == len(offsets)
    assert interval["average_import_kw"] == round(full_energy_ws / 900 / 1000, 4)


def test_grid_import_interval_is_rejected_after_a_material_sample_gap() -> None:
    history = _history()
    start = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    offsets = [*range(0, 301, 15), *range(480, 886, 15)]

    for offset in offsets:
        history.record_grid_sample(start + timedelta(seconds=offset), 2500)

    history.record_grid_sample(start + timedelta(seconds=900), 2500)

    assert history.intervals == []


def test_current_quarter_projection_rejects_stale_grid_samples() -> None:
    history = _history()
    start = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    for offset, power in ((0, 1000), (15, 1500), (30, 2000)):
        history.record_grid_sample(start + timedelta(seconds=offset), power)

    metrics = history.current_quarter_metrics(start + timedelta(seconds=180))

    assert metrics["status"] == "stale"
    assert metrics["average_import_kw"] is None
    assert metrics["projected_import_kw"] is None



def test_legacy_in_progress_grid_interval_is_dropped_without_losing_history(monkeypatch) -> None:
    from custom_components.home_energy_manager import history as history_module

    now = datetime.now(UTC)
    profile_time = now - timedelta(minutes=15)
    month_key = profile_time.strftime("%Y-%m")
    profile = {
        "timestamp": profile_time.isoformat(),
        "house_load_w": 1000.0,
        "total_house_load_w": 1200.0,
        "pv_power_w": 2000.0,
        "ev_charging_power_w": 200.0,
        "sample_count": 4,
        "coverage_seconds": 300,
        "normalization_version": 3,
    }
    raw_sample = {
        "timestamp": (profile_time - timedelta(minutes=15)).isoformat(),
        "house_load_w": 900.0,
        "total_house_load_w": 1100.0,
        "normalization_version": 3,
    }
    completed_interval = {
        "timestamp": profile_time.isoformat(),
        "average_import_kw": 2.4,
        "sample_count": 60,
    }
    persisted = {
        "home_energy_manager_preserve-test_history": {
            "samples": [raw_sample],
            "intervals": [completed_interval],
            "current_interval": {
                "start": int(now.timestamp() // 900) * 900,
                "sum_w": 10000.0,
                "sample_count": 8,
                "first_sample": now.timestamp() - 120,
                "last_sample": now.timestamp(),
            },
            "profile_months": [month_key],
        },
        f"home_energy_manager_preserve-test_profiles_{month_key}": {
            "profiles": [profile],
        },
    }

    class FakeStore:
        def __init__(self, hass, version, key, **kwargs):
            self.key = key

        async def async_load(self):
            return persisted.get(self.key)

        async def async_save(self, data):
            persisted[self.key] = dict(data)

        async def async_remove(self):
            persisted.pop(self.key, None)

    monkeypatch.setattr(history_module, "Store", FakeStore)

    async def exercise() -> None:
        history = EnergyHistory(object(), "preserve-test")
        await history.async_load()

        assert history.current_interval is None
        assert history.samples == [raw_sample]
        assert history.intervals == [completed_interval]
        assert history.load_profiles == [profile]

    asyncio.run(exercise())



def test_current_quarter_projection_expires_at_quarter_boundary() -> None:
    history = _history()
    start = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    for offset in range(0, 886, 15):
        history.record_grid_sample(start + timedelta(seconds=offset), 3000)

    metrics = history.current_quarter_metrics(start + timedelta(seconds=900))

    assert metrics["status"] == "interval_elapsed"
    assert metrics["average_import_kw"] is None
    assert metrics["projected_import_kw"] is None


def test_pv_forecast_verification_ignores_legacy_ac_output_samples(monkeypatch) -> None:
    """Only samples measured under current PV-generator semantics verify forecasts."""
    from custom_components.home_energy_manager import history as history_module

    history = _history()
    history.pv_forecasts = [
        {
            "issued_at": "2026-12-18T10:00:00+00:00",
            "normalization_version": 4,
        }
    ]
    history.samples = [
        {"normalization_version": 3, "pv_power_w": 2500},
        {"normalization_version": 4, "pv_power_w": 0},
    ]
    captured = {}

    def fake_verify(forecasts, samples, *, now):
        captured["forecasts"] = forecasts
        captured["samples"] = samples
        captured["now"] = now
        return 1

    monkeypatch.setattr(
        history_module, "verify_pv_forecast_snapshots", fake_verify
    )
    now = datetime.now(UTC)

    assert history.verify_pv_forecasts(now) == 1
    assert captured["samples"] == [
        {"normalization_version": 4, "pv_power_w": 0}
    ]
    assert captured["forecasts"] == history.pv_forecasts
