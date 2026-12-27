"""The recorded process rules, which the offline tests check every request against, are those of the server."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from honua_sdk import HonuaClient

_PACKAGE_ROOT = str(Path(__file__).resolve().parents[2])
if _PACKAGE_ROOT not in sys.path:
    sys.path.insert(0, _PACKAGE_ROOT)

from eval.process_rules import published_rules, rules  # noqa: E402


def test_the_recorded_process_rules_are_the_ones_of_the_server() -> None:
    """After a new server pin, run ``python -m eval.process_rules``."""

    with HonuaClient(os.environ["HONUA_BASE_URL"], api_key=os.environ["HONUA_API_KEY"]) as client:
        assert published_rules(client) == rules()
