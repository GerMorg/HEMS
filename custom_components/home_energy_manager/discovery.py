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
    ROLE_GRID_EXPORT_POWER,
    ROLE_GRID_IMPORT_POWER,
    ROLE_GRID_POWER,
    ROLE_PV_ENERGY_TOTAL,
    ROLE_PV_FORECAST_TODAY,
    ROLE_PV_FORECAST_TOMORROW,
    ROLE_PV_POWER,
)

_POWER_UNITS = {"w", "watt", "watts", "kw", "kilowatt", "kilowatts", "mw"}
_ENERGY_UNITS = {"wh", "kwh", "mwh"}
_SOC_UNITS = {"%", "percent", "percentage", "1", "ratio", "fraction"}

_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    ROLE_GRID_IMPORT_POWER: (
        re.compile(r"(grid|netz|meter).*(import|bezug)"),
        re.compile(r"(import|bezug).*(grid|netz|power|leistung)"),
    ),
    ROLE_GRID_EXPORT_POWER: (
        re.compile(r"(grid|netz|meter).*(export|feed.?in|einspeisung)"),
        re.compile(r"(export|feed.?in|einspeisung).*(grid|netz|power|leistung)"),
    ),
    ROLE_GRID_POWER: (
        re.compile(r"(grid|netz|meter).*(power|leistung)"),
        re.compile(r"(power|leistung).*(grid|netz|meter)"),
        re.compile(r"(smart.?meter).*(power|leistung)"),
    ),
    ROLE_PV_POWER: (
        re.compile(r"(power|leistung)[ _-]*photovoltaics?"),
        re.compile(r"photovoltaics?.*(power|leistung)"),
        re.compile(r"(pv|solar|photovoltaik).*(power|leistung)"),
        re.compile(r"(power|leistung).*(pv|solar|photovoltaik)"),
    ),
    ROLE_PV_ENERGY_TOTAL: (
        re.compile(r"(pv|solar|photovoltaik).*(energy|energie).*(total|gesamt|yield|produced)"),
        re.compile(r"(energy|energie).*(pv|solar|photovoltaik).*(total|gesamt|yield)"),
        re.compile(r"(fronius|inverter).*(energy|energie).*(total|gesamt|yield|produced)"),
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
        re.compile(
            r"(id.?4|volkswagen|vehicle|fahrzeug|vag).*(soc|state.?of.?charge|battery.?level)"
        ),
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


def _has_compatible_unit(role: str, state: State) -> bool:
    """Reject obvious unit mismatches before proposing an entity."""
    unit = str(state.attributes.get("unit_of_measurement", "")).strip().lower()
    if role in {
        ROLE_GRID_POWER,
        ROLE_GRID_IMPORT_POWER,
        ROLE_GRID_EXPORT_POWER,
        ROLE_PV_POWER,
        ROLE_BATTERY_POWER,
        ROLE_EV_CHARGING_POWER,
    }:
        return unit in _POWER_UNITS
    if role in {ROLE_BATTERY_SOC, ROLE_EV_SOC}:
        return unit in _SOC_UNITS
    if role in {
        ROLE_PV_ENERGY_TOTAL,
        ROLE_PV_FORECAST_TODAY,
        ROLE_PV_FORECAST_TOMORROW,
    }:
        return unit in _ENERGY_UNITS
    return False


def _score(role: str, state: State) -> int:
    entity_id = state.entity_id.lower()
    friendly_name = str(state.attributes.get("friendly_name", "")).lower()
    haystack = f"{entity_id} {friendly_name}".replace("-", "_")
    if not _has_compatible_unit(role, state):
        return 0
    if role == ROLE_GRID_POWER and re.search(
        r"(import|bezug|export|feed.?in|einspeisung)", haystack
    ):
        return 0
    if role == ROLE_GRID_IMPORT_POWER and re.search(
        r"(export|feed.?in|einspeisung)", haystack
    ):
        return 0
    if role == ROLE_GRID_EXPORT_POWER and re.search(r"(import|bezug)", haystack):
        return 0
    if role == ROLE_EV_SOC and not re.search(
        r"(id.?4|volkswagen|vehicle|fahrzeug|vag)", haystack
    ):
        return 0
    if role == ROLE_PV_POWER and re.search(
        r"(inverter|wechselrichter).*(ac|output)|(ac|output).*(inverter|wechselrichter)",
        haystack,
    ) and not re.search(r"photovoltaics?", haystack):
        # Total inverter AC power can include battery discharge on a hybrid system.
        return 0
    if role == ROLE_PV_POWER and re.search(
        r"(battery|batterie|akku)", haystack
    ):
        # SolarNet Power battery contains "solar" in the entity name but is
        # storage flow, never PV generator output.
        return 0
    if role == ROLE_BATTERY_POWER:
        # Prefer Fronius' signed Power battery flow channel over calculated
        # charge/discharge helpers: helper/template entities can stop reporting
        # when both inputs remain unchanged at zero.
        if re.search(r"net[_\s-]*power|calculated|derived|template", haystack):
            return 20
        if re.search(r"(?:power[_\s-]*battery|battery[_\s-]*power)", haystack):
            return 120
    if role == ROLE_PV_ENERGY_TOTAL:
        if (
            state.attributes.get("device_class") != "energy"
            or state.attributes.get("state_class") not in {"total", "total_increasing"}
        ):
            return 0
    for index, pattern in enumerate(_PATTERNS[role]):
        if pattern.search(haystack):
            return 100 - index * 10
    return 0


def pv_power_source_issue(hass: HomeAssistant, entity_id: str | None) -> str | None:
    """Reject known hybrid-inverter total-AC channels as PV generation."""
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    friendly_name = (
        str(state.attributes.get("friendly_name", ""))
        if state is not None
        else ""
    )
    haystack = f"{entity_id} {friendly_name}".lower().replace("-", "_")
    is_ac_output = bool(
        re.search(
            r"(?:power[_\s]*ac|ac[_\s]*(?:output[_\s]*)?power|inverter[_\s]*output)",
            haystack,
        )
    )
    is_explicit_pv_generation = bool(
        re.search(
            r"(?:photovoltaics?|pv[_\s]*(?:ac[_\s]*)?(?:power|production|generation)|solar[_\s]*(?:power|production|generation)|generator)",
            haystack,
        )
    )
    is_hybrid_inverter = bool(
        re.search(r"(?:fronius|solarnet|inverter|wechselrichter)", haystack)
    )
    if is_hybrid_inverter and is_ac_output and not is_explicit_pv_generation:
        return "wrong_measurement_semantics"
    return None


def discover_entities(hass: HomeAssistant) -> dict[str, str]:
    """Return one highest-confidence candidate for each supported role."""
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


def resolve_entity_map(
    configured: dict[str, str | None],
    discovered: dict[str, str],
    *,
    auto_discovery: bool,
) -> dict[str, str | None]:
    """Use explicit mappings first; only use discovered candidates after opt-in."""
    roles = set(configured) | set(discovered)
    return {
        role: configured.get(role)
        or (discovered.get(role) if auto_discovery else None)
        for role in roles
    }


def discover_battery_standby_entity(hass: HomeAssistant) -> str | None:
    """Find the official Fronius battery-standby binary sensor, if present."""
    ranked: list[tuple[int, str]] = []
    for state in hass.states.async_all():
        if state.domain != "binary_sensor":
            continue
        haystack = (
            f"{state.entity_id} {state.attributes.get('friendly_name', '')}"
        ).lower().replace("-", "_")
        if not re.search(r"(battery|batterie|akku)", haystack):
            continue
        if not re.search(r"standby|stand_by", haystack):
            continue
        score = 100
        if "battery_standby" in state.entity_id.lower():
            score += 30
        if re.search(r"(fronius|solarnet)", haystack):
            score += 20
        ranked.append((score, state.entity_id))
    return max(ranked, default=(0, None))[1]
