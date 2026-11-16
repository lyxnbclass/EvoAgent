"""Safe YAML loading and derivation of frozen/run hash inputs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from evoagent.core.contracts import (
    EvaluationRole,
    EvaluationTaskIdentity,
    ExperimentDefinition,
    FrozenEvaluationContract,
    RunManifest,
)
from evoagent.core.hashing import run_manifest_hash, score_comparability_key
from evoagent.evaluation.splits import FrozenDatasetSplits


class ConfigLoadError(ValueError):
    """Raised when a YAML file cannot be read as a configuration mapping."""


def parse_config_text(text: str) -> ExperimentDefinition:
    try:
        payload: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigLoadError(f"invalid YAML: {exc}") from exc
    if not isinstance(payload, dict):
        raise ConfigLoadError("configuration root must be a YAML mapping")
    return ExperimentDefinition.model_validate(payload)


def load_config(path: str | Path) -> ExperimentDefinition:
    config_path = Path(path)
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigLoadError(f"could not read config file {config_path}") from exc
    return parse_config_text(text)


def build_frozen_evaluation_contract(
    config: ExperimentDefinition,
    role: EvaluationRole | None = None,
) -> FrozenEvaluationContract:
    selected_role = role or config.evaluation.role
    selected_tasks = tuple(
        EvaluationTaskIdentity(task_id=task.task_id, content_digest=task.content_digest)
        for task in config.dataset.tasks
        if task.role is selected_role
    )
    return FrozenEvaluationContract(
        mode=config.evaluation.mode,
        dataset_id=config.dataset.dataset_id,
        dataset_revision=config.dataset.revision,
        role=selected_role,
        evaluation_tasks=selected_tasks,
        model=config.evaluation.model,
        runtime=config.evaluation.runtime,
        evaluator=config.evaluation.evaluator,
        task_limits=config.evaluation.task_limits,
        evaluation_seed=config.evaluation.evaluation_seed,
    )


def build_run_manifest(config: ExperimentDefinition) -> RunManifest:
    return RunManifest(
        experiment_name=config.name,
        strategy_id=config.strategy_id,
        strategy_options=config.strategy_options,
        target_id=config.target_id,
        mutable_paths=config.mutable_paths,
        dataset_id=config.dataset.dataset_id,
        dataset_revision=config.dataset.revision,
        dataset_content_digest=config.dataset.content_digest,
        split_identities=FrozenDatasetSplits(config.dataset).identities,
        evaluation_contract=build_frozen_evaluation_contract(config),
        budgets=config.budgets,
        run_seed=config.run_seed,
        proposer_profile_id=config.proposer_profile_id,
    )


def hash_inputs(config: ExperimentDefinition) -> tuple[str, str]:
    """Return (run manifest hash, score comparability key) as separate identities."""
    manifest = build_run_manifest(config)
    return (
        run_manifest_hash(manifest),
        score_comparability_key(manifest.evaluation_contract),
    )

