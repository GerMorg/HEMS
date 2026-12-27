# v0.9.4 — Independent ID.4 battery baseline

## Behaviour

- Add a configurable ID.4 baseline state of charge. The default is 40%; the supported range is 20–80%.
- When the accepted planning snapshot is more than one percentage point below the baseline, HEMS creates a flexible recovery plan with a 24-hour horizon. The plan does not demand an immediate top-up.
- Automatic mobility plans and manual trips calculate the required energy on top of the baseline floor, rather than treating the journey energy as the entire target.
- Baseline-only recovery keeps PV ECO priority and only schedules a grid top-up when the normal grid-headroom and charger-readiness checks permit it.
- Baseline-only recovery never enters GO-E Default/Basic. That emergency fallback remains available only to a genuine time-critical trip when the normal Next Trip plan cannot meet its deadline.

## Data integrity and safety

- An ID.4 SoC value is accepted as a planning snapshot only; it is not used as live charging feedback.
- Once charging starts, HEMS uses the fresh GO-E session-energy meter and the frozen planning snapshot to account for energy delivered. A new live ID.4 SoC sample is not taken during charging.
- If the GO-E session ledger is missing, stale or inconsistent, HEMS does not invent an updated battery state or authorize a blind top-up.
- A disconnect ends the standalone baseline recovery session; a later connection can start a new plan from a newly accepted planning snapshot.
- Existing Fronius Reserva protection, PV-ECO priority, grid-import limits, current min/max/step validation, baseline restoration and Active-mode gating remain in force.

## Configuration and diagnostics

- Add `ev_baseline_soc_pct` to the device-control options page with German and English labels/descriptions.
- Extend the existing EV trip-plan status sensor attributes with the baseline SoC, combined battery-energy target and GO-E recovery progress. No redundant sensor is added.
- Update the architecture overview, roadmap, manifest and Python package version to 0.9.4.

## Validation

- Regression tests cover the trip-plus-baseline calculation, standalone recovery, hysteresis, frozen planning SoC and GO-E-ledger accounting.
- CI is the release gate; do not install this branch as an active-control release until CI passes and the installed GO-E firmware behaviour has been checked on the actual charger.
