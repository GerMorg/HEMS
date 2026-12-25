# v0.8.3 — Respect explicit economic dispatch decisions

- A ready, time-matched 24-hour DP schedule is authoritative for the next-hour battery charge cap, including a valid explicit 0 W target.
- The first hourly schedule timestamp must match the validated PV/load forecast horizon within 60 seconds.
- Distinguish unavailable, non-ready, malformed, timestamp-mismatched and invalid-power schedules.
- Only when no valid matching schedule exists may the existing conservative PV P10 / load P90 surplus rule provide the fallback charge cap.
- A zero target suppresses forced PV charging while preserving the low-SoC battery-protection path.
- Expose the schedule status and accepted scheduled kW through the existing HEMS model-runtime attributes, without adding sensors or configuration options.

Regression tests cover explicit zero, a positive schedule cap, a schedule from a different quarter-hour, malformed charge power and runtime visibility of 0.0 kW.

No Fronius/go-e control permissions, manual trip priority, measured grid-peak path, ID.4 live-control policy or actuator baseline/readback safety logic is changed. Hardware-in-the-loop validation remains outstanding.
