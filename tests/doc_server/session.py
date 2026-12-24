"""Everything around an example: its connections, environment, files and the reader's own names."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest import mock

import geopandas
import httpx
import matplotlib as mpl

import honua_gp
from examples import (
    admin_ops_and_transfer,
    branch_versioning,
    offline_replica_sync,
    printing_and_static_maps,
    scene_catalog,
    temporal_h3_realtime,
    terrain_and_vector_tiles,
)
from honua_sdk import HonuaClient, Source, SourceDescriptor, SourceLocator
from honua_sdk.auth import OAuth2PkceAuthProvider, OAuth2PkceConfig
from honua_sdk.realtime import _client as realtime_client
from tests.test_routing_client import _routing_handler

from .feature_services import feature_services
from .grpc_service import grpc_service
from .layers import SQUARES
from .platform import platform, portal
from .processes import ProcessServer
from .rasters import coverages, elevation, scene_assets, tile_archives, tiles
from .routes import Handler, OfflineServer
from .standards import odata, ogc_api, ogc_services, stac

ENVIRONMENT = {
    "HONUA_BASE_URL": "https://your-honua-server.com",
    "HONUA_API_KEY": "sample-key",
    "HONUA_EDIT_SERVICE": "parcels",
    "HONUA_GRPC_TARGET": "your-honua-server.com:443",
    "HONUA_ACCESS_TOKEN": "sample-token",
    "HONUA_SERVICE_ID": "parcels",
    "HONUA_LAYER_ID": "0",
}
_POINTS = '{"type":"FeatureCollection","features":[{"type":"Feature","geometry":{"type":"Point","coordinates":[-157.8,21.3]},"properties":{"name":"Hydrant"}}]}'
READER_FILES = {"hydrants.geojson": _POINTS, "points.geojson": _POINTS}

_PARCELS = SourceDescriptor(
    id="parcels", protocol="geoservices-feature-service", locator=SourceLocator(service_id="parcels", layer_id=0)
)


def _client() -> HonuaClient:
    return HonuaClient(ENVIRONMENT["HONUA_BASE_URL"], api_key=ENVIRONMENT["HONUA_API_KEY"])


def _source() -> Source:
    return _client().source(_PARCELS)


def _new_parcels() -> geopandas.GeoDataFrame:
    return geopandas.GeoDataFrame({"name": ["Parcel D"], "status": ["active"]}, geometry=SQUARES[:1], crs=4326)


_SQUARE = {"type": "Polygon", "coordinates": [[[-157.9, 21.2], [-157.8, 21.2], [-157.8, 21.3], [-157.9, 21.2]]]}
_CALLBACK = {"code": "sample-code", "state": "sample-state"}
_CDN = "https://cdn.example"
_ASSET = {"href": f"{_CDN}/imagery.tif", "type": "image/tiff; application=geotiff; profile=cloud-optimized"}
_STUDY_AREA = {"type": "Feature", "geometry": _SQUARE, "properties": {}}


def _sign_in() -> OAuth2PkceConfig:
    return OAuth2PkceConfig(
        authorization_endpoint="https://login.example/authorize",
        token_endpoint="https://login.example/oauth/token",
        client_id="sample-client",
        redirect_uri="https://app.example/callback",
    )


reader_names: dict[str, Callable[[], Any]] = {
    "client": _client,
    "source": _source,
    "parcels": _source,
    "descriptor": lambda: _PARCELS,
    "process": lambda: print,
    "frame": _new_parcels,
    "geom": lambda: {"rings": _SQUARE["coordinates"]},
    "rows": lambda: [{"name": "Parcel D"}],
    "key": lambda: ENVIRONMENT["HONUA_API_KEY"],
    "issue_token": lambda: lambda: {"access_token": "sample-token", "expires_in": 3600},
    "current_key_from_secret_manager": lambda: lambda: ENVIRONMENT["HONUA_API_KEY"],
    "revoke_with_identity_provider": lambda: lambda _access_token: None,
    "study_area_geojson": lambda: {"type": "FeatureCollection", "features": [_STUDY_AREA]},
    "pending": lambda: _sign_in().build_authorization_request(state=_CALLBACK["state"]),
    "provider": lambda: OAuth2PkceAuthProvider(_sign_in()),
    "query": lambda: _CALLBACK,
    "asset": lambda: _ASSET,
    "inputs": lambda: {"geometry": _SQUARE},
    "my_tracer": mock.MagicMock,
    "my_meter": mock.MagicMock,
}


def _handlers(grpc_web: Handler) -> list[Handler]:
    example_servers = (
        admin_ops_and_transfer,
        branch_versioning,
        offline_replica_sync,
        printing_and_static_maps,
        temporal_h3_realtime,
        terrain_and_vector_tiles,
    )
    scenes = scene_catalog.build_offline_transport(scene_catalog.load_offline_fixture())
    return [
        grpc_web,
        feature_services,
        portal,
        platform,
        ogc_api,
        stac,
        odata,
        ogc_services,
        tiles,
        tile_archives,
        elevation,
        coverages,
        ProcessServer(),
        _routing_handler([]),
        scenes.handler,
        scene_assets,
        *(example.build_mock_transport().handler for example in example_servers),
    ]


@contextmanager
def offline_session() -> Iterator[OfflineServer]:
    """Answer every HTTP, gRPC and WebSocket connection of an example from the offline server."""
    with grpc_service() as grpc_web:
        yield from _serve(OfflineServer(_handlers(grpc_web)))


def _serve(server: OfflineServer) -> Iterator[OfflineServer]:

    async def respond(_transport: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        await request.aread()
        return server(request)

    mpl.use("Agg")
    honua_gp.reset()
    with (
        mock.patch.object(httpx.HTTPTransport, "handle_request", lambda _transport, request: server(request)),
        mock.patch.object(httpx.AsyncHTTPTransport, "handle_async_request", respond),
        mock.patch.object(realtime_client, "default_websocket_connect", temporal_h3_realtime._connect_mock_stream),
    ):
        yield server
    honua_gp.reset()


def write_reader_files(folder: Path) -> None:
    """Write the files that the examples read from the reader's working folder."""
    for name, text in READER_FILES.items():
        (folder / name).write_text(text, encoding="utf-8")
