"""Regression tests for plain-HTTP body checks and SDK argument errors (#701)."""

from __future__ import annotations

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_sdk import HonuaInvalidArgumentError
from honua_sdk._body_credentials import body_holds_credential
from honua_sdk._http import normalize_base_url
from honua_sdk.models import Pagination, Query


@pytest.mark.parametrize(
    "body",
    [
        {"password": 123456},
        {"pin_password": 42},
        {"headers": [{"name": "Authorization", "value": "Bearer secret-tok"}]},
        {"headers": [{"key": "X-API-Key", "value": "secret-key"}]},
        {"headers": [["X-API-Key", "secret-key"]]},
        {"headers": [{"name": "X-Custom-Secret", "value": 9876}]},
    ],
)
def test_body_holds_credential_detects_numeric_passwords_and_header_lists(body: dict[str, object]) -> None:
    assert body_holds_credential({"json": body}, "/api/v1/admin/connections") is True


def test_body_holds_credential_ignores_empty_or_non_credential_header_lists() -> None:
    assert body_holds_credential({"json": {"password": False}}, "/api/v1/admin/connections") is False
    assert (
        body_holds_credential(
            {"json": {"headers": [{"name": "Accept", "value": "application/json"}]}},
            "/api/v1/admin/connections",
        )
        is False
    )


def test_base_url_with_trailing_newline_raises_invalid_argument_error() -> None:
    with pytest.raises(HonuaInvalidArgumentError):
        normalize_base_url("https://honua.example\n")
    with pytest.raises(HonuaInvalidArgumentError):
        normalize_base_url("https://honua.example\r\n")


@pytest.mark.parametrize("bad_limit", ["ten", "1.5", 1.5, True])
def test_pagination_non_numeric_limit_raises_invalid_argument_error(bad_limit: object) -> None:
    with pytest.raises(HonuaInvalidArgumentError):
        Pagination.from_dict({"limit": bad_limit})


@pytest.mark.parametrize("bad_extra", [["a", "b"], "not-a-mapping", 123])
def test_query_non_mapping_extra_params_raises_invalid_argument_error(bad_extra: object) -> None:
    with pytest.raises(HonuaInvalidArgumentError):
        Query(extra_params=bad_extra)  # type: ignore[arg-type]


def test_admin_client_rejects_text_max_retries() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={}))
    with pytest.raises(HonuaInvalidArgumentError):
        HonuaAdminClient("https://honua.example", max_retries="3", transport=transport)  # type: ignore[arg-type]
    with pytest.raises(HonuaInvalidArgumentError):
        AsyncHonuaAdminClient("https://honua.example", max_retries="3", transport=transport)  # type: ignore[arg-type]
    with HonuaAdminClient("https://honua.example", transport=transport) as client:
        with pytest.raises(HonuaInvalidArgumentError):
            client.with_options(max_retries="2")  # type: ignore[arg-type]
