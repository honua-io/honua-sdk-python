"""Every live job starts one seeded server from one pin."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
PIN = ROOT / "conformance" / "server-pin.json"
START_SERVER = ROOT / "conformance" / "start-server.sh"
LIVE_WORKFLOWS = ("conformance.yml", "honua-gp-eval.yml", "staging-integration.yml")
SERVER_DIGEST = re.compile(r"honua-server(?::[\w.-]+)?@(sha256:[0-9a-f]{64})")
SUITE_ACTION = re.compile(r"honua-io/honua-server/\.github/actions/(sdk-conformance(?:/[\w-]+)?)@(\S+)")
SCENARIOS = "conformance-scenarios.yml"


def _pin() -> dict[str, str]:
    return json.loads(PIN.read_text(encoding="utf-8"))


def _workflow(name: str) -> dict[Any, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _live_sources() -> list[Path]:
    folders = (WORKFLOWS, ROOT / "conformance", ROOT / "tests" / "conformance", ROOT / "tests" / "grpc", ROOT / "scripts")
    return [
        path for folder in folders for path in sorted(folder.rglob("*"))
        if path.suffix in {".yml", ".sh", ".py", ".json", ".md"} and path != PIN
    ]


def test_the_pin_file_alone_names_a_server_digest() -> None:
    pin = _pin()
    assert SERVER_DIGEST.search(pin["serverImage"])
    assert re.fullmatch(r"[0-9a-f]{40}", pin["seedRevision"])
    named = {
        str(path.relative_to(ROOT)): match.group(1)
        for path in _live_sources() if (match := SERVER_DIGEST.search(path.read_text(encoding="utf-8")))
    }
    assert named == {}


def test_scenario_actions_run_the_pinned_suite_commit() -> None:
    pinned = {path.name: SUITE_ACTION.findall(path.read_text(encoding="utf-8")) for path in WORKFLOWS.glob("*.yml")}
    actions = {
        "ci.yml": ["sdk-conformance/nightly-gate"], SCENARIOS: ["sdk-conformance", "sdk-conformance/verify"]
    }
    assert {name: uses for name, uses in pinned.items() if uses} == {
        name: [(action, _pin()["suiteCommit"]) for action in used] for name, used in actions.items()
    }


@pytest.mark.parametrize(
    ("name", "event", "tier"), [("conformance-nightly.yml", "schedule", "nightly"), ("conformance-candidate.yml", "workflow_dispatch", "candidate")]
)
def test_the_later_tiers_run_the_same_scenario_job(name: str, event: str, tier: str) -> None:
    workflow = _workflow(name)
    assert event in workflow[True]
    job = workflow["jobs"]["scenarios"]
    assert (job["uses"], job["with"]["tier"]) == (f"./.github/workflows/{SCENARIOS}", tier)


def test_a_candidate_names_its_server_image_and_its_published_wheels() -> None:
    inputs = _workflow("conformance-candidate.yml")[True]["workflow_dispatch"]["inputs"]
    assert {name for name, value in inputs.items() if value["required"]} == {
        "server_image", "sdk_package_version", "sdk_package_digest", "gp_package_version", "gp_package_digest"
    }
    passed = _workflow("conformance-candidate.yml")["jobs"]["scenarios"]["with"]
    assert passed.keys() - {"tier"} == {
        "server-image", "sdk-package-version", "sdk-package-digest", "gp-package-version", "gp-package-digest"
    }


def test_a_pull_request_reads_the_result_of_the_nightly_workflow() -> None:
    (step,) = _workflow("ci.yml")["jobs"]["nightly"]["steps"]
    assert (WORKFLOWS / step["with"]["workflow"]).is_file()


@pytest.mark.parametrize("package", ["SDK", "GP"])
@pytest.mark.parametrize(
    ("version", "digest"),
    [("", "sha256:" + "0" * 64), ("0.6.1 --index-url=x", "sha256:" + "0" * 64), ("0.6.1", ""), ("0.6.1", "sha256:0")],
)
def test_a_published_wheel_needs_an_exact_version_and_digest(tmp_path: Path, package: str, version: str, digest: str) -> None:
    bash = shutil.which("bash")
    assert bash is not None
    exact = {f"{name}_PACKAGE_{part}": value for name in ("SDK", "GP") for part, value in (("VERSION", "0.6.1"), ("DIGEST", "sha256:" + "0" * 64))}
    refused = {f"{package}_PACKAGE_VERSION": version, f"{package}_PACKAGE_DIGEST": digest}
    result = subprocess.run(  # noqa: S603 -- maintained script that stops before it installs anything
        [bash, str(ROOT / "conformance" / "install-published-wheel.sh"), str(tmp_path / "environment")],
        env={**os.environ, **exact, **refused}, capture_output=True, text=True, check=False)
    assert result.returncode == 1
    assert "::error::" in result.stdout and f"{package}_PACKAGE_" in result.stdout
    assert not (tmp_path / "environment").exists()


def test_the_scenario_job_refuses_a_suite_that_runs_another_image() -> None:
    steps = _workflow(SCENARIOS)["jobs"]["scenarios"]["steps"]
    script = next(step["run"] for step in steps if step.get("name") == "Require the pinned server image")
    bash = shutil.which("bash")
    assert bash is not None
    for image, accepted in ((_pin()["serverImage"], True), ("ghcr.io/honua-io/honua-server@sha256:" + "0" * 64, False)):
        result = subprocess.run(  # noqa: S603 -- maintained workflow step
            [bash, "-ec", script], cwd=ROOT, env={**os.environ, "RUNNING_IMAGE": image}, capture_output=True, check=False)
        assert (result.returncode == 0) is accepted


@pytest.mark.parametrize("name", LIVE_WORKFLOWS)
def test_live_workflows_start_the_server_with_the_shared_script(name: str) -> None:
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    assert "conformance/start-server.sh start" in text
    assert "docker compose" not in text
    assert "docker build" not in text


_STUBS = {
    "docker": """
echo "docker $*" >> "$EVENTS"
case "$*" in
  *org.opencontainers.image.revision*) echo "$IMAGE_REVISION" ;;
  *RepoDigests*) echo "ghcr.io/honua-io/honua-server@sha256:$(printf '1%.0s' $(seq 64))" ;;
  *"config --format json"*) echo '{"services":{"seed":{}}}' ;;
  *" port honua 5001"*) echo 127.0.0.1:41000 ;;
esac
""",
    "git": """
echo "git $*" >> "$EVENTS"
case "$*" in
  *"rev-parse HEAD"*) echo "$SEED_REVISION" ;;
  *"show -s"*) echo 2026-12-22T00:00:00Z ;;
esac
""",
    "curl": """
case "$*" in
  *healthz/ready*) echo ready >> "$EVENTS"; [ "$NEVER_READY" = false ] ;;
  *) echo '{"id":"1"}' ;;
esac
""",
    "sleep": "exit 0\n",
    "python3": "exit 0\n",
}


def _start(tmp_path: Path, **settings: str) -> tuple[subprocess.CompletedProcess[str], list[str], dict[str, str]]:
    tools = tmp_path / "tools"
    tools.mkdir()
    for name, body in _STUBS.items():
        tool = tools / name
        tool.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        tool.chmod(0o755)
    state = tmp_path / "state"
    overlay = state / "honua-server" / "docker" / "client-compat" / "seed"
    fetched = tools / "git"
    fetched.write_text(
        fetched.read_text(encoding="utf-8")
        + f'case "$*" in *checkout\\ --quiet*) mkdir -p "{overlay}"; : > "{overlay}/geoservices-surfaces.sql" ;; esac\n',
        encoding="utf-8",
    )
    events = tmp_path / "events"
    revision = _pin()["seedRevision"]
    environment = {
        **{key: value for key, value in os.environ.items() if not key.startswith(("HONUA_", "GITHUB_"))},
        "PATH": str(tools) + os.pathsep + os.environ["PATH"], "EVENTS": str(events), "NEVER_READY": "false",
        "IMAGE_REVISION": revision, "SEED_REVISION": revision, "HONUA_SERVER_STATE_DIR": str(state), **settings,
    }
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(  # noqa: S603 -- maintained script with local command stubs; no services started
        [bash, str(START_SERVER), "start"], env=environment, capture_output=True, text=True, check=False)
    written = state / "server.env"
    lines = written.read_text(encoding="utf-8").splitlines() if written.exists() else []
    return result, events.read_text(encoding="utf-8").splitlines(), dict(line.split("=", 1) for line in lines)


def _position(events: list[str], text: str) -> int:
    return next(index for index, event in enumerate(events) if text in event)


_needs_posix_tools = pytest.mark.skipif(
    os.name == "nt" or shutil.which("jq") is None, reason="the script runs on Linux and macOS with jq")


@_needs_posix_tools
def test_start_server_runs_the_pin_and_seeds_a_migrated_database(tmp_path: Path) -> None:
    result, events, written = _start(tmp_path, HONUA_SERVER_IMAGE="", HONUA_SERVER_SEED_REF="")
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"docker pull --quiet {_pin()['serverImage']}" in events
    assert any(f"fetch --quiet --depth 1 --filter=blob:none --end-of-options origin {_pin()['seedRevision']}" in event for event in events)
    started, ready, seeded = (_position(events, text) for text in ("up -d --no-build honua", "ready", "run --rm --no-deps seed"))
    assert started < ready < seeded
    stopped, restarted = _position(events, "stop honua"), _position(events, "start honua")
    assert seeded < stopped < restarted
    assert "ready" in events[restarted:]
    assert written["HONUA_SERVER_IMAGE"] == _pin()["serverImage"]
    assert _pin()["serverImage"].endswith("@" + written["HONUA_SERVER_IMAGE_DIGEST"])
    assert written["HONUA_SERVER_COMMIT"] == _pin()["seedRevision"]
    assert written["HONUA_GRPC_TARGET"] == "localhost:41000"
    assert {"HONUA_BASE_URL", "HONUA_API_KEY", "HONUA_CERT_COG_ID", "HONUA_CERT_ZARR_STORE_ID"} <= written.keys()


@_needs_posix_tools
def test_start_server_never_seeds_a_server_that_is_not_ready(tmp_path: Path) -> None:
    result, events, written = _start(tmp_path, NEVER_READY="true")
    assert result.returncode != 0
    assert not any("deps seed" in event for event in events)
    assert "HONUA_BASE_URL" not in written


@_needs_posix_tools
def test_start_server_takes_the_fixtures_of_a_requested_image_from_its_own_revision(tmp_path: Path) -> None:
    revision = "b" * 40
    image = "ghcr.io/honua-io/honua-server@sha256:" + "2" * 64
    result, events, written = _start(
        tmp_path, HONUA_SERVER_IMAGE=image, IMAGE_REVISION=revision, SEED_REVISION=revision)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"docker pull --quiet {image}" in events
    assert any(event.endswith(f"origin {revision}") for event in events)
    assert written["HONUA_SERVER_COMMIT"] == revision


@_needs_posix_tools
def test_start_server_runs_the_digest_that_a_tag_names(tmp_path: Path) -> None:
    result, _, written = _start(tmp_path, HONUA_SERVER_IMAGE="ghcr.io/honua-io/honua-server:nightly-aot")
    assert result.returncode == 0, result.stdout + result.stderr
    digest = "sha256:" + "1" * 64
    assert written["HONUA_SERVER_IMAGE"] == f"ghcr.io/honua-io/honua-server@{digest}"
    assert written["HONUA_SERVER_IMAGE_DIGEST"] == digest
    override = (tmp_path / "state" / "compose.override.yml").read_text(encoding="utf-8")
    assert f"image: ghcr.io/honua-io/honua-server@{digest}" in override


@_needs_posix_tools
def test_start_server_refuses_fixtures_of_another_revision(tmp_path: Path) -> None:
    result, events, _ = _start(tmp_path, HONUA_SERVER_SEED_REF="c" * 40, SEED_REVISION="c" * 40)
    assert result.returncode != 0
    assert "does not match seed revision" in result.stderr
    assert not any(" up -d" in event for event in events)
