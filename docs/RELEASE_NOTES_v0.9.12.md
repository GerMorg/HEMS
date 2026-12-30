# HEMS v0.9.12

## Fronius standby / battery power plausibility

- Detects a fresh battery-power measurement whose absolute magnitude exceeds 100 W while a fresh Fronius standby signal is simultaneously active.
- Keeps the measured power unchanged for household energy balance and control calculations; the standby flag does not silently overwrite a fresh measurement.
- Marks the battery-power source as `standby_power_mismatch`, which raises the existing HEMS data-quality state to `warning`.
- Exposes the mismatch magnitude, tolerance, standby state, original measurement status, effective value, and explanation on existing diagnostic attributes.
- Small residuals up to and including 100 W are ignored as a deadband. Stale or unavailable standby signals do not create this warning.
- Adds no new sensor entities and no new configuration options.
