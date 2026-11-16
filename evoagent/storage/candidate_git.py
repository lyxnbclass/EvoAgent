"""Isolated Git snapshots for validated experiment candidates."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from evoagent.core.mutation import (
    MutationPathError,
    is_mutation_path_allowed,
    validate_candidate_changes,
    validate_candidate_file_paths,
    validate_mutation_allowlist,
)

_IDENTIFIER: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_ZERO_SHA1: Final[str] = "0" * 40


class CandidateSnapshotError(RuntimeError):
    """A candidate Git snapshot could not be safely created or verified."""


@dataclass(frozen=True, slots=True)
class CandidateGitSnapshot:
    commit: str
    parent_commit: str | None
    tree_id: str
    diff_digest: str
    changed_paths: tuple[str, ...]
    diff: bytes


class CandidateGitStore:
    """Keep candidate history in an independent Git repository per experiment."""

    def __init__(self, root: str | Path, *, git_executable: str = "git") -> None:
        self.root = Path(root).expanduser()
        self.git_executable = git_executable
        self._hooks_directory = tempfile.TemporaryDirectory(prefix="evoagent-hooks-")
        self._hooks_path = Path(self._hooks_directory.name).resolve(strict=True)
        self._audited_repositories: set[Path] = set()

    def commit_candidate(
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
        repo = self._repository_path(experiment_id)
        self._initialize(repo)
        candidate_ref = self._candidate_ref(candidate_id)

        existing = self._resolve_ref(repo, candidate_ref, required=False)
        if existing is not None:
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
            return snapshot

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

        head = self._git(repo, "rev-parse", "--verify", "HEAD", check=False)
        if head.returncode == 0:
            head_commit = head.stdout.decode("ascii").strip()
            head_subject = self._git(repo, "show", "-s", "--format=%s", head_commit).stdout
            if (
                head_subject.decode("utf-8", errors="strict").strip()
                == f"EvoAgent candidate {candidate_id}"
                and self._parent_commit(repo, head_commit) == parent_commit
            ):
                snapshot = self._read_snapshot(repo, head_commit, candidate_files)
                if snapshot.changed_paths != expected_changes:
                    raise CandidateSnapshotError("interrupted Git commit has an unexpected diff")
                self._validate_diff_paths(snapshot.changed_paths, allowlist)
                self._git(repo, "update-ref", candidate_ref, head_commit)
                return snapshot

        self._prepare_worktree(repo, parent_commit, allowlist)
        self._write_candidate_tree(repo, parent_files, candidate_files, allowlist)
        self._audit_worktree(repo, allowlist)
        self._stage_paths(repo, set(parent_files) | set(candidate_files))
        actual_changes = self._cached_changed_paths(repo)
        if actual_changes != expected_changes:
            raise CandidateSnapshotError("Git diff does not match the validated candidate changes")
        self._validate_diff_paths(actual_changes, allowlist)

        diff = self._cached_diff(repo)
        if not diff:
            raise CandidateSnapshotError("Git produced an empty candidate diff")
        result = self._git(
            repo, "commit", "--quiet", "--no-gpg-sign", "-m", f"EvoAgent candidate {candidate_id}"
        )
        del result
        commit = self._git(repo, "rev-parse", "--verify", "HEAD").stdout.decode("ascii").strip()
        actual_parent = self._parent_commit(repo, commit)
        if actual_parent != parent_commit:
            raise CandidateSnapshotError("candidate Git commit has an unexpected parent")
        self._git(repo, "update-ref", candidate_ref, commit)
        snapshot = self._read_snapshot(repo, commit, candidate_files)
        if snapshot.changed_paths != expected_changes or snapshot.parent_commit != parent_commit:
            raise CandidateSnapshotError(
                "committed candidate snapshot failed its post-commit audit"
            )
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
        repo = self._repository_path(experiment_id)
        self._initialize(repo)
        actual_commit = self.resolve_candidate_commit(experiment_id, candidate_id)
        if actual_commit != expected_commit:
            raise CandidateSnapshotError("candidate commit does not match its recorded identity")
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
        return snapshot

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
            current = self._git(repo, "rev-parse", "--verify", "HEAD", check=False)
            if current.returncode == 0:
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
        has_head = self._git(repo, "rev-parse", "--verify", "HEAD", check=False).returncode == 0
        if has_head:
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
        result = self._git(repo, "rev-parse", "--verify", f"{commit}^", check=False)
        if result.returncode != 0:
            return None
        return result.stdout.decode("ascii").strip()

    def _resolve_ref(self, repo: Path, ref: str, *, required: bool) -> str | None:
        result = self._git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}", check=False)
        if result.returncode != 0:
            if required:
                raise CandidateSnapshotError("candidate Git reference is missing")
            return None
        return result.stdout.decode("ascii").strip()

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
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CandidateSnapshotError("Git candidate snapshot operation failed") from exc
        if check and result.returncode != 0:
            raise CandidateSnapshotError("Git candidate snapshot operation was rejected")
        return result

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
