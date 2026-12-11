"""HEMS diagnostic and energy sensors."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HEMSConfigEntry
from .const import DOMAIN, NAME, VERSION
from .coordinator import HEMSCoordinator


@dataclass(frozen=True, kw_only=True)
class HEMSSensorDescription(SensorEntityDescription):
    """Describe one HEMS sensor."""


SENSORS: tuple[HEMSSensorDescription, ...] = (
    HEMSSensorDescription(
        key="grid_power_w",
        name="Grid power",
        icon="mdi:transmission-tower",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="grid_import_power_w",
        name="Grid import power",
        icon="mdi:transmission-tower-import",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="pv_power_w",
        name="PV power",
        icon="mdi:solar-power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="house_load_power_w",
        name="House load power",
        icon="mdi:home-lightning-bolt",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="battery_soc_pct",
        name="Home battery state of charge",
        icon="mdi:battery",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="battery_power_w",
        name="Home battery power",
        icon="mdi:battery-charging",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="ev_soc_pct",
        name="Vehicle state of charge",
        icon="mdi:car-electric",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="ev_charging_power_w",
        name="EV charging power",
        icon="mdi:ev-station",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="pv_forecast_today_kwh",
        name="PV forecast today",
        icon="mdi:weather-sunny",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_forecast_tomorrow_kwh",
        name="PV forecast tomorrow",
        icon="mdi:weather-partly-cloudy",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="current_quarter_import_kw",
        name="HEMS estimated quarter-hour average grid import",
        icon="mdi:chart-line",
        native_unit_of_measurement="kW",
        suggested_display_precision=3,
    ),
    HEMSSensorDescription(
        key="monthly_peak_import_kw",
        name="HEMS observed monthly peak grid import",
        icon="mdi:chart-bell-curve",
        native_unit_of_measurement="kW",
        suggested_display_precision=3,
    ),
    HEMSSensorDescription(
        key="learned_house_load_next_hour_w",
        name="Learned house load next hour",
        icon="mdi:home-clock",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="learned_samples",
        name="Learning samples",
        icon="mdi:database",
    ),
    HEMSSensorDescription(
        key="completed_quarter_hours",
        name="Completed quarter-hour intervals",
        icon="mdi:chart-timeline-variant",
    ),
    HEMSSensorDescription(
        key="grid_limit_kw",
        name="Configured grid import reference",
        icon="mdi:transmission-tower-export",
        native_unit_of_measurement="kW",
    ),
    HEMSSensorDescription(
        key="mode",
        name="Operating mode",
        icon="mdi:cog-sync",
    ),
    HEMSSensorDescription(
        key="setup_status",
        name="Setup status",
        icon="mdi:check-network",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HEMSConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up HEMS sensors."""
    coordinator: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(HEMSSensor(coordinator, entry, description) for description in SENSORS)


class HEMSSensor(CoordinatorEntity[HEMSCoordinator], SensorEntity):
    """One sensor backed by the common HEMS coordinator."""

    entity_description: HEMSSensorDescription

    def __init__(
        self,
        coordinator: HEMSCoordinator,
        entry: ConfigEntry,
        description: HEMSSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_has_entity_name = True
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title or NAME,
            manufacturer="HEMS",
            model=f"Home Energy Manager {VERSION}",
        )

    @property
    def native_value(self):
        """Return the latest calculated value."""
        return self.coordinator.data.get(self.entity_description.key)

    @property
    def extra_state_attributes(self) -> dict:
        """Expose provenance and diagnostic information without secrets."""
        data = self.coordinator.data
        key = self.entity_description.key
        if key in {"setup_status", "learned_samples", "completed_quarter_hours"}:
            return {
                "mapped_entities": data.get("entity_map", {}),
                "available_roles": data.get("available", {}),
                "last_updated": data.get("updated_at"),
            }
        if key == "current_quarter_import_kw":
            return {
                "samples_in_current_interval": (
                    self.coordinator.history.current_interval or {}
                ).get("sample_count", 0),
                "interval_minutes": 15,
                "measurement_scope": (
                    "Estimated from HEMS sensor samples; not an official utility interval."
                ),
            }
        if key == "monthly_peak_import_kw":
            return {
                "month": data.get("updated_at", "")[:7],
                "reference_limit_kw": data.get("grid_limit_kw"),
                "measurement_scope": (
                    "HEMS-observed intervals since setup; not the DSO billing record."
                ),
            }
        if key == "mode":
            return {
                "shadow_recommendation": data.get("shadow_recommendation"),
                "note": "Recommendations only; HEMS does not control hardware in v0.1.x.",
            }
        if key == "grid_import_power_w":
            return {
                "source_entity": data.get("entity_map", {}).get("grid_power"),
                "sign_convention": self.coordinator.options.get("grid_power_sign"),
            }
        return {}
