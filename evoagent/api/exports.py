"""Safe export formatting over authorized, persisted dashboard read models."""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from io import StringIO

TASK_CSV_FIELDS = (
    "experiment_id",
    "experiment_name",
    "mode",
    "run_manifest_hash",
    "score_comparability_key",
    "candidate_id",
    "generation",
    "role",
    "source_kind",
    "probe_index",
    "task_id",
    "outcome",
    "score",
    "wall_seconds",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "tool_call_count",
    "model_response_digest",
)


def render_task_csv(
    rows: Sequence[Mapping[str, object]],
    *,
    experiment_id: str,
    experiment_name: str,
    mode: str,
    run_manifest_hash: str,
    score_comparability_key: str,
) -> str:
    """Render task evidence while protecting text fields from spreadsheet formulas."""
    output = StringIO(newline="")
    writer = csv.DictWriter(
        output,
        fieldnames=TASK_CSV_FIELDS,
        extrasaction="ignore",
        lineterminator="\r\n",
    )
    writer.writeheader()
    for row in rows:
        values: dict[str, object] = {
            "experiment_id": experiment_id,
            "experiment_name": experiment_name,
            "mode": mode,
            "run_manifest_hash": run_manifest_hash,
            "score_comparability_key": score_comparability_key,
            **row,
        }
        writer.writerow(
            {
                field: _escape_formula_text(value) if isinstance(value, str) else value
                for field, value in values.items()
                if field in TASK_CSV_FIELDS
            }
        )
    return output.getvalue()


def _escape_formula_text(value: str) -> str:
    trimmed = value.lstrip(" \t\r\n")
    if trimmed.startswith(("=", "+", "-", "@")):
        return f"'{value}"
    return value
