## v0.4.6 — Calendar-aware multi-horizon load forecasting and weather diagnosis

- [x] Retain detailed normalized household samples for 45 days and compact 15-minute base/total/EV profiles for 400 days.
- [x] Backfill compatible v0.4.5 recent samples into the compact archive once on upgrade.
- [x] Separate non-EV base load from total household load so EV charging is not double-counted in battery planning.
- [x] Add seasonal analogues, weekday/weekend grouping and Austrian statutory public-holiday matching.
- [x] Add Niederösterreich (AT-12) regional calendar default, St Leopold school-free-day classification and Friday/Monday bridge-day matching.
- [x] Publish 24-hour quarter-hour, 72-hour hourly and rolling seven-day daily household-load forecast horizons.
- [x] Keep forecast computation and upgrade backfill away from Home Assistant's event loop.
- [x] Expose GeoSphere request and parse diagnostics, including endpoint/model, coordinates, requested/returned parameter names, HTTP status, timestamps and usable point count.
- [x] Distinguish unavailable weather data from an empty PV-physics conversion.
- [ ] Import official NÖ school-break date ranges or a configured HA calendar entity so semester, Easter, summer, autumn and Christmas holidays can be learned separately.
- [ ] Chronologically replay at least a full annual cycle and report MAE, RMSE, bias and interval coverage by season/day class before trusting multi-day load estimates.

# Development roadmap

## v0.4.5 — 24-hour economic planning in Shadow

- [x] Add an opt-in, read-only 24-hour battery dispatch planner with 96 quarter-hour steps.
- [x] Align the learned total-household-load profile and quarter-hour PV forecast profile.
- [x] Account for configured import price, feed-in compensation, variable grid fees, round-trip efficiency and battery-throughput wear.
- [x] Enforce configured usable capacity, maximum AC charge/discharge rates, soft reserve and terminal SoC not below the initial SoC.
- [x] Compare the schedule against a no-battery baseline and expose costs, savings, throughput, terminal SoC and an hourly schedule.
- [x] Keep missing/invalid forecast and battery inputs explicit; no synthetic zero values or device commands.
- [x] Require fresh total household-load samples (1 hour), battery SoC (15 minutes) and PV forecast retrieval (6 hours).
- [x] Run the optimizer outside Home Assistant's event loop and discard results calculated with superseded settings.
- [ ] Validate model assumptions against the actual Fronius GEN24/Reserva settings, measured usable capacity and manufacturer limits.
- [ ] Add chronological replay/backtests against real household/PV history before trusting projected savings.
- [ ] Add time-varying Austrian tariffs, tax/network-charge components and monthly capacity-charge optimization.

## v0.4.4 — Activate PV forecast runtime and strengthen learning diagnostics

- [x] Connect the cache-aware Helios/GeoSphere provider to every coordinator cycle without coupling forecast failures to live metering.
- [x] Expose calculated PV forecast values separately from user-mapped external forecast sensors.
- [x] Publish forecast source, status, attribution, coverage, next-hour power and only genuinely available P10/P90 bands.
- [x] Tie forecast-verification snapshots to stable source retrieval times to prevent repeated polls from creating duplicate samples.
- [x] Verify stored forecasts against local PV measurements and expose source/lead-time accuracy metrics.
- [x] Report only valid household-load observations as learning samples and expose next-hour empirical ranges, confidence and support days.

## v0.4.3 — Battery telemetry reliability

- [x] Give battery power an independent freshness limit (default 15 minutes) so slower battery telemetry is not rejected by the 120-second grid/PV/EV threshold.
- [x] Expose actionable diagnostics for unmapped, missing, unavailable, stale, invalid, unsupported-unit and out-of-range source readings.
- [x] Add regression coverage for delayed battery updates, W/kW conversion and conditional configuration.


## v0.3.0 — Sensor configuration and observability

- [x] Opt-in heuristic entity discovery; explicit entity mappings remain authoritative.
- [x] Independent sign conventions for grid, household, battery and EV power.
- [x] Strict W/kW/MW and Wh/kWh/MWh conversion; invalid SoC values are rejected.
- [x] Per-role freshness, plausibility and source diagnostics.
- [x] Runtime sensors for data quality, mapping coverage, optimizer state and last recommendation.
- [x] Versioned learning samples so pre-normalization data is not mixed into new training.

## v0.4.0 — Grid flow balance and robust setup

- [x] Separate grid import and export sensors with independent sign conventions.
- [x] Retain the former signed grid sensor as a compatibility fallback.
- [x] Derive household load from inverter production + grid import - grid export.
- [x] Optional battery charge/discharge correction for inverter measurements upstream of battery flow.
- [x] Move freshness and plausibility controls into the behavior page, removing the separate page that failed during setup.
- [x] Add regression coverage for household-load balance and missing-input handling.

## v0.4.1 — Configuration cleanup and reliability

- [x] Remove duplicate legacy-grid sign settings when dedicated import/export sensors are mapped.
- [x] Show battery and EV-specific corrections only when the corresponding power sensor is mapped.
- [x] Disable EV baseline subtraction by default and guard optional corrections against missing sensors.
- [x] Remove tariff inputs that are not yet used by an implemented calculation.
- [x] Normalize and validate persisted numeric, enum and entity options before saving.
- [x] Replace the final options step with the documented data-only create-entry result and reload lifecycle.
- [x] Add German and English field-level explanations for units, sign conventions, calculation effects and safe defaults.

## v0.1.0 — Safe foundation

- [x] Home Assistant UI setup and post-setup options flow.
- [x] Heuristic entity discovery with user override.
- [x] Centralized state collection and local rolling history.
- [x] 15-minute grid-import tracking with data-quality checks.
- [x] Transparent household-load learning with explicit fallbacks.
- [x] Monitor and Shadow modes.
- [x] Unit and Home Assistant import/compatibility tests.
- [ ] Validate discovery and mappings against the actual installation's entity registry.
- [ ] Add end-to-end Home Assistant config-flow and unload/reload tests.

## v0.2.0 — PV forecast and verification

- [x] Direct GeoSphere C-LAEF forecast ingestion with cached requests and deterministic fallback.
- [x] Physics-based PV conversion with two roof-plane configurations and inverter constraints.
- [x] Optional Helios Forecast service integration.
- [x] Fixed-lead forecast snapshots and local PV measurement verification, now wired into the live coordinator.
- [x] MAE, RMSE, bias and WAPE metrics grouped by source and forecast horizon, exposed as runtime sensor diagnostics.
- [ ] Convert GeoSphere ensemble percentiles into calibrated PV P10/P50/P90 scenarios.
- [ ] Add real-data residual calibration after sufficient verified samples.
- [ ] Validate forecast values against the actual Fronius PV measurements and installation geometry.

## v0.3.0 — Consumption and mobility

- [x] Separate household base load from EV charging in the learned base profile; retain total household load for battery planning.
- [x] Add holiday and seasonal load profiles with DST regression tests (v0.4.6; official school-break periods remain open).
- [ ] Track Volkswagen telemetry freshness and vehicle availability.
- [ ] Add ID.4 consumption-per-kilometre learner.
- [ ] Add manual trip entry with distance, departure time and target SoC.
- [ ] Predict recurring travel without overriding explicit trips.

## Next — Austrian tariff and whole-home cost model

- [ ] Add time-varying hourly import/export price inputs and forecast confidence/staleness checks.
- [ ] Model energy taxes and variable network charges separately from capacity charges.
- [ ] Model the actual DSO-assigned grid capacity and monthly peak tariff, using verified billing intervals.
- [ ] Backtest the battery planner against the measured household and PV history with chronological train/test splits.
- [ ] Extend the horizon to 48–72 hours only after the 24-hour model is validated.
- [ ] Add explicit EV charging demand, departure deadlines and ID.4 mobility requirements before optimizing wallbox energy.
- [ ] Publish explainable schedules without device commands.

## v0.5.0 — EV-only automatic control

- [ ] Validate go-e APIv2 capabilities and HA control entities on the actual installation.
- [ ] Build a control capability matrix and exclusive-writer guard.
- [ ] Implement safe current-limit/pause control with minimum-current and phase constraints.
- [ ] Respect trip deadlines and manual vehicle settings.
- [ ] Add stale-data stop behavior, acknowledgement, manual override and control audit log.
- [ ] Enable only after shadow-mode acceptance and a hardware-in-the-loop test.

## v0.6.0 — Fronius reserve and peak-shaving coordination

- [ ] Identify the exact GEN24/Reserva Modbus capabilities and existing native operating constraints.
- [ ] Keep backup reserve and native Fronius protections authoritative.
- [ ] Calculate dynamic reserve as a recommendation first.
- [ ] Add bounds, hysteresis, rate limits and read-back verification before any writable control.
- [ ] Do not use ordinary AC power limits as a substitute for dynamic export limiting.

## Release gates

No automatic-control mode may be enabled until all of the following pass:

- Unit and integration tests.
- Historical replay covering sunny, cloudy, winter and high-load periods.
- Correct sign and unit validation for every mapped meter.
- Measured sensor update and availability behavior on the target installation.
- Explicit user confirmation of DSO capacity and tariff values.
- Actuator capability and bound checks against actual firmware.
- Safe behavior under Home Assistant restart, network loss and backup operation.
