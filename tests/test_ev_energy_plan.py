import asyncio
from datetime import datetime
from types import SimpleNamespace

from custom_components.home_energy_manager.actuator import HEMSControlAdapter
from custom_components.home_energy_manager.const import (
    CONF_EV_BATTERY_CAPACITY_KWH,
    CONF_EV_CHARGING_EFFICIENCY_PCT,
)


class _History:
    def __init__(self) -> None:
        self.ev_energy_plan = None
        self.saved = False

    def set_ev_energy_plan(self, plan: dict) -> None:
        self.ev_energy_plan = dict(plan)

    async def async_save(self, *, force: bool = False) -> None:
        self.saved = force


def test_id4_soc_is_sampled_once_and_frozen_for_live_charging() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter.coordinator = SimpleNamespace(
        options={
            CONF_EV_BATTERY_CAPACITY_KWH: 77.0,
            CONF_EV_CHARGING_EFFICIENCY_PCT: 90.0,
        }
    )
    adapter.history = _History()
    trip = {
        "trip_key": "mobility_history|2026-12-24T07:00:00+01:00|18.0",
        "source": "mobility_history",
        "distance_km": 18.0,
    }
    planning_snapshot = {
        "ev_planning_soc_pct": 37.0,
        "ev_planning_soc_age_seconds": 600,
        "ev_planning_soc_status": "ok",
        "ev_planning_soc_updated_at": "2026-12-23T20:00:00+01:00",
    }

    async def exercise() -> None:
        first = await adapter._get_or_create_ev_energy_plan(
            trip,
            planning_snapshot,
            datetime.fromisoformat("2026-12-23T20:10:00+01:00"),
            4200.0,
        )
        assert first["status"] == "ready"
        assert first["planning_soc_pct"] == 37.0
        assert first["charge_energy_shortfall_wh"] == 0
        assert adapter.history.saved is True

        # A later cloud update must not change the already-created trip target.
        later_snapshot = {
            **planning_snapshot,
            "ev_planning_soc_pct": 5.0,
            "ev_planning_soc_age_seconds": 15,
            "ev_planning_soc_updated_at": "2026-12-23T20:15:00+01:00",
        }
        second = await adapter._get_or_create_ev_energy_plan(
            trip,
            later_snapshot,
            __import__("datetime").datetime.fromisoformat("2026-12-23T20:16:00+01:00"),
            4200.0,
        )
        assert second == first
        assert second["planning_soc_pct"] == 37.0

    asyncio.run(exercise())
