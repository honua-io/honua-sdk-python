---
type: index
title: "Command-line clients"
description: "The honua and honua-admin console scripts that the PyPI packages install, and where each command is documented."
tags: [cli, operator]
---
# Command-line clients

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](../native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

The PyPI packages install two console scripts:

| Script | Installed by | Commands |
|--------|--------------|----------|
| `honua` | `honua-sdk` | `services`, `layers`, `query`, `style apply`, `doctor`, `gp` (separate devkit required). When `honua-admin` is installed it also has `datasource`, `layer` and `proposal`. `admin`, `map` and the other [JavaScript CLI commands](reference.md#honua-admin-and-other-javascript-cli-commands) forward to an installed `@honua/sdk-js`. |
| `honua-admin` | `honua-admin` | `datasource`, `layer`, `proposal` |

`honua datasource ...` and `honua-admin datasource ...` run the same code, and
so do the `layer` and `proposal` groups. Install both packages to get the
full operator workflow:

```bash
pip install honua-sdk honua-admin
```

- [Run the operator workflow from a terminal](operator-workflow.md): create
  and test a Connection, publish a layer, query it, approve a proposal, then
  disable the Layer.
- [Command reference](reference.md): every command, its options, its JSON
  output and its exit codes.
- [Collect a support bundle](../diagnostic-bundles.md): `honua doctor`.
- [Local GP development](reference.md#local-gp-development): other `honua gp` commands delegate to the separately installed devkit.
- [Diagnose a GP job](reference.md#diagnose-a-gp-job): `honua gp inspect` and `honua gp logs` read `honua.job-diagnostics/v1`.
