# honua-gp golden eval

The golden eval suite (`eval/run_eval.py`, `eval/scripts/*.py`,
`eval/golden/*.json`) is the correctness-verification story for the `honua_gp`
drop-in shim. `honua_gp` delegates every geoprocessing operation to a Honua
server instead of reimplementing geometry/raster logic locally, so "is the
shim correct?" reduces to two questions the harness answers directly:

1. **Does the shim project each `gp` call onto the right Honua request?**
   (dispatch / parameter translation)
2. **Does the shim parse the real server's response back correctly?**
   (response handling / round-trip)

## What is (and is not) verified

The harness grades each script across three independent layers, weakest to
strongest:

| Layer | Checks | Graded in |
| --- | --- | --- |
| **Plumbing** | exit code, audit JSONL line count, required `stdout` marker | every mode |
| **Request fingerprint** | projected `process_id` + typed `inputs` the shim POSTs (from the `process_inputs` audit field) diffed against golden `request` | every mode |
| **Response fingerprint** | geometry type / feature count / row count the shim parsed back from a REAL server, diffed against golden `response` | live mode only |

* **Stub mode** (`HONUA_GP_EVAL_USE_STUB=1`, the default) grades plumbing +
  request. The request fingerprint is transport-independent -- the projection
  runs identically against the stub and a live server -- so a
  parameter-mapping / dispatch regression (an `gp` argument mapped to the
  wrong process input) is caught here even though the stub never validates the
  payload it receives. Stub mode does **not** exercise a real server, so it
  cannot verify response round-trip.

* **Live mode** (`HONUA_GP_EVAL_USE_STUB=0` + `HONUA_BASE_URL`) additionally
  grades the response fingerprint against a real, seeded honua-server. This is
  the genuine correctness upgrade over the stub: it proves the shim's
  dispatch -> real HTTP -> response-parse loop round-trips correctly, which a
  canned-response stub can never check.

* This harness verifies only the protocol request and response behavior
  described above. Response oracles are pinned to what honua-server computes
  for the client-compat seed. Desktop-client compatibility evidence is
  recorded separately as honua-release#425.

## Golden schema (v2)

```json
{
  "schema_version": 2,
  "expected_failure": false,
  "plumbing": { "audit_lines": 1, "stdout_contains": "buffer_roads ok" },
  "request": [
    {
      "function": "analysis.Buffer",
      "process_id": "analytics.buffer-aggregate",
      "inputs": { "layerId": "test_service/0", "distance": 25.0, "unit": "meters", "dissolve": true }
    }
  ],
  "response": { "output_keys": ["outputFeatureLayer"], "geometry_type": "Polygon", "feature_count": 1 }
}
```

* `request` is a list (one entry per process-backed call, in call order) so
  multi-op scripts fingerprint every step.
* `request` is absent for source/session-backed scripts (`GetCount`, cursors)
  that make no process dispatch; `response` is absent for `expected_failure`
  scripts and side-effecting scripts with no meaningful return.

## Re-capturing (blessing) the oracles

Golden values are captured-then-frozen. After an intentional change, re-bless
and review the diff before committing:

```bash
# Request fingerprints (stub is sufficient -- projection is transport-independent)
python eval/run_eval.py --update-golden

# Response fingerprints (requires a live, seeded honua-server)
HONUA_GP_EVAL_USE_STUB=0 HONUA_BASE_URL=http://localhost:5000 HONUA_API_KEY=... \
  python eval/run_eval.py --update-golden
```

Request fingerprints are written in any mode; response fingerprints only in
live mode (the stub's canned `href` carries no real values and must never be
frozen as an oracle).

## Every supported script has a response oracle

A supported (non-`expected_failure`) script with no golden `response` block
used to grade as an "unblessed" pass in live mode, so a regression in its
operation could pass the live smoke lane silently (issue #202). There is no
unblessed set any more, and two checks keep it that way:

* In live mode, `run_eval.py` fails a supported script that has no `response`
  block.
* `tests/test_eval_harness.py::test_every_supported_script_has_a_response_oracle`
  fails the unit tests (which run in the stub lane too) as soon as a supported
  golden lacks one.

The oracle must be an observable result, not the submitted payload:

* **Schema introspection** (`Describe` / `ListFields`) records the field
  names, types, OID field, shape type and SRID the server reported for the
  seeded layer.
* **Write cursors** (`InsertCursor` / `UpdateCursor`) record the applyEdits
  counts **and** the rows read back with a `SearchCursor` afterwards: the rows
  an insert persisted, the value an update left behind, and that a deleted row
  is gone. `update_cursor_close_status` and `update_cursor_delete_closed`
  insert their own fixture row and scope their edit to it by name, so they do
  not depend on script order or leftovers from an earlier run.
* **Session aliases** (`MakeTableView`) make no request by themselves, so the
  script reads through the view (`GetCount` + `SearchCursor`) and records the
  rows the server returned under the view's where clause.

## Determinism note (live mode)

The response oracles for count/row scripts record exact values pinned to the
client-compat seed. Several eval scripts mutate the seeded layer
(`da.InsertCursor` / `da.UpdateCursor` -> FeatureServer `applyEdits`), and
those edits persist, so **each live run must start from a fresh seed** for the
counts to reproduce. Running live mode twice against the same persistent
database will drift the count/row oracles -- reset the seed (or re-bless)
between runs.

**By default, the CI `ephemeral-server-smoke` job stands up a fresh Docker
compose (fresh Postgres) per run**, so counts are deterministic there. This
job intentionally targets a *dedicated* `vars.HONUA_GP_EVAL_BASE_URL` variable
rather than the generic `vars.HONUA_BASE_URL` that other lanes (e.g.
conformance) point at a persistent shared staging server -- pointing this job
at that shared server ran the response-value diff against a drifted, non-fresh
database and produced spurious mismatches with no real regression (the exact
failure mode this note warns about). Only set `vars.HONUA_GP_EVAL_BASE_URL`
explicitly if you intentionally want this lane to smoke-test against a
persistent target instead of a fresh seed; if you do, expect the seed-pinned
response oracles to drift/flake over repeated runs.

## Standing up a live target locally

`conformance/start-server.sh`, at the root of the repository, starts the server
the live lane uses: honua-server's client-compat seed (`test_service` / layer 0)
plus a second layer to join (`conformance/seed/spatial-join-layer.sql`, needed
because `analytics.spatial-join` rejects a self-join). Its image and seed
revision come from `conformance/server-pin.json`. From the repository root:

```bash
conformance/start-server.sh
set -a; . artifacts/conformance/server/server.env; set +a
export HONUA_GP_EVAL_USE_STUB=0
# Redirect the legacy demo names baked into the generator to the seeded layer:
export HONUA_GP_PATH_MAP='{"roads":"honua://services/test_service/0","segments_attrs":"honua://services/test_service/0","segments":"honua://services/test_service/0"}'
python packages/honua-gp/eval/run_eval.py --require-supported-pass-rate 1.0
```

The server must have PostgreSQL-backed durable job storage available (the OGC
Processes job store honua-server's async GP operations run on); the
client-compat compose wires PostgreSQL for this.
