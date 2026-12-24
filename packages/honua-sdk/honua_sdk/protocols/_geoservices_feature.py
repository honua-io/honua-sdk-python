"""Internal FeatureServer request builders, page readers, and attachment codecs."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import partial
from typing import Any, TypedDict, Unpack

from anyio import to_thread

from honua_sdk import _endpoints
from honua_sdk._geoservices_query import requests_statistics, statistics_order
from honua_sdk._page_walk import PagePosition, PageReading, PageWindow, refuses_offset, row_key_set
from honua_sdk._responses import decode_model, required_rows
from honua_sdk._retry_core import ReadForm
from honua_sdk.errors import HonuaHttpError, HonuaIncompleteResultError
from honua_sdk.models import Feature, FeatureSet

from ._base import CsvValue, JsonObject, Params, _csv, _params
from ._geoservices_common import (
    AttachmentFile,
    AttachmentInfo,
    AttachmentQueryResult,
    _attachment_multipart_file,
    _resolve_object_ids,
)
from ._h3 import H3AggregationResult, H3QueryOptions, build_featureserver_h3_params, validate_h3_resolution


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


def feature_page_window(page_size: int, limit: int | None, extra_params: Params) -> PageWindow:
    """Honour a caller's ``resultOffset`` as the first row of the read."""
    return PageWindow(page_size, limit, int((extra_params or {}).get("resultOffset", 0)))


def feature_page_params(extra_params: Params, position: PagePosition) -> dict[str, Any]:
    filters = dict(extra_params or {})
    if requests_statistics(filters) and (order := statistics_order(filters)):
        filters["orderByFields"] = order
    return {**filters, "resultOffset": position.offset, "resultRecordCount": position.record_count}


def read_feature_page(payload: JsonObject, params: Params) -> PageReading[FeatureSet]:
    page = _endpoints.parse_feature_set(payload, params)
    return PageReading(
        page=page,
        row_count=len(page.features),
        row_keys=row_key_set(feature.object_id for feature in page.features),
        more=page.exceeded_transfer_limit,
    )


_ORDER_AND_WINDOW = frozenset({"orderByFields", "resultOffset", "resultRecordCount"})


class RepeatedPageCheck:
    """Tells a page that only looks like the one before it from a page that the server sent twice.

    Rows without an object ID can be equal on two pages of a correct read. Only
    a server that ignores the offset returns a row past the last one.
    """

    def __init__(self, extra_params: Params, position_params: Callable[[PagePosition], dict[str, Any]]) -> None:
        self._filters = dict(extra_params or {})
        self._params_at = position_params
        self._previous: list[Any] = []
        self._offset_honoured = False
        self._first_row = feature_page_window(1, None, extra_params).start_offset
        self._rows_read = 0

    def looks_repeated(self, reading: PageReading[FeatureSet]) -> bool:
        if reading.row_keys or self._offset_honoured or reading.row_count == 0:
            return False
        rows = [feature.raw for feature in reading.page.features]
        if rows == self._previous[: len(rows)]:
            return True
        self._previous = rows
        self._rows_read += reading.row_count
        return False

    def count_params(self) -> dict[str, Any]:
        """Return the parameters of a query for the number of matching rows."""
        if requests_statistics(self._filters) or str(self._filters.get("returnDistinctValues")).casefold() == "true":
            raise self._repeated()
        filters = {name: value for name, value in self._filters.items() if name not in _ORDER_AND_WINDOW}
        return {**filters, "returnCountOnly": "true"}

    def past_the_end_params(self, counted: JsonObject) -> dict[str, Any]:
        """Return the parameters of a query for the row after the last one."""
        if not isinstance(counted.get("count"), int):
            raise self._repeated()
        return self._params_at(PagePosition(counted["count"], 1))

    def require_none(self, past_the_end: JsonObject) -> None:
        if past_the_end.get("features"):
            raise self._repeated()
        self._offset_honoured = True

    def accept_refusal(self, error: HonuaHttpError) -> None:
        """Go on when the server refuses an offset as high as the match count, and raise any other *error*."""
        if not refuses_offset(error):
            raise error
        self._offset_honoured = True

    def _repeated(self) -> HonuaIncompleteResultError:
        return HonuaIncompleteResultError(
            "the server returned the previous page again",
            rows_read=self._rows_read,
            resume_offset=self._first_row + self._rows_read,
        )


def features_of(page: FeatureSet) -> tuple[Feature, ...]:
    return page.features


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
        params["returnUrl"] = "true"
    attachment_types = options.get("attachment_types")
    if attachment_types is not None:
        params["attachmentTypes"] = _csv(attachment_types)
    keywords = options.get("keywords")
    if keywords is not None:
        params["keywords"] = _csv(keywords)
    return _params(params, options.get("extra_params"))


def parse_attachment_query(payload: Mapping[str, Any]) -> AttachmentQueryResult:
    if not isinstance(payload.get("attachmentInfos"), list):
        required_rows(payload, "attachmentGroups")
    return decode_model(AttachmentQueryResult.from_dict, payload)


def parse_attachment_infos(payload: Mapping[str, Any], *, object_id: int) -> tuple[AttachmentInfo, ...]:
    infos = required_rows(payload, "attachmentInfos")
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
    params = ReadForm(build_featureserver_h3_params(validated, opts))
    path = f"{service_path}/{layer_id}/queryH3"
    return validated, opts.method, path, params


def parse_h3_response(payload: JsonObject, *, resolution: int) -> H3AggregationResult:
    return H3AggregationResult.from_featureserver_response(payload, resolution=resolution)
