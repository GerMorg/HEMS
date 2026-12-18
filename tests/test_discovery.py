"""Tests for explicit-versus-automatic entity mapping."""

from types import SimpleNamespace

from custom_components.home_energy_manager.const import (
    ROLE_BATTERY_POWER,
    ROLE_PV_POWER,
)
from custom_components.home_energy_manager.discovery import (
    discover_battery_standby_entity,
    discover_entities,
    pv_power_source_issue,
    resolve_entity_map,
)


def test_discovery_is_not_used_without_explicit_opt_in() -> None:
    configured = {"grid_power": None, "pv_power": "sensor.my_pv"}
    discovered = {
        "grid_power": "sensor.guessed_grid",
        "pv_power": "sensor.guessed_pv",
        "battery_soc": "sensor.guessed_soc",
    }

    result = resolve_entity_map(configured, discovered, auto_discovery=False)

    assert result["grid_power"] is None
    assert result["pv_power"] == "sensor.my_pv"
    assert result["battery_soc"] is None


def test_opt_in_discovery_only_fills_unconfigured_roles() -> None:
    configured = {"grid_power": "sensor.confirmed_grid", "pv_power": None}
    discovered = {
        "grid_power": "sensor.guessed_grid",
        "pv_power": "sensor.guessed_pv",
    }

    result = resolve_entity_map(configured, discovered, auto_discovery=True)

    assert result["grid_power"] == "sensor.confirmed_grid"
    assert result["pv_power"] == "sensor.guessed_pv"


def test_fronius_photovoltaics_channel_is_preferred_over_inverter_ac_output() -> None:
    """Never auto-map total inverter AC power as PV generation on a hybrid system."""
    photovoltaics = SimpleNamespace(
        domain="sensor",
        entity_id="sensor.solarnet_power_photovoltaics",
        attributes={
            "unit_of_measurement": "W",
            "friendly_name": "SolarNet Power photovoltaics",
        },
    )
    inverter_ac = SimpleNamespace(
        domain="sensor",
        entity_id="sensor.solarnet_power_ac",
        attributes={
            "unit_of_measurement": "W",
            "friendly_name": "SolarNet Power AC",
        },
    )
    hass = SimpleNamespace(
        states=SimpleNamespace(async_all=lambda: [inverter_ac, photovoltaics])
    )

    discovered = discover_entities(hass)

    assert discovered[ROLE_PV_POWER] == photovoltaics.entity_id
    assert inverter_ac.entity_id != discovered[ROLE_PV_POWER]


def test_fronius_total_ac_output_is_rejected_as_pv_generation() -> None:
    """An inverter AC channel must never be treated as PV with battery discharge."""
    states = {
        "sensor.solarnet_power_ac": SimpleNamespace(
            attributes={"friendly_name": "SolarNet Power AC"}
        ),
        "sensor.solarnet_power_photovoltaics": SimpleNamespace(
            attributes={"friendly_name": "SolarNet Power photovoltaics"}
        ),
    }
    hass = SimpleNamespace(states=SimpleNamespace(get=states.get))

    assert (
        pv_power_source_issue(hass, "sensor.solarnet_power_ac")
        == "wrong_measurement_semantics"
    )
    assert pv_power_source_issue(
        hass, "sensor.solarnet_power_photovoltaics"
    ) is None


def test_battery_discovery_prefers_native_fronius_signed_power_over_net_power_helper() -> None:
    native = SimpleNamespace(
        domain="sensor",
        entity_id="sensor.solarnet_power_flow_power_battery",
        attributes={"unit_of_measurement": "W", "friendly_name": "Power battery"},
    )
    helper = SimpleNamespace(
        domain="sensor",
        entity_id="sensor.energy_battery_net_power",
        attributes={"unit_of_measurement": "W", "friendly_name": "Battery net power"},
    )
    hass = SimpleNamespace(states=SimpleNamespace(async_all=lambda: [helper, native]))

    discovered = discover_entities(hass)

    assert discovered[ROLE_BATTERY_POWER] == native.entity_id
    assert discovered.get(ROLE_PV_POWER) != native.entity_id


def test_fronius_battery_standby_binary_sensor_is_discovered() -> None:
    standby = SimpleNamespace(
        domain="binary_sensor",
        entity_id="binary_sensor.fronius_battery_standby",
        attributes={"friendly_name": "Battery standby"},
    )
    other = SimpleNamespace(
        domain="binary_sensor",
        entity_id="binary_sensor.inverter_standby",
        attributes={"friendly_name": "Inverter standby"},
    )
    hass = SimpleNamespace(states=SimpleNamespace(async_all=lambda: [other, standby]))

    assert discover_battery_standby_entity(hass) == standby.entity_id
