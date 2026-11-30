"""Tests for admin version/capabilities endpoints and manifest model serialization."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from honua_admin import (
    AdminCapabilitiesResponse,
    AdminVersionResponse,
    AsyncHonuaAdminClient,
    HonuaAdminClient,
    ManifestApplyRequest,
    ManifestApplyResult,
    MetadataManifest,
    MetadataResource,
    ResourceMetadata,
)
from honua_sdk import HonuaHttpError

from .conftest import make_api_response


def test_get_version(make_client) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        return httpx.Response(
            200,
            json=make_api_response({
                "version": "1.2.0",
                "metadataApiVersion": "v1",
                "serverTime": "2026-03-01T00:00:00Z",
            }),
        )

    with make_client(handler) as client:
        result = client.get_version()

    assert seen["method"] == "GET"
    assert seen["path"] == "/api/v1/admin/version"
    assert isinstance(result, AdminVersionResponse)
    assert result.version == "1.2.0"
    assert result.metadata_api_version == "v1"


def test_get_capabilities(make_client) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        return httpx.Response(
            200,
            json=make_api_response({
                "metadataApiVersions": ["v1"],
                "resourceKinds": ["Layer", "Service", "Connection"],
                "manifestSupported": True,
                "manifestDryRunSupported": True,
                "manifestPruneSupported": False,
            }),
        )

    with make_client(handler) as client:
        result = client.get_capabilities()

    assert seen["path"] == "/api/v1/admin/capabilities"
    assert isinstance(result, AdminCapabilitiesResponse)
    assert result.metadata_api_versions == ["v1"]
    assert result.resource_kinds == ["Layer", "Service", "Connection"]
    assert result.manifest_supported is True
    assert result.manifest_dry_run_supported is True
    assert result.manifest_prune_supported is False


def test_dead_manifest_methods_removed() -> None:
    for method in ("get_manifest", "apply_manifest"):
        assert not hasattr(HonuaAdminClient, method)
        assert not hasattr(AsyncHonuaAdminClient, method)


def test_metadata_manifest_from_dict() -> None:
    manifest = MetadataManifest.from_dict(
        {
            "apiVersion": "v1",
            "generatedAt": "2026-03-01T00:00:00Z",
            "resources": [
                {
                    "apiVersion": "v1",
                    "kind": "Layer",
                    "metadata": {"name": "parcels", "namespace": "default", "labels": {}, "annotations": {}},
                    "spec": {},
                },
            ],
            "driftedResources": [{"kind": "Layer", "namespace": "default", "name": "old"}],
            "manifestHash": "sha256:abc123",
        }
    )
    assert manifest.api_version == "v1"
    assert manifest.manifest_hash == "sha256:abc123"
    assert len(manifest.resources) == 1
    assert len(manifest.drifted_resources) == 1


def test_manifest_apply_request_and_result_roundtrip() -> None:
    resource = MetadataResource(
        api_version="v1",
        kind="Layer",
        metadata=ResourceMetadata(
            id=None,
            name="parcels",
            namespace="default",
            labels={},
            annotations={},
            resource_version=None,
            generation=None,
            created_at=None,
            updated_at=None,
        ),
        spec={"tableName": "parcels"},
        status=None,
    )
    req = ManifestApplyRequest(resources=[resource], dry_run=True, prune=False)
    payload = req.to_dict()
    assert payload["dryRun"] is True
    assert payload["prune"] is False
    assert len(payload["resources"]) == 1

    result = ManifestApplyResult.from_dict(
        {
            "dryRun": True,
            "summary": {"created": 1, "updated": 0, "deleted": 0, "skipped": 0},
            "entries": [
                {
                    "action": "Create",
                    "resource": {"kind": "Layer", "namespace": "default", "name": "parcels"},
                    "message": "Would create Layer default/parcels",
                },
            ],
        }
    )
    assert result.dry_run is True
    assert result.summary.created == 1
    assert result.entries[0].resource.name == "parcels"


def test_get_version_error(make_client) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"message": "Bad request"})

    with make_client(handler) as client:
        with pytest.raises(HonuaHttpError) as exc_info:
            client.get_version()

    assert exc_info.value.status_code == 400
