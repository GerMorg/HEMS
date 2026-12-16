"""Safe maintenance buttons for HEMS."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HEMSConfigEntry
from .const import DOMAIN, NAME, VERSION
from .coordinator import HEMSCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HEMSConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up HEMS maintenance buttons."""
    coordinator: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([HEMSRediscoverButton(coordinator, entry)])


class HEMSRediscoverButton(CoordinatorEntity[HEMSCoordinator], ButtonEntity):
    """Refresh automatic entity discovery without sending device commands."""

    _attr_has_entity_name = True
    _attr_name = "Rediscover Home Assistant entities"
    _attr_icon = "mdi:refresh"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: HEMSCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_rediscover_entities"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title or NAME,
            manufacturer="HEMS",
            model=f"Home Energy Manager {VERSION}",
        )

    async def async_press(self) -> None:
        """Reload HEMS so entity discovery and optional sensor registration stay in sync."""
        await self.hass.config_entries.async_reload(self._entry.entry_id)
