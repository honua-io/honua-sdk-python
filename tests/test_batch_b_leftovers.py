"""Regression tests for printing, repr, session auth, portal headers, and gRPC pool."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
import pytest

honua_gp = pytest.importorskip("honua_gp")
from honua_gp import HonuaGpConfigurationError
from honua_gp._session import HonuaSession
from honua_sdk import HonuaClient, HonuaInvalidArgumentError
from honua_sdk._retry import RetryTransport
from honua_sdk._grpc_pool import GrpcPoolBinding, get_or_create_grpc_pool, pop_owned_grpc_pool
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._portal_models import PortalClientConfig
from honua_sdk._redaction import REDACTED, redact_document
from honua_sdk.geoprocessing import LayerReference
from honua_sdk.models import QueryFeature, Result
from honua_sdk.portal import HonuaPortalClient

from _portal_test_helpers import json_response, record_transport, sample_portal_item


def test_honua_gp_exports_storage_layer_id() -> None:
    assert hasattr(honua_gp, "StorageLayerId")
    assert "StorageLayerId" in honua_gp.__all__


def test_honua_gp_configure_replaces_sign_in_method_and_rejects_both() -> None:
    session = HonuaSession()
    session.configure(base_url="https://honua.example", api_key="key-1")
    assert (session.api_key, session.bearer_token) == ("key-1", None)

    session.configure(bearer_token="tok-2")
    assert (session.api_key, session.bearer_token) == (None, "tok-2")

    session.configure(api_key="key-3")
    assert (session.api_key, session.bearer_token) == ("key-3", None)

    with pytest.raises(HonuaGpConfigurationError, match="not both"):
        session.configure(api_key="key-4", bearer_token="tok-4")


@print_without_credentials
@dataclass
class _SecretHolder:
    value: Any


def test_printing_and_redaction_mask_sets_bytearrays_and_mixed_lists() -> None:
    secret_bytes = bytearray(b"Authorization: Bearer super-secret-token")
    secret_set = {"token=abc123secret"}
    mixed_list = ["plain", ("Authorization", "Bearer mixed-secret"), ("X-Tenant-Key", "tenant-secret")]

    printed_bytes = repr(_SecretHolder(secret_bytes))
    printed_set = repr(_SecretHolder(secret_set))
    printed_list = repr(_SecretHolder(mixed_list))

    assert "super-secret-token" not in printed_bytes
    assert "abc123secret" not in printed_set
    assert "mixed-secret" not in printed_list
    assert "tenant-secret" not in printed_list
    assert REDACTED in printed_bytes
    assert REDACTED in printed_set
    assert REDACTED in printed_list

    doc = redact_document({"items": secret_set, "raw": secret_bytes})
    assert "abc123secret" not in repr(doc.value)
    assert "super-secret-token" not in repr(doc.value)


def test_printing_and_redaction_handle_sets_of_tuples_frozensets_and_memoryview() -> None:
    pair_set = {("Authorization", "Bearer set-tuple-secret")}
    triple_set = frozenset({("a", "b", "c")})
    mem = memoryview(b"Authorization: Bearer mem-secret")

    printed_pairs = repr(_SecretHolder(pair_set))
    printed_triples = repr(_SecretHolder(triple_set))
    printed_mem = repr(_SecretHolder(mem))

    assert "set-tuple-secret" not in printed_pairs
    assert REDACTED in printed_pairs
    assert "('a', 'b', 'c')" in printed_triples
    assert "mem-secret" not in printed_mem
    assert REDACTED in printed_mem

    redacted = redact_document({"pairs": pair_set, "triples": triple_set, "mem": mem})
    assert "set-tuple-secret" not in repr(redacted.value)
    assert "mem-secret" not in repr(redacted.value)
    assert redacted.value["triples"] == frozenset({("a", "b", "c")})


def test_result_and_query_feature_repr_are_bounded() -> None:
    many_features = tuple(
        QueryFeature(
            id=i,
            properties={f"field_{k}": f"value_{k}_" + ("x" * 100) for k in range(30)},
            geometry={"type": "Polygon", "coordinates": [[[float(p), float(p)] for p in range(500)]]},
            protocol="geoservices-feature-service",
            source="parcels",
        )
        for i in range(200)
    )
    feature_text = repr(many_features[0])
    result_text = repr(Result(features=many_features, total_count=200, protocol="geoservices-feature-service"))

    assert len(feature_text) < 500
    assert "Polygon" in feature_text
    assert len(result_text) < 500
    assert "200" in result_text


def test_execute_projection_refuses_inline_features_before_sending() -> None:
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return json_response({})

    inline = LayerReference.from_geojson(
        {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [0, 0]}, "properties": {}}]}
    )
    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(HonuaInvalidArgumentError, match="catalog"):
            client.geoprocessing().execute("conversion.feature-project", inline, parameters={"targetSrid": 3857})

    assert called is False


def test_portal_service_client_keeps_caller_default_headers_after_sign_in() -> None:
    routes = {
        "/sharing/rest/content/items/item-1": lambda _: json_response(sample_portal_item({"id": "item-1"})),
        "/rest/services/portal_public/FeatureServer/0/query": lambda _: json_response({"features": []}),
    }
    recorded, transport = record_transport(routes)
    headers = {"X-Custom-Tenant": "tenant-42", "Authorization": "Bearer portal-only"}
    with httpx.Client(base_url="https://honua.example", headers=headers, transport=transport) as ext:
        with HonuaPortalClient("https://honua.example", token="service-tok", config=PortalClientConfig(client=ext)) as portal:
            with portal.open_feature_service("item-1") as opened:
                opened.feature_server.query(0)

    assert len(recorded) == 2
    assert recorded[-1].headers["x-custom-tenant"] == "tenant-42"
    assert recorded[-1].headers["authorization"] == "Bearer service-tok"


def test_closing_one_client_keeps_shared_grpc_pool_open_for_other_client() -> None:
    class _Scope:
        pass

    class _Owner:
        pass

    scope = _Scope()
    first = _Owner()
    second = _Owner()
    first_binding = GrpcPoolBinding(owner=first, scope=scope, owns_scope=True)
    second_binding = GrpcPoolBinding(owner=second, scope=scope, owns_scope=False)

    pool = get_or_create_grpc_pool(first_binding)
    assert get_or_create_grpc_pool(second_binding) is pool
    assert pop_owned_grpc_pool(first_binding) is None
    assert pop_owned_grpc_pool(second_binding) is pool


def test_sdk_managed_http_client_releases_shared_grpc_pool_when_last_client_closes() -> None:
    class _Owner:
        pass

    first = _Owner()
    second = _Owner()
    transport = RetryTransport(httpx.MockTransport(lambda _: httpx.Response(200, json={})))
    with httpx.Client(transport=transport) as scope:
        first_binding = GrpcPoolBinding(owner=first, scope=scope, owns_scope=True)
        second_binding = GrpcPoolBinding(owner=second, scope=scope, owns_scope=False)
        pool = get_or_create_grpc_pool(first_binding)
        assert get_or_create_grpc_pool(second_binding) is pool
        assert pop_owned_grpc_pool(first_binding) is None
        assert pop_owned_grpc_pool(second_binding) is pool
        assert pop_owned_grpc_pool(second_binding) is None
