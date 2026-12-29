# HEMS development roadmap

**Current baseline: v0.9.10.**

## v0.9.10 GO-E Force State freshness and ownership

Implemented:
- Only a fresh native GO-E Force State readback may confirm an existing HEMS-owned Reserva-first hold.
- A stale/unavailable Force State with a persisted baseline retains that baseline and blocks the next GO-E schedule transition until recovery can be verified.
- A stale value can no longer be mistaken for a manual override and used to discard the original Neutral baseline.

**Current baseline: v0.9.10.** HEMS has a unified runtime-status view for its models. The registry is diagnostic and does not bypass the explicit Active-mode gate or any actuator interlock.


## v0.9.9 timestamp and mobility-history integrity

Implemented:
- Reject future-dated sensor telemetry beyond the 60-second clock-skew allowance across coordinator and live actuator freshness gates.
- Apply the same gate to Fronius WChaMax and the grid-charge interlock, not only mapped sensor roles.
- Require fresh native state for actuator no-op/readback comparisons, GO-E dynamic number capabilities and adapter-current limits.
- Treat Fronius setpoints as applied only after the native Modbus refresh reports the requested value.
- Preserve the GO-E binary sensor's actual `last_changed` time separately from HEMS observation time so delayed polling/restarts do not shift trip boundaries.
- Preserve a pending completed journey when its return odometer arrives at the next unplug boundary.
- Refuse integration unload until all saved GO-E/Fronius baselines are confirmed restored; remain recovery-only and retry when unload is blocked.

Remaining validation outside this code change: real GO-E/GEN24/Reserva operation, sensor timestamp quality on the user's HA instance, and chronological replay of recorded household/EV data. Time-varying Austrian tariffs remain separate roadmap work.


## v0.9.8 actuator coordination and recovery

Implemented in software:
- GO-E reserve-first is only considered effective when its native Force State
  hold is confirmed by readback.
- Manual/unavailable/failed GO-E states are propagated to Fronius in the same
  coordinator cycle.
- Partial GO-E transitions trigger grouped baseline recovery; a failed
  recovery blocks new actuator writes.
- Unconfirmed EVSE state suppresses forced PV charging and battery peak
  discharge. With valid sensors, the optimizer permits only non-EV household
  base-load discharge; otherwise the limit is 0 kW.
- Fronius dispatch state is retained until its native baselines are fully
  restored; rollback failures remain visible and block further control.

Still requires real hardware-in-the-loop validation of GEN24/Reserva/GO-E
transitions, readback timing, restart recovery and manual Force State changes.
The economic DP still uses constant configured prices; time-varying Austrian
tariffs, variable network charges and monthly capacity charges remain a
separate feature because no hourly tariff source/schema is configured yet.


## Model lifecycle and activation

| Model | Runtime policy | Activation / dependency |
|---|---|---|
| PV generation forecast | Always runs on the configured provider schedule | Valid PV geometry, coordinates and weather/provider data |
| PV forecast verification | Always records and verifies forecasts when measured PV data are available | Valid PV power samples; metrics appear after sufficient verified intervals |
| Household load learning | Always learns and forecasts base and total household demand | Valid timestamped load history; confidence increases as history accumulates |
| Calendar features | Always enrich load learning | Austrian state and optional read-only HA calendar |
| Mobility learning | Always evaluates available vehicle connection / odometer evidence | GO-E connection signal; odometer additionally required to label completed-trip distances |
| 24-hour economic dispatch | Opt-in; read-only | Enable Shadow economics, or enable Global Optimizer while operating mode is Active |
| Global Reserva optimizer | Opt-in; may actuate only in Active | Enable Global Optimizer; native Fronius mappings, WChaMax, watchdog and fresh telemetry must pass |
| EV trip planner | Always calculates planning information when a plan or mobility evidence exists | Vehicle planning SoC is a snapshot only; it is never live charging feedback |

The `HEMS model runtime` diagnostic sensor is the single overview of enabled state, runtime status, current action, source, confidence and blocking reason. A model marked enabled is not necessarily ready: `warming_up`, `stale`, `unavailable`, `waiting_*` and `baseline_recovery_blocked` remain meaningful states and must not be presented as successful operation.



## Delivered in v0.9.7 — fail-safe GO-E reserve allocation lifecycle

- Evaluate and apply Reserva-first Force State transitions before further GO-E baseline and schedule writes.
- On missing configuration/service, stale connection status, or invalid phase mapping, release any persisted optimizer-owned Force State hold before returning.
- Treat unconfirmed restore as an explicit error and keep the baseline for retry; never report native ECO as restored when Force State remains unknown.
- Preserve pre-existing and subsequent user Force State overrides.

## Delivered in v0.9.6 — forecast-based Reserva-first PV allocation

- Derive a dynamic Reserva target from the maximum cumulative energy deficit in aligned PV P10 / house-load P90 forecasts, with at least 24 hours and up to 72 hours of valid coverage, battery charge-power limits and round-trip efficiency.
- Keep the configured battery target when the storage forecast is stale, incomplete, low-confidence or misaligned; cap the derived target at 95%.
- When the EV trip shortfall is known to be zero or a fresh planning-only vehicle snapshot confirms the baseline, allocate PV to the Reserva before the GO-E ECO load whenever the conservative two-hour storable surplus cannot cover the target gap plus hysteresis margin.
- Use the native GO-E APIv2 Force State select with a persisted neutral baseline. Take ownership only from Neutral on the same charger, respect pre-existing or later manual values, and restore on trip demand, strong surplus, target recovery, disconnect or Active-control release.
- Keep ID.4 SoC out of live regulation. Expose reserve-target and EV/PV allocation diagnostics without adding entities or duplicate configuration.

The new logic has automated unit coverage. Target-installation hardware validation remains an explicit rollout gate.

## Delivered in v0.9.5 — stable, idempotent device control

- Keep a confirmed GO-E Next Trip schedule latched to the same persisted trip and frozen energy target across temporary planner recalculations. Fresh quarter-hour grid and GO-E power measurements remain mandatory; current may only be reduced when needed for headroom.
- Do not escalate automatic or learned trips into Default/Basic when a recalculated deadline becomes infeasible. Keep the highest safe supported Next Trip setpoint and expose `deadline_at_risk`; retain Default/Basic only for an explicitly prioritised manual emergency or a separately bounded baseline-maintenance tranche.
- Compare normalized number values (including live min/max/step), select options and switches before writing. Matching native values are no-op writes.
- Avoid Fronius limit-switch off/on cycles when the numeric pair has not changed. Disable the paired switches only around a real numeric setpoint change, then ensure both are enabled.
- Add threshold hysteresis to Global Optimizer battery actions and transition-level GO-E logs for traceable control decisions.
- Add regression tests for plan retention, safe current reduction, manual emergency fallback, Fronius switch no-chatter and optimizer hysteresis; add no redundant entities or settings.

## Delivered in v0.9.4 — independent ID.4 battery baseline

- Add a configurable ID.4 baseline SoC target (20–80%, default 40%) that is maintained independently of trip planning.
- When the frozen planning snapshot is more than one percentage point below the baseline, create a non-urgent recovery plan with no synthetic departure time.
- Keep native PV ECO active when measured export or the conservative next-hour PV outlook indicates surplus. Only a fresh, grid-headroom-checked maintenance tranche may use the lowest supported current and a GO-E DWO/WH energy ceiling; no Next Trip stop-time (att) is written for baseline-only recovery.
- Add baseline battery energy to automatic and manual journey energy, so real departure targets are calculated on top of the reserve level. Cap combined targets at usable battery capacity and expose any reduced reserve floor or impossible journey-energy demand.
- Freeze each plan from one accepted ID.4 SoC snapshot. During a connected charge, use only the fresh GO-E session-energy counter; a stale, missing or decreasing counter blocks further authorization.
- Expose baseline target, combined battery target and recovery progress on the existing EV trip-plan diagnostic sensor; no duplicate sensor is added.

## Delivered in v0.9.3 — truthful model readiness

- Calculate `models_ready` from explicit per-model readiness gates instead of treating status strings as interchangeable.
- Count a mobility model as enabled only when the GO-E connection entity is configured; an odometer-only mapping cannot imply that trip boundaries can be detected.
- Expose connection and odometer mapping readiness separately, and include a direct missing-connection reason.
- Treat a successfully learned mobility model (`learned`) as ready.
- Keep this change diagnostic-only: no new entities, options or actuator behavior.

## Delivered in v0.9.2 — event-based mobility evidence

- Capture GO-E connected/disconnected transitions and genuine odometer updates on each 15-second coordinator cycle, independently of five-minute energy-learning samples.
- Persist mobility evidence in a dedicated store immediately when evidence changes; migrate observations from the previous raw-history format.
- Recalculate mobility learning immediately after connection or odometer events.
- Keep mobility events separate from household-load profiles so they cannot bias load forecasts.
- Keep ID.4 SoC planning-only; it is not used by the mobility learner or live charging feedback.

## Delivered in v0.9.1 — full dispatch schedule integrity

- Validate all 96 quarter-hour schedule rows before accepting the current slot, including timezone-aware timestamps, contiguous 15-minute intervals, finite bounded charge/discharge/grid values and mutually exclusive battery direction.
- Expose the current scheduled charge, discharge, point grid import and stress grid import through the existing Global Optimizer model-runtime diagnostics.
- Keep DP discharge and grid-import values advisory. Live peak support remains based on measured quarter-hour projection, while hard SoC and actuator interlocks retain priority.
- Malformed future slots invalidate the complete schedule rather than allowing a partial schedule to appear trustworthy.
- No new entities, options or control actions.

## Delivered in v0.9.0 alpha — grid-aware battery charging

- Feed the existing configured grid limit and safety margin into the 24-hour DP battery planner as a conservative 15-minute import target.
- Prevent additional battery charging in any quarter-hour where either the point forecast or the P90-load/P10-PV stress scenario would exceed that target.
- Keep discharge decisions and live peak support separate: the forecast target does not force battery discharge. The active controller continues to use measured 15-minute import projection and its existing SoC reserve protections.
- Report target, point/stress exceedance counts and whether the forecast remains within target through the existing economic-plan diagnostics.
- No new options, mappings or sensors; the existing grid limit and safety-margin settings are reused.

## Delivered in v0.8.5

- Publish the optimizer's complete 96-slot quarter-hour battery schedule alongside the existing 24-hour hourly summary.
- Make the Global Optimizer use the first matching 15-minute battery-charge target, not the average of the first four quarter-hours.
- Validate the quarter-hour target timestamp against the PV/load horizon before applying it.
- Treat old or incomplete hourly-only schedules as unavailable; they cannot authorize a control setpoint.
- Keep hourly summaries for human-readable dashboards and diagnostics.

## Delivered in v0.8.4

- Feed the Global Optimizer the learned **total household load** forecast, including EV demand, when calculating conservative PV surplus.
- Keep the separately measured/derived household base-load value exclusively for the Reserva discharge-protection cap.
- This prevents an active GO-E charging session from being mistaken for unused PV surplus and triggering an overestimated forced Reserva charge.
- No entity mapping, option, or new sensor is required; the coordinator already publishes both forecast profiles.
- Add a regression assertion that the Global Optimizer receives the total-load profile while manual-trip priority remains unchanged.

## Delivered in v0.8.3

- Treat a ready and time-matched 24-hour DP schedule as authoritative for the next-hour battery charging cap, including explicit 0 W targets.
- Validate the first hourly schedule timestamp against the PV/load horizon before using it.
- Distinguish absent, non-ready, malformed, invalid-power and timestamp-mismatched schedules.
- Use the existing conservative PV P10 / load P90 surplus rule only when no valid matching economic schedule is available.
- Expose schedule status and accepted target through the existing model-runtime diagnostics; do not add redundant entities or options.

## Delivered in v0.8.2

- Require valid timezone-aware, contiguous quarter-hour PV P10 and household-load P90 forecasts for the Global Optimizer's two-hour surplus calculation.
- Align both forecast series slot-by-slot within 60 seconds and validate conservative quantile direction.
- Block forced PV-only charging when either forecast is missing, malformed, internally discontinuous or time-misaligned; retain independent battery protection and measured grid-peak handling.
- Expose forecast alignment status in the decision result and add regression tests for offset windows, internal gaps, naive timestamps and inverted bands.

## Delivered in v0.8.1

- Preserve and use household P90 / PV P10 uncertainty bands in the 24-hour economic battery planner.
- Separate point-forecast results from conservative stress-scenario and risk-adjusted results.
- Expose the risk weight, source-band coverage and heuristic fallback coverage without adding duplicate sensors or enabling new control writes.
- Keep empirical ranges explicitly labelled as non-probabilistic; retain the current flat-tariff and read-only planning limitations.

## Next development priorities

### v0.9 — One coherent predictive dispatch model
- Integrate the 24-hour DP battery schedule, conservative PV P10/P90 forecast, learned household base-load P10/P90, EV departure energy and projected quarter-hour grid import into one common decision horizon.
- Keep hard safety priorities outside the optimizer: manual urgent trip, native backup reserve, data freshness, GO-E connection uncertainty, Fronius interlocks and user limits.
- Add an explainable schedule for battery charge/discharge and EV energy allocation before allowing the schedule to command hardware.
- Add chronological historical replay and compare the unified policy against current native Fronius self-consumption and current GO-E control.

### v0.10 — Austrian tariff and capacity-cost model
- Add time-varying hourly import/export prices and confidence/freshness checks.
- Separate supplier energy price, taxes, variable network charges and monthly capacity/peak charges.
- Model the actual DSO-assigned capacity and measured 15-minute billing intervals; do not assume one universal Austrian 10 kW threshold.
- Backtest against measured household/PV history with chronological train/test splits.

### v0.11 — Mobility learner and vehicle-energy model
- Learn consumption per kilometre by season/temperature and trip class only after sufficient evidence.
- Improve trip-class prediction without overriding manual plans; keep manual plans authoritative.

### v0.12 — Controlled hardware rollout
- Validate Fronius sign conventions, WChaMax scaling, paired limit switching, auto-revert and baseline restoration on the actual GEN24/Reserva firmware.
- Validate GO-E APIv2 acknowledgements, phase switching, ECO/Next Trip/Default transitions and energy counters on the actual wallbox.
- Run shadow-vs-active comparison on sunny, broken-cloud, winter, overnight and high-load periods.
- Enable additional automatic dispatch behavior only after explicit user acceptance of the replay and hardware evidence.

## Release gates

No new automatic-control behavior may be enabled until all of the following pass:

- Unit and integration tests plus Home Assistant config-flow reload tests.
- Historical replay covering sunny, broken-cloud, winter, overnight, EV-connected and high-house-load periods.
- Correct sign, unit, source and freshness validation for every mapped meter.
- Measured update/availability behavior on the target installation.
- Explicit confirmation of DSO capacity and tariff assumptions.
- Actuator capability, bounds, readback and baseline recovery verified against actual firmware.
- Safe behavior under Home Assistant restart, network loss, stale cloud vehicle telemetry and backup operation.
- Model runtime sensor reports the correct active/ready/blocked status for every enabled model.
