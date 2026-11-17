from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from evoagent.api.app import create_app
from evoagent.core.contracts import StrategyId
from evoagent.core.engine import EvolutionEngine
from evoagent.core.hashing import canonical_sha256
from evoagent.fixtures import demo_experiment
from evoagent.storage.sqlite_store import SQLiteStore


class ReadOnlyDashboardAPITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._temporary_directory = TemporaryDirectory()
        cls.database = Path(cls._temporary_directory.name) / "dashboard.sqlite3"
        with SQLiteStore(cls.database) as store:
            for strategy, regularization in (
                (StrategyId.HILL_CLIMB, False),
                (StrategyId.PPC, False),
                (StrategyId.PPC, True),
            ):
                config = demo_experiment(
                    strategy,
                    regularization_enabled=regularization,
                )
                experiment_id = EvolutionEngine(store).create_experiment(config)
                EvolutionEngine(store).run(experiment_id)
        cls.client = TestClient(create_app(cls.database))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.close()
        cls._temporary_directory.cleanup()

    def test_experiment_index_filters_and_uses_persisted_gate_metrics(self) -> None:
        response = self.client.get("/api/v1/experiments?page=1&page_size=2")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 3)
        self.assertEqual(len(payload["data"]), 2)
        self.assertEqual(payload["data"][0]["mode"], "DEMO")
        self.assertEqual(payload["data"][0]["latest_gate_score"]["task_count"], 2)
        self.assertEqual(payload["data"][0]["latest_gate_score"]["measurement_status"], "measured")
        self.assertEqual(
            payload["data"][0]["score_comparability_key"],
            payload["data"][1]["score_comparability_key"],
        )
        self.assertNotEqual(
            payload["data"][0]["run_manifest_hash"],
            payload["data"][1]["run_manifest_hash"],
        )

        filtered = self.client.get("/api/v1/experiments?strategy=ppc&search=regularization")
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.json()["total"], 1)
        self.assertEqual(filtered.json()["data"][0]["strategy"], "ppc")

    def test_detail_uses_null_for_unknown_usage_and_keeps_reserve_separate(self) -> None:
        item = self.client.get("/api/v1/experiments?page_size=10").json()["data"][0]
        response = self.client.get(f"/api/v1/experiments/{item['experiment_id']}")
        self.assertEqual(response.status_code, 200)
        detail = response.json()
        self.assertEqual(detail["status"], "completed")
        self.assertEqual(detail["split_counts"], {"train": 1, "gate": 2, "sealed": 0})
        self.assertEqual(detail["gate_score"]["task_count"], 2)
        self.assertIsNone(detail["usage"]["input_tokens"])
        self.assertIsNone(detail["usage"]["output_tokens"])
        self.assertIsNone(detail["usage"]["cost_usd"])
        self.assertGreater(detail["usage"]["reserved_tokens"], 0)
        self.assertEqual(
            detail["usage"]["tokens_accounted_for_budget"],
            detail["usage"]["reserved_tokens"],
        )
        self.assertEqual(detail["sealed_access"], "final-only")
        self.assertNotIn("expected_fixture_outcome", response.text)
        self.assertNotIn("input_digest", response.text)

    def test_candidate_lineage_tasks_and_timeline_exclude_sealed_data(self) -> None:
        items = self.client.get("/api/v1/experiments?page_size=10").json()["data"]
        ppc = next(item for item in items if item["name"] == "demo-ppc")
        generations = self.client.get(f"/api/v1/runs/{ppc['experiment_id']}/generations")
        self.assertEqual(generations.status_code, 200)
        self.assertEqual([row["generation"] for row in generations.json()["data"]], [0, 1, 2])

        candidates = self.client.get(f"/api/v1/runs/{ppc['experiment_id']}/candidates")
        self.assertEqual(candidates.status_code, 200)
        candidate_rows = candidates.json()["data"]
        self.assertTrue(any(row["parent_candidate_id"] for row in candidate_rows))
        self.assertNotIn("contents", candidates.text)

        tasks = self.client.get(f"/api/v1/runs/{ppc['experiment_id']}/tasks?page_size=500")
        self.assertEqual(tasks.status_code, 200)
        task_rows = tasks.json()["data"]
        self.assertTrue(any(row["source_kind"] == "probe" for row in task_rows))
        self.assertTrue(any(row["role"] == "gate" for row in task_rows))
        self.assertTrue({row["role"] for row in task_rows} <= {"train", "gate"})
        self.assertTrue(all(row["input_tokens"] is None for row in task_rows))

        timeline = self.client.get(f"/api/v1/runs/{ppc['experiment_id']}/events")
        self.assertEqual(timeline.status_code, 200)
        traces = [event for event in timeline.json()["data"] if event["kind"] == "trace"]
        self.assertTrue(traces)
        self.assertTrue(all(event["role"] == "train" for event in traces))
        self.assertNotIn("sealed", timeline.text.lower())

    def test_unknown_experiment_has_stable_error_envelope(self) -> None:
        response = self.client.get("/api/v1/experiments/experiment-does-not-exist")
        self.assertEqual(response.status_code, 404)
        body = response.json()["error"]
        self.assertEqual(body["code"], "NOT_FOUND")
        self.assertEqual(body["message"], "experiment was not found")
        self.assertEqual(response.headers["X-Request-ID"], body["request_id"])

    def test_health_and_job_polling_are_read_only_and_hide_worker_error_text(self) -> None:
        health = self.client.get("/api/v1/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["data"]["worker"]["status"], "offline")

        with SQLiteStore(self.database) as store:
            experiment_id = store.list_experiments()[0].experiment_id
            request_fingerprint = canonical_sha256({"experiment_id": experiment_id})
            job, _ = store.enqueue_job(
                experiment_id,
                operation="run",
                idempotency_key="api-job-read",
                request_fingerprint=request_fingerprint,
            )
            store.claim_next_job("api-worker", process_id=1001)
            store.fail_job(job.job_id, "api-worker", "Bearer secret-value")

        response = self.client.get(f"/api/v1/jobs/{job.job_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "failed")
        self.assertEqual(response.json()["error"], "job failed; consult local worker logs")
        self.assertNotIn("secret-value", response.text)

    def test_get_endpoints_do_not_mutate_persisted_experiment_records(self) -> None:
        before = _row_counts(self.database)
        response = self.client.get("/api/v1/experiments?page_size=100")
        self.assertEqual(response.status_code, 200)
        for item in response.json()["data"]:
            experiment_id = item["experiment_id"]
            self.client.get(f"/api/v1/experiments/{experiment_id}")
            self.client.get(f"/api/v1/runs/{experiment_id}")
            self.client.get(f"/api/v1/runs/{experiment_id}/generations")
            self.client.get(f"/api/v1/runs/{experiment_id}/candidates")
            self.client.get(f"/api/v1/runs/{experiment_id}/tasks")
            self.client.get(f"/api/v1/runs/{experiment_id}/events")
        self.assertEqual(before, _row_counts(self.database))


def _row_counts(database: Path) -> dict[str, int]:
    with closing(sqlite3.connect(database)) as connection:
        return {
            table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in (
                "experiments",
                "candidates",
                "evaluation_attempts",
                "certified_evaluations",
                "state_events",
                "trace_events",
            )
        }


if __name__ == "__main__":
    unittest.main()
