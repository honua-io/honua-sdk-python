from __future__ import annotations

from dataclasses import replace

import importlib.metadata
import json
import os
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from scripts._conformance import (
    CaseResult,
    CASE_CERTIFICATION,
    ConformanceCase,
    ConformanceTarget,
    FixtureBundle,
    LIVE_CERTIFICATION_OWNER,
    build_cases,
    build_certification_fragment,
    pinned_fixture_version,
    validate_candidate_cut_at,
    validate_release_certification_fragment,
)
from scripts._conformance_catalog import build_protocol_context


def _case(name: str, known_gap_issue: str | None = None) -> ConformanceCase:
    return ConformanceCase(
        name=name,
        fixture="fixture",
        sdk_method="sdk.method",
        request_path="/request",
        runner=lambda *_: {},
        known_gap_issue=known_gap_issue,
    )


def _pretend_scope_complete(fragment: dict) -> dict:
    """Later receipt gates assume a complete scope. Completeness has its own tests."""
    fragment["operation_scope"]["complete"] = True
    fragment["operation_scope"]["required_operations"] = [
        {"surface": row["surface"], "operation": row["operation"]}
        for row in fragment["observations"]
    ]
    fragment["operation_scope"]["uncovered_operations"] = []
    return fragment


def _result(name: str, status: str) -> CaseResult:
    return CaseResult(
        name=name,
        status=status,
        fixture="fixture",
        message_type="Message",
        sdk_method="sdk.method",
        request_path="/request",
        started_at="2026-08-20T00:00:00Z",
        completed_at="2026-08-20T00:00:01Z",
    )


@pytest.fixture(autouse=True)
def _governed_requirements(tmp_path: Path, monkeypatch) -> None:
    requirements = {
        "schema": "honua.protocol-certification-requirements/v1", "complete": True, "receipt_schema_min": "v2",
        "source_revisions": {"sdk-python": {"commit": "c" * 40}},
        "revision": "requirements-test-17",
        "requirements": [
            {
                "capability_key": capability,
                "surface": surface,
                "operation": operation,
                "canonical_client": "Honua SDK Python",
                "client_lane": "sdk-python-certification",
                "maturity": "supported",
                "required_tier": "nightly",
                "client_version": "9.9.9",
                "fixture_revision": "geospatial-grpc@fixture-v1",
                "scenario_facets": facets,
                "auth_policy_revision": "anonymous-public-v1",
                "deployment_target": "local-docker",
                "contract_revision": "sdk-python-certification@" + "c" * 40,
                "client_package": {"filename": "honua_sdk-9.9.9-py3-none-any.whl", "sha256": "d" * 64, "source": "pypi"},
            }
            for capability, surface, operation, facets in CASE_CERTIFICATION.values()
        ],
    }
    path = tmp_path / "protocol-certification-requirements.v1.json"
    path.write_text(json.dumps(requirements), encoding="utf-8")
    monkeypatch.setenv("HONUA_CERTIFICATION_REQUIREMENTS_PATH", str(path))


def test_build_certification_fragment_normalizes_identity_and_results(monkeypatch) -> None:
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    source_sha = "a" * 40
    sdk_sha = "c" * 40
    image_digest = "sha256:" + "b" * 64
    target = ConformanceTarget(
        base_url="http://localhost:5000",
        entitlement_mode="signed",
        grpc_target="localhost:5001",
        server_commit=source_sha,
        server_image_digest=image_digest,
        sdk_source_sha=sdk_sha,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl",
        sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi",
        evidence_uri="https://github.com/honua-io/honua-sdk-python/actions/runs/1",
        candidate_cut_at="2026-08-20T00:00:00Z",
        certification_tier="release",
    )
    cases_by_name = {case.name: case for case in build_cases()}
    passing = cases_by_name["feature_query_envelope"]
    gap = replace(cases_by_name["temporal_query_as_of"], known_gap_issue="honua-server#1")

    fragment = build_certification_fragment(
        FixtureBundle(Path("."), "fixture-v1"),
        target,
        [(passing, _result(passing.name, "passed")), (gap, _result(gap.name, "failed"))],
    )

    assert fragment["schema"] == "honua.protocol-certification-fragment/v1"
    assert fragment["producer"] == "honua-sdk-python"
    assert fragment["candidate"] == {
        "source_sha": source_sha,
        "image_digest": image_digest,
        "cut_at": "2026-08-20T00:00:00Z",
    }
    assert fragment["operation_scope"]["complete"] is False
    assert fragment["operation_scope"]["owner_issue"] == LIVE_CERTIFICATION_OWNER
    with pytest.raises(AssertionError, match="operation scope is incomplete"):
        validate_release_certification_fragment(fragment)
    passed, failed = fragment["observations"]
    assert passed["operation"] == "query"
    assert passed["maturity"] == "supported"
    assert passed["required_tier"] == "nightly"
    assert passed["capability_key"] == "serve.geoservices-featureserver"
    assert passed["scenario_facets"] == ["positive", "pagination"]
    assert passed["canonical_client"] == "Honua SDK Python"
    assert passed["client_id"] == passed["canonical_client"]
    assert passed["runner_lane"] == "sdk-python-certification"
    assert passed["protocol_version"] == "11.0"
    assert passed["protocol_profile"] == "GeoServices REST"
    assert passed["performed_by"] == passed["client_id"]
    assert passed["request_url"] == (
        "http://localhost:5000/rest/services/test_service/FeatureServer/0/query"
    )
    assert passed["exercised_capabilities"] == passed["scenario_facets"]
    assert passed["client_version"] == "9.9.9"
    assert passed["result"] == "pass"
    assert passed["skip_reason"] is None
    assert passed["producer_source_sha"] == sdk_sha
    assert passed["client_package"] == {
        "filename": "honua_sdk-9.9.9-py3-none-any.whl",
        "sha256": "d" * 64,
        "source": "pypi",
    }
    assert passed["evidence_receipt"]["identity"]["client_package"] == passed["client_package"]
    assert passed["fixture_revision"] == "geospatial-grpc@fixture-v1"
    assert passed["contract_revision"] == f"sdk-python-certification@{sdk_sha}"
    assert passed["auth_policy_revision"] == "anonymous-public-v1"
    assert passed["evidence_receipt"]["identity"]["candidate_cut_at"] == target.candidate_cut_at
    assert passed["evidence_receipt"]["schema"] == "honua.certification-evidence-receipt/v2"
    assert passed["evidence_receipt"]["identity"]["maturity"] == "supported"
    assert passed["evidence_receipt"]["identity"]["required_tier"] == "nightly"
    assert passed["evidence_receipt"]["identity"]["requirements_revision"] == "requirements-test-17"
    assert passed["evidence_digest"].startswith("sha256:")
    assert set(passed["facet_results"]) == set(passed["scenario_facets"])
    assert all(
        facet == {"result": "pass", "evidence_digest": passed["evidence_digest"]}
        for facet in passed["facet_results"].values()
    )
    assert failed["operation"] == "query-as-of"
    assert failed["result"] == "skip"
    assert failed["skip_reason"] == gap.known_gap_issue
    assert failed["evidence_digest"] is None
    assert failed["facet_results"] is None
    assert failed["exercised_capabilities"] == []


def test_every_observation_satisfies_truthful_identity_ingest_rules(monkeypatch) -> None:
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    target = ConformanceTarget(
        base_url="https://candidate.test/root/",
        entitlement_mode="signed",
        grpc_target="candidate.test:5001",
        server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64,
        sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl",
        sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi",
        evidence_uri="https://github.com/honua-io/honua-sdk-python/actions/runs/1",
        candidate_cut_at="2026-08-20T00:00:00Z",
        certification_tier="release",
    )
    cases = [(_case(name), _result(name, "passed")) for name in CASE_CERTIFICATION]

    fragment = build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target, cases)
    expected_protocol_context = {
        "geoservices-root": ("11.0", "GeoServices REST"),
        "geoservices-featureserver": ("11.0", "GeoServices REST"),
        "ogc-api-features": ("1.0", "core"),
        "ogc-api-processes": ("1.0", "core"),
        "grpc-feature-service": ("1.0", "geospatial.v1.FeatureService"),
    }
    expected_protocol_context = {**build_protocol_context(), **expected_protocol_context}

    for observation in fragment["observations"]:
        assert observation["client_id"] == observation["canonical_client"]
        assert observation["runner_lane"] == "sdk-python-certification"
        assert observation["performed_by"] == observation["client_id"]
        assert (
            observation["protocol_version"], observation["protocol_profile"]
        ) == expected_protocol_context[observation["surface"]]
        parsed_url = urlsplit(observation["request_url"])
        assert parsed_url.scheme in {"http", "https"}
        assert parsed_url.netloc
        assert isinstance(observation["exercised_capabilities"], list)
        if observation["result"] == "pass":
            assert set(observation["scenario_facets"]).issubset(
                observation["exercised_capabilities"]
            )


def test_certification_rejects_malformed_wheel_digest(monkeypatch) -> None:
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    target = ConformanceTarget(
        base_url="http://localhost:5000",
        entitlement_mode="signed",
        grpc_target="localhost:5001",
        server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64,
        sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl",
        sdk_wheel_sha256="not-a-digest",
        sdk_wheel_source="pypi",
        evidence_uri="local://test",
        candidate_cut_at="2026-08-20T00:00:00Z",
    )

    with pytest.raises(RuntimeError, match="sdk_wheel_sha256"):
        build_certification_fragment(
            FixtureBundle(Path("."), "fixture-v1"),
            target,
            [(_case("feature_query_envelope"), _result("feature_query_envelope", "passed"))],
        )


def test_certification_rejects_missing_governed_requirements(monkeypatch) -> None:
    monkeypatch.delenv("HONUA_CERTIFICATION_REQUIREMENTS_PATH")
    target = ConformanceTarget(grpc_target="localhost:5001", entitlement_mode="signed",
        base_url="http://localhost:5000", server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64, sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl", sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi", evidence_uri="local://test",
        candidate_cut_at="2026-08-20T00:00:00Z",
    )
    case = _case("feature_query_envelope")
    with pytest.raises(RuntimeError, match="certification_requirements_path is required"):
        build_certification_fragment(
            FixtureBundle(Path("."), "fixture-v1"), target, [(case, _result(case.name, "passed"))]
        )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("revision", "", "revision must be non-empty"),
        ("maturity", "", "invalid governed maturity"),
        ("required_tier", "gold", "invalid governed required_tier"),
    ],
)
def test_certification_rejects_missing_or_invalid_governed_context(
    tmp_path: Path, monkeypatch, field: str, value: str, message: str
) -> None:
    capability, surface, operation, _ = CASE_CERTIFICATION["feature_query_envelope"]
    document = {
        "schema": "honua.protocol-certification-requirements/v1", "complete": True, "receipt_schema_min": "v2",
        "source_revisions": {"sdk-python": {"commit": "c" * 40}},
        "revision": "requirements-independent-4",
        "requirements": [{
            "capability_key": capability,
            "surface": surface,
            "operation": operation,
            "canonical_client": "Honua SDK Python",
            "client_lane": "sdk-python-certification",
            "maturity": "preview",
            "required_tier": "pr",
        }],
    }
    if field == "revision":
        document[field] = value
    else:
        document["requirements"][0][field] = value
    path = tmp_path / "invalid-requirements.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setenv("HONUA_CERTIFICATION_REQUIREMENTS_PATH", str(path))

    target = ConformanceTarget(grpc_target="localhost:5001", entitlement_mode="signed",
        base_url="http://localhost:5000", server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64, sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl",
        sdk_wheel_sha256="d" * 64, sdk_wheel_source="pypi", evidence_uri="local://test",
        candidate_cut_at="2026-08-20T00:00:00Z",
    )
    case = _case("feature_query_envelope")
    with pytest.raises(RuntimeError, match=message):
        build_certification_fragment(
            FixtureBundle(Path("."), "fixture-v1"), target, [(case, _result(case.name, "passed"))]
        )


@pytest.mark.parametrize(
    "value",
    [
        "2026-13-40T25:61:61Z",
        "2026-08-20T00:00:00+00:00",
        "2026-08-20T00:00:00.000Z",
        "2026-8-20T00:00:00Z",
        "",
        None,
    ],
)
def test_candidate_cut_requires_a_calendar_valid_canonical_utc_timestamp(
    value: str | None,
) -> None:
    with pytest.raises(RuntimeError, match="candidate_cut_at"):
        validate_candidate_cut_at(value)


def test_candidate_cut_changes_the_content_addressed_receipt(monkeypatch) -> None:
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    case = _case("feature_query_envelope")

    def build(cut_at: str) -> dict:
        target = ConformanceTarget(
            base_url="http://localhost:5000",
            entitlement_mode="signed",
            grpc_target="localhost:5001",
            server_commit="a" * 40,
            server_image_digest="sha256:" + "b" * 64,
            sdk_source_sha="c" * 40,
            sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl",
            sdk_wheel_sha256="d" * 64,
            sdk_wheel_source="pypi",
            evidence_uri="https://github.com/honua-io/honua-sdk-python/actions/runs/1",
            candidate_cut_at=cut_at,
            certification_tier="release",
        )
        return build_certification_fragment(
            FixtureBundle(Path("."), "fixture-v1"),
            target,
            [(case, _result(case.name, "passed"))],
        )["observations"][0]

    first = build("2026-08-20T00:00:00Z")
    second = build("2026-08-20T00:00:01Z")
    assert first["evidence_digest"] != second["evidence_digest"]
    assert first["evidence_uri"] != second["evidence_uri"]


@pytest.mark.parametrize("field", ["maturity", "required_tier", "revision"])
def test_governed_context_changes_the_content_addressed_receipt(
    tmp_path: Path, monkeypatch, field: str
) -> None:
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    capability, surface, operation, _ = CASE_CERTIFICATION["feature_query_envelope"]

    def build(value: str) -> dict:
        requirement = {
            "capability_key": capability, "surface": surface, "operation": operation,
            "canonical_client": "Honua SDK Python", "client_lane": "sdk-python-certification",
            "maturity": "supported", "required_tier": "nightly",
            "client_version": "9.9.9",
            "fixture_revision": "geospatial-grpc@fixture-v1",
            "scenario_facets": CASE_CERTIFICATION["feature_query_envelope"][3],
            "auth_policy_revision": "anonymous-public-v1", "deployment_target": "local-docker",
                "contract_revision": "sdk-python-certification@" + "c" * 40,
            "client_package": {"filename": "honua_sdk-9.9.9-py3-none-any.whl", "sha256": "d" * 64, "source": "pypi"},
        }
        document = {
            "schema": "honua.protocol-certification-requirements/v1", "complete": True, "receipt_schema_min": "v2",
        "source_revisions": {"sdk-python": {"commit": "c" * 40}},
            "revision": "requirements-independent-8", "requirements": [requirement],
        }
        if field == "revision":
            document[field] = value
        else:
            requirement[field] = value
        path = tmp_path / f"{field}-{value}.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        target = ConformanceTarget(grpc_target="localhost:5001", entitlement_mode="signed",
            base_url="http://localhost:5000", server_commit="a" * 40,
            server_image_digest="sha256:" + "b" * 64, sdk_source_sha="c" * 40,
            sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl",
            sdk_wheel_sha256="d" * 64, sdk_wheel_source="pypi", evidence_uri="local://test",
            candidate_cut_at="2026-08-20T00:00:00Z", certification_requirements_path=str(path),
        )
        case = _case("feature_query_envelope")
        return build_certification_fragment(
            FixtureBundle(Path("."), "fixture-v1"), target, [(case, _result(case.name, "passed"))]
        )["observations"][0]

    values = ("supported", "preview") if field == "maturity" else (
        ("nightly", "release") if field == "required_tier" else ("requirements-a", "requirements-b")
    )
    first, second = (build(value) for value in values)
    assert first["evidence_digest"] != second["evidence_digest"]


@pytest.mark.parametrize(
    ("field", "value"),
    [("maturity", "preview"), ("required_tier", "release"), ("requirements_revision", "other-revision")],
)
def test_release_validator_rejects_mismatched_governed_context(
    monkeypatch, field: str, value: str
) -> None:
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    target = ConformanceTarget(grpc_target="localhost:5001", entitlement_mode="signed",
        base_url="http://localhost:5000", server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64, sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl", sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi", evidence_uri="local://test",
        candidate_cut_at="2026-08-20T00:00:00Z",
    )
    cases = [(_case(name), _result(name, "passed")) for name in CASE_CERTIFICATION]
    fragment = _pretend_scope_complete(
        build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target, cases)
    )
    fragment["observations"][0]["evidence_receipt"]["identity"][field] = value
    with pytest.raises(AssertionError, match="not bound to governed certification context"):
        validate_release_certification_fragment(fragment)


@pytest.mark.parametrize("field", ["maturity", "required_tier"])
def test_release_validator_rejects_context_less_receipt_and_row(monkeypatch, field: str) -> None:
    """A receipt and row that both omit governed context must not match as None == None."""
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    target = ConformanceTarget(grpc_target="localhost:5001", entitlement_mode="signed",
        base_url="http://localhost:5000", server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64, sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl", sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi", evidence_uri="local://test",
        candidate_cut_at="2026-08-20T00:00:00Z",
    )
    cases = [(_case(name), _result(name, "passed")) for name in CASE_CERTIFICATION]
    fragment = _pretend_scope_complete(
        build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target, cases)
    )
    row = fragment["observations"][0]
    del row[field]
    del row["evidence_receipt"]["identity"][field]
    with pytest.raises(AssertionError, match="not bound to governed certification context"):
        validate_release_certification_fragment(fragment)


def test_release_validator_rejects_non_object_receipt(monkeypatch) -> None:
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    target = ConformanceTarget(grpc_target="localhost:5001", entitlement_mode="signed",
        base_url="http://localhost:5000", server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64, sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl", sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi", evidence_uri="local://test",
        candidate_cut_at="2026-08-20T00:00:00Z",
    )
    cases = [(_case(name), _result(name, "passed")) for name in CASE_CERTIFICATION]
    fragment = _pretend_scope_complete(
        build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target, cases)
    )
    fragment["observations"][0]["evidence_receipt"] = "receipt"
    with pytest.raises(AssertionError, match="not bound to governed certification context"):
        validate_release_certification_fragment(fragment)


def test_certification_rejects_cell_absent_from_governed_requirements(
    tmp_path: Path, monkeypatch
) -> None:
    """No inference: a case whose exact governed cell is absent fails closed."""
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    document = {
        "schema": "honua.protocol-certification-requirements/v1", "complete": True, "receipt_schema_min": "v2",
        "source_revisions": {"sdk-python": {"commit": "c" * 40}},
        "revision": "requirements-independent-9",
        "requirements": [],
    }
    path = tmp_path / "empty-requirements.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    target = ConformanceTarget(grpc_target="localhost:5001", entitlement_mode="signed",
        base_url="http://localhost:5000", server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64, sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl", sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi", evidence_uri="local://test",
        candidate_cut_at="2026-08-20T00:00:00Z", certification_requirements_path=str(path),
    )
    case = _case("replica_sync_surface")
    with pytest.raises(RuntimeError, match="missing exact cell"):
        build_certification_fragment(
            FixtureBundle(Path("."), "fixture-v1"), target, [(case, _result(case.name, "passed"))]
        )


def test_release_validator_rejects_receipt_bound_to_another_cut(monkeypatch) -> None:
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    target = ConformanceTarget(
        base_url="http://localhost:5000",
        entitlement_mode="signed",
        grpc_target="localhost:5001",
        server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64,
        sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl",
        sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi",
        evidence_uri="https://github.com/honua-io/honua-sdk-python/actions/runs/1",
        candidate_cut_at="2026-08-20T00:00:00Z",
        certification_tier="release",
    )
    cases = [(_case(name), _result(name, "passed")) for name in CASE_CERTIFICATION]
    fragment = build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target, cases)
    # This test isolates receipt binding after the independent scope gate.
    fragment["operation_scope"]["complete"] = True
    fragment["operation_scope"]["required_operations"] = [
        {"surface": row["surface"], "operation": row["operation"]}
        for row in fragment["observations"]
    ]
    fragment["observations"][0]["evidence_receipt"]["identity"]["candidate_cut_at"] = (
        "2026-08-20T00:00:01Z"
    )

    with pytest.raises(AssertionError, match="not bound to candidate.cut_at"):
        validate_release_certification_fragment(fragment)


def test_machine_readable_certification_contract_matches_case_mapping() -> None:
    root = Path(__file__).resolve().parents[1]
    contract = json.loads(
        (root / "conformance" / "protocol-certification.v1.json").read_text(encoding="utf-8")
    )
    package = tomllib.loads((root / "packages" / "honua-sdk" / "pyproject.toml").read_text(encoding="utf-8"))
    expected = sorted(
        (
            {
                "capability_key": capability,
                "surface": surface,
                "operation": operation,
                "scenario_facets": facets,
            }
            for capability, surface, operation, facets in CASE_CERTIFICATION.values()
        ),
        key=lambda row: (row["surface"], row["operation"]),
    )
    assert sorted(
        contract["operations"], key=lambda row: (row["surface"], row["operation"])
    ) == expected
    assert contract["canonicalClient"] == "Honua SDK Python"
    assert contract["clientVersion"] == package["project"]["version"]
    assert contract["fixtureRevision"] == f"geospatial-grpc@{pinned_fixture_version()}"


def _release_target() -> ConformanceTarget:
    return ConformanceTarget(
        base_url="http://localhost:5000",
        entitlement_mode="signed",
        grpc_target="localhost:5001",
        server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64,
        sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl",
        sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi",
        evidence_uri="https://evidence.invalid/run/1",
        candidate_cut_at="2026-08-20T00:00:00Z",
        certification_tier="release",
    )


def test_public_factories_without_a_case_cannot_pass_or_complete_scope(monkeypatch) -> None:
    """A harness that passes every other case still does not cover a factory with no runner."""
    import scripts._conformance as conformance

    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    factories = json.loads(
        (Path(__file__).resolve().parents[1] / "compatibility" / "protocol-factories.json").read_text()
    )
    names = set(factories["clients"]["async"]) | set(factories["clients"]["sync"])
    cases = {case.name: case for case in build_cases()}
    assert set(CASE_CERTIFICATION) == set(cases)
    for case in cases.values():
        assert callable(case.runner)
    surfaces = {cell[1] for cell in CASE_CERTIFICATION.values()}
    for factory, surface in conformance.COVERED_PROTOCOL_FACTORIES.items():
        assert factory in names
        assert surface in surfaces
    assert set(conformance.PROTOCOL_FACTORY_CATALOG) == names
    assert names == set(conformance.COVERED_PROTOCOL_FACTORIES)
    assert not conformance.UNCOVERED_CERTIFICATION_OPERATIONS

    stac_ops = frozenset(key for key in conformance.CATALOGED_CERTIFICATION_OPERATIONS if key[0] == "stac")
    covered = {factory: surface for factory, surface in conformance.COVERED_PROTOCOL_FACTORIES.items()
               if surface != "stac"}
    monkeypatch.setattr(conformance, "UNCOVERED_CERTIFICATION_OPERATIONS", stac_ops)
    monkeypatch.setattr(conformance, "COVERED_PROTOCOL_FACTORIES", covered)
    fragment = conformance.build_certification_fragment(
        FixtureBundle(Path("."), "fixture-v1"),
        _release_target(),
        [(_case(name), _result(name, "passed")) for name, cell in CASE_CERTIFICATION.items() if cell[1] != "stac"],
    )
    listed = {
        (row["surface"], row["operation"])
        for row in fragment["operation_scope"]["uncovered_operations"]
    }
    assert listed == set(stac_ops)
    observed = {(row["surface"], row["operation"]) for row in fragment["observations"]}
    assert observed.isdisjoint(listed)
    assert observed | listed == set(conformance.CATALOGED_CERTIFICATION_OPERATIONS)
    for row in fragment["operation_scope"]["uncovered_operations"]:
        assert row["result"] == "skip"
        assert row["capability_key"]
        assert row["owner_issue"] == LIVE_CERTIFICATION_OWNER
    summary = fragment["operation_scope"]["catalog_summary"]
    assert summary["factories_cataloged"] == len(names)
    assert summary["factories_covered"] == len(covered)
    assert summary["uncovered_operations_total"] == len(listed)
    assert fragment["operation_scope"]["complete"] is False
    with pytest.raises(AssertionError, match="operation scope is incomplete"):
        validate_release_certification_fragment(fragment)


def test_failed_case_does_not_complete_scope_when_factories_are_covered(monkeypatch) -> None:
    """Listing a case is not enough. A failed result leaves the scope incomplete."""
    import scripts._conformance as conformance

    monkeypatch.setattr(conformance, "UNCOVERED_CERTIFICATION_OPERATIONS", frozenset())
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    target = ConformanceTarget(
        base_url="http://localhost:5000",
        entitlement_mode="signed",
        grpc_target="localhost:5001",
        server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64,
        sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl",
        sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi",
        evidence_uri="https://evidence.invalid/run/1",
        candidate_cut_at="2026-08-20T00:00:00Z",
        certification_tier="release",
    )
    failed = [(_case(name), _result(name, "failed" if name == "grpc_query_features" else "passed"))
              for name in CASE_CERTIFICATION]
    fragment = conformance.build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target, failed)
    assert fragment["operation_scope"]["complete"] is False
    assert fragment["operation_scope"]["uncovered_operations"] == []
    row = next(item for item in fragment["observations"]
               if item["surface"] == "grpc-feature-service" and item["operation"] == "query-features")
    assert row["result"] == "fail"
    passed = [(_case(name), _result(name, "passed")) for name in CASE_CERTIFICATION]
    complete = conformance.build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target, passed)
    assert complete["operation_scope"]["complete"] is True


def test_sdkpy_003_full_rest_case_list_does_not_complete_grpc_operation_scope(monkeypatch) -> None:
    """SDKPY-003: REST-only evidence must not certify public gRPC operations."""
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    target = ConformanceTarget(
        base_url="http://localhost:5000",
        entitlement_mode="signed",
        grpc_target="localhost:5001",
        server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64,
        sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl",
        sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi",
        evidence_uri="https://evidence.invalid/run/1",
        candidate_cut_at="2026-08-20T00:00:00Z",
        certification_tier="release",
    )
    cases = [(_case(name), _result(name, "passed")) for name in CASE_CERTIFICATION if CASE_CERTIFICATION[name][1] != "grpc-feature-service"]

    fragment = build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target, cases)

    assert fragment["operation_scope"]["complete"] is False
    assert {("grpc-feature-service", "query-features"), ("grpc-feature-service", "query-features-stream")} <= {
        (row["surface"], row["operation"]) for row in fragment["operation_scope"]["required_operations"]
    }
    with pytest.raises(AssertionError, match="operation scope is incomplete"):
        validate_release_certification_fragment(fragment)


def test_sdkpy_007_sync_metadata_probe_is_not_edit_certification() -> None:
    """SDKPY-007: metadata-only evidence must not claim an apply-edits capability."""
    capability, surface, operation, facets = CASE_CERTIFICATION["replica_sync_surface"]

    assert capability == "sync.featureserver-replicas"
    assert (surface, operation, facets) == (
        "geoservices-featureserver",
        "sync-capability",
        ["positive", "metadata"],
    )


def test_apply_edits_stays_required_when_grpc_cases_join_the_harness(monkeypatch) -> None:
    """Closing the two gRPC cells must not complete scope without a live applyEdits case.

    REQUIRED_CERTIFICATION_OPERATIONS is fixed at import from the current harness
    plus the independent cells. A later harness that adds live gRPC cases makes
    those cells observed, but geoservices-featureserver/apply-edits stays required
    and unobserved, so release validation still fails closed.
    """
    import scripts._conformance as conformance

    extended = {
        name: cell for name, cell in conformance.CASE_CERTIFICATION.items()
        if cell[1:3] != ("geoservices-featureserver", "apply-edits")
    }
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    target = ConformanceTarget(
        base_url="http://localhost:5000",
        entitlement_mode="signed",
        grpc_target="localhost:5001",
        server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64,
        sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl",
        sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi",
        evidence_uri="https://evidence.invalid/run/1",
        candidate_cut_at="2026-08-20T00:00:00Z",
        certification_tier="release",
    )
    cases = [(_case(name), _result(name, "passed")) for name in extended]

    fragment = conformance.build_certification_fragment(
        FixtureBundle(Path("."), "fixture-v1"), target, cases
    )

    observed = {(row["surface"], row["operation"]) for row in fragment["observations"]}
    required = {
        (row["surface"], row["operation"]) for row in fragment["operation_scope"]["required_operations"]
    }
    uncovered = {
        (row["surface"], row["operation"])
        for row in fragment["operation_scope"]["uncovered_operations"]
    }
    assert not uncovered
    assert ("geoservices-featureserver", "apply-edits") in required
    assert ("geoservices-featureserver", "apply-edits") not in observed
    assert observed == required - {("geoservices-featureserver", "apply-edits")}
    assert fragment["operation_scope"]["complete"] is False
    sync = next(row for row in fragment["observations"] if row["capability_key"] == "sync.featureserver-replicas")
    assert sync["operation"] == "sync-capability"
    with pytest.raises(AssertionError, match="operation scope is incomplete"):
        conformance.validate_release_certification_fragment(fragment)


@pytest.mark.parametrize("field,value", [("client_package", None),
    ("client_package", {"filename": "honua_sdk-9.9.9-py3-none-any.whl", "sha256": "e" * 64, "source": "pypi"}),
    ("client_package", {"filename": "honua_sdk-9.9.8-py3-none-any.whl", "sha256": "d" * 64, "source": "pypi"}),
    ("client_package", {"filename": "honua_sdk-9.9.9-py3-none-any.whl", "sha256": "d" * 64, "source": "local"}),
    ("client_version", "9.9.8")])
def test_actual_producer_rejects_mismatched_governed_wheel(monkeypatch, field, value):
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    path = Path(os.environ["HONUA_CERTIFICATION_REQUIREMENTS_PATH"])
    document = json.loads(path.read_text())
    for row in document["requirements"]:
        row[field] = value
    path.write_text(json.dumps(document))
    target = ConformanceTarget(grpc_target="localhost:5001", evidence_uri="https://evidence.example.test/run/1", base_url="http://localhost:5000", server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64, sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl", sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi", candidate_cut_at="2026-08-20T00:00:00Z", entitlement_mode="signed")
    case = _case("feature_query_envelope")
    with pytest.raises(RuntimeError, match="governed published artifact"):
        build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target, [(case, _result(case.name, "passed"))])


@pytest.mark.parametrize("field,value", [("complete", False), ("receipt_schema_min", "v1"),
    ("source_revisions", {"sdk-python": {"commit": "e" * 40}}), ("source_revisions", []),
    ("source_revisions", {"sdk-python": "not-an-object"})])
def test_producer_refuses_incomplete_or_different_source_governance(monkeypatch, field, value):
    from scripts._conformance import _load_certification_context
    path = Path(os.environ["HONUA_CERTIFICATION_REQUIREMENTS_PATH"])
    document = json.loads(path.read_text())
    document[field] = value
    path.write_text(json.dumps(document))
    with pytest.raises(RuntimeError, match="governed requirements"):
        _load_certification_context(str(path), "c" * 40)


def test_actual_producer_reproduces_shared_consumer_receipt_bytes(tmp_path, monkeypatch):
    bundle = json.loads((Path(__file__).parent / "fixtures/python-receipt-v2-seam.json").read_text())
    governance = tmp_path / "governance.json"
    governance.write_text(json.dumps(bundle["requirements"]))
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    target = ConformanceTarget(base_url="http://localhost:5000", server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64, sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl", sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi", evidence_uri="https://example.test/synthetic", entitlement_mode="signed",
        candidate_cut_at="2026-08-20T09:00:00Z", certification_requirements_path=str(governance))
    case = _case("feature_query_envelope")
    result = _result(case.name, "passed")
    result.started_at, result.completed_at = "2026-08-20T10:00:00Z", "2026-08-20T10:05:00Z"
    actual = build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target, [(case, result)])
    assert actual["observations"] == bundle["fragment"]["observations"]
    assert actual["operation_scope"]["complete"] is False
    _nightly_actions_context(monkeypatch)
    bound = build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target, [(case, result)])
    identity = bound["observations"][0]["evidence_receipt"]["identity"]
    assert identity["producer_run"]["run_id"] == 456
    assert identity["producer_run"]["dispatch_id"] == "nightly-certification-123-1"
    assert identity["harness_commit"] == "e" * 40
    assert identity["producer_source_sha"] == "c" * 40
    assert bound["observations"][0]["evidence_digest"] != actual["observations"][0]["evidence_digest"]
    declaration = json.loads((Path(__file__).parents[1] / "release/component-versions.json").read_text())
    assert declaration["schemaVersions"]["certification-evidence-receipt"] == "2.0"


@pytest.mark.parametrize("source", [None, "trunk", "a" * 39, "A" * 40])
def test_governed_source_must_be_exact_even_when_document_agrees(monkeypatch, source):
    from scripts._conformance import _load_certification_context
    path = Path(os.environ["HONUA_CERTIFICATION_REQUIREMENTS_PATH"])
    document = json.loads(path.read_text())
    document["source_revisions"]["sdk-python"]["commit"] = source
    path.write_text(json.dumps(document))
    with pytest.raises(RuntimeError, match="exact Python producer source SHA"):
        _load_certification_context(str(path), source)


def _nightly_actions_context(monkeypatch):
    values = {"HONUA_NIGHTLY_DISPATCH_ID": "nightly-certification-123-1", "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REPOSITORY": "honua-io/honua-sdk-python",
        "GITHUB_WORKFLOW_REF": "honua-io/honua-sdk-python/.github/workflows/conformance.yml@refs/heads/trunk",
        "GITHUB_RUN_ID": "456", "GITHUB_RUN_ATTEMPT": "2", "GITHUB_SHA": "e" * 40}
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def test_producer_run_records_only_explicit_actions_dispatch_context(monkeypatch):
    from scripts._conformance import _certification_producer_run
    monkeypatch.delenv("HONUA_NIGHTLY_DISPATCH_ID", raising=False)
    assert _certification_producer_run() is None
    _nightly_actions_context(monkeypatch)
    assert _certification_producer_run() == {"repository": "honua-io/honua-sdk-python",
        "workflow": "conformance.yml", "run_id": 456, "run_attempt": 2, "dispatch_id": "nightly-certification-123-1"}


@pytest.mark.parametrize("field,value", [("HONUA_NIGHTLY_DISPATCH_ID", "manual"),
    ("GITHUB_ACTIONS", "false"), ("GITHUB_EVENT_NAME", "pull_request"),
    ("GITHUB_REPOSITORY", "attacker/sdk"), ("GITHUB_RUN_ID", "0"), ("GITHUB_RUN_ID", "0456"),
    ("GITHUB_RUN_ATTEMPT", "0"), ("GITHUB_RUN_ATTEMPT", "not-an-attempt"),
    ("GITHUB_WORKFLOW_REF", "honua-io/honua-sdk-python/.github/workflows/other.yml@refs/heads/trunk"),
    ("GITHUB_WORKFLOW_REF", "honua-io/honua-sdk-python/.github/workflows/conformance.yml@")])
def test_producer_run_refuses_malformed_or_noncanonical_context(monkeypatch, field, value):
    from scripts._conformance import _certification_producer_run
    _nightly_actions_context(monkeypatch)
    monkeypatch.setenv(field, value)
    with pytest.raises(RuntimeError, match="nightly identity"):
        _certification_producer_run()


@pytest.mark.parametrize("field,value", [
    ("fixture_revision", "geospatial-grpc@other"),
    ("scenario_facets", []),
    ("scenario_facets", ["positive", "unexercised"]),
    ("auth_policy_revision", "other-auth-v2"),
    ("deployment_target", "aws-ecs"),
])
def test_actual_producer_refuses_governed_context_drift(monkeypatch, field, value):
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    path = Path(os.environ["HONUA_CERTIFICATION_REQUIREMENTS_PATH"])
    document = json.loads(path.read_text())
    for row in document["requirements"]:
        row[field] = value
    path.write_text(json.dumps(document))
    target = ConformanceTarget(base_url="http://localhost:5000", server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64, sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl", sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi", evidence_uri="https://example.test/run", entitlement_mode="signed",
        candidate_cut_at="2026-08-20T09:00:00Z")
    case = _case("feature_query_envelope")
    with pytest.raises(RuntimeError, match=f"observed {field} differs"):
        build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), target,
                                     [(case, _result(case.name, "passed"))])


def _published_target(**overrides):
    values = dict(base_url="http://localhost:5000", server_commit="a" * 40,
        server_image_digest="sha256:" + "b" * 64, sdk_source_sha="c" * 40,
        sdk_wheel_filename="honua_sdk-9.9.9-py3-none-any.whl", sdk_wheel_sha256="d" * 64,
        sdk_wheel_source="pypi", evidence_uri="https://example.test/run", entitlement_mode="signed",
        candidate_cut_at="2026-08-20T09:00:00Z", grpc_target="localhost:5001")
    values.update(overrides)
    return ConformanceTarget(**values)


def test_nightly_receipts_bind_the_trunk_harness_to_the_published_package(monkeypatch):
    """Ruling sdk-harness-trunk-pinned-package: trunk harness, pinned package, both in the identity."""
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    _nightly_actions_context(monkeypatch)
    cases = [(_case(name), _result(name, "passed")) for name in CASE_CERTIFICATION]
    fragment = build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), _published_target(), cases)
    assert fragment["observations"]
    for row in fragment["observations"]:
        identity = row["evidence_receipt"]["identity"]
        assert identity["harness_commit"] == "e" * 40
        assert identity["producer_source_sha"] == "c" * 40 == row["producer_source_sha"]
        assert identity["harness_commit"] != identity["producer_source_sha"]
        assert identity["client_package"] == {"filename": "honua_sdk-9.9.9-py3-none-any.whl",
                                              "sha256": "d" * 64, "source": "pypi"}
        assert identity["client_version"] == "9.9.9"
        assert identity["contract_revision"] == "sdk-python-certification@" + "c" * 40
        assert identity["producer_run"]["dispatch_id"] == "nightly-certification-123-1"


def test_harness_commit_changes_the_content_addressed_receipt(monkeypatch):
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    _nightly_actions_context(monkeypatch)
    case = _case("feature_query_envelope")
    first = build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), _published_target(),
                                         [(case, _result(case.name, "passed"))])
    monkeypatch.setenv("GITHUB_SHA", "f" * 40)
    second = build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), _published_target(),
                                          [(case, _result(case.name, "passed"))])
    assert second["observations"][0]["evidence_receipt"]["identity"]["harness_commit"] == "f" * 40
    assert first["observations"][0]["evidence_digest"] != second["observations"][0]["evidence_digest"]


def test_undispatched_receipts_carry_no_harness_commit(monkeypatch):
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    monkeypatch.delenv("HONUA_NIGHTLY_DISPATCH_ID", raising=False)
    monkeypatch.setenv("GITHUB_SHA", "e" * 40)
    case = _case("feature_query_envelope")
    fragment = build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), _published_target(),
                                            [(case, _result(case.name, "passed"))])
    identity = fragment["observations"][0]["evidence_receipt"]["identity"]
    assert "harness_commit" not in identity
    assert "producer_run" not in identity


@pytest.mark.parametrize("sha", [None, "", "e" * 39, "E" * 40, "e" * 41, "trunk"])
def test_nightly_refuses_a_missing_or_malformed_harness_commit(monkeypatch, sha):
    from scripts._conformance import _certification_harness_commit
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "9.9.9")
    _nightly_actions_context(monkeypatch)
    if sha is None:
        monkeypatch.delenv("GITHUB_SHA", raising=False)
    else:
        monkeypatch.setenv("GITHUB_SHA", sha)
    with pytest.raises(RuntimeError, match="harness commit"):
        _certification_harness_commit()
    case = _case("feature_query_envelope")
    with pytest.raises(RuntimeError, match="harness commit"):
        build_certification_fragment(FixtureBundle(Path("."), "fixture-v1"), _published_target(),
                                     [(case, _result(case.name, "passed"))])
