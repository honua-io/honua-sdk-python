"""An edit that names no feature changes nothing and never reaches the server."""

from __future__ import annotations

import inspect
from itertools import product
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.models import ApplyEditsResult

pytestmark = pytest.mark.anyio

EMPTY_EDITS: list[dict[str, Any]] = [
    {},
    {"deletes": []},
    {"deletes": ""},
    {"deletes": " , "},
    {"deletes": "\t,\n"},
    {"adds": [], "updates": (), "deletes": ()},
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _refuse(*_: Any, **__: Any) -> Any:
    pytest.fail("an empty edit was sent")


@pytest.fixture(params=product([HonuaClient, AsyncHonuaClient], ["geoservices-feature-service", "grpc"]), ids=str)
def source(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Any:
    client_type, protocol = request.param
    monkeypatch.setattr(client_type, "grpc", _refuse)
    client = client_type("http://example.test", transport=httpx.MockTransport(_refuse))
    return client.layer("parcels", 0, protocol=protocol)


@pytest.mark.parametrize("edits", EMPTY_EDITS, ids=str)
async def test_an_empty_edit_sends_no_request(source: Any, edits: dict[str, Any]) -> None:
    result = source.apply_edits(**edits)
    result = await result if inspect.isawaitable(result) else result
    assert isinstance(result, ApplyEditsResult)
    assert (result.add_results, result.update_results, result.delete_results, result.error) == ((), (), (), None)
