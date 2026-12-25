# v0.7.1 – household-first Reserva protection

## What changed

When an EV is connected and the Reserva is below the existing shared
`battery_protect_soc_pct` soft target,
HEMS no longer blocks all battery discharge by default. It now caps battery
discharge to the measured household base load plus a 25% headroom margin. This
lets the battery continue supplying ordinary household consumption while
preventing extra EV charging from being silently buffered by the Reserva during
short cloud gaps.

The live controller subtracts fresh GO-E charging power directly from the
current total-house-load balance whenever the EV is connected. The
**Subtract wallbox power from household base load** option prepares the
learned non-EV base-load forecast for PV-priority decisions; it does not
control the live subtraction. If the live GO-E power sensor is missing,
stale or invalid, the permitted battery discharge falls back to 0 kW.

The existing hysteresis remains: protection enters below target −1 percentage
point and returns to native operation only above target +1 percentage point.
PV-first charging into the Reserva remains available when conservative PV P10
minus learned household-load P90 forecasts sufficient surplus and no EV trip
shortfall is outstanding. Fronius WChaMax percentage scaling, safe paired
limit writes/restoration, the grid-charging-OFF interlock and manual-trip
priority are unchanged.

## Configuration

- Keep HEMS in **Active** and explicitly enable **Global optimizer in Active**.
- Configure a usable battery capacity and non-zero maximum charge/discharge kW.
- Map the Fronius charge/discharge limit numbers and enable switches plus the
  read-only Battery grid charging status switch. Enable the native
  **Battery power limit reference** (WChaMax) sensor on the same inverter.
- Check **Subtract wallbox power from household base load** only when the
  household load measurement includes the GO-E wallbox.
- Keep the official Fronius automatic power-limit fallback enabled.

HEMS never enables grid charging or changes the Fronius minimum reserve,
backup reserve or inverter AC power limit. Physical testing with the GEN24,
Reserva and GO-E remains required before unattended operation.
