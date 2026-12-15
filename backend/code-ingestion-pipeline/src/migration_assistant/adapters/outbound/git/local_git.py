"""Git adapter: checks out one stage of the reference source (Issue #17).

The source is a local repository path, an HTTPS URL or an SSH URL in the
reference GitHub organisation. Git runs with hooks disabled. Checkout writes go
to the configured workspace, separate from the source repository.
"""

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlparse

from migration_assistant.domain.checkout import (
    CheckoutError,
    CheckoutResult,
    CheckoutTimeoutError,
    ComponentCheckout,
    ComponentNotInStageError,
    GitNotInstalledError,
    SourceNotFoundError,
    SubmoduleError,
    UnknownStageError,
)
from migration_assistant.domain.reference_source import ReferenceSourceConfig, is_remote_source

UMBRELLA_DIR = "legacy-example-stages"
GIT_CHECKOUT_TIMEOUT_SECONDS = 120
logger = logging.getLogger(__name__)

HTTPS_ONLY = ("-c", "protocol.allow=never", "-c", "protocol.https.allow=always")
SSH_ONLY = ("-c", "protocol.allow=never", "-c", "protocol.ssh.allow=always")
SSH_REFERENCE_PREFIX = "ssh://git@github.com/legacy-modernization-example/"
REPOSITORY_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")


class LocalGitAdapter:
    """Implements the GitRepo port using the git command line."""

    def checkout(self, config: ReferenceSourceConfig) -> CheckoutResult:
        source, url = _resolve_source(config.source)
        if shutil.which("git") is None:
            raise GitNotInstalledError("git was not found on PATH")

        workspace = config.workspace.expanduser().resolve()
        umbrella = workspace / UMBRELLA_DIR

        with tempfile.TemporaryDirectory(prefix="empty-hooks-") as hooks:
            git = _Git(hooks)
            transport = ()
            if url is not None:
                transport = SSH_ONLY if url.startswith(SSH_REFERENCE_PREFIX) else HTTPS_ONLY

            if umbrella.exists():
                _require_same_origin(git, umbrella, source, url)
                try:
                    git.run(*transport, "fetch", "--tags", "origin", cwd=umbrella)
                except CheckoutError as error:
                    raise CheckoutError(
                        f"Cannot refresh reference {url or source}: {error}"
                    ) from error
            else:
                workspace.mkdir(parents=True, exist_ok=True)
                # Do not mistake a partial clone for a reusable checkout on retry.
                with tempfile.TemporaryDirectory(prefix="clone-", dir=workspace) as staging:
                    clone = Path(staging) / UMBRELLA_DIR
                    git.run(
                        *transport,
                        "clone",
                        "--no-checkout",
                        "--",
                        url or str(source),
                        str(clone),
                        cwd=workspace,
                    )
                    clone.rename(umbrella)

            umbrella_ref = f"refs/tags/{config.stage}"
            umbrella_sha = self._resolve_stage(git, umbrella, umbrella_ref, config.stage)
            git.run("checkout", "--force", "--detach", umbrella_sha, cwd=umbrella)

            pinned = _read_stage_components(umbrella, config.stage)
            components = config.components or sorted(pinned)
            for name in components:
                if name not in pinned:
                    available = ", ".join(sorted(pinned)) or "none"
                    raise ComponentNotInStageError(
                        f"Component '{name}' is not in stage '{config.stage}' "
                        f"(available: {available})"
                    )

            members = [
                self._checkout_component(
                    git, config, source, transport, umbrella, name, pinned[name]
                )
                for name in components
            ]

        return CheckoutResult(
            stage=config.stage,
            umbrella_ref=umbrella_ref,
            umbrella_commit_sha=umbrella_sha,
            workspace=workspace,
            members=members,
        )

    def _resolve_stage(self, git: "_Git", umbrella: Path, ref: str, stage: str) -> str:
        try:
            return git.run("rev-parse", "--verify", f"{ref}^{{commit}}", cwd=umbrella)
        except CheckoutTimeoutError:
            raise
        except CheckoutError:
            raise UnknownStageError(
                f"Unknown stage '{stage}': no tag '{stage}' in the source"
            ) from None

    def _checkout_component(
        self,
        git: "_Git",
        config: ReferenceSourceConfig,
        source: Path | None,
        transport: tuple[str, ...],
        umbrella: Path,
        name: str,
        pinned: dict,
    ) -> ComponentCheckout:
        path = f"components/{name}"
        expected = str(pinned.get("sha", "")).lower()
        tag = pinned.get("tag")
        if not expected or not tag:
            raise SubmoduleError(f"stage.json has no 'tag' and 'sha' for component '{name}'")

        url_key = f"submodule.{path}.url"
        try:
            declared = git.run("config", "-f", ".gitmodules", "--get", url_key, cwd=umbrella)
        except CheckoutTimeoutError:
            raise
        except CheckoutError:
            raise SubmoduleError(f"Submodule '{path}' is not declared in .gitmodules") from None

        repo_id = declared.rstrip("/").rsplit("/", 1)[-1]
        if source is not None:
            # Submodule URLs are relative; point them at the local source copy.
            local_source = source / "components" / name
            if not local_source.exists():
                raise SubmoduleError(f"Submodule '{name}' is missing in the source: {local_source}")
            git.run("config", url_key, str(local_source), cwd=umbrella)
            access = ("-c", "protocol.file.allow=always")
        else:
            access = transport
            if transport == SSH_ONLY:
                remote = f"{SSH_REFERENCE_PREFIX}{repo_id}"
                if not REPOSITORY_NAME.fullmatch(repo_id) or declared not in (
                    f"../{repo_id}",
                    remote,
                ):
                    raise SubmoduleError(
                        f"Submodule '{name}' must use a repository in legacy-modernization-example"
                    )
                # A cached commit can satisfy 'submodule update' after access is revoked.
                git.run(*access, "ls-remote", remote, "HEAD", cwd=umbrella)
                git.run("submodule", "sync", "--", path, cwd=umbrella)
        git.run(*access, "submodule", "update", "--init", "--checkout", "--", path, cwd=umbrella)

        component_dir = umbrella / path
        if not component_dir.exists():
            raise SubmoduleError(f"Submodule '{path}' was not checked out in {umbrella}")

        actual = git.run("rev-parse", "HEAD", cwd=component_dir).lower()
        if actual != expected:
            raise SubmoduleError(
                f"Submodule '{name}' is at {actual}, but stage.json pins {expected}"
            )

        return ComponentCheckout(
            repo_id=repo_id,
            ref=f"refs/tags/{tag}",
            commit_sha=actual,
            local_path=component_dir,
            public_url=f"{config.public_url}/{repo_id}",
        )


class _Git:
    """Runs git with hooks disabled."""

    def __init__(self, hooks_dir: str) -> None:
        self._hooks_dir = hooks_dir

    def run(self, *args: str, cwd: Path) -> str:
        command = [
            "git",
            "-c",
            f"core.hooksPath={self._hooks_dir}",
            "-c",
            "core.longpaths=true",
            "-c",
            "core.fsmonitor=false",
            *args,
        ]
        command_index = 0
        while args[command_index] == "-c":
            command_index += 2
        operation = args[command_index]
        if operation == "submodule":
            operation = f"submodule {args[command_index + 1]}"
        started = time.monotonic()
        try:
            completed = _run_git(command, cwd=cwd)
        except FileNotFoundError:
            raise GitNotInstalledError("git was not found on PATH") from None
        except subprocess.TimeoutExpired as error:
            raise CheckoutTimeoutError(
                f"Git {operation} timed out after {error.timeout:g} seconds."
            ) from None
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or error.stdout or "").strip()
            raise CheckoutError(f"git {' '.join(args)} failed: {detail}") from error
        finally:
            logger.debug("checkout git %s took %.2fs", operation, time.monotonic() - started)
        return completed.stdout.strip()


def _run_git(command: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    grouped = os.name == "posix"
    with subprocess.Popen(
        command,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        start_new_session=grouped,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=GIT_CHECKOUT_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            if grouped:
                # Git can have submodule and SSH children holding the pipes open.
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
            raise
        result = subprocess.CompletedProcess(command, process.wait(), stdout, stderr)
        result.check_returncode()
        return result


def _resolve_source(value: str) -> tuple[Path | None, str | None]:
    """Return the local path or the validated remote URL."""
    if is_remote_source(value):
        url = value.rstrip("/")
        if url.startswith(SSH_REFERENCE_PREFIX) and REPOSITORY_NAME.fullmatch(
            url.removeprefix(SSH_REFERENCE_PREFIX)
        ):
            return None, url
        parsed = urlparse(url)
        if (
            parsed.scheme == "https"
            and parsed.hostname
            and not (parsed.username or parsed.password)
        ):
            return None, url
        raise SourceNotFoundError(
            "Use a local path, an HTTPS URL without credentials, or an SSH URL in "
            "github.com/legacy-modernization-example"
        )
    source = Path(value).resolve()
    if not source.is_dir():
        raise SourceNotFoundError(f"Source not found: {source}")
    if not (source / ".git").exists():
        raise SourceNotFoundError(f"Source is not a Git repository: {source}")
    return source, None


def _require_same_origin(git: "_Git", umbrella: Path, source: Path | None, url: str | None) -> None:
    """The workspace copy must come from the configured source; never mix sources."""
    origin = git.run("remote", "get-url", "origin", cwd=umbrella)
    if url is not None:
        same = origin.rstrip("/") == url
    else:
        same = not is_remote_source(origin) and Path(origin).resolve() == source
    if not same:
        raise CheckoutError(
            f"The workspace {umbrella} was created from a different source ({origin}); "
            "delete the workspace folder or choose another workspace"
        )


def _read_stage_components(umbrella: Path, stage: str) -> dict:
    stage_file = umbrella / "stage.json"
    try:
        data = json.loads(stage_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise UnknownStageError(f"stage.json not found at stage '{stage}'") from None
    except json.JSONDecodeError as error:
        raise UnknownStageError(
            f"stage.json at stage '{stage}' is not valid JSON: {error}"
        ) from error
    components = data.get("komponenten")
    if not isinstance(components, dict):
        raise UnknownStageError(f"stage.json at stage '{stage}' has no 'komponenten'")
    return components
