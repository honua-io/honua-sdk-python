"""Make every offline server answer a process execution the way the pinned server does."""

from __future__ import annotations

import base64
import json
import struct
from urllib.parse import unquote

import httpx

from scripts.process_contract import ProcessRejectedError, check_execution

_PROCESSES = "/ogc/processes/processes/"


def refused_execution(request: httpx.Request) -> httpx.Response | None:
    """The pinned server's answer to an execution it does not accept, or ``None``."""
    path = request.url.path
    if request.method != "POST" or _PROCESSES not in path or not path.endswith("/execution"):
        return None
    process_id = unquote(path.split(_PROCESSES, 1)[1].removesuffix("/execution"))
    try:
        check_execution(process_id, json.loads(request.content).get("inputs", {}))
    except ProcessRejectedError as rejected:
        return httpx.Response(int(rejected.status_code), json=rejected.problem, request=request)
    return None


def base64_wkb_point(x: float, y: float) -> str:
    """The WKB of a point the way a ``geometry.*`` process takes it."""
    return base64.b64encode(struct.pack("<BIdd", 1, 1, x, y)).decode("ascii")


#: Requests that the pinned server accepts, for tests about something other than the inputs.
AREA_INPUTS = {"wkb": base64_wkb_point(1, 2), "srid": "4326"}
BUFFER_INPUTS = {**AREA_INPUTS, "distance": "100"}


def raw_or_inputs(method: str, inputs: dict[str, str]) -> dict[str, object]:
    """What ``submit_raw`` or ``submit_inputs`` takes to send *inputs*."""
    return {"inputs": inputs} if method == "submit_raw" else dict(inputs)
