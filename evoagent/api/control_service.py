"""Validated create and durable job controls for the local web console."""

from __future__ import annotations

from evoagent.api.read_service import DashboardError, DashboardReadService
from evoagent.api.schemas import (
    DatasetRegistryItem,
    DatasetRegistryResponse,
    EnqueueRunResponse,
    ExperimentCreatedResponse,
    ExperimentCreateRequest,
    JobView,
    StrategyRegistryItem,
    StrategyRegistryResponse,
)
from evoagent.core.contracts import (
    DatasetFixture,
    EvaluationMode,
    EvaluationRole,
    ExperimentDefinition,
    StrategyId,
)
from evoagent.core.engine import EvolutionEngine
from evoagent.core.hashing import canonical_sha256
from evoagent.fixtures import demo_config_data, demo_dataset
from evoagent.storage.sqlite_store import (
    ExperimentCheckpoint,
    SQLiteStore,
    StoredJob,
    StoreIntegrityError,
)


class DashboardControlService:
    """Keep browser mutations on the same typed engine and SQLite records as the CLI."""

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    def strategies(self) -> StrategyRegistryResponse:
        return StrategyRegistryResponse(
            data=(
                StrategyRegistryItem(
                    id=StrategyId.HILL_CLIMB,
                    label="Hill Climb",
                    regularization_available=False,
                ),
                StrategyRegistryItem(
                    id=StrategyId.PPC,
                    label="PPC",
                    regularization_available=True,
                ),
            )
        )

    def datasets(self) -> DatasetRegistryResponse:
        dataset = demo_dataset()
        return DatasetRegistryResponse(data=(self._dataset_registry_item(dataset),))

    def create_experiment(
        self,
        request: ExperimentCreateRequest,
    ) -> ExperimentCreatedResponse:
        if request.dataset_id != "local-demo-v1":
            raise DashboardError(
                "UNKNOWN_DATASET",
                "the selected dataset is not registered",
                status_code=422,
                details={"dataset_id": request.dataset_id},
            )
        if request.model_profile_id != "deterministic-evaluator-v1":
            raise DashboardError(
                "UNKNOWN_MODEL_PROFILE",
                "the selected evaluator profile is not registered",
                status_code=422,
                details={"model_profile_id": request.model_profile_id},
            )
        if request.strategy is StrategyId.HILL_CLIMB and request.regularization.enabled:
            raise DashboardError(
                "INVALID_STRATEGY_OPTIONS",
                "regularization is only available for PPC",
                status_code=422,
                details={"strategy": request.strategy.value},
            )

        payload = demo_config_data(
            request.strategy.value,
            regularization_enabled=request.regularization.enabled,
        )
        payload["name"] = request.name
        payload["target_id"] = request.target_id.value
        payload["run_seed"] = request.seed
        payload["budgets"] = request.budgets.model_dump(mode="json")
        options = payload["strategy_options"]
        assert isinstance(options, dict)
        if request.strategy is StrategyId.PPC:
            regularization = options["regularization"]
            assert isinstance(regularization, dict)
            regularization.update(request.regularization.model_dump(mode="json"))
        evaluation = payload["evaluation"]
        assert isinstance(evaluation, dict)
        model = evaluation["model"]
        assert isinstance(model, dict)
        model["profile_id"] = request.model_profile_id
        try:
            config = ExperimentDefinition.model_validate(payload)
        except ValueError as exc:
            raise DashboardError(
                "INVALID_EXPERIMENT_CONFIG",
                "the experiment configuration is invalid",
                status_code=422,
                details={"reason": str(exc)[:300]},
            ) from exc

        experiment_id = EvolutionEngine(self.store).create_experiment(config)
        checkpoint = self.store.get_experiment(experiment_id)
        return ExperimentCreatedResponse(
            experiment_id=experiment_id,
            name=config.name,
            strategy=config.strategy_id,
            mode=config.evaluation.mode.value,
            status=checkpoint.state.value,
            run_manifest_hash=checkpoint.manifest_hash,
            score_comparability_key=checkpoint.comparability_key,
        )

    def enqueue_run(self, experiment_id: str, idempotency_key: str) -> EnqueueRunResponse:
        checkpoint = self._experiment(experiment_id)
        fingerprint = canonical_sha256(
            {"operation": "run", "experiment_id": experiment_id}
        )
        job, _created = self._enqueue(
            experiment_id,
            operation="run",
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
        )
        return EnqueueRunResponse(
            run_id=experiment_id,
            job_id=job.job_id,
            status=job.status.value,
            run_manifest_hash=checkpoint.manifest_hash,
            score_comparability_key=checkpoint.comparability_key,
            mode=checkpoint.config.evaluation.mode.value,
        )

    def cancel_run(self, experiment_id: str) -> JobView:
        self._experiment(experiment_id)
        job = self.store.latest_active_job_for_experiment(experiment_id)
        if job is None:
            raise DashboardError(
                "INVALID_STATE",
                "there is no queued or running job to cancel",
                status_code=409,
            )
        try:
            cancelled = self.store.request_job_cancellation(job.job_id)
        except StoreIntegrityError as exc:
            raise DashboardError(
                "INVALID_STATE",
                "the job can no longer be cancelled",
                status_code=409,
            ) from exc
        return DashboardReadService(self.store).job_view(cancelled)

    def resume_run(self, experiment_id: str, idempotency_key: str) -> EnqueueRunResponse:
        checkpoint = self._experiment(experiment_id)
        fingerprint = canonical_sha256(
            {"operation": "resume", "experiment_id": experiment_id}
        )
        job, _created = self._enqueue(
            experiment_id,
            operation="resume",
            idempotency_key=idempotency_key,
            fingerprint=fingerprint,
        )
        return EnqueueRunResponse(
            run_id=experiment_id,
            job_id=job.job_id,
            status=job.status.value,
            run_manifest_hash=checkpoint.manifest_hash,
            score_comparability_key=checkpoint.comparability_key,
            mode=checkpoint.config.evaluation.mode.value,
        )

    def _experiment(self, experiment_id: str) -> ExperimentCheckpoint:
        try:
            return self.store.get_experiment(experiment_id)
        except KeyError as exc:
            raise DashboardError(
                "NOT_FOUND",
                "experiment was not found",
                status_code=404,
            ) from exc

    def _enqueue(
        self,
        experiment_id: str,
        *,
        operation: str,
        idempotency_key: str,
        fingerprint: str,
    ) -> tuple[StoredJob, bool]:
        try:
            return self.store.enqueue_job(
                experiment_id,
                operation=operation,
                idempotency_key=idempotency_key,
                request_fingerprint=fingerprint,
            )
        except KeyError as exc:
            raise DashboardError(
                "NOT_FOUND",
                "experiment was not found",
                status_code=404,
            ) from exc
        except StoreIntegrityError as exc:
            message = str(exc)
            code = (
                "IDEMPOTENCY_KEY_CONFLICT"
                if "idempotency key" in message
                else "RUN_ALREADY_ACTIVE"
                if "active durable job" in message
                else "INVALID_STATE"
                if "cannot accept" in message
                else "INVALID_JOB_REQUEST"
            )
            raise DashboardError(code, message, status_code=409) from exc

    @staticmethod
    def _dataset_registry_item(dataset: DatasetFixture) -> DatasetRegistryItem:
        split_counts = {
            role.value: sum(task.role is role for task in dataset.tasks)
            for role in EvaluationRole
        }
        return DatasetRegistryItem(
            id=dataset.dataset_id,
            revision=dataset.revision,
            mode=EvaluationMode.DEMO.value,
            split_counts=split_counts,
            digest=dataset.content_digest,
        )
