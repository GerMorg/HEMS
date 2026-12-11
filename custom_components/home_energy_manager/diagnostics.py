"""Diagnostics support for HEMS."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict:
    """Return non-sensitive diagnostics useful for setup troubleshooting."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    data = coordinator.data
    return {
        "integration_version": "0.1.0",
        "configured_options": {
            key: value
            for key, value in coordinator.options.items()
            if key not in {"password", "token", "api_key"}
        },
        "entity_map": data.get("entity_map", {}),
        "discovered_entities": data.get("discovered", {}),
        "available_roles": data.get("available", {}),
        "setup_status": data.get("setup_status"),
        "updated_at": data.get("updated_at"),
        "history": {
            "learning_samples": len(coordinator.history.samples),
            "completed_quarter_hours": len(coordinator.history.intervals),
            "current_interval_samples": (
                coordinator.history.current_interval or {}
            ).get("sample_count", 0),
        },
        "snapshot_values": {
            "grid_import_power_w": data.get("grid_import_power_w"),
            "pv_power_w": data.get("pv_power_w"),
            "house_load_power_w": data.get("house_load_power_w"),
            "battery_soc_pct": data.get("battery_soc_pct"),
            "ev_soc_pct": data.get("ev_soc_pct"),
            "ev_charging_power_w": data.get("ev_charging_power_w"),
            "monthly_peak_import_kw": data.get("monthly_peak_import_kw"),
        },
    }
