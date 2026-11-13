"""Versioned canonical JSON encoding and SHA-256 digests."""

from __future__ import annotations

import json
import math
import unicodedata
from collections.abc import Mapping
from enum import Enum
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

if TYPE_CHECKING:
    from evoagent.core.contracts import FrozenEvaluationContract, RunManifest

_CANONICAL_SCHEMA = "evoagent.canonical-json.v1"


def _normalize(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return _normalize(value.model_dump(mode="json", exclude_none=False))
    if isinstance(value, Enum):
        return _normalize(value.value)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("canonical JSON does not allow non-finite numbers")
        if value == 0 or value.is_integer():
            return int(value)
        return float(format(value, ".17g"))
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, list | tuple):
        return [_normalize(item) for item in value]
    if isinstance(value, Mapping):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("canonical JSON object keys must be strings")
            normalized_key = unicodedata.normalize("NFC", key)
            if normalized_key in normalized:
                raise ValueError("object keys collide after Unicode NFC normalization")
            normalized[normalized_key] = _normalize(item)
        return normalized
    raise TypeError(f"unsupported canonical JSON value: {type(value).__name__}")


def canonical_json_v1(value: Any) -> str:
    """Serialize supported values using the versioned EvoAgent canonical JSON rules."""
    envelope = {"$schema": _CANONICAL_SCHEMA, "value": _normalize(value)}
    return json.dumps(
        envelope,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def canonical_sha256(value: Any) -> str:
    """Return the SHA-256 digest of the versioned canonical JSON representation."""
    import hashlib

    encoded = canonical_json_v1(value).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def score_comparability_key(contract: FrozenEvaluationContract) -> str:
    """Hash only a frozen evaluation contract, never run or candidate metadata."""
    from evoagent.core.contracts import FrozenEvaluationContract

    if not isinstance(contract, FrozenEvaluationContract):
        raise TypeError("score_comparability_key requires a FrozenEvaluationContract")
    return canonical_sha256(contract)


def run_manifest_hash(manifest: RunManifest) -> str:
    """Hash the complete run manifest for per-run audit provenance."""
    from evoagent.core.contracts import RunManifest

    if not isinstance(manifest, RunManifest):
        raise TypeError("run_manifest_hash requires a RunManifest")
    return canonical_sha256(manifest)

