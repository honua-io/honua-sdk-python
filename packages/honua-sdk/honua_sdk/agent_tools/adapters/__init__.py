"""Zero-hard-dependency AI framework adapters (LangChain, PydanticAI, MCP)."""

from __future__ import annotations

from ._common import AdapterSource, OutputFormat, ToolExecutor
from .langchain import LangChainAdapterOptions, to_langchain_tools
from .mcp import McpAdapterOptions, McpToolHandler, McpToolRegistration, create_mcp_tool_handlers, register_mcp_tools
from .pydantic_ai import (
    PydanticAiAdapterOptions,
    PydanticAiToolDefinition,
    build_pydantic_ai_tool_definitions,
    to_pydantic_ai_tools,
)

__all__ = [
    "AdapterSource",
    "LangChainAdapterOptions",
    "McpAdapterOptions",
    "McpToolHandler",
    "McpToolRegistration",
    "OutputFormat",
    "PydanticAiAdapterOptions",
    "PydanticAiToolDefinition",
    "ToolExecutor",
    "build_pydantic_ai_tool_definitions",
    "create_mcp_tool_handlers",
    "register_mcp_tools",
    "to_langchain_tools",
    "to_pydantic_ai_tools",
]
