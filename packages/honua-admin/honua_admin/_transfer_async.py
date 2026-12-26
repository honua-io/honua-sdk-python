"""Async dataset import and layer export mixin for Honua Admin clients."""

from __future__ import annotations

from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

import anyio
import httpx
from honua_sdk._stream_bounds import _read_bounded_async, _read_error_body_async
from honua_sdk.errors import HonuaError
from honua_sdk.http import (
    HTTP_LIBRARY_ERRORS,
    AsyncRetryingClientRoutes,
    check_content,
    decode_model,
    encode_request_path,
    join_base_path,
    sticky_timeout,
    to_http_error,
    to_transport_error,
)

from . import _endpoints
from ._export_models import (
    ExportAcceptedResponse,
    ExportJobStatus,
    ExportStreamMetadata,
    LayerExportRequest,
    LayerExportResult,
    StreamRequestConfig,
    StreamTarget,
    build_same_origin_stream_kwargs,
    require_json_object,
    transfer_request_kwargs,
)
from ._export_sink import ExportStreamSink, check_export_is_complete
from ._transfer_codec import (
    IMPORT_UPLOAD_URL_PATH,
    MAX_ACCEPTED_BODY_BYTES,
    MAX_ERROR_REPORT_BYTES,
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
    FileImportSource,
    ImportJobStatus,
    TransferPollOptions,
    TransferRequestOptions,
)


class AsyncAdminTransferMixin:
    """Dataset import and layer export methods mixed into :class:`AsyncHonuaAdminClient`."""

    if TYPE_CHECKING:
        _base_url: httpx.URL
        _client: httpx.AsyncClient
        _init_timeout: float
        _init_transport: httpx.AsyncBaseTransport | None
        _options_timeout: float | None
        _options_max_retries: int | None
        _idempotency_headers: Any
        _request: Any
        _request_json: Any

    async def import_dataset(
        self,
        request: DatasetImportRequest,
        *,
        poll: TransferPollOptions | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> DatasetImportOutcome:
        """Import a dataset from a file upload or remote URL, optionally polling to completion.

        A refused synchronous import raises ``HonuaHttpError`` carrying the
        server's problem: ``machine_code`` and ``field_errors`` hold the import
        error code, per-row errors and warnings. A ``failed`` outcome comes from
        a failed background job, or from servers that still answer HTTP 200 with
        ``success=False``.
        """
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
        headers = self._idempotency_headers(idem_key, extra=extra_headers)
        if isinstance(request.source, FileImportSource):
            filename, content, content_type = read_file_import_source(request.source)
            response = await self._request(
                "POST",
                _endpoints.IMPORT_UPLOAD_PATH,
                files={"file": (filename, content, content_type)},
                data=build_multipart_import_fields(request),
                headers=headers,
                timeout=timeout,
            )
        else:
            response = await self._request(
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
        """Fetch status and completion receipt for a background import job."""
        payload = await self._request_json(
            "GET",
            import_job_path(job_id),
            **transfer_request_kwargs(request_options),
        )
        return decode_model(ImportJobStatus.from_dict, require_json_object(payload, "import job"))

    async def wait_for_import_job(
        self,
        job_id: str,
        *,
        poll: TransferPollOptions | None = None,
        request_options: TransferRequestOptions | None = None,
    ) -> ImportJobStatus:
        """Poll a background import job until it reaches a terminal state."""
        opts = poll or TransferPollOptions()
        deadline = poll_deadline(opts.timeout)
        while True:
            status = await self.get_import_job(job_id, request_options=request_options)
            if status.is_terminal:
                return status
            await anyio.sleep(next_poll_delay(deadline, opts.poll_interval, f"import job {job_id!r}"))

    async def cancel_import_job(
        self,
        job_id: str,
        *,
        request_options: TransferRequestOptions | None = None,
    ) -> CancelImportJobResponse:
        """Request cancellation of a background import job."""
        idem_key = request_options.idempotency_key if request_options is not None else None
        extra_headers = request_options.extra_headers if request_options is not None else None
        timeout = request_options.timeout if request_options is not None else None
        payload = await self._request_json(
            "POST",
            import_job_cancel_path(job_id),
            headers=self._idempotency_headers(idem_key, extra=extra_headers),
            timeout=timeout,
        )
        return decode_model(CancelImportJobResponse.from_dict, require_json_object(payload, "cancel import job"))

    async def get_export_job(
        self,
        operation_id: str,
        *,
        request_options: TransferRequestOptions | None = None,
    ) -> ExportJobStatus:
        """Fetch status for an asynchronous layer export operation."""
        payload = await self._request_json(
            "GET",
            operation_status_path(operation_id),
            **transfer_request_kwargs(request_options),
        )
        return decode_model(ExportJobStatus.from_dict, require_json_object(payload, "export operation"))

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
            await anyio.sleep(delay)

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
        if job.succeeded:
            if not job.download_url:
                raise HonuaError(f"Export {accepted.operation_id!r} finished without a download address.")
            dl_target = StreamTarget(
                destination=request.destination,
                max_bytes=request.max_bytes,
                metadata=ExportStreamMetadata(accepted=accepted, job=job, download_url=job.download_url),
            )
            return await self._download_export_url(job.download_url, dl_target, request_options)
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
        """Stream an export artifact from a server-provided download URL."""
        max_bytes = request_options.max_bytes if request_options is not None else DEFAULT_MAX_EXPORT_BYTES
        target = StreamTarget(
            destination=destination,
            max_bytes=max_bytes,
            metadata=ExportStreamMetadata(download_url=download_url),
        )
        return await self._download_export_url(download_url, target, request_options)

    async def _stream_layer_export(
        self,
        request: LayerExportRequest,
        options: TransferRequestOptions | None = None,
    ) -> LayerExportResult:
        path, params = build_layer_export_path_and_params(request)
        target = StreamTarget(destination=request.destination, max_bytes=request.max_bytes)
        url = self._base_url.copy_with(raw_path=encode_request_path(join_base_path(self._base_url, path)))
        kwargs = build_same_origin_stream_kwargs(url, params, StreamRequestConfig(options, self))
        try:
            async with self._client.stream(**kwargs) as response:
                if response.status_code == HTTPStatus.ACCEPTED:
                    await _read_bounded_async(response, MAX_ACCEPTED_BODY_BYTES)
                    payload = require_json_object(
                        _endpoints.unwrap_envelope(response), "export accepted", status_code=HTTPStatus.ACCEPTED
                    )
                    accepted = decode_model(ExportAcceptedResponse.from_dict, payload)
                    return LayerExportResult(status="queued", accepted=accepted)
                return await self._consume_export_response(response, target)
        except HTTP_LIBRARY_ERRORS as exc:
            raise to_transport_error(exc) from exc

    async def _download_export_url(
        self,
        download_url: str,
        target: StreamTarget,
        options: TransferRequestOptions | None,
    ) -> LayerExportResult:
        approved = options.approved_download_origins if options is not None else None
        resolved, is_same_origin = resolve_export_download_url(download_url, self._base_url, approved)
        if is_same_origin:
            kwargs = build_same_origin_stream_kwargs(resolved, None, StreamRequestConfig(options, self))
            try:
                async with self._client.stream(**kwargs) as response:
                    return await self._consume_export_response(response, target)
            except HTTP_LIBRARY_ERRORS as exc:
                raise to_transport_error(exc) from exc
        return await self._stream_off_origin_export(resolved, target, options)

    async def _stream_off_origin_export(
        self,
        url: httpx.URL,
        target: StreamTarget,
        options: TransferRequestOptions | None,
    ) -> LayerExportResult:
        transport = AsyncRetryingClientRoutes(self._client)
        retries = self._options_max_retries
        extensions = None if retries is None else {"honua_max_retries": retries}
        timeout = (
            options.timeout
            if options is not None and options.timeout is not None
            else sticky_timeout(self)
        )
        try:
            async with (
                httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False) as anon,
                anon.stream("GET", str(url), extensions=extensions) as response,
            ):
                return await self._consume_export_response(response, target)
        except HTTP_LIBRARY_ERRORS as exc:
            raise to_transport_error(exc) from exc

    async def _consume_export_response(
        self,
        response: httpx.Response,
        target: StreamTarget,
    ) -> LayerExportResult:
        reject_export_redirect(response)
        if not response.is_success:
            await _read_error_body_async(response)
            raise to_http_error(response)
        check_export_content_length(response, target.max_bytes)
        chunks = response.aiter_bytes()
        head = bytearray()
        head_limit = min(MAX_ERROR_REPORT_BYTES, target.max_bytes)
        async for chunk in chunks:
            if len(head) + len(chunk) > target.max_bytes:
                raise HonuaError(f"Export exceeded {target.max_bytes}-byte limit.")
            head += chunk
            if len(head) >= head_limit:
                break
        check_content(response, bytes(head[:MAX_ERROR_REPORT_BYTES]))
        with ExportStreamSink(target.destination, target.max_bytes) as sink:
            sink.write(bytes(head))
            async for chunk in chunks:
                sink.write(chunk)
            check_export_is_complete(response, sink.bytes_written)
        return sink.build_result(response.headers, target.metadata)
