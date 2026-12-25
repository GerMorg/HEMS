# v0.7.2 – single Reserva target and household-base-load forecast

## What changed

- The Global optimizer reuses the existing `battery_protect_soc_pct` option
  as its single Reserva soft target. The former second
  `global_optimizer_target_soc_pct` option is removed, so the global
  controller and legacy Fronius battery-protection rule cannot drift apart.
- The active PV-priority decision now uses the learned **household base-load**
  forecast (P90), not the all-in home-load profile. GO-E charging is therefore
  not learned as unavoidable household demand when the learning option is set
  to subtract wallbox power.
- For live battery protection with a connected EV, HEMS independently
  subtracts the fresh GO-E charging-power measurement from the current total
  house load. The long-term learning option does not control this live
  subtraction.
- If the live GO-E power, house-load balance, PV, grid or required battery
  telemetry is missing or stale, the allowed battery discharge cap fails
  closed to 0 kW.
- If a GO-E vehicle-connection entity is configured but stale or unavailable,
  it is treated as possibly connected while the Reserva is below target; the
  battery discharge cap is 0 kW until the connection and load telemetry are fresh.
- The existing 25% household headroom, target hysteresis, WChaMax scaling,
  safe paired Fronius limit transitions, PV-only forced charging and manual
  trip priority remain in place.

## Configuration

- Set one shared **Battery protection / global optimizer target SoC** in the
  Battery control options. The duplicate target field has been removed.
- Set **Subtract wallbox power from household base load** when the learned
  home-load signal includes GO-E charging; this keeps the forecast used for
  PV-priority decisions focused on non-EV household demand.
- Map a fresh GO-E charging-power sensor. The live controller subtracts its
  measured power automatically whenever the car is connected.
- Keep the integration in **Active** and explicitly enable the Global
  optimizer. Fronius auto-revert and the native WChaMax reference sensor
  remain mandatory for forced dispatch.

Hardware-in-the-loop validation against the actual GEN24, Reserva and GO-E
installation is still required before unattended operation.
