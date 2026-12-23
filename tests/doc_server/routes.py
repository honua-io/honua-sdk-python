"""Match requests to answers, and note the requests that have none."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Any

import httpx

Handler = Callable[[httpx.Request], httpx.Response]
Answer = Callable[[httpx.Request, re.Match[str]], httpx.Response]


def fixed(payload: Any, status: int = 200) -> Answer:
    """Answer every request with the same JSON."""
    return lambda _request, _match: httpx.Response(status, json=payload)


def content(body: bytes | str, media_type: str, **headers: str) -> Answer:
    """Answer every request with the same content."""
    declared = {"content-type": media_type, **{name.replace("_", "-"): value for name, value in headers.items()}}
    return lambda _request, _match: httpx.Response(200, content=body, headers=declared)


class Routes:
    """Answer a request with the first route whose method and whole path match."""

    def __init__(self, routes: dict[str, Answer]) -> None:
        """*routes* maps ``"METHOD /path/regex"`` to its answer."""
        self._routes = [(re.compile(pattern), answer) for pattern, answer in routes.items()]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        for pattern, answer in self._routes:
            if match := pattern.fullmatch(f"{request.method} {request.url.path}"):
                return answer(request, match)
        return httpx.Response(404)


class OfflineServer:
    """Ask each handler in turn. A request that all of them answer with 404 is unanswered."""

    def __init__(self, handlers: Sequence[Handler]) -> None:
        self._handlers = handlers
        self.unanswered: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        for handler in self._handlers:
            response = handler(request)
            if response.status_code != httpx.codes.NOT_FOUND:
                response.request = request
                return response
        self.unanswered.append(f"{request.method} {request.url}")
        return httpx.Response(404, json={"error": {"code": 404, "message": "Not found"}}, request=request)
