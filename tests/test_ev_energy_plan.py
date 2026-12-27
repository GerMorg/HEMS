import asyncio
from datetime import datetime
from types import SimpleNamespace

from custom_components.home_energy_manager.actuator import HEMSControlAdapter
from custom_components.home_energy_manager.const import (
    CONF_EV_BATTERY_CAPACITY_KWH,
    CONF_EV_CHARGING_EFFICIENCY_PCT,
)
from custom_components.home_energy_manager.hem_core.mobility import (
    required_ev_charge_shortfall_ac_wh,
    required_trip_charge_energy_wh,
)


def test_18_km_commute_at_37_percent_does_not_trigger_grid_top_up() -> None:
    journey_ac_wh = required_trip_charge_energy_wh(
        distance_km=18,
        consumption_kwh_per_100km=20,
        charging_efficiency_pct=90,
        buffer_pct=5,
    )
    assert journey_ac_wh == 4200
    # Example only: 77 kWh usable capacity * 37% = 28.49 kWh on board.
    shortfall = required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=journey_ac_wh,
        available_battery_energy_wh=77_000 * 0.37,
        charging_efficiency_pct=90,
    )
    assert shortfall == 0


def test_longer_trip_calculates_only_energy_missing_at_planning_time() -> None:
    journey_ac_wh = required_trip_charge_energy_wh(
        distance_km=150,
        consumption_kwh_per_100km=20,
        charging_efficiency_pct=90,
        buffer_pct=5,
    )
    assert journey_ac_wh == 35_000
    shortfall = required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=journey_ac_wh,
        available_battery_energy_wh=77_000 * 0.37,
        charging_efficiency_pct=90,
    )
    assert shortfall == 3345


def test_missing_or_invalid_planning_energy_blocks_shortfall() -> None:
    assert required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=4200,
        available_battery_energy_wh=None,
        charging_efficiency_pct=90,
    ) is None
    assert required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=4200,
        available_battery_energy_wh=2000,
        charging_efficiency_pct=70,
    ) is None


class _History:
    def __init__(self) -> None:
        self.ev_energy_plan = None
        self.saved = False

    def set_ev_energy_plan(self, plan: dict) -> None:
        self.ev_energy_plan = dict(plan)

    async def async_save(self, *, force: bool = False) -> None:
        self.saved = force



def test_running_goe_session_never_creates_a_plan_from_id4_soc() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter.coordinator = SimpleNamespace(
        options={
            CONF_EV_BATTERY_CAPACITY_KWH: 77.0,
            CONF_EV_CHARGING_EFFICIENCY_PCT: 90.0,
        }
    )
    adapter.history = _History()
    adapter._goe_energy_limit_entities = lambda: ("number.goe_dwo", "sensor.goe_wh")
    adapter._goe_session_energy_wh = lambda entity_id, now: (0.0, 3.0, None)
    trip = {
        "trip_key": "mobility_history|2026-12-24T07:00:00+01:00|18.0",
        "source": "mobility_history",
        "distance_km": 18.0,
    }
    snapshot = {
        "ev_planning_soc_pct": 5.0,
        "ev_planning_soc_age_seconds": 5,
        "ev_planning_soc_status": "ok",
        "ev_planning_soc_updated_at": "2026-12-23T20:15:00+01:00",
    }

    async def exercise() -> None:
        result = await adapter._get_or_create_ev_energy_plan(
            trip,
            snapshot,
            datetime.fromisoformat("2026-12-23T20:16:00+01:00"),
            4200.0,
            connected=True,
            charging_power_w=-3200.0,
        )
        assert result["status"] == "waiting_for_energy_estimate"
        assert adapter.history.ev_energy_plan is None
        assert adapter.history.saved is False

    asyncio.run(exercise())



def test_any_positive_goe_session_energy_blocks_new_soc_snapshot() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter.coordinator = SimpleNamespace(
        options={
            CONF_EV_BATTERY_CAPACITY_KWH: 77.0,
            CONF_EV_CHARGING_EFFICIENCY_PCT: 90.0,
        }
    )
    adapter.history = _History()
    adapter._goe_energy_limit_entities = lambda: ("number.goe_dwo", "sensor.goe_wh")
    adapter._goe_session_energy_wh = lambda entity_id, now: (0.5, 3.0, None)
    trip = {"trip_key": "test-trip", "source": "manual_trip", "distance_km": 18.0}
    snapshot = {
        "ev_planning_soc_pct": 37.0,
        "ev_planning_soc_age_seconds": 60,
        "ev_planning_soc_status": "ok",
    }

    async def exercise() -> None:
        result = await adapter._get_or_create_ev_energy_plan(
            trip,
            snapshot,
            datetime.fromisoformat("2026-12-23T20:16:00+01:00"),
            4200.0,
            connected=True,
            charging_power_w=None,
        )
        assert result["status"] == "waiting_for_energy_estimate"
        assert adapter.history.ev_energy_plan is None
        assert adapter.history.saved is False

    asyncio.run(exercise())


def test_id4_soc_is_sampled_once_then_ignored_for_same_trip() -> None:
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
    snapshot = {
        "ev_planning_soc_pct": 37.0,
        "ev_planning_soc_age_seconds": 600,
        "ev_planning_soc_status": "ok",
        "ev_planning_soc_updated_at": "2026-12-23T20:00:00+01:00",
    }

    async def exercise() -> None:
        first = await adapter._get_or_create_ev_energy_plan(
            trip,
            snapshot,
            datetime.fromisoformat("2026-12-23T20:10:00+01:00"),
            4200.0,
        )
        assert first["status"] == "ready"
        assert first["planning_soc_pct"] == 37.0
        assert first["charge_energy_shortfall_wh"] == 0
        assert adapter.history.saved is True

        # A later VW cloud reading must not alter an already planned trip.
        later_snapshot = {
            **snapshot,
            "ev_planning_soc_pct": 5.0,
            "ev_planning_soc_age_seconds": 15,
            "ev_planning_soc_updated_at": "2026-12-23T20:15:00+01:00",
        }
        second = await adapter._get_or_create_ev_energy_plan(
            trip,
            later_snapshot,
            datetime.fromisoformat("2026-12-23T20:16:00+01:00"),
            4200.0,
        )
        assert second == first
        assert second["planning_soc_pct"] == 37.0

    asyncio.run(exercise())


def test_ev_charge_shortfall_adds_base_floor_beneath_trip_energy() -> None:
    from custom_components.home_energy_manager.hem_core.mobility import (
        required_ev_charge_shortfall_ac_wh,
    )

    shortfall = required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=4200,
        available_battery_energy_wh=77_000 * 0.37,
        charging_efficiency_pct=90,
        minimum_battery_energy_wh=77_000 * 0.40,
    )
    assert shortfall == 6767


def test_ev_baseline_only_recovery_can_be_planned_without_a_trip() -> None:
    from custom_components.home_energy_manager.hem_core.mobility import (
        required_ev_charge_shortfall_ac_wh,
    )

    shortfall = required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=0,
        available_battery_energy_wh=77_000 * 0.20,
        charging_efficiency_pct=90,
        minimum_battery_energy_wh=77_000 * 0.40,
    )
    assert shortfall == 17112


def test_ev_base_floor_is_validated_and_zero_trip_requires_a_floor() -> None:
    from custom_components.home_energy_manager.hem_core.mobility import (
        required_ev_charge_shortfall_ac_wh,
    )

    assert required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=0,
        available_battery_energy_wh=20_000,
        charging_efficiency_pct=90,
    ) is None
    assert required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=4200,
        available_battery_energy_wh=20_000,
        charging_efficiency_pct=90,
        minimum_battery_energy_wh=130_000,
    ) is None
