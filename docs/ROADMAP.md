## v0.6.5 — Fronius battery idle-state handling

- [x] Prefer the native signed Fronius Power battery source over derived net_power helpers during automatic entity discovery.
- [x] Add an optional Fronius Battery standby binary-sensor mapping with a strict 60-second freshness requirement.
- [x] Substitute 0 W only when standby is freshly and explicitly on and the measured battery-power value is missing or older than 60 seconds; do not infer zero from SoC or reserve settings.
- [x] Expose measured, measured-stale and verified-standby-zero modes and their source ages in HEMS data quality.
- [x] Keep go-e PV telemetry blocked for stale battery power unless the explicit standby fallback is valid; add regression tests and update setup/documentation.
- [ ] On the installed GEN24, compare native Power battery, Battery standby, SoC, grid power and HEMS battery resolution through minimum-SoC and active charging/discharging transitions.

## v0.6.4 — Correct PV semantics and confirmed go-e data feed

- [x] Make Monitor, Shadow and Active available in the runtime selector and synchronize the actuator lifecycle immediately on mode changes.
- [x] Define PV power as generator production; prefer and validate Fronius GEN24 SolarNet Power photovoltaics instead of total inverter AC output.
- [x] Automatically include signed battery power in household load whenever a battery source is configured; withhold load when required battery telemetry is invalid or stale.
- [x] Isolate historical samples and forecast verification to PV/battery normalization version 4 so previous inverter-AC values do not contaminate learning or forecast metrics.
- [x] Route go-e set_pv_data to the APIv2 config entry belonging to the mapped charger, validate consistent same-device mappings and retain explicit acknowledgement/error diagnostics.
- [x] Update guided configuration, source diagnostics, README and architecture documentation; add regression tests for modes, PV mapping, battery balancing and go-e acknowledgement.
- [ ] Verify on the installed hardware that SolarNet Power photovoltaics represents generator-only production and that battery charge/discharge sign matches the live Fronius values.
- [ ] Verify go-e pgrid/ppv/pakku values and acknowledgement in ECO and Next Trip with the vehicle connected, then compare them to the go-e diagnostic sensors and physical grid meter.
- [ ] Hardware-test Active mode transitions, control-baseline restoration, Next Trip rollover, wallbox clock/timezone/DST, phase switching and ID.4 acceptance.

## v0.6.0 — Guarded EV and Fronius control

- [x] Add an opt-in control adapter that defaults to disabled and uses existing go-e and official Fronius Home Assistant entities.
- [x] Keep go-e PV/grid/battery telemetry on a separate four-second keepalive, without increasing the 15-second history sampling rate.
- [x] Use signed net-grid import/export for 15-minute peak metering and EV current-headroom calculations.
- [x] Add a repeated-transition weekday/weekend ID.4 mobility learner and a one-off distance/departure trip service.
- [x] Use go-e ECO/PV-surplus mode by default and native Automatic Stop only when departure/forecast targets and current grid headroom are valid.
- [x] Add Fronius battery discharge power limiting only; require the official integration's automatic power-limit fallback and native 15-minute heartbeat.
- [x] Keep Fronius AC limit, grid charging, native minimum reserve and Backupcontroller controls outside HEMS write ownership.
- [x] Add conservative PV-overflow simulation to shift available Reserva energy into a connected ID.4 before forecast export, bounded by configured battery reserve, battery discharge limit and EV headroom.
- [x] Persist original control values before writing and restore them on control disable or integration unload.
- [x] Add pure-control regression coverage for reserve protection, signed-grid headroom, charging losses, mobility learning and solar-overflow energy shifts.
- [ ] Verify all mapped entity IDs and power-flow sign conventions on the physical installation.
- [ ] Verify the official Fronius 15-minute auto-revert heartbeat and go-e five-second PV-data timeout on the installed firmware.
- [ ] Validate solar-overflow shifting with live battery power and DSO meter data; retain ECO fallback if battery discharge does not supply the EV load.
- [ ] Run shadow-only operation through representative sunny/cloudy days and compare quarter-hour means against DSO settlement data before enabling active control.

## v0.5.0 — Trustworthy quarter-hour metering and lean entities

- [x] Replace sample-count averaging with time-weighted trapezoidal integration of grid import.
- [x] Hold interval-edge readings only when the edge gap is at most 120 seconds; reject the whole interval after any larger sampling gap.
- [x] Publish a mean-to-date and a separate end-of-interval projection; withhold both when measurements are stale or have a material gap.
- [x] Base Shadow peak-shaving candidates on the projected 15-minute mean rather than instantaneous grid power.
- [x] Mark new completed intervals with an aggregation version and exclude legacy unweighted means from the new monthly peak.
- [x] Preserve existing raw measurements and learned profiles; discard only an incompatible in-progress legacy grid interval.
- [x] Reduce the sensor catalogue from 61 to at most 27 descriptions; expose detailed diagnostics as attributes and create optional entities only for mapped sources.
- [x] Remove only exact retired/unconfigured HEMS sensor IDs from the current config entry's entity registry.
- [x] Add regression tests for irregular sample cadence, long gaps, stale data, projection, legacy peak exclusion and sensor cleanup.
- [ ] Validate quarter-hour values against a full month of Fronius/DSO smart-meter readings before any live control.
- [ ] Add actual peak-shaving control only after the control adapter and native fail-safe behavior are separately verified.

## v0.4.8 — Preserve PV installation coordinates

- [x] Keep latitude and longitude in the allowed persisted options instead of dropping them during normalization.
- [x] Preserve coordinates as optional until the PV forecast step is submitted, allowing Home Assistant's configured location to remain the initial fallback.
- [x] Validate finite WGS84 coordinate values without silently manufacturing 0,0 or clamping invalid input to another location.
- [x] Add full-flow regression coverage for forecast submission, final save and reopening the forecast options.
- [x] Keep the weather coverage check unchanged; coordinates must be corrected, not the GeoSphere coverage bounds.

## v0.4.7 — Austrian school-break learning and GeoSphere observability

- [x] Add rule-based school-break classification for Austrian autumn, Christmas, semester, Easter and summer periods, with state-specific summer and semester groups.
- [x] Add All Souls' school-free day classification while retaining Saturday/Sunday as separate day classes.
- [x] Set Lower Austria as the configured home region and migrate the former unknown default without overwriting an explicitly selected different state.
- [x] Expose GeoSphere endpoint/model, request coordinates, parameters, HTTP response metadata, returned fields, timestamp/feature counts, parsed points, cache age and conversion count.
- [x] Distinguish an unavailable weather response from valid weather that produces no PV conversion output.
- [x] Keep all forecasts and day-classification logic read-only; no device commands or write permissions.
- [ ] Verify and tune standard school-date rules against each annual official school calendar and support school-type exceptions via a dedicated HA calendar.
- [ ] Validate long-horizon demand estimates against at least one full year of actual household measurements.

## v0.6.2 — go-e phase-aware EV charging

- [x] Reuse the go-e APIv2 integration's native `psm` select entity; no private API client or modification of the go-e integration is required.
- [x] Set phase preference to automatic (`psm=0`) in PV ECO mode so the wallbox retains its native surplus thresholds and phase-switch behavior.
- [x] Prefer one-phase grid top-up when it can meet the departure deadline; promote to three phases when one phase is too slow and live grid headroom supports three-phase minimum current.
- [x] Keep the previous configured phase count as a compatibility fallback when no phase-mode entity is mapped.
- [x] Capture and restore the original phase preference with the other HEMS setpoints; require the mapped select to expose the live `0/1/2` options.
- [ ] Verify phase preference read-back, safe relay transition, supported firmware/charger hardware, and ID.4 acceptance during real charging before active control is enabled.

## v0.6.1 — Overnight departure charging and live setpoint capabilities

- [x] Support next-calendar-day departures within the next 24 hours using the go-e native Automatic Stop time-of-day target.
- [x] Calculate the earliest grid top-up window from required AC energy, configured phases and live grid-safe current instead of relying only on a fixed lead time.
- [x] Use the live go-e amp NumberEntity min/max/step, including dynamic mca/ama and 16 A adapter limits; quantize current downward only.
- [x] Validate every numeric setpoint against the current Home Assistant min/max/step and every select option against the entity's advertised options.
- [x] Restore captured setpoints through the same live capability validation used for normal writes.
- [x] Add regression coverage for overnight deadlines, longer charge duration, minimum current, stepped current values and invalid number ranges.
- [ ] Verify on the installed go-e firmware that Automatic Stop interprets an earlier time-of-day as the next local-day departure; confirm target energy, stop-time read-back and wallbox clock/timezone/DST alignment with Home Assistant.
- [ ] Hardware-test current changes when mca/ama, a 16 A adapter, cable limit, charger derating and household load headroom change while the car is charging.

# Development roadmap

## v0.6.3 — Unified operating mode and PV-aware Next Trip

- [x] Use one three-state operating-mode selector: Monitor, Shadow and Active.
- [x] Migrate the former explicit automatic-control opt-in to Active and remove the duplicate activation setting from saved options and UI.
- [x] Keep the go-e PV-surplus switch and four-second PV/grid/battery feed active in native Next Trip as well as ECO.
- [x] Reuse the planner's deadline and live-headroom conditions for entering and leaving Next Trip; fall back to ECO whenever grid top-up is no longer needed or cannot be verified safe.
- [x] Show friendly names together with exact entity IDs for mapped and discovered sensor/control entities in the setup flow.
- [x] Add regression coverage for legacy mode migration and the Next Trip PV-data keepalive.
- [ ] Verify next-day Next Trip rollover, charger clock/timezone/DST, PV/Grid handoff, phase switching and ID.4 acceptance on the installed hardware.


## v0.4.6 — Calendar-aware load learning and forecast reliability

- [x] Keep five-minute raw telemetry for short-term PV verification and current freshness checks.
- [x] Build validated UTC-aligned quarter-hour household-load profiles and retain them for up to 730 days.
- [x] Preserve base household load and total household load including EV charging as separate profile channels.
- [x] Learn Austrian statutory public holidays, weekend, bridge-day and selected state patron/school-free-day profiles.
- [x] Add an optional read-only Home Assistant calendar for school holidays and household absences.
- [x] Generate 24-hour 15-minute, 72-hour hourly and seven-day daily household-demand forecasts.
- [x] Expose profile history span, profile count, calendar status, forecast support and aggregate horizon energy.
- [x] Preserve the last successful GeoSphere model response after transient failures for a bounded nine-hour stale-cache window.
- [x] Expose specific GeoSphere request/parser/coverage/cache/PV-conversion errors rather than one generic unavailable reason.
- [x] Add regression coverage for holiday selection, calendar events, two-year learner inputs, quarter-hour aggregation, DST and stale weather cache behavior.
- [ ] Validate long-horizon demand estimates against at least one full year of actual household measurements.
- [x] Add standard multi-week Austrian school-holiday periods automatically; retain an optional HA calendar for school-specific exceptions and one-off closures.
- [ ] Validate forecast quality against the actual installation and tune confidence thresholds based on chronological replay.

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
- [x] Derive household load from PV-generator production + grid import - grid export; automatically include signed battery power when a battery is configured.
- [x] Automatically include signed battery power when a home battery is configured; require valid battery power before deriving household load.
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

- [ ] Separate household base load from EV charging in all supported sensor configurations.
- [x] Add Austrian statutory holiday, regional school-free day, bridge-day and seasonal load profiles with DST regression tests.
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
