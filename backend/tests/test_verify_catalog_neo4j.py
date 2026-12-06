"""Unit tests for the disposable Neo4j Catalog verification runner."""

from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path

import pytest

from scripts.verify_catalog_neo4j import (
    REQUIRED_NEO4J_TESTS,
    STRIPPED_ENV_VARS,
    build_pytest_env,
    check_junit_report,
    main,
    remove_container,
    resolve_bolt_uri,
    run_verification,
    start_neo4j_container,
)


def _junit_xml(
    *,
    tests: int = 3,
    failures: int = 0,
    errors: int = 0,
    skipped: int = 0,
    passed_cases: tuple[str, ...] = (
        "test_catalog_handoff_fixture_is_self_consistent",
        *REQUIRED_NEO4J_TESTS,
    ),
    wrap_testsuites: bool = True,
) -> str:
    cases = "".join(f'<testcase name="{name}"/>' for name in passed_cases)
    suite = (
        f'<testsuite tests="{tests}" failures="{failures}" errors="{errors}" '
        f'skipped="{skipped}">{cases}</testsuite>'
    )
    return f"<testsuites>{suite}</testsuites>" if wrap_testsuites else suite


def _completed(
    args: list[str], returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=args, returncode=returncode, stdout=stdout, stderr=stderr
    )


def test_main_rejects_unexpected_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["--neo4j-uri", "bolt://localhost:7687"])

    assert exit_code == 2
    assert "Usage:" in capsys.readouterr().err


def test_docker_missing_fails_without_cleanup(capsys: pytest.CaptureFixture[str]) -> None:
    removed: list[str] = []

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            raise FileNotFoundError("docker")
        if cmd[:2] == ["docker", "rm"]:
            removed.append(cmd[-1])
        return _completed(cmd)

    exit_code = run_verification(run_cmd=run_cmd)

    assert exit_code == 1
    assert removed == []
    assert "Docker" in capsys.readouterr().err


def test_docker_daemon_error_fails_without_cleanup(capsys: pytest.CaptureFixture[str]) -> None:
    removed: list[str] = []

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, returncode=125, stderr="Cannot connect to the Docker daemon")
        if cmd[:2] == ["docker", "rm"]:
            removed.append(cmd[-1])
        return _completed(cmd)

    exit_code = run_verification(run_cmd=run_cmd)

    assert exit_code == 1
    assert removed == []
    err = capsys.readouterr().err
    assert "Docker" in err
    assert "Cannot connect to the Docker daemon" in err


def test_neo4j_readiness_timeout_cleans_up_created_container(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rm_cmds: list[list[str]] = []
    clock = iter([0.0, 0.5, 1.5, 100.0])

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-123\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, stdout="127.0.0.1:49152\n")
        if cmd[:2] == ["docker", "inspect"]:
            return _completed(cmd, stdout="true\n")
        if cmd[:2] == ["docker", "logs"]:
            return _completed(cmd, stderr="neo4j still starting\n")
        if cmd[:2] == ["docker", "rm"]:
            rm_cmds.append(cmd)
            return _completed(cmd)
        raise AssertionError(f"Unexpected command: {cmd}")

    def failing_check(_uri: str) -> None:
        raise OSError("connection refused")

    exit_code = run_verification(
        run_cmd=run_cmd,
        check_connectivity=failing_check,
        timeout=2.0,
        poll_interval=0.1,
        monotonic=lambda: next(clock),
        sleep=lambda _seconds: None,
    )

    assert exit_code == 1
    assert rm_cmds == [["docker", "rm", "-f", "-v", "cid-123"]]
    err = capsys.readouterr().err
    assert "Neo4j" in err
    assert "bolt://127.0.0.1:49152" in err
    assert "neo4j still starting" in err


def test_neo4j_early_exit_short_circuits_readiness_wait_and_logs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rm_cmds: list[list[str]] = []
    sleep_calls = 0

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-crash\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, stdout="127.0.0.1:49155\n")
        if cmd[:2] == ["docker", "inspect"]:
            return _completed(cmd, stdout="false\n")
        if cmd[:2] == ["docker", "logs"]:
            return _completed(cmd, stderr="OOM killed\n")
        if cmd[:2] == ["docker", "rm"]:
            rm_cmds.append(cmd)
            return _completed(cmd)
        raise AssertionError(f"Unexpected command: {cmd}")

    def count_sleep(_seconds: float) -> None:
        nonlocal sleep_calls
        sleep_calls += 1

    exit_code = run_verification(
        run_cmd=run_cmd,
        check_connectivity=lambda _uri: (_ for _ in ()).throw(OSError("connection refused")),
        timeout=90.0,
        poll_interval=1.0,
        sleep=count_sleep,
    )

    assert exit_code == 1
    assert sleep_calls == 0
    assert rm_cmds == [["docker", "rm", "-f", "-v", "cid-crash"]]
    err = capsys.readouterr().err
    assert "exited before becoming ready" in err
    assert "OOM killed" in err


def test_resolve_bolt_uri_failure_still_removes_container_and_volumes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rm_cmds: list[list[str]] = []

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-port-fail\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, returncode=1, stderr="No public port '7687/tcp' published")
        if cmd[:2] == ["docker", "logs"]:
            return _completed(cmd, stdout="startup failure\n")
        if cmd[:2] == ["docker", "rm"]:
            rm_cmds.append(cmd)
            return _completed(cmd)
        raise AssertionError(f"Unexpected command: {cmd}")

    exit_code = run_verification(run_cmd=run_cmd, check_connectivity=lambda _uri: None)

    assert exit_code == 1
    assert rm_cmds == [["docker", "rm", "-f", "-v", "cid-port-fail"]]
    err = capsys.readouterr().err
    assert "Bolt port" in err
    assert "startup failure" in err


def test_skipped_test_in_junit_fails_even_if_pytest_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rm_cmds: list[list[str]] = []

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-skip\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, stdout="127.0.0.1:49153\n")
        if cmd[:2] == ["docker", "rm"]:
            rm_cmds.append(cmd)
            return _completed(cmd)
        junit_arg = next(part for part in cmd if part.startswith("--junitxml="))
        junit_path = Path(junit_arg.split("=", 1)[1])
        junit_path.write_text(
            _junit_xml(tests=3, skipped=1),
            encoding="utf-8",
        )
        return _completed(cmd, returncode=0)

    exit_code = run_verification(
        run_cmd=run_cmd,
        check_connectivity=lambda _uri: None,
    )

    assert exit_code == 1
    assert rm_cmds == [["docker", "rm", "-f", "-v", "cid-skip"]]
    assert "skipped" in capsys.readouterr().err.lower()


@pytest.mark.parametrize(
    ("junit_xml", "pytest_returncode"),
    [
        (None, 0),
        (_junit_xml(tests=0, passed_cases=()), 0),
        (_junit_xml(tests=3), 1),
        (
            _junit_xml(
                tests=1,
                passed_cases=("test_catalog_handoff_fixture_is_self_consistent",),
            ),
            0,
        ),
    ],
)
def test_missing_empty_deselected_or_failing_pytest_run_fails_and_cleans_up(
    junit_xml: str | None,
    pytest_returncode: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    rm_cmds: list[list[str]] = []

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-fail\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, stdout="127.0.0.1:49154\n")
        if cmd[:2] == ["docker", "rm"]:
            rm_cmds.append(cmd)
            return _completed(cmd)
        if junit_xml is not None:
            junit_arg = next(part for part in cmd if part.startswith("--junitxml="))
            Path(junit_arg.split("=", 1)[1]).write_text(junit_xml, encoding="utf-8")
        return _completed(cmd, returncode=pytest_returncode)

    exit_code = run_verification(
        run_cmd=run_cmd,
        check_connectivity=lambda _uri: None,
    )

    assert exit_code == 1
    assert rm_cmds == [["docker", "rm", "-f", "-v", "cid-fail"]]
    assert capsys.readouterr().err


def test_happy_path_strips_host_overrides_passes_bolt_uri_and_cleans_up(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rm_cmds: list[list[str]] = []
    captured_env: dict[str, str] = {}

    def run_cmd(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-ok\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, stdout="127.0.0.1:54321\n")
        if cmd[:2] == ["docker", "rm"]:
            rm_cmds.append(cmd)
            return _completed(cmd)
        env = kwargs.get("env")
        assert isinstance(env, dict)
        captured_env.update(env)
        junit_arg = next(part for part in cmd if part.startswith("--junitxml="))
        Path(junit_arg.split("=", 1)[1]).write_text(
            _junit_xml(tests=3),
            encoding="utf-8",
        )
        return _completed(cmd, returncode=0)

    base_env = {"PATH": "/usr/bin", **{name: "host-value" for name in STRIPPED_ENV_VARS}}
    exit_code = run_verification(
        base_env=base_env,
        run_cmd=run_cmd,
        check_connectivity=lambda _uri: None,
    )

    assert exit_code == 0
    assert rm_cmds == [["docker", "rm", "-f", "-v", "cid-ok"]]
    assert captured_env["NEO4J_QUERY_TEST_URI"] == "bolt://127.0.0.1:54321"
    assert captured_env["PATH"] == "/usr/bin"
    for name in STRIPPED_ENV_VARS:
        assert name not in captured_env
    assert "3" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("rm_failure", "expected_detail"),
    [
        (
            _completed(
                ["docker", "rm"], returncode=1, stderr="Cannot connect to the Docker daemon"
            ),
            "Cannot connect to the Docker daemon",
        ),
        (OSError("docker unavailable"), "docker unavailable"),
    ],
)
def test_cleanup_failure_returns_nonzero_even_when_catalog_checks_pass(
    rm_failure: subprocess.CompletedProcess[str] | OSError,
    expected_detail: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    rm_cmds: list[list[str]] = []

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-cleanup-fail\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, stdout="127.0.0.1:54323\n")
        if cmd[:2] == ["docker", "rm"]:
            rm_cmds.append(cmd)
            if isinstance(rm_failure, OSError):
                raise rm_failure
            return rm_failure
        junit_arg = next(part for part in cmd if part.startswith("--junitxml="))
        Path(junit_arg.split("=", 1)[1]).write_text(
            _junit_xml(tests=3),
            encoding="utf-8",
        )
        return _completed(cmd, returncode=0)

    exit_code = run_verification(
        run_cmd=run_cmd,
        check_connectivity=lambda _uri: None,
    )

    assert exit_code == 1
    assert rm_cmds == [["docker", "rm", "-f", "-v", "cid-cleanup-fail"]]
    captured = capsys.readouterr()
    assert "cid-cleanup-fail" in captured.err
    assert expected_detail in captured.err
    assert "Verified" not in captured.out


@pytest.mark.skipif(not hasattr(signal, "SIGTERM"), reason="SIGTERM unavailable on platform")
def test_sigterm_cleans_up_container_and_restores_handler() -> None:
    rm_cmds: list[list[str]] = []
    prior_handler = signal.getsignal(signal.SIGTERM)

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-term\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, stdout="127.0.0.1:54322\n")
        if cmd[:2] == ["docker", "rm"]:
            rm_cmds.append(cmd)
            return _completed(cmd)
        os.kill(os.getpid(), signal.SIGTERM)
        return _completed(cmd)

    with pytest.raises(SystemExit) as exc_info:
        run_verification(run_cmd=run_cmd, check_connectivity=lambda _uri: None)

    assert exc_info.value.code == 143
    assert rm_cmds == [["docker", "rm", "-f", "-v", "cid-term"]]
    assert signal.getsignal(signal.SIGTERM) is prior_handler


def test_start_neo4j_container_uses_last_non_empty_stdout_line() -> None:
    container_id = start_neo4j_container(
        "sunsettracker-test",
        run_cmd=lambda cmd, **_kwargs: _completed(
            cmd,
            stdout="Unable to find image locally\nPulled image\nabcdef123456\n\n",
        ),
    )

    assert container_id == "abcdef123456"


def test_build_pytest_env_sets_bolt_uri_and_strips_overrides() -> None:
    env = build_pytest_env(
        {
            "PATH": "/bin",
            "REFERENCE_SOURCE": "/tmp/ref",
            "NEO4J_URI": "bolt://host:7687",
            "LLM_BASE_URL": "http://localhost:11434",
            "LLM_TIMEOUT_SECONDS": "",
            "PYTEST_ADDOPTS": "-k fixture",
        },
        "bolt://127.0.0.1:17687",
    )

    assert env == {"PATH": "/bin", "NEO4J_QUERY_TEST_URI": "bolt://127.0.0.1:17687"}


def test_remove_container_reports_outcome_without_raising(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert (
        remove_container(
            "cid-ok",
            run_cmd=lambda cmd, **_kwargs: _completed(cmd),
        )
        is True
    )
    assert capsys.readouterr().err == ""

    assert (
        remove_container(
            "cid-warn",
            run_cmd=lambda cmd, **_kwargs: _completed(
                cmd, returncode=1, stderr="no such container"
            ),
        )
        is False
    )
    assert "no such container" in capsys.readouterr().err

    def raise_os_error(_cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise OSError("docker missing")

    assert remove_container("cid-oserr", run_cmd=raise_os_error) is False
    assert "docker missing" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("port_output", "expected_uri"),
    [
        ("127.0.0.1:49152\n", "bolt://127.0.0.1:49152"),
        ("[::1]:54321\n127.0.0.1:49152\n", "bolt://127.0.0.1:49152"),
        ("0.0.0.0:49153\n", "bolt://127.0.0.1:49153"),
        ("[::1]:54321\n", "bolt://127.0.0.1:54321"),
    ],
)
def test_resolve_bolt_uri_parses_port(port_output: str, expected_uri: str) -> None:
    uri = resolve_bolt_uri(
        "cid",
        run_cmd=lambda cmd, **_kwargs: _completed(cmd, stdout=port_output),
    )

    assert uri == expected_uri


def test_resolve_bolt_uri_rejects_unparseable_output() -> None:
    with pytest.raises(RuntimeError, match="Bolt port"):
        resolve_bolt_uri("cid", run_cmd=lambda cmd, **_kwargs: _completed(cmd, stdout="invalid\n"))


def test_check_junit_report_accepts_single_testsuite_and_rejects_failures(tmp_path: Path) -> None:
    ok_path = tmp_path / "ok.xml"
    ok_path.write_text(_junit_xml(tests=3, wrap_testsuites=False), encoding="utf-8")
    assert check_junit_report(ok_path) == (3, None)

    bad_path = tmp_path / "bad.xml"
    bad_path.write_text(_junit_xml(tests=3, failures=1, wrap_testsuites=False), encoding="utf-8")
    count, err = check_junit_report(bad_path)
    assert count == 3
    assert err is not None and "failure" in err.lower()

    missing_required_path = tmp_path / "deselected.xml"
    missing_required_path.write_text(
        _junit_xml(
            tests=1,
            passed_cases=("test_catalog_handoff_fixture_is_self_consistent",),
            wrap_testsuites=False,
        ),
        encoding="utf-8",
    )
    count, err = check_junit_report(missing_required_path)
    assert count == 1
    assert err is not None
    for name in REQUIRED_NEO4J_TESTS:
        assert name in err

    malformed_path = tmp_path / "malformed.xml"
    malformed_path.write_text(
        '<testsuite tests="not-an-int" failures="0" errors="0" skipped="0"/>',
        encoding="utf-8",
    )
    count, err = check_junit_report(malformed_path)
    assert count == 0
    assert err is not None and "malformed" in err.lower()
