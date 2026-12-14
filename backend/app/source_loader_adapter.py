"""Read source files from an offline ingestion export."""

from collections.abc import Iterable
from pathlib import Path
from typing import Self

from pydantic import ValidationError

from shared_contracts.source_file import SourceFile
from shared_contracts.source_span import SourceSpan

from .source_fragments import FragmentPosition, SourceFragmentError, pinned_source_url


class LoaderFragmentFetcher:
    """Look up files by stage, repository and path and check the pinned commit."""

    def __init__(self, files: Iterable[SourceFile]) -> None:
        self._files: dict[tuple[str, str, str], SourceFile] = {}
        self._revisions: dict[tuple[str, str], str] = {}
        self._public_urls: dict[tuple[str, str, str], set[str]] = {}
        for file in files:
            key = (file.stage, file.repo_id, file.path)
            if key in self._files:
                raise ValueError(
                    f"duplicate source file in {file.stage}: {file.repo_id}/{file.path}"
                )
            revision = self._revisions.setdefault((file.stage, file.repo_id), file.commit_sha)
            if revision != file.commit_sha:
                raise ValueError(f"multiple revisions for {file.repo_id} in {file.stage}")
            self._files[key] = file
            pinned_file = (file.repo_id, file.commit_sha, file.path)
            self._public_urls.setdefault(pinned_file, set()).add(file.public_url.rstrip("/"))
        if not self._files:
            raise ValueError("source export contains no files")

    @classmethod
    def from_export(cls, path: Path) -> Self:
        with path.open(encoding="utf-8") as source:
            files = []
            for line_number, line in enumerate(source, start=1):
                try:
                    files.append(SourceFile.model_validate_json(line))
                except ValidationError as exc:
                    raise ValueError(f"invalid source record at {path}:{line_number}") from exc
        return cls(files)

    def revisions_for_stage(self, stage: str) -> dict[str, str]:
        """Return the pinned revisions represented in the requested stage."""
        return {
            repo_id: commit
            for (file_stage, repo_id), commit in self._revisions.items()
            if file_stage == stage
        }

    def fetch(self, position: FragmentPosition) -> SourceFile:
        file = self._files.get((position.stage, position.repo_id, position.path))
        if file is None:
            raise SourceFragmentError(
                "path_not_loaded",
                f"file '{position.path}' was not loaded for "
                f"'{position.repo_id}' (stage {position.stage})",
            )
        if file.commit_sha != position.commit_sha:
            raise SourceFragmentError(
                "commit_sha_mismatch",
                f"file '{position.path}' is pinned at commit {file.commit_sha}, "
                f"but the position references {position.commit_sha}",
            )
        return file

    def source_url(self, span: SourceSpan) -> str | None:
        """Resolve a known pinned file's link using export metadata across stages."""
        urls = self._public_urls.get((span.repo_id, span.commit_sha, span.path))
        if urls and len(urls) == 1:
            (public_url,) = urls
            if public_url:
                return pinned_source_url(span, public_url)
        return None
