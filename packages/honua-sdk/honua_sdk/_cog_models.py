"""Data models, optional array adapters, and support-matrix rules for COG sessions."""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import httpx

from ._call_options import has_own_credentials
from ._masked_printing import print_without_credentials
from ._redaction import is_credential_header
from .errors import HonuaCogError

DEFAULT_PROMOTION_PROCESS_ID = "raster.resample"

SUPPORTED_TILE_MATRIX_SETS: tuple[str, ...] = ("WebMercatorQuad", "GoogleMapsCompatible")
SERVER_SUPPORTED_COMPRESSIONS: tuple[str, ...] = ("NONE", "DEFLATE", "LZW", "ZSTD", "JPEG")
LOCAL_PURE_PYTHON_COMPRESSIONS: tuple[str, ...] = ("NONE", "DEFLATE")
LOCAL_OPTIONAL_CODEC_COMPRESSIONS: tuple[str, ...] = ("LZW", "ZSTD", "JPEG", "WEBP")
SUPPORTED_COMPRESSIONS: tuple[str, ...] = SERVER_SUPPORTED_COMPRESSIONS
SUPPORTED_PREDICTORS: tuple[int, ...] = (1, 2)
SUPPORTED_PUBLIC_TILE_FORMATS: tuple[str, ...] = ("png", "jpg", "jpeg", "webp")

_SCIENTIFIC_OUTPUT_FORMATS = frozenset({"tiff", "geotiff", "cog", "raw"})
_DISPLAY_OUTPUT_FORMATS = frozenset({"png", "jpg", "jpeg", "webp"})
_JPEG_OUTPUT_FORMATS = frozenset({"jpg", "jpeg"})
_DISPLAY_PIXEL_TYPES = frozenset({"uint8", "uint16"})
_DISPLAY_BAND_COUNTS = frozenset({1, 3, 4})
_DISPLAY_PHOTOMETRICS = frozenset({0, 1, 2})
_JPEG_GRAY_PHOTOMETRICS = frozenset({0, 1})
_JPEG_COLOR_PHOTOMETRICS = frozenset({2, 6})
_WEB_MERCATOR_SRID = 3857
_CHUNKY_PLANAR_CONFIG = 1
_BITS_PER_BYTE = 8
DEFAULT_TIMEOUT_SECONDS = 30.0
_RGB_BAND_COUNT = 3

_NUMPY_DTYPE_MAP: Mapping[str, str] = {
    "uint8": "<u1",
    "int8": "<i1",
    "uint16": "<u2",
    "int16": "<i2",
    "uint32": "<u4",
    "int32": "<i4",
    "float32": "<f4",
    "float64": "<f8",
}


class CogSupportDisposition(StrEnum):
    """Support-matrix disposition mirroring Honua Server's ``CogSupportDisposition``."""

    DIRECT_SERVE = "DirectServe"
    UNSUPPORTED_CRS = "UnsupportedCrs"
    UNSUPPORTED_TILE_MATRIX_SET = "UnsupportedTileMatrixSet"
    UNSUPPORTED_COMPRESSION = "UnsupportedCompression"
    UNSUPPORTED_PREDICTOR = "UnsupportedPredictor"
    UNTILED_SOURCE = "UntiledSource"
    UNSUPPORTED_SAMPLE_LAYOUT = "UnsupportedSampleLayout"
    UNSUPPORTED_OUTPUT_FORMAT = "UnsupportedOutputFormat"
    MISALIGNED_GRID = "MisalignedGrid"


@dataclass(frozen=True, slots=True)
class CogSupportEvaluation:
    """Result of evaluating a COG or tile matrix set against Honua's support matrix."""

    is_supported: bool
    disposition: CogSupportDisposition
    code: str
    reason: str
    promotion_process_id: str | None = None


@dataclass(frozen=True, slots=True)
class CogTransferLimits:
    """Hard request, byte, and pixel bounds enforced on every direct COG session."""

    max_metadata_requests: int = 16
    max_window_requests: int = 64
    max_range_bytes: int = 4 * 1024 * 1024
    max_metadata_bytes: int = 1 * 1024 * 1024
    max_window_bytes: int = 16 * 1024 * 1024
    max_total_bytes: int = 32 * 1024 * 1024
    max_window_pixels: int = 16_777_216
    max_decoded_bytes: int = 64 * 1024 * 1024
    initial_header_bytes: int = 16_384


@dataclass(frozen=True, slots=True)
class CogRangeRecord:
    """One recorded HTTP Range request issued by a COG session."""

    sequence: int
    purpose: str
    offset: int
    length: int
    bytes_received: int
    outcome: str
    status: int | None = None
    content_range: str | None = None
    validator: str | None = None
    error_code: str | None = None


@dataclass(frozen=True, slots=True)
class CogTransferLedger:
    """Deterministic Range-request evidence recorded across a COG session."""

    requests: int
    bytes_fetched: int
    metadata_requests: int
    metadata_bytes: int
    window_requests: int
    window_bytes: int
    ranges: tuple[CogRangeRecord, ...]


@dataclass(frozen=True, slots=True)
class CogMask:
    """The internal mask of one resolution level: a set bit marks a pixel that was measured."""

    tile_width: int
    tile_height: int
    tile_offsets: tuple[int, ...]
    tile_byte_counts: tuple[int, ...]
    compression: str
    bits_per_sample: int

    @property
    def row_bytes(self) -> int:
        """Size of one decoded row of a tile, which starts at a new byte."""
        return (self.tile_width + _BITS_PER_BYTE - 1) // _BITS_PER_BYTE

    @property
    def decoded_tile_bytes(self) -> int:
        return self.row_bytes * self.tile_height


@dataclass(frozen=True, slots=True)
class CogOverviewLevel:
    """One IFD resolution level inside a Cloud-Optimized GeoTIFF.

    ``None`` for ``compression``, ``predictor`` or ``photometric`` means that the level stores its tiles
    as the full-resolution image does.
    """

    index: int
    width: int
    height: int
    tile_width: int
    tile_height: int
    tile_offsets: tuple[int, ...]
    tile_byte_counts: tuple[int, ...]
    jpeg_tables: bytes = b""
    mask: CogMask | None = None
    compression: str | None = None
    predictor: int | None = None
    photometric: int | None = None


@dataclass(frozen=True, slots=True)
class CogMetadata:
    """GeoTIFF/COG structural and georeferencing metadata extracted via Range probes."""

    width: int
    height: int
    tile_width: int
    tile_height: int
    band_count: int
    bits_per_sample: int
    sample_format: int
    pixel_type: str
    compression: str
    predictor: int
    photometric: int
    planar_configuration: int
    srid: int | None
    geo_transform: tuple[float, float, float, float, float, float] | None
    bounds: tuple[float, float, float, float] | None
    nodata: str | None
    overviews: tuple[CogOverviewLevel, ...]
    etag: str | None = None
    size_bytes: int | None = None
    byte_order: str = "<"


@print_without_credentials
@dataclass(frozen=True, slots=True)
class CogTileRequest:
    """Parameters for a managed COG tile request on ``/api/v1/cloud-rasters/{id}/tiles/...``."""

    z: int
    x: int
    y: int
    tile_matrix_set: str = "WebMercatorQuad"
    output_format: str = "png"
    extra_params: Mapping[str, Any] | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class CogSessionOptions:
    """Configuration options for opening a direct or server-backed COG session.

    ``headers`` and ``timeout`` count for every Range request, also with the ``client`` of the caller.
    Without a ``timeout``, that client uses its own and the client of the session waits 30 seconds.

    ``from_stac_asset`` takes the address from the asset. It sends a credential, in ``headers`` or
    in the ``client``, only to one of the ``approved_origins``, such as ``https://cdn.example``.
    ``allow_insecure_http`` lets a credential go over plain HTTP to a host that is not loopback.
    A session that ``client.cog()`` opens without options takes this from the client.
    """

    client: Any = None
    transport: Any = None
    timeout: float | None = None
    headers: Mapping[str, str] | None = None
    limits: CogTransferLimits | None = None
    tile_matrix_set: str = "WebMercatorQuad"
    approved_origins: Sequence[str] = ()
    allow_insecure_http: bool = False

    @property
    def holds_credentials(self) -> bool:
        """Whether a Range request with these options carries a credential."""
        if any(is_credential_header(name) for name in self.headers or ()):
            return True
        return isinstance(self.client, httpx.Client | httpx.AsyncClient) and has_own_credentials(self.client)


def options_like(client: object) -> CogSessionOptions:
    """Return the options of a session that is opened through *client* without any of its own."""
    return CogSessionOptions(allow_insecure_http=getattr(client, "_init_allow_insecure_http", False))


def range_request_options(options: CogSessionOptions) -> dict[str, Any]:
    """Return what every Range request passes to the HTTP client, whoever owns that client."""
    if options.client is not None and options.transport is not None:
        raise ValueError("Pass either client or transport. The client brings its own transport.")
    request_options: dict[str, Any] = {}
    if options.timeout is not None:
        request_options["timeout"] = options.timeout
    if options.headers:
        # A redirect could take the headers of the caller to another host.
        request_options["follow_redirects"] = False
    return request_options


def range_request_headers(options: CogSessionOptions, range_headers: Mapping[str, str]) -> httpx.Headers:
    """Return the headers of the caller with *range_headers*, which come first whatever the case of a name."""
    headers = httpx.Headers(dict(options.headers or {}))
    headers.update(range_headers)
    return headers


def _require_numpy(method: str) -> Any:
    try:
        return importlib.import_module("numpy")
    except ImportError as exc:
        raise ImportError(
            f"numpy is required for CogWindowData.{method}(). "
            "Install the optional extra with: pip install 'honua-sdk[raster]'"
        ) from exc


@dataclass(frozen=True, slots=True)
class CogWindowData:
    """Decoded bounded window returned by ``CogSession.read_window``.

    ``valid_mask`` has one byte per sample, in the order of ``raw_samples``: 1 for a measured value and
    0 for a missing one. ``nodata`` is the value of the missing samples. It is ``None`` when the file
    declares none and the window has no gaps, or has only pixels hidden by a mask and no ``fill_value``.
    Those pixels keep their stored value.
    """

    width: int
    height: int
    band_count: int
    pixel_type: str
    bbox: tuple[float, float, float, float]
    crs: str | None
    raw_samples: bytes
    valid_mask: bytes
    nodata: int | float | None
    transfer: CogTransferLedger

    def to_numpy(self) -> Any:
        """Convert decoded window samples to a ``(bands, height, width)`` NumPy ndarray."""
        np = _require_numpy("to_numpy")
        dtype_code = _NUMPY_DTYPE_MAP.get(self.pixel_type)
        if dtype_code is None:
            raise HonuaCogError("unsupported-sample-type", f"Unsupported COG pixel type: {self.pixel_type!r}.")
        arr = np.frombuffer(self.raw_samples, dtype=np.dtype(dtype_code))
        return arr.reshape((self.band_count, self.height, self.width)).copy()

    def to_valid_mask(self) -> Any:
        """Return a boolean ``(bands, height, width)`` ndarray that is ``False`` where a sample is missing."""
        np = _require_numpy("to_valid_mask")
        flags = np.frombuffer(self.valid_mask, dtype=np.uint8)
        return flags.reshape((self.band_count, self.height, self.width)).astype(bool)

    def __array__(self, dtype: Any = None) -> Any:
        array = self.to_numpy()
        return array.astype(dtype) if dtype is not None else array

    def to_rioxarray(self) -> Any:
        """Convert decoded window samples to a georeferenced :class:`xarray.DataArray` with its nodata value."""
        try:
            np = importlib.import_module("numpy")
            xr = importlib.import_module("xarray")
            rasterio_transform = importlib.import_module("rasterio.transform")
            importlib.import_module("rioxarray")
        except ImportError as exc:
            raise ImportError(
                "rasterio, rioxarray, and xarray are required for CogWindowData.to_rioxarray(). "
                "Install them with: pip install 'honua-sdk[raster]'"
            ) from exc
        if self.nodata is None and 0 in self.valid_mask:
            raise HonuaCogError(
                "nodata-undeclared",
                "The mask of this COG hides pixels of the window, and the file declares no nodata value to mark them. "
                "Pass fill_value to read_window to choose one.",
            )
        data = self.to_numpy()
        minx, miny, maxx, maxy = self.bbox
        x_coords = np.linspace(minx, maxx, self.width, endpoint=False) + (maxx - minx) / (2.0 * self.width)
        y_coords = np.linspace(maxy, miny, self.height, endpoint=False) - (maxy - miny) / (2.0 * self.height)
        data_array = xr.DataArray(
            data,
            dims=("band", "y", "x"),
            coords={"band": list(range(1, self.band_count + 1)), "y": y_coords, "x": x_coords},
        )
        transform = rasterio_transform.from_bounds(minx, miny, maxx, maxy, self.width, self.height)
        data_array = data_array.rio.write_transform(transform)
        if self.crs is not None:
            data_array = data_array.rio.write_crs(self.crs)
        if self.nodata is not None:
            data_array = data_array.rio.write_nodata(self.nodata)
        return data_array


def _supported_eval() -> CogSupportEvaluation:
    return CogSupportEvaluation(
        is_supported=True,
        disposition=CogSupportDisposition.DIRECT_SERVE,
        code="COG_DIRECT_SERVE",
        reason="Supported for direct managed COG tile serving.",
    )


def _unsupported_eval(disposition: CogSupportDisposition, code: str, reason: str) -> CogSupportEvaluation:
    return CogSupportEvaluation(
        is_supported=False,
        disposition=disposition,
        code=code,
        reason=reason,
        promotion_process_id=DEFAULT_PROMOTION_PROCESS_ID,
    )


def evaluate_cog_tile_matrix_set(tile_matrix_set_id: str) -> CogSupportEvaluation:
    """Evaluate whether a tile matrix set is directly supported for managed COG tiles."""
    normalized = tile_matrix_set_id.strip().lower()
    if normalized in {tms.lower() for tms in SUPPORTED_TILE_MATRIX_SETS}:
        return _supported_eval()
    return _unsupported_eval(
        CogSupportDisposition.UNSUPPORTED_TILE_MATRIX_SET,
        "COG_UNSUPPORTED_TMS",
        (
            f"Tile matrix set '{tile_matrix_set_id}' is not directly supported for managed COG serving. "
            "Supported gridsets: WebMercatorQuad, GoogleMapsCompatible."
        ),
    )


def _evaluate_container(metadata: CogMetadata) -> CogSupportEvaluation | None:
    if metadata.tile_width <= 0 or metadata.tile_height <= 0 or not metadata.overviews:
        return _unsupported_eval(
            CogSupportDisposition.UNTILED_SOURCE,
            "COG_UNTILED_SOURCE",
            "Managed COG tile serving requires an internally tiled GeoTIFF with at least one IFD.",
        )
    if metadata.srid != _WEB_MERCATOR_SRID:
        return _unsupported_eval(
            CogSupportDisposition.UNSUPPORTED_CRS,
            "COG_UNSUPPORTED_CRS",
            (
                f"Managed COG direct tile serving requires EPSG:3857 (found {_srid_name(metadata.srid)}). "
                "Reproject via durable GDAL geoprocessing."
            ),
        )
    return None


def _srid_name(srid: int | None) -> str:
    return "no EPSG code" if srid is None else f"EPSG:{srid}"


def _evaluate_codec(metadata: CogMetadata) -> CogSupportEvaluation | None:
    if metadata.compression.upper() not in SUPPORTED_COMPRESSIONS:
        return _unsupported_eval(
            CogSupportDisposition.UNSUPPORTED_COMPRESSION,
            "COG_UNSUPPORTED_COMPRESSION",
            f"Compression '{metadata.compression}' is not supported for managed COG tile serving.",
        )
    if metadata.predictor not in (0, 1, 2):
        return _unsupported_eval(
            CogSupportDisposition.UNSUPPORTED_PREDICTOR,
            "COG_UNSUPPORTED_PREDICTOR",
            (
                f"TIFF predictor {metadata.predictor} is not supported for managed COG tile serving. "
                "Prepare sources with predictor 1 or 2."
            ),
        )
    if metadata.planar_configuration != _CHUNKY_PLANAR_CONFIG:
        return _unsupported_eval(
            CogSupportDisposition.UNSUPPORTED_SAMPLE_LAYOUT,
            "COG_UNSUPPORTED_PLANAR_LAYOUT",
            (
                f"PlanarConfiguration {metadata.planar_configuration} is not supported for managed COG tile serving. "
                "Only chunky (1) tiles are directly served."
            ),
        )
    return None


def _evaluate_jpeg_format(metadata: CogMetadata, normalized_format: str) -> CogSupportEvaluation:
    valid_jpeg = metadata.bits_per_sample == _BITS_PER_BYTE and (
        (metadata.band_count == 1 and metadata.photometric in _JPEG_GRAY_PHOTOMETRICS)
        or (metadata.band_count == _RGB_BAND_COUNT and metadata.photometric in _JPEG_COLOR_PHOTOMETRICS)
    )
    if not valid_jpeg:
        return _unsupported_eval(
            CogSupportDisposition.UNSUPPORTED_SAMPLE_LAYOUT,
            "COG_UNSUPPORTED_JPEG_LAYOUT",
            "Managed JPEG COG serving supports 8-bit chunky grayscale, RGB, and YCbCr tiles only.",
        )
    if normalized_format not in _JPEG_OUTPUT_FORMATS:
        return _unsupported_eval(
            CogSupportDisposition.UNSUPPORTED_OUTPUT_FORMAT,
            "COG_JPEG_TRANSCODE_UNSUPPORTED",
            (
                "JPEG-compressed COGs are served directly as jpg without transcoding. "
                "Request .jpg or promote to durable GDAL rendering."
            ),
        )
    return _supported_eval()


def evaluate_cog_support(metadata: CogMetadata, output_format: str = "png") -> CogSupportEvaluation:
    """Evaluate COG metadata and target output format against Honua's managed support matrix."""
    container_issue = _evaluate_container(metadata)
    if container_issue is not None:
        return container_issue
    codec_issue = _evaluate_codec(metadata)
    if codec_issue is not None:
        return codec_issue

    normalized = output_format.strip().lower()
    if metadata.compression.upper() == "JPEG":
        return _evaluate_jpeg_format(metadata, normalized)
    if normalized in _SCIENTIFIC_OUTPUT_FORMATS:
        return _supported_eval()
    can_display = (
        normalized in _DISPLAY_OUTPUT_FORMATS
        and metadata.pixel_type in _DISPLAY_PIXEL_TYPES
        and metadata.band_count in _DISPLAY_BAND_COUNTS
        and metadata.photometric in _DISPLAY_PHOTOMETRICS
    )
    if can_display:
        return _supported_eval()
    return _unsupported_eval(
        CogSupportDisposition.UNSUPPORTED_OUTPUT_FORMAT,
        "COG_UNSUPPORTED_OUTPUT_FORMAT",
        (
            f"Pixel layout ({metadata.pixel_type}, {metadata.band_count} band(s), "
            f"photometric {metadata.photometric}) cannot be directly encoded as {output_format}. "
            "Request GeoTIFF or promote to durable GDAL rendering."
        ),
    )
