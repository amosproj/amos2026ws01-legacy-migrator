"""Acceptance criterion 4: errors during loading are reported clearly."""

import os
import shlex
import subprocess
import sys

import pytest
import yaml

from migration_assistant.adapters.outbound.git import local_git
from migration_assistant.adapters.outbound.git.local_git import LocalGitAdapter
from migration_assistant.adapters.outbound.git.source_loader import load_sources
from migration_assistant.bootstrap import cli
from migration_assistant.domain.checkout import (
    CheckoutError,
    CheckoutTimeoutError,
    ComponentNotInStageError,
    SourceNotFoundError,
    UnknownStageError,
)
from migration_assistant.domain.sources import SourceLoadError

pytestmark = pytest.mark.usefixtures("pipeline_cli")


def test_unknown_stage(reference):
    with pytest.raises(UnknownStageError, match="Unknown stage 'step-99'"):
        LocalGitAdapter().checkout(reference.config(stage="step-99"))


def test_component_not_in_stage(reference):
    with pytest.raises(
        ComponentNotInStageError, match="'catalog-service' is not in stage 'step-00'"
    ):
        LocalGitAdapter().checkout(reference.config(components=["catalog-service"]))


def test_source_not_found(reference, tmp_path):
    with pytest.raises(SourceNotFoundError, match="Source not found"):
        LocalGitAdapter().checkout(reference.config(source=str(tmp_path / "missing")))


@pytest.mark.parametrize(
    "source",
    [
        "http://github.com/x/y",
        "ssh://git@github.com/x/y",
        "ssh://git@other.example/legacy-modernization-example/legacy-example-stages",
        "ssh://user@github.com/legacy-modernization-example/legacy-example-stages",
        "file:///tmp/x",
        "ext::sh -c id",
        "https://user:secret@github.com/x/y",
    ],
)
def test_unsupported_source_urls_are_refused(reference, source):
    with pytest.raises((SourceNotFoundError,)):
        LocalGitAdapter().checkout(reference.config(source=source))


@pytest.mark.parametrize(
    ("prefix", "transport"),
    [("https://", "https"), ("ssh://git@", "ssh")],
)
def test_remote_source_clone_uses_only_its_transport(reference, monkeypatch, prefix, transport):
    url = f"{prefix}github.com/legacy-modernization-example/legacy-example-stages"
    commands = []

    def fake_run(command, *args, **kwargs):
        commands.append(command)
        raise subprocess.CalledProcessError(128, command, stderr="blocked in test")

    monkeypatch.setattr(local_git, "_run_git", fake_run)

    with pytest.raises(CheckoutError, match="blocked in test"):
        LocalGitAdapter().checkout(reference.config(source=url))

    (clone,) = commands
    assert clone[0] == "git"
    assert "protocol.allow=never" in clone and f"protocol.{transport}.allow=always" in clone
    assert any(part.startswith("core.hooksPath=") for part in clone)
    assert "core.longpaths=true" in clone and "core.fsmonitor=false" in clone
    assert clone[clone.index("clone") :][:3] == ["clone", "--no-checkout", "--"]
    assert clone[clone.index("--") + 1] == url
    assert not any("file.allow" in part for part in clone)


def test_cached_ssh_component_still_requires_remote_access(reference, monkeypatch):
    config = reference.config()
    checkout = LocalGitAdapter().checkout(config)
    umbrella = checkout.members[0].local_path.parents[1]
    prefix = "ssh://git@github.com/legacy-modernization-example/"
    source = f"{prefix}legacy-example-stages"
    component = f"{prefix}legacy-example-monolith"
    subprocess.run(["git", "remote", "set-url", "origin", source], cwd=umbrella, check=True)
    real_run = local_git._run_git

    def reject_component(command, *args, **kwargs):
        if command[-3:] == ["fetch", "--tags", "origin"]:
            return subprocess.CompletedProcess(command, 0, stdout="")
        if command[-3:] == ["ls-remote", component, "HEAD"]:
            raise subprocess.CalledProcessError(128, command, stderr="Repository not found")
        assert "update" not in command
        return real_run(command, *args, **kwargs)

    monkeypatch.setattr(local_git, "_run_git", reject_component)
    with pytest.raises(CheckoutError, match=r"legacy-example-monolith.*Repository not found"):
        LocalGitAdapter().checkout(config.model_copy(update={"source": source}))


def test_workspace_from_another_source_is_not_reused(reference, monkeypatch):
    LocalGitAdapter().checkout(reference.config())  # creates the workspace from the local source
    commands = []

    def forbidden(command, *args, **kwargs):
        commands.append(command)
        raise AssertionError("no clone or fetch may happen")

    real_run = local_git._run_git

    def guarded(command, *args, **kwargs):
        if "fetch" in command or "clone" in command:
            return forbidden(command)
        return real_run(command, *args, **kwargs)

    monkeypatch.setattr(local_git, "_run_git", guarded)

    with pytest.raises(CheckoutError, match="created from a different source"):
        LocalGitAdapter().checkout(
            reference.config(
                source="https://github.com/legacy-modernization-example/legacy-example-stages"
            )
        )
    assert commands == []


@pytest.mark.skipif(os.name != "posix", reason="checks process-group cancellation")
def test_stalled_ssh_clone_is_stopped_and_can_be_retried(reference, monkeypatch, tmp_path):
    ssh_stopped = tmp_path / "ssh-stopped"
    ssh = tmp_path / "slow_ssh.py"
    ssh.write_text(
        "import signal, sys, time\n"
        "from pathlib import Path\n"
        "def stop(*args):\n"
        "    Path(sys.argv[1]).touch()\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "time.sleep(100)\n",
        encoding="utf-8",
    )
    with monkeypatch.context() as stalled:
        stalled.setenv("GIT_SSH_VARIANT", "ssh")
        stalled.setenv("GIT_SSH_COMMAND", shlex.join([sys.executable, str(ssh), str(ssh_stopped)]))
        stalled.setattr(local_git, "GIT_CHECKOUT_TIMEOUT_SECONDS", 1)
        config = reference.config(
            source="ssh://git@github.com/legacy-modernization-example/legacy-example-stages"
        )
        with pytest.raises(CheckoutTimeoutError, match="Git clone timed out after 1 seconds"):
            LocalGitAdapter().checkout(config)

    assert ssh_stopped.is_file(), "the SSH child did not receive termination"
    assert LocalGitAdapter().checkout(reference.config()).stage == "step-00"


def test_dirty_component_in_workspace_is_refused(reference):
    config = reference.config()
    result = LocalGitAdapter().checkout(config)
    changed = result.members[0].local_path / "src" / "Main.java"
    changed.write_text("class Main { /* edited */ }\n", encoding="utf-8")

    with pytest.raises(SourceLoadError, match="has local changes"):
        load_sources(config, result)


def test_cli_success_returns_zero(reference, capsys):
    code = cli.run_full_ingestion(["--config", str(reference.config_path)])

    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    assert "stage: step-00" in captured.out
    assert "files loaded: 3" in captured.out


def test_cli_error_is_a_single_line_with_exit_code_one(reference, capsys):
    code = cli.run_full_ingestion(["--config", str(reference.config_path), "--stage", "step-99"])

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert len(lines) == 1
    assert lines[0] == "ERROR: Unknown stage 'step-99': no tag 'step-99' in the source"


def test_cli_missing_config_is_a_single_error_line(tmp_path, capsys):
    code = cli.run_full_ingestion(["--config", str(tmp_path / "does-not-exist.yaml")])

    lines = capsys.readouterr().err.splitlines()
    assert code == 1
    assert len(lines) == 1 and lines[0].startswith("ERROR: Config file not found")


def test_cli_uses_local_override_file_when_present(reference, tmp_path, monkeypatch, capsys):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "reference-source.local.yaml").write_text(
        reference.config_path.read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    code = cli.run_full_ingestion([])

    out = capsys.readouterr().out
    assert code == 0
    assert "config: config/reference-source.local.yaml" in out


def test_cli_override_stage_04a(reference, capsys):
    code = cli.run_full_ingestion(["--config", str(reference.config_path), "--stage", "step-04a"])

    assert code == 0
    assert "stage: step-04a" in capsys.readouterr().out


def test_cli_output_locations_are_developer_controlled(reference, capsys, monkeypatch):
    out = reference.workspace / "out.jsonl"
    output = reference.workspace / "runs"
    real_run = subprocess.run

    def without_git_path_checks(command, *args, **kwargs):
        assert "check-ignore" not in command and "ls-files" not in command
        return real_run(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", without_git_path_checks)

    code = cli.run_full_ingestion(
        ["--config", str(reference.config_path), "--out", str(out), "--output-dir", str(output)]
    )

    assert code == 0, capsys.readouterr().err
    assert out.is_file()
    (run,) = output.iterdir()
    assert (run / "entities.jsonl").is_file()


def test_cli_writes_jsonl_with_camel_case(reference, tmp_path, capsys):
    out = tmp_path / "out" / "files.jsonl"

    code = cli.run_full_ingestion(["--config", str(reference.config_path), "--out", str(out)])

    import json

    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert code == 0
    assert [row["path"] for row in rows] == ["legacy.sql", "pom.xml", "src/Main.java"]
    assert {"repoId", "commitSha", "contentSha256", "sizeBytes", "githubUrl"} <= set(rows[0])


@pytest.mark.parametrize("selection", [None, [], ["monolith"]])
@pytest.mark.parametrize("override", [False, True])
def test_cli_component_selection(reference, tmp_path, capsys, selection, override):
    import json

    data = yaml.safe_load(reference.config_path.read_text(encoding="utf-8"))
    data["stage"] = "step-04a"
    if selection is None:
        data.pop("components")
    else:
        data["components"] = selection
    reference.config_path.write_text(yaml.safe_dump(data), encoding="utf-8")
    out = tmp_path / "sources.jsonl"
    args = ["--config", str(reference.config_path), "--out", str(out)]
    if override:
        args.extend(["--components", "catalog-service"])

    code = cli.run_full_ingestion(args)

    captured = capsys.readouterr()
    assert code == 0, captured.err
    expected = {
        "legacy-example-monolith": reference.origin.sha_step_04a,
        "legacy-example-catalog-service": reference.origin.sha_catalog_step_04a,
    }
    if override:
        expected.pop("legacy-example-monolith")
    elif selection:
        expected.pop("legacy-example-catalog-service")
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert {row["repoId"]: row["commitSha"] for row in rows} == expected
    assert all(row["stage"] == "step-04a" for row in rows)
