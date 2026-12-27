---
type: index
title: "Starter agent skills (drafts)"
description: "Unadmitted starter agent skill drafts for honua-sdk, verified locally by tests/test_agent_skills_snippets.py against a loopback mock server."
tags: [agent-skills, drafts, python]
---
# Starter Agent Skills (Drafts)

These guides are **unadmitted starter drafts** for coding agents using
`honua-sdk`. They live under `docs/agent-skills/` so `skills/` and
`skills/manifest.json` stay strictly fail-closed until paired multi-model live
runs against `https://demo.honua.io` pass the gate in `scripts/verify_skills.py`.

## Draft skills

- [Connect and discover Honua data](connect-data.md) — `connect()`, catalog discovery, `layer()`, `collection()`, `schema()`, `count()`, and GeoServices vs OGC CQL2 filtering.
- [Spatial queries, statistics, and safe edits](spatial-queries-and-edits.md) — `bbox` and `spatial_filter` queries, `StatisticSpec` server-side aggregations, and `apply_edits_result()` partial-failure checks with `idempotency_key`.
- [Governed AI agent tools workflow](agent-tools-workflow.md) — `HonuaAgentToolkit`, `AgentSafetyPolicy`, OpenAI/Anthropic/MCP schema export, read tools, deterministic `ToolResult` errors, and confirmed `honua_gp_execute`.

## Local verification

Every Python code block in these three drafts is extracted and executed against
a loopback mock HTTP server by `tests/test_agent_skills_snippets.py`.
No live `demo.honua.io` receipt or `certification/skill-evals/*.json` record is
claimed here. See [`skills/README.md`](../../skills/README.md) for the GA
admission criteria.
