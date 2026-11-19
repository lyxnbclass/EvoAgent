"""Independent SQLite worker process used by the local application."""

from __future__ import annotations

import argparse
import os
import time
import uuid
from pathlib import Path

from evoagent.core.contracts import JobStatus
from evoagent.core.engine import (
    CooperativeCancellation,
    EvolutionEngine,
)
from evoagent.core.engine_contracts import EvolutionState
from evoagent.storage.sqlite_store import (
    ExperimentCheckpoint,
    JobLeaseLostError,
    SQLiteStore,
    StoredJob,
)


class PersistentWorker:
    """Claim durable jobs and execute the shared deterministic evolution engine."""

    def __init__(
        self,
        store: SQLiteStore,
        *,
        poll_seconds: int = 2,
        worker_id: str | None = None,
        lease_seconds: int = 30,
    ) -> None:
        if poll_seconds < 1:
            raise ValueError("poll_seconds must be at least one second")
        if lease_seconds < 3:
            raise ValueError("lease_seconds must be at least three seconds")
        self.store = store
        self.poll_seconds = poll_seconds
        self.lease_seconds = lease_seconds
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex}"

    def poll_once(self) -> str | None:
        """Reconcile leases, claim one operation, and run it to a durable checkpoint."""
        self.store.reconcile_expired_jobs()
        self.store.heartbeat_worker(self.worker_id, os.getpid(), status="idle")
        job = self.store.claim_next_job(
            self.worker_id,
            process_id=os.getpid(),
            lease_seconds=self.lease_seconds,
        )
        if job is None:
            return None
        self._execute(job)
        return job.job_id

    def _execute(self, job: StoredJob) -> None:
        lease = job.lease

        def heartbeat(checkpoint: ExperimentCheckpoint) -> None:
            self.store.heartbeat_job(
                lease,
                lease_seconds=self.lease_seconds,
                stage_checkpoint=checkpoint.state.value,
                progress={
                    "generation": checkpoint.current_generation,
                    "phase": checkpoint.state.value,
                },
            )

        def cancellation_requested() -> bool:
            return self.store.get_job(job.job_id).status is JobStatus.CANCEL_REQUESTED

        print(f"EvoAgent worker claimed {job.job_id} for {job.experiment_id}.")
        try:
            checkpoint = EvolutionEngine(self.store).run(
                job.experiment_id,
                on_checkpoint=heartbeat,
                should_cancel=cancellation_requested,
                lease=lease,
            )
            if checkpoint.state is EvolutionState.COMPLETED:
                self.store.complete_job(lease)
                print(f"EvoAgent worker completed {job.job_id}.")
            else:
                self.store.fail_job(lease, "UnexpectedEngineState")
                print(f"EvoAgent worker stopped {job.job_id} in an unexpected state.")
        except CooperativeCancellation:
            try:
                self.store.cancel_job(lease)
            except JobLeaseLostError:
                print(f"EvoAgent worker lost the lease for {job.job_id} during cancellation.")
                return
            print(f"EvoAgent worker cancelled {job.job_id} at a persisted checkpoint.")
        except JobLeaseLostError:
            print(f"EvoAgent worker lost the lease for {job.job_id}; execution stopped.")
        except Exception as exc:
            try:
                self.store.fail_job(lease, type(exc).__name__)
            except JobLeaseLostError:
                print(f"EvoAgent worker lost the lease for {job.job_id}; execution stopped.")
                return
            print(f"EvoAgent worker failed {job.job_id}: {type(exc).__name__}.")

    def run_forever(self) -> None:
        print(f"EvoAgent worker {self.worker_id} polling every {self.poll_seconds}s.")
        try:
            while True:
                self.poll_once()
                time.sleep(self.poll_seconds)
        except KeyboardInterrupt:
            pass
        finally:
            self.store.heartbeat_worker(
                self.worker_id,
                os.getpid(),
                status="stopped",
            )
            print("EvoAgent worker stopped.")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Poll the local EvoAgent SQLite job queue.")
    parser.add_argument("--db", type=Path, default=Path(".evoagent/evoagent.sqlite3"))
    parser.add_argument("--poll-seconds", type=int, choices=range(1, 61), default=2)
    return parser


def main() -> int:
    args = _parser().parse_args()
    with SQLiteStore(args.db) as store:
        PersistentWorker(store, poll_seconds=args.poll_seconds).run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
