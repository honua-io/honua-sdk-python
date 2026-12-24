"""The steps this SDK runs for each scenario of the shared list."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from . import failures, files, live, load, processes, reads, replica, writes
from .environment import ScenarioRun

SCENARIO_STEPS: Mapping[str, Callable[[ScenarioRun], None]] = {
    "R01": reads.read_everything,
    "R02": reads.read_with_page_size,
    "R03": reads.read_past_one_hundred_pages,
    "R04": reads.count_and_aggregate,
    "R05": reads.windows_and_empty_selections,
    "R06": reads.big_integers_and_decimals,
    "R07": reads.nulls_and_multipart_shapes,
    "R08": reads.coordinate_systems,
    "R09": reads.filters_survive,
    "R10": reads.large_filters,
    "R11": failures.errors_are_loud,
    "R12": failures.discovery_without_admin_rights,
    "R13": failures.credentials_stay_on_origin,
    "R14": failures.server_under_path_prefix,
    "R15": files.file_sources_honour_query,
    "R16": load.shared_client_under_load,
    "R17": files.agent_tools_keep_columns,
    "R18": reads.read_through_a_row_cap,
    "R19": processes.filtered_layer_in_a_process,
    "R20": processes.process_without_a_known_layer,
    "W01": writes.edit_receipts,
    "W02": writes.lost_response,
    "W03": writes.retry_keeps_order,
    "W04": writes.one_bad_edit,
    "W05": replica.round_trip_with_server_deletes,
    "W08": replica.conflict,
    "W09": writes.attachments,
    "W10": live.live_updates,
}
