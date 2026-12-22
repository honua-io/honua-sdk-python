"""Mock GeoServices feature queries and one receipt per submitted cursor edit."""

import json
from typing import Any

import httpx


def edit_transport(edits: list[dict[str, Any]], page: dict[str, Any]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/applyEdits"):
            body = json.loads(request.content)
            edits.append(body)
            receipts = {
                f"{key[:-1]}Results": [{"success": True} for _ in body[key]]
                for key in ("adds", "updates")
                if body.get(key)
            }
            return httpx.Response(200, json=receipts)
        return httpx.Response(200, json=page)

    return httpx.MockTransport(handler)
