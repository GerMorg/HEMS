# v0.8.5 — Quarter-hour economic dispatch precision

## Change

The 24-hour dynamic-programming planner now publishes its complete 96-slot quarter-hour battery schedule in addition to the existing 24-hour hourly summary. The Global Optimizer consumes the first quarter-hour target and validates its timestamp against the current PV/load horizon.

An hourly average is no longer accepted as the immediate battery-control target. This prevents a charge decision intended for later in the hour from being applied early, or a current-quarter decision from being diluted by the following three slots.

## Compatibility and safety

- Hourly schedule remains available for dashboards and summaries.
- Missing, malformed or misaligned quarter-hour schedules are rejected as control inputs.
- The existing conservative PV P10 / load P90 fallback applies only when no valid matching DP schedule exists.
- No new entities, options or mappings.
- Fronius interlocks, bounds, write verification and baseline recovery remain unchanged.
- Manual urgent trip priority and ID.4 planning-only SoC policy remain unchanged.
- Hardware validation remains required.

## Regression coverage

- DP output contains 96 chronological quarter-hour slots and 24 hourly summaries.
- Explicit zero and positive dispatch targets use quarter-hour fixtures.
- A schedule from a different quarter-hour remains rejected.
- Hourly-only legacy plans cannot be treated as authoritative immediate control targets.
