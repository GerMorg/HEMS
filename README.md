# Home Energy Manager (HEMS)

**A local-first, forecast-aware Home Assistant energy-management integration.**

HEMS is being developed for a coordinated home energy system built around a Fronius GEN24/Reserva battery, a go-e charging station and Volkswagen vehicle telemetry. Its goal is to make PV production, household demand, battery state, EV charging and grid-capacity costs visible in one place, then develop safe, explainable optimization on top. Device-level protections remain in the native Fronius and go-e systems.

> **Current status — v0.4.7 alpha / read-only**
>
> - Home Assistant UI setup with German and English guided configuration.
> - Separate import and export power sensors plus inverter AC production power; household demand is derived from the energy balance. A legacy signed grid sensor remains a fallback.
> - Centralized data collection, 45-day raw measurement history, two-year compact quarter-hour consumption profiles and quarter-hour grid-import estimates.
> - Calendar- and season-aware household-load forecasts: 15-minute steps for 24 hours, hourly energy estimates for 72 hours and daily estimates for the next seven days, with confidence/support diagnostics.
> - Two configurable PV array planes, installation coordinates, tilt/azimuth, system losses, module temperature coefficient, NOCT and inverter AC clipping.
> - Active Helios/GeoSphere PV forecast runtime, separate from optional mapped forecast sensors, with source, coverage, provenance, a 24-hour quarter-hour profile and available confidence bands.
> - Opt-in 24-hour Shadow battery planning using a deterministic dynamic-programming optimizer, 96 quarter-hour steps, explicit tariff/battery assumptions, reserve and efficiency limits, and battery wear cost.
> - Direct GeoSphere Austria C-LAEF v2 weather ingestion with ensemble-median and deterministic fallback; the last successful weather response is retained for up to nine hours after a transient outage, with specific errors exposed in PV forecast diagnostics. Optional Helios Forecast remains supported.
> - Fixed-lead PV forecast verification against locally measured PV power, with source/horizon MAE, RMSE, bias and WAPE metrics once sufficient samples exist.
> - Explicit per-entity mapping, opt-in discovery, independent flow directions, configurable freshness and plausibility limits, and runtime health diagnostics.
> - Independent battery-power freshness (default 15 minutes) for slower Fronius battery telemetry, with source status, unit and age exposed on the battery entities.
> - Austrian statutory public holidays, regional patron/school-free days, standard state-specific school breaks (autumn, Christmas, semester, Easter, Pentecost and summer), bridge days and an optional read-only Home Assistant calendar for local exceptions or household absences.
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


## Household-load learning and forecast horizons

HEMS records a valid household-load observation every five minutes and folds the values into UTC-aligned quarter-hour profiles. Raw measurement samples remain available for 45 days for PV forecast verification and current data-quality checks; compact load profiles are retained for up to 730 days. Incomplete quarter-hours are not learned, missing channels remain unknown, and legacy samples from earlier normalization models are not mixed into current training.

The load learner uses the installation's Home Assistant timezone and distinguishes workdays, Saturdays, Sundays, Austrian statutory public holidays, bridge days, regional patron days and standard Austrian school-holiday periods. The state selection controls summer and semester-break groups; Niederösterreich is the default for this installation. The standard calendar includes autumn, Christmas, semester, Easter, Pentecost and summer breaks, plus All Souls' school-free day and the Lower Austrian 23 December Monday rule. It prefers matching day-class and season analogues, then falls back through broader work/non-work and weekday pools when special-day evidence is sparse. Seasonal analogues are weighted more slowly than generic fallbacks so last year's comparable season remains useful. The reported P10/P50/P90 values remain empirical historical ranges and are not calibrated probability guarantees.

The model publishes 15-minute demand estimates for the next 24 hours, hourly energy estimates for the next 72 hours and daily estimates across the next seven days. It maintains both a potentially EV-corrected base-load forecast and a separate total-household forecast including EV charging; the economic battery planner uses the total-demand series. The forecast horizons represent different levels of precision; they are not all treated as equally certain.

In the guided forecast options, select the Austrian federal state to align school-holiday and regional day-off rules. An optional Home Assistant calendar entity can add school-type exceptions, one-off closures, household holidays or absence periods. Use a dedicated calendar containing only full-day events intended to mark days off; timed appointments are intentionally ignored. Calendar outages do not stop consumption learning.

## Weather-provider diagnostics

The GeoSphere source refreshes at the provider cadence and no longer discards a previously successful response after a failed network refresh. A cached forecast is eligible for use for at most nine hours; beyond that it is rejected as unavailable. The PV forecast status exposes structured request diagnostics including model, endpoint, installation coordinates, requested/returned parameter names, HTTP status, response date, timestamp/feature counts, parsed weather-point count, cache age and PV-conversion count. It distinguishes unsupported location, missing/invalid weather parameters, request failures, stale cached weather and PV-conversion failures. These diagnostics are intended to make a local API/schema issue actionable rather than presenting every failure as the same generic status.

## First configuration

The initial setup does not require credentials or direct device API access. HEMS reads existing Home Assistant entities. Its setup assistant reports whether HACS, Fronius, go-e, Volkswagen and optional forecast components are detected; it provides guidance for optional components but does not silently install third-party integrations or add-ons.

Map the dedicated grid-import sensor, grid-export sensor and inverter AC production-power sensor. HEMS calculates household demand as **inverter production + grid import − grid export**; a separate household-load sensor is no longer required. The former single signed grid sensor remains available as a compatibility fallback. Each flow direction, freshness limit and power plausibility threshold is configurable. Battery power has its own freshness limit (default 15 minutes), independently of grid/PV/EV power, because battery telemetry can update less frequently. Options irrelevant to sensors that are not mapped are hidden; the old signed grid meter is shown only when separate import/export sensors are not used. An optional battery-flow correction subtracts positive battery charging power and adds discharging power when the inverter measurement represents PV generation before battery flow. Optionally, EV charging can be subtracted from the learned non-EV base-load series only; the displayed total household demand is unchanged. This correction is off by default and is offered only when a wallbox power sensor is mapped.

The initial 10 kW grid reference is a configurable planning placeholder for Shadow recommendations, not a statement of the binding capacity assigned by the DSO. Confirm the permitted value with the network operator. The economic planner is separately opt-in and requires contract-specific variable import price, feed-in compensation, variable grid fees and confirmed battery capacity/power limits.

## PV forecast model

The live HEMS coordinator schedules PV forecast retrieval as a separate background task at most once per minute; it never waits for the weather network request. Source adapters retain their longer refresh intervals (15 minutes for Helios; up to 150 minutes for GeoSphere). A provider timeout or outage therefore does not delay grid, battery or household measurements.

The direct GeoSphere source uses the current C-LAEF AlpeAdria forecast models. HEMS converts global horizontal irradiance into plane-of-array irradiance for up to two separately configured roof planes, estimates module temperature using ambient temperature and NOCT, applies the configured temperature coefficient and system losses, sums the arrays and optionally clips output to the inverter's AC limit. The calculation is an engineering model, not a guarantee of actual production; shading, snow, soiling, curtailment and site-specific effects still matter.

The ensemble route currently uses the median weather inputs for the PV point forecast and falls back to the deterministic model if the ensemble endpoint is unavailable. It does **not** yet turn GeoSphere P10/P90 weather members into calibrated PV confidence bounds. P10/P90 PV energy is shown only when the selected Helios source actually provides valid bounds. Forecast snapshots are checked against locally measured PV power; repeated 15-second coordinator polls reuse the source retrieval timestamp so the same forecast is not stored repeatedly. Source/horizon MAE, RMSE, bias and WAPE are exposed after sufficient verified samples, but are not used to automatically bias-correct forecasts.

Helios Forecast is optional. When available and source mode is set to Auto, HEMS prefers its local Home Assistant service; otherwise it requests GeoSphere directly. GeoSphere requests use the configured installation coordinates. The forecast source, update status, coverage and any provider error are exposed for diagnosis.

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

HEMS stores compact measurement and forecast-verification history locally in Home Assistant's storage directory. The default retention window is 45 days. No HEMS-operated cloud service is used. PV forecast requests send the configured location coordinates to GeoSphere Austria; household sensor histories and device credentials are not sent to GeoSphere by HEMS.

## Development

- Pure calculation, solar modelling and forecast verification live in **custom_components/home_energy_manager/hem_core/** so they can be tested independently of Home Assistant.
- Home Assistant-specific code lives in **custom_components/home_energy_manager/**.
- Run **pip install -r requirements-test.txt**, then **ruff check .** and **pytest**.
- See **docs/ARCHITECTURE.md** and **docs/ROADMAP.md**.

## Current limitations

This is a safe read-only foundation, not yet the full autonomous energy optimizer. Historical Home Assistant Recorder backfill, a validated installation-specific entity map, ID.4 trip planning, time-varying Austrian tariffs, monthly capacity-charge optimization, weather-ensemble-derived PV confidence bands, automatic PV forecast calibration and device actuation remain future work. The initial real installation must be checked for correct entity IDs, units, sign conventions, sensor freshness, PV geometry and DSO limits before using Shadow recommendations as operational guidance.
