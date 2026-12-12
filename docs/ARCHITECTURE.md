# HEMS architecture

## Runtime boundaries

- **Home Assistant integrations are read-only device adapters.** HEMS consumes states from Fronius, go-e and Volkswagen integrations. No service is called to change device settings.
- **HEMS coordinator** resolves mappings, reads the latest state snapshot, feeds local history and updates the forecast provider.
- **Pure core (`custom_components/home_energy_manager/hem_core/`)** contains unit normalization, calendar classification, demand forecasting, solar geometry, PV conversion, forecast verification and the 24-hour battery dispatch solver. It remains importable independently of Home Assistant.
- **Local history** is persisted using Home Assistant's Store; no separate database service is required. Raw samples are saved hourly with a 45-day retention window. Compact quarter-hour load profiles are partitioned by UTC month, retained for up to 730 days and flushed every six hours or on unload; their month manifest is stored with the rolling history. Store serialization runs in the executor rather than on the metering event loop.
- **Platforms** publish sensors, one operating-mode selector and a safe rediscovery button.

## Data flow

1. Explicit Options-UI mappings are authoritative. Heuristic sensor discovery is suggestions-only and is used at runtime only after the user opts in. Grid import and export are mapped independently; the former signed net-grid mapping remains a migration fallback.
2. The coordinator reads mapped entities every 15 seconds, records source unit and age, and rejects unavailable, stale, non-numeric, unsupported-unit and out-of-range values. Invalid values remain null rather than becoming zero.
3. Grid import and export are normalized independently to positive watts. The signed net grid sensor is calculated as import minus export (or read from the legacy signed meter). Inverter AC production is normalized to positive watts; battery power is normalized to positive charging and negative discharging.
4. Live import readings are accumulated into UTC-aligned 15-minute buckets. Completed HEMS-observed buckets require sufficient coverage, at least 15 samples and no material sampling gap.
5. Household demand is derived as inverter production + grid import - grid export. An optional battery-flow correction subtracts battery charging and adds battery discharging when the inverter channel is a PV-generation measurement upstream of battery flow. Every five minutes, a compact calculated household-load/PV sample is retained locally; EV charging can be subtracted from the base-load training series.
6. Every five-minute valid household-load sample is retained in the 45-day raw store and folded into a UTC-aligned quarter-hour profile. The profile store is retained for 730 days; a quarter is learned only when it has at least two valid readings, adequate time coverage and no material sampling gap. Base demand and total demand including EV charging are stored separately. Legacy normalization versions are excluded from the current learner.
7. The learner predicts 672 quarter-hour slots (seven rolling days) using the Home Assistant timezone. It prefers same day-class/season analogues, then same class, working/non-working plus season, weekday plus season, same weekday, working/non-working and all-day slot pools. Austrian national holidays, regional patron/school-free days, Saturdays, Sundays and bridge days are distinct calendar classes. Seasonal analogues use a slower 120-day recency half-life; broader fallbacks use 45 days. Empirical P10/P50/P90 values, support days, confidence and fallback source remain visible. Hourly aggregates expose the next 72 hours; local-day aggregates expose the next seven-day horizon, with DST-aware 23/24/25-hour days.
8. An optional read-only Home Assistant calendar supplies school-holiday and household-absence dates. Its events are expanded using local dates, cached independently and refreshed in the background. Calendar errors do not delay metering or disable the built-in Austrian holiday model.
9. The coordinator schedules a separate, non-blocking PV forecast refresh at most once per minute. In Auto mode the provider prefers the local Helios Forecast service when available; otherwise it queries GeoSphere Austria's C-LAEF AlpeAdria weather endpoint using the configured latitude/longitude. Source adapters retain their own cache/refresh cadence, and weather requests never delay the 15-second metering loop. Obsolete requests are discarded on options changes and outstanding requests are cancelled on unload.
10. GeoSphere irradiance and temperature are converted to AC-side PV estimates for up to two roof planes. The model includes solar position, irradiance transposition, NOCT module temperature, temperature derating, system losses and optional inverter clipping.
11. Fixed forecast horizons are stored and later verified against local five-minute PV readings. Snapshot issue timestamps are tied to the source retrieval time, making repeated coordinator polls idempotent. MAE, RMSE, bias and WAPE are exposed by source and lead time after at least four verified intervals. These metrics are diagnostic only; automatic residual or ensemble calibration is not enabled.
12. The optional economic planner requires explicit tariff and battery parameters, timestamped battery SoC no older than 15 minutes, a valid household-load sample no older than one hour, a PV forecast retrieval no older than six hours, 96 load predictions and a complete aligned 24-hour PV profile. It uses 96 quarter-hour steps and dynamic programming over discretized battery energy states. Charging/discharging losses, a soft reserve, AC power limits, throughput wear cost and a terminal SoC at least equal to the initial SoC are included. Import, export and wear costs are compared with a no-battery baseline. The CPU-heavy solver runs through Home Assistant's executor; obsolete results are discarded if settings change during calculation.
13. Import and export prices are held constant over the 24-hour horizon. Hourly schedule rows are exposed as diagnostics; no future command plan is persisted or sent to a device.
14. Monitor and Shadow modes publish validated measurements, status/diagnostic sensors and non-binding peak-shaving/economic suggestions. No command is sent to Fronius, go-e or the vehicle.

## Safety model

- Monitor and Shadow are the only available operating modes. The economic planner is opt-in and runs only in Shadow.
- Unknown/unavailable values remain null; they are not silently interpreted as zero.
- Missing, stale, incorrectly typed or implausible grid telemetry disables peak recommendations. Household demand remains unavailable until inverter production and both grid flows are valid. Per-role source diagnostics and the derived calculation inputs are exposed in sensor attributes.
- A configured grid reference is a planning input. It is not proof of the connection's legal or tariff capacity.
- Economic planning must remain unavailable when required forecasts, SoC, tariffs or battery limits are invalid or incomplete. It must not infer missing data as zero.
- The 24-hour planner uses flat prices and does not include monthly capacity charges, dynamic tariffs or vehicle departure constraints; its output must not be interpreted as a complete Austrian bill optimization.
- GeoSphere cached weather data is usable for at most nine hours after retrieval. A transient failure preserves the last good forecast only within that bound; older data is rejected, and the original provider error remains visible.
- A future control release must include stale-data guards, write ownership, actuator bounds, command acknowledgement, manual override and watchdog/fallback behavior.
- Fronius backup switching and native inverter protection remain outside HEMS control.

## Next engineering layers

1. Backfill remaining gaps in long-term profiles from Home Assistant Recorder, with strict source/normalization validation.
2. Add GeoSphere ensemble-derived PV P10/P50/P90 scenarios and real-data residual calibration, with chronological validation and source/horizon-specific evaluation.
3. Add weather-conditioned household demand (temperature/heating/cooling), explicit flexible-load classes and a validated ID.4 trip/energy learner.
4. Add school-holiday calendar providers for Austrian states and improve regional vacation semantics when official dates are available.
5. Extend the initial flat-price planner with hourly dynamic Austrian import/export tariffs, taxes, variable network charges and monthly capacity-charge modelling; then validate a 48–72-hour receding horizon using chronological backtests.
6. Validate go-e APIv2 control capabilities, then introduce a guarded EVSE-only control loop after shadow-mode acceptance and hardware-in-the-loop tests.
7. Consider Fronius reserve recommendations and, only much later, tightly bounded setpoint control after hardware-specific validation.

Do not combine separate device writers. HEMS must remain the only high-level writer for a control point once automation is eventually enabled.
