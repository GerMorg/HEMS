"""Safe maintenance and ID.4 journey planning buttons for HEMS."""

from __future__ import annotations

from math import isfinite

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import HEMSConfigEntry
from .const import (
    CONF_EV_CONNECTED_ENTITY,
    CONF_EV_CONSUMPTION_KWH_PER_100KM,
    DOMAIN,
    NAME,
    SERVICE_CLEAR_TRIP,
    SERVICE_PLAN_TRIP,
    VERSION,
)
from .coordinator import HEMSCoordinator
from .trip_form import (
    trip_draft_departure,
    trip_draft_distance,
    trip_draft_is_ready,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HEMSConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up maintenance and, when possible, journey-planning buttons."""
    coordinator: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[ButtonEntity] = [HEMSRediscoverButton(coordinator, entry)]
    if coordinator.options.get(CONF_EV_CONNECTED_ENTITY):
        entities.extend(
            [
                HEMSPlanTripButton(coordinator, entry),
                HEMSClearTripButton(coordinator, entry),
            ]
        )
    async_add_entities(entities)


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
        self._attr_device_info = _device_info(entry)

    async def async_press(self) -> None:
        """Reload HEMS so entity discovery and optional sensor registration stay in sync."""
        await self.hass.config_entries.async_reload(self._entry.entry_id)


class HEMSPlanTripButton(CoordinatorEntity[HEMSCoordinator], ButtonEntity):
    """Submit the date and distance entered through the native HEMS entities."""

    _attr_has_entity_name = True
    _attr_translation_key = "plan_id4_trip"
    _attr_icon = "mdi:car-clock"

    def __init__(self, coordinator: HEMSCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_plan_id4_trip"
        self._attr_device_info = _device_info(entry)

    @property
    def available(self) -> bool:
        """Enable planning when the draft is valid; ID.4 telemetry is not a prerequisite."""
        if not trip_draft_is_ready(self.coordinator.history):
            return False
        departure = trip_draft_departure(self.coordinator.history, dt_util.now())
        try:
            consumption = float(
                self.coordinator.options.get(
                    CONF_EV_CONSUMPTION_KWH_PER_100KM, 0
                )
                or 0
            )
        except (TypeError, ValueError, OverflowError):
            return False
        return bool(
            departure > dt_util.now()
            and isfinite(consumption)
            and 10 <= consumption <= 40
        )

    async def async_press(self) -> None:
        """Call the same validated service exposed in Developer Tools."""
        if not trip_draft_is_ready(self.coordinator.history):
            raise HomeAssistantError(
                "Please set both the ID.4 departure and trip distance first."
            )

        now = dt_util.now()
        departure = trip_draft_departure(self.coordinator.history, now)
        distance_km = trip_draft_distance(self.coordinator.history)
        if departure <= now:
            raise HomeAssistantError("The ID.4 departure must be in the future.")

        try:
            consumption = float(
                self.coordinator.options.get(
                    CONF_EV_CONSUMPTION_KWH_PER_100KM, 0
                )
                or 0
            )
        except (TypeError, ValueError, OverflowError):
            consumption = 0.0
        if not isfinite(consumption) or not 10 <= consumption <= 40:
            raise HomeAssistantError(
                "Please configure a valid vehicle consumption estimate "
                "(10–40 kWh/100 km) under HEMS → Configure → Control."
            )

        await self.hass.services.async_call(
            DOMAIN,
            SERVICE_PLAN_TRIP,
            {
                "departure": departure.isoformat(),
                "distance_km": distance_km,
            },
            blocking=True,
        )

        draft = dict(self.coordinator.history.trip_draft or {})
        draft["submitted"] = True
        self.coordinator.history.set_trip_draft(draft)
        await self.coordinator.history.async_save(force=True)
        if self.coordinator.data is not None:
            self.coordinator.async_set_updated_data(self.coordinator.data)


class HEMSClearTripButton(CoordinatorEntity[HEMSCoordinator], ButtonEntity):
    """Remove a pending manual trip and return to the mobility learner."""

    _attr_has_entity_name = True
    _attr_translation_key = "clear_id4_trip"
    _attr_icon = "mdi:calendar-remove"

    def __init__(self, coordinator: HEMSCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_clear_id4_trip"
        self._attr_device_info = _device_info(entry)

    @property
    def available(self) -> bool:
        """Only enable clearing when a one-off journey is actually pending."""
        return super().available and self.coordinator.history.trip_plan is not None

    async def async_press(self) -> None:
        """Use the integration service so persistence and coordinator refresh stay aligned."""
        await self.hass.services.async_call(
            DOMAIN, SERVICE_CLEAR_TRIP, {}, blocking=True
        )
        draft = dict(self.coordinator.history.trip_draft or {})
        draft.update(
            date_confirmed=False,
            time_confirmed=False,
            distance_confirmed=False,
            submitted=False,
        )
        self.coordinator.history.set_trip_draft(draft)
        await self.coordinator.history.async_save(force=True)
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
