"""How a COG states its coordinate system and stores each level, and what the caller sets for its requests."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from _cog_samples import range_transport

from honua_sdk._cog_georeference import georeference
from honua_sdk import AsyncCogSession, CogSession
from honua_sdk.cog import CogSessionOptions, evaluate_cog_support

numpy = pytest.importorskip("numpy")
rasterio = pytest.importorskip("rasterio")
rasterio_io = pytest.importorskip("rasterio.io")
from_origin = pytest.importorskip("rasterio.transform").from_origin

URL = "https://cdn.example/a.tif"
SIZE = 512
CUSTOM = "+proj=laea +lat_0=40 +lon_0=-120 +x_0=1000 +y_0=2000 +datum=NAD83 +units=m +no_defs"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _pixels(dtype: str) -> Any:
    rows, cols = numpy.mgrid[0:SIZE, 0:SIZE]
    return ((rows * 7 + cols * 13) % 4093).astype(dtype)[None]


def _write(pixels: Any, **options: Any) -> bytes:
    profile = {"crs": "EPSG:32610", "transform": from_origin(500_000, 4_200_000, 10, 10), "blocksize": 128, **options}
    with rasterio_io.MemoryFile() as file:
        with file.open(
            driver="COG", width=SIZE, height=SIZE, count=len(pixels), dtype=pixels.dtype, **profile
        ) as dataset:
            dataset.write(pixels)
        return bytes(file.getbuffer())


def _open(payload: bytes) -> CogSession:
    return CogSession.open(URL, options=CogSessionOptions(transport=range_transport(payload)))


@pytest.mark.parametrize(
    ("crs", "srid"),
    [("EPSG:32610", 32610), ("EPSG:4326", 4326), (CUSTOM, None), ("ESRI:102008", None), (None, None)],
)
def test_a_system_without_a_code_is_not_given_the_code_of_its_base(crs: str | None, srid: int | None) -> None:
    transform = from_origin(-120, 40, 0.001, 0.001) if crs == "EPSG:4326" else from_origin(1000, 2000, 10, 10)
    with _open(_write(_pixels("uint8"), crs=crs, transform=transform)) as session:
        metadata = session.inspect()
        window = session.read_window(metadata.bounds, (8, 8))

    assert metadata.srid == srid
    assert window.crs == (None if srid is None else f"EPSG:{srid}")
    assert "EPSG:None" not in evaluate_cog_support(metadata).reason


@pytest.mark.parametrize("dtype", ["uint16", "float32"])
@pytest.mark.parametrize(
    "storage",
    [
        {"compress": "DEFLATE", "predictor": "NO", "overview_predictor": "YES"},
        {"compress": "NONE", "overview_compress": "DEFLATE", "overview_predictor": "YES"},
        {"compress": "DEFLATE", "predictor": "YES", "overview_compress": "NONE"},
        {"compress": "LZW", "predictor": "YES", "overview_compress": "ZSTD"},
    ],
    ids=lambda storage: "-".join(storage.values()),
)
def test_an_overview_is_decoded_as_it_is_stored(dtype: str, storage: dict[str, str]) -> None:
    payload = _write(_pixels(dtype), overview_resampling="nearest", **storage)
    with rasterio_io.MemoryFile(payload) as file, file.open(overview_level=0) as dataset:
        expected, bounds = dataset.read(), tuple(dataset.bounds)

    with _open(payload) as session:
        window = session.read_window(bounds, (SIZE // 2, SIZE // 2))

    numpy.testing.assert_array_equal(window.to_numpy(), expected)


def _recording(payload: bytes, seen: list[httpx.Request]) -> httpx.MockTransport:
    inner = range_transport(payload)

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return inner.handler(request)

    return httpx.MockTransport(answer)


@pytest.mark.anyio
async def test_headers_and_timeout_count_with_the_client_of_the_caller() -> None:
    seen: list[httpx.Request] = []
    transport = _recording(_write(_pixels("uint8")), seen)
    with httpx.Client(transport=transport, timeout=9) as client:
        for timeout in (3, None):
            options = CogSessionOptions(client=client, headers={"X-Asset": "a", "range": "bytes=0-1"}, timeout=timeout)
            CogSession.open(URL, options=options).inspect()
    async with httpx.AsyncClient(transport=transport, timeout=9) as client:
        options = CogSessionOptions(client=client, headers={"X-Asset": "a"}, timeout=3)
        await AsyncCogSession.open(URL, options=options).inspect()
    CogSession.open(URL, options=CogSessionOptions(transport=transport, headers={"X-Asset": "a"})).inspect()

    assert {request.headers["X-Asset"] for request in seen} == {"a"}
    assert "bytes=0-1" not in {value for request in seen for value in request.headers.get_list("Range")}
    assert [request.extensions["timeout"]["read"] for request in seen] == [3, 9, 3, 30]


def test_a_client_and_a_transport_together_are_refused() -> None:
    with httpx.Client() as client, pytest.raises(ValueError, match="either client or transport"):
        CogSession.open(URL, options=CogSessionOptions(client=client, transport=httpx.MockTransport(lambda _: None)))


def test_the_headers_of_the_caller_do_not_follow_a_redirect() -> None:
    hosts: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://other.example/a.tif"})

    with httpx.Client(transport=httpx.MockTransport(answer), follow_redirects=True) as client:
        options = CogSessionOptions(client=client, headers={"X-Asset": "a"})
        with pytest.raises(Exception, match="redirect"):
            CogSession.open(URL, options=options).inspect()
    assert hosts == ["cdn.example"]


@pytest.mark.parametrize(("keys", "srid"), [((3, 4326, None), None), ((2, 4326, 32610), 4326), ((1, 4326, 32610), 32610)])
def test_the_kind_of_system_decides_which_code_counts(keys: tuple[int, int, int | None], srid: int | None) -> None:
    named = [(1024, keys[0]), (2048, keys[1]), *([] if keys[2] is None else [(3072, keys[2])])]
    directory = (1, 1, 0, len(named), *(value for key, code in named for value in (key, 0, 1, code)))
    assert georeference({34735: directory}, (4, 4)).srid == srid
