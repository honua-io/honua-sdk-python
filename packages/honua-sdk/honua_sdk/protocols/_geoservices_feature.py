"""Internal FeatureServer request builders, pagination helpers, and attachment codecs."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Coroutine, Iterator, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any, TypedDict, Unpack

from anyio import to_thread

from honua_sdk.models import Feature, FeatureSet

from ._base import CsvValue, JsonObject, Params, _bool_text, _csv, _iter_page_indices, _params
from ._geoservices_common import (
    AttachmentFile,
    AttachmentInfo,
    _attachment_multipart_file,
    _resolve_object_ids,
)
from ._h3 import H3AggregationResult, H3QueryOptions, build_featureserver_h3_params, validate_h3_resolution


@dataclass(frozen=True, slots=True)
class PageSpec:
    """Pagination parameters for FeatureServer page walks."""

    page_size: int
    limit: int | None
    max_pages: int | None
    extra_params: Params


class RelatedRecordsOptions(TypedDict, total=False):
    response_format: str
    extra_params: Params


class QueryAttachmentsOptions(TypedDict, total=False):
    object_ids: CsvValue | None
    return_url: bool
    attachment_types: CsvValue | None
    keywords: CsvValue | None
    response_format: str
    extra_params: Params


def validate_pagination_args(spec: PageSpec) -> bool:
    """Validate pagination bounds; return ``False`` when ``limit <= 0`` (yield nothing)."""
    if spec.page_size <= 0:
        raise ValueError("page_size must be greater than zero.")
    if spec.max_pages is not None and spec.max_pages <= 0:
        raise ValueError("max_pages must be greater than zero (or None for unbounded).")
    return not (spec.limit is not None and spec.limit <= 0)


def iter_feature_pages_sync(
    fetch_page: Callable[[dict[str, Any]], JsonObject],
    spec: PageSpec,
) -> Iterator[FeatureSet]:
    """Paginate FeatureServer query responses synchronously with a non-advancing-cursor guard."""
    if not validate_pagination_args(spec):
        return
    total = 0
    base_extra = dict(spec.extra_params or {})
    offset = int(base_extra.get("resultOffset", 0))
    previous_object_ids: set[int] = set()
    for _ in _iter_page_indices(spec.max_pages):
        remaining = None if spec.limit is None else spec.limit - total
        if remaining is not None and remaining <= 0:
            break
        record_count = spec.page_size if remaining is None else min(spec.page_size, remaining)
        page_extra = {**base_extra, "resultOffset": offset, "resultRecordCount": record_count}
        page = FeatureSet.from_dict(fetch_page(page_extra))
        new_object_ids = {oid for f in page.features if (oid := f.object_id) is not None}
        if new_object_ids and new_object_ids.issubset(previous_object_ids):
            break
        previous_object_ids = new_object_ids
        yield page
        page_count = len(page.features)
        total += page_count
        if page_count == 0 or not page.exceeded_transfer_limit:
            break
        offset += page_count


async def iter_feature_pages_async(
    fetch_page: Callable[[dict[str, Any]], Coroutine[Any, Any, JsonObject]],
    spec: PageSpec,
) -> AsyncIterator[FeatureSet]:
    """Paginate FeatureServer query responses asynchronously with a non-advancing-cursor guard."""
    if not validate_pagination_args(spec):
        return
    total = 0
    base_extra = dict(spec.extra_params or {})
    offset = int(base_extra.get("resultOffset", 0))
    previous_object_ids: set[int] = set()
    for _ in _iter_page_indices(spec.max_pages):
        remaining = None if spec.limit is None else spec.limit - total
        if remaining is not None and remaining <= 0:
            break
        record_count = spec.page_size if remaining is None else min(spec.page_size, remaining)
        page_extra = {**base_extra, "resultOffset": offset, "resultRecordCount": record_count}
        page = FeatureSet.from_dict(await fetch_page(page_extra))
        new_object_ids = {oid for f in page.features if (oid := f.object_id) is not None}
        if new_object_ids and new_object_ids.issubset(previous_object_ids):
            break
        previous_object_ids = new_object_ids
        yield page
        page_count = len(page.features)
        total += page_count
        if page_count == 0 or not page.exceeded_transfer_limit:
            break
        offset += page_count


def collect_all_features_sync(pages: Iterator[FeatureSet], limit: int | None) -> list[Feature]:
    """Flatten pages into a bounded list of features."""
    features: list[Feature] = []
    for page in pages:
        remaining = None if limit is None else limit - len(features)
        page_features = list(page.features) if remaining is None else list(page.features)[:remaining]
        features.extend(page_features)
        if limit is not None and len(features) >= limit:
            break
    return features


async def collect_all_features_async(pages: AsyncIterator[FeatureSet], limit: int | None) -> list[Feature]:
    """Flatten async pages into a bounded list of features."""
    features: list[Feature] = []
    async for page in pages:
        remaining = None if limit is None else limit - len(features)
        page_features = list(page.features) if remaining is None else list(page.features)[:remaining]
        features.extend(page_features)
        if limit is not None and len(features) >= limit:
            break
    return features


def iter_feature_items_sync(pages: Iterator[FeatureSet], limit: int | None) -> Iterator[Feature]:
    """Yield individual features from pages up to *limit*."""
    emitted = 0
    for page in pages:
        for feature in page.features:
            if limit is not None and emitted >= limit:
                return
            yield feature
            emitted += 1


async def iter_feature_items_async(pages: AsyncIterator[FeatureSet], limit: int | None) -> AsyncIterator[Feature]:
    """Yield individual features asynchronously from pages up to *limit*."""
    emitted = 0
    async for page in pages:
        for feature in page.features:
            if limit is not None and emitted >= limit:
                return
            yield feature
            emitted += 1


def related_records_params(
    object_ids: CsvValue,
    relationship_id: int,
    **options: Unpack[RelatedRecordsOptions],
) -> dict[str, Any]:
    return _params(
        {
            "f": options.get("response_format", "json"),
            "objectIds": _csv(object_ids),
            "relationshipId": relationship_id,
        },
        options.get("extra_params"),
    )


def query_attachments_params(
    object_id: int | None,
    **options: Unpack[QueryAttachmentsOptions],
) -> dict[str, Any]:
    ids = _resolve_object_ids(object_id, options.get("object_ids"))
    params: dict[str, Any] = {"f": options.get("response_format", "json"), "objectIds": ids}
    if options.get("return_url", False):
        params["returnUrl"] = _bool_text(True)
    attachment_types = options.get("attachment_types")
    if attachment_types is not None:
        params["attachmentTypes"] = _csv(attachment_types)
    keywords = options.get("keywords")
    if keywords is not None:
        params["keywords"] = _csv(keywords)
    return _params(params, options.get("extra_params"))


def parse_attachment_infos(payload: Mapping[str, Any], *, object_id: int) -> tuple[AttachmentInfo, ...]:
    infos = payload.get("attachmentInfos")
    if not isinstance(infos, list):
        return ()
    return tuple(
        AttachmentInfo.from_dict(info, parent_object_id=object_id) for info in infos if isinstance(info, Mapping)
    )


def attachment_form_data(*, keywords: str | None, attachment_id: int | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {"f": "json"}
    if attachment_id is not None:
        data["attachmentId"] = attachment_id
    if keywords is not None:
        data["keywords"] = keywords
    return data


async def read_attachment_multipart_async(
    file: AttachmentFile, *, content_type: str | None
) -> dict[str, tuple[str, Any, str | None]]:
    """Offload blocking file reads to a worker thread so the event loop is never stalled."""
    part = await to_thread.run_sync(partial(_attachment_multipart_file, file, content_type=content_type))
    return {"attachment": part}


def prepare_h3_request(
    target: tuple[str, int],
    resolution: int,
    options: H3QueryOptions | None,
) -> tuple[int, str, str, dict[str, Any]]:
    service_path, layer_id = target
    validated = validate_h3_resolution(resolution)
    opts = options or H3QueryOptions()
    params = build_featureserver_h3_params(validated, opts)
    path = f"{service_path}/{layer_id}/queryH3"
    return validated, opts.method, path, params


def parse_h3_response(payload: JsonObject, *, resolution: int) -> H3AggregationResult:
    return H3AggregationResult.from_featureserver_response(payload, resolution=resolution)
