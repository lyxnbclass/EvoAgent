# Reusable Codex prompt for the NEXT approved milestone

Copy the block below into Codex after M0 has been reviewed. Replace `{MILESTONE}` with exactly the next approved stage from `PLAN.md` (e.g. `M1`, `M2`, `M3`, `M4`, `M5a`, `M5b`, `M6`, `M7`). Never skip a failed prerequisite.

---

Review the actual EvoAgent repository, `AGENTS.md`, `README.md`, `PRD.md`, `TECHNICAL_DESIGN.md`, `PLAN.md`, `API_CONTRACT.md`, `UI_SPEC.md`, `QA_CHECKLIST.md` and `docs/STATUS.md`.

**Implement only the approved milestone `{MILESTONE}` from PLAN.md.** Check that prerequisites are present in source and verified in `docs/STATUS.md`. State before edits: (1) current repo state, (2) exact planned paths, (3) affected data contracts/migrations, (4) tests/safety gates, (5) blockers/decisions. Then implement a minimal vertical slice and tests.

Do not expand the scope to future milestones. Do not add unrelated technologies or duplicate core scoring logic. Use persisted backend evidence, not hardcoded frontend metrics. Enforce separation of evaluator vs optimizer and stable score comparability contracts. No external paid calls or untrusted code execution unless this specific milestone explicitly requires it and safe preconditions are verified; in M6 live mode must be opt-in.

Run appropriate actual checks, including new API/frontend/E2E tests when relevant; report observed results, failed/skipped checks and the exact next manual reproduction steps. Update `docs/STATUS.md` only with what was verified. **Stop after milestone `{MILESTONE}`. Do not commit, push or deploy.**

---

## Optional independent review prompt (after each milestone)

Please perform a read-only code review of the just-completed `{MILESTONE}` against `PLAN.md` and `QA_CHECKLIST.md`. Focus on correctness, evaluation-data leakage, contract mismatch, idempotency, unsafe execution, data integrity, missing edge-case tests and whether the actual behavior matches claimed behavior. Rank findings by severity with file/line evidence, then propose only fixes relevant to `{MILESTONE}`. Do not implement another milestone.
