import asyncio
from datetime import UTC, datetime, timedelta

from custom_components.home_energy_manager.history import EnergyHistory


def _history() -> EnergyHistory:
    history = object.__new__(EnergyHistory)
    history.samples = []
    history.intervals = []
    history.pv_forecasts = []
    history.load_profiles = []
    history.current_interval = None
    history.current_load_interval = None
    history._profile_month_stores = {}
    history._profile_months = set()
    history._dirty_profile_months = set()
    history._removed_profile_months = set()
    history._last_save = None
    history._last_profile_save = None
    return history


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
