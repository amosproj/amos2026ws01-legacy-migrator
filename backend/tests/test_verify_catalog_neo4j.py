"""Unit tests for the disposable Neo4j Catalog verification runner."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.verify_catalog_neo4j import (
    STRIPPED_ENV_VARS,
    build_pytest_env,
    check_junit_report,
    main,
    resolve_bolt_uri,
    run_verification,
)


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
    removed: list[str] = []
    clock = iter([0.0, 0.5, 1.5, 100.0])

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-123\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, stdout="127.0.0.1:49152\n")
        if cmd[:2] == ["docker", "rm"]:
            removed.append(cmd[-1])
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
    assert removed == ["cid-123"]
    err = capsys.readouterr().err
    assert "Neo4j" in err
    assert "bolt://127.0.0.1:49152" in err


def test_skipped_test_in_junit_fails_even_if_pytest_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    removed: list[str] = []

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-skip\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, stdout="127.0.0.1:49153\n")
        if cmd[:2] == ["docker", "rm"]:
            removed.append(cmd[-1])
            return _completed(cmd)
        junit_arg = next(part for part in cmd if part.startswith("--junitxml="))
        junit_path = Path(junit_arg.split("=", 1)[1])
        junit_path.write_text(
            '<testsuites><testsuite tests="3" failures="0" errors="0" skipped="1"/></testsuites>',
            encoding="utf-8",
        )
        return _completed(cmd, returncode=0)

    exit_code = run_verification(
        run_cmd=run_cmd,
        check_connectivity=lambda _uri: None,
    )

    assert exit_code == 1
    assert removed == ["cid-skip"]
    assert "skipped" in capsys.readouterr().err.lower()


@pytest.mark.parametrize(
    ("junit_xml", "pytest_returncode"),
    [
        (None, 0),
        ('<testsuites><testsuite tests="0" failures="0" errors="0" skipped="0"/></testsuites>', 0),
        ('<testsuites><testsuite tests="3" failures="0" errors="0" skipped="0"/></testsuites>', 1),
    ],
)
def test_missing_empty_or_failing_pytest_run_fails_and_cleans_up(
    junit_xml: str | None,
    pytest_returncode: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    removed: list[str] = []

    def run_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-fail\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, stdout="127.0.0.1:49154\n")
        if cmd[:2] == ["docker", "rm"]:
            removed.append(cmd[-1])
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
    assert removed == ["cid-fail"]
    assert capsys.readouterr().err


def test_happy_path_strips_host_overrides_passes_bolt_uri_and_cleans_up(
    capsys: pytest.CaptureFixture[str],
) -> None:
    removed: list[str] = []
    captured_env: dict[str, str] = {}

    def run_cmd(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "run"]:
            return _completed(cmd, stdout="cid-ok\n")
        if cmd[:2] == ["docker", "port"]:
            return _completed(cmd, stdout="127.0.0.1:54321\n")
        if cmd[:2] == ["docker", "rm"]:
            removed.append(cmd[-1])
            return _completed(cmd)
        env = kwargs.get("env")
        assert isinstance(env, dict)
        captured_env.update(env)
        junit_arg = next(part for part in cmd if part.startswith("--junitxml="))
        Path(junit_arg.split("=", 1)[1]).write_text(
            '<testsuites><testsuite tests="3" failures="0" errors="0" skipped="0"/></testsuites>',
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
    assert removed == ["cid-ok"]
    assert captured_env["NEO4J_QUERY_TEST_URI"] == "bolt://127.0.0.1:54321"
    assert captured_env["PATH"] == "/usr/bin"
    for name in STRIPPED_ENV_VARS:
        assert name not in captured_env
    assert "3" in capsys.readouterr().out


def test_build_pytest_env_sets_bolt_uri_and_strips_overrides() -> None:
    env = build_pytest_env(
        {"PATH": "/bin", "REFERENCE_SOURCE": "/tmp/ref", "LLM_BASE_URL": "http://localhost:11434"},
        "bolt://127.0.0.1:17687",
    )

    assert env == {"PATH": "/bin", "NEO4J_QUERY_TEST_URI": "bolt://127.0.0.1:17687"}


@pytest.mark.parametrize(
    ("port_output", "expected_uri"),
    [
        ("127.0.0.1:49152\n", "bolt://127.0.0.1:49152"),
        ("[::1]:54321\n127.0.0.1:54321\n", "bolt://127.0.0.1:54321"),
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
    ok_path.write_text(
        '<testsuite tests="3" failures="0" errors="0" skipped="0"/>', encoding="utf-8"
    )
    assert check_junit_report(ok_path) == (3, None)

    bad_path = tmp_path / "bad.xml"
    bad_path.write_text(
        '<testsuite tests="3" failures="1" errors="0" skipped="0"/>', encoding="utf-8"
    )
    count, err = check_junit_report(bad_path)
    assert count == 3
    assert err is not None and "failure" in err.lower()
