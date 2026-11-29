"""Run a sync or async Buffer -> Clip -> Dissolve -> Persist geoprocessing chain.

Demonstrates the installed-wheel OGC API Processes lifecycle: discover and
describe processes, authenticate with an API key, submit with an
``Idempotency-Key``, bound polling and reconnect by ``job_id`` on client
timeout, chain feature-collection outputs across dependent processes, persist
through governed ``sink.honua-layer``, and reopen/query the persisted layer.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from honua_sdk import AsyncHonuaClient, HonuaClient, Query, SourceDescriptor, SourceLocator
from honua_sdk.geoprocessing import (
    ArtifactReference,
    AsyncHonuaGeoprocessing,
    CommittedSinkReceipt,
    CrsReference,
    ExecutionOptions,
    GeoprocessingJob,
    GeoprocessingJobError,
    GeoprocessingTimeoutError,
    HonuaGeoprocessing,
    LayerDestination,
    LayerReference,
    LayerSelection,
    SubmissionOptions,
    WaitOptions,
    encode_geojson_data_uri,
)

REQUIRED_PROCESSES: tuple[str, ...] = (
    "analytics.buffer-aggregate",
    "overlay.clip",
    "analytics.buffer-aggregate-managed",
    "sink.honua-layer",
)


def _default_idempotency_prefix() -> str:
    return f"vector-chain-{uuid.uuid4().hex[:12]}"


@dataclass(frozen=True)
class VectorChainConfig:
    """Configuration for a Buffer -> Clip -> Dissolve -> Persist workflow."""

    base_url: str
    source_layer_id: int
    clip_aoi: Mapping[str, Any]
    destination: LayerDestination
    reopen_service_id: str
    reopen_layer_id: int
    api_key: str | None = None
    selection: LayerSelection | None = None
    working_crs: CrsReference = field(default_factory=lambda: CrsReference.from_epsg(3857))
    buffer_distance: float = 100.0
    buffer_unit: str = "meters"
    group_by_fields: tuple[str, ...] = ("zone",)
    idempotency_prefix: str = field(default_factory=_default_idempotency_prefix)
    poll_interval: float = 0.5
    initial_poll_timeout: float = 30.0
    reconnect_timeout: float = 120.0
    approved_artifact_origins: tuple[str, ...] = ()
    allow_insecure_http: bool = False


@dataclass(frozen=True)
class VectorChainSummary:
    """Structured outcome returned by :func:`run_vector_chain` and its async twin."""

    discovered_processes: tuple[str, ...]
    buffer_job_id: str
    reconnected_buffer_job: bool
    clip_job_id: str
    dissolve_job_id: str
    sink_receipt: CommittedSinkReceipt
    dissolved_features: dict[str, Any] | None
    reopened_feature_count: int


def _client_kwargs(config: VectorChainConfig, transport: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "api_key": config.api_key,
        "timeout": 30.0,
        "allow_insecure_http": config.allow_insecure_http,
    }
    if transport is not None:
        kwargs["transport"] = transport
    return kwargs


def _step_wait(config: VectorChainConfig) -> WaitOptions:
    return WaitOptions(
        poll_interval=config.poll_interval,
        timeout=config.reconnect_timeout,
        dismiss_on_timeout=False,
    )


def _initial_wait(config: VectorChainConfig) -> WaitOptions:
    return WaitOptions(
        poll_interval=config.poll_interval,
        timeout=config.initial_poll_timeout,
        dismiss_on_timeout=False,
    )


def _buffer_inputs(config: VectorChainConfig) -> dict[str, Any]:
    source = LayerReference.from_catalog_layer(
        config.source_layer_id,
        selection=config.selection,
        output_crs=config.working_crs,
    )
    return {
        **source.to_inputs(),
        "distance": str(config.buffer_distance),
        "unit": config.buffer_unit,
        "dissolve": "false",
    }


def _clip_inputs(buffer_results: Mapping[str, Any], config: VectorChainConfig) -> dict[str, Any]:
    buffered = LayerReference.from_result(buffer_results, crs=config.working_crs)
    return {**buffered.to_inputs(), "clip": encode_geojson_data_uri(config.clip_aoi)}


def _dissolve_inputs(clip_results: Mapping[str, Any], config: VectorChainConfig) -> dict[str, Any]:
    clipped = LayerReference.from_result(clip_results, crs=config.working_crs)
    inputs: dict[str, Any] = {
        **clipped.to_inputs(),
        "distance": "0",
        "unit": config.buffer_unit,
        "dissolve": "true",
    }
    if config.group_by_fields:
        inputs["groupByFields"] = ",".join(config.group_by_fields)
    return inputs


def _reopen_descriptor(config: VectorChainConfig) -> SourceDescriptor:
    return SourceDescriptor(
        id=config.reopen_service_id,
        protocol="geoservices-feature-service",
        locator=SourceLocator(layer_id=config.reopen_layer_id),
    )


def _validate_process_listing(listing: Mapping[str, Any]) -> tuple[str, ...]:
    ids = tuple(
        str(proc["id"])
        for proc in listing.get("processes", [])
        if isinstance(proc, Mapping) and proc.get("id")
    )
    missing = [pid for pid in REQUIRED_PROCESSES if pid not in ids]
    if missing:
        raise RuntimeError(f"Server is missing required GP processes: {missing!r}")
    return ids


def _ensure_succeeded(terminal: GeoprocessingJob) -> GeoprocessingJob:
    if not terminal.succeeded:
        raise GeoprocessingJobError(terminal)
    return terminal


def _sink_exec_options(config: VectorChainConfig) -> ExecutionOptions:
    return ExecutionOptions(
        submission=SubmissionOptions(idempotency_key=f"{config.idempotency_prefix}-sink"),
        wait=_step_wait(config),
    )


def _discover_sync(gp: HonuaGeoprocessing) -> tuple[str, ...]:
    ids = _validate_process_listing(gp.processes())
    for pid in REQUIRED_PROCESSES:
        gp.describe(pid)
    return ids


async def _discover_async(gp: AsyncHonuaGeoprocessing) -> tuple[str, ...]:
    ids = _validate_process_listing(await gp.processes())
    for pid in REQUIRED_PROCESSES:
        await gp.describe(pid)
    return ids


def _wait_with_reconnect_sync(
    gp: HonuaGeoprocessing,
    job: GeoprocessingJob,
    config: VectorChainConfig,
) -> tuple[GeoprocessingJob, bool]:
    try:
        return gp.wait_for_job(job, _initial_wait(config)), False
    except GeoprocessingTimeoutError as exc:
        return gp.wait_for_job(gp.job(exc.job_id), _step_wait(config)), True


async def _wait_with_reconnect_async(
    gp: AsyncHonuaGeoprocessing,
    job: GeoprocessingJob,
    config: VectorChainConfig,
) -> tuple[GeoprocessingJob, bool]:
    try:
        return await gp.wait_for_job(job, _initial_wait(config)), False
    except GeoprocessingTimeoutError as exc:
        return await gp.wait_for_job(await gp.job(exc.job_id), _step_wait(config)), True


def _run_step_sync(
    gp: HonuaGeoprocessing,
    process_id: str,
    step_request: tuple[Mapping[str, Any], str, WaitOptions],
) -> tuple[GeoprocessingJob, dict[str, Any]]:
    inputs, key, wait_opts = step_request
    job = gp.submit_request(process_id, inputs, SubmissionOptions(idempotency_key=key))
    terminal = _ensure_succeeded(gp.wait_for_job(job, wait_opts))
    return terminal, gp.results(terminal)


async def _run_step_async(
    gp: AsyncHonuaGeoprocessing,
    process_id: str,
    step_request: tuple[Mapping[str, Any], str, WaitOptions],
) -> tuple[GeoprocessingJob, dict[str, Any]]:
    inputs, key, wait_opts = step_request
    job = await gp.submit_request(process_id, inputs, SubmissionOptions(idempotency_key=key))
    terminal = _ensure_succeeded(await gp.wait_for_job(job, wait_opts))
    return terminal, await gp.results(terminal)


def _is_feature_stream_result(results: Mapping[str, Any]) -> bool:
    return ArtifactReference.from_results(results).is_feature_stream


def run_vector_chain(
    config: VectorChainConfig,
    *,
    transport: httpx.BaseTransport | None = None,
) -> VectorChainSummary:
    """Execute Buffer -> Clip -> Dissolve -> Persist synchronously and reopen output."""
    with HonuaClient(config.base_url, **_client_kwargs(config, transport)) as client:
        gp = client.geoprocessing()
        if config.approved_artifact_origins:
            gp = gp.with_approved_artifact_origins(config.approved_artifact_origins)
        discovered = _discover_sync(gp)
        buf_job = gp.submit_request(
            "analytics.buffer-aggregate",
            _buffer_inputs(config),
            SubmissionOptions(idempotency_key=f"{config.idempotency_prefix}-buffer"),
        )
        buf_term, reconnected = _wait_with_reconnect_sync(gp, buf_job, config)
        buf_res = gp.results(_ensure_succeeded(buf_term))
        wait_opts = _step_wait(config)
        clip_term, clip_res = _run_step_sync(
            gp, "overlay.clip", (_clip_inputs(buf_res, config), f"{config.idempotency_prefix}-clip", wait_opts)
        )
        dis_term, dis_res = _run_step_sync(
            gp,
            "analytics.buffer-aggregate-managed",
            (_dissolve_inputs(clip_res, config), f"{config.idempotency_prefix}-dissolve", wait_opts),
        )
        dissolved_fc = None if _is_feature_stream_result(dis_res) else gp.result_feature_collection(dis_res)
        receipt = gp.persist_layer(LayerReference.from_result(dis_res), config.destination, _sink_exec_options(config))
        reopened = client.source(_reopen_descriptor(config)).query(Query(where="1=1"))
        return VectorChainSummary(
            discovered, buf_term.job_id, reconnected, clip_term.job_id, dis_term.job_id, receipt, dissolved_fc, len(reopened.features)
        )


async def run_vector_chain_async(
    config: VectorChainConfig,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> VectorChainSummary:
    """Async twin of :func:`run_vector_chain` using :class:`AsyncHonuaClient`."""
    async with AsyncHonuaClient(config.base_url, **_client_kwargs(config, transport)) as client:
        gp = client.geoprocessing()
        if config.approved_artifact_origins:
            gp = gp.with_approved_artifact_origins(config.approved_artifact_origins)
        discovered = await _discover_async(gp)
        buf_job = await gp.submit_request(
            "analytics.buffer-aggregate",
            _buffer_inputs(config),
            SubmissionOptions(idempotency_key=f"{config.idempotency_prefix}-buffer"),
        )
        buf_term, reconnected = await _wait_with_reconnect_async(gp, buf_job, config)
        buf_res = await gp.results(_ensure_succeeded(buf_term))
        wait_opts = _step_wait(config)
        clip_term, clip_res = await _run_step_async(
            gp, "overlay.clip", (_clip_inputs(buf_res, config), f"{config.idempotency_prefix}-clip", wait_opts)
        )
        dis_term, dis_res = await _run_step_async(
            gp,
            "analytics.buffer-aggregate-managed",
            (_dissolve_inputs(clip_res, config), f"{config.idempotency_prefix}-dissolve", wait_opts),
        )
        dissolved_fc = None if _is_feature_stream_result(dis_res) else await gp.result_feature_collection(dis_res)
        receipt = await gp.persist_layer(
            LayerReference.from_result(dis_res), config.destination, _sink_exec_options(config)
        )
        reopened = await client.source(_reopen_descriptor(config)).query(Query(where="1=1"))
        return VectorChainSummary(
            discovered, buf_term.job_id, reconnected, clip_term.job_id, dis_term.job_id, receipt, dissolved_fc, len(reopened.features)
        )


def _feature_collection_json(value: str) -> dict[str, Any]:
    parsed = json.loads(value)
    if not isinstance(parsed, dict) or parsed.get("type") != "FeatureCollection":
        raise argparse.ArgumentTypeError("--clip-aoi-json must decode to a GeoJSON FeatureCollection")
    return parsed


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run a Buffer -> Clip -> Dissolve -> Persist GP workflow.")
    parser.add_argument("--base-url", default=os.environ.get("HONUA_BASE_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--api-key", default=os.environ.get("HONUA_API_KEY"))
    parser.add_argument("--source-layer-id", type=int, required=True)
    parser.add_argument("--clip-aoi-json", type=_feature_collection_json, required=True)
    parser.add_argument("--destination-layer", required=True)
    parser.add_argument("--destination-srid", type=int, default=3857)
    parser.add_argument("--reopen-service-id", required=True)
    parser.add_argument("--reopen-layer-id", type=int, default=0)
    parser.add_argument("--distance", type=float, default=100.0)
    parser.add_argument("--idempotency-prefix", default=None)
    parser.add_argument("--async-mode", action="store_true")
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    config = VectorChainConfig(
        base_url=args.base_url,
        source_layer_id=args.source_layer_id,
        clip_aoi=args.clip_aoi_json,
        destination=LayerDestination(layer=args.destination_layer, target_srid=args.destination_srid, load_mode="replace"),
        reopen_service_id=args.reopen_service_id,
        reopen_layer_id=args.reopen_layer_id,
        api_key=args.api_key,
        working_crs=CrsReference.from_epsg(args.destination_srid),
        buffer_distance=args.distance,
        idempotency_prefix=args.idempotency_prefix or _default_idempotency_prefix(),
    )
    summary = asyncio.run(run_vector_chain_async(config)) if args.async_mode else run_vector_chain(config)
    print(
        json.dumps(
            {
                "bufferJobId": summary.buffer_job_id,
                "reconnected": summary.reconnected_buffer_job,
                "clipJobId": summary.clip_job_id,
                "dissolveJobId": summary.dissolve_job_id,
                "committed": summary.sink_receipt.committed,
                "featuresWritten": summary.sink_receipt.features_written,
                "reopenedFeatureCount": summary.reopened_feature_count,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
