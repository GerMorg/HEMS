"""Safety tests for refusing integration unload after failed device rollback."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from custom_components.home_energy_manager import async_unload_entry
from custom_components.home_energy_manager.const import (
    DOMAIN,
    PLATFORMS,
    SERVICE_CLEAR_TRIP,
    SERVICE_PLAN_TRIP,
)


def _unload_hass(coordinator):
    return SimpleNamespace(
        data={DOMAIN: {"entry": coordinator}},
        config_entries=SimpleNamespace(async_unload_platforms=AsyncMock(return_value=True)),
        services=SimpleNamespace(async_remove=Mock()),
    )


def test_unload_is_refused_when_device_baseline_restore_fails():
    coordinator = SimpleNamespace(
        async_shutdown=AsyncMock(
            return_value={
                "restore": {
                    "restored": [],
                    "failures": [{"entity_id": "number.goe_energy_limit"}],
                }
            }
        ),
        history=SimpleNamespace(async_save=AsyncMock()),
    )
    hass = _unload_hass(coordinator)
    entry = SimpleNamespace(entry_id="entry")

    result = asyncio.run(async_unload_entry(hass, entry))

    assert result is False
    hass.config_entries.async_unload_platforms.assert_not_awaited()
    assert "entry" in hass.data[DOMAIN]
    hass.services.async_remove.assert_not_called()


def test_unload_proceeds_only_after_device_baselines_are_restored():
    coordinator = SimpleNamespace(
        async_shutdown=AsyncMock(
            return_value={"restore": {"restored": ["number.goe_current"], "failures": []}}
        ),
        history=SimpleNamespace(async_save=AsyncMock()),
    )
    hass = _unload_hass(coordinator)
    entry = SimpleNamespace(entry_id="entry")

    result = asyncio.run(async_unload_entry(hass, entry))

    assert result is True
    hass.config_entries.async_unload_platforms.assert_awaited_once_with(entry, PLATFORMS)
    assert "entry" not in hass.data[DOMAIN]
    assert coordinator.history.async_save.await_args.kwargs == {"force": True}
    assert [call.args for call in hass.services.async_remove.call_args_list] == [
        (DOMAIN, SERVICE_PLAN_TRIP),
        (DOMAIN, SERVICE_CLEAR_TRIP),
    ]
