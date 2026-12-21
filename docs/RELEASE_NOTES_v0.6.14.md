# HEMS v0.6.14 — Manual ID.4 charging stability

## What changed

- Manual trip priority no longer means immediate maximum current or unconditional three-phase charging.
- HEMS calculates the minimum current needed to reach the trip SoC target with a 15% duration reserve and a 15-minute margin.
- One phase is preferred. Three phases are used only when one phase cannot meet the departure deadline.
- The configured grid-import target is exceeded only when the calculated minimum current is higher than verified headroom. The live GO-e/adapter current limit remains a hard ceiling.
- Native GO-e Next Trip / Automatic Stop remains the primary scheduled charging mode.
- Supervised Default/Basic is used only when the deadline cannot be met through Next Trip even at the maximum verified current.
- The same manual trip keeps its chosen Next Trip or Default strategy and phase count while the target remains outstanding, preventing mode chatter when SoC/time estimates move slightly.
- Complete active-control passes and operating-mode changes are serialized to prevent overlapping setpoint writers.

## Safety and validation

- Default/Basic remains protected by the native GO-e DWO energy ceiling and fresh WH session-energy telemetry.
- The existing 15-minute stale-SoC tranche limit and 24-hour planning freshness bound remain in force.
- This release improves the decision logic and automated regression coverage; it does not replace hardware-in-the-loop validation of the GO-e charger, adapter, phases, clock and real grid limits.
