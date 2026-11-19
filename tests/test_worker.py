from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from evoagent.core.config import hash_inputs
from evoagent.core.contracts import JobStatus
from evoagent.core.hashing import canonical_sha256
from evoagent.fixtures import demo_experiment
from evoagent.storage.sqlite_store import SQLiteStore, StoredJob, StoreIntegrityError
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
            self.assertEqual(version, 10)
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
            self.assertEqual(version, 10)
            request = migrated._connection.execute(
                "SELECT job_id, request_fingerprint FROM job_requests "
                "WHERE idempotency_key = ?",
                (job.idempotency_key,),
            ).fetchone()
            self.assertEqual(request["job_id"], job.job_id)
            self.assertEqual(request["request_fingerprint"], job.request_fingerprint)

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
            job.job_id,
            "worker-one",
            stage_checkpoint="evaluating",
            progress={"generation": 1, "completed": 2},
        )
        self.assertEqual(heartbeat.stage_checkpoint, "evaluating")
        self.assertEqual(heartbeat.progress, {"generation": 1, "completed": 2})
        completed = self.store.complete_job(job.job_id, "worker-one")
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

        with self.assertRaises(StoreIntegrityError):
            self.store.heartbeat_job(job.job_id, "worker-one")
        reclaimed = self.store.claim_next_job("worker-two", process_id=654)
        self.assertIsNotNone(reclaimed)
        assert reclaimed is not None
        self.assertEqual(reclaimed.status, JobStatus.RUNNING)
        self.assertEqual(reclaimed.attempt_number, 2)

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

    def test_worker_polls_without_claiming_jobs_until_m5b_execution_is_enabled(self) -> None:
        job = self._enqueue()
        worker = PersistentWorker(self.store, worker_id="idle-worker")
        self.assertEqual(worker.poll_once(), job.job_id)
        self.assertEqual(self.store.get_job(job.job_id).status, JobStatus.QUEUED)
        health = self.store.worker_health()
        self.assertEqual(health.status, "online")
        self.assertEqual(health.worker_id, "idle-worker")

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
