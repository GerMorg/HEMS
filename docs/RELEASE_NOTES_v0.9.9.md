# HEMS v0.9.9 — telemetry integrity, actuator confirmation and recovery

Version 0.9.9 closes several additional correctness gaps found in the repository-wide actuator and mobility audit.

## Changes

- Reject sensor timestamps more than 60 seconds in the future across mapped numeric/binary telemetry, EV connection state, GO-E session energy, Fronius WChaMax and the grid-charging interlock.
- Require fresh native Home Assistant state before accepting actuator no-op/readback comparisons, baseline captures, GO-E dynamic current/DWO capability values and adapter-current detection.
- Confirm Fronius writes only after the official Modbus coordinator refresh has returned the requested setpoint in the entity state.
- Preserve the GO-E connection entity's actual `last_changed` event time separately from HEMS observation time so delayed polling/restarts do not shift trip boundaries.
- Complete a pending mobility trip when its return odometer becomes visible at the next unplug boundary, while refusing to attribute an odometer update that could already include distance from the next journey.
- Refuse integration unload until all saved GO-E/Fronius baselines have been restored. While unload is blocked, the adapter remains in recovery-only mode and retries baseline restoration without issuing new control commands.
- Expose Fronius rollback failures instead of returning a normal/not-ready status when the old setpoints could not be restored.

## Validation

Ruff, Python compilation and the full unit suite run in GitHub Actions. Green CI verifies software behavior only. Actual GO-E / GEN24 / Reserva operation, sensor timestamp quality on the installed Home Assistant instance and chronological replay with the user's own history still require field validation.

## Still out of scope

Time-variable Austrian import/export tariffs, taxes, variable network charges and monthly capacity/peak-charge optimization remain separate feature work until a suitable tariff data source and billing assumptions are configured.
