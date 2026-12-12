"""Installation and adapter readiness checks for the HEMS setup assistant."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .const import (
    ROLE_BATTERY_SOC,
    ROLE_EV_CHARGING_POWER,
    ROLE_EV_SOC,
    ROLE_GRID_EXPORT_POWER,
    ROLE_GRID_IMPORT_POWER,
    ROLE_GRID_POWER,
    ROLE_PV_ENERGY_TOTAL,
    ROLE_PV_POWER,
)
from .discovery import discover_entities


def get_installation_status(hass: HomeAssistant) -> dict[str, Any]:
    """Inspect installed integrations and actual entities without exposing secrets."""
    entries = hass.config_entries.async_entries()
    domains = {entry.domain for entry in entries}
    discovered = discover_entities(hass)
    entity_ids = {state.entity_id.lower() for state in hass.states.async_all()}

    def has_entity_fragment(*fragments: str) -> bool:
        return any(
            any(fragment in entity_id for fragment in fragments)
            for entity_id in entity_ids
        )

    fronius_installed = "fronius" in domains or has_entity_fragment("fronius")
    goe_installed = (
        bool(domains.intersection({"go_e", "go_e_charger", "goecharger"}))
        or bool(discovered.get(ROLE_EV_CHARGING_POWER))
        or has_entity_fragment("go_e", "go-e", "goecharger")
    )
    vw_installed = (
        bool(
            domains.intersection(
                {
                    "volkswagen_we_connect_id",
                    "vwid",
                    "vag_eu_data_act",
                    "ha_vag_eu_data_act",
                    "volkswagen",
                }
            )
        )
        or bool(discovered.get(ROLE_EV_SOC))
    )
    helios_installed = (
        "helios_forecast" in domains
        or hass.services.has_service("helios_forecast", "get_forecast")
    )
    emhass_installed = "emhass" in domains

    return {
        "hacs": {
            "installed": "hacs" in domains,
            "status": "installed" if "hacs" in domains else "missing",
        },
        "fronius": {
            "installed": fronius_installed,
            "mapped_grid_power": bool(
                discovered.get(ROLE_GRID_POWER)
                or (
                    discovered.get(ROLE_GRID_IMPORT_POWER)
                    and discovered.get(ROLE_GRID_EXPORT_POWER)
                )
            ),
            "mapped_grid_import": bool(discovered.get(ROLE_GRID_IMPORT_POWER)),
            "mapped_grid_export": bool(discovered.get(ROLE_GRID_EXPORT_POWER)),
            "mapped_pv_power": bool(discovered.get(ROLE_PV_POWER)),
            "mapped_battery_soc": bool(discovered.get(ROLE_BATTERY_SOC)),
            "status": "detected" if fronius_installed else "not_detected",
        },
        "go_e": {
            "installed": goe_installed,
            "mapped_charging_power": bool(discovered.get(ROLE_EV_CHARGING_POWER)),
            "status": "detected" if goe_installed else "not_detected",
        },
        "volkswagen": {
            "installed": vw_installed,
            "mapped_soc": bool(discovered.get(ROLE_EV_SOC)),
            "status": "detected" if vw_installed else "not_detected",
        },
        "helios_forecast": {
            "installed": helios_installed,
            "status": "installed" if helios_installed else "recommended_not_installed",
            "requires_pv_energy_sensor": True,
            "pv_energy_sensor_detected": bool(discovered.get(ROLE_PV_ENERGY_TOTAL)),
        },
        "emhass": {
            "installed": emhass_installed,
            "status": "installed" if emhass_installed else "optional_external_app",
        },
    }


def installation_summary(status: dict[str, Any], language: str = "en") -> str:
    """Build a compact localized status string for the UI."""
    german = (language or "en").lower().startswith("de")
    labels = {
        "fronius": "Fronius",
        "go_e": "go-e",
        "volkswagen": "Volkswagen",
        "helios_forecast": "Helios Forecast",
        "emhass": "EMHASS",
    }
    parts = []
    for key, label in labels.items():
        state = status.get(key, {})
        if state.get("installed"):
            suffix = "erkannt" if german else "detected"
        elif key == "helios_forecast":
            suffix = (
                "noch nicht installiert (empfohlen)"
                if german
                else "not installed yet (recommended)"
            )
        elif key == "emhass":
            suffix = "optional" if german else "optional"
        else:
            suffix = "nicht erkannt" if german else "not detected"
        parts.append(f"{label}: {suffix}")
    return "; ".join(parts)
