# HEMS dashboard

## ID.4 trip planning

After mapping an ID.4 state-of-charge sensor in the HEMS configuration, the
integration creates these native Home Assistant entities on the HEMS device:

| Entity | Purpose |
| --- | --- |
| **ID.4 Abfahrt** | Date and local time when the vehicle must be ready |
| **ID.4 Streckenlänge** | Total route distance in kilometres |
| **ID.4-Fahrt planen** | Saves the one-off trip using the same validation as the HEMS service |
| **ID.4-Fahrtplan löschen** | Removes the manual plan and returns priority to learned mobility |
| **ID.4 trip planning status** | Shows input readiness, SoC freshness, range and control-mode status |

To add the form to a dashboard:

1. Open the dashboard and select **Edit dashboard**.
2. Add the built-in **Entities** card.
3. Select the HEMS device and add the five entities listed above.
4. Save the card.

The date/time and distance values are stored in the HEMS local history. They
survive Home Assistant restarts. The plan button stays unavailable until both
fields have been changed explicitly; the initial displayed values are only
placeholders and cannot accidentally be submitted.

A manual plan requires a mapped ID.4 SoC sensor with a reading no older than
30 minutes and a configured usable vehicle battery capacity and consumption
estimate. An impossible route is reported as insufficient range; it is never
silently capped at 100%.

The status entity also makes the operating mode explicit. A saved trip in
Monitor or Shadow is only stored and displayed. Actual vehicle charging control
requires HEMS **Active** mode and valid mapped go-e control entities. The
dashboard does not bypass the existing Active-mode safety gate.

HEMS deliberately uses Home Assistant's built-in entities and card instead of
a separate custom frontend. This keeps the form available on mobile and desktop
without an extra HACS card, dashboard resource or user-managed input helpers.
