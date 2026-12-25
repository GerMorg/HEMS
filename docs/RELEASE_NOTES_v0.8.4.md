# v0.8.4 — Total-load-aware PV dispatch

## Correction

The Global Optimizer now calculates conservative PV surplus from the learned total-household-load forecast, including EV consumption. The separately derived household base load remains the reference for limiting Reserva discharge to household demand.

Previously, the optimizer used the base-load forecast for PV surplus even though the economic battery planner used total load. During an active EV charging session this could overstate available PV surplus and request unnecessary forced Reserva charging.

## Safety and compatibility

- No new configuration options, entity mappings, or sensors.
- Manual urgent trip priority is unchanged.
- ID.4 SoC remains planning-only.
- GO-E live telemetry remains authoritative during EV charging.
- Existing Fronius interlocks, bounds, write verification and baseline restoration are unchanged.
- Hardware validation remains required before enabling additional autonomous behavior.

## Regression coverage

The actuator adapter test now asserts that the total-load forecast is passed to the Global Optimizer, while the independent household-base-load path remains available for discharge protection.
