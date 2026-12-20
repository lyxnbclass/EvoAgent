"""Versioned canonical digest for immutable certified evaluation receipts."""

from __future__ import annotations

from evoagent.core.contracts import EvaluationIdentityManifest, ScorerIdentity, TaskResult
from evoagent.core.hashing import canonical_sha256


def certified_receipt_digest(
    *,
    receipt_version: int,
    evaluation_key: str,
    task_results: tuple[TaskResult, ...],
    score: float,
    scorer_identity: ScorerIdentity | None = None,
    evaluation_identity: EvaluationIdentityManifest | None = None,
) -> str:
    """Return versioned receipt digests without changing historical v1/v2 payloads."""
    payload: dict[str, object] = {
        "receipt_version": receipt_version,
        "evaluation_key": evaluation_key,
        "task_results": [result.model_dump(mode="json") for result in task_results],
        "score": score,
    }
    if receipt_version == 1:
        if scorer_identity is not None or evaluation_identity is not None:
            raise ValueError("receipt version 1 cannot contain a scorer identity")
    elif receipt_version == 2:
        if scorer_identity is None or evaluation_identity is not None:
            raise ValueError("receipt version 2 requires a scorer identity")
        payload["scorer_identity"] = scorer_identity.model_dump(mode="json")
    elif receipt_version == 3:
        if evaluation_identity is None or scorer_identity is not None:
            raise ValueError("receipt version 3 requires an evaluation identity")
        if evaluation_identity.manifest_version == "evoagent-evaluation-identity-v4":
            raise ValueError("receipt version 3 cannot bind a source bundle")
        payload["evaluation_identity"] = evaluation_identity.model_dump(mode="json")
    elif receipt_version == 4:
        if (
            evaluation_identity is None
            or evaluation_identity.manifest_version != "evoagent-evaluation-identity-v4"
            or scorer_identity is not None
        ):
            raise ValueError("receipt version 4 requires a source-bundle evaluation identity")
        payload["evaluation_identity"] = evaluation_identity.model_dump(mode="json")
    else:
        raise ValueError("unsupported certified receipt version")
    return canonical_sha256(payload)
