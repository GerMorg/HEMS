# v0.8.1 — Uncertainty-aware economic dispatch

- Preserve household-load P10/P90 quantiles when the cached load profile is aligned to the rolling 15-minute dispatch horizon.
- Carry the learned household-load P90 and available PV P10 bands into the 96-slot battery dynamic-programming planner.
- Optimize a documented blend of point-forecast cost and conservative P90-load/P10-PV stress-scenario cost. The default stress weight is 25%; it is a risk preference, not a statistical probability.
- Use explicit 110% load / 85% PV point-forecast fallbacks only when the corresponding quantile is unavailable, and report explicit-band and fallback slot counts separately.
- Retain the previous point-forecast cost, saving, schedule and peak metrics for compatibility; add separate stress and risk-adjusted cost, energy and peak metrics.
- Surface assumptions and risk-adjusted results through the existing model-runtime entity and downloadable diagnostics without adding duplicate sensors or configuration switches.
- Keep the economic planner read-only. No GO-E / Fronius actuator permissions, safety thresholds, live ID.4 telemetry usage or hardware control behavior are changed.

Limitations:
- Empirical P10/P90 values are historical ranges, not calibrated probability guarantees or hard worst-case bounds.
- Flat 24-hour prices and the absence of a full Austrian monthly-capacity tariff objective remain unchanged.
- The full joint EV/battery/grid mixed-integer schedule and chronological historical replay remain future work.
- Hardware-in-the-loop validation remains outstanding.
