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
- [ ] Exact model-generated source bytes are atomically stored by SHA-256, verified on read, and proven byte-identical to the bytes scored in Docker; Candidate Git snapshots remain separate.
- [ ] A read-only offline audit locates the saved source by receipt, verifies task and runtime identity, re-scores in the pinned sandbox without Provider calls, and refuses missing or mismatched historical evidence.
- [ ] Evaluation is run against an exact data/task-scoring/runtime contract; report total optimizer spend vs final evaluation spend separately.
- [ ] HC/PPC/PPC+filter comparisons are labeled honestly; if repeated samples not feasible, report single-run uncertainty and do not invent significance.
- [ ] Test commands and actual outputs are included in `docs/STATUS.md`. Screenshots are captured from the working browser, not synthetic dashboard mockups.

### Generation-zero baseline comparability (M6)
- [ ] DEMO/reference baseline stays deterministic and has no Provider request or model-output artifact; a new REAL run refuses `reference-v1` and historical `model-generated-train-once-v1`, and requires `model-generated-shared-context-v2`.
- [ ] The model baseline uses the generation-zero unoptimized prompt and the configured Provider/model/settings/tool protocol; its generated source is immutable, verified on read, and linked to the baseline candidate, Train request/attempt, Train receipt and Gate receipt.
- [ ] For a task with matching Train/Gate logical identity, generate the baseline source once and score that exact source through the common trusted Train/Gate scorer path; Gate evaluation creates no second baseline model request.
- [ ] Candidate outputs are separate Provider requests/artifacts. Proposer input is derived from Train certification only; assert Gate cases, Gate receipts and Gate score are absent from proposer/lesson input.
- [ ] Reject configured task digests that differ from the embedded task definitions before the first provider request or certified score.
- [ ] Reference and model-generated baseline protocols produce distinct `score_comparability_key` values; the three strategies using one protocol and frozen model/scorer/tasks/runtime produce one shared key.
- [ ] With `max_attempts=5`, `max_provider_requests=4`, `max_tokens=10240`, and `max_output_tokens=512`, each strategy is bounded at 5 attempts, 4 requests and 10,240 budgeted tokens; three strategies are bounded at 15 attempts, 12 requests and 30,720 tokens. Report that these are matched resource ceilings, while PPC has two more Train probes than HC and therefore different training exposure.
- [ ] Before each provider call, reject a serialized request-byte reserve plus output limit that exceeds remaining token budget; record the reserve and output cap per request. Treat actual usage above the proxy as a post-call overage and stop before subsequent requests; do not describe the token ceiling as absolute without a verified tokenizer/provider guarantee.
- [ ] If a worker recovers an unfinished attempt with a dispatched provider request, persist `outcome_unknown` and block resume pending manual reconciliation. Do not use or assume provider idempotency keys; keep this separate from logical evaluation receipt idempotency.
- [ ] Exercise missing key, timeout, HTTP 429, invalid response and persistence failure with a mock Provider; failures never trigger an implicit additional Provider request and unknown usage remains null while reserve is reported separately.
- [ ] At new REAL experiment creation, freeze the complete first-party Python source bundle by content digest, persist its reference and manifest with evaluation identity v4/run manifest v5, and bind the bundle identity into comparison key, artifact provenance and receipts.
- [ ] Execute and replay new REAL work only in a clean isolated interpreter loading the verified source ZIP; verify loaded module origins and reject missing, corrupt or wrong-path bundles before recovery, claim, scoring or certification. Never silently fall back to a worktree scorer.
- [ ] Identity v4 packages the first-party `evoagent/**/*.py` dependency closure (including `evaluation/fake.py` and `core/mutation.py`) from actual working-tree bytes. Record Python/dependency/OS/Docker limitations separately; do not describe the source bundle as a complete runtime image.
- [ ] Keep v1/v2/v3 historical identity and receipt semantics unchanged and read-only where unsupported. Do not backfill bundle identities into historical records; reject unsupported old identities before enqueue or state-changing recovery.
- [ ] The immutable run manifest/evidence can recover the shared public task statement, examples and function signature, bound to its digest; it excludes Gate/Sealed cases, expected answers and score feedback. Strategy prompts remain separate candidate artifacts.
- [ ] When the exact pinned Docker image is available, run both the model-generated source scoring case and `audit-score` offline replay in a real restricted container with no Provider/network access.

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
