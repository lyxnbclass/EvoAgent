from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import time
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from frozen_bundle_support import patch_engine_bundle_factory, prepare_mock_source_bundle

from evoagent.core.config import load_config
from evoagent.core.engine import EvaluationIdentityUnavailableError, EvolutionEngine
from evoagent.core.hashing import canonical_sha256
from evoagent.evaluation.offline_replay import replay_receipt
from evoagent.storage.process_supervision import (
    ProcessSupervisionError,
    is_process_running,
)
from evoagent.storage.source_bundle import (
    SourceBundleError,
    SourceBundleStore,
    build_source_bundle,
    launch_frozen_process,
    verify_loaded_source_bundle,
    verify_source_bundle_file,
)
from evoagent.storage.sqlite_store import (
    EvaluationIdentityIntegrityError,
    SQLiteStore,
    StoreIntegrityError,
)
from evoagent.worker import PersistentWorker

_ROOT = Path(__file__).resolve().parents[1]
_CONFIG = _ROOT / "configs" / "m6-date-parse-hill-climb.yaml"
_SMOKE_CONFIG = _ROOT / "configs" / "m6-date-parse-hc-smoke.yaml"


class SourceBundleTests(unittest.TestCase):
    def test_two_request_smoke_recipe_never_exceeds_its_persisted_request_cap(self) -> None:
        with TemporaryDirectory(prefix="m6-two-request-smoke-") as directory:
            root = Path(directory)
            database = root / "smoke.sqlite3"
            _source_root, payload = prepare_mock_source_bundle(root, database)
            config = load_config(_SMOKE_CONFIG)
            with SQLiteStore(database) as store:
                with patch_engine_bundle_factory(payload):
                    experiment_id = EvolutionEngine(store).create_experiment(config)
                job = self._enqueue_job(store, experiment_id)
                with TemporaryDirectory(prefix="m6-smoke-candidate-root-") as candidate_root:
                    with patch.dict(
                        os.environ,
                        {
                            "EVOAGENT_ALLOW_REAL": "0",
                            "EVOAGENT_TEST_CANDIDATE_ROOT": candidate_root,
                        },
                    ):
                        worker = PersistentWorker(
                            store,
                            worker_id="m6-two-request-smoke-worker",
                            allow_real=True,
                        )
                        self.assertEqual(worker.poll_once(), job.job_id)
                requests = store.list_provider_requests(experiment_id)
                attempts = store.list_attempts(experiment_id)
                self.assertEqual(store.get_job(job.job_id).status.value, "completed")
                self.assertEqual(len(requests), 2)
                self.assertLessEqual(len(requests), config.budgets.max_provider_requests)
                self.assertEqual(len(attempts), 3)
                self.assertLessEqual(len(attempts), config.budgets.max_attempts)
                self.assertTrue(all(item.status.value == "succeeded" for item in requests))
                self.assertEqual(store.count_provider_requests(experiment_id), 2)

    def test_bundle_rejects_casefold_conflicting_zip_paths(self) -> None:
        payload = build_source_bundle(_ROOT)
        source = zipfile.ZipFile(io.BytesIO(payload.archive), mode="r")
        output = io.BytesIO()
        with source, zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_STORED) as rebuilt:
            first_source = next(name for name in source.namelist() if name.startswith("evoagent/"))
            for item in source.infolist():
                content = source.read(item.filename)
                rebuilt.writestr(item, content)
                if item.filename == first_source:
                    rebuilt.writestr(item.filename.swapcase(), content)
        archive_bytes = output.getvalue()
        with TemporaryDirectory(prefix="m6-casefold-zip-") as directory:
            archive_path = Path(directory) / "casefold.zip"
            archive_path.write_bytes(archive_bytes)
            with self.assertRaisesRegex(SourceBundleError, "member list"):
                verify_source_bundle_file(
                    archive_path,
                    expected_digest="sha256:" + hashlib.sha256(archive_bytes).hexdigest(),
                    expected_manifest_digest=payload.manifest_digest,
                )

    def test_bundle_rejects_symlink_and_other_non_regular_zip_members(self) -> None:
        payload = build_source_bundle(_ROOT)
        with zipfile.ZipFile(io.BytesIO(payload.archive), mode="r") as source:
            members = source.infolist()
            target = next(item for item in members if item.filename.endswith("/__init__.py"))
            original = source.read(target.filename)
            for file_type in (stat.S_IFLNK, stat.S_IFIFO):
                with self.subTest(file_type=file_type):
                    output = io.BytesIO()
                    with zipfile.ZipFile(
                        output, mode="w", compression=zipfile.ZIP_STORED
                    ) as rebuilt:
                        for item in members:
                            copied = zipfile.ZipInfo(item.filename, item.date_time)
                            copied.compress_type = item.compress_type
                            copied.create_system = item.create_system
                            copied.external_attr = item.external_attr
                            if item.filename == target.filename:
                                copied.external_attr = (file_type | 0o777) << 16
                            content = (
                                original
                                if item.filename == target.filename
                                else source.read(item.filename)
                            )
                            rebuilt.writestr(
                                copied,
                                content,
                            )
                    archive_bytes = output.getvalue()
                    with TemporaryDirectory(prefix="m6-special-zip-") as directory:
                        archive_path = Path(directory) / "special.zip"
                        archive_path.write_bytes(archive_bytes)
                        with self.assertRaisesRegex(SourceBundleError, "non-regular"):
                            verify_source_bundle_file(
                                archive_path,
                                expected_digest=(
                                    "sha256:" + hashlib.sha256(archive_bytes).hexdigest()
                                ),
                                expected_manifest_digest=payload.manifest_digest,
                            )

    def test_bundle_contains_import_closure_and_tracks_mutable_dependencies(self) -> None:
        with TemporaryDirectory(prefix="m6-source-identity-") as directory:
            source_root = Path(directory) / "source"
            source_root.mkdir()
            shutil.copytree(_ROOT / "evoagent", source_root / "evoagent")
            initial = build_source_bundle(source_root)
            files = {item.path: item.source_digest for item in initial.files}
            expected = {
                "evoagent/evaluation/fake.py",
                "evoagent/core/mutation.py",
                "evoagent/storage/sqlite_store.py",
                "evoagent/evaluation/offline_replay.py",
            }
            self.assertTrue(expected.issubset(files))
            self.assertEqual(
                tuple(item.path for item in initial.files),
                tuple(sorted(files)),
            )

            for relative_path in (
                "evoagent/evaluation/fake.py",
                "evoagent/core/mutation.py",
            ):
                path = source_root / relative_path
                original = path.read_bytes()
                path.write_bytes(original + b"\n# frozen source mutation\n")
                changed = build_source_bundle(source_root)
                self.assertNotEqual(changed.digest, initial.digest)
                self.assertNotEqual(
                    {item.path: item.source_digest for item in changed.files}[relative_path],
                    files[relative_path],
                )
                path.write_bytes(original)

    def test_bundle_archive_is_deterministic_and_subprocess_loads_only_zip_modules(self) -> None:
        with TemporaryDirectory(prefix="m6-source-load-") as directory:
            root = Path(directory)
            bundle_store = SourceBundleStore.for_database(root / "audit.sqlite3")
            first = bundle_store.build_and_publish(_ROOT)
            second = build_source_bundle(_ROOT)
            self.assertEqual(first.digest, second.digest)
            bundle_path = bundle_store.verify(
                digest=first.digest,
                manifest_digest=first.manifest_digest,
                files=first.files,
            )
            result = launch_frozen_process(
                bundle_path=bundle_path,
                bundle_digest=first.digest,
                manifest_digest=first.manifest_digest,
                mode="replay",
                arguments=(str(root / "missing.sqlite3"), "sha256:" + "0" * 64),
                env={"EVOAGENT_ALLOW_REAL": "0"},
                timeout_seconds=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["status"], "unavailable")
            self.assertEqual(payload["reason"], "database_unavailable")

    def test_loaded_worktree_module_is_rejected_for_a_different_bundle(self) -> None:
        with TemporaryDirectory(prefix="m6-wrong-import-") as directory:
            store = SourceBundleStore.for_database(Path(directory) / "wrong.sqlite3")
            payload = store.build_and_publish(_ROOT)
            bundle_path = store.path_for_digest(payload.digest)
            with self.assertRaises(SourceBundleError):
                verify_loaded_source_bundle(
                    expected_digest=payload.digest,
                    expected_manifest_digest=payload.manifest_digest,
                    bundle_path=bundle_path,
                )

    def test_frozen_worker_and_replay_keep_package_a_after_worktree_b_and_insert_race(self) -> None:
        with TemporaryDirectory(prefix="m6-frozen-execution-") as directory:
            root = Path(directory)
            database = root / "run.sqlite3"
            source_root, payload = prepare_mock_source_bundle(
                root,
                database,
                mutate_worktree_before_receipt_insert=True,
            )
            adapter_path = source_root / "evoagent" / "_frozen_test_adapter.py"
            package_a = adapter_path.read_bytes()
            config = _config_with_mock_image_digest()

            with SQLiteStore(database) as store:
                with patch_engine_bundle_factory(payload):
                    experiment_id = EvolutionEngine(store).create_experiment(config)
                job, created = store.enqueue_job(
                    experiment_id,
                    operation="run",
                    idempotency_key="frozen-bundle-a-job",
                    request_fingerprint=canonical_sha256({"frozen-bundle": "a"}),
                )
                self.assertTrue(created)

                # Model a normal developer edit after creation. The certification hook
                # edits the same temp worktree again after bundle A was verified.
                adapter_path.write_text("# Worktree version B before execution\n", encoding="utf-8")
                mutation_target = root / "receipt-insert-race.txt"
                frozen_pid_file = root / "frozen-worker-pid.txt"
                with TemporaryDirectory(prefix="m6-candidate-root-") as candidate_root:
                    child_env = {
                        "EVOAGENT_ALLOW_REAL": "0",
                        "EVOAGENT_TEST_CANDIDATE_ROOT": candidate_root,
                    }
                    os.environ.pop("EVOAGENT_PROVIDER_API_KEY", None)
                    with patch.dict(
                        os.environ,
                        {
                            **child_env,
                            "EVOAGENT_TEST_WORKTREE_MUTATION_TARGET": str(mutation_target),
                            "EVOAGENT_TEST_PROVIDER_PID_FILE": str(frozen_pid_file),
                        },
                    ):
                        worker = PersistentWorker(
                            store,
                            worker_id="source-bundle-a-worker",
                            allow_real=True,
                        )
                        self.assertEqual(worker.poll_once(), job.job_id)
                self.assertEqual(
                    store.get_job(job.job_id).status.value,
                    "completed",
                    store.get_job(job.job_id).error,
                )

                self.assertEqual(
                    mutation_target.read_text(encoding="utf-8"),
                    "# Worktree version B\n",
                )
                self.assertNotEqual(adapter_path.read_bytes(), package_a)
                self.assertEqual(store.get_job(job.job_id).status.value, "completed")
                frozen_pid = int(frozen_pid_file.read_text(encoding="ascii"))
                self.assertFalse(is_process_running(frozen_pid))
                checkpoint = store.get_experiment(experiment_id)
                self.assertEqual(
                    checkpoint.evaluation_identity.source_bundle_digest,
                    payload.digest,
                )
                certifications = store.list_certifications(experiment_id)
                self.assertTrue(certifications)
                for item in certifications:
                    self.assertEqual(
                        item.evaluation.evaluation_identity,
                        checkpoint.evaluation_identity,
                    )
                    self.assertEqual(item.evaluation.receipt_version, 4)
                request_count = store.count_provider_requests(experiment_id)
                self.assertGreater(request_count, 0)
                receipt_digest = certifications[0].evaluation.receipt_digest

            replay = replay_receipt(database, receipt_digest)
            self.assertEqual(replay.status, "consistent", replay.reason)
            self.assertEqual(replay.original_score, replay.replayed_score)
            with SQLiteStore(database) as store:
                self.assertEqual(store.count_provider_requests(experiment_id), request_count)
            bundle_path = SourceBundleStore.for_database(database).path_for_digest(payload.digest)
            bundle_path.chmod(stat.S_IWRITE)
            bundle_path.unlink()
            unavailable = replay_receipt(database, receipt_digest)
            self.assertEqual(unavailable.status, "unavailable")
            self.assertEqual(unavailable.reason, "frozen_source_bundle_unavailable")

    def test_hard_stopped_dispatched_request_is_unknown_and_not_retried(self) -> None:
        with TemporaryDirectory(prefix="m6-worker-hard-stop-") as directory:
            root = Path(directory)
            database = root / "hard-stop.sqlite3"
            _source_root, payload = prepare_mock_source_bundle(root, database)
            with SQLiteStore(database) as store:
                with patch_engine_bundle_factory(payload):
                    experiment_id = EvolutionEngine(store).create_experiment(
                        _config_with_mock_image_digest()
                    )
                job = self._enqueue_job(store, experiment_id)

            started = root / "provider-started.txt"
            provider_pid = root / "provider-pid.txt"
            grandchild_pid = root / "grandchild-pid.txt"
            hold_file = root / "provider-release.txt"
            cleanup_marker = root / "cleanup-verified.txt"
            environment = {
                "EVOAGENT_ALLOW_REAL": "0",
                "EVOAGENT_TEST_CANDIDATE_ROOT": str(root / "candidate-git"),
                "EVOAGENT_TEST_HOLD_PROVIDER_FILE": str(hold_file),
                "EVOAGENT_TEST_PROVIDER_STARTED_FILE": str(started),
                "EVOAGENT_TEST_PROVIDER_PID_FILE": str(provider_pid),
                "EVOAGENT_TEST_GRANDCHILD_PID_FILE": str(grandchild_pid),
                "EVOAGENT_TEST_CLEANUP_MARKER": str(cleanup_marker),
            }
            outer = self._start_outer_worker(database, job.job_id, environment)
            try:
                self._wait_for_file(started, timeout=15)
                self._wait_for_dispatched_request(database, experiment_id, timeout=5)
                with SQLiteStore(database) as store:
                    before_stop = store.list_provider_requests(experiment_id)
                    self.assertEqual(len(before_stop), 1)
                    self.assertIsNotNone(before_stop[0].dispatched_at)
                    self.assertEqual(before_stop[0].status.value, "reserved")
                    print(
                        "dispatch ledger before forced stop: requests=1 status=reserved "
                        "dispatched=true"
                    )
                pids = (
                    int(provider_pid.read_text(encoding="ascii")),
                    int(grandchild_pid.read_text(encoding="ascii")),
                )
                outer_pid = outer.pid
                outer.kill()
                outer.wait(timeout=5)
                print(
                    f"forced stop outer Worker exited: pid={outer_pid} "
                    f"returncode={outer.returncode}; frozen_worker_and_grandchild={pids}"
                )
                self._assert_processes_stopped(pids)
            finally:
                self._kill_outer_if_running(outer)

            cleanup_marker.unlink(missing_ok=True)
            with SQLiteStore(database) as store:
                with store._transaction():
                    store._connection.execute(
                        "UPDATE jobs SET lease_expires_at = ? WHERE job_id = ?",
                        ("2000-01-01T00:00:00+00:00", job.job_id),
                    )
            recovery_environment = {
                key: value
                for key, value in environment.items()
                if key not in {
                    "EVOAGENT_TEST_HOLD_PROVIDER_FILE",
                    "EVOAGENT_TEST_PROVIDER_STARTED_FILE",
                    "EVOAGENT_TEST_PROVIDER_PID_FILE",
                    "EVOAGENT_TEST_GRANDCHILD_PID_FILE",
                }
            }
            recovery = self._start_outer_worker(database, job.job_id, recovery_environment)
            try:
                recovery.wait(timeout=20)
                self.assertEqual(recovery.returncode, 0)
            finally:
                self._kill_outer_if_running(recovery)
            self.assertTrue(cleanup_marker.exists())
            with SQLiteStore(database) as store:
                requests = store.list_provider_requests(experiment_id)
                self.assertEqual(len(requests), 1)
                self.assertTrue(requests[0].outcome_unknown)
                self.assertIsNone(requests[0].input_tokens)
                self.assertIsNone(requests[0].output_tokens)
                self.assertEqual(store.count_provider_requests(experiment_id), 1)
                self.assertEqual(store.get_job(job.job_id).status.value, "failed")
                print(
                    "dispatch ledger after recovery: requests=1 outcome_unknown=true "
                    "retry_requests=0"
                )

    def test_hard_stopped_worker_before_dispatch_leaves_no_provider_request(self) -> None:
        with TemporaryDirectory(prefix="m6-worker-pre-dispatch-stop-") as directory:
            root = Path(directory)
            database = root / "pre-dispatch.sqlite3"
            _source_root, payload = prepare_mock_source_bundle(root, database)
            with SQLiteStore(database) as store:
                with patch_engine_bundle_factory(payload):
                    experiment_id = EvolutionEngine(store).create_experiment(
                        _config_with_mock_image_digest()
                    )
                job = self._enqueue_job(store, experiment_id)

            validation_started = root / "validation-started.txt"
            validation_hold = root / "validation-release.txt"
            environment = {
                "EVOAGENT_ALLOW_REAL": "0",
                "EVOAGENT_TEST_CANDIDATE_ROOT": str(root / "candidate-git"),
                "EVOAGENT_TEST_HOLD_VALIDATION_FILE": str(validation_hold),
                "EVOAGENT_TEST_VALIDATION_STARTED_FILE": str(validation_started),
                "EVOAGENT_TEST_CLEANUP_MARKER": str(root / "cleanup.txt"),
            }
            outer = self._start_outer_worker(database, job.job_id, environment)
            try:
                self._wait_for_file(validation_started, timeout=15)
                frozen_pid = int(validation_started.read_text(encoding="ascii"))
                outer_pid = outer.pid
                outer.kill()
                outer.wait(timeout=5)
                self._assert_processes_stopped((frozen_pid,))
                print(
                    f"pre-dispatch stop exited: outer_pid={outer_pid} "
                    f"returncode={outer.returncode}; frozen_worker_pid={frozen_pid} "
                    "provider_requests=0"
                )
            finally:
                self._kill_outer_if_running(outer)
            time.sleep(0.1)
            with SQLiteStore(database) as store:
                self.assertEqual(store.count_provider_requests(experiment_id), 0)
                self.assertEqual(store.list_provider_requests(experiment_id), ())

    def test_hard_stopped_worker_after_usage_settlement_preserves_tokens(self) -> None:
        with TemporaryDirectory(prefix="m6-worker-settled-stop-") as directory:
            root = Path(directory)
            database = root / "settled-stop.sqlite3"
            _source_root, payload = prepare_mock_source_bundle(root, database)
            with SQLiteStore(database) as store:
                with patch_engine_bundle_factory(payload):
                    experiment_id = EvolutionEngine(store).create_experiment(
                        _config_with_mock_image_digest()
                    )
                job = self._enqueue_job(store, experiment_id)

            score_started = root / "score-started.txt"
            score_hold = root / "score-release.txt"
            provider_pid = root / "provider-pid.txt"
            environment = {
                "EVOAGENT_ALLOW_REAL": "0",
                "EVOAGENT_TEST_CANDIDATE_ROOT": str(root / "candidate-git"),
                "EVOAGENT_TEST_HOLD_SCORE_FILE": str(score_hold),
                "EVOAGENT_TEST_SCORE_STARTED_FILE": str(score_started),
                "EVOAGENT_TEST_PROVIDER_PID_FILE": str(provider_pid),
                "EVOAGENT_TEST_CLEANUP_MARKER": str(root / "cleanup.txt"),
            }
            outer = self._start_outer_worker(database, job.job_id, environment)
            try:
                self._wait_for_file(score_started, timeout=15)
                with SQLiteStore(database) as store:
                    request = store.list_provider_requests(experiment_id)[0]
                    self.assertEqual(request.status.value, "succeeded")
                    self.assertEqual((request.input_tokens, request.output_tokens), (120, 80))
                frozen_pid = int(provider_pid.read_text(encoding="ascii"))
                outer_pid = outer.pid
                outer.kill()
                outer.wait(timeout=5)
                self._assert_processes_stopped((frozen_pid,))
                print(
                    f"post-settlement stop exited: outer_pid={outer_pid} "
                    f"returncode={outer.returncode}; frozen_worker_pid={frozen_pid}"
                )
            finally:
                self._kill_outer_if_running(outer)
            with SQLiteStore(database) as store:
                with store._transaction():
                    store._connection.execute(
                        "UPDATE jobs SET lease_expires_at = ? WHERE job_id = ?",
                        ("2000-01-01T00:00:00+00:00", job.job_id),
                    )
            recovery_environment = {
                key: value
                for key, value in environment.items()
                if key not in {
                    "EVOAGENT_TEST_HOLD_SCORE_FILE",
                    "EVOAGENT_TEST_SCORE_STARTED_FILE",
                    "EVOAGENT_TEST_PROVIDER_PID_FILE",
                }
            }
            recovery = self._start_outer_worker(database, job.job_id, recovery_environment)
            try:
                recovery.wait(timeout=20)
                self.assertEqual(recovery.returncode, 0)
            finally:
                self._kill_outer_if_running(recovery)
            with SQLiteStore(database) as store:
                request = store.list_provider_requests(experiment_id)[0]
                self.assertEqual(request.status.value, "succeeded")
                self.assertEqual((request.input_tokens, request.output_tokens), (120, 80))
                self.assertEqual(store.count_provider_requests(experiment_id), 1)
                self.assertEqual(store.get_job(job.job_id).status.value, "failed")
                print(
                    "settled ledger after recovery: requests=1 status=succeeded "
                    "input_tokens=120 output_tokens=80 retry_requests=0"
                )

    def test_corrupt_bundle_fails_before_worker_claim_or_attempt(self) -> None:
        with TemporaryDirectory(prefix="m6-corrupt-bundle-") as directory:
            root = Path(directory)
            database = root / "corrupt.sqlite3"
            _source_root, payload = prepare_mock_source_bundle(root, database)
            config = _config_with_mock_image_digest()
            with SQLiteStore(database) as store:
                with patch_engine_bundle_factory(payload):
                    experiment_id = EvolutionEngine(store).create_experiment(config)
                job, _created = store.enqueue_job(
                    experiment_id,
                    operation="run",
                    idempotency_key="corrupt-source-bundle-job",
                    request_fingerprint=canonical_sha256({"corrupt": True}),
                )
                bundle_path = SourceBundleStore.for_database(database).path_for_digest(
                    payload.digest
                )
                bundle_path.chmod(stat.S_IWRITE)
                bundle_path.write_bytes(bundle_path.read_bytes()[:-1] + b"x")

                with self.assertRaises(SourceBundleError):
                    PersistentWorker(
                        store,
                        worker_id="corrupt-source-bundle-worker",
                        allow_real=True,
                    ).poll_once()
                self.assertEqual(store.get_job(job.job_id).status.value, "queued")
                self.assertEqual(store.list_attempts(experiment_id), ())
                self.assertEqual(store.count_provider_requests(experiment_id), 0)

    def test_supervisor_association_failure_leaves_job_queued_without_requests(self) -> None:
        with TemporaryDirectory(prefix="m6-supervisor-fail-closed-") as directory:
            root = Path(directory)
            database = root / "supervisor-failure.sqlite3"
            _source_root, payload = prepare_mock_source_bundle(root, database)
            with SQLiteStore(database) as store:
                with patch_engine_bundle_factory(payload):
                    experiment_id = EvolutionEngine(store).create_experiment(
                        _config_with_mock_image_digest()
                    )
                job = self._enqueue_job(store, experiment_id)
                with patch(
                    "evoagent.worker.launch_frozen_process",
                    side_effect=ProcessSupervisionError(
                        "injected Job Object association failure"
                    ),
                ):
                    with self.assertRaisesRegex(ProcessSupervisionError, "association"):
                        PersistentWorker(
                            store,
                            worker_id="supervisor-fail-closed-worker",
                            allow_real=True,
                        ).poll_once()

                self.assertEqual(store.get_job(job.job_id).status.value, "queued")
                self.assertEqual(store.list_attempts(experiment_id), ())
                self.assertEqual(store.list_provider_requests(experiment_id), ())
                self.assertEqual(store.count_provider_requests(experiment_id), 0)
                self.assertEqual(store.certification_count(experiment_id), 0)

    @staticmethod
    def _enqueue_job(store: SQLiteStore, experiment_id: str):
        return store.enqueue_job(
            experiment_id,
            operation="run",
            idempotency_key="worker-lifecycle-job",
            request_fingerprint=canonical_sha256({"worker-lifecycle": True}),
        )[0]

    @staticmethod
    def _start_outer_worker(
        database: Path,
        job_id: str,
        extra_environment: dict[str, str],
    ) -> subprocess.Popen[bytes]:
        worker_script = (
            "import sys; from evoagent.storage.sqlite_store import SQLiteStore; "
            "from evoagent.worker import PersistentWorker; "
            "store=SQLiteStore(sys.argv[1]); "
            "worker=PersistentWorker(store, worker_id='m6-process-lifecycle-worker', "
            "allow_real=True); worker.poll_once(); store.close()"
        )
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("GIT_CONFIG_") and key != "EVOAGENT_PROVIDER_API_KEY"
        }
        environment.update(extra_environment)
        return subprocess.Popen(
            [sys.executable, "-c", worker_script, str(database), job_id],
            cwd=_ROOT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    @staticmethod
    def _wait_for_file(path: Path, *, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.025)
        if not path.exists():
            raise AssertionError(f"timed out waiting for {path.name}")

    @classmethod
    def _wait_for_dispatched_request(
        cls,
        database: Path,
        experiment_id: str,
        *,
        timeout: float,
    ) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with SQLiteStore(database) as store:
                if store.count_provider_requests(experiment_id) > 0:
                    requests = store.list_provider_requests(experiment_id)
                    if requests[0].dispatched_at is not None:
                        return
            time.sleep(0.025)
        raise AssertionError("provider dispatch was not persisted before the timeout")

    @classmethod
    def _assert_processes_stopped(cls, process_ids: tuple[int, ...]) -> None:
        deadline = time.monotonic() + 5
        while any(is_process_running(pid) for pid in process_ids) and time.monotonic() < deadline:
            time.sleep(0.025)
        alive = tuple(pid for pid in process_ids if is_process_running(pid))
        if alive:
            cls._terminate_processes(alive)
            raise AssertionError(f"supervised child processes remain alive: {alive}")
        print(f"processes verified exited: pids={process_ids}")

    @staticmethod
    def _kill_outer_if_running(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)

    @staticmethod
    def _terminate_processes(process_ids: tuple[int, ...]) -> None:
        for process_id in process_ids:
            if not is_process_running(process_id):
                continue
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process_id), "/T", "/F"],
                    check=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            else:
                os.kill(process_id, 9)

    def test_bundle_corruption_after_dispatch_preserves_request_and_blocks_retry(self) -> None:
        with TemporaryDirectory(prefix="m6-dispatched-bundle-error-") as directory:
            root = Path(directory)
            database = root / "dispatched.sqlite3"
            _source_root, payload = prepare_mock_source_bundle(root, database)
            config = _config_with_mock_image_digest()
            with SQLiteStore(database) as store:
                with patch_engine_bundle_factory(payload):
                    experiment_id = EvolutionEngine(store).create_experiment(config)
                job, _created = store.enqueue_job(
                    experiment_id,
                    operation="run",
                    idempotency_key="dispatched-source-error-job",
                    request_fingerprint=canonical_sha256({"dispatched": True}),
                )
                with TemporaryDirectory(prefix="m6-candidate-root-") as candidate_root:
                    with patch.dict(
                        os.environ,
                        {
                            "EVOAGENT_ALLOW_REAL": "0",
                            "EVOAGENT_TEST_CANDIDATE_ROOT": candidate_root,
                            "EVOAGENT_TEST_CORRUPT_BUNDLE_AFTER_REQUEST": "1",
                        },
                    ):
                        worker = PersistentWorker(
                            store,
                            worker_id="dispatched-source-error-worker",
                            allow_real=True,
                        )
                        self.assertEqual(worker.poll_once(), job.job_id)

                self.assertEqual(store.get_job(job.job_id).status.value, "failed")
                attempts = store.list_attempts(experiment_id)
                requests = store.list_provider_requests(experiment_id)
                self.assertEqual(len(attempts), 1)
                self.assertEqual(attempts[0].status.value, "failed")
                self.assertEqual(len(requests), 1)
                self.assertEqual(requests[0].status.value, "succeeded")
                self.assertFalse(requests[0].outcome_unknown)
                self.assertEqual(store.certification_count(experiment_id), 0)
                error = store.get_job(job.job_id).error
                self.assertIsNotNone(error)
                self.assertIn("category=source_bundle_integrity", error or "")
                self.assertEqual(worker.poll_once(), None)
                self.assertEqual(store.count_provider_requests(experiment_id), 1)

    def test_old_identity_v2_is_rejected_before_enqueue_or_worker_recovery(self) -> None:
        with TemporaryDirectory(prefix="m6-legacy-identity-") as directory:
            database = Path(directory) / "legacy.sqlite3"
            config = _config_with_mock_image_digest()
            with SQLiteStore(database) as store:
                experiment_id = EvolutionEngine(store).create_experiment(config)
                job, _created = store.enqueue_job(
                    experiment_id,
                    operation="run",
                    idempotency_key="legacy-identity-job",
                    request_fingerprint=canonical_sha256({"job": "legacy"}),
                )
                checkpoint = store.get_experiment(experiment_id)
                assert checkpoint.evaluation_identity is not None
                old_identity = checkpoint.evaluation_identity.model_copy(
                    update={"manifest_version": "evoagent-evaluation-identity-v2"}
                )
                old_checkpoint = replace(checkpoint, evaluation_identity=old_identity)

                with patch.object(store, "get_experiment", return_value=old_checkpoint):
                    with self.assertRaises(StoreIntegrityError):
                        store.enqueue_job(
                            experiment_id,
                            operation="resume",
                            idempotency_key="legacy-identity-resume",
                            request_fingerprint=canonical_sha256({"job": "resume"}),
                        )
                self.assertEqual(store.get_job(job.job_id).status.value, "queued")

                recover = unittest.mock.Mock(wraps=store.reconcile_expired_jobs)
                claim = unittest.mock.Mock(wraps=store.claim_next_job)
                with (
                    patch.object(store, "get_experiment", return_value=old_checkpoint),
                    patch.object(store, "reconcile_expired_jobs", recover),
                    patch.object(store, "claim_next_job", claim),
                ):
                    with self.assertRaises(EvaluationIdentityUnavailableError):
                        PersistentWorker(
                            store,
                            worker_id="legacy-identity-worker",
                            allow_real=True,
                        ).poll_once()
                recover.assert_not_called()
                claim.assert_not_called()
                self.assertEqual(store.get_job(job.job_id).status.value, "queued")
                self.assertEqual(store.list_attempts(experiment_id), ())

                with store._transaction():
                    store._connection.execute(
                        "INSERT INTO worker_instances "
                        "(worker_id, process_id, status, last_seen_at) "
                        "VALUES ('stale-worker', ?, 'working', '2000-01-01T00:00:00+00:00')",
                        (os.getpid(),),
                    )
                    store._connection.execute(
                        "UPDATE jobs SET status = 'running', worker_id = 'stale-worker', "
                        "lease_token = 'stale-token', heartbeat_at = '2000-01-01T00:00:00+00:00', "
                        "lease_expires_at = '2000-01-01T00:00:00+00:00' "
                        "WHERE job_id = ?",
                        (job.job_id,),
                    )
                with patch.object(store, "get_experiment", return_value=old_checkpoint):
                    with self.assertRaises(EvaluationIdentityIntegrityError):
                        store.reconcile_expired_jobs(
                            now="2026-11-30T00:00:00+00:00",
                            experiment_id=experiment_id,
                        )
                self.assertEqual(store.get_job(job.job_id).status.value, "running")
                self.assertEqual(store.list_attempts(experiment_id), ())

    def test_expired_real_lease_cannot_recover_while_recorded_worker_pid_is_alive(self) -> None:
        with TemporaryDirectory(prefix="m6-live-owner-block-") as directory:
            database = Path(directory) / "live-owner.sqlite3"
            config = _config_with_mock_image_digest()
            with SQLiteStore(database) as store:
                experiment_id = EvolutionEngine(store).create_experiment(config)
                job = self._enqueue_job(store, experiment_id)
                with store._transaction():
                    store._connection.execute(
                        "INSERT INTO worker_instances "
                        "(worker_id, process_id, status, last_seen_at) "
                        "VALUES ('live-real-worker', ?, 'working', '2000-01-01T00:00:00+00:00')",
                        (os.getpid(),),
                    )
                    store._connection.execute(
                        "UPDATE jobs SET status = 'running', worker_id = 'live-real-worker', "
                        "lease_token = 'live-owner-token', heartbeat_at = ?, "
                        "lease_expires_at = ? WHERE job_id = ?",
                        (
                            "2000-01-01T00:00:00+00:00",
                            "2000-01-01T00:00:00+00:00",
                            job.job_id,
                        ),
                    )
                # This assertion isolates the process-liveness guard. In production
                # the recovery runs inside the frozen ZIP child; this unit test runs
                # in the source-tree pytest process, so only the identity preflight
                # is bypassed here (the bundle path is independently tested above).
                with (
                    patch(
                        "evoagent.storage.sqlite_store.verify_current_evaluation_identity",
                        return_value=None,
                    ),
                    self.assertRaisesRegex(
                        StoreIntegrityError, "process tree is still active"
                    ),
                ):
                    store.reconcile_expired_jobs(experiment_id=experiment_id)
                self.assertEqual(store.get_job(job.job_id).status.value, "running")


def _config_with_mock_image_digest():
    config = load_config(_CONFIG)
    runtime = config.evaluation.runtime.model_copy(
        update={"container_image_digest": "sha256:" + "a" * 64}
    )
    evaluation = config.evaluation.model_copy(update={"runtime": runtime})
    return config.model_copy(update={"evaluation": evaluation})


if __name__ == "__main__":
    unittest.main()
