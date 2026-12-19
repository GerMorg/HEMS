# HEMS dashboard

## ID.4 trip planning

After mapping an ID.4 state-of-charge sensor in the HEMS configuration, the
integration creates these native Home Assistant entities on the HEMS device:

| Entity | Purpose |
| --- | --- |
| **ID.4 Abfahrtsdatum** | Local departure date |
| **ID.4 Abfahrtszeit** | Local departure time |
| **ID.4 Streckenlänge** | Total route distance in kilometres |
| **ID.4-Fahrt planen** | Saves the one-off trip using the same validation as the HEMS service |
| **ID.4-Fahrtplan löschen** | Removes the manual plan and returns priority to learned mobility |
| **ID.4-Fahrtplanung** | Shows input readiness, SoC freshness, range and control-mode status |

To add the form to a dashboard:

1. Open the dashboard and select **Edit dashboard**.
2. Add the built-in **Entities** card.
3. Select the HEMS device and add the six entities listed above.
4. Save the card.

After upgrading to 0.6.8, replace the previous combined **ID.4 Abfahrt**
entity in an existing card with the new **ID.4 Abfahrtsdatum** and
**ID.4 Abfahrtszeit** entities.

The date, time and distance values are stored together in the HEMS local history
and survive Home Assistant restarts. Date and time are separate native input
rows, so both can be changed directly in the card without opening a second
dialog. The plan button becomes available as soon as the date, time and distance
have been explicitly confirmed, the departure is in the future, the vehicle
configuration is valid and a fresh ID.4 SoC is available. The visible defaults
cannot accidentally be submitted. Its availability is recalculated whenever
one of the form inputs or the coordinator data changes.

A manual plan requires a mapped ID.4 SoC sensor with a reading no older than
30 minutes and a configured usable vehicle battery capacity and consumption
estimate. An impossible route is reported as insufficient range; it is never
silently capped at 100%.

The status entity also makes the operating mode explicit. A saved trip in
Monitor or Shadow is only stored and displayed. Actual vehicle charging control
requires HEMS **Active** mode and valid mapped go-e control entities. A
manual trip takes priority over the configured grid-import target once its
charging window begins: HEMS keeps the live go-e current/adapter limits, uses
three phases when the mapped charger supports them, releases Fronius battery
discharge above the configured protection reserve, and allows additional grid
import if required. Before that window, native PV/ECO charging remains in
control. Urgent Default/Basic charging is supervised by the go-e native DWO
energy ceiling and the live vehicle SoC. The dashboard does not bypass the
existing Active-mode safety gate or electrical/device protections.

HEMS deliberately uses Home Assistant's built-in entities and card instead of
a separate custom frontend. This keeps the form available on mobile and desktop
without an extra HACS card, dashboard resource or user-managed input helpers.
