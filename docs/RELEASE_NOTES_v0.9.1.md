# v0.9.1 — Full dispatch schedule integrity

## Change

The Global Optimizer validates the complete 96-slot economic dispatch schedule before accepting its current quarter-hour target. Validation covers timezone-aware timestamps, a contiguous 15-minute timeline, finite and bounded battery/grid power values, and mutually exclusive battery charging/discharging.

The existing model-runtime diagnostics expose the accepted current-slot charge target, discharge target, point grid import and conservative stress grid import, plus the number of validated slots.

## Safety boundary

Scheduled discharge and grid-import values are diagnostic/advisory only in this release. Real-time peak support continues to use measured quarter-hour import projection. Manual trip priority, battery reserve protections, Fronius interlocks, baseline recovery and GO-E live control are unchanged.

No new configuration fields, sensors or hardware commands are introduced.

## Regression coverage

- Reject an internally discontinuous schedule even if its first slot looks valid.
- Reject simultaneous battery charge and discharge.
- Expose current-slot schedule targets after full 96-slot validation.
- Preserve explicit zero-kW charge targets and existing quarter-hour alignment checks.
