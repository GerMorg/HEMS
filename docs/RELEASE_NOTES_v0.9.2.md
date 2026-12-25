# v0.9.2 — Event-based mobility evidence

## Change

GO-E connection transitions and genuine odometer updates are captured on every
15-second coordinator cycle, independently of the five-minute household-energy
learning cadence. The mobility event stream is stored separately from raw
energy samples and persisted immediately when evidence changes.

Existing mobility observations are migrated from the previous raw-history
store. Mobility evidence changes trigger an immediate learner refresh, while
the five-minute energy samples and household-load profiles remain unchanged.

## Safety and data boundaries

- ID.4 SoC remains planning-only and is not used by mobility learning or live EV regulation.
- The event stream contains only GO-E connection state and odometer evidence.
- Additional mobility observations cannot overweight household-load learning.
- No new configuration options, entities, or hardware commands.
- The change improves transition capture but still requires validation against the actual GO-E and VW integration update behavior.

## Regression coverage

- Deduplicate unchanged connection/odometer observations.
- Capture plug transitions and later odometer increments as separate events.
- Migrate legacy mobility evidence into the dedicated persistent store.
