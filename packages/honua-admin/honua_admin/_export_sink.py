"""The destination of an export: a file that is replaced only by a whole export, a stream, or memory."""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import BinaryIO

import httpx
from honua_sdk.errors import HonuaError, HonuaTransportError

from ._export_models import ExportStreamMetadata, LayerExportResult
from ._transfer_codec import parse_content_disposition_filename
from ._transfer_models import DEFAULT_MAX_EXPORT_BYTES


def check_export_is_complete(response: httpx.Response, bytes_written: int) -> None:
    """Refuse a body shorter or longer than its declared ``Content-Length``."""
    declared = response.headers.get("content-length", "").strip()
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if not (declared.isascii() and declared.isdigit()) or encoding != "identity":
        return
    if bytes_written != int(declared):
        raise HonuaTransportError(f"The export stopped after {bytes_written} of {declared} bytes.")


class ExportStreamSink:
    """Bounded sink that streams chunks to a file path, binary stream, or memory buffer.

    A file path receives the export only when the ``with`` block succeeds. Until
    then the bytes are in a temporary file beside it, and a file that was already
    there is unchanged.
    """

    def __init__(
        self,
        destination: Path | str | BinaryIO | None,
        max_bytes: int = DEFAULT_MAX_EXPORT_BYTES,
    ) -> None:
        if isinstance(max_bytes, bool) or max_bytes < 1:
            raise ValueError("max_bytes must be a positive integer.")
        self._destination = destination
        self._max_bytes = max_bytes
        self._path: Path | None = Path(destination) if isinstance(destination, (Path, str)) else None
        self._partial_path: Path | None = None
        self._owned_file: BinaryIO | None = None
        self._buffer: bytearray | None = bytearray() if destination is None else None
        self.bytes_written = 0

    def __enter__(self) -> ExportStreamSink:
        if self._path is not None:
            target = self._path.resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            if self._path.exists() and not self._path.is_file():
                self._owned_file = self._path.open("wb")
            else:
                self._partial_path = target.with_name(f".{uuid.uuid4().hex}.part")
                self._owned_file = self._partial_path.open("xb")
        return self

    def write(self, chunk: bytes) -> None:
        """Write one chunk while enforcing ``max_bytes``."""
        if not chunk:
            return
        if self.bytes_written + len(chunk) > self._max_bytes:
            raise HonuaError(f"Export exceeded {self._max_bytes}-byte limit.")
        if self._owned_file is not None:
            self._owned_file.write(chunk)
        elif self._buffer is not None:
            self._buffer.extend(chunk)
        elif self._destination is not None and not isinstance(self._destination, (Path, str)):
            self._destination.write(chunk)
        self.bytes_written += len(chunk)

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self._owned_file is None:
            return
        try:
            self._owned_file.close()
            if exc_type is None:
                self._replace_destination()
        finally:
            if self._partial_path is not None:
                self._partial_path.unlink(missing_ok=True)

    def _replace_destination(self) -> None:
        if self._partial_path is None or self._path is None:
            return
        target = self._path.resolve()
        if target.exists():
            shutil.copymode(target, self._partial_path)
        os.replace(self._partial_path, target)

    def build_result(
        self,
        headers: Mapping[str, str],
        metadata: ExportStreamMetadata | None = None,
    ) -> LayerExportResult:
        """Assemble the completed :class:`LayerExportResult`."""
        meta = metadata if metadata is not None else ExportStreamMetadata()
        return LayerExportResult(
            status="completed",
            content=bytes(self._buffer) if self._buffer is not None else None,
            destination=self._path,
            bytes_written=self.bytes_written,
            content_type=headers.get("content-type"),
            filename=parse_content_disposition_filename(headers.get("content-disposition")),
            accepted=meta.accepted,
            job=meta.job,
            download_url=meta.download_url,
            warnings=meta.job.warnings if meta.job is not None else (),
        )
