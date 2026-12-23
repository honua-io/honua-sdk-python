"""One table of credential shapes, passed through every place text can leave the packages."""

from __future__ import annotations

import ast
import json
from collections.abc import Callable
from itertools import product
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient, _redaction
from honua_sdk._http import to_http_error, to_transport_error
from honua_sdk._redaction import (
    REDACTED,
    is_credential_name,
    redact_audit_text,
    redact_document,
    redact_headers,
    redact_text,
    redact_url,
)
from honua_sdk.agent_tools import HonuaAgentToolkit, sanitize_data
from honua_sdk.agent_tools._serialization import serialize_error
from honua_sdk.diagnostics import sanitize_headers
from honua_sdk.errors import HonuaGrpcError, HonuaTransportError
from honua_sdk.gp_diagnostics import diagnostics_failure
from honua_sdk.protocols._scene_contracts import _sanitize_discovery_value
from honua_sdk.protocols._scene_transport import _sanitize_http_error, _sanitize_transport_error

_REPOSITORY = Path(__file__).resolve().parents[1]
_SECRET = "s3cr3t-Value9"
_REQUEST = httpx.Request("GET", "https://gis.example.com/rest/services")

_CREDENTIAL_SHAPES = {
    shape: (row["text"], row["masked"])
    for shape, row in json.loads((_REPOSITORY / "tests/fixtures/credential-shapes.json").read_text("utf-8")).items()
}


def _http_error_message(text: str) -> str:
    return to_http_error(httpx.Response(400, json={"message": text})).message


def _http_error_body(text: str) -> str:
    return to_http_error(httpx.Response(400, json={"message": "no", "items": [text]})).body["items"][0]


def _http_field_error(text: str) -> str:
    error = to_http_error(httpx.Response(400, json={"errors": [{"message": text}]}))
    return error.receipt.field_errors[0].message or ""


def _transport_error(text: str) -> str:
    return str(to_transport_error(httpx.ConnectError(text, request=_REQUEST))).removeprefix("Transport error: ")


def _grpc_error(text: str) -> str:
    return HonuaGrpcError(3, text).message


def _scene_http_error(text: str) -> str:
    return _sanitize_http_error(httpx.Response(400, json={"message": text}), "scene-credential", ()).message


def _scene_transport_error(text: str) -> str:
    error = _sanitize_transport_error(httpx.ConnectError(text, request=_REQUEST), "scene-credential")
    return str(error).removeprefix("Transport error: ")


def _job_diagnostics_failure(text: str) -> str:
    return diagnostics_failure(HonuaTransportError(text), stream_started=False)[1].removeprefix("error: ").rstrip("\n")


def _agent_error(text: str) -> str:
    return serialize_error(ValueError(text)).message


def _agent_data(text: str) -> str:
    return sanitize_data({"note": text})["note"]


def _agent_result(text: str) -> str:
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, json={"services": [{"description": text}]}))
    with HonuaClient("https://gis.example.com", transport=transport) as client:
        result = HonuaAgentToolkit(client).invoke("honua_list_services")
    assert result.metadata["redacted_fields"] == ["services[].description"]
    return result.data["services"][0]["description"]


_EXITS: list[Callable[[str], str]] = [
    redact_text,
    _http_error_message,
    _http_error_body,
    _http_field_error,
    _transport_error,
    _grpc_error,
    _scene_http_error,
    _scene_transport_error,
    _job_diagnostics_failure,
    _agent_error,
    _agent_data,
    _agent_result,
]


@pytest.mark.parametrize("shape", _CREDENTIAL_SHAPES)
@pytest.mark.parametrize("leave", _EXITS, ids=lambda leave: leave.__name__.lstrip("_"))
def test_every_exit_masks_every_credential_shape_the_same_way(leave: Callable[[str], str], shape: str) -> None:
    text, masked = _CREDENTIAL_SHAPES[shape]
    assert leave(text) == masked


@pytest.mark.parametrize("shape", _CREDENTIAL_SHAPES)
def test_diagnostic_bundle_leaves_out_headers_with_a_credential(shape: str) -> None:
    text, _ = _CREDENTIAL_SHAPES[shape]
    assert sanitize_headers({"Content-Type": text}) == []


@pytest.mark.parametrize("shape", _CREDENTIAL_SHAPES)
def test_masking_twice_changes_nothing(shape: str) -> None:
    _, masked = _CREDENTIAL_SHAPES[shape]
    assert redact_text(masked) == masked


_NAMES_BEFORE_A_VALUE = ("password", "?token", "#Authorization", "Cookie", "Authorization: Bearer", "/srv/a.shp?api_key")
_SEPARATORS = ("=", ": ", ':"', "='", '=\\"')
_VALUE_PARTS = (_SECRET, REDACTED, "&", "'", '"', "`", ";", ")", "]", "\\", " ", "\n", ">", "/", "AKIA0123456789ABCDEF")


@pytest.mark.parametrize("mask", [redact_text, redact_url, redact_audit_text])
def test_masking_any_masked_value_changes_nothing(mask: Callable[[str], str]) -> None:
    values = ["".join(parts) for length in (1, 2, 3) for parts in product(_VALUE_PARTS, repeat=length)]
    texts = map("".join, product(_NAMES_BEFORE_A_VALUE, _SEPARATORS, values))
    changed = {text: masked for text in texts if mask(masked := mask(text)) != masked}
    assert dict(list(changed.items())[:10]) == {}


@pytest.mark.parametrize("value", [f"key-{REDACTED}", f"{REDACTED}{REDACTED}", f"\\{REDACTED}"])
def test_a_marker_inside_a_value_keeps_its_own_bracket(value: str) -> None:
    assert redact_text(f"[api_key: {value}]") == f"[api_key: {REDACTED}]"


@pytest.mark.parametrize("secret", ["[REDACTED", "REDACTED", "RED", REDACTED, "]"])
def test_a_credential_that_resembles_the_marker_leaves_the_marker_whole(secret: str) -> None:
    masked = redact_text(f"rejected {secret}", [secret])
    assert masked == f"rejected {REDACTED}"
    assert redact_text(masked, [secret]) == masked


@pytest.mark.parametrize("secret", [f"top{REDACTED}secret", f"{REDACTED}{REDACTED}"])
def test_a_credential_that_contains_the_marker_is_masked(secret: str) -> None:
    assert redact_text(f"rejected {secret}", [secret]) == f"rejected {REDACTED}"


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("Authorization: " + "a " * 5000, f"Authorization: {REDACTED} "),
        ("Cookie: " + "token=password: 'password: '" * 5000, REDACTED),
    ],
)
def test_masking_long_text_takes_a_bounded_number_of_passes(
    text: str, masked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    passes: list[int] = []
    mask_once = _redaction._mask_text_once
    monkeypatch.setattr(_redaction, "_mask_text_once", lambda current: passes.append(1) or mask_once(current))
    assert redact_text(text) == masked
    assert len(passes) <= _redaction._MAX_PASSES


def test_a_second_authorization_on_the_line_is_masked() -> None:
    text = f"Authorization: Bearer {_SECRET} then Authorization: Bearer {_SECRET}"
    assert redact_text(text) == f"Authorization: Bearer {REDACTED} then Authorization: Bearer {REDACTED}"


def test_error_url_and_headers_mask_credentials() -> None:
    request = httpx.Request("GET", f"https://s3.example/a.tif?sig={_SECRET}&f=json")
    error = to_transport_error(httpx.ConnectError("refused", request=request))
    assert error.url == f"https://s3.example/a.tif?sig={REDACTED}&f=json"  # type: ignore[attr-defined]

    response = httpx.Response(
        403,
        headers={
            "Location": f"https://s3.example/a.tif?sig={_SECRET}",
            "X-Session-Token": _SECRET,
            "WWW-Authenticate": 'Bearer realm="honua", error="invalid_token"',
        },
    )
    headers = to_http_error(response).headers
    assert _SECRET not in json.dumps(dict(headers))
    assert "x-session-token" not in headers
    assert headers["www-authenticate"] == 'Bearer realm="honua", error="invalid_token"'


@pytest.mark.parametrize(
    "name",
    ["token", "API_KEY", "apikey", "dbPassword", "X-Honua-Token", "Set-Cookie", "clientSecret", "auth", "aws_secret_access_key", "basic_auth", "token_value", "private_key_pem", "pageTokenSecret", "oauthClient", "userpassword", "client_secret_arn", "tokens_2", "authen_key", "authorized_keys", "authschemes_value", "authheader", "proxy_auth_header"],
)
def test_credential_names(name: str) -> None:
    assert is_credential_name(name)


_CREDENTIAL_TERMS = (
    "token",
    "secret",
    "password",
    "passwd",
    "passphrase",
    "credential",
    "cookie",
    "bearer",
    "dsn",
    "auth",
    "authorization",
    "proxy authorization",
    "api key",
    "private key",
    "connection string",
    "connection uri",
    "auth token",
    "auth header",
    "auth secret",
    "auth key",
    "auth password",
    "auth credential",
    "access token",
    "refresh token",
    "id token",
    "client secret",
    "set cookie",
    "x api key",
    "x honua token",
)
_NAME_AFFIXES = (
    "{}",
    "x {}",
    "db {}",
    "{} value",
    "{} pem",
    "{} header value",
    "{} value text",
    "{} id text",
    "{} type",
    "{} name",
    "{} url",
    "my {} raw value 2",
)
_NAME_STYLES: dict[str, Callable[[list[str]], str]] = {
    "snake": "_".join,
    "kebab": "-".join,
    "spaced": " ".join,
    "dotted": ".".join,
    "upper": lambda words: "_".join(words).upper(),
    "camel": lambda words: words[0] + "".join(word.capitalize() for word in words[1:]),
    "pascal": lambda words: "".join(word.capitalize() for word in words),
    "joined": "".join,
}


def _denotes_no_credential(term: str, affix: str, style: str) -> bool:
    describes_how_to_sign_in = term == "auth" and affix == "{} type"
    reads_like_letters_inside_a_word = term == "dsn" and style == "joined" and affix.startswith("my")
    return describes_how_to_sign_in or reads_like_letters_inside_a_word


@pytest.mark.parametrize("style", _NAME_STYLES)
@pytest.mark.parametrize("term", _CREDENTIAL_TERMS)
def test_every_compound_of_a_credential_term_is_a_credential_name(term: str, style: str) -> None:
    names = [
        _NAME_STYLES[style](affix.format(term).split())
        for affix in _NAME_AFFIXES
        if not _denotes_no_credential(term, affix, style)
    ]
    assert [name for name in names if not is_credential_name(name)] == []


@pytest.mark.parametrize("style", _NAME_STYLES)
@pytest.mark.parametrize("term", [term for term in _CREDENTIAL_TERMS if term not in {"token", "dsn", "auth"}])
def test_plural_credential_terms_are_credential_names(term: str, style: str) -> None:
    assert is_credential_name(_NAME_STYLES[style](f"{term}s".split()))


@pytest.mark.parametrize("ending", ["header", "key", "secret", "header value", "url"])
@pytest.mark.parametrize(
    "ordinary_name",
    [
        "auth type",
        "auth method",
        "auth mode",
        "auth schemes",
        "authentication",
        "authentication type",
        "next page token",
        "sync token",
        "resume tokens",
        "max tokens",
        "token count",
        "tokens",
    ],
)
def test_an_ordinary_name_stops_being_ordinary_when_it_continues(ordinary_name: str, ending: str) -> None:
    for style in ("snake", "kebab", "camel", "upper"):
        assert not is_credential_name(_NAME_STYLES[style](ordinary_name.split()))
        assert is_credential_name(_NAME_STYLES[style](f"{ordinary_name} {ending}".split()))


def test_names_with_two_qualifiers_are_masked_wherever_a_name_is_checked() -> None:
    name = "authorization_header_value"
    assert redact_document({name: _SECRET}) == ({name: REDACTED}, (name,))
    assert redact_text(f"{name}={_SECRET}") == f"{name}={REDACTED}"
    assert redact_url(f"https://gis.example/x?{name}={_SECRET}") == f"https://gis.example/x?{name}={REDACTED}"
    assert redact_headers({name: _SECRET, "Accept": "a"}) == {"Accept": "a"}


def test_scene_discovery_keeps_flags_about_credentials() -> None:
    assert _sanitize_discovery_value({"requiresAuth": True, "authToken": _SECRET}) == {"requiresAuth": True}


@pytest.mark.parametrize(
    "name",
    ["ROADSNAME", "SECRETARY", "TOKENS", "token_count", "nextPageToken", "sync_tokens", "maxTokens", "author", "authors", "authority", "authentication", "WWW-Authenticate", "auth_schemes", "auth_method", "plateau_thickness", "", "distance"],
)
def test_names_of_ordinary_fields(name: str) -> None:
    assert not is_credential_name(name)


@pytest.mark.parametrize(
    "text",
    [
        "Standard Bearer Way",
        "Basic parcel map for Basic Map Layer",
        "https://gis.example/items?contact=gis@honua.io&token_count=4",
        "Invalid Token.",
        "nextPageToken=abc",
    ],
)
def test_ordinary_text_is_unchanged(text: str) -> None:
    assert redact_text(text) == text


def test_credential_after_an_ordinary_label_is_masked() -> None:
    text = f'error: note="retry: password={_SECRET}" status=5'
    assert redact_text(text) == f'error: note="retry: password={REDACTED}" status=5'


def test_document_reports_the_fields_it_masked() -> None:
    document = {
        "connections": [{"password": _SECRET, "name": "a"}, {"password": _SECRET, "name": "b"}],
        "hasPassword": True,
        "secret": None,
        "link": f"https://gis.example/x?token={_SECRET}",
    }
    masked, fields = redact_document(document)
    assert masked == {
        "connections": [{"password": REDACTED, "name": "a"}, {"password": REDACTED, "name": "b"}],
        "hasPassword": True,
        "secret": None,
        "link": f"https://gis.example/x?token={REDACTED}",
    }
    assert fields == ("connections[].password", "link")


def test_caller_known_credentials_are_masked_in_plain_and_encoded_form() -> None:
    assert redact_text("a k/1 b k%2F1", ["k/1"]) == f"a {REDACTED} b {REDACTED}"


def test_url_values_are_masked_up_to_the_next_parameter() -> None:
    assert redact_url("https://gis.example/x?password=it's (one)&f=json") == f"https://gis.example/x?password={REDACTED}&f=json"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://host/path?auth=hunter2", "https://host/path?auth=[REDACTED]"),
        ("https://host/path?cookie=session123", "https://host/path?cookie=[REDACTED]"),
        ("ftp://user:hunter2@host/path", "ftp://[REDACTED]@host/path"),
        (
            "postgres://user:pass@db.example.com:5432/gis?sslmode=require&password=secret",
            "postgres://[REDACTED]@db.example.com:5432/gis?sslmode=require&password=[REDACTED]",
        ),
        ("https://host/path?f=json", "https://host/path?f=json"),
        ("file:///srv/data/parcels.shp", "file://<local-path>/parcels.shp"),
        ("s3://bucket/key", "s3://bucket/key"),
        ("http://[broken", "http://[broken"),
        ("/srv/data/parcels.gdb/Parcels", "<local-path>/parcels.gdb/Parcels"),
        ("C:\\GIS\\roads.sde", "<local-path>/roads.sde"),
        ("\\\\server\\share\\roads.shp", "<local-path>/roads.shp"),
        ("/", "<local-path>"),
        ("relative/roads.shp", "relative/roads.shp"),
        ("line\n/srv/a", "line\n/srv/a"),
        ("api_key=hunter2", "api_key=[REDACTED]"),
        ("/srv/data/roads?token=hunter2", "<local-path>/roads?token=[REDACTED]"),
        ("my secret", "[REDACTED]"),
        (f"password_is_{_SECRET} {REDACTED}", "[REDACTED]"),
        (f"my_secret_value; token={_SECRET}", "[REDACTED]"),
        (f"password={_SECRET}", "password=[REDACTED]"),
        ("Password1", "[REDACTED]"),
        ("plain text", "plain text"),
    ],
)
def test_audited_text(value: str, expected: str) -> None:
    assert redact_audit_text(value) == expected


def test_credential_patterns_are_defined_in_one_module() -> None:
    definitions: dict[str, list[str]] = {}
    for source in (_REPOSITORY / "packages").glob("*/honua_*/**/*.py"):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if _is_credential_pattern(node):
                definitions.setdefault(source.name, []).append(ast.unparse(node)[:80])
    assert list(definitions) == ["_redaction.py"]


def _is_credential_pattern(node: Any) -> bool:
    if not isinstance(node, ast.Call) or not node.args or ast.unparse(node.func) != "re.compile":
        return False
    pattern = ast.unparse(node.args[0]).lower()
    return any(word in pattern for word in ("bearer", "token", "password", "api_key", "api[-_]", "authorization"))
