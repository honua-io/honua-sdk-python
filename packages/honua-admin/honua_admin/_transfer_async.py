"""Async dataset import and layer export execution helpers for Honua Admin."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

import httpx
from honua_sdk._stream_bounds import _read_bounded_async, _read_error_body_async
from honua_sdk.errors import HonuaError
from honua_sdk.http import (
    AsyncNonClosingTransport,
    encode_request_path,
    join_base_path,
    merge_request_headers,
    to_http_error,
    to_transport_error,
)

from . import _endpoints
from ._transfer_codec import (
    IMPORT_UPLOAD_URL_PATH,
    MAX_ACCEPTED_BODY_BYTES,
    ExportStreamSink,
    build_layer_export_path_and_params,
    build_multipart_import_fields,
    build_url_import_payload,
    check_export_content_length,
    import_job_cancel_path,
    import_job_path,
    next_poll_delay,
    operation_status_path,
    outcome_from_import_job,
    parse_import_response,
    poll_deadline,
    read_file_import_source,
    reject_export_redirect,
    resolve_export_download_url,
)
from ._transfer_models import (
    DEFAULT_MAX_EXPORT_BYTES,
    CancelImportJobResponse,
    DatasetImportOutcome,
    DatasetImportRequest,
    ExportAcceptedResponse,
    ExportJobStatus,
    FileImportSource,
    ImportJobStatus,
    LayerExportRequest,
    LayerExportResult,
    TransferPollOptions,
    TransferRequestOptions,
)

if TYPE_CHECKING:
    from ._async_client import AsyncHonuaAdminClient


@dataclass(frozen=True, slots=True)
class _StreamTarget:
    destination: Path | str | BinaryIO | None = None
    max_bytes: int = DEFAULT_MAX_EXPORT_BYTES
    metadata: tuple[ExportAcceptedResponse | None, ExportJobStatus | None, str | None] = (
        None,
        None,
        None,
    )


def _req_kwargs(options: TransferRequestOptions | None) -> dict[str, Any]:
    if options is None:
        return {}
    return {
        "timeout": options.timeout,
        "extra_headers": options.extra_headers,
    }


def _dict_payload(payload: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(payload, Mapping):
        raise HonuaError(f"Expected JSON object in {label} response, got {type(payload).__name__}.")
    return payload


class AsyncAdminTransferRunner:
    """Executes dataset import and layer export flows against an admin client."""

    def __init__(self, admin: AsyncHonuaAdminClient) -> None:
        self._admin = admin

    async def import_dataset(
        self,
        request: DatasetImportRequest,
        *,
        poll: TransferPollOptions | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> DatasetImportOutcome:
        """Submit a file or URL import and optionally poll until terminal."""
        outcome = await self._submit_import(request, request_options)
        if poll is None or outcome.status != "queued" or outcome.job_id is None:
            return outcome
        job = await self.wait_for_import_job(outcome.job_id, poll=poll, request_options=request_options)
        return outcome_from_import_job(job, outcome.background)

    async def _submit_import(
        self,
        request: DatasetImportRequest,
        options: TransferRequestOptions | None,
    ) -> DatasetImportOutcome:
        idem_key = options.idempotency_key if options is not None else None
        extra_headers = options.extra_headers if options is not None else None
        timeout = options.timeout if options is not None else None
        headers = self._admin._idempotency_headers(idem_key, extra=extra_headers)
        if isinstance(request.source, FileImportSource):
            filename, content, content_type = read_file_import_source(request.source)
            response = await self._admin._request(
                "POST",
                _endpoints.IMPORT_UPLOAD_PATH,
                files={"file": (filename, content, content_type)},
                data=build_multipart_import_fields(request),
                headers=headers,
                timeout=timeout,
            )
        else:
            response = await self._admin._request(
                "POST",
                IMPORT_UPLOAD_URL_PATH,
                json_body=build_url_import_payload(request),
                headers=headers,
                timeout=timeout,
            )
        return parse_import_response(response.status_code, _endpoints.unwrap_envelope(response))

    async def get_import_job(
        self,
        job_id: str,
        *,
        request_options: TransferRequestOptions | None = None,
    ) -> ImportJobStatus:
        """Fetch current progress and receipt for an import job."""
        payload = await self._admin._request_json(
            "GET",
            import_job_path(job_id),
            **_req_kwargs(request_options),
        )
        return ImportJobStatus.from_dict(_dict_payload(payload, "import job"))

    async def wait_for_import_job(
        self,
        job_id: str,
        *,
        poll: TransferPollOptions | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> ImportJobStatus:
        """Poll an import job until it reaches a terminal state."""
        opts = poll or TransferPollOptions()
        deadline = poll_deadline(opts.timeout)
        while True:
            status = await self.get_import_job(job_id, request_options=request_options)
            if status.is_terminal:
                return status
            await asyncio.sleep(next_poll_delay(deadline, opts.poll_interval, f"import job {job_id!r}"))

    async def cancel_import_job(
        self,
        job_id: str,
        *,
        request_options: TransferRequestOptions | None = None,
    ) -> CancelImportJobResponse:
        """Request cancellation of a queued or running import job."""
        idem_key = request_options.idempotency_key if request_options is not None else None
        extra_headers = request_options.extra_headers if request_options is not None else None
        timeout = request_options.timeout if request_options is not None else None
        payload = await self._admin._request_json(
            "POST",
            import_job_cancel_path(job_id),
            headers=self._admin._idempotency_headers(idem_key, extra=extra_headers),
            timeout=timeout,
        )
        return CancelImportJobResponse.from_dict(_dict_payload(payload, "cancel import job"))

    async def get_export_job(
        self,
        operation_id: str,
        *,
        request_options: TransferRequestOptions | None = None,
    ) -> ExportJobStatus:
        """Fetch current progress for an asynchronous layer export operation."""
        payload = await self._admin._request_json(
            "GET",
            operation_status_path(operation_id),
            **_req_kwargs(request_options),
        )
        return ExportJobStatus.from_dict(_dict_payload(payload, "export operation"))

    async def wait_for_export_job(
        self,
        operation_id: str,
        *,
        poll: TransferPollOptions | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> ExportJobStatus:
        """Poll an asynchronous layer export operation until terminal."""
        opts = poll or TransferPollOptions()
        deadline = poll_deadline(opts.timeout)
        while True:
            status = await self.get_export_job(operation_id, request_options=request_options)
            if status.is_terminal:
                return status
            delay = next_poll_delay(deadline, opts.poll_interval, f"export operation {operation_id!r}")
            await asyncio.sleep(delay)

    async def export_layer(
        self,
        request: LayerExportRequest,
        *,
        poll: TransferPollOptions | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> LayerExportResult:
        """Export a layer via bounded streaming or HTTP 202 async job polling."""
        result = await self._stream_layer_export(request, request_options)
        if result.accepted is None or poll is None:
            return result
        accepted = result.accepted
        job = await self.wait_for_export_job(
            accepted.operation_id,
            poll=poll,
            request_options=request_options,
        )
        if job.succeeded and job.download_url:
            dl_target = _StreamTarget(
                destination=request.destination,
                max_bytes=request.max_bytes,
                metadata=(accepted, job, job.download_url),
            )
            return await self._download_url(job.download_url, dl_target, request_options)
        return LayerExportResult(
            status=job.status,
            accepted=accepted,
            job=job,
            download_url=job.download_url,
            error_message=job.error_message,
            warnings=job.warnings,
        )

    async def download_export(
        self,
        download_url: str,
        *,
        destination: Path | str | BinaryIO | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> LayerExportResult:
        """Stream an export artifact from a server-returned download URL."""
        max_bytes = request_options.max_bytes if request_options is not None else DEFAULT_MAX_EXPORT_BYTES
        target = _StreamTarget(
            destination=destination,
            max_bytes=max_bytes,
            metadata=(None, None, download_url),
        )
        return await self._download_url(download_url, target, request_options)

    def _build_same_origin_stream_kwargs(
        self,
        url: httpx.URL,
        params: Mapping[str, str] | None,
        options: TransferRequestOptions | None,
    ) -> dict[str, Any]:
        extra_headers = options.extra_headers if options is not None else None
        timeout = options.timeout if options is not None else None
        kwargs: dict[str, Any] = {
            "method": "GET",
            "url": url,
            "params": params,
            "headers": merge_request_headers(None, extra_headers, None),
            "follow_redirects": False,
        }
        _endpoints.apply_request_overrides(
            kwargs,
            timeout,
            (self._admin._options_timeout, self._admin._options_max_retries),
        )
        return kwargs

    async def _stream_layer_export(
        self,
        request: LayerExportRequest,
        options: TransferRequestOptions | None = None,
    ) -> LayerExportResult:
        path, params = build_layer_export_path_and_params(request)
        target = _StreamTarget(destination=request.destination, max_bytes=request.max_bytes)
        base_url = self._admin._base_url
        url = base_url.copy_with(raw_path=encode_request_path(join_base_path(base_url, path)))
        kwargs = self._build_same_origin_stream_kwargs(url, params, options)
        try:
            async with self._admin._client.stream(**kwargs) as response:
                if response.status_code == HTTPStatus.ACCEPTED:
                    await _read_bounded_async(response, MAX_ACCEPTED_BODY_BYTES)
                    payload = _dict_payload(_endpoints.unwrap_envelope(response), "export accepted")
                    accepted = ExportAcceptedResponse.from_dict(payload)
                    return LayerExportResult(status="queued", accepted=accepted)
                return await self._consume_export_response(response, target)
        except httpx.HTTPError as exc:
            raise to_transport_error(exc) from exc

    async def _download_url(
        self,
        download_url: str,
        target: _StreamTarget,
        options: TransferRequestOptions | None,
    ) -> LayerExportResult:
        approved = options.approved_download_origins if options is not None else None
        resolved, is_same_origin = resolve_export_download_url(
            download_url,
            self._admin._base_url,
            approved,
        )
        if is_same_origin:
            kwargs = self._build_same_origin_stream_kwargs(resolved, None, options)
            try:
                async with self._admin._client.stream(**kwargs) as response:
                    return await self._consume_export_response(response, target)
            except httpx.HTTPError as exc:
                raise to_transport_error(exc) from exc
        return await self._stream_off_origin(resolved, target, options)

    async def _stream_off_origin(
        self,
        url: httpx.URL,
        target: _StreamTarget,
        options: TransferRequestOptions | None,
    ) -> LayerExportResult:
        raw_transport = self._admin._init_transport or getattr(self._admin._client, "_transport", None)
        transport = AsyncNonClosingTransport(raw_transport) if raw_transport is not None else None
        timeout = (
            options.timeout
            if options is not None and options.timeout is not None
            else self._admin._init_timeout
        )
        try:
            async with (
                httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False) as anon,
                anon.stream("GET", str(url)) as response,
            ):
                return await self._consume_export_response(response, target)
        except httpx.HTTPError as exc:
            raise to_transport_error(exc) from exc

    async def _consume_export_response(
        self,
        response: httpx.Response,
        target: _StreamTarget,
    ) -> LayerExportResult:
        reject_export_redirect(response)
        if not response.is_success:
            await _read_error_body_async(response)
            raise to_http_error(response)
        check_export_content_length(response, target.max_bytes)
        with ExportStreamSink(target.destination, target.max_bytes) as sink:
            async for chunk in response.aiter_bytes():
                sink.write(chunk)
        return sink.build_result(response.headers, target.metadata)
