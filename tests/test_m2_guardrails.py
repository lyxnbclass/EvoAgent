from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from evoagent.core.mutation import (
    MutationPathError,
    is_mutation_path_allowed,
    validate_candidate_changes,
    validate_candidate_file_paths,
    validate_mutation_allowlist,
)
from evoagent.storage.candidate_git import (
    CandidateGitStore,
    CandidateSnapshotError,
    _git_environment,
    _reject_reparse_components,
)


class MutationGuardrailTests(unittest.TestCase):
    def test_allowlist_supports_prompts_and_named_skill_subtrees(self) -> None:
        allowlist = validate_mutation_allowlist(("target/prompts/**", "target/skills/reviewer/**"))
        self.assertTrue(is_mutation_path_allowed("target/prompts/agent.md", allowlist))
        self.assertTrue(is_mutation_path_allowed("target/skills/reviewer/SKILL.md", allowlist))
        self.assertFalse(is_mutation_path_allowed("target/skills/other/SKILL.md", allowlist))
        with self.assertRaises(MutationPathError):
            validate_mutation_allowlist(("target/skills/**",))

    def test_traversal_protected_paths_and_case_collisions_reject(self) -> None:
        with self.assertRaises(MutationPathError):
            validate_candidate_changes(
                {"target/prompts/agent.md": "safe"},
                {"target/prompts/../evaluator.py": "unsafe"},
                ("target/prompts/**",),
            )
        with self.assertRaises(MutationPathError):
            validate_mutation_allowlist(("target/prompts/agent.md", "target/prompts/Agent.md"))
        with self.assertRaises(MutationPathError):
            validate_mutation_allowlist(("target/prompts/**", "target/skills/**"))
        for unsafe_path in (
            "target/prompts/CON.txt",
            "target/prompts/COM¹.md",
            "target/prompts/bad<name>.md",
            f"target/prompts/{'a' * 241}",
        ):
            with self.subTest(unsafe_path=unsafe_path):
                with self.assertRaises(MutationPathError):
                    validate_candidate_file_paths((unsafe_path,))


class CandidateGitSnapshotTests(unittest.TestCase):
    def test_git_process_ignores_user_config_and_refuses_populated_hooks(self) -> None:
        environment = _git_environment()
        self.assertEqual(environment["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(environment["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(environment["GIT_ATTR_NOSYSTEM"], "1")
        self.assertNotIn("HOME", environment)
        self.assertNotIn("USERPROFILE", environment)

        with tempfile.TemporaryDirectory() as temporary:
            store = CandidateGitStore(Path(temporary) / "snapshots")
            (store._hooks_path / "pre-commit").write_text("untrusted hook", encoding="utf-8")
            with self.assertRaises(CandidateSnapshotError):
                store.commit_candidate(
                    "experiment-1",
                    "baseline-1",
                    None,
                    None,
                    {"target/prompts/agent.md": "baseline\n"},
                    ("target/prompts/**",),
                )

    def test_candidate_commit_has_isolated_parent_tree_and_traceable_diff(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_repository = root / "source"
            source_repository.mkdir()
            run_git(source_repository, "init", "--quiet")
            (source_repository / "README.md").write_text("source", encoding="utf-8")
            source_status = run_git(source_repository, "status", "--short").stdout

            store = CandidateGitStore(root / "experiment-snapshots")
            allowlist = ("target/prompts/**",)
            baseline = store.commit_candidate(
                "experiment-1",
                "baseline-1",
                None,
                None,
                {"target/prompts/agent.md": "baseline\n"},
                allowlist,
            )
            child = store.commit_candidate(
                "experiment-1",
                "candidate-1",
                "baseline-1",
                baseline.commit,
                {
                    "target/prompts/agent.md": "changed\n",
                    "target/prompts/notes.md": "added\n",
                },
                allowlist,
            )
            verified = store.verify_candidate(
                "experiment-1",
                "candidate-1",
                "baseline-1",
                child.commit,
                baseline.commit,
                child.tree_id,
                child.diff_digest,
                {
                    "target/prompts/agent.md": "changed\n",
                    "target/prompts/notes.md": "added\n",
                },
                allowlist,
            )

            self.assertIsNone(baseline.parent_commit)
            self.assertEqual(child.parent_commit, baseline.commit)
            self.assertEqual(
                child.changed_paths,
                ("target/prompts/agent.md", "target/prompts/notes.md"),
            )
            self.assertIn(b"+changed", child.diff)
            self.assertEqual(verified.diff_digest, child.diff_digest)
            self.assertEqual(source_status, run_git(source_repository, "status", "--short").stdout)
            candidate_repo = root / "experiment-snapshots" / "experiment-1"
            self.assertEqual(
                Path(
                    run_git(candidate_repo, "rev-parse", "--show-toplevel").stdout.decode().strip()
                ),
                candidate_repo,
            )

    def test_protected_path_is_rejected_before_a_candidate_commit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = CandidateGitStore(Path(temporary) / "snapshots")
            with self.assertRaises(ValueError):
                store.commit_candidate(
                    "experiment-1",
                    "baseline-1",
                    None,
                    None,
                    {
                        "target/prompts/agent.md": "safe",
                        "evaluator/score.py": "protected",
                    },
                    ("target/prompts/**",),
                )

    def test_interrupted_commit_before_ref_update_is_recovered(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = CandidateGitStore(Path(temporary) / "snapshots")
            files = {"target/prompts/agent.md": "baseline\n"}
            original_git = store._git

            def interrupt_ref_update(repo: Path, *arguments: str, check: bool = True):
                if arguments and arguments[0] == "update-ref":
                    raise CandidateSnapshotError("simulated interruption")
                return original_git(repo, *arguments, check=check)

            with patch.object(store, "_git", side_effect=interrupt_ref_update):
                with self.assertRaises(CandidateSnapshotError):
                    store.commit_candidate(
                        "experiment-1", "baseline-1", None, None, files, ("target/prompts/**",)
                    )
            recovered = store.commit_candidate(
                "experiment-1", "baseline-1", None, None, files, ("target/prompts/**",)
            )
            self.assertEqual(recovered.changed_paths, ("target/prompts/agent.md",))

    def test_symlink_in_candidate_worktree_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = CandidateGitStore(root / "snapshots")
            allowlist = ("target/prompts/**",)
            baseline = store.commit_candidate(
                "experiment-1",
                "baseline-1",
                None,
                None,
                {"target/prompts/agent.md": "baseline\n"},
                allowlist,
            )
            target = root / "snapshots" / "experiment-1" / "target" / "prompts" / "agent.md"
            target.unlink()
            outside = root / "outside.md"
            outside.write_text("outside", encoding="utf-8")
            try:
                os.symlink(outside, target)
            except OSError as exc:
                self.skipTest(f"symlink creation is unavailable: {exc}")
            with self.assertRaises(CandidateSnapshotError):
                store.commit_candidate(
                    "experiment-1",
                    "candidate-1",
                    "baseline-1",
                    baseline.commit,
                    {"target/prompts/agent.md": "changed\n"},
                    allowlist,
                )

    def test_symlink_mode_is_rejected_deterministically(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "link"
            target.write_text("placeholder", encoding="utf-8")
            original_lstat = Path.lstat

            def report_symlink(path: Path):
                if path == target:
                    return SimpleNamespace(
                        st_mode=stat.S_IFLNK | 0o777,
                        st_file_attributes=0,
                    )
                return original_lstat(path)

            with patch("pathlib.Path.lstat", autospec=True, side_effect=report_symlink):
                with self.assertRaises(CandidateSnapshotError):
                    _reject_reparse_components(target)

    def test_reparse_point_attribute_is_rejected_deterministically(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "link"
            target.write_text("placeholder", encoding="utf-8")
            original_lstat = Path.lstat
            reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

            def report_reparse_point(path: Path):
                if path == target:
                    return SimpleNamespace(
                        st_mode=stat.S_IFREG | 0o644,
                        st_file_attributes=reparse_flag,
                    )
                return original_lstat(path)

            with patch("pathlib.Path.lstat", autospec=True, side_effect=report_reparse_point):
                with self.assertRaises(CandidateSnapshotError):
                    _reject_reparse_components(target)

    def test_windows_junction_in_candidate_storage_fails_closed(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows junctions are only available on Windows")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target"
            target.mkdir()
            junction = root / "junction"
            try:
                result = subprocess.run(
                    ["cmd.exe", "/c", "mklink", "/J", str(junction), str(target)],
                    check=False,
                    shell=False,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                self.skipTest(f"junction creation is unavailable: {exc}")
            if result.returncode != 0:
                self.skipTest(
                    "junction creation is unavailable: "
                    f"{result.stderr.strip() or result.stdout.strip()}"
                )
            try:
                with self.assertRaises(CandidateSnapshotError):
                    _reject_reparse_components(junction)
            finally:
                junction.rmdir()


def run_git(repository: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *arguments],
        cwd=repository,
        check=True,
        shell=False,
        capture_output=True,
    )
