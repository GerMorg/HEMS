from custom_components.home_energy_manager.hem_core.mobility import (
    required_ev_charge_shortfall_ac_wh,
)


def test_missing_hems_energy_ledger_blocks_grid_top_up() -> None:
    assert required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=4200,
        available_battery_energy_wh=None,
        confidence_pct=None,
        charging_efficiency_pct=90,
    ) is None


def test_route_energy_is_not_mistaken_for_a_wallbox_shortfall() -> None:
    # 4.2 kWh AC route requirement is about 3.78 kWh in the vehicle battery.
    # A confident ledger showing 28.5 kWh available means no grid top-up.
    assert required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=4200,
        available_battery_energy_wh=28_500,
        confidence_pct=95,
        charging_efficiency_pct=90,
    ) == 0


def test_hems_ledger_calculates_only_the_actual_energy_shortfall() -> None:
    # 4.2 kWh AC journey -> 3.78 kWh battery energy.
    # With 2.0 kWh already available, only 1.78 kWh battery / 90% is needed.
    shortfall = required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=4200,
        available_battery_energy_wh=2000,
        confidence_pct=95,
        charging_efficiency_pct=90,
    )
    assert shortfall is not None
    assert round(shortfall) == 1978


def test_low_confidence_or_invalid_efficiency_blocks_grid_top_up() -> None:
    assert required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=4200,
        available_battery_energy_wh=2000,
        confidence_pct=79,
        charging_efficiency_pct=90,
    ) is None
    assert required_ev_charge_shortfall_ac_wh(
        journey_ac_energy_wh=4200,
        available_battery_energy_wh=2000,
        confidence_pct=95,
        charging_efficiency_pct=70,
    ) is None
