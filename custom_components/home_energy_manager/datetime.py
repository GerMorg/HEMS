"""Native Home Assistant date/time input for the next ID.4 journey."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import HEMSConfigEntry
from .const import DOMAIN, NAME, ROLE_EV_SOC, VERSION
from .coordinator import HEMSCoordinator
from .trip_form import trip_draft_departure, update_trip_draft


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HEMSConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose the journey form only when vehicle SoC is mapped."""
    coordinator: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
    if coordinator.entity_map.get(ROLE_EV_SOC):
        async_add_entities([HEMSDepartureDateTime(coordinator, entry)])


class HEMSDepartureDateTime(CoordinatorEntity[HEMSCoordinator], DateTimeEntity):
    """Editable local departure date and time for a manually planned trip."""

    _attr_has_entity_name = True
    _attr_translation_key = "id4_trip_departure"
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator: HEMSCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_id4_trip_departure"
        self._attr_native_value = trip_draft_departure(
            coordinator.history, dt_util.now()
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title or NAME,
            manufacturer="HEMS",
            model=f"Home Energy Manager {VERSION}",
        )

    @property
    def native_value(self) -> datetime:
        """Return the editable, timezone-aware local departure."""
        return self._attr_native_value

    async def async_set_value(self, value: datetime) -> None:
        """Persist the selected departure in HEMS local storage."""
        departure = dt_util.as_local(value)
        update_trip_draft(
            self.coordinator.history,
            departure_at=departure.isoformat(),
            departure_confirmed=True,
        )
        await self.coordinator.history.async_save(force=True)
        self._attr_native_value = departure
        self.async_write_ha_state()
        if self.coordinator.data is not None:
            self.coordinator.async_set_updated_data(self.coordinator.data)
