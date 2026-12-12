import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from custom_components.home_energy_manager.history import EnergyHistory


def test_learning_samples_are_folded_into_compact_daily_profile() -> None:
    history = EnergyHistory.__new__(EnergyHistory)
    history.samples = []
    history.daily_profiles = []
    history._daily_profile_index = {}
    history._trim = lambda: None

    history.add_learning_sample(
        {
            "timestamp": "2026-12-12T10:05:00+00:00",
            "house_load_w": 800,
            "total_house_load_w": 1200,
            "ev_charging_power_w": 400,
        },
        timezone_name="Europe/Vienna",
        region_code="AT-12",
    )
    history.add_learning_sample(
        {
            "timestamp": "2026-12-12T10:10:00+00:00",
            "house_load_w": 1000,
            "total_house_load_w": 1500,
            "ev_charging_power_w": 500,
        },
        timezone_name="Europe/Vienna",
        region_code="AT-12",
    )

    profile = history.daily_profiles[0]
    assert profile["date"] == "2026-12-12"
    slot = profile["slots"][44]  # 11:00–11:15 local; UTC 10:xx = Vienna 11:xx
    assert slot == [1800.0, 2, 2700.0, 2, 900.0, 2]
    assert len(profile["slots"]) == 96



def test_existing_recent_samples_are_backfilled_once_on_upgrade() -> None:
    async def exercise() -> None:
        now = datetime.now(UTC).replace(second=0, microsecond=0)
        existing = {
            "samples": [
                {
                    "timestamp": now.isoformat(),
                    "house_load_w": 950,
                    "total_house_load_w": 1250,
                    "normalization_version": 3,
                },
                {
                    "timestamp": now.isoformat(),
                    "house_load_w": 500,
                    "normalization_version": 2,
                },
            ],
            "intervals": [],
            "pv_forecasts": [],
            "current_interval": None,
        }
        executor = AsyncMock(side_effect=lambda function: function())
        history = EnergyHistory.__new__(EnergyHistory)
        history._hass = SimpleNamespace(async_add_executor_job=executor)
        history._store = SimpleNamespace(async_load=AsyncMock(return_value=existing))
        history._last_save = None

        await history.async_load(timezone_name="Europe/Vienna", region_code="AT-12")

        assert len(history.samples) == 2
        assert history._daily_profiles_migrated is True
        assert len(history.daily_profiles) == 1
        profile = history.daily_profiles[0]
        local = now.astimezone(ZoneInfo("Europe/Vienna"))
        slot_index = local.hour * 4 + local.minute // 15
        slot = profile["slots"][slot_index]
        assert slot[0:4] == [950.0, 1, 1250.0, 1]
        assert executor.await_count == 1

    asyncio.run(exercise())
