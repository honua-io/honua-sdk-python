"""An offline package holds every tile of its scene, or is not made. Scene requests always have a timeout."""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols import HonuaSceneEndpoint, HonuaSceneError, OpenSceneOptions, SceneAccessFetchOptions
from honua_sdk.protocols.scenes import SceneEndpointFetchOptions

pytestmark = pytest.mark.anyio

HOST = "https://maps.example.test"
BOUNDS = {"minLongitude": -158.0, "minLatitude": 21.0, "maxLongitude": -157.0, "maxLatitude": 22.0}
Responder = Callable[[httpx.Request], httpx.Response]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _tileset(*uris: str, **root: Any) -> bytes:
    children = [{"content": {"uri": uri}} for uri in uris]
    return json.dumps({"asset": {"version": "1.1"}, "root": {"children": children, **root}}).encode()


def _scene(files: dict[str, bytes], seen: list[str], *, bounds: dict[str, float] | None = BOUNDS) -> Responder:
    metadata = {"id": "campus", "name": "Campus", **({} if bounds is None else {"bounds": bounds})}

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii").split("?")[0]
        if path == "/api/scenes/campus":
            return httpx.Response(200, json=metadata)
        seen.append(path.removeprefix("/scenes/campus/"))
        return httpx.Response(200, content=files[seen[-1]]) if seen[-1] in files else httpx.Response(404)

    return answer


async def _with_both_clients(answer: Responder, call: Callable[[Any], Any], **options: Any) -> list[Any]:
    """Return what *call* gives with each client, or the error that it raises."""
    results: list[Any] = []
    async with AsyncHonuaClient(HOST, transport=httpx.MockTransport(answer), **options) as async_client:
        with HonuaClient(HOST, transport=httpx.MockTransport(answer), **options) as client:
            for each in (client, async_client):
                try:
                    result = call(each)
                    results.append(await result if inspect.isawaitable(result) else result)
                except HonuaSceneError as error:
                    results.append(error)
    return results


def _nested_scene(tileset_count: int) -> dict[str, bytes]:
    nested = {f"{number}.json": _tileset(f"{number}.b3dm") for number in range(1, tileset_count)}
    tiles = {f"{number}.b3dm": b"tile" for number in range(1, tileset_count)}
    return {"tileset.json": _tileset(*nested), **nested, **tiles}


async def test_a_package_with_every_tileset_is_complete() -> None:
    files = _nested_scene(64)
    for result in await _with_both_clients(_scene(files, []), lambda c: c.scenes().build_offline_package("campus")):
        assert {asset.key for asset in result.manifest.assets} == {"scene-metadata", "tileset", *files} - {"tileset.json"}
        assert result.manifest.validate(datetime.now(UTC)).is_valid


async def test_a_scene_with_more_tilesets_than_allowed_gives_no_package() -> None:
    answer = _scene(_nested_scene(66), [])
    for error in await _with_both_clients(answer, lambda c: c.scenes().build_offline_package("campus")):
        assert isinstance(error, HonuaSceneError)
        assert "max_tilesets=64" in str(error)
    results = await _with_both_clients(answer, lambda c: c.scenes().build_offline_package("campus", max_tilesets=66))
    assert [len(result.assets) for result in results] == [132, 132]


async def test_the_byte_limit_stops_the_download() -> None:
    seen: list[str] = []
    tiles = {f"{number}.b3dm": b"x" * 1000 for number in range(10)}
    answer = _scene({"tileset.json": _tileset(*tiles), **tiles}, seen)
    for error in await _with_both_clients(
        answer, lambda c: c.scenes().build_offline_package("campus", max_package_bytes=3000)
    ):
        assert isinstance(error, HonuaSceneError)
        assert "max_package_bytes=3000" in str(error)
    assert len(seen) == 8


async def test_a_scene_without_bounds_takes_those_of_its_root_tile() -> None:
    region = [-2.7576, 0.3665, -2.7402, 0.3840, 0.0, 50.0]
    files = {"tileset.json": _tileset(boundingVolume={"region": region})}
    for result in await _with_both_clients(
        _scene(files, [], bounds=None), lambda c: c.scenes().build_offline_package("campus")
    ):
        extent = result.manifest.extent
        assert (extent.min_longitude, extent.max_latitude) == pytest.approx((-157.999, 22.0016), abs=1e-3)
        assert (extent.min_height, extent.max_height) == (0.0, 50.0)
        assert result.manifest.validate(datetime.now(UTC)).is_valid


@pytest.mark.parametrize("volume", [None, {"sphere": [0, 0, 0, 1]}, {"region": [0, 0]}, {"region": ["a"] * 6}])
async def test_a_scene_without_any_extent_gives_no_package(volume: Any) -> None:
    seen: list[str] = []
    files = {"tileset.json": _tileset("0.b3dm", boundingVolume=volume), "0.b3dm": b"tile"}
    for error in await _with_both_clients(
        _scene(files, seen, bounds=None), lambda c: c.scenes().build_offline_package("campus")
    ):
        assert isinstance(error, HonuaSceneError)
        assert "bounds" in str(error)
    assert "0.b3dm" not in seen


@pytest.mark.parametrize("uri", ["my%20tiles/a%20b.b3dm", "my tiles/a b.b3dm"])
async def test_a_name_with_spaces_is_encoded_once(uri: str) -> None:
    seen: list[str] = []
    answer = _scene({"tileset.json": _tileset(uri), "my%20tiles/a%20b.b3dm": b"tile"}, seen)
    results = await _with_both_clients(answer, lambda c: c.scenes().build_offline_package("campus"))
    assert [result.assets[-1].content for result in results] == [b"tile", b"tile"]
    assert [tile.content for tile in await _with_both_clients(answer, lambda c: c.scenes().fetch_tile("campus", uri))]
    assert set(seen) == {"tileset.json", "my%20tiles/a%20b.b3dm"}


async def test_a_percent_sign_in_a_name_stays_one() -> None:
    seen: list[str] = []
    answer = _scene({"50%25.b3dm": b"tile"}, seen)
    await _with_both_clients(answer, lambda c: c.scenes().fetch_tile("campus", "50%25.b3dm"))
    assert seen == ["50%25.b3dm"] * 2


@pytest.mark.parametrize(
    "node",
    [
        {"implicitTiling": {"subdivisionScheme": "QUADTREE"}},
        {"extensions": {"3DTILES_implicit_tiling": {}}},
        {"children": [{"implicitTiling": {}}]},
    ],
)
async def test_implicit_tiling_is_named_as_the_reason(node: dict[str, Any]) -> None:
    files = {"tileset.json": _tileset(**{"content": {"uri": "{level}/{x}/{y}.glb"}, **node})}
    for error in await _with_both_clients(
        _scene(files, []), lambda c: c.scenes().build_offline_package("campus")
    ):
        assert isinstance(error, HonuaSceneError)
        assert "implicit tiling" in str(error)


async def test_a_nested_tileset_that_is_not_json_is_named() -> None:
    files = {"tileset.json": _tileset("sub.json"), "sub.json": b"{ not json"}
    for error in await _with_both_clients(
        _scene(files, []), lambda c: c.scenes().build_offline_package("campus")
    ):
        assert isinstance(error, HonuaSceneError)
        assert "sub.json was malformed" in str(error)


TERRAIN = {"kind": "terrain", "url": f"{HOST}/terrain/layer.json", "format": "quantized-mesh"}
BUILDINGS = {"kind": "3d-tiles", "url": f"{HOST}/tiles/tileset.json", "format": "3d-tiles"}


def _resolving(endpoints: list[dict[str, Any]], timeouts: list[float]) -> Responder:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/resolve"):
            return httpx.Response(200, json={"sceneId": "campus", "endpoints": endpoints})
        timeouts.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, content=_tileset("0.b3dm") if "/tiles/" in request.url.path else b'{"tiles": []}')

    return answer


@pytest.mark.parametrize("endpoints", [[TERRAIN, BUILDINGS], [BUILDINGS, TERRAIN]], ids=["terrain", "buildings"])
async def test_the_tileset_is_read_whatever_the_server_lists_first(endpoints: list[dict[str, Any]]) -> None:
    timeouts: list[float] = []

    def read(client: Any) -> Any:
        opened = client.scenes().open_scene("campus")

        async def read_async() -> Any:
            return await (await opened).fetch_tileset()

        return read_async() if inspect.isawaitable(opened) else opened.fetch_tileset()

    documents = await _with_both_clients(_resolving(endpoints, timeouts), read, timeout=7)
    assert [[content.uri for content in document.contents] for document in documents] == [["0.b3dm"]] * 2
    assert timeouts == [7, 7]


async def test_terrain_is_not_read_as_a_tileset() -> None:
    options = OpenSceneOptions(endpoint_kind="terrain")

    def read(client: Any) -> Any:
        opened = client.scenes().open_scene("campus", options)

        async def read_async() -> Any:
            return await (await opened).fetch_tileset()

        return read_async() if inspect.isawaitable(opened) else opened.fetch_tileset()

    for error in await _with_both_clients(_resolving([TERRAIN, BUILDINGS], []), read):
        assert isinstance(error, HonuaSceneError)
        assert "endpoint_format='3d-tiles'" in str(error)


async def test_a_public_asset_has_the_timeout_of_its_client() -> None:
    timeouts: list[float] = []
    endpoint = HonuaSceneEndpoint(kind="3d-tiles", url=str(BUILDINGS["url"]))
    limited = SceneEndpointFetchOptions(fetch_options=SceneAccessFetchOptions(timeout=2))
    unlimited = SceneEndpointFetchOptions(fetch_options=SceneAccessFetchOptions(timeout=httpx.Timeout(None)))
    for options in (None, limited, unlimited):
        await _with_both_clients(
            _resolving([], timeouts), lambda c, given=options: c.scenes().fetch_endpoint_asset(endpoint, given), timeout=7
        )
    await _with_both_clients(
        _resolving([], timeouts), lambda c: c.with_options(timeout=4).scenes().fetch_endpoint_asset(endpoint)
    )
    assert timeouts == [7, 7, 2, 2, None, None, 4, 4]
