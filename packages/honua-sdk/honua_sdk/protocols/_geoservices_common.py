"""Shared attachment models and multipart helpers for GeoServices REST clients."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import IO, Any, Self

from honua_sdk._masked_printing import print_without_credentials

from ._base import BinaryResponse, CsvValue, JsonObject, _csv

#: A file argument for :meth:`add_attachment` / :meth:`update_attachment`:
#: a path on disk, an open binary file object, or raw ``bytes``.
AttachmentFile = str | os.PathLike[str] | bytes | IO[bytes]


@print_without_credentials
@dataclass(frozen=True)
class AttachmentInfo:
    """One attachment's metadata, as returned by the FeatureServer.

    Mirrors a GeoServices REST ``attachmentInfo`` entry. ``object_id`` is the attachment's
    own id (used to download/delete it), distinct from the parent feature's
    object id (``parent_object_id``).
    """

    object_id: int
    name: "str | None" = None
    content_type: "str | None" = None
    size: "int | None" = None
    keywords: "str | None" = None
    url: "str | None" = None
    parent_object_id: "int | None" = None
    global_id: "str | None" = None

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any], *, parent_object_id: "int | None" = None) -> "AttachmentInfo":
        raw_id = payload.get("id", payload.get("objectId"))
        size = payload.get("size")
        return cls(
            object_id=int(raw_id) if raw_id is not None else 0,
            name=_opt_str(payload.get("name")),
            content_type=_opt_str(payload.get("contentType")),
            size=int(size) if isinstance(size, (int, float)) else None,
            keywords=_opt_str(payload.get("keywords")),
            url=_opt_str(payload.get("url")),
            parent_object_id=parent_object_id,
            global_id=_opt_str(payload.get("globalId")),
        )


@print_without_credentials
@dataclass(frozen=True)
class AttachmentQueryResult:
    """Parsed ``queryAttachments`` response.

    ``infos`` is the flattened list of every :class:`AttachmentInfo` across
    all queried features; ``groups`` preserves the per-feature grouping the
    server returns in ``attachmentGroups`` (keyed by ``parentObjectId``).
    """

    infos: "tuple[AttachmentInfo, ...]" = ()
    groups: "Mapping[int, tuple[AttachmentInfo, ...]]" = field(default_factory=dict)
    raw: "JsonObject | None" = None

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AttachmentQueryResult":
        groups: dict[int, tuple[AttachmentInfo, ...]] = {}
        infos: list[AttachmentInfo] = []
        raw_groups = payload.get("attachmentGroups")
        if isinstance(raw_groups, list):
            for group in raw_groups:
                if not isinstance(group, Mapping):
                    continue
                parent_raw = group.get("parentObjectId")
                parent = int(parent_raw) if isinstance(parent_raw, (int, float)) else None
                group_infos = tuple(
                    AttachmentInfo.from_dict(info, parent_object_id=parent)
                    for info in group.get("attachmentInfos", [])
                    if isinstance(info, Mapping)
                )
                if parent is not None:
                    groups[parent] = group_infos
                infos.extend(group_infos)
        else:
            raw_infos = payload.get("attachmentInfos")
            if isinstance(raw_infos, list):
                infos = [AttachmentInfo.from_dict(info) for info in raw_infos if isinstance(info, Mapping)]
        return cls(infos=tuple(infos), groups=groups, raw=dict(payload))


@print_without_credentials
@dataclass(frozen=True)
class AttachmentOperationResult:
    """Common parsed result shape for attachment add/update operations."""

    object_id: "int | None"
    success: bool
    global_id: "str | None" = None
    raw: "JsonObject | None" = None

    @classmethod
    def _from_envelope(cls, payload: Mapping[str, Any], envelope_key: str) -> Self:
        result = payload.get(envelope_key)
        if not isinstance(result, Mapping):
            result = payload
        raw_id = result.get("objectId")
        return cls(
            object_id=int(raw_id) if isinstance(raw_id, (int, float)) else None,
            success=bool(result.get("success", False)),
            global_id=_opt_str(result.get("globalId")),
            raw=dict(payload),
        )


class AddAttachmentResult(AttachmentOperationResult):
    """Parsed ``addAttachment`` response.

    ``object_id`` is the id of the newly created attachment (GeoServices REST returns the
    attachment id in ``addAttachmentResult.objectId``), usable directly with
    :meth:`download_attachment` / :meth:`delete_attachment`.
    """

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AddAttachmentResult":
        return cls._from_envelope(payload, "addAttachmentResult")


class UpdateAttachmentResult(AttachmentOperationResult):
    """Parsed ``updateAttachment`` response."""

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "UpdateAttachmentResult":
        return cls._from_envelope(payload, "updateAttachmentResult")


@dataclass(frozen=True)
class DeleteAttachmentResult:
    """One entry from a ``deleteAttachments`` response."""

    object_id: "int | None"
    success: bool
    global_id: "str | None" = None

    @classmethod
    def from_list(cls, payload: Mapping[str, Any]) -> "tuple[DeleteAttachmentResult, ...]":
        results = payload.get("deleteAttachmentResults")
        if not isinstance(results, list):
            return ()
        parsed: list[DeleteAttachmentResult] = []
        for entry in results:
            if not isinstance(entry, Mapping):
                continue
            raw_id = entry.get("objectId")
            parsed.append(
                cls(
                    object_id=int(raw_id) if isinstance(raw_id, (int, float)) else None,
                    success=bool(entry.get("success", False)),
                    global_id=_opt_str(entry.get("globalId")),
                )
            )
        return tuple(parsed)


@dataclass(frozen=True)
class AttachmentContent:
    """Downloaded attachment bytes plus the server-reported content type."""

    content: bytes
    content_type: "str | None" = None

    @classmethod
    def from_binary_response(cls, response: "BinaryResponse") -> "AttachmentContent":
        return cls(content=response.content, content_type=response.content_type)


def _opt_str(value: Any) -> "str | None":
    if value is None:
        return None
    text = str(value)
    return text if text else None


def _attachment_ids_csv(attachment_ids: "int | CsvValue") -> str:
    """Normalize an ``attachmentIds`` argument (single id, CSV, or sequence)."""
    if isinstance(attachment_ids, int):
        return str(attachment_ids)
    return _csv(attachment_ids)


def _resolve_object_ids(object_id: "int | None", object_ids: "CsvValue | None") -> str:
    """Normalize the single/plural object-id arguments into the ``objectIds`` CSV."""
    if object_ids is not None:
        return _csv(object_ids)
    if object_id is not None:
        return str(object_id)
    raise ValueError("query_attachments requires object_id or object_ids.")


def _attachment_multipart_file(file: AttachmentFile, *, content_type: "str | None") -> "tuple[str, Any, str | None]":
    """Build the httpx ``files`` tuple for a single uploaded attachment."""
    if isinstance(file, bytes):
        return ("upload", file, content_type)
    if isinstance(file, (str, os.PathLike)):
        path = os.fspath(file)
        with open(path, "rb") as handle:
            data = handle.read()
        return (os.path.basename(path), data, content_type)
    name = getattr(file, "name", None)
    filename = os.path.basename(name) if isinstance(name, str) else "upload"
    return (filename, file.read(), content_type)
