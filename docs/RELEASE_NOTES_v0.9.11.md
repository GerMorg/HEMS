# HEMS v0.9.11

## Reserva forecast reliability and diagnostics

- The dynamic Reserva target now uses the longest contiguous common PV P10 / household-load P90 forecast segment.
- A later missing or low-confidence slot no longer invalidates an already valid first 24–72 hours. Forecasts still require at least 24 contiguous hours and matching quarter-hour timestamps.
- No values are interpolated across gaps and no weak load forecast is promoted to a trusted one.
- The configured Battery Protection Target remains the safe fallback whenever the first 24 hours do not meet the forecast-quality requirements.
- Diagnostics now expose valid quarter-hour slots, usable horizon, minimum load confidence, the reason for rejection, and the reason a longer forecast was truncated.
- The two-hour PV-surplus window also aligns by exact common quarter-hour timestamps, so a one-slot difference in provider refresh anchors does not unnecessarily disable PV-priority calculation.

The change affects the dynamic forecast-derived soft battery target only. It does not change the Fronius native minimum/backup reserve, enable grid charging, or weaken GO-E/vehicle safety gates.
