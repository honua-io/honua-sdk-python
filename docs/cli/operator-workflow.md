---
type: guide
title: "Run the operator workflow from a terminal"
description: "Create and test a PostGIS Connection, publish a table, query and count it, approve an agent's proposal as a second principal, then disable the Layer, using only the PyPI command-line clients."
resource: "honua://capability/admin.control-plane"
tags: [cli, operator, publish, approval]
---
# Run the operator workflow from a terminal

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](../native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

This guide runs a Layer lifecycle from the shell with the `honua` script.
Every step is one command, and with `--json` each one prints a JSON object you
can pipe into `jq`.

## Before you start

```bash
pip install honua-sdk honua-admin
export HONUA_BASE_URL=https://honua.example.com
export HONUA_ADMIN_KEY=...   # control-plane commands: datasource, layer, proposal
export HONUA_API_KEY=...     # data-plane commands: services, layers, query
```

The control-plane commands read `--api-key`, then `HONUA_ADMIN_KEY`, then
`HONUA_API_KEY`. The data-plane commands read `--api-key`, then
`HONUA_API_KEY`.

## 1. Find the published services

```bash
honua services --json
```

## 2. Create a Connection and test it

The password never goes on the command line. Name an environment variable
that holds it with `--password-env`, pipe it in with `--password-stdin`, or put
it in a `--body` file that only you can read.

```bash
export FIXTURE_DB_PASSWORD=...
honua datasource create \
  --name lifecycle --host db.example.com --port 5432 --database gis --username honua \
  --password-env FIXTURE_DB_PASSWORD --ssl-mode Require --json
```

The result carries `connectionId`. Test the stored connection:

```bash
honua datasource test conn-1 --json
```

The command exits `1` when the server reports `"isHealthy": false`.

## 3. Publish a table and list it

```bash
honua layer publish conn-1 \
  --schema honua_data --table lifecycle_sites --layer-name lifecycle_sites \
  --service-name lifecycle --geometry-column geom --geometry-type Point \
  --srid 4326 --primary-key gid --json
honua layer list conn-1 --service-name lifecycle --json
```

`publish` prints both the new layer's `storageLayerId` (for control-plane
commands such as `disable` and `enable`) and its `serviceLayerIndex` (the layer
number inside its service, starting from `0`, used by `honua query`). You can
also pass the whole request as JSON with `--body layer.json`, and flags override
fields from the file.

## 4. Query and count the features

```bash
honua query lifecycle 0 --where "status = 'open'" --format geojson
honua query lifecycle 0 --count --json
```

`query` makes one request and prints the server's page as GeoJSON (the
default) or as GeoServices REST JSON (`--format json`). If the server cut the page short,
it carries `exceededTransferLimit`; use `--limit` and `--offset` to read the
next page.

## 5. Approve a proposal as a separate principal

Governed principals don't publish directly. When an agent calls the MCP
`honua_publish_service` tool, the server records a proposal and waits for
approval. The command line has no submit command, because the server has no
REST call for submitting a proposal. Find the waiting proposal, then approve it
with a different key:

```bash
honua proposal list --status AwaitingApproval --json
honua proposal approve prop-123 --api-key "$APPROVER_KEY" --json
honua proposal read prop-123 --wait --api-key "$APPROVER_KEY" --json
```

If the principal that requested the proposal tries to approve it, the server
refuses: the command exits `1` and prints `error: HTTP 403: ...` on stderr.
`read --wait` polls once a second until the status is terminal (`Succeeded`,
`Failed`, `Rejected`, `RolledBack` or `Cancelled`). It exits `1` if that
doesn't happen within `--wait-timeout` seconds (default 120). To turn a
proposal down instead, run `honua proposal reject prop-123 --reason "..."`.

## 6. Disable the Layer

```bash
honua layer disable conn-1 1 --service-name lifecycle --json
honua query lifecycle 0   # exits 1: error: HTTP 404: ...
```

`disable` takes the `storageLayerId` (`1`) and turns the layer off while
keeping its definition. `honua query` takes the `serviceLayerIndex` (`0`).
`honua layer enable conn-1 1` turns it back on.

See the [command reference](reference.md) for every option.
