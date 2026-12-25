# v0.8.2 — Global dispatch forecast alignment safeguards

- Parse timezone-aware timestamps for both two-hour forecast bands used by the Global Optimizer.
- Require eight contiguous 15-minute slots in each series and slotwise PV/load alignment within 60 seconds.
- Validate explicit PV P10 and household-load P90 against the associated point forecast before using them as conservative bounds.
- Reject ambiguous timestamps, gaps, non-finite/out-of-range values and inverted conservative bands.
- Preserve battery protection when forecasts are invalid, while blocking forced PV-only charging that would otherwise be based on an unverified positional pairing.
- Include `forecast_alignment_status` in the decision result for diagnostic observability.
- Keep manual EV priority, measured grid-peak handling, freshness gates, actuator permissions and Fronius baseline/readback protection unchanged.

Tests cover time-offset forecast windows, internal timestamp gaps, naive timestamps, inverted PV bands and the independent battery-protection path.

No new sensors or configuration options are introduced. Hardware-in-the-loop validation remains outstanding.
