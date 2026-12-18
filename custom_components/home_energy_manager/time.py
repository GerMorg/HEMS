"""Native Home Assistant time input for the next ID.4 journey."""

from __future__ import annotations

from datetime import time as TimeValue

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import HEMSConfigEntry
from .const import DOMAIN, NAME, ROLE_EV_SOC, VERSION
from .coordinator import HEMSCoordinator
from .trip_form import trip_draft_departure, update_trip_draft_time


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HEMSConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose the journey form only when vehicle SoC is mapped."""
    coordinator: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
    if coordinator.entity_map.get(ROLE_EV_SOC):
        async_add_entities([HEMSDepartureTime(coordinator, entry)])


class HEMSDepartureTime(CoordinatorEntity[HEMSCoordinator], TimeEntity):
    """Editable local departure time for a manually planned trip."""

    _attr_has_entity_name = True
    _attr_translation_key = "id4_trip_time"
    _attr_icon = "mdi:clock-outline"

    def __init__(self, coordinator: HEMSCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_id4_trip_time"
        self._attr_native_value = trip_draft_departure(
            coordinator.history, dt_util.now()
        ).time().replace(tzinfo=None)
        self._attr_device_info = _device_info(entry)

    @property
    def native_value(self) -> TimeValue:
        """Return the selected local departure time."""
        return self._attr_native_value

    async def async_set_value(self, value: TimeValue) -> None:
        """Persist the time while preserving the separately selected date."""
        departure = update_trip_draft_time(
            self.coordinator.history, value, dt_util.now()
        )
        await self.coordinator.history.async_save(force=True)
        self._attr_native_value = departure.time().replace(tzinfo=None)
        self.async_write_ha_state()
        if self.coordinator.data is not None:
            self.coordinator.async_set_updated_data(self.coordinator.data)


def _device_info(entry: ConfigEntry) -> DeviceInfo:
    """Return the shared HEMS device information."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title or NAME,
        manufacturer="HEMS",
        model=f"Home Energy Manager {VERSION}",
    )
