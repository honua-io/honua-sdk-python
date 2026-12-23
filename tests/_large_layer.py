"""A GeoServices REST layer that serves its rows one capped page at a time."""

from __future__ import annotations

import httpx

ROW_COUNT = 12_000
ALL_IDS = list(range(1, ROW_COUNT + 1))


class LargeLayer:
    """Answer ``query`` requests and count the ones that returned rows."""

    def __init__(self, *, row_count: int = ROW_COUNT, max_record_count: int = 2000) -> None:
        self.row_count = row_count
        self.max_record_count = max_record_count
        self.page_requests = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": self.row_count})
        if params.get("objectIds"):
            object_ids = [int(value) for value in params["objectIds"].split(",")]
            return httpx.Response(200, json=self._page(object_ids, more=False))
        self.page_requests += 1
        start = int(params.get("resultOffset", 0))
        stop = min(start + min(int(params["resultRecordCount"]), self.max_record_count), self.row_count)
        return httpx.Response(200, json=self._page(list(range(start + 1, stop + 1)), more=stop < self.row_count))

    async def handle_async(self, request: httpx.Request) -> httpx.Response:
        return self.handle(request)

    @staticmethod
    def _page(object_ids: list[int], *, more: bool) -> dict[str, object]:
        return {
            "objectIdFieldName": "OBJECTID",
            "features": [{"attributes": {"OBJECTID": object_id}} for object_id in object_ids],
            "exceededTransferLimit": more,
        }
