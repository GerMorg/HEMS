# Home Energy Manager

**Version 0.8.3 — uncertainty-aware planning and optimizer-schedule authority alpha**

HEMS is a local-first Home Assistant energy-management integration for coordinated PV, household demand, Fronius/Reserva battery and go-e EV charging. It includes calendar-aware demand learning, PV forecast generation and verification, quarter-hour grid-peak estimation, mobility evidence and a guarded, opt-in Active control adapter.

The 24-hour economic battery planner is read-only. It uses a 96-step dynamic-programming schedule, battery losses and wear cost, and a transparent blend of point-forecast costs with a conservative household-load P90 / PV P10 stress scenario. Empirical quantiles and heuristic fallbacks are reported separately; they are not probability guarantees. The Active Global Optimizer also requires its two-hour PV P10 and load P90 profiles to have valid, contiguous and mutually aligned quarter-hour timestamps before it can force PV-only battery charging. A time-matched DP schedule is authoritative for the next-hour battery charge cap: an explicit zero target is honoured; unavailable or invalid schedules are distinguished and use only the conservative PV-surplus fallback.

Monitor and Shadow do not send device commands. Active is an explicit opt-in and does not bypass mapping validation, telemetry freshness, Fronius interlocks, GO-E acknowledgements, captured baselines or readback. Vehicle cloud SoC is used only as a planning snapshot and not for live EV charging regulation.

For current installation instructions, entity mapping, configuration, dashboard guidance, safety boundaries and limitations, see the [README](https://github.com/GerMorg/HEMS#installation) and [system overview](https://github.com/GerMorg/HEMS/blob/main/docs/SYSTEM_OVERVIEW.md).

Hardware-in-the-loop validation on the target Fronius GEN24/Reserva and go-e installation remains required before relying on automatic control.
