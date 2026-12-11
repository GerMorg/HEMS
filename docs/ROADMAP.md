# Development roadmap

## v0.1.0 — Safe foundation

- [x] UI setup and post-setup options flow.
- [x] Heuristic entity discovery with user override.
- [x] Centralized state collection.
- [x] Local rolling history.
- [x] 15-minute grid-import tracking with data-quality checks.
- [x] Transparent weekday/hour household-load baseline.
- [x] Monitor and Shadow modes.
- [x] Unit tests for pure calculations and learner.
- [ ] Validate entity discovery against real Fronius, go-e and VW entity registries.
- [ ] Add end-to-end Home Assistant config-flow tests.

## v0.2.0 — Data quality and forecast integration

- Import historical Recorder samples for mapped entities when available.
- Add a diagnostics/setup health panel for stale, missing, contradictory and low-quality sensors.
- Add GeoSphere C-LAEF ingestion with a configurable installation coordinate and forecast cache.
- Read Helios Forecast output and compare the two forecast sources.
- Store forecast snapshots and measured PV output with curtailment/charge-limit flags.
- Add PV forecast error metrics and a conservative local residual calibration.
- Add explicit P10/P50/P90 handling where the upstream source provides ensembles.

## v0.3.0 — Consumption and mobility

- Separate household base load from EV charging.
- Improve weekday/weekend, holiday and seasonal load profiles.
- Add Volkswagen telemetry freshness tracking.
- Add ID.4 consumption-per-kilometre learner.
- Add manual trip entry with distance, departure time and target SoC.
- Predict recurring travel without overriding explicit trips.
- Add tests for DST, missing vehicle data and late trip changes.

## v0.4.0 — Cost optimizer in Shadow

- Add import and export price schedules.
- Model energy taxes and variable network charges separately from capacity charges.
- Model the actual DSO-assigned grid capacity and monthly peak tariff.
- Evaluate battery wear and round-trip efficiency.
- Add 48–72-hour receding-horizon optimization.
- Compare schedules with simple baselines using chronological replay/backtests.
- Publish explainable schedules without device commands.

## v0.5.0 — EV-only automatic control

- Validate go-e APIv2 capabilities and HA control entities on the actual installation.
- Build a control capability matrix and exclusive-writer guard.
- Implement safe current-limit/pause control with minimum-current and phase constraints.
- Respect trip deadlines and manual vehicle settings.
- Add stale-data stop behavior, acknowledgement, manual override and control audit log.
- Enable only after shadow-mode acceptance and a hardware-in-the-loop test.

## v0.6.0 — Fronius reserve and peak-shaving coordination

- Identify the exact GEN24/Reserva Modbus capabilities and existing native operating constraints.
- Keep backup reserve and native Fronius protections authoritative.
- Calculate dynamic reserve as a recommendation first.
- Add bounds, hysteresis, rate limits and read-back verification before any writable control.
- Do not use ordinary AC power limits as a substitute for dynamic export limiting.

## Release gates

No automatic-control mode may be enabled until all of the following pass:

- Unit and integration tests.
- Historical replay covering sunny, cloudy, winter and high-load periods.
- Correct sign and unit validation for every mapped meter.
- Measured sensor update and availability behavior on the target installation.
- Explicit user confirmation of DSO capacity and tariff values.
- Actuator capability and bound checks against actual firmware.
- Safe behavior under Home Assistant restart, network loss and backup operation.
