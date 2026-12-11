# HEMS architecture

## Runtime boundaries

- **Home Assistant integrations remain device adapters.** HEMS reads their states and, in later releases, will use only documented HA services/entities for writable controls.
- **HEMS coordinator** resolves mappings, reads the latest state snapshot and feeds local history.
- **Pure core (hem_core/)** contains unit normalization, demand calculations, shadow decisions and baseline learning. It must remain importable without Home Assistant.
- **Local history** is persisted using Home Assistant's Store; no separate database service is required for the initial release.
- **Platforms** publish sensors, one operating-mode selector and one safe rediscovery button.

## Data flow

1. HEMS auto-discovers likely sensors from entity IDs and friendly names.
2. Explicit mappings from the Options UI override automatic candidates.
3. The coordinator reads all mapped entities every 15 seconds. It never writes to those entities.
4. Grid power is normalized to import-only watts using the configured sign convention.
5. Live readings are accumulated into UTC-aligned 15-minute buckets.
6. Completed HEMS-observed buckets are retained only with at least 12 minutes of coverage, at least 15 samples and no sampling gap above 120 seconds. These sample-derived figures are estimates, not official DSO settlement values; monthly peak tracking begins when HEMS starts collecting data.
7. Every five minutes, a compact sample is retained for household-load learning.
8. The learner estimates the next 24 hourly house-load values using weekday/hour medians, with transparent fallbacks.
9. Shadow mode emits a recommendation only. No action is sent to Fronius, go-e or the vehicle.

## Safety model

- Monitor and Shadow are the only available operating modes.
- Unknown/unavailable values remain null; they are not silently interpreted as zero.
- Missing grid telemetry disables peak recommendations.
- A configured grid reference is a planning input. It is not proof of the connection's legal or tariff capacity.
- A future control release must include stale-data guards, write ownership, actuator bounds, command acknowledgement, manual override and watchdog/fallback behavior.
- Fronius backup switching and native inverter protection remain outside HEMS control.

## Forecast and optimization evolution

The intended next layers are:

1. Direct integration of GeoSphere Austria C-LAEF forecasts for the installation location.
2. Helios Forecast as a physical/local PV forecast baseline, with output and curtailment-aware residual calibration.
3. EMHASS or a verified equivalent for household load prediction and constrained scheduling.
4. A dedicated ID.4 mobility model and manual trip planner.
5. Austrian import/export tariff and monthly capacity-charge model.
6. A receding-horizon dispatcher and a fast EVSE-only control loop.
7. Fronius reserve recommendations, followed by tightly bounded setpoint control after hardware-specific validation.

Do not combine separate device writers. HEMS must remain the only high-level writer for a control point once automation is enabled.
