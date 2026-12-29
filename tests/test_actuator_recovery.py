"""Regression tests for coordinated actuator rollback state."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

from custom_components.home_energy_manager.actuator import (
    HEMSControlAdapter,
)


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
