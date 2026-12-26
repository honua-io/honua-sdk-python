"""Pure request builders and response parsers for Honua PrintingTools (GPServer)."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk._http import encode_path_segment
from honua_sdk._stream_bounds import validate_positive_byte_budget
from honua_sdk.models import ServiceAddress

from ._base import JsonObject, _service_path
from ._printing_models import (
    ExportMapResult,
    HonuaPrintingError,
    PrintExportOptions,
    PrintJobMessage,
    PrintJobStatus,
    PrintJobSubmission,
    PrintLayoutElement,
    PrintLayoutOptionsInfo,
    PrintLayoutTemplateInfo,
    PrintMapExportOptions,
    PrintMapExtent,
    PrintMapLayoutOptions,
    PrintMapOptions,
    PrintMapRequest,
    PrintOperationalLayer,
    PrintSpatialReference,
    PrintTaskInfo,
    PrintTaskParameter,
    PrintWaitOptions,
)

EXPORT_TASK_NAME = "Export Web Map Task"
LAYOUT_TEMPLATES_TASK_NAME = "Get Layout Templates Info Task"
_SUPPORTED_FORMATS = frozenset({"PDF", "PNG32", "JPG"})
_SUPPORTED_MODES = frozenset({"sync", "async"})
_SUPPORTED_FAILURE_BEHAVIORS = frozenset({"raise", "return"})
_PAIR_LEN = 2


def resolve_printing_service_path(service_id: str | ServiceAddress, base_url: str | None = None) -> str:
    """Resolve a foldered service name or ``ServiceAddress`` to a GPServer path."""
    if isinstance(service_id, ServiceAddress):
        return _service_path(service_id, "GPServer", base_url)
    if not isinstance(service_id, str) or not service_id.strip():
        raise HonuaPrintingError("service_id must be a non-empty string or ServiceAddress.")
    encoded_segments: list[str] = []
    for segment in service_id.strip().split("/"):
        try:
            encoded_segments.append(encode_path_segment(segment.strip()))
        except ValueError as exc:
            raise HonuaPrintingError(f"Invalid service_id segment {segment!r}: {exc}") from exc
    return f"/rest/services/{'/'.join(encoded_segments)}/GPServer"


def encode_task_segment(task_name: str) -> str:
    """URL-encode a GPServer task name as a single path segment."""
    return encode_path_segment(task_name)


def validate_job_id(job_id: str) -> str:
    """Validate and URL-encode a print job identifier."""
    if not isinstance(job_id, str) or not job_id.strip():
        raise HonuaPrintingError("job_id must be a non-empty string.")
    try:
        return encode_path_segment(job_id.strip())
    except ValueError as exc:
        raise HonuaPrintingError(str(exc)) from exc


def validate_max_bytes(value: int) -> int:
    """Validate that a download byte budget is a strict positive integer."""
    return validate_positive_byte_budget(value, "max_bytes", HonuaPrintingError)


def validate_wait_options(options: PrintWaitOptions | None) -> PrintWaitOptions:
    """Validate polling interval, timeout, and failure behavior options."""
    opts = options or PrintWaitOptions()
    if isinstance(opts.poll_interval, bool) or not math.isfinite(float(opts.poll_interval)) or opts.poll_interval < 0:
        raise HonuaPrintingError("poll_interval must be a finite non-negative number.")
    if opts.timeout is not None and (
        isinstance(opts.timeout, bool) or not math.isfinite(float(opts.timeout)) or opts.timeout < 0
    ):
        raise HonuaPrintingError("timeout must be a finite non-negative number or None.")
    if opts.on_failure not in _SUPPORTED_FAILURE_BEHAVIORS:
        raise HonuaPrintingError(f"Unsupported on_failure behavior: {opts.on_failure!r}.")
    return opts


def _drop_none(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
    return {key: val for key, val in pairs if val is not None}


def _serialize_sr(sr: PrintSpatialReference) -> dict[str, Any]:
    return _drop_none((("wkid", sr.wkid), ("latestWkid", sr.latest_wkid), ("wkt", sr.wkt)))


def _serialize_extent(extent: PrintMapExtent) -> dict[str, Any]:
    for val in (extent.xmin, extent.ymin, extent.xmax, extent.ymax):
        if isinstance(val, bool) or not math.isfinite(float(val)):
            raise HonuaPrintingError("PrintMapExtent coordinates must be finite numbers.")
    return _drop_none((
        ("xmin", extent.xmin),
        ("ymin", extent.ymin),
        ("xmax", extent.xmax),
        ("ymax", extent.ymax),
        ("spatialReference", _serialize_sr(extent.spatial_reference) if extent.spatial_reference else None),
    ))


def _serialize_map_options(opts: PrintMapOptions) -> dict[str, Any]:
    return _drop_none((
        ("extent", _serialize_extent(opts.extent) if opts.extent else None),
        ("scale", opts.scale),
        ("spatialReference", _serialize_sr(opts.spatial_reference) if opts.spatial_reference else None),
    ))


def _serialize_layer(layer: PrintOperationalLayer) -> dict[str, Any]:
    return _drop_none((
        ("id", layer.id),
        ("title", layer.title),
        ("url", layer.url),
        ("opacity", layer.opacity),
        ("visibility", layer.visibility),
    ))


def _serialize_export_options(opts: PrintMapExportOptions) -> dict[str, Any]:
    data: dict[str, Any] = {}
    if opts.dpi is not None:
        if isinstance(opts.dpi, bool) or not isinstance(opts.dpi, int) or opts.dpi < 1:
            raise HonuaPrintingError("export_options.dpi must be a positive integer.")
        data["dpi"] = opts.dpi
    if opts.output_size is not None:
        if len(opts.output_size) != _PAIR_LEN or any(
            isinstance(v, bool) or not isinstance(v, int) or v < 1 for v in opts.output_size
        ):
            raise HonuaPrintingError("export_options.output_size must be a pair of positive integers.")
        data["outputSize"] = [opts.output_size[0], opts.output_size[1]]
    return data


def _serialize_layout_options(opts: PrintMapLayoutOptions) -> dict[str, Any]:
    return _drop_none((
        ("titleText", opts.title_text),
        ("authorText", opts.author_text),
        ("copyrightText", opts.copyright_text),
        ("showLegend", opts.show_legend),
    ))


def serialize_map_request(map_request: PrintMapRequest | Mapping[str, Any]) -> str:
    """Serialize a typed ``PrintMapRequest`` or raw mapping into wire JSON."""
    if isinstance(map_request, Mapping):
        if not map_request:
            raise HonuaPrintingError("map_request mapping must not be empty.")
        return json.dumps(dict(map_request), separators=(",", ":"))
    if not isinstance(map_request, PrintMapRequest):
        raise HonuaPrintingError("map_request must be a PrintMapRequest or mapping.")
    export_opts = _serialize_export_options(map_request.export_options) if map_request.export_options else None
    layout_opts = _serialize_layout_options(map_request.layout_options) if map_request.layout_options else None
    payload = _drop_none((
        ("mapOptions", _serialize_map_options(map_request.map_options) if map_request.map_options else None),
        (
            "operationalLayers",
            [_serialize_layer(layer) for layer in map_request.operational_layers]
            if map_request.operational_layers
            else None,
        ),
        ("exportOptions", export_opts),
        ("layoutOptions", layout_opts),
        ("baseMap", dict(map_request.base_map) if map_request.base_map is not None else None),
    ))
    return json.dumps(payload, separators=(",", ":"))


def build_export_form(
    map_request: PrintMapRequest | Mapping[str, Any],
    options: PrintExportOptions | None = None,
) -> dict[str, str]:
    """Build URL-encoded form parameters for ``execute`` or ``submitJob``."""
    opts = options or PrintExportOptions()
    if opts.mode not in _SUPPORTED_MODES:
        raise HonuaPrintingError(f"Unsupported execution mode: {opts.mode!r}. Expected 'sync' or 'async'.")
    form: dict[str, str] = {"Web_Map_as_JSON": serialize_map_request(map_request), "f": "json"}
    if opts.format is not None:
        fmt = opts.format.strip().upper()
        if fmt not in _SUPPORTED_FORMATS:
            raise HonuaPrintingError(f"Unsupported format {opts.format!r}. Supported: PDF, PNG32, JPG.")
        form["Format"] = fmt
    if opts.layout_template is not None:
        template = opts.layout_template.strip()
        if not template:
            raise HonuaPrintingError("layout_template must not be empty.")
        form["Layout_Template"] = template
    return form


def _parse_messages(raw: Any) -> tuple[PrintJobMessage, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        PrintJobMessage(
            message_type=str(item["type"]) if isinstance(item.get("type"), str) else None,
            description=str(item["description"]) if isinstance(item.get("description"), str) else "",
        )
        for item in raw
        if isinstance(item, Mapping)
    )


def _parse_float_pair(raw: Any, label: str) -> tuple[float, float]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)) or len(raw) != _PAIR_LEN:
        raise HonuaPrintingError(f"Expected 2-element numeric sequence for {label}.")
    first, second = raw[0], raw[1]
    if isinstance(first, bool) or isinstance(second, bool):
        raise HonuaPrintingError(f"Expected numeric values for {label}.")
    try:
        pair = (float(first), float(second))
    except (TypeError, ValueError, OverflowError) as exc:
        raise HonuaPrintingError(f"Expected numeric values for {label}.") from exc
    if not (math.isfinite(pair[0]) and math.isfinite(pair[1])):
        raise HonuaPrintingError(f"Expected finite numeric values for {label}.")
    return pair


def _parse_layout_element(raw: Any) -> PrintLayoutElement | None:
    if not isinstance(raw, Mapping):
        return None
    elem_type = raw.get("type")
    return PrintLayoutElement(
        element_type=str(elem_type) if isinstance(elem_type, str) else "",
        is_visible=bool(raw.get("isVisible")),
    )


def _parse_layout_options(raw: Any) -> PrintLayoutOptionsInfo | None:
    if not isinstance(raw, Mapping):
        return None
    return PrintLayoutOptionsInfo(
        title_text=_parse_layout_element(raw.get("titleText")),
        legend_options=_parse_layout_element(raw.get("legendOptions")),
        scale_bar_options=_parse_layout_element(raw.get("scaleBarOptions")),
        copyright_text=_parse_layout_element(raw.get("copyrightText")),
    )


def _parse_template_entry(item: Mapping[str, Any]) -> PrintLayoutTemplateInfo:
    name = item.get("layoutTemplate")
    if not isinstance(name, str) or not name:
        raise HonuaPrintingError("Layout template entry is missing layoutTemplate.")
    page_units = item.get("pageUnits")
    return PrintLayoutTemplateInfo(
        layout_template=name,
        page_size=_parse_float_pair(item.get("pageSize"), "pageSize"),
        page_units=str(page_units) if isinstance(page_units, str) else "",
        map_frame_size=_parse_float_pair(item.get("webMapFrameSize"), "webMapFrameSize"),
        layout_options=_parse_layout_options(item.get("layoutOptions")),
    )


def parse_task_info(payload: JsonObject) -> PrintTaskInfo:
    """Parse ``Export Web Map Task`` metadata into :class:`PrintTaskInfo`."""
    params_raw = payload.get("parameters")
    parameters: list[PrintTaskParameter] = []
    formats: tuple[str, ...] = ()
    templates: tuple[str, ...] = ()
    if isinstance(params_raw, list):
        for item in params_raw:
            if not isinstance(item, Mapping):
                continue
            choices = tuple(str(c) for c in item.get("choiceList", []) if isinstance(c, str))
            param = PrintTaskParameter(
                name=str(item.get("name", "")),
                data_type=str(item.get("dataType", "")),
                display_name=str(item["displayName"]) if isinstance(item.get("displayName"), str) else None,
                direction=str(item["direction"]) if isinstance(item.get("direction"), str) else None,
                default_value=str(item["defaultValue"]) if isinstance(item.get("defaultValue"), str) else None,
                choice_list=choices,
            )
            parameters.append(param)
            if param.name == "Format":
                formats = choices
            elif param.name == "Layout_Template":
                templates = choices
    display_name = payload.get("displayName")
    return PrintTaskInfo(
        name=str(payload.get("name", EXPORT_TASK_NAME)),
        display_name=str(display_name) if isinstance(display_name, str) else None,
        parameters=tuple(parameters),
        formats=formats,
        layout_templates=templates,
        raw=dict(payload),
    )


def parse_layout_templates(payload: JsonObject) -> tuple[PrintLayoutTemplateInfo, ...]:
    """Parse ``Get Layout Templates Info Task/execute`` response."""
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        return ()
    target = next(
        (r for r in results if isinstance(r, Mapping) and r.get("paramName") == "Output_JSON"),
        results[0] if isinstance(results[0], Mapping) else None,
    )
    if not isinstance(target, Mapping):
        return ()
    raw_value = target.get("value")
    if isinstance(raw_value, str):
        try:
            raw_value = json.loads(raw_value)
        except (ValueError, RecursionError) as exc:
            raise HonuaPrintingError(f"Layout template value is not valid JSON: {exc}") from exc
    if not isinstance(raw_value, list):
        return ()
    return tuple(_parse_template_entry(item) for item in raw_value if isinstance(item, Mapping))


def parse_submit_job_response(payload: JsonObject) -> PrintJobSubmission:
    """Parse ``Export Web Map Task/submitJob`` JSON response."""
    job_id = payload.get("jobId")
    job_status = payload.get("jobStatus")
    if not isinstance(job_id, str) or not job_id.strip():
        raise HonuaPrintingError("Print submitJob response is missing jobId.")
    if not isinstance(job_status, str) or not job_status.strip():
        raise HonuaPrintingError("Print submitJob response is missing jobStatus.")
    return PrintJobSubmission(job_id=job_id, job_status=job_status, raw=dict(payload))


def parse_job_status_response(payload: JsonObject) -> PrintJobStatus:
    """Parse ``Export Web Map Task/jobs/{jobId}`` JSON response."""
    job_id = payload.get("jobId")
    job_status = payload.get("jobStatus")
    if not isinstance(job_id, str) or not job_id.strip():
        raise HonuaPrintingError("Print job status response is missing jobId.")
    if not isinstance(job_status, str) or not job_status.strip():
        raise HonuaPrintingError("Print job status response is missing jobStatus.")
    results: dict[str, str] = {}
    raw_results = payload.get("results")
    if isinstance(raw_results, Mapping):
        for key, val in raw_results.items():
            if isinstance(val, Mapping) and isinstance(val.get("paramUrl"), str):
                results[str(key)] = val["paramUrl"]
    return PrintJobStatus(
        job_id=job_id,
        job_status=job_status,
        messages=_parse_messages(payload.get("messages")),
        results=results,
        raw=dict(payload),
    )


def _extract_result_url(entry: Mapping[str, Any]) -> str:
    value = entry.get("value")
    url = value.get("url") if isinstance(value, Mapping) else None
    if not isinstance(url, str) or not url.strip():
        raise HonuaPrintingError("Print output result is missing value.url.")
    return url


def parse_execute_response(payload: JsonObject) -> ExportMapResult:
    """Parse synchronous ``Export Web Map Task/execute`` JSON response."""
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        raise HonuaPrintingError("Print execute response is missing results.")
    entry = next(
        (r for r in results if isinstance(r, Mapping) and r.get("paramName") == "Output_File"),
        results[0] if isinstance(results[0], Mapping) else None,
    )
    if not isinstance(entry, Mapping):
        raise HonuaPrintingError("Print execute response is missing Output_File result.")
    return ExportMapResult(
        url=_extract_result_url(entry),
        param_name=str(entry.get("paramName") or "Output_File"),
        data_type=str(entry.get("dataType") or "GPDataFile"),
        messages=_parse_messages(payload.get("messages")),
        raw=dict(payload),
    )


def parse_job_result_response(
    payload: JsonObject,
    *,
    job_id: str | None = None,
    messages: tuple[PrintJobMessage, ...] = (),
) -> ExportMapResult:
    """Parse ``Export Web Map Task/jobs/{jobId}/results/Output_File`` JSON response."""
    return ExportMapResult(
        url=_extract_result_url(payload),
        param_name=str(payload.get("paramName") or "Output_File"),
        data_type=str(payload.get("dataType") or "GPDataFile"),
        job_id=job_id,
        messages=messages,
        raw=dict(payload),
    )
