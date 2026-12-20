"""Run the production SQLite worker with deterministic E2E checkpoint controls."""

from __future__ import annotations

import argparse
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

import evoagent.worker as worker_module
from evoagent.core.contracts import JobStatus
from evoagent.core.engine import EvolutionEngine as RealEvolutionEngine
from evoagent.core.engine_contracts import EvolutionState
from evoagent.evaluation.coding_benchmark import CodingBenchmarkEvaluator
from evoagent.evaluation.fake import DeterministicFixtureEvaluator
from evoagent.storage.sqlite_store import (
    ExperimentCheckpoint,
    JobLease,
    SQLiteStore,
)
from evoagent.worker import PersistentWorker


class CheckpointControlledEngine:
    """Pause only named DEMO jobs after the persisted baseline checkpoint."""

    def __init__(
        self,
        store: SQLiteStore,
        *,
        evaluator: DeterministicFixtureEvaluator | CodingBenchmarkEvaluator | None = None,
        allow_real: bool = False,
    ) -> None:
        self.store = store
        self.engine = RealEvolutionEngine(
            store,
            evaluator=evaluator,
            allow_real=allow_real,
        )

    def run(
        self,
        experiment_id: str,
        *,
        on_checkpoint: Callable[[ExperimentCheckpoint], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        lease: JobLease | None = None,
    ) -> ExperimentCheckpoint:
        experiment = self.store.get_experiment(experiment_id)
        name = experiment.config.name
        cancel_name = os.environ.get("E2E_CANCEL_EXPERIMENT_NAME")
        crash_name = os.environ.get("E2E_CRASH_EXPERIMENT_NAME")
        marker_directory = Path(os.environ["E2E_MARKER_DIRECTORY"])

        def checkpoint(current: ExperimentCheckpoint) -> None:
            if on_checkpoint is not None:
                on_checkpoint(current)
            if (
                current.state is not EvolutionState.ANALYZING
                or name not in {cancel_name, crash_name}
            ):
                return
            job = self.store.latest_job_for_experiment(experiment_id)
            if job is None or job.operation != "run" or job.attempt_number != 1:
                return
            marker_name = "cancel-ready" if name == cancel_name else "crash-ready"
            marker = marker_directory / f"{marker_name}-{experiment_id}"
            if name == crash_name:
                if lease is None:
                    raise RuntimeError("crash-recovery E2E requires a worker lease")
                self.store.heartbeat_job(
                    lease,
                    lease_seconds=3,
                    stage_checkpoint=current.state.value,
                    progress={
                        "generation": current.current_generation,
                        "phase": current.state.value,
                    },
                )
            marker.touch()
            if name == cancel_name:
                while self.store.get_job(job.job_id).status is not JobStatus.CANCEL_REQUESTED:
                    if on_checkpoint is not None:
                        on_checkpoint(current)
                    time.sleep(0.1)
                return
            threading.Event().wait()

        return self.engine.run(
            experiment_id,
            on_checkpoint=checkpoint,
            should_cancel=should_cancel,
            lease=lease,
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--poll-seconds", type=int, default=1)
    args = parser.parse_args()
    worker_module.__dict__["EvolutionEngine"] = CheckpointControlledEngine
    with SQLiteStore(args.db) as store:
        PersistentWorker(
            store,
            poll_seconds=args.poll_seconds,
            lease_seconds=30,
        ).run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
