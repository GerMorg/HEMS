# HEMS v0.9.5 — stable EV and Fronius actuation

## What changed

- A confirmed GO-E Next Trip plan is retained for the same trip and frozen energy target across planner-only recalculations. The plan is held only while the vehicle connection, current limits, quarter-hour grid projection, GO-E charging power and PV/battery telemetry remain valid.
- While a Next Trip plan is held, its current limit cannot increase. It may only be reduced when fresh grid measurements show less available headroom. A hard data-quality, grid-safety or completion gate always releases the hold.
- Automatic and learned trips are no longer escalated to GO-E Default/Basic when a late recalculation reports that the departure target is infeasible. They remain on the highest safe Next Trip setpoint and expose `deadline_at_risk`.
- Default/Basic remains available for an explicitly prioritized manual emergency fallback, with GO-E DWO/WH supervision. The standalone battery-baseline maintenance tranche remains separate and does not receive a synthetic Next Trip departure time.
- Number setpoints are normalized with live min/max/step values before comparing them. Matching numbers, select options and switches do not receive redundant service calls.
- The Fronius Global Optimizer no longer cycles its paired charge/discharge enable switches when the numeric limits are already correct. Switches are disabled only around an actual numeric change. Transitions between managed optimizer actions update the limit pair directly while retaining the original native baseline; native values are restored only when the optimizer releases control.
- Battery peak-discharge and PV-charge decisions now use entry/release hysteresis to reduce optimizer action chatter.
- Confirmed GO-E mode transitions are logged with the source, trip key, selected current/phase, hold state and decision reason.

## Verification

Regression tests cover automatic-vs-manual fallback policy, retaining and safely reducing an active Next Trip plan, Fronius idempotent outputs and optimizer action hysteresis. Hardware-in-the-loop validation against the actual go-e / Fronius / Reserva installation remains required before treating Active control as physically verified.
