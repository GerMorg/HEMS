# HEMS architecture

## v0.9.10 GO-E Force State freshness

A persisted GO-E Force State baseline is only considered held, released or manually overridden after a fresh native state readback. A stale or unavailable state keeps the baseline durable and blocks further GO-E schedule writes until the current state can be verified. This prevents a delayed HA state from falsely confirming the Reserva-first hand-off or discarding a still-needed recovery value.

## Runtime boundaries

### Unified model runtime (v0.8.0)

The integration distinguishes **model enabled**, **model running** and **model ready**. Foundational PV, verification, household-load, calendar and mobility models run automatically when their data sources are available. The optional economic DP schedule is read-only and runs when Shadow economics is enabled or when the Active Global Optimizer requires it. The Global Optimizer remains opt-in and can write only in Active mode after its native Fronius interlocks pass.

The `HEMS model runtime` diagnostic sensor reports each model's effective state and the reason for any wait/block. It is an observability surface, not a second control path: it cannot grant device permissions, weaken freshness limits or override baseline recovery. Vehicle SoC remains planning-only; GO-E and HEMS-owned telemetry remain the live EV control evidence.




## v0.9.9 timestamp integrity and mobility boundary recovery

All live sensor ages now reject timestamps more than 60 seconds in the future.
This is applied to general numeric/binary sensor reads, EV connection state,
GO-E session energy, the Fronius battery power-limit reference and the
Fronius grid-charge interlock. A bounded 60-second allowance handles small
clock skew; future-dated readings cannot authorize charging or battery
dispatch.

The mileage learner now stores the GO-E entity's actual `last_changed`
timestamp separately from the time HEMS observed the state. Trip boundaries
therefore retain their real event time across a delayed coordinator poll or
HA restart. A pending return trip is closed before its open-trip record is
replaced when the first newer odometer report arrives at the next unplug
boundary. Unchanged odometer reports never count as completed trips.

Before an actuator treats a reported value as already applied, a
native HA state must be timestamped and no older than five minutes. This
covers idempotent no-op checks as well as native number min/max/step metadata
and the GO-E 16 A adapter indication. Fronius service writes are successful
only when the official Modbus refresh returns the requested entity value.

Regression coverage includes future and slightly skewed timestamps, stale
GO-E capability metadata/session authorization, Fronius post-write readback,
and delayed trip odometer/connection evidence. These are software-level
checks; sensor-clock behavior and trip evidence still require observation on
the installed HA instance.

Integration unload is now gated by actuator recovery. HEMS first disables new
control ownership and attempts to restore every saved GO-E/Fronius baseline.
If any restoration fails, the entity platforms remain loaded and the adapter
stays in a recovery-only state: subsequent coordinator cycles retry the
persisted baselines but do not issue new charging or battery-dispatch commands.
This closes the gap where an integration unload could discard its own retry
path while a device still held a HEMS setpoint.


## v0.9.8 coordinated GO-E / Fronius fail-safe

The actuator now distinguishes a requested EV/Reserva allocation from a
confirmed one. Reserva-first is effective only while the native GO-E Force
State reports the HEMS-owned hold. A manual Force State override, unavailable
selector, failed write or incomplete GO-E mode transition is never reported as
a successful allocation.

The coordinator classifies the GO-E result before calling Fronius and passes
the same-cycle confirmation explicitly. On a partial GO-E failure, the
actuator restores the persisted GO-E baselines as one recovery group,
including Force State, DWO, mode, current, phase and Next Trip setpoints.
When the mode itself succeeded but the requested Force State hand-off did
not, only the HEMS-owned hold is released; a manual Force On/Off is left
untouched.

If the EVSE state remains unconfirmed while the vehicle is connected or its
connection is uncertain, the Global Optimizer suppresses forced PV charging
and peak discharge. With valid measurements it limits battery discharge to
the separately measured non-EV household base load; stale or incomplete
connection/load telemetry produces a 0 kW allowance. If the Global Optimizer
is disabled or cannot safely manage the battery, the legacy Fronius policy is
not allowed to make an unsupported EV allocation assumption.

Fronius rollback retains its active-dispatch marker until every saved native
setpoint is verified restored. A failed restore is surfaced as
`baseline_recovery_blocked`; no new device writes are started until the
persisted baselines have been recovered. This is software-level failure
handling, not proof of correct physical device behavior.

The economic DP remains a read-only 24-hour schedule using the configured
flat import/export prices. A real time-variable Austrian tariff, network-fee
and capacity-charge model still requires a defined price data source and
chronological backtesting; it is deliberately not simulated from flat prices.


## v0.9.7 GO-E reserve-hold lifecycle recovery

The EV/PV allocation decision is now evaluated and its Force State ownership
transition is completed before ordinary GO-E baseline capture or schedule
setpoint writes. This keeps the control lifecycle coherent if a later
configuration check or device write aborts the cycle. Every early
configuration/availability exit that can occur before planning also attempts
to release a persisted optimizer-owned Force State hold. A failed restore is
returned as an explicit control error with the persisted recovery baseline
retained; no stale Force State is reported as successful native ECO. Existing
manual overrides remain authoritative. The GO-E selector is written through
the standard set-and-readback verification path.

## v0.9.5 actuator stability and idempotent writes

The actuator layer treats setpoints as desired states, not as commands to resend
on every coordinator refresh. Number values are normalized through the live
entity minimum, maximum and step before comparison. A matching number, select
option or switch state is a no-op; only an actual mismatch creates a Home
Assistant service call.

A confirmed GO-E Next Trip plan is latched to its persisted trip identity and
frozen energy target. Temporary ECO/Default recalculations do not disarm that
same trip while the car remains connected and fresh quarter-hour grid and
GO-E-power data confirm that the selected phase/current is safe. The held
current can only stay the same or decrease; it is never raised by the latch.
If the available headroom falls below the wallbox minimum, the latch releases
and the planner fails closed. A completed energy target or a changed trip
identity also ends the hold. ID.4 cloud SoC is not used as live feedback.

Automatic and learned trips stay in native Next Trip at the highest safe
supported current when the deadline becomes infeasible; the diagnostic marks
the target at risk instead of silently escalating to Default/Basic. The
supervised Default/Basic fallback remains available for an explicitly
prioritised manual emergency and standalone baseline maintenance, each with
its own DWO/WH supervision and no synthetic baseline stop time.

The Fronius Global Optimizer compares the complete numeric limit pair before
touching its paired enable switches. If the values already match, the switches
are not cycled. If a number really needs changing, only currently enabled
switches are disabled around that change and then restored to ON. Transitions
between two managed optimizer actions keep the original native baseline and
change the pair directly; native values are restored only when HEMS releases
optimizer control. Peak discharge and PV charge thresholds have release
hysteresis, preventing small quarter-hour/forecast fluctuations from repeatedly
entering and leaving the same optimizer action.

A GO-E mode transition is logged with its old/new mode, trip identity, source,
current, phase, held-plan state and decision reason. This provides a direct
control-decision trace alongside Home Assistant's entity activity log.

- **Home Assistant integrations remain the device-protocol adapters.** HEMS consumes their states and, only when explicitly enabled, writes a small set of existing go-e and official Fronius entities through Home Assistant services. It does not implement its own Fronius Modbus or go-e API client.
- **HEMS coordinator** resolves mappings, reads the latest state snapshot, feeds local history and updates the forecast provider.
- **Pure core (`custom_components/home_energy_manager/hem_core/`)** contains unit normalization, calendar classification, demand forecasting, solar geometry, PV conversion, forecast verification and the 24-hour battery dispatch solver. It remains importable independently of Home Assistant.
- **Local history** is persisted using Home Assistant's Store; no separate database service is required. Raw samples are saved hourly with a 45-day retention window. Compact quarter-hour load profiles are partitioned by UTC month, retained for up to 730 days and flushed every six hours or on unload; their month manifest is stored with the rolling history. Store serialization runs in the executor rather than on the metering event loop.
- **Platforms** publish the lean measurement/status sensors, one operating-mode selector and a safe rediscovery button. HEMSControlAdapter is a separate opt-in actuator layer; it creates no additional sensor entities.



## v0.9.6 forecast-based Reserva-first EV allocation

The Global Optimizer now shares one forecast-derived battery target with its
Fronius and GO-E decision paths. The target is the greater of the configured
Battery protection target and the battery reserve floor plus the maximum
cumulative energy deficit across the aligned conservative PV P10 / house-load
P90 profile. The profile must cover at least 24 hours; up to 72 hours are used
when both forecasts support it. The calculation respects quarter-hour energy,
configured Fronius charge-power limits and one-way storage efficiency. The
target is capped at 95%. Missing, low-confidence, stale or misaligned profile
coverage leaves the configured target unchanged.

When the EV planner has a known zero shortfall, or a fresh planning-only
ID.4 snapshot confirms that the independent baseline is already met and no
trip top-up is due, Reserva-first is entered when measured battery SoC is below
the forecast-derived target minus one percentage point. The two-hour
conservative PV forecast still determines the reserve target and informs
charge-power planning; it is not treated as proof that the battery has received
the forecast energy.

If Reserva-first is active, HEMS retains GO-E ECO as the operating mode but
selects native GO-E APIv2 Force State Off. This stops the EVSE from consuming
the available surplus while Fronius charges the battery or preserves native
self-consumption. The hold remains active until measured battery SoC rises
above target plus one percentage point, providing a 2-point entry/release
hysteresis and preventing a forecast-only release during cloud flicker. HEMS
only captures a same-device, enabled Force State select when its current value
is Neutral (0). The saved neutral baseline is persisted and restored on
trip-energy demand, measured target recovery, vehicle disconnect or release
of Active control. A pre-existing Force Off/On or a state changed externally
is treated as a user override, not overwritten. The short-lived stop-charging
service is deliberately not used.

Trip energy remains ahead of Reserva-first allocation; a known shortfall over
100 Wh releases the EVSE. A missing/stale ID.4 snapshot never counts as proof
that the vehicle is sufficiently charged. Vehicle SoC remains planning-only.
The model-runtime diagnostic reports the forecast target/source, coverage,
maximum deficit, short-term storable PV surplus, reserve-first decision and
GO-E Force State outcome. No new entities or duplicate settings are introduced.
This software logic is unit-tested; physical GO-E / GEN24 / Reserva validation
remains outstanding.

## v0.9.1 complete dispatch schedule integrity

Before the Global Optimizer accepts a current quarter-hour target, it validates
all 96 slots: timezone-aware timestamps, contiguous 15-minute intervals,
bounded finite charge/discharge and grid-import values, and no simultaneous
battery charging and discharging. A malformed future slot invalidates the
schedule as a whole.

The existing model-runtime diagnostics expose the current slot's accepted
charge target, discharge target, point grid import and stress grid import, plus
the number of validated slots. Discharge and grid-import targets remain
advisory in this release. Real-time peak support still uses measured quarter-
hour import projection; manual trip priority, SoC reserves, Fronius interlocks
and baseline recovery remain authoritative. No new entities or options are
introduced.

## v0.9.0 alpha forecast grid-import guard

The economic DP planner receives the already configured grid limit after the
HEMS safety margin. A battery-charge transition is accepted only when both the
point forecast and the conservative P90-load/P10-PV scenario remain within
that 15-minute import target. The schedule reports the target and point/stress
exceedance counts.

This is deliberately a charge-only forecast guard. It does not force battery
discharge based on uncertain forecasts. Live peak support remains driven by
the measured 15-minute import projection and the existing SoC reserve
protections. No new configuration, entity mapping or sensor is introduced.

## v0.8.5 quarter-hour economic dispatch

The DP planner publishes all 96 quarter-hour battery targets as well as the
24-hour hourly summary. The Global Optimizer uses the first 15-minute target
for its current decision and validates its timezone-aware timestamp against
the PV/load forecast horizon. Hourly averages remain presentation data and
cannot authorize an immediate actuator setpoint.

Missing, malformed or misaligned quarter-hour schedules are rejected as
control inputs. A valid explicit 0 W target remains a real decision and is
never replaced by a truthy fallback expression.

## v0.8.3 economic schedule authority

A ready 24-hour DP schedule is authoritative for the next battery charging
decision. The first quarter-hour charge target is accepted only when its timezone-
aware timestamp matches the validated PV/load forecast horizon. A valid
explicit 0 W target remains a real decision and is never replaced by a truthy
fallback expression.

Unavailable, non-ready, malformed or timestamp-mismatched schedules receive
distinct optimizer_schedule_status values. Only when no valid matching
schedule is available may the Global Optimizer fall back to the existing
conservative P10/P90 PV-surplus policy. A valid 0 W schedule suppresses forced
PV charging while leaving the low-SoC battery-protection action in place.

The status and accepted scheduled kW are exposed through the existing model
runtime attributes. No additional sensors, options or device-write paths are
introduced.

## v0.8.2 aligned forecast safety for global dispatch

The two-hour battery-protection/PV-priority decision now validates both
conservative forecast bands as timestamped quarter-hour series. Each series
must contain eight consecutive, timezone-aware slots. PV P10 and household
load P90 must align slot-by-slot within 60 seconds, and an explicitly supplied
band must remain on the conservative side of its point forecast.

If either profile is missing, malformed, naive, internally discontinuous or
misaligned, the optimizer does not calculate a PV surplus by positional zip.
Battery protection remains available, but forced PV-only charging is blocked.
The decision reports `forecast_alignment_status` for observability. This
validation does not weaken the independent measured grid-peak path, urgent
manual EV priority, telemetry freshness, Fronius interlocks or actuator
baseline/readback checks.

## v0.8.1 uncertainty-aware economic planning

The 24-hour dispatch keeps the point forecast as the reference result and now
also builds a conservative stress scenario from household-load P90 and PV P10.
The DP objective is a weighted blend of the two energy-cost scenarios plus one
battery-throughput wear term. The default 25% stress weight is an explicit
risk preference; it must not be interpreted as a confidence probability.

The coordinator re-anchors load quantiles by exact timestamp. It does not
interpolate missing periods or shift values across gaps. When an empirical
quantile is absent, the planner uses a visible fallback (110% of point load for
P90, 85% of point PV for P10) and reports the number of explicit and fallback
slots. A supplied but invalid/inverted quantile blocks the economic plan.

Point-forecast costs and savings remain available under their existing fields.
Stress-scenario and weighted risk-adjusted costs, energy and peak imports are
reported separately. The Global Optimizer retains its independent hard safety
gates; this change adds no device writer, permission, or automatic-control path.

The stress band is not a guaranteed worst-case envelope. The full joint EV,
battery, grid-capacity and time-varying Austrian tariff optimization is still
roadmap work, as is chronological replay against real history.

## v0.6.4 PV and telemetry safeguards

- The PV power role means PV-generator production only, never total hybrid-inverter AC output. For Fronius GEN24, map SolarNet Power photovoltaics. A recognizable SolarNet Power AC/inverter AC output mapping is rejected at runtime and reported as a measurement-semantics error.
- When a battery is configured, the household energy balance automatically includes signed battery power. Data with the previous optional correction model is isolated using normalization version 4, including PV forecast verification and learned profiles.
- The operating-mode selector exposes Monitor, Shadow and Active consistently. Changing the mode synchronizes the go-e keepalive and restores captured baselines when leaving Active.
- go-e APIv2 PV telemetry is sent with the resolved config-entry ID, requires explicit acknowledgement, and is reported as acknowledged, rejected, unconfirmed, waiting or error in HEMS diagnostics.


## v0.7.0 coordinated Global optimizer

The battery planner is still a read-only 24-hour dynamic-programming solver.
When **Global optimizer in Active** is enabled, the Fronius actuator consumes
its ready schedule together with the live grid projection, battery SoC,
fresh battery power, conservative PV P10 and learned household-base-load P90 forecasts,
and the existing HEMS-owned EV trip shortfall. No ID.4 live SoC enters this
decision.

The optimizer is deliberately split into planning and actuation:

- `hem_core.dispatch` calculates the cost/wear-aware 96-slot battery schedule.
- `hem_core.global_optimizer` selects a small set of bounded actions:
  `protect_battery`, `force_pv_charge`, `force_discharge`, or native
  self-consumption. A manual urgent trip bypasses forced battery dispatch.
- `HEMSControlAdapter` verifies that the mapped Fronius entities belong to
  one inverter and that automatic power-limit fallback is enabled. It captures
  native baselines before writing and restores them on mode change, transition,
  write failure, or unload.
- The native GO-E controller remains responsible for ECO surplus thresholds,
  pause behavior and phase selection. HEMS sends the already-established
  PV/grid/battery telemetry keepalive.

### Global dispatch decision flow

```mermaid
flowchart TD
    A[Active + Global optimizer enabled] --> B[Read SoC, grid, PV P10, load P90 and optional DP schedule]
    B --> C{Urgent manual trip priority?}
    C -- yes --> D[Keep native EV priority]
    C -- no --> E{Grid peak above safe 15 min target?}
    E -- yes --> F{Fresh battery power and SoC above target + 2%?}
    F -- yes --> G[Force bounded battery discharge]
    F -- no --> H{Reserva below target or hysteresis hold?}
    E -- no --> H
    H -- yes --> I{EV connected?}
    I -- yes --> J{Conservative PV surplus and no EV shortfall?}
    J -- yes --> K[Force PV-only battery charge]
    J -- no --> L[Limit battery discharge to 0%]
    I -- no --> M[Native self-consumption]
    H -- no --> M
    G --> N[Restore captured baselines on next transition]
    K --> N
    L --> N
    D --> N
    M --> N
```

### Signed Fronius setpoints and safeguards

- Forced PV charging writes a negative **Battery discharge power limit** and
  enables that limit. The counterpart **Battery charge power limit** is set
  to the configured charge cap, converted to Fronius' common WChaMax
  percentage reference. The separate **Battery grid charging** switch must
  already report OFF and be fresh (maximum age five minutes). HEMS never
  turns it on or off.
- Forced grid-peak discharge writes a negative **Battery charge power limit**
  and enables it. The counterpart **Battery discharge power limit** is set
  to the configured discharge cap, also converted from the live WChaMax
  reference. The forced rate is derived from the projected quarter-hour
  import gap; PV charge rounds down to the forecast surplus, peak support
  rounds up to the nearest supported percentage, then both are capped by the
  configured battery capability.
- The WChaMax **Battery power limit reference** sensor is discovered
  automatically on the same Fronius inverter. It must be enabled and fresh
  within 15 minutes. A missing/stale reference blocks forced charge/discharge;
  battery protection (0% discharge) remains available.
- While the vehicle is connected and the Reserva is below its soft target,
  battery discharge is capped to the measured household base load plus a 25%
  margin. This lets the battery supply the house without becoming a buffer for
  extra EV charging. The live controller subtracts fresh GO-E charging power
  directly from the current total-house-load balance whenever the EV is
  connected; `house_load_includes_ev_charger` remains for long-term learning
  only. If GO-E power is missing, stale or invalid, the cap fails closed to
  0 kW.
- The global optimizer reuses the existing `battery_protect_soc_pct` option as
its one shared target with the legacy battery-protection rule; it introduces
no duplicate target setting. This soft target does not change the Fronius
native minimum or backup reserve.
  No AC output limit is written. In case of missing/stale data, incomplete
  mapping, unsupported native entity, failed readback or unavailable baseline,
  HEMS does not issue the corresponding forced action.
- A negative signed setpoint and a switch state are only valid while the
  counterpart limit keeps the combined Fronius charge/discharge window valid.
  HEMS writes the configured positive maximum (converted against WChaMax)
  before applying the negative minimum, then restores original values and
  states when leaving that dispatch action.

The cost optimizer still uses constant import/export prices across its
24-hour horizon. Its schedule is an optional economic input: without tariff
prices, the global safety/priority decisions can still use fresh PV P10,
household-base-load P90 (with at least 40% learning confidence), battery and grid
telemetry. It does not yet include a time-varying tariff, explicit capacity-fee
function, or a full joint EV/battery mixed-integer schedule.
The global layer coordinates the high-priority control rules around the
existing battery schedule; it is not a substitute for hardware-in-the-loop
validation.

## v0.6.5 battery telemetry resolution

- Prefer the native signed Fronius SolarNet Power Flow `Power battery` sensor over derived charge/discharge `net_power` template helpers. Auto-discovery ranks the native signed channel ahead of calculated helpers. Its raw sign is positive discharge/negative charge; HEMS normalizes it to positive charge/negative discharge when the configured sign is `negative_charging`.
- An optional `Battery standby` binary sensor is accepted only as a separate, explicitly mapped binary source. A fresh `on` state (maximum age 60 seconds) may replace an unavailable or older-than-60-second battery power reading with 0 W. It is not inferred from SoC or minimum reserve.
- The effective battery mode is exposed as `measured`, `measured_stale`, `verified_standby_zero` or `unavailable`. `measured_stale` can remain in the configured household accounting freshness window, but the strict go-e feed still refuses it; a verified standby zero is permitted only while the binary state is fresh.

## Data flow

1. Explicit Options-UI mappings are authoritative. Heuristic sensor discovery is suggestions-only and is used at runtime only after the user opts in. Grid import and export are mapped independently; the former signed net-grid mapping remains a migration fallback.
2. The coordinator reads mapped entities every 15 seconds, records source unit and age, and rejects unavailable, stale, non-numeric, unsupported-unit and out-of-range values. Invalid values remain null rather than becoming zero. A separate four-second timer feeds fresh PV/grid/battery values to the go-e PV-surplus service while the connected EV is in ECO or native Next Trip mode; it does not increase history or forecast sampling. The service call carries the config-entry ID resolved from the mapped go-e APIv2 entities, and the integration acknowledgement/error is exposed in the HEMS data-quality attributes.
3. Grid import and export are normalized independently to positive watts. The signed net grid sensor is calculated as import minus export (or read from the legacy signed meter). The PV-generator production channel (for Fronius GEN24, SolarNet Power photovoltaics) is normalized to positive watts. The hybrid inverter's total SolarNet Power AC channel is not a valid PV source because it may include battery discharge; a detected mismatch is marked invalid. Battery power is normalized to positive charging and negative discharging.
4. Signed net-grid readings (import minus export) are accumulated into UTC-aligned 15-minute buckets. Completed HEMS-observed buckets require sufficient coverage and no material sampling gap. Both non-negative import and signed net-import means are retained so scheduled EV charging can use export headroom without exceeding the configured quarter-hour grid limit.
5. Household demand is derived as PV-generator production + grid import - grid export. When a battery SoC, battery-power or battery-standby source is configured, signed battery power is included: charging is subtracted and discharging is added. Missing/stale battery power may be replaced by 0 W only when a separately mapped Fronius Battery standby binary sensor is fresh and explicitly on; otherwise household demand remains unavailable rather than publishing a value that excludes battery flow. Every five minutes, a compact calculated household-load/PV sample is retained locally; EV charging can be subtracted from the base-load training series.
6. Every five-minute valid household-load sample is retained in the 45-day raw store and folded into a UTC-aligned quarter-hour profile. The profile store is retained for 730 days; a quarter is learned only when it has at least two valid readings, adequate time coverage and no material sampling gap. Base demand and total demand including EV charging are stored separately. Legacy normalization versions are excluded from the current learner.
7. The learner predicts 672 quarter-hour slots (seven rolling days) using the Home Assistant timezone. It prefers same day-class/season analogues, then same class, working/non-working plus season, weekday plus season, same weekday, working/non-working and all-day slot pools. Austrian national holidays, regional patron/school-free days, Saturdays, Sundays and bridge days are distinct calendar classes. Seasonal analogues use a slower 120-day recency half-life; broader fallbacks use 45 days. Empirical P10/P50/P90 values, support days, confidence and fallback source remain visible. Hourly aggregates expose the next 72 hours; local-day aggregates expose the next seven-day horizon, with DST-aware 23/24/25-hour days.
8. An optional read-only Home Assistant calendar supplies school-holiday and household-absence dates. Its events are expanded using local dates, cached independently and refreshed in the background. Calendar errors do not delay metering or disable the built-in Austrian holiday model.
9. The coordinator schedules a separate, non-blocking PV forecast refresh at most once per minute. In Auto mode the provider prefers the local Helios Forecast service when available; otherwise it queries GeoSphere Austria's C-LAEF AlpeAdria weather endpoint using the configured latitude/longitude. Source adapters retain their own cache/refresh cadence, and weather requests never delay the 15-second metering loop. Obsolete requests are discarded on options changes and outstanding requests are cancelled on unload.
10. GeoSphere irradiance and temperature are converted to AC-side PV estimates for up to two roof planes. The model includes solar position, irradiance transposition, NOCT module temperature, temperature derating, system losses and optional inverter clipping.
11. Fixed forecast horizons are stored and later verified against local five-minute PV readings. Snapshot issue timestamps are tied to the source retrieval time, making repeated coordinator polls idempotent. MAE, RMSE, bias and WAPE are exposed by source and lead time after at least four verified intervals. These metrics are diagnostic only; automatic residual or ensemble calibration is not enabled.
12. The optional economic planner requires explicit tariff and battery parameters, timestamped battery SoC no older than 15 minutes, a valid household-load sample no older than one hour, a PV forecast retrieval no older than six hours, 96 load predictions and a complete aligned 24-hour PV profile. It uses 96 quarter-hour steps and dynamic programming over discretized battery energy states. Charging/discharging losses, a soft reserve, AC power limits, throughput wear cost and a terminal SoC at least equal to the initial SoC are included. Import, export and wear costs are compared with a no-battery baseline. The CPU-heavy solver runs through Home Assistant's executor; obsolete results are discarded if settings change during calculation.
13. Import and export prices are held constant over the 24-hour horizon. Hourly schedule rows are exposed as diagnostics; no future command plan is persisted or sent to a device.
14. Monitor and Shadow modes remain read-only; Active is the single explicit permission for the guarded device writers. There is no separate activation toggle. The coordinator invokes two guarded loops: (a) go-e ECO/PV-surplus and native Automatic Stop/Default only for a persisted departure shortfall; (b) Fronius battery charge/discharge pair control for the opt-in Global optimizer, or the legacy discharge-protection policy when the global optimizer is disabled. Each write requires mapped native entities, live states, valid freshness, a persisted original baseline and readback. A configured but stale/unknown GO-E connection signal is treated as possibly connected at low Reserva SoC, so battery discharge fails closed to 0 kW rather than assuming the vehicle is unplugged.

## Safety model

- Monitor, Shadow and Active are the available operating modes. Monitor and Shadow are read-only; Active is an explicit opt-in to mapped device control. The economic planner is separately opt-in.
- Unknown/unavailable values remain null; they are not silently interpreted as zero.
- Missing, stale, incorrectly typed or implausible grid telemetry disables peak recommendations. Household demand remains unavailable until PV-generator production and both grid flows are valid; if a battery is configured, fresh battery power is required unless a fresh, explicit Fronius standby state proves 0 W. Per-role source diagnostics, the battery resolution mode and derived calculation inputs are exposed in sensor attributes.
- A configured grid reference is a planning input. It is not proof of the connection's legal or tariff capacity.
- Economic planning must remain unavailable when required forecasts, SoC, tariffs or battery limits are invalid or incomplete. It must not infer missing data as zero.
- The 24-hour economic planner uses flat prices and does not include monthly capacity charges or dynamic tariffs; its output is not a complete Austrian bill optimization. EV departure learning uses retained go-e connected/disconnected transitions and timestamped ID.4 SoC snapshots. A return trip counts only after a new SoC report at or after reconnect. The learner needs at least three supported departures and completed trips before publishing a schedule, and remains diagnostic in Monitor, Shadow and Active.
- One-off EV journeys are entered through the native `home_energy_manager.plan_trip` Home Assistant action form (departure date/time plus total distance), not through an external file. The action accepts the last valid ID.4 SoC snapshot when it is no older than 24 hours, together with a configured usable battery capacity. This planning allowance does not relax live actuator freshness checks. HEMS calculates an absolute departure SoC target from estimated trip energy plus buffer; a required target above 100% is rejected rather than silently clamped. The saved target is re-evaluated from the current SoC in the control loop.
- GeoSphere cached weather data is usable for at most nine hours after retrieval. A transient failure preserves the last good forecast only within that bound; older data is rejected, and the original provider error remains visible.
- Active control requires explicit enablement, source-freshness and range checks, single-writer ownership, bounded current/discharge commands, a persisted pre-write baseline and restoration on disable/unload. go-e PV telemetry is refreshed every four seconds while a connected car is in ECO or Next Trip mode; each service call is routed to the config-entry ID belonging to the mapped charger and its acknowledgement or failure is exposed in diagnostics. Scheduled grid charging uses the signed quarter-hour net-import projection and current EV load; missing/stale values force ECO-only behavior.
- Fronius writes are blocked unless both mapped limit entities belong to the same official Fronius config entry and its automatic power-limit fallback is enabled. The official integration owns the 15-minute heartbeat; HEMS does not run a duplicate heartbeat. Backup reserve, native minimum SoC, grid charging and AC power limit are outside HEMS write ownership.
- Forecast battery-to-EV shifting additionally requires fresh battery power, configured usable battery capacity and a non-zero maximum discharge-power bound. The shift is limited to energy above the larger of the HEMS reserve and battery-protection target. It does not force battery discharge; native GEN24 self-consumption logic supplies the EV load. Hardware-in-the-loop testing must verify actual power flow and confirm that grid import does not replace the intended battery contribution.
- Fronius backup switching and native inverter protection remain outside HEMS control.

## Next engineering layers

1. Validate signed quarter-hour HEMS metering against a full month of Fronius/DSO smart-meter values before relying on peak-charge optimization.
2. Add GeoSphere ensemble-derived PV P10/P50/P90 scenarios and real-data residual calibration, with chronological validation and source/horizon-specific evaluation.
3. Validate ID.4 mobility learning, wallbox charging efficiency and forecast battery-to-EV shifting with real HEMS telemetry and hardware-in-the-loop tests.
4. Add school-holiday calendar providers for Austrian states and improve regional vacation semantics when official dates are available.
5. Extend the initial flat-price planner with hourly dynamic Austrian import/export tariffs, taxes, variable network charges and monthly capacity-charge modelling; then validate a 48–72-hour receding horizon using chronological backtests.
6. Add hourly Austrian import/export tariffs, taxes, network charges and monthly capacity-charge optimization with chronological backtests.
7. Improve weather-conditioned household demand, learned EV consumption, forecast residual calibration and safe control tuning after measured installation data exists.

Do not combine separate device writers. HEMS must remain the only high-level writer for a control point once automation is eventually enabled.


## v0.6.13 mobility evidence

The mobility learner runs in the coordinator independently of the operating mode. It is read-only and its support counters are always exposed on the ID.4 trip-plan diagnostic sensor. Historical connection samples retain the last reported on/off state even if the state has not changed for several minutes; this is a historical label only. Live GO-e actuation continues to require a connection state no older than 120 seconds.

The raw trip history is retained for 45 days, matching the learner window. A trip is counted only when a valid ID.4 SoC snapshot exists before unplugging, a reconnect occurs within three days, and a valid timestamped SoC report arrives at or after reconnect. Cached pre-trip SoC values do not complete a trip.
