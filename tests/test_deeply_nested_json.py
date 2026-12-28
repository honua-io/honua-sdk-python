"""JSON that is nested too deeply to read or to mask is a failure that the SDK reports with its own errors."""

from __future__ import annotations

import base64
from collections.abc import Callable
from typing import Any

import httpx
import pytest

pytest.importorskip("honua_gp")
from honua_admin import HonuaAdminClient
from honua_admin._job_diagnostics import _decode_diagnostics_object
from honua_gp._output_artifact import _decode_data_uri
from honua_sdk import HonuaClient, HonuaError, HonuaHttpError
from honua_sdk._feature_crs import collection_in_data_uri
from honua_sdk._geoprocessing_lifecycle import decode_json_payload
from honua_sdk._oauth_common import decode_json_response, raise_for_oauth_error
from honua_sdk._redaction import redact_document
from honua_sdk._retry_core import extract_geoservices_error
from honua_sdk.agent_tools._mcp_codec import _decode_rpc_result
from honua_sdk.gp_diagnostics import GpDiagnosticsContractError
from honua_sdk.protocols._pmtiles_codec import parse_metadata_json
from honua_sdk.protocols._scene_package_parser import _parse_manifest_document
from honua_sdk.realtime._events import parse_stream_frame
from honua_sdk.realtime._sse import _inject_event_metadata

_LEVELS = 200_000
_UNREADABLE = '{"error":' * _LEVELS + "1" + "}" * _LEVELS
_DATA_URI = f"data:application/json,{_UNREADABLE}"
_BASE64_URI = f"data:application/json;base64,{base64.b64encode(_UNREADABLE.encode()).decode()}"


def _answer(status: int = 200, text: str = _UNREADABLE) -> httpx.Response:
    request = httpx.Request("GET", "https://data.example.test/items")
    return httpx.Response(status, text=text, headers={"Content-Type": "application/json"}, request=request)


@pytest.mark.parametrize("levels", [400, 900, _LEVELS])
@pytest.mark.parametrize("status", [400, 500])
def test_a_failure_with_a_deep_body_keeps_its_status(status: int, levels: int) -> None:
    body = '{"a":' * levels + "1" + "}" * levels
    transport = httpx.MockTransport(lambda _: _answer(status, body))
    with HonuaClient("https://data.example.test", transport=transport, max_retries=0) as client:
        with pytest.raises(HonuaHttpError) as caught:
            client.query_features("parcels", 0)

    assert caught.value.status_code == status
    assert len(repr(caught.value)) < 10_000


@pytest.mark.parametrize("client_type", [HonuaClient, HonuaAdminClient])
def test_an_answer_that_is_too_deep_to_read_is_an_error_of_the_sdk(client_type: Any) -> None:
    with client_type("https://data.example.test", transport=httpx.MockTransport(lambda _: _answer())) as client:
        with pytest.raises(HonuaError, match="not JSON"):
            client._request_json("GET", "/rest/services/parcels/FeatureServer/0/query")


@pytest.mark.parametrize(
    ("read", "error"),
    [
        (lambda: decode_json_response(_answer(), "token"), HonuaError),
        (lambda: raise_for_oauth_error(_answer(400)), HonuaError),
        (lambda: decode_json_payload(_UNREADABLE, "result"), HonuaError),
        (lambda: _decode_rpc_result(_answer(), _UNREADABLE, method="tools/list"), HonuaError),
        (lambda: parse_stream_frame(_UNREADABLE, max_message_bytes=10**8), HonuaError),
        (lambda: parse_metadata_json(_UNREADABLE.encode()), HonuaError),
        (lambda: _parse_manifest_document(_UNREADABLE), HonuaError),
        (lambda: _decode_diagnostics_object(_answer()), GpDiagnosticsContractError),
    ],
    ids=["token", "refused sign-in", "process result", "tool call", "event", "tile archive", "scene package", "job"],
)
def test_a_reader_reports_text_that_is_too_deep(read: Callable[[], Any], error: type[Exception]) -> None:
    with pytest.raises(error):
        read()


@pytest.mark.parametrize(
    ("look", "answer"),
    [
        (lambda: extract_geoservices_error(_answer()), None),
        (lambda: collection_in_data_uri(_DATA_URI), None),
        (lambda: _decode_data_uri(_BASE64_URI), None),
        (lambda: _inject_event_metadata(_UNREADABLE, event_type="snapshot", event_id=None), _UNREADABLE),
    ],
    ids=["retry", "features", "process output", "event"],
)
def test_a_look_into_text_that_is_too_deep_finds_nothing(look: Callable[[], Any], answer: Any) -> None:
    assert look() == answer


def test_a_document_too_deep_to_mask_is_not_shown() -> None:
    document: Any = {"password": "secret"}
    for _ in range(5000):
        document = {"a": document}

    assert redact_document({"token": "t", "b": document}).value == "[nested too deeply to show]"
