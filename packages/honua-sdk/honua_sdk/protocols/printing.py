"""PrintingTools (GPServer) protocol clients for Honua Server."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

import anyio
import httpx

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from honua_sdk._geoprocessing_lifecycle import href_path_and_params
from honua_sdk._http import HTTP_LIBRARY_ERRORS, to_http_error, to_transport_error
from honua_sdk._responses import check_content
from honua_sdk._stream_bounds import (
    _read_bounded,
    _read_bounded_async,
    _read_error_body,
    _read_error_body_async,
    build_client_request_kwargs,
)
from honua_sdk.geoprocessing import _initial_poll_delay, _next_poll_delay
from honua_sdk.models import ServiceAddress

from ._base import _AsyncProtocol, _per_call_kwargs, _SyncProtocol
from ._printing_codec import (
    EXPORT_TASK_NAME,
    LAYOUT_TEMPLATES_TASK_NAME,
    build_export_form,
    encode_task_segment,
    parse_execute_response,
    parse_job_result_response,
    parse_job_status_response,
    parse_layout_templates,
    parse_submit_job_response,
    parse_task_info,
    resolve_printing_service_path,
    validate_job_id,
    validate_max_bytes,
    validate_wait_options,
)
from ._printing_models import (
    DEFAULT_PRINT_DOWNLOAD_MAX_BYTES,
    DEFAULT_PRINT_SERVICE_ID,
    FAILED_PRINT_JOB_STATUSES,
    TERMINAL_PRINT_JOB_STATUSES,
    ExportMapResult,
    HonuaPrintingError,
    PrintDownloadedFile,
    PrintDownloadOptions,
    PrintExecutionMode,
    PrintExportOptions,
    PrintFailureBehavior,
    PrintJobFailedError,
    PrintJobMessage,
    PrintJobStatus,
    PrintJobSubmission,
    PrintJobTimeoutError,
    PrintLayoutElement,
    PrintLayoutOptionsInfo,
    PrintLayoutTemplateInfo,
    PrintMapExportOptions,
    PrintMapExtent,
    PrintMapLayoutOptions,
    PrintMapOptions,
    PrintMapRequest,
    PrintOperationalLayer,
    PrintOutputFormat,
    PrintSpatialReference,
    PrintTaskInfo,
    PrintTaskParameter,
    PrintWaitOptions,
)

__all__ = [
    "DEFAULT_PRINT_DOWNLOAD_MAX_BYTES",
    "DEFAULT_PRINT_SERVICE_ID",
    "FAILED_PRINT_JOB_STATUSES",
    "TERMINAL_PRINT_JOB_STATUSES",
    "AsyncPrintingClient",
    "ExportMapResult",
    "HonuaPrintingError",
    "PrintDownloadOptions",
    "PrintDownloadedFile",
    "PrintExecutionMode",
    "PrintExportOptions",
    "PrintFailureBehavior",
    "PrintJobFailedError",
    "PrintJobMessage",
    "PrintJobStatus",
    "PrintJobSubmission",
    "PrintJobTimeoutError",
    "PrintLayoutElement",
    "PrintLayoutOptionsInfo",
    "PrintLayoutTemplateInfo",
    "PrintMapExportOptions",
    "PrintMapExtent",
    "PrintMapLayoutOptions",
    "PrintMapOptions",
    "PrintMapRequest",
    "PrintOperationalLayer",
    "PrintOutputFormat",
    "PrintSpatialReference",
    "PrintTaskInfo",
    "PrintTaskParameter",
    "PrintWaitOptions",
    "PrintingClient",
]

_EXPORT_TASK_SEGMENT = encode_task_segment(EXPORT_TASK_NAME)
_TEMPLATES_TASK_SEGMENT = encode_task_segment(LAYOUT_TEMPLATES_TASK_NAME)


def _resolve_download_budget(default_max_bytes: int, options: PrintDownloadOptions | None) -> int:
    if options is None or options.max_bytes is None:
        return default_max_bytes
    return validate_max_bytes(options.max_bytes)


def _extract_download_href(result: ExportMapResult | str) -> str:
    href = result.url if isinstance(result, ExportMapResult) else result
    if not isinstance(href, str) or not href.strip():
        raise HonuaPrintingError("result URL must be a non-empty string.")
    return href.strip()


def _download_stream_kwargs(
    client: Any,
    href: str,
    options: PrintDownloadOptions | None,
) -> tuple[dict[str, Any], str, dict[str, str]]:
    path, params = href_path_and_params(href, client._base_url)
    opts: dict[str, Any] = {"params": params or None}
    if options is not None:
        if options.extra_headers is not None:
            opts["headers"] = dict(options.extra_headers)
        if options.timeout is not None:
            opts["timeout"] = options.timeout
    kwargs = build_client_request_kwargs(client, ("GET", path), opts)
    extensions = dict(kwargs.get("extensions") or {})
    extensions["honua_stream_bounded"] = True
    kwargs["extensions"] = extensions
    kwargs["follow_redirects"] = False
    return kwargs, path, params


def _build_downloaded_file(response: httpx.Response, body: bytes) -> PrintDownloadedFile:
    check_content(response, body)
    return PrintDownloadedFile(
        content=body,
        content_type=response.headers.get("content-type"),
        url=str(response.url),
        content_disposition=response.headers.get("content-disposition"),
        status_code=response.status_code,
    )


def _compute_sleep_delay(
    poll_delay: float,
    deadline: float | None,
    status_and_timeout: tuple[PrintJobStatus, float | None],
) -> float:
    if deadline is None:
        return poll_delay
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        status, timeout = status_and_timeout
        raise PrintJobTimeoutError(status, timeout)
    return min(poll_delay, remaining)


def _finalize_terminal_status(status: PrintJobStatus, opts: PrintWaitOptions) -> PrintJobStatus:
    if not status.succeeded and opts.on_failure == "raise":
        raise PrintJobFailedError(status)
    return status


def _strict_wait_options(options: PrintWaitOptions | None) -> PrintWaitOptions:
    opts = validate_wait_options(options)
    return PrintWaitOptions(poll_interval=opts.poll_interval, timeout=opts.timeout, on_failure="raise")


class PrintingClient(_SyncProtocol):
    """Synchronous Honua PrintingTools client targeting ``GPServer`` print tasks."""

    def __init__(
        self,
        client: SupportsSyncRequest,
        service_id: str | ServiceAddress = DEFAULT_PRINT_SERVICE_ID,
        *,
        max_download_bytes: int = DEFAULT_PRINT_DOWNLOAD_MAX_BYTES,
    ) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = resolve_printing_service_path(service_id, str(client._base_url))
        self.max_download_bytes = validate_max_bytes(max_download_bytes)
        self._export_task_path = f"{self.path}/{_EXPORT_TASK_SEGMENT}"
        self._templates_task_path = f"{self.path}/{_TEMPLATES_TASK_SEGMENT}"

    def task_info(self) -> PrintTaskInfo:
        """Describe ``Export Web Map Task`` including advertised formats and templates."""
        return parse_task_info(self._json("GET", self._export_task_path, params={"f": "json"}))

    def list_templates(self) -> tuple[PrintLayoutTemplateInfo, ...]:
        """List available print layout templates via ``Get Layout Templates Info Task``."""
        payload = self._json("GET", f"{self._templates_task_path}/execute", params={"f": "json"})
        return parse_layout_templates(payload)

    def submit_job(
        self,
        map_request: PrintMapRequest | Mapping[str, Any],
        options: PrintExportOptions | None = None,
    ) -> PrintJobSubmission:
        """Submit an asynchronous print job via ``Export Web Map Task/submitJob``."""
        form = build_export_form(map_request, options)
        return parse_submit_job_response(self._json("POST", f"{self._export_task_path}/submitJob", data=form))

    def job_status(self, job_id: str) -> PrintJobStatus:
        """Fetch current status and messages for an asynchronous print job."""
        segment = validate_job_id(job_id)
        return parse_job_status_response(
            self._json("GET", f"{self._export_task_path}/jobs/{segment}", params={"f": "json"})
        )

    def wait_for_job(self, job_id: str, options: PrintWaitOptions | None = None) -> PrintJobStatus:
        """Poll an asynchronous print job until it reaches a terminal state."""
        opts = validate_wait_options(options)
        current = self.job_status(job_id)
        deadline = None if opts.timeout is None else time.monotonic() + opts.timeout
        poll_delay = _initial_poll_delay(opts.poll_interval)
        while not current.is_terminal:
            time.sleep(_compute_sleep_delay(poll_delay, deadline, (current, opts.timeout)))
            current = self.job_status(job_id)
            poll_delay = _next_poll_delay(poll_delay)
        return _finalize_terminal_status(current, opts)

    def job_result(self, job_id: str) -> ExportMapResult:
        """Fetch the ``Output_File`` download URL for a completed print job."""
        segment = validate_job_id(job_id)
        payload = self._json(
            "GET", f"{self._export_task_path}/jobs/{segment}/results/Output_File", params={"f": "json"}
        )
        return parse_job_result_response(payload, job_id=job_id.strip())

    def export_map(
        self,
        map_request: PrintMapRequest | Mapping[str, Any],
        options: PrintExportOptions | None = None,
    ) -> ExportMapResult:
        """Export a map synchronously via ``execute`` or asynchronously via ``submitJob``."""
        opts = options or PrintExportOptions()
        form = build_export_form(map_request, opts)
        if opts.mode == "sync":
            return parse_execute_response(self._json("POST", f"{self._export_task_path}/execute", data=form))
        submission = parse_submit_job_response(self._json("POST", f"{self._export_task_path}/submitJob", data=form))
        terminal = self.wait_for_job(submission.job_id, _strict_wait_options(opts.wait))
        segment = validate_job_id(submission.job_id)
        payload = self._json(
            "GET", f"{self._export_task_path}/jobs/{segment}/results/Output_File", params={"f": "json"}
        )
        return parse_job_result_response(payload, job_id=submission.job_id, messages=terminal.messages)

    def download_result(
        self,
        result: ExportMapResult | str,
        options: PrintDownloadOptions | None = None,
    ) -> PrintDownloadedFile:
        """Download a print output file within the configured byte budget."""
        href = _extract_download_href(result)
        budget = _resolve_download_budget(self.max_download_bytes, options)
        kwargs, path, params = _download_stream_kwargs(self.client, href, options)
        http_client = getattr(self.client, "_client", None)
        if isinstance(http_client, httpx.Client):
            try:
                with http_client.stream(**kwargs) as response:
                    if not response.is_success:
                        _read_error_body(response)
                        raise to_http_error(response)
                    return _build_downloaded_file(response, _read_bounded(response, budget))
            except HTTP_LIBRARY_ERRORS as exc:
                raise to_transport_error(exc) from exc
        call_kwargs = _per_call_kwargs(
            timeout=options.timeout if options is not None else None,
            extra_headers=options.extra_headers if options is not None else None,
        )
        response = self.client._request("GET", path, params=params or None, **call_kwargs)
        return _build_downloaded_file(response, _read_bounded(response, budget))


class AsyncPrintingClient(_AsyncProtocol):
    """Asynchronous Honua PrintingTools client targeting ``GPServer`` print tasks."""

    def __init__(
        self,
        client: SupportsAsyncRequest,
        service_id: str | ServiceAddress = DEFAULT_PRINT_SERVICE_ID,
        *,
        max_download_bytes: int = DEFAULT_PRINT_DOWNLOAD_MAX_BYTES,
    ) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = resolve_printing_service_path(service_id, str(client._base_url))
        self.max_download_bytes = validate_max_bytes(max_download_bytes)
        self._export_task_path = f"{self.path}/{_EXPORT_TASK_SEGMENT}"
        self._templates_task_path = f"{self.path}/{_TEMPLATES_TASK_SEGMENT}"

    async def task_info(self) -> PrintTaskInfo:
        """Describe ``Export Web Map Task`` including advertised formats and templates."""
        return parse_task_info(await self._json("GET", self._export_task_path, params={"f": "json"}))

    async def list_templates(self) -> tuple[PrintLayoutTemplateInfo, ...]:
        """List available print layout templates via ``Get Layout Templates Info Task``."""
        payload = await self._json("GET", f"{self._templates_task_path}/execute", params={"f": "json"})
        return parse_layout_templates(payload)

    async def submit_job(
        self,
        map_request: PrintMapRequest | Mapping[str, Any],
        options: PrintExportOptions | None = None,
    ) -> PrintJobSubmission:
        """Submit an asynchronous print job via ``Export Web Map Task/submitJob``."""
        form = build_export_form(map_request, options)
        return parse_submit_job_response(await self._json("POST", f"{self._export_task_path}/submitJob", data=form))

    async def job_status(self, job_id: str) -> PrintJobStatus:
        """Fetch current status and messages for an asynchronous print job."""
        segment = validate_job_id(job_id)
        return parse_job_status_response(
            await self._json("GET", f"{self._export_task_path}/jobs/{segment}", params={"f": "json"})
        )

    async def wait_for_job(self, job_id: str, options: PrintWaitOptions | None = None) -> PrintJobStatus:
        """Poll an asynchronous print job until it reaches a terminal state."""
        opts = validate_wait_options(options)
        current = await self.job_status(job_id)
        deadline = None if opts.timeout is None else time.monotonic() + opts.timeout
        poll_delay = _initial_poll_delay(opts.poll_interval)
        while not current.is_terminal:
            await anyio.sleep(_compute_sleep_delay(poll_delay, deadline, (current, opts.timeout)))
            current = await self.job_status(job_id)
            poll_delay = _next_poll_delay(poll_delay)
        return _finalize_terminal_status(current, opts)

    async def job_result(self, job_id: str) -> ExportMapResult:
        """Fetch the ``Output_File`` download URL for a completed print job."""
        segment = validate_job_id(job_id)
        payload = await self._json(
            "GET", f"{self._export_task_path}/jobs/{segment}/results/Output_File", params={"f": "json"}
        )
        return parse_job_result_response(payload, job_id=job_id.strip())

    async def export_map(
        self,
        map_request: PrintMapRequest | Mapping[str, Any],
        options: PrintExportOptions | None = None,
    ) -> ExportMapResult:
        """Export a map synchronously via ``execute`` or asynchronously via ``submitJob``."""
        opts = options or PrintExportOptions()
        form = build_export_form(map_request, opts)
        if opts.mode == "sync":
            return parse_execute_response(await self._json("POST", f"{self._export_task_path}/execute", data=form))
        submission = parse_submit_job_response(
            await self._json("POST", f"{self._export_task_path}/submitJob", data=form)
        )
        terminal = await self.wait_for_job(submission.job_id, _strict_wait_options(opts.wait))
        segment = validate_job_id(submission.job_id)
        payload = await self._json(
            "GET", f"{self._export_task_path}/jobs/{segment}/results/Output_File", params={"f": "json"}
        )
        return parse_job_result_response(payload, job_id=submission.job_id, messages=terminal.messages)

    async def download_result(
        self,
        result: ExportMapResult | str,
        options: PrintDownloadOptions | None = None,
    ) -> PrintDownloadedFile:
        """Download a print output file within the configured byte budget."""
        href = _extract_download_href(result)
        budget = _resolve_download_budget(self.max_download_bytes, options)
        kwargs, path, params = _download_stream_kwargs(self.client, href, options)
        http_client = getattr(self.client, "_client", None)
        if isinstance(http_client, httpx.AsyncClient):
            try:
                async with http_client.stream(**kwargs) as response:
                    if not response.is_success:
                        await _read_error_body_async(response)
                        raise to_http_error(response)
                    return _build_downloaded_file(response, await _read_bounded_async(response, budget))
            except HTTP_LIBRARY_ERRORS as exc:
                raise to_transport_error(exc) from exc
        call_kwargs = _per_call_kwargs(
            timeout=options.timeout if options is not None else None,
            extra_headers=options.extra_headers if options is not None else None,
        )
        response = await self.client._request("GET", path, params=params or None, **call_kwargs)
        return _build_downloaded_file(response, await _read_bounded_async(response, budget))
