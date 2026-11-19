"""Transactional SQLite repository for evolution experiments and immutable evidence."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from pydantic import BaseModel, ValidationError

from evoagent.analysis import classify_task_failure
from evoagent.core.contracts import (
    AttemptStatus,
    CandidateStatus,
    CertifiedEvaluation,
    EvaluationAttempt,
    EvaluationRole,
    ExperimentDefinition,
    JobStatus,
    PPCOptions,
    StrategyId,
    TaskResult,
    TraceEvent,
    TraceProvenance,
)
from evoagent.core.engine_contracts import (
    EVOLUTION_TRANSITIONS,
    CandidateDecision,
    CandidateGitSnapshotRecord,
    CandidateVersion,
    EvolutionState,
    FinalCandidateFreezeRecord,
    PPCProbeEvidence,
    SealedEvaluationAuthorizationRecord,
    StateEventView,
    TrainLesson,
)
from evoagent.core.hashing import canonical_sha256


class StoreIntegrityError(RuntimeError):
    """Raised when persisted records violate an integrity or immutability invariant."""


class AttemptLimitExceeded(StoreIntegrityError):
    """Raised atomically when an experiment has no evaluation-attempt slots left."""


class JobLeaseLostError(StoreIntegrityError):
    """Raised when a worker attempts to write after losing its job lease."""


@dataclass(frozen=True, slots=True)
class JobLease:
    job_id: str
    experiment_id: str
    worker_id: str
    token: str


@dataclass(frozen=True, slots=True)
class ExperimentCheckpoint:
    experiment_id: str
    config: ExperimentDefinition
    state: EvolutionState
    resume_state: EvolutionState | None
    current_generation: int
    frontier_candidate_id: str | None
    training_candidate_id: str | None
    current_candidate_ids: tuple[str, ...]
    manifest_hash: str
    comparability_key: str
    last_error: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class CandidateRecord:
    version: CandidateVersion
    decision_reason: str | None


@dataclass(frozen=True, slots=True)
class StoredCertification:
    evaluation: CertifiedEvaluation
    score: float
    contract_digest: str


@dataclass(frozen=True, slots=True)
class StoredJob:
    job_id: str
    experiment_id: str
    operation: str
    idempotency_key: str
    request_fingerprint: str
    status: JobStatus
    attempt_number: int
    stage_checkpoint: str | None
    progress: dict[str, object]
    worker_id: str | None
    lease_token: str | None
    lease_expires_at: str | None
    heartbeat_at: str | None
    error: str | None
    created_at: str
    updated_at: str
    finished_at: str | None

    @property
    def lease(self) -> JobLease:
        if self.worker_id is None or self.lease_token is None:
            raise JobLeaseLostError("durable job has no active worker lease")
        return JobLease(self.job_id, self.experiment_id, self.worker_id, self.lease_token)


@dataclass(frozen=True, slots=True)
class WorkerHealth:
    status: str
    worker_id: str | None
    last_seen_at: str | None


class SQLiteStore:
    """Single-process, single-writer SQLite store with immutable score receipts."""

    _SCHEMA_VERSION = 11

    def __init__(self, database: str | Path) -> None:
        database_text = str(database)
        self.database_path: Path | None = None
        if database_text != ":memory:":
            database_path = Path(database_text).expanduser()
            database_path.parent.mkdir(parents=True, exist_ok=True)
            self.database_path = database_path.resolve(strict=False)
            database_text = str(self.database_path)
        self._connection = sqlite3.connect(
            database_text,
            timeout=30.0,
            isolation_level=None,
            # FastAPI can tear down a request-scoped sync dependency on another pool thread.
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 30000")
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._active_job_lease: ContextVar[JobLease | None] = ContextVar(
            "evoagent_active_job_lease",
            default=None,
        )
        self._migrate()

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> SQLiteStore:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            lease = self._active_job_lease.get()
            if lease is not None:
                self._assert_job_lease_locked(lease)
            yield
            self._connection.commit()
        except BaseException:
            self._connection.rollback()
            raise

    @contextmanager
    def enforce_job_lease(self, lease: JobLease | None) -> Iterator[None]:
        """Require every store write in this execution to retain one claim identity."""
        if lease is None:
            yield
            return
        token: Token[JobLease | None] = self._active_job_lease.set(lease)
        try:
            yield
        finally:
            self._active_job_lease.reset(token)

    def _assert_job_lease_locked(self, lease: JobLease) -> None:
        row = self._connection.execute(
            "SELECT experiment_id, worker_id, lease_token, status, lease_expires_at FROM jobs "
            "WHERE job_id = ?",
            (lease.job_id,),
        ).fetchone()
        if (
            row is None
            or str(row["experiment_id"]) != lease.experiment_id
            or str(row["worker_id"]) != lease.worker_id
            or str(row["lease_token"]) != lease.token
            or str(row["status"]) not in {"running", "cancel_requested"}
            or row["lease_expires_at"] is None
            or datetime.fromisoformat(str(row["lease_expires_at"])) <= datetime.now(UTC)
        ):
            raise JobLeaseLostError("worker no longer owns the active durable job lease")

    def _migrate(self) -> None:
        version_row = self._connection.execute("PRAGMA user_version").fetchone()
        version = int(version_row[0]) if version_row is not None else 0
        if version > self._SCHEMA_VERSION:
            raise StoreIntegrityError("database schema is newer than this EvoAgent version")
        if version == self._SCHEMA_VERSION:
            return
        if version == 10:
            self._upgrade_job_lease_schema()
            return
        if version == 9:
            self._upgrade_job_request_schema()
            self._upgrade_job_lease_schema()
            return
        if version == 1:
            self._connection.executescript(
                """
                BEGIN IMMEDIATE;
                ALTER TABLE state_events ADD COLUMN trace_id TEXT NOT NULL DEFAULT '';
                UPDATE state_events
                SET trace_id = 'trace-' || substr(experiment_id, -32)
                WHERE trace_id = '';
                CREATE INDEX IF NOT EXISTS events_by_trace
                    ON state_events(trace_id, sequence);
                PRAGMA user_version = 2;
                COMMIT;
                """
            )
            version = 2
        if version == 2:
            self._connection.executescript(
                """
                BEGIN IMMEDIATE;
                DROP TRIGGER IF EXISTS certification_requires_completed_attempt;
                CREATE TRIGGER certification_requires_completed_attempt
                BEFORE INSERT ON certified_evaluations
                WHEN NOT EXISTS (
                    SELECT 1 FROM evaluation_attempts
                    WHERE attempt_id = NEW.source_attempt_id
                      AND experiment_id = NEW.experiment_id
                      AND candidate_id = NEW.candidate_id
                      AND evaluation_key = NEW.evaluation_key
                      AND role = NEW.role
                      AND status = 'completed'
                )
                BEGIN
                    SELECT RAISE(ABORT, 'certification requires a completed matching attempt');
                END;
                CREATE TABLE IF NOT EXISTS allowed_state_transitions (
                    from_state TEXT NOT NULL,
                    to_state TEXT NOT NULL,
                    PRIMARY KEY (from_state, to_state)
                );
                CREATE TRIGGER IF NOT EXISTS experiment_state_transition_guard
                BEFORE UPDATE OF state, current_generation ON experiments
                WHEN
                    (
                        NEW.state != OLD.state
                        AND NOT EXISTS (
                            SELECT 1 FROM allowed_state_transitions
                            WHERE from_state = OLD.state AND to_state = NEW.state
                        )
                    )
                    OR NEW.current_generation < OLD.current_generation
                    OR (
                        NEW.current_generation != OLD.current_generation
                        AND NOT (
                            NEW.state = 'analyzing'
                            AND OLD.state IN ('baselining', 'next_generation')
                            AND NEW.current_generation = OLD.current_generation + 1
                        )
                    )
                    OR (
                        NEW.state = 'analyzing'
                        AND OLD.state IN ('baselining', 'next_generation')
                        AND NEW.current_generation != OLD.current_generation + 1
                    )
                BEGIN
                    SELECT RAISE(ABORT, 'illegal experiment state or generation transition');
                END;
                CREATE TRIGGER IF NOT EXISTS attempt_identity_immutable
                BEFORE UPDATE OF attempt_id, experiment_id, candidate_id, evaluation_key,
                    role, started_at ON evaluation_attempts
                BEGIN
                    SELECT RAISE(ABORT, 'evaluation attempt identity is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS attempt_terminal_immutable
                BEFORE UPDATE ON evaluation_attempts
                WHEN OLD.status IN ('completed', 'failed')
                BEGIN
                    SELECT RAISE(ABORT, 'terminal evaluation attempts are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS attempt_no_delete
                BEFORE DELETE ON evaluation_attempts
                BEGIN
                    SELECT RAISE(ABORT, 'evaluation attempts are append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS attempt_status_transition_guard
                BEFORE UPDATE OF status ON evaluation_attempts
                WHEN NOT (
                    OLD.status = 'running' AND NEW.status IN ('completed', 'failed')
                )
                BEGIN
                    SELECT RAISE(ABORT, 'illegal evaluation attempt status transition');
                END;
                PRAGMA user_version = 3;
                COMMIT;
                """
            )
            version = 3
        if version == 3:
            self._install_write_guards()
            version = 4
        if version == 4:
            self._install_candidate_git_schema()
            version = 5
        if version == 5:
            self._install_sealed_assessment_schema()
            version = 6
        if version == 6:
            self._install_ppc_schema()
            version = 8
        if version == 7:
            self._upgrade_ppc_trace_task_ids()
            version = 8
        if version == 8:
            self._install_job_schema()
            return
        if version != 0:
            raise StoreIntegrityError(f"no migration path for database schema version {version}")
        self._connection.executescript(
            """
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS experiments (
                experiment_id TEXT PRIMARY KEY,
                config_json TEXT NOT NULL,
                state TEXT NOT NULL,
                resume_state TEXT,
                current_generation INTEGER NOT NULL DEFAULT 0,
                frontier_candidate_id TEXT,
                training_candidate_id TEXT,
                current_candidate_ids_json TEXT NOT NULL DEFAULT '[]',
                manifest_hash TEXT NOT NULL,
                comparability_key TEXT NOT NULL,
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS candidates (
                candidate_id TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                generation INTEGER NOT NULL,
                parent_candidate_id TEXT REFERENCES candidates(candidate_id),
                tree_digest TEXT NOT NULL,
                snapshot_json TEXT NOT NULL,
                status TEXT NOT NULL,
                score REAL,
                decision_reason TEXT,
                created_at TEXT NOT NULL,
                UNIQUE (experiment_id, generation, candidate_id)
            );
            CREATE INDEX IF NOT EXISTS candidates_by_experiment_generation
                ON candidates(experiment_id, generation, created_at);
            CREATE TABLE IF NOT EXISTS evaluation_attempts (
                attempt_id TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                candidate_id TEXT NOT NULL REFERENCES candidates(candidate_id),
                evaluation_key TEXT NOT NULL,
                role TEXT NOT NULL,
                status TEXT NOT NULL,
                task_results_json TEXT,
                error TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT
            );
            CREATE INDEX IF NOT EXISTS attempts_by_logical_key
                ON evaluation_attempts(experiment_id, evaluation_key, status);
            CREATE TRIGGER IF NOT EXISTS attempt_identity_immutable
            BEFORE UPDATE OF attempt_id, experiment_id, candidate_id, evaluation_key,
                role, started_at ON evaluation_attempts
            BEGIN
                SELECT RAISE(ABORT, 'evaluation attempt identity is immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS attempt_terminal_immutable
            BEFORE UPDATE ON evaluation_attempts
            WHEN OLD.status IN ('completed', 'failed')
            BEGIN
                SELECT RAISE(ABORT, 'terminal evaluation attempts are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS attempt_no_delete
            BEFORE DELETE ON evaluation_attempts
            BEGIN
                SELECT RAISE(ABORT, 'evaluation attempts are append-only');
            END;
            CREATE TRIGGER IF NOT EXISTS attempt_status_transition_guard
            BEFORE UPDATE OF status ON evaluation_attempts
            WHEN NOT (
                OLD.status = 'running' AND NEW.status IN ('completed', 'failed')
            )
            BEGIN
                SELECT RAISE(ABORT, 'illegal evaluation attempt status transition');
            END;
            CREATE TABLE IF NOT EXISTS certified_evaluations (
                evaluation_key TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                candidate_id TEXT NOT NULL REFERENCES candidates(candidate_id),
                source_attempt_id TEXT NOT NULL UNIQUE
                    REFERENCES evaluation_attempts(attempt_id),
                role TEXT NOT NULL,
                candidate_tree_digest TEXT NOT NULL,
                contract_digest TEXT NOT NULL,
                score REAL NOT NULL CHECK(score >= 0.0 AND score <= 1.0),
                evaluation_json TEXT NOT NULL,
                receipt_digest TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS certifications_by_candidate_role
                ON certified_evaluations(experiment_id, candidate_id, role);
            CREATE TABLE IF NOT EXISTS state_events (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                trace_id TEXT NOT NULL,
                from_state TEXT,
                to_state TEXT NOT NULL,
                generation INTEGER NOT NULL,
                candidate_id TEXT,
                payload_json TEXT NOT NULL,
                occurred_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS events_by_experiment
                ON state_events(experiment_id, sequence);
            CREATE INDEX IF NOT EXISTS events_by_trace
                ON state_events(trace_id, sequence);
            CREATE TABLE IF NOT EXISTS allowed_state_transitions (
                from_state TEXT NOT NULL,
                to_state TEXT NOT NULL,
                PRIMARY KEY (from_state, to_state)
            );
            CREATE TRIGGER IF NOT EXISTS certified_evaluations_no_update
            BEFORE UPDATE ON certified_evaluations
            BEGIN
                SELECT RAISE(ABORT, 'certified evaluations are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS certified_evaluations_no_delete
            BEFORE DELETE ON certified_evaluations
            BEGIN
                SELECT RAISE(ABORT, 'certified evaluations are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS candidate_snapshot_immutable
            BEFORE UPDATE OF experiment_id, generation, parent_candidate_id,
                tree_digest, snapshot_json ON candidates
            BEGIN
                SELECT RAISE(ABORT, 'candidate snapshots are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS certification_requires_completed_attempt
            BEFORE INSERT ON certified_evaluations
            WHEN NOT EXISTS (
                SELECT 1 FROM evaluation_attempts
                WHERE attempt_id = NEW.source_attempt_id
                  AND experiment_id = NEW.experiment_id
                  AND candidate_id = NEW.candidate_id
                  AND evaluation_key = NEW.evaluation_key
                  AND role = NEW.role
                  AND status = 'completed'
            )
            BEGIN
                SELECT RAISE(ABORT, 'certification requires a completed matching attempt');
            END;
            CREATE TRIGGER IF NOT EXISTS experiment_state_transition_guard
            BEFORE UPDATE OF state, current_generation ON experiments
            WHEN
                (
                    NEW.state != OLD.state
                    AND NOT EXISTS (
                        SELECT 1 FROM allowed_state_transitions
                        WHERE from_state = OLD.state AND to_state = NEW.state
                    )
                )
                OR NEW.current_generation < OLD.current_generation
                OR (
                    NEW.current_generation != OLD.current_generation
                    AND NOT (
                        NEW.state = 'analyzing'
                        AND OLD.state IN ('baselining', 'next_generation')
                        AND NEW.current_generation = OLD.current_generation + 1
                    )
                )
                OR (
                    NEW.state = 'analyzing'
                    AND OLD.state IN ('baselining', 'next_generation')
                    AND NEW.current_generation != OLD.current_generation + 1
                )
            BEGIN
                SELECT RAISE(ABORT, 'illegal experiment state or generation transition');
            END;
            PRAGMA user_version = 3;
            COMMIT;
            """
        )
        self._install_write_guards()
        self._install_candidate_git_schema()
        self._install_sealed_assessment_schema()
        self._install_ppc_schema()
        self._install_job_schema()

    def _install_job_schema(self) -> None:
        self._connection.executescript(
            """
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS worker_instances (
                worker_id TEXT PRIMARY KEY,
                process_id INTEGER NOT NULL CHECK(process_id > 0),
                status TEXT NOT NULL CHECK(status IN ('idle', 'working', 'stopped')),
                last_seen_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                operation TEXT NOT NULL CHECK(operation IN ('run', 'resume')),
                idempotency_key TEXT NOT NULL UNIQUE,
                request_fingerprint TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN (
                    'queued', 'running', 'completed', 'failed', 'cancel_requested',
                    'cancelled', 'interrupted'
                )),
                attempt_number INTEGER NOT NULL DEFAULT 1 CHECK(attempt_number >= 1),
                stage_checkpoint TEXT,
                progress_json TEXT NOT NULL DEFAULT '{}',
                worker_id TEXT REFERENCES worker_instances(worker_id),
                lease_token TEXT,
                lease_expires_at TEXT,
                heartbeat_at TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                finished_at TEXT,
                CHECK(status != 'running' OR (
                    worker_id IS NOT NULL AND lease_expires_at IS NOT NULL
                    AND heartbeat_at IS NOT NULL
                ))
            );
            CREATE INDEX IF NOT EXISTS jobs_by_status_created
                ON jobs(status, created_at, job_id);
            CREATE TABLE IF NOT EXISTS job_requests (
                idempotency_key TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                operation TEXT NOT NULL CHECK(operation IN ('run', 'resume')),
                request_fingerprint TEXT NOT NULL,
                job_id TEXT NOT NULL REFERENCES jobs(job_id),
                created_at TEXT NOT NULL
            );
            INSERT OR IGNORE INTO job_requests (
                idempotency_key, experiment_id, operation, request_fingerprint,
                job_id, created_at
            )
            SELECT idempotency_key, experiment_id, operation, request_fingerprint,
                job_id, created_at FROM jobs;
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_job_per_experiment
                ON jobs(experiment_id)
                WHERE status IN ('queued', 'running', 'cancel_requested', 'interrupted');
            CREATE TRIGGER IF NOT EXISTS job_status_transition_guard
            BEFORE UPDATE OF status ON jobs
            WHEN NOT (
                (OLD.status = 'queued' AND NEW.status IN ('running', 'cancelled'))
                OR (OLD.status = 'running' AND NEW.status IN (
                    'running', 'completed', 'failed', 'interrupted', 'cancel_requested'
                ))
                OR (OLD.status = 'interrupted' AND NEW.status IN ('queued', 'running'))
                OR (OLD.status = 'cancel_requested' AND NEW.status IN (
                    'completed', 'failed', 'cancelled', 'interrupted'
                ))
            )
            BEGIN
                SELECT RAISE(ABORT, 'illegal durable job status transition');
            END;
            PRAGMA user_version = 11;
            COMMIT;
            """
        )

    def _upgrade_job_request_schema(self) -> None:
        self._connection.executescript(
            """
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS job_requests (
                idempotency_key TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                operation TEXT NOT NULL CHECK(operation IN ('run', 'resume')),
                request_fingerprint TEXT NOT NULL,
                job_id TEXT NOT NULL REFERENCES jobs(job_id),
                created_at TEXT NOT NULL
            );
            INSERT OR IGNORE INTO job_requests (
                idempotency_key, experiment_id, operation, request_fingerprint,
                job_id, created_at
            )
            SELECT idempotency_key, experiment_id, operation, request_fingerprint,
                job_id, created_at FROM jobs;
            DROP TRIGGER IF EXISTS job_status_transition_guard;
            CREATE TRIGGER job_status_transition_guard
            BEFORE UPDATE OF status ON jobs
            WHEN NOT (
                (OLD.status = 'queued' AND NEW.status IN ('running', 'cancelled'))
                OR (OLD.status = 'running' AND NEW.status IN (
                    'running', 'completed', 'failed', 'interrupted', 'cancel_requested'
                ))
                OR (OLD.status = 'interrupted' AND NEW.status IN ('queued', 'running'))
                OR (OLD.status = 'cancel_requested' AND NEW.status IN (
                    'completed', 'failed', 'cancelled', 'interrupted'
                ))
            )
            BEGIN
                SELECT RAISE(ABORT, 'illegal durable job status transition');
            END;
            PRAGMA user_version = 10;
            COMMIT;
            """
        )

    def _upgrade_job_lease_schema(self) -> None:
        with self._transaction():
            columns = {
                str(row["name"])
                for row in self._connection.execute("PRAGMA table_info(jobs)")
            }
            if "lease_token" not in columns:
                self._connection.execute("ALTER TABLE jobs ADD COLUMN lease_token TEXT")
            self._connection.execute(
                "UPDATE jobs SET lease_token = lower(hex(randomblob(16))) "
                "WHERE status IN ('running', 'cancel_requested') AND lease_token IS NULL"
            )
            self._connection.execute("PRAGMA user_version = 11")

    def _install_ppc_schema(self) -> None:
        self._connection.executescript(
            """
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS trace_events (
                event_id TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                generation INTEGER NOT NULL CHECK(generation > 0),
                candidate_id TEXT NOT NULL REFERENCES candidates(candidate_id),
                task_id TEXT,
                source_attempt_id TEXT REFERENCES evaluation_attempts(attempt_id),
                role TEXT NOT NULL CHECK(role = 'train'),
                ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
                event_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (experiment_id, ordinal)
            );
            CREATE INDEX IF NOT EXISTS trace_events_by_experiment_generation
                ON trace_events(experiment_id, generation, ordinal);
            CREATE TRIGGER IF NOT EXISTS trace_event_insert_guard
            BEFORE INSERT ON trace_events
            WHEN NOT EXISTS (
                SELECT 1 FROM candidates c
                WHERE c.candidate_id = NEW.candidate_id
                  AND c.experiment_id = NEW.experiment_id
                  AND c.generation = NEW.generation
            )
            OR (
                NEW.source_attempt_id IS NOT NULL
                AND NOT EXISTS (
                    SELECT 1 FROM evaluation_attempts a
                    WHERE a.attempt_id = NEW.source_attempt_id
                      AND a.experiment_id = NEW.experiment_id
                      AND a.candidate_id = NEW.candidate_id
                      AND a.role = 'train'
                )
            )
            BEGIN
                SELECT RAISE(ABORT, 'trace event must reference matching train evidence');
            END;
            CREATE TRIGGER IF NOT EXISTS trace_event_no_replace
            BEFORE INSERT ON trace_events
            WHEN EXISTS (SELECT 1 FROM trace_events WHERE event_id = NEW.event_id)
            BEGIN
                SELECT RAISE(ABORT, 'trace events are append-only');
            END;
            CREATE TRIGGER IF NOT EXISTS trace_event_no_update
            BEFORE UPDATE ON trace_events
            BEGIN
                SELECT RAISE(ABORT, 'trace events are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS trace_event_no_delete
            BEFORE DELETE ON trace_events
            BEGIN
                SELECT RAISE(ABORT, 'trace events are immutable');
            END;
            CREATE TABLE IF NOT EXISTS ppc_probe_results (
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                generation INTEGER NOT NULL CHECK(generation > 0),
                probe_index INTEGER NOT NULL CHECK(probe_index > 0),
                candidate_id TEXT NOT NULL REFERENCES candidates(candidate_id),
                attempt_id TEXT NOT NULL UNIQUE REFERENCES evaluation_attempts(attempt_id),
                role TEXT NOT NULL CHECK(role = 'train'),
                score REAL NOT NULL CHECK(score >= 0.0 AND score <= 1.0),
                evidence_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (experiment_id, generation, probe_index),
                UNIQUE (experiment_id, generation, candidate_id)
            );
            CREATE TRIGGER IF NOT EXISTS ppc_probe_insert_guard
            BEFORE INSERT ON ppc_probe_results
            WHEN NOT EXISTS (
                SELECT 1 FROM evaluation_attempts a
                JOIN candidates c ON c.candidate_id = a.candidate_id
                WHERE a.attempt_id = NEW.attempt_id
                  AND a.experiment_id = NEW.experiment_id
                  AND a.candidate_id = NEW.candidate_id
                  AND a.role = 'train'
                  AND a.status = 'completed'
                  AND c.generation = NEW.generation
            )
            BEGIN
                SELECT RAISE(ABORT, 'PPC probe requires a completed matching Train attempt');
            END;
            CREATE TRIGGER IF NOT EXISTS ppc_probe_no_replace
            BEFORE INSERT ON ppc_probe_results
            WHEN EXISTS (
                SELECT 1 FROM ppc_probe_results
                WHERE (experiment_id = NEW.experiment_id
                       AND generation = NEW.generation
                       AND probe_index = NEW.probe_index)
                   OR attempt_id = NEW.attempt_id
            )
            BEGIN
                SELECT RAISE(ABORT, 'PPC probe evidence is immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS ppc_probe_no_update
            BEFORE UPDATE ON ppc_probe_results
            BEGIN
                SELECT RAISE(ABORT, 'PPC probe evidence is immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS ppc_probe_no_delete
            BEFORE DELETE ON ppc_probe_results
            BEGIN
                SELECT RAISE(ABORT, 'PPC probe evidence is immutable');
            END;
            CREATE TABLE IF NOT EXISTS lessons (
                lesson_id TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                source_generation INTEGER NOT NULL CHECK(source_generation > 0),
                source_role TEXT NOT NULL CHECK(source_role = 'train'),
                primary_trace_event_id TEXT NOT NULL REFERENCES trace_events(event_id),
                lesson_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (experiment_id, source_generation)
            );
            CREATE TRIGGER IF NOT EXISTS lesson_insert_guard
            BEFORE INSERT ON lessons
            WHEN NEW.source_role != 'train'
            OR NOT EXISTS (
                SELECT 1 FROM trace_events t
                WHERE t.event_id = NEW.primary_trace_event_id
                  AND t.experiment_id = NEW.experiment_id
                  AND t.generation = NEW.source_generation
                  AND t.role = 'train'
            )
            BEGIN
                SELECT RAISE(ABORT, 'reusable lessons must be Train-derived');
            END;
            CREATE TRIGGER IF NOT EXISTS lesson_no_replace
            BEFORE INSERT ON lessons
            WHEN EXISTS (
                SELECT 1 FROM lessons
                WHERE lesson_id = NEW.lesson_id
                   OR (experiment_id = NEW.experiment_id
                       AND source_generation = NEW.source_generation)
            )
            BEGIN
                SELECT RAISE(ABORT, 'train lessons are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS lesson_no_update
            BEFORE UPDATE ON lessons
            BEGIN
                SELECT RAISE(ABORT, 'train lessons are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS lesson_no_delete
            BEFORE DELETE ON lessons
            BEGIN
                SELECT RAISE(ABORT, 'train lessons are immutable');
            END;
            CREATE TABLE IF NOT EXISTS lesson_evidence (
                lesson_id TEXT NOT NULL REFERENCES lessons(lesson_id),
                trace_event_id TEXT NOT NULL REFERENCES trace_events(event_id),
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                role TEXT NOT NULL CHECK(role = 'train'),
                PRIMARY KEY (lesson_id, trace_event_id)
            );
            CREATE TRIGGER IF NOT EXISTS lesson_evidence_insert_guard
            BEFORE INSERT ON lesson_evidence
            WHEN NOT EXISTS (
                SELECT 1 FROM lessons l
                JOIN trace_events t ON t.event_id = NEW.trace_event_id
                WHERE l.lesson_id = NEW.lesson_id
                  AND l.experiment_id = NEW.experiment_id
                  AND t.experiment_id = NEW.experiment_id
                  AND t.role = 'train'
                  AND t.generation = l.source_generation
                  AND NEW.role = 'train'
            )
            BEGIN
                SELECT RAISE(ABORT, 'lesson evidence must reference same-generation Train traces');
            END;
            CREATE TRIGGER IF NOT EXISTS lesson_evidence_no_replace
            BEFORE INSERT ON lesson_evidence
            WHEN EXISTS (
                SELECT 1 FROM lesson_evidence
                WHERE lesson_id = NEW.lesson_id AND trace_event_id = NEW.trace_event_id
            )
            BEGIN
                SELECT RAISE(ABORT, 'lesson evidence is immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS lesson_evidence_no_update
            BEFORE UPDATE ON lesson_evidence
            BEGIN
                SELECT RAISE(ABORT, 'lesson evidence is immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS lesson_evidence_no_delete
            BEFORE DELETE ON lesson_evidence
            BEGIN
                SELECT RAISE(ABORT, 'lesson evidence is immutable');
            END;
            COMMIT;
            """
        )
        transitions = (
            (source.value, destination.value)
            for source, destinations in EVOLUTION_TRANSITIONS.items()
            for destination in destinations
        )
        with self._transaction():
            self._connection.executemany(
                "INSERT OR IGNORE INTO allowed_state_transitions (from_state, to_state) "
                "VALUES (?, ?)",
                transitions,
            )
            self._connection.execute("PRAGMA user_version = 8")

    def _upgrade_ppc_trace_task_ids(self) -> None:
        with self._transaction():
            columns = {
                str(row["name"])
                for row in self._connection.execute("PRAGMA table_info(trace_events)")
            }
            if "task_id" not in columns:
                self._connection.execute("ALTER TABLE trace_events ADD COLUMN task_id TEXT")
            rows = self._connection.execute(
                "SELECT event_id, event_json FROM trace_events WHERE task_id IS NULL"
            ).fetchall()
            for row in rows:
                event = TraceEvent.model_validate_json(str(row["event_json"]))
                self._connection.execute(
                    "UPDATE trace_events SET task_id = ? WHERE event_id = ?",
                    (event.task_id, str(row["event_id"])),
                )
            self._connection.execute("PRAGMA user_version = 8")

    def _install_candidate_git_schema(self) -> None:
        self._connection.executescript(
            """
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS candidate_git_snapshots (
                candidate_id TEXT PRIMARY KEY REFERENCES candidates(candidate_id),
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                parent_candidate_id TEXT,
                commit_id TEXT NOT NULL,
                parent_commit_id TEXT,
                tree_id TEXT NOT NULL,
                diff_digest TEXT NOT NULL,
                changed_paths_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (experiment_id, commit_id)
            );
            CREATE TRIGGER IF NOT EXISTS candidate_git_snapshot_insert_guard
            BEFORE INSERT ON candidate_git_snapshots
            WHEN NOT EXISTS (
                SELECT 1 FROM candidates child
                WHERE child.candidate_id = NEW.candidate_id
                  AND child.experiment_id = NEW.experiment_id
                  AND child.parent_candidate_id IS NEW.parent_candidate_id
                  AND (
                    (child.parent_candidate_id IS NULL AND NEW.parent_commit_id IS NULL)
                    OR EXISTS (
                        SELECT 1 FROM candidate_git_snapshots parent
                        WHERE parent.candidate_id = child.parent_candidate_id
                          AND parent.commit_id = NEW.parent_commit_id
                          AND parent.experiment_id = child.experiment_id
                    )
                  )
            )
            BEGIN
                SELECT RAISE(ABORT, 'candidate Git snapshot must match its frozen parent');
            END;
            CREATE TRIGGER IF NOT EXISTS candidate_git_snapshot_no_replace
            BEFORE INSERT ON candidate_git_snapshots
            WHEN EXISTS (
                SELECT 1 FROM candidate_git_snapshots
                WHERE candidate_id = NEW.candidate_id OR commit_id = NEW.commit_id
            )
            BEGIN
                SELECT RAISE(ABORT, 'candidate Git snapshots are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS candidate_git_snapshot_no_update
            BEFORE UPDATE ON candidate_git_snapshots
            BEGIN
                SELECT RAISE(ABORT, 'candidate Git snapshots are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS candidate_git_snapshot_no_delete
            BEFORE DELETE ON candidate_git_snapshots
            BEGIN
                SELECT RAISE(ABORT, 'candidate Git snapshots are immutable');
            END;
            PRAGMA user_version = 5;
            COMMIT;
            """
        )

    def _install_sealed_assessment_schema(self) -> None:
        self._connection.executescript(
            """
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS final_candidate_freezes (
                candidate_id TEXT PRIMARY KEY REFERENCES candidates(candidate_id),
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                candidate_tree_digest TEXT NOT NULL,
                git_commit TEXT NOT NULL,
                git_tree_id TEXT NOT NULL,
                diff_digest TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (experiment_id, candidate_id)
            );
            CREATE TRIGGER IF NOT EXISTS final_candidate_freeze_insert_guard
            BEFORE INSERT ON final_candidate_freezes
            WHEN NOT EXISTS (
                SELECT 1
                FROM experiments e
                JOIN candidates c ON c.experiment_id = e.experiment_id
                JOIN candidate_git_snapshots s ON s.candidate_id = c.candidate_id
                JOIN certified_evaluations cert
                    ON cert.experiment_id = c.experiment_id
                   AND cert.candidate_id = c.candidate_id
                   AND cert.role = 'gate'
                WHERE e.experiment_id = NEW.experiment_id
                  AND e.state = 'completed'
                  AND e.frontier_candidate_id = NEW.candidate_id
                  AND c.candidate_id = NEW.candidate_id
                  AND c.status = 'accepted'
                  AND c.tree_digest = NEW.candidate_tree_digest
                  AND s.commit_id = NEW.git_commit
                  AND s.tree_id = NEW.git_tree_id
                  AND s.diff_digest = NEW.diff_digest
            )
            BEGIN
                SELECT RAISE(ABORT, 'final freeze requires an accepted completed frontier');
            END;
            CREATE TRIGGER IF NOT EXISTS final_candidate_freeze_no_replace
            BEFORE INSERT ON final_candidate_freezes
            WHEN EXISTS (
                SELECT 1 FROM final_candidate_freezes
                WHERE candidate_id = NEW.candidate_id
            )
            BEGIN
                SELECT RAISE(ABORT, 'final candidate freezes are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS final_candidate_freeze_no_update
            BEFORE UPDATE ON final_candidate_freezes
            BEGIN
                SELECT RAISE(ABORT, 'final candidate freezes are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS final_candidate_freeze_no_delete
            BEFORE DELETE ON final_candidate_freezes
            BEGIN
                SELECT RAISE(ABORT, 'final candidate freezes are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS frozen_candidate_must_remain_accepted
            BEFORE UPDATE OF status ON candidates
            WHEN NEW.status != 'accepted'
             AND EXISTS (
                SELECT 1 FROM final_candidate_freezes
                WHERE candidate_id = OLD.candidate_id
            )
            BEGIN
                SELECT RAISE(ABORT, 'a frozen final candidate must remain accepted');
            END;
            CREATE TABLE IF NOT EXISTS sealed_assessment_authorizations (
                authorization_id TEXT PRIMARY KEY,
                experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                candidate_id TEXT NOT NULL REFERENCES candidates(candidate_id),
                candidate_tree_digest TEXT NOT NULL,
                git_commit TEXT NOT NULL,
                authorized_at TEXT NOT NULL,
                UNIQUE (experiment_id, candidate_id, authorization_id)
            );
            CREATE INDEX IF NOT EXISTS authorizations_by_candidate
                ON sealed_assessment_authorizations(experiment_id, candidate_id);
            CREATE TRIGGER IF NOT EXISTS sealed_authorization_insert_guard
            BEFORE INSERT ON sealed_assessment_authorizations
            WHEN NOT EXISTS (
                SELECT 1
                FROM final_candidate_freezes f
                JOIN experiments e ON e.experiment_id = f.experiment_id
                JOIN candidates c ON c.candidate_id = f.candidate_id
                WHERE f.experiment_id = NEW.experiment_id
                  AND f.candidate_id = NEW.candidate_id
                  AND f.candidate_tree_digest = NEW.candidate_tree_digest
                  AND f.git_commit = NEW.git_commit
                  AND e.state = 'completed'
                  AND e.frontier_candidate_id = NEW.candidate_id
                  AND c.status = 'accepted'
            )
            BEGIN
                SELECT RAISE(ABORT, 'sealed authorization requires the persisted final freeze');
            END;
            CREATE TRIGGER IF NOT EXISTS sealed_authorization_no_replace
            BEFORE INSERT ON sealed_assessment_authorizations
            WHEN EXISTS (
                SELECT 1 FROM sealed_assessment_authorizations
                WHERE authorization_id = NEW.authorization_id
            )
            BEGIN
                SELECT RAISE(ABORT, 'sealed assessment authorizations are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS sealed_authorization_no_update
            BEFORE UPDATE ON sealed_assessment_authorizations
            BEGIN
                SELECT RAISE(ABORT, 'sealed assessment authorizations are immutable');
            END;
            CREATE TRIGGER IF NOT EXISTS sealed_authorization_no_delete
            BEFORE DELETE ON sealed_assessment_authorizations
            BEGIN
                SELECT RAISE(ABORT, 'sealed assessment authorizations are immutable');
            END;
            PRAGMA user_version = 6;
            COMMIT;
            """
        )

    def _install_write_guards(self) -> None:
        transitions = (
            (source.value, destination.value)
            for source, destinations in EVOLUTION_TRANSITIONS.items()
            for destination in destinations
        )
        with self._transaction():
            self._connection.executemany(
                "INSERT OR IGNORE INTO allowed_state_transitions (from_state, to_state) "
                "VALUES (?, ?)",
                transitions,
            )
            self._connection.execute(
                """
                CREATE TRIGGER IF NOT EXISTS certified_evaluations_no_replace
                BEFORE INSERT ON certified_evaluations
                WHEN EXISTS (
                    SELECT 1 FROM certified_evaluations
                    WHERE evaluation_key = NEW.evaluation_key
                       OR source_attempt_id = NEW.source_attempt_id
                )
                BEGIN
                    SELECT RAISE(ABORT, 'certified evaluations are immutable');
                END
                """
            )
            self._connection.execute(
                """
                CREATE TRIGGER IF NOT EXISTS evaluation_attempts_no_replace
                BEFORE INSERT ON evaluation_attempts
                WHEN EXISTS (
                    SELECT 1 FROM evaluation_attempts WHERE attempt_id = NEW.attempt_id
                )
                BEGIN
                    SELECT RAISE(ABORT, 'evaluation attempts are append-only');
                END
                """
            )
            self._connection.execute(
                """
                CREATE TRIGGER IF NOT EXISTS experiment_resume_state_guard
                BEFORE UPDATE OF state, resume_state ON experiments
                WHEN (
                    NEW.state = 'interrupted'
                    AND NEW.resume_state IS NOT CASE OLD.state
                        WHEN 'interrupted' THEN OLD.resume_state ELSE OLD.state END
                )
                OR (
                    OLD.state = 'interrupted' AND NEW.state NOT IN ('interrupted', 'failed')
                    AND NEW.state IS NOT OLD.resume_state
                )
                BEGIN
                    SELECT RAISE(ABORT, 'recovery must use the saved resume state');
                END
                """
            )
            self._connection.execute("PRAGMA user_version = 4")

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()

    @staticmethod
    def _dump_json(value: object) -> str:
        if isinstance(value, BaseModel):
            payload: object = value.model_dump(mode="json")
        else:
            payload = value
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @staticmethod
    def _payload_json(payload: dict[str, str | int | float | bool | None] | None) -> str:
        return json.dumps(payload or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def create_experiment(
        self,
        config: ExperimentDefinition,
        manifest_hash: str,
        comparability_key: str,
    ) -> str:
        experiment_id = f"experiment-{uuid.uuid4().hex}"
        now = self._now()
        with self._transaction():
            self._connection.execute(
                """
                INSERT INTO experiments (
                    experiment_id, config_json, state, manifest_hash, comparability_key,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    experiment_id,
                    self._dump_json(config),
                    EvolutionState.INITIALIZED.value,
                    manifest_hash,
                    comparability_key,
                    now,
                    now,
                ),
            )
            self._insert_event(
                experiment_id,
                None,
                EvolutionState.INITIALIZED,
                0,
                None,
                {"event": "experiment_created"},
                now,
            )
        return experiment_id

    def get_experiment(self, experiment_id: str) -> ExperimentCheckpoint:
        row = self._connection.execute(
            "SELECT * FROM experiments WHERE experiment_id = ?",
            (experiment_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown experiment: {experiment_id}")
        candidate_ids = cast(list[str], json.loads(str(row["current_candidate_ids_json"])))
        resume_value = row["resume_state"]
        return ExperimentCheckpoint(
            experiment_id=str(row["experiment_id"]),
            config=ExperimentDefinition.model_validate_json(str(row["config_json"])),
            state=EvolutionState(str(row["state"])),
            resume_state=EvolutionState(str(resume_value)) if resume_value else None,
            current_generation=int(row["current_generation"]),
            frontier_candidate_id=(
                str(row["frontier_candidate_id"]) if row["frontier_candidate_id"] else None
            ),
            training_candidate_id=(
                str(row["training_candidate_id"]) if row["training_candidate_id"] else None
            ),
            current_candidate_ids=tuple(candidate_ids),
            manifest_hash=str(row["manifest_hash"]),
            comparability_key=str(row["comparability_key"]),
            last_error=str(row["last_error"]) if row["last_error"] else None,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def list_experiments(self) -> tuple[ExperimentCheckpoint, ...]:
        rows = self._connection.execute(
            "SELECT experiment_id FROM experiments ORDER BY created_at, experiment_id"
        ).fetchall()
        return tuple(self.get_experiment(str(row["experiment_id"])) for row in rows)

    def enqueue_job(
        self,
        experiment_id: str,
        *,
        operation: str,
        idempotency_key: str,
        request_fingerprint: str,
    ) -> tuple[StoredJob, bool]:
        """Persist a run operation once per idempotency key and request fingerprint."""
        if operation not in {"run", "resume"}:
            raise ValueError("durable job operation must be 'run' or 'resume'")
        if not idempotency_key or len(idempotency_key) > 128:
            raise ValueError("idempotency_key must contain 1 to 128 characters")
        if not request_fingerprint.startswith("sha256:") or len(request_fingerprint) != 71:
            raise ValueError("request_fingerprint must be a SHA-256 digest")
        with self._transaction():
            experiment = self._connection.execute(
                "SELECT experiment_id, state FROM experiments WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            if experiment is None:
                raise KeyError(f"unknown experiment: {experiment_id}")
            existing_request = self._connection.execute(
                "SELECT * FROM job_requests WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing_request is not None:
                if (
                    str(existing_request["experiment_id"]) != experiment_id
                    or str(existing_request["operation"]) != operation
                    or str(existing_request["request_fingerprint"]) != request_fingerprint
                ):
                    raise StoreIntegrityError(
                        "idempotency key was already used for a different job request"
                    )
                return self.get_job(str(existing_request["job_id"])), False

            experiment_state = EvolutionState(str(experiment["state"]))
            interrupted_row = None
            if operation == "resume":
                interrupted_row = self._connection.execute(
                    "SELECT * FROM jobs WHERE experiment_id = ? AND status = 'interrupted' "
                    "ORDER BY updated_at DESC, job_id DESC LIMIT 1",
                    (experiment_id,),
                ).fetchone()
            can_resume_initial_state = (
                operation == "resume"
                and experiment_state is EvolutionState.INITIALIZED
                and interrupted_row is not None
            )
            is_allowed_state = (
                experiment_state is EvolutionState.INITIALIZED
                if operation == "run"
                else experiment_state is EvolutionState.INTERRUPTED or can_resume_initial_state
            )
            if not is_allowed_state:
                raise StoreIntegrityError(
                    f"experiment cannot accept {operation} from {experiment_state.value}"
                )

            if operation == "resume":
                if interrupted_row is not None:
                    job_id = str(interrupted_row["job_id"])
                    now = self._now()
                    self._connection.execute(
                        """
                        UPDATE jobs SET status = 'queued', operation = 'resume',
                            attempt_number = attempt_number + 1, error = NULL,
                            updated_at = ?, finished_at = NULL
                        WHERE job_id = ? AND status = 'interrupted'
                        """,
                        (now, job_id),
                    )
                    self._connection.execute(
                        """
                        INSERT INTO job_requests (
                            idempotency_key, experiment_id, operation,
                            request_fingerprint, job_id, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            idempotency_key,
                            experiment_id,
                            operation,
                            request_fingerprint,
                            job_id,
                            now,
                        ),
                    )
                    row = self._connection.execute(
                        "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
                    ).fetchone()
                    if row is None:
                        raise StoreIntegrityError("resumed durable job disappeared")
                    return self._job_from_row(row), True

            job_id = f"job-{uuid.uuid4().hex}"
            now = self._now()
            try:
                self._connection.execute(
                    """
                    INSERT INTO jobs (
                        job_id, experiment_id, operation, idempotency_key,
                        request_fingerprint, status, attempt_number, progress_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, '{}', ?, ?)
                    """,
                    (
                        job_id,
                        experiment_id,
                        operation,
                        idempotency_key,
                        request_fingerprint,
                        JobStatus.QUEUED.value,
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise StoreIntegrityError(
                    "experiment already has an active durable job"
                ) from exc
            self._connection.execute(
                """
                INSERT INTO job_requests (
                    idempotency_key, experiment_id, operation,
                    request_fingerprint, job_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    idempotency_key,
                    experiment_id,
                    operation,
                    request_fingerprint,
                    job_id,
                    now,
                ),
            )
            row = self._connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        if row is None:
            raise StoreIntegrityError("new durable job disappeared")
        return self._job_from_row(row), True

    def get_job(self, job_id: str) -> StoredJob:
        row = self._connection.execute(
            "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown job: {job_id}")
        return self._job_from_row(row)

    def latest_job_for_experiment(self, experiment_id: str) -> StoredJob | None:
        row = self._connection.execute(
            "SELECT * FROM jobs WHERE experiment_id = ? "
            "ORDER BY created_at DESC, job_id DESC LIMIT 1",
            (experiment_id,),
        ).fetchone()
        return self._job_from_row(row) if row is not None else None

    def latest_active_job_for_experiment(self, experiment_id: str) -> StoredJob | None:
        row = self._connection.execute(
            "SELECT * FROM jobs WHERE experiment_id = ? "
            "AND status IN ('queued', 'running', 'cancel_requested') "
            "ORDER BY created_at DESC, job_id DESC LIMIT 1",
            (experiment_id,),
        ).fetchone()
        return self._job_from_row(row) if row is not None else None

    def peek_next_job(self) -> StoredJob | None:
        """Read the next durable operation without claiming it for execution."""
        row = self._connection.execute(
            "SELECT * FROM jobs WHERE status IN ('queued', 'interrupted') "
            "ORDER BY created_at, job_id LIMIT 1"
        ).fetchone()
        return self._job_from_row(row) if row is not None else None

    def claim_next_job(
        self,
        worker_id: str,
        *,
        process_id: int,
        lease_seconds: int = 30,
    ) -> StoredJob | None:
        """Atomically lease one queued or reconciled operation to a worker."""
        if not worker_id or len(worker_id) > 96:
            raise ValueError("worker_id must contain 1 to 96 characters")
        if process_id < 1 or lease_seconds < 1:
            raise ValueError("process_id and lease_seconds must be positive")
        now = self._now()
        lease_expiry = (datetime.fromisoformat(now) + timedelta(seconds=lease_seconds)).isoformat()
        lease_token = uuid.uuid4().hex
        self.reconcile_expired_jobs(now=now)
        with self._transaction():
            self._connection.execute(
                """
                INSERT INTO worker_instances (worker_id, process_id, status, last_seen_at)
                VALUES (?, ?, 'working', ?)
                ON CONFLICT(worker_id) DO UPDATE SET
                    process_id = excluded.process_id,
                    status = 'working',
                    last_seen_at = excluded.last_seen_at
                """,
                (worker_id, process_id, now),
            )
            row = self._connection.execute(
                "SELECT job_id, status FROM jobs "
                "WHERE status IN ('queued', 'interrupted') "
                "ORDER BY created_at, job_id LIMIT 1"
            ).fetchone()
            if row is None:
                self._connection.execute(
                    "UPDATE worker_instances SET status = 'idle' WHERE worker_id = ?",
                    (worker_id,),
                )
                return None
            job_id = str(row["job_id"])
            old_status = JobStatus(str(row["status"]))
            attempt_increment = int(old_status is JobStatus.INTERRUPTED)
            cursor = self._connection.execute(
                """
                UPDATE jobs SET status = 'running', attempt_number = attempt_number + ?,
                    worker_id = ?, lease_token = ?, lease_expires_at = ?,
                    heartbeat_at = ?, error = NULL,
                    updated_at = ?
                WHERE job_id = ? AND status = ?
                """,
                (
                    attempt_increment,
                    worker_id,
                    lease_token,
                    lease_expiry,
                    now,
                    now,
                    job_id,
                    old_status.value,
                ),
            )
            if cursor.rowcount != 1:
                raise StoreIntegrityError("durable job was claimed by another worker")
            job_row = self._connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        if job_row is None:
            raise StoreIntegrityError("claimed durable job disappeared")
        return self._job_from_row(job_row)

    def heartbeat_job(
        self,
        lease: JobLease,
        *,
        lease_seconds: int = 30,
        stage_checkpoint: str | None = None,
        progress: dict[str, str | int | float | bool | None] | None = None,
    ) -> StoredJob:
        if lease_seconds < 1:
            raise ValueError("lease_seconds must be positive")
        progress_json = self._payload_json(progress)
        if len(progress_json) > 10_000:
            raise ValueError("durable job progress exceeds 10000 characters")
        now = self._now()
        lease_expiry = (datetime.fromisoformat(now) + timedelta(seconds=lease_seconds)).isoformat()
        with self._transaction():
            self._assert_job_lease_locked(lease)
            cursor = self._connection.execute(
                """
                UPDATE jobs SET lease_expires_at = ?, heartbeat_at = ?,
                    stage_checkpoint = ?, progress_json = ?, updated_at = ?
                WHERE job_id = ? AND worker_id = ? AND lease_token = ?
                  AND status IN ('running', 'cancel_requested')
                  AND lease_expires_at > ?
                """,
                (
                    lease_expiry,
                    now,
                    stage_checkpoint,
                    progress_json,
                    now,
                    lease.job_id,
                    lease.worker_id,
                    lease.token,
                    now,
                ),
            )
            if cursor.rowcount != 1:
                raise JobLeaseLostError("worker no longer owns the durable job lease")
            self._connection.execute(
                "UPDATE worker_instances SET status = 'working', last_seen_at = ? "
                "WHERE worker_id = ?",
                (now, lease.worker_id),
            )
            row = self._connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (lease.job_id,)
            ).fetchone()
        if row is None:
            raise StoreIntegrityError("heartbeated durable job disappeared")
        return self._job_from_row(row)

    def complete_job(self, lease: JobLease) -> StoredJob:
        return self._finish_job(lease, JobStatus.COMPLETED, None)

    def cancel_job(self, lease: JobLease) -> StoredJob:
        return self._finish_job(lease, JobStatus.CANCELLED, None)

    def fail_job(self, lease: JobLease, error: str) -> StoredJob:
        safe_error = " ".join(error.split())[:500] or "worker reported an unspecified error"
        return self._finish_job(lease, JobStatus.FAILED, safe_error)

    def _finish_job(
        self,
        lease: JobLease,
        status: JobStatus,
        error: str | None,
    ) -> StoredJob:
        now = self._now()
        with self._transaction():
            self._assert_job_lease_locked(lease)
            cursor = self._connection.execute(
                """
                UPDATE jobs SET status = ?, worker_id = NULL, lease_token = NULL,
                    lease_expires_at = NULL,
                    error = ?, finished_at = ?, updated_at = ?
                WHERE job_id = ? AND worker_id = ? AND lease_token = ?
                  AND status IN ('running', 'cancel_requested')
                  AND lease_expires_at > ?
                """,
                (
                    status.value,
                    error,
                    now,
                    now,
                    lease.job_id,
                    lease.worker_id,
                    lease.token,
                    now,
                ),
            )
            if cursor.rowcount != 1:
                raise JobLeaseLostError("only the current worker lease can finish a job")
            self._connection.execute(
                "UPDATE worker_instances SET status = 'idle', last_seen_at = ? "
                "WHERE worker_id = ?",
                (now, lease.worker_id),
            )
            row = self._connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (lease.job_id,)
            ).fetchone()
        if row is None:
            raise StoreIntegrityError("finished durable job disappeared")
        return self._job_from_row(row)

    def request_job_cancellation(self, job_id: str) -> StoredJob:
        now = self._now()
        with self._transaction():
            row = self._connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown job: {job_id}")
            status = JobStatus(str(row["status"]))
            if status is JobStatus.CANCEL_REQUESTED:
                return self._job_from_row(row)
            if status not in {JobStatus.QUEUED, JobStatus.RUNNING}:
                raise StoreIntegrityError(f"job cannot be cancelled from {status.value}")
            next_status = (
                JobStatus.CANCELLED if status is JobStatus.QUEUED else JobStatus.CANCEL_REQUESTED
            )
            self._connection.execute(
                """
                UPDATE jobs SET status = ?, updated_at = ?,
                    finished_at = CASE WHEN ? = 'cancelled' THEN ? ELSE finished_at END,
                    worker_id = CASE WHEN ? = 'cancelled' THEN NULL ELSE worker_id END,
                    lease_token = CASE WHEN ? = 'cancelled' THEN NULL ELSE lease_token END,
                    lease_expires_at = CASE WHEN ? = 'cancelled' THEN NULL ELSE lease_expires_at END
                WHERE job_id = ?
                """,
                (
                    next_status.value,
                    now,
                    next_status.value,
                    now,
                    next_status.value,
                    next_status.value,
                    next_status.value,
                    job_id,
                ),
            )
            updated = self._connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        if updated is None:
            raise StoreIntegrityError("cancelled durable job disappeared")
        return self._job_from_row(updated)

    def reconcile_expired_jobs(self, *, now: str | None = None) -> int:
        current_time = now or self._now()
        with self._transaction():
            interrupted = self._connection.execute(
                """
                UPDATE jobs SET status = 'interrupted', worker_id = NULL,
                    lease_token = NULL, lease_expires_at = NULL,
                    error = 'worker lease expired', updated_at = ?
                WHERE status = 'running'
                  AND lease_expires_at <= ?
                """,
                (current_time, current_time),
            )
            cancelled = self._connection.execute(
                """
                UPDATE jobs SET status = 'cancelled', worker_id = NULL,
                    lease_token = NULL, lease_expires_at = NULL,
                    error = 'cancellation completed after worker exit',
                    finished_at = ?, updated_at = ?
                WHERE status = 'cancel_requested' AND lease_expires_at <= ?
                """,
                (current_time, current_time, current_time),
            )
        return interrupted.rowcount + cancelled.rowcount

    def heartbeat_worker(
        self,
        worker_id: str,
        process_id: int,
        *,
        status: str = "idle",
    ) -> WorkerHealth:
        if status not in {"idle", "working", "stopped"}:
            raise ValueError("worker status must be idle, working, or stopped")
        if not worker_id or len(worker_id) > 96 or process_id < 1:
            raise ValueError("worker identity is invalid")
        now = self._now()
        with self._transaction():
            self._connection.execute(
                """
                INSERT INTO worker_instances (worker_id, process_id, status, last_seen_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(worker_id) DO UPDATE SET
                    process_id = excluded.process_id,
                    status = excluded.status,
                    last_seen_at = excluded.last_seen_at
                """,
                (worker_id, process_id, status, now),
            )
        return WorkerHealth(
            status="offline" if status == "stopped" else "online",
            worker_id=worker_id,
            last_seen_at=now,
        )

    def worker_health(self, *, max_age_seconds: int = 15) -> WorkerHealth:
        row = self._connection.execute(
            "SELECT worker_id, status, last_seen_at FROM worker_instances "
            "ORDER BY last_seen_at DESC, worker_id LIMIT 1"
        ).fetchone()
        if row is None:
            return WorkerHealth(status="offline", worker_id=None, last_seen_at=None)
        last_seen = str(row["last_seen_at"])
        age = (datetime.now(UTC) - datetime.fromisoformat(last_seen)).total_seconds()
        online = age <= max_age_seconds and str(row["status"]) != "stopped"
        return WorkerHealth(
            status="online" if online else "offline",
            worker_id=str(row["worker_id"]),
            last_seen_at=last_seen,
        )

    @staticmethod
    def _job_from_row(row: sqlite3.Row) -> StoredJob:
        raw_progress = json.loads(str(row["progress_json"]))
        if not isinstance(raw_progress, dict):
            raise StoreIntegrityError("durable job progress must be an object")
        return StoredJob(
            job_id=str(row["job_id"]),
            experiment_id=str(row["experiment_id"]),
            operation=str(row["operation"]),
            idempotency_key=str(row["idempotency_key"]),
            request_fingerprint=str(row["request_fingerprint"]),
            status=JobStatus(str(row["status"])),
            attempt_number=int(row["attempt_number"]),
            stage_checkpoint=str(row["stage_checkpoint"]) if row["stage_checkpoint"] else None,
            progress=raw_progress,
            worker_id=str(row["worker_id"]) if row["worker_id"] else None,
            lease_token=str(row["lease_token"]) if row["lease_token"] else None,
            lease_expires_at=(
                str(row["lease_expires_at"]) if row["lease_expires_at"] else None
            ),
            heartbeat_at=str(row["heartbeat_at"]) if row["heartbeat_at"] else None,
            error=str(row["error"]) if row["error"] else None,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            finished_at=str(row["finished_at"]) if row["finished_at"] else None,
        )

    def transition(
        self,
        experiment_id: str,
        expected_state: EvolutionState,
        to_state: EvolutionState,
        *,
        generation: int | None = None,
        candidate_id: str | None = None,
        payload: dict[str, str | int | float | bool | None] | None = None,
    ) -> None:
        now = self._now()
        with self._transaction():
            row = self._connection.execute(
                "SELECT state, current_generation, resume_state "
                "FROM experiments WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown experiment: {experiment_id}")
            if str(row["state"]) != expected_state.value:
                raise StoreIntegrityError("state transition checkpoint changed unexpectedly")
            if to_state not in EVOLUTION_TRANSITIONS[expected_state]:
                raise StoreIntegrityError(
                    f"illegal state transition {expected_state.value} -> {to_state.value}"
                )
            if expected_state is EvolutionState.INTERRUPTED and to_state is not (
                EvolutionState.FAILED
            ):
                if row["resume_state"] != to_state.value:
                    raise StoreIntegrityError("recovery must use the saved resume state")
            current_generation = int(row["current_generation"])
            if (
                expected_state in {EvolutionState.BASELINING, EvolutionState.NEXT_GENERATION}
                and to_state is EvolutionState.ANALYZING
            ):
                if generation != current_generation + 1:
                    raise StoreIntegrityError("entering ANALYZING must increment generation by one")
            elif generation is not None and generation != current_generation:
                raise StoreIntegrityError("generation may change only when entering ANALYZING")
            next_generation = generation if generation is not None else current_generation
            self._connection.execute(
                """
                UPDATE experiments
                SET state = ?, resume_state = NULL, current_generation = ?,
                    last_error = NULL, updated_at = ?
                WHERE experiment_id = ?
                """,
                (to_state.value, next_generation, now, experiment_id),
            )
            self._insert_event(
                experiment_id,
                expected_state,
                to_state,
                next_generation,
                candidate_id,
                payload,
                now,
            )

    def mark_interrupted(self, experiment_id: str, resume_state: EvolutionState) -> None:
        now = self._now()
        with self._transaction():
            row = self._connection.execute(
                "SELECT state, resume_state, current_generation "
                "FROM experiments WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown experiment: {experiment_id}")
            current = EvolutionState(str(row["state"]))
            if current in {EvolutionState.COMPLETED, EvolutionState.FAILED}:
                return
            if current is EvolutionState.INTERRUPTED:
                if str(row["resume_state"]) != resume_state.value:
                    raise StoreIntegrityError("duplicate interruption changed its resume state")
                return
            if EvolutionState.INTERRUPTED not in EVOLUTION_TRANSITIONS[current]:
                raise StoreIntegrityError(f"state {current.value} cannot be interrupted")
            if resume_state is not current:
                raise StoreIntegrityError("interruption must preserve the current state")
            self._connection.execute(
                """
                UPDATE experiments SET state = ?, resume_state = ?, updated_at = ?
                WHERE experiment_id = ?
                """,
                (
                    EvolutionState.INTERRUPTED.value,
                    resume_state.value,
                    now,
                    experiment_id,
                ),
            )
            self._insert_event(
                experiment_id,
                current,
                EvolutionState.INTERRUPTED,
                int(row["current_generation"]),
                None,
                {"resume_state": resume_state.value},
                now,
            )

    def fail_experiment(self, experiment_id: str, reason: str) -> None:
        now = self._now()
        safe_reason = reason[:500]
        with self._transaction():
            row = self._connection.execute(
                "SELECT state, current_generation FROM experiments WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown experiment: {experiment_id}")
            current = EvolutionState(str(row["state"]))
            if current in {EvolutionState.COMPLETED, EvolutionState.FAILED}:
                return
            if EvolutionState.FAILED not in EVOLUTION_TRANSITIONS[current]:
                raise StoreIntegrityError(f"state {current.value} cannot fail")
            self._connection.execute(
                """
                UPDATE experiments
                SET state = ?, resume_state = NULL, last_error = ?, updated_at = ?
                WHERE experiment_id = ?
                """,
                (EvolutionState.FAILED.value, safe_reason, now, experiment_id),
            )
            self._insert_event(
                experiment_id,
                current,
                EvolutionState.FAILED,
                int(row["current_generation"]),
                None,
                {"reason": safe_reason},
                now,
            )

    def save_current_candidate_ids(
        self,
        experiment_id: str,
        candidate_ids: tuple[str, ...],
    ) -> None:
        with self._transaction():
            self._connection.execute(
                """
                UPDATE experiments
                SET current_candidate_ids_json = ?, updated_at = ?
                WHERE experiment_id = ?
                """,
                (self._dump_json(list(candidate_ids)), self._now(), experiment_id),
            )

    def save_baseline_frontier(self, experiment_id: str, candidate_id: str) -> None:
        with self._transaction():
            self._connection.execute(
                """
                UPDATE experiments
                SET frontier_candidate_id = ?, training_candidate_id = ?, updated_at = ?
                WHERE experiment_id = ?
                """,
                (candidate_id, candidate_id, self._now(), experiment_id),
            )

    def save_training_candidate(self, experiment_id: str, candidate_id: str) -> None:
        with self._transaction():
            self._connection.execute(
                "UPDATE experiments SET training_candidate_id = ?, updated_at = ? "
                "WHERE experiment_id = ?",
                (candidate_id, self._now(), experiment_id),
            )

    def add_candidate(self, experiment_id: str, version: CandidateVersion) -> None:
        now = self._now()
        with self._transaction():
            existing = self._connection.execute(
                "SELECT experiment_id, snapshot_json FROM candidates WHERE candidate_id = ?",
                (version.candidate_id,),
            ).fetchone()
            snapshot = self._dump_json(version)
            if existing is not None:
                if (
                    str(existing["experiment_id"]) != experiment_id
                    or str(existing["snapshot_json"]) != snapshot
                ):
                    raise StoreIntegrityError("candidate ID already names a different snapshot")
                return
            if version.parent_candidate_id is not None:
                parent = self._connection.execute(
                    "SELECT experiment_id FROM candidates WHERE candidate_id = ?",
                    (version.parent_candidate_id,),
                ).fetchone()
                if parent is None or str(parent["experiment_id"]) != experiment_id:
                    raise StoreIntegrityError("candidate parent must belong to this experiment")
            self._connection.execute(
                """
                INSERT INTO candidates (
                    candidate_id, experiment_id, generation, parent_candidate_id,
                    tree_digest, snapshot_json, status, score, decision_reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version.candidate_id,
                    experiment_id,
                    version.generation,
                    version.parent_candidate_id,
                    version.tree_digest,
                    snapshot,
                    version.status.value,
                    version.score,
                    version.decision_reason,
                    now,
                ),
            )

    def save_candidate_git_snapshot(
        self,
        experiment_id: str,
        snapshot: CandidateGitSnapshotRecord,
    ) -> CandidateGitSnapshotRecord:
        """Persist one immutable Git receipt separate from the immutable candidate JSON."""
        candidate = self.get_candidate(snapshot.candidate_id).version
        if candidate.parent_candidate_id != snapshot.parent_candidate_id:
            raise StoreIntegrityError("Git snapshot parent ID does not match the candidate lineage")
        if snapshot.parent_candidate_id is None:
            if snapshot.parent_commit_id is not None:
                raise StoreIntegrityError("baseline Git snapshot cannot have a parent commit")
        else:
            parent_snapshot = self.get_candidate_git_snapshot(snapshot.parent_candidate_id)
            if parent_snapshot is None or parent_snapshot.commit_id != snapshot.parent_commit_id:
                raise StoreIntegrityError("child Git snapshot parent commit is not certified")

        existing = self.get_candidate_git_snapshot(snapshot.candidate_id)
        if existing is not None:
            if existing != snapshot:
                raise StoreIntegrityError("candidate Git snapshot metadata is immutable")
            return existing

        try:
            with self._transaction():
                self._connection.execute(
                    """
                    INSERT INTO candidate_git_snapshots (
                        candidate_id, experiment_id, parent_candidate_id, commit_id,
                        parent_commit_id, tree_id, diff_digest, changed_paths_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot.candidate_id,
                        experiment_id,
                        snapshot.parent_candidate_id,
                        snapshot.commit_id,
                        snapshot.parent_commit_id,
                        snapshot.tree_id,
                        snapshot.diff_digest,
                        json.dumps(
                            snapshot.changed_paths, ensure_ascii=False, separators=(",", ":")
                        ),
                        self._now(),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise StoreIntegrityError(
                "candidate Git snapshot receipt failed integrity checks"
            ) from exc
        return snapshot

    def get_candidate_git_snapshot(
        self,
        candidate_id: str,
    ) -> CandidateGitSnapshotRecord | None:
        row = self._connection.execute(
            "SELECT * FROM candidate_git_snapshots WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
        if row is None:
            return None
        paths = cast(tuple[str, ...], tuple(json.loads(str(row["changed_paths_json"]))))
        return CandidateGitSnapshotRecord(
            candidate_id=str(row["candidate_id"]),
            parent_candidate_id=(
                str(row["parent_candidate_id"]) if row["parent_candidate_id"] else None
            ),
            commit_id=str(row["commit_id"]),
            parent_commit_id=str(row["parent_commit_id"]) if row["parent_commit_id"] else None,
            tree_id=str(row["tree_id"]),
            diff_digest=str(row["diff_digest"]),
            changed_paths=paths,
        )

    def save_final_candidate_freeze(
        self,
        experiment_id: str,
        candidate_id: str,
    ) -> FinalCandidateFreezeRecord:
        """Persist a freeze only for the accepted, certified final frontier."""
        row = self._connection.execute(
            """
            SELECT c.tree_digest, c.status, e.state, e.frontier_candidate_id,
                   s.commit_id, s.tree_id, s.diff_digest
            FROM candidates c
            JOIN experiments e ON e.experiment_id = c.experiment_id
            JOIN candidate_git_snapshots s ON s.candidate_id = c.candidate_id
            WHERE c.experiment_id = ? AND c.candidate_id = ?
              AND EXISTS (
                  SELECT 1 FROM certified_evaluations cert
                  WHERE cert.experiment_id = c.experiment_id
                    AND cert.candidate_id = c.candidate_id
                    AND cert.role = 'gate'
              )
            """,
            (experiment_id, candidate_id),
        ).fetchone()
        if (
            row is None
            or str(row["status"]) != CandidateStatus.ACCEPTED.value
            or str(row["state"]) != EvolutionState.COMPLETED.value
            or str(row["frontier_candidate_id"]) != candidate_id
        ):
            raise StoreIntegrityError(
                "final freeze requires the accepted, gate-certified completed frontier"
            )

        existing = self.get_final_candidate_freeze(experiment_id, candidate_id)
        if existing is not None:
            if (
                existing.candidate_tree_digest != str(row["tree_digest"])
                or existing.git_commit != str(row["commit_id"])
                or existing.git_tree_id != str(row["tree_id"])
                or existing.diff_digest != str(row["diff_digest"])
            ):
                raise StoreIntegrityError("persisted final freeze no longer matches its snapshot")
            return existing

        record = FinalCandidateFreezeRecord(
            experiment_id=experiment_id,
            candidate_id=candidate_id,
            candidate_tree_digest=str(row["tree_digest"]),
            git_commit=str(row["commit_id"]),
            git_tree_id=str(row["tree_id"]),
            diff_digest=str(row["diff_digest"]),
            created_at=self._now(),
        )
        try:
            with self._transaction():
                self._connection.execute(
                    """
                    INSERT INTO final_candidate_freezes (
                        candidate_id, experiment_id, candidate_tree_digest, git_commit,
                        git_tree_id, diff_digest, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record.candidate_id,
                        record.experiment_id,
                        record.candidate_tree_digest,
                        record.git_commit,
                        record.git_tree_id,
                        record.diff_digest,
                        record.created_at,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise StoreIntegrityError("final candidate freeze failed integrity checks") from exc
        return record

    def get_final_candidate_freeze(
        self,
        experiment_id: str,
        candidate_id: str,
    ) -> FinalCandidateFreezeRecord | None:
        row = self._connection.execute(
            "SELECT * FROM final_candidate_freezes WHERE experiment_id = ? AND candidate_id = ?",
            (experiment_id, candidate_id),
        ).fetchone()
        if row is None:
            return None
        return FinalCandidateFreezeRecord(
            experiment_id=str(row["experiment_id"]),
            candidate_id=str(row["candidate_id"]),
            candidate_tree_digest=str(row["candidate_tree_digest"]),
            git_commit=str(row["git_commit"]),
            git_tree_id=str(row["git_tree_id"]),
            diff_digest=str(row["diff_digest"]),
            created_at=str(row["created_at"]),
        )

    def create_sealed_assessment_authorization(
        self,
        experiment_id: str,
        candidate_id: str,
        authorization_id: str,
    ) -> SealedEvaluationAuthorizationRecord:
        """Record an explicit authorization tied to a persisted final freeze."""
        frozen = self.get_final_candidate_freeze(experiment_id, candidate_id)
        if frozen is None:
            raise StoreIntegrityError("sealed assessment requires a persisted final freeze")
        existing = self.get_sealed_assessment_authorization(
            experiment_id,
            candidate_id,
            authorization_id,
        )
        if existing is not None:
            if (
                existing.candidate_tree_digest != frozen.candidate_tree_digest
                or existing.git_commit != frozen.git_commit
            ):
                raise StoreIntegrityError("authorization ID is already bound to another freeze")
            return existing

        record = SealedEvaluationAuthorizationRecord(
            authorization_id=authorization_id,
            experiment_id=experiment_id,
            candidate_id=candidate_id,
            candidate_tree_digest=frozen.candidate_tree_digest,
            git_commit=frozen.git_commit,
            authorized_at=self._now(),
        )
        try:
            with self._transaction():
                self._connection.execute(
                    """
                    INSERT INTO sealed_assessment_authorizations (
                        authorization_id, experiment_id, candidate_id,
                        candidate_tree_digest, git_commit, authorized_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record.authorization_id,
                        record.experiment_id,
                        record.candidate_id,
                        record.candidate_tree_digest,
                        record.git_commit,
                        record.authorized_at,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise StoreIntegrityError(
                "sealed assessment authorization failed integrity checks"
            ) from exc
        return record

    def get_sealed_assessment_authorization(
        self,
        experiment_id: str,
        candidate_id: str,
        authorization_id: str,
    ) -> SealedEvaluationAuthorizationRecord | None:
        row = self._connection.execute(
            """
            SELECT * FROM sealed_assessment_authorizations
            WHERE experiment_id = ? AND candidate_id = ? AND authorization_id = ?
            """,
            (experiment_id, candidate_id, authorization_id),
        ).fetchone()
        if row is None:
            return None
        return SealedEvaluationAuthorizationRecord(
            authorization_id=str(row["authorization_id"]),
            experiment_id=str(row["experiment_id"]),
            candidate_id=str(row["candidate_id"]),
            candidate_tree_digest=str(row["candidate_tree_digest"]),
            git_commit=str(row["git_commit"]),
            authorized_at=str(row["authorized_at"]),
        )

    def get_candidate(self, candidate_id: str) -> CandidateRecord:
        row = self._connection.execute(
            "SELECT * FROM candidates WHERE candidate_id = ?",
            (candidate_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown candidate: {candidate_id}")
        version = CandidateVersion.model_validate_json(str(row["snapshot_json"])).model_copy(
            update={
                "status": CandidateStatus(str(row["status"])),
                "score": float(row["score"]) if row["score"] is not None else None,
                "decision_reason": (
                    str(row["decision_reason"]) if row["decision_reason"] else None
                ),
            }
        )
        return CandidateRecord(
            version=version,
            decision_reason=str(row["decision_reason"]) if row["decision_reason"] else None,
        )

    def list_candidates(self, experiment_id: str) -> tuple[CandidateRecord, ...]:
        rows = self._connection.execute(
            "SELECT candidate_id FROM candidates WHERE experiment_id = ? "
            "ORDER BY generation, created_at, candidate_id",
            (experiment_id,),
        ).fetchall()
        return tuple(self.get_candidate(str(row["candidate_id"])) for row in rows)

    def candidates_for_generation(
        self,
        experiment_id: str,
        generation: int,
    ) -> tuple[CandidateRecord, ...]:
        rows = self._connection.execute(
            "SELECT candidate_id FROM candidates WHERE experiment_id = ? AND generation = ? "
            "AND generation > 0 ORDER BY created_at, candidate_id",
            (experiment_id, generation),
        ).fetchall()
        return tuple(self.get_candidate(str(row["candidate_id"])) for row in rows)

    def mark_candidate_invalid(self, candidate_id: str, reason: str) -> None:
        with self._transaction():
            self._connection.execute(
                "UPDATE candidates SET status = ?, decision_reason = ? WHERE candidate_id = ?",
                (CandidateStatus.INVALID.value, reason[:500], candidate_id),
            )

    def save_candidate_score(self, candidate_id: str, score: float) -> None:
        with self._transaction():
            self._connection.execute(
                "UPDATE candidates SET score = ? WHERE candidate_id = ?",
                (score, candidate_id),
            )

    def record_decisions(
        self,
        experiment_id: str,
        generation: int,
        frontier_candidate_id: str,
        decisions: tuple[CandidateDecision, ...],
    ) -> None:
        now = self._now()
        with self._transaction():
            row = self._connection.execute(
                "SELECT state, current_generation, frontier_candidate_id, "
                "current_candidate_ids_json "
                "FROM experiments WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown experiment: {experiment_id}")
            if str(row["state"]) != EvolutionState.DECIDING.value:
                raise StoreIntegrityError("candidate decisions require the deciding state")
            if int(row["current_generation"]) != generation:
                raise StoreIntegrityError("candidate decisions do not match the active generation")
            if EvolutionState.RECORDED not in EVOLUTION_TRANSITIONS[EvolutionState.DECIDING]:
                raise StoreIntegrityError("decision state cannot be recorded")
            candidate_rows = self._connection.execute(
                "SELECT candidate_id FROM candidates WHERE experiment_id = ? AND generation = ?",
                (experiment_id, generation),
            ).fetchall()
            generation_ids = {
                str(candidate_row["candidate_id"]) for candidate_row in candidate_rows
            }
            active_ids = cast(
                list[str], json.loads(str(row["current_candidate_ids_json"]))
            )
            persisted_ids = set(active_ids)
            if not persisted_ids or not persisted_ids.issubset(generation_ids):
                raise StoreIntegrityError(
                    "active decisions must reference current-generation candidates"
                )
            decision_ids = [decision.candidate_id for decision in decisions]
            if len(decision_ids) != len(set(decision_ids)) or set(decision_ids) != persisted_ids:
                raise StoreIntegrityError("decisions must cover every candidate exactly once")
            accepted_ids = [
                decision.candidate_id
                for decision in decisions
                if decision.status is CandidateStatus.ACCEPTED
            ]
            current_frontier = row["frontier_candidate_id"]
            if len(accepted_ids) > 1:
                raise StoreIntegrityError("Hill Climb may accept at most one frontier candidate")
            if accepted_ids:
                if frontier_candidate_id != accepted_ids[0]:
                    raise StoreIntegrityError("accepted candidate must become the active frontier")
            elif not current_frontier or frontier_candidate_id != str(current_frontier):
                raise StoreIntegrityError("rejected candidates must preserve the active frontier")
            for decision in decisions:
                cursor = self._connection.execute(
                    """
                    UPDATE candidates
                    SET status = ?, score = COALESCE(?, score), decision_reason = ?
                    WHERE candidate_id = ? AND experiment_id = ?
                    """,
                    (
                        decision.status.value,
                        decision.score,
                        decision.reason,
                        decision.candidate_id,
                        experiment_id,
                    ),
                )
                if cursor.rowcount != 1:
                    raise StoreIntegrityError("candidate decision refers to a missing candidate")
            self._connection.execute(
                """
                UPDATE experiments
                SET state = ?, frontier_candidate_id = ?, current_candidate_ids_json = '[]',
                    resume_state = NULL, updated_at = ?
                WHERE experiment_id = ?
                """,
                (
                    EvolutionState.RECORDED.value,
                    frontier_candidate_id,
                    now,
                    experiment_id,
                ),
            )
            self._insert_event(
                experiment_id,
                EvolutionState.DECIDING,
                EvolutionState.RECORDED,
                generation,
                frontier_candidate_id,
                {
                    "candidate_count": len(decisions),
                    "frontier_candidate_id": frontier_candidate_id,
                },
                now,
            )

    def create_attempt(
        self,
        experiment_id: str,
        candidate_id: str,
        evaluation_key: str,
        role: EvaluationRole,
    ) -> EvaluationAttempt:
        attempt_id = f"attempt-{uuid.uuid4().hex}"
        now = self._now()
        with self._transaction():
            experiment = self._connection.execute(
                "SELECT config_json, state FROM experiments WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            if experiment is None:
                raise KeyError(f"unknown experiment: {experiment_id}")
            state = EvolutionState(str(experiment["state"]))
            if state in {EvolutionState.COMPLETED, EvolutionState.FAILED}:
                raise StoreIntegrityError("terminal experiments cannot start new attempts")
            if role is EvaluationRole.SEALED:
                raise StoreIntegrityError(
                    "sealed evaluation attempts are forbidden during optimization runs"
                )
            candidate = self._connection.execute(
                "SELECT experiment_id FROM candidates WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
            if candidate is None or str(candidate["experiment_id"]) != experiment_id:
                raise StoreIntegrityError("evaluation candidate must belong to its experiment")
            config = ExperimentDefinition.model_validate_json(str(experiment["config_json"]))
            attempt_count = self._connection.execute(
                "SELECT COUNT(*) FROM evaluation_attempts WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            if attempt_count is not None and int(attempt_count[0]) >= config.budgets.max_attempts:
                raise AttemptLimitExceeded(
                    "max_attempts exhausted; every failed attempt and retry consumes one slot"
                )
            self._connection.execute(
                """
                INSERT INTO evaluation_attempts (
                    attempt_id, experiment_id, candidate_id, evaluation_key, role, status,
                    started_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt_id,
                    experiment_id,
                    candidate_id,
                    evaluation_key,
                    role.value,
                    AttemptStatus.RUNNING.value,
                    now,
                ),
            )
        return EvaluationAttempt(
            attempt_id=attempt_id,
            evaluation_key=evaluation_key,
            role=role,
            status=AttemptStatus.RUNNING,
        )

    def complete_attempt(
        self,
        attempt_id: str,
        results: tuple[TaskResult, ...],
    ) -> EvaluationAttempt:
        if not results:
            raise StoreIntegrityError("a completed evaluation attempt must include task results")
        result_ids = [result.task_id for result in results]
        if len(result_ids) != len(set(result_ids)):
            raise StoreIntegrityError("evaluation attempt task IDs must be unique")
        with self._transaction():
            row = self._connection.execute(
                "SELECT * "
                "FROM evaluation_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown evaluation attempt: {attempt_id}")
            role = EvaluationRole(str(row["role"]))
            if any(result.role is not role for result in results):
                raise StoreIntegrityError("attempt results do not match the attempt role")
            current_status = AttemptStatus(str(row["status"]))
            if current_status is AttemptStatus.COMPLETED:
                stored_raw = cast(
                    list[dict[str, object]],
                    json.loads(str(row["task_results_json"])),
                )
                stored_results = tuple(TaskResult.model_validate(item) for item in stored_raw)
                if stored_results != results:
                    raise StoreIntegrityError(
                        "a completed evaluation attempt cannot be replaced with other results"
                    )
                return self._attempt_from_row(row, stored_results)
            if current_status is not AttemptStatus.RUNNING:
                raise StoreIntegrityError("only a running attempt can be completed")
            finished_at = self._now()
            cursor = self._connection.execute(
                """
                UPDATE evaluation_attempts
                SET status = ?, task_results_json = ?, finished_at = ?
                WHERE attempt_id = ? AND status = ?
                """,
                (
                    AttemptStatus.COMPLETED.value,
                    self._dump_json([result.model_dump(mode="json") for result in results]),
                    finished_at,
                    attempt_id,
                    AttemptStatus.RUNNING.value,
                ),
            )
            if cursor.rowcount != 1:
                raise StoreIntegrityError("evaluation attempt completion lost its running lease")
            completed_row = self._connection.execute(
                "SELECT * FROM evaluation_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
        if completed_row is None:
            raise StoreIntegrityError("completed evaluation attempt disappeared")
        return self._attempt_from_row(completed_row, results)

    def fail_attempt(self, attempt_id: str, error: str) -> None:
        with self._transaction():
            row = self._connection.execute(
                "SELECT status, error FROM evaluation_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown evaluation attempt: {attempt_id}")
            status = AttemptStatus(str(row["status"]))
            if status is AttemptStatus.FAILED and str(row["error"]) == error[:500]:
                return
            if status is not AttemptStatus.RUNNING:
                raise StoreIntegrityError("only a running attempt can fail")
            cursor = self._connection.execute(
                """
                UPDATE evaluation_attempts
                SET status = ?, error = ?, finished_at = ?
                WHERE attempt_id = ? AND status = ?
                """,
                (
                    AttemptStatus.FAILED.value,
                    error[:500],
                    self._now(),
                    attempt_id,
                    AttemptStatus.RUNNING.value,
                ),
            )
            if cursor.rowcount != 1:
                raise StoreIntegrityError("evaluation attempt failure lost its running lease")

    def recover_running_attempts(self, experiment_id: str) -> int:
        now = self._now()
        with self._transaction():
            cursor = self._connection.execute(
                """
                UPDATE evaluation_attempts
                SET status = ?, error = ?, finished_at = ?
                WHERE experiment_id = ? AND status = ?
                """,
                (
                    AttemptStatus.FAILED.value,
                    "recovered after process interruption; safe retry required",
                    now,
                    experiment_id,
                    AttemptStatus.RUNNING.value,
                ),
            )
        return cursor.rowcount

    def latest_completed_attempt(
        self,
        experiment_id: str,
        evaluation_key: str,
    ) -> EvaluationAttempt | None:
        row = self._connection.execute(
            """
            SELECT * FROM evaluation_attempts
            WHERE experiment_id = ? AND evaluation_key = ? AND status = ?
            ORDER BY started_at DESC, attempt_id DESC LIMIT 1
            """,
            (experiment_id, evaluation_key, AttemptStatus.COMPLETED.value),
        ).fetchone()
        if row is None:
            return None
        raw_results = cast(
            list[dict[str, object]],
            json.loads(str(row["task_results_json"])) if row["task_results_json"] else [],
        )
        results = tuple(TaskResult.model_validate(item) for item in raw_results)
        return self._attempt_from_row(row, results)

    def count_attempts(self, experiment_id: str) -> int:
        row = self._connection.execute(
            "SELECT COUNT(*) FROM evaluation_attempts WHERE experiment_id = ?",
            (experiment_id,),
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def list_attempts(self, experiment_id: str) -> tuple[EvaluationAttempt, ...]:
        rows = self._connection.execute(
            "SELECT * FROM evaluation_attempts WHERE experiment_id = ? "
            "ORDER BY started_at, attempt_id",
            (experiment_id,),
        ).fetchall()
        attempts = []
        for row in rows:
            raw_results = cast(
                list[dict[str, object]],
                json.loads(str(row["task_results_json"])) if row["task_results_json"] else [],
            )
            attempts.append(
                self._attempt_from_row(
                    row,
                    tuple(TaskResult.model_validate(item) for item in raw_results),
                )
            )
        return tuple(attempts)

    @staticmethod
    def _attempt_from_row(
        row: sqlite3.Row,
        task_results: tuple[TaskResult, ...],
    ) -> EvaluationAttempt:
        finished_at = row["finished_at"]
        wall_seconds: float | None = None
        if finished_at is not None:
            started = datetime.fromisoformat(str(row["started_at"]))
            finished = datetime.fromisoformat(str(finished_at))
            wall_seconds = max(0.0, (finished - started).total_seconds())
        return EvaluationAttempt(
            attempt_id=str(row["attempt_id"]),
            evaluation_key=str(row["evaluation_key"]),
            role=EvaluationRole(str(row["role"])),
            status=AttemptStatus(str(row["status"])),
            task_results=task_results,
            wall_seconds=wall_seconds,
        )

    def find_certification(self, evaluation_key: str) -> StoredCertification | None:
        row = self._connection.execute(
            "SELECT evaluation_json, score, contract_digest FROM certified_evaluations "
            "WHERE evaluation_key = ?",
            (evaluation_key,),
        ).fetchone()
        if row is None:
            return None
        return StoredCertification(
            evaluation=CertifiedEvaluation.model_validate_json(str(row["evaluation_json"])),
            score=float(row["score"]),
            contract_digest=str(row["contract_digest"]),
        )

    def certification_for_candidate(
        self,
        experiment_id: str,
        candidate_id: str,
        role: EvaluationRole,
    ) -> StoredCertification | None:
        row = self._connection.execute(
            """
            SELECT result.evaluation_json, result.score, result.contract_digest
            FROM candidates AS candidate
            JOIN certified_evaluations AS result
              ON result.experiment_id = candidate.experiment_id
             AND result.candidate_tree_digest = candidate.tree_digest
            WHERE candidate.experiment_id = ? AND candidate.candidate_id = ?
              AND candidate.status != 'invalid' AND result.role = ?
            ORDER BY result.created_at LIMIT 1
            """,
            (experiment_id, candidate_id, role.value),
        ).fetchone()
        if row is None:
            return None
        return StoredCertification(
            evaluation=CertifiedEvaluation.model_validate_json(str(row["evaluation_json"])),
            score=float(row["score"]),
            contract_digest=str(row["contract_digest"]),
        )

    def insert_certification(
        self,
        experiment_id: str,
        candidate_id: str,
        candidate_tree_digest: str,
        contract_digest: str,
        score: float,
        evaluation: CertifiedEvaluation,
    ) -> tuple[StoredCertification, bool]:
        with self._transaction():
            existing_row = self._connection.execute(
                "SELECT experiment_id, candidate_id, role, candidate_tree_digest, "
                "contract_digest, evaluation_json, score FROM certified_evaluations "
                "WHERE evaluation_key = ?",
                (evaluation.evaluation_key,),
            ).fetchone()
            if existing_row is not None:
                existing = StoredCertification(
                    evaluation=CertifiedEvaluation.model_validate_json(
                        str(existing_row["evaluation_json"])
                    ),
                    score=float(existing_row["score"]),
                    contract_digest=str(existing_row["contract_digest"]),
                )
                if (
                    str(existing_row["experiment_id"]) != experiment_id
                    or str(existing_row["candidate_id"]) != candidate_id
                    or str(existing_row["role"]) != evaluation.role.value
                    or str(existing_row["candidate_tree_digest"]) != candidate_tree_digest
                    or existing.contract_digest != contract_digest
                    or existing.evaluation.receipt_digest != evaluation.receipt_digest
                    or existing.score != score
                ):
                    raise StoreIntegrityError(
                        "the same logical evaluation key produced a different certified result"
                    )
                return existing, False

            attempt_row = self._connection.execute(
                "SELECT experiment_id, candidate_id, evaluation_key, role, status, "
                "task_results_json "
                "FROM evaluation_attempts WHERE attempt_id = ?",
                (evaluation.source_attempt_id,),
            ).fetchone()
            if attempt_row is None or str(attempt_row["status"]) != AttemptStatus.COMPLETED.value:
                raise StoreIntegrityError("certification requires a completed source attempt")
            if (
                str(attempt_row["experiment_id"]) != experiment_id
                or str(attempt_row["candidate_id"]) != candidate_id
                or str(attempt_row["evaluation_key"]) != evaluation.evaluation_key
                or str(attempt_row["role"]) != evaluation.role.value
            ):
                raise StoreIntegrityError("certification source does not match its candidate")
            stored_results = tuple(
                TaskResult.model_validate(item)
                for item in cast(
                    list[dict[str, object]],
                    json.loads(str(attempt_row["task_results_json"])),
                )
            )
            if stored_results != evaluation.task_results:
                raise StoreIntegrityError(
                    "certified results must match the completed source attempt"
                )
            expected_score = (
                sum(result.outcome.value == "pass" for result in stored_results)
                / len(stored_results)
                if stored_results
                else -1.0
            )
            if score != expected_score:
                raise StoreIntegrityError("certified score does not match its task results")
            expected_receipt = canonical_sha256(
                {
                    "receipt_version": 1,
                    "evaluation_key": evaluation.evaluation_key,
                    "task_results": [
                        result.model_dump(mode="json") for result in evaluation.task_results
                    ],
                    "score": score,
                }
            )
            if evaluation.receipt_digest != expected_receipt:
                raise StoreIntegrityError("certification receipt digest does not match its results")
            candidate_row = self._connection.execute(
                "SELECT experiment_id, tree_digest FROM candidates WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
            if (
                candidate_row is None
                or str(candidate_row["experiment_id"]) != experiment_id
                or str(candidate_row["tree_digest"]) != candidate_tree_digest
            ):
                raise StoreIntegrityError(
                    "certification candidate identity does not match its snapshot"
                )
            self._connection.execute(
                """
                INSERT INTO certified_evaluations (
                    evaluation_key, experiment_id, candidate_id, source_attempt_id, role,
                    candidate_tree_digest, contract_digest, score, evaluation_json,
                    receipt_digest, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evaluation.evaluation_key,
                    experiment_id,
                    candidate_id,
                    evaluation.source_attempt_id,
                    evaluation.role.value,
                    candidate_tree_digest,
                    contract_digest,
                    score,
                    self._dump_json(evaluation),
                    evaluation.receipt_digest,
                    self._now(),
                ),
            )
        return (
            StoredCertification(
                evaluation=evaluation,
                score=score,
                contract_digest=contract_digest,
            ),
            True,
        )

    def list_certifications(self, experiment_id: str) -> tuple[StoredCertification, ...]:
        rows = self._connection.execute(
            "SELECT evaluation_json, score, contract_digest FROM certified_evaluations "
            "WHERE experiment_id = ? ORDER BY created_at, evaluation_key",
            (experiment_id,),
        ).fetchall()
        return tuple(
            StoredCertification(
                evaluation=CertifiedEvaluation.model_validate_json(str(row["evaluation_json"])),
                score=float(row["score"]),
                contract_digest=str(row["contract_digest"]),
            )
            for row in rows
        )

    def certification_count(self, experiment_id: str) -> int:
        row = self._connection.execute(
            "SELECT COUNT(*) FROM certified_evaluations WHERE experiment_id = ?",
            (experiment_id,),
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def _train_task_ids(self, experiment_id: str) -> tuple[str, ...]:
        config = self.get_experiment(experiment_id).config
        task_ids = tuple(
            task.task_id for task in config.dataset.tasks if task.role is EvaluationRole.TRAIN
        )
        if not task_ids:
            raise StoreIntegrityError("PPC evidence requires frozen Train tasks")
        return task_ids

    def _completed_train_attempt_results(
        self,
        experiment_id: str,
        candidate_id: str,
        generation: int,
        attempt_id: str,
        train_task_ids: tuple[str, ...],
    ) -> tuple[TaskResult, ...]:
        row = self._connection.execute(
            """
            SELECT a.experiment_id, a.candidate_id, a.role, a.status, a.task_results_json,
                   c.experiment_id AS candidate_experiment_id, c.generation
            FROM evaluation_attempts a
            JOIN candidates c ON c.candidate_id = a.candidate_id
            WHERE a.attempt_id = ?
            """,
            (attempt_id,),
        ).fetchone()
        if (
            row is None
            or str(row["experiment_id"]) != experiment_id
            or str(row["candidate_experiment_id"]) != experiment_id
            or str(row["candidate_id"]) != candidate_id
            or int(row["generation"]) != generation
            or str(row["role"]) != EvaluationRole.TRAIN.value
            or str(row["status"]) != AttemptStatus.COMPLETED.value
        ):
            raise StoreIntegrityError("Train trace must match a completed probe attempt")
        raw_results = cast(
            list[dict[str, object]],
            json.loads(str(row["task_results_json"])) if row["task_results_json"] else [],
        )
        results = tuple(TaskResult.model_validate(item) for item in raw_results)
        if (
            tuple(result.task_id for result in results) != train_task_ids
            or any(result.role is not EvaluationRole.TRAIN for result in results)
        ):
            raise StoreIntegrityError("probe attempt results do not match the frozen Train split")
        return results

    def _validate_train_trace_event(
        self,
        experiment_id: str,
        generation: int,
        event: TraceEvent,
        events: tuple[TraceEvent, ...],
        train_task_ids: tuple[str, ...],
    ) -> None:
        if event.role is not EvaluationRole.TRAIN or event.candidate_id is None:
            raise StoreIntegrityError("M3 traces must belong to a Train event and candidate")
        candidate = self._connection.execute(
            "SELECT experiment_id, generation FROM candidates WHERE candidate_id = ?",
            (event.candidate_id,),
        ).fetchone()
        if (
            candidate is None
            or str(candidate["experiment_id"]) != experiment_id
            or int(candidate["generation"]) != generation
        ):
            raise StoreIntegrityError(
                "Train trace candidate does not match its experiment and generation"
            )

        if event.source_attempt_id is None:
            if event.task_id is not None or event.event_type in {
                "task_observed",
                "probe_completed",
            }:
                raise StoreIntegrityError("Train execution traces require a completed attempt")
            return

        results = self._completed_train_attempt_results(
            experiment_id,
            event.candidate_id,
            generation,
            event.source_attempt_id,
            train_task_ids,
        )
        if event.event_type == "task_observed":
            self._validate_task_observation(event, results)
            return
        if event.event_type == "probe_completed":
            self._validate_probe_summary(event, results, events)
            return
        raise StoreIntegrityError("only PPC probe execution events may cite an attempt")

    @staticmethod
    def _validate_task_observation(
        event: TraceEvent,
        results: tuple[TaskResult, ...],
    ) -> None:
        result = next((item for item in results if item.task_id == event.task_id), None)
        if result is None:
            raise StoreIntegrityError("Train trace task is not in the completed attempt")
        classification = classify_task_failure(result)
        if (
            event.stage_id != "ppc-probe"
            or event.provenance is not TraceProvenance.DETERMINISTIC_EVALUATOR
            or
            event.observation_digest != canonical_sha256(result.model_dump(mode="json"))
            or event.failure_category is not classification.category
            or event.observed_fact != classification.observed_fact
            or event.input_tokens != result.input_tokens
            or event.output_tokens != result.output_tokens
            or event.cost_usd != result.cost_usd
            or event.elapsed_ms
            != (
                max(0, int(result.wall_seconds * 1000))
                if result.wall_seconds is not None
                else None
            )
        ):
            raise StoreIntegrityError("Train trace task facts do not match its attempt result")

    @staticmethod
    def _validate_probe_summary(
        event: TraceEvent,
        results: tuple[TaskResult, ...],
        events: tuple[TraceEvent, ...],
    ) -> None:
        task_trace_ids = tuple(
            item.event_id
            for item in events
            if item.event_type == "task_observed"
            and item.source_attempt_id == event.source_attempt_id
            and item.candidate_id == event.candidate_id
        )
        pass_count = sum(result.outcome.value == "pass" for result in results)
        expected_fact = f"Train probe recorded {pass_count}/{len(results)} passing tasks."
        if (
            event.stage_id != "ppc-probe"
            or event.provenance is not TraceProvenance.DETERMINISTIC_EVALUATOR
            or event.task_id is not None
            or event.observation_digest
            != canonical_sha256([result.model_dump(mode="json") for result in results])
            or event.observed_fact != expected_fact
            or event.evidence_refs != task_trace_ids
        ):
            raise StoreIntegrityError("Train probe summary does not match its task traces")

    def _probe_trace_events(
        self,
        experiment_id: str,
        generation: int,
        candidate_id: str,
        attempt_id: str,
    ) -> tuple[TraceEvent, ...]:
        return tuple(
            event
            for event in self.trace_events_for_generation(experiment_id, generation)
            if event.candidate_id == candidate_id and event.source_attempt_id == attempt_id
        )

    def save_trace_events(
        self,
        experiment_id: str,
        generation: int,
        events: tuple[TraceEvent, ...],
    ) -> tuple[TraceEvent, ...]:
        if not events:
            return ()
        train_task_ids = self._train_task_ids(experiment_id)
        for event in events:
            self._validate_train_trace_event(
                experiment_id,
                generation,
                event,
                events,
                train_task_ids,
            )
        with self._transaction():
            last_row = self._connection.execute(
                "SELECT COALESCE(MAX(ordinal), -1) FROM trace_events WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            next_ordinal = int(last_row[0]) + 1 if last_row is not None else 0
            saved_events: list[TraceEvent] = []
            for event in events:
                existing = self._connection.execute(
                    "SELECT experiment_id, generation, candidate_id, source_attempt_id, "
                    "role, ordinal, event_json FROM trace_events WHERE event_id = ?",
                    (event.event_id,),
                ).fetchone()
                if existing is not None:
                    stored_event = TraceEvent.model_validate_json(str(existing["event_json"]))
                    expected_event = event.model_copy(update={"ordinal": stored_event.ordinal})
                    if (
                        str(existing["experiment_id"]) != experiment_id
                        or int(existing["generation"]) != generation
                        or str(existing["candidate_id"]) != event.candidate_id
                        or existing["source_attempt_id"] != event.source_attempt_id
                        or str(existing["role"]) != EvaluationRole.TRAIN.value
                        or stored_event != expected_event
                    ):
                        raise StoreIntegrityError("trace event identity is immutable")
                    saved_events.append(stored_event)
                    continue
                stored_event = event.model_copy(update={"ordinal": next_ordinal})
                event_json = self._dump_json(stored_event)
                try:
                    self._connection.execute(
                        """
                        INSERT INTO trace_events (
                            event_id, experiment_id, generation, candidate_id, task_id,
                            source_attempt_id, role, ordinal, event_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            event.event_id,
                            experiment_id,
                            generation,
                            event.candidate_id,
                            event.task_id,
                            event.source_attempt_id,
                            EvaluationRole.TRAIN.value,
                            next_ordinal,
                            event_json,
                            self._now(),
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise StoreIntegrityError(
                        "trace event must reference matching Train evidence"
                    ) from exc
                saved_events.append(stored_event)
                next_ordinal += 1
            return tuple(saved_events)

    def list_trace_events(self, experiment_id: str) -> tuple[TraceEvent, ...]:
        rows = self._connection.execute(
            "SELECT event_json FROM trace_events WHERE experiment_id = ? "
            "ORDER BY generation, ordinal",
            (experiment_id,),
        ).fetchall()
        return tuple(TraceEvent.model_validate_json(str(row["event_json"])) for row in rows)

    def get_trace_event(self, event_id: str) -> TraceEvent | None:
        row = self._connection.execute(
            "SELECT event_json FROM trace_events WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        if row is None:
            return None
        return TraceEvent.model_validate_json(str(row["event_json"]))

    def trace_events_for_generation(
        self,
        experiment_id: str,
        generation: int,
    ) -> tuple[TraceEvent, ...]:
        rows = self._connection.execute(
            "SELECT event_json FROM trace_events "
            "WHERE experiment_id = ? AND generation = ? ORDER BY ordinal",
            (experiment_id, generation),
        ).fetchall()
        return tuple(TraceEvent.model_validate_json(str(row["event_json"])) for row in rows)

    def save_ppc_probe_result(
        self,
        experiment_id: str,
        evidence: PPCProbeEvidence,
    ) -> None:
        candidate = self.get_candidate(evidence.candidate_id).version
        if candidate.generation < 1 or candidate.parent_candidate_id is None:
            raise StoreIntegrityError("PPC probe candidate must belong to an outer generation")
        if candidate.fixture_behavior is not evidence.behavior:
            raise StoreIntegrityError("PPC probe behavior does not match its candidate snapshot")
        self._validate_ppc_probe_evidence(
            experiment_id,
            evidence,
            expected_generation=candidate.generation,
        )

        existing = self._connection.execute(
            "SELECT evidence_json FROM ppc_probe_results "
            "WHERE experiment_id = ? AND generation = ? AND probe_index = ?",
            (experiment_id, candidate.generation, evidence.probe_index),
        ).fetchone()
        evidence_json = self._dump_json(evidence)
        if existing is not None:
            if str(existing["evidence_json"]) != evidence_json:
                raise StoreIntegrityError("PPC probe index already has different evidence")
            return

        try:
            with self._transaction():
                self._connection.execute(
                    """
                    INSERT INTO ppc_probe_results (
                        experiment_id, generation, probe_index, candidate_id,
                        attempt_id, role, score, evidence_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        experiment_id,
                        candidate.generation,
                        evidence.probe_index,
                        evidence.candidate_id,
                        evidence.attempt_id,
                        EvaluationRole.TRAIN.value,
                        evidence.score,
                        evidence_json,
                        self._now(),
                    ),
                )
                self._connection.execute(
                    "UPDATE candidates SET status = ?, decision_reason = ? "
                    "WHERE candidate_id = ? AND status IN (?, ?)",
                    (
                        CandidateStatus.PROBED.value,
                        "completed Train-only PPC probe",
                        evidence.candidate_id,
                        CandidateStatus.PROPOSED.value,
                        CandidateStatus.PROBED.value,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise StoreIntegrityError("PPC probe evidence failed integrity checks") from exc

    def _validate_ppc_probe_evidence(
        self,
        experiment_id: str,
        evidence: PPCProbeEvidence,
        *,
        expected_generation: int,
    ) -> tuple[TraceEvent, ...]:
        candidate = self._connection.execute(
            "SELECT experiment_id, generation, snapshot_json FROM candidates "
            "WHERE candidate_id = ?",
            (evidence.candidate_id,),
        ).fetchone()
        candidate_version = (
            CandidateVersion.model_validate_json(str(candidate["snapshot_json"]))
            if candidate is not None
            else None
        )
        if (
            candidate is None
            or str(candidate["experiment_id"]) != experiment_id
            or int(candidate["generation"]) != expected_generation
            or candidate_version is None
            or candidate_version.fixture_behavior is not evidence.behavior
        ):
            raise StoreIntegrityError("PPC probe candidate does not match its frozen experiment")

        train_task_ids = self._train_task_ids(experiment_id)
        attempt_results = self._completed_train_attempt_results(
            experiment_id,
            evidence.candidate_id,
            expected_generation,
            evidence.attempt_id,
            train_task_ids,
        )
        if evidence.task_results != attempt_results:
            raise StoreIntegrityError("PPC probe outcomes differ from its completed Train attempt")
        expected_score = sum(
            result.outcome.value == "pass" for result in attempt_results
        ) / len(attempt_results)
        if evidence.score != expected_score:
            raise StoreIntegrityError("PPC probe score does not match its Train outcomes")

        trace_events = self._probe_trace_events(
            experiment_id,
            expected_generation,
            evidence.candidate_id,
            evidence.attempt_id,
        )
        if tuple(event.event_id for event in trace_events) != evidence.trace_event_ids:
            raise StoreIntegrityError("PPC probe references do not match its attempt traces")
        task_events = tuple(event for event in trace_events if event.event_type == "task_observed")
        if tuple(event.task_id for event in task_events) != train_task_ids:
            raise StoreIntegrityError("PPC probe must persist one trace for each frozen Train task")
        if sum(event.event_type == "probe_completed" for event in trace_events) != 1:
            raise StoreIntegrityError("PPC probe requires one completed-attempt summary trace")
        for event in trace_events:
            self._validate_train_trace_event(
                experiment_id,
                expected_generation,
                event,
                trace_events,
                train_task_ids,
            )
        return trace_events

    def ppc_probe_result(
        self,
        experiment_id: str,
        generation: int,
        probe_index: int,
    ) -> PPCProbeEvidence | None:
        row = self._connection.execute(
            "SELECT evidence_json FROM ppc_probe_results "
            "WHERE experiment_id = ? AND generation = ? AND probe_index = ?",
            (experiment_id, generation, probe_index),
        ).fetchone()
        if row is None:
            return None
        return PPCProbeEvidence.model_validate_json(str(row["evidence_json"]))

    def ppc_probe_results(
        self,
        experiment_id: str,
        generation: int,
    ) -> tuple[PPCProbeEvidence, ...]:
        rows = self._connection.execute(
            "SELECT evidence_json FROM ppc_probe_results "
            "WHERE experiment_id = ? AND generation = ? ORDER BY probe_index",
            (experiment_id, generation),
        ).fetchall()
        return tuple(
            PPCProbeEvidence.model_validate_json(str(row["evidence_json"])) for row in rows
        )

    def save_train_lesson(self, experiment_id: str, lesson: TrainLesson) -> None:
        self._validate_train_lesson(experiment_id, lesson)
        existing = self._connection.execute(
            "SELECT experiment_id, source_generation, source_role, lesson_json "
            "FROM lessons WHERE lesson_id = ?",
            (lesson.lesson_id,),
        ).fetchone()
        lesson_json = self._dump_json(lesson)
        if existing is not None:
            if (
                str(existing["experiment_id"]) != experiment_id
                or int(existing["source_generation"]) != lesson.source_generation
                or str(existing["source_role"]) != EvaluationRole.TRAIN.value
                or str(existing["lesson_json"]) != lesson_json
            ):
                raise StoreIntegrityError("train lesson identity is immutable")
            return

        try:
            with self._transaction():
                self._connection.execute(
                    """
                    INSERT INTO lessons (
                        lesson_id, experiment_id, source_generation, source_role,
                        primary_trace_event_id, lesson_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        lesson.lesson_id,
                        experiment_id,
                        lesson.source_generation,
                        EvaluationRole.TRAIN.value,
                        lesson.evidence_trace_ids[0],
                        lesson_json,
                        self._now(),
                    ),
                )
                self._connection.executemany(
                    "INSERT INTO lesson_evidence (lesson_id, trace_event_id, experiment_id, role) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        (
                            lesson.lesson_id,
                            trace_id,
                            experiment_id,
                            EvaluationRole.TRAIN.value,
                        )
                        for trace_id in lesson.evidence_trace_ids
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise StoreIntegrityError("train lesson evidence failed integrity checks") from exc

    def _validate_train_lesson(
        self,
        experiment_id: str,
        lesson: TrainLesson,
    ) -> None:
        config = self.get_experiment(experiment_id).config
        if config.strategy_id is not StrategyId.PPC or not isinstance(
            config.strategy_options, PPCOptions
        ):
            raise StoreIntegrityError("Train lessons are supported only for PPC experiments")
        probes = self.ppc_probe_results(experiment_id, lesson.source_generation)
        if len(probes) != config.strategy_options.probe_count:
            raise StoreIntegrityError("lesson generation is missing configured Train probes")

        probe_traces = tuple(
            (probe, self._validate_ppc_probe_evidence(
                experiment_id,
                probe,
                expected_generation=lesson.source_generation,
            ))
            for probe in probes
        )
        winner, winner_traces = max(
            probe_traces,
            key=lambda item: (item[0].score, -item[0].probe_index),
        )
        task_traces = tuple(event for event in winner_traces if event.event_type == "task_observed")
        expected_task_ids = tuple(result.task_id for result in winner.task_results)
        expected_trace_ids = tuple(event.event_id for event in task_traces)
        if tuple(event.task_id for event in task_traces) != expected_task_ids:
            raise StoreIntegrityError("lesson evidence must cover the winning probe's Train tasks")
        if (
            lesson.task_ids != expected_task_ids
            or lesson.evidence_trace_ids != expected_trace_ids
            or lesson.recommended_behavior is not winner.behavior
            or lesson.observation_summary != winner.lesson_summary
        ):
            raise StoreIntegrityError(
                "Train lesson content does not match verified winning evidence"
            )

    def list_train_lessons(
        self,
        experiment_id: str,
        before_generation: int | None = None,
    ) -> tuple[TrainLesson, ...]:
        query = "SELECT lesson_json FROM lessons WHERE experiment_id = ? AND source_role = 'train'"
        parameters: tuple[object, ...] = (experiment_id,)
        if before_generation is not None:
            query += " AND source_generation < ?"
            parameters = (experiment_id, before_generation)
        query += " ORDER BY source_generation, lesson_id"
        rows = self._connection.execute(query, parameters).fetchall()
        verified: list[TrainLesson] = []
        for row in rows:
            try:
                lesson = TrainLesson.model_validate_json(str(row["lesson_json"]))
                self._validate_train_lesson(experiment_id, lesson)
            except (StoreIntegrityError, ValidationError):
                continue
            verified.append(lesson)
        return tuple(verified)

    def list_events(self, experiment_id: str) -> tuple[StateEventView, ...]:
        rows = self._connection.execute(
            "SELECT * FROM state_events WHERE experiment_id = ? ORDER BY sequence",
            (experiment_id,),
        ).fetchall()
        events = []
        for row in rows:
            payload = cast(
                dict[str, str | int | float | bool | None],
                json.loads(str(row["payload_json"])),
            )
            from_value = row["from_state"]
            events.append(
                StateEventView(
                    sequence=int(row["sequence"]),
                    trace_id=str(row["trace_id"]),
                    from_state=EvolutionState(str(from_value)) if from_value else None,
                    to_state=EvolutionState(str(row["to_state"])),
                    generation=int(row["generation"]),
                    candidate_id=str(row["candidate_id"]) if row["candidate_id"] else None,
                    payload=payload,
                    occurred_at=str(row["occurred_at"]),
                )
            )
        return tuple(events)

    def _insert_event(
        self,
        experiment_id: str,
        from_state: EvolutionState | None,
        to_state: EvolutionState,
        generation: int,
        candidate_id: str | None,
        payload: dict[str, str | int | float | bool | None] | None,
        occurred_at: str,
    ) -> None:
        self._connection.execute(
            """
            INSERT INTO state_events (
                experiment_id, trace_id, from_state, to_state, generation, candidate_id,
                payload_json, occurred_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                experiment_id,
                f"trace-{experiment_id.removeprefix('experiment-')}",
                from_state.value if from_state else None,
                to_state.value,
                generation,
                candidate_id,
                self._payload_json(payload),
                occurred_at,
            ),
        )
