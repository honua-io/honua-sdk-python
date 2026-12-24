"""End-to-end sync and async execution tests for HonuaAgentToolkit."""

from __future__ import annotations

import asyncio
import json
import warnings
from dataclasses import replace
from typing import Any

import httpx
import pytest
from honua_admin.raw import AsyncRawAdminClient, AsyncRawClientOptions, RawAdminClient, RawClientOptions

from _process_requests import AREA_INPUTS, BUFFER_INPUTS
from honua_sdk import (
    AsyncHonuaClient,
    HonuaCapabilityNotSupportedError,
    HonuaClient,
    HonuaError,
    HonuaGrpcError,
    HonuaRateLimitError,
    HonuaTimeoutError,
    HonuaTransportError,
)
from honua_sdk.agent_tools import (
    AdminToolFilter,
    AgentSafetyPolicy,
    HonuaAgentToolkit,
    SafetyViolationCode,
    ToolkitOptions,
    serialize_error,
)

BASE_URL = "https://demo.honua.io"


_MOCK_JSON_ROUTES: dict[str, tuple[int, dict[str, Any]]] = {
    "/rest/services": (200, {"services": [{"name": "maui-parcels", "type": "FeatureServer"}]}),
    "/rest/services/maui-parcels/FeatureServer/1": (200, {"id": 1, "name": "Parcels", "fields": [{"name": "tmk_txt"}]}),
    "/rest/services/maui-parcels/FeatureServer/1/query": (
        200,
        {
            "features": [
                {"attributes": {"tmk_txt": "1", "api_key": "ordinary column value"}},
                {"attributes": {"tmk_txt": "2"}},
                {"attributes": {"tmk_txt": "3"}},
            ]
        },
    ),
    "/api/scenes": (200, {"scenes": [{"id": "maui-3d", "name": "Maui 3D", "capabilities": ["3d-tiles"]}]}),
    "/api/scenes/maui-3d/resolve": (
        200,
        {
            "sceneId": "maui-3d",
            "tilesetUrl": "https://cdn.honua.io/maui/tileset.json",
            "capabilities": ["3d-tiles"],
            "endpoints": [{"kind": "tileset", "format": "3d-tiles", "url": "https://cdn.honua.io/maui/tileset.json"}],
        },
    ),
    "/sharing/rest/search": (
        200,
        {
            "query": "maui",
            "total": 3,
            "start": 1,
            "num": 3,
            "nextStart": -1,
            "results": [
                {"id": "a", "title": "Maui Parcels", "type": "Feature Service"},
                {"id": "b", "title": "Maui Zoning", "type": "Feature Service"},
                {"id": "c", "title": "Maui Flood", "type": "Feature Service"},
            ],
        },
    ),
    "/ogc/processes/processes": (200, {"processes": [{"id": "geometry.buffer"}]}),
    "/ogc/processes/processes/geometry.buffer/execution": (201, {"jobID": "job-42", "status": "accepted"}),
    "/ogc/processes/jobs/job-42": (200, {"jobID": "job-42", "status": "successful"}),
    "/ogc/processes/jobs/job-42/results": (200, {"buffered": {"type": "FeatureCollection", "features": []}}),
    "/ogc/processes/processes/geometry.area/execution": (201, {"jobID": "job-fail", "status": "accepted"}),
    "/ogc/processes/jobs/job-fail": (200, {"jobID": "job-fail", "status": "failed", "message": "Invalid distance"}),
    "/api/v1/admin/coordinate-systems": (200, {"items": [{"wkid": 4326}]}),
}


def _mock_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/rest/services/missing/FeatureServer/0":
        return httpx.Response(
            404,
            json={"error": {"code": "layer_not_found", "kind": "not-found", "message": "Layer missing"}},
            headers={"x-correlation-id": "corr-404"},
        )
    route = _MOCK_JSON_ROUTES.get(path)
    if route is not None:
        return httpx.Response(route[0], json=route[1])
    return httpx.Response(404, json={"detail": f"Unhandled path {path}"})


def test_sync_toolkit_executes_all_read_tools_with_truncation_and_redaction() -> None:
    transport = httpx.MockTransport(_mock_handler)
    policy = AgentSafetyPolicy(max_features=2)
    with HonuaClient(BASE_URL, transport=transport) as client:
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=policy))
        assert len(toolkit.list_tools()) == 8
        assert len(toolkit.to_openai_tools()) == 8
        assert len(toolkit.to_anthropic_tools()) == 8
        assert len(toolkit.to_mcp_tools()) == 8

        query_res = toolkit.invoke(
            "honua_query_features",
            {"service_id": "maui-parcels", "layer_id": 1, "limit": 100, "offset": 0, "out_sr": 4326},
        )
        assert query_res.ok is True
        assert query_res.metadata["truncated"] is True
        assert len(query_res.data["features"]) == 2
        assert query_res.data["features"][0]["attributes"]["api_key"] == "ordinary column value"
        assert json.loads(query_res.to_json())["ok"] is True

        assert toolkit.invoke("honua_describe_layer", {"service_id": "maui-parcels", "layer_id": 1}).data["name"] == "Parcels"
        assert toolkit.invoke("honua_list_services", {}).data["services"][0]["name"] == "maui-parcels"
        assert toolkit.invoke("honua_list_scenes", {"capabilities": ["3d-tiles"]}).data["scenes"][0]["id"] == "maui-3d"
        resolved_scene = toolkit.invoke("honua_resolve_scene", {"scene_id": "maui-3d"})
        assert resolved_scene.data["tileset_url"].endswith("tileset.json")
        assert resolved_scene.data["endpoints"][0]["requires_authentication"] is False

        search_res = toolkit.invoke("honua_portal_search", {"query": "maui"})
        assert search_res.ok is True
        assert search_res.metadata["truncated"] is True
        assert len(search_res.data["results"]) == 2

        gp_list = toolkit.invoke("honua_gp_list_processes")
        assert gp_list.ok is True
        assert gp_list.data["processes"][0]["id"] == "geometry.buffer"


def test_sync_toolkit_gp_execute_confirmation_and_job_failure_receipt() -> None:
    transport = httpx.MockTransport(_mock_handler)
    with HonuaClient(BASE_URL, transport=transport) as client:
        read_only = HonuaAgentToolkit(client)
        blocked = read_only.invoke("honua_gp_execute", {"process_id": "geometry.buffer", "inputs": {}})
        assert blocked.ok is False
        assert blocked.error is not None
        assert blocked.error.code == SafetyViolationCode.MUTATION_DISABLED.value

        policy = AgentSafetyPolicy(allow_mutations=True, confirmation_token="ok-token")
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=policy))
        res = toolkit.invoke(
            "honua_gp_execute",
            {"process_id": "geometry.buffer", "inputs": BUFFER_INPUTS, "confirmation_token": "ok-token"},
        )
        assert res.ok is True
        assert res.data["job_id"] == "job-42"
        assert "buffered" in res.data["results"]

        failed = toolkit.invoke(
            "honua_gp_execute",
            {"process_id": "geometry.area", "inputs": AREA_INPUTS, "confirmation_token": "ok-token"},
        )
        assert failed.ok is False
        assert failed.error is not None
        assert "Invalid distance" in failed.error.message
        assert "Traceback" not in failed.to_json()


def test_sync_toolkit_admin_raw_bridge_and_missing_admin_client() -> None:
    transport = httpx.MockTransport(_mock_handler)
    admin_filter = AdminToolFilter(operation_ids=frozenset({"SearchCoordinateSystemsV1"}))
    with (
        HonuaClient(BASE_URL, transport=transport) as client,
        RawAdminClient(BASE_URL, options=RawClientOptions(transport=transport)) as admin_client,
    ):
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(admin_client=admin_client, admin_filter=admin_filter))
        res = toolkit.invoke("honua_admin_search_coordinate_systems_v1", {"query_params": {"q": "4326"}})
        assert res.ok is True
        assert res.data["operation_id"] == "SearchCoordinateSystemsV1"
        assert res.data["status_code"] == 200
        assert res.data["data"]["items"][0]["wkid"] == 4326

        no_admin = HonuaAgentToolkit(client, ToolkitOptions(admin_filter=admin_filter))
        err = no_admin.invoke("honua_admin_search_coordinate_systems_v1", {})
        assert err.ok is False
        assert err.error is not None
        assert err.error.code == "invalid_arguments"


@pytest.mark.anyio
async def test_async_toolkit_executes_core_gp_and_admin_tools() -> None:
    transport = httpx.MockTransport(_mock_handler)
    policy = AgentSafetyPolicy(allow_mutations=True, confirmation_token="async-ok")
    admin_filter = AdminToolFilter(operation_ids=frozenset({"SearchCoordinateSystemsV1"}))
    async with (
        AsyncHonuaClient(BASE_URL, transport=transport) as client,
        AsyncRawAdminClient(BASE_URL, options=AsyncRawClientOptions(transport=transport)) as admin_client,
    ):
        toolkit = HonuaAgentToolkit(
            client,
            ToolkitOptions(policy=policy, admin_client=admin_client, admin_filter=admin_filter),
        )
        assert (await toolkit.ainvoke("honua_list_services")).ok is True
        assert (await toolkit.ainvoke("honua_describe_layer", {"service_id": "maui-parcels", "layer_id": 1})).ok is True
        assert (await toolkit.ainvoke("honua_query_features", {"service_id": "maui-parcels", "layer_id": 1})).ok is True
        assert (await toolkit.ainvoke("honua_list_scenes")).ok is True
        assert (await toolkit.ainvoke("honua_resolve_scene", {"scene_id": "maui-3d"})).ok is True
        assert (await toolkit.ainvoke("honua_portal_search", {"query": "maui"})).ok is True
        assert (await toolkit.ainvoke("honua_gp_list_processes")).ok is True
        gp_res = await toolkit.ainvoke(
            "honua_gp_execute",
            {"process_id": "geometry.buffer", "inputs": BUFFER_INPUTS, "confirmation_token": "async-ok"},
        )
        assert gp_res.ok is True
        admin_res = await toolkit.ainvoke("honua_admin_search_coordinate_systems_v1", {})
        assert admin_res.ok is True
        assert admin_res.data["status_code"] == 200

        wrong_mode = toolkit.invoke("honua_list_services")
        assert wrong_mode.ok is False
        assert wrong_mode.error is not None
        assert wrong_mode.error.code == "invalid_arguments"


@pytest.mark.parametrize(
    ("operation_id", "advice"), [("SearchCoordinateSystemsV1", None), ("createAlertZone", "Do not repeat the call")]
)
def test_an_admin_change_is_reported_when_its_reply_is_over_the_size_limit(
    operation_id: str, advice: str | None
) -> None:
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, json={"rows": "x" * 2000}))
    options = ToolkitOptions(
        policy=AgentSafetyPolicy(
            allow_mutations=True, require_confirmation_for_mutations=False, max_response_bytes=1000
        ),
        admin_filter=AdminToolFilter(operation_ids=frozenset({operation_id}), include_mutating=True),
    )
    admin_options = RawClientOptions(transport=transport)
    with HonuaClient(BASE_URL, transport=transport) as client, RawAdminClient(BASE_URL, options=admin_options) as admin:
        toolkit = HonuaAgentToolkit(client, replace(options, admin_client=admin))
        (tool,) = [tool.name for tool in toolkit.list_tools() if tool.name.startswith("honua_admin_")]
        result = toolkit.invoke(tool, {"body": {}} if advice else {})
    assert result.ok is (advice is not None)
    if advice is not None:
        assert result.metadata["result_omitted"] is True
        assert advice in result.data["next_step"]


def test_error_receipt_serialization_and_safety_refusals() -> None:
    transport = httpx.MockTransport(_mock_handler)
    with HonuaClient(BASE_URL, transport=transport) as client:
        toolkit = HonuaAgentToolkit(client)
        not_found = toolkit.invoke("honua_describe_layer", {"service_id": "missing", "layer_id": 0})
        assert not_found.ok is False
        assert not_found.error is not None
        assert not_found.error.code == "layer_not_found"
        assert not_found.error.kind == "not-found"
        assert not_found.error.transport_status == 404
        assert not_found.error.correlation_id == "corr-404"
        assert not_found.error.retryable is False
        assert "Traceback" not in not_found.to_json()

        unknown = toolkit.invoke("honua_does_not_exist", {})
        assert unknown.ok is False
        assert unknown.error is not None
        assert unknown.error.code == "unknown_tool"

        bad_args = toolkit.invoke("honua_describe_layer", {"service_id": "maui-parcels", "layer_id": "zero"})
        assert bad_args.ok is False
        assert bad_args.error is not None
        assert bad_args.error.code == "invalid_arguments"

    rate_err = HonuaRateLimitError(
        429,
        "Slow down",
        retry_after=5.0,
        body={"errors": [{"fieldId": "where", "message": "Too broad"}]},
        request_id="req-429",
    )
    serialized: dict[str, Any] = serialize_error(rate_err).to_dict()
    assert serialized["kind"] == "throttled"
    assert serialized["retryable"] is True
    assert serialized["retry_after_seconds"] == 5.0
    assert serialized["correlation_id"] == "req-429"
    assert serialized["field_errors"][0]["field_id"] == "where"

    assert serialize_error(HonuaGrpcError(14, "Unavailable")).retryable is True
    assert serialize_error(HonuaTimeoutError("timed out")).code == "request_timeout"
    assert serialize_error(HonuaTransportError("dns failed")).code == "transport_error"
    assert serialize_error(HonuaCapabilityNotSupportedError("write", "ogc-features")).code == "capability_not_supported"
    assert serialize_error(HonuaError("generic")).code == "honua_error"


@pytest.mark.anyio
async def test_toolkit_validation_edge_cases_and_client_mode_checks() -> None:
    transport = httpx.MockTransport(_mock_handler)
    policy = AgentSafetyPolicy(allow_mutations=True, confirmation_token="tok")
    admin_filter = AdminToolFilter(operation_ids=frozenset({"SearchCoordinateSystemsV1"}))
    with HonuaClient(BASE_URL, transport=transport) as client:
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=policy, admin_filter=admin_filter))
        assert toolkit.policy == policy
        assert toolkit.registry.has("honua_list_services")

        bad_args_type = toolkit.invoke("honua_list_services", "not-a-mapping")  # type: ignore[arg-type]
        assert bad_args_type.ok is False and bad_args_type.error is not None
        assert bad_args_type.error.code == "invalid_arguments"

        bad_fields = toolkit.invoke("honua_query_features", {"service_id": "s", "layer_id": 0, "out_fields": "bad"})
        assert bad_fields.ok is False and bad_fields.error is not None
        assert bad_fields.error.code == "invalid_arguments"

        bad_fields_elem = toolkit.invoke("honua_query_features", {"service_id": "s", "layer_id": 0, "out_fields": [1]})
        assert bad_fields_elem.ok is False

        bad_gp_inputs = toolkit.invoke(
            "honua_gp_execute",
            {"process_id": "geometry.buffer", "inputs": "not-obj", "confirmation_token": "tok"},
        )
        assert bad_gp_inputs.ok is False

        async_on_sync = await toolkit.ainvoke("honua_list_services")
        assert async_on_sync.ok is False and async_on_sync.error is not None
        assert async_on_sync.error.code == "invalid_arguments"

        async_no_admin = await toolkit.ainvoke("honua_admin_search_coordinate_systems_v1")
        assert async_no_admin.ok is False


def test_admin_client_origin_validation_and_header_injection_blocks() -> None:
    transport = httpx.MockTransport(_mock_handler)
    admin_filter = AdminToolFilter(operation_ids=frozenset({"SearchCoordinateSystemsV1"}))
    with (
        HonuaClient(BASE_URL, transport=transport) as data_client,
        RawAdminClient("http://127.0.0.1:9000", options=RawClientOptions(transport=transport)) as local_admin,
        RawAdminClient(BASE_URL, options=RawClientOptions(transport=transport)) as public_admin,
    ):
        ssrf_toolkit = HonuaAgentToolkit(
            data_client,
            ToolkitOptions(admin_client=local_admin, admin_filter=admin_filter),
        )
        blocked = ssrf_toolkit.invoke("honua_admin_search_coordinate_systems_v1", {})
        assert blocked.ok is False and blocked.error is not None
        assert blocked.error.code == SafetyViolationCode.SSRF_BLOCKED.value

        toolkit = HonuaAgentToolkit(
            data_client,
            ToolkitOptions(admin_client=public_admin, admin_filter=admin_filter),
        )
        for bad_headers in (
            {"Authorization": "Bearer evil"},
            {"X-API-Key": "evil"},
            {"Cookie": "session=evil"},
            {"Proxy-Authorization": "Basic evil"},
            {"Host": "internal.service"},
            {"X-HTTP-Method-Override": "DELETE"},
            {"X-Forwarded-Proto": "https"},
            {"Accept": "line1\r\nInjected: 1"},
        ):
            res = toolkit.invoke("honua_admin_search_coordinate_systems_v1", {"headers": bad_headers})
            assert res.ok is False and res.error is not None
            assert res.error.code == SafetyViolationCode.INVALID_ARGUMENT.value

        ok_res = toolkit.invoke("honua_admin_search_coordinate_systems_v1", {"headers": {"accept-language": "haw", "If-Match": "1"}})
        assert ok_res.ok is True


def test_explicit_none_and_numeric_bounds_validation() -> None:
    transport = httpx.MockTransport(_mock_handler)
    policy = AgentSafetyPolicy(allow_mutations=True, confirmation_token="tok")
    with HonuaClient(BASE_URL, transport=transport) as client:
        toolkit = HonuaAgentToolkit(client, ToolkitOptions(policy=policy))
        assert toolkit.invoke("honua_query_features", {"service_id": "maui-parcels", "layer_id": 1, "limit": None}).ok is True
        assert toolkit.invoke("honua_portal_search", {"query": "maui", "start": None, "num": None}).ok is True
        assert toolkit.invoke(
            "honua_gp_execute",
            {"process_id": "geometry.buffer", "inputs": BUFFER_INPUTS, "timeout_seconds": None, "confirmation_token": "tok"},
        ).ok is True

        for bad_start in (0, -2, True):
            res = toolkit.invoke("honua_portal_search", {"query": "maui", "start": bad_start})
            assert res.ok is False and res.error is not None
            assert res.error.code == "invalid_arguments"

        for bad_timeout in (True, 0, -1.5, float("nan"), float("inf")):
            res = toolkit.invoke(
                "honua_gp_execute",
                {"process_id": "geometry.buffer", "inputs": BUFFER_INPUTS, "timeout_seconds": bad_timeout, "confirmation_token": "tok"},
            )
            assert res.ok is False and res.error is not None
            assert res.error.code == "invalid_arguments"


@pytest.mark.anyio
async def test_async_sharing_search_closes_client_on_uncaught_error_and_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed_calls: list[str] = []

    class _FailingSharing:
        def __init__(self, exc: BaseException) -> None:
            self._exc = exc

        async def search(self, query: str, *, start: int = 1, num: int = 25) -> Any:
            del query, start, num
            raise self._exc

        async def close(self) -> None:
            closed_calls.append("closed")

    transport = httpx.MockTransport(_mock_handler)
    async with AsyncHonuaClient(BASE_URL, transport=transport) as client:
        toolkit = HonuaAgentToolkit(client)
        for exc_cls in (RuntimeError, asyncio.CancelledError):
            failure = exc_cls("boom")
            monkeypatch.setattr(client, "portal", lambda _exc=failure: _FailingSharing(_exc))
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", RuntimeWarning)
                with pytest.raises(exc_cls, match="boom"):
                    await toolkit.ainvoke("honua_portal_search", {"query": "maui"})
            assert not [w for w in caught if issubclass(w.category, RuntimeWarning)]
    assert closed_calls == ["closed", "closed"]


def test_serialize_error_redacts_secrets_from_exceptions() -> None:
    secret_url = "https://user:pass@demo.honua.io/rest/services?token=super-secret-tok&api_key=live-key-99"
    for exc in (
        HonuaTimeoutError(f"Timed out requesting {secret_url} with Bearer eyJsecret.jwt.sig"),
        HonuaTransportError("Connect failed for postgres://dbuser:dbpass@host/db Basic dXNlcjpwYXNz"),
        HonuaCapabilityNotSupportedError("write", "https://demo.honua.io?access_token=at-secret"),
        ValueError("Bad header Authorization: Basic topsecretvalue"),
        HonuaError(f"Failed at {secret_url}"),
        HonuaRateLimitError(
            429,
            f"Rate limited {secret_url}",
            body={"errors": [{"fieldId": "url", "message": "Rejected Bearer tok-in-field"}]},
        ),
    ):
        dumped = json.dumps(serialize_error(exc).to_dict())
        for leaked in (
            "user:pass",
            "super-secret-tok",
            "live-key-99",
            "eyJsecret.jwt.sig",
            "dbuser:dbpass",
            "dXNlcjpwYXNz",
            "at-secret",
            "topsecretvalue",
            "tok-in-field",
        ):
            assert leaked not in dumped


def test_toolkit_invoke_redacts_secrets_from_transport_errors() -> None:
    secret_url = "https://user:pass@demo.honua.io/rest/services?token=super-secret-tok&api_key=live-key-99"

    def _failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"Failed connecting to {secret_url} Bearer tok-999", request=request)

    with HonuaClient(BASE_URL, transport=httpx.MockTransport(_failing_handler)) as client:
        res = HonuaAgentToolkit(client).invoke("honua_list_services")
        assert res.ok is False and res.error is not None
        raw_json = res.to_json()
        assert "super-secret-tok" not in raw_json
        assert "user:pass" not in raw_json
        assert "tok-999" not in raw_json
        assert "[REDACTED]" in raw_json


def test_toolkit_blocks_clients_with_follow_redirects_enabled() -> None:
    transport = httpx.MockTransport(_mock_handler)
    admin_filter = AdminToolFilter(operation_ids=frozenset({"SearchCoordinateSystemsV1"}))
    with (
        HonuaClient(BASE_URL, transport=transport, follow_redirects=True) as redirecting_client,
        HonuaClient(BASE_URL, transport=transport) as safe_client,
        RawAdminClient(
            BASE_URL,
            options=RawClientOptions(transport=transport, follow_redirects=True),
        ) as redirecting_admin,
        httpx.Client(base_url=BASE_URL, transport=transport, follow_redirects=True) as raw_http,
        HonuaClient(BASE_URL, client=raw_http) as wrapped_redirecting,
    ):
        res_data = HonuaAgentToolkit(redirecting_client).invoke("honua_list_services")
        assert res_data.ok is False and res_data.error is not None
        assert res_data.error.code == SafetyViolationCode.SSRF_BLOCKED.value

        res_wrapped = HonuaAgentToolkit(wrapped_redirecting).invoke("honua_list_services")
        assert res_wrapped.ok is False and res_wrapped.error is not None
        assert res_wrapped.error.code == SafetyViolationCode.SSRF_BLOCKED.value

        res_admin = HonuaAgentToolkit(
            safe_client,
            ToolkitOptions(admin_client=redirecting_admin, admin_filter=admin_filter),
        ).invoke("honua_admin_search_coordinate_systems_v1", {})
        assert res_admin.ok is False and res_admin.error is not None
        assert res_admin.error.code == SafetyViolationCode.SSRF_BLOCKED.value



