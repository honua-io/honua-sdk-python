# Compatibility and Upgrade Policy

This document defines the versioning, deprecation, and upgrade-safety contract
for the Honua Python SDK packages (`honua-sdk` and `honua-admin`).

For the Honua Server compatibility matrix and `/api/v1/admin/capabilities`
runtime baseline, see [docs/compatibility.md](docs/compatibility.md).

## Release Stages and Versioning

Honua Python packages follow [Semantic Versioning 2.0.0](https://semver.org/):

- **Pre-`1.0` (`0.x`, current):** Minor releases may introduce intentional
  breaking changes while the API stabilizes. Every public API change is still
  gated by [`compatibility/public-api.json`](compatibility/public-api.json),
  reviewed for upgrade impact, and documented in release notes. Whenever
  practical, replacements ship alongside `DeprecationWarning` shims before
  removal.
- **Post-`1.0` (`>= 1.0.0`):**
  - **Patch (`1.x.Y`):** Bug fixes, security patches, and internal hardening
    only. No public API or wire-level breaking changes.
  - **Minor (`1.X.0`):** Backward-compatible additive features and
    deprecations. Existing callers continue to work without source edits.
  - **Major (`X.0.0`):** Breaking removals only after the mandatory deprecation
    window below has elapsed.

## Mandatory 2-Minor Deprecation Window (Post-`1.0`)

After `1.0.0`, no public export, class, method, property, keyword argument,
enum member, or dataclass field may be removed until it has been formally
deprecated across **at least two consecutive minor releases**:

1. **Minimum lifetime:** An API deprecated in `1.2.0` remains functional
   throughout `1.2.x` and `1.3.x`, and cannot be removed before the next major
   release (`2.0.0`) after at least two minor releases have shipped.
2. **`DeprecationWarning` emission:** Deprecated symbols, properties, methods,
   and keyword aliases must emit Python's standard `DeprecationWarning` with an
   accurate `stacklevel` so warnings point to caller code and name the exact
   replacement.
3. **Warn-once alias shim:** Where an alias or forwarding helper is called in
   loops or hot paths, keep a lightweight warn-once shim (or delegating wrapper)
   so behavior stays intact across the deprecation window without flooding logs.
4. **Migration table entry:** Every deprecation must be recorded in the
   [Active Deprecations and Migration Table](#active-deprecations-and-migration-table)
   below and in the corresponding package changelog before the release ships.

## Additive-by-Default API Rules

All public changes across `honua_sdk`, `honua_sdk.grpc`, `honua_sdk.compat`,
and `honua_admin` follow four structural rules designed to keep minor upgrades
drop-in safe:

1. **Keyword-only parameters and `Unpack[TypedDict]` options objects:**
   - New optional parameters on existing functions and methods must be added as
     keyword-only parameters (after `*`) with backward-compatible defaults, or
     as optional (`total=False`) keys on a `TypedDict` accepted via
     `**kwargs: Unpack[...Options]`.
   - Do not add required parameters without defaults, reorder positional
     parameters, remove defaults from existing parameters, or narrow an
     existing positional-or-keyword parameter to keyword-only without a major
     version and deprecation window.
2. **Frozen immutable responses:**
   - Public response models are `frozen=True` dataclasses so attributes cannot
     be reassigned after construction.
   - `honua_sdk.grpc` response dataclasses (`Feature`, `QueryFeaturesResponse`,
     `FeaturePage`, `EditError`, and `ApplyEditsResponse`) enforce immutable
     collection fields (`tuple` and `MappingProxyType`) and coerce incoming
     `list` and `dict` values in `__post_init__` so existing callers passing
     mutable containers remain compatible.
   - Canonical query dataclasses (`Result`, `QueryFeature`) expose immutable
     `tuple` sequences (`features`, `fields`, `aggregate_rows`, `object_ids`,
     `warnings`); nested mapping fields (`raw`, `extent`, `properties`,
     `geometry`) are shallowly frozen attributes and should be treated as
     read-only by callers rather than mutated in place.
3. **Quarantined compatibility surface (`honua_sdk.compat`):**
   - Legacy protocol-repointing facades (`HonuaPortalClient`,
     `AsyncHonuaPortalClient`, `PortalFeatureService`,
     `AsyncPortalFeatureService`, and URL helpers) live in `honua_sdk.compat`
     rather than the root `honua_sdk` namespace.
   - Keeping legacy compatibility clients quarantined prevents legacy protocol
     terminology from leaking into canonical Honua APIs while giving migrating
     callers an explicit, tested import path.
4. **Cross-package and wire compatibility:**
   - **First-party HTTP boundary:** `honua_sdk.http` is the supported
     cross-package utility boundary consumed by `honua-admin` (with
     `honua_sdk._shared` retained as a deprecated re-export shim).
   - **gRPC (`geospatial.v1`):** Native gRPC clients target the vendor-neutral
     `geospatial.v1` protobuf contract from
     [geospatial-grpc](https://github.com/honua-io/geospatial-grpc); wire
     evolution is additive so older clients and newer servers interoperate.
   - **Admin control plane (`/api/v1/admin`):** `honua-admin` validates
     `/api/v1/admin/capabilities` against `AdminCompatibilityBaseline`
     (`serverVersion >= 2026.1.0-0`, `controlPlaneApi.major == 1`,
     `basePath == "/api/v1/admin"`), verified by
     [`compatibility/server-matrix.json`](compatibility/server-matrix.json).

## Active Deprecations and Migration Table

| Deprecated API | Replacement | Behavior Today |
|---|---|---|
| `honua_sdk._shared` | `honua_sdk.http` | Re-exports `honua_sdk.http` and emits `DeprecationWarning` on import |
| `HonuaClient.gp` / `AsyncHonuaClient.gp` | `client.geoprocessing()` for GP jobs; `admin.job_diagnostics()` (or `client.job_diagnostics()`) for diagnostics | Delegates to `job_diagnostics()` and emits `DeprecationWarning` |
| `HonuaClient.workflow()` / `AsyncHonuaClient.workflow()` | Admin control-plane workflow management | Delegates to workflow client and emits `DeprecationWarning` |
| Root `honua_sdk.HonuaPortalClient` imports | `from honua_sdk.compat import HonuaPortalClient` | Quarantined under `honua_sdk.compat` |

## Automated Upgrade Guardrails in CI

Pull request CI and the PyPI release workflow both run
[`scripts/compatibility_gate.py`](scripts/compatibility_gate.py) and block
merges or publishes on unreviewed public API drift:

- **Public API snapshot ([`compatibility/public-api.json`](compatibility/public-api.json)):**
  Captures `__all__` exports, callable signatures, class methods/properties,
  `async` markers, enum members and values, and dataclass fields and defaults
  across `honua_sdk`, `honua_sdk.grpc`, and `honua_admin`.
- **Breaking-change classifier (`--check-breaking`):** Inspects snapshot diffs
  to flag breaking changes explicitly:
  - Removed modules or public exports from `__all__`
  - Changed symbol kinds (e.g., `class` to `function`, `enum` to `class`)
  - Removed enum members or changed enum values
  - Removed dataclass fields or removed field defaults
  - Removed class methods/properties, changed method kinds, or sync/async flips
  - Removed or renamed parameters, newly required parameters without defaults,
    loss of `*args`/`**kwargs`, or narrowing a positional-or-keyword parameter
    to keyword-only
- **Protocol factory parity ([`compatibility/protocol-factories.json`](compatibility/protocol-factories.json)):**
  Ensures `HonuaClient` and `AsyncHonuaClient` expose matching protocol factory
  names, parameters, and wrapper families, and fails on stale allowlist entries.
- **Server compatibility matrix ([`compatibility/server-matrix.json`](compatibility/server-matrix.json)):**
  Verifies `honua_admin` baseline constants and deterministic capability
  evaluation cases.
- **Sync/async twin parity (`scripts/gen_sync.py --check`):** Ensures generated
  synchronous clients remain in lockstep with their asynchronous source of
  truth.

### Local Verification Commands

```bash
# Run the full compatibility gate (public API snapshot, protocol factories, server matrix)
python scripts/compatibility_gate.py

# Fail only on breaking public API changes compared to compatibility/public-api.json
python scripts/compatibility_gate.py --check-breaking

# Update the public API snapshot after reviewing an intentional public API change
python scripts/compatibility_gate.py --update-api-snapshot
```

See [docs/compatibility.md](docs/compatibility.md) for the server version
baseline, live contract verification, and capability coverage snapshot rules.
