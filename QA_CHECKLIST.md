# EvoAgent — v1 Verification and Release Acceptance v1.0

**All outcomes are acceptance targets, not claims that checks have already run.** Record actual commands and evidence in `docs/STATUS.md`.

## Contract invariants (M0+)
- [ ] Two configs differing **only** by strategy (`hill_climb` vs `ppc`) have **different `run_manifest_hash`** and **identical `score_comparability_key`** with the same frozen evaluator properties.
- [ ] Changing dataset revision/digest, evaluator/scorer, target model/settings, evaluation seed/protocol, execution runtime or task-level evaluation limits changes `score_comparability_key`.
- [ ] Candidate identity, generation number, run ID, timestamps and optimizer strategy/budgets do not contaminate `score_comparability_key`.
- [ ] Invalid strategy, target, role, budget, missing dataset and duplicate task identifiers reject clearly.

## Engine / persistence (M1–M4)
- [ ] DEMO Hill Climb: initial baseline + accepted child + rejected child are stored and inspectable.
- [ ] Repeated evaluation attempts under the same logical key create **at most one** certified result; crash/restart reconciles unfinished state without falsely claiming completion.
- [ ] Disallowed prompt/skill paths and attempted evaluator/hidden data edits reject *before* scoring; symlink traversal fails closed.
- [ ] Train is allowed for feedback; gate-only results govern admission; sealed is used only after final freeze, not in iteration, optimizer prompts or lessons.
- [ ] PPC performs k>=2 inner train probes, compares behavioral evidence and composes a candidate; subsequent outer iteration reads a persisted cited train-derived lesson.
- [ ] Filters/caps actually reject duplicate, oversized and out-of-budget candidates; unavailable token usage never becomes zero.
- [ ] Comparisons exclude score-incompatible contracts, mixed DEMO/REAL and invalid statuses; unequal search budgets are never marked fair equal-budget.

## Restricted execution (M2+, M6)
- [ ] Before sandbox verification, only in-process deterministic **safe fixtures** run; no execution of untrusted generated commands on host.
- [ ] Sandbox test validates non-root/no-network/no-host-Docker-socket/no-privileged mode, bounded CPU/memory/PIDs/time and limited read-only mounts.
- [ ] No provider credentials, hidden answer, evaluator source or secret environment leak into untrusted runtime/logs/API/artifacts.
- [ ] If sandbox unavailable, live coding tasks refuse to start; timeout/cancel/cleanup leave no untrusted long-lived process.

## Full working web console (M5a–M5b)
- [ ] Start API + dedicated Worker + React UI from documented clean checkout commands.
- [ ] Open `/experiments/new`, create and start HC DEMO with chosen dataset/model/budgets; observe `queued` → `running` → terminal status from actual persisted Worker.
- [ ] Create PPC DEMO with same frozen evaluator; compare strategies in bar/line/cost/per-task charts using **only** API/DB data, with DEMO visibly labeled.
- [ ] View candidate lineage, parent/child accepted/rejected decisions, diffs, trace-derived diagnoses, PPC inner probe and cross-task lesson evidence.
- [ ] Double click Start does not create duplicate jobs; cancel/resume works; restart API/worker preserves history and never fabricates final success.
- [ ] API comparison rejects different task digest, model or evaluator with precise differing keys; unequal search budget warning or rejection according to request.
- [ ] JSON/CSV exports match UI and stored metrics, escape CSV formula cells, redact protected content, and display unavailable metrics as N/A.
- [ ] Keyboard access/loading/empty/error states are usable; frontend does not execute raw HTML from logs.

## Real-mode v1 release (M6–M7)
- [ ] User opt-in + model credentials outside repository, no surprise paid API calls.
- [ ] At least one small legally usable, pinned coding-task suite and safe constrained runner produce raw per-task results and a reproducibility manifest.
- [ ] Evaluation is run against an exact data/task-scoring/runtime contract; report total optimizer spend vs final evaluation spend separately.
- [ ] HC/PPC/PPC+filter comparisons are labeled honestly; if repeated samples not feasible, report single-run uncertainty and do not invent significance.
- [ ] Test commands and actual outputs are included in `docs/STATUS.md`. Screenshots are captured from the working browser, not synthetic dashboard mockups.

## Example commands (once code is implemented)
```bash
python -m pytest -q
python -m ruff check .
python -m mypy evoagent
python -m compileall -q evoagent
npm --prefix web run typecheck
npm --prefix web run test
npm --prefix web run build
npm --prefix web run test:e2e
```
These are **target** commands. Codex must update setup scripts/package names to match the actual installation and report unavailable or skipped checks honestly. No external API credential should be needed for the deterministic full-stack browser DEMO.
