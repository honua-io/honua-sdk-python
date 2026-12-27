"""Typed prompt models for MCP HTTP + SSE clients."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from honua_sdk._masked_printing import print_without_credentials

from ._mcp_models import McpContentBlock


@dataclass(frozen=True)
class McpPromptArgument:
    """Descriptor for one argument accepted by an MCP prompt."""

    name: str
    description: str | None = None
    required: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpPromptArgument:
        raw_desc = data.get("description")
        return cls(
            name=str(data.get("name", "")),
            description=str(raw_desc) if isinstance(raw_desc, str) else None,
            required=bool(data.get("required", False)),
        )


@print_without_credentials
@dataclass(frozen=True)
class McpPromptInfo:
    """Descriptor for one prompt returned by ``prompts/list``."""

    name: str
    description: str | None = None
    arguments: tuple[McpPromptArgument, ...] = ()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpPromptInfo:
        raw_desc = data.get("description")
        raw_args = data.get("arguments")
        arguments = (
            tuple(McpPromptArgument.from_dict(item) for item in raw_args if isinstance(item, Mapping))
            if isinstance(raw_args, list)
            else ()
        )
        return cls(
            name=str(data.get("name", "")),
            description=str(raw_desc) if isinstance(raw_desc, str) else None,
            arguments=arguments,
        )


@dataclass(frozen=True)
class McpListPromptsResult:
    """Paginated response from MCP ``prompts/list``."""

    prompts: tuple[McpPromptInfo, ...] = ()
    next_cursor: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpListPromptsResult:
        raw_prompts = data.get("prompts")
        prompts = (
            tuple(McpPromptInfo.from_dict(item) for item in raw_prompts if isinstance(item, Mapping))
            if isinstance(raw_prompts, list)
            else ()
        )
        raw_cursor = data.get("nextCursor")
        return cls(
            prompts=prompts,
            next_cursor=str(raw_cursor) if isinstance(raw_cursor, str) and raw_cursor else None,
        )


@dataclass(frozen=True)
class McpPromptMessage:
    """One rendered prompt message returned by ``prompts/get``."""

    role: str
    content: McpContentBlock
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpPromptMessage:
        raw_content = data.get("content")
        content = (
            McpContentBlock.from_dict(raw_content)
            if isinstance(raw_content, Mapping)
            else McpContentBlock(type="text", text=str(raw_content) if raw_content is not None else None)
        )
        return cls(
            role=str(data.get("role", "user")),
            content=content,
            raw=dict(data),
        )


@dataclass(frozen=True)
class McpGetPromptResult:
    """Typed response from MCP ``prompts/get``."""

    messages: tuple[McpPromptMessage, ...] = ()
    description: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> McpGetPromptResult:
        raw_desc = data.get("description")
        raw_messages = data.get("messages")
        messages = (
            tuple(McpPromptMessage.from_dict(item) for item in raw_messages if isinstance(item, Mapping))
            if isinstance(raw_messages, list)
            else ()
        )
        return cls(
            messages=messages,
            description=str(raw_desc) if isinstance(raw_desc, str) else None,
            raw=dict(data),
        )


__all__ = [
    "McpGetPromptResult",
    "McpListPromptsResult",
    "McpPromptArgument",
    "McpPromptInfo",
    "McpPromptMessage",
]
