"""Pinned, repository-owned coding tasks and their protected score material."""

from __future__ import annotations

from dataclasses import dataclass

from evoagent.core.contracts import (
    BaselineProtocol,
    DatasetFixture,
    EvaluationRole,
    FixtureOutcome,
    PublicTaskContext,
    PublicTaskExample,
    TaskFixture,
)
from evoagent.core.hashing import canonical_sha256

CODING_SCORER_VERSION = "evoagent-coding-benchmark-v1"


@dataclass(frozen=True)
class CodingCase:
    """One scorer input and expected behavior; never included in a provider prompt."""

    value: str
    expected: str | None
    expected_exception: str | None = None


@dataclass(frozen=True)
class CodingTaskSpec:
    """A public task statement plus role-specific trusted execution material."""

    task_id: str
    logical_task_id: str
    role: EvaluationRole
    statement: str
    public_examples: tuple[tuple[str, str], ...]
    function_name: str
    baseline_source: str
    cases: tuple[CodingCase, ...]


@dataclass(frozen=True)
class CodingPublicContext:
    """Only the versioned public task material that may enter a model request."""

    version: str
    logical_task_id: str
    statement: str
    public_examples: tuple[tuple[str, str], ...]
    function_name: str
    function_signature: str


_STATEMENT = (
    "Implement parse_date(value: str) -> str. Accept only an exact, zero-padded "
    "YYYY-MM-DD calendar date and return the same canonical date string. Raise "
    "ValueError for non-strings, surrounding whitespace, other formats, and "
    "impossible calendar dates. Use only the Python standard library."
)

_BASELINE_SOURCE = """from datetime import date

def parse_date(value: str) -> str:
    return date.fromisoformat(value).isoformat()
"""

_PUBLIC_EXAMPLES = (("2024-02-29", "2024-02-29"), ("2000-01-01", "2000-01-01"))
_SHARED_PUBLIC_CONTEXT_V2 = {
    "date-parse-v1": CodingPublicContext(
        version="coding-public-context-v2",
        logical_task_id="date-parse-v1",
        statement=_STATEMENT,
        public_examples=_PUBLIC_EXAMPLES,
        function_name="parse_date",
        function_signature="def parse_date(value: str) -> str",
    )
}

_TASKS = {
    "date-parse-v1-train": CodingTaskSpec(
        task_id="date-parse-v1-train",
        logical_task_id="date-parse-v1",
        role=EvaluationRole.TRAIN,
        statement=_STATEMENT,
        public_examples=_PUBLIC_EXAMPLES,
        function_name="parse_date",
        baseline_source=_BASELINE_SOURCE,
        cases=(
            CodingCase("2024-02-29", "2024-02-29"),
            CodingCase("2000-01-01", "2000-01-01"),
        ),
    ),
    "date-parse-v1-gate": CodingTaskSpec(
        task_id="date-parse-v1-gate",
        logical_task_id="date-parse-v1",
        role=EvaluationRole.GATE,
        statement=_STATEMENT,
        public_examples=(),
        function_name="parse_date",
        baseline_source=_BASELINE_SOURCE,
        cases=(
            CodingCase("1900-02-29", None, expected_exception="ValueError"),
            CodingCase("2100-02-29", None, expected_exception="ValueError"),
            CodingCase("20240101", None, expected_exception="ValueError"),
            CodingCase("2024-2-09", None, expected_exception="ValueError"),
            CodingCase(" 2024-01-01", None, expected_exception="ValueError"),
        ),
    ),
}


def coding_task(task_id: str) -> CodingTaskSpec:
    try:
        return _TASKS[task_id]
    except KeyError as exc:
        raise ValueError("unknown pinned coding task") from exc


def coding_task_digest(task: CodingTaskSpec) -> str:
    """Hash the complete trusted task definition used by the scorer."""
    return canonical_sha256(
        {
            "logical_task_id": task.logical_task_id,
            "task_id": task.task_id,
            "role": task.role.value,
            "statement": task.statement,
            "public_examples": task.public_examples,
            "function_name": task.function_name,
            "baseline_source": task.baseline_source,
            "cases": [
                {
                    "value": case.value,
                    "expected": case.expected,
                    "expected_exception": case.expected_exception,
                }
                for case in task.cases
            ],
        }
    )


def coding_public_context(task: CodingTaskSpec, protocol: BaselineProtocol) -> CodingPublicContext:
    """Return the exact public context permitted by the selected baseline protocol.

    The v1 path intentionally preserves historical role-specific examples. V2 reads
    public material from a logical-task registry shared by Train and Gate; scorer
    cases and expected outcomes are never part of this value.
    """
    if protocol.uses_shared_public_context:
        try:
            return _SHARED_PUBLIC_CONTEXT_V2[task.logical_task_id]
        except KeyError as exc:
            raise ValueError("logical task has no frozen shared public context") from exc
    return CodingPublicContext(
        version="coding-public-context-v1-role-scoped",
        logical_task_id=task.logical_task_id,
        statement=task.statement,
        public_examples=task.public_examples,
        function_name=task.function_name,
        function_signature=f"def {task.function_name}(value: str) -> str",
    )


def frozen_public_task_contexts(
    task_ids: tuple[str, ...],
    protocol: BaselineProtocol,
) -> tuple[PublicTaskContext, ...]:
    """Return unique, sorted, recoverable public contexts for the selected tasks."""
    contexts = {
        task.logical_task_id: coding_public_context(task, protocol)
        for task in (coding_task(task_id) for task_id in task_ids)
    }
    return tuple(
        PublicTaskContext(
            context_version=context.version,
            logical_task_id=context.logical_task_id,
            statement=context.statement,
            examples=tuple(
                PublicTaskExample(input=value, output=expected)
                for value, expected in context.public_examples
            ),
            function_name=context.function_name,
            function_signature=context.function_signature,
        )
        for context in sorted(contexts.values(), key=lambda item: item.logical_task_id)
    )


def coding_public_context_digest(task: CodingTaskSpec, protocol: BaselineProtocol) -> str:
    """Hash only the public prompt material and its explicit context version."""
    context = coding_public_context(task, protocol)
    return canonical_sha256(
        {
            "version": context.version,
            "logical_task_id": context.logical_task_id,
            "statement": context.statement,
            "public_examples": context.public_examples,
            "function_name": context.function_name,
        }
    )


def coding_benchmark_dataset() -> DatasetFixture:
    """Return the frozen task identities; scorer inputs remain in this module."""
    fixtures = []
    for task in _TASKS.values():
        fixtures.append(
            TaskFixture(
                task_id=task.task_id,
                role=task.role,
                input_digest=coding_task_digest(task),
                expected_fixture_outcome=(
                    FixtureOutcome.PASS
                    if task.role is EvaluationRole.TRAIN
                    else FixtureOutcome.FAIL
                ),
            )
        )
    return DatasetFixture(
        dataset_id="evoagent-coding-mini-v1",
        revision="date-parse-v1",
        tasks=tuple(fixtures),
    )
