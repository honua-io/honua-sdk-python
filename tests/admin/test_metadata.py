"""Tests for metadata model serialization and removal of dead metadata-resource methods."""

from __future__ import annotations

from honua_admin import (
    AsyncHonuaAdminClient,
    HonuaAdminClient,
    MetadataResource,
    ResourceMetadata,
)


def _make_resource() -> MetadataResource:
    """Build a MetadataResource for serialization tests."""
    return MetadataResource(
        api_version="v1",
        kind="Layer",
        metadata=ResourceMetadata(
            id=None,
            name="parcels",
            namespace="default",
            labels={"env": "prod"},
            annotations={},
            resource_version=None,
            generation=None,
            created_at=None,
            updated_at=None,
        ),
        spec={"tableName": "parcels", "schema": "public"},
        status=None,
    )


def test_metadata_resource_from_dict_preserves_free_form_payload_keys() -> None:
    resource = MetadataResource.from_dict(
        {
            "apiVersion": "v1",
            "kind": "Layer",
            "metadata": {
                "name": "parcels",
                "namespace": "default",
                "labels": {"teamOwner": "geo"},
                "annotations": {"syncMode": "full"},
            },
            "spec": {
                "tableName": "parcels",
                "rendererConfig": {"lineColor": "#33AA66"},
            },
            "status": {
                "healthStatus": {"lastCheckedAt": "2026-03-01T00:00:00Z"},
            },
        }
    )

    assert resource.metadata.labels == {"teamOwner": "geo"}
    assert resource.metadata.annotations == {"syncMode": "full"}
    assert resource.spec["tableName"] == "parcels"
    assert resource.spec["rendererConfig"]["lineColor"] == "#33AA66"
    assert resource.status is not None
    assert resource.status["healthStatus"]["lastCheckedAt"] == "2026-03-01T00:00:00Z"


def test_metadata_resource_to_dict_serializes_fields() -> None:
    payload = _make_resource().to_dict()
    assert payload["apiVersion"] == "v1"
    assert payload["kind"] == "Layer"
    assert payload["metadata"]["name"] == "parcels"
    assert payload["metadata"]["labels"] == {"env": "prod"}
    assert payload["spec"]["tableName"] == "parcels"


def test_dead_metadata_resource_methods_removed() -> None:
    dead_methods = (
        "list_metadata_resources",
        "get_metadata_resource",
        "create_metadata_resource",
        "update_metadata_resource",
        "delete_metadata_resource",
    )
    for method in dead_methods:
        assert not hasattr(HonuaAdminClient, method)
        assert not hasattr(AsyncHonuaAdminClient, method)
