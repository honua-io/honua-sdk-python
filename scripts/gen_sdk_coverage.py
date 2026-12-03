"""Generator + CI gate for ``compatibility/sdk-coverage.v1.json``.

Publishes this SDK's per-capability coverage snapshot against the canonical
capability key vocabulary owned by honua-io/honua-server (see
honua-server#2893 / #2892 and honua-sdk-python#182). Consumers of the
snapshot (honua-evidence's aggregate run, the capability matrix) join on
``key``.

Design, mirroring ``scripts/compatibility_gate.py``:

- ``collect_snapshot()`` is a pure function of :data:`COVERAGE` (the hand-
  curated key -> status/entrypoints/note mapping below) plus live
  introspection of the installed ``honua_sdk`` / ``honua_admin`` packages.
  It does **not** depend on which key-list source was used, so the
  committed snapshot is identical whether generated against the pinned
  fixture or the live upstream URL.
- Every entrypoint in :data:`COVERAGE` is resolved via ``importlib`` +
  ``getattr`` against the *installed* packages. If a referenced class,
  function, or method is renamed or removed, generation fails -- this is
  the real drift signal: an SDK change that invalidates a coverage claim
  fails CI until a human updates :data:`COVERAGE` in the same PR.
- The canonical key list is *consumed, never copied*: every key in
  :data:`COVERAGE` is validated against it (unknown key -> fail). Key-list
  resolution order (mirrors honua-samples' ``validate-manifests.mjs``
  ``KEY_LIST_URL`` pattern):

  1. ``HONUA_CAPABILITY_KEY_LIST_URL`` env var, if set -- fetched live.
     CI sets this to honua-server's published raw URL on every run, so
     PRs validate against current upstream truth (satisfies "unknown keys
     fail" from #182).
  2. ``compatibility/capability-keys.fixture.json`` -- a pinned,
     point-in-time offline copy, used for local/offline dev so this
     script never *requires* network access to run.

Rules from #182, enforced below:

- ``partial`` requires a non-empty ``note`` saying where coverage stops.
- Capabilities the SDK does not touch are omitted entirely -- never
  padded with a ``none`` entry.
- ``sinceVersion`` describes capability introduction, not package availability.
  Both SDK packages are published on PyPI, but their per-capability first
  release versions have not been verified. Every entry retains the literal
  :data:`SINCE_VERSION` marker rather than inventing an introduction version.

Usage::

    python scripts/gen_sdk_coverage.py                     # run the gate
    python scripts/gen_sdk_coverage.py --update-snapshot    # rewrite the snapshot
    python scripts/gen_sdk_coverage.py --refresh-key-list-fixture  # re-pin the fixture
"""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import json
import sys
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.error import URLError

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = ROOT / "compatibility" / "sdk-coverage.v1.json"
KEY_LIST_FIXTURE_PATH = ROOT / "compatibility" / "capability-keys.fixture.json"
DEFAULT_KEY_LIST_URL = (
    "https://raw.githubusercontent.com/honua-io/honua-server/trunk/docs/gis/data/capability-keys.v1.json"
)
KEY_LIST_URL_ENV_VAR = "HONUA_CAPABILITY_KEY_LIST_URL"

SCHEMA_VERSION = "sdk-coverage.v1"

# Source coverage does not establish the first published version of a capability.
SINCE_VERSION = "unreleased (per-capability first release unverified)"

KEY_LIST_POLICY = (
    "Canonical capability key vocabulary is owned and published by "
    "honua-io/honua-server (docs/gis/data/capability-keys.v1.json, "
    "honua-server#2893). This SDK consumes it for validation only -- keys "
    "are never redefined or copied here beyond the entries this SDK "
    "actually implements. See scripts/gen_sdk_coverage.py for the "
    "HONUA_CAPABILITY_KEY_LIST_URL / pinned-fixture resolution order."
)


def _add_source_paths() -> None:
    for path in (ROOT / "scripts", ROOT / "packages" / "honua-admin", ROOT / "packages" / "honua-sdk"):
        value = str(path)
        if value not in sys.path:
            sys.path.insert(0, value)


_add_source_paths()


from _sdk_coverage_entries import COVERAGE, CoverageEntry  # noqa: E402


def _resolve_entrypoint(dotted_path: str) -> tuple[bool, str | None]:
    """Resolve ``dotted_path`` against the installed packages.

    Tries the longest importable module prefix, then walks any remaining
    dotted attributes (class -> method) with ``getattr``. Returns
    ``(True, None)`` on success or ``(False, error_message)`` on failure --
    the real drift check: a renamed/removed symbol fails this.
    """
    import importlib

    parts = dotted_path.split(".")
    module = None
    split_index = 0
    for index in range(len(parts), 0, -1):
        candidate = ".".join(parts[:index])
        try:
            module = importlib.import_module(candidate)
        except ImportError:
            continue
        split_index = index
        break
    if module is None:
        return False, f"no importable module prefix for {dotted_path!r}"

    obj: Any = module
    for attr in parts[split_index:]:
        try:
            obj = getattr(obj, attr)
        except AttributeError:
            return False, f"{dotted_path!r}: no attribute {attr!r} on {obj!r}"
    return True, None


def check_entrypoints_resolve(entries: Sequence[CoverageEntry] = COVERAGE) -> list[str]:
    failures = []
    for entry in entries:
        if not entry.entrypoints:
            failures.append(f"{entry.key}: must list at least one entrypoint.")
            continue
        for dotted_path in entry.entrypoints:
            ok, error = _resolve_entrypoint(dotted_path)
            if not ok:
                failures.append(f"{entry.key}: entrypoint drift -- {error}.")
    return failures


def check_partial_notes(entries: Sequence[CoverageEntry] = COVERAGE) -> list[str]:
    failures = []
    for entry in entries:
        if entry.status not in {"covered", "partial"}:
            failures.append(f"{entry.key}: status must be 'covered' or 'partial', got {entry.status!r}.")
        if entry.status == "partial" and not (entry.note and entry.note.strip()):
            failures.append(f"{entry.key}: status 'partial' requires a non-empty note saying where coverage stops.")
        if entry.status == "covered" and entry.note:
            failures.append(f"{entry.key}: status 'covered' should not carry a partial-style note ({entry.note!r}).")
    return failures


def check_keys_are_unique(entries: Sequence[CoverageEntry] = COVERAGE) -> list[str]:
    seen: dict[str, int] = {}
    failures = []
    for entry in entries:
        seen[entry.key] = seen.get(entry.key, 0) + 1
    for key, count in seen.items():
        if count > 1:
            failures.append(f"{key}: listed {count} times in COVERAGE; each capability key must appear once.")
    return failures


def _extract_canonical_keys(payload: Any, *, source: str) -> set[str]:
    if not isinstance(payload, dict) or not isinstance(payload.get("capabilities"), list):
        raise ValueError(f"{source}: expected an object with a 'capabilities' array.")
    keys = set()
    for item in payload["capabilities"]:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str) or not item["key"]:
            raise ValueError(f"{source}: every capabilities[] entry must be an object with a non-empty 'key'.")
        keys.add(item["key"])
    if not keys:
        raise ValueError(f"{source}: capabilities[] must not be empty.")
    return keys


def load_key_list_fixture(path: Path = KEY_LIST_FIXTURE_PATH) -> set[str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return _extract_canonical_keys(payload, source=str(path))


def fetch_key_list(url: str, *, timeout: float = 15.0) -> set[str]:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 -- fixed https URL, not user input
        payload = json.loads(response.read().decode("utf-8"))
    return _extract_canonical_keys(payload, source=url)


def resolve_canonical_keys(url_override: str | None = None) -> tuple[set[str], str]:
    """Resolve the canonical key set, returning ``(keys, source_label)``.

    Resolution order: an explicit ``url_override`` argument, then the
    ``HONUA_CAPABILITY_KEY_LIST_URL`` env var, then the pinned offline
    fixture. Network is only ever touched when a URL is explicitly
    requested, so this script (and its tests) run offline by default.
    """
    import os

    url = url_override or os.environ.get(KEY_LIST_URL_ENV_VAR)
    if url:
        return fetch_key_list(url), url
    return load_key_list_fixture(), f"{KEY_LIST_FIXTURE_PATH.relative_to(ROOT)} (pinned fixture)"


def check_keys_are_canonical(canonical_keys: set[str], entries: Sequence[CoverageEntry] = COVERAGE) -> list[str]:
    failures = []
    for entry in entries:
        if entry.key not in canonical_keys:
            failures.append(
                f"{entry.key}: not present in the canonical capability key list "
                "-- fix the key, or this capability was renamed/removed upstream."
            )
    return failures


def collect_snapshot() -> dict[str, Any]:
    """Build the sdk-coverage.v1.json document.

    Deliberately independent of which key-list source was used to validate
    :data:`COVERAGE`, so the committed snapshot is identical whether
    generated against the pinned fixture or the live upstream URL.
    """
    capabilities = [
        {
            "key": entry.key,
            "status": entry.status,
            "sinceVersion": SINCE_VERSION,
            "entrypoints": list(entry.entrypoints),
            **({"note": entry.note} if entry.note else {}),
        }
        for entry in sorted(COVERAGE, key=lambda entry: entry.key)
    ]
    return {
        "schemaVersion": SCHEMA_VERSION,
        "package": "honua-sdk-python (packages/honua-sdk + packages/honua-admin)",
        "generator": "scripts/gen_sdk_coverage.py",
        "keyListPolicy": KEY_LIST_POLICY,
        "capabilities": capabilities,
    }


def _json_dumps(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, sort_keys=False) + "\n"


def update_snapshot(path: Path = SNAPSHOT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json_dumps(collect_snapshot()), encoding="utf-8")


def check_snapshot_current(path: Path = SNAPSHOT_PATH) -> list[str]:
    actual = collect_snapshot()
    try:
        expected = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [f"SDK coverage snapshot is missing: {path}"]

    if actual == expected:
        return []

    expected_text = _json_dumps(expected).splitlines()
    actual_text = _json_dumps(actual).splitlines()
    diff = "\n".join(
        difflib.unified_diff(expected_text, actual_text, fromfile=str(path), tofile="current coverage", lineterm="")
    )
    return [
        "SDK coverage snapshot drift detected. Run "
        "`python scripts/gen_sdk_coverage.py --update-snapshot` after "
        "reviewing any intentional coverage change.\n"
        f"{diff}"
    ]


def run_gate(url_override: str | None = None) -> list[str]:
    failures = []
    failures.extend(check_keys_are_unique())
    failures.extend(check_partial_notes())
    failures.extend(check_entrypoints_resolve())
    canonical_keys, source_label = resolve_canonical_keys(url_override)
    failures.extend(check_keys_are_canonical(canonical_keys))
    failures.extend(check_snapshot_current())
    if not failures:
        print(f"Validated {len(COVERAGE)} capability keys against {source_label} ({len(canonical_keys)} known keys).")
    return failures


def refresh_key_list_fixture(url: str = DEFAULT_KEY_LIST_URL, path: Path = KEY_LIST_FIXTURE_PATH) -> None:
    with urllib.request.urlopen(url, timeout=15.0) as response:  # noqa: S310 -- fixed https URL, not user input
        payload = json.loads(response.read().decode("utf-8"))
    capabilities = payload.get("capabilities")
    if not isinstance(capabilities, list):
        raise ValueError(f"{url}: expected an object with a 'capabilities' array.")

    fixture = {
        "_comment": (
            "PINNED, POINT-IN-TIME FIXTURE. This is the offline fallback key "
            "list used when HONUA_CAPABILITY_KEY_LIST_URL is unset (local "
            "dev / no network). It is a trimmed copy "
            "(key/category/edition/displayName only -- descriptions "
            "dropped) of honua-io/honua-server's published "
            "capability-keys.v1.json. honua-sdk-python does not own this "
            "vocabulary -- consume, never redefine it. CI always validates "
            "against the live URL (see .github/workflows/ci.yml); this "
            "fixture only backstops local/offline runs of "
            "scripts/gen_sdk_coverage.py. Refresh with "
            "`python scripts/gen_sdk_coverage.py --refresh-key-list-fixture` "
            "whenever honua-server's vocabulary changes."
        ),
        "source": url,
        "schemaVersion": payload.get("schemaVersion"),
        "capabilities": [
            {
                "key": item.get("key"),
                "category": item.get("category"),
                "edition": item.get("edition"),
                "displayName": item.get("displayName"),
            }
            for item in capabilities
            if isinstance(item, dict)
        ],
    }
    path.write_text(json.dumps(fixture, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--update-snapshot",
        action="store_true",
        help="Rewrite compatibility/sdk-coverage.v1.json from the current COVERAGE inventory.",
    )
    parser.add_argument(
        "--refresh-key-list-fixture",
        action="store_true",
        help="Re-fetch the live key list and rewrite the pinned offline fixture.",
    )
    parser.add_argument(
        "--key-list-url",
        default=None,
        help=f"Override the canonical key list URL for this run (defaults to ${KEY_LIST_URL_ENV_VAR} or the fixture).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.refresh_key_list_fixture:
        refresh_key_list_fixture()
        print(f"Refreshed {KEY_LIST_FIXTURE_PATH.relative_to(ROOT)}")
        return 0
    if args.update_snapshot:
        update_snapshot()
        print(f"Updated {SNAPSHOT_PATH.relative_to(ROOT)}")
        return 0

    failures = run_gate(args.key_list_url)
    if failures:
        for failure in failures:
            print(failure, file=sys.stderr)
        return 1
    print("SDK coverage gate passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
