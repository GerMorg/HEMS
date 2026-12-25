# v0.9.0 alpha — Forecast-aware grid import target

## Change

The 24-hour battery DP planner now receives the configured HEMS grid limit after the existing safety margin. A battery-charge transition is accepted only when both the point forecast and the conservative P90-household-load/P10-PV stress scenario remain within the target 15-minute grid import.

The plan reports the target, point-forecast and stress-scenario exceedance slot counts, and whether both forecast tracks remain within the target.

## Safety boundary

This is intentionally a **charge-only forecast guard**. It does not force battery discharge based on uncertain forecasts. Live peak support remains driven by the measured 15-minute import projection and existing battery SoC reserve protections. An exceedance report means the forecast load itself can remain above target; it is not represented as a guaranteed avoidable peak.

No new configuration options, entity mappings or sensors are added. The existing grid-limit and safety-margin settings are reused.

## Regression coverage

- Charge guard evaluates both point and stress import.
- Grid target is reported with forecast coverage counts.
- Invalid grid targets are rejected.
- Existing DP horizon, quarter-hour schedule, explicit-zero and Global Optimizer behavior remain covered.
