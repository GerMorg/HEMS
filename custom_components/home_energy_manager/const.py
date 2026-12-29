"""Constants for the Home Energy Manager integration."""

from typing import Any

from homeassistant.const import Platform

DOMAIN = "home_energy_manager"
EV_SOC_PLANNING_MAX_AGE_SECONDS = 24 * 60 * 60

# ID.4 cloud telemetry is event-driven and may be delayed for hours. Keep the
# last valid snapshot for planning, while bounding how long it may be reused.
NAME = "Home Energy Manager"
VERSION = "0.9.10"
PLATFORMS = (
    Platform.SENSOR,
    Platform.SELECT,
    Platform.BUTTON,
    Platform.DATE,
    Platform.TIME,
    Platform.NUMBER,
)

CONF_NAME = "name"
CONF_MODE = "mode"
CONF_AUTO_DISCOVERY = "auto_discover_entities"
CONF_GRID_POWER_SIGN = "grid_power_sign"  # Legacy signed/net meter
CONF_GRID_IMPORT_POWER_SIGN = "grid_import_power_sign"
CONF_GRID_EXPORT_POWER_SIGN = "grid_export_power_sign"
CONF_HOUSE_LOAD_INCLUDES_EV = "house_load_includes_ev_charger"
CONF_BATTERY_POWER_SIGN = "battery_power_sign"
CONF_BATTERY_POWER_MAX_AGE_SECONDS = "battery_power_max_age_seconds"
CONF_BATTERY_STANDBY_ENTITY = "battery_standby_entity"
CONF_EV_CHARGING_POWER_SIGN = "ev_charging_power_sign"
CONF_POWER_SENSOR_MAX_AGE_SECONDS = "power_sensor_max_age_seconds"
CONF_SOC_SENSOR_MAX_AGE_SECONDS = "soc_sensor_max_age_seconds"
CONF_FORECAST_SENSOR_MAX_AGE_SECONDS = "forecast_sensor_max_age_seconds"
CONF_MAX_POWER_SANITY_KW = "max_power_sanity_kw"
CONF_GRID_LIMIT_KW = "grid_limit_kw"
CONF_SAFETY_MARGIN_PCT = "safety_margin_pct"
CONF_FORECAST_SOURCE = "pv_forecast_source"
CONF_GEOSPHERE_MODEL = "geosphere_model"
CONF_LATITUDE = "latitude"
CONF_AUSTRIAN_STATE = "austrian_state"
CONF_SPECIAL_DAY_CALENDAR = "special_day_calendar_entity"
CONF_LONGITUDE = "longitude"
CONF_PV_ARRAY_1_KWP = "pv_array_1_kwp"
CONF_PV_ARRAY_1_TILT = "pv_array_1_tilt_deg"
CONF_PV_ARRAY_1_AZIMUTH = "pv_array_1_azimuth_deg"
CONF_PV_ARRAY_2_KWP = "pv_array_2_kwp"
CONF_PV_ARRAY_2_TILT = "pv_array_2_tilt_deg"
CONF_PV_ARRAY_2_AZIMUTH = "pv_array_2_azimuth_deg"
CONF_PV_SYSTEM_LOSSES = "pv_system_losses_pct"
CONF_PV_TEMP_COEFFICIENT = "pv_temperature_coefficient_pct_per_c"
CONF_PV_INVERTER_MAX_AC = "pv_inverter_max_ac_kw"
CONF_PV_NOCT = "pv_noct_c"
CONF_PV_ALBEDO = "pv_ground_albedo"

CONF_SHADOW_ECONOMICS_ENABLED = "shadow_economics_enabled"
CONF_IMPORT_ENERGY_PRICE = "import_energy_price_eur_kwh"
CONF_EXPORT_COMPENSATION = "export_compensation_eur_kwh"
CONF_VARIABLE_GRID_FEE = "variable_grid_fee_eur_kwh"
CONF_BATTERY_CAPACITY = "battery_capacity_kwh"
CONF_BATTERY_MAX_CHARGE = "battery_max_charge_kw"
CONF_BATTERY_MAX_DISCHARGE = "battery_max_discharge_kw"
CONF_BATTERY_RESERVE_SOC = "battery_reserve_soc_pct"
CONF_BATTERY_ROUND_TRIP_EFFICIENCY = "battery_round_trip_efficiency_pct"
CONF_BATTERY_WEAR_COST = "battery_wear_cost_eur_kwh"
CONF_GLOBAL_OPTIMIZER_ENABLED = "global_optimizer_enabled"

# Optional, explicitly enabled actuator mappings. These map existing native
# Fronius/go-e entities; HEMS does not implement a second device protocol.
CONF_AUTOMATIC_CONTROL_ENABLED = "automatic_control_enabled"  # Legacy migration only
CONF_EV_CONNECTED_ENTITY = "ev_connected_entity"
CONF_EV_ODOMETER_ENTITY = "ev_odometer_entity"
CONF_EV_PLANNING_SOC_ENTITY = "ev_planning_soc_entity"
CONF_EV_BATTERY_CAPACITY_KWH = "ev_battery_capacity_kwh"
CONF_EV_BASELINE_SOC_PCT = "ev_baseline_soc_pct"
CONF_GOE_PV_SURPLUS_SWITCH_ENTITY = "goe_pv_surplus_switch_entity"
CONF_GOE_CHARGE_PAUSE_SWITCH_ENTITY = "goe_charge_pause_switch_entity"
CONF_GOE_LOGIC_MODE_ENTITY = "goe_logic_mode_entity"
CONF_GOE_PHASE_MODE_ENTITY = "goe_phase_mode_entity"
CONF_GOE_ENERGY_TARGET_ENTITY = "goe_energy_target_entity"
CONF_GOE_STOP_TIME_ENTITY = "goe_stop_time_entity"
CONF_GOE_CURRENT_LIMIT_ENTITY = "goe_current_limit_entity"
CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY = "fronius_discharge_limit_entity"
CONF_FRONIUS_DISCHARGE_LIMIT_SWITCH_ENTITY = "fronius_discharge_limit_switch_entity"
CONF_FRONIUS_CHARGE_LIMIT_ENTITY = "fronius_charge_limit_entity"
CONF_FRONIUS_CHARGE_LIMIT_SWITCH_ENTITY = "fronius_charge_limit_switch_entity"
CONF_FRONIUS_GRID_CHARGING_SWITCH_ENTITY = "fronius_grid_charging_switch_entity"
CONF_EV_CONSUMPTION_KWH_PER_100KM = "ev_consumption_kwh_per_100km"
CONF_EV_TARGET_SOC_BUFFER_PCT = "ev_target_soc_buffer_pct"
CONF_EV_MAX_CHARGING_CURRENT_A = "ev_max_charging_current_a"
CONF_EV_CHARGING_PHASES = "ev_charging_phases"
CONF_EV_SCHEDULE_LEAD_HOURS = "ev_schedule_lead_hours"
CONF_EV_CHARGING_EFFICIENCY_PCT = "ev_charging_efficiency_pct"
CONF_BATTERY_PROTECT_SOC_PCT = "battery_protect_soc_pct"
CONF_BATTERY_SAVER_DISCHARGE_PCT = "battery_saver_discharge_pct"

CONTROL_ENTITY_KEYS = (
    CONF_EV_CONNECTED_ENTITY,
    CONF_EV_ODOMETER_ENTITY,
    CONF_EV_PLANNING_SOC_ENTITY,
    CONF_GOE_PV_SURPLUS_SWITCH_ENTITY,
    CONF_GOE_CHARGE_PAUSE_SWITCH_ENTITY,
    CONF_GOE_LOGIC_MODE_ENTITY,
    CONF_GOE_PHASE_MODE_ENTITY,
    CONF_GOE_ENERGY_TARGET_ENTITY,
    CONF_GOE_STOP_TIME_ENTITY,
    CONF_GOE_CURRENT_LIMIT_ENTITY,
    CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY,
    CONF_FRONIUS_DISCHARGE_LIMIT_SWITCH_ENTITY,
    CONF_FRONIUS_CHARGE_LIMIT_ENTITY,
    CONF_FRONIUS_CHARGE_LIMIT_SWITCH_ENTITY,
    CONF_FRONIUS_GRID_CHARGING_SWITCH_ENTITY,
)

SERVICE_PLAN_TRIP = "plan_trip"
SERVICE_CLEAR_TRIP = "clear_trip_plan"

MAX_STALE_POWER_SECONDS = 900
BATTERY_STANDBY_MAX_AGE_SECONDS = 60

MODE_MONITOR = "monitor"
MODE_SHADOW = "shadow"
MODE_ACTIVE = "active"
MODES = (MODE_MONITOR, MODE_SHADOW, MODE_ACTIVE)


def migrate_operating_mode_options(options: dict[str, Any]) -> dict[str, Any]:
    """Migrate the former separate control toggle into the single mode setting."""
    migrated = dict(options)
    legacy_enabled = migrated.pop(CONF_AUTOMATIC_CONTROL_ENABLED, False)
    if isinstance(legacy_enabled, str):
        legacy_enabled = legacy_enabled.strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    if legacy_enabled:
        migrated[CONF_MODE] = MODE_ACTIVE
    if migrated.get(CONF_MODE) not in MODES:
        migrated[CONF_MODE] = MODE_MONITOR
    return migrated

FORECAST_SOURCE_AUTO = "auto"
FORECAST_SOURCE_HELIOS_ONLY = "helios_only"
FORECAST_SOURCE_GEOSPHERE_ONLY = "geosphere_only"
GEOSPHERE_MODEL_DETERMINISTIC = "nwp-v2-1h-1km"
GEOSPHERE_MODEL_ENSEMBLE_MEDIAN = "ensemble-v2-1h-1km"

GRID_SIGN_POSITIVE_IMPORT = "positive_import"
GRID_SIGN_NEGATIVE_IMPORT = "negative_import"
GRID_SIGN_POSITIVE_FLOW = "positive_flow"
GRID_SIGN_NEGATIVE_FLOW = "negative_flow"
HOUSE_LOAD_SIGN_POSITIVE = "positive_consumption"
HOUSE_LOAD_SIGN_NEGATIVE = "negative_consumption"
BATTERY_SIGN_POSITIVE_CHARGING = "positive_charging"
BATTERY_SIGN_NEGATIVE_CHARGING = "negative_charging"

ROLE_GRID_POWER = "grid_power"  # Legacy signed/net grid sensor
ROLE_GRID_IMPORT_POWER = "grid_import_power"
ROLE_GRID_EXPORT_POWER = "grid_export_power"
ROLE_PV_POWER = "pv_power"  # PV generator production only; not total inverter AC output
ROLE_PV_ENERGY_TOTAL = "pv_energy_total"
ROLE_HOUSE_LOAD_POWER = "house_load_power"  # Derived; no source entity is required
ROLE_BATTERY_SOC = "battery_soc"
ROLE_BATTERY_POWER = "battery_power"
ROLE_EV_CHARGING_POWER = "ev_charging_power"
ROLE_PV_FORECAST_TODAY = "pv_forecast_today"
ROLE_PV_FORECAST_TOMORROW = "pv_forecast_tomorrow"

# House load is derived from inverter generation and the grid flows. The mapped
# house_load_power_entity from older releases is deliberately no longer required.
ENTITY_ROLES = (
    ROLE_GRID_POWER,
    ROLE_GRID_IMPORT_POWER,
    ROLE_GRID_EXPORT_POWER,
    ROLE_PV_POWER,
    ROLE_PV_ENERGY_TOTAL,
    ROLE_BATTERY_SOC,
    ROLE_BATTERY_POWER,
    ROLE_EV_CHARGING_POWER,
    ROLE_PV_FORECAST_TODAY,
    ROLE_PV_FORECAST_TOMORROW,
)

DEFAULTS = {
    CONF_MODE: MODE_MONITOR,
    CONF_AUTO_DISCOVERY: False,
    # Legacy signed meter: Fronius smart meter commonly reports import negative.
    CONF_GRID_POWER_SIGN: GRID_SIGN_NEGATIVE_IMPORT,
    CONF_GRID_IMPORT_POWER_SIGN: GRID_SIGN_POSITIVE_IMPORT,
    CONF_GRID_EXPORT_POWER_SIGN: GRID_SIGN_POSITIVE_FLOW,
    CONF_HOUSE_LOAD_INCLUDES_EV: False,
    CONF_BATTERY_POWER_SIGN: BATTERY_SIGN_POSITIVE_CHARGING,
    # Battery telemetry often updates less frequently than grid/PV power.
    CONF_BATTERY_POWER_MAX_AGE_SECONDS: MAX_STALE_POWER_SECONDS,
    CONF_BATTERY_STANDBY_ENTITY: None,
    CONF_EV_CHARGING_POWER_SIGN: HOUSE_LOAD_SIGN_POSITIVE,
    CONF_POWER_SENSOR_MAX_AGE_SECONDS: 120,
    CONF_SOC_SENSOR_MAX_AGE_SECONDS: 86_400,
    CONF_FORECAST_SENSOR_MAX_AGE_SECONDS: 21_600,
    CONF_MAX_POWER_SANITY_KW: 100.0,
    CONF_GRID_LIMIT_KW: 10.0,
    CONF_SAFETY_MARGIN_PCT: 10.0,
    CONF_FORECAST_SOURCE: FORECAST_SOURCE_AUTO,
    CONF_AUSTRIAN_STATE: "niederoesterreich",
    CONF_SPECIAL_DAY_CALENDAR: None,
    CONF_GEOSPHERE_MODEL: GEOSPHERE_MODEL_ENSEMBLE_MEDIAN,
    CONF_PV_ARRAY_1_KWP: 0.0,
    CONF_PV_ARRAY_1_TILT: 30.0,
    CONF_PV_ARRAY_1_AZIMUTH: 180.0,
    CONF_PV_ARRAY_2_KWP: 0.0,
    CONF_PV_ARRAY_2_TILT: 30.0,
    CONF_PV_ARRAY_2_AZIMUTH: 180.0,
    CONF_PV_SYSTEM_LOSSES: 14.0,
    CONF_PV_TEMP_COEFFICIENT: -0.35,
    CONF_PV_INVERTER_MAX_AC: 0.0,
    CONF_PV_NOCT: 45.0,
    CONF_PV_ALBEDO: 0.20,
    # Economic planning is opt-in. Prices and battery limits must be confirmed
    # for the actual tariff and installed battery before the schedule is useful.
    CONF_SHADOW_ECONOMICS_ENABLED: False,
    CONF_GLOBAL_OPTIMIZER_ENABLED: False,
    CONF_IMPORT_ENERGY_PRICE: 0.0,
    CONF_EXPORT_COMPENSATION: 0.0,
    CONF_VARIABLE_GRID_FEE: 0.0,
    CONF_BATTERY_CAPACITY: 0.0,
    CONF_BATTERY_MAX_CHARGE: 0.0,
    CONF_BATTERY_MAX_DISCHARGE: 0.0,
    CONF_BATTERY_RESERVE_SOC: 20.0,
    CONF_BATTERY_ROUND_TRIP_EFFICIENCY: 90.0,
    CONF_BATTERY_WEAR_COST: 0.05,
    # The usable ID.4 battery capacity is deliberately unset until the exact variant is confirmed.
    CONF_EV_ODOMETER_ENTITY: None,
    CONF_EV_PLANNING_SOC_ENTITY: None,
    CONF_FRONIUS_CHARGE_LIMIT_ENTITY: None,
    CONF_FRONIUS_CHARGE_LIMIT_SWITCH_ENTITY: None,
    CONF_FRONIUS_GRID_CHARGING_SWITCH_ENTITY: None,
    CONF_EV_BATTERY_CAPACITY_KWH: 0.0,
    # Maintain a modest minimum ID.4 charge level independently of trip demand.
    CONF_EV_BASELINE_SOC_PCT: 40.0,
    CONF_GOE_PHASE_MODE_ENTITY: None,
    CONF_EV_CONSUMPTION_KWH_PER_100KM: 20.0,
    CONF_EV_TARGET_SOC_BUFFER_PCT: 5.0,
    CONF_EV_MAX_CHARGING_CURRENT_A: 16,
    CONF_EV_CHARGING_PHASES: 3,
    CONF_EV_SCHEDULE_LEAD_HOURS: 6,
    CONF_EV_CHARGING_EFFICIENCY_PCT: 90.0,
    # ID.4 SoC is planning-only: it seeds a persistent trip energy estimate and is
    # never used as feedback during a live charging session.
    CONF_BATTERY_PROTECT_SOC_PCT: 55.0,
    CONF_BATTERY_SAVER_DISCHARGE_PCT: 25.0,
}

MAX_STALE_SOC_SECONDS = 86_400
MAX_STALE_ENERGY_SECONDS = 172_800
MAX_STALE_FORECAST_SECONDS = 21_600
UPDATE_INTERVAL_SECONDS = 15
LEARNING_SAMPLE_SECONDS = 300
HISTORY_RETENTION_DAYS = 45
PROFILE_RETENTION_DAYS = 730
MIN_QUARTER_HOUR_SAMPLES = 15
STORAGE_VERSION = 1
