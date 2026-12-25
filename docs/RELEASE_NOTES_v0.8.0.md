# v0.8.0 — Unified model runtime

- Add a single diagnostic sensor that reports the effective runtime state of PV forecasting, PV forecast verification, household-load learning, mobility learning, economic dispatch, Global Optimizer and EV trip planning.
- Expose each model's enabled state, readiness/status, data support, forecast source, current action and blocking reason where available.
- Clarify that foundational models run automatically, while economic dispatch and Global Optimizer remain opt-in with their existing safety gates.
- Keep the runtime registry read-only: it does not grant control permissions or bypass Active mode, Fronius interlocks, GO-E freshness checks or baseline recovery.
- Update the development roadmap to reflect implemented capabilities and prioritize a common predictive dispatch horizon, validated Austrian tariff modelling, mobility lifecycle learning and hardware rollout.
- Add regression tests for enabled/disabled states and model dependency visibility.

Hardware-in-the-loop validation remains outstanding.
