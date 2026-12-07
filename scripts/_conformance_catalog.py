"""Canonical public SDK operation catalog for live conformance certification.

Every public protocol factory declared in ``compatibility/protocol-factories.json``
and every top-level data-plane root operation is cataloged here with its canonical
capability key, protocol surface, protocol version/profile, and addressable
operations. Uncovered catalog entries stay ``skip`` in certification fragments so
release validation fails closed until live executing cases pass.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
PROTOCOL_FACTORIES_PATH = _REPO_ROOT / "compatibility" / "protocol-factories.json"
CAPABILITY_KEYS_FIXTURE_PATH = _REPO_ROOT / "compatibility" / "capability-keys.fixture.json"

LIVE_CERTIFICATION_OWNER = "https://github.com/honua-io/honua-release/issues/1670"


class ConformanceCatalogError(RuntimeError):
    """Raised when the public SDK conformance catalog drifts from the SDK surface."""


@dataclass(frozen=True)
class ProtocolFactorySpec:
    """Certification catalog entry for one public client protocol factory."""

    factory: str
    surface: str
    capability_key: str
    protocol_version: str
    protocol_profile: str
    operations: tuple[str, ...]
    client_modes: tuple[str, ...] = ("sync", "async")
    alias_of: str | None = None


@dataclass(frozen=True)
class CatalogedOperation:
    """One addressable public SDK operation in the certification denominator."""

    surface: str
    operation: str
    capability_key: str
    protocol_version: str
    protocol_profile: str
    factory: str | None = None


_GEOSERVICES = ("11.0", "GeoServices REST")
_OGC_CORE = ("1.0", "core")
_STREAM_WS = ("1.0", "Honua Feature Stream WebSocket")
_DATA_PLANE = ("1.0", "Honua Data-Plane REST")

_FACTORY_SPECS: tuple[ProtocolFactorySpec, ...] = (
    ProtocolFactorySpec(
        "cog", "cog", "raster.cloud-cog-serving", "1.0", "Honua COG REST",
        ("check-support", "open-url", "tile"),
    ),
    ProtocolFactorySpec(
        "elevation", "elevation", "serve.elevation", "1.0", "Honua Elevation REST",
        ("value", "profile"),
    ),
    ProtocolFactorySpec(
        "feature_server", "geoservices-featureserver", "serve.geoservices-featureserver", *_GEOSERVICES,
        (
            "metadata", "layer-metadata", "query", "query-json-fields", "query-invalid",
            "temporal-query", "sync-capability", "apply-edits", "attachments", "related-records",
        ),
    ),
    ProtocolFactorySpec(
        "feature_stream", "realtime", "streaming.feature-subscriptions", *_STREAM_WS,
        ("capabilities", "subscribe", "unsubscribe"), ("async",),
    ),
    ProtocolFactorySpec(
        "geocoder", "geoservices-geocodeserver", "serve.geoservices-geocodeserver", *_GEOSERVICES,
        ("forward-geocode", "reverse-geocode", "suggest", "batch-geocode"),
    ),
    ProtocolFactorySpec(
        "geometry_server", "geoservices-geometryserver", "serve.geoservices-geometry-service", *_GEOSERVICES,
        ("metadata", "project", "buffer", "simplify"),
    ),
    ProtocolFactorySpec(
        "grpc", "grpc-feature-service", "serve.grpc", "1.0", "geospatial.v1.FeatureService",
        ("query-features", "query-features-stream", "apply-edits"),
    ),
    ProtocolFactorySpec(
        "image_server", "geoservices-imageserver", "serve.geoservices-imageserver", *_GEOSERVICES,
        ("metadata", "export-image", "identify", "query", "tile"),
    ),
    ProtocolFactorySpec(
        "map_server", "geoservices-mapserver", "serve.geoservices-mapserver", *_GEOSERVICES,
        ("metadata", "layer-metadata", "export", "identify", "tile"),
    ),
    ProtocolFactorySpec(
        "odata", "odata", "serve.odata", "4.0", "core",
        ("service-document", "metadata", "layers", "features", "create-entity", "update-entity", "delete-entity"),
    ),
    ProtocolFactorySpec(
        "ogc_coverages", "ogc-api-coverages", "serve.ogc-api-coverages", *_OGC_CORE,
        ("landing", "conformance", "collections", "get-coverage"),
    ),
    ProtocolFactorySpec(
        "ogc_features", "ogc-api-features", "serve.ogc-api-features", *_OGC_CORE,
        (
            "landing", "conformance", "collections", "items", "items-json-fields",
            "item", "create-item", "replace-item", "patch-item", "delete-item",
        ),
    ),
    ProtocolFactorySpec(
        "ogc_maps", "ogc-api-maps", "serve.ogc-api-maps", *_OGC_CORE,
        ("landing", "conformance", "collection-map"),
    ),
    ProtocolFactorySpec(
        "ogc_processes", "ogc-api-processes", "process.ogc-api-processes", *_OGC_CORE,
        ("landing", "conformance", "list-processes", "process", "execute", "jobs", "job", "job-results", "dismiss-job"),
    ),
    ProtocolFactorySpec(
        "ogc_records", "ogc-api-records", "serve.ogc-api-records", *_OGC_CORE,
        ("landing", "conformance", "collections", "items", "search"),
    ),
    ProtocolFactorySpec(
        "ogc_tiles", "ogc-api-tiles", "serve.ogc-api-tiles", *_OGC_CORE,
        ("landing", "conformance", "collections", "tile-matrix-sets", "tile"),
    ),
    ProtocolFactorySpec(
        "pmtiles", "pmtiles", "serve.vector-tiles", "3.0", "PMTiles v3 HTTP Range",
        ("describe", "header", "tilejson", "tile"),
    ),
    ProtocolFactorySpec(
        "portal", "portal-sharing", "identity.portal-sharing", "11.0", "Portal Sharing REST",
        ("info", "portal-self", "search", "item", "item-data", "generate-token"),
    ),
    ProtocolFactorySpec(
        "printing", "geoservices-printing", "printing.pdf-output", *_GEOSERVICES,
        ("list-templates", "task-info", "export-map", "submit-job", "job-status", "job-result"),
    ),
    ProtocolFactorySpec(
        "realtime", "realtime", "streaming.feature-subscriptions", *_STREAM_WS,
        ("capabilities", "subscribe", "unsubscribe"), ("async",), "feature_stream",
    ),
    ProtocolFactorySpec(
        "replica_sync", "geoservices-replica-sync", "fieldops.offline-sync", *_GEOSERVICES,
        ("create-replica", "extract-changes", "synchronize", "unregister-replica"),
    ),
    ProtocolFactorySpec(
        "routing", "routing", "routing.solve", "1.0", "Honua Routing REST",
        ("service-info", "solve", "service-area", "closest-facility", "od-cost-matrix"),
    ),
    ProtocolFactorySpec(
        "scenes", "scenes", "serve.3d-tiles-scene", "1.1", "3D Tiles / I3S Scene REST",
        ("list-scenes", "get-scene", "resolve-scene", "get-tileset", "fetch-tile"),
    ),
    ProtocolFactorySpec(
        "stac", "stac", "serve.stac", "1.0.0", "core",
        ("catalog", "collections", "collection", "items", "item", "search"),
    ),
    ProtocolFactorySpec(
        "static_map", "static-map", "staticmap.high-dpi", "1.0", "Honua Static Map REST",
        ("url", "fetch"),
    ),
    ProtocolFactorySpec(
        "temporal", "temporal", "temporal.filtering", "1.0", "Honua Temporal History REST",
        ("capabilities", "query-as-of", "feature-timeline", "diff", "plan-rollback", "execute-rollback"),
    ),
    ProtocolFactorySpec(
        "terrain", "terrain", "serve.terrain-quantized-mesh", "1.0", "Terrain Quantized Mesh / RGB REST",
        (
            "quantized-mesh-metadata", "quantized-mesh-tile", "terrain-rgb-metadata",
            "terrain-rgb-tile", "elevation-value", "elevation-profile",
        ),
    ),
    ProtocolFactorySpec(
        "vector_tiles", "geoservices-vectortileserver", "serve.geoservices-vectortileserver", *_GEOSERVICES,
        ("metadata", "style", "tile", "tilemap", "sprite", "glyphs"),
    ),
    ProtocolFactorySpec(
        "version_management", "geoservices-version-management", "editing.branch-versioning", *_GEOSERVICES,
        ("service-info", "list-versions", "create-version", "get-version", "reconcile", "post", "delete-version"),
    ),
    ProtocolFactorySpec("wcs", "wcs", "serve.wcs", "2.0.1", "core", ("capabilities", "describe-coverage", "get-coverage")),
    ProtocolFactorySpec(
        "wfs", "wfs", "serve.wfs", "2.0.0", "core",
        ("capabilities", "describe-feature-type", "get-feature", "transaction"),
    ),
    ProtocolFactorySpec("wms", "wms", "serve.wms", "1.3.0", "core", ("capabilities", "map", "feature-info")),
    ProtocolFactorySpec("wmts", "wmts", "serve.wmts", "1.0.0", "core", ("capabilities", "tile")),
    ProtocolFactorySpec(
        "zarr", "zarr", "raster.multidim-coverage", "3.0", "Zarr v2/v3 HTTP",
        ("assess", "read-array-metadata", "read-chunk", "tile"),
    ),
)

PROTOCOL_FACTORY_CATALOG: dict[str, ProtocolFactorySpec] = {spec.factory: spec for spec in _FACTORY_SPECS}

ROOT_CLIENT_OPERATIONS: tuple[CatalogedOperation, ...] = (
    CatalogedOperation("geoservices-root", "list-services", "serve.geoservices-root", *_GEOSERVICES),
    CatalogedOperation("sdk-root", "readiness", "ops.health", *_DATA_PLANE),
    CatalogedOperation("sdk-root", "capabilities", "discovery.capability-manifest", *_DATA_PLANE),
    CatalogedOperation("sdk-root", "query-arrow", "format.geoarrow", *_DATA_PLANE),
    CatalogedOperation("sdk-root", "query-parquet", "format.geoparquet", *_DATA_PLANE),
)


def load_protocol_factory_modes(path: Path | None = None) -> dict[str, frozenset[str]]:
    """Read ``compatibility/protocol-factories.json`` and map each factory to its modes."""
    target = path or PROTOCOL_FACTORIES_PATH
    try:
        document = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConformanceCatalogError(f"protocol factories are unreadable: {target}") from exc
    clients = document.get("clients") if isinstance(document, dict) else None
    if not isinstance(clients, dict) or not clients:
        raise ConformanceCatalogError("protocol factories are missing clients")
    modes: dict[str, set[str]] = {}
    for mode, entries in clients.items():
        if not isinstance(entries, dict) or not entries:
            raise ConformanceCatalogError("protocol factory client list is empty")
        for name in entries:
            modes.setdefault(str(name), set()).add(str(mode))
    return {name: frozenset(side_set) for name, side_set in modes.items()}


def _validate_factory_spec(
    spec: ProtocolFactorySpec,
    expected_modes: frozenset[str],
    catalog: Mapping[str, ProtocolFactorySpec],
) -> None:
    if frozenset(spec.client_modes) != expected_modes:
        raise ConformanceCatalogError(
            f"catalog client modes for {spec.factory!r} differ from protocol-factories.json"
        )
    if not spec.operations or len(set(spec.operations)) != len(spec.operations):
        raise ConformanceCatalogError(
            f"catalog entry {spec.factory!r} must declare unique non-empty operations"
        )
    if spec.alias_of is None:
        return
    target = catalog.get(spec.alias_of)
    if target is None or target.surface != spec.surface or target.capability_key != spec.capability_key:
        raise ConformanceCatalogError(
            f"alias factory {spec.factory!r} does not match target {spec.alias_of!r}"
        )


def _validate_covered_alignment(
    covered_factories: Mapping[str, str],
    case_certification: Mapping[str, tuple[str, str, str, list[str]]],
    catalog: Mapping[str, ProtocolFactorySpec],
) -> None:
    unknown_covered = set(covered_factories) - set(catalog)
    if unknown_covered:
        raise ConformanceCatalogError(
            "covered factories are not in protocol-factories.json: " + ", ".join(sorted(unknown_covered))
        )
    case_surfaces = {surface for _, surface, _, _ in case_certification.values()}
    for factory, surface in covered_factories.items():
        if catalog[factory].surface != surface:
            raise ConformanceCatalogError(
                f"covered factory {factory!r} surface {surface!r} differs from catalog {catalog[factory].surface!r}"
            )
        if surface not in case_surfaces:
            raise ConformanceCatalogError(
                f"covered factory {factory!r} has no executing case on surface {surface!r}"
            )


def build_protocol_context(
    catalog: Mapping[str, ProtocolFactorySpec] = PROTOCOL_FACTORY_CATALOG,
) -> dict[str, tuple[str, str]]:
    """Derive ``(protocol_version, protocol_profile)`` for every cataloged surface."""
    context: dict[str, tuple[str, str]] = {}
    entries: list[tuple[str, tuple[str, str]]] = [
        (spec.surface, (spec.protocol_version, spec.protocol_profile))
        for spec in catalog.values()
    ]
    entries.extend(
        (item.surface, (item.protocol_version, item.protocol_profile))
        for item in ROOT_CLIENT_OPERATIONS
    )
    for surface, profile in entries:
        existing = context.get(surface)
        if existing is not None and existing != profile:
            raise ConformanceCatalogError(f"conflicting protocol context for surface {surface!r}")
        context[surface] = profile
    return context


def cataloged_operations(
    catalog: Mapping[str, ProtocolFactorySpec] = PROTOCOL_FACTORY_CATALOG,
) -> dict[tuple[str, str], CatalogedOperation]:
    """Return every addressable public SDK ``(surface, operation)`` in the catalog."""
    entries: dict[tuple[str, str], CatalogedOperation] = {}
    for item in ROOT_CLIENT_OPERATIONS:
        key = (item.surface, item.operation)
        if key in entries:
            raise ConformanceCatalogError(f"duplicate cataloged operation {key}")
        entries[key] = item
    for spec in catalog.values():
        if spec.alias_of is not None:
            continue
        for operation in spec.operations:
            key = (spec.surface, operation)
            if key in entries:
                raise ConformanceCatalogError(f"duplicate cataloged operation {key}")
            entries[key] = CatalogedOperation(
                surface=spec.surface,
                operation=operation,
                capability_key=spec.capability_key,
                protocol_version=spec.protocol_version,
                protocol_profile=spec.protocol_profile,
                factory=spec.factory,
            )
    return entries


def validate_protocol_factory_catalog(
    factory_modes: Mapping[str, frozenset[str]],
    covered_factories: Mapping[str, str],
    case_certification: Mapping[str, tuple[str, str, str, list[str]]],
) -> dict[tuple[str, str], CatalogedOperation]:
    """Validate bidirectional parity between the catalog, protocol-factories.json, and cases."""
    missing = set(factory_modes) - set(PROTOCOL_FACTORY_CATALOG)
    if missing:
        raise ConformanceCatalogError(
            "uncataloged factories in protocol-factories.json: " + ", ".join(sorted(missing))
        )
    extra = set(PROTOCOL_FACTORY_CATALOG) - set(factory_modes)
    if extra:
        raise ConformanceCatalogError(
            "cataloged factories missing from protocol-factories.json: " + ", ".join(sorted(extra))
        )
    for factory, spec in PROTOCOL_FACTORY_CATALOG.items():
        _validate_factory_spec(spec, factory_modes[factory], PROTOCOL_FACTORY_CATALOG)
    _validate_covered_alignment(covered_factories, case_certification, PROTOCOL_FACTORY_CATALOG)
    build_protocol_context(PROTOCOL_FACTORY_CATALOG)
    catalog = cataloged_operations(PROTOCOL_FACTORY_CATALOG)
    uncataloged_cases = {
        (surface, operation) for _, surface, operation, _ in case_certification.values()
    } - set(catalog)
    if uncataloged_cases:
        raise ConformanceCatalogError(
            "executing cases missing from conformance catalog: " + ", ".join(
                f"{surface}/{operation}" for surface, operation in sorted(uncataloged_cases)
            )
        )
    return catalog


def uncovered_operation_rows(
    uncovered: Iterable[tuple[str, str]],
    catalog: Mapping[tuple[str, str], CatalogedOperation],
    owner_issue: str,
) -> list[dict[str, Any]]:
    """Format uncovered catalog operations as explicit non-pass skip entries."""
    rows: list[dict[str, Any]] = []
    for surface, operation in sorted(uncovered):
        entry = catalog.get((surface, operation))
        rows.append(
            {
                "surface": surface,
                "operation": operation,
                "capability_key": entry.capability_key if entry is not None else None,
                "factory": entry.factory if entry is not None else None,
                "result": "skip",
                "owner_issue": owner_issue,
                "reason": "No executing certification case. This row is not a pass.",
            }
        )
    return rows
