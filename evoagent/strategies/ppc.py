"""Deterministic Train-only Propose–Probe–Compose strategy for M3 DEMO."""

from __future__ import annotations

from evoagent.core.engine_contracts import (
    CandidateFile,
    CandidateProposal,
    CandidateVersion,
    FixtureBehavior,
    PPCProbeEvidence,
    StrategyContext,
    TrainLesson,
)


class PPCStrategy:
    """Propose bounded variants, compare Train evidence, and compose one harness."""

    def propose(self, context: StrategyContext) -> tuple[CandidateProposal, ...]:
        parent_files = {file.path: file.contents for file in context.parent.files}
        if not parent_files:
            raise ValueError("PPC requires a non-empty parent snapshot")

        lesson = context.train_lessons[-1] if context.train_lessons else None
        behaviors = self._behavior_sequence(context.max_candidate_variants, lesson)
        path = context.mutable_paths[0]
        proposals: list[CandidateProposal] = []
        for index, behavior in enumerate(behaviors, start=1):
            lesson_note = (
                f"; reused train lesson {lesson.lesson_id}"
                if lesson is not None and index == 1
                else ""
            )
            marker = (
                f"\n\n# M3 PPC train probe: generation {context.generation}, "
                f"variant {index}, behavior {behavior.value}{lesson_note}."
            )
            files = dict(parent_files)
            files[path] = files.get(path, "") + marker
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

    def compose(
        self,
        context: StrategyContext,
        evidence: tuple[PPCProbeEvidence, ...],
        probe_candidates: tuple[CandidateVersion, ...],
    ) -> CandidateProposal:
        if len(evidence) < 2 or len(evidence) != len(probe_candidates):
            raise ValueError("PPC composition requires at least two matching train probes")
        candidates = {candidate.candidate_id: candidate for candidate in probe_candidates}
        winner = max(evidence, key=lambda item: (item.score, -item.probe_index))
        chosen = candidates.get(winner.candidate_id)
        if chosen is None:
            raise ValueError("winning PPC probe has no matching candidate snapshot")

        lesson = context.train_lessons[-1] if context.train_lessons else None
        lesson_note = f" using train lesson {lesson.lesson_id}" if lesson else ""
        evidence_marker = (
            f"\n\n# M3 PPC composition: probe {winner.probe_index} selected from "
            f"{len(evidence)} Train-only probes ({winner.score:.3f} pass fraction)"
            f"{lesson_note}."
        )
        files = {file.path: file.contents for file in chosen.files}
        selected_path = context.mutable_paths[0]
        files[selected_path] = files.get(selected_path, "") + evidence_marker
        return CandidateProposal(
            files=tuple(
                CandidateFile(path=file_path, contents=contents)
                for file_path, contents in sorted(files.items())
            ),
            fixture_behavior=winner.behavior,
        )

    @staticmethod
    def _behavior_sequence(
        count: int,
        lesson: TrainLesson | None,
    ) -> tuple[FixtureBehavior, ...]:
        default_order = (
            FixtureBehavior.REGRESS,
            FixtureBehavior.IMPROVE,
            FixtureBehavior.BASELINE,
        )
        if lesson is None:
            return tuple(default_order[index % len(default_order)] for index in range(count))

        recommended = lesson.recommended_behavior
        alternate_order = tuple(
            behavior for behavior in default_order if behavior is not recommended
        )
        lesson_order = (recommended, *alternate_order)
        return tuple(lesson_order[index % len(lesson_order)] for index in range(count))
