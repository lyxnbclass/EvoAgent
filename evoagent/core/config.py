"""Safe YAML loading and derivation of frozen/run hash inputs."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml

from evoagent.core.contracts import (
    EvaluationIdentityManifest,
    EvaluationRole,
    EvaluationTaskIdentity,
    ExperimentDefinition,
    FrozenEvaluationContract,
    PublicTaskContext,
    RunManifest,
)
from evoagent.core.hashing import run_manifest_hash, score_comparability_key
from evoagent.evaluation.splits import FrozenDatasetSplits
from evoagent.storage.source_bundle import build_source_bundle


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
    evaluation_identity: EvaluationIdentityManifest | None = None,
) -> FrozenEvaluationContract:
    selected_role = role or config.evaluation.role
    selected_tasks = tuple(
        EvaluationTaskIdentity(task_id=task.task_id, content_digest=task.content_digest)
        for task in config.dataset.tasks
        if task.role is selected_role
    )
    contract_version: Literal[2, 3, 4, 5] = 2
    scorer_identity_digest: str | None = None
    evaluation_identity_digest: str | None = None
    source_bundle_digest: str | None = None
    if evaluation_identity is not None:
        from evoagent.evaluation.scorer_identity import verify_evaluation_identity_binding

        verify_evaluation_identity_binding(config, evaluation_identity)
        contract_version = (
            5
            if evaluation_identity.manifest_version == "evoagent-evaluation-identity-v4"
            else 4
        )
        evaluation_identity_digest = evaluation_identity.digest
        source_bundle_digest = evaluation_identity.source_bundle_digest
    elif config.evaluation.baseline_protocol.uses_shared_public_context:
        from evoagent.evaluation.scorer_identity import build_scorer_identity

        contract_version = 3
        scorer_identity_digest = build_scorer_identity(config).digest
    return FrozenEvaluationContract(
        contract_version=contract_version,
        mode=config.evaluation.mode,
        baseline_protocol=config.evaluation.baseline_protocol,
        dataset_id=config.dataset.dataset_id,
        dataset_revision=config.dataset.revision,
        role=selected_role,
        evaluation_tasks=selected_tasks,
        model=config.evaluation.model,
        runtime=config.evaluation.runtime,
        evaluator=config.evaluation.evaluator,
        task_limits=config.evaluation.task_limits,
        evaluation_seed=config.evaluation.evaluation_seed,
        scorer_identity_digest=scorer_identity_digest,
        evaluation_identity_digest=evaluation_identity_digest,
        source_bundle_digest=source_bundle_digest,
    )


def build_run_manifest(
    config: ExperimentDefinition,
    evaluation_identity: EvaluationIdentityManifest | None = None,
) -> RunManifest:
    public_contexts: tuple[PublicTaskContext, ...] = ()
    manifest_version: Literal[1, 2, 3, 4, 5] = 3
    if evaluation_identity is not None:
        from evoagent.evaluation.scorer_identity import verify_evaluation_identity_binding

        verify_evaluation_identity_binding(config, evaluation_identity)
        public_contexts = evaluation_identity.public_task_contexts
        manifest_version = (
            5
            if evaluation_identity.manifest_version == "evoagent-evaluation-identity-v4"
            else 4
        )
    return RunManifest(
        manifest_version=manifest_version,
        experiment_name=config.name,
        strategy_id=config.strategy_id,
        strategy_options=config.strategy_options,
        target_id=config.target_id,
        mutable_paths=config.mutable_paths,
        dataset_id=config.dataset.dataset_id,
        dataset_revision=config.dataset.revision,
        dataset_content_digest=config.dataset.content_digest,
        split_identities=FrozenDatasetSplits(config.dataset).identities,
        public_task_contexts=public_contexts,
        evaluation_contract=build_frozen_evaluation_contract(
            config,
            evaluation_identity=evaluation_identity,
        ),
        budgets=config.budgets,
        run_seed=config.run_seed,
        proposer_profile_id=config.proposer_profile_id,
        source_bundle_digest=(
            evaluation_identity.source_bundle_digest if evaluation_identity else None
        ),
        source_manifest_digest=(
            evaluation_identity.source_manifest_digest if evaluation_identity else None
        ),
    )


def hash_inputs(config: ExperimentDefinition) -> tuple[str, str]:
    """Return (run manifest hash, score comparability key) as separate identities."""
    evaluation_identity = None
    if config.evaluation.baseline_protocol.uses_shared_public_context:
        from evoagent.evaluation.scorer_identity import build_evaluation_identity

        if config.evaluation.mode.value == "REAL":
            repository_root = Path(__file__).resolve().parents[2]
            evaluation_identity = build_evaluation_identity(
                config,
                source_bundle=build_source_bundle(repository_root),
            )
        else:
            evaluation_identity = build_evaluation_identity(config)
    manifest = build_run_manifest(config, evaluation_identity)
    return (
        run_manifest_hash(manifest),
        score_comparability_key(manifest.evaluation_contract),
    )

