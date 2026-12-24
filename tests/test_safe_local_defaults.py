"""What the SDK keeps on this computer stays private, and data from a server is only read as what it should be."""

from __future__ import annotations

import inspect
import os
import stat
import sys
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import raster
from honua_sdk._cog_codecs import TileDecodeSpec, _decode_via_rasterio
from honua_sdk._cog_models import CogMetadata
from honua_sdk._notebook import explore_geodataframe
from honua_sdk.auth import (
    AsyncClientCredentialsAuthProvider,
    AsyncOAuth2PkceAuthProvider,
    AsyncRefreshableBearerTokenProvider,
    BearerToken,
    ClientCredentialsAuthProvider,
    ClientCredentialsConfig,
    InMemoryTokenStore,
    OAuth2PkceAuthProvider,
    OAuth2PkceConfig,
    OAuthError,
    OidcDiscovery,
    RefreshableBearerTokenProvider,
    StateCheck,
)
from honua_sdk.errors import HonuaError
from honua_sdk.protocols.replica_sync import LocalReplicaState, LocalReplicaStore

pytestmark = pytest.mark.anyio

_ISSUER = "https://login.example.com"
_VRT = b'<VRTDataset rasterXSize="1" rasterYSize="1"></VRTDataset>'


async def _result(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


@pytest.fixture
def opened_with(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """Replace the raster library, and return the driver of every file that is opened."""
    drivers: list[str | None] = []

    class _MemoryFile:
        def __init__(self, data: bytes) -> None:
            self.data = data

        def open(self, driver: str | None = None) -> Any:
            drivers.append(driver)
            raise OSError("opened")

        def __enter__(self) -> _MemoryFile:
            return self

        def __exit__(self, *_: object) -> None:
            return None

    library = types.SimpleNamespace(io=types.SimpleNamespace(MemoryFile=_MemoryFile))
    monkeypatch.setattr(raster, "rasterio", library, raising=False)
    monkeypatch.setattr(raster, "rioxarray", library, raising=False)
    monkeypatch.setattr(raster, "_HAS_DEPS", True)
    monkeypatch.setitem(sys.modules, "rasterio", types.ModuleType("rasterio"))
    monkeypatch.setitem(sys.modules, "rasterio.io", library.io)
    return drivers


@pytest.mark.parametrize("read", [raster.open_geotiff, raster.geotiff_to_xarray])
@pytest.mark.parametrize("data", [_VRT, b"\x89PNG\r\n\x1a\n", b"II", b""])
def test_raster_data_in_another_format_is_refused(
    opened_with: list[str | None], read: Callable[[bytes], Any], data: bytes
) -> None:
    with pytest.raises(HonuaError, match="not a GeoTIFF"):
        read(data)

    assert opened_with == []


@pytest.mark.parametrize("read", [raster.open_geotiff, raster.geotiff_to_xarray])
@pytest.mark.parametrize("signature", [b"II*\0", b"MM\0*", b"II+\0", b"MM\0+"])
def test_a_geotiff_is_opened_as_nothing_else(
    opened_with: list[str | None], read: Callable[[bytes], Any], signature: bytes
) -> None:
    with pytest.raises(OSError, match="opened"):
        read(signature + _VRT)

    assert opened_with == ["GTiff"]


def test_a_tile_of_a_cloud_geotiff_is_opened_as_nothing_else(opened_with: list[str | None]) -> None:
    metadata = CogMetadata(1, 1, 1, 1, 1, 8, 1, "U8", "ZSTD", 1, 1, 1, None, None, None, None, ())
    spec = TileDecodeSpec(metadata=metadata, tile_width=1, tile_height=1, expected_bytes=1)

    with pytest.raises(HonuaError):
        _decode_via_rasterio(_VRT, "ZSTD", spec)

    assert opened_with == ["GTiff"]


def _failing_provider(kind: str, client: Any, store: InMemoryTokenStore) -> Any:
    def refuse(token: BearerToken) -> None:
        raise OAuthError("temporarily_unavailable")

    async def refuse_async(token: BearerToken) -> None:
        refuse(token)

    is_async = isinstance(client, httpx.AsyncClient)
    if kind == "refreshable":
        if is_async:
            return AsyncRefreshableBearerTokenProvider(lambda: _result("new"), token_store=store, revoke=refuse_async)
        return RefreshableBearerTokenProvider(lambda: "new", token_store=store, revoke=refuse)
    endpoints = {"token_endpoint": f"{_ISSUER}/token", "revocation_endpoint": f"{_ISSUER}/revoke"}
    if kind == "client credentials":
        config = ClientCredentialsConfig(client_id="app", client_secret="s", **endpoints)
        provider = AsyncClientCredentialsAuthProvider if is_async else ClientCredentialsAuthProvider
        return provider(config, token_store=store, client=client)
    return _pkce_provider(client, store, initial_refresh_token="r-1")


def _pkce_provider(client: Any, store: InMemoryTokenStore | None = None, **options: Any) -> Any:
    config = OAuth2PkceConfig(
        client_id="app",
        authorization_endpoint=f"{_ISSUER}/authorize",
        token_endpoint=f"{_ISSUER}/token",
        revocation_endpoint=f"{_ISSUER}/revoke",
        redirect_uri="http://127.0.0.1:8765/callback",
        **options,
    )
    provider = AsyncOAuth2PkceAuthProvider if isinstance(client, httpx.AsyncClient) else OAuth2PkceAuthProvider
    return provider(config, token_store=store, client=client)


@pytest.mark.parametrize("client_type", [httpx.Client, httpx.AsyncClient])
@pytest.mark.parametrize("kind", ["refreshable", "client credentials", "sign-in"])
async def test_signing_out_clears_the_tokens_when_the_revocation_fails(client_type: Any, kind: str) -> None:
    client = client_type(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    store = InMemoryTokenStore()
    store.set(BearerToken("old", refresh_token="r-2"))
    provider = _failing_provider(kind, client, store)

    with pytest.raises(OAuthError):
        await _result(provider.revoke())

    assert store.get() is None
    if kind == "sign-in":
        with pytest.raises(OAuthError, match="interaction_required"):
            await _result(provider.get_token())


@pytest.mark.parametrize("client_type", [httpx.Client, httpx.AsyncClient])
async def test_a_code_without_its_state_is_not_exchanged(client_type: Any) -> None:
    requests: list[httpx.Request] = []

    def issue(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"access_token": "new", "expires_in": 60})

    provider = _pkce_provider(client_type(transport=httpx.MockTransport(issue)))
    pending = provider.build_authorization_request()

    with pytest.raises(OAuthError, match="missing_state"):
        await _result(provider.exchange_code("code", pending))
    for wrong in ("", "wrong", "kānāwai"):
        with pytest.raises(OAuthError, match="state_mismatch"):
            await _result(provider.exchange_code("code", pending, received_state=wrong))
    with pytest.raises(OAuthError, match="state_mismatch"):
        await _result(provider.exchange_callback_url("http://127.0.0.1:8765/callback?code=c&state=k%C4%81", pending))
    assert requests == []

    for checked in (pending.state, StateCheck.DONE_BY_CALLER):
        assert (await _result(provider.exchange_code("code", pending, received_state=checked))).access_token == "new"


@pytest.mark.skipif(os.name == "nt", reason="Windows files take the permissions of their folder")
def test_offline_files_are_readable_only_by_the_user_who_creates_them(tmp_path: Path) -> None:
    state = LocalReplicaState("r", "s", "n", "perLayer", server_gen=1)
    with LocalReplicaStore(tmp_path / "field.sqlite") as store:
        store.save_replica(state)
        modes = {path.name: stat.S_IMODE(path.stat().st_mode) for path in tmp_path.iterdir()}

    assert modes == dict.fromkeys(("field.sqlite", "field.sqlite-wal", "field.sqlite-shm"), 0o600)
    with LocalReplicaStore(tmp_path / "field.sqlite") as store:
        assert store.get_replica("r") is not None


@pytest.mark.skipif(os.name == "nt", reason="Windows files take the permissions of their folder")
def test_an_offline_file_behind_a_link_is_private_too(tmp_path: Path) -> None:
    (tmp_path / "link.sqlite").symlink_to(tmp_path / "field.sqlite")
    with LocalReplicaStore(tmp_path / "link.sqlite"):
        assert stat.S_IMODE((tmp_path / "field.sqlite").stat().st_mode) == 0o600


def test_the_guide_says_that_offline_files_are_not_encrypted() -> None:
    guide = (Path(__file__).parents[1] / "docs" / "offline-replica-sync.md").read_text(encoding="utf-8")

    assert "is not encrypted" in " ".join(guide.split())


@pytest.mark.parametrize("renderer", ["auto", "lonboard"])
def test_the_tooltip_of_a_map_preview_shows_attributes_as_text(monkeypatch: pytest.MonkeyPatch, renderer: str) -> None:
    geopandas = pytest.importorskip("geopandas")
    markup, text = "<img src=x>", "&lt;img src=x&gt;"
    frame = geopandas.GeoDataFrame({"name": [markup]}, geometry=geopandas.points_from_xy([0], [0]))
    monkeypatch.setitem(sys.modules, "lonboard", types.SimpleNamespace(viz=lambda shown, **options: (shown, options)))

    for map_kwargs, expected in (({"show_tooltip": True}, text), ({}, markup)):
        shown, options = explore_geodataframe(frame, renderer=renderer, viz_kwargs={"map_kwargs": map_kwargs})
        assert (shown["name"].tolist(), options) == ([expected], {"map_kwargs": map_kwargs})


@pytest.mark.parametrize("levels", [1, 2])
def test_a_map_preview_shows_a_named_index_as_text(monkeypatch: pytest.MonkeyPatch, levels: int) -> None:
    geopandas = pytest.importorskip("geopandas")
    pandas = pytest.importorskip("pandas")
    markup, text = "<img src=x>", "&lt;img src=x&gt;"
    index = pandas.MultiIndex.from_arrays([[markup, "b"], [1, 2]][:levels], names=[markup, "number"][:levels])
    frame = geopandas.GeoDataFrame({"a": [1, 2]}, geometry=geopandas.points_from_xy([0, 1], [0, 1]))
    frame.index = index if levels > 1 else index.get_level_values(0)
    monkeypatch.setattr(geopandas.GeoDataFrame, "explore", lambda self, **options: self)

    shown = explore_geodataframe(frame, renderer="geopandas")

    assert (shown.index.names[0], frame.index.names[0]) == (text, markup)
    assert shown.index.get_level_values(0).tolist() == [text, "b"]
    assert shown.index.get_level_values(levels - 1).tolist() == ([1, 2] if levels > 1 else [text, "b"])


def test_a_map_preview_shows_attributes_as_text(monkeypatch: pytest.MonkeyPatch) -> None:
    geopandas = pytest.importorskip("geopandas")
    pandas = pytest.importorskip("pandas")
    markup, text = "<img src=x>", "&lt;img src=x&gt;"
    frame = geopandas.GeoDataFrame(
        {
            "name": [markup, "b"],
            "tags": [[markup, 1], {"a": markup}],
            "kind": pandas.Categorical([markup, "b"]),
            "area": [1.5, 2.5],
            markup: ["a", "b"],
            "self": [markup, "b"],
            7: [markup, "b"],
        },
        geometry=geopandas.points_from_xy([0, 1], [0, 1]),
        crs="EPSG:4326",
    )
    monkeypatch.setattr(geopandas.GeoDataFrame, "explore", lambda self, **options: (self, options))

    shown, options = explore_geodataframe(
        frame,
        renderer="geopandas",
        viz_kwargs={"column": frame["name"], "categories": frame["name"].to_numpy()[:1], "tooltip": ["area", markup], "popup": True, "tiles": markup},
    )

    assert shown["name"].tolist() == [text, "b"]
    assert shown["tags"].tolist() == [[text, 1], {"a": text}]
    assert shown["kind"].tolist() == [text, "b"]
    assert shown["area"].tolist() == [1.5, 2.5]
    assert shown[text].tolist() == ["a", "b"]
    assert shown["self"].tolist() == shown[7].tolist() == [text, "b"]
    assert shown.geometry.equals(frame.geometry)
    assert [list(options.pop("column")), list(options.pop("categories"))] == [[text, "b"], [text]]
    assert options == {"tooltip": ["area", text], "popup": True, "tiles": markup}
    assert frame["name"].tolist() == [markup, "b"]


@pytest.mark.anyio
@pytest.mark.parametrize("client_type", [httpx.Client, httpx.AsyncClient])
async def test_discovery_of_an_issuer_follows_no_redirect(client_type: Any) -> None:
    hosts: list[str] = []

    def server(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(302, headers={"Location": f"https://other.example.test{request.url.path}"})

    client = client_type(transport=httpx.MockTransport(server), follow_redirects=True, headers={"X-API-Key": "key"})
    discover: Any = OidcDiscovery.discover if client_type is httpx.Client else OidcDiscovery.discover_async

    with pytest.raises(OAuthError):
        outcome = discover("https://login.example.test", client=client)
        await outcome if inspect.isawaitable(outcome) else outcome

    assert hosts == ["login.example.test"]
