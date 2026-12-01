"""Shared mock-transport helpers for offline runnable examples."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx


def parse_form_body(request: httpx.Request) -> dict[str, str]:
    """Decode an ``application/x-www-form-urlencoded`` request body into a flat mapping."""
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def not_found_response(target: object) -> httpx.Response:
    """Return a consistent JSON 404 response for unmapped mock routes."""
    return httpx.Response(404, json={"error": {"code": 404, "message": f"No mock route for {target}"}})
