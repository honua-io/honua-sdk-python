"""JSON-Schema tool definitions and registry for OpenAI, Anthropic, and MCP hosts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from ._safety import AgentSafetyPolicy, ToolEffect

if TYPE_CHECKING:
    from ._mcp_models import McpToolInfo


def _string_prop(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _int_prop(description: str, minimum: int = 0) -> dict[str, Any]:
    return {"type": "integer", "description": description, "minimum": minimum}


def _bool_prop(description: str) -> dict[str, Any]:
    return {"type": "boolean", "description": description}


def _string_list_prop(description: str) -> dict[str, Any]:
    return {"type": "array", "description": description, "items": {"type": "string"}}


def _object_schema(
    properties: Mapping[str, Any],
    required: Sequence[str] = (),
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": dict(properties),
        "additionalProperties": False,
    }
    if required:
        schema["required"] = list(required)
    return schema


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """Canonical JSON-Schema definition for one Honua agent tool."""

    name: str
    title: str
    description: str
    effect: ToolEffect
    input_schema: Mapping[str, Any]
    mutating: bool = False
    tags: tuple[str, ...] = ()
    destructive: bool = True
    """Whether a tool that changes something may also overwrite or delete. Ignored for a read-only tool."""

    @classmethod
    def from_mcp(cls, tool: McpToolInfo) -> ToolSpec:
        """Describe a tool of another MCP server, so that a policy governs calls to it.

        Hints that the server leaves out take their MCP defaults: the tool changes something
        and may be destructive. A tool with both hints set counts as destructive.
        """
        hints = tool.annotations or {}
        claims_read_only = hints.get("readOnlyHint") is True
        is_destructive = hints.get("destructiveHint", not claims_read_only) is not False
        is_read_only = claims_read_only and not is_destructive
        return cls(
            name=tool.name,
            title=str(hints.get("title") or tool.name),
            description=tool.description or "",
            effect=ToolEffect.READ if is_read_only else ToolEffect.MUTATION,
            input_schema=tool.input_schema or {"type": "object"},
            mutating=not is_read_only,
            destructive=is_destructive,
        )

    @property
    def _is_read_only(self) -> bool:
        return not self.mutating and self.effect is ToolEffect.READ

    def _at_least_as_strict_as(self, other: ToolSpec) -> ToolSpec:
        """Return this tool with the stricter classification of the two."""
        if other._is_read_only:
            return self
        return replace(
            self,
            effect=other.effect if self.effect is ToolEffect.READ else self.effect,
            mutating=self.mutating or other.mutating,
            destructive=other.destructive or (self.destructive and not self._is_read_only),
        )

    def to_openai(self) -> dict[str, Any]:
        """Export this tool in OpenAI function-calling format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": dict(self.input_schema),
            },
        }

    def to_anthropic(self) -> dict[str, Any]:
        """Export this tool in Anthropic tool-use format."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": dict(self.input_schema),
        }

    def to_mcp(self) -> dict[str, Any]:
        """Export this tool in Model Context Protocol (MCP) format."""
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": dict(self.input_schema),
            "annotations": {
                "readOnlyHint": self._is_read_only,
                "destructiveHint": not self._is_read_only and self.destructive,
            },
        }


_JOB_WAIT_PROPERTY: Mapping[str, Any] = {
    "type": "number",
    "description": "Maximum seconds to wait for job completion (defaults to 120).",
    "minimum": 0.1,
}

CORE_TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="honua_query_features",
        title="Query features",
        description=(
            "Query features from a Honua GeoServices FeatureServer layer "
            "with SQL WHERE filtering and bounded limits."
        ),
        effect=ToolEffect.READ,
        tags=("data", "geoservices"),
        input_schema=_object_schema(
            {
                "service_id": _string_prop("FeatureServer service identifier."),
                "layer_id": _int_prop("Zero-based numeric layer index within the service.", minimum=0),
                "where": _string_prop("SQL WHERE filter that rows must match (defaults to '1=1')."),
                "out_fields": _string_list_prop("Field names to return (defaults to ['*'])."),
                "return_geometry": _bool_prop("Include feature geometries in the response (defaults to false)."),
                "limit": _int_prop(
                    "Maximum features to return; defaults to 50 and capped by policy max_features.",
                    minimum=1,
                ),
                "offset": _int_prop("Zero-based record offset for pagination.", minimum=0),
                "order_by": _string_list_prop("Optional sort fields such as ['acres DESC']."),
                "bbox": {
                    "type": "array",
                    "description": "Optional bounding box [min_x, min_y, max_x, max_y] in WGS 84.",
                    "items": {"type": "number"},
                },
                "out_sr": _int_prop("Optional output spatial reference WKID (for example 4326).", minimum=1),
            },
            required=("service_id", "layer_id"),
        ),
    ),
    ToolSpec(
        name="honua_describe_layer",
        title="Describe layer",
        description=(
            "Inspect a FeatureServer layer's metadata, fields, geometry type, "
            "spatial reference, and extent."
        ),
        effect=ToolEffect.READ,
        tags=("data", "geoservices", "metadata"),
        input_schema=_object_schema(
            {
                "service_id": _string_prop("FeatureServer service identifier."),
                "layer_id": _int_prop("Zero-based numeric layer index within the service.", minimum=0),
            },
            required=("service_id", "layer_id"),
        ),
    ),
    ToolSpec(
        name="honua_list_services",
        title="List services",
        description="List published Honua services from the GeoServices catalog, optionally filtered by folder.",
        effect=ToolEffect.READ,
        tags=("catalog", "geoservices"),
        input_schema=_object_schema(
            {
                "folder_name": _string_prop("Optional catalog folder name."),
            },
        ),
    ),
    ToolSpec(
        name="honua_list_layers",
        title="List layers",
        description="List layers and tables published by a FeatureServer service with ids and geometry types.",
        effect=ToolEffect.READ,
        tags=("catalog", "geoservices", "metadata"),
        input_schema=_object_schema(
            {"service_id": _string_prop("FeatureServer service identifier.")},
            required=("service_id",),
        ),
    ),
    ToolSpec(
        name="honua_layer_count",
        title="Count layer features",
        description="Count features matching an optional filter or bounding box without downloading rows.",
        effect=ToolEffect.READ,
        tags=("data", "geoservices"),
        input_schema=_object_schema(
            {
                "service_id": _string_prop("FeatureServer service identifier."),
                "layer_id": _int_prop("Zero-based numeric layer index within the service.", minimum=0),
                "where": _string_prop("Optional SQL WHERE filter."),
                "bbox": {
                    "type": "array",
                    "description": "Optional bounding box [min_x, min_y, max_x, max_y] in WGS 84.",
                    "items": {"type": "number"},
                },
            },
            required=("service_id", "layer_id"),
        ),
    ),
    ToolSpec(
        name="honua_layer_extent",
        title="Get layer extent",
        description="Return a FeatureServer layer's bounding extent and spatial reference.",
        effect=ToolEffect.READ,
        tags=("data", "geoservices", "metadata"),
        input_schema=_object_schema(
            {
                "service_id": _string_prop("FeatureServer service identifier."),
                "layer_id": _int_prop("Zero-based numeric layer index within the service.", minimum=0),
            },
            required=("service_id", "layer_id"),
        ),
    ),
    ToolSpec(
        name="honua_layer_statistics",
        title="Compute layer statistics",
        description="Compute server-side summary statistics (sum, avg, min, max, count) with optional group_by.",
        effect=ToolEffect.READ,
        tags=("data", "geoservices", "analytics"),
        input_schema=_object_schema(
            {
                "service_id": _string_prop("FeatureServer service identifier."),
                "layer_id": _int_prop("Zero-based numeric layer index within the service.", minimum=0),
                "stats": {
                    "type": "array",
                    "description": "Statistic specs with field, statistic_type, and optional out_field.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "field": _string_prop("Attribute field to aggregate."),
                            "statistic_type": _string_prop("One of count, sum, min, max, avg, stddev, var."),
                            "out_field": _string_prop("Optional output column name."),
                        },
                        "required": ["field", "statistic_type"],
                        "additionalProperties": False,
                    },
                },
                "group_by": _string_list_prop("Optional attribute fields to group statistics by."),
                "where": _string_prop("Optional SQL WHERE filter."),
                "bbox": {
                    "type": "array",
                    "description": "Optional bounding box [min_x, min_y, max_x, max_y] in WGS 84.",
                    "items": {"type": "number"},
                },
            },
            required=("service_id", "layer_id", "stats"),
        ),
    ),
    ToolSpec(
        name="honua_list_scenes",
        title="List 3D scenes",
        description="List published 3D scenes and their advertised capabilities from the Honua scene catalog.",
        effect=ToolEffect.READ,
        tags=("scenes", "3d"),
        input_schema=_object_schema(
            {
                "capabilities": _string_list_prop("Optional capability filter such as ['3d-tiles', 'terrain']."),
            },
        ),
    ),
    ToolSpec(
        name="honua_resolve_scene",
        title="Resolve 3D scene",
        description="Resolve render-ready 3D tileset and terrain endpoints for a Honua scene.",
        effect=ToolEffect.READ,
        tags=("scenes", "3d"),
        input_schema=_object_schema(
            {
                "scene_id": _string_prop("Scene identifier to resolve."),
                "required_capabilities": _string_list_prop("Capabilities the resolved scene must advertise."),
                "include_terrain": _bool_prop("Include terrain endpoint metadata when available (defaults to true)."),
            },
            required=("scene_id",),
        ),
    ),
    ToolSpec(
        name="honua_portal_search",
        title="Search sharing catalog",
        description="Search the Honua /sharing/rest catalog using a query string and bounded pagination.",
        effect=ToolEffect.READ,
        tags=("catalog", "sharing"),
        input_schema=_object_schema(
            {
                "query": _string_prop("Search query string (for example 'type:\"Feature Service\"')."),
                "start": _int_prop("1-based start index for pagination.", minimum=1),
                "num": _int_prop("Maximum results per page; capped by policy max_features.", minimum=1),
            },
            required=("query",),
        ),
    ),
    ToolSpec(
        name="honua_gp_list_processes",
        title="List geoprocessing processes",
        description="List available server-side OGC API Processes geoprocessing tools.",
        effect=ToolEffect.READ,
        tags=("geoprocessing", "ogc"),
        input_schema=_object_schema({}),
    ),
    ToolSpec(
        name="honua_gp_describe_process",
        title="Describe geoprocessing process",
        description="Inspect inputs and outputs for a single server-side OGC API Processes tool.",
        effect=ToolEffect.READ,
        tags=("geoprocessing", "ogc", "metadata"),
        input_schema=_object_schema(
            {"process_id": _string_prop("Namespaced server process identifier.")},
            required=("process_id",),
        ),
    ),
    ToolSpec(
        name="honua_gp_execute",
        title="Execute geoprocessing process",
        description=(
            "Submit a server-side OGC API Processes job, wait for completion, and return outputs. "
            "A job that outlasts the wait keeps running: its job_id is returned for honua_gp_get_job. "
            "Requires allow_mutations=True."
        ),
        effect=ToolEffect.JOB,
        mutating=True,
        tags=("geoprocessing", "ogc"),
        input_schema=_object_schema(
            {
                "process_id": _string_prop("Namespaced server process identifier (for example 'geometry.buffer')."),
                "inputs": {
                    "type": "object",
                    "description": "Process input arguments matching the process description.",
                    "additionalProperties": True,
                },
                "timeout_seconds": _JOB_WAIT_PROPERTY,
                "idempotency_key": _string_prop(
                    "Names this submission: a call with the same key returns the same job. Leave it out for a new job."
                ),
                "confirmation_token": _string_prop("Host-issued confirmation token when required by policy."),
            },
            required=("process_id", "inputs"),
        ),
    ),
    ToolSpec(
        name="honua_gp_get_job",
        title="Check geoprocessing job",
        description=(
            "Wait for a geoprocessing job that was already submitted, and return its outputs. "
            "A job that outlasts the wait keeps running and can be checked again."
        ),
        effect=ToolEffect.READ,
        tags=("geoprocessing", "ogc"),
        input_schema=_object_schema(
            {
                "job_id": _string_prop("The job_id that honua_gp_execute returned."),
                "timeout_seconds": _JOB_WAIT_PROPERTY,
            },
            required=("job_id",),
        ),
    ),
)


_CORE_TOOLS_BY_NAME: Mapping[str, ToolSpec] = {spec.name: spec for spec in CORE_TOOL_SPECS}


class ToolRegistry:
    """Ordered registry of :class:`ToolSpec` definitions with provider exporters."""

    def __init__(self, specs: Sequence[ToolSpec] = ()) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self.register_many(specs)

    def register(self, spec: ToolSpec) -> None:
        """Register or replace a tool specification by name.

        A replacement never turns a tool that changes something into a read-only one, and a
        built-in tool keeps its classification even if it is not registered yet.
        """
        if not spec.name or not spec.name.strip():
            raise ValueError("ToolSpec.name must be a non-empty string.")
        for known in (_CORE_TOOLS_BY_NAME.get(spec.name), self._specs.get(spec.name)):
            if known is not None:
                spec = spec._at_least_as_strict_as(known)
        self._specs[spec.name] = spec

    def register_many(self, specs: Sequence[ToolSpec]) -> None:
        """Register every tool specification in *specs*."""
        for spec in specs:
            self.register(spec)

    def has(self, name: str) -> bool:
        """Return whether a tool named *name* is registered."""
        return name in self._specs

    def get(self, name: str) -> ToolSpec:
        """Return the registered :class:`ToolSpec` for *name* or raise ``KeyError``."""
        return self._specs[name]

    def list_tools(self, policy: AgentSafetyPolicy | None = None) -> tuple[ToolSpec, ...]:
        """Return registered tools permitted by *policy* (or all tools if omitted)."""
        if policy is None:
            return tuple(self._specs.values())
        return tuple(spec for spec in self._specs.values() if policy.is_tool_permitted(spec))

    def to_openai_tools(self, policy: AgentSafetyPolicy | None = None) -> list[dict[str, Any]]:
        """Export permitted tools in OpenAI function-calling schema format."""
        return [spec.to_openai() for spec in self.list_tools(policy)]

    def to_anthropic_tools(self, policy: AgentSafetyPolicy | None = None) -> list[dict[str, Any]]:
        """Export permitted tools in Anthropic tool-use schema format."""
        return [spec.to_anthropic() for spec in self.list_tools(policy)]

    def to_mcp_tools(self, policy: AgentSafetyPolicy | None = None) -> list[dict[str, Any]]:
        """Export permitted tools in Model Context Protocol (MCP) schema format."""
        return [spec.to_mcp() for spec in self.list_tools(policy)]


def default_tool_registry() -> ToolRegistry:
    """Create a :class:`ToolRegistry` populated with the built-in Honua data-plane tools."""
    return ToolRegistry(CORE_TOOL_SPECS)
