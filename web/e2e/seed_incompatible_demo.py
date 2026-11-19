"""Seed one completed, deterministic DEMO run with a distinct Gate contract."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from evoagent.core.config import hash_inputs
from evoagent.core.contracts import ExperimentDefinition
from evoagent.core.engine import EvolutionEngine
from evoagent.core.hashing import canonical_sha256
from evoagent.fixtures import demo_config_data
from evoagent.storage.sqlite_store import SQLiteStore


def seed(database: Path) -> str:
    payload = demo_config_data("hill_climb")
    payload["name"] = "m5b-e2e-incompatible-contract"
    dataset = payload["dataset"]
    assert isinstance(dataset, dict)
    tasks = dataset["tasks"]
    assert isinstance(tasks, list)
    for task in tasks:
        if isinstance(task, dict) and task.get("task_id") == "gate-002":
            task["input_digest"] = canonical_sha256("m5b incompatible Gate fixture")
            break
    else:
        raise RuntimeError("DEMO fixture is missing gate-002")

    config = ExperimentDefinition.model_validate(payload)
    _manifest_hash, comparability_key = hash_inputs(config)
    with SQLiteStore(database) as store:
        experiment_id = EvolutionEngine(store).create_experiment(config)
        store.enqueue_job(
            experiment_id,
            operation="run",
            idempotency_key="m5b-e2e-incompatible-seed",
            request_fingerprint=canonical_sha256(
                {"operation": "run", "experiment_id": experiment_id}
            ),
        )
    return json.dumps(
        {"experiment_id": experiment_id, "score_comparability_key": comparability_key}
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    args = parser.parse_args()
    print(seed(args.db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
