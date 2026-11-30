"""Run a sync or async Buffer -> Clip -> Dissolve -> Persist geoprocessing chain.

Demonstrates the installed-wheel OGC API Processes lifecycle: typed process
discovery (``list_processes`` / ``describe_process``), fluent vector chaining
(``gp.chain(...).buffer(...).clip(...).dissolve(...).persist(...).run()``),
``Idempotency-Key`` submission, bounded polling with reconnect by ``job_id`` on
client timeout, governed ``sink.honua-layer`` persistence, and read-back.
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
from honua_sdk._geoprocessing_fluent import build_buffer_inputs
from honua_sdk.geoprocessing import (
    ArtifactReference,
    AsyncHonuaGeoprocessing,
    BufferOptions,
    ChainOptions,
    ChainRunResult,
    CommittedSinkReceipt,
    CrsReference,
    DissolveOptions,
    GeoprocessingJob,
    GeoprocessingJobError,
    GeoprocessingTimeoutError,
    HonuaGeoprocessing,
    LayerDestination,
    LayerReference,
    LayerSelection,
    ProcessSummary,
    SubmissionOptions,
    WaitOptions,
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
    return WaitOptions(poll_interval=config.poll_interval, timeout=config.reconnect_timeout, dismiss_on_timeout=False)


def _initial_wait(config: VectorChainConfig) -> WaitOptions:
    return WaitOptions(poll_interval=config.poll_interval, timeout=config.initial_poll_timeout, dismiss_on_timeout=False)


def _source_layer(config: VectorChainConfig) -> LayerReference:
    return LayerReference.from_catalog_layer(
        config.source_layer_id, selection=config.selection, output_crs=config.working_crs
    )


def _chain_options(config: VectorChainConfig) -> ChainOptions:
    return ChainOptions(
        crs=config.working_crs, wait=_step_wait(config), idempotency_prefix=config.idempotency_prefix
    )


def _reopen_descriptor(config: VectorChainConfig) -> SourceDescriptor:
    return SourceDescriptor(
        id=config.reopen_service_id,
        protocol="geoservices-feature-service",
        locator=SourceLocator(layer_id=config.reopen_layer_id),
    )


def _validate_process_summaries(summaries: list[ProcessSummary]) -> tuple[str, ...]:
    ids = tuple(proc.id for proc in summaries)
    missing = [pid for pid in REQUIRED_PROCESSES if pid not in ids]
    if missing:
        raise RuntimeError(f"Server is missing required GP processes: {missing!r}")
    return ids


def _ensure_succeeded(terminal: GeoprocessingJob) -> GeoprocessingJob:
    if not terminal.succeeded:
        raise GeoprocessingJobError(terminal)
    return terminal


def _discover_sync(gp: HonuaGeoprocessing) -> tuple[str, ...]:
    ids = _validate_process_summaries(gp.list_processes())
    for pid in REQUIRED_PROCESSES:
        gp.describe_process(pid)
    return ids


async def _discover_async(gp: AsyncHonuaGeoprocessing) -> tuple[str, ...]:
    ids = _validate_process_summaries(await gp.list_processes())
    for pid in REQUIRED_PROCESSES:
        await gp.describe_process(pid)
    return ids


def _wait_with_reconnect_sync(
    gp: HonuaGeoprocessing, job: GeoprocessingJob, config: VectorChainConfig
) -> tuple[GeoprocessingJob, bool]:
    try:
        return gp.wait_for_job(job, _initial_wait(config)), False
    except GeoprocessingTimeoutError as exc:
        return gp.wait_for_job(gp.job(exc.job_id), _step_wait(config)), True


async def _wait_with_reconnect_async(
    gp: AsyncHonuaGeoprocessing, job: GeoprocessingJob, config: VectorChainConfig
) -> tuple[GeoprocessingJob, bool]:
    try:
        return await gp.wait_for_job(job, _initial_wait(config)), False
    except GeoprocessingTimeoutError as exc:
        return await gp.wait_for_job(await gp.job(exc.job_id), _step_wait(config)), True


def _is_feature_stream_result(results: Mapping[str, Any]) -> bool:
    return ArtifactReference.from_results(results).is_feature_stream


def _require_sink_receipt(result: ChainRunResult) -> CommittedSinkReceipt:
    if result.sink_receipt is None:
        raise RuntimeError("Persisted geoprocessing chain did not return a CommittedSinkReceipt.")
    return result.sink_receipt


def run_fluent_vector_chain(gp: HonuaGeoprocessing, config: VectorChainConfig) -> ChainRunResult:
    """Concise fluent Buffer -> Clip -> Dissolve -> Persist chain with typed arguments."""
    return (
        gp.chain(_source_layer(config), _chain_options(config))
        .buffer(config.buffer_distance, unit=config.buffer_unit)
        .clip(config.clip_aoi)
        .dissolve(fields=config.group_by_fields, options=DissolveOptions(unit=config.buffer_unit))
        .persist(config.destination)
        .run()
    )


async def run_fluent_vector_chain_async(gp: AsyncHonuaGeoprocessing, config: VectorChainConfig) -> ChainRunResult:
    """Async twin of :func:`run_fluent_vector_chain`."""
    return await (
        gp.chain(_source_layer(config), _chain_options(config))
        .buffer(config.buffer_distance, unit=config.buffer_unit)
        .clip(config.clip_aoi)
        .dissolve(fields=config.group_by_fields, options=DissolveOptions(unit=config.buffer_unit))
        .persist(config.destination)
        .run()
    )


def run_vector_chain(
    config: VectorChainConfig,
    *,
    transport: httpx.BaseTransport | None = None,
) -> VectorChainSummary:
    """Execute Buffer (with timeout reconnect) -> Clip -> Dissolve -> Persist and reopen output."""
    with HonuaClient(config.base_url, **_client_kwargs(config, transport)) as client:
        gp = client.geoprocessing()
        if config.approved_artifact_origins:
            gp = gp.with_approved_artifact_origins(config.approved_artifact_origins)
        discovered = _discover_sync(gp)
        buf_inputs = build_buffer_inputs(
            _source_layer(config), config.buffer_distance, BufferOptions(unit=config.buffer_unit)
        )
        buf_job = gp.submit_request(
            "analytics.buffer-aggregate",
            buf_inputs,
            SubmissionOptions(idempotency_key=f"{config.idempotency_prefix}-buffer"),
        )
        buf_term, reconnected = _wait_with_reconnect_sync(gp, buf_job, config)
        buf_res = gp.results(_ensure_succeeded(buf_term))
        chain_result = (
            gp.chain(LayerReference.from_result(buf_res, crs=config.working_crs), _chain_options(config))
            .clip(config.clip_aoi)
            .dissolve(fields=config.group_by_fields, options=DissolveOptions(unit=config.buffer_unit))
            .persist(config.destination)
            .run()
        )
        clip_step, dis_step = chain_result.steps[0], chain_result.steps[1]
        dissolved_fc = None if _is_feature_stream_result(dis_step.results) else gp.result_feature_collection(dis_step.results)
        receipt = _require_sink_receipt(chain_result)
        reopened = client.source(_reopen_descriptor(config)).query(Query(where="1=1"))
        return VectorChainSummary(
            discovered,
            buf_term.job_id,
            reconnected,
            clip_step.job.job_id,
            dis_step.job.job_id,
            receipt,
            dissolved_fc,
            len(reopened.features),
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
        buf_inputs = build_buffer_inputs(
            _source_layer(config), config.buffer_distance, BufferOptions(unit=config.buffer_unit)
        )
        buf_job = await gp.submit_request(
            "analytics.buffer-aggregate",
            buf_inputs,
            SubmissionOptions(idempotency_key=f"{config.idempotency_prefix}-buffer"),
        )
        buf_term, reconnected = await _wait_with_reconnect_async(gp, buf_job, config)
        buf_res = await gp.results(_ensure_succeeded(buf_term))
        chain_result = await (
            gp.chain(LayerReference.from_result(buf_res, crs=config.working_crs), _chain_options(config))
            .clip(config.clip_aoi)
            .dissolve(fields=config.group_by_fields, options=DissolveOptions(unit=config.buffer_unit))
            .persist(config.destination)
            .run()
        )
        clip_step, dis_step = chain_result.steps[0], chain_result.steps[1]
        dissolved_fc = (
            None if _is_feature_stream_result(dis_step.results) else await gp.result_feature_collection(dis_step.results)
        )
        receipt = _require_sink_receipt(chain_result)
        reopened = await client.source(_reopen_descriptor(config)).query(Query(where="1=1"))
        return VectorChainSummary(
            discovered,
            buf_term.job_id,
            reconnected,
            clip_step.job.job_id,
            dis_step.job.job_id,
            receipt,
            dissolved_fc,
            len(reopened.features),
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
