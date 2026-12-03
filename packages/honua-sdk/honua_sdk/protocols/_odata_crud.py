"""OData v4 CRUD helpers, write options, and shared pagination state."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, TypedDict, Unpack

import httpx

from ._base import (
    JsonObject,
    _AsyncProtocol,
    _next_link,
    _SyncProtocol,
    _values_from_page,
)

ODataReturnPreference = Literal["representation", "minimal"]


class ODataWriteOptions(TypedDict, total=False):
    """Per-call options for OData v4 CRUD operations."""

    if_match: str | None
    if_none_match: str | None
    prefer: ODataReturnPreference | None
    timeout: float | httpx.Timeout | None
    extra_headers: Mapping[str, str] | None
    idempotency_key: str | None


class ODataCreateOptions(ODataWriteOptions, total=False):
    """Per-call options for OData ``create_entity``."""

    layer_id: int | None


def _odata_write_headers(options: Mapping[str, Any]) -> dict[str, str] | None:
    headers: dict[str, str] = {}
    if_match = options.get("if_match")
    if if_match is not None:
        if not isinstance(if_match, str) or not if_match.strip():
            raise ValueError("if_match must be a non-empty ETag or '*'.")
        headers["If-Match"] = if_match.strip()
    if_none_match = options.get("if_none_match")
    if if_none_match is not None:
        if not isinstance(if_none_match, str) or not if_none_match.strip():
            raise ValueError("if_none_match must be a non-empty ETag or '*'.")
        headers["If-None-Match"] = if_none_match.strip()
    prefer = options.get("prefer")
    if prefer is not None:
        if prefer not in {"representation", "minimal"}:
            raise ValueError(f"Unsupported OData return preference {prefer!r}.")
        headers["Prefer"] = f"return={prefer}"
    return headers or None


def _odata_feature_entity_path(root: str, layer_id: int, object_id: int) -> str:
    if isinstance(layer_id, bool) or not isinstance(layer_id, int):
        raise ValueError("layer_id must be an integer.")
    if isinstance(object_id, bool) or not isinstance(object_id, int):
        raise ValueError("object_id must be an integer.")
    return f"{root}/Features(LayerId={layer_id},ObjectId={object_id})"


def _odata_create_path(root: str, layer_id: int | None) -> str:
    if layer_id is None:
        return f"{root}/Features"
    if isinstance(layer_id, bool) or not isinstance(layer_id, int):
        raise ValueError("layer_id must be an integer.")
    return f"{root}/Layers({layer_id})/Features"


@dataclass
class _ODataPageState:
    """Shared pagination state eliminating duplication between sync and async ``_odata_pages``."""

    effective_page_size: int
    total_limit: int | None
    skip: int
    fetched: int = 0
    next_href: str | None = None
    previous_next_href: str | None = None
    response_url: str | None = None

    def next_page_limit(self) -> int | None:
        remaining = (
            self.effective_page_size
            if self.total_limit is None
            else max(0, self.total_limit - self.fetched)
        )
        if remaining < 1:
            return None
        return min(self.effective_page_size, remaining)

    def with_window(self, base_params: Mapping[str, Any], page_limit: int) -> dict[str, Any]:
        page_params = dict(base_params)
        page_params["$top"] = page_limit
        page_params["$skip"] = self.skip
        return page_params

    def advance(self, page: Mapping[str, Any], *, response_url: str, page_limit: int) -> bool:
        """Update state after yielding *page*; return ``True`` to continue paging."""
        followed_continuation = self.next_href is not None
        self.response_url = response_url
        page_values = _values_from_page(page)
        self.fetched += len(page_values)
        self.next_href = _next_link(page)
        if self.next_href is not None and self.next_href == self.previous_next_href:
            return False
        self.previous_next_href = self.next_href
        if self.next_href is None:
            if followed_continuation or len(page_values) < page_limit:
                return False
            self.skip += len(page_values)
        return True


# gen_sync: begin _SyncODataCrudMixin from _AsyncODataCrudMixin
# AUTO-GENERATED from _AsyncODataCrudMixin by scripts/gen_sync.py — do not edit by hand.
class _SyncODataCrudMixin(_SyncProtocol):
    """Async OData v4 CRUD entity operations."""

    root = "/odata"

    def create_entity(
        self,
        entity: Mapping[str, Any],
        **options: Unpack[ODataCreateOptions],
    ) -> JsonObject:
        """Create a new feature entity via OData ``POST``."""
        return self._json(
            "POST",
            _odata_create_path(self.root, options.get("layer_id")),
            json_body=entity,
            headers=_odata_write_headers(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )

    def update_entity(
        self,
        layer_id: int,
        object_id: int,
        entity: Mapping[str, Any],
        **options: Unpack[ODataWriteOptions],
    ) -> JsonObject:
        """Replace an existing feature entity via OData ``PUT``."""
        return self._json(
            "PUT",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            json_body=entity,
            headers=_odata_write_headers(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )

    def patch_entity(
        self,
        layer_id: int,
        object_id: int,
        patch: Mapping[str, Any],
        **options: Unpack[ODataWriteOptions],
    ) -> JsonObject:
        """Partially update an existing feature entity via OData ``PATCH``."""
        return self._json(
            "PATCH",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            json_body=patch,
            headers=_odata_write_headers(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )

    def delete_entity(
        self,
        layer_id: int,
        object_id: int,
        **options: Unpack[ODataWriteOptions],
    ) -> None:
        """Delete an existing feature entity via OData ``DELETE``."""
        self._json(
            "DELETE",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            headers=_odata_write_headers(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
# gen_sync: end _SyncODataCrudMixin


class _AsyncODataCrudMixin(_AsyncProtocol):
    """Async OData v4 CRUD entity operations."""

    root = "/odata"

    async def create_entity(
        self,
        entity: Mapping[str, Any],
        **options: Unpack[ODataCreateOptions],
    ) -> JsonObject:
        """Create a new feature entity via OData ``POST``."""
        return await self._json(
            "POST",
            _odata_create_path(self.root, options.get("layer_id")),
            json_body=entity,
            headers=_odata_write_headers(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )

    async def update_entity(
        self,
        layer_id: int,
        object_id: int,
        entity: Mapping[str, Any],
        **options: Unpack[ODataWriteOptions],
    ) -> JsonObject:
        """Replace an existing feature entity via OData ``PUT``."""
        return await self._json(
            "PUT",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            json_body=entity,
            headers=_odata_write_headers(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )

    async def patch_entity(
        self,
        layer_id: int,
        object_id: int,
        patch: Mapping[str, Any],
        **options: Unpack[ODataWriteOptions],
    ) -> JsonObject:
        """Partially update an existing feature entity via OData ``PATCH``."""
        return await self._json(
            "PATCH",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            json_body=patch,
            headers=_odata_write_headers(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )

    async def delete_entity(
        self,
        layer_id: int,
        object_id: int,
        **options: Unpack[ODataWriteOptions],
    ) -> None:
        """Delete an existing feature entity via OData ``DELETE``."""
        await self._json(
            "DELETE",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            headers=_odata_write_headers(options),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
