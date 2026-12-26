"""Data models and errors for Honua PrintingTools (GPServer) clients."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from honua_sdk._geoprocessing_lifecycle import DEFAULT_MAX_ARTIFACT_BYTES
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.errors import HonuaError, HonuaTimeoutError

from ._base import JsonObject

PrintOutputFormat = Literal["PDF", "PNG32", "JPG"]
PrintExecutionMode = Literal["sync", "async"]
PrintFailureBehavior = Literal["raise", "return"]

DEFAULT_PRINT_SERVICE_ID = "Utilities/PrintingTools"
DEFAULT_PRINT_DOWNLOAD_MAX_BYTES = DEFAULT_MAX_ARTIFACT_BYTES
TERMINAL_PRINT_JOB_STATUSES = frozenset({
    "esriJobSucceeded",
    "esriJobFailed",
    "esriJobCancelled",
    "esriJobTimedOut",
})
FAILED_PRINT_JOB_STATUSES = frozenset({
    "esriJobFailed",
    "esriJobCancelled",
    "esriJobTimedOut",
})


class HonuaPrintingError(HonuaError):
    """Typed client-boundary validation or response failure for printing operations."""


@dataclass(frozen=True, slots=True)
class PrintJobMessage:
    """One informational, warning, or error message emitted by a print task."""

    message_type: str | None
    description: str


@print_without_credentials
@dataclass(frozen=True, slots=True)
class PrintJobStatus:
    """Status snapshot for an asynchronous Export Web Map print job."""

    job_id: str
    job_status: str
    messages: tuple[PrintJobMessage, ...] = ()
    results: Mapping[str, str] = field(default_factory=dict)
    raw: JsonObject = field(default_factory=dict)

    @property
    def is_terminal(self) -> bool:
        """Whether the print job has reached a terminal GPServer state."""
        return self.job_status in TERMINAL_PRINT_JOB_STATUSES

    @property
    def succeeded(self) -> bool:
        """Whether the print job finished in ``esriJobSucceeded``."""
        return self.job_status == "esriJobSucceeded"

    @property
    def failed(self) -> bool:
        """Whether the print job ended in a failed, cancelled, or timed-out state."""
        return self.job_status in FAILED_PRINT_JOB_STATUSES


class PrintJobFailedError(HonuaPrintingError):
    """Raised when an asynchronous print job reaches a non-success terminal state."""

    def __init__(self, job_status: PrintJobStatus) -> None:
        self.job_status = job_status
        self.job_id = job_status.job_id
        self.status = job_status.job_status
        self.messages = job_status.messages
        error_texts = [
            msg.description
            for msg in job_status.messages
            if msg.message_type == "esriJobMessageTypeError" and msg.description
        ]
        detail = f": {'; '.join(error_texts)}" if error_texts else ""
        super().__init__(f"Print job {job_status.job_id!r} ended with status {job_status.job_status!r}{detail}.")


class PrintJobTimeoutError(HonuaPrintingError, HonuaTimeoutError):
    """Raised when polling an asynchronous print job exceeds the configured timeout."""

    last_status: PrintJobStatus
    job_id: str
    timeout: float | None

    def __init__(self, last_status: PrintJobStatus, timeout: float | None) -> None:
        self.last_status = last_status
        self.job_id = last_status.job_id
        self.timeout = timeout
        self.limit_seconds = timeout
        super().__init__(
            f"Print job {last_status.job_id!r} did not complete within {timeout}s "
            f"(last status: {last_status.job_status!r})."
        )


@dataclass(frozen=True, slots=True)
class PrintSpatialReference:
    """Spatial reference block inside a ``Web_Map_as_JSON`` payload."""

    wkid: int | None = None
    latest_wkid: int | None = None
    wkt: str | None = None


@dataclass(frozen=True, slots=True)
class PrintMapExtent:
    """Map extent rectangle inside ``mapOptions.extent``."""

    xmin: float
    ymin: float
    xmax: float
    ymax: float
    spatial_reference: PrintSpatialReference | None = None


@dataclass(frozen=True, slots=True)
class PrintMapOptions:
    """Top-level ``mapOptions`` section of a print map definition."""

    extent: PrintMapExtent | None = None
    scale: float | None = None
    spatial_reference: PrintSpatialReference | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class PrintOperationalLayer:
    """Operational layer entry inside ``operationalLayers``."""

    id: str | None = None
    title: str | None = None
    url: str | None = None
    opacity: float | None = None
    visibility: bool | None = None


@dataclass(frozen=True, slots=True)
class PrintMapExportOptions:
    """Output dimensions and DPI inside ``exportOptions``."""

    dpi: int | None = None
    output_size: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class PrintMapLayoutOptions:
    """Layout text and legend settings inside ``layoutOptions``."""

    title_text: str | None = None
    author_text: str | None = None
    copyright_text: str | None = None
    show_legend: bool | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class PrintMapRequest:
    """Typed ``Web_Map_as_JSON`` payload accepted by Export Web Map Task."""

    map_options: PrintMapOptions | None = None
    operational_layers: Sequence[PrintOperationalLayer] = ()
    export_options: PrintMapExportOptions | None = None
    layout_options: PrintMapLayoutOptions | None = None
    base_map: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class PrintWaitOptions:
    """Polling interval, timeout, and failure handling for async print jobs."""

    poll_interval: float = 0.5
    timeout: float | None = 120.0
    on_failure: PrintFailureBehavior = "raise"


@dataclass(frozen=True, slots=True)
class PrintExportOptions:
    """Format, layout template, and sync/async execution options for printing."""

    format: PrintOutputFormat | None = None
    layout_template: str | None = None
    mode: PrintExecutionMode = "sync"
    wait: PrintWaitOptions | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class PrintDownloadOptions:
    """Bounded download limits and HTTP overrides for print output files."""

    max_bytes: int | None = None
    timeout: float | httpx.Timeout | None = None
    extra_headers: Mapping[str, str] | None = None


@dataclass(frozen=True, slots=True)
class PrintTaskParameter:
    """Metadata describing one GPServer parameter on Export Web Map Task."""

    name: str
    data_type: str
    display_name: str | None = None
    direction: str | None = None
    default_value: str | None = None
    choice_list: tuple[str, ...] = ()


@print_without_credentials
@dataclass(frozen=True, slots=True)
class PrintTaskInfo:
    """Task metadata advertised by ``Export Web Map Task``."""

    name: str
    display_name: str | None = None
    parameters: tuple[PrintTaskParameter, ...] = ()
    formats: tuple[str, ...] = ()
    layout_templates: tuple[str, ...] = ()
    raw: JsonObject = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PrintLayoutElement:
    """Visibility metadata for one layout template element."""

    element_type: str
    is_visible: bool


@dataclass(frozen=True, slots=True)
class PrintLayoutOptionsInfo:
    """Available text, legend, scale bar, and copyright elements on a template."""

    title_text: PrintLayoutElement | None = None
    legend_options: PrintLayoutElement | None = None
    scale_bar_options: PrintLayoutElement | None = None
    copyright_text: PrintLayoutElement | None = None


@dataclass(frozen=True, slots=True)
class PrintLayoutTemplateInfo:
    """Layout template metadata returned by ``Get Layout Templates Info Task``."""

    layout_template: str
    page_size: tuple[float, float]
    page_units: str
    map_frame_size: tuple[float, float]
    layout_options: PrintLayoutOptionsInfo | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class PrintJobSubmission:
    """Initial response returned when submitting an asynchronous print job."""

    job_id: str
    job_status: str
    raw: JsonObject = field(default_factory=dict)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ExportMapResult:
    """Completed print export output URL and any task messages."""

    url: str
    param_name: str = "Output_File"
    data_type: str = "GPDataFile"
    job_id: str | None = None
    messages: tuple[PrintJobMessage, ...] = ()
    raw: JsonObject = field(default_factory=dict)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class PrintDownloadedFile:
    """Downloaded print output file bytes and selected HTTP response metadata."""

    content: bytes
    content_type: str | None
    url: str
    content_disposition: str | None = None
    status_code: int = 200
