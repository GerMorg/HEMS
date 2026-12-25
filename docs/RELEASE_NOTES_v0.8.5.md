# v0.8.5 — Quarter-hour economic dispatch precision

The 24-hour DP planner publishes its full 96-slot quarter-hour battery schedule alongside the 24-hour hourly summary. The Global Optimizer consumes and timestamp-validates the first quarter-hour target; hourly averages are presentation data only and cannot authorize immediate actuator setpoints.

Missing, malformed or misaligned quarter-hour schedules are rejected as control inputs. No new entities, options or mappings are introduced. Existing Fronius interlocks, baseline recovery, manual trip priority, and ID.4 planning-only SoC policy remain unchanged. Hardware validation remains required.

Regression coverage verifies 96 chronological slots, explicit zero and positive quarter-hour targets, timestamp mismatch rejection, and rejection of hourly-only legacy plans.
