"""Read models built only from persisted EvoAgent records."""

from __future__ import annotations

from collections.abc import Sequence

from evoagent.api.schemas import (
    BudgetView,
    CandidateView,
    ComparisonRequest,
    ComparisonResponse,
    ComparisonRun,
    ExperimentDetail,
    ExperimentListItem,
    GenerationView,
    JobView,
    RunSummary,
    ScoreSummary,
    TaskOutcomeView,
    TimelineEvent,
    UsageBucketView,
    UsageSummary,
)
from evoagent.core.budgets import UsageBucket, summarize_usage
from evoagent.core.config import build_frozen_evaluation_contract
from evoagent.core.contracts import (
    EvaluationRole,
    ExperimentDefinition,
    FrozenEvaluationContract,
    StrategyId,
    TaskOutcome,
)
from evoagent.core.engine_contracts import CandidateVersion, EvolutionState
from evoagent.core.hashing import canonical_sha256, score_comparability_key
from evoagent.storage.sqlite_store import (
    ExperimentCheckpoint,
    SQLiteStore,
    StoredCertification,
    StoredJob,
    StoreIntegrityError,
)


class DashboardError(RuntimeError):
    """A safe, stable API-level read or comparison rejection."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 409,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.details = details or {}


class DashboardReadService:
    """Build the shared API/UI metrics from validated SQLite evidence."""

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    def list_experiments(
        self,
        *,
        page: int,
        page_size: int,
        strategy: StrategyId | None = None,
        status: EvolutionState | None = None,
        dataset_id: str | None = None,
        search: str | None = None,
    ) -> tuple[tuple[ExperimentListItem, ...], int]:
        checkpoints = list(self.store.list_experiments())
        if strategy is not None:
            checkpoints = [item for item in checkpoints if item.config.strategy_id is strategy]
        if status is not None:
            checkpoints = [item for item in checkpoints if item.state is status]
        if dataset_id is not None:
            checkpoints = [
                item for item in checkpoints if item.config.dataset.dataset_id == dataset_id
            ]
        if search:
            needle = search.casefold()
            checkpoints = [
                item
                for item in checkpoints
                if needle in item.experiment_id.casefold()
                or needle in item.config.name.casefold()
            ]
        checkpoints.sort(key=lambda item: (item.created_at, item.experiment_id), reverse=True)
        total = len(checkpoints)
        start = (page - 1) * page_size
        items = tuple(
            self._experiment_list_item(item)
            for item in checkpoints[start : start + page_size]
        )
        return items, total

    def experiment_detail(self, experiment_id: str) -> ExperimentDetail:
        checkpoint = self._checkpoint(experiment_id)
        config = checkpoint.config
        latest_job = self.store.latest_job_for_experiment(experiment_id)
        split_counts = {
            role.value: sum(task.role is role for task in config.dataset.tasks)
            for role in EvaluationRole
        }
        return ExperimentDetail(
            experiment_id=experiment_id,
            name=config.name,
            strategy=config.strategy_id.value,
            strategy_options=config.strategy_options.model_dump(mode="json"),
            mode=config.evaluation.mode.value,
            dataset_id=config.dataset.dataset_id,
            dataset_revision=config.dataset.revision,
            split_counts=split_counts,
            model_profile_id=config.evaluation.model.profile_id,
            model_id=config.evaluation.model.model_id,
            model_settings=config.evaluation.model.settings.model_dump(mode="json"),
            runtime_id=config.evaluation.runtime.runtime_id,
            runtime_version=config.evaluation.runtime.runtime_version,
            evaluator_id=config.evaluation.evaluator.evaluator_id,
            evaluator_version=config.evaluation.evaluator.evaluator_version,
            metric_id=config.evaluation.evaluator.metric_id,
            metric_version=config.evaluation.evaluator.metric_version,
            evaluation_seed=config.evaluation.evaluation_seed,
            status=checkpoint.state.value,
            current_generation=checkpoint.current_generation,
            created_at=checkpoint.created_at,
            updated_at=checkpoint.updated_at,
            frontier_candidate_id=checkpoint.frontier_candidate_id,
            run_manifest_hash=checkpoint.manifest_hash,
            score_comparability_key=checkpoint.comparability_key,
            gate_score=self._gate_score(checkpoint, checkpoint.frontier_candidate_id),
            budget=self._budget(config),
            usage=self._usage(checkpoint),
            last_error=checkpoint.last_error,
            latest_job=self.job_view(latest_job) if latest_job is not None else None,
        )

    def run_summary(self, run_id: str) -> RunSummary:
        checkpoint = self._checkpoint(run_id)
        return RunSummary(
            run_id=run_id,
            experiment_id=run_id,
            status=checkpoint.state.value,
            phase=checkpoint.state.value,
            mode=checkpoint.config.evaluation.mode.value,
            current_generation=checkpoint.current_generation,
            max_generations=checkpoint.config.budgets.max_generations,
            run_manifest_hash=checkpoint.manifest_hash,
            score_comparability_key=checkpoint.comparability_key,
            gate_score=self._gate_score(checkpoint, checkpoint.frontier_candidate_id),
            usage=self._usage(checkpoint),
            last_error=checkpoint.last_error,
        )

    def job(self, job_id: str) -> JobView:
        try:
            job = self.store.get_job(job_id)
        except KeyError as exc:
            raise DashboardError(
                "NOT_FOUND",
                "job was not found",
                status_code=404,
            ) from exc
        return self.job_view(job)

    @staticmethod
    def job_view(job: StoredJob) -> JobView:
        safe_error = None
        if job.status.value == "failed":
            safe_error = "job failed; consult local worker logs"
        elif job.status.value == "interrupted":
            safe_error = "worker lease expired; the persisted checkpoint needs recovery"
        elif job.status.value == "cancelled":
            safe_error = "run cancelled at a safe checkpoint"
        return JobView(
            job_id=job.job_id,
            experiment_id=job.experiment_id,
            operation=job.operation,
            status=job.status.value,
            attempt_number=job.attempt_number,
            stage_checkpoint=job.stage_checkpoint,
            progress=job.progress,
            heartbeat_at=job.heartbeat_at,
            created_at=job.created_at,
            updated_at=job.updated_at,
            error=safe_error,
        )

    def candidates(self, experiment_id: str) -> tuple[CandidateView, ...]:
        checkpoint = self._checkpoint(experiment_id)
        records = self.store.list_candidates(experiment_id)
        snapshots = {
            record.version.candidate_id: self.store.get_candidate_git_snapshot(
                record.version.candidate_id
            )
            for record in records
        }
        views: list[CandidateView] = []
        for record in records:
            version = record.version
            snapshot = snapshots[version.candidate_id]
            views.append(
                CandidateView(
                    candidate_id=version.candidate_id,
                    parent_candidate_id=version.parent_candidate_id,
                    generation=version.generation,
                    status=version.status.value,
                    gate_score=self._gate_score(checkpoint, version.candidate_id),
                    decision_reason=record.decision_reason,
                    changed_paths=snapshot.changed_paths if snapshot is not None else (),
                    git_commit=snapshot.commit_id if snapshot is not None else None,
                    git_tree_id=snapshot.tree_id if snapshot is not None else None,
                    diff_digest=snapshot.diff_digest if snapshot is not None else None,
                )
            )
        return tuple(views)

    def generations(self, experiment_id: str) -> tuple[GenerationView, ...]:
        candidates = self.candidates(experiment_id)
        events = self.store.list_events(experiment_id)
        latest_state: dict[int, str] = {}
        for event in events:
            latest_state[event.generation] = event.to_state.value
        by_generation: dict[int, list[CandidateView]] = {}
        for candidate in candidates:
            by_generation.setdefault(candidate.generation, []).append(candidate)
        return tuple(
            GenerationView(
                generation=generation,
                state=latest_state.get(generation),
                candidates=tuple(by_generation[generation]),
            )
            for generation in sorted(by_generation)
        )

    def task_outcomes(
        self,
        experiment_id: str,
        *,
        role: EvaluationRole | None = None,
    ) -> tuple[TaskOutcomeView, ...]:
        self._checkpoint(experiment_id)
        if role is EvaluationRole.SEALED:
            raise DashboardError(
                "SEALED_DATA_UNAVAILABLE",
                "sealed task details are available only through a finalized assessment",
                status_code=403,
            )
        records = self.store.list_candidates(experiment_id)
        outcomes: list[TaskOutcomeView] = []
        for record in records:
            candidate = record.version
            for evaluation_role in (EvaluationRole.TRAIN, EvaluationRole.GATE):
                if role is not None and evaluation_role is not role:
                    continue
                certification = self.store.certification_for_candidate(
                    experiment_id,
                    candidate.candidate_id,
                    evaluation_role,
                )
                if certification is not None:
                    outcomes.extend(
                        self._certified_task_views(candidate, certification)
                    )
            if role in (None, EvaluationRole.TRAIN):
                outcomes.extend(self._probe_task_views(experiment_id, candidate))
        outcomes.sort(
            key=lambda item: (
                item.generation,
                item.candidate_id,
                item.role,
                item.source_kind,
                item.probe_index or 0,
                item.task_id,
            )
        )
        return tuple(outcomes)

    def events(self, experiment_id: str) -> tuple[TimelineEvent, ...]:
        self._checkpoint(experiment_id)
        state_events = tuple(
            TimelineEvent(
                event_id=f"state-{event.sequence}",
                kind="state",
                occurred_at=event.occurred_at,
                generation=event.generation,
                candidate_id=event.candidate_id,
                from_state=event.from_state.value if event.from_state else None,
                to_state=event.to_state.value,
                stage_id=None,
                event_type=None,
                role=None,
                observed_fact=None,
                failure_category=None,
                elapsed_ms=None,
                evidence_refs=(),
                lesson_ids=(),
            )
            for event in self.store.list_events(experiment_id)
        )
        train_traces = tuple(
            TimelineEvent(
                event_id=event.event_id,
                kind="trace",
                occurred_at=None,
                generation=self.store.get_candidate(event.candidate_id).version.generation,
                candidate_id=event.candidate_id,
                from_state=None,
                to_state=None,
                stage_id=event.stage_id,
                event_type=event.event_type,
                role=event.role.value if event.role else None,
                observed_fact=event.observed_fact,
                failure_category=(
                    event.failure_category.value if event.failure_category else None
                ),
                elapsed_ms=event.elapsed_ms,
                evidence_refs=event.evidence_refs,
                lesson_ids=event.lesson_ids,
            )
            for event in self.store.list_trace_events(experiment_id)
            if event.role is EvaluationRole.TRAIN and event.candidate_id is not None
        )
        return tuple(
            sorted(
                (*state_events, *train_traces),
                key=lambda item: (item.generation, item.occurred_at or "", item.event_id),
            )
        )

    def compare(self, request: ComparisonRequest) -> ComparisonResponse:
        if len(set(request.run_ids)) != len(request.run_ids):
            raise DashboardError(
                "INVALID_ARGUMENT",
                "run_ids must not contain duplicates",
                status_code=422,
            )
        checkpoints = tuple(self._checkpoint(run_id) for run_id in request.run_ids)
        modes = {item.config.evaluation.mode.value for item in checkpoints}
        if len(modes) != 1:
            raise DashboardError(
                "MIXED_MODES",
                "DEMO and REAL runs cannot be compared together",
                details={"modes": sorted(modes)},
            )
        contracts = tuple(
            build_frozen_evaluation_contract(
                item.config,
                evaluation_identity=item.evaluation_identity,
            )
            for item in checkpoints
        )
        computed_keys = tuple(
            item.comparability_key
            if (
                item.config.evaluation.baseline_protocol.uses_shared_public_context
                and item.evaluation_identity is None
            )
            else score_comparability_key(contract)
            for item, contract in zip(checkpoints, contracts, strict=True)
        )
        if any(
            key != checkpoint.comparability_key
            for key, checkpoint in zip(computed_keys, checkpoints, strict=True)
        ):
            raise StoreIntegrityError("persisted score comparability key does not match its config")
        if len(set(computed_keys)) != 1:
            differing = self._evaluation_differences(contracts[0], contracts[1:])
            raise DashboardError(
                "INCOMPARABLE_CONTRACT",
                "runs have different frozen Gate scoring contracts",
                details={"differing_fields": differing},
            )

        unfinished = tuple(
            item.experiment_id
            for item in checkpoints
            if item.state is not EvolutionState.COMPLETED
        )
        if unfinished:
            raise DashboardError(
                "INVALID_COMPARISON_STATE",
                "comparison requires completed runs",
                details={"unfinished_run_ids": unfinished},
            )

        fingerprints = tuple(self._search_budget_fingerprint(item.config) for item in checkpoints)
        search_budgets_identical = len(set(fingerprints)) == 1
        if request.require_equal_budget and not search_budgets_identical:
            raise DashboardError(
                "UNEQUAL_SEARCH_BUDGET",
                "search budgets, proposer settings, Train exposure, or seed design differ",
                details={"fingerprints": fingerprints},
            )

        comparison_runs = tuple(
            self._comparison_run(checkpoint, fingerprint)
            for checkpoint, fingerprint in zip(checkpoints, fingerprints, strict=True)
        )
        return ComparisonResponse(
            score_comparability_key=computed_keys[0],
            gate_scores_comparable=True,
            search_budgets_identical=search_budgets_identical,
            equal_budget_comparison=search_budgets_identical,
            require_equal_budget=request.require_equal_budget,
            differing_evaluation_fields=(),
            runs=comparison_runs,
        )

    def export_document(self, run_id: str) -> dict[str, object]:
        checkpoint = self._checkpoint(run_id)
        return {
            "experiment": self.experiment_detail(run_id).model_dump(mode="json"),
            "run": self.run_summary(run_id).model_dump(mode="json"),
            "generations": [
                item.model_dump(mode="json") for item in self.generations(run_id)
            ],
            "tasks": [
                item.model_dump(mode="json") for item in self.task_outcomes(run_id)
            ],
            "candidates": [
                item.model_dump(mode="json") for item in self.candidates(run_id)
            ],
            "events": [item.model_dump(mode="json") for item in self.events(run_id)],
            "score_comparability_key": checkpoint.comparability_key,
            "run_manifest_hash": checkpoint.manifest_hash,
        }

    def csv_rows(self, run_id: str) -> tuple[dict[str, object], ...]:
        return tuple(item.model_dump(mode="json") for item in self.task_outcomes(run_id))

    def _experiment_list_item(self, checkpoint: ExperimentCheckpoint) -> ExperimentListItem:
        config = checkpoint.config
        return ExperimentListItem(
            experiment_id=checkpoint.experiment_id,
            name=config.name,
            strategy=config.strategy_id.value,
            mode=config.evaluation.mode.value,
            dataset_id=config.dataset.dataset_id,
            dataset_revision=config.dataset.revision,
            model_profile_id=config.evaluation.model.profile_id,
            model_id=config.evaluation.model.model_id,
            status=checkpoint.state.value,
            current_generation=checkpoint.current_generation,
            created_at=checkpoint.created_at,
            updated_at=checkpoint.updated_at,
            latest_gate_score=self._gate_score(
                checkpoint, checkpoint.frontier_candidate_id
            ),
            run_manifest_hash=checkpoint.manifest_hash,
            score_comparability_key=checkpoint.comparability_key,
        )

    def _checkpoint(self, experiment_id: str) -> ExperimentCheckpoint:
        try:
            checkpoint = self.store.get_experiment(experiment_id)
        except KeyError as exc:
            raise DashboardError(
                "NOT_FOUND",
                "experiment was not found",
                status_code=404,
            ) from exc
        if (
            checkpoint.config.evaluation.baseline_protocol.uses_shared_public_context
            and checkpoint.evaluation_identity is None
        ):
            expected_key = checkpoint.comparability_key
        else:
            expected_key = score_comparability_key(
                build_frozen_evaluation_contract(
                    checkpoint.config,
                    evaluation_identity=checkpoint.evaluation_identity,
                )
            )
        if expected_key != checkpoint.comparability_key:
            raise StoreIntegrityError("persisted score comparability key does not match its config")
        return checkpoint

    def _gate_score(
        self,
        checkpoint: ExperimentCheckpoint,
        candidate_id: str | None,
    ) -> ScoreSummary:
        expected_count = sum(
            task.role is EvaluationRole.GATE for task in checkpoint.config.dataset.tasks
        )
        if candidate_id is None:
            return ScoreSummary(
                successes=0,
                task_count=0,
                score=None,
                measurement_status="not_yet_measured",
            )
        certification = self.store.certification_for_candidate(
            checkpoint.experiment_id,
            candidate_id,
            EvaluationRole.GATE,
        )
        if certification is None:
            return ScoreSummary(
                successes=0,
                task_count=0,
                score=None,
                measurement_status="not_yet_measured",
            )
        return self._score(certification, expected_count)

    @staticmethod
    def _score(certification: StoredCertification, expected_count: int) -> ScoreSummary:
        evaluation = certification.evaluation
        if evaluation.role is not EvaluationRole.GATE:
            raise StoreIntegrityError("Gate score response references a non-Gate certification")
        successes = sum(result.outcome is TaskOutcome.PASS for result in evaluation.task_results)
        task_count = len(evaluation.task_results)
        score = successes / task_count if task_count else None
        if task_count != expected_count or score != certification.score:
            raise StoreIntegrityError("certified Gate score does not match its task results")
        return ScoreSummary(
            successes=successes,
            task_count=task_count,
            score=score,
            measurement_status="measured",
        )

    def _usage(self, checkpoint: ExperimentCheckpoint) -> UsageSummary:
        run_usage = summarize_usage(
            self.store.list_attempts(checkpoint.experiment_id),
            checkpoint.config,
            self.store.list_provider_requests(checkpoint.experiment_id),
        )
        input_tokens = _sum_int_optional(
            run_usage.search.input_tokens, run_usage.final_evaluation.input_tokens
        )
        output_tokens = _sum_int_optional(
            run_usage.search.output_tokens, run_usage.final_evaluation.output_tokens
        )
        cost_usd = _sum_float_optional(
            run_usage.search.cost_usd, run_usage.final_evaluation.cost_usd
        )
        reserves = run_usage.search.reserved_tokens + run_usage.final_evaluation.reserved_tokens
        return UsageSummary(
            attempts=run_usage.attempts,
            provider_requests=run_usage.provider_requests,
            wall_seconds=run_usage.wall_seconds,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            reserved_tokens=reserves,
            tokens_accounted_for_budget=run_usage.tokens_used_for_budget,
            search=_usage_bucket(run_usage.search),
            final_evaluation=_usage_bucket(run_usage.final_evaluation),
        )

    @staticmethod
    def _budget(config: ExperimentDefinition) -> BudgetView:
        budgets = config.budgets
        return BudgetView(
            max_generations=budgets.max_generations,
            max_attempts=budgets.max_attempts,
            max_provider_requests=budgets.max_provider_requests,
            max_wall_seconds=budgets.max_wall_seconds,
            max_tokens=budgets.max_tokens,
            unknown_token_policy=budgets.unknown_token_policy.value,
            unknown_token_reserve=budgets.unknown_token_reserve,
        )

    def _candidate_score(self, checkpoint: ExperimentCheckpoint, candidate_id: str) -> ScoreSummary:
        return self._gate_score(checkpoint, candidate_id)

    def _certified_task_views(
        self,
        candidate: CandidateVersion,
        certification: StoredCertification,
    ) -> list[TaskOutcomeView]:
        evaluation = certification.evaluation
        score = (
            sum(result.outcome is TaskOutcome.PASS for result in evaluation.task_results)
            / len(evaluation.task_results)
        )
        if evaluation.role is EvaluationRole.GATE and score != certification.score:
            raise StoreIntegrityError("certified Gate score does not match its task results")
        return [
            TaskOutcomeView(
                candidate_id=candidate.candidate_id,
                generation=candidate.generation,
                role=evaluation.role.value,
                source_kind="certified",
                probe_index=None,
                task_id=result.task_id,
                outcome=result.outcome.value,
                wall_seconds=result.wall_seconds,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cost_usd=result.cost_usd,
                tool_call_count=result.tool_call_count,
                model_response_digest=result.model_response_digest,
                score=score,
            )
            for result in evaluation.task_results
            if result.role in (EvaluationRole.TRAIN, EvaluationRole.GATE)
        ]

    def _probe_task_views(
        self,
        experiment_id: str,
        candidate: CandidateVersion,
    ) -> list[TaskOutcomeView]:
        if candidate.generation < 1:
            return []
        evidence = self.store.ppc_probe_results(experiment_id, candidate.generation)
        views: list[TaskOutcomeView] = []
        for probe in evidence:
            if probe.candidate_id != candidate.candidate_id:
                continue
            for result in probe.task_results:
                if result.role is not EvaluationRole.TRAIN:
                    continue
                views.append(
                    TaskOutcomeView(
                        candidate_id=candidate.candidate_id,
                        generation=candidate.generation,
                        role=EvaluationRole.TRAIN.value,
                        source_kind="probe",
                        probe_index=probe.probe_index,
                        task_id=result.task_id,
                        outcome=result.outcome.value,
                        wall_seconds=result.wall_seconds,
                        input_tokens=result.input_tokens,
                        output_tokens=result.output_tokens,
                        cost_usd=result.cost_usd,
                        tool_call_count=result.tool_call_count,
                        model_response_digest=result.model_response_digest,
                        score=probe.score,
                    )
                )
        return views

    def _comparison_run(
        self,
        checkpoint: ExperimentCheckpoint,
        fingerprint: str,
    ) -> ComparisonRun:
        candidate_id = checkpoint.frontier_candidate_id
        outcomes: dict[str, str] = {}
        if candidate_id is not None:
            certification = self.store.certification_for_candidate(
                checkpoint.experiment_id,
                candidate_id,
                EvaluationRole.GATE,
            )
            if certification is not None:
                outcomes = {
                    result.task_id: result.outcome.value
                    for result in certification.evaluation.task_results
                    if result.role is EvaluationRole.GATE
                }
        return ComparisonRun(
            run_id=checkpoint.experiment_id,
            experiment_id=checkpoint.experiment_id,
            name=checkpoint.config.name,
            strategy=checkpoint.config.strategy_id.value,
            mode=checkpoint.config.evaluation.mode.value,
            status=checkpoint.state.value,
            run_manifest_hash=checkpoint.manifest_hash,
            score_comparability_key=checkpoint.comparability_key,
            gate_score=self._gate_score(checkpoint, candidate_id),
            usage=self._usage(checkpoint),
            budget=self._budget(checkpoint.config),
            search_budget_fingerprint=fingerprint,
            task_outcomes=outcomes,
        )

    @staticmethod
    def _search_budget_fingerprint(config: ExperimentDefinition) -> str:
        train_exposure = [
            {"task_id": task.task_id, "content_digest": task.content_digest}
            for task in config.dataset.tasks
            if task.role is EvaluationRole.TRAIN
        ]
        return canonical_sha256(
            {
                "budget": config.budgets,
                "proposer_profile_id": config.proposer_profile_id,
                "train_exposure": train_exposure,
                "run_seed": config.run_seed,
            }
        )

    @staticmethod
    def _evaluation_differences(
        first: FrozenEvaluationContract,
        rest: Sequence[FrozenEvaluationContract],
    ) -> tuple[str, ...]:
        first_data = first.model_dump(mode="json")
        differences: set[str] = set()
        for item in rest:
            _collect_differences(first_data, item.model_dump(mode="json"), "", differences)
        return tuple(sorted(differences))


def _collect_differences(
    left: object,
    right: object,
    prefix: str,
    differences: set[str],
) -> None:
    if isinstance(left, dict) and isinstance(right, dict):
        for key in sorted(set(left) | set(right)):
            field = f"{prefix}.{key}" if prefix else str(key)
            _collect_differences(left.get(key), right.get(key), field, differences)
        return
    if left != right:
        differences.add(prefix)


def _sum_int_optional(left: int | None, right: int | None) -> int | None:
    if left is None or right is None:
        return None
    return left + right


def _sum_float_optional(left: float | None, right: float | None) -> float | None:
    if left is None or right is None:
        return None
    return left + right


def _usage_bucket(bucket: UsageBucket) -> UsageBucketView:
    return UsageBucketView(
        attempts=bucket.attempts,
        provider_requests=bucket.provider_requests,
        wall_seconds=bucket.wall_seconds,
        input_tokens=bucket.input_tokens,
        output_tokens=bucket.output_tokens,
        cost_usd=bucket.cost_usd,
        reserved_tokens=bucket.reserved_tokens,
    )
