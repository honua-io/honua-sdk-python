"""Lifecycle options, cancellation outcomes, receipts, and artifact fetching for GP."""

from __future__ import annotations

import json
import math
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Literal, TypeGuard, cast
from urllib.parse import parse_qsl, urlsplit

import httpx

from ._call_options import apply_call_options
from ._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from ._default_transport import anonymous_async_transport, anonymous_transport
from ._error_receipts import _http_failure_receipt
from ._geoprocessing_models import _is_strict_int, is_feature_stream_uri
from ._http import (
    HTTP_LIBRARY_ERRORS,
    _ensure_same_origin_continuation,
    _is_loopback_host,
    encode_request_path,
    extract_trusted_authority,
    join_base_path,
    raise_for_error_envelope,
    sticky_timeout,
    to_http_error,
    to_transport_error,
)
from ._json_parse_errors import JSON_PARSE_ERRORS
from ._masked_printing import print_without_credentials
from ._stream_bounds import (
    _read_bounded,
    _read_bounded_async,
    _read_error_body,
    _read_error_body_async,
)
from .errors import HonuaError, HonuaHttpError, HonuaTimeoutError, TerminalFailureReceipt

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .geoprocessing import GeoprocessingJob

DismissState = Literal["requested", "confirmed"]
TrustedOrigin = tuple[str, str, int | None]

MAX_IDEMPOTENCY_KEY_LENGTH = 512
DEFAULT_MAX_ARTIFACT_BYTES = 128 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ArtifactFetchOptions:
    """Origin allowlist and response byte ceiling for geoprocessing artifact downloads."""

    approved_origins: frozenset[TrustedOrigin] = frozenset()
    max_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES

    def __post_init__(self) -> None:
        if isinstance(self.max_bytes, bool) or not isinstance(self.max_bytes, int) or self.max_bytes < 1:
            raise ValueError("max_bytes must be a positive integer.")


def validate_idempotency_key(key: str | None) -> str | None:
    """Validate and trim an optional ``Idempotency-Key`` header value."""
    if key is None:
        return None
    if not isinstance(key, str) or not key.strip():
        raise ValueError("idempotency_key must be a non-empty string.")
    trimmed = key.strip()
    if len(trimmed) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise ValueError(
            f"idempotency_key must be at most {MAX_IDEMPOTENCY_KEY_LENGTH} characters."
        )
    return trimmed


def decode_json_payload(data: bytes | str, context: str) -> Any:
    """Decode JSON bytes or text, converting corrupt payloads into ``HonuaError``."""
    try:
        text = data.decode("utf-8") if isinstance(data, bytes) else data
        return json.loads(text)
    except JSON_PARSE_ERRORS as exc:
        raise HonuaError(f"Geoprocessing {context} payload is not valid JSON: {exc}") from exc


def normalize_approved_origins(origins: Sequence[str]) -> frozenset[TrustedOrigin]:
    """Normalize explicitly approved off-origin artifact hosts into authority keys."""
    normalized: set[TrustedOrigin] = set()
    for raw in origins:
        parsed = httpx.URL(raw)
        if not parsed.scheme or not parsed.host:
            raise ValueError(f"Approved artifact origin must include scheme and host; got {raw!r}.")
        if parsed.scheme != "https" and not (
            parsed.scheme == "http" and _is_loopback_host(parsed.host)
        ):
            raise ValueError(
                f"Approved artifact origin {raw!r} must use https:// (plain http:// is allowed only for loopback)."
            )
        normalized.add(extract_trusted_authority(parsed))
    return frozenset(normalized)


def strip_base_path_prefix(path: str, base_url: httpx.URL) -> str:
    """Strip *base_url*'s path prefix so sub-path deployments do not double-prefix."""
    prefix = base_url.path.rstrip("/")
    if prefix and (path == prefix or path.startswith(f"{prefix}/")):
        return path[len(prefix) :] or "/"
    return path


def href_path_and_params(href: str, base_url: httpx.URL) -> tuple[str, dict[str, str]]:
    """Return a same-origin path and query for a result ``href``."""
    parsed = urlsplit(href)
    if parsed.netloc and not parsed.scheme:
        raise HonuaError("Refusing a protocol-relative geoprocessing result href.")
    if parsed.scheme or parsed.netloc:
        _ensure_same_origin_continuation(httpx.URL(href), base_url)
        path = parsed.path or "/"
    else:
        path = parsed.path or href
    path = strip_base_path_prefix(path, base_url)
    return path, dict(parse_qsl(parsed.query, keep_blank_values=True))


def _is_approved_off_origin(
    href: str,
    base_url: httpx.URL,
    approved_origins: frozenset[TrustedOrigin],
) -> bool:
    if is_feature_stream_uri(href):
        raise HonuaError(
            "Output href is a server-side spilled feature stream reference; pass it to a "
            "downstream process with LayerReference.from_result(...) instead of downloading directly."
        )
    parsed = urlsplit(href)
    if parsed.netloc and not parsed.scheme:
        raise HonuaError("Refusing a protocol-relative geoprocessing result href.")
    if not (parsed.scheme or parsed.netloc):
        return False
    target = httpx.URL(href)
    authority = extract_trusted_authority(target)
    if authority == extract_trusted_authority(base_url):
        return False
    if authority in approved_origins:
        return True
    _ensure_same_origin_continuation(target, base_url)
    return False  # pragma: no cover


def _check_artifact_head_sync(response: httpx.Response, max_bytes: int) -> bytes:
    if response.is_redirect:
        raise HonuaError(
            f"Refusing redirect ({response.status_code}) from approved geoprocessing artifact URL."
        )
    if not response.is_success:
        _read_error_body(response)
        raise to_http_error(response)
    return _read_bounded(response, max_bytes)


async def _check_artifact_head_async(response: httpx.Response, max_bytes: int) -> bytes:
    if response.is_redirect:
        raise HonuaError(
            f"Refusing redirect ({response.status_code}) from approved geoprocessing artifact URL."
        )
    if not response.is_success:
        await _read_error_body_async(response)
        raise to_http_error(response)
    return await _read_bounded_async(response, max_bytes)


def _fetch_approved_artifact_sync(
    client: SupportsSyncRequest,
    href: str,
    *,
    max_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES,
) -> bytes:
    timeout = sticky_timeout(client)
    try:
        with (
            httpx.Client(transport=anonymous_transport(client), timeout=timeout, follow_redirects=False) as anon,
            anon.stream("GET", href, extensions={"honua_stream_bounded": True}) as response,
        ):
            return _check_artifact_head_sync(response, max_bytes)
    except HTTP_LIBRARY_ERRORS as exc:
        raise to_transport_error(exc) from exc


async def _fetch_approved_artifact_async(
    client: SupportsAsyncRequest,
    href: str,
    *,
    max_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES,
) -> bytes:
    timeout = sticky_timeout(client)
    try:
        async with (
            httpx.AsyncClient(
                transport=anonymous_async_transport(client), timeout=timeout, follow_redirects=False
            ) as anon,
            anon.stream("GET", href, extensions={"honua_stream_bounded": True}) as response,
        ):
            return await _check_artifact_head_async(response, max_bytes)
    except HTTP_LIBRARY_ERRORS as exc:
        raise to_transport_error(exc) from exc


def _same_origin_artifact_stream_kwargs(
    client: Any,
    path: str,
    params: Mapping[str, str] | None,
) -> dict[str, Any]:
    base_url: httpx.URL = client._base_url
    url = base_url.copy_with(raw_path=encode_request_path(join_base_path(base_url, path)))
    kwargs: dict[str, Any] = {
        "method": "GET",
        "url": url,
        "params": params,
        "follow_redirects": False,
        "extensions": {"honua_stream_bounded": True},
    }
    apply_call_options(kwargs, client, None)
    return kwargs


def _resolve_artifact_fetch_options(
    policy: frozenset[TrustedOrigin] | ArtifactFetchOptions,
) -> tuple[frozenset[TrustedOrigin], int]:
    if isinstance(policy, ArtifactFetchOptions):
        return policy.approved_origins, policy.max_bytes
    return policy, DEFAULT_MAX_ARTIFACT_BYTES


def fetch_result_href_sync(
    client: SupportsSyncRequest,
    href: str,
    approved_origins: frozenset[TrustedOrigin] | ArtifactFetchOptions,
) -> bytes:
    """Fetch a same-origin or explicitly approved off-origin signed artifact URL."""
    origins, max_bytes = _resolve_artifact_fetch_options(approved_origins)
    if _is_approved_off_origin(href, client._base_url, origins):
        return _fetch_approved_artifact_sync(client, href, max_bytes=max_bytes)
    path, params = href_path_and_params(href, client._base_url)
    http_client = getattr(client, "_client", None)
    if isinstance(http_client, httpx.Client):
        try:
            with http_client.stream(**_same_origin_artifact_stream_kwargs(client, path, params)) as response:
                if not response.is_success:
                    _read_error_body(response)
                    raise to_http_error(response)
                return _read_bounded(response, max_bytes)
        except HTTP_LIBRARY_ERRORS as exc:
            raise to_transport_error(exc) from exc
    content = client._request("GET", path, params=params).content
    if len(content) > max_bytes:
        raise HonuaError(f"Response exceeded {max_bytes}-byte limit.")
    return content


async def fetch_result_href_async(
    client: SupportsAsyncRequest,
    href: str,
    approved_origins: frozenset[TrustedOrigin] | ArtifactFetchOptions,
) -> bytes:
    """Async twin of :func:`fetch_result_href_sync`."""
    origins, max_bytes = _resolve_artifact_fetch_options(approved_origins)
    if _is_approved_off_origin(href, client._base_url, origins):
        return await _fetch_approved_artifact_async(client, href, max_bytes=max_bytes)
    path, params = href_path_and_params(href, client._base_url)
    http_client = getattr(client, "_client", None)
    if isinstance(http_client, httpx.AsyncClient):
        try:
            async with http_client.stream(**_same_origin_artifact_stream_kwargs(client, path, params)) as response:
                if not response.is_success:
                    await _read_error_body_async(response)
                    raise to_http_error(response)
                return await _read_bounded_async(response, max_bytes)
        except HTTP_LIBRARY_ERRORS as exc:
            raise to_transport_error(exc) from exc
    response = await client._request("GET", path, params=params)
    if len(response.content) > max_bytes:
        raise HonuaError(f"Response exceeded {max_bytes}-byte limit.")
    return response.content


@print_without_credentials
@dataclass(frozen=True)
class CommittedSinkReceipt:
    """Durable commit receipt emitted by a mutating sink such as ``sink.honua-layer``."""

    process_id: str
    committed: bool
    schema: str | None = None
    layer: str | None = None
    load_mode: str | None = None
    batch_id: str | None = None
    features_written: int | None = None
    features_rejected: int | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "CommittedSinkReceipt":
        """Build a receipt from a decoded sink-result JSON object."""
        process_id = payload.get("processId")
        committed = payload.get("committed")
        if not isinstance(process_id, str) or not isinstance(committed, bool):
            raise HonuaError("Geoprocessing result is not a committed sink receipt.")
        written = payload.get("featuresWritten")
        rejected = payload.get("featuresRejected")
        return cls(
            process_id=process_id,
            committed=committed,
            schema=payload.get("schema") if isinstance(payload.get("schema"), str) else None,
            layer=payload.get("layer") if isinstance(payload.get("layer"), str) else None,
            load_mode=payload.get("loadMode") if isinstance(payload.get("loadMode"), str) else None,
            batch_id=payload.get("batchId") if isinstance(payload.get("batchId"), str) else None,
            features_written=written if _is_strict_int(written) else None,
            features_rejected=rejected if _is_strict_int(rejected) else None,
            raw=dict(payload),
        )


def is_committed_sink_payload(payload: Any) -> TypeGuard[Mapping[str, Any]]:
    """Return whether *payload* matches a server ``SinkResultArtifact`` JSON body."""
    return (
        isinstance(payload, Mapping)
        and isinstance(payload.get("processId"), str)
        and isinstance(payload.get("committed"), bool)
    )


@print_without_credentials
@dataclass(frozen=True)
class SubmissionOptions:
    """Execution options for a geoprocessing submission."""

    response_mode: str | None = "document"
    respond_async: bool = True
    idempotency_key: str | None = None
    outputs: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        validate_idempotency_key(self.idempotency_key)


SYNC_EXECUTION_WINDOW = 30.0
"""Seconds after which the server gives up a synchronous execution, whatever the client allows."""


def is_unanswered_execution(error: HonuaError) -> bool:
    """Whether a synchronous execution took too long or failed on the server, so that a job can say what happened."""
    return isinstance(error, HonuaTimeoutError) or (
        isinstance(error, HonuaHttpError)
        and (error.status_code == HTTPStatus.REQUEST_TIMEOUT or error.status_code >= HTTPStatus.INTERNAL_SERVER_ERROR)
    )


@dataclass(frozen=True)
class WaitOptions:
    """Bounded polling options for waiting on a geoprocessing job.

    ``dismiss_on_cancel`` applies to the async client: it dismisses the job when
    the task that waits for it is cancelled.
    """

    poll_interval: float = 0.5
    timeout: float | None = 120.0
    dismiss_on_timeout: bool = False
    dismiss_on_cancel: bool = True

    def __post_init__(self) -> None:
        if (
            isinstance(self.poll_interval, bool)
            or not isinstance(self.poll_interval, (int, float))
            or not math.isfinite(self.poll_interval)
            or self.poll_interval < 0
        ):
            raise ValueError("poll_interval must be a finite non-negative number.")
        if self.timeout is not None and (
            isinstance(self.timeout, bool)
            or not isinstance(self.timeout, (int, float))
            or not math.isfinite(self.timeout)
            or self.timeout < 0
        ):
            raise ValueError("timeout must be a finite non-negative number or None.")


@dataclass(frozen=True)
class ExecutionOptions:
    """Combined submission and polling options for end-to-end GP calls.

    Without ``raise_on_failure``, a call whose job fails returns the status document of the job instead of outputs.
    """

    submission: SubmissionOptions = field(default_factory=SubmissionOptions)
    wait: WaitOptions = field(default_factory=WaitOptions)
    raise_on_failure: bool = True


@dataclass(frozen=True)
class DismissOutcome:
    """Truthful outcome of a ``DELETE /jobs/{jobId}`` cancellation request."""

    job_id: str
    state: DismissState
    job: "GeoprocessingJob"
    http_status: int

    @property
    def is_confirmed(self) -> bool:
        """Whether the server confirmed terminal ``dismissed`` status."""
        return self.state == "confirmed" and self.job.status == "dismissed"

    @property
    def is_requested(self) -> bool:
        """Whether cancellation was accepted but not yet confirmed terminal."""
        return self.state == "requested" and not self.job.is_terminal


NOT_STARTED_HINT = (
    "The server queued the job and did not start it. "
    "It may be busy, or it may have no worker that can run this process."
)


class GeoprocessingTimeoutError(HonuaTimeoutError):
    """Client-side wait expired before the server reported a terminal job state."""

    job: "GeoprocessingJob"
    job_id: str
    timeout: float | None
    dismiss_outcome: DismissOutcome | None
    cancellation_requested: bool

    def __init__(
        self,
        job: "GeoprocessingJob",
        options: WaitOptions | None = None,
        dismiss_outcome: DismissOutcome | None = None,
    ) -> None:
        resolved = options or WaitOptions()
        self.job = job
        self.job_id = job.job_id
        self.timeout = resolved.timeout
        self.limit_seconds = resolved.timeout
        self.dismiss_outcome = dismiss_outcome
        self.cancellation_requested = resolved.dismiss_on_timeout or dismiss_outcome is not None
        detail = (
            f"Geoprocessing job {job.job_id!r} did not reach a terminal status within {resolved.timeout}s "
            f"(last status: {job.status!r}{f', {job.message}' if job.message else ''})."
        )
        super().__init__(f"{detail} {NOT_STARTED_HINT}" if job.status == "accepted" else detail)


class GeoprocessingPollError(HonuaError):
    """The status or the results of a submitted job could not be read.

    The job may still be running or done; ``job.status`` is the last known status. Continue with ``job_id`` instead of
    submitting the job again. ``__cause__`` says why the request failed.
    """

    def __init__(self, job: "GeoprocessingJob", cause: Exception) -> None:
        self.job = job
        self.job_id = job.job_id
        super().__init__(f"Geoprocessing job {job.job_id!r} could not be read (last status: {job.status!r}): {cause}")


@contextmanager
def reading_job(last_seen: "GeoprocessingJob") -> Iterator[None]:
    """Keep the id of the job in the error when its status or its results cannot be read."""
    try:
        yield
    except HonuaError as exc:
        raise GeoprocessingPollError(last_seen, exc) from exc


def parse_dismiss_response(
    job_id: str,
    response: httpx.Response,
    parse_job: Any,
) -> DismissOutcome:
    """Parse a ``DELETE /jobs/{jobId}`` response into a truthful :class:`DismissOutcome`."""
    body: Any = decode_json_payload(response.content, "dismiss response") if response.content else {}
    if not isinstance(body, Mapping):
        raise HonuaError("Dismiss response must be a JSON object.")
    raise_for_error_envelope(response, body)
    job = parse_job(body)
    if not job.job_id:
        job = replace(job, job_id=job_id)
    state: DismissState = (
        "confirmed"
        if response.status_code == HTTPStatus.OK and job.status == "dismissed"
        else "requested"
    )
    return DismissOutcome(
        job_id=job.job_id,
        state=state,
        job=job,
        http_status=response.status_code,
    )


def parse_job_failure_receipt(raw: Mapping[str, Any]) -> TerminalFailureReceipt | None:
    """Extract a ``TerminalFailureReceipt`` if a failed job body carries error metadata."""
    error = raw.get("error")
    source = error if isinstance(error, Mapping) else raw
    if not any(key in source for key in ("machineCode", "code", "kind", "correlationId", "errors")):
        return None
    status_value = source.get("status")
    transport_status = status_value if _is_strict_int(status_value) else 500
    return _http_failure_receipt(
        transport_status=cast(int, transport_status),
        body=raw,
        headers=None,
    )
