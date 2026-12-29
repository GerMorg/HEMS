# HEMS v0.9.6 — forecast-based Reserva-first PV allocation

## Summary

HEMS now coordinates surplus-PV allocation between the ID.4 and the Fronius Reserva. When a trip plan has no energy shortfall, or a fresh planning-only ID.4 snapshot confirms that the configured vehicle baseline is already met, the Reserva can receive first access to PV until its forecast-derived target is satisfied. The EVSE is then released when the forecast shows enough storable surplus after the battery target has been covered.

## Optimizer model

- Compute a dynamic battery target from aligned conservative PV P10 and learned house-load P90 quarter-hour profiles. Require at least 24 hours of coverage; use up to 72 hours when both sources support it.
- Estimate the maximum cumulative energy deficit across the common forecast horizon, add the configured battery reserve floor, and take the greater of that value and the configured Battery protection target.
- Include one-way conversion efficiency and the configured maximum charge power. Cap the derived battery target at 95%.
- If the storage forecast is incomplete, stale, low-confidence or misaligned, keep the configured target. Do not invent missing forecast values.
- For the next two hours, compare storable PV surplus (limited by Fronius charge power and efficiency) against the remaining battery target gap. Entry and release margins of 0.75 kWh and 1.25 kWh respectively add hysteresis.

## GO-E control

- Retain GO-E ECO as the operating mode.
- When Reserva-first is active, use the same-device GO-E APIv2 Force State select (FRC) in Off state; do not use the integration's five-minute stop-charging service.
- Capture and persist the original state only when the enabled select is unambiguously associated with the mapped charger and currently Neutral (0).
- Restore Neutral when vehicle energy is needed, the battery target is met, sufficient surplus is forecast, the car disconnects, or Active control is released.
- Respect pre-existing Force Off/On states and any subsequent external change. If a saved state cannot be restored, report it and do not claim a scheduled charging mode has been successfully activated.

## Priority and safety

1. Explicitly prioritised manual emergency trips are never delayed by the new Reserva-first policy.
2. Any known trip or baseline charge shortfall above 100 Wh releases the GO-E.
3. A known zero shortfall or a fresh planning-only vehicle snapshot at/above the configured ID.4 baseline permits Reserva-first allocation.
4. Unknown/stale vehicle energy does not prove that the car is ready and does not authorize a pause.
5. The ID.4 SoC is not read by live charging regulation. Live EVSE power and session energy continue to come from GO-E / Home Assistant.
6. Existing grid import limits, Fronius grid-charging interlock, battery discharge caps and baseline recovery remain authoritative.

No new configuration setting or entity is added. Existing model-runtime and EV plan diagnostics expose the dynamic target, forecast coverage/deficit, short-term storable PV surplus, allocation decision and GO-E Force State outcome.

## Validation and rollout

Automated tests cover reserve-target calculation, 24–72-hour coverage, fallback on incomplete forecasts, surplus hysteresis, EV shortfall/manual priority and GO-E Force State ownership/restoration.

The changes have not been physically validated on the target GEN24, Reserva and GO-E installation. Hardware-in-the-loop validation remains outstanding; start with close observation of the GO-E Force State, Fronius charge limit, battery SoC and quarter-hour grid import before relying on unattended control.
