"""Regression tests for the canonical public SDK conformance operation catalog."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import _conformance as conformance
from scripts import _conformance_catalog as catalog_mod

_REPO_ROOT = Path(__file__).resolve().parents[1]


def test_every_protocol_factory_is_cataloged_with_matching_modes() -> None:
    document = json.loads(
        (_REPO_ROOT / "compatibility" / "protocol-factories.json").read_text(encoding="utf-8")
    )
    async_names = set(document["clients"]["async"])
    sync_names = set(document["clients"]["sync"])
    all_names = async_names | sync_names

    assert set(catalog_mod.PROTOCOL_FACTORY_CATALOG) == all_names
    for name, spec in catalog_mod.PROTOCOL_FACTORY_CATALOG.items():
        expected_modes = frozenset(
            mode for mode, members in (("async", async_names), ("sync", sync_names)) if name in members
        )
        assert frozenset(spec.client_modes) == expected_modes
        assert spec.operations
        assert len(set(spec.operations)) == len(spec.operations)


def test_catalog_capability_keys_are_canonical_and_declared_in_sdk_coverage() -> None:
    fixture = json.loads(
        (_REPO_ROOT / "compatibility" / "capability-keys.fixture.json").read_text(encoding="utf-8")
    )
    canonical_keys = {entry["key"] for entry in fixture["capabilities"]}
    coverage = json.loads(
        (_REPO_ROOT / "compatibility" / "sdk-coverage.v1.json").read_text(encoding="utf-8")
    )
    covered_keys = {entry["key"] for entry in coverage["capabilities"]}

    catalog_keys = {entry.capability_key for entry in conformance.CATALOGED_CERTIFICATION_OPERATIONS.values()}
    catalog_keys.update(spec.capability_key for spec in catalog_mod.PROTOCOL_FACTORY_CATALOG.values())

    assert catalog_keys <= canonical_keys
    assert catalog_keys <= covered_keys


def test_protocol_context_covers_every_cataloged_surface() -> None:
    surfaces = {entry.surface for entry in conformance.CATALOGED_CERTIFICATION_OPERATIONS.values()}
    surfaces.update(spec.surface for spec in catalog_mod.PROTOCOL_FACTORY_CATALOG.values())

    assert surfaces <= set(conformance.CERTIFICATION_PROTOCOL_CONTEXT)
    for surface in surfaces:
        version, profile = conformance.CERTIFICATION_PROTOCOL_CONTEXT[surface]
        assert version.strip()
        assert profile.strip()


def test_executing_cases_and_covered_factories_align_with_catalog() -> None:
    cataloged = set(conformance.CATALOGED_CERTIFICATION_OPERATIONS)
    executing = {(surface, op) for _, surface, op, _ in conformance.CASE_CERTIFICATION.values()}

    assert executing <= cataloged
    assert conformance.UNCOVERED_CERTIFICATION_OPERATIONS == frozenset(cataloged - executing)
    for factory, surface in conformance.COVERED_PROTOCOL_FACTORIES.items():
        assert catalog_mod.PROTOCOL_FACTORY_CATALOG[factory].surface == surface
        assert any(case_surface == surface for case_surface, _ in executing)


def test_alias_factory_is_deduplicated_in_cataloged_operations() -> None:
    realtime = catalog_mod.PROTOCOL_FACTORY_CATALOG["realtime"]
    feature_stream = catalog_mod.PROTOCOL_FACTORY_CATALOG["feature_stream"]

    assert realtime.alias_of == "feature_stream"
    assert realtime.surface == feature_stream.surface
    assert realtime.capability_key == feature_stream.capability_key
    realtime_ops = {
        op
        for (surface, op), entry in conformance.CATALOGED_CERTIFICATION_OPERATIONS.items()
        if surface == realtime.surface and entry.factory == "feature_stream"
    }
    assert realtime_ops == set(feature_stream.operations)


def test_root_client_operations_are_cataloged() -> None:
    root_keys = {(item.surface, item.operation) for item in catalog_mod.ROOT_CLIENT_OPERATIONS}
    assert root_keys <= set(conformance.CATALOGED_CERTIFICATION_OPERATIONS)
    assert ("geoservices-root", "list-services") in root_keys
    assert ("sdk-root", "readiness") in conformance.UNCOVERED_CERTIFICATION_OPERATIONS
    assert ("sdk-root", "capabilities") in conformance.UNCOVERED_CERTIFICATION_OPERATIONS
    assert ("sdk-root", "query-arrow") in conformance.UNCOVERED_CERTIFICATION_OPERATIONS
    assert ("sdk-root", "query-parquet") in conformance.UNCOVERED_CERTIFICATION_OPERATIONS


def test_validation_rejects_uncataloged_factory() -> None:
    modes = catalog_mod.load_protocol_factory_modes()
    modes["new_uncataloged_protocol"] = frozenset({"sync", "async"})

    with pytest.raises(catalog_mod.ConformanceCatalogError, match="uncataloged factories"):
        catalog_mod.validate_protocol_factory_catalog(
            modes,
            conformance.COVERED_PROTOCOL_FACTORIES,
            conformance.CASE_CERTIFICATION,
        )


def test_validation_rejects_stale_catalog_factory() -> None:
    modes = catalog_mod.load_protocol_factory_modes()
    modes.pop("zarr")

    with pytest.raises(catalog_mod.ConformanceCatalogError, match="missing from protocol-factories.json"):
        catalog_mod.validate_protocol_factory_catalog(
            modes,
            conformance.COVERED_PROTOCOL_FACTORIES,
            conformance.CASE_CERTIFICATION,
        )


def test_validation_rejects_sync_async_mode_drift() -> None:
    modes = catalog_mod.load_protocol_factory_modes()
    modes["feature_stream"] = frozenset({"sync", "async"})

    with pytest.raises(catalog_mod.ConformanceCatalogError, match="catalog client modes"):
        catalog_mod.validate_protocol_factory_catalog(
            modes,
            conformance.COVERED_PROTOCOL_FACTORIES,
            conformance.CASE_CERTIFICATION,
        )


def test_validation_rejects_covered_factory_without_executing_case() -> None:
    modes = catalog_mod.load_protocol_factory_modes()
    inflated = {**conformance.COVERED_PROTOCOL_FACTORIES, "stac": "stac"}

    with pytest.raises(catalog_mod.ConformanceCatalogError, match="no executing case"):
        catalog_mod.validate_protocol_factory_catalog(
            modes,
            inflated,
            conformance.CASE_CERTIFICATION,
        )


def test_validation_rejects_uncataloged_executing_case() -> None:
    modes = catalog_mod.load_protocol_factory_modes()
    cases = {
        **conformance.CASE_CERTIFICATION,
        "mystery_case": ("serve.stac", "stac", "unlisted-op", ["positive"]),
    }

    with pytest.raises(catalog_mod.ConformanceCatalogError, match="missing from conformance catalog"):
        catalog_mod.validate_protocol_factory_catalog(
            modes,
            conformance.COVERED_PROTOCOL_FACTORIES,
            cases,
        )


def test_load_protocol_factory_modes_rejects_invalid_document(tmp_path: Path) -> None:
    bad_file = tmp_path / "protocol-factories.json"
    bad_file.write_text('{"clients": {}}', encoding="utf-8")

    with pytest.raises(catalog_mod.ConformanceCatalogError, match="missing clients"):
        catalog_mod.load_protocol_factory_modes(bad_file)


def test_scope_owner_points_to_live_consolidated_certification_issue() -> None:
    expected = "https://github.com/honua-io/honua-release/issues/1670"
    assert conformance.CERTIFICATION_SCOPE_OWNER == expected
    assert conformance.UNCOVERED_CERTIFICATION_OWNER == expected
