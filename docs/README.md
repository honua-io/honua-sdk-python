---
type: index
title: "Long-form documentation map"
description: "What lives in this docs directory and in what order to read it, from the quickstart through the deep-dives to the generated API reference."
resource: "https://pypi.org/project/honua-sdk/"
tags: [sdk, python, navigation]
---
# Honua SDK Documentation

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Start there for native Python gRPC setup, signed private URLs and regeneration after changes. OGC API and GeoServices REST examples below are compatibility workflows.

This directory holds the long-form docs for the Honua Python SDKs
(`honua-sdk` data-plane, `honua-admin` control-plane). The monorepo
[README](../README.md) covers installation and the high-level package map;
the pages below are organized by audience.

Start at **[the Python SDK landing page](index.md)** — it carries the canonical
idiom, the install matrix for both packages, and the "I want to…" routing table.
This file is the directory map for people browsing the repository.

## What is here

- [index.md](index.md) — the landing page for both packages.
- [quickstart.md](quickstart.md) — five-minute setup and first query against
  the public demo server.
- [core-client.md](core-client.md) — the `Source` / `Query` / `Result` facade,
  protocol routing, and capability checks.
- [protocol-examples.md](protocol-examples.md) — per-protocol recipes.
- [protocol-parity.md](protocol-parity.md) — supported protocol matrix.
- [scenes.md](scenes.md) — 3D scene catalog discovery, tileset inspection, and optional I3S SceneServer reads.
- [branch-versioning.md](branch-versioning.md) — branch versioning sessions, reconcile, conflict resolution, and posting.
- [offline-replica-sync.md](offline-replica-sync.md) — REST and gRPC replica synchronization with SQLite `LocalReplicaStore`.
- [terrain-and-vector-tiles.md](terrain-and-vector-tiles.md) — Terrain-RGB, Quantized-Mesh 1.0, elevation queries, and `VectorTileServerClient`.
- [printing-and-static-maps.md](printing-and-static-maps.md) — sync/async print exports and bounded static map image rendering.
- [temporal-h3-and-realtime.md](temporal-h3-and-realtime.md) — temporal history and rollbacks, H3 hexagonal binning, and real-time WebSocket streams.
- [admin-alerts-webhooks-schedules.md](admin-alerts-webhooks-schedules.md) — admin alerts, webhook channels, scheduled exports, and dataset import/export.
- [ai-adapters-and-local-io.md](ai-adapters-and-local-io.md) — LangChain, PydanticAI, and MCP adapters plus local CSV and FlatGeobuf I/O.
- [auth.md](auth.md) — API keys, bearer tokens, refreshable providers.
- [pagination.md](pagination.md), [retries-and-timeouts.md](retries-and-timeouts.md)
  — cross-cutting client behaviour.
- [compatibility.md](compatibility.md) — server baseline and the release gate.
- [troubleshooting.md](troubleshooting.md) — reading `HonuaHttpError` payloads.
- [examples.md](examples.md), [demo-suite.md](demo-suite.md) — runnable demos.
- [honua-gp/](honua-gp/README.md) — the Apache-2.0 desktop GIS Python API shim.
- [reference/](reference/honua-sdk/clients.md) — generated API reference.

## Project process

- [operating-cadence.md](operating-cadence.md) -- release, review, and audit
  cadence followed by the SDK maintainers.
