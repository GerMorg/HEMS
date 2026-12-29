# Home Energy Manager (HEMS)

**A local-first, forecast-aware Home Assistant energy-management integration.**

HEMS is being developed for a coordinated home energy system built around a Fronius GEN24/Reserva battery, a go-e charging station and Volkswagen vehicle telemetry. Its goal is to make PV production, household demand, battery state, EV charging and grid-capacity costs visible in one place, then develop safe, explainable optimization on top. Device-level protections remain in the native Fronius and go-e systems.

> **Current status — v0.9.10 alpha / coordinated GO-E–Fronius fail-safe recovery (hardware validation pending)**
>
> - Home Assistant UI setup with German and English guided configuration.
> - Separate import and export power sensors plus true PV-generator production; for Fronius GEN24 use SolarNet Power photovoltaics, never total inverter AC output. A legacy signed grid sensor remains a fallback.
> - Centralized data collection, 45-day raw measurement history, two-year compact quarter-hour consumption profiles and time-weighted grid-import intervals.
> - Calendar- and season-aware household-load forecasts: 15-minute steps for 24 hours, hourly energy estimates for 72 hours and daily estimates for the next seven days, with confidence/support diagnostics.
> - Two configurable PV array planes, installation coordinates, tilt/azimuth, system losses, module temperature coefficient, NOCT and inverter AC clipping.
> - Active Helios/GeoSphere PV forecast runtime, separate from optional mapped forecast sensors, with source, coverage, provenance, a 24-hour quarter-hour profile and available confidence bands.
> - Opt-in 24-hour battery planning using a deterministic dynamic-programming optimizer, 96 quarter-hour steps, explicit tariff/battery assumptions, reserve and efficiency limits, and battery wear cost. The planner blends point forecasts with a conservative household-load P90 / PV P10 stress scenario, reports empirical-band and fallback coverage, and keeps stress/risk-adjusted metrics separate from point-forecast results. It runs in Shadow when enabled, or as a dependency of the Active Global Optimizer; planning remains read-only.
> - A unified **HEMS model runtime** diagnostic sensor reports whether PV forecasting, PV forecast verification, household-load learning, mobility learning, economic dispatch, the Global Optimizer and EV trip planning are running, warming up, disabled or waiting on dependencies.
> - Before forced PV-only battery charging, the Active Global Optimizer validates that the PV P10 and household-load P90 forecasts are timezone-aware, contiguous 15-minute series with matching slot timestamps; inconsistent forecasts block forced PV charging while battery protection remains active.
> - A time-matched economic DP schedule is authoritative for the next battery charge cap, including an explicit zero target. Missing or invalid schedules are diagnosed separately and use only the conservative PV-surplus fallback.
> - Foundational models (PV forecast, forecast verification, household-load learning, calendar features and mobility learning) run automatically; economic dispatch and the Global Optimizer remain explicitly opt-in. The registry exposes their effective runtime state instead of adding redundant enable switches.
> - Direct GeoSphere Austria C-LAEF v2 weather ingestion with ensemble-median and deterministic fallback; the last successful weather response is retained for up to nine hours after a transient outage, with specific errors exposed in PV forecast diagnostics. Optional Helios Forecast remains supported.
> - Fixed-lead PV forecast verification against locally measured PV power, with source/horizon MAE, RMSE, bias and WAPE metrics once sufficient samples exist.
> - Explicit per-entity mapping, opt-in discovery, independent flow directions, configurable freshness and plausibility limits, and grouped runtime diagnostics. Optional source sensors are created only when mapped.
> - Independent battery-power freshness (default 15 minutes) for slower Fronius battery telemetry, with source status, unit and age exposed on the battery entities.
> - Austrian statutory public holidays, regional patron/school-free days, standard state-specific school breaks (autumn, Christmas, semester, Easter, Pentecost and summer), bridge days and an optional read-only Home Assistant calendar for local exceptions or household absences.
> - Time-weighted 15-minute grid-import metering: trapezoidal integration between samples, conservative rejection after material gaps, a live mean-to-date and a projected quarter-hour mean for Shadow peak-shaving recommendations.
> - Lean sensor inventory: core measurements, key forecasts and outcome metrics remain separate entities; intermediate values are grouped as attributes and retired HEMS entity IDs are removed safely.
> - **Opt-in active control (disabled by default):** coordinated GO-E/Reserva allocation with confirmed Force State ownership, same-cycle Fronius decisions, grouped rollback and recovery blocking. Future-dated telemetry is rejected and Fronius setpoints require confirmed native readback. Guarded go-e ECO/PV-surplus and distance-based departure planning with a one-time ID.4 SoC planning snapshot, a persisted GO-E Wh target, and GO-E-only live charging feedback, Fronius battery-discharge release above the configured protection reserve, GO-e setpoint readback with bounded timeout and transition-aware baseline restoration.

## ID.4 battery baseline and trip priority

The configurable ID.4 baseline is an independent minimum battery level
(default 40%, adjustable from 20–80%). When the frozen planning snapshot is
more than one percentage point below that level, HEMS creates a non-urgent
recovery plan even when no journey is scheduled. It does not invent a
departure time: native PV ECO stays active while measured export or the
conservative next-hour PV forecast indicates surplus. Only when fresh PV,
household-load, GO-E and grid data show no likely surplus and sufficient
quarter-hour grid headroom may HEMS begin a maintenance tranche. It uses the
lowest supported current and the native GO-E DWO energy ceiling, supervised
by the fresh WH session-energy counter. Baseline-only maintenance does not
write GO-E Next Trip's stop-time parameter (att).

A manually submitted ID.4 journey has the highest EV planning priority.
HEMS converts the entered or learned distance into a conservative AC energy
requirement in Wh using configured consumption, charging efficiency and
buffer. For each new journey, it adds the required battery-side journey energy
on top of the configured baseline floor and reads the configured ID.4 SoC
once (maximum age 24 hours) together with the exact usable battery capacity.
If the snapshot already covers both the journey and baseline, no grid top-up
is planned. If the combined target exceeds usable capacity, HEMS caps it at
100% and exposes the reduced effective reserve floor; a journey that alone
exceeds the pack capacity is marked as not fully achievable.

The stored planning snapshot and energy ledger survive a Home Assistant
restart. Later ID.4 SoC/range/cloud-power updates are ignored while charging.
During a connected session, HEMS uses only the fresh GO-E session-energy
counter, current/connection telemetry and its own grid/PV/battery calculations.
Automatic and manual trips retain their real departure deadline and use the
lowest safe supported current/phase. A confirmed Next Trip plan is held for
the same trip across temporary ECO/Default recalculations; current is never
raised during the held plan and is reduced only when fresh grid headroom
requires it. Automatic/learned trips are never escalated to Default/Basic:
if the deadline becomes infeasible, the plan stays best-effort Next Trip and
is explicitly marked at risk. Default/Basic remains available only for an
explicitly prioritised manual emergency fallback, with fresh GO-E WH/DWO
supervision. For standalone baseline maintenance, Default/Basic remains a
separate lowest-current DWO-bounded tranche without a synthetic Next Trip
stop time. A stale, missing or decreasing GO-E session counter blocks further
baseline authorization rather than reusing a saved deficit as a live command.

**Fronius battery support:** HEMS may lower the battery discharge power limit when the conservative 24-hour PV outlook is below household demand and the battery SoC is below its protection target. It releases the limit for an imminent 15-minute grid peak. It never writes the inverter AC power limit, battery grid-charging mode, native minimum reserve or backup reserve. Active Fronius setpoints require the official integration's automatic-revert option; that integration already resends active limits on its 15-minute heartbeat.

**Battery-to-EV solar-overflow shifting:** this feature is temporarily not dispatched by v0.6.15. It needs a separately validated energy-transfer plan that accounts for the frozen trip target, GO-E session Wh and battery reserve. The ordinary EV live-control loop does not read ID.4 SoC and this feature will not reintroduce live vehicle-cloud feedback.

The original mapped device values are persisted before the first write and restored when the operating mode leaves Active or the integration unloads. Number, select and switch writes are normalized and idempotent: a value already matching the native entity is not re-sent. Next Trip energy/time/current baselines are restored only when HEMS actually leaves Next Trip; Default/Basic's DWO ceiling is kept active until the charger has first switched back to ECO or Next Trip. The Fronius global optimizer changes its numeric pair only when needed and disables the paired limit switches only around a real numeric change; it no longer cycles already-correct switches or restores/recaptures native baselines between managed optimizer actions. Native values are restored only when HEMS releases optimizer control. HEMS logs each confirmed GO-E mode transition with trip key, current, phase and decision reason. GO-e setpoint writes are confirmed against the corresponding Home Assistant entity state (up to three seconds); a missing readback is reported as a failed write and triggers rollback/recovery. The GO-e entity readback and WH session counter are device-reported API values, not a physical meter validation of energy delivered to the battery. Separately, the HEMS data-quality sensor exposes go-e PV telemetry status, latest payload, last send attempt, last acknowledgement and errors as attributes. The `set_pv_data` API acknowledgement confirms receipt of PV/grid/battery telemetry, not physical energy flow; compare the reported values with go-e diagnostics and live meter readings. The go-e service sends PV telemetry only while the vehicle is connected in WAN mode. Hardware-in-the-loop validation against the physical GEN24/Reserva/go-e installation remains outstanding.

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

## Global optimizer and Reserva priority

The 24-hour dynamic-programming battery schedule can now be used as the planning
layer for the opt-in **Global optimizer**. This is separate from the
read-only **Shadow economics** switch. The global optimizer only acts when
both the integration operating mode is **Active** and **Global optimizer in
Active** is enabled on the **Device control** options page.

The coordinated control follows four priorities:

1. A manual urgent ID.4 departure remains the highest EV priority. The stored
   trip energy shortfall is used; later ID.4 cloud SoC updates are not read by
   the live charging loop.
2. A projected 15-minute grid peak may use the Reserva only while its SoC is
   above the configured HEMS target plus a 2 percentage-point hysteresis.
   HEMS calculates the additional discharge needed to return below the
   configured safety threshold.
3. Below the Reserva target (default 55%), an attached EV may not use the
   battery as a buffer for short cloud gaps. HEMS caps battery discharge to
   the measured household base load plus a 25% margin, so normal household
   demand can still be supplied from the Reserva while extra EV charging is
   covered by the grid and the go-e can pause ECO. The live controller subtracts fresh GO-E charging power directly from the
   current total house load when the EV is connected. The
   **Subtract wallbox power from household base load** option prepares the
   learned base-load forecast for PV-priority decisions; it does not control
   the live load subtraction. PV-priority forecasting uses that non-EV base-load
   profile, never the all-in profile that can contain current EV charging.
   If GO-E power or the configured vehicle-connection state is missing, stale
   or invalid, the live battery discharge cap fails closed to 0 kW while the
   Reserva is below its target. When conservative PV P10 minus household-load P90
   indicates surplus over the next two hours and no EV shortfall is planned,
   HEMS can force a **PV-only** battery charge. The charger then receives only
   the surplus left after the Reserva has first access to PV.
4. Otherwise, native Fronius self-consumption and go-e ECO remain in control.

**Fronius entity mapping for global dispatch:** in addition to the existing
Battery discharge power limit and its enable switch, map Battery charge power
limit, its enable switch, and Battery grid charging. All five entities must
belong to the same Fronius inverter. HEMS automatically reads the native
**Battery power limit reference** (Modbus WChaMax) sensor from that same
inverter; enable this diagnostic sensor in the Fronius integration. It is the
percentage base for both signed power-limit entities. HEMS converts the
configured AC charge/discharge caps to that native percentage instead of
assuming the inverter's nominal 10 kW output is the battery reference. The
charge/discharge values use Fronius' signed semantics: a negative discharge
limit forces charging; a negative charge limit forces discharging. The
opposite-direction limit is set to the configured permitted maximum, not
unconditionally to 100%. PV-only forced charging is permitted only when the
mapped Battery grid charging switch is freshly confirmed OFF.
HEMS never changes that switch, because Fronius does not automatically revert
it on a Home Assistant outage. HEMS does not write Battery minimum reserve,
backup reserve, or inverter AC power limit.

The Global optimizer uses the existing **Battery protection target**
(`battery_protect_soc_pct`) as its single configurable soft SoC target; there
is no second global-optimizer target setting. It is not a new native Fronius
reserve. While an EV is connected, battery protection is entered below
target −1 percentage point and retained until SoC rises above target +1 point.
The native minimum and backup reserves remain authoritative. The 24-hour
economic DP schedule improves the decision when tariff data are configured,
but its absence does not prevent forecast-based safety and PV-priority control.
PV priority still requires fresh PV forecasts and an established learned-load
confidence of at least 40%. Fronius automatic power-limit fallback must be
enabled. Active dispatch is still an alpha feature and must be observed against
the physical installation before unattended operation.


### Forecast-based Reserva-first EV allocation (v0.9.6)

When the ID.4 trip plan shows no energy shortfall, or a fresh planning-only
vehicle snapshot confirms that the configured ID.4 baseline is already met,
the Global Optimizer may temporarily give the Reserva first access to PV.
The battery target is the greater of the configured Battery protection target
and the configured battery reserve plus the maximum cumulative forecast energy
deficit. It uses aligned conservative PV P10 and house-load P90 quarter-hour
profiles, requires at least 24 hours of coverage and uses up to 72 hours when
available. Charging power and round-trip efficiency are included; the derived
target is capped at 95%. Insufficient or misaligned storage forecasts retain the
configured target rather than inventing a larger requirement.

The two-hour conservative PV forecast informs the Reserva charging plan,
while the forecast-derived battery target sets the amount to recover. When the
trip and ID.4 baseline shortfall are both zero and measured Reserva SoC is below
target minus one percentage point, HEMS selects the GO-E APIv2 native
**Force State = Off** while ECO remains the selected charging mode. It keeps
the wallbox paused until measured Reserva SoC rises above target plus one
percentage point; a forecast of strong future surplus alone never releases
the pause. This separates forecast planning from proof that the battery has
actually received the energy. HEMS takes ownership only from a confirmed
**Neutral** state on the same physical charger, persists the original value
and restores it when a trip needs energy, the measured target is recovered,
the car disconnects or Active control is released. Existing manual Force
Off/On states and later user changes are not overwritten. The time-limited
five-minute stop service is not used.

A real journey shortfall remains ahead of battery-first allocation; the GO-E is
not held off for a planned journey that still needs energy. Unknown or stale
vehicle snapshots do not authorize a pause. ID.4 SoC remains planning-only and
is never used as live charging feedback. No new configuration option or sensor
entity is added; the existing HEMS model-runtime / EV-plan diagnostics expose
the calculated reserve target, forecast horizon, allocation decision and GO-E
Force State outcome. Battery-to-EV discharge shifting remains disabled.


### GO-E reserve-allocation recovery hardening (v0.9.7)

The optimizer now decides and applies the native GO-E Force State allocation
before subsequent GO-E baseline capture and schedule writes. This prevents a
later configuration/write failure from leaving an earlier Reserva-first hold
unreleased when the vehicle needs energy or the allocation decision changes.
The saved Force State is also released on missing GO-E mappings/services,
stale connection data and invalid phase-mode mappings. Failed restoration is
reported explicitly and retained for retry instead of being silently treated
as native ECO. A successful manual override remains untouched.

## Current limitations

This is an alpha energy-management system, not a fully validated autonomous optimizer. Active control is disabled by default and has not yet been validated against the physical installation. Before enabling it, map the exact go-e and Fronius entities, enable Fronius auto-revert in the official integration, confirm battery/vehicle capacities and discharge limits, and check units, signs and source freshness. First verify quarter-hour HEMS estimates against DSO smart-meter readings and observe a period in Shadow mode. Remaining work includes Recorder backfill, hourly Austrian tariffs and capacity charges, broader weather-conditioned load learning, automatic PV residual calibration, measured battery-to-EV transfer efficiency and hardware-in-the-loop tests. The configured 10 kW grid reference is a planning input, not a confirmed legal billing threshold.

## EV mobility learning and manual trips

HEMS learns recurring journeys from the GO-E vehicle-connection binary sensor
and the ID.4 odometer. A connected-to-disconnected transition records the
departure time and the last valid kilometre reading. Reconnecting marks the
return; the trip is completed only when a newer odometer report provides a
plausible positive distance. Odometer updates may arrive after reconnecting.
The learner requires at least three matching departures and three completed
trips, separates weekdays from weekends and uses median departure time and
distance. Until sufficient evidence exists, its state remains
`warming_up`; it does not invent a trip distance.

The ID.4 odometer is used only for mobility learning. For a new trip plan,
the ID.4 SoC may be sampled once (maximum age 24 hours) together with the
configured usable battery capacity to calculate whether a top-up is needed.
That Wh target is persisted for the trip. Subsequent ID.4 SoC, range and
vehicle-cloud power updates are never used as live charging feedback. The
mapped **vehicle-connected** binary sensor must come from the same GO-E APIv2
charger as the control entities; an ID.4/Volkswagen connection sensor is not
accepted for active regulation. If a
GO-E charging-power sensor is mapped, it must also belong to that same charger.
GO-E session WH is energy delivered since plug-in; it is not the energy
currently stored in the vehicle battery.

For a one-off journey, HEMS provides native dashboard inputs:
**ID.4 Abfahrtsdatum**, **ID.4 Abfahrtszeit**, **ID.4 Streckenlänge** (km),
**ID.4-Fahrt planen**, **ID.4-Fahrtplan löschen** and the **ID.4 trip planning
status** sensor. The form remains available without an ID.4 SoC entity, but
automatic scheduled grid top-up requires a fresh planning-only SoC snapshot
and the exact usable battery capacity. Configured consumption and the energy
buffer calculate the journey's battery-energy requirement; the snapshot then
determines only the deficit to add at the wallbox.

At the creation of a new trip energy plan, HEMS reads the planning-only
ID.4 SoC snapshot and configured usable battery capacity once, calculates the
battery-side shortfall and persists the resulting wallbox Wh target per trip.
If the available energy already covers the planned journey, the GO-E target is
0 Wh and HEMS leaves the charger in ECO rather than adding the full journey
energy. A missing/stale snapshot (older than 24 hours) or an unset capacity
blocks automatic grid top-up safely. During charging, the stored target is
immutable; live control uses GO-E session energy, connection/current telemetry
and HEMS grid/PV/battery measurements only. Default/Basic remains protected by
a fresh GO-E WH session counter and native DWO ceiling. Public charging or
other unobserved energy changes are not inferred from delayed vehicle cloud
data; a new trip plan takes a new snapshot. Battery-to-EV solar-overflow
shifting remains disabled pending separate validation. Device writes remain
disabled in Monitor and Shadow; **Active** is required for actual go-e
charging control.

## System design and control logic

Module map, priorities, learning conditions, safety gates and Mermaid flow diagrams: [`docs/SYSTEM_OVERVIEW.md`](docs/SYSTEM_OVERVIEW.md).
