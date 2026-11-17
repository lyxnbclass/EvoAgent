from __future__ import annotations

import unittest

from evoagent.core.mutation import candidate_diff_summary, validate_candidate_changes


class CandidateDiffSummaryTests(unittest.TestCase):
    def test_exact_fingerprint_is_stable_and_sensitive_to_content_bytes(self) -> None:
        parent = {"target/prompts/agent.md": "alpha\nbeta\n"}
        candidate = {"target/prompts/agent.md": "alpha\ngamma\n"}

        first = candidate_diff_summary(parent, candidate)
        reordered = candidate_diff_summary(dict(reversed(tuple(parent.items()))), candidate)
        unicode_variant = candidate_diff_summary(
            parent,
            {"target/prompts/agent.md": "alpha\ngammá\n"},
        )

        self.assertEqual(first.fingerprint, reordered.fingerprint)
        self.assertNotEqual(first.fingerprint, unicode_variant.fingerprint)
        self.assertEqual(first.changed_paths, ("target/prompts/agent.md",))
        self.assertEqual(first.changed_lines, 2)

    def test_changed_line_count_includes_added_and_removed_lines(self) -> None:
        diff = candidate_diff_summary(
            {"target/prompts/agent.md": "one\n"},
            {
                "target/prompts/agent.md": "one\ntwo\n",
                "target/prompts/extra.md": "three\n",
            },
        )

        self.assertEqual(diff.changed_paths, ("target/prompts/agent.md", "target/prompts/extra.md"))
        self.assertEqual(diff.changed_lines, 2)

    def test_change_validation_returns_exact_sorted_paths(self) -> None:
        changed = validate_candidate_changes(
            {"target/prompts/agent.md": "old\n"},
            {
                "target/prompts/agent.md": "new\n",
                "target/prompts/extra.md": "extra\n",
            },
            ("target/prompts/**",),
        )

        self.assertEqual(changed, ("target/prompts/agent.md", "target/prompts/extra.md"))
