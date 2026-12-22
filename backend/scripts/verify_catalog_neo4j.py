"""Start a disposable Neo4j container, verify Catalog citations, and clean up.

Run from ``backend/`` with no arguments:
    uv run --locked python scripts/verify_catalog_neo4j.py
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from neo4j import GraphDatabase
from neo4j.exceptions import DriverError, Neo4jError

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_TARGET = Path("tests/integration/test_catalog_handoff_chat.py")
NEO4J_IMAGE = "neo4j:2026.10.2"
NEO4J_USER = "neo4j"
NEO4J_PASSWORD = "change-this"
NEO4J_AUTH = (NEO4J_USER, NEO4J_PASSWORD)
READY_TIMEOUT_SECONDS = 90.0
READY_POLL_SECONDS = 1.0
REQUIRED_NEO4J_TESTS = (
    "test_chat_returns_catalog_route_citations_and_passes_excerpts_to_provider",
    "test_chat_streams_commit_sha_mismatch_before_calling_model",
    "test_catalog_handoff_persists_ownership_paths_and_supports_context_association",
    "test_verifies_monolith_db2_product_access_and_catalog_postgresql_updates_in_neo4j",
)
STRIPPED_ENV_VARS = (
    "REFERENCE_SOURCE",
    "NEO4J_URI",
    "LLM_BASE_URL",
    "LLM_NAME",
    "LLM_API_KEY",
    "LLM_EXTRA_BODY",
    "LLM_TIMEOUT_SECONDS",
    "GRAPH_RUN_DIR",
    "SOURCE_LOAD_RESULT",
    "PYTEST_ADDOPTS",
)
_PORT_PATTERN = re.compile(r":(\d+)\s*$")

type CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


def start_neo4j_container(name: str, *, run_cmd: CommandRunner = subprocess.run) -> str:
    """Start a disposable Neo4j container bound to an ephemeral localhost Bolt port."""
    cmd = [
        "docker",
        "run",
        "-d",
        "--name",
        name,
        "-p",
        "127.0.0.1:0:7687",
        "--tmpfs",
        "/data",
        "-e",
        f"NEO4J_AUTH={NEO4J_USER}/{NEO4J_PASSWORD}",
        NEO4J_IMAGE,
    ]
    try:
        result = run_cmd(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise RuntimeError(
            "Docker executable not found. Install and start Docker to run Catalog Neo4j "
            "verification."
        ) from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
        raise RuntimeError(
            f"Docker failed to start disposable Neo4j ({NEO4J_IMAGE}): {detail}. "
            "Ensure the Docker daemon is running."
        )
    stdout_lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    container_id = stdout_lines[-1] if stdout_lines else ""
    if not container_id:
        raise RuntimeError("Docker started Neo4j without returning a container ID.")
    return container_id


def resolve_bolt_uri(container_id: str, *, run_cmd: CommandRunner = subprocess.run) -> str:
    """Inspect the host Bolt port published for the disposable Neo4j container."""
    result = run_cmd(
        ["docker", "port", container_id, "7687/tcp"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit code {result.returncode}"
        raise RuntimeError(f"Could not read Neo4j Bolt port for {container_id}: {detail}")
    fallback_port: str | None = None
    for raw_line in result.stdout.splitlines():
        line = raw_line.strip()
        match = _PORT_PATTERN.search(line)
        if not match:
            continue
        if line.startswith(("127.0.0.1:", "0.0.0.0:")):
            return f"bolt://127.0.0.1:{match.group(1)}"
        if fallback_port is None:
            fallback_port = match.group(1)
    if fallback_port is not None:
        return f"bolt://127.0.0.1:{fallback_port}"
    raise RuntimeError(
        f"Could not parse published Neo4j Bolt port from `docker port` output: {result.stdout!r}"
    )


def _default_connectivity_check(bolt_uri: str) -> None:
    with (
        GraphDatabase.driver(bolt_uri, auth=NEO4J_AUTH, connection_timeout=5.0) as driver,
        driver.session(database="neo4j") as session,
    ):
        session.run("RETURN 1").consume()


def _is_container_running(container_id: str, *, run_cmd: CommandRunner = subprocess.run) -> bool:
    try:
        result = run_cmd(
            ["docker", "inspect", "-f", "{{.State.Running}}", container_id],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return True
    return not (result.returncode == 0 and result.stdout.strip().lower() == "false")


def _read_container_logs(container_id: str, *, run_cmd: CommandRunner = subprocess.run) -> str:
    try:
        result = run_cmd(
            ["docker", "logs", "--tail", "30", container_id],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    if result.returncode != 0:
        return ""
    return "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())


def wait_for_neo4j(
    bolt_uri: str,
    *,
    timeout: float = READY_TIMEOUT_SECONDS,
    poll_interval: float = READY_POLL_SECONDS,
    check_connectivity: Callable[[str], None] = _default_connectivity_check,
    is_container_running: Callable[[], bool] | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Poll Neo4j database readiness until it answers queries or the timeout expires."""
    deadline = monotonic() + timeout
    last_error: Exception | None = None
    while True:
        try:
            check_connectivity(bolt_uri)
            return
        except (Neo4jError, DriverError, OSError) as exc:
            last_error = exc
            if is_container_running is not None and not is_container_running():
                raise RuntimeError(
                    f"Neo4j container exited before becoming ready at {bolt_uri}: {last_error}"
                ) from exc
            if monotonic() >= deadline:
                raise RuntimeError(
                    f"Neo4j did not become ready at {bolt_uri} within {timeout:.0f}s: {last_error}"
                ) from exc
            sleep(poll_interval)


def remove_container(container_id: str, *, run_cmd: CommandRunner = subprocess.run) -> bool:
    """Remove only the disposable container and its anonymous volumes.

    Returns ``True`` when removal succeeds, or logs an error to stderr and
    returns ``False`` without raising so cleanup never masks an active failure.
    """
    try:
        result = run_cmd(
            ["docker", "rm", "-f", "-v", container_id],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        print(
            f"Error: failed to remove disposable Neo4j container {container_id}: {exc}",
            file=sys.stderr,
        )
        return False
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.returncode}"
        print(
            f"Error: failed to remove disposable Neo4j container {container_id}: {detail}",
            file=sys.stderr,
        )
        return False
    return True


def build_pytest_env(base_env: Mapping[str, str], bolt_uri: str) -> dict[str, str]:
    """Build an isolated pytest environment without host reference or LLM overrides."""
    env = {key: value for key, value in base_env.items() if key not in STRIPPED_ENV_VARS}
    env["NEO4J_QUERY_TEST_URI"] = bolt_uri
    return env


def check_junit_report(junit_path: Path) -> tuple[int, str | None]:
    """Verify required Catalog Neo4j tests ran and passed with zero skips or failures."""
    if not junit_path.is_file():
        return 0, f"Pytest did not produce a JUnit report at {junit_path}."
    try:
        root = ET.parse(junit_path).getroot()
    except (ET.ParseError, OSError) as exc:
        return 0, f"Could not read pytest JUnit report {junit_path}: {exc}"

    suites = [root] if root.tag == "testsuite" else root.findall("testsuite") or [root]

    try:
        tests = sum(int(suite.attrib.get("tests", 0)) for suite in suites)
        failures = sum(int(suite.attrib.get("failures", 0)) for suite in suites)
        errors = sum(int(suite.attrib.get("errors", 0)) for suite in suites)
        skipped = sum(int(suite.attrib.get("skipped", 0)) for suite in suites)
    except ValueError as exc:
        return 0, f"Malformed numeric attribute in pytest JUnit report {junit_path}: {exc}"

    if tests <= 0:
        return tests, "Expected Catalog Neo4j integration tests to run, but 0 tests executed."
    if skipped > 0:
        return tests, f"{skipped} required Catalog Neo4j test(s) were skipped."
    if failures > 0 or errors > 0:
        return tests, f"Catalog Neo4j verification failed ({failures} failures, {errors} errors)."

    passed_names = {
        name
        for suite in suites
        for testcase in suite.findall("testcase")
        if (name := testcase.attrib.get("name"))
        and testcase.find("skipped") is None
        and testcase.find("failure") is None
        and testcase.find("error") is None
    }
    missing = [name for name in REQUIRED_NEO4J_TESTS if name not in passed_names]
    if missing:
        return (
            tests,
            f"Required Catalog Neo4j test(s) did not pass: {', '.join(missing)}.",
        )
    return tests, None


def run_verification(
    *,
    base_env: Mapping[str, str] | None = None,
    run_cmd: CommandRunner = subprocess.run,
    check_connectivity: Callable[[str], None] = _default_connectivity_check,
    timeout: float = READY_TIMEOUT_SECONDS,
    poll_interval: float = READY_POLL_SECONDS,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Provision Neo4j, execute Catalog handoff chat checks, and remove the container."""
    container_name = f"sunsettracker-catalog-verify-{uuid4().hex[:12]}"
    try:
        container_id = start_neo4j_container(container_name, run_cmd=run_cmd)
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    previous_sigterm: Any = None
    install_sigterm = hasattr(signal, "SIGTERM") and (
        threading.current_thread() is threading.main_thread()
    )
    if install_sigterm:

        def _handle_sigterm(_signum: int, _frame: Any) -> None:
            raise SystemExit(143)

        previous_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)

    exit_code = 1
    verified_count: int | None = None
    cleanup_ok = False
    try:
        try:
            bolt_uri = resolve_bolt_uri(container_id, run_cmd=run_cmd)
            wait_for_neo4j(
                bolt_uri,
                timeout=timeout,
                poll_interval=poll_interval,
                check_connectivity=check_connectivity,
                is_container_running=lambda: _is_container_running(container_id, run_cmd=run_cmd),
                monotonic=monotonic,
                sleep=sleep,
            )
        except RuntimeError as exc:
            logs = _read_container_logs(container_id, run_cmd=run_cmd)
            print(f"Error: {exc}", file=sys.stderr)
            if logs:
                print(f"Neo4j container logs:\n{logs}", file=sys.stderr)
        else:
            env = build_pytest_env(os.environ if base_env is None else base_env, bolt_uri)
            with tempfile.TemporaryDirectory(prefix="catalog-neo4j-verify-") as temp_dir:
                junit_path = Path(temp_dir) / "junit.xml"
                pytest_cmd: list[str] = [
                    sys.executable,
                    "-m",
                    "pytest",
                    str(TEST_TARGET),
                    "-ra",
                    f"--junitxml={junit_path}",
                ]
                kwargs: dict[str, Any] = {"cwd": BACKEND_DIR, "env": env, "check": False}
                result = run_cmd(pytest_cmd, **kwargs)
                test_count, report_error = check_junit_report(junit_path)
                if result.returncode != 0 or report_error is not None:
                    detail = report_error or f"pytest exited with code {result.returncode}"
                    print(f"Error: {detail}", file=sys.stderr)
                else:
                    verified_count = test_count
                    exit_code = 0
    finally:
        try:
            cleanup_ok = remove_container(container_id, run_cmd=run_cmd)
        finally:
            if install_sigterm:
                signal.signal(signal.SIGTERM, previous_sigterm)

    if not cleanup_ok:
        return 1
    if exit_code == 0 and verified_count is not None:
        print(f"Verified {verified_count} Catalog Neo4j integration tests with 0 skips.")
    return exit_code


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args:
        print(
            "Usage: uv run --locked python scripts/verify_catalog_neo4j.py (takes no arguments)",
            file=sys.stderr,
        )
        return 2
    return run_verification()


if __name__ == "__main__":
    raise SystemExit(main())
