"""Home Energy Manager integration entry point."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN, PLATFORMS
from .coordinator import HEMSCoordinator

type HEMSConfigEntry = ConfigEntry[HEMSCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: HEMSConfigEntry) -> bool:
    """Set up HEMS from a config entry."""
    coordinator = HEMSCoordinator(hass, entry)
    await coordinator.async_initialize()
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HEMSConfigEntry) -> bool:
    """Unload HEMS and persist its local history."""
    coordinator: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await coordinator.async_shutdown()
        await coordinator.history.async_save(force=True)
        hass.data[DOMAIN].pop(entry.entry_id)
    else:
        await coordinator.history.async_save(force=True)
    return unloaded
