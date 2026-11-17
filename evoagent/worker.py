"""Independent SQLite worker process used by the local application."""

from __future__ import annotations

import argparse
import os
import time
import uuid
from pathlib import Path

from evoagent.storage.sqlite_store import SQLiteStore


class PersistentWorker:
    """Poll the durable queue and publish health while M5a has no run executor."""

    def __init__(
        self,
        store: SQLiteStore,
        *,
        poll_seconds: int = 2,
        worker_id: str | None = None,
    ) -> None:
        if poll_seconds < 1:
            raise ValueError("poll_seconds must be at least one second")
        self.store = store
        self.poll_seconds = poll_seconds
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex}"
        self._reported_job_id: str | None = None

    def poll_once(self) -> str | None:
        """Reconcile expired leases, heartbeat, and inspect without claiming work."""
        self.store.reconcile_expired_jobs()
        self.store.heartbeat_worker(self.worker_id, os.getpid(), status="idle")
        pending = self.store.peek_next_job()
        if pending is None:
            self._reported_job_id = None
            return None
        if pending.job_id != self._reported_job_id:
            print(
                f"M5a worker observed pending job {pending.job_id}; "
                "execution is enabled in M5b."
            )
            self._reported_job_id = pending.job_id
        return pending.job_id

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
