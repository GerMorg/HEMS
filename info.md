# Home Energy Manager

**Version 0.5.0 — read-only alpha**

HEMS brings Fronius, go-e, Volkswagen and PV forecast data into one local-first Home Assistant integration. It includes a household-load learner, time-weighted quarter-hour grid-import monitoring and projection, GeoSphere C-LAEF PV forecasting with configurable installation geometry, optional Helios Forecast input and local forecast-verification metrics. The entity model keeps the core measurements and exposes optional sources only when configured.

HEMS currently has **Monitor** and **Shadow** modes only. It does not send control commands to the Fronius inverter, Reserva battery, go-e wallbox or Volkswagen vehicle.

For installation instructions, sensor mapping, forecast configuration and current limitations, see the [README](https://github.com/GerMorg/HEMS#installation).
