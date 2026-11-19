from __future__ import annotations

import csv
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from evoagent.api.app import create_app
from evoagent.api.exports import render_task_csv
from evoagent.core.config import hash_inputs
from evoagent.core.contracts import StrategyId
from evoagent.core.engine import EvolutionEngine
from evoagent.core.engine_contracts import EvolutionState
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

            base = demo_experiment(StrategyId.HILL_CLIMB)
            budget_variant = base.model_copy(
                update={
                    "name": "demo-hill-climb-budget-variant",
                    "budgets": base.budgets.model_copy(update={"max_attempts": 11}),
                }
            )
            budget_id = EvolutionEngine(store).create_experiment(budget_variant)
            EvolutionEngine(store).run(budget_id)

            changed_tasks = tuple(
                task.model_copy(update={"input_digest": canonical_sha256("changed gate input")})
                if task.task_id == "gate-001"
                else task
                for task in base.dataset.tasks
            )
            mismatch = base.model_copy(
                update={
                    "name": "demo-mismatched-evaluation-contract",
                    "dataset": base.dataset.model_copy(update={"tasks": changed_tasks}),
                }
            )
            manifest_hash, comparability_key = hash_inputs(mismatch)
            store.create_experiment(mismatch, manifest_hash, comparability_key)
        cls.client = TestClient(create_app(cls.database))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.close()
        cls._temporary_directory.cleanup()

    def test_experiment_index_filters_and_uses_persisted_gate_metrics(self) -> None:
        response = self.client.get("/api/v1/experiments?page=1&page_size=2")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 5)
        self.assertEqual(len(payload["data"]), 2)
        all_items = self.client.get("/api/v1/experiments?page_size=10").json()["data"]
        completed = [item for item in all_items if item["status"] == "completed"]
        self.assertEqual(completed[0]["mode"], "DEMO")
        self.assertEqual(completed[0]["latest_gate_score"]["task_count"], 2)
        self.assertEqual(
            completed[0]["latest_gate_score"]["measurement_status"],
            "measured",
        )
        self.assertEqual(
            next(item for item in completed if item["name"] == "demo-hill-climb")[
                "score_comparability_key"
            ],
            next(item for item in completed if item["name"] == "demo-ppc")[
                "score_comparability_key"
            ],
        )
        self.assertNotEqual(
            next(item for item in completed if item["name"] == "demo-hill-climb")[
                "run_manifest_hash"
            ],
            next(item for item in completed if item["name"] == "demo-ppc")[
                "run_manifest_hash"
            ],
        )

        filtered = self.client.get("/api/v1/experiments?strategy=ppc&search=regularization")
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.json()["total"], 1)
        self.assertEqual(filtered.json()["data"][0]["strategy"], "ppc")

    def test_detail_uses_null_for_unknown_usage_and_keeps_reserve_separate(self) -> None:
        items = self.client.get("/api/v1/experiments?page_size=10").json()["data"]
        item = next(row for row in items if row["status"] == "completed")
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

        sealed = self.client.get(
            f"/api/v1/runs/{ppc['experiment_id']}/tasks?role=sealed"
        )
        self.assertEqual(sealed.status_code, 403)
        self.assertEqual(sealed.json()["error"]["code"], "SEALED_DATA_UNAVAILABLE")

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
            experiment_id = next(
                checkpoint.experiment_id
                for checkpoint in store.list_experiments()
                if checkpoint.state is EvolutionState.INITIALIZED
            )
            request_fingerprint = canonical_sha256({"experiment_id": experiment_id})
            job, _ = store.enqueue_job(
                experiment_id,
                operation="run",
                idempotency_key="api-job-read",
                request_fingerprint=request_fingerprint,
            )
            claim = store.claim_next_job("api-worker", process_id=1001)
            assert claim is not None
            store.fail_job(claim.lease, "Bearer secret-value")

        response = self.client.get(f"/api/v1/jobs/{job.job_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "failed")
        self.assertEqual(response.json()["error"], "job failed; consult local worker logs")
        self.assertNotIn("secret-value", response.text)

    def test_comparison_separates_gate_comparability_from_search_budget(self) -> None:
        items = self.client.get("/api/v1/experiments?page_size=10").json()["data"]
        hill = next(row for row in items if row["name"] == "demo-hill-climb")
        ppc = next(row for row in items if row["name"] == "demo-ppc")
        before = _row_counts(self.database)
        equal_budget = self.client.post(
            "/api/v1/comparisons",
            json={"run_ids": [hill["experiment_id"], ppc["experiment_id"]]},
        )
        self.assertEqual(before, _row_counts(self.database))
        self.assertEqual(equal_budget.status_code, 200)
        report = equal_budget.json()
        self.assertTrue(report["gate_scores_comparable"])
        self.assertTrue(report["search_budgets_identical"])
        self.assertTrue(report["equal_budget_comparison"])
        self.assertNotEqual(
            report["runs"][0]["run_manifest_hash"],
            report["runs"][1]["run_manifest_hash"],
        )
        self.assertIsNone(report["runs"][0]["usage"]["cost_usd"])
        self.assertGreater(report["runs"][0]["usage"]["reserved_tokens"], 0)

        variant = next(
            row for row in items if row["name"] == "demo-hill-climb-budget-variant"
        )
        descriptive = self.client.post(
            "/api/v1/comparisons",
            json={"run_ids": [hill["experiment_id"], variant["experiment_id"]]},
        )
        self.assertEqual(descriptive.status_code, 200)
        self.assertTrue(descriptive.json()["gate_scores_comparable"])
        self.assertFalse(descriptive.json()["search_budgets_identical"])
        self.assertFalse(descriptive.json()["equal_budget_comparison"])

        rejected = self.client.post(
            "/api/v1/comparisons",
            json={
                "run_ids": [hill["experiment_id"], variant["experiment_id"]],
                "require_equal_budget": True,
            },
        )
        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(rejected.json()["error"]["code"], "UNEQUAL_SEARCH_BUDGET")

    def test_comparison_rejects_changed_gate_contract_with_field_details(self) -> None:
        items = self.client.get("/api/v1/experiments?page_size=10").json()["data"]
        hill = next(row for row in items if row["name"] == "demo-hill-climb")
        mismatch = next(
            row
            for row in items
            if row["name"] == "demo-mismatched-evaluation-contract"
        )
        response = self.client.post(
            "/api/v1/comparisons",
            json={"run_ids": [hill["experiment_id"], mismatch["experiment_id"]]},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "INCOMPARABLE_CONTRACT")
        self.assertIn(
            "evaluation_tasks",
            response.json()["error"]["details"]["differing_fields"],
        )

    def test_json_and_csv_exports_match_read_models_and_escape_formulas(self) -> None:
        items = self.client.get("/api/v1/experiments?page_size=10").json()["data"]
        item = next(row for row in items if row["name"] == "demo-ppc")
        experiment_id = item["experiment_id"]
        json_export = self.client.get(f"/api/v1/runs/{experiment_id}/export?format=json")
        task_response = self.client.get(
            f"/api/v1/runs/{experiment_id}/tasks?page_size=500"
        )
        self.assertEqual(json_export.status_code, 200)
        self.assertEqual(json_export.headers["content-type"], "application/json")
        self.assertEqual(json_export.json()["tasks"], task_response.json()["data"])
        self.assertEqual(json_export.json()["run"]["usage"]["input_tokens"], None)

        csv_export = self.client.get(f"/api/v1/runs/{experiment_id}/export?format=csv")
        self.assertEqual(csv_export.status_code, 200)
        self.assertIn("text/csv", csv_export.headers["content-type"])
        rows = list(csv.DictReader(StringIO(csv_export.text)))
        self.assertEqual(len(rows), len(task_response.json()["data"]))
        self.assertEqual(rows[0]["experiment_id"], experiment_id)
        self.assertEqual(rows[0]["input_tokens"], "")

        formula_csv = render_task_csv(
            ({"task_id": "=1+1", "outcome": "pass"},),
            experiment_id="experiment-safe",
            experiment_name=" =HYPERLINK(\"https://example.invalid\")",
            mode="DEMO",
            run_manifest_hash="sha256:" + "a" * 64,
            score_comparability_key="sha256:" + "b" * 64,
        )
        escaped = next(csv.DictReader(StringIO(formula_csv)))
        self.assertEqual(escaped["task_id"], "'=1+1")
        self.assertTrue(escaped["experiment_name"].startswith("'"))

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

    def test_request_store_can_close_on_a_different_worker_thread(self) -> None:
        store = SQLiteStore(self.database)
        with ThreadPoolExecutor(max_workers=1) as executor:
            close_result = executor.submit(store.close)
            close_result.result()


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
                "jobs",
                "worker_instances",
            )
        }


if __name__ == "__main__":
    unittest.main()
