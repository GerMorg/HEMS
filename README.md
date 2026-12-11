# Home Energy Manager (HEMS)

**A local-first, forecast-aware Home Assistant energy-management integration.**

HEMS is being developed for a coordinated home energy system built around a Fronius GEN24/Reserva battery, a go-e flex charging station and Volkswagen vehicle telemetry. Its goal is to optimize the combined electricity, grid-capacity and mobility costs while keeping device-level protection inside the native Fronius and go-e systems.

> **Current status — v0.1.0 foundation / alpha**
>
> - Home Assistant UI setup and guided options flow.
> - Best-effort discovery of Fronius, go-e and VW-related sensor entities.
> - Centralized energy snapshot and local measurement history.
> - Quarter-hour grid-import averaging and monthly peak tracking.
> - A transparent weekday/hour household-load baseline learner.
> - Monitor and Shadow modes.
> - **No device control is enabled in this version.** Wallbox and inverter entities are read-only inputs.

## Design principles

1. **One writer per control point.** HEMS will be the sole high-level controller for each writable entity. Native inverter, battery, backup and EVSE protections remain authoritative.
2. **Local-first and failure-safe.** A cloud or forecast provider outage must not compromise local electrical protections.
3. **Measure before controlling.** Sign conventions, sensor freshness, 15-minute aggregation and device capabilities must be validated before enabling automation.
4. **Optimize total cost, not self-consumption alone.** Import energy, feed-in remuneration, monthly capacity charges, battery wear and mobility requirements belong in one objective.
5. **Learn transparently.** Baselines and later ML models must be measurable, versioned and promoted only after time-ordered backtests.
6. **Keep setup simple.** A short first-run flow is followed by auto-detected, prefilled sensor mapping and tariff options.

## Installation

### HACS custom repository

1. In Home Assistant, open **HACS → Integrations → ⋮ → Custom repositories**.
2. Add **https://github.com/GerMorg/HEMS** with category **Integration**.
3. Install **Home Energy Manager** and restart Home Assistant.
4. Open **Settings → Devices & services → Add integration** and search for **Home Energy Manager**.
5. Complete the short setup. Then open the new integration's **Configure** dialog to review detected sensor mappings, grid-power sign and tariff inputs.

The repository is not yet in the default HACS catalog. Install it as a custom repository until it is published there.

### Manual installation

Copy the folder **custom_components/home_energy_manager** into the Home Assistant configuration directory under **custom_components/**, restart Home Assistant, then add the integration from **Settings → Devices & services**.

## First configuration

The initial setup does not require credentials or device API access. HEMS reads existing Home Assistant entities.

The options flow can map:

| Role | Typical source |
|---|---|
| Grid power | Fronius Smart Meter / grid power sensor |
| PV power | Fronius inverter |
| House load | Fronius power-flow / house-consumption sensor |
| Battery SoC and power | Fronius Reserva |
| Vehicle SoC | Volkswagen EU Data Act integration |
| EV charging power | go-e APIv2 Connect integration |
| PV forecast today/tomorrow | A forecast integration such as Helios, when matching sensors exist |

Automatic discovery is heuristic. Confirm each selected entity, especially the grid power sensor. Import may be represented as a positive or negative number depending on the source; choose the matching sign in the options flow. Do not rely on the default until it has been checked against a known import and export event.

The initial 10 kW grid reference is a configurable planning placeholder, not a statement of the binding capacity assigned by the DSO. Confirm the value and tariff with the network operator before using cost calculations.

## Operating modes

- **Monitor:** collect data and expose measurements.
- **Shadow:** additionally calculate non-binding peak-shaving recommendations.
- **Automatic control:** intentionally unavailable in v0.1.x.

The current quarter-hour figure is a live estimate based on HEMS sensor samples. Completed intervals are retained for HEMS-observed peak tracking only when sample coverage is sufficient and there is no material sampling gap. This avoids treating a partial interval after a restart as a valid HEMS interval. It is not an official DSO billing value: the monthly maximum may have occurred before HEMS was installed, and legally relevant settlement values must come from the network operator's smart-meter data.

## Entities

HEMS creates a single Home Assistant device containing:

- Grid power and positive-only grid import.
- PV and household load power.
- Home battery SoC and power.
- Vehicle SoC and EV charging power.
- Optional PV forecast values selected in the options.
- Current quarter-hour average and monthly peak grid import.
- Learned next-hour household-load baseline.
- Learning sample count, setup status and operating mode.
- An entity-discovery refresh button and Monitor/Shadow selector.

## Data retention and privacy

HEMS stores a compact local history in Home Assistant's storage directory. The current default retention window is 45 days. No external HEMS cloud service is used. Sensor values are not transmitted to third parties by this foundation version.

## Development

- Pure calculation and learning logic lives in **hem_core/** so it can be tested independently of Home Assistant.
- Home Assistant-specific code lives in **custom_components/home_energy_manager/**.
- Run **pip install -r requirements-test.txt**, then **ruff check .** and **pytest**.
- See **docs/ARCHITECTURE.md** and **docs/ROADMAP.md**.

## Current limitations

This is the safe foundation, not yet the complete energy optimizer. Direct GeoSphere API ingestion, Helios forecast comparison/calibration, EMHASS optimization, import/export cost simulation, historical Recorder backfill, ID.4 trip planning and device actuation are planned follow-on increments. None of those capabilities should be inferred from the presence of the current entities.
