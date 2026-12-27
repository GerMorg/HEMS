# v0.9.4 — Independent ID.4 battery baseline

## Behaviour

- Add a configurable ID.4 baseline SoC target (20–80%, default 40%) that is maintained independently of trip planning.
- When the accepted planning snapshot falls more than one percentage point below the baseline, HEMS creates a non-urgent recovery plan. The plan has no artificial departure time and does not use GO-E Next Trip's stop-time setting.
- Automatic mobility plans and manual trips calculate the required energy on top of the baseline floor, rather than treating the journey energy as the entire target.
- Baseline-only recovery keeps native PV ECO active when measured export or the conservative next-hour PV outlook indicates surplus.
- Only when fresh PV, household-load, GO-E power, grid-export and quarter-hour grid-projection data show no likely PV surplus and sufficient grid headroom may HEMS begin a maintenance tranche. It uses the lowest supported live current and a native GO-E DWO energy ceiling measured by the GO-E WH session counter.
- Baseline-only maintenance does not use GO-E Next Trip (att) and is not treated as an urgent Default/Basic trip fallback. Actual manual and automatic journeys keep their real departure plan and have their journey energy added on top of the baseline.
- The combined target is physically capped at the configured usable battery capacity. If trip plus baseline do not fit, HEMS exposes the reduced effective reserve floor and whether the journey itself exceeds the pack capacity.

## Data integrity and safety

- An ID.4 SoC value is accepted as a planning snapshot only; it is not used as live charging feedback.
- Once charging starts, HEMS uses the fresh GO-E session-energy meter and the frozen planning snapshot to account for energy delivered. A new live ID.4 SoC sample is not taken during charging.
- If the GO-E session ledger is missing, stale, decreases unexpectedly or is inconsistent, HEMS stops the maintenance authorization and waits rather than inventing delivered energy.
- A disconnect ends the standalone baseline recovery session; a later connection can start a new plan from a newly accepted planning snapshot.
- Existing Fronius Reserva protection, PV-ECO priority, grid-import limits, current min/max/step validation, baseline restoration and Active-mode gating remain in force.

## Configuration and diagnostics

- Add ev_baseline_soc_pct to the device-control options page with German and English labels/descriptions.
- Extend the existing EV trip-plan status sensor attributes with the baseline SoC, combined battery-energy target and GO-E recovery progress. No redundant sensor is added.
- Update the architecture overview, roadmap, manifest and Python package version to 0.9.4.

## Validation

- Regression tests cover the trip-plus-baseline calculation, standalone recovery, hysteresis, frozen planning SoC, DWO-bounded maintenance, PV priority and GO-E-ledger accounting.
- CI is the release gate; do not install this branch as an active-control release until CI passes and the installed GO-E firmware behaviour has been checked on the actual charger.
