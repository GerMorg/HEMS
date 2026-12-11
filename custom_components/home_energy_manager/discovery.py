"""Best-effort sensor discovery based on entity IDs and friendly names."""

from __future__ import annotations

import re
from collections.abc import Iterable

from homeassistant.core import HomeAssistant, State

from .const import (
    ROLE_BATTERY_POWER,
    ROLE_BATTERY_SOC,
    ROLE_EV_CHARGING_POWER,
    ROLE_EV_SOC,
    ROLE_GRID_POWER,
    ROLE_HOUSE_LOAD_POWER,
    ROLE_PV_ENERGY_TOTAL,
    ROLE_PV_FORECAST_TODAY,
    ROLE_PV_FORECAST_TOMORROW,
    ROLE_PV_POWER,
)

_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    ROLE_GRID_POWER: (
        re.compile(r"(grid|netz|meter).*(import|bezug).*(power|leistung)"),
        re.compile(r"(grid|netz).*(power|leistung)"),
        re.compile(r"(power|leistung).*(grid|netz)"),
    ),
    ROLE_PV_POWER: (
        re.compile(r"(pv|solar|photovoltaik).*(power|leistung)"),
        re.compile(r"(power|leistung).*(pv|solar|photovoltaik)"),
        re.compile(r"power_photovoltaics"),
    ),
    ROLE_PV_ENERGY_TOTAL: (
        re.compile(r"(pv|solar|photovoltaik).*(energy|energie).*(total|gesamt|yield|produced)"),
        re.compile(r"(energy|energie).*(pv|solar|photovoltaik).*(total|gesamt|yield)"),
        re.compile(r"(fronius|inverter).*(energy|energie).*(total|gesamt|yield|produced)"),
    ),
    ROLE_HOUSE_LOAD_POWER: (
        re.compile(r"(house|home|haus|verbrauch).*(load|last|power|leistung)"),
        re.compile(r"(load|last).*(power|leistung)"),
        re.compile(r"power_load"),
    ),
    ROLE_BATTERY_SOC: (
        re.compile(r"(battery|batterie|akku).*(soc|state.?of.?charge|charge.?level)"),
        re.compile(r"(soc|state.?of.?charge).*(battery|batterie|akku)"),
    ),
    ROLE_BATTERY_POWER: (
        re.compile(r"(battery|batterie|akku).*(power|leistung)"),
        re.compile(r"(power|leistung).*(battery|batterie|akku)"),
    ),
    ROLE_EV_SOC: (
        re.compile(r"(id.?4|volkswagen|vehicle|fahrzeug|vag).*(soc|state.?of.?charge|battery.?level)"),
        re.compile(r"(soc|state.?of.?charge).*(id.?4|volkswagen|vehicle|fahrzeug|vag)"),
    ),
    ROLE_EV_CHARGING_POWER: (
        re.compile(r"(go.?e|wallbox|charger|ladestation).*(power|leistung|charging)"),
        re.compile(r"(power|leistung).*(go.?e|wallbox|charger)"),
    ),
    ROLE_PV_FORECAST_TODAY: (
        re.compile(r"(pv|solar).*(forecast|prognose).*(today|heute)"),
        re.compile(r"(forecast|prognose).*(pv|solar).*(today|heute)"),
    ),
    ROLE_PV_FORECAST_TOMORROW: (
        re.compile(r"(pv|solar).*(forecast|prognose).*(tomorrow|morgen)"),
        re.compile(r"(forecast|prognose).*(pv|solar).*(tomorrow|morgen)"),
    ),
}


def _score(role: str, state: State) -> int:
    entity_id = state.entity_id.lower()
    friendly_name = str(state.attributes.get("friendly_name", "")).lower()
    haystack = f"{entity_id} {friendly_name}".replace("-", "_")
    if role == ROLE_GRID_POWER and re.search(r"(export|feed.?in|einspeisung)", haystack):
        return 0
    if role == ROLE_EV_SOC and not re.search(
        r"(id.?4|volkswagen|vehicle|fahrzeug|vag)", haystack
    ):
        return 0
    if role == ROLE_PV_ENERGY_TOTAL:
        unit = str(state.attributes.get("unit_of_measurement", "")).lower()
        device_class = state.attributes.get("device_class")
        state_class = state.attributes.get("state_class")
        if (
            unit not in {"kwh", "wh", "mwh"}
            or device_class != "energy"
            or state_class not in {"total", "total_increasing"}
        ):
            return 0
    for index, pattern in enumerate(_PATTERNS[role]):
        if pattern.search(haystack):
            return 100 - index * 10
    return 0


def discover_entities(hass: HomeAssistant) -> dict[str, str]:
    """Return one highest-confidence sensor candidate for each supported role."""
    states: Iterable[State] = hass.states.async_all()
    sensors = [state for state in states if state.domain == "sensor"]
    discovered: dict[str, str] = {}
    used: set[str] = set()
    for role in _PATTERNS:
        ranked = sorted(
            ((_score(role, state), state.entity_id) for state in sensors),
            reverse=True,
        )
        for score, entity_id in ranked:
            if score > 0 and entity_id not in used:
                discovered[role] = entity_id
                used.add(entity_id)
                break
    return discovered
