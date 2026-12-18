"""Native Home Assistant date input for the next ID.4 journey."""

from __future__ import annotations

from datetime import date as DateValue

from homeassistant.components.date import DateEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import HEMSConfigEntry
from .const import DOMAIN, NAME, ROLE_EV_SOC, VERSION
from .coordinator import HEMSCoordinator
from .trip_form import trip_draft_departure, update_trip_draft_date


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HEMSConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose the journey form only when vehicle SoC is mapped."""
    coordinator: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
    _remove_retired_datetime_entity(hass, entry)
    if coordinator.entity_map.get(ROLE_EV_SOC):
        async_add_entities([HEMSDepartureDate(coordinator, entry)])


class HEMSDepartureDate(CoordinatorEntity[HEMSCoordinator], DateEntity):
    """Editable local departure date for a manually planned trip."""

    _attr_has_entity_name = True
    _attr_translation_key = "id4_trip_date"
    _attr_icon = "mdi:calendar"

    def __init__(self, coordinator: HEMSCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_id4_trip_date"
        self._attr_native_value = trip_draft_departure(
            coordinator.history, dt_util.now()
        ).date()
        self._attr_device_info = _device_info(entry)

    @property
    def native_value(self) -> DateValue:
        """Return the selected local departure date."""
        return self._attr_native_value

    async def async_set_value(self, value: DateValue) -> None:
        """Persist the date while preserving the separately selected time."""
        departure = update_trip_draft_date(
            self.coordinator.history, value, dt_util.now()
        )
        await self.coordinator.history.async_save(force=True)
        self._attr_native_value = departure.date()
        self.async_write_ha_state()
        if self.coordinator.data is not None:
            self.coordinator.async_set_updated_data(self.coordinator.data)


def _remove_retired_datetime_entity(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove the previous combined datetime entity after migrating to date + time."""
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (
            entity.domain == "datetime"
            and entity.unique_id == f"{entry.entry_id}_id4_trip_departure"
        ):
            registry.async_remove(entity.entity_id)


def _device_info(entry: ConfigEntry) -> DeviceInfo:
    """Return the shared HEMS device information."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title or NAME,
        manufacturer="HEMS",
        model=f"Home Energy Manager {VERSION}",
    )
