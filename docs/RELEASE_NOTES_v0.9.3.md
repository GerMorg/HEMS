# v0.9.3 — Truthful model readiness

## Change

The HEMS model-runtime diagnostic now derives its ready count from explicit
per-model readiness gates. It no longer relies on a generic list of status
strings that can miss valid model states such as a learned mobility model.

Mobility learning is enabled only when the GO-E vehicle-connection entity is
configured. An odometer mapping by itself cannot establish trip boundaries.
The runtime view exposes connection and odometer mapping readiness separately
and explains when the connection dependency is missing.

## Safety and scope

- Diagnostic-only change; no control policy, configuration option, entity, or hardware command is added.
- The odometer remains optional for departure-pattern learning but is needed to label completed-trip distances.
- ID.4 SoC remains planning-only.

## Regression coverage

- Count a learned mobility model as ready when GO-E connection evidence is configured.
- Do not mark odometer-only configuration as enabled mobility learning.
- Preserve the existing optional economic-dispatch and global-optimizer activation gates.
