"""Adversarial & property-style regression tests for honua-sdk edge cases."""

from __future__ import annotations

import asyncio
import math
from typing import Any

import pytest
from honua_sdk import filters
from honua_sdk import geopandas as hgp
from honua_sdk._geoprocessing_chain_run import ChainRunConfig
from honua_sdk._geoprocessing_lifecycle import ArtifactFetchOptions, WaitOptions
from honua_sdk._geoprocessing_results import LayerDestination
from honua_sdk._oauth_common import OAuthError
from honua_sdk._oauth_device import parse_device_authorization
from honua_sdk._oauth_pkce import OAuth2PkceConfig, extract_callback_code
from honua_sdk._page_walk import PageWindow
from honua_sdk.io import _where
from honua_sdk.realtime._client import AsyncFeatureStreamClient
from honua_sdk.realtime._events import FeatureStreamError
from honua_sdk.realtime._models import FeatureStreamConfig, SubscriptionFilter


# --- filters.py ---


def test_to_grpc_filter_extracts_nested_spatial_predicate() -> None:
    expr = (filters.eq("a", 1) & filters.intersects_wkt("POINT(1 2)")) & filters.eq("b", 2)
    where, wkt = filters.to_grpc_filter(expr)
    assert where == "(a = 1 AND b = 2)"
    assert wkt == "POINT(1 2)"


def test_to_grpc_filter_rejects_multiple_spatial_predicates() -> None:
    expr = filters.intersects_wkt("POINT(1 2)") & filters.intersects_wkt("POINT(3 4)")
    with pytest.raises(ValueError, match="multiple spatial"):
        filters.to_grpc_filter(expr)


@pytest.mark.parametrize("bad_wkt", ["POINT( )", "POINT(   )", "POLYGON((0 0, 1 0, 1 1)"])
def test_intersects_wkt_rejects_empty_or_unbalanced_coords(bad_wkt: str) -> None:
    with pytest.raises(ValueError):
        filters.intersects_wkt(bad_wkt)


@pytest.mark.parametrize("bbox", [(True, 0, 2, 3), (0, False, 2, 3), (0, 1, True, 3), (0, 1, 2, False)])
def test_intersects_bbox_rejects_bool_coordinates(bbox: tuple[Any, ...]) -> None:
    with pytest.raises(ValueError, match="finite"):
        filters.intersects_bbox(bbox)  # type: ignore[arg-type]


# --- geopandas.py ---


def test_exact_integers_does_not_coerce_bool_to_int64() -> None:
    pd = pytest.importorskip("pandas")
    big = 2**55 + 1
    frame = pd.DataFrame({"x": [float(big), 1.0]})
    result = hgp._exact_integers(frame, [{"x": big}, {"x": True}])
    assert result["x"].tolist() == [big, True]
    assert result["x"].dtype == object


def test_exact_integers_handles_unrepresentably_large_int() -> None:
    pd = pytest.importorskip("pandas")
    huge = 10**400
    frame = pd.DataFrame({"x": [1.0, 2.0]})
    result = hgp._exact_integers(frame, [{"x": huge}, {"x": 1}])
    assert result["x"].tolist() == [huge, 1]
    assert result["x"].dtype == object


def test_geoservices_multipoint_skips_none_and_nan_points() -> None:
    pytest.importorskip("geopandas")
    assert hgp._geoservices_geometry_to_shapely({"points": [None]}) is None
    assert hgp._geoservices_geometry_to_shapely({"points": [[math.nan, math.nan]]}) is None
    geom = hgp._geoservices_geometry_to_shapely({"points": [[1, 2], None, [math.nan, 4], [5, 6]]})
    assert geom is not None
    assert [(p.x, p.y) for p in geom.geoms] == [(1.0, 2.0), (5.0, 6.0)]


def test_json_safe_value_handles_ndarray() -> None:
    np = pytest.importorskip("numpy")
    assert hgp._json_safe_value(np.array([1, 2, 3])) == [1, 2, 3]


def test_geojson_value_rejects_non_finite_float() -> None:
    pytest.importorskip("geopandas")
    assert hgp._geojson_value(math.nan) is None
    with pytest.raises(ValueError, match="finite"):
        hgp._geojson_value(math.inf)
    with pytest.raises(ValueError, match="finite"):
        hgp._geojson_value(-math.inf)


# --- io/_where.py ---


def test_where_treats_pandas_na_as_sql_null() -> None:
    pd = pytest.importorskip("pandas")
    assert _where.parse_where("x IS NULL")({"x": pd.NA}) is True
    assert _where.parse_where("x IS NOT NULL")({"x": pd.NA}) is False
    assert _where.parse_where("x = 1")({"x": pd.NA}) is None
    assert _where.parse_where("x <> 1")({"x": pd.NA}) is None


# --- _oauth_device.py & _oauth_pkce.py ---


@pytest.mark.parametrize("bad_expires", [1e30, 10**20])
def test_device_authorization_rejects_overflowing_expires_in(bad_expires: float) -> None:
    with pytest.raises(OAuthError):
        parse_device_authorization(
            {
                "device_code": "dev",
                "user_code": "USER",
                "verification_uri": "https://idp.example/device",
                "expires_in": bad_expires,
            }
        )


def test_pkce_rejects_overriding_core_security_params() -> None:
    cfg = OAuth2PkceConfig(
        "https://idp.example/auth",
        "https://idp.example/token",
        "client",
        "https://app.example/cb",
    )
    for key in ("state", "code_challenge", "code_challenge_method", "redirect_uri", "client_id", "response_type"):
        with pytest.raises(ValueError, match="override"):
            cfg.build_authorization_request(extra_params={key: "attacker"})


def test_pkce_callback_rejects_mismatched_state_even_on_error() -> None:
    cfg = OAuth2PkceConfig(
        "https://idp.example/auth",
        "https://idp.example/token",
        "client",
        "https://app.example/cb",
    )
    req = cfg.build_authorization_request()
    with pytest.raises(OAuthError) as exc_info:
        extract_callback_code("https://app.example/cb?error=access_denied&state=WRONG", req)
    assert exc_info.value.error_code == "state_mismatch"


def test_pkce_callback_rejects_duplicate_state_or_code() -> None:
    cfg = OAuth2PkceConfig(
        "https://idp.example/auth",
        "https://idp.example/token",
        "client",
        "https://app.example/cb",
    )
    req = cfg.build_authorization_request()
    with pytest.raises(OAuthError) as exc_state:
        extract_callback_code(f"https://app.example/cb?state={req.state}&state=evil&code=abc", req)
    assert exc_state.value.error_code == "state_mismatch"
    with pytest.raises(OAuthError) as exc_code:
        extract_callback_code(f"https://app.example/cb?state={req.state}&code=abc&code=evil", req)
    assert exc_code.value.error_code == "invalid_callback"


# --- _geoprocessing_chain_run.py / lifecycle / results ---


@pytest.mark.parametrize("bad_timeout", [math.nan, math.inf, -math.inf, -1.0, 0.0, True])
def test_chain_run_config_rejects_invalid_timeout(bad_timeout: Any) -> None:
    with pytest.raises(ValueError, match="timeout"):
        ChainRunConfig.from_options({"timeout": bad_timeout})


@pytest.mark.parametrize("bad_poll", [-1.0, math.nan, math.inf, True])
def test_wait_options_rejects_invalid_poll_interval(bad_poll: Any) -> None:
    with pytest.raises(ValueError, match="poll_interval"):
        WaitOptions(poll_interval=bad_poll)


@pytest.mark.parametrize("bad_timeout", [-1.0, math.nan, math.inf, True])
def test_wait_options_rejects_invalid_timeout(bad_timeout: Any) -> None:
    with pytest.raises(ValueError, match="timeout"):
        WaitOptions(timeout=bad_timeout)


def test_artifact_fetch_options_rejects_float_max_bytes() -> None:
    with pytest.raises(ValueError, match="max_bytes"):
        ArtifactFetchOptions(max_bytes=1.5)  # type: ignore[arg-type]


def test_layer_destination_rejects_invalid_key_fields() -> None:
    with pytest.raises(ValueError, match="key_fields"):
        LayerDestination("tbl", 4326, load_mode="upsert", key_fields=("a,b",))
    with pytest.raises(ValueError, match="key_fields"):
        LayerDestination("tbl", 4326, load_mode="upsert", key_fields=("bad field",))


# --- _page_walk.py ---


@pytest.mark.parametrize(
    "kwargs",
    [
        {"page_size": True},
        {"page_size": 1.5},
        {"page_size": 10, "limit": True},
        {"page_size": 10, "start_offset": -1},
        {"page_size": 10, "start_offset": True},
    ],
)
def test_page_window_rejects_bool_float_and_negative_offset(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        PageWindow(**kwargs)


# --- realtime/_client.py ---


class _FailingReplaySocket:
    def __init__(self) -> None:
        self.closed = False

    async def send(self, data: str) -> None:
        raise FeatureStreamError("control-frame-too-large", "too big")

    async def recv(self) -> str:
        await asyncio.sleep(0)
        return "{}"

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = True


def test_realtime_closes_websocket_if_replay_fails() -> None:
    socket = _FailingReplaySocket()

    async def factory(_req: Any) -> _FailingReplaySocket:
        return socket

    async def run() -> None:
        client = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="wss://example.com",
                transport="websocket",
                connection_factory=factory,
            )
        )
        client._dynamic_subscriptions["sub1"] = SubscriptionFilter(layer_ids=(1,))
        with pytest.raises(FeatureStreamError, match="control-frame-too-large"):
            await client.connect()
        assert socket.closed is True
        assert client._connection is None

    asyncio.run(run())


def test_replace_plain_number_cursors_ignores_unicode_digits() -> None:
    client = AsyncFeatureStreamClient(FeatureStreamConfig(base_url="wss://example.com"))
    client._last_resume_cursor = "²"
    client._replace_plain_number_cursors("999")
    assert client._last_resume_cursor == "²"
    client._last_resume_cursor = "42"
    client._replace_plain_number_cursors("999")
    assert client._last_resume_cursor == "999"
