from __future__ import annotations

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from evoagent.api.app import create_app
from evoagent.core.engine import EvolutionEngine, SimulatedInterruption
from evoagent.fixtures import demo_experiment
from evoagent.storage.sqlite_store import SQLiteStore


class InteractiveRunApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.database = Path(self.directory.name) / "api.sqlite3"
        self.client = TestClient(create_app(self.database))

    def tearDown(self) -> None:
        self.client.close()
        self.directory.cleanup()

    def test_registered_demo_options_and_persistent_experiment_creation(self) -> None:
        strategies = self.client.get("/api/v1/strategies")
        datasets = self.client.get("/api/v1/datasets")
        self.assertEqual(strategies.status_code, 200)
        self.assertEqual(
            {item["id"] for item in strategies.json()["data"]},
            {"hill_climb", "ppc"},
        )
        self.assertEqual(datasets.status_code, 200)
        self.assertEqual(datasets.json()["data"][0]["id"], "local-demo-v1")
        self.assertEqual(datasets.json()["data"][0]["mode"], "DEMO")

        created = self.client.post(
            "/api/v1/experiments",
            json=self._create_payload("interactive-hc", "hill_climb"),
        )
        self.assertEqual(created.status_code, 201, created.text)
        record = created.json()
        self.assertEqual(record["status"], "initialized")
        self.assertEqual(record["mode"], "DEMO")
        self.assertTrue(record["run_manifest_hash"].startswith("sha256:"))
        detail = self.client.get(f"/api/v1/experiments/{record['experiment_id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["name"], "interactive-hc")
        self.assertIsNone(detail.json()["latest_job"])

    def test_start_request_is_durable_idempotent_and_rejects_key_reuse(self) -> None:
        first = self._create("interactive-run")
        experiment_id = first["experiment_id"]
        headers = {"Idempotency-Key": "browser-run-1"}

        queued = self.client.post(
            f"/api/v1/experiments/{experiment_id}/runs",
            headers=headers,
        )
        retried = self.client.post(
            f"/api/v1/experiments/{experiment_id}/runs",
            headers=headers,
            json={},
        )
        self.assertEqual(queued.status_code, 202, queued.text)
        self.assertEqual(retried.status_code, 202, retried.text)
        self.assertEqual(queued.json()["job_id"], retried.json()["job_id"])
        self.assertEqual(queued.json()["status"], "queued")

        unsupported_body = self.client.post(
            f"/api/v1/experiments/{experiment_id}/runs",
            headers=headers,
            json={"seed": 43},
        )
        self.assertEqual(unsupported_body.status_code, 422)
        self.assertEqual(unsupported_body.json()["error"]["code"], "VALIDATION_ERROR")
        null_body = self.client.post(
            f"/api/v1/experiments/{experiment_id}/runs",
            headers={
                "Idempotency-Key": "browser-run-null",
                "Content-Type": "application/json",
            },
            content="null",
        )
        self.assertEqual(null_body.status_code, 422)
        unsupported_bodies = (
            ("browser-run-array", "application/json", "[]"),
            ("browser-run-scalar", "application/json", "42"),
            ("browser-run-text", "text/plain", "not json"),
            ("browser-run-whitespace", "application/json", " "),
        )
        for key, content_type, content in unsupported_bodies:
            with self.subTest(content_type=content_type, content=content):
                response = self.client.post(
                    f"/api/v1/experiments/{experiment_id}/runs",
                    headers={
                        "Idempotency-Key": key,
                        "Content-Type": content_type,
                    },
                    content=content,
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json()["error"]["code"], "VALIDATION_ERROR")

        detail = self.client.get(f"/api/v1/experiments/{experiment_id}").json()
        self.assertEqual(detail["latest_job"]["job_id"], queued.json()["job_id"])
        self.assertEqual(detail["latest_job"]["progress"], {})

        another_experiment = self._create("interactive-other")
        key_conflict = self.client.post(
            f"/api/v1/experiments/{another_experiment['experiment_id']}/runs",
            headers=headers,
        )
        self.assertEqual(key_conflict.status_code, 409)
        self.assertEqual(key_conflict.json()["error"]["code"], "IDEMPOTENCY_KEY_CONFLICT")

        second_key = self.client.post(
            f"/api/v1/experiments/{experiment_id}/runs",
            headers={"Idempotency-Key": "browser-run-2"},
        )
        self.assertEqual(second_key.status_code, 409)
        self.assertEqual(second_key.json()["error"]["code"], "RUN_ALREADY_ACTIVE")
        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM jobs WHERE experiment_id = ?", (experiment_id,)
                ).fetchone()[0],
                1,
            )

    def test_concurrent_duplicate_start_creates_one_job(self) -> None:
        created = self._create("concurrent-idempotent-run")
        experiment_id = created["experiment_id"]
        headers = {"Idempotency-Key": "concurrent-browser-run"}

        def enqueue_once(_: int) -> tuple[int, str]:
            with TestClient(create_app(self.database)) as client:
                response = client.post(
                    f"/api/v1/experiments/{experiment_id}/runs",
                    headers=headers,
                )
                return response.status_code, response.json()["job_id"]

        with ThreadPoolExecutor(max_workers=8) as executor:
            responses = tuple(executor.map(enqueue_once, range(8)))

        self.assertEqual({status for status, _ in responses}, {202})
        self.assertEqual(len({job_id for _, job_id in responses}), 1)
        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM jobs WHERE experiment_id = ?", (experiment_id,)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM job_requests WHERE experiment_id = ?",
                    (experiment_id,),
                ).fetchone()[0],
                1,
            )

    def test_start_route_documents_the_empty_request_body_contract(self) -> None:
        operation = self.client.get("/openapi.json").json()["paths"][
            "/api/v1/experiments/{experiment_id}/runs"
        ]["post"]
        request_body = operation["requestBody"]
        self.assertFalse(request_body["required"])
        self.assertEqual(
            request_body["content"]["application/json"]["schema"]["maxProperties"],
            0,
        )

    def test_resume_rejects_unsupported_body_without_creating_another_job(self) -> None:
        created = self._create("resume-body-validation")
        experiment_id = created["experiment_id"]
        started = self.client.post(
            f"/api/v1/experiments/{experiment_id}/runs",
            headers={"Idempotency-Key": "resume-body-run"},
        )
        with SQLiteStore(self.database) as store:
            claim = store.claim_next_job(
                "resume-body-worker",
                process_id=234,
                lease_seconds=300,
            )
            assert claim is not None
            with self.assertRaises(SimulatedInterruption):
                EvolutionEngine(store).run(
                    experiment_id,
                    interrupt_after_certifications=1,
                    lease=claim.lease,
                )
            future = (datetime.now(UTC) + timedelta(seconds=301)).isoformat()
            self.assertEqual(store.reconcile_expired_jobs(now=future), 1)

        rejected = self.client.post(
            f"/api/v1/runs/{experiment_id}/resume",
            headers={"Idempotency-Key": "resume-body-request"},
            json={"force": True},
        )
        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(rejected.json()["error"]["code"], "VALIDATION_ERROR")
        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM jobs WHERE experiment_id = ?", (experiment_id,)
                ).fetchone()[0],
                1,
            )
        self.assertEqual(started.status_code, 202)

    def test_cancel_queued_and_resume_rejects_unstarted_experiment(self) -> None:
        created = self._create("cancel-before-claim")
        experiment_id = created["experiment_id"]
        started = self.client.post(
            f"/api/v1/experiments/{experiment_id}/runs",
            headers={"Idempotency-Key": "cancel-run"},
        )
        cancelled = self.client.post(f"/api/v1/runs/{experiment_id}/cancel")
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["status"], "cancelled")
        self.assertEqual(cancelled.json()["job_id"], started.json()["job_id"])

        resume = self.client.post(
            f"/api/v1/runs/{experiment_id}/resume",
            headers={"Idempotency-Key": "too-early-resume"},
        )
        self.assertEqual(resume.status_code, 409)
        self.assertEqual(resume.json()["error"]["code"], "INVALID_STATE")

    def test_resume_reuses_interrupted_job_and_idempotency_record(self) -> None:
        created = self._create("resume-interrupted")
        experiment_id = created["experiment_id"]
        started = self.client.post(
            f"/api/v1/experiments/{experiment_id}/runs",
            headers={"Idempotency-Key": "resume-run"},
        )
        job_id = started.json()["job_id"]

        with SQLiteStore(self.database) as store:
            claim = store.claim_next_job("test-worker", process_id=123)
            assert claim is not None
            with self.assertRaises(SimulatedInterruption):
                EvolutionEngine(store).run(
                    experiment_id,
                    interrupt_after_certifications=1,
                    lease=claim.lease,
                )
            expiry = (datetime.now(UTC) + timedelta(seconds=40)).isoformat()
            self.assertEqual(store.reconcile_expired_jobs(now=expiry), 1)

        headers = {"Idempotency-Key": "resume-operation-1"}
        resumed = self.client.post(
            f"/api/v1/runs/{experiment_id}/resume",
            headers=headers,
        )
        retried = self.client.post(
            f"/api/v1/runs/{experiment_id}/resume",
            headers=headers,
        )
        self.assertEqual(resumed.status_code, 202, resumed.text)
        self.assertEqual(resumed.json()["job_id"], job_id)
        self.assertEqual(retried.json()["job_id"], job_id)
        self.assertEqual(resumed.json()["status"], "queued")
        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM jobs WHERE experiment_id = ?", (experiment_id,)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM job_requests WHERE job_id = ?", (job_id,)
                ).fetchone()[0],
                2,
            )

    def _create(self, name: str) -> dict[str, object]:
        response = self.client.post(
            "/api/v1/experiments",
            json=self._create_payload(name, "hill_climb"),
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    @staticmethod
    def _create_payload(name: str, strategy: str) -> dict[str, object]:
        return {
            "name": name,
            "dataset_id": "local-demo-v1",
            "model_profile_id": "deterministic-evaluator-v1",
            "strategy": strategy,
            "regularization": {"enabled": False},
            "budgets": demo_experiment().budgets.model_dump(mode="json"),
            "seed": 42,
        }


if __name__ == "__main__":
    unittest.main()
