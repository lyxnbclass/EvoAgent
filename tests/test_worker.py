from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from evoagent.core.config import hash_inputs
from evoagent.core.contracts import AttemptStatus, JobStatus
from evoagent.core.engine import CooperativeCancellation, EvolutionEngine, SimulatedInterruption
from evoagent.core.engine_contracts import EvolutionState
from evoagent.core.hashing import canonical_sha256
from evoagent.fixtures import demo_experiment
from evoagent.storage.sqlite_store import (
    ExperimentCheckpoint,
    JobLeaseLostError,
    SQLiteStore,
    StoredJob,
    StoreIntegrityError,
)
from evoagent.worker import PersistentWorker


class PersistentSQLiteWorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = TemporaryDirectory()
        self.database = Path(self._temporary_directory.name) / "worker.sqlite3"
        self.store = SQLiteStore(self.database)
        config = demo_experiment()
        manifest_hash, comparability_key = hash_inputs(config)
        self.experiment_id = self.store.create_experiment(
            config,
            manifest_hash,
            comparability_key,
        )

    def tearDown(self) -> None:
        self.store.close()
        self._temporary_directory.cleanup()

    def test_schema_v8_migrates_to_durable_job_tables(self) -> None:
        self.store._connection.execute("DROP TABLE job_requests")
        self.store._connection.execute("DROP TABLE jobs")
        self.store._connection.execute("DROP TABLE worker_instances")
        self.store._connection.execute("PRAGMA user_version = 8")
        self.store.close()

        with SQLiteStore(self.database) as migrated:
            version = migrated._connection.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(version, 15)
            self.assertIsNotNone(
                migrated._connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='jobs'"
                ).fetchone()
            )
            self.assertIsNotNone(
                migrated._connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='job_requests'"
                ).fetchone()
            )

        self.store = SQLiteStore(self.database)

    def test_schema_v9_migration_preserves_idempotency_records(self) -> None:
        job = self._enqueue()
        self.store._connection.execute("DROP TABLE job_requests")
        self.store._connection.execute("PRAGMA user_version = 9")
        self.store.close()

        with SQLiteStore(self.database) as migrated:
            version = migrated._connection.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(version, 15)
            request = migrated._connection.execute(
                "SELECT job_id, request_fingerprint FROM job_requests "
                "WHERE idempotency_key = ?",
                (job.idempotency_key,),
            ).fetchone()
            self.assertEqual(request["job_id"], job.job_id)
            self.assertEqual(request["request_fingerprint"], job.request_fingerprint)

        self.store = SQLiteStore(self.database)

    def test_schema_v10_migration_adds_lease_tokens(self) -> None:
        self.store._connection.execute("ALTER TABLE jobs DROP COLUMN lease_token")
        self.store._connection.execute("PRAGMA user_version = 10")
        self.store.close()

        with SQLiteStore(self.database) as migrated:
            version = migrated._connection.execute("PRAGMA user_version").fetchone()[0]
            columns = {
                str(row["name"])
                for row in migrated._connection.execute("PRAGMA table_info(jobs)")
            }
            self.assertEqual(version, 15)
            self.assertIn("lease_token", columns)

        self.store = SQLiteStore(self.database)

    def test_schema_v12_migration_adds_provider_request_ledger(self) -> None:
        for trigger in (
            "provider_request_insert_guard",
            "provider_request_identity_immutable",
            "provider_request_status_transition_guard",
            "provider_request_no_delete",
        ):
            self.store._connection.execute(f"DROP TRIGGER IF EXISTS {trigger}")
        self.store._connection.execute("DROP TABLE provider_requests")
        self.store._connection.execute("PRAGMA user_version = 12")
        self.store.close()

        with SQLiteStore(self.database) as migrated:
            version = migrated._connection.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(version, 15)
            self.assertIsNotNone(
                migrated._connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name='provider_requests'"
                ).fetchone()
            )

        self.store = SQLiteStore(self.database)

    def test_schema_v13_migration_adds_request_reservation_and_recovery_fields(self) -> None:
        for trigger in (
            "provider_request_insert_guard",
            "provider_request_identity_immutable",
            "provider_request_status_transition_guard",
            "provider_request_no_delete",
        ):
            self.store._connection.execute(f"DROP TRIGGER IF EXISTS {trigger}")
        for column in (
            "outcome_unknown",
            "dispatched_at",
            "output_token_limit",
            "input_token_reserve",
        ):
            self.store._connection.execute(
                f"ALTER TABLE provider_requests DROP COLUMN {column}"
            )
        self.store._connection.execute("PRAGMA user_version = 13")
        self.store.close()

        with SQLiteStore(self.database) as migrated:
            version = migrated._connection.execute("PRAGMA user_version").fetchone()[0]
            columns = {
                str(row["name"])
                for row in migrated._connection.execute("PRAGMA table_info(provider_requests)")
            }
            self.assertEqual(version, 15)
            self.assertTrue(
                {"input_token_reserve", "output_token_limit", "dispatched_at", "outcome_unknown"}
                <= columns
            )

        self.store = SQLiteStore(self.database)

    def test_enqueue_is_idempotent_and_rejects_key_reuse_with_new_body(self) -> None:
        fingerprint = canonical_sha256({"operation": "run", "experiment_id": self.experiment_id})
        first, created = self.store.enqueue_job(
            self.experiment_id,
            operation="run",
            idempotency_key="run-once",
            request_fingerprint=fingerprint,
        )
        repeated, repeated_created = self.store.enqueue_job(
            self.experiment_id,
            operation="run",
            idempotency_key="run-once",
            request_fingerprint=fingerprint,
        )
        self.assertTrue(created)
        self.assertFalse(repeated_created)
        self.assertEqual(first.job_id, repeated.job_id)
        self.assertEqual(first.status, JobStatus.QUEUED)

        with self.assertRaises(StoreIntegrityError):
            self.store.enqueue_job(
                self.experiment_id,
                operation="resume",
                idempotency_key="run-once",
                request_fingerprint=canonical_sha256({"operation": "resume"}),
            )
        with self.assertRaises(StoreIntegrityError):
            self.store.enqueue_job(
                self.experiment_id,
                operation="run",
                idempotency_key="another-key",
                request_fingerprint=fingerprint,
            )

    def test_worker_claim_heartbeat_completion_and_readback(self) -> None:
        job = self._enqueue()
        claimed = self.store.claim_next_job(
            "worker-one",
            process_id=321,
            lease_seconds=30,
        )
        self.assertIsNotNone(claimed)
        assert claimed is not None
        self.assertEqual(claimed.job_id, job.job_id)
        self.assertEqual(claimed.status, JobStatus.RUNNING)
        self.assertEqual(claimed.attempt_number, 1)

        heartbeat = self.store.heartbeat_job(
            claimed.lease,
            stage_checkpoint="evaluating",
            progress={"generation": 1, "completed": 2},
        )
        self.assertEqual(heartbeat.stage_checkpoint, "evaluating")
        self.assertEqual(heartbeat.progress, {"generation": 1, "completed": 2})
        completed = self.store.complete_job(claimed.lease)
        self.assertEqual(completed.status, JobStatus.COMPLETED)
        self.assertIsNone(completed.lease_expires_at)
        self.assertEqual(self.store.worker_health().status, "online")

        self.store.close()
        with SQLiteStore(self.database) as reopened:
            persisted = reopened.get_job(job.job_id)
            self.assertEqual(persisted.status, JobStatus.COMPLETED)
            self.assertEqual(persisted.stage_checkpoint, "evaluating")

        self.store = SQLiteStore(self.database)

    def test_expired_lease_becomes_interrupted_and_can_be_reclaimed(self) -> None:
        job = self._enqueue()
        first_claim = self.store.claim_next_job(
            "worker-one",
            process_id=321,
            lease_seconds=1,
        )
        assert first_claim is not None
        future = (datetime.now(UTC) + timedelta(seconds=2)).isoformat()
        self.assertEqual(self.store.reconcile_expired_jobs(now=future), 1)
        interrupted = self.store.get_job(job.job_id)
        self.assertEqual(interrupted.status, JobStatus.INTERRUPTED)
        self.assertIsNone(interrupted.worker_id)

        with self.assertRaises(JobLeaseLostError):
            self.store.heartbeat_job(first_claim.lease)
        reclaimed = self.store.claim_next_job("worker-one", process_id=654)
        self.assertIsNotNone(reclaimed)
        assert reclaimed is not None
        self.assertEqual(reclaimed.status, JobStatus.RUNNING)
        self.assertEqual(reclaimed.attempt_number, 2)
        self.assertNotEqual(first_claim.lease_token, reclaimed.lease_token)
        with self.assertRaises(JobLeaseLostError):
            self.store.heartbeat_job(first_claim.lease)

    def test_lost_worker_cannot_write_after_same_worker_id_reclaims_job(self) -> None:
        old_store = SQLiteStore(self.database)
        new_store = SQLiteStore(self.database)
        old_at_analyzing = Event()
        release_old = Event()
        new_at_proposing = Event()
        release_new = Event()
        old_done = Event()
        new_done = Event()
        errors: list[BaseException] = []
        threads: list[Thread] = []

        def pause_at_checkpoint(
            store: SQLiteStore,
            state: EvolutionState,
            reached: Event,
            release: Event,
        ) -> None:
            heartbeat = store.heartbeat_job

            def blocking_heartbeat(lease: object, **kwargs: object) -> object:
                result = heartbeat(lease, **kwargs)  # type: ignore[arg-type]
                if kwargs.get("stage_checkpoint") == state.value:
                    reached.set()
                    if not release.wait(timeout=30):
                        raise TimeoutError(f"worker was not released at {state.value}")
                return result

            store.heartbeat_job = blocking_heartbeat  # type: ignore[method-assign]

        def execute_worker(
            worker: PersistentWorker,
            job: StoredJob,
            finished: Event,
        ) -> None:
            try:
                worker._execute(job)
            except BaseException as exc:
                errors.append(exc)
            finally:
                finished.set()

        try:
            job = self._enqueue()
            old_claim = old_store.claim_next_job(
                "reused-worker-id",
                process_id=501,
                lease_seconds=30,
            )
            assert old_claim is not None
            pause_at_checkpoint(
                old_store,
                EvolutionState.ANALYZING,
                old_at_analyzing,
                release_old,
            )
            old_worker = PersistentWorker(
                old_store,
                worker_id="reused-worker-id",
                lease_seconds=30,
            )
            old_thread = Thread(
                target=execute_worker,
                args=(old_worker, old_claim, old_done),
            )
            threads.append(old_thread)
            old_thread.start()
            self.assertTrue(old_at_analyzing.wait(timeout=30))

            baseline_attempts = tuple(
                str(row[0])
                for row in old_store._connection.execute(
                    "SELECT attempt_id FROM evaluation_attempts "
                    "WHERE experiment_id = ? AND candidate_id LIKE 'baseline-%' "
                    "ORDER BY attempt_id",
                    (self.experiment_id,),
                )
            )
            baseline_certifications = tuple(
                str(row[0])
                for row in old_store._connection.execute(
                    "SELECT result.evaluation_key FROM certified_evaluations result "
                    "JOIN candidates candidate ON candidate.candidate_id = result.candidate_id "
                    "WHERE result.experiment_id = ? AND candidate.candidate_id LIKE 'baseline-%' "
                    "ORDER BY result.evaluation_key",
                    (self.experiment_id,),
                )
            )
            self.assertEqual(len(baseline_attempts), 2)
            self.assertEqual(len(baseline_certifications), 2)

            expired_at = (datetime.now(UTC) + timedelta(seconds=31)).isoformat()
            self.assertEqual(new_store.reconcile_expired_jobs(now=expired_at), 1)
            new_claim = new_store.claim_next_job(
                "reused-worker-id",
                process_id=502,
                lease_seconds=120,
            )
            assert new_claim is not None
            self.assertEqual(new_claim.job_id, job.job_id)
            self.assertNotEqual(old_claim.lease_token, new_claim.lease_token)
            pause_at_checkpoint(
                new_store,
                EvolutionState.PROPOSING,
                new_at_proposing,
                release_new,
            )
            new_worker = PersistentWorker(
                new_store,
                worker_id="reused-worker-id",
                lease_seconds=120,
            )
            new_thread = Thread(
                target=execute_worker,
                args=(new_worker, new_claim, new_done),
            )
            threads.append(new_thread)
            new_thread.start()
            self.assertTrue(new_at_proposing.wait(timeout=60))
            self.assertEqual(
                new_store.get_experiment(self.experiment_id).state,
                EvolutionState.PROPOSING,
            )

            release_old.set()
            self.assertTrue(old_done.wait(timeout=30))
            self.assertEqual(errors, [])
            self.assertEqual(new_store.get_job(job.job_id).status, JobStatus.RUNNING)
            self.assertEqual(
                new_store.get_experiment(self.experiment_id).state,
                EvolutionState.PROPOSING,
            )

            completed_attempt = next(
                attempt
                for attempt in old_store.list_attempts(self.experiment_id)
                if attempt.status is AttemptStatus.COMPLETED
            )
            certification = old_store.list_certifications(self.experiment_id)[0]
            certification_source = old_store._connection.execute(
                "SELECT candidate_id, candidate_tree_digest FROM certified_evaluations "
                "WHERE evaluation_key = ?",
                (certification.evaluation.evaluation_key,),
            ).fetchone()
            assert certification_source is not None
            with old_store.enforce_job_lease(old_claim.lease):
                with self.assertRaises(JobLeaseLostError):
                    old_store.fail_experiment(self.experiment_id, "stale worker write")
                with self.assertRaises(JobLeaseLostError):
                    old_store.complete_attempt(
                        completed_attempt.attempt_id,
                        completed_attempt.task_results,
                    )
                with self.assertRaises(JobLeaseLostError):
                    old_store.insert_certification(
                        self.experiment_id,
                        str(certification_source["candidate_id"]),
                        str(certification_source["candidate_tree_digest"]),
                        certification.contract_digest,
                        certification.score,
                        certification.evaluation,
                    )

            self.assertEqual(self._baseline_attempt_count(), 2)
            self.assertEqual(len(new_store.list_certifications(self.experiment_id)), 2)

            release_new.set()
            self.assertTrue(new_done.wait(timeout=120))
            for thread in threads:
                thread.join(timeout=5)
            self.assertEqual(errors, [])
            persisted = new_store.get_job(job.job_id)
            self.assertEqual(persisted.status, JobStatus.COMPLETED)
            self.assertEqual(persisted.attempt_number, 2)
            self.assertEqual(
                new_store.get_experiment(self.experiment_id).state,
                EvolutionState.COMPLETED,
            )
            self.assertEqual(
                tuple(
                    str(row[0])
                    for row in new_store._connection.execute(
                        "SELECT attempt_id FROM evaluation_attempts "
                        "WHERE experiment_id = ? AND candidate_id LIKE 'baseline-%' "
                        "ORDER BY attempt_id",
                        (self.experiment_id,),
                    )
                ),
                baseline_attempts,
            )
            self.assertEqual(
                tuple(
                    str(row[0])
                    for row in new_store._connection.execute(
                        "SELECT result.evaluation_key FROM certified_evaluations result "
                        "JOIN candidates candidate ON candidate.candidate_id = result.candidate_id "
                        "WHERE result.experiment_id = ? "
                        "AND candidate.candidate_id LIKE 'baseline-%' "
                        "ORDER BY result.evaluation_key",
                        (self.experiment_id,),
                    )
                ),
                baseline_certifications,
            )
            with self.assertRaises(JobLeaseLostError):
                new_store.heartbeat_job(old_claim.lease)
        finally:
            release_old.set()
            release_new.set()
            for thread in threads:
                thread.join(timeout=10)
            old_store.close()
            new_store.close()

    def test_resume_requeues_interrupted_job_idempotently(self) -> None:
        job = self._enqueue()
        self.store.claim_next_job("worker-one", process_id=321, lease_seconds=1)
        future = (datetime.now(UTC) + timedelta(seconds=2)).isoformat()
        self.assertEqual(self.store.reconcile_expired_jobs(now=future), 1)
        fingerprint = canonical_sha256(
            {"operation": "resume", "experiment_id": self.experiment_id}
        )

        resumed, created = self.store.enqueue_job(
            self.experiment_id,
            operation="resume",
            idempotency_key="resume-once",
            request_fingerprint=fingerprint,
        )
        repeated, repeated_created = self.store.enqueue_job(
            self.experiment_id,
            operation="resume",
            idempotency_key="resume-once",
            request_fingerprint=fingerprint,
        )
        self.assertTrue(created)
        self.assertFalse(repeated_created)
        self.assertEqual(resumed.job_id, job.job_id)
        self.assertEqual(repeated.job_id, job.job_id)
        self.assertEqual(resumed.status, JobStatus.QUEUED)
        self.assertEqual(resumed.attempt_number, 2)

    def test_cancel_queued_job_is_durable_and_not_resumable_before_run(self) -> None:
        job = self._enqueue()
        cancelled = self.store.request_job_cancellation(job.job_id)
        self.assertEqual(cancelled.status, JobStatus.CANCELLED)
        self.assertEqual(self.store.latest_job_for_experiment(self.experiment_id), cancelled)

    def test_completion_can_win_after_a_running_job_cancel_request(self) -> None:
        job = self._enqueue()
        claim = self.store.claim_next_job("worker-finishing", process_id=322)
        assert claim is not None

        cancellation = self.store.request_job_cancellation(job.job_id)
        self.assertEqual(cancellation.status, JobStatus.CANCEL_REQUESTED)

        completed = self.store.complete_job(claim.lease)
        self.assertEqual(completed.status, JobStatus.COMPLETED)
        with self.assertRaises(StoreIntegrityError):
            self.store.request_job_cancellation(job.job_id)

    def test_cancel_at_engine_checkpoint_and_resume_without_repeating_baseline(self) -> None:
        job = self._enqueue()
        claim = self.store.claim_next_job("worker-one", process_id=321)
        assert claim is not None
        requested = False

        def cancel_after_baseline(checkpoint: ExperimentCheckpoint) -> None:
            nonlocal requested
            if checkpoint.state is EvolutionState.ANALYZING and not requested:
                requested = True
                self.store.request_job_cancellation(job.job_id)

        with self.assertRaises(CooperativeCancellation):
            EvolutionEngine(self.store).run(
                self.experiment_id,
                on_checkpoint=cancel_after_baseline,
                should_cancel=lambda: (
                    self.store.get_job(job.job_id).status is JobStatus.CANCEL_REQUESTED
                ),
                lease=claim.lease,
            )
        cancelled = self.store.cancel_job(claim.lease)
        self.assertEqual(cancelled.status, JobStatus.CANCELLED)
        self.assertEqual(
            self.store.get_experiment(self.experiment_id).state,
            EvolutionState.INTERRUPTED,
        )

        baseline_attempts = self._baseline_attempt_count()
        self.assertEqual(baseline_attempts, 2)
        resume_job, _ = self.store.enqueue_job(
            self.experiment_id,
            operation="resume",
            idempotency_key="cancel-resume",
            request_fingerprint=canonical_sha256(
                {"operation": "resume", "experiment_id": self.experiment_id}
            ),
        )
        worker = PersistentWorker(self.store, worker_id="resume-worker")
        self.assertEqual(worker.poll_once(), resume_job.job_id)
        self.assertEqual(self.store.get_job(resume_job.job_id).status, JobStatus.COMPLETED)
        self.assertEqual(self._baseline_attempt_count(), baseline_attempts)

    def test_worker_restart_reclaims_expired_job_without_repeating_completed_baseline(self) -> None:
        job = self._enqueue()
        claim = self.store.claim_next_job("worker-before-exit", process_id=321, lease_seconds=300)
        assert claim is not None
        with self.assertRaises(SimulatedInterruption):
            EvolutionEngine(self.store).run(
                self.experiment_id,
                interrupt_after_certifications=1,
                lease=claim.lease,
            )
        self.assertEqual(
            self.store.get_experiment(self.experiment_id).state,
            EvolutionState.INTERRUPTED,
        )
        expires = (datetime.now(UTC) + timedelta(seconds=301)).isoformat()
        self.assertEqual(self.store.reconcile_expired_jobs(now=expires), 1)

        baseline_attempts = self._baseline_attempt_count()
        worker = PersistentWorker(self.store, worker_id="worker-after-restart")
        self.assertEqual(worker.poll_once(), job.job_id)
        persisted = self.store.get_job(job.job_id)
        self.assertEqual(persisted.status, JobStatus.COMPLETED)
        self.assertEqual(persisted.attempt_number, 2)
        self.assertEqual(self._baseline_attempt_count(), baseline_attempts)

    def _baseline_attempt_count(self) -> int:
        row = self.store._connection.execute(
            "SELECT count(*) FROM evaluation_attempts "
            "WHERE experiment_id = ? AND candidate_id LIKE 'baseline-%'",
            (self.experiment_id,),
        ).fetchone()
        return int(row[0])

    def test_worker_executes_claimed_demo_job_and_publishes_completion(self) -> None:
        job = self._enqueue()
        worker = PersistentWorker(self.store, worker_id="active-worker")
        self.assertEqual(worker.poll_once(), job.job_id)
        self.assertEqual(self.store.get_job(job.job_id).status, JobStatus.COMPLETED)
        self.assertEqual(
            self.store.get_experiment(self.experiment_id).state,
            EvolutionState.COMPLETED,
        )
        health = self.store.worker_health()
        self.assertEqual(health.status, "online")
        self.assertEqual(health.worker_id, "active-worker")

    def _enqueue(self) -> StoredJob:
        return self.store.enqueue_job(
            self.experiment_id,
            operation="run",
            idempotency_key="run-once",
            request_fingerprint=canonical_sha256(
                {"operation": "run", "experiment_id": self.experiment_id}
            ),
        )[0]


if __name__ == "__main__":
    unittest.main()
