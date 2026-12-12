# Home Energy Manager (HEMS)

**A local-first, forecast-aware Home Assistant energy-management integration.**

HEMS is being developed for a coordinated home energy system built around a Fronius GEN24/Reserva battery, a go-e charging station and Volkswagen vehicle telemetry. Its goal is to make PV production, household demand, battery state, EV charging and grid-capacity costs visible in one place, then develop safe, explainable optimization on top. Device-level protections remain in the native Fronius and go-e systems.

> **Current status — v0.4.6 alpha / read-only**
>
> - Home Assistant UI setup with German and English guided configuration.
> - Separate import and export power sensors plus inverter AC production power; household demand is derived from the energy balance. A legacy signed grid sensor remains a fallback.
> - Centralized data collection, 45-day detailed history, 400-day compact daily load archive and quarter-hour grid-import estimates.
> - Calendar- and season-aware household base-load forecasting: 15-minute resolution for 24 hours, hourly for 72 hours and daily summaries for a rolling seven-day horizon.
> - Separate base-load and total-load training profiles so EV charging can be removed from the base forecast without losing the total load needed by battery planning.
> - Austrian public-holiday and bridge-day classification, with Lower Austria (AT-12) as the default regional calendar and St Leopold (15 November) identified as a regional school-free day.
> - Two configurable PV array planes, installation coordinates, tilt/azimuth, system losses, module temperature coefficient, NOCT and inverter AC clipping.
> - Active Helios/GeoSphere PV forecast runtime, separate from optional mapped forecast sensors, with source, coverage, provenance, a 24-hour quarter-hour profile and available confidence bands.
> - Opt-in 24-hour Shadow battery planning using a deterministic dynamic-programming optimizer, 96 quarter-hour steps, explicit tariff/battery assumptions, reserve and efficiency limits, and battery wear cost.
> - Direct GeoSphere Austria C-LAEF weather ingestion with an ensemble-median model and deterministic fallback; optional Helios Forecast integration when its service is installed.
> - Expanded GeoSphere diagnostics on the PV forecast status entity: request model, parameters, coordinates, HTTP status, returned parameter names, timestamps, parsed weather-point count and conversion result.
> - Fixed-lead PV forecast verification against locally measured PV power, with source/horizon MAE, RMSE, bias and WAPE metrics once sufficient samples exist.
> - Explicit per-entity mapping, opt-in discovery, independent flow directions, configurable freshness and plausibility limits, and runtime health diagnostics.
> - Independent battery-power freshness (default 15 minutes) for slower Fronius battery telemetry, with source status, unit and age exposed on the battery entities.
> - **No device control is enabled.** Fronius, go-e and Volkswagen entities are read-only inputs.

## Design principles

1. **One writer per control point.** HEMS will be the sole high-level controller for each writable entity. Native inverter, battery, backup and EVSE protections remain authoritative.
2. **Local-first and failure-safe.** A forecast provider outage must not compromise local electrical protections.
3. **Measure before controlling.** Sign conventions, sensor freshness, 15-minute aggregation and device capabilities must be validated before enabling automation.
4. **Optimize total cost, not self-consumption alone.** Import energy, feed-in remuneration, monthly capacity charges, battery wear and mobility requirements belong in one objective.
5. **Learn transparently.** Baselines and later ML models must be measurable, versioned and promoted only after time-ordered backtests.
6. **Keep setup simple.** A short first-run flow is followed by a guided sensor map, optional automatic discovery, a clearly described grid reference and the PV installation model.

## Installation

### HACS custom repository

1. In Home Assistant, open **HACS → Integrations → ⋮ → Custom repositories**.
2. Add **https://github.com/GerMorg/HEMS** with category **Integration**.
3. Install **Home Energy Manager** and restart Home Assistant.
4. Open **Settings → Devices & services → Add integration** and search for **Home Energy Manager**.
5. Complete the setup. Open the integration's **Configure** dialog to map grid import, grid export and inverter AC power, review flow directions, configure grid reference, freshness/plausibility limits and PV geometry. Automatic entity discovery is disabled until explicitly enabled.

The repository is not yet in the default HACS catalog. Install it as a custom repository until it is published there.

### Manual installation

Copy the folder **custom_components/home_energy_manager** into the Home Assistant configuration directory under **custom_components/**, restart Home Assistant, then add the integration from **Settings → Devices & services**.

## First configuration

The initial setup does not require credentials or direct device API access. HEMS reads existing Home Assistant entities. Its setup assistant reports whether HACS, Fronius, go-e, Volkswagen and optional forecast components are detected; it provides guidance for optional components but does not silently install third-party integrations or add-ons.

Map the dedicated grid-import sensor, grid-export sensor and inverter AC production-power sensor. HEMS calculates household demand as **inverter production + grid import − grid export**; a separate household-load sensor is no longer required. The former single signed grid sensor remains available as a compatibility fallback. Each flow direction, freshness limit and power plausibility threshold is configurable. Battery power has its own freshness limit (default 15 minutes), independently of grid/PV/EV power, because battery telemetry can update less frequently. Options irrelevant to sensors that are not mapped are hidden; the old signed grid meter is shown only when separate import/export sensors are not used. An optional battery-flow correction subtracts positive battery charging power and adds discharging power when the inverter measurement represents PV generation before battery flow. Optionally, EV charging can be subtracted from the learned non-EV base-load series only; the displayed total household demand is unchanged. This correction is off by default and is offered only when a wallbox power sensor is mapped.

The initial 10 kW grid reference is a configurable planning placeholder for Shadow recommendations, not a statement of the binding capacity assigned by the DSO. Confirm the permitted value with the network operator. The economic planner is separately opt-in and requires contract-specific variable import price, feed-in compensation, variable grid fees and confirmed battery capacity/power limits.

## Household-load learning and calendar

HEMS stores recent five-minute samples for 45 days and folds compatible observations into local-day profiles with 96 quarter-hour slots. These compact aggregates are retained for 400 days, so learning can compare the current period with earlier seasons without keeping an entire year of high-frequency raw data. Existing valid v0.4.5 samples are folded into the archive once when the integration upgrades.

The model predicts the **non-EV base load** where a valid go-e charging sensor is mapped and the EV-subtraction option is enabled. The total household-load profile is kept separately for the 24-hour battery planner. Forecast horizons are exposed on the learning-status sensor: 24 hours at 15-minute resolution, 72 hours hourly, and a rolling seven-day load outlook as daily energy summaries. The longer load horizon is historical/statistical; it does not pretend the GeoSphere weather data extends beyond its roughly 60-hour model horizon.

Calendar matching uses Austrian statutory public holidays, seasonal grouping, weekday/weekend, common adjacent bridge days, All Souls, regional patron days and standard regional school-holiday periods (autumn, Christmas, semester, Easter, Pentecost and summer). The default region AT-12 is Niederösterreich, suitable for Wartmannstetten. St Leopold (15 November) is marked as a Lower Austria/Vienna regional school-free day, not as a nationwide statutory public holiday. The date rules represent the standard school calendar; school-type exceptions, locally declared one-off closure days and annual special arrangements still require a configured calendar feed. Dates are used only to select learning analogues, never to initiate device control. P10/P50/P90 are empirical historical ranges and are not calibrated probability guarantees.

## PV forecast model

The live HEMS coordinator schedules PV forecast retrieval as a separate background task at most once per minute; it never waits for the weather network request. Source adapters retain their longer refresh intervals (15 minutes for Helios; up to 150 minutes for GeoSphere). A provider timeout or outage therefore does not delay grid, battery or household measurements.

The direct GeoSphere source uses the current C-LAEF AlpeAdria forecast models. HEMS converts global horizontal irradiance into plane-of-array irradiance for up to two separately configured roof planes, estimates module temperature using ambient temperature and NOCT, applies the configured temperature coefficient and system losses, sums the arrays and optionally clips output to the inverter's AC limit. The calculation is an engineering model, not a guarantee of actual production; shading, snow, soiling, curtailment and site-specific effects still matter.

The ensemble route currently uses the median weather inputs for the PV point forecast and falls back to the deterministic model if the ensemble endpoint is unavailable. It does **not** yet turn GeoSphere P10/P90 weather members into calibrated PV confidence bounds. P10/P90 PV energy is shown only when the selected Helios source actually provides valid bounds. Forecast snapshots are checked against locally measured PV power; repeated 15-second coordinator polls reuse the source retrieval timestamp so the same forecast is not stored repeatedly. Source/horizon MAE, RMSE, bias and WAPE are exposed after sufficient verified samples, but are not used to automatically bias-correct forecasts.

Helios Forecast is optional. When available and source mode is set to Auto, HEMS prefers its local Home Assistant service; otherwise it requests GeoSphere directly. GeoSphere requests use the configured installation coordinates. The forecast source, update status, coverage and any provider error are exposed for diagnosis. The detailed request diagnostics are available as `forecast_weather_diagnostics` on the `HEMS PV forecast status` entity. They distinguish HTTP/API failures, missing or renamed parameters, an empty weather response and a PV-physics conversion failure.

## 24-hour economic planning (Shadow only)

The optional planner aligns a 24-hour learned household-load profile and PV production profile into 96 quarter-hour slots. A deterministic dynamic-programming model evaluates battery charge/discharge decisions under the configured usable capacity, maximum AC charge/discharge power, soft HEMS reserve, round-trip efficiency and battery-throughput wear cost. It compares a no-battery baseline with the planned schedule and exposes estimated energy costs, expected battery throughput, terminal state of charge, peak import and a 24-row hourly schedule.

The planner is disabled by default. To enable it, open **Settings → Devices & services → Home Energy Manager → Configure → Shadow economics and battery model**. Use actual contract values: import energy price, net feed-in compensation and any additional variable grid charges. Enter usable battery capacity and the lower permitted AC power limits for the battery/inverter. The 0.05 €/kWh battery-wear default is only a placeholder and should be replaced with a supported estimate.

A plan is published only when the latest valid total-household-load sample is no older than one hour, battery SoC is no older than 15 minutes, the PV forecast retrieval is no older than six hours, all 96 quarter-hour points are complete and aligned, and load-model confidence is at least 40%. Missing or stale inputs produce an explicit unavailable status rather than a schedule based on assumed zero values. The optimizer runs in Home Assistant's executor, not on the main event loop.

The model currently assumes constant import/export prices across the 24-hour horizon. It does not yet model hourly dynamic tariffs, monthly capacity charges, fixed fees, tax tiers or explicit trip deadlines. The HEMS soft reserve is not the native Fronius backup reserve. The schedule is a cost estimate only: no service calls or device commands are generated, and the starting SoC must be restored by the end of the planning horizon.

## Operating modes

- **Monitor:** collect data and expose measurements.
- **Shadow:** additionally calculate non-binding peak-shaving recommendations.
- **Automatic control:** not implemented; all current releases are read-only.

The current quarter-hour figure is a live estimate based on fresh, validated HEMS sensor samples. Completed intervals are retained for HEMS-observed peak tracking only when sample coverage is sufficient and there is no material sampling gap. This avoids treating a partial interval after a restart as a valid HEMS interval. It is not an official DSO billing value: the monthly maximum may have occurred before HEMS was installed, and legally relevant settlement values must come from the network operator's smart-meter data.

## Entities

HEMS creates a single Home Assistant device containing net grid power, separate grid import/export power, inverter production, calculated household load, battery and vehicle measurements; mapped external PV forecasts and separate HEMS-calculated today/tomorrow forecasts; next-hour PV output, 24-hour profile coverage, provenance and available Helios confidence bands; current quarter-hour average and HEMS-observed monthly peak; learned household-load forecasts and confidence; the 24-hour Shadow economic plan status, baseline/optimized costs, estimated cost difference, battery throughput, ending SoC and peak import; forecast verification metrics; setup status; operating mode; and maintenance controls.

## Data retention and privacy

HEMS stores compact measurement and forecast-verification history locally in Home Assistant's storage directory. Five-minute raw samples and PV verification data are retained for 45 days; compact quarter-hour daily load profiles are retained for 400 days. No HEMS-operated cloud service is used. PV forecast requests send the configured location coordinates to GeoSphere Austria; household sensor histories and device credentials are not sent to GeoSphere by HEMS.

## Development

- Pure calculation, solar modelling and forecast verification live in **custom_components/home_energy_manager/hem_core/** so they can be tested independently of Home Assistant.
- Home Assistant-specific code lives in **custom_components/home_energy_manager/**.
- Run **pip install -r requirements-test.txt**, then **ruff check .** and **pytest**.
- See **docs/ARCHITECTURE.md** and **docs/ROADMAP.md**.

## Current limitations

This is a safe read-only foundation, not yet the full autonomous energy optimizer. Historical Home Assistant Recorder backfill, a validated installation-specific entity map, ID.4 trip planning, time-varying Austrian tariffs, monthly capacity-charge optimization, weather-ensemble-derived PV confidence bands, automatic PV forecast calibration and device actuation remain future work. The initial real installation must be checked for correct entity IDs, units, sign conventions, sensor freshness, PV geometry and DSO limits before using Shadow recommendations as operational guidance.
