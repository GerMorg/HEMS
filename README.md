# Home Energy Manager (HEMS)

**A local-first, forecast-aware Home Assistant energy-management integration.**

HEMS is being developed for a coordinated home energy system built around a Fronius GEN24/Reserva battery, a go-e charging station and Volkswagen vehicle telemetry. Its goal is to make PV production, household demand, battery state, EV charging and grid-capacity costs visible in one place, then develop safe, explainable optimization on top. Device-level protections remain in the native Fronius and go-e systems.

> **Current status — v0.6.14 alpha / opt-in guarded control (hardware validation pending)**
>
> - Home Assistant UI setup with German and English guided configuration.
> - Separate import and export power sensors plus true PV-generator production; for Fronius GEN24 use SolarNet Power photovoltaics, never total inverter AC output. A legacy signed grid sensor remains a fallback.
> - Centralized data collection, 45-day raw measurement history, two-year compact quarter-hour consumption profiles and time-weighted grid-import intervals.
> - Calendar- and season-aware household-load forecasts: 15-minute steps for 24 hours, hourly energy estimates for 72 hours and daily estimates for the next seven days, with confidence/support diagnostics.
> - Two configurable PV array planes, installation coordinates, tilt/azimuth, system losses, module temperature coefficient, NOCT and inverter AC clipping.
> - Active Helios/GeoSphere PV forecast runtime, separate from optional mapped forecast sensors, with source, coverage, provenance, a 24-hour quarter-hour profile and available confidence bands.
> - Opt-in 24-hour Shadow battery planning using a deterministic dynamic-programming optimizer, 96 quarter-hour steps, explicit tariff/battery assumptions, reserve and efficiency limits, and battery wear cost.
> - Direct GeoSphere Austria C-LAEF v2 weather ingestion with ensemble-median and deterministic fallback; the last successful weather response is retained for up to nine hours after a transient outage, with specific errors exposed in PV forecast diagnostics. Optional Helios Forecast remains supported.
> - Fixed-lead PV forecast verification against locally measured PV power, with source/horizon MAE, RMSE, bias and WAPE metrics once sufficient samples exist.
> - Explicit per-entity mapping, opt-in discovery, independent flow directions, configurable freshness and plausibility limits, and grouped runtime diagnostics. Optional source sensors are created only when mapped.
> - Independent battery-power freshness (default 15 minutes) for slower Fronius battery telemetry, with source status, unit and age exposed on the battery entities.
> - Austrian statutory public holidays, regional patron/school-free days, standard state-specific school breaks (autumn, Christmas, semester, Easter, Pentecost and summer), bridge days and an optional read-only Home Assistant calendar for local exceptions or household absences.
> - Time-weighted 15-minute grid-import metering: trapezoidal integration between samples, conservative rejection after material gaps, a live mean-to-date and a projected quarter-hour mean for Shadow peak-shaving recommendations.
> - Lean sensor inventory: core measurements, key forecasts and outcome metrics remain separate entities; intermediate values are grouped as attributes and retired HEMS entity IDs are removed safely.
> - **Opt-in active control (disabled by default):** guarded go-e ECO/PV-surplus and overnight departure charging (live min/max/step aware), automatic phase selection for PV ECO and deadline-aware 1-/3-phase selection for grid top-up, supervised GO-e Default/Basic charging with manual-trip priority (full verified charger current, three phases when available, and intentional override of the configured grid-import target inside the departure window), Fronius battery-discharge release above the configured protection reserve, GO-e setpoint readback with bounded timeout and transition-aware baseline restoration.

## Manual departure priority

A manually submitted ID.4 journey has the highest EV planning priority, but
that does not mean charging immediately at maximum power. HEMS first calculates
the remaining AC energy, the time to departure, the live charger/adapter current
range and the available phase options. It prefers one phase and the lowest
current that can reach the target with a 15% duration reserve and a 15-minute
margin; it selects three phases only when one phase cannot meet the deadline.
Before the calculated grid top-up window, native ECO/PV-surplus operation
remains active. Inside the window, HEMS uses native go-e Next Trip / Automatic
Stop wherever the deadline remains achievable. The configured grid-import
target is exceeded only when the minimum current needed for the manual trip is
higher than verified grid headroom. The go-e hardware/adapter current ceiling
and configured Fronius battery protection reserve are never overridden.

GO-e Default/Basic is now an emergency best-effort fallback only: it is selected
when even the maximum verified charger current and available phases cannot meet
the requested deadline through Next Trip. It remains bounded by the charger-side
DWO energy ceiling and supervised against the ID.4 SoC. The vehicle's last valid
cloud snapshot may be used for up to 24 hours; if older than 15 minutes, the first
DWO tranche is limited to 5 kWh and HEMS waits for a newer VW snapshot before
extending it. The go-e session-energy counter must remain fresh. If DWO/session
telemetry or a usable vehicle snapshot is unavailable, HEMS reports the specific
blocking condition rather than claiming that charging is active. Once a manual
trip enters Next Trip or the supervised fallback, the chosen mode and phase count
are latched for that trip to prevent repeated ECO/Default/Next Trip switching.
The latch ends when the target is reached, the trip expires or safety inputs
become invalid.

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
5. Complete the setup. Open the integration's **Configure** dialog to map grid import, grid export and PV-generator production (for Fronius GEN24: SolarNet Power photovoltaics), review flow directions, configure grid reference, freshness/plausibility limits and PV geometry. Automatic entity discovery is disabled until explicitly enabled.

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

Map the dedicated grid-import sensor, grid-export sensor and the actual PV-generator production sensor. **For a Fronius GEN24 with Reserva, use `SolarNet Power photovoltaics` (usually `sensor.solarnet_power_photovoltaics`). Do not select `SolarNet Power AC` or total inverter AC output: it can include power supplied by battery discharge, which is not PV generation.** The coordinator detects the common Fronius total-AC channel and marks it invalid as a PV source instead of silently reporting it as solar production. HEMS calculates household demand as **PV generation + grid import − grid export**. When a home battery is mapped, HEMS automatically also subtracts positive battery charging power and adds battery discharge (negative value). For Fronius GEN24, enable the native signed `Power battery` entity from SolarNet Power Flow in the Fronius device's entity list first (it is disabled by default), then map it here instead of a calculated `net_power` helper made from separate charge/discharge sensors; the native power-flow endpoint updates every 10 seconds, while a template/helper may not refresh when its result stays unchanged. Map the optional Fronius `Battery standby` binary sensor as well: only a fresh, explicit standby state allows HEMS to substitute 0 W for a missing or stale battery-power reading. HEMS never infers zero power from SoC or the minimum reserve alone. If standby is off, unavailable or stale, the measured battery power remains required for control. The former single signed grid sensor remains available as a compatibility fallback. Each flow direction, freshness limit and power plausibility threshold is configurable. Battery power has its own freshness limit (default 15 minutes) independently of grid/PV/EV power. The previous manual battery-flow checkbox has been removed; the energy balance is now derived consistently from the configured sources. Optionally, EV charging can be subtracted from the learned non-EV base-load series only; the displayed total household demand is unchanged.

The initial 10 kW grid reference is a configurable planning placeholder for Shadow recommendations, not a statement of the binding capacity assigned by the DSO. Confirm the permitted value with the network operator. The economic planner is separately opt-in and requires contract-specific variable import price, feed-in compensation, variable grid fees and confirmed battery capacity/power limits.


### Fronius PV source and battery balance

On hybrid GEN24 systems, the channel named **SolarNet Power AC** is total AC output and can include battery discharge. HEMS therefore requires the separate **SolarNet Power photovoltaics** channel for PV production. If that PV entity is not yet listed after installing the Fronius integration overnight, allow the inverter to start providing PV data after sunrise and refresh/reload the entity list; Home Assistant may not expose some PV power-flow entities while the PV generator is inactive. HEMS preserves the explicit mapping selected by the user, so change the PV mapping in Configure if it still points to a total-AC channel. The PV generation sensor then correctly reads zero/unknown when there is no solar production, even if the battery is supplying AC power.


### Fronius battery flow when the battery is idle

The official Fronius integration exposes the signed `Power battery` power-flow sensor and a `Battery standby` binary sensor. Enable the native `Power battery` sensor in the Fronius device's entity list and map it as HEMS battery power; its raw convention is discharge positive and charging negative. In the HEMS behavior step, select **Charging is negative**; HEMS then normalizes it internally to charging positive and discharging negative. Do not use an intermediate template or `net_power` helper if the native signed sensor is available. Such helpers can retain an old timestamp when their inputs continue reporting the same unchanged value, because Home Assistant templates are not triggered by `last_reported` alone.

Optionally map `Battery standby` in the HEMS entity setup. If this binary sensor is freshly reported as `on`, HEMS may use 0 W when the battery-power input is older than 60 seconds or unavailable. The standby signal itself must be no older than 60 seconds. A fresh `off`, `unknown`, `unavailable` or stale standby state does not permit the substitution: HEMS then requires fresh measured battery power for go-e PV telemetry. A low SoC, configured minimum reserve or old non-zero reading never proves zero power. The HEMS data-quality attributes expose the effective mode (`measured`, `measured_stale` or `verified_standby_zero`), the raw sensor age and the standby-state age.

### go-e PV telemetry diagnostics

The go-e set_pv_data values are short-lived charger inputs (five-second timeout); HEMS refreshes them every four seconds only while Active, ECO or Next Trip is confirmed, grid/PV measurements are fresh and the vehicle is connected. Open **HEMS data quality → attributes → goe_pv_telemetry** to inspect whether data are acknowledged, waiting for the vehicle, blocked by stale measurements, rejected or errored. The last_payload records signed pgrid, PV-generation ppv and battery pakku values together with the target config entry. In WAN mode the go-e APIv2 service intentionally rejects or skips the data update while no vehicle is connected. This is expected, not evidence that the periodic HEMS metering coordinator is broken.

## PV forecast model

The live HEMS coordinator schedules PV forecast retrieval as a separate background task at most once per minute; it never waits for the weather network request. Source adapters retain their longer refresh intervals (15 minutes for Helios; up to 150 minutes for GeoSphere). A provider timeout or outage therefore does not delay grid, battery or household measurements.

The direct GeoSphere source uses the current C-LAEF AlpeAdria forecast models. HEMS converts global horizontal irradiance into plane-of-array irradiance for up to two separately configured roof planes, estimates module temperature using ambient temperature and NOCT, applies the configured temperature coefficient and system losses, sums the arrays and optionally clips output to the inverter's AC limit. The calculation is an engineering model, not a guarantee of actual production; shading, snow, soiling, curtailment and site-specific effects still matter.

The ensemble route currently uses the median weather inputs for the PV point forecast and falls back to the deterministic model if the ensemble endpoint is unavailable. It does **not** yet turn GeoSphere P10/P90 weather members into calibrated PV confidence bounds. P10/P90 PV energy is shown only when the selected Helios source actually provides valid bounds. Forecast snapshots are checked against locally measured PV power; repeated 15-second coordinator polls reuse the source retrieval timestamp so the same forecast is not stored repeatedly. Source/horizon MAE, RMSE, bias and WAPE are exposed after sufficient verified samples, but are not used to automatically bias-correct forecasts.

Helios Forecast is optional. When available and source mode is set to Auto, HEMS prefers its local Home Assistant service; otherwise it requests GeoSphere directly. GeoSphere requests use the configured installation coordinates. The forecast source, update status, coverage and any provider error are exposed for diagnosis.

## 24-hour economic planning (Shadow and Active)

The optional planner aligns a 24-hour learned household-load profile and PV production profile into 96 quarter-hour slots. A deterministic dynamic-programming model evaluates battery charge/discharge decisions under the configured usable capacity, maximum AC charge/discharge power, soft HEMS reserve, round-trip efficiency and battery-throughput wear cost. It compares a no-battery baseline with the planned schedule and exposes estimated energy costs, expected battery throughput, terminal state of charge, peak import and a 24-row hourly schedule.

The planner is disabled by default. To enable it, open **Settings → Devices & services → Home Energy Manager → Configure → Shadow economics and battery model**. Use actual contract values: import energy price, net feed-in compensation and any additional variable grid charges. Enter usable battery capacity and the lower permitted AC power limits for the battery/inverter. The battery capacity and maximum discharge settings are also conservative limits for optional battery-to-EV solar-overflow shifting. The 0.05 €/kWh battery-wear default is only a placeholder and should be replaced with a supported estimate.

A plan is published only when the latest valid total-household-load sample is no older than one hour, battery SoC is no older than 15 minutes, the PV forecast retrieval is no older than six hours, all 96 quarter-hour points are complete and aligned, and load-model confidence is at least 40%. Missing or stale inputs produce an explicit unavailable status rather than a schedule based on assumed zero values. The optimizer runs in Home Assistant's executor, not on the main event loop.

The model currently assumes constant import/export prices across the 24-hour horizon. It does not yet model hourly dynamic tariffs, monthly capacity charges, fixed fees, tax tiers or explicit trip deadlines. The HEMS soft reserve is not the native Fronius backup reserve. The schedule is a cost estimate only: no service calls or device commands are generated, and the starting SoC must be restored by the end of the planning horizon.

## Operating modes

The single **Operating mode** selector controls both HEMS behavior and permission to write to devices:

- **Monitor:** collect data and expose measurements only. No recommendations or device writes.
- **Shadow:** calculate non-binding peak-shaving and economic recommendations. No device writes.
- **Active:** calculate the same recommendations and permit the separately mapped go-e/Fronius control loops. This is opt-in; the default is Monitor. There is no second activation switch, so the selected mode is the single source of truth.

When Active is selected, HEMS uses existing go-e and official Fronius entities only. The go-e APIv2 PV-data service is fed every four seconds in both ECO and Next Trip while the vehicle is connected. HEMS resolves and passes the exact go-e config-entry ID associated with the mapped charger entities, so multiple go-e instances cannot receive an ambiguous service call. Next Trip retains PV-surplus charging and adds grid energy as late as possible to meet the departure target. HEMS enters Next Trip only when its calculated top-up window is due, and returns to ECO when the target is met, the departure plan expires or safe grid headroom can no longer be verified. Scheduled grid charging requires the same-device go-e `adi` adapter status to be present and available. The mobility learner waits for repeated weekday/weekend connection transitions before predicting routine departures; a one-off trip can be registered with the HEMS `plan_trip` service.

Departure charging uses native go-e Next Trip, including next-local-day deadlines within 24 hours, only with a fresh signed 15-minute net-grid projection and current EV power. HEMS calculates the required start window from energy and safe charging current, and enforces the live go-e amp entity min/max/step (mca/ama and adapter limits). When Next Trip reports that the deadline is infeasible, HEMS switches to go-e Default/Basic mode (`lmo=3`), disables the PV-surplus-only switch (`fup=off`) and starts immediately at the highest verified safe current. Since Default/Basic has no native departure/energy stop, this fallback uses the last valid ID.4 SoC snapshot up to 24 hours old and requires both native go-e APIv2 entities: `wh` (session energy since the car connected) and `dwo` (wallbox charging-energy ceiling in Wh). The go-e `wh` counter must be fresh. If the ID.4 snapshot is older than 15 minutes, the first DWO energy tranche is limited to 5 kWh; only after that ceiling is reached and a genuinely newer ID.4 SoC report arrives may HEMS authorise another bounded portion. This prevents a repeated cached VW value from being mistaken for a live measurement. The user's pre-existing DWO limit is never raised or disabled while HEMS owns the charger; its original value is restored after leaving Default/Basic. If the DWO/WH entities, their readback or a usable vehicle estimate are unavailable, the fallback is blocked and HEMS remains in ECO rather than enabling unbounded Default charging. Manual-trip target SoC is fixed when the trip is submitted and no longer moves upward as the car charges. The ID.4 trip-status entity exposes deadline feasibility, estimated charge duration, grid headroom, safe current ceiling, selected phase mode, session energy, DWO ceiling and any blocked fallback reason. The controller never exceeds the configured grid limit to promise an infeasible target. It does not automatically enable the separate go-e “continue ECO after target” option. Firmware rollover, go-e local clock/timezone/DST alignment and physical current behavior still require hardware validation.

**Fronius battery support:** HEMS may lower the battery discharge power limit when the conservative 24-hour PV outlook is below household demand and the battery SoC is below its protection target. It releases the limit for an imminent 15-minute grid peak. It never writes the inverter AC power limit, battery grid-charging mode, native minimum reserve or backup reserve. Active Fronius setpoints require the official integration's automatic-revert option; that integration already resends active limits on its 15-minute heartbeat.

**Battery-to-EV solar-overflow shifting:** with a connected car, a complete conservative PV P10/household-load P90 forecast, fresh battery/EV telemetry and configured usable battery capacity plus maximum battery discharge power, HEMS can schedule part of the stored energy into the ID.4 before the Reserva is forecast to fill and export. The transfer is limited to energy above the higher of the configured HEMS reserve and battery protection target, and to estimated battery discharge headroom. It never enables grid charging. Manual trips take priority.

The original mapped device values are persisted before the first write and restored when the operating mode leaves Active or the integration unloads. Next Trip energy/time/current baselines are restored only when HEMS actually leaves Next Trip; Default/Basic's DWO ceiling is kept active until the charger has first switched back to ECO or Next Trip. Steady ECO evaluations no longer reapply manual values every 15 seconds. GO-e setpoint writes are confirmed against the corresponding Home Assistant entity state (up to three seconds); a missing readback is reported as a failed write and triggers rollback/recovery. The GO-e entity readback and WH session counter are device-reported API values, not a physical meter validation of energy delivered to the battery. Separately, the HEMS data-quality sensor exposes go-e PV telemetry status, latest payload, last send attempt, last acknowledgement and errors as attributes. The `set_pv_data` API acknowledgement confirms receipt of PV/grid/battery telemetry, not physical energy flow; compare the reported values with go-e diagnostics and live meter readings. The go-e service sends PV telemetry only while the vehicle is connected in WAN mode. Hardware-in-the-loop validation against the physical GEN24/Reserva/go-e installation remains outstanding.

HEMS now time-integrates grid-import power between samples using trapezoidal interpolation. It publishes the measured mean-to-date and, separately, a projected quarter-hour mean that assumes the latest fresh reading continues until the interval ends. Both are withheld when data are stale or a material gap is detected. Completed quarter-hours are stored only when the interval is sufficiently covered by fresh samples (no sample or edge gap exceeds 120 seconds); legacy sample-count averages remain in storage but are excluded from the new monthly peak. These are HEMS estimates, not official DSO billing values: the monthly maximum may have occurred before HEMS was installed, and legally relevant settlement values must come from the network operator's smart-meter data.

## Entities

HEMS keeps a compact set of core measurement, forecast and planning entities: grid import/export/net power, PV and household load, configured battery/EV measurements, PV today/tomorrow and next-hour forecasts, current and projected quarter-hour import, observed monthly peak, next-hour learned demand and total-load energy outlooks, plus the optional Shadow cost difference. Forecast provenance, learning confidence/support, optimizer details, mapping health and source diagnostics are attributes on four diagnostic/status entities rather than dozens of standalone sensors. Battery/EV/forecast-source entities are created only when their inputs are mapped; optional entities that are no longer configured and explicitly retired HEMS entity IDs are removed from the entity registry on setup. The current sensor catalogue contains at most 28 descriptions, with fewer entities for installations that do not use every optional source.

## Data retention and privacy

HEMS stores compact measurement and forecast-verification history locally in Home Assistant's storage directory. The default retention window is 45 days. No HEMS-operated cloud service is used. PV forecast requests send the configured location coordinates to GeoSphere Austria; household sensor histories and device credentials are not sent to GeoSphere by HEMS.

## Development

- Pure calculation, solar modelling and forecast verification live in **custom_components/home_energy_manager/hem_core/** so they can be tested independently of Home Assistant.
- Home Assistant-specific code lives in **custom_components/home_energy_manager/**.
- Run **pip install -r requirements-test.txt**, then **ruff check .** and **pytest**.
- See **docs/ARCHITECTURE.md** and **docs/ROADMAP.md**.

## Current limitations

This is an alpha energy-management system, not a fully validated autonomous optimizer. Active control is disabled by default and has not yet been validated against the physical installation. Before enabling it, map the exact go-e and Fronius entities, enable Fronius auto-revert in the official integration, confirm battery/vehicle capacities and discharge limits, and check units, signs and source freshness. First verify quarter-hour HEMS estimates against DSO smart-meter readings and observe a period in Shadow mode. Remaining work includes Recorder backfill, hourly Austrian tariffs and capacity charges, broader weather-conditioned load learning, automatic PV residual calibration, measured battery-to-EV transfer efficiency and hardware-in-the-loop tests. The configured 10 kW grid reference is a planning input, not a confirmed legal billing threshold.

## EV mobility learning and manual trips

HEMS learns recurring ID.4 departures from the mapped go-e vehicle-connection
binary sensor and five-minute history samples. A connected-to-disconnected
transition marks a departure and stores the last valid SoC snapshot from before
unplugging. On return, reconnecting alone does not close the trip: the learner
waits for the next ID.4 SoC report whose entity timestamp is at or after the
reconnect event. Cached cloud values repeated by HEMS are never counted as new
measurements. This supports VW updates that arrive every 15 minutes or
considerably later without inventing a trip-end SoC. The learner needs at least
three repeated departures and three completed trips with valid post-reconnect
SoC changes. It separates weekdays from weekends and retains the underlying
local history in Home Assistant storage.

The ID.4 SoC sensor alone is not enough to infer when a journey starts or ends.
Map the go-e vehicle-connection entity as **EV connected** as well as the ID.4
SoC entity. In the EV status attributes, `departure_support` and
`completed_trip_support` show the evidence collected so far. Until the learner
has enough evidence, HEMS stays in ECO rather than inventing a departure plan.

For a one-off journey, HEMS now provides native dashboard inputs when an ID.4
SoC entity is mapped: **ID.4 Abfahrtsdatum**, **ID.4 Abfahrtszeit**, **ID.4 Streckenlänge**
(km), **ID.4-Fahrt planen**, **ID.4-Fahrtplan löschen** and the **ID.4 trip
planning status** sensor. Add a standard Home Assistant **Entities** card and
select these entities from the HEMS device. No separate input helpers, scripts,
custom Lovelace card or YAML configuration are required. The editable values
are stored in HEMS local Home Assistant storage and survive a restart. The plan
button remains clickable so it can explain missing prerequisites; date, time and
distance must still each be explicitly edited, and displayed defaults are never
silently submitted. Missing vehicle configuration or stale SoC is reported when
the action is pressed rather than silently greying out the button.

The same planning action remains available under **Settings → Developer Tools
→ Actions** as **HEMS: Außergewöhnliche ID.4-Fahrt planen**. A plan requires an
valid ID.4 SoC snapshot from the last 24 hours, plus a configured usable vehicle
battery capacity and consumption estimate. The snapshot timestamp and age are
stored with the plan so its starting estimate remains auditable. The departure target is calculated
from route energy plus the configured safety buffer; if it exceeds 100%, HEMS
reports insufficient range instead of presenting a capped target as sufficient.
The dashboard status distinguishes incomplete input, stale vehicle SoC,
insufficient range, a saved plan that still requires Active mode, and a plan
being handled by the EV controller. Device writes remain disabled in Monitor
and Shadow. **Active** is required for actual go-e charging control. Clearing a
manual trip returns planning priority to the learned mobility pattern.


## System design and control logic

Module map, priorities, learning conditions, safety gates and Mermaid flow diagrams: [`docs/SYSTEM_OVERVIEW.md`](docs/SYSTEM_OVERVIEW.md).
