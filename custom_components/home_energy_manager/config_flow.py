"""UI setup and options flow for HEMS."""

from __future__ import annotations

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
    CONF_AUTO_DISCOVERY,
    CONF_BATTERY_POWER_SIGN,
    CONF_CAPACITY_PRICE,
    CONF_EV_CHARGING_POWER_SIGN,
    CONF_EXPORT_PRICE,
    CONF_FORECAST_SENSOR_MAX_AGE_SECONDS,
    CONF_FORECAST_SOURCE,
    CONF_GEOSPHERE_MODEL,
    CONF_GRID_EXPORT_POWER_SIGN,
    CONF_GRID_IMPORT_POWER_SIGN,
    CONF_GRID_LIMIT_KW,
    CONF_GRID_POWER_SIGN,
    CONF_HOUSE_LOAD_INCLUDE_BATTERY_FLOW,
    CONF_HOUSE_LOAD_INCLUDES_EV,
    CONF_IMPORT_PRICE,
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
    CONF_SOC_SENSOR_MAX_AGE_SECONDS,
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
    MODE_MONITOR,
    MODE_SHADOW,
)
from .discovery import discover_entities
from .installation import get_installation_status, installation_summary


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
        self._options = dict(self.config_entry.options)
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
            self._options[CONF_AUTO_DISCOVERY] = bool(
                user_input.get(CONF_AUTO_DISCOVERY, False)
            )
            # Blank selectors intentionally clear old mappings rather than silently
            # falling back to an automatically guessed entity.
            for role in ENTITY_ROLES:
                self._options[f"{role}_entity"] = user_input.get(f"{role}_entity") or None
            return await self.async_step_tariffs()

        discovered = discover_entities(self.hass)
        suggested = {
            f"{role}_entity": self._options.get(f"{role}_entity")
            for role in ENTITY_ROLES
            if self._options.get(f"{role}_entity")
        }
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
                    for role in ENTITY_ROLES
                },
            }
        )
        discovered_summary = "; ".join(
            f"{role}: {entity_id}" for role, entity_id in sorted(discovered.items())
        ) or "none"
        return self.async_show_form(
            step_id="entities",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            description_placeholders={
                "discovered_count": str(len(discovered)),
                "discovered_summary": discovered_summary,
            },
        )

    async def async_step_tariffs(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Configure the economic parameters used by shadow planning."""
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
                probatio.Required(
                    CONF_IMPORT_PRICE,
                    default=self._options.get(CONF_IMPORT_PRICE, 0.0),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=5, step=0.001, mode="box")
                ),
                probatio.Required(
                    CONF_EXPORT_PRICE,
                    default=self._options.get(CONF_EXPORT_PRICE, 0.0),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=5, step=0.001, mode="box")
                ),
                probatio.Required(
                    CONF_CAPACITY_PRICE,
                    default=self._options.get(CONF_CAPACITY_PRICE, 0.0),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=100, step=0.1, mode="box")
                ),
            }
        )
        return self.async_show_form(step_id="tariffs", data_schema=schema)

    async def async_step_behavior(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Configure energy-flow directions, data quality and the safe operating mode."""
        if user_input is not None:
            self._options.update(user_input)
            for key, default in (
                (CONF_POWER_SENSOR_MAX_AGE_SECONDS, DEFAULTS[CONF_POWER_SENSOR_MAX_AGE_SECONDS]),
                (CONF_SOC_SENSOR_MAX_AGE_SECONDS, DEFAULTS[CONF_SOC_SENSOR_MAX_AGE_SECONDS]),
                (
                    CONF_FORECAST_SENSOR_MAX_AGE_SECONDS,
                    DEFAULTS[CONF_FORECAST_SENSOR_MAX_AGE_SECONDS],
                ),
            ):
                try:
                    self._options[key] = int(float(self._options.get(key, default)))
                except (TypeError, ValueError, OverflowError):
                    self._options[key] = default
            try:
                self._options[CONF_MAX_POWER_SANITY_KW] = float(
                    self._options.get(
                        CONF_MAX_POWER_SANITY_KW, DEFAULTS[CONF_MAX_POWER_SANITY_KW]
                    )
                )
            except (TypeError, ValueError, OverflowError):
                self._options[CONF_MAX_POWER_SANITY_KW] = DEFAULTS[CONF_MAX_POWER_SANITY_KW]
            return await self.async_step_forecast()

        # Clamp retained v0.3.x options to the new selector ranges before
        # rendering the combined page. This also handles users who previously
        # saved the former seven-day SoC freshness maximum.
        bounds = (
            (CONF_POWER_SENSOR_MAX_AGE_SECONDS, 15, 3600),
            (CONF_SOC_SENSOR_MAX_AGE_SECONDS, 60, 86400),
            (CONF_FORECAST_SENSOR_MAX_AGE_SECONDS, 60, 86400),
            (CONF_MAX_POWER_SANITY_KW, 5, 500),
        )
        for key, lower, upper in bounds:
            default = DEFAULTS[key]
            try:
                value = float(self._options.get(key, default))
            except (TypeError, ValueError, OverflowError):
                value = float(default)
            if value != value or value in (float("inf"), float("-inf")):
                value = float(default)
            value = min(float(upper), max(float(lower), value))
            self._options[key] = (
                float(value) if key == CONF_MAX_POWER_SANITY_KW else int(value)
            )

        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_GRID_IMPORT_POWER_SIGN,
                    default=self._options.get(
                        CONF_GRID_IMPORT_POWER_SIGN, DEFAULTS[CONF_GRID_IMPORT_POWER_SIGN]
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[GRID_SIGN_POSITIVE_IMPORT, GRID_SIGN_NEGATIVE_IMPORT],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Required(
                    CONF_GRID_EXPORT_POWER_SIGN,
                    default=self._options.get(
                        CONF_GRID_EXPORT_POWER_SIGN, DEFAULTS[CONF_GRID_EXPORT_POWER_SIGN]
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[GRID_SIGN_POSITIVE_FLOW, GRID_SIGN_NEGATIVE_FLOW],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Required(
                    CONF_GRID_POWER_SIGN,
                    default=self._options.get(
                        CONF_GRID_POWER_SIGN, DEFAULTS[CONF_GRID_POWER_SIGN]
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[GRID_SIGN_NEGATIVE_IMPORT, GRID_SIGN_POSITIVE_IMPORT],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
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
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Required(
                    CONF_EV_CHARGING_POWER_SIGN,
                    default=self._options.get(
                        CONF_EV_CHARGING_POWER_SIGN,
                        DEFAULTS[CONF_EV_CHARGING_POWER_SIGN],
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[HOUSE_LOAD_SIGN_POSITIVE, HOUSE_LOAD_SIGN_NEGATIVE],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Required(
                    CONF_HOUSE_LOAD_INCLUDES_EV,
                    default=self._options.get(
                        CONF_HOUSE_LOAD_INCLUDES_EV, DEFAULTS[CONF_HOUSE_LOAD_INCLUDES_EV]
                    ),
                ): selector.BooleanSelector(),
                probatio.Required(
                    CONF_HOUSE_LOAD_INCLUDE_BATTERY_FLOW,
                    default=self._options.get(
                        CONF_HOUSE_LOAD_INCLUDE_BATTERY_FLOW,
                        DEFAULTS[CONF_HOUSE_LOAD_INCLUDE_BATTERY_FLOW],
                    ),
                ): selector.BooleanSelector(),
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
                        options=[MODE_MONITOR, MODE_SHADOW],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="behavior", data_schema=schema)

    async def async_step_forecast(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Configure the physical PV model and local forecast coordinates."""
        if user_input is not None:
            self._options.update(user_input)
            return self.async_create_entry(title="", data=self._options)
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
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                probatio.Required(CONF_LATITUDE, default=latitude): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=-90, max=90, step=0.0001, mode="box")
                ),
                probatio.Required(CONF_LONGITUDE, default=longitude): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=-180, max=180, step=0.0001, mode="box")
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
        return self.async_show_form(step_id="forecast", data_schema=schema)
