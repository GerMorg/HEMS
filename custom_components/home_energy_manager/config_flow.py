"""UI setup and options flow for HEMS."""

from __future__ import annotations

import logging
from math import isfinite
from typing import Any

try:
    import probatio
except ImportError:  # Home Assistant before 2026.10 uses voluptuous.Schema
    import voluptuous as probatio

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    BATTERY_SIGN_NEGATIVE_CHARGING,
    BATTERY_SIGN_POSITIVE_CHARGING,
    CONF_AUSTRIAN_STATE,
    CONF_AUTO_DISCOVERY,
    CONF_AUTOMATIC_CONTROL_ENABLED,
    CONF_BATTERY_CAPACITY,
    CONF_BATTERY_MAX_CHARGE,
    CONF_BATTERY_MAX_DISCHARGE,
    CONF_BATTERY_POWER_MAX_AGE_SECONDS,
    CONF_BATTERY_POWER_SIGN,
    CONF_BATTERY_PROTECT_SOC_PCT,
    CONF_BATTERY_RESERVE_SOC,
    CONF_BATTERY_ROUND_TRIP_EFFICIENCY,
    CONF_BATTERY_SAVER_DISCHARGE_PCT,
    CONF_BATTERY_STANDBY_ENTITY,
    CONF_BATTERY_WEAR_COST,
    CONF_EV_BATTERY_CAPACITY_KWH,
    CONF_EV_CHARGING_EFFICIENCY_PCT,
    CONF_EV_CHARGING_PHASES,
    CONF_EV_CHARGING_POWER_SIGN,
    CONF_EV_CONNECTED_ENTITY,
    CONF_EV_CONSUMPTION_KWH_PER_100KM,
    CONF_EV_MAX_CHARGING_CURRENT_A,
    CONF_EV_ODOMETER_ENTITY,
    CONF_EV_PLANNING_SOC_ENTITY,
    CONF_EV_SCHEDULE_LEAD_HOURS,
    CONF_EV_TARGET_SOC_BUFFER_PCT,
    CONF_EXPORT_COMPENSATION,
    CONF_FORECAST_SENSOR_MAX_AGE_SECONDS,
    CONF_FORECAST_SOURCE,
    CONF_FRONIUS_CHARGE_LIMIT_ENTITY,
    CONF_FRONIUS_CHARGE_LIMIT_SWITCH_ENTITY,
    CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY,
    CONF_FRONIUS_DISCHARGE_LIMIT_SWITCH_ENTITY,
    CONF_FRONIUS_GRID_CHARGING_SWITCH_ENTITY,
    CONF_GEOSPHERE_MODEL,
    CONF_GLOBAL_OPTIMIZER_ENABLED,
    CONF_GLOBAL_OPTIMIZER_TARGET_SOC,
    CONF_GOE_CHARGE_PAUSE_SWITCH_ENTITY,
    CONF_GOE_CURRENT_LIMIT_ENTITY,
    CONF_GOE_ENERGY_TARGET_ENTITY,
    CONF_GOE_LOGIC_MODE_ENTITY,
    CONF_GOE_PHASE_MODE_ENTITY,
    CONF_GOE_PV_SURPLUS_SWITCH_ENTITY,
    CONF_GOE_STOP_TIME_ENTITY,
    CONF_GRID_EXPORT_POWER_SIGN,
    CONF_GRID_IMPORT_POWER_SIGN,
    CONF_GRID_LIMIT_KW,
    CONF_GRID_POWER_SIGN,
    CONF_HOUSE_LOAD_INCLUDES_EV,
    CONF_IMPORT_ENERGY_PRICE,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_MAX_POWER_SANITY_KW,
    CONF_MODE,
    CONF_NAME,
    CONF_POWER_SENSOR_MAX_AGE_SECONDS,
    CONF_PV_ALBEDO,
    CONF_PV_ARRAY_1_AZIMUTH,
    CONF_PV_ARRAY_1_KWP,
    CONF_PV_ARRAY_1_TILT,
    CONF_PV_ARRAY_2_AZIMUTH,
    CONF_PV_ARRAY_2_KWP,
    CONF_PV_ARRAY_2_TILT,
    CONF_PV_INVERTER_MAX_AC,
    CONF_PV_NOCT,
    CONF_PV_SYSTEM_LOSSES,
    CONF_PV_TEMP_COEFFICIENT,
    CONF_SAFETY_MARGIN_PCT,
    CONF_SHADOW_ECONOMICS_ENABLED,
    CONF_SOC_SENSOR_MAX_AGE_SECONDS,
    CONF_SPECIAL_DAY_CALENDAR,
    CONF_VARIABLE_GRID_FEE,
    CONTROL_ENTITY_KEYS,
    DEFAULTS,
    DOMAIN,
    ENTITY_ROLES,
    FORECAST_SOURCE_AUTO,
    FORECAST_SOURCE_GEOSPHERE_ONLY,
    FORECAST_SOURCE_HELIOS_ONLY,
    GEOSPHERE_MODEL_DETERMINISTIC,
    GEOSPHERE_MODEL_ENSEMBLE_MEDIAN,
    GRID_SIGN_NEGATIVE_FLOW,
    GRID_SIGN_NEGATIVE_IMPORT,
    GRID_SIGN_POSITIVE_FLOW,
    GRID_SIGN_POSITIVE_IMPORT,
    HOUSE_LOAD_SIGN_NEGATIVE,
    HOUSE_LOAD_SIGN_POSITIVE,
    MODE_ACTIVE,
    MODE_MONITOR,
    MODE_SHADOW,
    ROLE_BATTERY_POWER,
    ROLE_EV_CHARGING_POWER,
    ROLE_GRID_EXPORT_POWER,
    ROLE_GRID_IMPORT_POWER,
    ROLE_GRID_POWER,
    migrate_operating_mode_options,
)
from .discovery import discover_battery_standby_entity, discover_entities
from .hem_core.calendar_features import AUSTRIAN_STATES
from .installation import get_installation_status, installation_summary

_LOGGER = logging.getLogger(__name__)


def _entity_option_label(hass, entity_id: str) -> str:
    """Return a readable entity name together with its exact entity_id."""
    state = hass.states.get(entity_id)
    friendly_name = (
        state.attributes.get("friendly_name") if state is not None else None
    )
    if (
        isinstance(friendly_name, str)
        and friendly_name.strip()
        and friendly_name != entity_id
    ):
        return f"{friendly_name.strip()} ({entity_id})"
    return entity_id


def normalise_options(options: dict[str, Any]) -> dict[str, Any]:
    """Return a serialisable, range-checked options dictionary for the entry."""
    entity_keys = {f"{role}_entity" for role in ENTITY_ROLES} | {
        CONF_SPECIAL_DAY_CALENDAR,
        CONF_BATTERY_STANDBY_ENTITY,
    } | set(CONTROL_ENTITY_KEYS)
    # PV coordinates are optional persisted values: before the forecast step,
    # keep them absent so the form can fall back to Home Assistant's location.
    allowed_keys = set(DEFAULTS) | entity_keys | {CONF_LATITUDE, CONF_LONGITUDE}
    migrated_options = migrate_operating_mode_options(options)
    cleaned = {
        key: value for key, value in migrated_options.items() if key in allowed_keys
    }
    cleaned = {**DEFAULTS, **cleaned}
    cleaned.pop(CONF_AUTOMATIC_CONTROL_ENABLED, None)

    numeric_specs = {
        CONF_GRID_LIMIT_KW: (1, 100, False),
        CONF_SAFETY_MARGIN_PCT: (0, 50, False),
        CONF_IMPORT_ENERGY_PRICE: (0, 2, False),
        CONF_EXPORT_COMPENSATION: (0, 2, False),
        CONF_VARIABLE_GRID_FEE: (0, 1, False),
        CONF_BATTERY_CAPACITY: (0, 100, False),
        CONF_BATTERY_MAX_CHARGE: (0, 50, False),
        CONF_BATTERY_MAX_DISCHARGE: (0, 50, False),
        CONF_BATTERY_RESERVE_SOC: (0, 80, False),
        CONF_BATTERY_ROUND_TRIP_EFFICIENCY: (60, 100, False),
        CONF_BATTERY_WEAR_COST: (0.001, 1, False),
        CONF_GLOBAL_OPTIMIZER_TARGET_SOC: (20, 95, False),
        CONF_EV_BATTERY_CAPACITY_KWH: (0, 120, False),
        CONF_EV_CONSUMPTION_KWH_PER_100KM: (10, 40, False),
        CONF_EV_TARGET_SOC_BUFFER_PCT: (0, 20, False),
        CONF_EV_MAX_CHARGING_CURRENT_A: (6, 32, True),
        CONF_EV_CHARGING_PHASES: (1, 3, True),
        CONF_EV_SCHEDULE_LEAD_HOURS: (1, 12, True),
        CONF_EV_CHARGING_EFFICIENCY_PCT: (80, 100, False),
        CONF_BATTERY_PROTECT_SOC_PCT: (20, 90, False),
        CONF_BATTERY_SAVER_DISCHARGE_PCT: (0, 100, True),
        CONF_POWER_SENSOR_MAX_AGE_SECONDS: (15, 3600, True),
        CONF_BATTERY_POWER_MAX_AGE_SECONDS: (15, 3600, True),
        CONF_SOC_SENSOR_MAX_AGE_SECONDS: (60, 86400, True),
        CONF_FORECAST_SENSOR_MAX_AGE_SECONDS: (60, 86400, True),
        CONF_MAX_POWER_SANITY_KW: (5, 500, False),
        CONF_PV_ARRAY_1_KWP: (0, 100, False),
        CONF_PV_ARRAY_1_TILT: (0, 90, True),
        CONF_PV_ARRAY_1_AZIMUTH: (0, 359, True),
        CONF_PV_ARRAY_2_KWP: (0, 100, False),
        CONF_PV_ARRAY_2_TILT: (0, 90, True),
        CONF_PV_ARRAY_2_AZIMUTH: (0, 359, True),
        CONF_PV_SYSTEM_LOSSES: (0, 40, False),
        CONF_PV_TEMP_COEFFICIENT: (-1, 0, False),
        CONF_PV_INVERTER_MAX_AC: (0, 100, False),
        CONF_PV_NOCT: (25, 65, False),
        CONF_PV_ALBEDO: (0, 0.9, False),
    }
    for key, (lower, upper, integer) in numeric_specs.items():
        default = DEFAULTS.get(key, 0.0)
        try:
            value = float(cleaned.get(key, default))
        except (TypeError, ValueError, OverflowError):
            value = float(default)
        if not isfinite(value):
            value = float(default)
        value = min(float(upper), max(float(lower), value))
        cleaned[key] = int(value) if integer else value

    # Unlike normal numeric options, coordinates must not be manufactured
    # when absent: the forecast form then uses the HA home location. Once a user
    # enters them, retain their exact valid decimal values across the final save.
    for key, lower, upper in (
        (CONF_LATITUDE, -90.0, 90.0),
        (CONF_LONGITUDE, -180.0, 180.0),
    ):
        if key not in cleaned:
            continue
        try:
            coordinate = float(cleaned[key])
        except (TypeError, ValueError, OverflowError):
            cleaned.pop(key)
            continue
        if not isfinite(coordinate) or not lower <= coordinate <= upper:
            cleaned.pop(key)
            continue
        cleaned[key] = coordinate

    for key in (
        CONF_AUTO_DISCOVERY,
        CONF_HOUSE_LOAD_INCLUDES_EV,
        CONF_SHADOW_ECONOMICS_ENABLED,
        CONF_GLOBAL_OPTIMIZER_ENABLED,
    ):
        value = cleaned.get(key, DEFAULTS[key])
        if isinstance(value, str):
            cleaned[key] = value.strip().lower() in {"1", "true", "yes", "on"}
        else:
            cleaned[key] = bool(value)

    allowed_values = {
        CONF_MODE: {MODE_MONITOR, MODE_SHADOW, MODE_ACTIVE},
        CONF_AUSTRIAN_STATE: {"unknown", *AUSTRIAN_STATES},
        CONF_FORECAST_SOURCE: {
            FORECAST_SOURCE_AUTO,
            FORECAST_SOURCE_HELIOS_ONLY,
            FORECAST_SOURCE_GEOSPHERE_ONLY,
        },
        CONF_GEOSPHERE_MODEL: {
            GEOSPHERE_MODEL_DETERMINISTIC,
            GEOSPHERE_MODEL_ENSEMBLE_MEDIAN,
        },
        CONF_GRID_IMPORT_POWER_SIGN: {
            GRID_SIGN_POSITIVE_IMPORT,
            GRID_SIGN_NEGATIVE_IMPORT,
        },
        CONF_GRID_EXPORT_POWER_SIGN: {
            GRID_SIGN_POSITIVE_FLOW,
            GRID_SIGN_NEGATIVE_FLOW,
        },
        CONF_GRID_POWER_SIGN: {
            GRID_SIGN_NEGATIVE_IMPORT,
            GRID_SIGN_POSITIVE_IMPORT,
        },
        CONF_BATTERY_POWER_SIGN: {
            BATTERY_SIGN_POSITIVE_CHARGING,
            BATTERY_SIGN_NEGATIVE_CHARGING,
        },
        CONF_EV_CHARGING_POWER_SIGN: {
            HOUSE_LOAD_SIGN_POSITIVE,
            HOUSE_LOAD_SIGN_NEGATIVE,
        },
    }
    for key, values in allowed_values.items():
        if cleaned.get(key) not in values:
            cleaned[key] = (
                "unknown" if key == CONF_AUSTRIAN_STATE else DEFAULTS[key]
            )
    for key in entity_keys:
        entity_id = cleaned.get(key)
        cleaned[key] = (
            entity_id.strip() if isinstance(entity_id, str) and entity_id.strip() else None
        )
    if cleaned[CONF_EV_CHARGING_PHASES] not in {1, 3}:
        cleaned[CONF_EV_CHARGING_PHASES] = DEFAULTS[CONF_EV_CHARGING_PHASES]

    # Dedicated import/export channels supersede the legacy signed meter.
    if cleaned.get(f"{ROLE_GRID_IMPORT_POWER}_entity") or cleaned.get(
        f"{ROLE_GRID_EXPORT_POWER}_entity"
    ):
        cleaned[f"{ROLE_GRID_POWER}_entity"] = None

    # Retired source mapping and currently unused price settings are dropped.
    return cleaned


class HEMSConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle the one-time setup of Home Energy Manager."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Create an integration entry with a short first-run form."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            name = user_input.get(CONF_NAME, "Home Energy Manager").strip()
            title = name or "Home Energy Manager"
            return self.async_create_entry(
                title=title,
                data={CONF_NAME: title},
                options=dict(DEFAULTS),
            )
        schema = probatio.Schema(
            {probatio.Optional(CONF_NAME, default="Home Energy Manager"): str}
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> HEMSOptionsFlow:
        """Return the post-setup options flow."""
        return HEMSOptionsFlow()


class HEMSOptionsFlow(config_entries.OptionsFlowWithReload):
    """Configure detected adapters, sensor mappings, economics and forecast models."""

    def __init__(self) -> None:
        self._options: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Start the guided setup."""
        self._options = normalise_options(dict(self.config_entry.options))
        return await self.async_step_install()

    async def async_step_install(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Show which existing integrations are available and how to add optional tools."""
        if user_input is not None:
            return await self.async_step_entities()
        status = get_installation_status(self.hass)
        language = self.hass.config.language or "en"
        german = language.lower().startswith("de")
        return self.async_show_form(
            step_id="install",
            data_schema=probatio.Schema({}),
            description_placeholders={
                "installation_summary": installation_summary(status, language),
                "hacs_status": (
                    "installiert" if status["hacs"]["installed"] else "nicht erkannt"
                )
                if german
                else ("installed" if status["hacs"]["installed"] else "not detected"),
                "helios_energy_sensor_status": (
                    "gefunden"
                    if status["helios_forecast"]["pv_energy_sensor_detected"]
                    else "nicht gefunden"
                )
                if german
                else (
                    "found"
                    if status["helios_forecast"]["pv_energy_sensor_detected"]
                    else "not found"
                ),
            },
        )

    async def async_step_entities(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Configure explicit entity mappings and opt-in best-effort discovery."""
        if user_input is not None:
            previous_roles = self._mapped_roles()
            legacy_selector_hidden = (
                ROLE_GRID_IMPORT_POWER in previous_roles
                or ROLE_GRID_EXPORT_POWER in previous_roles
            )
            self._options[CONF_AUTO_DISCOVERY] = bool(
                user_input.get(CONF_AUTO_DISCOVERY, False)
            )
            # An omitted optional selector means it is blank. Preserve the legacy
            # mapping only when that selector was hidden on the submitted form.
            for role in ENTITY_ROLES:
                if role == ROLE_GRID_POWER and legacy_selector_hidden:
                    continue
                self._options[f"{role}_entity"] = (
                    user_input.get(f"{role}_entity") or None
                )
            self._options[CONF_BATTERY_STANDBY_ENTITY] = (
                user_input.get(CONF_BATTERY_STANDBY_ENTITY) or None
            )
            mapped_separate = bool(
                self._options.get(f"{ROLE_GRID_IMPORT_POWER}_entity")
                or self._options.get(f"{ROLE_GRID_EXPORT_POWER}_entity")
            )
            if mapped_separate:
                self._options[f"{ROLE_GRID_POWER}_entity"] = None
            return await self.async_step_grid()

        discovered = discover_entities(self.hass)
        suggested_battery_standby = discover_battery_standby_entity(self.hass)
        suggested = {
            f"{role}_entity": self._options.get(f"{role}_entity")
            for role in ENTITY_ROLES
            if self._options.get(f"{role}_entity")
        }
        if self._options.get(CONF_BATTERY_STANDBY_ENTITY) or suggested_battery_standby:
            suggested[CONF_BATTERY_STANDBY_ENTITY] = (
                self._options.get(CONF_BATTERY_STANDBY_ENTITY)
                or suggested_battery_standby
            )
        mapped_roles = self._mapped_roles()
        visible_roles = [
            role
            for role in ENTITY_ROLES
            if not (
                role == ROLE_GRID_POWER
                and (
                    ROLE_GRID_IMPORT_POWER in mapped_roles
                    or ROLE_GRID_EXPORT_POWER in mapped_roles
                )
            )
        ]
        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_AUTO_DISCOVERY,
                    default=self._options.get(CONF_AUTO_DISCOVERY, False),
                ): selector.BooleanSelector(),
                **{
                    probatio.Optional(f"{role}_entity"): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain="sensor")
                    )
                    for role in visible_roles
                },
                probatio.Optional(CONF_BATTERY_STANDBY_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="binary_sensor")
                ),
            }
        )
        entity_summary_items = {
            role: self._options.get(f"{role}_entity") or discovered.get(role)
            for role in ENTITY_ROLES
        }
        battery_standby_entity = (
            self._options.get(CONF_BATTERY_STANDBY_ENTITY)
            or suggested_battery_standby
        )
        if battery_standby_entity:
            entity_summary_items["battery_standby"] = battery_standby_entity
        entity_summary = "; ".join(
            f"{role}: {_entity_option_label(self.hass, entity_id)}"
            for role, entity_id in sorted(entity_summary_items.items())
            if entity_id
        ) or "none"
        return self.async_show_form(
            step_id="entities",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            description_placeholders={
                "discovered_count": str(len(discovered)),
                "discovered_summary": entity_summary,
            },
        )

    async def async_step_grid(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Configure the connection reference used by Shadow recommendations."""
        if user_input is not None:
            self._options.update(user_input)
            return await self.async_step_behavior()

        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_GRID_LIMIT_KW,
                    default=self._options.get(
                        CONF_GRID_LIMIT_KW, DEFAULTS[CONF_GRID_LIMIT_KW]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=1, max=100, step=0.1, mode="box")
                ),
                probatio.Required(
                    CONF_SAFETY_MARGIN_PCT,
                    default=self._options.get(
                        CONF_SAFETY_MARGIN_PCT, DEFAULTS[CONF_SAFETY_MARGIN_PCT]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=50, step=1, mode="slider")
                ),
            }
        )
        return self.async_show_form(step_id="grid", data_schema=schema)

    def _mapped_roles(self) -> set[str]:
        """Return explicitly mapped roles plus opt-in discovered roles."""
        roles = {
            role for role in ENTITY_ROLES if self._options.get(f"{role}_entity")
        }
        if self._options.get(CONF_AUTO_DISCOVERY, DEFAULTS[CONF_AUTO_DISCOVERY]):
            roles.update(discover_entities(self.hass))
        if ROLE_GRID_IMPORT_POWER in roles or ROLE_GRID_EXPORT_POWER in roles:
            roles.discard(ROLE_GRID_POWER)
        return roles

    async def async_step_behavior(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Configure only relevant flow directions, freshness limits and operating mode."""
        if user_input is not None:
            self._options.update(user_input)
            mapped_roles = self._mapped_roles()
            if ROLE_EV_CHARGING_POWER not in mapped_roles:
                self._options[CONF_HOUSE_LOAD_INCLUDES_EV] = False
            self._options = normalise_options(self._options)
            try:
                return await self.async_step_forecast()
            except Exception:
                _LOGGER.exception(
                    "Failed to build the HEMS forecast options step after behavior submission"
                )
                raise

        # Keep legacy installations compatible, but do not display its sign option
        # alongside the two independent signs used by dedicated import/export sensors.
        mapped_roles = self._mapped_roles()
        fields: dict[Any, Any] = {}
        if ROLE_GRID_IMPORT_POWER in mapped_roles or ROLE_GRID_EXPORT_POWER in mapped_roles:
            fields.update(
                {
                    probatio.Required(
                        CONF_GRID_IMPORT_POWER_SIGN,
                        default=self._options.get(
                            CONF_GRID_IMPORT_POWER_SIGN,
                            DEFAULTS[CONF_GRID_IMPORT_POWER_SIGN],
                        ),
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[GRID_SIGN_POSITIVE_IMPORT, GRID_SIGN_NEGATIVE_IMPORT],
                            translation_key="grid_import_direction",
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    probatio.Required(
                        CONF_GRID_EXPORT_POWER_SIGN,
                        default=self._options.get(
                            CONF_GRID_EXPORT_POWER_SIGN,
                            DEFAULTS[CONF_GRID_EXPORT_POWER_SIGN],
                        ),
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[GRID_SIGN_POSITIVE_FLOW, GRID_SIGN_NEGATIVE_FLOW],
                            translation_key="grid_export_direction",
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    ),
                }
            )
        elif ROLE_GRID_POWER in mapped_roles:
            fields[
                probatio.Required(
                    CONF_GRID_POWER_SIGN,
                    default=self._options.get(
                        CONF_GRID_POWER_SIGN, DEFAULTS[CONF_GRID_POWER_SIGN]
                    ),
                )
            ] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[GRID_SIGN_NEGATIVE_IMPORT, GRID_SIGN_POSITIVE_IMPORT],
                    translation_key="legacy_grid_direction",
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )

        if ROLE_BATTERY_POWER in mapped_roles:
            fields.update(
                {
                    probatio.Required(
                        CONF_BATTERY_POWER_SIGN,
                        default=self._options.get(
                            CONF_BATTERY_POWER_SIGN, DEFAULTS[CONF_BATTERY_POWER_SIGN]
                        ),
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                BATTERY_SIGN_POSITIVE_CHARGING,
                                BATTERY_SIGN_NEGATIVE_CHARGING,
                            ],
                            translation_key="battery_direction",
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    probatio.Required(
                        CONF_BATTERY_POWER_MAX_AGE_SECONDS,
                        default=self._options.get(
                            CONF_BATTERY_POWER_MAX_AGE_SECONDS,
                            DEFAULTS[CONF_BATTERY_POWER_MAX_AGE_SECONDS],
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=15, max=3600, step=15, mode="box")
                    ),
                }
            )

        if ROLE_EV_CHARGING_POWER in mapped_roles:
            fields.update(
                {
                    probatio.Required(
                        CONF_EV_CHARGING_POWER_SIGN,
                        default=self._options.get(
                            CONF_EV_CHARGING_POWER_SIGN,
                            DEFAULTS[CONF_EV_CHARGING_POWER_SIGN],
                        ),
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[HOUSE_LOAD_SIGN_POSITIVE, HOUSE_LOAD_SIGN_NEGATIVE],
                            translation_key="ev_direction",
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    probatio.Required(
                        CONF_HOUSE_LOAD_INCLUDES_EV,
                        default=self._options.get(
                            CONF_HOUSE_LOAD_INCLUDES_EV,
                            DEFAULTS[CONF_HOUSE_LOAD_INCLUDES_EV],
                        ),
                    ): selector.BooleanSelector(),
                }
            )

        fields.update(
            {
                probatio.Required(
                    CONF_POWER_SENSOR_MAX_AGE_SECONDS,
                    default=self._options.get(
                        CONF_POWER_SENSOR_MAX_AGE_SECONDS,
                        DEFAULTS[CONF_POWER_SENSOR_MAX_AGE_SECONDS],
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=15, max=3600, step=15, mode="box")
                ),
                probatio.Required(
                    CONF_SOC_SENSOR_MAX_AGE_SECONDS,
                    default=self._options.get(
                        CONF_SOC_SENSOR_MAX_AGE_SECONDS,
                        DEFAULTS[CONF_SOC_SENSOR_MAX_AGE_SECONDS],
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=60, max=86400, step=60, mode="box")
                ),
                probatio.Required(
                    CONF_FORECAST_SENSOR_MAX_AGE_SECONDS,
                    default=self._options.get(
                        CONF_FORECAST_SENSOR_MAX_AGE_SECONDS,
                        DEFAULTS[CONF_FORECAST_SENSOR_MAX_AGE_SECONDS],
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=60, max=86400, step=60, mode="box")
                ),
                probatio.Required(
                    CONF_MAX_POWER_SANITY_KW,
                    default=self._options.get(
                        CONF_MAX_POWER_SANITY_KW, DEFAULTS[CONF_MAX_POWER_SANITY_KW]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=5, max=500, step=5, mode="box")
                ),
                probatio.Required(
                    CONF_MODE,
                    default=self._options.get(CONF_MODE, MODE_MONITOR),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[MODE_MONITOR, MODE_SHADOW, MODE_ACTIVE],
                        translation_key="operating_mode",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="behavior", data_schema=probatio.Schema(fields))

    async def async_step_forecast(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Configure the physical PV model and local forecast coordinates."""
        if user_input is not None:
            self._options.update(user_input)
            self._options[CONF_SPECIAL_DAY_CALENDAR] = (
                user_input.get(CONF_SPECIAL_DAY_CALENDAR) or None
            )
            return await self.async_step_economics()
        defaults = DEFAULTS
        try:
            latitude = float(
                self._options.get(CONF_LATITUDE, self.hass.config.latitude or 0.0)
            )
            longitude = float(
                self._options.get(CONF_LONGITUDE, self.hass.config.longitude or 0.0)
            )
        except (TypeError, ValueError):
            latitude = float(self.hass.config.latitude or 0.0)
            longitude = float(self.hass.config.longitude or 0.0)
        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_FORECAST_SOURCE,
                    default=self._options.get(CONF_FORECAST_SOURCE, FORECAST_SOURCE_AUTO),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            FORECAST_SOURCE_AUTO,
                            FORECAST_SOURCE_HELIOS_ONLY,
                            FORECAST_SOURCE_GEOSPHERE_ONLY,
                        ],
                        translation_key="forecast_source",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Required(
                    CONF_GEOSPHERE_MODEL,
                    default=self._options.get(
                        CONF_GEOSPHERE_MODEL, GEOSPHERE_MODEL_ENSEMBLE_MEDIAN
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            GEOSPHERE_MODEL_ENSEMBLE_MEDIAN,
                            GEOSPHERE_MODEL_DETERMINISTIC,
                        ],
                        translation_key="geosphere_model",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Required(CONF_LATITUDE, default=latitude): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=-90, max=90, step="any", mode="box")
                ),
                probatio.Required(CONF_LONGITUDE, default=longitude): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=-180, max=180, step="any", mode="box")
                ),
                probatio.Required(
                    CONF_AUSTRIAN_STATE,
                    default=(
                        self._options.get(CONF_AUSTRIAN_STATE)
                        if self._options.get(CONF_AUSTRIAN_STATE) not in (None, "unknown")
                        else defaults[CONF_AUSTRIAN_STATE]
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=["unknown", *AUSTRIAN_STATES],
                        translation_key="austrian_state",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Optional(CONF_SPECIAL_DAY_CALENDAR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="calendar")
                ),
                probatio.Required(
                    CONF_PV_ARRAY_1_KWP,
                    default=self._options.get(
                        CONF_PV_ARRAY_1_KWP, defaults[CONF_PV_ARRAY_1_KWP]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=100, step=0.1, mode="box")
                ),
                probatio.Required(
                    CONF_PV_ARRAY_1_TILT,
                    default=self._options.get(
                        CONF_PV_ARRAY_1_TILT, defaults[CONF_PV_ARRAY_1_TILT]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=90, step=1, mode="slider")
                ),
                probatio.Required(
                    CONF_PV_ARRAY_1_AZIMUTH,
                    default=self._options.get(
                        CONF_PV_ARRAY_1_AZIMUTH, defaults[CONF_PV_ARRAY_1_AZIMUTH]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=359, step=1, mode="slider")
                ),
                probatio.Required(
                    CONF_PV_ARRAY_2_KWP,
                    default=self._options.get(
                        CONF_PV_ARRAY_2_KWP, defaults[CONF_PV_ARRAY_2_KWP]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=100, step=0.1, mode="box")
                ),
                probatio.Required(
                    CONF_PV_ARRAY_2_TILT,
                    default=self._options.get(
                        CONF_PV_ARRAY_2_TILT, defaults[CONF_PV_ARRAY_2_TILT]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=90, step=1, mode="slider")
                ),
                probatio.Required(
                    CONF_PV_ARRAY_2_AZIMUTH,
                    default=self._options.get(
                        CONF_PV_ARRAY_2_AZIMUTH, defaults[CONF_PV_ARRAY_2_AZIMUTH]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=359, step=1, mode="slider")
                ),
                probatio.Required(
                    CONF_PV_SYSTEM_LOSSES,
                    default=self._options.get(
                        CONF_PV_SYSTEM_LOSSES, defaults[CONF_PV_SYSTEM_LOSSES]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=40, step=0.5, mode="box")
                ),
                probatio.Required(
                    CONF_PV_TEMP_COEFFICIENT,
                    default=self._options.get(
                        CONF_PV_TEMP_COEFFICIENT, defaults[CONF_PV_TEMP_COEFFICIENT]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=-1.0, max=0, step=0.01, mode="box")
                ),
                probatio.Required(
                    CONF_PV_INVERTER_MAX_AC,
                    default=self._options.get(
                        CONF_PV_INVERTER_MAX_AC, defaults[CONF_PV_INVERTER_MAX_AC]
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=100, step=0.1, mode="box")
                ),
                probatio.Required(
                    CONF_PV_NOCT,
                    default=self._options.get(CONF_PV_NOCT, defaults[CONF_PV_NOCT]),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=25, max=65, step=1, mode="box")
                ),
                probatio.Required(
                    CONF_PV_ALBEDO,
                    default=self._options.get(CONF_PV_ALBEDO, defaults[CONF_PV_ALBEDO]),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=0.9, step=0.05, mode="slider")
                ),
            }
        )
        return self.async_show_form(
            step_id="forecast",
            data_schema=self.add_suggested_values_to_schema(
                schema,
                {CONF_SPECIAL_DAY_CALENDAR: self._options.get(CONF_SPECIAL_DAY_CALENDAR)},
            ),
        )

    async def async_step_economics(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Configure the optional read-only 24-hour cost and battery model."""
        if user_input is not None:
            self._options.update(user_input)
            return await self.async_step_control()

        return self.async_show_form(
            step_id="economics",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_SHADOW_ECONOMICS_ENABLED,
                        default=self._options.get(
                            CONF_SHADOW_ECONOMICS_ENABLED,
                            DEFAULTS[CONF_SHADOW_ECONOMICS_ENABLED],
                        ),
                    ): selector.BooleanSelector(),
                    probatio.Required(
                        CONF_GLOBAL_OPTIMIZER_ENABLED,
                        default=self._options.get(
                            CONF_GLOBAL_OPTIMIZER_ENABLED,
                            DEFAULTS[CONF_GLOBAL_OPTIMIZER_ENABLED],
                        ),
                    ): selector.BooleanSelector(),
                    probatio.Required(
                        CONF_GLOBAL_OPTIMIZER_TARGET_SOC,
                        default=self._options.get(
                            CONF_GLOBAL_OPTIMIZER_TARGET_SOC,
                            DEFAULTS[CONF_GLOBAL_OPTIMIZER_TARGET_SOC],
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=20, max=95, step=1, mode="slider")
                    ),
                    probatio.Required(
                        CONF_IMPORT_ENERGY_PRICE,
                        default=self._options.get(
                            CONF_IMPORT_ENERGY_PRICE,
                            DEFAULTS[CONF_IMPORT_ENERGY_PRICE],
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=0, max=2, step=0.001, mode="box")
                    ),
                    probatio.Required(
                        CONF_EXPORT_COMPENSATION,
                        default=self._options.get(
                            CONF_EXPORT_COMPENSATION,
                            DEFAULTS[CONF_EXPORT_COMPENSATION],
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=0, max=2, step=0.001, mode="box")
                    ),
                    probatio.Required(
                        CONF_VARIABLE_GRID_FEE,
                        default=self._options.get(
                            CONF_VARIABLE_GRID_FEE,
                            DEFAULTS[CONF_VARIABLE_GRID_FEE],
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=0, max=1, step=0.001, mode="box")
                    ),
                    probatio.Required(
                        CONF_BATTERY_CAPACITY,
                        default=self._options.get(
                            CONF_BATTERY_CAPACITY,
                            DEFAULTS[CONF_BATTERY_CAPACITY],
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=0, max=100, step=0.1, mode="box")
                    ),
                    probatio.Required(
                        CONF_BATTERY_MAX_CHARGE,
                        default=self._options.get(
                            CONF_BATTERY_MAX_CHARGE,
                            DEFAULTS[CONF_BATTERY_MAX_CHARGE],
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=0, max=50, step=0.1, mode="box")
                    ),
                    probatio.Required(
                        CONF_BATTERY_MAX_DISCHARGE,
                        default=self._options.get(
                            CONF_BATTERY_MAX_DISCHARGE,
                            DEFAULTS[CONF_BATTERY_MAX_DISCHARGE],
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=0, max=50, step=0.1, mode="box")
                    ),
                    probatio.Required(
                        CONF_BATTERY_RESERVE_SOC,
                        default=self._options.get(
                            CONF_BATTERY_RESERVE_SOC,
                            DEFAULTS[CONF_BATTERY_RESERVE_SOC],
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=0, max=80, step=1, mode="slider")
                    ),
                    probatio.Required(
                        CONF_BATTERY_ROUND_TRIP_EFFICIENCY,
                        default=self._options.get(
                            CONF_BATTERY_ROUND_TRIP_EFFICIENCY,
                            DEFAULTS[CONF_BATTERY_ROUND_TRIP_EFFICIENCY],
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=60, max=100, step=1, mode="slider")
                    ),
                    probatio.Required(
                        CONF_BATTERY_WEAR_COST,
                        default=self._options.get(
                            CONF_BATTERY_WEAR_COST,
                            DEFAULTS[CONF_BATTERY_WEAR_COST],
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=0.001, max=1, step=0.005, mode="box")
                    ),
                }
            ),
        )


    async def async_step_control(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Configure optional, guarded go-e and Fronius actuation."""
        if user_input is not None:
            self._options.update(user_input)
            options = normalise_options(self._options)
            return self.async_create_entry(data=options)

        defaults = DEFAULTS
        schema = probatio.Schema(
            {
                probatio.Optional(CONF_EV_CONNECTED_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="binary_sensor")
                ),
                probatio.Optional(CONF_EV_ODOMETER_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                probatio.Optional(
                    CONF_EV_PLANNING_SOC_ENTITY,
                    default=self._options.get(
                        CONF_EV_PLANNING_SOC_ENTITY,
                        self._options.get("ev_soc_entity"),
                    ),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                probatio.Required(
                    CONF_EV_BATTERY_CAPACITY_KWH,
                    default=self._options.get(
                        CONF_EV_BATTERY_CAPACITY_KWH,
                        defaults[CONF_EV_BATTERY_CAPACITY_KWH],
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=120, step=0.1, mode="box")
                ),
                probatio.Optional(CONF_GOE_PV_SURPLUS_SWITCH_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="switch")
                ),
                probatio.Optional(CONF_GOE_CHARGE_PAUSE_SWITCH_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="switch")
                ),
                probatio.Optional(CONF_GOE_LOGIC_MODE_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="select")
                ),
                probatio.Optional(CONF_GOE_PHASE_MODE_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="select")
                ),
                probatio.Optional(CONF_GOE_ENERGY_TARGET_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="number")
                ),
                probatio.Optional(CONF_GOE_STOP_TIME_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="number")
                ),
                probatio.Optional(CONF_GOE_CURRENT_LIMIT_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="number")
                ),
                probatio.Optional(CONF_FRONIUS_DISCHARGE_LIMIT_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="number")
                ),
                probatio.Optional(
                    CONF_FRONIUS_DISCHARGE_LIMIT_SWITCH_ENTITY
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="switch")
                ),
                probatio.Optional(CONF_FRONIUS_CHARGE_LIMIT_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="number")
                ),
                probatio.Optional(CONF_FRONIUS_CHARGE_LIMIT_SWITCH_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="switch")
                ),
                probatio.Optional(
                    CONF_FRONIUS_GRID_CHARGING_SWITCH_ENTITY
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="switch")
                ),
                probatio.Required(
                    CONF_EV_CONSUMPTION_KWH_PER_100KM,
                    default=self._options.get(
                        CONF_EV_CONSUMPTION_KWH_PER_100KM,
                        defaults[CONF_EV_CONSUMPTION_KWH_PER_100KM],
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=10, max=40, step=0.5, mode="box")
                ),
                probatio.Required(
                    CONF_EV_TARGET_SOC_BUFFER_PCT,
                    default=self._options.get(
                        CONF_EV_TARGET_SOC_BUFFER_PCT,
                        defaults[CONF_EV_TARGET_SOC_BUFFER_PCT],
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=20, step=1, mode="slider")
                ),
                probatio.Required(
                    CONF_EV_MAX_CHARGING_CURRENT_A,
                    default=self._options.get(
                        CONF_EV_MAX_CHARGING_CURRENT_A,
                        defaults[CONF_EV_MAX_CHARGING_CURRENT_A],
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=6, max=32, step=1, mode="box")
                ),
                probatio.Required(
                    CONF_EV_CHARGING_PHASES,
                    default=str(
                        self._options.get(
                            CONF_EV_CHARGING_PHASES,
                            defaults[CONF_EV_CHARGING_PHASES],
                        )
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=["1", "3"],
                        translation_key="ev_charging_phases",
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Required(
                    CONF_EV_SCHEDULE_LEAD_HOURS,
                    default=self._options.get(
                        CONF_EV_SCHEDULE_LEAD_HOURS,
                        defaults[CONF_EV_SCHEDULE_LEAD_HOURS],
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=1, max=12, step=1, mode="slider")
                ),
                probatio.Required(
                    CONF_EV_CHARGING_EFFICIENCY_PCT,
                    default=self._options.get(
                        CONF_EV_CHARGING_EFFICIENCY_PCT,
                        defaults[CONF_EV_CHARGING_EFFICIENCY_PCT],
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=80, max=100, step=1, mode="slider")
                ),
                probatio.Required(
                    CONF_BATTERY_PROTECT_SOC_PCT,
                    default=self._options.get(
                        CONF_BATTERY_PROTECT_SOC_PCT,
                        defaults[CONF_BATTERY_PROTECT_SOC_PCT],
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=20, max=90, step=1, mode="slider")
                ),
                probatio.Required(
                    CONF_BATTERY_SAVER_DISCHARGE_PCT,
                    default=self._options.get(
                        CONF_BATTERY_SAVER_DISCHARGE_PCT,
                        defaults[CONF_BATTERY_SAVER_DISCHARGE_PCT],
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=100, step=5, mode="slider")
                ),
            }
        )
        control_entity_summary = "; ".join(
            f"{key.removesuffix('_entity')}: "
            f"{_entity_option_label(self.hass, self._options[key])}"
            for key in CONTROL_ENTITY_KEYS
            if self._options.get(key)
        ) or "none"
        return self.async_show_form(
            step_id="control",
            data_schema=self.add_suggested_values_to_schema(
                schema,
                {
                    key: self._options.get(key)
                    for key in CONTROL_ENTITY_KEYS
                    if self._options.get(key)
                },
            ),
            description_placeholders={
                "control_entity_summary": control_entity_summary,
            },
        )
