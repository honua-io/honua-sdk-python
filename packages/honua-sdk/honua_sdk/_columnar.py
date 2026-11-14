"""Optional Arrow decoders shared by both clients."""
from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, TypedDict, cast

import httpx

if TYPE_CHECKING:
    import pyarrow as pa


class ColumnarQueryOptions(TypedDict, total=False):
    """Optional FeatureServer filters and request overrides for columnar queries."""

    where: str
    out_fields: str | Sequence[str]
    return_geometry: bool
    extra_params: Mapping[str, Any] | None
    timeout: float | httpx.Timeout | None
    extra_headers: Mapping[str, str] | None


def require_arrow() -> Any:
    """Load Arrow only when a columnar operation is requested."""
    try:
        return importlib.import_module("pyarrow")
    except ImportError as exc:
        raise ImportError(
            "Columnar queries require pyarrow. Install honua-sdk[arrow]."
        ) from exc


def decode_arrow(payload: bytes) -> "pa.Table":
    arrow = require_arrow()
    return cast("pa.Table", arrow.ipc.open_stream(arrow.BufferReader(payload)).read_all())


def decode_parquet(payload: bytes) -> "pa.Table":
    arrow = require_arrow()
    parquet = importlib.import_module("pyarrow.parquet")
    return cast("pa.Table", parquet.read_table(arrow.BufferReader(payload)))
