# HEMS v0.9.10 — GO-E Force State freshness and ownership

## Changes

- Confirm an existing HEMS-owned GO-E Force State hold only from a fresh native entity state.
- Preserve saved Force State baselines when the entity is stale, unavailable or reports an invalid state.
- Block further GO-E schedule transitions while a persisted Force State baseline cannot be verified.
- Do not interpret stale state as a user override and discard the recovery baseline.
- Add regression coverage for stale hold, stale release, and stale first-time acquisition.

## Validation

Ruff, Python compilation and the full unit suite run in GitHub Actions. Hardware-in-the-loop validation on the actual GO-E / GEN24 / Reserva installation remains required.
