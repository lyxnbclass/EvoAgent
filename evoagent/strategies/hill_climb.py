"""A deterministic, single-frontier Hill Climb strategy for local DEMO runs."""

from __future__ import annotations

from typing import Protocol

from evoagent.core.engine_contracts import (
    CandidateFile,
    CandidateProposal,
    FixtureBehavior,
    StrategyContext,
)


class OptimizationStrategy(Protocol):
    """The policy boundary used by the evolution engine."""

    def propose(self, context: StrategyContext) -> tuple[CandidateProposal, ...]: ...


class HillClimbStrategy:
    """Propose a bounded fixture mutation using only train feedback."""

    def propose(self, context: StrategyContext) -> tuple[CandidateProposal, ...]:
        parent_files = {file.path: file.contents for file in context.parent.files}
        if not parent_files:
            raise ValueError("Hill Climb requires a non-empty parent snapshot")

        feedback_note = (
            f"\n\n# M1 train evidence: {context.training_feedback.passed_count}/"
            f"{context.training_feedback.task_count} training fixtures passed."
        )
        proposals: list[CandidateProposal] = []
        for index in range(context.max_candidate_variants):
            behavior = self._behavior_for(context.generation, index)
            path = context.mutable_paths[0]
            existing = parent_files.get(path, "")
            marker = (
                f"\n\n# M1 deterministic fixture mutation: generation "
                f"{context.generation}, variant {index + 1}, behavior {behavior.value}."
            )
            files = dict(parent_files)
            files[path] = existing + feedback_note + marker
            proposals.append(
                CandidateProposal(
                    files=tuple(
                        CandidateFile(path=file_path, contents=contents)
                        for file_path, contents in sorted(files.items())
                    ),
                    fixture_behavior=behavior,
                )
            )
        return tuple(proposals)

    @staticmethod
    def _behavior_for(generation: int, variant_index: int) -> FixtureBehavior:
        if generation == 1 and variant_index == 0:
            return FixtureBehavior.IMPROVE
        return FixtureBehavior.REGRESS
