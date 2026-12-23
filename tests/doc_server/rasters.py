"""The raster, tile archive and data cube endpoints of the offline server."""

from __future__ import annotations

import httpx

from tests._cog_samples import TileLayout, range_transport, write_tiled_geotiff
from tests.test_coverages import _coverages_transport, _load_raster_fixtures
from tests.test_pmtiles_client import _build_pmtiles_v3, _pmtiles_handler

from .routes import Routes, content

_IMAGERY = range_transport(write_tiled_geotiff([[7.0] * 256] * 4, TileLayout("f", 16, 2, None)))
_ARCHIVE = _build_pmtiles_v3({(0, 0, 0): b"world tile"}, {"name": "basemap"})
_PNG = b"\x89PNG\r\n\x1a\ntile"

tiles = Routes(
    {
        "GET /imagery.tif": lambda request, _match: _IMAGERY.handle_request(request),
        "GET /api/v1/cloud-rasters/42/tiles/WebMercatorQuad/8/0/0.png": content(_PNG, "image/png", etag='"v1"'),
        "GET /api/v1/datacubes/42/tiles/WorldCRS84Quad/2/1/1": content(_PNG, "image/png"),
    }
)
scene_assets = Routes({r"GET /scenes/downtown-honolulu/tiles/[\w/]+\.glb": content(b"glTF", "model/gltf-binary")})
coverages = _coverages_transport(_load_raster_fixtures(), []).handler


def tile_archives(request: httpx.Request) -> httpx.Response:
    """Serve one archive and its TileJSON."""
    response: httpx.Response = _pmtiles_handler({"/api/v1/tiles/pmtiles/pmtiles/basemap.pmtiles": _ARCHIVE})(request)
    return response
