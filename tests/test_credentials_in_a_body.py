"""A body with a credential needs HTTPS, and one that only looks as if it held one does not."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient

_PLAIN = "http://data.example.test"


@pytest.mark.parametrize(
    "body",
    [
        {"json_body": {"steps": [{"login": {"password": "secret"}}]}},
        {"content": b' {"clientSecrets": ["secret"]}'},
    ],
    ids=["JSON", "text"],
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
        {"content": b"password: not JSON"},
        {"content": b"{password"},
        {"content": b"[" * 200_000},
    ],
    ids=["reference to a secret", "feature", "features", "position in a list", "text", "broken JSON", "deep JSON"],
)
def test_a_body_without_a_credential_goes_over_plain_http(body: dict[str, Any]) -> None:
    client = HonuaClient(_PLAIN, transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})))

    assert client._request("POST", "/items", **body).status_code == 200


def test_a_password_in_a_body_goes_to_a_loopback_address() -> None:
    client = HonuaClient("http://127.0.0.1:8080", transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})))

    assert client._request("POST", "/items", json_body={"password": "secret"}).status_code == 200


@pytest.mark.parametrize("name", ["token", "$skiptoken"])
def test_a_position_in_a_list_is_no_credential(name: str) -> None:
    client = HonuaClient(_PLAIN, transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})))

    assert client._request("GET", "/stac/search", params={name: "page-2"}).status_code == 200
