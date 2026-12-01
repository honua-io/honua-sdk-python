"""First-class geoprocessing (GP) clients for Honua Server.

Honua exposes geoprocessing through **OGC API Processes**. On the reconciled
server (honua-server #1228 / #1185) a process execution is:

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
  inline GeoJSON ``FeatureCollection`` plus process parameters; single-geometry
  primitives take a base64/WKT geometry plus a ``srid``. Reach the layer-scope
  path with :meth:`HonuaGeoprocessing.execute` (submit + poll-to-terminal +
  fetch results) or :meth:`HonuaGeoprocessing.submit` (async submit returning a
  pollable :class:`GeoprocessingJob`).
* **The canonical ``honua-geoprocessing`` process**: accepts a ``plan`` input —
  a multi-step analysis plan (a DAG of process-node steps with input bindings).
  This is how multi-step geoprocessing is expressed *today* over the OGC
  Processes surface; submit it with :meth:`HonuaGeoprocessing.execute_plan`.

.. note::

   Vector catalog layers (``layerId`` with typed selection/filter and output CRS
   handles), inline GeoJSON FeatureCollections, query-result ids, and upstream
   artifact/stream references are all modelled by :class:`LayerReference`.
   Governed catalog persistence uses :class:`LayerDestination` with
   ``sink.honua-layer``. For a durable, authored multi-node workflow see
   :mod:`honua_sdk.workflow`.

Both the synchronous (:class:`HonuaGeoprocessing`) and asynchronous
(:class:`AsyncHonuaGeoprocessing`) clients are provided with full parity and
reuse the bound :class:`~honua_sdk.client.HonuaClient` /
:class:`~honua_sdk.async_client.AsyncHonuaClient` transport.
"""

from __future__ import annotations

import base64
import json
import logging
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import unquote, urlsplit

import httpx

from ._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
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
    CommittedSinkReceipt,
    DismissOutcome,
    DismissState,
    ExecutionOptions,
    GeoprocessingTimeoutError,
    SubmissionOptions,
    WaitOptions,
    decode_json_payload,
    fetch_result_href_async,
    fetch_result_href_sync,
    normalize_approved_origins,
    parse_dismiss_response,
    parse_job_failure_receipt,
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
from ._geoprocessing_results import (
    LayerDestination,
    RasterReference,
    RasterReferenceKind,
    _data_uri_bytes,
    _decode_fetched_feature_layer,
    _feature_collection_from_output,
    _feature_collection_from_results,
    _fetchable_output_href,
    _inline_committed_sink_receipt,
    _is_feature_collection,
    _missing_feature_collection_error,
    _output_json_bytes,
    _primary_output_member,
    _sniff_output_member,
    build_sink_inputs,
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
from ._http import _encode_path_segment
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

#: Namespaced catalog process ids that execute at *layer scope* (feature
#: collection in / out) and are projected through OGC API Processes today.
#: Mirrors the reconciled server's
#: ``ProcessMigrationEvidenceClassifier.FirstSliceAutomatedVectorProcessIds``.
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
        "analytics.density",
        "analytics.cluster",
        "conversion.feature-project",
        "generalization.simplify-layer",
        "generalization.dissolve",
    }
)

#: Raster / surface process ids handled by the GDAL worker. Unlike the vector
#: ids above, **none** of these are allow-listed for direct
#: ``POST .../processes/{processId}/execution`` on the reconciled server
#: (``ProcessMigrationEvidenceClassifier.FirstSliceAutomatedVectorProcessIds``
#: only lists vector/geometry ids) — a direct call 404s with ``no-such-process``.
#: The only way to invoke one is wrapped as a single ``geoprocess`` step inside
#: the canonical ``honua-geoprocessing`` ``plan`` input; the
#: :meth:`~HonuaGeoprocessing.submit_raster_process` /
#: :meth:`~HonuaGeoprocessing.execute_raster_process` helpers do that wrapping
#: transparently.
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


def _execute_payload(
    inputs: Mapping[str, Any],
    *,
    response_mode: str | None,
    outputs: Mapping[str, Any] | None = None,
) -> JsonObject:
    payload: JsonObject = {"inputs": dict(inputs)}
    if outputs is not None:
        payload["outputs"] = dict(outputs)
    if response_mode is not None:
        payload["response"] = response_mode
    return payload


def _stringify(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _layer_inputs(reference: LayerReference, parameters: Mapping[str, Any] | None) -> JsonObject:
    inputs = reference.to_inputs()
    if parameters:
        for key, value in parameters.items():
            # The server canonicalizes non-string inputs to strings; pass
            # booleans/numbers through as JSON-friendly strings for clarity.
            inputs[key] = value if isinstance(value, str) else _stringify(value)
    return inputs


def _plan_inputs(plan: Mapping[str, Any]) -> JsonObject:
    """Wrap an analysis plan into the canonical process ``inputs`` bag."""
    return {"plan": dict(plan)}


def _zone_inputs(zones: LayerReference) -> JsonObject:
    """Project a zone-polygon layer onto the ``zones`` raster-process input.

    ``raster.zonal-statistics`` reads its zone polygons as a **base64-encoded
    GeoJSON ``FeatureCollection``** under the flat ``zones`` parameter (confirmed
    via ``GdalRasterZonalStatisticsJobExecutor`` ->
    ``GdalJobInputReader.TryGetBase64Input(parameters, "zones", ...)``). This is
    a *different* wire shape from a vector process's ``inputGeoJson`` (raw JSON
    string), so zones are encoded here rather than via ``LayerReference.to_inputs``.
    Layer-resolved zones (``zonesLayerId``) are deferred server-side, so only an
    inline-GeoJSON :class:`LayerReference` is accepted.
    """
    if zones.kind != "inlineGeoJson" or zones.inline_geojson is None:
        raise ValueError(
            "zones must be an inline-GeoJSON LayerReference "
            "(LayerReference.from_geojson(...)); layer-resolved zones are deferred server-side."
        )
    payload = json.dumps(zones.inline_geojson, separators=(",", ":")).encode("utf-8")
    return {"zones": base64.b64encode(payload).decode("ascii")}


def _raster_process_inputs(
    raster: RasterReference,
    zones: LayerReference | None,
    parameters: Mapping[str, Any] | None,
) -> JsonObject:
    """Build the flat raster-process ``inputs`` bag (raster + zones + parameters)."""
    inputs: JsonObject = dict(raster.to_inputs())
    if zones is not None:
        inputs.update(_zone_inputs(zones))
    if parameters:
        for key, value in parameters.items():
            inputs[key] = value if isinstance(value, str) else _stringify(value)
    return inputs


def _raster_plan(process_id: str, inputs: Mapping[str, Any], plan_id: str) -> JsonObject:
    """Wrap a raster-process invocation as a single-step canonical plan.

    Raster/surface process ids 404 on direct execution, so they are submitted as
    one ``geoprocess`` step inside the ``honua-geoprocessing`` process's ``plan``
    input (shape confirmed against
    ``OgcProcessesExecutionSubmissionTests``).
    """
    return {
        "planId": plan_id,
        "steps": [
            {
                "stepId": "s1",
                "kind": "geoprocess",
                "processId": process_id,
                "inputs": dict(inputs),
            }
        ],
    }


def _default_plan_id(process_id: str) -> str:
    """Generate a reasonable, unique ``planId`` for an auto-wrapped raster step."""
    return f"raster-{process_id}-{uuid.uuid4().hex[:12]}"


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
    body = response.json() if response.content else {}
    if not isinstance(body, Mapping):
        raise HonuaError("Execution response must be a JSON object.")
    location_id = _job_id_from_location(response.headers.get("Location"))
    # Qualified output members are objects, including an output named `status`.
    # A StatusInfo status is a string; never mistake an HTTP error document for
    # completed outputs or synthesize a durable id for synchronous execution.
    if response.status_code == HTTPStatus.OK and not isinstance(body.get("status"), str):
        has_outputs = bool(body) and all(
            _is_feature_collection(member)
            or (isinstance(member, Mapping) and ("value" in member or "href" in member))
            for member in body.values()
        )
        if not (_is_feature_collection(body) or has_outputs):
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


def _processes_path(root: str) -> str:
    return f"{root}/processes"


def _process_path(root: str, process_id: str) -> str:
    return f"{root}/processes/{_encode_path_segment(process_id)}"


def _execution_path(root: str, process_id: str) -> str:
    return f"{_process_path(root, process_id)}/execution"


def _job_path(root: str, job_id: str) -> str:
    return f"{root}/jobs/{_encode_path_segment(job_id)}"


def _job_results_path(root: str, job_id: str) -> str:
    return f"{_job_path(root, job_id)}/results"


def _initial_poll_delay(poll_interval: float) -> float:
    return min(max(0.0, poll_interval), _MAX_POLL_INTERVAL)


def _next_poll_delay(current: float) -> float:
    if current <= 0.0:
        return 0.0
    return min(current * 2.0, _MAX_POLL_INTERVAL)


_OUTPUT_CRS_PARAM_KEYS = frozenset({
    "targetsrid",
    "tosrid",
    "outsr",
    "out_sr",
    "outputcrs",
    "crs",
})


def _results_to_dataframe(
    result: Mapping[str, Any],
    *,
    source_crs: Any,
    parameters: Mapping[str, Any] | None,
) -> "gpd.GeoDataFrame":
    """Build the GeoDataFrame for a geoprocessing result with the right output CRS."""
    from .geopandas import _crs_from_spatial_reference, ogc_features_to_geodataframe

    feature_collection = _feature_collection_from_results(result)
    out = ogc_features_to_geodataframe(feature_collection)
    honua_sr = feature_collection.get("honua:spatialReference")
    if (
        feature_collection.get("crs") is None
        and feature_collection.get("coordRefSys") is None
        and isinstance(honua_sr, Mapping)
    ):
        payload_crs = _crs_from_spatial_reference(dict(honua_sr))
        if payload_crs is not None:
            out = out.set_crs(payload_crs, allow_override=True)
    has_param_crs = bool(
        parameters
        and any(str(key).lower() in _OUTPUT_CRS_PARAM_KEYS and value is not None for key, value in parameters.items())
    )
    if not has_param_crs and source_crs is not None and out.crs is not None:
        return out.to_crs(source_crs)
    return out


class HonuaGeoprocessing(_SyncFluentGeoprocessingMixin):
    """Synchronous geoprocessing client built on OGC API Processes."""

    root = "/ogc/processes"

    def _ensure_succeeded(self, terminal: GeoprocessingJob, opts: ExecutionOptions) -> GeoprocessingJob:
        if opts.raise_on_failure and not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return terminal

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
        terminal = self.wait(job, poll_interval=poll_interval, timeout=timeout)
        if raise_on_failure and not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return self.results(terminal)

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

        ``layer`` is a :class:`LayerReference` (inline GeoJSON FeatureCollection
        or query result); ``parameters`` carries the process-specific options
        (for example ``{"distance": 100}`` for ``geometry.buffer`` or
        ``{"targetSrid": 3857}`` for ``conversion.feature-project``).
        """
        inputs = _layer_inputs(layer, parameters)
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
        when the job fails, unless ``raise_on_failure`` is ``False``.
        """
        job = self.submit(process_id, layer, parameters=parameters)
        terminal = self.wait(job, poll_interval=poll_interval, timeout=timeout)
        if raise_on_failure and not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return self.results(terminal)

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

        Convenience wrapper that converts ``gdf`` to an inline GeoJSON
        FeatureCollection, runs :meth:`execute`, and parses the output
        FeatureCollection back to a GeoDataFrame. Requires the ``geopandas``
        extra.
        """
        from .geopandas import geodataframe_to_geojson

        source_crs = gdf.crs
        layer = LayerReference.from_geojson(geodataframe_to_geojson(gdf))
        result = self.execute(
            process_id,
            layer,
            parameters=parameters,
            poll_interval=poll_interval,
            timeout=timeout,
        )
        return _results_to_dataframe(result, source_crs=source_crs, parameters=parameters)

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
            data_uri = _data_uri_bytes(href)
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
        layer: LayerReference,
        *,
        parameters: Mapping[str, Any] | None = None,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
    ) -> "xarray.DataArray":
        """Run a raster-producing process and return the output as an xarray array.

        Convenience wrapper that runs :meth:`execute` and converts the raster
        output via :meth:`result_to_xarray`. Requires the ``raster`` extra.
        """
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

        Because every raster/surface process id 404s on direct execution, the
        call is transparently auto-wrapped as a single ``geoprocess`` step inside
        the canonical ``honua-geoprocessing`` ``plan`` and submitted through the
        existing plan machinery. Pass ``plan_id`` to override the generated id.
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
        member = _primary_output_member(results) or _sniff_output_member(results)
        href = member.get("href") if member is not None else None
        if isinstance(href, str) and href and not href.startswith("data:"):
            raw = fetch_result_href_sync(self.client, href, self._approved_artifact_origins)
            parsed = decode_json_payload(raw, "feature collection")
            if _is_feature_collection(parsed):
                return cast(JsonObject, parsed)
        raise HonuaError(
            "Geoprocessing results document does not contain a FeatureCollection output; "
            f"got output keys {sorted(results)!r}."
        )

    def result_feature_collection(self, results: Mapping[str, Any]) -> JsonObject:
        """Retrieve and validate the GeoJSON ``FeatureCollection`` from *results*."""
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
        if _feature_collection_from_output(results) is not None:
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
        return self.submit_request(
            SINK_HONUA_LAYER_PROCESS_ID,
            build_sink_inputs(source, destination),
            options,
        )

    def persist_layer(
        self,
        source: LayerReference | ArtifactReference,
        destination: LayerDestination,
        options: ExecutionOptions | None = None,
    ) -> CommittedSinkReceipt:
        """Persist *source* into *destination* and return its :class:`CommittedSinkReceipt`."""
        opts = options or ExecutionOptions()
        job = self.submit_persist_layer(source, destination, opts.submission)
        terminal = self.wait_for_job(job, opts.wait)
        if opts.raise_on_failure and not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return self.result_committed_sink(self.results(terminal))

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
        terminal = self.wait(job, poll_interval=poll_interval, timeout=timeout)
        if raise_on_failure and not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return self.results(terminal)

    # -- job lifecycle -----------------------------------------------------

    def job(self, job_id: str) -> GeoprocessingJob:
        """Get the current status for a job."""
        payload = self.client._request_json("GET", _job_path(self.root, job_id))
        return GeoprocessingJob.from_status_info(payload)

    def results(self, job_id: str | GeoprocessingJob) -> JsonObject:
        """Fetch durable outputs or return a synchronous execution's inline outputs."""
        if isinstance(job_id, GeoprocessingJob):
            if job_id.inline_results is not None:
                return dict(job_id.inline_results)
            job_id = job_id.job_id
        if not job_id:
            raise ValueError("A durable job id or a GeoprocessingJob with inline results is required.")
        return self.client._request_json("GET", _job_results_path(self.root, job_id))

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
        terminal = await self.wait(job, poll_interval=poll_interval, timeout=timeout)
        if raise_on_failure and not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return await self.results(terminal)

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
        inputs = _layer_inputs(layer, parameters)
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
        job = await self.submit(process_id, layer, parameters=parameters)
        terminal = await self.wait(job, poll_interval=poll_interval, timeout=timeout)
        if raise_on_failure and not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return await self.results(terminal)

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
        from .geopandas import geodataframe_to_geojson

        source_crs = gdf.crs
        layer = LayerReference.from_geojson(geodataframe_to_geojson(gdf))
        result = await self.execute(
            process_id,
            layer,
            parameters=parameters,
            poll_interval=poll_interval,
            timeout=timeout,
        )
        return _results_to_dataframe(result, source_crs=source_crs, parameters=parameters)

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
            data_uri = _data_uri_bytes(href)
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
        layer: LayerReference,
        *,
        parameters: Mapping[str, Any] | None = None,
        poll_interval: float = 0.5,
        timeout: float | None = 120.0,
    ) -> "xarray.DataArray":
        """Run a raster-producing process and return the output as an xarray array.

        Convenience wrapper that runs :meth:`execute` and converts the raster
        output via :meth:`result_to_xarray`. Requires the ``raster`` extra.
        """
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
        is transparently auto-wrapped as a single ``geoprocess`` step inside the
        canonical ``honua-geoprocessing`` ``plan`` (raster ids 404 on direct
        execution).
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
        member = _primary_output_member(results) or _sniff_output_member(results)
        href = member.get("href") if member is not None else None
        if isinstance(href, str) and href and not href.startswith("data:"):
            raw = await fetch_result_href_async(self.client, href, self._approved_artifact_origins)
            parsed = decode_json_payload(raw, "feature collection")
            if _is_feature_collection(parsed):
                return cast(JsonObject, parsed)
        raise HonuaError(
            "Geoprocessing results document does not contain a FeatureCollection output; "
            f"got output keys {sorted(results)!r}."
        )

    async def result_feature_collection(self, results: Mapping[str, Any]) -> JsonObject:
        """Retrieve and validate the GeoJSON ``FeatureCollection`` from *results*."""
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
        if _feature_collection_from_output(results) is not None:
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
        return await self.submit_request(
            SINK_HONUA_LAYER_PROCESS_ID,
            build_sink_inputs(source, destination),
            options,
        )

    async def persist_layer(
        self,
        source: LayerReference | ArtifactReference,
        destination: LayerDestination,
        options: ExecutionOptions | None = None,
    ) -> CommittedSinkReceipt:
        """Persist *source* into *destination* and return its :class:`CommittedSinkReceipt`."""
        opts = options or ExecutionOptions()
        job = await self.submit_persist_layer(source, destination, opts.submission)
        terminal = await self.wait_for_job(job, opts.wait)
        if opts.raise_on_failure and not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return await self.result_committed_sink(await self.results(terminal))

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
        terminal = await self.wait(job, poll_interval=poll_interval, timeout=timeout)
        if raise_on_failure and not terminal.succeeded:
            raise GeoprocessingJobError(terminal)
        return await self.results(terminal)

    # -- job lifecycle -----------------------------------------------------

    async def job(self, job_id: str) -> GeoprocessingJob:
        """Get the current status for a job."""
        payload = await self.client._request_json("GET", _job_path(self.root, job_id))
        return GeoprocessingJob.from_status_info(payload)

    async def results(self, job_id: str | GeoprocessingJob) -> JsonObject:
        """Fetch durable outputs or return a synchronous execution's inline outputs."""
        if isinstance(job_id, GeoprocessingJob):
            if job_id.inline_results is not None:
                return dict(job_id.inline_results)
            job_id = job_id.job_id
        if not job_id:
            raise ValueError("A durable job id or a GeoprocessingJob with inline results is required.")
        return await self.client._request_json("GET", _job_results_path(self.root, job_id))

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
        when the awaiting task is cancelled or ``options.dismiss_on_timeout`` is True.
        """
        import asyncio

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
                await asyncio.sleep(sleep_delay)
                current = await self.job(job_id)
                poll_delay = _next_poll_delay(poll_delay)
        except asyncio.CancelledError:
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
