"""Isolated Git snapshots for validated experiment candidates."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from collections.abc import Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, cast

from evoagent.core.mutation import (
    MutationPathError,
    is_mutation_path_allowed,
    validate_candidate_changes,
    validate_candidate_file_paths,
    validate_mutation_allowlist,
)

_IDENTIFIER: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_ZERO_SHA1: Final[str] = "0" * 40
_MAX_DIAGNOSTIC_STDERR: Final[int] = 80
_MAX_WORKER_DIAGNOSTIC_LENGTH: Final[int] = 500
_SNAPSHOT_STATES: Final[tuple[str, ...]] = ("not_started", "succeeded", "failed", "unknown")

SnapshotState = Literal["not_started", "succeeded", "failed", "unknown"]


class CandidateSnapshotError(RuntimeError):
    """A candidate Git snapshot could not be safely created or verified."""

    def __init__(
        self,
        message: str,
        *,
        operation: str = "snapshot",
        error_category: str = "snapshot_invariant",
        exit_code: int | None = None,
        stderr: bytes | str | None = None,
        completed_stage: str | None = None,
        failed_stage: str | None = None,
        pending_stage: str | None = None,
        git_commit_state: SnapshotState = "unknown",
        candidate_ref_state: SnapshotState = "unknown",
        sqlite_snapshot_state: SnapshotState = "unknown",
    ) -> None:
        super().__init__(message)
        self.operation = _safe_git_operation(operation)
        self.error_category = _safe_error_category(error_category)
        self.exit_code = (
            exit_code
            if type(exit_code) is int and -999_999 <= exit_code <= 999_999
            else None
        )
        self.stderr = _safe_git_stderr(stderr) if stderr else None
        self.completed_stage = _safe_git_stage(completed_stage)
        self.failed_stage = _safe_git_stage(failed_stage)
        self.pending_stage = _safe_git_stage(pending_stage)
        self.git_commit_state = _safe_snapshot_state(git_commit_state)
        self.candidate_ref_state = _safe_snapshot_state(candidate_ref_state)
        self.sqlite_snapshot_state = _safe_snapshot_state(sqlite_snapshot_state)

    @property
    def diagnostic_record(self) -> str:
        """A bounded, secret-free record suitable for existing Worker error fields."""
        return serialize_bounded_diagnostic(
            {
                "kind": "candidate_snapshot_error",
                "operation": self.operation,
                "error_category": self.error_category,
                "exit_code": self.exit_code,
                "completed_stage": self.completed_stage,
                "failed_stage": self.failed_stage,
                "pending_stage": self.pending_stage,
                "git_commit_state": self.git_commit_state,
                "candidate_ref_state": self.candidate_ref_state,
                "sqlite_snapshot_state": self.sqlite_snapshot_state,
                "stderr": self.stderr,
            }
        )

    @property
    def safe_status_reason(self) -> str:
        """Return the non-sensitive summary exposed by experiment status APIs."""
        return (
            "candidate snapshot failed "
            f"(operation={self.operation}, category={self.error_category})"
        )


@dataclass(frozen=True, slots=True)
class CandidateGitSnapshot:
    commit: str
    parent_commit: str | None
    tree_id: str
    diff_digest: str
    changed_paths: tuple[str, ...]
    diff: bytes


@dataclass(slots=True)
class _SnapshotProgress:
    operation: str = "snapshot"
    completed_stage: str | None = None
    failed_stage: str | None = None
    pending_stage: str | None = None
    git_commit_state: SnapshotState = "not_started"
    candidate_ref_state: SnapshotState = "not_started"
    sqlite_snapshot_state: SnapshotState = "not_started"

    def begin(self, stage: str, *, operation: str = "snapshot") -> None:
        self.operation = operation
        self.pending_stage = stage
        self.failed_stage = None

    def complete(self, stage: str) -> None:
        self.completed_stage = stage
        self.failed_stage = None
        self.pending_stage = None

    def fail(self, stage: str, *, pending_stage: str | None = "manual_reconciliation") -> None:
        self.failed_stage = stage
        self.pending_stage = pending_stage

    def as_error(self, error: CandidateSnapshotError) -> CandidateSnapshotError:
        failed_stage = self.failed_stage or self.pending_stage or error.failed_stage
        pending_stage = self.pending_stage or error.pending_stage
        return CandidateSnapshotError(
            str(error),
            operation=(self.operation if error.operation == "snapshot" else error.operation),
            error_category=error.error_category,
            exit_code=error.exit_code,
            stderr=error.stderr,
            completed_stage=self.completed_stage or error.completed_stage,
            failed_stage=failed_stage,
            pending_stage=pending_stage,
            git_commit_state=self.git_commit_state,
            candidate_ref_state=self.candidate_ref_state,
            sqlite_snapshot_state=self.sqlite_snapshot_state,
        )


def serialize_bounded_diagnostic(
    fields: dict[str, object],
    *,
    max_chars: int = _MAX_WORKER_DIAGNOSTIC_LENGTH,
) -> str:
    """Serialize a bounded diagnostic without ever returning partial JSON."""
    if max_chars < 2:
        raise ValueError("diagnostic limit must allow a complete JSON object")
    bounded = _limit_diagnostic_fields(fields)
    record = _serialize_diagnostic_fields(bounded)
    if len(record) <= max_chars:
        return record

    stderr = bounded.get("stderr")
    if isinstance(stderr, str):
        low, high = 0, len(stderr)
        best: str | None = None
        while low <= high:
            middle = (low + high) // 2
            candidate = dict(bounded)
            candidate["stderr"] = stderr[:middle] or None
            serialized = _serialize_diagnostic_fields(candidate)
            if len(serialized) <= max_chars:
                best = serialized
                low = middle + 1
            else:
                high = middle - 1
        if best is not None:
            return best

    fallback = _minimal_diagnostic_fields(bounded)
    record = _serialize_diagnostic_fields(fallback)
    if len(record) <= max_chars:
        return record
    for optional_field in (
        "stderr",
        "completed_stage",
        "git_commit_state",
        "candidate_ref_state",
        "sqlite_snapshot_state",
    ):
        fallback.pop(optional_field, None)
        record = _serialize_diagnostic_fields(fallback)
        if len(record) <= max_chars:
            return record

    compact = {
        "kind": "candidate_snapshot_error",
        "operation": _safe_git_operation(str(fields.get("operation", "unknown"))),
        "error_category": _safe_error_category(
            str(fields.get("error_category", "diagnostic_truncated"))
        ),
        "exit_code": fields.get("exit_code")
        if type(fields.get("exit_code")) is int
        else None,
    }
    for field in ("operation", "error_category"):
        value = compact[field]
        if isinstance(value, str):
            compact[field] = value[:8]
    record = _serialize_diagnostic_fields(compact)
    if len(record) <= max_chars:
        return record

    minimal = _serialize_diagnostic_fields({"kind": "diagnostic_truncated"})
    return minimal if len(minimal) <= max_chars else "{}"


def _limit_diagnostic_fields(fields: dict[str, object]) -> dict[str, object]:
    limits = {
        "kind": 48,
        "operation": 32,
        "error_category": 48,
        "completed_stage": 48,
        "failed_stage": 48,
        "pending_stage": 48,
        "stderr": _MAX_DIAGNOSTIC_STDERR,
    }
    bounded = dict(fields)
    for field, limit in limits.items():
        value = bounded.get(field)
        if isinstance(value, str):
            bounded[field] = (
                _safe_git_stderr(value) if field == "stderr" else value[:limit]
            )
    return bounded


def _minimal_diagnostic_fields(fields: dict[str, object]) -> dict[str, object]:
    return {
        "kind": "candidate_snapshot_error",
        "operation": str(fields.get("operation", "unknown"))[:16],
        "error_category": str(fields.get("error_category", "diagnostic_truncated"))[:24],
        "exit_code": fields.get("exit_code"),
        "completed_stage": None,
        "failed_stage": (
            fields.get("failed_stage")
            if isinstance(fields.get("failed_stage"), str)
            else None
        ),
        "pending_stage": (
            fields.get("pending_stage")
            if isinstance(fields.get("pending_stage"), str)
            else None
        ),
        "git_commit_state": _safe_snapshot_state(fields.get("git_commit_state")),
        "candidate_ref_state": _safe_snapshot_state(fields.get("candidate_ref_state")),
        "sqlite_snapshot_state": _safe_snapshot_state(fields.get("sqlite_snapshot_state")),
        "stderr": None,
    }


def _serialize_diagnostic_fields(fields: dict[str, object]) -> str:
    # Escaping non-ASCII keeps SQLite text encoding safe for any captured Git output.
    return json.dumps(fields, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def _safe_snapshot_state(value: object) -> SnapshotState:
    if isinstance(value, str) and value in _SNAPSHOT_STATES:
        return cast(SnapshotState, value)
    return "unknown"


def _safe_git_stage(stage: str | None) -> str | None:
    if stage is None:
        return None
    if re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", stage):
        return stage
    return "unknown"


class CandidateGitStore:
    """Keep candidate history in an independent Git repository per experiment."""

    def __init__(self, root: str | Path, *, git_executable: str = "git") -> None:
        self.root = Path(root).expanduser()
        self.git_executable = git_executable
        self._hooks_directory = tempfile.TemporaryDirectory(prefix="evoagent-hooks-")
        self._hooks_path = Path(self._hooks_directory.name).resolve(strict=True)
        self._audited_repositories: set[Path] = set()
        self._active_progress: ContextVar[_SnapshotProgress | None] = ContextVar(
            f"candidate_git_progress_{id(self)}", default=None
        )

    def _run_with_progress(
        self,
        initial_stage: str,
        operation: Callable[[], CandidateGitSnapshot],
        *,
        sqlite_snapshot_state: SnapshotState = "not_started",
    ) -> CandidateGitSnapshot:
        progress = _SnapshotProgress(
            operation="filesystem",
            pending_stage=initial_stage,
            sqlite_snapshot_state=sqlite_snapshot_state,
        )
        token: Token[_SnapshotProgress | None] = self._active_progress.set(progress)
        try:
            return operation()
        except CandidateSnapshotError as exc:
            if progress.failed_stage is None:
                progress.fail(progress.pending_stage or initial_stage)
            raise progress.as_error(exc) from exc
        except OSError as exc:
            stage = progress.pending_stage or initial_stage
            progress.operation = "filesystem"
            progress.fail(stage)
            error = CandidateSnapshotError(
                "candidate snapshot filesystem operation failed",
                operation="filesystem",
                error_category="filesystem_error",
            )
            raise progress.as_error(error) from exc
        except UnicodeError as exc:
            stage = progress.pending_stage or initial_stage
            progress.operation = "git-output"
            progress.fail(stage)
            error = CandidateSnapshotError(
                "candidate Git output could not be safely decoded",
                operation="git-output",
                error_category="invalid_git_output",
            )
            raise progress.as_error(error) from exc
        finally:
            self._active_progress.reset(token)

    def _current_progress(self) -> _SnapshotProgress:
        progress = self._active_progress.get()
        if progress is None:
            raise RuntimeError("candidate snapshot progress is unavailable")
        return progress

    def commit_candidate(
        self,
        experiment_id: str,
        candidate_id: str,
        parent_candidate_id: str | None,
        parent_commit: str | None,
        candidate_files: dict[str, str],
        allowlist: tuple[str, ...],
    ) -> CandidateGitSnapshot:
        """Commit or recover a candidate with structured stage tracking."""
        return self._run_with_progress(
            "candidate_snapshot_prepare",
            lambda: self._commit_candidate(
                experiment_id,
                candidate_id,
                parent_candidate_id,
                parent_commit,
                candidate_files,
                allowlist,
            ),
        )

    def _commit_candidate(
        self,
        experiment_id: str,
        candidate_id: str,
        parent_candidate_id: str | None,
        parent_commit: str | None,
        candidate_files: dict[str, str],
        allowlist: tuple[str, ...],
    ) -> CandidateGitSnapshot:
        """Commit exactly the supplied candidate files after validating Git's actual diff."""
        self._validate_id(experiment_id, "experiment_id")
        self._validate_id(candidate_id, "candidate_id")
        validate_mutation_allowlist(allowlist)
        validate_candidate_file_paths(candidate_files)
        progress = self._current_progress()
        progress.begin("repository_initialization", operation="filesystem")
        repo = self._repository_path(experiment_id)
        self._initialize(repo)
        progress.complete("repository_initialization")
        candidate_ref = self._candidate_ref(candidate_id)

        progress.begin("candidate_ref_lookup", operation="rev-parse")
        existing = self._resolve_ref(repo, candidate_ref, required=False)
        if existing is not None:
            progress.git_commit_state = "succeeded"
            progress.candidate_ref_state = "succeeded"
            progress.complete("candidate_ref_lookup")
            progress.begin("snapshot_verification", operation="verify-snapshot")
            self._verify_commit_subject(repo, existing, candidate_id)
            if parent_candidate_id is None:
                parent_files: dict[str, str] = {}
            elif parent_commit is not None:
                parent_files = self._read_tree_files(repo, parent_commit)
            else:
                raise CandidateSnapshotError(
                    "child candidate must name its immutable parent commit"
                )
            try:
                expected_changes = validate_candidate_changes(
                    parent_files, candidate_files, allowlist
                )
            except MutationPathError as exc:
                raise CandidateSnapshotError(str(exc)) from exc
            snapshot = self._read_snapshot(repo, existing, candidate_files)
            if (
                snapshot.parent_commit != parent_commit
                or snapshot.changed_paths != expected_changes
            ):
                raise CandidateSnapshotError("existing candidate snapshot has a different parent")
            self._validate_diff_paths(snapshot.changed_paths, allowlist)
            if parent_candidate_id is not None:
                expected_parent = self.resolve_candidate_commit(experiment_id, parent_candidate_id)
                if expected_parent != parent_commit:
                    raise CandidateSnapshotError(
                        "candidate parent commit does not match its parent ID"
                    )
            progress.complete("snapshot_verification")
            return snapshot

        progress.complete("candidate_ref_lookup")

        if parent_candidate_id is None:
            if parent_commit is not None:
                raise CandidateSnapshotError("root candidate cannot name a parent commit")
            if self._list_candidate_refs(repo):
                raise CandidateSnapshotError(
                    "a new root candidate cannot be added to an existing lineage"
                )
            parent_files = {}
        else:
            if parent_commit is None:
                raise CandidateSnapshotError(
                    "child candidate must name its immutable parent commit"
                )
            expected_parent = self.resolve_candidate_commit(experiment_id, parent_candidate_id)
            if expected_parent != parent_commit:
                raise CandidateSnapshotError("candidate parent commit does not match its parent ID")
            parent_files = self._read_tree_files(repo, parent_commit)

        try:
            expected_changes = validate_candidate_changes(parent_files, candidate_files, allowlist)
        except MutationPathError as exc:
            raise CandidateSnapshotError(str(exc)) from exc

        progress.begin("interrupted_commit_recovery", operation="recover-commit")
        interrupted = self._find_interrupted_candidate(
            repo,
            candidate_id,
            parent_commit,
            candidate_files,
            expected_changes,
            allowlist,
        )
        progress.complete("interrupted_commit_recovery")
        if interrupted is not None:
            progress.git_commit_state = "succeeded"
            progress.begin("candidate_ref_publication", operation="update-ref")
            self._publish_candidate_ref(repo, candidate_ref, interrupted.commit)
            progress.begin("snapshot_verification", operation="verify-snapshot")
            snapshot = self._read_snapshot(repo, interrupted.commit, candidate_files)
            progress.complete("snapshot_verification")
            return snapshot

        progress.begin("worktree_preparation", operation="checkout")
        self._prepare_worktree(repo, parent_commit, allowlist)
        progress.complete("worktree_preparation")
        progress.begin("candidate_tree_write", operation="filesystem")
        self._write_candidate_tree(repo, parent_files, candidate_files, allowlist)
        self._audit_worktree(repo, allowlist)
        progress.complete("candidate_tree_write")
        progress.begin("index_staging", operation="add")
        self._stage_paths(repo, set(parent_files) | set(candidate_files))
        progress.complete("index_staging")
        progress.begin("snapshot_verification", operation="diff-tree")
        actual_changes = self._cached_changed_paths(repo)
        if actual_changes != expected_changes:
            raise CandidateSnapshotError("Git diff does not match the validated candidate changes")
        self._validate_diff_paths(actual_changes, allowlist)

        diff = self._cached_diff(repo)
        if not diff:
            raise CandidateSnapshotError("Git produced an empty candidate diff")
        progress.complete("snapshot_verification")

        progress.begin("git_commit", operation="commit")
        result = self._git(
            repo, "commit", "--quiet", "--no-gpg-sign", "-m", f"EvoAgent candidate {candidate_id}"
        )
        del result
        progress.git_commit_state = "succeeded"
        progress.complete("git_commit")

        progress.begin("commit_id_resolution", operation="rev-parse")
        commit = self._git(repo, "rev-parse", "--verify", "HEAD").stdout.decode("ascii").strip()
        progress.complete("commit_id_resolution")

        progress.begin("snapshot_verification", operation="verify-snapshot")
        actual_parent = self._parent_commit(repo, commit)
        if actual_parent != parent_commit:
            raise CandidateSnapshotError("candidate Git commit has an unexpected parent")
        self._verify_commit_subject(repo, commit, candidate_id)
        progress.complete("snapshot_verification")

        progress.begin("candidate_ref_publication", operation="update-ref")
        self._publish_candidate_ref(repo, candidate_ref, commit)
        progress.begin("snapshot_verification", operation="verify-snapshot")
        snapshot = self._read_snapshot(repo, commit, candidate_files)
        if snapshot.changed_paths != expected_changes or snapshot.parent_commit != parent_commit:
            raise CandidateSnapshotError(
                "committed candidate snapshot failed its post-commit audit"
            )
        progress.complete("snapshot_verification")
        return snapshot

    def verify_candidate(
        self,
        experiment_id: str,
        candidate_id: str,
        parent_candidate_id: str | None,
        expected_commit: str,
        expected_parent_commit: str | None,
        expected_tree_id: str,
        expected_diff_digest: str,
        candidate_files: dict[str, str],
        allowlist: tuple[str, ...],
    ) -> CandidateGitSnapshot:
        """Verify persisted SQLite provenance against the immutable Git ref and tree."""
        return self._run_with_progress(
            "snapshot_verification",
            lambda: self._verify_candidate(
                experiment_id,
                candidate_id,
                parent_candidate_id,
                expected_commit,
                expected_parent_commit,
                expected_tree_id,
                expected_diff_digest,
                candidate_files,
                allowlist,
            ),
            sqlite_snapshot_state="succeeded",
        )

    def _verify_candidate(
        self,
        experiment_id: str,
        candidate_id: str,
        parent_candidate_id: str | None,
        expected_commit: str,
        expected_parent_commit: str | None,
        expected_tree_id: str,
        expected_diff_digest: str,
        candidate_files: dict[str, str],
        allowlist: tuple[str, ...],
    ) -> CandidateGitSnapshot:
        """Verify persisted SQLite provenance against the immutable Git ref and tree."""
        progress = self._current_progress()
        progress.begin("candidate_ref_lookup", operation="rev-parse")
        repo = self._repository_path(experiment_id)
        self._initialize(repo)
        actual_commit = self.resolve_candidate_commit(experiment_id, candidate_id)
        progress.git_commit_state = "succeeded"
        progress.candidate_ref_state = "succeeded"
        progress.complete("candidate_ref_lookup")
        progress.begin("snapshot_verification", operation="verify-snapshot")
        if actual_commit != expected_commit:
            raise CandidateSnapshotError(
                "candidate commit does not match its recorded identity",
                operation="verify-ref",
                error_category="candidate_ref_mismatch",
            )
        self._verify_commit_subject(repo, actual_commit, candidate_id)
        if parent_candidate_id is None:
            if expected_parent_commit is not None:
                raise CandidateSnapshotError("baseline candidate has an unexpected Git parent")
        elif expected_parent_commit != self.resolve_candidate_commit(
            experiment_id, parent_candidate_id
        ):
            raise CandidateSnapshotError(
                "recorded parent commit does not match its parent candidate"
            )
        snapshot = self._read_snapshot(repo, actual_commit, candidate_files)
        if (
            snapshot.parent_commit != expected_parent_commit
            or snapshot.tree_id != expected_tree_id
            or snapshot.diff_digest != expected_diff_digest
        ):
            raise CandidateSnapshotError("candidate Git snapshot provenance has changed")
        self._validate_diff_paths(snapshot.changed_paths, allowlist)
        progress.complete("snapshot_verification")
        return snapshot

    def _find_interrupted_candidate(
        self,
        repo: Path,
        candidate_id: str,
        parent_commit: str | None,
        candidate_files: dict[str, str],
        expected_changes: tuple[str, ...],
        allowlist: tuple[str, ...],
    ) -> CandidateGitSnapshot | None:
        commits = self._candidate_commits(repo, candidate_id)
        if not commits:
            return None
        if len(commits) != 1:
            raise CandidateSnapshotError(
                "multiple unpublished commits match one candidate identity",
                operation="recover-commit",
                error_category="ambiguous_candidate_commit",
            )

        commit = commits[0]
        try:
            snapshot = self._read_snapshot(repo, commit, candidate_files)
        except CandidateSnapshotError as exc:
            raise CandidateSnapshotError(
                "unpublished candidate commit does not match the persisted candidate",
                operation="recover-commit",
                error_category="candidate_commit_mismatch",
                exit_code=exc.exit_code,
                stderr=exc.stderr,
            ) from exc
        if snapshot.parent_commit != parent_commit or snapshot.changed_paths != expected_changes:
            raise CandidateSnapshotError(
                "unpublished candidate commit has a different parent or diff",
                operation="recover-commit",
                error_category="candidate_commit_mismatch",
            )
        self._validate_diff_paths(snapshot.changed_paths, allowlist)
        return snapshot

    def _candidate_commits(self, repo: Path, candidate_id: str) -> tuple[str, ...]:
        """Find matching commits in refs, reflogs, and dangling objects without mutating Git."""
        candidates: set[str] = set()
        head_commit = self._head_commit_if_exists(repo)
        if head_commit is not None:
            candidates.add(head_commit)

        revisions = self._git(repo, "rev-list", "--all", "--reflog").stdout
        candidates.update(line.decode("ascii") for line in revisions.splitlines())

        fsck = self._git(
            repo,
            "fsck",
            "--unreachable",
            "--no-reflogs",
            "--no-progress",
        ).stdout
        for line in fsck.splitlines():
            fields = line.split()
            if len(fields) == 3 and fields[:2] in (
                [b"unreachable", b"commit"],
                [b"dangling", b"commit"],
            ):
                candidates.add(fields[2].decode("ascii"))

        expected_subject = f"EvoAgent candidate {candidate_id}"
        matching: list[str] = []
        for commit in sorted(candidates):
            if re.fullmatch(r"[0-9a-f]{40}", commit) is None:
                raise CandidateSnapshotError(
                    "candidate repository returned an invalid commit identity",
                    operation="recover-commit",
                    error_category="invalid_git_object_id",
                )
            subject = self._git(repo, "show", "-s", "--format=%s", commit).stdout
            if subject.decode("utf-8", errors="strict").strip() == expected_subject:
                matching.append(commit)
        return tuple(matching)

    def _verify_commit_subject(self, repo: Path, commit: str, candidate_id: str) -> None:
        subject = self._git(repo, "show", "-s", "--format=%s", commit).stdout
        if subject.decode("utf-8", errors="strict").strip() != (
            f"EvoAgent candidate {candidate_id}"
        ):
            raise CandidateSnapshotError(
                "candidate ref points to a commit with a different candidate identity",
                operation="verify-ref",
                error_category="candidate_ref_mismatch",
            )

    def _publish_candidate_ref(self, repo: Path, candidate_ref: str, commit: str) -> None:
        """Publish only into an absent ref; never replace a competing candidate ref."""
        progress = self._current_progress()
        progress.begin("candidate_ref_publication", operation="update-ref")
        progress.candidate_ref_state = "unknown"
        try:
            self._git(repo, "update-ref", candidate_ref, commit, _ZERO_SHA1)
        except CandidateSnapshotError as exc:
            try:
                published = self._resolve_ref(repo, candidate_ref, required=False)
            except CandidateSnapshotError as verify_error:
                progress.candidate_ref_state = "unknown"
                progress.fail(
                    "candidate_ref_publication",
                    pending_stage="candidate_ref_reconciliation",
                )
                raise CandidateSnapshotError(
                    "candidate ref state is unknown after update-ref failed",
                    operation="update-ref",
                    error_category="candidate_ref_state_unknown",
                    exit_code=exc.exit_code,
                    stderr=exc.stderr,
                ) from verify_error
            if published == commit:
                progress.candidate_ref_state = "succeeded"
                progress.complete("candidate_ref_publication")
                return
            if published is not None:
                progress.candidate_ref_state = "failed"
                progress.fail("candidate_ref_publication")
                raise CandidateSnapshotError(
                    "candidate ref was concurrently published to a different commit",
                    operation="update-ref",
                    error_category="candidate_ref_conflict",
                    exit_code=exc.exit_code,
                    stderr=exc.stderr,
                ) from exc
            progress.candidate_ref_state = "failed"
            progress.fail("candidate_ref_publication")
            raise CandidateSnapshotError(
                "candidate commit exists but its ref could not be published",
                operation="update-ref",
                error_category=exc.error_category,
                exit_code=exc.exit_code,
                stderr=exc.stderr,
            ) from exc
        progress.candidate_ref_state = "succeeded"
        progress.complete("candidate_ref_publication")

    def resolve_candidate_commit(self, experiment_id: str, candidate_id: str) -> str:
        """Resolve a candidate ID through its immutable namespaced Git ref."""
        self._validate_id(experiment_id, "experiment_id")
        self._validate_id(candidate_id, "candidate_id")
        repo = self._repository_path(experiment_id)
        self._initialize(repo)
        commit = self._resolve_ref(repo, self._candidate_ref(candidate_id), required=True)
        assert commit is not None
        return commit

    def _repository_path(self, experiment_id: str) -> Path:
        self._validate_id(experiment_id, "experiment_id")
        _reject_reparse_components(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        root = self.root.resolve(strict=True)
        repo = root / experiment_id
        if repo.exists() or repo.is_symlink():
            _reject_reparse_components(repo)
            if not repo.is_dir():
                raise CandidateSnapshotError("experiment snapshot path is not a directory")
        else:
            repo.mkdir()
        resolved_repo = repo.resolve(strict=True)
        if not resolved_repo.is_relative_to(root):
            raise CandidateSnapshotError("experiment snapshot path escapes its storage root")
        return resolved_repo

    def _initialize(self, repo: Path) -> None:
        _reject_reparse_components(repo)
        self._assert_disabled_hooks_directory()
        git_dir = repo / ".git"
        if git_dir.exists():
            if git_dir.is_symlink() or not git_dir.is_dir():
                raise CandidateSnapshotError("candidate repository Git metadata is unsafe")
            if repo not in self._audited_repositories:
                self._audit_git_metadata(git_dir)
                top = self._git(repo, "rev-parse", "--show-toplevel").stdout.decode("utf-8").strip()
                if Path(top).resolve() != repo.resolve():
                    raise CandidateSnapshotError("candidate repository is not isolated")
                self._audited_repositories.add(repo)
            return
        self._git(repo, "init", "--quiet", "--initial-branch=evoagent-candidates")
        for key, value in (
            ("user.name", "EvoAgent Candidate Store"),
            ("user.email", "candidate-store@localhost"),
            ("commit.gpgsign", "false"),
            ("core.autocrlf", "false"),
            ("core.filemode", "true"),
            ("core.longpaths", "true"),
            ("core.fsmonitor", "false"),
            ("core.quotePath", "false"),
        ):
            self._git(repo, "config", "--local", key, value)
        self._audited_repositories.add(repo)

    @staticmethod
    def _audit_git_metadata(git_dir: Path) -> None:
        CandidateGitStore._assert_git_metadata_paths(git_dir)
        for directory, dirnames, filenames in os.walk(git_dir, topdown=True, followlinks=False):
            parent = Path(directory)
            for name in (*dirnames, *filenames):
                path = parent / name
                _reject_reparse_components(path)
                if path.is_file():
                    file_stat = path.lstat()
                    if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink > 1:
                        raise CandidateSnapshotError(
                            "candidate Git metadata contains an unsafe file"
                        )

    @staticmethod
    def _assert_git_metadata_paths(git_dir: Path) -> None:
        _reject_reparse_components(git_dir)
        if (git_dir / "objects" / "info" / "alternates").exists() or (
            git_dir / "commondir"
        ).exists():
            raise CandidateSnapshotError(
                "candidate repository cannot use external Git object storage"
            )
        config = git_dir / "config"
        _reject_reparse_components(config)
        if config.exists():
            config_stat = config.lstat()
            if not stat.S_ISREG(config_stat.st_mode) or config_stat.st_nlink > 1:
                raise CandidateSnapshotError(
                    "candidate Git configuration is not a private regular file"
                )

    def _prepare_worktree(
        self,
        repo: Path,
        parent_commit: str | None,
        allowlist: tuple[str, ...],
    ) -> None:
        self._audit_worktree(repo, allowlist)
        status = self._git(
            repo,
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
            "--no-renames",
        ).stdout
        if status:
            self._discard_interrupted_candidate_files(repo, status, allowlist)
        if parent_commit is not None:
            self._git(repo, "checkout", "--quiet", "--force", "--detach", parent_commit)
            self._git(repo, "reset", "--hard", parent_commit)
        else:
            current_head = self._head_commit_if_exists(repo)
            if current_head is not None:
                raise CandidateSnapshotError(
                    "root snapshot repository unexpectedly has a HEAD commit"
                )
            self._git(repo, "read-tree", "--empty")
            self._remove_allowed_worktree_files(repo, allowlist)

    def _audit_worktree(self, repo: Path, allowlist: tuple[str, ...]) -> None:
        _reject_reparse_components(repo)
        for directory, dirnames, filenames in os.walk(repo, topdown=True, followlinks=False):
            directory_path = Path(directory)
            dirnames[:] = [name for name in dirnames if name != ".git"]
            for name in (*dirnames, *filenames):
                path = directory_path / name
                if path == repo / ".git" or (repo / ".git").is_relative_to(path):
                    continue
                _reject_reparse_components(path)
                relative = path.relative_to(repo).as_posix()
                if path.is_dir():
                    if not _is_allowed_candidate_directory(relative, allowlist):
                        raise CandidateSnapshotError(
                            "candidate repository contains a protected directory"
                        )
                elif path.is_file():
                    if not is_mutation_path_allowed(relative, allowlist):
                        raise CandidateSnapshotError(
                            "candidate repository contains a protected path"
                        )
                    file_stat = path.lstat()
                    if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink > 1:
                        raise CandidateSnapshotError(
                            "candidate repository contains a non-regular file"
                        )
                else:
                    raise CandidateSnapshotError("candidate repository contains a non-regular path")

    def _discard_interrupted_candidate_files(
        self,
        repo: Path,
        status: bytes,
        allowlist: tuple[str, ...],
    ) -> None:
        self._validate_status_paths(status, allowlist)
        if self._head_commit_if_exists(repo) is not None:
            self._git(repo, "reset", "--hard", "HEAD")
        self._remove_allowed_worktree_files(repo, allowlist)

    def _remove_allowed_worktree_files(self, repo: Path, allowlist: tuple[str, ...]) -> None:
        for directory, dirnames, filenames in os.walk(repo, topdown=False, followlinks=False):
            directory_path = Path(directory)
            git_dir = repo / ".git"
            if directory_path == git_dir or directory_path.is_relative_to(git_dir):
                continue
            for name in filenames:
                path = directory_path / name
                _reject_reparse_components(path)
                if path.is_symlink() or not path.is_file():
                    raise CandidateSnapshotError("unsafe file found in candidate worktree")
                relative = path.relative_to(repo).as_posix()
                if not is_mutation_path_allowed(relative, allowlist):
                    raise CandidateSnapshotError(
                        "cannot recover a protected candidate worktree path"
                    )
                if path.lstat().st_nlink > 1:
                    raise CandidateSnapshotError("candidate worktree contains a hard-linked file")
                path.unlink()
            for name in dirnames:
                child_directory = Path(directory) / name
                if child_directory == git_dir or child_directory.is_relative_to(git_dir):
                    continue
                _reject_reparse_components(child_directory)
                if child_directory.is_symlink():
                    raise CandidateSnapshotError("unsafe directory found in candidate worktree")
                try:
                    child_directory.rmdir()
                except OSError:
                    continue

    def _write_candidate_tree(
        self,
        repo: Path,
        parent_files: dict[str, str],
        candidate_files: dict[str, str],
        allowlist: tuple[str, ...],
    ) -> None:
        for path in set(parent_files) - set(candidate_files):
            file_path = self._safe_repo_file(repo, path, allowlist, must_exist=True)
            file_path.unlink()
        for relative, contents in candidate_files.items():
            try:
                data = contents.encode("utf-8", errors="strict")
            except UnicodeEncodeError as exc:
                raise CandidateSnapshotError("candidate content is not valid UTF-8 text") from exc
            file_path = self._safe_repo_file(repo, relative, allowlist, must_exist=False)
            file_path.parent.mkdir(parents=True, exist_ok=True)
            _reject_reparse_components(file_path)
            if file_path.exists():
                current = file_path.lstat()
                if not stat.S_ISREG(current.st_mode) or current.st_nlink > 1:
                    raise CandidateSnapshotError("candidate target is not a private regular file")
            file_path.write_bytes(data)
            os.chmod(file_path, 0o644)

    def _safe_repo_file(
        self,
        repo: Path,
        relative: str,
        allowlist: tuple[str, ...],
        *,
        must_exist: bool,
    ) -> Path:
        try:
            validate_candidate_file_paths((relative,))
        except MutationPathError as exc:
            raise CandidateSnapshotError(str(exc)) from exc
        if not is_mutation_path_allowed(relative, allowlist):
            raise CandidateSnapshotError(
                "candidate file is outside the configured mutation surface"
            )
        path = repo.joinpath(*relative.split("/"))
        _reject_reparse_components(path)
        if not path.resolve(strict=False).is_relative_to(repo.resolve(strict=True)):
            raise CandidateSnapshotError("candidate file path escapes its repository")
        if must_exist and not path.is_file():
            raise CandidateSnapshotError("candidate file expected in parent snapshot is missing")
        return path

    def _stage_paths(self, repo: Path, paths: set[str]) -> None:
        if not paths:
            raise CandidateSnapshotError("candidate snapshot has no paths to stage")
        safe_paths = tuple(sorted(validate_candidate_file_paths(paths)))
        self._git(repo, "add", "--", *safe_paths)

    def _cached_changed_paths(self, repo: Path) -> tuple[str, ...]:
        raw = self._git(
            repo,
            "diff",
            "--cached",
            "--name-only",
            "-z",
            "--no-renames",
            "--",
        ).stdout
        paths = tuple(sorted(_decode_paths(raw)))
        return paths

    def _validate_diff_paths(self, paths: tuple[str, ...], allowlist: tuple[str, ...]) -> None:
        try:
            validate_candidate_file_paths(paths)
        except MutationPathError as exc:
            raise CandidateSnapshotError(str(exc)) from exc
        if not paths or any(not is_mutation_path_allowed(path, allowlist) for path in paths):
            raise CandidateSnapshotError("Git diff contains a protected or empty change set")

    def _cached_diff(self, repo: Path) -> bytes:
        return self._git(
            repo,
            "diff",
            "--cached",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--binary",
            "--no-renames",
            "--",
        ).stdout

    def _read_snapshot(
        self,
        repo: Path,
        commit: str,
        expected_files: dict[str, str],
    ) -> CandidateGitSnapshot:
        files, modes = self._read_tree(repo, commit)
        if modes != {path: "100644" for path in files}:
            raise CandidateSnapshotError(
                "Git candidate tree contains a symlink or non-regular file"
            )
        if files != expected_files:
            raise CandidateSnapshotError(
                "Git candidate tree content does not match its stored snapshot"
            )
        parent_commit = self._parent_commit(repo, commit)
        if parent_commit is None:
            changed_paths = tuple(sorted(files))
            diff = self._git(
                repo,
                "show",
                "--format=",
                "--no-ext-diff",
                "--no-textconv",
                "--no-color",
                "--binary",
                "--no-renames",
                commit,
            ).stdout
        else:
            changed_raw = self._git(
                repo,
                "diff-tree",
                "--no-commit-id",
                "--name-only",
                "-r",
                "-z",
                "--no-renames",
                parent_commit,
                commit,
            ).stdout
            changed_paths = tuple(sorted(_decode_paths(changed_raw)))
            diff = self._git(
                repo,
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--no-color",
                "--binary",
                "--no-renames",
                parent_commit,
                commit,
                "--",
            ).stdout
        try:
            validate_candidate_file_paths(changed_paths)
        except MutationPathError as exc:
            raise CandidateSnapshotError("Git diff contains an invalid candidate path") from exc
        if not changed_paths:
            raise CandidateSnapshotError("Git snapshot has an empty diff")
        tree_id = (
            self._git(repo, "rev-parse", "--verify", f"{commit}^{{tree}}")
            .stdout.decode("ascii")
            .strip()
        )
        diff_digest = f"sha256:{hashlib.sha256(diff).hexdigest()}"
        return CandidateGitSnapshot(
            commit=commit,
            parent_commit=parent_commit,
            tree_id=tree_id,
            diff_digest=diff_digest,
            changed_paths=changed_paths,
            diff=diff,
        )

    def _read_tree_files(self, repo: Path, commit: str) -> dict[str, str]:
        files, _ = self._read_tree(repo, commit)
        return files

    def _read_tree(self, repo: Path, commit: str) -> tuple[dict[str, str], dict[str, str]]:
        raw = self._git(repo, "ls-tree", "-rz", "-r", "--full-tree", commit).stdout
        files: dict[str, str] = {}
        modes: dict[str, str] = {}
        for entry in raw.split(b"\0"):
            if not entry:
                continue
            try:
                metadata, raw_path = entry.split(b"\t", 1)
                mode, kind, _object_id = metadata.decode("ascii").split(" ", 2)
                path = raw_path.decode("utf-8", errors="strict")
                validate_candidate_file_paths((path,))
            except (UnicodeDecodeError, ValueError, MutationPathError) as exc:
                raise CandidateSnapshotError("Git tree contains an invalid candidate path") from exc
            if kind != "blob" or path in files:
                raise CandidateSnapshotError("Git tree contains a non-file or duplicate path")
            contents = self._git(repo, "show", f"{commit}:{path}").stdout
            try:
                files[path] = contents.decode("utf-8", errors="strict")
            except UnicodeDecodeError as exc:
                raise CandidateSnapshotError("Git candidate file is not UTF-8 text") from exc
            modes[path] = mode
        return files, modes

    def _parent_commit(self, repo: Path, commit: str) -> str | None:
        output = self._git(repo, "rev-list", "--parents", "-n", "1", commit).stdout
        fields = output.decode("ascii").strip().split()
        if len(fields) == 1 and fields[0] == commit:
            return None
        if len(fields) == 2 and fields[0] == commit:
            return fields[1]
        raise CandidateSnapshotError(
            "Git returned an invalid candidate parent record",
            operation="rev-list",
            error_category="invalid_git_output",
        )

    def _head_commit_if_exists(self, repo: Path) -> str | None:
        symbolic = self._git(repo, "symbolic-ref", "--quiet", "HEAD", check=False)
        if symbolic.returncode == 0:
            head_ref = symbolic.stdout.decode("ascii").strip()
            return self._resolve_ref(repo, head_ref, required=False)
        if symbolic.returncode != 1:
            progress = self._active_progress.get()
            if progress is not None:
                progress.fail(
                    progress.pending_stage or "head_verification",
                    pending_stage="manual_reconciliation",
                )
            raise CandidateSnapshotError(
                "candidate repository HEAD could not be verified",
                operation="symbolic-ref",
                error_category="git_command_failed",
                exit_code=symbolic.returncode,
                stderr=symbolic.stderr,
            )
        # A detached HEAD is valid only if it resolves to an actual commit.
        return self._git(repo, "rev-parse", "--verify", "HEAD").stdout.decode("ascii").strip()

    def _resolve_ref(self, repo: Path, ref: str, *, required: bool) -> str | None:
        result = self._git(repo, "show-ref", "--verify", "--quiet", ref, check=False)
        if result.returncode == 1:
            if required:
                progress = self._active_progress.get()
                if progress is not None:
                    progress.fail("candidate_ref_lookup")
                raise CandidateSnapshotError(
                    "candidate Git reference is missing",
                    operation="show-ref",
                    error_category="candidate_ref_missing",
                    exit_code=1,
                )
            return None
        if result.returncode != 0:
            progress = self._active_progress.get()
            if progress is not None:
                progress.fail(
                    progress.pending_stage or "candidate_ref_lookup",
                    pending_stage="candidate_ref_reconciliation",
                )
            detail = _safe_git_stderr(result.stderr)
            raise CandidateSnapshotError(
                "candidate Git reference could not be verified",
                operation="show-ref",
                error_category="git_command_failed",
                exit_code=result.returncode,
                stderr=detail,
            )
        try:
            return self._git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").stdout.decode(
                "ascii"
            ).strip()
        except CandidateSnapshotError:
            progress = self._active_progress.get()
            if progress is not None:
                progress.candidate_ref_state = "unknown"
            raise

    def _list_candidate_refs(self, repo: Path) -> tuple[str, ...]:
        raw = self._git(
            repo,
            "for-each-ref",
            "--format=%(refname)",
            "refs/ea/",
        ).stdout
        return tuple(line.decode("ascii") for line in raw.splitlines() if line)

    @staticmethod
    def _candidate_ref(candidate_id: str) -> str:
        ref_id = hashlib.sha256(candidate_id.encode("ascii")).hexdigest()[:32]
        return f"refs/ea/{ref_id}"

    @staticmethod
    def _validate_id(value: str, field_name: str) -> None:
        if not _IDENTIFIER.fullmatch(value):
            raise CandidateSnapshotError(f"{field_name} is not a safe identifier")

    @staticmethod
    def _validate_status_paths(status: bytes, allowlist: tuple[str, ...]) -> None:
        for entry in status.split(b"\0"):
            if not entry:
                continue
            if len(entry) < 4 or entry[2:3] != b" ":
                raise CandidateSnapshotError("candidate repository status is malformed")
            try:
                path = entry[3:].decode("utf-8", errors="strict")
                validate_candidate_file_paths((path,))
            except (UnicodeDecodeError, MutationPathError) as exc:
                raise CandidateSnapshotError(
                    "candidate repository contains an invalid path"
                ) from exc
            if not is_mutation_path_allowed(path, allowlist):
                raise CandidateSnapshotError("candidate repository has an out-of-scope change")

    def _git(
        self,
        repo: Path,
        *arguments: str,
        check: bool = True,
    ) -> subprocess.CompletedProcess[bytes]:
        operation = arguments[0] if arguments else "unknown"
        progress = self._active_progress.get()
        if progress is not None:
            progress.operation = operation
        self._assert_disabled_hooks_directory()
        git_dir = repo / ".git"
        if git_dir.exists():
            self._assert_git_metadata_paths(git_dir)
        command = [
            self.git_executable,
            "-c",
            f"core.hooksPath={self._hooks_path}",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.autocrlf=false",
            "-c",
            "core.filemode=true",
            "-c",
            "core.longpaths=true",
            "-c",
            "core.quotePath=false",
            "-c",
            "commit.gpgsign=false",
            *arguments,
        ]
        try:
            result = subprocess.run(
                command,
                cwd=repo,
                env=_git_environment(),
                check=False,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=15,
            )
        except subprocess.TimeoutExpired as exc:
            self._record_git_failure(
                operation,
                "git_timeout",
                side_effect_possible=operation in {"commit", "update-ref"},
            )
            raise CandidateSnapshotError(
                "Git candidate snapshot command timed out "
                f"(operation={operation}, error_category=git_timeout)",
                operation=operation,
                error_category="git_timeout",
                stderr=exc.stderr,
            ) from exc
        except OSError as exc:
            self._record_git_failure(operation, "git_start_failed", side_effect_possible=False)
            raise CandidateSnapshotError(
                "Git candidate snapshot command could not start "
                f"(operation={operation}, error_category=git_start_failed)",
                operation=operation,
                error_category="git_start_failed",
            ) from exc
        if check and result.returncode != 0:
            self._record_git_failure(
                operation,
                "git_command_failed",
                side_effect_possible=operation in {"commit", "update-ref"},
            )
            detail = _safe_git_stderr(result.stderr)
            suffix = f", stderr={detail}" if detail else ""
            raise CandidateSnapshotError(
                "Git candidate snapshot command failed "
                f"(operation={operation}, exit_code={result.returncode}, "
                f"error_category=git_command_failed{suffix})",
                operation=operation,
                error_category="git_command_failed",
                exit_code=result.returncode,
                stderr=result.stderr,
            )
        if result.returncode == 0:
            self._record_git_success(operation)
        return result

    def _record_git_failure(
        self,
        operation: str,
        category: str,
        *,
        side_effect_possible: bool,
    ) -> None:
        progress = self._active_progress.get()
        if progress is None:
            return
        stage = progress.pending_stage or operation
        if operation == "commit":
            progress.git_commit_state = "unknown" if side_effect_possible else "failed"
            pending = (
                "commit_outcome_reconciliation"
                if side_effect_possible
                else "manual_reconciliation"
            )
        elif operation == "update-ref":
            progress.candidate_ref_state = "unknown" if side_effect_possible else "failed"
            pending = (
                "candidate_ref_reconciliation"
                if side_effect_possible
                else "manual_reconciliation"
            )
        else:
            pending = "manual_reconciliation"
        progress.fail(stage, pending_stage=pending)

    def _record_git_success(self, operation: str) -> None:
        progress = self._active_progress.get()
        if progress is None:
            return
        if operation == "commit":
            progress.git_commit_state = "succeeded"
            progress.complete("git_commit")
            progress.pending_stage = "commit_id_resolution"
        elif operation == "update-ref":
            progress.candidate_ref_state = "succeeded"
            progress.complete("candidate_ref_publication")

    def _assert_disabled_hooks_directory(self) -> None:
        _reject_reparse_components(self._hooks_path)
        if not self._hooks_path.is_dir() or any(self._hooks_path.iterdir()):
            raise CandidateSnapshotError("candidate Git hooks directory is not empty and private")


def _is_allowed_candidate_directory(relative: str, allowlist: tuple[str, ...]) -> bool:
    for configured in allowlist:
        if configured.endswith("/**"):
            prefix = configured.removesuffix("**").rstrip("/")
            if (
                relative == prefix
                or relative.startswith(f"{prefix}/")
                or prefix.startswith(f"{relative}/")
            ):
                return True
        elif configured.startswith(f"{relative}/"):
            return True
    return False


def _decode_paths(raw: bytes) -> tuple[str, ...]:
    try:
        return tuple(path.decode("utf-8", errors="strict") for path in raw.split(b"\0") if path)
    except UnicodeDecodeError as exc:
        raise CandidateSnapshotError("Git returned a non-UTF-8 candidate path") from exc


def _git_environment() -> dict[str, str]:
    allowed = (
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
    )
    environment = {key: os.environ[key] for key in allowed if key in os.environ}
    environment.update(
        {
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }
    )
    return environment


def _safe_git_operation(operation: str) -> str:
    if re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", operation):
        return operation
    return "unknown"


def _safe_error_category(category: str) -> str:
    if re.fullmatch(r"[a-z][a-z0-9_]{0,47}", category):
        return category
    return "snapshot_invariant"


def _safe_git_stderr(stderr: bytes | str) -> str:
    """Keep one bounded Git diagnostic line after redacting credentials and payloads."""
    text = stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else stderr
    text = "".join(
        "\ufffd" if 0xD800 <= ord(character) <= 0xDFFF else character
        for character in text
    )
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    safe = "".join(
        character
        for character in first_line
        if character >= " " and character != "\x7f"
    )
    safe = re.sub(
        r"(?i)(authorization\s*:\s*)(?:bearer|basic)\s+[^\s,;]+",
        r"\1[REDACTED]",
        safe,
    )
    safe = re.sub(
        r"(?i)((?:[a-z0-9_]*(?:key|token|secret|password))\s*[:=]\s*)"
        r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)",
        r"\1[REDACTED]",
        safe,
    )
    safe = re.sub(r"(?i)\bsk-[a-z0-9_-]{8,}\b", "[REDACTED]", safe)
    safe = re.sub(r"(?i)(https?://)[^/@\s:]+:[^/@\s]+@", r"\1[REDACTED]@", safe)
    if re.search(
        r"(?i)(?:\bgate[_ -]?(?:private|tests?|cases?|answers?|scores?)\b|"
        r"\bsealed[_ -]?(?:tests?|cases?|answers?)\b|"
        r"\b(?:model|candidate)[_ -]?source(?:[_ -]?code)?\b|"
        r"\bprompt[_ -]?content\b)",
        safe,
    ):
        safe = "[REDACTED_UNTRUSTED_OUTPUT]"
    return safe[:_MAX_DIAGNOSTIC_STDERR]


def _reject_reparse_components(path: Path) -> None:
    absolute = path.absolute()
    current = Path(absolute.anchor)
    for component in absolute.parts[1:]:
        current /= component
        try:
            item_stat = current.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(item_stat.st_mode):
            raise CandidateSnapshotError("symbolic links are not allowed in candidate storage")
        is_junction = getattr(current, "is_junction", None)
        if callable(is_junction) and is_junction():
            raise CandidateSnapshotError("junctions are not allowed in candidate storage")
        reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        if reparse and getattr(item_stat, "st_file_attributes", 0) & reparse:
            raise CandidateSnapshotError("reparse points are not allowed in candidate storage")
