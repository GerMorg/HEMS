"""Constants for the Home Energy Manager integration."""

from homeassistant.const import Platform

DOMAIN = "home_energy_manager"
NAME = "Home Energy Manager"
VERSION = "0.1.0"

PLATFORMS = (Platform.SENSOR, Platform.SELECT, Platform.BUTTON)

CONF_NAME = "name"
CONF_MODE = "mode"
CONF_GRID_POWER_SIGN = "grid_power_sign"
CONF_GRID_LIMIT_KW = "grid_limit_kw"
CONF_SAFETY_MARGIN_PCT = "safety_margin_pct"
CONF_IMPORT_PRICE = "import_price_eur_kwh"
CONF_EXPORT_PRICE = "export_price_eur_kwh"
CONF_CAPACITY_PRICE = "capacity_price_eur_kw_month"

MODE_MONITOR = "monitor"
MODE_SHADOW = "shadow"
MODES = (MODE_MONITOR, MODE_SHADOW)

GRID_SIGN_POSITIVE_IMPORT = "positive_import"
GRID_SIGN_NEGATIVE_IMPORT = "negative_import"

ROLE_GRID_POWER = "grid_power"
ROLE_PV_POWER = "pv_power"
ROLE_HOUSE_LOAD_POWER = "house_load_power"
ROLE_BATTERY_SOC = "battery_soc"
ROLE_BATTERY_POWER = "battery_power"
ROLE_EV_SOC = "ev_soc"
ROLE_EV_CHARGING_POWER = "ev_charging_power"
ROLE_PV_FORECAST_TODAY = "pv_forecast_today"
ROLE_PV_FORECAST_TOMORROW = "pv_forecast_tomorrow"

ENTITY_ROLES = (
    ROLE_GRID_POWER,
    ROLE_PV_POWER,
    ROLE_HOUSE_LOAD_POWER,
    ROLE_BATTERY_SOC,
    ROLE_BATTERY_POWER,
    ROLE_EV_SOC,
    ROLE_EV_CHARGING_POWER,
    ROLE_PV_FORECAST_TODAY,
    ROLE_PV_FORECAST_TOMORROW,
)

POWER_ROLES = {
    ROLE_GRID_POWER,
    ROLE_PV_POWER,
    ROLE_HOUSE_LOAD_POWER,
    ROLE_BATTERY_POWER,
    ROLE_EV_CHARGING_POWER,
}

DEFAULTS = {
    CONF_MODE: MODE_MONITOR,
    CONF_GRID_POWER_SIGN: GRID_SIGN_POSITIVE_IMPORT,
    # Initial planning reference only; confirm against the DSO's actual assignment.
    CONF_GRID_LIMIT_KW: 10.0,
    CONF_SAFETY_MARGIN_PCT: 10.0,
    CONF_IMPORT_PRICE: 0.0,
    CONF_EXPORT_PRICE: 0.0,
    CONF_CAPACITY_PRICE: 0.0,
}

UPDATE_INTERVAL_SECONDS = 15
LEARNING_SAMPLE_SECONDS = 300
HISTORY_RETENTION_DAYS = 45
MIN_QUARTER_HOUR_SAMPLES = 15
STORAGE_VERSION = 1
