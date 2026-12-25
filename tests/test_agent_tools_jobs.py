"""A geoprocessing job that outlasts the wait stays reachable, and the advice never leads to a second job."""

from __future__ import annotations

import asyncio
import itertools
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from _process_requests import BUFFER_INPUTS
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk._async_retry import AsyncRetryTransport
from honua_sdk._retry import RetryTransport
from honua_sdk.agent_tools import AgentSafetyPolicy, HonuaAgentToolkit, ToolkitOptions, ToolResult, serialize_error
from honua_sdk.geoprocessing import GeoprocessingJob, GeoprocessingTimeoutError, WaitOptions

_URL = "https://gis.example.com"
_EXECUTE = "honua_gp_execute"
_CHECK = "honua_gp_get_job"
_BRIEFLY = {"timeout_seconds": 0.1}
_BUFFER = {"process_id": "geometry.buffer", "inputs": BUFFER_INPUTS, **_BRIEFLY}
_OUTPUTS: dict[str, Any] = {"buffered": {"type": "Polygon"}}

Invoke = Callable[[str, dict[str, Any]], ToolResult]


class _JobServer:
    """Runs one job, answers with *status*, and answers a path that ends as a key of *failures* with its value."""

    def __init__(self) -> None:
        self.status = "running"
        self.failures: dict[str, int] = {}
        self.sent: list[tuple[str, str]] = []

    def respond(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.sent.append((request.method, path))
        for ending, status_code in self.failures.items():
            if path.endswith(ending) and request.method == "GET":
                return httpx.Response(status_code, json={"title": "Refused", "detail": "The job store is offline."})
        if path.endswith("/results"):
            return httpx.Response(200, json=_OUTPUTS)
        job = {"jobID": "job-7", "status": self.status, "processID": "geometry.buffer", "message": "Bad ring."}
        return httpx.Response(201 if request.method == "POST" else 200, json=job)

    @property
    def submissions(self) -> int:
        return sum(method == "POST" for method, _path in self.sent)


@pytest.fixture
def server() -> _JobServer:
    return _JobServer()


@pytest.fixture(params=["sync", "async"])
def invoke(request: pytest.FixtureRequest, server: _JobServer) -> Invoke:
    transport = httpx.MockTransport(lambda sent: server.respond(sent))
    options = ToolkitOptions(policy=AgentSafetyPolicy(allow_mutations=True, require_confirmation_for_mutations=False))

    def run_sync(tool: str, arguments: dict[str, Any]) -> ToolResult:
        with HonuaClient(_URL, transport=transport, max_retries=0) as client:
            return HonuaAgentToolkit(client, options).invoke(tool, arguments)

    async def run_async(tool: str, arguments: dict[str, Any]) -> ToolResult:
        async with AsyncHonuaClient(_URL, transport=transport, max_retries=0) as client:
            return await HonuaAgentToolkit(client, options).ainvoke(tool, arguments)

    if request.param == "sync":
        return run_sync
    return lambda tool, arguments: asyncio.run(run_async(tool, arguments))


def _unfinished(result: ToolResult, status: str = "running") -> dict[str, Any]:
    assert result.ok is True, result.to_json()
    assert (result.data["job_id"], result.data["status"]) == ("job-7", status)
    assert "results" not in result.data
    assert _CHECK in result.data["next_step"] and "again" in result.data["next_step"]
    return dict(result.data)


def test_following_the_advice_for_a_long_job_creates_no_second_job(invoke: Invoke, server: _JobServer) -> None:
    submitted = _unfinished(invoke(_EXECUTE, _BUFFER))
    _unfinished(invoke(_CHECK, {"job_id": submitted["job_id"], **_BRIEFLY}))

    server.status = "successful"
    finished = invoke(_CHECK, {"job_id": submitted["job_id"], **_BRIEFLY})
    assert finished.ok is True
    assert finished.data == {
        "job_id": "job-7", "status": "successful", "process_id": "geometry.buffer", "results": _OUTPUTS
    }
    assert server.submissions == 1


def test_a_result_over_the_size_limit_still_reports_the_finished_job(
    invoke: Invoke, server: _JobServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    server.status = "successful"
    monkeypatch.setitem(_OUTPUTS, "rows", "x" * AgentSafetyPolicy().max_response_bytes)
    for tool, arguments in ((_EXECUTE, _BUFFER), (_CHECK, {"job_id": "job-7", **_BRIEFLY})):
        finished = invoke(tool, arguments)
        assert finished.ok is True and finished.metadata["result_omitted"] is True
        assert (finished.data["job_id"], finished.data["status"]) == ("job-7", "successful")
        assert "Do not submit the job again" in finished.data["next_step"]


def test_the_wait_ends_without_stopping_the_job(invoke: Invoke, server: _JobServer) -> None:
    _unfinished(invoke(_EXECUTE, _BUFFER))
    _unfinished(invoke(_CHECK, {"job_id": "job-7", **_BRIEFLY}))
    assert "DELETE" not in {method for method, _path in server.sent}


@pytest.mark.parametrize(
    "case",
    [
        ("/jobs/job-7", "running", 401),
        ("/jobs/job-7", "running", 503),
        ("/results", "successful", 401),
        ("/results", "successful", 503),
    ],
)
def test_a_submitted_job_stays_known_when_its_state_cannot_be_read(
    invoke: Invoke, server: _JobServer, case: tuple[str, str, int]
) -> None:
    ending, status, status_code = case
    server.status = status
    server.failures[ending] = status_code
    assert "The job store is offline." in _unfinished(invoke(_EXECUTE, _BUFFER), status)["detail"]

    refused = invoke(_CHECK, {"job_id": "job-7", **_BRIEFLY})
    assert refused.error is not None and refused.error.transport_status == status_code

    server.failures.clear()
    server.status = "successful"
    assert invoke(_CHECK, {"job_id": "job-7"}).data["results"] == _OUTPUTS
    assert server.submissions == 1


def test_a_job_that_ends_during_the_wait_is_reported_with_its_last_state(invoke: Invoke, server: _JobServer) -> None:
    respond = server.respond

    def end_after_submission(request: httpx.Request) -> httpx.Response:
        response = respond(request)
        server.status = "successful"
        return response

    server.respond = end_after_submission  # type: ignore[method-assign]
    server.failures["/results"] = 503
    _unfinished(invoke(_EXECUTE, {**_BUFFER, "timeout_seconds": 5}), "successful")


def test_a_cancelled_check_leaves_the_job_running(server: _JobServer) -> None:
    async def check() -> None:
        async with AsyncHonuaClient(_URL, transport=httpx.MockTransport(server.respond)) as client:
            await HonuaAgentToolkit(client).ainvoke(_CHECK, {"job_id": "job-7", "timeout_seconds": 60})

    async def cancel_check() -> None:
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(check(), timeout=0.2)

    asyncio.run(cancel_check())
    assert {method for method, _path in server.sent} == {"GET"}


@pytest.mark.parametrize("call", [(_EXECUTE, _BUFFER), (_CHECK, {"job_id": "job-7"})])
def test_a_failed_job_is_an_error(
    invoke: Invoke, server: _JobServer, call: tuple[str, dict[str, Any]]
) -> None:
    server.status = "failed"
    result = invoke(*call)
    assert result.ok is False and result.error is not None
    assert result.error.message == "Bad ring."


class _LostReplies:
    """Takes every submission, keeps one job for each idempotency key, and loses the first reply."""

    def __init__(self, lost: Callable[[httpx.Request], httpx.Response]) -> None:
        self.lost: Callable[[httpx.Request], httpx.Response] | None = lost
        self.keys: list[str | None] = []

    def respond(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=_OUTPUTS)
        self.keys.append(request.headers.get("Idempotency-Key"))
        lost, self.lost = self.lost, None
        if lost is not None:
            return lost(request)
        return httpx.Response(201, json={"jobID": f"job-{len(set(self.keys))}", "status": "successful"})


def _time_out(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("The read operation timed out", request=request)


_LOST_REPLIES = {
    "timeout": _time_out,
    "request timeout": lambda _request: httpx.Response(408, json={"title": "Request Timeout"}),
    "server error": lambda _request: httpx.Response(500, json={"title": "Failed"}),
    "gateway timeout": lambda _request: httpx.Response(504, json={"title": "Gateway Timeout"}),
    "no job id": lambda _request: httpx.Response(201, json={"status": "accepted"}),
    "not json": lambda _request: httpx.Response(201, text="<html></html>"),
}


@pytest.mark.parametrize("case", list(itertools.product(_LOST_REPLIES, [None, "buffer-1"])), ids=str)
def test_a_job_whose_id_never_arrived_is_found_by_the_advised_call(
    invoke: Invoke, server: _JobServer, case: tuple[str, str | None]
) -> None:
    lost, chosen = _LOST_REPLIES[case[0]], case[1]
    submissions = _LostReplies(lost)
    server.respond = submissions.respond  # type: ignore[method-assign]
    result = invoke(_EXECUTE, _BUFFER if chosen is None else {**_BUFFER, "idempotency_key": chosen})

    assert result.ok is False and result.error is not None
    key = submissions.keys[0]
    assert key is not None and chosen in (None, key)
    assert result.error.retryable is True
    assert f"{_EXECUTE} again" in result.error.guidance and f"idempotency_key {key!r}" in result.error.guidance

    found = invoke(_EXECUTE, {**_BUFFER, "idempotency_key": key})
    assert found.ok is True and found.data["job_id"] == "job-1"


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("lost", ["timeout", "gateway timeout"])
@pytest.mark.parametrize("answer", [400, 409, 429])
def test_an_answer_to_a_repeated_submission_is_no_refusal_of_the_first(client_type: Any, lost: str, answer: int) -> None:
    keys: list[str | None] = []

    def respond(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("Idempotency-Key"))
        return _LOST_REPLIES[lost](request) if len(keys) == 1 else httpx.Response(answer, json={"title": "In progress"})

    wrapper = RetryTransport if client_type is HonuaClient else AsyncRetryTransport
    transport = wrapper(
        httpx.MockTransport(respond), max_retries=1, backoff_initial=0, retry_methods=frozenset({"POST"})
    )
    options = ToolkitOptions(policy=AgentSafetyPolicy(allow_mutations=True, require_confirmation_for_mutations=False))
    toolkit = HonuaAgentToolkit(client_type(_URL, transport=transport, max_retries=0), options)
    asynchronous = client_type is AsyncHonuaClient
    result = asyncio.run(toolkit.ainvoke(_EXECUTE, _BUFFER)) if asynchronous else toolkit.invoke(_EXECUTE, _BUFFER)

    assert len(keys) == 2 and keys[0] is not None and set(keys) == {keys[0]}
    assert result.error is not None and result.error.retryable is True
    assert "The job may be running" in result.error.guidance and repr(keys[0]) in result.error.guidance


@pytest.mark.parametrize(
    "arguments", [{"process_id": ".."}, {"idempotency_key": "k\u20ac"}], ids=["process_id", "idempotency_key"]
)
def test_a_submission_that_was_never_sent_is_no_running_job(arguments: dict[str, Any]) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"{request.method} {request.url} was sent")

    options = ToolkitOptions(policy=AgentSafetyPolicy(allow_mutations=True, require_confirmation_for_mutations=False))
    toolkit = HonuaAgentToolkit(HonuaClient(_URL, transport=httpx.MockTransport(respond)), options)
    result = toolkit.invoke(_EXECUTE, {**_BUFFER, **arguments})

    assert result.error is not None and result.error.retryable is False
    assert "may be running" not in result.error.guidance


def test_a_repeated_server_error_never_leads_to_a_second_job(invoke: Invoke, server: _JobServer) -> None:
    server.respond = lambda _request: httpx.Response(500, json={"title": "Failed"})  # type: ignore[method-assign]
    error = invoke(_EXECUTE, {**_BUFFER, "idempotency_key": "buffer-1"}).error

    assert error is not None
    assert "idempotency_key 'buffer-1'" in error.guidance
    assert "ask a person before you leave idempotency_key out" in error.guidance


def test_each_submission_without_a_key_is_a_new_job(invoke: Invoke, server: _JobServer) -> None:
    submissions = _LostReplies(lambda _request: httpx.Response(201, json={"jobID": "job-1", "status": "successful"}))
    server.respond = submissions.respond  # type: ignore[method-assign]
    assert [invoke(_EXECUTE, _BUFFER).data["job_id"] for _ in range(2)] == ["job-1", "job-2"]


def test_a_refused_submission_keeps_the_advice_for_its_error(invoke: Invoke, server: _JobServer) -> None:
    server.respond = lambda _request: httpx.Response(400, json={"title": "Bad"})  # type: ignore[method-assign]
    result = invoke(_EXECUTE, _BUFFER)
    assert result.error is not None and result.error.retryable is False
    assert "idempotency_key" not in result.error.guidance


def test_a_job_is_checked_under_a_read_only_policy(server: _JobServer) -> None:
    server.status = "successful"
    with HonuaClient(_URL, transport=httpx.MockTransport(server.respond)) as client:
        toolkit = HonuaAgentToolkit(client)
        assert _CHECK in {spec.name for spec in toolkit.list_tools()}
        assert json.loads(toolkit.invoke(_CHECK, {"job_id": "job-7"}).to_json())["data"]["results"] == _OUTPUTS


def test_a_wait_that_a_host_ran_itself_gives_the_same_advice() -> None:
    job = GeoprocessingJob(job_id="job-7", status="running")
    detail = serialize_error(GeoprocessingTimeoutError(job, WaitOptions(timeout=1), None))
    assert (detail.code, detail.retryable) == ("job_still_running", False)
    assert "job-7" in detail.guidance and _CHECK in detail.guidance and "again" in detail.guidance
