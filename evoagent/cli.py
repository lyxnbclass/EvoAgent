"""Command-line interface for persisted deterministic DEMO experiments."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from evoagent.core.config import ConfigLoadError, load_config
from evoagent.core.contracts import EvaluationMode, EvaluationRole
from evoagent.core.engine import EvolutionEngine, EvolutionEngineError
from evoagent.runtime.sandbox import DockerSandbox, SandboxError
from evoagent.storage.sqlite_store import SQLiteStore, StoreIntegrityError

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
    with SQLiteStore(args.db) as store:
        engine = EvolutionEngine(store)
        experiment_id = engine.create_experiment(config)
        print(f"Experiment: {experiment_id}")
        checkpoint = engine.run(experiment_id)
        _print_summary(store, checkpoint.experiment_id)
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
    print(f"Mode: {EvaluationMode.DEMO.value} (deterministic fixture evaluation)")
    print(f"Experiment: {checkpoint.experiment_id} ({checkpoint.config.name})")
    print(f"State: {checkpoint.state.value}")
    print(f"Run manifest hash: {checkpoint.manifest_hash}")
    print(f"Score comparability key: {checkpoint.comparability_key}")
    print(f"Attempts: {len(attempts)}; certified evaluations: {len(certifications)}")
    print("Candidates:")
    for record in candidates:
        version = record.version
        score = "N/A" if version.score is None else f"{version.score:.3f}"
        print(
            f"  generation={version.generation} id={version.candidate_id} "
            f"status={version.status.value} gate_score={score}"
        )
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
    if checkpoint.last_error:
        print(f"Failure: {checkpoint.last_error}")
    print("State events:")
    for event in store.list_events(experiment_id):
        print(
            f"  {event.sequence} [{event.trace_id}]: "
            f"{event.from_state.value if event.from_state else '-'}"
            f" -> {event.to_state.value} (generation {event.generation})"
        )


if __name__ == "__main__":
    raise SystemExit(main())
