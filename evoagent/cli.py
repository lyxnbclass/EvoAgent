"""Command-line interface for persisted deterministic DEMO experiments."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from evoagent.core.budgets import RunUsage, UsageBucket, summarize_usage
from evoagent.core.config import ConfigLoadError, load_config
from evoagent.core.contracts import EvaluationMode, EvaluationRole, ExperimentDefinition, StrategyId
from evoagent.core.engine import EvolutionEngine, EvolutionEngineError
from evoagent.fixtures import demo_experiment
from evoagent.runtime.sandbox import DockerSandbox, SandboxError
from evoagent.storage.sqlite_store import ExperimentCheckpoint, SQLiteStore, StoreIntegrityError

_DEFAULT_DATABASE = Path(".evoagent/evoagent.sqlite3")


def _default_demo_config() -> Path:
    local_config = Path.cwd() / "configs" / "demo.yaml"
    if local_config.exists():
        return local_config
    return Path(__file__).resolve().parents[1] / "configs" / "demo.yaml"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evoagent",
        description="Run and inspect deterministic, local EvoAgent DEMO experiments.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    demo = commands.add_parser("demo", help="create and run the deterministic demo config")
    demo.add_argument("--config", type=Path, default=_default_demo_config())
    demo.add_argument("--db", type=Path, default=_DEFAULT_DATABASE)

    ppc_demo = commands.add_parser(
        "ppc-demo",
        help="run the deterministic M3 Propose–Probe–Compose fixture",
    )
    ppc_demo.add_argument("--db", type=Path, default=_DEFAULT_DATABASE)

    ablation_demo = commands.add_parser(
        "ablation-demo",
        help="run comparable Hill Climb, PPC, and PPC+regularization DEMO configs",
    )
    ablation_demo.add_argument("--db", type=Path, default=_DEFAULT_DATABASE)

    run = commands.add_parser("run", help="create and run an experiment from YAML")
    run.add_argument("--config", type=Path, required=True)
    run.add_argument("--db", type=Path, default=_DEFAULT_DATABASE)

    resume = commands.add_parser("resume", help="resume an interrupted experiment")
    resume.add_argument("--experiment-id", required=True)
    resume.add_argument("--db", type=Path, default=_DEFAULT_DATABASE)

    listing = commands.add_parser("list", help="list persisted experiments")
    listing.add_argument("--db", type=Path, default=_DEFAULT_DATABASE)

    show = commands.add_parser("show", help="show candidates, attempts and certified scores")
    show.add_argument("--experiment-id", required=True)
    show.add_argument("--db", type=Path, default=_DEFAULT_DATABASE)

    sandbox_smoke = commands.add_parser(
        "sandbox-smoke",
        help="verify Docker isolation with one fixed harmless fixture",
    )
    sandbox_smoke.add_argument(
        "--image", required=True, help="an image already present in local Docker"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command in {"demo", "run"}:
            return _create_and_run(args)
        if args.command == "ppc-demo":
            return _create_and_run_config(demo_experiment(StrategyId.PPC), args.db)
        if args.command == "ablation-demo":
            return _run_ablation_demo(args.db)
        if args.command == "resume":
            return _resume(args)
        if args.command == "list":
            return _list_experiments(args.db)
        if args.command == "show":
            return _show_experiment(args.db, args.experiment_id)
        if args.command == "sandbox-smoke":
            return _sandbox_smoke(args.image)
    except (
        ConfigLoadError,
        EvolutionEngineError,
        KeyError,
        sqlite3.Error,
        StoreIntegrityError,
        SandboxError,
        ValueError,
        ValidationError,
        OSError,
    ) as exc:
        print(f"evoagent: {exc}", file=sys.stderr)
        return 2
    return 2


def _create_and_run(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    return _create_and_run_config(config, args.db)


def _create_and_run_config(config: ExperimentDefinition, database: Path) -> int:
    with SQLiteStore(database) as store:
        engine = EvolutionEngine(store)
        # The CLI constructs only validated DEMO experiment definitions.
        experiment_id = engine.create_experiment(config)
        print(f"Experiment: {experiment_id}")
        checkpoint = engine.run(experiment_id)
        _print_summary(store, checkpoint.experiment_id)
    return 0


def _run_ablation_demo(database: Path) -> int:
    configurations = (
        demo_experiment(StrategyId.HILL_CLIMB),
        demo_experiment(StrategyId.PPC),
        demo_experiment(StrategyId.PPC, regularization_enabled=True),
    )
    with SQLiteStore(database) as store:
        checkpoints = []
        for config in configurations:
            engine = EvolutionEngine(store)
            experiment_id = engine.create_experiment(config)
            checkpoints.append(engine.run(experiment_id))
            _print_summary(store, experiment_id)
        comparison_keys = {item.comparability_key for item in checkpoints}
        manifest_hashes = {item.manifest_hash for item in checkpoints}
        if len(comparison_keys) != 1 or len(manifest_hashes) != len(checkpoints):
            raise StoreIntegrityError("ablation DEMO configs must share only the frozen score key")
        _print_comparison_report(configurations, checkpoints)
        print("DEMO usage is not a real performance claim.")
    return 0


def _resume(args: argparse.Namespace) -> int:
    with SQLiteStore(args.db) as store:
        checkpoint = EvolutionEngine(store).run(args.experiment_id)
        _print_summary(store, checkpoint.experiment_id)
    return 0


def _list_experiments(database: Path) -> int:
    with SQLiteStore(database) as store:
        experiments = store.list_experiments()
        if not experiments:
            print("No experiments.")
            return 0
        for checkpoint in experiments:
            print(
                f"{checkpoint.experiment_id}\t{checkpoint.config.evaluation.mode.value}"
                f"\t{checkpoint.state.value}\t{checkpoint.config.name}"
            )
    return 0


def _show_experiment(database: Path, experiment_id: str) -> int:
    with SQLiteStore(database) as store:
        _print_summary(store, experiment_id)
    return 0


def _sandbox_smoke(image: str) -> int:
    report = DockerSandbox(image).smoke()
    print(json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True))
    return 0


def _print_summary(store: SQLiteStore, experiment_id: str) -> None:
    checkpoint = store.get_experiment(experiment_id)
    candidates = store.list_candidates(experiment_id)
    attempts = store.list_attempts(experiment_id)
    certifications = store.list_certifications(experiment_id)
    usage = summarize_usage(attempts, checkpoint.config)
    print(f"Mode: {EvaluationMode.DEMO.value} (deterministic fixture evaluation)")
    print(f"Experiment: {checkpoint.experiment_id} ({checkpoint.config.name})")
    print(f"State: {checkpoint.state.value}")
    print(f"Run manifest hash: {checkpoint.manifest_hash}")
    print(f"Score comparability key: {checkpoint.comparability_key}")
    limits = checkpoint.config.budgets
    print(
        "Budget limits: "
        f"max_tokens={limits.max_tokens}; "
        f"max_wall_seconds={limits.max_wall_seconds}; "
        f"max_attempts={limits.max_attempts}; "
        f"max_generations={limits.max_generations}; "
        f"unknown_token_policy={limits.unknown_token_policy.value}; "
        f"unknown_token_reserve={limits.unknown_token_reserve} per missing field"
    )
    print(f"Attempts: {len(attempts)}; certified evaluations: {len(certifications)}")
    print("Candidates:")
    for record in candidates:
        version = record.version
        score = "N/A" if version.score is None else f"{version.score:.3f}"
        print(
            f"  generation={version.generation} id={version.candidate_id} "
            f"status={version.status.value} gate_score={score}"
        )
        if record.decision_reason:
            print(f"    decision_reason: {record.decision_reason}")
        # The CLI reads trusted persisted results for the user; strategies only receive
        # train-role data through StrategyContext.
        candidate_certification = store.certification_for_candidate(
            experiment_id,
            version.candidate_id,
            EvaluationRole.GATE,
        )
        if candidate_certification is not None:
            outcomes = ", ".join(
                f"{result.task_id}={result.outcome.value}"
                for result in candidate_certification.evaluation.task_results
            )
            print(f"    gate: {outcomes}")
    probes = tuple(
        evidence
        for generation in range(1, checkpoint.current_generation + 1)
        for evidence in store.ppc_probe_results(experiment_id, generation)
    )
    if probes:
        print(f"PPC Train probes: {len(probes)}")
        for evidence in probes:
            print(
                f"  generation={store.get_candidate(evidence.candidate_id).version.generation} "
                f"probe={evidence.probe_index} behavior={evidence.behavior.value} "
                f"train_pass_rate={evidence.score:.3f} "
                f"elapsed_ms={'N/A' if evidence.elapsed_ms is None else evidence.elapsed_ms} "
                f"tokens=N/A cost=N/A"
            )
        lessons = store.list_train_lessons(experiment_id)
        reused = sum(
            event.event_type == "probe_proposed" and bool(event.lesson_ids)
            for event in store.list_trace_events(experiment_id)
        )
        print(
            f"Train lessons: {len(lessons)}; later-generation probe proposals "
            f"using lessons: {reused}"
        )
        for lesson in lessons:
            print(
                f"  {lesson.lesson_id}: behavior={lesson.recommended_behavior.value}; "
                f"generation={lesson.source_generation}; evidence={len(lesson.evidence_trace_ids)} "
                f"train trace events"
            )
        print("Structured Train trace:")
        for event in store.list_trace_events(experiment_id):
            usage_text = (
                f"input_tokens={event.input_tokens if event.input_tokens is not None else 'N/A'} "
                f"output_tokens="
                f"{event.output_tokens if event.output_tokens is not None else 'N/A'} "
                f"cost_usd={event.cost_usd if event.cost_usd is not None else 'N/A'}"
            )
            print(
                f"  {event.event_id}: stage={event.stage_id} provenance={event.provenance.value} "
                f"role={event.role.value if event.role else 'N/A'} "
                f"elapsed_ms={event.elapsed_ms if event.elapsed_ms is not None else 'N/A'} "
                f"{usage_text}"
            )
    if checkpoint.last_error:
        print(f"Failure: {checkpoint.last_error}")
    _print_usage(
        usage,
        checkpoint.config.budgets.max_tokens,
        checkpoint.config.budgets.max_wall_seconds,
    )
    print("State events:")
    for state_event in store.list_events(experiment_id):
        print(
            f"  {state_event.sequence} [{state_event.trace_id}]: "
            f"{state_event.from_state.value if state_event.from_state else '-'}"
            f" -> {state_event.to_state.value} (generation {state_event.generation})"
        )


def _print_comparison_report(
    configurations: tuple[ExperimentDefinition, ...],
    checkpoints: list[ExperimentCheckpoint],
) -> None:
    comparison_keys = {item.comparability_key for item in checkpoints}
    search_budgets = {
        (
            config.budgets.max_tokens,
            config.budgets.max_wall_seconds,
            config.budgets.max_attempts,
            config.budgets.max_generations,
            config.budgets.unknown_token_policy,
            config.budgets.unknown_token_reserve,
        )
        for config in configurations
    }
    print(
        "Gate scores comparable under the frozen evaluation contract: "
        f"{'yes' if len(comparison_keys) == 1 else 'no'}"
    )
    print(f"Search budgets identical: {'yes' if len(search_budgets) == 1 else 'no'}")
    for index, (config, checkpoint) in enumerate(
        zip(configurations, checkpoints, strict=True),
        start=1,
    ):
        limits = config.budgets
        print(
            f"  run {index} ({config.strategy_id.value}, {checkpoint.experiment_id}): "
            f"max_tokens={limits.max_tokens}; "
            f"max_wall_seconds={limits.max_wall_seconds}; "
            f"max_attempts={limits.max_attempts}; "
            f"max_generations={limits.max_generations}; "
            f"unknown_token_policy={limits.unknown_token_policy.value}; "
            f"unknown_token_reserve={limits.unknown_token_reserve}"
        )
    if comparison_keys:
        print(f"score_comparability_key: {next(iter(comparison_keys))}")


def _print_usage(usage: RunUsage, max_tokens: int, max_wall_seconds: int) -> None:
    print(
        f"Budget usage: attempts={usage.attempts}; "
        f"tokens={usage.tokens_used_for_budget}/{max_tokens}; "
        f"unknown_token_fields={usage.unknown_token_fields}; "
        f"wall_seconds={_format_number(usage.wall_seconds)}/{max_wall_seconds}"
    )
    _print_usage_bucket("search (Train)", usage.search)
    _print_usage_bucket("final evaluation (Gate)", usage.final_evaluation)


def _print_usage_bucket(label: str, bucket: UsageBucket) -> None:
    print(
        f"  {label}: attempts={bucket.attempts}; "
        f"wall_seconds={_format_number(bucket.wall_seconds)}; "
        f"input_tokens={_format_integer(bucket.input_tokens)}; "
        f"output_tokens={_format_integer(bucket.output_tokens)}; "
        f"reserved_tokens={bucket.reserved_tokens}; cost_usd={_format_number(bucket.cost_usd)}"
    )


def _format_number(value: int | float | None) -> str:
    return "N/A" if value is None else f"{value:.3f}"


def _format_integer(value: int | None) -> str:
    return "N/A" if value is None else str(value)


if __name__ == "__main__":
    raise SystemExit(main())
