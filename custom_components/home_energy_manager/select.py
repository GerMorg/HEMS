"""HEMS operating mode selector."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HEMSConfigEntry
from .const import (
    CONF_AUTOMATIC_CONTROL_ENABLED,
    CONF_MODE,
    DOMAIN,
    MODE_ACTIVE,
    MODE_MONITOR,
    MODE_SHADOW,
    NAME,
    VERSION,
)
from .coordinator import HEMSCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HEMSConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the HEMS operating mode selector."""
    coordinator: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([HEMSModeSelect(coordinator, entry)])


class HEMSModeSelect(CoordinatorEntity[HEMSCoordinator], SelectEntity):
    """Select the single source of truth for HEMS operation and device control."""

    _attr_has_entity_name = True
    _attr_name = "Operating mode"
    _attr_icon = "mdi:cog-sync"
    _attr_options = [MODE_MONITOR, MODE_SHADOW, MODE_ACTIVE]
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: HEMSCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_operating_mode"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title or NAME,
            manufacturer="HEMS",
            model=f"Home Energy Manager {VERSION}",
        )

    @property
    def current_option(self) -> str:
        """Return a mode that is guaranteed to be present in the selector."""
        option = self.coordinator.options.get(CONF_MODE, MODE_MONITOR)
        return option if option in self._attr_options else MODE_MONITOR

    async def async_select_option(self, option: str) -> None:
        """Persist the mode and reload through Home Assistant's config-entry listener."""
        if option not in self._attr_options:
            return
        new_options = {**self._entry.options, CONF_MODE: option}
        new_options.pop(CONF_AUTOMATIC_CONTROL_ENABLED, None)
        self.hass.config_entries.async_update_entry(self._entry, options=new_options)
        self.coordinator.update_options(new_options)
        await self.coordinator.control_adapter.async_update_mode()
        await self.coordinator.async_request_refresh()
        self.async_write_ha_state()
