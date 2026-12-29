"""Tests for guarded GO-E force-state ownership in reserve-first PV allocation."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from custom_components.home_energy_manager import actuator as actuator_module
from custom_components.home_energy_manager.actuator import (
    GOE_EV_PV_FORCE_STATE_ROLE,
    HEMSControlAdapter,
    _goe_reserve_first_confirmed,
)


class _History:
    def __init__(self):
        self.control_baselines = {}
        self.saved = 0

    def remove_control_baselines(self, roles):
        for role in roles:
            self.control_baselines.pop(role, None)

    async def async_save(self, *, force=False):
        self.saved += 1


class _States:
    def __init__(self, state):
        self.values = {"select.test_frc": state}

    def get(self, entity_id):
        return self.values.get(entity_id)


def _adapter(monkeypatch, *, force_state="0", baseline=False):
    now = datetime.now(UTC)
    state = SimpleNamespace(
        state=force_state,
        attributes={"options": ["0", "1", "2"]},
        last_reported=now,
        last_updated=now,
        last_changed=now,
    )
    states = _States(state)
    hass = SimpleNamespace(states=states)
    history = _History()
    if baseline:
        history.control_baselines[GOE_EV_PV_FORCE_STATE_ROLE] = {
            "entity_id": "select.test_frc",
            "domain": "select",
            "value": "0",
        }
    entry = SimpleNamespace(
        platform="goecharger_api2",
        device_id="charger_1",
        config_entry_id="config_1",
        disabled_by=None,
    )
    registry = SimpleNamespace(
        async_get=lambda entity_id: (
            entry if entity_id == "select.test_frc" else None
        )
    )
    monkeypatch.setattr(actuator_module.er, "async_get", lambda _hass: registry)

    adapter = object.__new__(HEMSControlAdapter)
    adapter.hass = hass
    adapter.history = history
    adapter._goe_sibling_entity = lambda domain, suffix: (
        "select.test_frc" if (domain, suffix) == ("select", "frc") else None
    )

    async def capture(role, entity_id):
        history.control_baselines[role] = {
            "entity_id": entity_id,
            "domain": "select",
            "value": "0",
        }
        return True

    async def write(entity_id, value):
        states.values[entity_id].state = str(value)
        return True

    async def restore(*, roles):
        history.remove_control_baselines(roles)
        states.values["select.test_frc"].state = "0"
        return {"restored": list(roles), "failures": []}

    adapter._capture_baseline = capture
    adapter._write_entity = write
    adapter.async_restore_originals = restore
    return adapter, history, states


def test_reserve_first_captures_neutral_baseline_and_forces_goe_off(monkeypatch):
    adapter, history, states = _adapter(monkeypatch)

    result = asyncio.run(
        adapter._apply_goe_ev_pv_priority(
            reserve_first=True,
            schedule_mode="eco",
        )
    )

    assert result["status"] == "held"
    assert states.get("select.test_frc").state == "1"
    assert history.control_baselines[GOE_EV_PV_FORCE_STATE_ROLE]["value"] == "0"


def test_existing_user_force_state_is_never_taken_over(monkeypatch):
    adapter, history, states = _adapter(monkeypatch, force_state="2")

    result = asyncio.run(
        adapter._apply_goe_ev_pv_priority(
            reserve_first=True,
            schedule_mode="eco",
        )
    )

    assert result["status"] == "manual_override"
    assert states.get("select.test_frc").state == "2"
    assert GOE_EV_PV_FORCE_STATE_ROLE not in history.control_baselines


def test_leaving_reserve_first_restores_saved_neutral_state(monkeypatch):
    adapter, history, states = _adapter(
        monkeypatch, force_state="1", baseline=True
    )

    result = asyncio.run(
        adapter._apply_goe_ev_pv_priority(
            reserve_first=False,
            schedule_mode="automatic_stop",
        )
    )

    assert result["status"] == "released"
    assert states.get("select.test_frc").state == "0"
    assert GOE_EV_PV_FORCE_STATE_ROLE not in history.control_baselines


def test_external_force_state_change_is_respected_on_release(monkeypatch):
    adapter, history, states = _adapter(
        monkeypatch, force_state="2", baseline=True
    )

    result = asyncio.run(
        adapter._apply_goe_ev_pv_priority(
            reserve_first=False,
            schedule_mode="eco",
        )
    )

    assert result["status"] == "manual_override"
    assert states.get("select.test_frc").state == "2"
    assert GOE_EV_PV_FORCE_STATE_ROLE not in history.control_baselines
    assert history.saved == 1

def test_release_helper_surfaces_failed_force_state_restore():
    adapter = object.__new__(HEMSControlAdapter)

    async def release(**kwargs):
        assert kwargs == {
            "reserve_first": False,
            "schedule_mode": "control_unavailable",
        }
        return {
            "status": "restore_failed",
            "entity_id": "select.test_frc",
            "restore": {"failures": [{"role": GOE_EV_PV_FORCE_STATE_ROLE}]},
        }

    adapter._apply_goe_ev_pv_priority = release
    result = asyncio.run(adapter._release_goe_reserve_hold())

    assert result["status"] == "force_state_restore_failed"
    assert result["ev_pv_allocation"]["status"] == "restore_failed"
    assert result["ev_pv_allocation"]["entity_id"] == "select.test_frc"


def test_release_helper_preserves_successful_manual_override_status():
    adapter = object.__new__(HEMSControlAdapter)

    async def release(**kwargs):
        return {
            "status": "manual_override",
            "entity_id": "select.test_frc",
            "current_force_state": "2",
        }

    adapter._apply_goe_ev_pv_priority = release
    result = asyncio.run(adapter._release_goe_reserve_hold())

    assert result["status"] == "manual_override"
    assert result["current_force_state"] == "2"



def test_reserve_first_requires_confirmed_native_force_state_hold():
    assert _goe_reserve_first_confirmed(True, {"status": "held"}) is True


def test_reserve_first_is_not_confirmed_for_manual_or_failed_controls():
    for status in (
        "manual_override",
        "unavailable",
        "baseline_unavailable",
        "write_failed",
        "not_required",
        "restore_failed",
    ):
        assert _goe_reserve_first_confirmed(
            True, {"status": status}
        ) is False


def test_reserve_first_is_not_confirmed_when_not_requested():
    assert _goe_reserve_first_confirmed(False, {"status": "held"}) is False
    assert _goe_reserve_first_confirmed(False, None) is False


def test_goe_control_result_requires_confirmed_reserve_first_request():
    from custom_components.home_energy_manager.actuator import (
        _goe_control_result_is_confirmed,
    )

    assert _goe_control_result_is_confirmed({
        "status": "eco",
        "ev_pv_reserve_first_requested": True,
        "ev_pv_reserve_first": True,
    })
    assert not _goe_control_result_is_confirmed({
        "status": "eco",
        "ev_pv_reserve_first_requested": True,
        "ev_pv_reserve_first": False,
    })
    assert not _goe_control_result_is_confirmed({
        "status": "write_failed",
    })


def test_force_state_partial_restore_failure_aborts_goe_schedule():
    from custom_components.home_energy_manager.actuator import (
        _goe_force_state_failure_requires_abort,
    )

    assert _goe_force_state_failure_requires_abort({
        "status": "write_failed",
        "managed": True,
    })
    assert _goe_force_state_failure_requires_abort({
        "status": "restore_failed",
        "managed": True,
    })


def test_force_state_failure_with_completed_rollback_can_use_safe_fallback():
    from custom_components.home_energy_manager.actuator import (
        _goe_force_state_failure_requires_abort,
    )

    assert not _goe_force_state_failure_requires_abort({
        "status": "write_failed",
        "managed": False,
    })
    assert not _goe_force_state_failure_requires_abort({
        "status": "unavailable",
        "managed": False,
    })
    assert not _goe_force_state_failure_requires_abort({
        "status": "manual_override",
        "managed": False,
    })


def test_goe_session_energy_rejects_future_timestamp() -> None:
    from datetime import UTC, datetime, timedelta

    adapter = object.__new__(HEMSControlAdapter)
    now = datetime.now(UTC)
    future = now + timedelta(minutes=5)
    state = SimpleNamespace(
        state="250",
        attributes={"unit_of_measurement": "Wh"},
        last_reported=future,
        last_updated=future,
        last_changed=future,
    )
    adapter.hass = SimpleNamespace(
        states=SimpleNamespace(
            get=lambda entity_id: (
                state if entity_id == "sensor.test_wh" else None
            )
        )
    )

    value, age, error = adapter._goe_session_energy_wh(
        "sensor.test_wh", now
    )
    assert value is None
    assert age is None
    assert error is not None
    assert "future timestamp" in error


def test_stale_force_state_does_not_confirm_existing_reserve_hold(monkeypatch):
    adapter, history, states = _adapter(
        monkeypatch, force_state="1", baseline=True
    )
    stale = datetime.now(UTC) - timedelta(minutes=6)
    state = states.get("select.test_frc")
    state.last_reported = stale
    state.last_updated = stale
    state.last_changed = stale

    result = asyncio.run(
        adapter._apply_goe_ev_pv_priority(
            reserve_first=True,
            schedule_mode="eco",
        )
    )

    assert result["status"] == "baseline_recovery_blocked"
    assert result["managed"] is True
    assert history.control_baselines[GOE_EV_PV_FORCE_STATE_ROLE]["value"] == "0"


def test_stale_force_state_does_not_drop_saved_baseline_on_release(monkeypatch):
    adapter, history, states = _adapter(
        monkeypatch, force_state="2", baseline=True
    )
    stale = datetime.now(UTC) - timedelta(minutes=6)
    state = states.get("select.test_frc")
    state.last_reported = stale
    state.last_updated = stale
    state.last_changed = stale

    result = asyncio.run(
        adapter._apply_goe_ev_pv_priority(
            reserve_first=False,
            schedule_mode="automatic_stop",
        )
    )

    assert result["status"] == "release_waiting_for_entity"
    assert result["managed"] is True
    assert GOE_EV_PV_FORCE_STATE_ROLE in history.control_baselines


def test_stale_force_state_without_saved_hold_is_not_taken_over(monkeypatch):
    adapter, history, states = _adapter(monkeypatch, force_state="0")
    stale = datetime.now(UTC) - timedelta(minutes=6)
    state = states.get("select.test_frc")
    state.last_reported = stale
    state.last_updated = stale
    state.last_changed = stale

    result = asyncio.run(
        adapter._apply_goe_ev_pv_priority(
            reserve_first=True,
            schedule_mode="eco",
        )
    )

    assert result["status"] == "unavailable"
    assert result["managed"] is False
    assert GOE_EV_PV_FORCE_STATE_ROLE not in history.control_baselines
