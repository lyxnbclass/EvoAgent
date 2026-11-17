"""Hard-deadline execution for deterministic evaluator calls."""

from __future__ import annotations

import multiprocessing
import os
import threading
import time
from multiprocessing.connection import Connection
from typing import cast

from evoagent.core.contracts import EvaluationRole, TaskFixture, TaskResult
from evoagent.core.engine_contracts import CandidateVersion
from evoagent.evaluation.fake import DeterministicFixtureEvaluator, EvaluationExecutionError


class EvaluationDeadlineExceeded(TimeoutError):
    """An evaluator worker was terminated after its absolute deadline."""


class EvaluationWorkerError(EvaluationExecutionError):
    """The evaluator worker could not start or return a valid response."""


def _evaluator_worker(connection: Connection, evaluator: DeterministicFixtureEvaluator) -> None:
    try:
        connection.send(("ready",))
        while True:
            request = connection.recv()
            if request == ("stop",):
                return
            candidate, tasks, role, deadline = request
            if time.monotonic() >= deadline:
                connection.send(("expired", time.monotonic(), evaluator))
                continue
            watchdog = threading.Timer(
                max(0.0, deadline - time.monotonic()),
                os._exit,
                args=(124,),
            )
            watchdog.daemon = True
            watchdog.start()
            try:
                results = evaluator.evaluate(candidate, tasks, role)
            except BaseException as exc:
                watchdog.cancel()
                connection.send(("error", exc, evaluator))
            else:
                watchdog.cancel()
                connection.send(("ok", time.monotonic(), results, evaluator))
    except (EOFError, OSError):
        return
    finally:
        connection.close()


class EvaluatorProcessRunner:
    """Keep one isolated worker alive and kill/reap it on an evaluation deadline."""

    def __init__(self, evaluator: DeterministicFixtureEvaluator) -> None:
        self.evaluator = evaluator
        self._process: multiprocessing.Process | None = None
        self._connection: Connection | None = None
        self._closed = False
        self._start_worker()

    @property
    def is_alive(self) -> bool:
        return self._process is not None and self._process.is_alive()

    def evaluate(
        self,
        candidate: CandidateVersion,
        tasks: tuple[TaskFixture, ...],
        role: EvaluationRole,
        deadline: float,
    ) -> tuple[TaskResult, ...]:
        process = self._process
        connection = self._connection
        if self._closed or process is None or connection is None or not process.is_alive():
            raise EvaluationWorkerError("evaluator worker is not running")
        if time.monotonic() >= deadline:
            raise EvaluationDeadlineExceeded("evaluation deadline expired before dispatch")

        connection.send((candidate, tasks, role, deadline))
        remaining = max(0.0, deadline - time.monotonic())
        if not connection.poll(remaining):
            self._terminate_and_reap()
            raise EvaluationDeadlineExceeded("evaluation exceeded its wall-time deadline")

        try:
            response = connection.recv()
        except (EOFError, OSError) as exc:
            self._terminate_and_reap()
            if time.monotonic() >= deadline:
                raise EvaluationDeadlineExceeded(
                    "evaluator worker stopped at its wall-time deadline"
                ) from exc
            raise EvaluationWorkerError(
                "evaluator worker stopped before returning a result"
            ) from exc

        if response[0] == "error":
            self.evaluator = cast(DeterministicFixtureEvaluator, response[2])
            error = response[1]
            if isinstance(error, BaseException):
                raise error
            raise EvaluationWorkerError("evaluator worker returned an invalid error")
        if response[0] == "expired":
            self.evaluator = cast(DeterministicFixtureEvaluator, response[2])
            raise EvaluationDeadlineExceeded("evaluation deadline expired before execution")
        if response[0] != "ok":
            self._terminate_and_reap()
            raise EvaluationWorkerError("evaluator worker returned an invalid response")

        finished_at = cast(float, response[1])
        self.evaluator = cast(DeterministicFixtureEvaluator, response[3])
        if finished_at > deadline:
            self._terminate_and_reap()
            raise EvaluationDeadlineExceeded("evaluation completed after its wall-time deadline")
        return cast(tuple[TaskResult, ...], response[2])

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        connection = self._connection
        process = self._process
        if connection is not None and process is not None and process.is_alive():
            try:
                connection.send(("stop",))
            except (BrokenPipeError, EOFError, OSError):
                pass
            process.join(timeout=1.0)
        if process is not None and process.is_alive():
            self._terminate_and_reap()
        elif process is not None:
            process.join(timeout=0)
        if connection is not None:
            connection.close()
        self._connection = None
        self._process = None

    def _start_worker(self) -> None:
        context = multiprocessing.get_context("spawn")
        parent_connection, worker_connection = context.Pipe(duplex=True)
        process = context.Process(
            target=_evaluator_worker,
            args=(worker_connection, self.evaluator),
            name="evoagent-evaluator",
        )
        try:
            process.start()
        except BaseException:
            parent_connection.close()
            worker_connection.close()
            raise
        worker_connection.close()
        self._process = cast(multiprocessing.Process, process)
        self._connection = cast(Connection, parent_connection)
        if not parent_connection.poll(10.0):
            self._terminate_and_reap()
            raise EvaluationWorkerError("evaluator worker did not become ready")
        try:
            response = parent_connection.recv()
        except (EOFError, OSError) as exc:
            self._terminate_and_reap()
            raise EvaluationWorkerError("evaluator worker exited during startup") from exc
        if response != ("ready",):
            self._terminate_and_reap()
            raise EvaluationWorkerError("evaluator worker returned an invalid startup response")

    def _terminate_and_reap(self) -> None:
        process = self._process
        connection = self._connection
        if process is not None and process.is_alive():
            process.terminate()
            process.join(timeout=0.5)
            if process.is_alive():
                process.kill()
                process.join(timeout=2.0)
            if process.is_alive():
                raise EvaluationWorkerError("evaluator worker termination could not be confirmed")
        if process is not None:
            process.join(timeout=0)
        if connection is not None:
            connection.close()
        self._connection = None
        self._process = None
        self._closed = True
