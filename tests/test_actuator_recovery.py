"""Regression tests for coordinated actuator rollback state."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

from custom_components.home_energy_manager.actuator import (
    HEMSControlAdapter,
)
from custom_components.home_energy_manager.const import CONF_GLOBAL_OPTIMIZER_ENABLED


def test_fronius_release_clears_dispatch_state_only_after_full_restore():
    adapter = object.__new__(HEMSControlAdapter)
    adapter._global_dispatch_action = "force_pv_charge"

    async def restore(*, roles):
        assert roles == {
            "fronius_charge_limit",
            "fronius_charge_limit_switch",
            "fronius_discharge_limit",
            "fronius_discharge_limit_switch",
        }
        return {"restored": sorted(roles), "failures": []}

    adapter.async_restore_originals = restore
    result = asyncio.run(adapter._release_fronius_control())

    assert not result["failures"]
    assert adapter._global_dispatch_action is None


def test_fronius_release_retains_dispatch_state_when_restore_fails():
    adapter = object.__new__(HEMSControlAdapter)
    adapter._global_dispatch_action = "force_pv_charge"

    async def restore(*, roles):
        return {
            "restored": [],
            "failures": [{"role": "fronius_discharge_limit"}],
        }

    adapter.async_restore_originals = restore
    result = asyncio.run(adapter._release_fronius_control())

    assert result["failures"]
    assert adapter._global_dispatch_action == "force_pv_charge"


def test_fronius_restore_failure_is_returned_as_a_blocking_error():
    adapter = object.__new__(HEMSControlAdapter)
    adapter._global_dispatch_action = "force_pv_charge"

    async def restore(*, roles):
        return {
            "restored": [],
            "failures": [{"role": "fronius_discharge_limit"}],
        }

    adapter.async_restore_originals = restore
    result = asyncio.run(
        adapter._restore_fronius_or_error(
            "Stale telemetry prevented Fronius control."
        )
    )

    assert result is not None
    assert result["status"] == "baseline_restore_failed"
    assert result["restore"]["failures"]
    assert adapter._global_dispatch_action == "force_pv_charge"


def test_fronius_restore_error_helper_returns_none_after_successful_restore():
    adapter = object.__new__(HEMSControlAdapter)
    adapter._global_dispatch_action = "force_pv_charge"

    async def restore(*, roles):
        return {"restored": sorted(roles), "failures": []}

    adapter.async_restore_originals = restore
    result = asyncio.run(
        adapter._restore_fronius_or_error("No failure expected.")
    )

    assert result is None
    assert adapter._global_dispatch_action is None


def test_shutdown_blocks_new_device_writes_and_retries_failed_restore():
    adapter = object.__new__(HEMSControlAdapter)
    adapter._apply_lock = asyncio.Lock()
    adapter._shutdown_requested = True
    adapter.async_stop = AsyncMock()
    adapter.async_restore_originals = AsyncMock(
        return_value={
            "restored": [],
            "failures": [{"entity_id": "select.goe_frc"}],
        }
    )
    adapter._async_apply_locked = AsyncMock()

    result = asyncio.run(adapter.async_apply({}, datetime.now(UTC)))

    assert result["status"] == "baseline_recovery_blocked"
    adapter.async_stop.assert_awaited_once()
    adapter.async_restore_originals.assert_awaited_once_with()
    adapter._async_apply_locked.assert_not_awaited()


def test_shutdown_stays_non_actuating_after_successful_baseline_restore():
    adapter = object.__new__(HEMSControlAdapter)
    adapter._apply_lock = asyncio.Lock()
    adapter._shutdown_requested = True
    adapter.async_stop = AsyncMock()
    adapter.async_restore_originals = AsyncMock(
        return_value={"restored": ["select.goe_frc"], "failures": []}
    )
    adapter._async_apply_locked = AsyncMock()

    result = asyncio.run(adapter.async_apply({}, datetime.now(UTC)))

    assert result["status"] == "shutdown_pending"
    adapter._async_apply_locked.assert_not_awaited()


def test_shutdown_waits_for_in_flight_actuation_before_restoring_baselines():
    async def exercise() -> None:
        adapter = object.__new__(HEMSControlAdapter)
        adapter._apply_lock = asyncio.Lock()
        adapter._shutdown_requested = False
        adapter._pv_task = None
        adapter._goe_applied_mode = "eco"
        adapter._goe_baseline_restore_pending = False
        adapter._global_dispatch_action = "force_pv_charge"
        started = asyncio.Event()
        release = asyncio.Event()
        sequence = []

        async def apply_locked(data, now):
            started.set()
            await release.wait()
            sequence.append("actuation_finished")
            return {"status": "active"}

        async def stop():
            sequence.append("stopped")

        async def restore():
            sequence.append("baselines_restored")
            return {"restored": ["select.goe_frc"], "failures": []}

        adapter._async_apply_locked = apply_locked
        adapter.async_stop = stop
        adapter.async_restore_originals = restore

        applying = asyncio.create_task(
            adapter.async_apply({}, datetime.now(UTC))
        )
        await started.wait()
        shutting_down = asyncio.create_task(adapter.async_shutdown())
        await asyncio.sleep(0)
        assert sequence == []

        release.set()
        result, restore_result = await asyncio.gather(applying, shutting_down)
        assert result["status"] == "active"
        assert not restore_result["failures"]
        assert sequence == [
            "actuation_finished",
            "stopped",
            "baselines_restored",
        ]
        assert adapter._shutdown_requested is True

    asyncio.run(exercise())



def test_global_native_decision_is_authoritative_and_skips_legacy_policy():
    async def exercise() -> None:
        adapter = object.__new__(HEMSControlAdapter)
        adapter.hass = type(
            "FakeHass",
            (),
            {"states": type("States", (), {"get": staticmethod(lambda _entity: None)})()},
        )()
        adapter._option = lambda _key, default=None: default
        adapter._fronius_watchdog_ready = lambda: True
        adapter._global_dispatch_action = None
        native_decision = {
            "status": "ready",
            "action": "native_self_consumption",
            "managed": False,
            "optimizer_authoritative": True,
        }
        adapter._apply_global_battery_dispatch = AsyncMock(
            return_value=native_decision
        )

        result = await adapter._apply_fronius(
            {
                "sensor_age_seconds": {"battery_soc": 10},
                "battery_soc_pct": 70.0,
            },
            datetime.now(UTC),
            ev_control=None,
        )

        assert result["optimizer_authoritative"] is True
        assert result["action"] == "native_self_consumption"
        adapter._apply_global_battery_dispatch.assert_awaited_once()

    asyncio.run(exercise())



def test_global_optimizer_restores_legacy_discharge_cap_before_taking_control():
    async def exercise() -> None:
        adapter = object.__new__(HEMSControlAdapter)
        adapter.hass = type(
            "FakeHass",
            (),
            {"states": type("States", (), {"get": staticmethod(lambda _entity: None)})()},
        )()
        adapter._option = lambda key, default=None: (
            True if key == CONF_GLOBAL_OPTIMIZER_ENABLED else default
        )
        adapter._legacy_discharge_status = "preserve_battery"
        adapter._legacy_discharge_limit_pct = 30.0
        adapter._global_dispatch_action = None
        adapter.async_restore_originals = AsyncMock(
            return_value={"restored": [], "failures": []}
        )
        adapter._recommend_global_dispatch = lambda *_args, **_kwargs: {
            "status": "ready",
            "action": "native_self_consumption",
        }
        adapter._fronius_global_entities_ready = lambda _now: (True, None, 10_000.0)

        result = await adapter._apply_global_battery_dispatch(
            {}, datetime.now(UTC), ev_control=None
        )

        adapter.async_restore_originals.assert_awaited_once_with(
            roles={
                "fronius_discharge_limit",
                "fronius_discharge_limit_switch",
            }
        )
        assert adapter._legacy_discharge_status == "normal"
        assert adapter._legacy_discharge_limit_pct == 100.0
        assert result["optimizer_authoritative"] is True

    asyncio.run(exercise())
