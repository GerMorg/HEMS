# HEMS v0.9.7 — GO-E reserve-allocation recovery hardening

The GO-E PV allocation decision and Force State ownership transition now occur
before later GO-E baseline capture and schedule writes. This prevents a later
configuration or setpoint error from silently retaining a stale optimizer-owned
Reserva-first hold.

On early exits caused by missing mappings/services, an unavailable or stale EV
connection signal, or invalid phase-mode mapping, HEMS first tries to restore
the saved GO-E Force State baseline. If restore cannot be confirmed, the
failure is explicit and the saved baseline is retained for retry. User-created
Force Off/On states and subsequent external changes remain untouched.

The change uses the existing native GO-E APIv2 Force State select and the
existing readback-confirmed actuator path. No new entities or options are
introduced.

Validation is automated with regression tests. Physical GO-E / GEN24 / Reserva
validation remains outstanding.
