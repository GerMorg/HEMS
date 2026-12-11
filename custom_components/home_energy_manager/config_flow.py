"""UI setup and options flow for HEMS."""

from __future__ import annotations

from typing import Any

import probatio
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_CAPACITY_PRICE,
    CONF_EXPORT_PRICE,
    CONF_GRID_LIMIT_KW,
    CONF_GRID_POWER_SIGN,
    CONF_IMPORT_PRICE,
    CONF_MODE,
    CONF_NAME,
    CONF_SAFETY_MARGIN_PCT,
    DEFAULTS,
    DOMAIN,
    ENTITY_ROLES,
    GRID_SIGN_NEGATIVE_IMPORT,
    GRID_SIGN_POSITIVE_IMPORT,
    MODE_MONITOR,
    MODE_SHADOW,
)
from .discovery import discover_entities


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
            return self.async_create_entry(
                title=name or "Home Energy Manager",
                data={CONF_NAME: name or "Home Energy Manager"},
                options=dict(DEFAULTS),
            )

        schema = probatio.Schema(
            {
                probatio.Optional(CONF_NAME, default="Home Energy Manager"): str,
            }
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
    """Configure discovered sensors, tariffs and operating mode."""

    def __init__(self) -> None:
        self._options: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Start the guided setup."""
        self._options = dict(self.config_entry.options)
        return await self.async_step_entities()

    async def async_step_entities(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Select data sources, prefilled from best-effort entity discovery."""
        if user_input is not None:
            self._options.update(user_input)
            return await self.async_step_tariffs()

        discovered = discover_entities(self.hass)
        suggested = {
            f"{role}_entity": self._options.get(f"{role}_entity") or discovered.get(role)
            for role in ENTITY_ROLES
        }
        schema = probatio.Schema(
            {
                probatio.Optional(f"{role}_entity"): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                )
                for role in ENTITY_ROLES
            }
        )
        return self.async_show_form(
            step_id="entities",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            description_placeholders={
                "discovered_count": str(len(discovered)),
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
        """Choose the grid-sensor sign convention and safe operating mode."""
        if user_input is not None:
            self._options.update(user_input)
            return self.async_create_entry(title="", data=self._options)

        schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_GRID_POWER_SIGN,
                    default=self._options.get(
                        CONF_GRID_POWER_SIGN, DEFAULTS[CONF_GRID_POWER_SIGN]
                    ),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[GRID_SIGN_POSITIVE_IMPORT, GRID_SIGN_NEGATIVE_IMPORT],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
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
