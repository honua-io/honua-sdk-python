"""The recorded process rules, which the offline tests check every request against, are those of the server."""

from __future__ import annotations

import os

from eval.process_rules import published_rules, rules

from honua_sdk import HonuaClient


def test_the_recorded_process_rules_are_the_ones_of_the_server() -> None:
    """After a new server pin, run ``python -m eval.process_rules``."""

    with HonuaClient(os.environ["HONUA_BASE_URL"], api_key=os.environ["HONUA_API_KEY"]) as client:
        assert published_rules(client) == rules()
