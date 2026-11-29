"""Arrow IPC and GeoParquet decoding helpers for columnar feature queries.

This module requires the optional ``arrow`` extra::

    pip install 'honua-sdk[arrow]'
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .errors import HonuaError

if TYPE_CHECKING:
    import pyarrow as pa

_ARROW_INSTALL_MESSAGE = (
    "pyarrow is required for Arrow and Parquet query results. "
    "Install it with:  pip install 'honua-sdk[arrow]'"
)
_ARROW_FILE_MAGIC = b"ARROW1"


def ensure_pyarrow() -> Any:
    """Import and return :mod:`pyarrow`, raising a clear :class:`ImportError` if absent."""
    try:
        import pyarrow as pa
    except ImportError as exc:
        raise ImportError(_ARROW_INSTALL_MESSAGE) from exc
    return pa


def decode_arrow_ipc(data: bytes) -> "pa.Table":
    """Decode an Arrow IPC stream (or file) payload into a :class:`pyarrow.Table`.

    Honua FeatureServer ``f=arrow`` responses emit an Arrow IPC stream
    (``application/vnd.apache.arrow.stream``) carrying GeoArrow WKB extension
    metadata on the geometry column and GeoParquet ``geo`` schema metadata.
    Arrow IPC random-access files (starting with ``ARROW1``) are also accepted.
    """
    pa = ensure_pyarrow()
    try:
        import pyarrow.ipc as pa_ipc
    except ImportError as exc:
        raise ImportError(_ARROW_INSTALL_MESSAGE) from exc

    if not data:
        raise HonuaError("Server returned an empty Arrow IPC payload.")

    reader = pa.BufferReader(data)
    if data[: len(_ARROW_FILE_MAGIC)] == _ARROW_FILE_MAGIC:
        with pa_ipc.open_file(reader) as ipc_file:
            return ipc_file.read_all()
    with pa_ipc.open_stream(reader) as ipc_stream:
        return ipc_stream.read_all()


def decode_parquet(data: bytes) -> "pa.Table":
    """Decode a GeoParquet 1.1.0 / Parquet payload into a :class:`pyarrow.Table`."""
    pa = ensure_pyarrow()
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise ImportError(_ARROW_INSTALL_MESSAGE) from exc

    if not data:
        raise HonuaError("Server returned an empty GeoParquet payload.")

    return pq.read_table(pa.BufferReader(data))


__all__ = [
    "decode_arrow_ipc",
    "decode_parquet",
    "ensure_pyarrow",
]
