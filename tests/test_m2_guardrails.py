from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from evoagent.core.config import hash_inputs
from evoagent.core.mutation import (
    MutationPathError,
    is_mutation_path_allowed,
    validate_candidate_changes,
    validate_candidate_file_paths,
    validate_mutation_allowlist,
)
from evoagent.fixtures import demo_experiment
from evoagent.storage.candidate_git import (
    CandidateGitStore,
    CandidateSnapshotError,
    _git_environment,
    _reject_reparse_components,
    serialize_bounded_diagnostic,
)
from evoagent.storage.sqlite_store import SQLiteStore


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
        injected_git_config = {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.fsmonitor",
            "GIT_CONFIG_VALUE_0": "true",
        }
        with patch.dict(os.environ, injected_git_config, clear=False):
            environment = _git_environment()
        self.assertEqual(environment["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(environment["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(environment["GIT_ATTR_NOSYSTEM"], "1")
        self.assertNotIn("GIT_CONFIG_COUNT", environment)
        self.assertNotIn("GIT_CONFIG_KEY_0", environment)
        self.assertNotIn("GIT_CONFIG_VALUE_0", environment)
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

    def test_git_command_failure_reports_exit_code_and_safe_stderr(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = CandidateGitStore(Path(temporary) / "snapshots")
            repo = Path(temporary) / "repo"
            repo.mkdir()
            with patch(
                "evoagent.storage.candidate_git.subprocess.run",
                return_value=subprocess.CompletedProcess(
                    ["git", "init"],
                    128,
                    b"",
                    (
                        b"fatal: index lock denied; Authorization: Bearer sk-secret-value123 "
                        b"api_key=sk-another-secret\n"
                        b"Gate private cases: never persist this line"
                    ),
                ),
            ):
                with self.assertRaises(CandidateSnapshotError) as raised:
                    store._git(repo, "init")
        self.assertIn("exit_code=128", str(raised.exception))
        self.assertIn("fatal: index lock denied", str(raised.exception))
        self.assertEqual(raised.exception.operation, "init")
        self.assertEqual(raised.exception.error_category, "git_command_failed")
        self.assertEqual(raised.exception.exit_code, 128)
        self.assertIn("[REDACTED]", raised.exception.stderr or "")
        self.assertNotIn("sk-secret-value123", raised.exception.diagnostic_record)
        self.assertNotIn("another-secret", raised.exception.diagnostic_record)
        self.assertNotIn("Gate private cases", raised.exception.diagnostic_record)
        for variable, secret in (
            ("EVOAGENT_PROVIDER_API_KEY", "provider-secret-value"),
            ("AWS_SECRET_ACCESS_KEY", "aws-secret-value"),
            ("GITHUB_TOKEN", "github-secret-value"),
        ):
            diagnostic = CandidateSnapshotError(
                "Git command failed",
                stderr=f"fatal: {variable}={secret}",
            ).diagnostic_record
            self.assertNotIn(secret, diagnostic)
            self.assertIn(f"{variable}=[REDACTED]", diagnostic)
        self.assertEqual(
            json.loads(raised.exception.diagnostic_record),
            {
                "kind": "candidate_snapshot_error",
                "operation": "init",
                "error_category": "git_command_failed",
                "exit_code": 128,
                "completed_stage": None,
                "failed_stage": None,
                "pending_stage": None,
                "git_commit_state": "unknown",
                "candidate_ref_state": "unknown",
                "sqlite_snapshot_state": "unknown",
                "stderr": raised.exception.stderr,
            },
        )

    def test_commit_success_then_rev_parse_failure_keeps_confirmed_progress(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = CandidateGitStore(Path(temporary) / "snapshots")
            real_run = subprocess.run

            def fail_head_resolution(command, *args, **kwargs):
                if command[-3:] == ["rev-parse", "--verify", "HEAD"]:
                    return subprocess.CompletedProcess(
                        command, 128, b"", b"head lookup failed"
                    )
                return real_run(command, *args, **kwargs)

            with patch(
                "evoagent.storage.candidate_git.subprocess.run",
                side_effect=fail_head_resolution,
            ):
                with self.assertRaises(CandidateSnapshotError) as raised:
                    store.commit_candidate(
                        "experiment-1",
                        "candidate-1",
                        None,
                        None,
                        {"target/prompts/agent.md": "candidate\n"},
                        ("target/prompts/**",),
                    )

            diagnostic = json.loads(raised.exception.diagnostic_record)
            self.assertEqual(diagnostic["operation"], "rev-parse")
            self.assertEqual(diagnostic["exit_code"], 128)
            self.assertEqual(diagnostic["completed_stage"], "git_commit")
            self.assertEqual(diagnostic["failed_stage"], "commit_id_resolution")
            self.assertEqual(diagnostic["pending_stage"], "manual_reconciliation")
            self.assertEqual(diagnostic["git_commit_state"], "succeeded")
            self.assertEqual(diagnostic["candidate_ref_state"], "not_started")
            self.assertEqual(diagnostic["sqlite_snapshot_state"], "not_started")
            self.assertIsNone(
                store._resolve_ref(
                    Path(temporary) / "snapshots" / "experiment-1",
                    store._candidate_ref("candidate-1"),
                    required=False,
                )
            )

    def test_update_ref_failure_with_unreadable_ref_is_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = CandidateGitStore(Path(temporary) / "snapshots")
            real_run = subprocess.run
            update_attempted = False
            candidate_ref = store._candidate_ref("candidate-1")

            def fail_update_and_ref_check(command, *args, **kwargs):
                nonlocal update_attempted
                if "update-ref" in command:
                    update_attempted = True
                    return subprocess.CompletedProcess(
                        command, 128, b"", b"ref update outcome unclear"
                    )
                if (
                    update_attempted
                    and command[-4:-1] == ["show-ref", "--verify", "--quiet"]
                    and command[-1] == candidate_ref
                ):
                    return subprocess.CompletedProcess(
                        command, 128, b"", b"ref lookup unavailable"
                    )
                return real_run(command, *args, **kwargs)

            with patch(
                "evoagent.storage.candidate_git.subprocess.run",
                side_effect=fail_update_and_ref_check,
            ):
                with self.assertRaises(CandidateSnapshotError) as raised:
                    store.commit_candidate(
                        "experiment-1",
                        "candidate-1",
                        None,
                        None,
                        {"target/prompts/agent.md": "candidate\n"},
                        ("target/prompts/**",),
                    )

            diagnostic = json.loads(raised.exception.diagnostic_record)
            self.assertEqual(diagnostic["operation"], "update-ref")
            self.assertEqual(diagnostic["error_category"], "candidate_ref_state_unknown")
            self.assertEqual(diagnostic["failed_stage"], "candidate_ref_publication")
            self.assertEqual(diagnostic["pending_stage"], "candidate_ref_reconciliation")
            self.assertEqual(diagnostic["git_commit_state"], "succeeded")
            self.assertEqual(diagnostic["candidate_ref_state"], "unknown")
            self.assertEqual(diagnostic["sqlite_snapshot_state"], "not_started")

    def test_snapshot_verification_oserror_preserves_ref_and_commit_states(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = CandidateGitStore(Path(temporary) / "snapshots")
            with patch.object(store, "_read_snapshot", side_effect=OSError("disk unavailable")):
                with self.assertRaises(CandidateSnapshotError) as raised:
                    store.commit_candidate(
                        "experiment-1",
                        "candidate-1",
                        None,
                        None,
                        {"target/prompts/agent.md": "candidate\n"},
                        ("target/prompts/**",),
                    )

            diagnostic = json.loads(raised.exception.diagnostic_record)
            self.assertEqual(diagnostic["operation"], "filesystem")
            self.assertEqual(diagnostic["error_category"], "filesystem_error")
            self.assertEqual(diagnostic["completed_stage"], "candidate_ref_publication")
            self.assertEqual(diagnostic["failed_stage"], "snapshot_verification")
            self.assertEqual(diagnostic["pending_stage"], "manual_reconciliation")
            self.assertEqual(diagnostic["git_commit_state"], "succeeded")
            self.assertEqual(diagnostic["candidate_ref_state"], "succeeded")
            self.assertEqual(diagnostic["sqlite_snapshot_state"], "not_started")

    def test_multiple_matching_unpublished_commits_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "snapshots"
            repo = root / "experiment-1"
            store = CandidateGitStore(root)
            allowlist = ("target/prompts/**",)
            baseline = store.commit_candidate(
                "experiment-1",
                "baseline-1",
                None,
                None,
                {"target/prompts/agent.md": "baseline\n"},
                allowlist,
            )
            candidate_id = "candidate-ambiguous"
            candidate_files = {"target/prompts/agent.md": "candidate\n"}
            candidate = store.commit_candidate(
                "experiment-1",
                candidate_id,
                "baseline-1",
                baseline.commit,
                candidate_files,
                allowlist,
            )
            run_git(repo, "update-ref", "-d", store._candidate_ref(candidate_id))
            alternative = run_git(
                repo,
                "-c",
                "user.name=Alternative Candidate Commit",
                "-c",
                "user.email=alternative@localhost",
                "commit-tree",
                candidate.tree_id,
                "-p",
                baseline.commit,
                "-m",
                f"EvoAgent candidate {candidate_id}",
            ).stdout.decode("ascii").strip()
            self.assertNotEqual(alternative, candidate.commit)

            with self.assertRaises(CandidateSnapshotError) as raised:
                store.commit_candidate(
                    "experiment-1",
                    candidate_id,
                    "baseline-1",
                    baseline.commit,
                    candidate_files,
                    allowlist,
                )

            diagnostic = json.loads(raised.exception.diagnostic_record)
            self.assertEqual(diagnostic["operation"], "recover-commit")
            self.assertEqual(diagnostic["error_category"], "ambiguous_candidate_commit")
            self.assertEqual(diagnostic["completed_stage"], "candidate_ref_lookup")
            self.assertEqual(diagnostic["failed_stage"], "interrupted_commit_recovery")
            self.assertEqual(diagnostic["pending_stage"], "manual_reconciliation")
            self.assertEqual(diagnostic["candidate_ref_state"], "not_started")
            self.assertIsNone(
                store._resolve_ref(repo, store._candidate_ref(candidate_id), required=False)
            )


class CandidateSnapshotDiagnosticSerializationTests(unittest.TestCase):
    @staticmethod
    def _fields(stderr: str) -> dict[str, object]:
        return {
            "kind": "candidate_snapshot_error",
            "operation": "update-ref",
            "error_category": "git_command_failed",
            "exit_code": 128,
            "completed_stage": "snapshot_verification",
            "failed_stage": "candidate_ref_publication",
            "pending_stage": "manual_reconciliation",
            "git_commit_state": "succeeded",
            "candidate_ref_state": "failed",
            "sqlite_snapshot_state": "not_started",
            "stderr": stderr,
        }

    @classmethod
    def _exact_limit_record(cls) -> str:
        for emoji_count in range(81):
            for cjk_count in range(81 - emoji_count):
                ascii_count = 80 - emoji_count - cjk_count
                stderr = "a" * ascii_count + "界" * cjk_count + "😀" * emoji_count
                record = serialize_bounded_diagnostic(cls._fields(stderr))
                if len(record) == 500:
                    return record
        raise AssertionError("test fixture should reach the exact 500-character boundary")

    def test_unicode_and_oversized_stderr_always_produce_bounded_json(self) -> None:
        for stderr in (
            "界" * 80,
            "中文🙂🚀\u2028" * 30,
            "fatal: " + "x" * 10_000,
            "Authorization: Bearer secret-value123 EVOAGENT_PROVIDER_API_KEY=secret-key",
        ):
            with self.subTest(stderr_length=len(stderr)):
                record = serialize_bounded_diagnostic(self._fields(stderr))
                self.assertLessEqual(len(record), 500)
                decoded = json.loads(record)
                self.assertEqual(decoded["operation"], "update-ref")
                self.assertEqual(decoded["error_category"], "git_command_failed")
                self.assertNotIn("secret-value123", record)
                self.assertNotIn("secret-key", record)

    def test_serializer_can_fill_exact_limit_and_uses_parseable_small_fallback(self) -> None:
        exact = self._exact_limit_record()
        self.assertEqual(len(exact), 500)
        json.loads(exact)

        fallback = serialize_bounded_diagnostic(self._fields("界" * 80), max_chars=64)
        self.assertLessEqual(len(fallback), 64)
        self.assertIsInstance(json.loads(fallback), dict)
        with self.assertRaises(ValueError):
            serialize_bounded_diagnostic(self._fields("x"), max_chars=1)

    def test_sqlite_job_error_roundtrip_keeps_exact_limit_json_valid(self) -> None:
        exact = self._exact_limit_record()
        with tempfile.TemporaryDirectory() as temporary:
            with SQLiteStore(Path(temporary) / "diagnostic.sqlite3") as store:
                config = demo_experiment()
                manifest_hash, comparability_key = hash_inputs(config)
                experiment_id = store.create_experiment(
                    config,
                    manifest_hash,
                    comparability_key,
                )
                job, _ = store.enqueue_job(
                    experiment_id,
                    operation="run",
                    idempotency_key="diagnostic-roundtrip",
                    request_fingerprint="sha256:" + "a" * 64,
                )
                claim = store.claim_next_job("diagnostic-worker", process_id=os.getpid())
                self.assertIsNotNone(claim)
                assert claim is not None
                store.fail_job(claim.lease, exact)
                saved = store.get_job(job.job_id).error

        self.assertEqual(saved, exact)
        self.assertEqual(len(saved or ""), 500)
        self.assertEqual(json.loads(saved or "{}"), json.loads(exact))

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
            allowlist = ("target/prompts/**",)
            baseline = store.commit_candidate(
                "experiment-1",
                "baseline-1",
                None,
                None,
                {"target/prompts/agent.md": "baseline\n"},
                allowlist,
            )
            files = {"target/prompts/agent.md": "candidate v1\n"}
            candidate_ref = store._candidate_ref("candidate-1")
            repo = Path(temporary) / "snapshots" / "experiment-1"
            original_git = store._git

            class SimulatedProcessDeath(BaseException):
                pass

            def interrupt_ref_update(repo: Path, *arguments: str, check: bool = True):
                if (
                    arguments
                    and arguments[0] == "update-ref"
                    and arguments[1] == candidate_ref
                ):
                    raise SimulatedProcessDeath
                return original_git(repo, *arguments, check=check)

            with patch.object(store, "_git", side_effect=interrupt_ref_update):
                with self.assertRaises(SimulatedProcessDeath):
                    store.commit_candidate(
                        "experiment-1",
                        "candidate-1",
                        "baseline-1",
                        baseline.commit,
                        files,
                        allowlist,
                    )
            interrupted_commit = (
                run_git(repo, "rev-parse", "--verify", "HEAD").stdout.decode().strip()
            )
            self.assertEqual(store._resolve_ref(repo, candidate_ref, required=False), None)
            recovered = store.commit_candidate(
                "experiment-1",
                "candidate-1",
                "baseline-1",
                baseline.commit,
                files,
                allowlist,
            )
            self.assertEqual(recovered.commit, interrupted_commit)
            self.assertEqual(recovered.parent_commit, baseline.commit)
            self.assertEqual(recovered.changed_paths, ("target/prompts/agent.md",))
            commit_count = run_git(repo, "rev-list", "--all", "--count").stdout.decode().strip()
            self.assertEqual(commit_count, "2")

    def test_candidate_commit_is_idempotent_and_does_not_replace_another_ref(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "snapshots"
            repo = root / "experiment-1"
            store = CandidateGitStore(root)
            allowlist = ("target/prompts/**",)
            baseline = store.commit_candidate(
                "experiment-1",
                "baseline-1",
                None,
                None,
                {"target/prompts/agent.md": "baseline\n"},
                allowlist,
            )
            candidate_files = {"target/prompts/agent.md": "candidate\n"}
            candidate = store.commit_candidate(
                "experiment-1",
                "candidate-1",
                "baseline-1",
                baseline.commit,
                candidate_files,
                allowlist,
            )
            ref_before = store.resolve_candidate_commit("experiment-1", "candidate-1")
            repeated = store.commit_candidate(
                "experiment-1",
                "candidate-1",
                "baseline-1",
                baseline.commit,
                candidate_files,
                allowlist,
            )
            count_before_tampering = run_git(repo, "rev-list", "--all", "--count").stdout
            self.assertEqual(repeated.commit, candidate.commit)
            self.assertEqual(ref_before, candidate.commit)
            self.assertEqual(count_before_tampering.decode().strip(), "2")

            twin = store.commit_candidate(
                "experiment-1",
                "candidate-2",
                "baseline-1",
                baseline.commit,
                candidate_files,
                allowlist,
            )
            self.assertEqual(twin.parent_commit, candidate.parent_commit)
            self.assertEqual(twin.tree_id, candidate.tree_id)
            run_git(repo, "update-ref", store._candidate_ref("candidate-1"), twin.commit)

            with self.assertRaisesRegex(CandidateSnapshotError, "different candidate identity"):
                store.commit_candidate(
                    "experiment-1",
                    "candidate-1",
                    "baseline-1",
                    baseline.commit,
                    candidate_files,
                    allowlist,
                )
            self.assertEqual(
                store.resolve_candidate_commit("experiment-1", "candidate-1"),
                twin.commit,
            )
            self.assertEqual(
                store.resolve_candidate_commit("experiment-1", "candidate-2"),
                twin.commit,
            )

    def test_unreachable_candidate_commit_is_recovered_without_recreating_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "snapshots"
            repo = root / "experiment-1"
            store = CandidateGitStore(root)
            allowlist = ("target/prompts/**",)
            baseline = store.commit_candidate(
                "experiment-1",
                "baseline-1",
                None,
                None,
                {"target/prompts/agent.md": "baseline\n"},
                allowlist,
            )
            candidate_files = {"target/prompts/agent.md": "candidate\n"}
            candidate = store.commit_candidate(
                "experiment-1",
                "candidate-1",
                "baseline-1",
                baseline.commit,
                candidate_files,
                allowlist,
            )

            run_git(repo, "update-ref", "-d", store._candidate_ref("candidate-1"))
            # Move the temporary repo's current branch back to its parent to model a
            # restart after the candidate object was created but before its ref was published.
            run_git(repo, "update-ref", "HEAD", baseline.commit)
            run_git(repo, "reflog", "expire", "--expire=now", "--all")
            self.assertEqual(
                run_git(repo, "rev-parse", "--verify", "HEAD").stdout.decode().strip(),
                baseline.commit,
            )
            unreachable = run_git(
                repo,
                "fsck",
                "--unreachable",
                "--no-reflogs",
                "--no-progress",
            ).stdout
            self.assertIn(candidate.commit.encode(), unreachable)

            with patch.object(
                store,
                "_write_candidate_tree",
                side_effect=AssertionError("recovery must not rewrite candidate contents"),
            ):
                recovered = store.commit_candidate(
                    "experiment-1",
                    "candidate-1",
                    "baseline-1",
                    baseline.commit,
                    candidate_files,
                    allowlist,
                )
            self.assertEqual(recovered.commit, candidate.commit)
            self.assertEqual(
                store.resolve_candidate_commit("experiment-1", "candidate-1"),
                candidate.commit,
            )

    def test_snapshot_rejects_changed_candidate_bytes_and_parent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = CandidateGitStore(Path(temporary) / "snapshots")
            allowlist = ("target/prompts/**",)
            baseline = store.commit_candidate(
                "experiment-1",
                "baseline-1",
                None,
                None,
                {"target/prompts/agent.md": "baseline\n"},
                allowlist,
            )
            candidate_files = {"target/prompts/agent.md": "candidate\n"}
            candidate = store.commit_candidate(
                "experiment-1",
                "candidate-1",
                "baseline-1",
                baseline.commit,
                candidate_files,
                allowlist,
            )
            with self.assertRaisesRegex(CandidateSnapshotError, "content does not match"):
                store.commit_candidate(
                    "experiment-1",
                    "candidate-1",
                    "baseline-1",
                    baseline.commit,
                    {"target/prompts/agent.md": "tampered\n"},
                    allowlist,
                )

            with self.assertRaises(CandidateSnapshotError):
                store.commit_candidate(
                    "experiment-1",
                    "candidate-1",
                    "candidate-1",
                    candidate.commit,
                    candidate_files,
                    allowlist,
                )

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
        env=_git_environment(),
        check=True,
        shell=False,
        capture_output=True,
    )
