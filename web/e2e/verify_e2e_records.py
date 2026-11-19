"""Read-only SQLite assertions used to verify E2E recovery and idempotency."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def inspect(database: Path, experiment_id: str) -> dict[str, int]:
    with sqlite3.connect(database) as connection:
        job_count = connection.execute(
            "SELECT count(*) FROM jobs WHERE experiment_id = ?", (experiment_id,)
        ).fetchone()[0]
        baseline_attempts = connection.execute(
            "SELECT count(*) FROM evaluation_attempts "
            "WHERE experiment_id = ? AND candidate_id LIKE 'baseline-%'",
            (experiment_id,),
        ).fetchone()[0]
        baseline_certifications = connection.execute(
            "SELECT count(*) FROM certified_evaluations "
            "WHERE experiment_id = ? AND candidate_id LIKE 'baseline-%'",
            (experiment_id,),
        ).fetchone()[0]
    return {
        "job_count": int(job_count),
        "baseline_attempts": int(baseline_attempts),
        "baseline_certifications": int(baseline_certifications),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--experiment-id", required=True)
    args = parser.parse_args()
    print(json.dumps(inspect(args.db, args.experiment_id)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
