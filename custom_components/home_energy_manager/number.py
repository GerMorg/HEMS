"""Native Home Assistant numeric input for the next ID.4 journey distance."""

from __future__ import annotations

from math import isfinite

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HEMSConfigEntry
from .const import DOMAIN, NAME, ROLE_EV_SOC, VERSION
from .coordinator import HEMSCoordinator
from .trip_form import (
    MAX_TRIP_DISTANCE_KM,
    MIN_TRIP_DISTANCE_KM,
    trip_draft_distance,
    update_trip_draft,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HEMSConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose the journey form only when vehicle SoC is mapped."""
    coordinator: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
    if coordinator.entity_map.get(ROLE_EV_SOC):
        async_add_entities([HEMSTripDistanceNumber(coordinator, entry)])


class HEMSTripDistanceNumber(CoordinatorEntity[HEMSCoordinator], NumberEntity):
    """Editable total route distance for the next manually planned trip."""

    _attr_has_entity_name = True
    _attr_translation_key = "id4_trip_distance"
    _attr_icon = "mdi:map-marker-distance"
    _attr_native_unit_of_measurement = "km"
    _attr_native_min_value = MIN_TRIP_DISTANCE_KM
    _attr_native_max_value = MAX_TRIP_DISTANCE_KM
    _attr_native_step = 1.0
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: HEMSCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_id4_trip_distance"
        self._attr_native_value = trip_draft_distance(coordinator.history)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title or NAME,
            manufacturer="HEMS",
            model=f"Home Energy Manager {VERSION}",
        )

    @property
    def native_value(self) -> float:
        """Return the editable total distance in kilometres."""
        return self._attr_native_value

    async def async_set_native_value(self, value: float) -> None:
        """Validate and persist the route distance in HEMS local storage."""
        distance = float(value)
        if (
            not isfinite(distance)
            or not MIN_TRIP_DISTANCE_KM <= distance <= MAX_TRIP_DISTANCE_KM
        ):
            raise HomeAssistantError(
                f"Trip distance must be between {MIN_TRIP_DISTANCE_KM:.0f} and "
                f"{MAX_TRIP_DISTANCE_KM:.0f} km."
            )
        update_trip_draft(
            self.coordinator.history,
            distance_km=distance,
            distance_confirmed=True,
        )
        await self.coordinator.history.async_save(force=True)
        self._attr_native_value = distance
        self.async_write_ha_state()
        if self.coordinator.data is not None:
            self.coordinator.async_set_updated_data(self.coordinator.data)
