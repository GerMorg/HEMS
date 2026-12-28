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
        # Trip energy is now planned on top of the 40% battery floor.
        assert first["charge_energy_shortfall_wh"] == 6767
        assert first["minimum_target_soc_pct"] == 40.0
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



def test_baseline_recovery_trip_arms_below_one_point_hysteresis() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter.coordinator = SimpleNamespace(
        options={
            CONF_EV_BATTERY_CAPACITY_KWH: 77.0,
            "ev_baseline_soc_pct": 40.0,
        }
    )
    adapter.history = _History()
    now = datetime.fromisoformat("2026-12-27T12:00:00+01:00")
    data = {
        "ev_planning_soc_pct": 38.5,
        "ev_planning_soc_age_seconds": 300,
        "ev_planning_soc_status": "ok",
    }
    trip = adapter._baseline_recovery_trip(data, now)
    assert trip is not None
    assert trip["source"] == "battery_baseline"
    assert trip["required_energy_wh"] == 0.0
    assert trip["departure_at"] is None

    data["ev_planning_soc_pct"] = 39.2
    assert adapter._baseline_recovery_trip(data, now) is None


def test_baseline_only_energy_plan_freezes_soc_and_computes_wallbox_energy() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter.coordinator = SimpleNamespace(
        options={
            CONF_EV_BATTERY_CAPACITY_KWH: 77.0,
            CONF_EV_CHARGING_EFFICIENCY_PCT: 90.0,
            "ev_baseline_soc_pct": 40.0,
        }
    )
    adapter.history = _History()
    trip = {
        "trip_key": "battery_baseline|40.0|77.00",
        "source": "battery_baseline",
        "departure_at": None,
    }
    snapshot = {
        "ev_planning_soc_pct": 20.0,
        "ev_planning_soc_age_seconds": 300,
        "ev_planning_soc_status": "ok",
        "ev_planning_soc_updated_at": "2026-12-27T11:55:00+01:00",
    }

    async def exercise() -> None:
        plan = await adapter._get_or_create_ev_energy_plan(
            trip,
            snapshot,
            datetime.fromisoformat("2026-12-27T12:00:00+01:00"),
            0.0,
            connected=False,
        )
        assert plan["status"] == "ready"
        assert plan["source"] == "battery_baseline"
        assert plan["planning_soc_pct"] == 20.0
        assert plan["minimum_target_soc_pct"] == 40.0
        assert plan["charge_energy_shortfall_wh"] == 17112
        assert adapter.history.ev_energy_plan == plan

    asyncio.run(exercise())


def test_new_trip_uses_frozen_soc_plus_fresh_goe_energy_without_live_soc() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter.coordinator = SimpleNamespace(
        options={
            CONF_EV_BATTERY_CAPACITY_KWH: 77.0,
            CONF_EV_CHARGING_EFFICIENCY_PCT: 90.0,
            "ev_baseline_soc_pct": 40.0,
        }
    )
    adapter.history = _History()
    adapter.history.ev_energy_plan = {
        "status": "ready",
        "trip_key": "battery_baseline|40.0|77.00",
        "source": "battery_baseline",
        "planning_soc_pct": 20.0,
        "planning_soc_age_seconds": 600,
        "planning_soc_updated_at": "2026-12-27T08:00:00+01:00",
        "battery_capacity_kwh": 77.0,
        "charging_efficiency_pct": 90.0,
        "available_battery_energy_wh": 15400.0,
        "goe_session_start_wh": 0.0,
        "charge_energy_shortfall_wh": 17112,
        "initial_charge_energy_shortfall_wh": 17112,
    }
    adapter._goe_energy_limit_entities = lambda: ("number.goe_dwo", "sensor.goe_wh")
    adapter._goe_session_energy_wh = lambda entity_id, now: (3000.0, 3.0, None)
    trip = {
        "trip_key": "mobility_history|2026-12-28T07:00:00+01:00|18.0",
        "source": "mobility_history",
        "distance_km": 18.0,
    }
    snapshot = {
        "ev_planning_soc_status": "unavailable",
        "ev_planning_soc_pct": 10.0,
        "ev_planning_soc_age_seconds": 90000,
    }

    async def exercise() -> None:
        plan = await adapter._get_or_create_ev_energy_plan(
            trip,
            snapshot,
            datetime.fromisoformat("2026-12-27T12:00:00+01:00"),
            4200.0,
            connected=True,
            charging_power_w=-3200.0,
        )
        # The old 15.4 kWh snapshot plus 2.7 kWh battery-side session energy
        # is used; the stale live VW reading is ignored.
        assert plan["status"] == "ready"
        assert plan["planning_soc_pct"] == 20.0
        assert plan["available_battery_energy_wh"] == 18100
        assert plan["minimum_target_soc_pct"] == 40.0
        assert plan["goe_session_start_wh"] == 3000.0

    asyncio.run(exercise())


def test_baseline_session_counter_reset_blocks_additional_charging() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter.coordinator = SimpleNamespace(
        options={
            CONF_EV_BATTERY_CAPACITY_KWH: 77.0,
            CONF_EV_CHARGING_EFFICIENCY_PCT: 90.0,
            "ev_baseline_soc_pct": 40.0,
        }
    )
    adapter.history = _History()
    adapter.history.ev_energy_plan = {
        "status": "ready",
        "trip_key": "battery_baseline|40.0|77.00",
        "source": "battery_baseline",
        "minimum_target_soc_pct": 40.0,
        "battery_capacity_kwh": 77.0,
        "journey_ac_energy_wh": 0.0,
        "goe_session_start_wh": 0.0,
        "goe_session_energy_at_plan_wh": 500.0,
        "goe_session_last_wh": 2500.0,
        "initial_charge_energy_shortfall_wh": 17112,
        "charge_energy_shortfall_wh": 15112,
    }
    adapter._goe_energy_limit_entities = lambda: ("number.goe_dwo", "sensor.goe_wh")
    # A sudden reduction within the same connection must not re-authorize
    # energy that could already have been delivered earlier in the session.
    adapter._goe_session_energy_wh = lambda entity_id, now: (100.0, 3.0, None)
    trip = {
        "trip_key": "battery_baseline|40.0|77.00",
        "source": "battery_baseline",
    }

    async def exercise() -> None:
        plan = await adapter._get_or_create_ev_energy_plan(
            trip,
            {},
            datetime.fromisoformat("2026-12-27T13:00:00+01:00"),
            0.0,
            connected=True,
            charging_power_w=None,
        )
        assert plan["status"] == "waiting_for_energy_estimate"
        assert "counter decreased" in plan["reason"]

    asyncio.run(exercise())


def test_active_baseline_plan_is_not_disarmed_by_a_later_id4_soc_update() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter.coordinator = SimpleNamespace(
        options={
            CONF_EV_BATTERY_CAPACITY_KWH: 77.0,
            "ev_baseline_soc_pct": 40.0,
        }
    )
    adapter.history = _History()
    adapter.history.ev_energy_plan = {
        "status": "ready",
        "source": "battery_baseline",
        "trip_key": "battery_baseline|40.0|77.00",
        "departure_at": None,
        "planning_soc_pct": 20.0,
        "minimum_target_soc_pct": 40.0,
        "battery_capacity_kwh": 77.0,
        "charge_energy_shortfall_wh": 17112,
        "initial_charge_energy_shortfall_wh": 17112,
        "goe_session_start_wh": 0.0,
        "goe_session_energy_at_plan_wh": 0.0,
    }
    # This later VW snapshot looks above the floor, but the baseline plan has
    # already frozen its original SoC and must wait for GO-E session accounting.
    later_snapshot = {
        "ev_planning_soc_pct": 75.0,
        "ev_planning_soc_age_seconds": 30,
        "ev_planning_soc_status": "ok",
    }
    now = datetime.fromisoformat("2026-12-27T13:00:00+01:00")
    trip = adapter._baseline_recovery_trip(later_snapshot, now)
    assert trip is not None
    assert trip["source"] == "battery_baseline"
    assert trip["departure_at"] is None
    assert trip["trip_key"] == adapter.history.ev_energy_plan["trip_key"]




def test_baseline_plan_blocks_stale_or_missing_goe_session_counter() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter.coordinator = SimpleNamespace(
        options={
            CONF_EV_BATTERY_CAPACITY_KWH: 77.0,
            "ev_baseline_soc_pct": 40.0,
        }
    )
    adapter.history = _History()
    adapter.history.ev_energy_plan = {
        "status": "ready",
        "source": "battery_baseline",
        "trip_key": "battery_baseline|40.0|77.00",
        "minimum_target_soc_pct": 40.0,
        "battery_capacity_kwh": 77.0,
        "journey_ac_energy_wh": 0.0,
        "goe_session_start_wh": 0.0,
        "goe_session_energy_at_plan_wh": 0.0,
        "goe_session_last_wh": 500.0,
        "initial_charge_energy_shortfall_wh": 5000,
        "charge_energy_shortfall_wh": 4500,
    }
    adapter._goe_energy_limit_entities = lambda: ("number.goe_dwo", "sensor.goe_wh")
    adapter._goe_session_energy_wh = (
        lambda entity_id, now: (None, 180.0, "session energy stale")
    )
    trip = {
        "trip_key": "battery_baseline|40.0|77.00",
        "source": "battery_baseline",
    }

    async def exercise() -> None:
        plan = await adapter._get_or_create_ev_energy_plan(
            trip,
            {},
            datetime.fromisoformat("2026-12-27T13:00:00+01:00"),
            0.0,
            connected=True,
            charging_power_w=None,
        )
        assert plan["status"] == "waiting_for_energy_estimate"
        assert "fresh GO-E session-energy counter is unavailable" in plan["reason"]

    asyncio.run(exercise())


def test_baseline_session_progress_is_persisted_in_250_wh_steps() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter.coordinator = SimpleNamespace(
        options={
            CONF_EV_BATTERY_CAPACITY_KWH: 77.0,
            "ev_baseline_soc_pct": 40.0,
        }
    )
    adapter.history = _History()
    adapter.history.ev_energy_plan = {
        "status": "ready",
        "source": "battery_baseline",
        "trip_key": "battery_baseline|40.0|77.00",
        "minimum_target_soc_pct": 40.0,
        "battery_capacity_kwh": 77.0,
        "journey_ac_energy_wh": 0.0,
        "goe_session_start_wh": 0.0,
        "goe_session_energy_at_plan_wh": 0.0,
        "goe_session_last_wh": 0.0,
        "goe_session_persisted_wh": 0.0,
        "initial_charge_energy_shortfall_wh": 5000,
        "charge_energy_shortfall_wh": 5000,
    }
    adapter._goe_energy_limit_entities = lambda: ("number.goe_dwo", "sensor.goe_wh")
    adapter._goe_session_energy_wh = lambda entity_id, now: (300.0, 3.0, None)
    trip = {
        "trip_key": "battery_baseline|40.0|77.00",
        "source": "battery_baseline",
    }

    async def exercise() -> None:
        plan = await adapter._get_or_create_ev_energy_plan(
            trip,
            {},
            datetime.fromisoformat("2026-12-27T13:00:00+01:00"),
            0.0,
            connected=True,
            charging_power_w=None,
        )
        assert plan["status"] == "ready"
        assert plan["session_progress_ac_wh"] == 300
        assert plan["goe_session_persisted_wh"] == 300
        assert adapter.history.ev_energy_plan["goe_session_last_wh"] == 300
        assert adapter.history.saved is True

    asyncio.run(exercise())



def test_trip_plus_baseline_energy_is_capped_at_usable_battery_capacity() -> None:
    from custom_components.home_energy_manager.hem_core.mobility import (
        required_ev_charge_shortfall_ac_wh,
    )

    # A 60 kWh wallbox-equivalent journey is about 54 kWh battery-side.
    # Adding a 40% reserve (30.8 kWh) would exceed a 77 kWh usable pack;
    # the planner targets at most 100% of that pack.
    shortfall = required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=60_000,
        available_battery_energy_wh=15_400,
        charging_efficiency_pct=90,
        minimum_battery_energy_wh=30_800,
        battery_capacity_wh=77_000,
    )
    assert shortfall == 68_445


def test_trip_energy_above_usable_capacity_never_creates_unbounded_energy() -> None:
    from custom_components.home_energy_manager.hem_core.mobility import (
        required_ev_charge_shortfall_ac_wh,
    )

    shortfall = required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=100_000,
        available_battery_energy_wh=10_000,
        charging_efficiency_pct=90,
        minimum_battery_energy_wh=30_800,
        battery_capacity_wh=77_000,
    )
    assert shortfall == 74_445


def test_confirmed_next_trip_is_not_disarmed_by_eco_or_late_default_recalculation() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter._last_ev_action = {
        "status": "automatic_stop",
        "trip_key": "manual_trip|2026-12-28T07:04:00+01:00|150.0",
        "source": "manual_trip",
        "goe_target_energy_wh": 9_480.0,
        "scheduled_current_a": 13,
        "charging_phases": 3,
        "priority_override": True,
        "grid_limit_overridden": False,
    }
    trip = {"trip_key": adapter._last_ev_action["trip_key"]}
    departure = datetime.fromisoformat("2026-12-28T07:04:00+01:00")
    now = datetime.fromisoformat("2026-12-28T06:01:00+01:00")
    schedule = {
        "mode": "default_charge",
        "reason": "The recalculated remaining deadline is no longer feasible.",
        "current_a": 16,
        "phases": 3,
        "deadline_feasible": False,
    }

    result = adapter._stabilize_trip_schedule(
        schedule,
        trip,
        departure=departure,
        target_energy_wh=9_480.0,
        now=now,
        current_limit_a=16,
        phase_control_available=True,
        timezone_name="Europe/Vienna",
        allow_active_plan_hold=True,
        safe_current_a=13,
    )

    assert result["mode"] == "automatic_stop"
    assert result["current_a"] == 13
    assert result["phases"] == 3
    assert result["phase_mode"] == "2"
    assert result["active_plan_held"] is True
    assert result["deadline_at_risk"] is True


def test_confirmed_next_trip_is_reduced_only_when_fresh_headroom_requires_it() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter._last_ev_action = {
        "status": "automatic_stop",
        "trip_key": "learned-trip",
        "source": "mobility_history",
        "goe_target_energy_wh": 8_000.0,
        "scheduled_current_a": 16,
        "charging_phases": 1,
    }
    trip = {"trip_key": "learned-trip"}
    departure = datetime.fromisoformat("2026-12-28T07:04:00+01:00")
    now = datetime.fromisoformat("2026-12-28T06:01:00+01:00")

    result = adapter._stabilize_trip_schedule(
        {"mode": "eco", "reason": "The top-up window has not started yet."},
        trip,
        departure=departure,
        target_energy_wh=8_000.0,
        now=now,
        current_limit_a=16,
        phase_control_available=True,
        timezone_name="Europe/Vienna",
        allow_active_plan_hold=True,
        safe_current_a=11,
    )

    assert result["mode"] == "automatic_stop"
    assert result["current_a"] == 11
    assert result["phases"] == 1
    assert result["active_plan_held"] is True


def test_next_trip_is_not_held_when_fresh_grid_headroom_is_unsafe() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    adapter._last_ev_action = {
        "status": "automatic_stop",
        "trip_key": "learned-trip",
        "goe_target_energy_wh": 8_000.0,
        "scheduled_current_a": 16,
        "charging_phases": 3,
    }
    trip = {"trip_key": "learned-trip"}
    departure = datetime.fromisoformat("2026-12-28T07:04:00+01:00")
    now = datetime.fromisoformat("2026-12-28T06:01:00+01:00")
    schedule = {"mode": "eco", "reason": "Grid headroom is below minimum."}

    result = adapter._stabilize_trip_schedule(
        schedule,
        trip,
        departure=departure,
        target_energy_wh=8_000.0,
        now=now,
        current_limit_a=16,
        phase_control_available=True,
        timezone_name="Europe/Vienna",
        allow_active_plan_hold=True,
        safe_current_a=None,
    )

    assert result is schedule


def test_fronius_optimizer_does_not_cycle_already_matching_setpoints_and_switches() -> None:
    adapter = object.__new__(HEMSControlAdapter)
    state_values = {
        "number.fronius_charge": "100",
        "number.fronius_discharge": "20",
        "switch.fronius_charge": "on",
        "switch.fronius_discharge": "on",
    }

    class _States:
        def get(self, entity_id):
            value = state_values.get(entity_id)
            return SimpleNamespace(state=value) if value is not None else None

    adapter.hass = SimpleNamespace(states=_States())
    adapter._entity_value_matches = lambda entity_id, value: (
        state_values.get(entity_id) == str(value).lower()
        if entity_id.startswith("switch.")
        else float(state_values[entity_id]) == float(value)
    )
    writes = []

    async def _write(entity_id, value):
        current = state_values[entity_id]
        desired = (
            ("on" if value else "off")
            if entity_id.startswith("switch.")
            else str(value)
        )
        if current == desired:
            return True
        writes.append((entity_id, value))
        state_values[entity_id] = desired
        return True

    adapter._write_entity = _write

    async def exercise() -> None:
        assert await adapter._write_fronius_dispatch_setpoints(
            setpoints=(
                ("number.fronius_charge", 100),
                ("number.fronius_discharge", 20),
            ),
            switches=("switch.fronius_charge", "switch.fronius_discharge"),
        )
        assert writes == []

        state_values["switch.fronius_discharge"] = "off"
        assert await adapter._write_fronius_dispatch_setpoints(
            setpoints=(
                ("number.fronius_charge", 100),
                ("number.fronius_discharge", 20),
            ),
            switches=("switch.fronius_charge", "switch.fronius_discharge"),
        )
        assert writes == [("switch.fronius_discharge", True)]

        writes.clear()
        assert await adapter._write_fronius_dispatch_setpoints(
            setpoints=(
                ("number.fronius_charge", 80),
                ("number.fronius_discharge", 20),
            ),
            switches=("switch.fronius_charge", "switch.fronius_discharge"),
        )
        assert writes == [
            ("switch.fronius_charge", False),
            ("switch.fronius_discharge", False),
            ("number.fronius_charge", 80),
            ("switch.fronius_charge", True),
            ("switch.fronius_discharge", True),
        ]

    asyncio.run(exercise())
