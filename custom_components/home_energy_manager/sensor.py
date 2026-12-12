"""HEMS measurements, data-quality and optimizer-status sensors."""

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
from .const import (
    DOMAIN,
    NAME,
    ROLE_BATTERY_POWER,
    ROLE_BATTERY_SOC,
    ROLE_EV_CHARGING_POWER,
    ROLE_EV_SOC,
    ROLE_GRID_EXPORT_POWER,
    ROLE_GRID_IMPORT_POWER,
    ROLE_GRID_POWER,
    ROLE_HOUSE_LOAD_POWER,
    ROLE_PV_ENERGY_TOTAL,
    ROLE_PV_FORECAST_TODAY,
    ROLE_PV_FORECAST_TOMORROW,
    ROLE_PV_POWER,
    VERSION,
)
from .coordinator import HEMSCoordinator


@dataclass(frozen=True, kw_only=True)
class HEMSSensorDescription(SensorEntityDescription):
    """Describe one HEMS sensor."""


SENSORS: tuple[HEMSSensorDescription, ...] = (
    HEMSSensorDescription(
        key="grid_power_w",
        name="Net grid power (import positive, export negative)",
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
        key="grid_export_power_w",
        name="Grid export power",
        icon="mdi:transmission-tower-export",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="pv_power_w",
        name="Inverter AC production power",
        icon="mdi:solar-power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="pv_energy_total_kwh",
        name="Total PV energy",
        icon="mdi:solar-power-variant",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=2,
        state_class=SensorStateClass.TOTAL_INCREASING,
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
        key="house_base_load_power_w",
        name="House base load excluding EV",
        icon="mdi:home-lightning-bolt-outline",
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
        name="Home battery power (positive = charging)",
        icon="mdi:battery-charging",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="battery_charge_power_w",
        name="Home battery charge power",
        icon="mdi:battery-arrow-up",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="battery_discharge_power_w",
        name="Home battery discharge power",
        icon="mdi:battery-arrow-down",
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
        name="Mapped PV forecast today",
        icon="mdi:weather-sunny",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_forecast_tomorrow_kwh",
        name="Mapped PV forecast tomorrow",
        icon="mdi:weather-partly-cloudy",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_model_forecast_today_kwh",
        name="HEMS calculated PV forecast remaining today",
        icon="mdi:solar-power",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_model_forecast_tomorrow_kwh",
        name="HEMS calculated PV forecast tomorrow",
        icon="mdi:weather-partly-cloudy",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_model_forecast_today_p10_kwh",
        name="HEMS PV forecast today P10",
        icon="mdi:chart-bell-curve",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_model_forecast_today_p90_kwh",
        name="HEMS PV forecast today P90",
        icon="mdi:chart-bell-curve",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_model_forecast_tomorrow_p10_kwh",
        name="HEMS PV forecast tomorrow P10",
        icon="mdi:chart-bell-curve",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_model_forecast_tomorrow_p90_kwh",
        name="HEMS PV forecast tomorrow P90",
        icon="mdi:chart-bell-curve",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_forecast_next_hour_w",
        name="HEMS PV forecast next-hour average power",
        icon="mdi:solar-power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="pv_forecast_today_coverage_pct",
        name="HEMS PV forecast coverage today",
        icon="mdi:chart-donut",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
    ),
    HEMSSensorDescription(
        key="pv_forecast_tomorrow_coverage_pct",
        name="HEMS PV forecast coverage tomorrow",
        icon="mdi:chart-donut",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
    ),
    HEMSSensorDescription(
        key="pv_forecast_status",
        name="HEMS PV forecast status",
        icon="mdi:cloud-check",
    ),
    HEMSSensorDescription(
        key="pv_forecast_verified_count",
        name="HEMS verified PV forecast samples",
        icon="mdi:check-decagram",
    ),
    HEMSSensorDescription(
        key="shadow_energy_plan_status",
        name="HEMS 24-hour economic plan status",
        icon="mdi:calendar-clock",
    ),
    HEMSSensorDescription(
        key="shadow_energy_cost_baseline_eur",
        name="HEMS baseline 24-hour energy cost",
        icon="mdi:cash-minus",
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="shadow_energy_cost_optimized_eur",
        name="HEMS planned 24-hour total cost including battery wear",
        icon="mdi:cash-check",
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="shadow_energy_cost_savings_eur",
        name="HEMS estimated 24-hour cost difference",
        icon="mdi:cash-plus",
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="shadow_battery_charge_energy_kwh",
        name="HEMS planned battery charge energy",
        icon="mdi:battery-arrow-up",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="shadow_battery_discharge_energy_kwh",
        name="HEMS planned battery discharge energy",
        icon="mdi:battery-arrow-down",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="shadow_energy_peak_grid_import_kw",
        name="HEMS planned peak grid import",
        icon="mdi:transmission-tower-import",
        native_unit_of_measurement="kW",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="shadow_battery_terminal_soc_pct",
        name="HEMS planned ending battery state of charge",
        icon="mdi:battery-check",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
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
        key="learned_house_load_next_hour_p10_w",
        name="Learned house load next hour P10",
        icon="mdi:chart-bell-curve",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="learned_house_load_next_hour_p90_w",
        name="Learned house load next hour P90",
        icon="mdi:chart-bell-curve",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="learning_confidence_pct",
        name="House load learning confidence",
        icon="mdi:chart-areaspline",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
    ),
    HEMSSensorDescription(
        key="learning_status",
        name="House load learning status",
        icon="mdi:brain",
    ),
    HEMSSensorDescription(
        key="learned_house_load_next_72h_kwh",
        name="Learned household energy next 72 hours",
        icon="mdi:home-clock",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="learned_house_load_next_7d_kwh",
        name="Learned household energy next 7 days",
        icon="mdi:calendar-week",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="learned_total_house_load_next_72h_kwh",
        name="Learned total household energy next 72 hours",
        icon="mdi:home-lightning-bolt",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="learned_total_house_load_next_7d_kwh",
        name="Learned total household energy next 7 days",
        icon="mdi:calendar-week",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="learning_history_days",
        name="Household load history span",
        icon="mdi:calendar-range",
        native_unit_of_measurement="d",
    ),
    HEMSSensorDescription(
        key="learning_history_intervals",
        name="Long-term household load profile intervals",
        icon="mdi:database-clock",
    ),
    HEMSSensorDescription(
        key="learning_calendar_status",
        name="HEMS special-day calendar status",
        icon="mdi:calendar-check",
    ),
    HEMSSensorDescription(
        key="learning_support_days",
        name="Valid learning samples",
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
        name="Sensor setup status",
        icon="mdi:check-network",
    ),
    HEMSSensorDescription(
        key="data_quality_status",
        name="Sensor data quality",
        icon="mdi:database-check",
    ),
    HEMSSensorDescription(
        key="mapped_sensor_count",
        name="Mapped sensor count",
        icon="mdi:check-decagram",
    ),
    HEMSSensorDescription(
        key="healthy_sensor_count",
        name="Healthy sensor count",
        icon="mdi:check-circle",
    ),
    HEMSSensorDescription(
        key="sensor_issue_count",
        name="Sensor issue count",
        icon="mdi:alert-circle",
    ),
    HEMSSensorDescription(
        key="optimizer_status",
        name="Optimizer status",
        icon="mdi:brain",
    ),
    HEMSSensorDescription(
        key="last_action",
        name="Last HEMS action",
        icon="mdi:clipboard-check",
    ),
    HEMSSensorDescription(
        key="last_action_reason",
        name="Last HEMS action reason",
        icon="mdi:text-box-check",
    ),
    HEMSSensorDescription(
        key="update_count",
        name="HEMS update cycles",
        icon="mdi:counter",
    ),
)

_ROLE_BY_KEY = {
    "grid_power_w": ROLE_GRID_POWER,
    "grid_import_power_w": ROLE_GRID_IMPORT_POWER,
    "grid_export_power_w": ROLE_GRID_EXPORT_POWER,
    "pv_power_w": ROLE_PV_POWER,
    "pv_energy_total_kwh": ROLE_PV_ENERGY_TOTAL,
    "house_load_power_w": ROLE_HOUSE_LOAD_POWER,
    "house_base_load_power_w": ROLE_HOUSE_LOAD_POWER,
    "battery_soc_pct": ROLE_BATTERY_SOC,
    "battery_power_w": ROLE_BATTERY_POWER,
    "battery_charge_power_w": ROLE_BATTERY_POWER,
    "battery_discharge_power_w": ROLE_BATTERY_POWER,
    "ev_soc_pct": ROLE_EV_SOC,
    "ev_charging_power_w": ROLE_EV_CHARGING_POWER,
    "pv_forecast_today_kwh": ROLE_PV_FORECAST_TODAY,
    "pv_forecast_tomorrow_kwh": ROLE_PV_FORECAST_TOMORROW,
}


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
        """Expose provenance, data quality and runtime status without secrets."""
        data = self.coordinator.data
        key = self.entity_description.key
        role = _ROLE_BY_KEY.get(key)
        if key in {
            "pv_model_forecast_today_kwh",
            "pv_model_forecast_tomorrow_kwh",
            "pv_model_forecast_today_p10_kwh",
            "pv_model_forecast_today_p90_kwh",
            "pv_model_forecast_tomorrow_p10_kwh",
            "pv_model_forecast_tomorrow_p90_kwh",
            "pv_forecast_next_hour_w",
            "pv_forecast_today_coverage_pct",
            "pv_forecast_tomorrow_coverage_pct",
            "pv_forecast_status",
        }:
            return {
                "forecast_source": data.get("pv_forecast_source"),
                "forecast_status": data.get("pv_forecast_status"),
                "forecast_attribution": data.get("pv_forecast_attribution"),
                "forecast_provider_error": data.get("pv_forecast_error"),
                "forecast_weather_diagnostics": (
                    data.get("pv_forecast_weather_diagnostics", {})
                    if key == "pv_forecast_status"
                    else None
                ),
                "forecast_points": data.get("pv_forecast_points"),
                "forecast_retrieved_at": data.get("pv_forecast_retrieved_at"),
                "forecast_evaluated_at": data.get("pv_forecast_evaluated_at"),
                "today_coverage_pct": data.get("pv_forecast_today_coverage_pct"),
                "tomorrow_coverage_pct": data.get("pv_forecast_tomorrow_coverage_pct"),
                "next_hour_coverage_pct": data.get("pv_forecast_next_hour_coverage_pct"),
                "confidence_band_available": data.get("pv_forecast_has_confidence_band"),
                "verification_metrics_by_source_and_lead": data.get(
                    "pv_forecast_verification_metrics", []
                ),
                "note": (
                    "GeoSphere diagnostics show request, response parsing, weather "
                    "coverage and PV conversion separately. Missing coverage remains unknown."
                ),
            }
        if key in {
            "shadow_energy_plan_status",
            "shadow_energy_cost_baseline_eur",
            "shadow_energy_cost_optimized_eur",
            "shadow_energy_cost_savings_eur",
            "shadow_battery_charge_energy_kwh",
            "shadow_battery_discharge_energy_kwh",
            "shadow_energy_peak_grid_import_kw",
            "shadow_battery_terminal_soc_pct",
        }:
            return {
                "plan": data.get("shadow_energy_plan", {}),
                "plan_reason": data.get("shadow_energy_plan_reason"),
                "operating_mode": data.get("mode"),
                "read_only": True,
                "time_horizon_hours": 24,
                "schedule_resolution_minutes": 15,
                "hourly_schedule": data.get("shadow_energy_plan", {}).get(
                    "hourly_schedule", []
                ),
            }
        if key == "pv_forecast_verified_count":
            return {
                "newly_verified_in_last_update": data.get(
                    "pv_forecast_newly_verified_count", 0
                ),
                "verification_metrics_by_source_and_lead": data.get(
                    "pv_forecast_verification_metrics", []
                ),
                "retention_days": 45,
                "verification_source": "Locally measured inverter AC PV power",
            }
        if key in {
            "learned_house_load_next_hour_w",
            "learned_house_load_next_hour_p10_w",
            "learned_house_load_next_hour_p90_w",
            "learning_confidence_pct",
            "learning_status",
            "learning_support_days",
            "learned_samples",
            "learned_house_load_next_72h_kwh",
            "learned_house_load_next_7d_kwh",
            "learned_total_house_load_next_72h_kwh",
            "learned_total_house_load_next_7d_kwh",
            "learning_history_days",
            "learning_history_intervals",
            "learning_calendar_status",
        }:
            return {
                "learning_status": data.get("learning_status"),
                "learning_source": data.get("learning_source"),
                "confidence_pct": data.get("learning_confidence_pct"),
                "support_days": data.get("learning_support_days"),
                "valid_house_load_samples": data.get("learned_samples"),
                "historical_profile_intervals": data.get("learning_history_intervals"),
                "historical_span_days": data.get("learning_history_days"),
                "calendar_state": data.get("learning_calendar_state"),
                "special_day_calendar_status": data.get("learning_calendar_status"),
                "special_day_calendar_error": data.get("learning_calendar_error"),
                "energy_forecast_72h_kwh": data.get("learning_forecast_72h_kwh"),
                "energy_forecast_7d_kwh": data.get("learning_forecast_7d_kwh"),
                "hourly_forecast_72h": data.get("learning_load_profile_72h", []),
                "daily_forecast_7d": data.get("learning_load_profile_7d", []),
                "aggregate_range_semantics": (
                    "P10/P90 energy values sum per-quarter-hour empirical quantiles; "
                    "they are not calibrated quantiles of total hourly/daily energy."
                ),
                "total_load_forecast_24h": data.get(
                    "learning_total_load_profile_24h", []
                ),
                "total_load_forecast_72h": data.get(
                    "learning_total_load_profile_72h", []
                ),
                "total_load_forecast_7d": data.get(
                    "learning_total_load_profile_7d", []
                ),
                "total_energy_forecast_72h_kwh": data.get(
                    "learned_total_house_load_next_72h_kwh"
                ),
                "total_energy_forecast_7d_kwh": data.get(
                    "learned_total_house_load_next_7d_kwh"
                ),
                "method": (
                    "Calendar- and season-aware recency-weighted household "
                    "quarter-hour analogues"
                ),
                "history_retention_days": 730,
                "detailed_raw_sample_retention_days": 45,
                "note": (
                    "P10/P90 are empirical historical ranges, not guaranteed "
                    "probability bounds."
                ),
            }
        if key == "grid_power_w":
            return {
                "grid_power_source": data.get("grid_power_source"),
                "data_status": data.get("grid_status"),
                "calculation": (
                    "grid_import_power_w - grid_export_power_w"
                    if data.get("grid_power_source") == "separate_import_export_sensors"
                    else "legacy signed grid power sensor"
                ),
                "source_entity": data.get("entity_map", {}).get(ROLE_GRID_POWER),
            }
        if key in {"grid_import_power_w", "grid_export_power_w"}:
            role_key = (
                ROLE_GRID_IMPORT_POWER
                if key == "grid_import_power_w"
                else ROLE_GRID_EXPORT_POWER
            )
            diagnostic = data.get("role_diagnostics", {}).get(role_key, {})
            source_entity = data.get("entity_map", {}).get(role_key)
            if data.get("grid_power_source") == "legacy_signed_grid_sensor":
                diagnostic = data.get("role_diagnostics", {}).get(ROLE_GRID_POWER, {})
                source_entity = data.get("entity_map", {}).get(ROLE_GRID_POWER)
            return {
                "source_entity": source_entity,
                "grid_power_source": data.get("grid_power_source"),
                "data_status": data.get("grid_status"),
                "source_raw_value": diagnostic.get("raw_value"),
                "source_unit": diagnostic.get("unit"),
                "source_age_seconds": diagnostic.get("age_seconds"),
            }
        if role:
            diagnostic = data.get("role_diagnostics", {}).get(role, {})
            if role == ROLE_HOUSE_LOAD_POWER:
                return {
                    "calculation": diagnostic.get("calculation"),
                    "calculation_inputs": diagnostic.get("inputs"),
                    "data_status": diagnostic.get("status", "waiting_for_inputs"),
                    "note": (
                        "Derived from inverter production + grid import - grid export."
                        if key == "house_load_power_w"
                        else (
                            "Derived house load less EV charging for the learned "
                            "base-load profile."
                        )
                    ),
                }
            status = diagnostic.get("status", "unmapped")
            status_messages = {
                "unmapped": "No source entity is mapped for this measurement.",
                "missing_entity": "The configured source entity does not exist in Home Assistant.",
                "unavailable": "The configured source entity is unknown or unavailable.",
                "invalid_number": "The source entity does not expose a finite numeric value.",
                "stale": "The source value is older than its configured maximum age.",
                "unsupported_unit": (
                    "Battery power requires W, kW or MW."
                    if role == ROLE_BATTERY_POWER
                    else "The source unit is not supported for this measurement."
                ),
                "out_of_range": "The source value exceeds the configured plausibility range.",
            }
            return {
                "source_entity": diagnostic.get("entity_id"),
                "source_raw_value": diagnostic.get("raw_value"),
                "source_unit": diagnostic.get("unit"),
                "source_age_seconds": diagnostic.get("age_seconds"),
                "data_status": status,
                "data_status_message": status_messages.get(
                    status, "Source measurement is not valid."
                ),
                "maximum_age_seconds": diagnostic.get("max_age_seconds"),
                "friendly_name": diagnostic.get("friendly_name"),
                "sign_convention": {
                    ROLE_GRID_POWER: self.coordinator.options.get("grid_power_sign"),
                    ROLE_GRID_IMPORT_POWER: self.coordinator.options.get("grid_import_power_sign"),
                    ROLE_GRID_EXPORT_POWER: self.coordinator.options.get("grid_export_power_sign"),
                    ROLE_HOUSE_LOAD_POWER: self.coordinator.options.get(
                        "house_load_power_sign"
                    ),
                    ROLE_BATTERY_POWER: self.coordinator.options.get(
                        "battery_power_sign"
                    ),
                    ROLE_EV_CHARGING_POWER: self.coordinator.options.get(
                        "ev_charging_power_sign"
                    ),
                }.get(role),
            }
        if key in {
            "setup_status",
            "data_quality_status",
            "mapped_sensor_count",
            "healthy_sensor_count",
            "sensor_issue_count",
            "optimizer_status",
        }:
            return {
                "mapped_entities": data.get("entity_map", {}),
                "discovered_suggestions": data.get("discovered", {}),
                "role_diagnostics": data.get("role_diagnostics", {}),
                "last_updated": data.get("updated_at"),
                "update_count": data.get("update_count"),
                "auto_discovery_enabled": self.coordinator.options.get(
                    "auto_discover_entities", False
                ),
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
                "optimizer_status": data.get("optimizer_status"),
                "note": "Monitor and Shadow are read-only; HEMS sends no device commands.",
            }
        if key in {"last_action", "last_action_reason"}:
            return {
                "recommendation": data.get("shadow_recommendation"),
                "mode": data.get("mode"),
                "calculated_at": data.get("updated_at"),
            }
        return {}
