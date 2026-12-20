"""Offline failure-classification tests; every Docker and Worker boundary is mocked."""

from __future__ import annotations

import io
import json
import os
import subprocess
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from typing import Literal, cast
from unittest.mock import MagicMock, Mock, patch

import pytest

import evoagent.worker as worker_module
from evoagent.core.contracts import BaselineProtocol, EvaluationMode
from evoagent.runtime.sandbox import (
    _JOB_CONTAINER_INVENTORY_TIMEOUT_SECONDS,
    DockerSandbox,
    DockerUnavailableError,
)
from evoagent.storage.source_bundle import SourceBundleError, SourceBundleStore
from evoagent.storage.sqlite_store import ExperimentCheckpoint, StoredJob

_FAKE_SECRET = "DUMMY_FAKE_KEY_SENTINEL_12345 Bearer sensitive-response"
_JOB_ID = "job-diagnostic-test"


class _StoreContext:
    def __enter__(self) -> object:
        return object()

    def __exit__(self, *_args: object) -> Literal[False]:
        return False


def _run_frozen_with_failure(stage: str, exc: Exception) -> int:
    fake_worker = Mock()
    fake_worker._frozen_failure_stage = stage
    fake_worker.poll_once.side_effect = exc
    with (
        patch.dict(os.environ, {"EVOAGENT_FROZEN_RUNTIME": "1"}),
        patch.object(worker_module, "SQLiteStore", return_value=_StoreContext()),
        patch.object(worker_module, "PersistentWorker", return_value=fake_worker),
    ):
        return worker_module.run_frozen_job("disposable.sqlite3", _JOB_ID, "worker-test", "30", "1")


@pytest.mark.parametrize(
    ("stage", "exc", "code"),
    [
        ("source_preflight", RuntimeError(_FAKE_SECRET), 81),
        ("identity_preflight", RuntimeError(_FAKE_SECRET), 82),
        ("prior_worker_check", RuntimeError(_FAKE_SECRET), 83),
        ("docker_recovery", RuntimeError(_FAKE_SECRET), 88),
        ("claim", RuntimeError(_FAKE_SECRET), 89),
        ("post_claim", RuntimeError(_FAKE_SECRET), 90),
        ("worker_init", RuntimeError(_FAKE_SECRET), 91),
        ("preclaim_store_read", RuntimeError(_FAKE_SECRET), 92),
        ("", RuntimeError(_FAKE_SECRET), 93),
        ("unregistered_stage", RuntimeError(_FAKE_SECRET), 93),
    ],
)
def test_frozen_failure_stages_return_registered_codes(
    stage: str, exc: Exception, code: int
) -> None:
    assert _run_frozen_with_failure(stage, exc) == code


@pytest.mark.parametrize(
    ("cause", "code"),
    [
        (subprocess.TimeoutExpired(["docker", "ps"], 15), 84),
        (FileNotFoundError(_FAKE_SECRET), 85),
        (OSError(_FAKE_SECRET), 86),
        (None, 87),
    ],
)
def test_docker_recovery_cause_codes(cause: Exception | None, code: int) -> None:
    error = DockerUnavailableError(_FAKE_SECRET)
    error.__cause__ = cause
    assert _run_frozen_with_failure("docker_recovery", error) == code


def test_store_open_failure_and_runtime_gate_preserve_code_78() -> None:
    with (
        patch.dict(os.environ, {"EVOAGENT_FROZEN_RUNTIME": "1"}),
        patch.object(worker_module, "SQLiteStore", side_effect=OSError(_FAKE_SECRET)) as store,
    ):
        assert (
            worker_module.run_frozen_job("disposable.sqlite3", _JOB_ID, "worker-test", "30", "1")
            == 80
        )
        assert (
            worker_module.run_frozen_job("disposable.sqlite3", _JOB_ID, "worker-test", "30", "0")
            == 78
        )
        store.assert_called_once()
    with (
        patch.dict(os.environ, {"EVOAGENT_FROZEN_RUNTIME": "0"}),
        patch.object(worker_module, "SQLiteStore") as store,
    ):
        assert (
            worker_module.run_frozen_job("disposable.sqlite3", _JOB_ID, "worker-test", "30", "1")
            == 78
        )
        store.assert_not_called()


def test_worker_constructor_failure_has_its_own_code() -> None:
    with (
        patch.dict(os.environ, {"EVOAGENT_FROZEN_RUNTIME": "1"}),
        patch.object(worker_module, "SQLiteStore", return_value=_StoreContext()),
        patch.object(worker_module, "PersistentWorker", side_effect=RuntimeError(_FAKE_SECRET)),
    ):
        assert (
            worker_module.run_frozen_job("disposable.sqlite3", _JOB_ID, "worker-test", "30", "1")
            == 91
        )


@pytest.mark.parametrize("target", ["peek", "get_experiment"])
def test_preclaim_store_reads_have_their_own_code(target: str) -> None:
    store = Mock()
    store.peek_job.return_value = SimpleNamespace(job_id=_JOB_ID, experiment_id="experiment-test")
    getattr(store, "peek_job" if target == "peek" else "get_experiment").side_effect = RuntimeError(
        _FAKE_SECRET
    )
    context = MagicMock()
    context.__enter__.return_value = store
    with (
        patch.dict(os.environ, {"EVOAGENT_FROZEN_RUNTIME": "1"}),
        patch.object(worker_module, "SQLiteStore", return_value=context),
    ):
        assert (
            worker_module.run_frozen_job("disposable.sqlite3", _JOB_ID, "worker-test", "30", "1")
            == 92
        )


def test_frozen_success_returns_zero_and_unexpected_claim_keeps_78() -> None:
    fake_worker = Mock()
    with (
        patch.dict(os.environ, {"EVOAGENT_FROZEN_RUNTIME": "1"}),
        patch.object(worker_module, "SQLiteStore", return_value=_StoreContext()),
        patch.object(worker_module, "PersistentWorker", return_value=fake_worker),
    ):
        fake_worker.poll_once.return_value = _JOB_ID
        assert (
            worker_module.run_frozen_job("disposable.sqlite3", _JOB_ID, "worker-test", "30", "1")
            == 0
        )
        fake_worker.poll_once.return_value = "another-job"
        assert (
            worker_module.run_frozen_job("disposable.sqlite3", _JOB_ID, "worker-test", "30", "1")
            == 78
        )


def _checkpoint() -> SimpleNamespace:
    identity = SimpleNamespace(
        manifest_version="evoagent-evaluation-identity-v4",
        source_bundle_digest="sha256:" + "a" * 64,
        source_manifest_digest="sha256:" + "b" * 64,
        files=(),
    )
    evaluation = SimpleNamespace(
        mode=EvaluationMode.REAL,
        baseline_protocol=BaselineProtocol.MODEL_GENERATED_SHARED_CONTEXT,
    )
    return SimpleNamespace(
        config=SimpleNamespace(evaluation=evaluation),
        evaluation_identity=identity,
        run_manifest=SimpleNamespace(manifest_version=5),
    )


@pytest.mark.parametrize(
    ("stage", "target"),
    [
        ("preclaim_store_read", "peek"),
        ("preclaim_store_read", "get_experiment"),
        ("source_preflight", "source"),
        ("identity_preflight", "identity"),
        ("prior_worker_check", "prior"),
        ("docker_recovery", "docker"),
        ("claim", "claim"),
        ("post_claim", "execute"),
    ],
)
def test_poll_once_tracks_actual_preclaim_and_postclaim_stages(stage: str, target: str) -> None:
    job = SimpleNamespace(job_id=_JOB_ID, experiment_id="experiment-diagnostic-test")
    store = Mock()
    store.database_path = Path("disposable.sqlite3")
    store.peek_job.return_value = job
    store.get_experiment.return_value = _checkpoint()
    store.claim_next_job.return_value = job
    worker = worker_module.PersistentWorker(store, frozen_job_id=_JOB_ID, allow_real=True)
    bundle_store = Mock()
    bundle_store.verify.return_value = Path("disposable.zip")
    failure = RuntimeError(_FAKE_SECRET)
    with (
        patch.object(SourceBundleStore, "for_database", return_value=bundle_store) as source,
        patch.object(worker_module, "verify_loaded_source_bundle"),
        patch.object(worker_module, "verify_current_evaluation_identity") as identity,
        patch.object(worker, "_verify_prior_worker_stopped") as prior,
        patch.object(worker, "_clean_job_containers") as docker,
        patch.object(worker, "_execute") as execute,
    ):
        if target == "peek":
            store.peek_job.side_effect = failure
        elif target == "get_experiment":
            store.get_experiment.side_effect = failure
        elif target == "source":
            source.side_effect = failure
        elif target == "identity":
            identity.side_effect = failure
        elif target == "prior":
            prior.side_effect = failure
        elif target == "docker":
            docker.side_effect = failure
        elif target == "claim":
            store.reconcile_expired_jobs.side_effect = failure
        else:
            execute.side_effect = failure
        with pytest.raises(RuntimeError, match="DUMMY_FAKE_KEY_SENTINEL_12345"):
            worker.poll_once()
    assert worker._frozen_failure_stage == stage


@pytest.mark.parametrize("code", [78, *range(80, 94), 1, 2, 99, 127])
def test_parent_logs_only_fixed_fields_and_fails_closed(code: int) -> None:
    store = Mock()
    store.database_path = Path("disposable.sqlite3")
    worker = worker_module.PersistentWorker(store, allow_real=True)
    checkpoint = _checkpoint()
    checkpoint.budgets = None
    checkpoint.config.budgets = SimpleNamespace(max_wall_seconds=10)
    job = SimpleNamespace(job_id=_JOB_ID)
    result = subprocess.CompletedProcess(
        args=[_FAKE_SECRET], returncode=code, stdout=_FAKE_SECRET, stderr=_FAKE_SECRET
    )
    output = io.StringIO()
    with (
        patch.object(worker_module, "launch_frozen_process", return_value=result),
        patch.dict(os.environ, {"EVOAGENT_PROVIDER_API_KEY": _FAKE_SECRET}),
        redirect_stderr(output),
    ):
        with pytest.raises(SourceBundleError, match="frozen Worker process failed closed"):
            worker._run_frozen_child(
                cast(StoredJob, job), cast(ExperimentCheckpoint, checkpoint), Path("disposable.zip")
            )
    logged = output.getvalue()
    assert _FAKE_SECRET not in logged
    assert "Bearer" not in logged
    assert len(logged.splitlines()) == 1
    record = json.loads(logged)
    assert record["kind"] == "frozen_child_failure"
    assert record["exit_code"] == code
    assert set(record) == {
        "kind",
        "exit_code",
        "phase",
        "exception_category",
        "cause_category",
        "timed_out",
        "system_error",
    }
    if code in (1, 2, 99, 127):
        assert record["phase"] == "unknown_bootstrap"
        assert record["exception_category"] == "unknown"
    elif code == 93:
        assert record["phase"] == "unknown_stage"
        assert record["exception_category"] == "unknown"
    elif code == 84:
        assert record["cause_category"] == "timeout" and record["timed_out"] is True


def test_parent_success_does_not_log_failure() -> None:
    store = Mock()
    store.database_path = Path("disposable.sqlite3")
    worker = worker_module.PersistentWorker(store, allow_real=True)
    checkpoint = _checkpoint()
    checkpoint.config.budgets = SimpleNamespace(max_wall_seconds=10)
    job = SimpleNamespace(job_id=_JOB_ID)
    output = io.StringIO()
    with (
        patch.object(
            worker_module,
            "launch_frozen_process",
            return_value=subprocess.CompletedProcess([], 0, _FAKE_SECRET, _FAKE_SECRET),
        ),
        redirect_stderr(output),
    ):
        assert (
            worker._run_frozen_child(
                cast(StoredJob, job), cast(ExperimentCheckpoint, checkpoint), Path("disposable.zip")
            )
            == _JOB_ID
        )
    assert output.getvalue() == ""


@pytest.mark.parametrize(
    "failure",
    [
        subprocess.TimeoutExpired(["docker", "ps"], 15),
        FileNotFoundError(_FAKE_SECRET),
        OSError(_FAKE_SECRET),
    ],
)
def test_scoped_docker_inventory_uses_15_seconds_and_preserves_cause(failure: Exception) -> None:
    sandbox = DockerSandbox("python:3.12-slim-bookworm")
    with patch("evoagent.runtime.sandbox.subprocess.run", side_effect=failure) as run:
        with pytest.raises(DockerUnavailableError) as caught:
            sandbox._list_job_containers(
                "npipe:////./pipe/dockerDesktopLinuxEngine", "experiment-test", "job-test"
            )
    assert caught.value.__cause__ is failure
    run.assert_called_once()
    command = run.call_args.args[0]
    assert command[2:5] == ["ps", "--all", "--quiet"]
    assert "--filter=label=evoagent.experiment_id=experiment-test" in command
    assert "--filter=label=evoagent.job_id=job-test" in command
    assert run.call_args.kwargs["timeout"] == _JOB_CONTAINER_INVENTORY_TIMEOUT_SECONDS == 15


def test_scoped_docker_inventory_succeeds_without_retry_or_mutation() -> None:
    sandbox = DockerSandbox("python:3.12-slim-bookworm")
    result = subprocess.CompletedProcess(["docker", "ps"], 0, b"", b"")
    with patch("evoagent.runtime.sandbox.subprocess.run", return_value=result) as run:
        assert (
            sandbox._list_job_containers(
                "unix:///var/run/docker.sock", "experiment-test", "job-test"
            )
            == ()
        )
    run.assert_called_once()
