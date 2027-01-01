"""Lean HEMS measurements and grouped diagnostic sensors."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import HEMSConfigEntry
from .const import (
    CONF_HOUSE_LOAD_INCLUDES_EV,
    CONF_SHADOW_ECONOMICS_ENABLED,
    DOMAIN,
    NAME,
    ROLE_BATTERY_POWER,
    ROLE_BATTERY_SOC,
    ROLE_EV_CHARGING_POWER,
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
from .trip_form import trip_draft_departure, trip_draft_is_ready


@dataclass(frozen=True, kw_only=True)
class HEMSSensorDescription(SensorEntityDescription):
    """Describe one HEMS sensor."""


# Keep physical measurements and actionable forecast outputs as entities.
# Detailed diagnostics and intermediate optimizer values live on status entities.
SENSORS: tuple[HEMSSensorDescription, ...] = (
    HEMSSensorDescription(
        key="grid_power_w",
        name="Net grid power",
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
        name="PV generation power",
        icon="mdi:solar-power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="pv_energy_total_kwh",
        name="PV energy total",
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
        name="Battery state of charge",
        icon="mdi:battery",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="battery_power_w",
        name="Battery power (positive = charging)",
        icon="mdi:battery-charging",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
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
        name="External PV forecast today",
        icon="mdi:weather-sunny",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_forecast_tomorrow_kwh",
        name="External PV forecast tomorrow",
        icon="mdi:weather-partly-cloudy",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_model_forecast_today_kwh",
        name="HEMS PV forecast remaining today",
        icon="mdi:solar-power",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_model_forecast_tomorrow_kwh",
        name="HEMS PV forecast tomorrow",
        icon="mdi:weather-partly-cloudy",
        native_unit_of_measurement="kWh",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="pv_forecast_next_hour_w",
        name="PV forecast next-hour average power",
        icon="mdi:solar-power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HEMSSensorDescription(
        key="pv_forecast_status",
        name="PV forecast status",
        icon="mdi:cloud-check",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    HEMSSensorDescription(
        key="shadow_energy_plan_status",
        name="Shadow energy plan status",
        icon="mdi:calendar-clock",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    HEMSSensorDescription(
        key="shadow_energy_cost_savings_eur",
        name="Estimated 24-hour energy cost difference",
        icon="mdi:cash-plus",
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
    ),
    HEMSSensorDescription(
        key="current_quarter_import_kw",
        name="Current quarter-hour mean grid import",
        icon="mdi:chart-line",
        native_unit_of_measurement="kW",
        suggested_display_precision=3,
    ),
    HEMSSensorDescription(
        key="projected_quarter_import_kw",
        name="Projected quarter-hour mean grid import",
        icon="mdi:chart-timeline-variant",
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
        key="learning_status",
        name="Household load learning status",
        icon="mdi:brain",
        entity_category=EntityCategory.DIAGNOSTIC,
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
        key="data_quality_status",
        name="HEMS data quality",
        icon="mdi:database-check",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    HEMSSensorDescription(
        key="ev_trip_plan_status",
        name="ID.4-Fahrtplanung",
        icon="mdi:car-clock",
    ),
    HEMSSensorDescription(
        key="model_runtime_status",
        name="HEMS model runtime",
        icon="mdi:brain",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)

_OPTIONAL_SENSOR_ROLES = {
    "pv_energy_total_kwh": ROLE_PV_ENERGY_TOTAL,
    "battery_soc_pct": ROLE_BATTERY_SOC,
    "battery_power_w": ROLE_BATTERY_POWER,
    "ev_charging_power_w": ROLE_EV_CHARGING_POWER,
    "pv_forecast_today_kwh": ROLE_PV_FORECAST_TODAY,
    "pv_forecast_tomorrow_kwh": ROLE_PV_FORECAST_TOMORROW,
}

# These IDs were emitted by earlier releases but are now represented as
# attributes on a small number of diagnostic entities or by existing entities.
RETIRED_SENSOR_KEYS = frozenset(
    {
        "battery_charge_power_w",
        "ev_soc_pct",
        "battery_discharge_power_w",
        "pv_model_forecast_today_p10_kwh",
        "pv_model_forecast_today_p90_kwh",
        "pv_model_forecast_tomorrow_p10_kwh",
        "pv_model_forecast_tomorrow_p90_kwh",
        "pv_forecast_today_coverage_pct",
        "pv_forecast_tomorrow_coverage_pct",
        "pv_forecast_verified_count",
        "shadow_energy_cost_baseline_eur",
        "shadow_energy_cost_optimized_eur",
        "shadow_battery_charge_energy_kwh",
        "shadow_battery_discharge_energy_kwh",
        "shadow_energy_peak_grid_import_kw",
        "shadow_battery_terminal_soc_pct",
        "learned_house_load_next_hour_p10_w",
        "learned_house_load_next_hour_p90_w",
        "learning_confidence_pct",
        "learned_house_load_next_72h_kwh",
        "learned_house_load_next_7d_kwh",
        "learning_history_days",
        "learning_history_intervals",
        "learning_calendar_status",
        "learning_support_days",
        "completed_quarter_hours",
        "grid_limit_kw",
        "mode",
        "setup_status",
        "mapped_sensor_count",
        "healthy_sensor_count",
        "sensor_issue_count",
        "optimizer_status",
        "last_action",
        "last_action_reason",
        "update_count",
    }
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
    "ev_charging_power_w": ROLE_EV_CHARGING_POWER,
    "pv_forecast_today_kwh": ROLE_PV_FORECAST_TODAY,
    "pv_forecast_tomorrow_kwh": ROLE_PV_FORECAST_TOMORROW,
}


def _active_sensor_descriptions(
    coordinator: HEMSCoordinator,
) -> tuple[HEMSSensorDescription, ...]:
    """Only register optional measurements when their source is configured."""
    data = coordinator.data or {}
    entity_map = data.get("entity_map", {})
    options = coordinator.options
    active = []
    for description in SENSORS:
        role = _OPTIONAL_SENSOR_ROLES.get(description.key)
        if role and not entity_map.get(role):
            continue
        if description.key == "house_base_load_power_w" and not (
            options.get(CONF_HOUSE_LOAD_INCLUDES_EV, False)
            and entity_map.get(ROLE_EV_CHARGING_POWER)
        ):
            continue
        if description.key in {
            "shadow_energy_plan_status",
            "shadow_energy_cost_savings_eur",
        } and not options.get(CONF_SHADOW_ECONOMICS_ENABLED, False):
            continue
        active.append(description)
    return tuple(active)


_OPTIONAL_SENSOR_KEYS = frozenset(
    {
        *_OPTIONAL_SENSOR_ROLES,
        "house_base_load_power_w",
        "shadow_energy_plan_status",
        "shadow_energy_cost_savings_eur",
    }
)


def _cleanup_unneeded_sensor_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: HEMSCoordinator,
) -> int:
    """Remove exact retired or currently unconfigured optional HEMS sensor IDs."""
    registry = er.async_get(hass)
    active_keys = {item.key for item in _active_sensor_descriptions(coordinator)}
    removable_keys = RETIRED_SENSOR_KEYS | (_OPTIONAL_SENSOR_KEYS - active_keys)
    removable_ids = {f"{entry.entry_id}_{key}" for key in removable_keys}
    removed = 0
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain == "sensor" and entity.unique_id in removable_ids:
            registry.async_remove(entity.entity_id)
            removed += 1
    return removed


def _model_runtime_status(coordinator: HEMSCoordinator) -> dict:
    """Expose the actual runtime and activation gates of every HEMS model."""
    data = coordinator.data or {}
    options = coordinator.options
    mode = data.get("mode", options.get("mode", "monitor"))
    control = data.get("control_status") or {}
    ev_control = control.get("ev") or {}
    fronius_control = control.get("fronius") or {}
    mobility = data.get("mobility_learning") or {}
    connection_configured = bool(options.get("ev_connected_entity"))
    odometer_configured = bool(options.get("ev_odometer_entity"))
    forecast_status = data.get("pv_forecast_status", "unavailable")
    forecast_points = int(data.get("pv_forecast_points") or 0)
    learning_status = data.get("learning_status", "warming_up")
    economics_enabled = bool(options.get("shadow_economics_enabled", False))
    global_enabled = bool(options.get("global_optimizer_enabled", False))
    dispatch_enabled = economics_enabled or (mode == "active" and global_enabled)
    economic_plan = data.get("shadow_energy_plan") or {}
    forecast_ok = forecast_points > 0 and bool(data.get("pv_forecast_profile_24h"))
    learning_ready = learning_status == "established"
    verification_count = int(data.get("pv_forecast_verified_count") or 0)
    calendar_source_status = data.get("learning_calendar_status", "warming_up")
    calendar_state = data.get("learning_calendar_state")
    calendar_ready = bool(calendar_state) and calendar_source_status in {
        "ready", "not_configured"
    }

    models = {
        "pv_forecast": {
            "enabled": True,
            "ready": forecast_ok,
            "status": "running" if forecast_ok else forecast_status,
            "forecast_points": forecast_points,
            "source": data.get("pv_forecast_source"),
            "reason": data.get("pv_forecast_error"),
        },
        "pv_forecast_verification": {
            "enabled": True,
            "ready": verification_count >= 4,
            "status": "calibrating" if verification_count < 4 else "scoring",
            "verified_intervals": verification_count,
            "metrics": data.get("pv_forecast_verification_metrics", []),
        },
        "household_load_learning": {
            "enabled": True,
            "ready": learning_ready,
            "status": "ready" if learning_ready else learning_status,
            "confidence_pct": data.get("learning_confidence_pct"),
            "support_days": data.get("learning_support_days"),
            "history_intervals": data.get("learning_history_intervals"),
        },
        "calendar_features": {
            "enabled": True,
            "ready": calendar_ready,
            "status": (
                "ready" if calendar_ready else calendar_source_status
            ),
            "austrian_state": calendar_state,
            "reason": (
                "Built-in Austrian calendar features are available; "
                "no optional HA calendar is mapped."
                if calendar_ready and calendar_source_status == "not_configured"
                else data.get("learning_calendar_error")
            ),
        },
        "mobility_learning": {
            "enabled": connection_configured,
            "ready": connection_configured and mobility.get("status") == "learned",
            "status": (
                mobility.get("status", "warming_up")
                if connection_configured
                else "connection_entity_not_configured"
            ),
            "connection_entity_configured": connection_configured,
            "odometer_entity_configured": odometer_configured,
            "completed_trip_support": mobility.get("completed_trip_support", 0),
            "minimum_support": mobility.get("minimum_support", 3),
            "reason": (
                mobility.get("reason")
                if connection_configured
                else "Map the GO-E vehicle-connection entity to collect trip boundaries."
            ),
        },
        "grid_peak_estimator": {
            "enabled": True,
            "ready": data.get("quarter_import_status") == "ready",
            "status": data.get("quarter_import_status", "waiting_for_grid_samples"),
            "projected_import_kw": data.get("projected_quarter_import_kw"),
            "headroom_kw": data.get("quarter_import_headroom_kw"),
        },
        "economic_dispatch": {
            "enabled": dispatch_enabled,
            "ready": dispatch_enabled and data.get("shadow_energy_plan_status") == "ready",
            "status": (
                data.get("shadow_energy_plan_status", "waiting")
                if dispatch_enabled
                else "disabled"
            ),
            "reason": data.get("shadow_energy_plan_reason"),
            "activation": (
                "Economics option or Active + Global optimizer"
                if not economics_enabled
                else "Economics option enabled"
            ),
            "forecast_uncertainty_weight_pct": economic_plan.get("forecast_uncertainty_weight_pct"),
            "forecast_stress_model": economic_plan.get("forecast_stress_model"),
            "forecast_stress_is_probability": economic_plan.get("forecast_stress_is_probability"),
            "load_p90_explicit_slots": economic_plan.get("load_p90_explicit_slots"),
            "load_p90_fallback_slots": economic_plan.get("load_p90_fallback_slots"),
            "pv_p10_explicit_slots": economic_plan.get("pv_p10_explicit_slots"),
            "pv_p10_fallback_slots": economic_plan.get("pv_p10_fallback_slots"),
            "estimated_risk_adjusted_savings_eur": economic_plan.get(
                "estimated_risk_adjusted_savings_eur"
            ),
            "stress_peak_grid_import_kw": economic_plan.get("stress_peak_grid_import_kw"),
        },
        "global_optimizer": {
            "enabled": global_enabled,
            "ready": (
                global_enabled
                and mode == "active"
                and (
                    fronius_control.get("status") in {"active", "ready"}
                    or (
                        ev_control.get("ev_pv_allocation_action") is not None
                        and isinstance(ev_control.get("ev_pv_allocation"), dict)
                        and ev_control["ev_pv_allocation"].get("status")
                        in {"held", "not_required", "released"}
                    )
                )
            ),
            "status": (
                fronius_control.get("status", "waiting_for_control_cycle")
                if global_enabled
                and mode == "active"
                and fronius_control.get("status") in {"active", "ready"}
                else "ev_reserve_first_active"
                if global_enabled
                and mode == "active"
                and isinstance(ev_control.get("ev_pv_allocation"), dict)
                and ev_control["ev_pv_allocation"].get("status") == "held"
                else "ready"
                if global_enabled
                and mode == "active"
                and isinstance(ev_control.get("ev_pv_allocation"), dict)
                and ev_control["ev_pv_allocation"].get("status")
                in {"not_required", "released"}
                else "waiting_for_control_cycle"
                if global_enabled and mode == "active"
                else "standby_requires_active"
                if global_enabled
                else "disabled"
            ),
            "action": fronius_control.get("action")
            or ev_control.get("ev_pv_allocation_action"),
            "reason": fronius_control.get("reason")
            or ev_control.get("ev_pv_allocation_reason")
            or ev_control.get("reason"),
            "ev_pv_force_state_status": (
                ev_control.get("ev_pv_allocation", {}).get("status")
                if isinstance(ev_control.get("ev_pv_allocation"), dict)
                else None
            ),
            "ev_pv_force_state_entity_id": (
                ev_control.get("ev_pv_allocation", {}).get("entity_id")
                if isinstance(ev_control.get("ev_pv_allocation"), dict)
                else None
            ),
            "forecast_alignment_status": fronius_control.get(
                "forecast_alignment_status"
            ),
            "optimizer_schedule_status": fronius_control.get(
                "optimizer_schedule_status"
            ),
            "optimizer_scheduled_charge_kw": fronius_control.get(
                "optimizer_scheduled_charge_kw"
            ),
            "optimizer_scheduled_discharge_kw": fronius_control.get(
                "optimizer_scheduled_discharge_kw"
            ),
            "optimizer_scheduled_grid_import_kw": fronius_control.get(
                "optimizer_scheduled_grid_import_kw"
            ),
            "optimizer_scheduled_stress_grid_import_kw": fronius_control.get(
                "optimizer_scheduled_stress_grid_import_kw"
            ),
            "optimizer_schedule_validated_slots": fronius_control.get(
                "optimizer_schedule_validated_slots"
            ),
            "battery_target_soc_pct": (
                fronius_control.get("battery_target_soc_pct")
                if fronius_control.get("battery_target_soc_pct") is not None
                else ev_control.get("battery_target_soc_pct")
            ),
            "battery_target_source": (
                fronius_control.get("battery_target_source")
                if fronius_control.get("battery_target_source") is not None
                else ev_control.get("battery_target_source")
            ),
            "reserve_forecast_status": (
                fronius_control.get("reserve_forecast_status")
                if fronius_control.get("reserve_forecast_status") is not None
                else ev_control.get("reserve_forecast_status")
            ),
            "reserve_forecast_horizon_hours": (
                fronius_control.get("reserve_forecast_horizon_hours")
                if fronius_control.get("reserve_forecast_horizon_hours") is not None
                else ev_control.get("reserve_forecast_horizon_hours")
            ),
            "reserve_forecast_deficit_kwh": (
                fronius_control.get("reserve_forecast_deficit_kwh")
                if fronius_control.get("reserve_forecast_deficit_kwh") is not None
                else ev_control.get("reserve_forecast_deficit_kwh")
            ),
            "reserve_forecast_valid_slots": (
                fronius_control.get("reserve_forecast_valid_slots")
                if fronius_control.get("reserve_forecast_valid_slots") is not None
                else ev_control.get("reserve_forecast_valid_slots")
            ),
            "reserve_forecast_min_load_confidence_pct": (
                fronius_control.get("reserve_forecast_min_load_confidence_pct")
                if fronius_control.get("reserve_forecast_min_load_confidence_pct") is not None
                else ev_control.get("reserve_forecast_min_load_confidence_pct")
            ),
            "reserve_forecast_reason": (
                fronius_control.get("reserve_forecast_reason")
                if fronius_control.get("reserve_forecast_reason") is not None
                else ev_control.get("reserve_forecast_reason")
            ),
            "reserve_forecast_truncated_reason": (
                fronius_control.get("reserve_forecast_truncated_reason")
                if fronius_control.get("reserve_forecast_truncated_reason") is not None
                else ev_control.get("reserve_forecast_truncated_reason")
            ),
            "reserve_forecast_target_was_capped": (
                fronius_control.get("reserve_forecast_target_was_capped")
                if fronius_control.get("reserve_forecast_target_was_capped") is not None
                else ev_control.get("reserve_forecast_target_was_capped")
            ),
            "battery_target_gap_kwh": (
                fronius_control.get("battery_target_gap_kwh")
                if fronius_control.get("battery_target_gap_kwh") is not None
                else ev_control.get("battery_target_gap_kwh")
            ),
            "solar_surplus_next_2h_kwh": (
                fronius_control.get("solar_surplus_next_2h_kwh")
                if fronius_control.get("solar_surplus_next_2h_kwh") is not None
                else ev_control.get("solar_surplus_next_2h_kwh")
            ),
            "solar_surplus_storable_next_2h_kwh": (
                fronius_control.get("solar_surplus_storable_next_2h_kwh")
                if fronius_control.get("solar_surplus_storable_next_2h_kwh") is not None
                else ev_control.get("solar_surplus_storable_next_2h_kwh")
            ),
            "ev_pv_reserve_first": (
                fronius_control.get("ev_pv_reserve_first")
                if fronius_control.get("ev_pv_reserve_first") is not None
                else ev_control.get("ev_pv_reserve_first")
            ),
            "ev_pv_allocation_action": (
                fronius_control.get("ev_pv_allocation_action")
                if fronius_control.get("ev_pv_allocation_action") is not None
                else ev_control.get("ev_pv_allocation_action")
            ),
            "ev_pv_surplus_margin_after_reserve_kwh": (
                fronius_control.get("ev_pv_surplus_margin_after_reserve_kwh")
                if fronius_control.get("ev_pv_surplus_margin_after_reserve_kwh") is not None
                else ev_control.get("ev_pv_surplus_margin_after_reserve_kwh")
            ),
        },
        "ev_charge_planner": {
            "enabled": bool(options.get("ev_connected_entity")),
            "ready": bool(options.get("ev_connected_entity"))
            and (
                ev_control.get("planning_status") == "trip_energy_already_available"
                or ev_control.get("status")
                in {
                    "eco",
                    "automatic_stop",
                    "default_charge",
                    "default_charge_target_reached",
                    "default_charge_waiting_for_energy",
                }
            ),
            "status": ev_control.get(
                "planning_status", ev_control.get("status", "waiting")
            ),
            "reason": ev_control.get("reason"),
            "source": ev_control.get("source"),
            "uses_vehicle_soc_for_live_control": False,
            "pv_allocation_action": ev_control.get("ev_pv_allocation_action"),
            "pv_reserve_first": ev_control.get("ev_pv_reserve_first"),
            "pv_force_state_status": (
                ev_control.get("ev_pv_allocation", {}).get("status")
                if isinstance(ev_control.get("ev_pv_allocation"), dict)
                else None
            ),
            "pv_force_state_entity_id": (
                ev_control.get("ev_pv_allocation", {}).get("entity_id")
                if isinstance(ev_control.get("ev_pv_allocation"), dict)
                else None
            ),
        },
    }
    models_ready = sum(1 for model in models.values() if model.get("ready") is True)
    return {
        "operating_mode": mode,
        "models_ready": models_ready,
        "models_total": len(models),
        "models": models,
    }


def _ev_control_summary(ev_control: dict) -> str | None:
    """Summarise trip energy readiness and the confirmed GO-E operating mode."""
    allocation = ev_control.get("ev_pv_allocation")
    if isinstance(allocation, dict) and allocation.get("status") in {
        "manual_override",
        "unavailable",
        "baseline_unavailable",
        "write_failed",
        "restore_failed",
        "release_waiting_for_entity",
    }:
        return f"PV-Aufteilung nicht übernommen ({allocation.get('status')})"
    if ev_control.get("ev_pv_reserve_first"):
        return "Reserva hat Vorrang – GO-E wartet auf ausreichenden PV-Überschuss"
    planning_status = ev_control.get("planning_status")
    if planning_status == "waiting_for_energy_estimate":
        return "Fahrtplanung wartet auf gültigen ID.4-SoC-Snapshot / Batteriekapazität"
    if planning_status == "trip_energy_already_available":
        return "Fahrtenergie inklusive ID.4-Basisniveau bereits vorhanden"
    if ev_control.get("trip_energy_exceeds_capacity"):
        return "Fahrtbedarf übersteigt nutzbare ID.4-Kapazität – Ziel nur bestmöglich erreichbar"
    if ev_control.get("target_capacity_limited"):
        return "Fahrtziel auf 100 % begrenzt – Basisreserve bei dieser Strecke reduziert"
    if planning_status == "baseline_recovered":
        return "ID.4-Basisniveau erreicht – zurück zu PV-Überschussladen"
    if planning_status == "baseline_recovery":
        target = ev_control.get("baseline_target_soc_pct")
        target_text = (
            f"{target:.0f} %"
            if isinstance(target, (int, float))
            else "konfiguriertes Niveau"
        )
        if ev_control.get("status") == "default_charge":
            current = ev_control.get("scheduled_current_a")
            current_text = f"{current} A" if isinstance(current, (int, float)) else "Minimum"
            return (
                f"ID.4-Basisladung aktiv – {current_text}, GO-E-Energielimit, "
                "keine Abfahrtszeit"
            )
        return f"ID.4-Basisladung geplant – Ziel {target_text}, ohne Fahrtzeitdruck"
    if planning_status == "baseline_recovery_blocked":
        return "ID.4-Basisladung blockiert – GO-E-Energielimit nicht bestätigt"
    if planning_status == "baseline_recovery_waiting_for_telemetry":
        return "ID.4-Basisladung wartet auf frische PV-/Netz-/GO-E-Daten"
    if planning_status == "baseline_recovery_invalid_telemetry":
        return "ID.4-Basisladung pausiert – PV-/Netztelemetrie ungültig oder veraltet"
    if planning_status == "baseline_recovery_dwo_ceiling_reached":
        return "ID.4-Basisladung begrenzt – vorhandenes GO-E-Energielimit erreicht"
    if planning_status == "baseline_recovery_deferred":
        return "ID.4-Basisladung zurückgestellt – kein sicherer Ladezeitraum"
    status = ev_control.get("status")
    if ev_control.get("default_fallback_blocked"):
        return "Sofortladen gesperrt – Sicherheitsvoraussetzung fehlt"
    if status == "default_charge_waiting_for_energy":
        return "Sofortladen pausiert – GO-e-Energierückmeldung fehlt"
    if (
        status == "default_charge"
        and ev_control.get("priority_override")
        and ev_control.get("deadline_feasible") is False
    ):
        return "Fahrtpriorität aktiv – Abfahrtsziel gefährdet, Maximalleistung"
    if status == "default_charge" and ev_control.get("priority_override"):
        current = ev_control.get("scheduled_current_a")
        phases = ev_control.get("charging_phases")
        current_text = f"{current} A" if current is not None else "Maximalstrom"
        phase_text = f", {phases}-phasig" if phases in {1, 3} else ""
        return f"Fahrtpriorität aktiv – {current_text}{phase_text}"
    if status == "default_charge" and ev_control.get("deadline_feasible") is False:
        return "Sofortladen aktiv – Ziel gefährdet, DWO begrenzt"
    if status == "default_charge":
        return "Sofortladen aktiv – wallboxseitig energiebegrenzt"
    if status == "automatic_stop":
        if ev_control.get("deadline_feasible") is False:
            return "Next Trip aktiv – Abfahrtsziel gefährdet"
        if ev_control.get("deadline_feasible") is True:
            return "Next Trip aktiv – Ziel voraussichtlich rechtzeitig erreichbar"
        return "Next Trip aktiv"
    if status == "eco":
        return "ECO aktiv – PV-Überschuss hat Vorrang"
    if status in {
        "baseline_restore_failed",
        "baseline_recovery_blocked",
        "baseline_unavailable",
        "connection_unavailable",
        "configuration_error",
        "goe_service_missing",
        "phase_mode_unavailable",
        "write_failed",
        "error",
    }:
        return f"GO-e-Steuerung nicht bestätigt ({status})"
    return None


def _ev_trip_plan_status(coordinator: HEMSCoordinator) -> str:
    """Summarise trip readiness using HEMS and GO-E data, never vehicle SoC."""
    data = coordinator.data or {}
    plan = coordinator.history.trip_plan
    now = dt_util.now()
    if isinstance(plan, dict):
        departure = dt_util.parse_datetime(str(plan.get("departure_at", "")))
        if departure is None:
            return "Ungültiger Fahrtplan"
        if dt_util.as_local(departure) <= now:
            return "Abfahrt bereits vorbei"
        if data.get("mode") != "active":
            return "Plan gespeichert – Active für Ladesteuerung erforderlich"
        ev_control = (data.get("control_status") or {}).get("ev") or {}
        planning_status = ev_control.get("planning_status")
        if planning_status in {"configuration_error", "invalid_energy_target"}:
            return planning_status
        if planning_status == "waiting_for_energy_estimate":
            return "Warte auf HEMS-Energieabschätzung – kein blindes Nachladen"
        if planning_status == "trip_energy_already_available":
            return "Gelernter Fahrtbedarf ist bereits abgedeckt"
        summary = _ev_control_summary(ev_control)
        if summary:
            return summary
        if planning_status == "manual":
            return "Fahrt geplant – GO-e prüft Ladefenster"
        return "Ladesteuerung prüft Fahrplan"

    if coordinator.history.trip_draft is None:
        ev_control = (data.get("control_status") or {}).get("ev") or {}
        if (
            data.get("mode") == "active"
            and ev_control.get("source") in {
                "mobility_history", "solar_overflow", "battery_baseline"
            }
            and (
                ev_control.get("departure_at")
                or ev_control.get("source") == "battery_baseline"
            )
        ):
            summary = _ev_control_summary(ev_control)
            if summary:
                return summary
        return "Keine manuelle Sonderfahrt geplant"

    if trip_draft_is_ready(coordinator.history):
        departure = trip_draft_departure(coordinator.history, now)
        if departure <= now:
            return "Abfahrt muss in der Zukunft liegen"
        consumption = float(
            coordinator.options.get("ev_consumption_kwh_per_100km", 0) or 0
        )
        efficiency = float(
            coordinator.options.get("ev_charging_efficiency_pct", 0) or 0
        )
        if consumption <= 0 or efficiency <= 0:
            return "Fahrzeug-Energieparameter unvollständig"
        return "Eingabe vollständig – bereit zum Planen"
    return "Eingabe unvollständig"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HEMSConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up core sensors and only the optional measurements actually in use."""
    coordinator: HEMSCoordinator = hass.data[DOMAIN][entry.entry_id]
    _cleanup_unneeded_sensor_entities(hass, entry, coordinator)
    async_add_entities(
        HEMSSensor(coordinator, entry, description)
        for description in _active_sensor_descriptions(coordinator)
    )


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
        if self.entity_description.key == "ev_trip_plan_status":
            return _ev_trip_plan_status(self.coordinator)
        if self.entity_description.key == "model_runtime_status":
            runtime = _model_runtime_status(self.coordinator)
            return f"{runtime['models_ready']}/{runtime['models_total']}"
        return self.coordinator.data.get(self.entity_description.key)

    @property
    def extra_state_attributes(self) -> dict:
        """Expose compact provenance and status without duplicating intermediate sensors."""
        data = self.coordinator.data
        key = self.entity_description.key
        role = _ROLE_BY_KEY.get(key)

        if key == "model_runtime_status":
            return _model_runtime_status(self.coordinator)
        if key == "ev_trip_plan_status":
            plan = self.coordinator.history.trip_plan
            draft = self.coordinator.history.trip_draft or {}
            control_status = data.get("control_status") or {}
            ev_control = control_status.get("ev") or {}
            mobility = data.get("mobility_learning") or {}
            return {
                "manual_plan_pending": isinstance(plan, dict),
                "departure_at": plan.get("departure_at") if isinstance(plan, dict) else None,
                "distance_km": plan.get("distance_km") if isinstance(plan, dict) else None,
                "planning_status": ev_control.get("planning_status"),
                "planning_reason": ev_control.get("reason"),
                "required_energy_wh": ev_control.get("required_energy_wh"),
                "charge_energy_shortfall_wh": ev_control.get("charge_energy_shortfall_wh"),
                "available_vehicle_energy_wh": ev_control.get("available_vehicle_energy_wh"),
                "journey_battery_energy_wh": ev_control.get("journey_battery_energy_wh"),
                "baseline_target_soc_pct": ev_control.get("baseline_target_soc_pct"),
                "baseline_target_energy_wh": ev_control.get("baseline_target_energy_wh"),
                "effective_baseline_target_soc_pct": ev_control.get(
                    "effective_baseline_target_soc_pct"
                ),
                "effective_baseline_target_energy_wh": ev_control.get(
                    "effective_baseline_target_energy_wh"
                ),
                "combined_target_battery_energy_wh": ev_control.get(
                    "combined_target_battery_energy_wh"
                ),
                "target_capacity_limited": ev_control.get("target_capacity_limited", False),
                "trip_energy_exceeds_capacity": ev_control.get(
                    "trip_energy_exceeds_capacity", False
                ),
                "baseline_recovered": ev_control.get("baseline_recovered", False),
                "baseline_session_progress_ac_wh": ev_control.get(
                    "baseline_session_progress_ac_wh"
                ),
                "baseline_remaining_charge_energy_wh": ev_control.get(
                    "baseline_remaining_charge_energy_wh"
                ),
                "planning_soc_pct": ev_control.get("planning_soc_pct"),
                "planning_soc_updated_at": ev_control.get("planning_soc_updated_at"),
                "planning_soc_age_seconds": ev_control.get("planning_soc_age_seconds"),
                "planning_battery_capacity_kwh": ev_control.get("planning_battery_capacity_kwh"),
                "energy_plan_created_at": ev_control.get("ev_energy_plan_created_at"),
                "energy_plan_trip_key": ev_control.get("ev_energy_plan_trip_key"),
                "goe_target_energy_wh": ev_control.get("goe_target_energy_wh"),
                "scheduled_current_a": ev_control.get("scheduled_current_a"),
                "charging_phases": ev_control.get("charging_phases"),
                "phase_mode": ev_control.get("phase_mode"),
                "deadline_feasible": ev_control.get("deadline_feasible"),
                "priority_override": ev_control.get("priority_override", False),
                "grid_limit_overridden": ev_control.get("grid_limit_overridden", False),
                "battery_priority_support": (
                    (data.get("control_status") or {})
                    .get("fronius", {})
                    .get("status")
                    == "trip_priority_support"
                ),
                "battery_priority_reason": (
                    (data.get("control_status") or {})
                    .get("fronius", {})
                    .get("reason")
                ),
                "global_optimizer_action": (
                    (data.get("control_status") or {}).get("fronius", {}).get("action")
                ),
                "global_optimizer_status": (
                    (data.get("control_status") or {}).get("fronius", {}).get("status")
                ),
                "deadline_status": (
                    "at_risk"
                    if ev_control.get("deadline_feasible") is False
                    else "feasible"
                    if ev_control.get("deadline_feasible") is True
                    else None
                ),
                "estimated_charge_hours": ev_control.get("estimated_charge_hours"),
                "grid_top_up_window_hours": ev_control.get("grid_top_up_window_hours"),
                "available_headroom_w": ev_control.get("available_headroom_w"),
                "available_current_a": ev_control.get("available_current_a"),
                "safe_current_limit_a": ev_control.get("safe_current_limit_a"),
                "safe_grid_import_limit_w": ev_control.get("safe_grid_import_limit_w"),
                "projected_non_ev_import_w": ev_control.get("projected_non_ev_import_w"),
                "configured_grid_limit_kw": ev_control.get("configured_grid_limit_kw"),
                "safety_margin_pct": ev_control.get("safety_margin_pct"),
                "default_fallback_blocked": ev_control.get("default_fallback_blocked", False),
                "goe_session_energy_wh": ev_control.get("goe_session_energy_wh"),
                "goe_energy_limit_wh": ev_control.get("goe_energy_limit_wh"),
                "goe_session_energy_age_seconds": ev_control.get(
                    "goe_session_energy_age_seconds"
                ),
                "goe_energy_limit_waiting": ev_control.get("goe_energy_limit_waiting", False),
                "goe_energy_limit_user_restricted": ev_control.get(
                    "goe_energy_limit_user_restricted", False
                ),
                "goe_energy_limit_reason": ev_control.get("goe_energy_limit_reason"),
                "operating_mode": data.get("mode"),
                "active_control_enabled": data.get("mode") == "active",
                "vehicle_connection_state_age_seconds": data.get(
                    "ev_connected_state_age_seconds"
                ),
                "draft_departure_at": draft.get("departure_at"),
                "draft_distance_km": draft.get("distance_km"),
                "draft_date_confirmed": bool(draft.get("date_confirmed")),
                "draft_time_confirmed": bool(draft.get("time_confirmed")),
                "draft_distance_confirmed": bool(draft.get("distance_confirmed")),
                "draft_ready": trip_draft_is_ready(self.coordinator.history),
                "mobility_source": ev_control.get("source") or (
                    "mobility_history" if mobility.get("status") == "learned" else None
                ),
                "mobility_learning_status": mobility.get("status"),
                "mobility_learning_reason": mobility.get("reason"),
                "departure_support": mobility.get(
                    "departure_support", ev_control.get("departure_support")
                ),
                "completed_trip_support": mobility.get(
                    "completed_trip_support", ev_control.get("completed_trip_support")
                ),
                "minimum_trip_support": mobility.get(
                    "minimum_support", ev_control.get("minimum_trip_support", 3)
                ),
                "connection_sample_count": mobility.get("connection_sample_count"),
                "departure_transition_count": mobility.get("departure_transition_count"),
                "departure_odometer_support_count": mobility.get(
                    "departure_odometer_support_count"
                ),
                "departures_without_odometer_count": mobility.get(
                    "departures_without_odometer_count"
                ),
                "reconnect_transition_count": mobility.get(
                    "reconnect_transition_count"
                ),
                "odometer_update_count": mobility.get(
                    "odometer_update_count"
                ),
                "pending_return_odometer_count": mobility.get(
                    "pending_return_odometer_count"
                ),
                "rejected_trip_distances_count": mobility.get(
                    "rejected_trip_distances_count"
                ),
                "matching_completed_trip_support": mobility.get(
                    "matching_completed_trip_support"
                ),
            }

        if role:
            diagnostic = data.get("role_diagnostics", {}).get(role, {})
            if key == "grid_power_w":
                return {
                    "source": data.get("grid_power_source"),
                    "data_status": data.get("grid_status"),
                    "calculation": (
                        "grid_import_power_w - grid_export_power_w"
                        if data.get("grid_power_source") == "separate_import_export_sensors"
                        else "legacy signed grid power sensor"
                    ),
                }
            if key in {"grid_import_power_w", "grid_export_power_w"}:
                if data.get("grid_power_source") == "legacy_signed_grid_sensor":
                    diagnostic = data.get("role_diagnostics", {}).get(ROLE_GRID_POWER, {})
                return {
                    "source_entity": diagnostic.get("entity_id"),
                    "data_status": diagnostic.get("status", "unmapped"),
                    "source_unit": diagnostic.get("unit"),
                    "source_age_seconds": diagnostic.get("age_seconds"),
                }
            if role == ROLE_HOUSE_LOAD_POWER:
                return {
                    "calculation": diagnostic.get("calculation"),
                    "calculation_inputs": diagnostic.get("inputs"),
                    "data_status": diagnostic.get("status", "waiting_for_inputs"),
                    "base_load_w": data.get("house_base_load_power_w"),
                }
            attributes = {
                "source_entity": diagnostic.get("entity_id"),
                "data_status": diagnostic.get("status", "unmapped"),
                "source_unit": diagnostic.get("unit"),
                "source_age_seconds": diagnostic.get("age_seconds"),
                "maximum_age_seconds": diagnostic.get("max_age_seconds"),
                "sign_convention": diagnostic.get("sign_convention"),
                "standby_state": diagnostic.get("standby_state"),
                "standby_power_mismatch_w": diagnostic.get(
                    "standby_power_mismatch_w"
                ),
                "standby_power_tolerance_w": diagnostic.get(
                    "standby_power_tolerance_w"
                ),
                "diagnostic_reason": diagnostic.get("reason"),
            }
            if role == ROLE_PV_POWER:
                attributes["measurement_semantics"] = (
                    "PV generator production only. For Fronius GEN24 use "
                    "SolarNet Power photovoltaics, not total inverter AC power."
                )
            return attributes

        if key == "pv_forecast_status":
            return {
                "source": data.get("pv_forecast_source"),
                "status": data.get("pv_forecast_status"),
                "attribution": data.get("pv_forecast_attribution"),
                "error": data.get("pv_forecast_error"),
                "weather_diagnostics": data.get("pv_forecast_weather_diagnostics", {}),
                "forecast_age_seconds": data.get("pv_forecast_age_seconds"),
                "forecast_points": data.get("pv_forecast_points"),
                "today_coverage_pct": data.get("pv_forecast_today_coverage_pct"),
                "tomorrow_coverage_pct": data.get("pv_forecast_tomorrow_coverage_pct"),
                "next_hour_coverage_pct": data.get("pv_forecast_next_hour_coverage_pct"),
                "confidence_band_available": data.get("pv_forecast_has_confidence_band"),
                "today_p10_kwh": data.get("pv_model_forecast_today_p10_kwh"),
                "today_p90_kwh": data.get("pv_model_forecast_today_p90_kwh"),
                "tomorrow_p10_kwh": data.get("pv_model_forecast_tomorrow_p10_kwh"),
                "tomorrow_p90_kwh": data.get("pv_model_forecast_tomorrow_p90_kwh"),
                "verified_snapshot_count": data.get("pv_forecast_verified_count"),
                "verification_metrics": data.get("pv_forecast_verification_metrics", []),
            }

        if key == "learning_status":
            return {
                "source": data.get("learning_source"),
                "confidence_pct": data.get("learning_confidence_pct"),
                "support_days": data.get("learning_support_days"),
                "valid_samples": data.get("learned_samples"),
                "profile_intervals": data.get("learning_history_intervals"),
                "history_span_days": data.get("learning_history_days"),
                "calendar_state": data.get("learning_calendar_state"),
                "calendar_status": data.get("learning_calendar_status"),
                "calendar_error": data.get("learning_calendar_error"),
                "next_hour_p10_w": data.get("learned_house_load_next_hour_p10_w"),
                "next_hour_p90_w": data.get("learned_house_load_next_hour_p90_w"),
                "base_load_72h_kwh": data.get("learned_house_load_next_72h_kwh"),
                "base_load_7d_kwh": data.get("learned_house_load_next_7d_kwh"),
                "method": "Calendar- and season-aware recency-weighted quarter-hour analogues",
                "history_retention_days": 730,
            }

        if key == "shadow_energy_plan_status":
            plan = data.get("shadow_energy_plan", {})
            return {
                "reason": data.get("shadow_energy_plan_reason"),
                "read_only": True,
                "time_horizon_hours": 24,
                "schedule_resolution_minutes": 15,
                "baseline_cost_eur": plan.get("baseline_energy_cost_eur"),
                "optimized_cost_eur": plan.get("optimized_total_cost_eur"),
                "estimated_savings_eur": plan.get("estimated_savings_eur"),
                "battery_charge_energy_kwh": plan.get("battery_charge_energy_kwh"),
                "battery_discharge_energy_kwh": plan.get("battery_discharge_energy_kwh"),
                "projected_peak_import_kw": plan.get("peak_grid_import_kw"),
                "grid_import_target_kw": plan.get("grid_import_target_kw"),
                "grid_limit_status": plan.get("grid_limit_status"),
                "grid_limit_exceedance_slots": plan.get("grid_limit_exceedance_slots"),
                "stress_grid_limit_exceedance_slots": plan.get(
                    "stress_grid_limit_exceedance_slots"
                ),
                "terminal_soc_pct": plan.get("battery_soc_end_pct"),
                "hourly_schedule": plan.get("hourly_schedule", []),
                "model_limitations": plan.get("model_limitations", []),
            }

        if key in {"current_quarter_import_kw", "projected_quarter_import_kw"}:
            return {
                "measurement_status": data.get("quarter_import_status"),
                "mean_so_far_kw": data.get("current_quarter_import_kw"),
                "projected_quarter_mean_kw": data.get("projected_quarter_import_kw"),
                "reference_limit_kw": data.get("grid_limit_kw"),
                "headroom_kw": data.get("quarter_import_headroom_kw"),
                "elapsed_seconds": data.get("quarter_import_elapsed_seconds"),
                "interval_elapsed_pct": data.get("quarter_import_elapsed_pct"),
                "sample_count": data.get("quarter_import_sample_count"),
                "last_sample_age_seconds": data.get("quarter_import_last_sample_age_seconds"),
                "maximum_sample_gap_seconds": data.get("quarter_import_max_sample_gap_seconds"),
                "measurement_scope": (
                    "HEMS time-weighted estimate; not an official DSO billing value."
                ),
            }

        if key == "monthly_peak_import_kw":
            return {
                "month": data.get("updated_at", "")[:7],
                "reference_limit_kw": data.get("grid_limit_kw"),
                "aggregation_method": "time_weighted_v1",
                "measurement_scope": (
                    "Verified, time-weighted HEMS intervals since this method was introduced; "
                    "not the DSO billing record."
                ),
            }

        if key == "data_quality_status":
            diagnostics = data.get("role_diagnostics", {})
            control_status = data.get("control_status") or {}
            fronius_control = control_status.get("fronius") or {}
            ev_control = control_status.get("ev") or {}
            reserve_forecast = (
                fronius_control
                if fronius_control.get("reserve_forecast_status") is not None
                else ev_control
            )
            return {
                "setup_status": data.get("setup_status"),
                "operating_mode": data.get("mode"),
                "global_optimizer_enabled": data.get("global_optimizer_enabled", False),
                "global_optimizer_status": (
                    (data.get("control_status") or {}).get("fronius", {}).get("status")
                ),
                "global_optimizer_action": (
                    (data.get("control_status") or {}).get("fronius", {}).get("action")
                ),
                "global_optimizer_reason": (
                    (data.get("control_status") or {}).get("fronius", {}).get("reason")
                ),
                "reserve_forecast": {
                    "status": reserve_forecast.get("reserve_forecast_status"),
                    "horizon_hours": reserve_forecast.get(
                        "reserve_forecast_horizon_hours"
                    ),
                    "valid_slots": reserve_forecast.get("reserve_forecast_valid_slots"),
                    "min_load_confidence_pct": reserve_forecast.get(
                        "reserve_forecast_min_load_confidence_pct"
                    ),
                    "reason": reserve_forecast.get("reserve_forecast_reason"),
                    "truncated_reason": reserve_forecast.get(
                        "reserve_forecast_truncated_reason"
                    ),
                    "deficit_kwh": reserve_forecast.get(
                        "reserve_forecast_deficit_kwh"
                    ),
                },
                "optimizer_status": data.get("optimizer_status"),
                "recommendation": data.get("shadow_recommendation"),
                "mapped_source_count": data.get("mapped_sensor_count"),
                "healthy_source_count": data.get("healthy_sensor_count"),
                "source_issue_count": data.get("sensor_issue_count"),
                "source_status": {
                    role_name: {
                        "entity_id": item.get("entity_id"),
                        "status": item.get("status"),
                        "state": item.get("state"),
                        "age_seconds": item.get("age_seconds"),
                        "max_age_seconds": item.get("max_age_seconds"),
                        "measurement_status": item.get("measurement_status"),
                        "effective_source": item.get("effective_source"),
                        "effective_value_w": item.get("effective_value_w"),
                        "standby_state": item.get("standby_state"),
                        "standby_power_mismatch_w": item.get(
                            "standby_power_mismatch_w"
                        ),
                        "standby_power_tolerance_w": item.get(
                            "standby_power_tolerance_w"
                        ),
                        "reason": item.get("reason"),
                    }
                    for role_name, item in diagnostics.items()
                },
                "automatic_control": data.get("control_status", {}),
                "goe_pv_telemetry": data.get("control_status", {}).get(
                    "goe_pv_telemetry", {}
                ),
                "fronius_reference": fronius_control.get(
                    "fronius_reference_diagnostics"
                ),
                "battery_discharge_policy": {
                    "status": fronius_control.get("status"),
                    "action": fronius_control.get("action"),
                    "limit_pct": fronius_control.get("limit_pct"),
                    "legacy_controller": fronius_control.get("legacy_controller"),
                    "previous_status": fronius_control.get("previous_status"),
                    "previous_limit_pct": fronius_control.get("previous_limit_pct"),
                    "peak_enter_threshold_kw": fronius_control.get(
                        "peak_enter_threshold_kw"
                    ),
                    "peak_release_threshold_kw": fronius_control.get(
                        "peak_release_threshold_kw"
                    ),
                    "reason": fronius_control.get("reason"),
                },
                "battery_power_resolution": {
                    "mode": data.get("battery_power_mode"),
                    "effective_power_w": data.get("battery_power_w"),
                    "standby_state": data.get("battery_standby"),
                    "standby_age_seconds": data.get("battery_standby_age_seconds"),
                },
                "last_updated": data.get("updated_at"),
            }

        return {}
