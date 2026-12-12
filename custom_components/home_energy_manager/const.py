"""Constants for the Home Energy Manager integration."""

from homeassistant.const import Platform

DOMAIN = "home_energy_manager"
NAME = "Home Energy Manager"
VERSION = "0.2.0"
PLATFORMS = (Platform.SENSOR, Platform.SELECT, Platform.BUTTON)

CONF_NAME = "name"
CONF_MODE = "mode"
CONF_GRID_POWER_SIGN = "grid_power_sign"
CONF_HOUSE_LOAD_POWER_SIGN = "house_load_power_sign"
CONF_HOUSE_LOAD_INCLUDES_EV = "house_load_includes_ev_charger"
CONF_GRID_LIMIT_KW = "grid_limit_kw"
CONF_SAFETY_MARGIN_PCT = "safety_margin_pct"
CONF_IMPORT_PRICE = "import_price_eur_kwh"
CONF_EXPORT_PRICE = "export_price_eur_kwh"
CONF_CAPACITY_PRICE = "capacity_price_eur_kw_month"
CONF_FORECAST_SOURCE = "pv_forecast_source"
CONF_GEOSPHERE_MODEL = "geosphere_model"
CONF_LATITUDE = "latitude"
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

MODE_MONITOR = "monitor"
MODE_SHADOW = "shadow"
MODES = (MODE_MONITOR, MODE_SHADOW)

FORECAST_SOURCE_AUTO = "auto"
FORECAST_SOURCE_HELIOS_ONLY = "helios_only"
FORECAST_SOURCE_GEOSPHERE_ONLY = "geosphere_only"
GEOSPHERE_MODEL_DETERMINISTIC = "nwp-v2-1h-1km"
GEOSPHERE_MODEL_ENSEMBLE_MEDIAN = "ensemble-v2-1h-1km"

GRID_SIGN_POSITIVE_IMPORT = "positive_import"
GRID_SIGN_NEGATIVE_IMPORT = "negative_import"
HOUSE_LOAD_SIGN_POSITIVE = "positive_consumption"
HOUSE_LOAD_SIGN_NEGATIVE = "negative_consumption"

ROLE_GRID_POWER = "grid_power"
ROLE_PV_POWER = "pv_power"
ROLE_PV_ENERGY_TOTAL = "pv_energy_total"
ROLE_HOUSE_LOAD_POWER = "house_load_power"
ROLE_BATTERY_SOC = "battery_soc"
ROLE_BATTERY_POWER = "battery_power"
ROLE_EV_SOC = "ev_soc"
ROLE_EV_CHARGING_POWER = "ev_charging_power"
ROLE_PV_FORECAST_TODAY = "pv_forecast_today"
ROLE_PV_FORECAST_TOMORROW = "pv_forecast_tomorrow"

ENTITY_ROLES = (
    ROLE_GRID_POWER, ROLE_PV_POWER, ROLE_PV_ENERGY_TOTAL, ROLE_HOUSE_LOAD_POWER,
    ROLE_BATTERY_SOC, ROLE_BATTERY_POWER, ROLE_EV_SOC, ROLE_EV_CHARGING_POWER,
    ROLE_PV_FORECAST_TODAY, ROLE_PV_FORECAST_TOMORROW,
)

DEFAULTS = {
    CONF_MODE: MODE_MONITOR,
    # Fronius Solar API: grid import is negative.
    CONF_GRID_POWER_SIGN: GRID_SIGN_NEGATIVE_IMPORT,
    # Fronius SolarNet Power load can be negative while the house consumes.
    CONF_HOUSE_LOAD_POWER_SIGN: HOUSE_LOAD_SIGN_NEGATIVE,
    CONF_HOUSE_LOAD_INCLUDES_EV: True,
    # Planning placeholder only; confirm the DSO-assigned connection capacity.
    CONF_GRID_LIMIT_KW: 10.0,
    CONF_SAFETY_MARGIN_PCT: 10.0,
    CONF_IMPORT_PRICE: 0.0,
    CONF_EXPORT_PRICE: 0.0,
    CONF_CAPACITY_PRICE: 0.0,
    CONF_FORECAST_SOURCE: FORECAST_SOURCE_AUTO,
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
}

MAX_STALE_POWER_SECONDS = 900
MAX_STALE_SOC_SECONDS = 86_400
MAX_STALE_ENERGY_SECONDS = 172_800
MAX_STALE_FORECAST_SECONDS = 21_600
UPDATE_INTERVAL_SECONDS = 15
LEARNING_SAMPLE_SECONDS = 300
HISTORY_RETENTION_DAYS = 45
MIN_QUARTER_HOUR_SAMPLES = 15
STORAGE_VERSION = 1
