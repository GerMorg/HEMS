"""Tests for explicit-versus-automatic entity mapping."""

from custom_components.home_energy_manager.discovery import resolve_entity_map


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
