"""First-class geoprocessing (GP) clients for Honua Server.

Honua exposes geoprocessing through **OGC API Processes**. A process
execution is:

* ``POST /ogc/processes/processes/{processId}/execution`` with a
  ``{"inputs": {...}}`` body -> returns ``201 Created`` with an OGC
  ``StatusInfo`` document (and a ``Location`` header pointing at the job),
* status polled on ``GET /ogc/processes/jobs/{jobId}``,
* results fetched from ``GET /ogc/processes/jobs/{jobId}/results`` once the job
  reaches a terminal status (a document-mode outputs map).

Two process shapes are addressable:

* **Namespaced catalog processes** (``geometry.*``, ``conversion.*``,
  ``analytics.*``, ``generalization.*``, ...): each declares its own ``inputs``
  bag. Feature-collection-in / feature-collection-out vector processes take an
  inline GeoJSON ``FeatureCollection`` or a catalog layer id plus process
  parameters; the ``geometry.*`` processes take base64 WKB plus a ``srid``. Reach the layer-scope
  path with :meth:`HonuaGeoprocessing.execute` (submit + poll-to-terminal +
  fetch results) or :meth:`HonuaGeoprocessing.submit` (async submit returning a
  pollable :class:`GeoprocessingJob`).
* **The canonical ``honua-geoprocessing`` process**: accepts a ``plan`` input —
  a multi-step analysis plan (a DAG of process-node steps with input bindings).
  This is how multi-step geoprocessing is expressed *today* over the OGC
  Processes surface; submit it with :meth:`HonuaGeoprocessing.execute_plan`.

.. note::

   Vector catalog layers (``layerId`` with typed selection/filter and output CRS
   handles), inline GeoJSON FeatureCollections, and upstream artifact/stream
   references are all modelled by :class:`LayerReference`. Governed catalog
   persistence uses :class:`LayerDestination` with ``sink.honua-layer``, on a
   server that offers that process to clients. For a durable, authored multi-node workflow see
   :mod:`honua_sdk.workflow`.

Both the synchronous (:class:`HonuaGeoprocessing`) and asynchronous
(:class:`AsyncHonuaGeoprocessing`) clients are provided with full parity and
reuse the bound :class:`~honua_sdk.client.HonuaClient` /
:class:`~honua_sdk.async_client.AsyncHonuaClient` transport.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from http import HTTPStatus
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit

import httpx

from ._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from ._feature_crs import as_feature_collection, data_uri_bytes, srid_of_crs_uri
from ._geoprocessing_dataframe import DataframeRequest
from ._geoprocessing_fluent import (
    AsyncGeoprocessingChain,
    BufferOptions,
    ChainOptions,
    ChainRunResult,
    ChainStepResult,
    DissolveOptions,
    GeoprocessingChain,
    LayerInput,
    OverlayInput,
    ProcessDescription,
    ProcessSummary,
    _AsyncFluentGeoprocessingMixin,
    _SyncFluentGeoprocessingMixin,
)
from ._geoprocessing_lifecycle import (
    MAX_IDEMPOTENCY_KEY_LENGTH,
    SYNC_EXECUTION_WINDOW,
    CommittedSinkReceipt,
    DismissOutcome,
    DismissState,
    ExecutionOptions,
    GeoprocessingPollError,
    GeoprocessingTimeoutError,
    SubmissionOptions,
    WaitOptions,
    decode_json_payload,
    fetch_result_href_async,
    fetch_result_href_sync,
    is_unanswered_execution,
    normalize_approved_origins,
    parse_dismiss_response,
    parse_job_failure_receipt,
    reading_job,
    validate_idempotency_key,
)
from ._geoprocessing_models import (
    FEATURE_STREAM_PREFIX,
    ArtifactReference,
    CrsReference,
    LayerReference,
    LayerReferenceKind,
    LayerSelection,
    LoadMode,
    StorageLayerId,
    encode_geojson_data_uri,
)
from ._geoprocessing_raster_analytics import (
    ContourOptions,
    MapAlgebraOptions,
    RasterBandInput,
    RasterCalcDataType,
    RasterInput,
    SlopeOptions,
    SlopeUnits,
    SpectralIndexOptions,
    SpectralIndexPreset,
    ViewshedOptions,
    ZonalStatisticName,
    ZonalStatisticsOptions,
    ZonesInput,
)
from ._geoprocessing_requests import (
    _default_plan_id,
    _execute_payload,
    _execution_path,
    _job_path,
    _job_results_path,
    _layer_inputs,
    _plan_inputs,
    _process_path,
    _processes_path,
    _raster_plan,
    _raster_process_inputs,
    labelled_by_process,
    labelled_results,
)
from ._geoprocessing_results import (
    LayerDestination,
    RasterReference,
    RasterReferenceKind,
    _decode_fetched_feature_layer,
    _feature_collection_from_output,
    _fetchable_output_href,
    _has_legacy_feature_collection,
    _inline_committed_sink_receipt,
    _is_feature_collection,
    _is_single_feature,
    _missing_feature_collection_error,
    _output_json_bytes,
    _primary_output_member,
    _sniff_output_member,
    build_sink_inputs,
    requiring_catalog_sink,
    results_kind,
)
from ._geoprocessing_vector_analytics import (
    ClusterAlgorithm,
    ClusterOptions,
    DensityMode,
    DensityOptions,
    HotspotOptions,
    NearOptions,
    SpatialJoinOptions,
    SpatialJoinPredicate,
    SummarizeOptions,
)
from ._masked_printing import print_without_credentials
from ._responses import parse_json_response_body
from .errors import HonuaError, TerminalFailureReceipt

if TYPE_CHECKING:  # pragma: no cover - typing only
    import geopandas as gpd
    import rasterio
    import xarray

JsonObject = dict[str, Any]

__all__ = [
    "CANONICAL_PROCESS_ID",
    "FEATURE_STREAM_PREFIX",
    "LAYER_SCOPE_PROCESS_IDS",
    "MAX_IDEMPOTENCY_KEY_LENGTH",
    "RASTER_SCOPE_PROCESS_IDS",
    "SINK_HONUA_LAYER_PROCESS_ID",
    "TERMINAL_JOB_STATUSES",
    "ArtifactReference",
    "AsyncGeoprocessingChain",
    "AsyncHonuaGeoprocessing",
    "BufferOptions",
    "ChainOptions",
    "ChainRunResult",
    "ChainStepResult",
    "ClusterAlgorithm",
    "ClusterOptions",
    "CommittedSinkReceipt",
    "ContourOptions",
    "CrsReference",
    "DensityMode",
    "DensityOptions",
    "DismissOutcome",
    "DismissState",
    "DissolveOptions",
    "ExecutionOptions",
    "GeoprocessingChain",
    "GeoprocessingJob",
    "GeoprocessingJobError",
    "GeoprocessingPollError",
    "GeoprocessingTimeoutError",
    "HonuaGeoprocessing",
    "HotspotOptions",
    "JsonObject",
    "LayerDestination",
    "LayerInput",
    "LayerReference",
    "LayerReferenceKind",
    "LayerSelection",
    "LoadMode",
    "MapAlgebraOptions",
    "NearOptions",
    "OverlayInput",
    "ProcessDescription",
    "ProcessSummary",
    "RasterBandInput",
    "RasterCalcDataType",
    "RasterInput",
    "RasterReference",
    "RasterReferenceKind",
    "SlopeOptions",
    "SlopeUnits",
    "SpatialJoinOptions",
    "SpatialJoinPredicate",
    "SpectralIndexOptions",
    "SpectralIndexPreset",
    "StorageLayerId",
    "SubmissionOptions",
    "SummarizeOptions",
    "ViewshedOptions",
    "WaitOptions",
    "ZonalStatisticName",
    "ZonalStatisticsOptions",
    "ZonesInput",
    "encode_geojson_data_uri",
    "results_kind",
]

#: Canonical process id that accepts a multi-step analysis ``plan`` input.
CANONICAL_PROCESS_ID = "honua-geoprocessing"

#: Canonical governed catalog-layer sink process id.
SINK_HONUA_LAYER_PROCESS_ID = "sink.honua-layer"

#: OGC job statuses that are terminal (no further transition will occur).
TERMINAL_JOB_STATUSES: frozenset[str] = frozenset({"successful", "failed", "dismissed"})
_LOGGER = logging.getLogger("honua_sdk.geoprocessing")
_MAX_POLL_INTERVAL = 10.0

#: Vector process ids that :meth:`~HonuaGeoprocessing.execute` runs on the
#: features of a layer.
LAYER_SCOPE_PROCESS_IDS: frozenset[str] = frozenset(
    {
        "geometry.buffer",
        "geometry.clip",
        "geometry.intersect",
        "geometry.project",
        "geometry.simplify",
        "geometry.snap",
        "geometry.dissolve",
        "geometry.make-valid",
        "geometry.union",
        "geometry.difference",
        "geometry.area",
        "geometry.length",
        "geometry.centroid",
        "geometry.convex-hull",
        "analytics.buffer-aggregate",
        "analytics.spatial-join",
        "conversion.feature-project",
        "generalization.simplify-layer",
        "generalization.dissolve",
    }
)

#: Raster and surface process ids handled by the raster worker. The
#: :meth:`~HonuaGeoprocessing.submit_raster_process` and
#: :meth:`~HonuaGeoprocessing.execute_raster_process` helpers submit them as a
#: single-step ``plan`` of the canonical ``honua-geoprocessing`` process.
RASTER_SCOPE_PROCESS_IDS: frozenset[str] = frozenset(
    {
        "surface.slope",
        "surface.aspect",
        "surface.hillshade",
        "surface.contour",
        "surface.viewshed",
        "surface.roughness",
        "surface.rugosity-tpi",
        "surface.rugosity-tri",
        "raster.clip",
        "raster.mosaic",
        "raster.reclassify",
        "raster.reproject",
        "raster.resample",
        "raster.map-algebra",
        "raster.spectral-index",
        "raster.statistics",
        "raster.histogram",
        "raster.interpolate-idw",
        "raster.interpolate-kriging",
        "raster.zonal-statistics",
    }
)


class GeoprocessingJobError(HonuaError):
    """Raised when a geoprocessing job reaches a non-successful terminal state."""

    def __init__(
        self,
        job: "GeoprocessingJob",
        *,
        receipt: TerminalFailureReceipt | None = None,
    ) -> None:
        self.job = job
        self.job_id = job.job_id
        self.status = job.status
        self.receipt = receipt if receipt is not None else parse_job_failure_receipt(job.raw)
        message = job.message or f"Geoprocessing job {job.job_id!r} ended with status {job.status!r}."
        super().__init__(message)


@print_without_credentials
@dataclass(frozen=True)
class GeoprocessingJob:
    """An execution status, including inline outputs for synchronous execution.

    ``inline_results`` is populated when execution completes in the submission
    response. Such a response may have no durable ``job_id``; pass this object
    to ``results()`` to retrieve its outputs without polling a nonexistent job.
    """

    job_id: str
    status: str
    process_id: str | None = None
    message: str | None = None
    progress: int | None = None
    created: str | None = None
    updated: str | None = None
    links: tuple[Mapping[str, Any], ...] = ()
    raw: Mapping[str, Any] = field(default_factory=dict)
    inline_results: Mapping[str, Any] | None = None

    @classmethod
    def from_status_info(cls, payload: Mapping[str, Any]) -> "GeoprocessingJob":
        """Parse a ``StatusInfo`` (or job-results error) document."""
        links_raw = payload.get("links")
        links: tuple[Mapping[str, Any], ...] = (
            tuple(link for link in links_raw if isinstance(link, Mapping))
            if isinstance(links_raw, list)
            else ()
        )
        job_id = payload.get("jobID") or payload.get("jobId") or ""
        return cls(
            job_id=str(job_id),
            status=str(payload.get("status") or ""),
            process_id=payload.get("processID") or payload.get("processId"),
            message=payload.get("message"),
            progress=payload.get("progress") if isinstance(payload.get("progress"), int) else None,
            created=payload.get("created"),
            updated=payload.get("updated"),
            links=links,
            raw=dict(payload),
        )

    @property
    def is_terminal(self) -> bool:
        """Whether the job has reached a terminal status."""
        return self.status in TERMINAL_JOB_STATUSES

    @property
    def succeeded(self) -> bool:
        """Whether the job finished successfully."""
        return self.status == "successful"

    @property
    def is_dismissed(self) -> bool:
        """Whether the job reached confirmed terminal ``dismissed`` status."""
        return self.status == "dismissed"

    @property
    def is_failed(self) -> bool:
        """Whether the job reached terminal ``failed`` status."""
        return self.status == "failed"


def _dismiss_outcome_from_response(job_id: str, response: httpx.Response) -> DismissOutcome:
    return parse_dismiss_response(job_id, response, GeoprocessingJob.from_status_info)


def _async_prefer_header(respond_async: bool) -> dict[str, str] | None:
    return {"Prefer": "respond-async"} if respond_async else None


def _job_id_from_location(location: str | None) -> str | None:
    """Extract a job id from an OGC Processes ``Location`` header.

    The execution response points the ``Location`` header at the created job
    (``.../ogc/processes/jobs/{jobId}``); the job id is its last path segment.
    Returns ``None`` when the header is absent or carries no usable segment.
    """
    if not location:
        return None
    path = urlsplit(location).path.rstrip("/")
    if not path:
        return None
    segment = path.rsplit("/", 1)[-1]
    return unquote(segment) or None


def _job_from_response(response: Any) -> GeoprocessingJob:
    """Parse either asynchronous StatusInfo or synchronous document outputs."""
    body = parse_json_response_body(response)
    location_id = _job_id_from_location(response.headers.get("Location"))
    # Qualified output members are objects, including an output named `status`.
    # A StatusInfo status is a string; never mistake an HTTP error document for
    # completed outputs or synthesize a durable id for synchronous execution.
    if response.status_code == HTTPStatus.OK and not isinstance(body.get("status"), str):
        has_outputs = bool(body) and all(
            _is_feature_collection(member)
            or _is_single_feature(member)
            or (isinstance(member, Mapping) and ("value" in member or "href" in member))
            for member in body.values()
        )
        if not (_is_feature_collection(body) or _is_single_feature(body) or has_outputs):
            raise HonuaError("Synchronous execution response must contain outputs or a FeatureCollection.")
        return GeoprocessingJob(
            job_id=location_id or "", status="successful", raw=dict(body), inline_results=dict(body)
        )
    job = GeoprocessingJob.from_status_info(body)
    if not job.job_id and location_id:
        job = replace(job, job_id=location_id)
    if not job.job_id:
        raise HonuaError("Asynchronous execution response contains no job id or Location.")
    return job


def _storage_srid(collection: Mapping[str, Any]) -> int:
    srid = srid_of_crs_uri(collection.get("storageCrs"))
    if srid is None:
        raise HonuaError(f"Collection {collection.get('id')!r} does not say which coordinate system it is stored in.")
    return srid


def _owned_wait(poll_interval: float, timeout: float | None) -> WaitOptions:
    """The wait of a call that owns its job, and so cancels it when it stops waiting for it."""
    return WaitOptions(poll_interval=poll_interval, timeout=timeout, dismiss_on_timeout=True)


def _initial_poll_delay(poll_interval: float) -> float:
    return min(max(0.0, poll_interval), _MAX_POLL_INTERVAL)


def _next_poll_delay(current: float) -> float:
    if current <= 0.0:
        return 0.0
    return min(current * 2.0, _MAX_POLL_INTERVAL)


class HonuaGeoprocessing(_SyncFluentGeoprocessingMixin):
    """Synchronous geoprocessing client built on OGC API Processes."""

    root = "/ogc/processes"

    def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
        if opts.raise_on_failure and not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return terminal

    def _finish(self, job: GeoprocessingJob, options: ExecutionOptions) -> JsonObject:
        """Wait for *job* and return its outputs, or its status document when a failure must not raise."""
        terminal = self._ensure_succeeded(self.wait_for_job(job, options.wait), options)
        return self._results_of(terminal) if terminal.succeeded else dict(terminal.raw)

    def _results_of(self, terminal: GeoprocessingJob) -> JsonObject:
        with reading_job(terminal):
            return self.results(terminal)

    def _receipt_of(self, terminal: GeoprocessingJob, results: JsonObject) -> CommittedSinkReceipt:
        with reading_job(terminal):
            return self.result_committed_sink(results)

    def __init__(
        self,
        client: SupportsSyncRequest,
        *,
        approved_artifact_origins: Sequence[str] = (),
    ) -> None:
        self.client = client
        self._approved_artifact_origins = normalize_approved_origins(approved_artifact_origins)

    def with_approved_artifact_origins(self, origins: Sequence[str]) -> "HonuaGeoprocessing":
        """Return a client that also honors signed artifact URLs on *origins*.

        Approved off-origin downloads never forward Honua credentials and refuse
        HTTP redirects.
        """
        return HonuaGeoprocessing(self.client, approved_artifact_origins=origins)

    # -- discovery ---------------------------------------------------------

    def processes(self) -> JsonObject:
        """List the available processes."""
        return self.client._request_json("GET", _processes_path(self.root))

    def describe(self, process_id: str) -> JsonObject:
        """Describe one process (inputs, outputs, job-control options)."""
        return self.client._request_json("GET", _process_path(self.root, process_id))

    # -- raw execution -----------------------------------------------------

    def submit_request(
        self,
        process_id: str,
        inputs: Mapping[str, Any],
        options: SubmissionOptions | None = None,
    ) -> GeoprocessingJob:
        """Submit a process with explicit inputs and typed :class:`SubmissionOptions`."""
        opts = options or SubmissionOptions()
        payload = _execute_payload(
            inputs,
            response_mode=opts.response_mode,
            outputs=opts.outputs,
        )
        response = self.client._request(
            "POST",
            _execution_path(self.root, process_id),
            json_body=payload,
            headers=_async_prefer_header(opts.respond_async),
            idempotency_key=validate_idempotency_key(opts.idempotency_key),
        )
        return _job_from_response(response)

    def submit_inputs(
        self,
        process_id: str,
        inputs: Mapping[str, Any],
        *,
        response_mode: str | None = "document",
        respond_async: bool = True,
    ) -> GeoprocessingJob:
        """Submit a process with an explicit ``inputs`` bag and return the job.

        This is the lowest-level submit. The layer helpers
        (:meth:`submit` / :meth:`execute`), the single-geometry helper
        (:meth:`submit_geometry`), and the plan helper (:meth:`submit_plan`)
        build on top of it.
        """
        return self.submit_request(
            process_id,
            inputs,
            SubmissionOptions(response_mode=response_mode, respond_async=respond_async),
        )

    def submit_raw(
        self,
        process_id: str,
        body: Mapping[str, Any],
        *,
        respond_async: bool = True,
    ) -> GeoprocessingJob:
        """Submit a pre-built OGC execute body (``{"inputs": ...}`` and friends).

        Use this when you already have a complete execution body -- for example
        the codemod's translated ``{"inputs", "outputs", "metadata"}`` payload --
        and want it forwarded verbatim rather than rebuilt from keyword inputs.
        """
        response = self.client._request(
            "POST",
            _execution_path(self.root, process_id),
            json_body=dict(body),
            headers=_async_prefer_header(respond_async),
        )
        return _job_from_response(response)

    # -- single-geometry primitive ----------------------------------------

    def submit_geometry(
        self,
        process_id: str,
        inputs: Mapping[str, Any],
        *,
        respond_async: bool = True,
    ) -> GeoprocessingJob:
        """Submit a single-geometry primitive process (one geometry in/out).

        A thin alias over :meth:`submit_inputs` that documents intent: callers
        pass the primitive inputs (for example a base64-WKB geometry plus
        ``srid``) rather than a layer reference.
        """
        return self.submit_inputs(process_id, inputs, respond_async=respond_async)

    def execute_geometry(
        self,
        process_id: str,
        inputs: Mapping[str, Any],
        *,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
        raise_on_failure: bool = True,
    ) -> JsonObject:
        """Run a single-geometry primitive to completion and return results."""
        job = self.submit_geometry(process_id, inputs)
        options = ExecutionOptions(wait=_owned_wait(poll_interval, timeout), raise_on_failure=raise_on_failure)
        return labelled_results(process_id, inputs, self._finish(job, options))

    # -- layer-ref-in -> layer-out ----------------------------------------

    def submit(
        self,
        process_id: str,
        layer: LayerReference,
        *,
        parameters: Mapping[str, Any] | None = None,
        respond_async: bool = True,
    ) -> GeoprocessingJob:
        """Submit a vector layer-scope process and return the (pending) job.

        ``layer`` is a :class:`LayerReference`; a ``geometry.*`` process gets the
        geometry of its one inline feature. ``parameters`` carries the
        process-specific options (for example ``{"distance": 100}`` for
        ``geometry.buffer`` or ``{"targetSrid": 3857}`` for
        ``conversion.feature-project``). A list of names is sent as
        comma-separated text, and a parameter that is ``None`` is left out.
        """
        inputs = _layer_inputs(process_id, layer, parameters)
        return self.submit_inputs(process_id, inputs, respond_async=respond_async)

    def execute(
        self,
        process_id: str,
        layer: LayerReference,
        *,
        parameters: Mapping[str, Any] | None = None,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
        raise_on_failure: bool = True,
    ) -> JsonObject:
        """Run a vector layer-scope process to completion and return the output.

        Submits the process (async job-style), polls to a terminal state, and
        returns the ``/results`` document. Raises :class:`GeoprocessingJobError`
        when the job fails. With ``raise_on_failure=False`` it returns the
        job's status document instead.
        """
        inputs = _layer_inputs(process_id, layer, parameters)
        job = self.submit_inputs(process_id, inputs)
        options = ExecutionOptions(wait=_owned_wait(poll_interval, timeout), raise_on_failure=raise_on_failure)
        return labelled_results(process_id, inputs, self._finish(job, options))

    def execute_dataframe(
        self,
        process_id: str,
        gdf: "gpd.GeoDataFrame",
        *,
        parameters: Mapping[str, Any] | None = None,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
    ) -> "gpd.GeoDataFrame":
        """Run a vector process over a GeoDataFrame and return a GeoDataFrame.

        The features are sent in the frame's own coordinate system, which needs an EPSG code. Other features that
        name no coordinate system are longitude and latitude. The result is in the system the process answers in,
        which is the frame's own unless a parameter asks for another.

        A ``geometry.*`` process that works on one geometry runs once for each row, and the result keeps the index and
        the other columns of the frame. ``timeout`` applies to the job of each run. The server does not finish a run
        whose geometry would be empty, such as a clip of a row outside the clip shape, so the call ends with
        :class:`GeoprocessingTimeoutError`; leave such rows out or use :meth:`clip`. Requires the ``geopandas`` extra.
        """
        request = DataframeRequest(process_id, gdf, parameters)
        wait = _owned_wait(poll_interval, timeout)
        run = self._run_row if request.is_per_row else self._run_job
        return request.frame_from([run(process_id, inputs, wait) for inputs in request.inputs])

    def _run_job(self, process_id: str, inputs: Mapping[str, Any], wait: WaitOptions) -> JsonObject:
        return self._finish(self.submit_request(process_id, inputs), ExecutionOptions(wait=wait))

    def _run_row(self, process_id: str, inputs: Mapping[str, Any], wait: WaitOptions) -> JsonObject:
        """Run a short process in one request, which is several times faster than a job, or as a job if that fails."""
        if wait.timeout is not None and wait.timeout < SYNC_EXECUTION_WINDOW:
            return self._run_job(process_id, inputs, wait)
        try:
            job = self.submit_request(process_id, inputs, SubmissionOptions(respond_async=False))
        except HonuaError as error:
            if not is_unanswered_execution(error):
                raise
            return self._run_job(process_id, inputs, wait)
        return self._finish(job, ExecutionOptions(wait=wait))

    # -- raster result interop --------------------------------------------

    def result_raster_bytes(self, results: Mapping[str, Any]) -> bytes:
        """Return the GeoTIFF bytes of a results document's raster output.

        Selects the raster output (see
        :func:`honua_sdk.raster.find_raster_output`), decoding an inline base64
        ``value`` or fetching a same-origin ``href`` through the bound client.
        A foreign origin is refused. Raises
        :class:`~honua_sdk.errors.HonuaError` when no usable raster output is
        present.
        """
        from .raster import find_raster_output, inline_raster_bytes, raster_href

        member = find_raster_output(results)
        inline = inline_raster_bytes(member)
        if inline is not None:
            return inline
        href = raster_href(member)
        if href:
            data_uri = data_uri_bytes(href)
            if data_uri is not None:
                return data_uri
            return fetch_result_href_sync(self.client, href, self._approved_artifact_origins)
        raise HonuaError("Raster output has neither an inline value nor an href to fetch.")

    def result_to_rasterio(self, results: Mapping[str, Any]) -> "rasterio.io.DatasetReader":
        """Open a results document's raster output as a :mod:`rasterio` dataset.

        Requires the ``raster`` extra (``pip install honua-sdk[raster]``).
        """
        from .raster import open_geotiff

        return open_geotiff(self.result_raster_bytes(results))

    def result_to_xarray(self, results: Mapping[str, Any]) -> "xarray.DataArray":
        """Convert a results document's raster output to an :class:`xarray.DataArray`.

        Requires the ``raster`` extra (``pip install honua-sdk[raster]``).
        """
        from .raster import geotiff_to_xarray

        return geotiff_to_xarray(self.result_raster_bytes(results))

    def execute_raster(
        self,
        process_id: str,
        layer: LayerReference | RasterReference,
        *,
        parameters: Mapping[str, Any] | None = None,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
    ) -> "xarray.DataArray":
        """Run a raster-producing process and return the output as an xarray array.

        *layer* is a :class:`RasterReference` for a process that reads a raster. Requires the ``raster`` extra.
        """
        if isinstance(layer, RasterReference):
            raster = self.execute_raster_process(
                process_id, layer, parameters=parameters, poll_interval=poll_interval, timeout=timeout
            )
            return self.result_to_xarray(raster)
        result = self.execute(
            process_id,
            layer,
            parameters=parameters,
            poll_interval=poll_interval,
            timeout=timeout,
        )
        return self.result_to_xarray(result)

    # -- raster-ref-in (surface/raster tools) -----------------------------

    def submit_raster_process(
        self,
        process_id: str,
        raster: RasterReference,
        *,
        zones: LayerReference | None = None,
        parameters: Mapping[str, Any] | None = None,
        plan_id: str | None = None,
        respond_async: bool = True,
    ) -> GeoprocessingJob:
        """Submit a raster/surface process and return the (pending) job.

        ``raster`` is a :class:`RasterReference` (inline GeoTIFF ``source`` or a
        server-resolved ``layerId`` / ``rasterId``); ``zones`` is an optional
        inline-GeoJSON :class:`LayerReference` of zone polygons for
        ``raster.zonal-statistics``; ``parameters`` carries process options (for
        example ``{"units": "degrees"}`` for ``surface.slope``).

        The call is submitted as a single ``geoprocess`` step inside the
        ``plan`` of the canonical ``honua-geoprocessing`` process. Pass ``plan_id`` to override the generated id.
        """
        inputs = _raster_process_inputs(raster, zones, parameters)
        plan = _raster_plan(process_id, inputs, plan_id or _default_plan_id(process_id))
        return self.submit_plan(plan, respond_async=respond_async)

    def execute_raster_process(
        self,
        process_id: str,
        raster: RasterReference,
        *,
        zones: LayerReference | None = None,
        parameters: Mapping[str, Any] | None = None,
        plan_id: str | None = None,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
        raise_on_failure: bool = True,
    ) -> JsonObject:
        """Run a raster/surface process to completion and return the results document.

        Same ergonomics as :meth:`execute` for vector processes: submits (as an
        auto-wrapped single-step plan), polls to a terminal state, and returns
        the ``/results`` document. The output ``kind`` varies by tool (``Raster``
        for most, ``FeatureLayer`` for ``surface.contour``, ``Table`` for
        ``raster.zonal-statistics``, ``Scalar`` for
        ``raster.statistics``/``raster.histogram``); pass the returned document to
        :meth:`consume_result` to get the corresponding Python object without
        knowing the kind in advance.
        """
        inputs = _raster_process_inputs(raster, zones, parameters)
        plan = _raster_plan(process_id, inputs, plan_id or _default_plan_id(process_id))
        return self.execute_plan(
            plan,
            poll_interval=poll_interval,
            timeout=timeout,
            raise_on_failure=raise_on_failure,
        )

    # -- kind-routed result consumption -----------------------------------

    def _result_json_value(self, results: Mapping[str, Any]) -> Any:
        """Parse a ``Table``/``Scalar`` output's JSON value from a results document."""
        member = _primary_output_member(results) or _sniff_output_member(results) or results
        data = _output_json_bytes(member)
        if data is None:
            href = member.get("href")
            if isinstance(href, str) and href and not href.startswith("data:"):
                data = fetch_result_href_sync(self.client, href, self._approved_artifact_origins)
        if data is None:
            value = member.get("value")
            if isinstance(value, (dict, list)):
                return value
            raise HonuaError("Table/Scalar output has no decodable JSON payload.")
        return decode_json_payload(data, "JSON output")

    def _result_feature_collection(self, results: Mapping[str, Any]) -> JsonObject:
        """Select a results document's FeatureCollection output.

        Pure selection plus, only when the pure attempt comes up empty, a live
        ``href`` fetch through the bound client -- no geopandas needed.
        :meth:`_result_geodataframe` is the thin geopandas-dependent conversion
        built on top of this.
        """
        found = _feature_collection_from_output(results)
        if found is not None:
            return found
        href = _fetchable_output_href(results)
        if href is not None:
            raw = fetch_result_href_sync(self.client, href, self._approved_artifact_origins)
            collection = as_feature_collection(decode_json_payload(raw, "feature collection"))
            if collection is not None:
                return collection
        raise HonuaError(
            "Geoprocessing results document does not contain a FeatureCollection output; "
            f"got output keys {sorted(results)!r}."
        )

    def result_feature_collection(self, results: Mapping[str, Any]) -> JsonObject:
        """Retrieve a GeoJSON feature output from *results* as a ``FeatureCollection``."""
        return self._result_feature_collection(results)

    def result_committed_sink(self, results: Mapping[str, Any]) -> CommittedSinkReceipt:
        """Decode a :class:`CommittedSinkReceipt` from a sink results document."""
        inline = _inline_committed_sink_receipt(results)
        if inline is not None:
            return inline
        payload = self._result_json_value(results)
        if isinstance(payload, Mapping):
            return CommittedSinkReceipt.from_payload(payload)
        raise HonuaError("Geoprocessing result does not contain a committed sink receipt.")

    def _result_geodataframe(self, results: Mapping[str, Any]) -> "gpd.GeoDataFrame":
        """Parse a ``FeatureLayer`` output to a GeoDataFrame (requires geopandas)."""
        from .geopandas import ogc_features_to_geodataframe

        return ogc_features_to_geodataframe(self._result_feature_collection(results))

    def _consume_feature_layer(self, results: Mapping[str, Any]) -> Any:
        receipt = _inline_committed_sink_receipt(results)
        if receipt is not None:
            return receipt
        found = _feature_collection_from_output(results)
        if found is not None:
            from .geopandas import ogc_features_to_geodataframe

            return ogc_features_to_geodataframe(found)
        href = _fetchable_output_href(results)
        if href is None:
            raise _missing_feature_collection_error(results)
        decoded = _decode_fetched_feature_layer(
            fetch_result_href_sync(self.client, href, self._approved_artifact_origins),
            results,
        )
        if isinstance(decoded, CommittedSinkReceipt):
            return decoded
        from .geopandas import ogc_features_to_geodataframe

        return ogc_features_to_geodataframe(decoded)

    def consume_result(self, results: Mapping[str, Any]) -> Any:
        """Route a results document to the Python object matching its output kind.

        * ``Raster`` -> :class:`xarray.DataArray` (via :meth:`result_to_xarray`).
        * ``FeatureLayer`` -> :class:`CommittedSinkReceipt` when carrying a sink
          commit receipt, otherwise a :class:`geopandas.GeoDataFrame`.
        * ``Table`` / ``Scalar`` -> the parsed JSON value (``dict`` / ``list``).
        * undeclared kind -> sniffed, in priority order: raster, then feature
          collection, then a plain JSON value.
        """
        kind = results_kind(results)
        if kind == "Raster":
            return self.result_to_xarray(results)
        if kind == "FeatureLayer":
            return self._consume_feature_layer(results)
        if kind in ("Table", "Scalar"):
            return self._result_json_value(results)
        if kind is not None:
            raise HonuaError(f"Unsupported results kind {kind!r}.")
        from .raster import find_raster_output

        try:
            find_raster_output(results)
        except HonuaError:
            pass
        else:
            return self.result_to_xarray(results)
        if _has_legacy_feature_collection(results):
            return self._result_geodataframe(results)
        return self._result_json_value(results)

    # -- canonical multi-step plan & governed persistence -----------------

    def submit_plan(
        self,
        plan: Mapping[str, Any],
        *,
        respond_async: bool = True,
        idempotency_key: str | None = None,
    ) -> GeoprocessingJob:
        """Submit a multi-step analysis ``plan`` to the canonical process."""
        return self.submit_request(
            CANONICAL_PROCESS_ID,
            _plan_inputs(plan),
            SubmissionOptions(respond_async=respond_async, idempotency_key=idempotency_key),
        )

    def submit_persist_layer(
        self,
        source: LayerReference | ArtifactReference,
        destination: LayerDestination,
        options: SubmissionOptions | None = None,
    ) -> GeoprocessingJob:
        """Submit ``sink.honua-layer`` to persist *source* into *destination*."""
        inputs = build_sink_inputs(source, destination)
        with requiring_catalog_sink():
            return self.submit_request(SINK_HONUA_LAYER_PROCESS_ID, inputs, options)

    def _require_catalog_sink(self) -> None:
        with requiring_catalog_sink():
            self.describe(SINK_HONUA_LAYER_PROCESS_ID)

    def _layer_srid(self, layer: StorageLayerId) -> int:
        """Read the coordinate system in which the server stores a catalog layer."""
        path = f"/ogc/features/collections/{layer}"
        return _storage_srid(self.client._request_json("GET", path))

    def persist_layer(
        self,
        source: LayerReference | ArtifactReference,
        destination: LayerDestination,
        options: ExecutionOptions | None = None,
    ) -> CommittedSinkReceipt:
        """Persist *source* into *destination* and return its :class:`CommittedSinkReceipt`.

        Raises :class:`~honua_sdk.errors.HonuaCapabilityNotSupportedError` when the server does not offer
        ``sink.honua-layer`` to clients, and :class:`GeoprocessingJobError` whenever the job fails, because a failed
        job has no receipt to return.
        """
        opts = options or ExecutionOptions()
        job = self.submit_persist_layer(source, destination, opts.submission)
        terminal = self.wait_for_job(job, opts.wait)
        if not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return self._receipt_of(terminal, self._results_of(terminal))

    def execute_plan(
        self,
        plan: Mapping[str, Any],
        *,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
        raise_on_failure: bool = True,
    ) -> JsonObject:
        """Submit a multi-step plan to completion and return the results."""
        job = self.submit_plan(plan)
        wait = _owned_wait(poll_interval, timeout)
        return self._finish(job, ExecutionOptions(wait=wait, raise_on_failure=raise_on_failure))

    # -- job lifecycle -----------------------------------------------------

    def job(self, job_id: str) -> GeoprocessingJob:
        """Get the current status for a job."""
        payload = self.client._request_json("GET", _job_path(self.root, job_id))
        return GeoprocessingJob.from_status_info(payload)

    def results(self, job_id: str | GeoprocessingJob) -> JsonObject:
        """Fetch durable outputs or return a synchronous execution's inline outputs."""
        if isinstance(job_id, GeoprocessingJob):
            if job_id.inline_results is not None:
                return labelled_by_process(dict(job_id.inline_results))
            job_id = job_id.job_id
        if not job_id:
            raise ValueError("A durable job id or a GeoprocessingJob with inline results is required.")
        return labelled_by_process(self.client._request_json("GET", _job_results_path(self.root, job_id)))

    def jobs(self) -> JsonObject:
        """List submitted jobs."""
        return self.client._request_json("GET", f"{self.root}/jobs")

    def dismiss_job(self, job_id: str) -> DismissOutcome:
        """Request job cancellation and return its truthful :class:`DismissOutcome`.

        Distinguishes a requested cancellation (HTTP 202 / non-terminal status)
        from a confirmed terminal ``dismissed`` state (HTTP 200).
        """
        response = self.client._request("DELETE", _job_path(self.root, job_id))
        return _dismiss_outcome_from_response(job_id, response)

    def dismiss(self, job_id: str) -> None:
        """Dismiss (cancel/forget) a job."""
        self.dismiss_job(job_id)

    def _safe_dismiss(self, job_id: str) -> DismissOutcome | None:
        """Best-effort :meth:`dismiss_job`; never raises (cleanup-only path)."""
        if not job_id:
            return None
        try:
            return self.dismiss_job(job_id)
        except (HonuaError, httpx.HTTPError, ValueError):
            _LOGGER.debug(
                "Failed to dismiss geoprocessing job %r during cleanup.",
                job_id,
                exc_info=True,
            )
            return None

    def wait_for_job(
        self,
        job: GeoprocessingJob | str,
        options: WaitOptions | None = None,
    ) -> GeoprocessingJob:
        """Poll a job until it reaches a terminal status or *options.timeout* expires.

        Raises :class:`GeoprocessingTimeoutError` carrying recoverable ``job_id``,
        last observed ``job``, and any ``dismiss_outcome`` when the client deadline
        elapses. When ``options.dismiss_on_timeout`` is ``False`` (the default),
        the job keeps running so callers can reconnect by ``exc.job_id``.
        """
        opts = options or WaitOptions()
        job_id = job.job_id if isinstance(job, GeoprocessingJob) else str(job)
        current = job if isinstance(job, GeoprocessingJob) else self.job(job_id)
        deadline = None if opts.timeout is None else time.monotonic() + opts.timeout
        poll_delay = _initial_poll_delay(opts.poll_interval)
        while not current.is_terminal:
            sleep_delay = poll_delay
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    outcome = self._safe_dismiss(job_id) if opts.dismiss_on_timeout else None
                    raise GeoprocessingTimeoutError(current, opts, outcome)
                sleep_delay = min(sleep_delay, remaining)
            time.sleep(sleep_delay)
            with reading_job(current):
                current = self.job(job_id)
            poll_delay = _next_poll_delay(poll_delay)
        return current

    def wait(
        self,
        job: GeoprocessingJob | str,
        *,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
    ) -> GeoprocessingJob:
        """Poll a job until it reaches a terminal status (or ``timeout``).

        On timeout the pending server job is best-effort dismissed before
        :class:`GeoprocessingTimeoutError` (a :class:`TimeoutError` subclass)
        propagates so it is not left orphaned. Use :meth:`wait_for_job` with
        ``WaitOptions(dismiss_on_timeout=False)`` when reconnecting later.
        """
        return self.wait_for_job(
            job,
            WaitOptions(poll_interval=poll_interval, timeout=timeout, dismiss_on_timeout=True),
        )


class AsyncHonuaGeoprocessing(_AsyncFluentGeoprocessingMixin):
    """Asynchronous geoprocessing client built on OGC API Processes."""

    root = "/ogc/processes"

    def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
        if opts.raise_on_failure and not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return terminal

    async def _finish(self, job: GeoprocessingJob, options: ExecutionOptions) -> JsonObject:
        """Wait for *job* and return its outputs, or its status document when a failure must not raise."""
        terminal = self._ensure_succeeded(await self.wait_for_job(job, options.wait), options)
        return await self._results_of(terminal) if terminal.succeeded else dict(terminal.raw)

    async def _results_of(self, terminal: GeoprocessingJob) -> JsonObject:
        with reading_job(terminal):
            return await self.results(terminal)

    async def _receipt_of(self, terminal: GeoprocessingJob, results: JsonObject) -> CommittedSinkReceipt:
        with reading_job(terminal):
            return await self.result_committed_sink(results)

    def __init__(
        self,
        client: SupportsAsyncRequest,
        *,
        approved_artifact_origins: Sequence[str] = (),
    ) -> None:
        self.client = client
        self._approved_artifact_origins = normalize_approved_origins(approved_artifact_origins)

    def with_approved_artifact_origins(self, origins: Sequence[str]) -> "AsyncHonuaGeoprocessing":
        """Return an async client that also honors signed artifact URLs on *origins*.

        Approved off-origin downloads never forward Honua credentials and refuse
        HTTP redirects.
        """
        return AsyncHonuaGeoprocessing(self.client, approved_artifact_origins=origins)

    # -- discovery ---------------------------------------------------------

    async def processes(self) -> JsonObject:
        """List the available processes."""
        return await self.client._request_json("GET", _processes_path(self.root))

    async def describe(self, process_id: str) -> JsonObject:
        """Describe one process (inputs, outputs, job-control options)."""
        return await self.client._request_json("GET", _process_path(self.root, process_id))

    # -- raw execution -----------------------------------------------------

    async def submit_inputs(
        self,
        process_id: str,
        inputs: Mapping[str, Any],
        *,
        response_mode: str | None = "document",
        respond_async: bool = True,
    ) -> GeoprocessingJob:
        """Submit a process with an explicit ``inputs`` bag and return the job."""
        return await self.submit_request(
            process_id,
            inputs,
            SubmissionOptions(response_mode=response_mode, respond_async=respond_async),
        )

    async def submit_request(
        self,
        process_id: str,
        inputs: Mapping[str, Any],
        options: SubmissionOptions | None = None,
    ) -> GeoprocessingJob:
        """Submit a process with explicit inputs and typed :class:`SubmissionOptions`."""
        opts = options or SubmissionOptions()
        payload = _execute_payload(
            inputs,
            response_mode=opts.response_mode,
            outputs=opts.outputs,
        )
        response = await self.client._request(
            "POST",
            _execution_path(self.root, process_id),
            json_body=payload,
            headers=_async_prefer_header(opts.respond_async),
            idempotency_key=validate_idempotency_key(opts.idempotency_key),
        )
        return _job_from_response(response)

    async def submit_raw(
        self,
        process_id: str,
        body: Mapping[str, Any],
        *,
        respond_async: bool = True,
    ) -> GeoprocessingJob:
        """Submit a pre-built OGC execute body (``{"inputs": ...}`` and friends)."""
        response = await self.client._request(
            "POST",
            _execution_path(self.root, process_id),
            json_body=dict(body),
            headers=_async_prefer_header(respond_async),
        )
        return _job_from_response(response)

    # -- single-geometry primitive ----------------------------------------

    async def submit_geometry(
        self,
        process_id: str,
        inputs: Mapping[str, Any],
        *,
        respond_async: bool = True,
    ) -> GeoprocessingJob:
        """Submit a single-geometry primitive process (one geometry in/out)."""
        return await self.submit_inputs(process_id, inputs, respond_async=respond_async)

    async def execute_geometry(
        self,
        process_id: str,
        inputs: Mapping[str, Any],
        *,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
        raise_on_failure: bool = True,
    ) -> JsonObject:
        """Run a single-geometry primitive to completion and return results."""
        job = await self.submit_geometry(process_id, inputs)
        options = ExecutionOptions(wait=_owned_wait(poll_interval, timeout), raise_on_failure=raise_on_failure)
        return labelled_results(process_id, inputs, await self._finish(job, options))

    # -- layer-ref-in -> layer-out ----------------------------------------

    async def submit(
        self,
        process_id: str,
        layer: LayerReference,
        *,
        parameters: Mapping[str, Any] | None = None,
        respond_async: bool = True,
    ) -> GeoprocessingJob:
        """Submit a vector layer-scope process and return the (pending) job."""
        inputs = _layer_inputs(process_id, layer, parameters)
        return await self.submit_inputs(process_id, inputs, respond_async=respond_async)

    async def execute(
        self,
        process_id: str,
        layer: LayerReference,
        *,
        parameters: Mapping[str, Any] | None = None,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
        raise_on_failure: bool = True,
    ) -> JsonObject:
        """Run a vector layer-scope process to completion and return the output."""
        inputs = _layer_inputs(process_id, layer, parameters)
        job = await self.submit_inputs(process_id, inputs)
        options = ExecutionOptions(wait=_owned_wait(poll_interval, timeout), raise_on_failure=raise_on_failure)
        return labelled_results(process_id, inputs, await self._finish(job, options))

    async def execute_dataframe(
        self,
        process_id: str,
        gdf: "gpd.GeoDataFrame",
        *,
        parameters: Mapping[str, Any] | None = None,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
    ) -> "gpd.GeoDataFrame":
        """Run a vector process over a GeoDataFrame and return a GeoDataFrame."""
        request = DataframeRequest(process_id, gdf, parameters)
        wait = _owned_wait(poll_interval, timeout)
        run = self._run_row if request.is_per_row else self._run_job
        return request.frame_from([await run(process_id, inputs, wait) for inputs in request.inputs])

    async def _run_job(self, process_id: str, inputs: Mapping[str, Any], wait: WaitOptions) -> JsonObject:
        return await self._finish(await self.submit_request(process_id, inputs), ExecutionOptions(wait=wait))

    async def _run_row(self, process_id: str, inputs: Mapping[str, Any], wait: WaitOptions) -> JsonObject:
        """Run a short process in one request, which is several times faster than a job, or as a job if that fails."""
        if wait.timeout is not None and wait.timeout < SYNC_EXECUTION_WINDOW:
            return await self._run_job(process_id, inputs, wait)
        try:
            job = await self.submit_request(process_id, inputs, SubmissionOptions(respond_async=False))
        except HonuaError as error:
            if not is_unanswered_execution(error):
                raise
            return await self._run_job(process_id, inputs, wait)
        return await self._finish(job, ExecutionOptions(wait=wait))

    # -- raster result interop --------------------------------------------

    async def result_raster_bytes(self, results: Mapping[str, Any]) -> bytes:
        """Return the GeoTIFF bytes of a results document's raster output."""
        from .raster import find_raster_output, inline_raster_bytes, raster_href

        member = find_raster_output(results)
        inline = inline_raster_bytes(member)
        if inline is not None:
            return inline
        href = raster_href(member)
        if href:
            data_uri = data_uri_bytes(href)
            if data_uri is not None:
                return data_uri
            return await fetch_result_href_async(self.client, href, self._approved_artifact_origins)
        raise HonuaError("Raster output has neither an inline value nor an href to fetch.")

    async def result_to_rasterio(self, results: Mapping[str, Any]) -> "rasterio.io.DatasetReader":
        """Open a results document's raster output as a :mod:`rasterio` dataset.

        Requires the ``raster`` extra (``pip install honua-sdk[raster]``).
        """
        from .raster import open_geotiff

        return open_geotiff(await self.result_raster_bytes(results))

    async def result_to_xarray(self, results: Mapping[str, Any]) -> "xarray.DataArray":
        """Convert a results document's raster output to an :class:`xarray.DataArray`.

        Requires the ``raster`` extra (``pip install honua-sdk[raster]``).
        """
        from .raster import geotiff_to_xarray

        return geotiff_to_xarray(await self.result_raster_bytes(results))

    async def execute_raster(
        self,
        process_id: str,
        layer: LayerReference | RasterReference,
        *,
        parameters: Mapping[str, Any] | None = None,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
    ) -> "xarray.DataArray":
        """Run a raster-producing process and return the output as an xarray array.

        *layer* is a :class:`RasterReference` for a process that reads a raster. Requires the ``raster`` extra.
        """
        if isinstance(layer, RasterReference):
            raster = await self.execute_raster_process(
                process_id, layer, parameters=parameters, poll_interval=poll_interval, timeout=timeout
            )
            return await self.result_to_xarray(raster)
        result = await self.execute(
            process_id,
            layer,
            parameters=parameters,
            poll_interval=poll_interval,
            timeout=timeout,
        )
        return await self.result_to_xarray(result)

    # -- raster-ref-in (surface/raster tools) -----------------------------

    async def submit_raster_process(
        self,
        process_id: str,
        raster: RasterReference,
        *,
        zones: LayerReference | None = None,
        parameters: Mapping[str, Any] | None = None,
        plan_id: str | None = None,
        respond_async: bool = True,
    ) -> GeoprocessingJob:
        """Submit a raster/surface process and return the (pending) job.

        Async twin of :meth:`HonuaGeoprocessing.submit_raster_process`; the call
        is submitted as a single ``geoprocess`` step inside the ``plan`` of the
        canonical ``honua-geoprocessing`` process.
        """
        inputs = _raster_process_inputs(raster, zones, parameters)
        plan = _raster_plan(process_id, inputs, plan_id or _default_plan_id(process_id))
        return await self.submit_plan(plan, respond_async=respond_async)

    async def execute_raster_process(
        self,
        process_id: str,
        raster: RasterReference,
        *,
        zones: LayerReference | None = None,
        parameters: Mapping[str, Any] | None = None,
        plan_id: str | None = None,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
        raise_on_failure: bool = True,
    ) -> JsonObject:
        """Run a raster/surface process to completion and return the results document.

        Async twin of :meth:`HonuaGeoprocessing.execute_raster_process`. Pass the
        returned document to :meth:`consume_result` to get the corresponding
        Python object for whatever ``kind`` the tool produced.
        """
        inputs = _raster_process_inputs(raster, zones, parameters)
        plan = _raster_plan(process_id, inputs, plan_id or _default_plan_id(process_id))
        return await self.execute_plan(
            plan,
            poll_interval=poll_interval,
            timeout=timeout,
            raise_on_failure=raise_on_failure,
        )

    # -- kind-routed result consumption -----------------------------------

    async def _result_json_value(self, results: Mapping[str, Any]) -> Any:
        """Parse a ``Table``/``Scalar`` output's JSON value from a results document."""
        member = _primary_output_member(results) or _sniff_output_member(results) or results
        data = _output_json_bytes(member)
        if data is None:
            href = member.get("href")
            if isinstance(href, str) and href and not href.startswith("data:"):
                data = await fetch_result_href_async(self.client, href, self._approved_artifact_origins)
        if data is None:
            value = member.get("value")
            if isinstance(value, (dict, list)):
                return value
            raise HonuaError("Table/Scalar output has no decodable JSON payload.")
        return decode_json_payload(data, "JSON output")

    async def _result_feature_collection(self, results: Mapping[str, Any]) -> JsonObject:
        """Select a results document's FeatureCollection output.

        Pure selection plus, only when the pure attempt comes up empty, a live
        ``href`` fetch through the bound client -- no geopandas needed.
        :meth:`_result_geodataframe` is the thin geopandas-dependent conversion
        built on top of this.
        """
        found = _feature_collection_from_output(results)
        if found is not None:
            return found
        href = _fetchable_output_href(results)
        if href is not None:
            raw = await fetch_result_href_async(self.client, href, self._approved_artifact_origins)
            collection = as_feature_collection(decode_json_payload(raw, "feature collection"))
            if collection is not None:
                return collection
        raise HonuaError(
            "Geoprocessing results document does not contain a FeatureCollection output; "
            f"got output keys {sorted(results)!r}."
        )

    async def result_feature_collection(self, results: Mapping[str, Any]) -> JsonObject:
        """Retrieve a GeoJSON feature output from *results* as a ``FeatureCollection``."""
        return await self._result_feature_collection(results)

    async def result_committed_sink(self, results: Mapping[str, Any]) -> CommittedSinkReceipt:
        """Decode a :class:`CommittedSinkReceipt` from a sink results document."""
        inline = _inline_committed_sink_receipt(results)
        if inline is not None:
            return inline
        payload = await self._result_json_value(results)
        if isinstance(payload, Mapping):
            return CommittedSinkReceipt.from_payload(payload)
        raise HonuaError("Geoprocessing result does not contain a committed sink receipt.")

    async def _result_geodataframe(self, results: Mapping[str, Any]) -> "gpd.GeoDataFrame":
        """Parse a ``FeatureLayer`` output to a GeoDataFrame (requires geopandas)."""
        from .geopandas import ogc_features_to_geodataframe

        return ogc_features_to_geodataframe(await self._result_feature_collection(results))

    async def _consume_feature_layer(self, results: Mapping[str, Any]) -> Any:
        receipt = _inline_committed_sink_receipt(results)
        if receipt is not None:
            return receipt
        found = _feature_collection_from_output(results)
        if found is not None:
            from .geopandas import ogc_features_to_geodataframe

            return ogc_features_to_geodataframe(found)
        href = _fetchable_output_href(results)
        if href is None:
            raise _missing_feature_collection_error(results)
        decoded = _decode_fetched_feature_layer(
            await fetch_result_href_async(self.client, href, self._approved_artifact_origins),
            results,
        )
        if isinstance(decoded, CommittedSinkReceipt):
            return decoded
        from .geopandas import ogc_features_to_geodataframe

        return ogc_features_to_geodataframe(decoded)

    async def consume_result(self, results: Mapping[str, Any]) -> Any:
        """Route a results document to the Python object matching its output kind.

        Async twin of :meth:`HonuaGeoprocessing.consume_result`: ``Raster`` ->
        :class:`xarray.DataArray`, ``FeatureLayer`` -> :class:`CommittedSinkReceipt`
        or GeoDataFrame, ``Table``/``Scalar`` -> parsed JSON, undeclared kind ->
        sniffed.
        """
        kind = results_kind(results)
        if kind == "Raster":
            return await self.result_to_xarray(results)
        if kind == "FeatureLayer":
            return await self._consume_feature_layer(results)
        if kind in ("Table", "Scalar"):
            return await self._result_json_value(results)
        if kind is not None:
            raise HonuaError(f"Unsupported results kind {kind!r}.")
        from .raster import find_raster_output

        try:
            find_raster_output(results)
        except HonuaError:
            pass
        else:
            return await self.result_to_xarray(results)
        if _has_legacy_feature_collection(results):
            return await self._result_geodataframe(results)
        return await self._result_json_value(results)

    # -- canonical multi-step plan & governed persistence -----------------

    async def submit_plan(
        self,
        plan: Mapping[str, Any],
        *,
        respond_async: bool = True,
        idempotency_key: str | None = None,
    ) -> GeoprocessingJob:
        """Submit a multi-step analysis ``plan`` to the canonical process."""
        return await self.submit_request(
            CANONICAL_PROCESS_ID,
            _plan_inputs(plan),
            SubmissionOptions(respond_async=respond_async, idempotency_key=idempotency_key),
        )

    async def submit_persist_layer(
        self,
        source: LayerReference | ArtifactReference,
        destination: LayerDestination,
        options: SubmissionOptions | None = None,
    ) -> GeoprocessingJob:
        """Submit ``sink.honua-layer`` to persist *source* into *destination*."""
        inputs = build_sink_inputs(source, destination)
        with requiring_catalog_sink():
            return await self.submit_request(SINK_HONUA_LAYER_PROCESS_ID, inputs, options)

    async def _require_catalog_sink(self) -> None:
        with requiring_catalog_sink():
            await self.describe(SINK_HONUA_LAYER_PROCESS_ID)

    async def _layer_srid(self, layer: StorageLayerId) -> int:
        """Read the coordinate system in which the server stores a catalog layer."""
        path = f"/ogc/features/collections/{layer}"
        return _storage_srid(await self.client._request_json("GET", path))

    async def persist_layer(
        self,
        source: LayerReference | ArtifactReference,
        destination: LayerDestination,
        options: ExecutionOptions | None = None,
    ) -> CommittedSinkReceipt:
        """Persist *source* into *destination* and return its :class:`CommittedSinkReceipt`.

        Raises :class:`~honua_sdk.errors.HonuaCapabilityNotSupportedError` when the server does not offer
        ``sink.honua-layer`` to clients, and :class:`GeoprocessingJobError` whenever the job fails, because a failed
        job has no receipt to return.
        """
        opts = options or ExecutionOptions()
        job = await self.submit_persist_layer(source, destination, opts.submission)
        terminal = await self.wait_for_job(job, opts.wait)
        if not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return await self._receipt_of(terminal, await self._results_of(terminal))

    async def execute_plan(
        self,
        plan: Mapping[str, Any],
        *,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
        raise_on_failure: bool = True,
    ) -> JsonObject:
        """Submit a multi-step plan to completion and return the results."""
        job = await self.submit_plan(plan)
        wait = _owned_wait(poll_interval, timeout)
        return await self._finish(job, ExecutionOptions(wait=wait, raise_on_failure=raise_on_failure))

    # -- job lifecycle -----------------------------------------------------

    async def job(self, job_id: str) -> GeoprocessingJob:
        """Get the current status for a job."""
        payload = await self.client._request_json("GET", _job_path(self.root, job_id))
        return GeoprocessingJob.from_status_info(payload)

    async def results(self, job_id: str | GeoprocessingJob) -> JsonObject:
        """Fetch durable outputs or return a synchronous execution's inline outputs."""
        if isinstance(job_id, GeoprocessingJob):
            if job_id.inline_results is not None:
                return labelled_by_process(dict(job_id.inline_results))
            job_id = job_id.job_id
        if not job_id:
            raise ValueError("A durable job id or a GeoprocessingJob with inline results is required.")
        return labelled_by_process(await self.client._request_json("GET", _job_results_path(self.root, job_id)))

    async def jobs(self) -> JsonObject:
        """List submitted jobs."""
        return await self.client._request_json("GET", f"{self.root}/jobs")

    async def dismiss_job(self, job_id: str) -> DismissOutcome:
        """Request job cancellation and return its truthful :class:`DismissOutcome`."""
        response = await self.client._request("DELETE", _job_path(self.root, job_id))
        return _dismiss_outcome_from_response(job_id, response)

    async def dismiss(self, job_id: str) -> None:
        """Dismiss (cancel/forget) a job."""
        await self.dismiss_job(job_id)

    async def _safe_dismiss(self, job_id: str) -> DismissOutcome | None:
        """Best-effort :meth:`dismiss_job`; never raises (cleanup-only path)."""
        if not job_id:
            return None
        try:
            return await self.dismiss_job(job_id)
        except (HonuaError, httpx.HTTPError, ValueError):
            _LOGGER.debug(
                "Failed to dismiss geoprocessing job %r during cleanup.",
                job_id,
                exc_info=True,
            )
            return None

    async def wait_for_job(
        self,
        job: GeoprocessingJob | str,
        options: WaitOptions | None = None,
    ) -> GeoprocessingJob:
        """Poll a job until it reaches a terminal status or *options.timeout* expires.

        Raises :class:`GeoprocessingTimeoutError` carrying recoverable ``job_id``,
        last observed ``job``, and any ``dismiss_outcome``. Best-effort dismisses
        when the awaiting task is cancelled, unless ``options.dismiss_on_cancel`` is False,
        and on timeout when ``options.dismiss_on_timeout`` is True.
        """
        import anyio

        opts = options or WaitOptions()
        job_id = job.job_id if isinstance(job, GeoprocessingJob) else str(job)
        current = job if isinstance(job, GeoprocessingJob) else await self.job(job_id)
        deadline = None if opts.timeout is None else time.monotonic() + opts.timeout
        poll_delay = _initial_poll_delay(opts.poll_interval)
        try:
            while not current.is_terminal:
                sleep_delay = poll_delay
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        outcome = (
                            await self._safe_dismiss(job_id) if opts.dismiss_on_timeout else None
                        )
                        raise GeoprocessingTimeoutError(current, opts, outcome)
                    sleep_delay = min(sleep_delay, remaining)
                await anyio.sleep(sleep_delay)
                with reading_job(current):
                    current = await self.job(job_id)
                poll_delay = _next_poll_delay(poll_delay)
        except anyio.get_cancelled_exc_class():
            if opts.dismiss_on_cancel:
                await self._safe_dismiss(job_id)
            raise
        return current

    async def wait(
        self,
        job: GeoprocessingJob | str,
        *,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
    ) -> GeoprocessingJob:
        """Poll a job until it reaches a terminal status (or ``timeout``).

        On timeout — or when the awaiting task is cancelled — the pending server
        job is best-effort dismissed before the exception propagates.
        """
        return await self.wait_for_job(
            job,
            WaitOptions(poll_interval=poll_interval, timeout=timeout, dismiss_on_timeout=True),
        )
