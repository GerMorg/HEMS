"""Home Energy Manager integration entry point."""

from __future__ import annotations

import logging
from datetime import datetime as DateTime

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    PLATFORMS,
    SERVICE_CLEAR_TRIP,
    SERVICE_PLAN_TRIP,
)
from .coordinator import HEMSCoordinator

_LOGGER = logging.getLogger(__name__)

_PLAN_TRIP_SCHEMA = vol.Schema(
    {
        vol.Required("departure"): cv.datetime,
        vol.Required("distance_km"): vol.All(
            vol.Coerce(float), vol.Range(min=1, max=2000)
        ),
    }
)

type HEMSConfigEntry = ConfigEntry[HEMSCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: HEMSConfigEntry) -> bool:
    """Set up HEMS from a config entry."""
    coordinator = HEMSCoordinator(hass, entry)
    await coordinator.async_initialize()
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def async_plan_trip(call: ServiceCall) -> None:
        """Register a one-off distance/departure plan for the ID.4."""
        current: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
        departure = call.data["departure"]
        if not isinstance(departure, DateTime):
            raise HomeAssistantError("Departure must be a valid date and time.")
        if departure.tzinfo is None:
            departure = dt_util.as_local(departure)
        try:
            await current.control_adapter.async_plan_trip(
                departure=departure,
                distance_km=call.data["distance_km"],
            )
        except (ValueError, TypeError) as err:
            raise HomeAssistantError(str(err)) from err

    async def async_clear_trip(call: ServiceCall) -> None:
        """Clear the next exceptional trip plan."""
        current: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
        await current.control_adapter.async_clear_trip()

    hass.services.async_register(
        DOMAIN, SERVICE_PLAN_TRIP, async_plan_trip, schema=_PLAN_TRIP_SCHEMA
    )
    hass.services.async_register(DOMAIN, SERVICE_CLEAR_TRIP, async_clear_trip)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HEMSConfigEntry) -> bool:
    """Restore all device baselines before unloading HEMS entity platforms."""
    coordinator: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
    shutdown = await coordinator.async_shutdown()
    restore = shutdown.get("restore", {}) if isinstance(shutdown, dict) else {}
    failures = restore.get("failures", []) if isinstance(restore, dict) else []
    if failures:
        _LOGGER.error(
            "HEMS unload refused because device baselines could not be restored: %s",
            failures,
        )
        return False

    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await coordinator.history.async_save(force=True)
        hass.data[DOMAIN].pop(entry.entry_id)
        hass.services.async_remove(DOMAIN, SERVICE_PLAN_TRIP)
        hass.services.async_remove(DOMAIN, SERVICE_CLEAR_TRIP)
    else:
        await coordinator.history.async_save(force=True)
    return unloaded
