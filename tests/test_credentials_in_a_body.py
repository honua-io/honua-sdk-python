"""A body with a credential needs HTTPS, and one that only looks as if it held one does not."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient

_PLAIN = "http://data.example.test"
_ATTRIBUTES = {"token_no": "A1", "auth_officer": "Smith", "scan": "https://files.example.test/a?token=x"}


@pytest.mark.parametrize(
    "body",
    [
        {"json_body": {"steps": [{"login": {"password": "secret"}}]}},
        {"content": b' {"clientSecrets": ["secret"]}'},
        {"json_body": {"sources": ["https://user:secret@files.example.test/a.zip"]}},
        {"json_body": {"url": "https://files.example.test/a.zip?X-Amz-Signature=secret"}},
    ],
    ids=["JSON", "text", "password in an address", "signed address"],
)
def test_a_credential_in_a_body_needs_https(body: dict[str, Any]) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={}))

    with pytest.raises(ValueError, match="plain HTTP"):
        HonuaClient(_PLAIN, transport=transport)._request("POST", "/items", **body)
    opted_in = HonuaClient(_PLAIN, transport=transport, allow_insecure_http=True)
    assert opted_in._request("POST", "/items", **body).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"json_body": {"secretReference": "env:GIS_PASSWORD", "credentialMode": "stored", "password": None}},
        {"json_body": {"type": "Feature", "properties": {"password": "rosebud"}, "geometry": None}},
        {"json_body": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"token": "bus"}}]}},
        {"json_body": {"collections": ["roads"], "token": "the next page"}},
        {"json_body": {"url": "https://files.example.test/a.zip?version=2", "broken": "http://[x"}},
        {"content": b"password: not JSON"},
        {"content": b"{password"},
        {"content": b"[" * 200_000},
    ],
    ids=[
        "reference to a secret",
        "feature",
        "features",
        "position in a list",
        "address",
        "text",
        "broken JSON",
        "deep JSON",
    ],
)
def test_a_body_without_a_credential_goes_over_plain_http(body: dict[str, Any]) -> None:
    client = HonuaClient(_PLAIN, transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})))

    assert client._request("POST", "/items", **body).status_code == 200


@pytest.mark.parametrize(
    "write",
    [
        lambda client: client.ogc_features().create_item("1", {"geometry": None, "properties": _ATTRIBUTES}),
        lambda client: client.ogc_features().patch_item("1", "2", {"properties": _ATTRIBUTES}),
        lambda client: client.odata().create_entity({"LayerId": 1, **_ATTRIBUTES}, layer_id=1),
        lambda client: client.odata().patch_entity(1, 2, _ATTRIBUTES),
        lambda client: client.odata().patch_entity(1, 2, {"Attributes": _ATTRIBUTES}),
        lambda client: client.apply_edits("parcels", 0, adds=[{"attributes": _ATTRIBUTES}]),
    ],
    ids=["new item", "changed item", "new entity", "changed entity", "changed attributes", "edits"],
)
def test_the_attributes_of_a_feature_are_no_credentials(write: Callable[[HonuaClient], Any]) -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"addResults": [{"objectId": 1, "success": True}], "id": "2", "ObjectId": 2})

    with HonuaClient(_PLAIN, transport=httpx.MockTransport(answer)) as client:
        write(client)
    assert b"token_no" in sent[0].content


@pytest.mark.parametrize("base", ["/odata/", "/rest/services/parcels/FeatureServer/"])
def test_the_base_address_does_not_turn_a_body_into_feature_data(base: str) -> None:
    client = HonuaClient(_PLAIN + base, transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})))

    with pytest.raises(ValueError, match="plain HTTP"):
        client._request("POST", "/items", json_body={"password": "secret"})


def test_a_password_in_a_body_goes_to_a_loopback_address() -> None:
    client = HonuaClient("http://127.0.0.1:8080", transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})))

    assert client._request("POST", "/items", json_body={"password": "secret"}).status_code == 200


@pytest.mark.parametrize("name", ["token", "$skiptoken"])
def test_a_position_in_a_list_is_no_credential(name: str) -> None:
    client = HonuaClient(_PLAIN, transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})))

    assert client._request("GET", "/stac/search", params={name: "page-2"}).status_code == 200
