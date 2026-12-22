# EvoAgent — v1 Verification and Release Acceptance v1.0

**Checked `[x]` items reflect actual persisted verification evidence recorded in `docs/STATUS.md` (updated 2026-12-22 for M7 v1 release validation).** Known environment and experimental limitations are disclosed inline rather than omitted.

## Contract invariants (M0+)
- [x] Two configs differing **only** by strategy (`hill_climb` vs `ppc`) have **different `run_manifest_hash`** and **identical `score_comparability_key`** with the same frozen evaluator properties.
- [x] Changing dataset revision/digest, evaluator/scorer, target model/settings, evaluation seed/protocol, execution runtime or task-level evaluation limits changes `score_comparability_key`.
- [x] Candidate identity, generation number, run ID, timestamps and optimizer strategy/budgets do not contaminate `score_comparability_key`.
- [x] Invalid strategy, target, role, budget, missing dataset and duplicate task identifiers reject clearly.

## Engine / persistence (M1–M4)
- [x] DEMO Hill Climb: initial baseline + accepted child + rejected child are stored and inspectable.
- [x] Repeated evaluation attempts under the same logical key create **at most one** certified result; crash/restart reconciles unfinished state without falsely claiming completion.
- [x] Disallowed prompt/skill paths and attempted evaluator/hidden data edits reject *before* scoring; symlink traversal fails closed. *(Deterministic symlink/reparse-point fail-closed tests and elevated real junction test pass; real OS symlink creation skips on non-elevated Windows with `WinError 1314`, 2 skips in pytest.)*
- [x] Train is allowed for feedback; gate-only results govern admission; sealed is used only after final freeze, not in iteration, optimizer prompts or lessons.
- [x] PPC performs k>=2 inner train probes, compares behavioral evidence and composes a candidate; subsequent outer iteration reads a persisted cited train-derived lesson.
- [x] Filters/caps actually reject duplicate, oversized and out-of-budget candidates; unavailable token usage never becomes zero.
- [x] Comparisons exclude score-incompatible contracts, mixed DEMO/REAL and invalid statuses; unequal search budgets are never marked fair equal-budget.

## Restricted execution (M2+, M6)
- [x] Before sandbox verification, only in-process deterministic **safe fixtures** run; no execution of untrusted generated commands on host.
- [x] Sandbox test validates non-root/no-network/no-host-Docker-socket/no-privileged mode, bounded CPU/memory/PIDs/time and limited read-only mounts.
- [x] No provider credentials, hidden answer, evaluator source or secret environment leak into untrusted runtime/logs/API/artifacts.
- [x] If sandbox unavailable, live coding tasks refuse to start; timeout/cancel/cleanup leave no untrusted long-lived process.

## Full working web console (M5a–M5b)
- [x] Start API + dedicated Worker + React UI from documented clean checkout commands.
- [x] Open `/experiments/new`, create and start HC DEMO with chosen dataset/model/budgets; observe `queued` → `running` → terminal status from actual persisted Worker.
- [x] Create PPC DEMO with same frozen evaluator; compare strategies in bar/line/cost/per-task charts using **only** API/DB data, with DEMO visibly labeled.
- [x] View candidate lineage, parent/child accepted/rejected decisions, diffs, trace-derived diagnoses, PPC inner probe and cross-task lesson evidence.
- [x] Double click Start does not create duplicate jobs; cancel/resume works; restart API/worker preserves history and never fabricates final success.
- [x] API comparison rejects different task digest, model or evaluator with precise differing keys; unequal search budget warning or rejection according to request.
- [x] JSON/CSV exports match UI and stored metrics, escape CSV formula cells, redact protected content, and display unavailable metrics as N/A.
- [x] Keyboard access/loading/empty/error states are usable; frontend does not execute raw HTML from logs. *(Semantic controls, loading/empty/error states, and zero `dangerouslySetInnerHTML`/`innerHTML` sinks verified in Vitest/E2E; no separate automated Tab-order audit script.)*

## Real-mode v1 release (M6–M7)
- [x] User opt-in + model credentials outside repository, no surprise paid API calls.
- [x] At least one small legally usable, pinned coding-task suite and safe constrained runner produce raw per-task results and a reproducibility manifest.
- [x] Exact model-generated source bytes are atomically stored by SHA-256, verified on read, and proven byte-identical to the bytes scored in Docker; Candidate Git snapshots remain separate.
- [x] A read-only offline audit locates the saved source by receipt, verifies task and runtime identity, re-scores in the pinned sandbox without Provider calls, and refuses missing or mismatched historical evidence.
- [x] Evaluation is run against an exact data/task-scoring/runtime contract; report total optimizer spend vs final evaluation spend separately. *(Train search vs Gate final spend separated in summary/ledger; `cost_usd` remains `null`/`N/A` because no vendor billing API is integrated.)*
- [x] HC/PPC/PPC+filter comparisons are labeled honestly; if repeated samples not feasible, report single-run uncertainty and do not invent significance. *(M6 Phase B v7 single-seed `date-parse-v1` 1.0/1.0 ceiling effect disclosed; `ppc+reg` labeled as configurable ablation; no performance gain or significance claimed.)*
- [x] Test commands and actual outputs are included in `docs/STATUS.md`. Screenshots are captured from the working browser, not synthetic dashboard mockups. *(Verified Edge Chromium screenshots `comparison.png` & `incompatible-compare-zh.png` captured from live DEMO E2E console outside `.evoagent/`; sealed M6 REAL SQLite DBs remain untouched and were not opened in the browser.)*

### Generation-zero baseline comparability (M6)
- [x] DEMO/reference baseline stays deterministic and has no Provider request or model-output artifact; a new REAL run refuses `reference-v1` and historical `model-generated-train-once-v1`, and requires `model-generated-shared-context-v2`.
- [x] The model baseline uses the generation-zero unoptimized prompt and the configured Provider/model/settings/tool protocol; its generated source is immutable, verified on read, and linked to the baseline candidate, Train request/attempt, Train receipt and Gate receipt.
- [x] For a task with matching Train/Gate logical identity, generate the baseline source once and score that exact source through the common trusted Train/Gate scorer path; Gate evaluation creates no second baseline model request.
- [x] Candidate outputs are separate Provider requests/artifacts. Proposer input is derived from Train certification only; assert Gate cases, Gate receipts and Gate score are absent from proposer/lesson input.
- [x] Reject configured task digests that differ from the embedded task definitions before the first provider request or certified score.
- [x] Reference and model-generated baseline protocols produce distinct `score_comparability_key` values; the three strategies using one protocol and frozen model/scorer/tasks/runtime produce one shared key.
- [x] With `max_attempts=5`, `max_provider_requests=4`, `max_tokens=10240`, and `max_output_tokens=512`, each strategy is bounded at 5 attempts, 4 requests and 10,240 budgeted tokens; three strategies are bounded at 15 attempts, 12 requests and 30,720 tokens. Report that these are matched resource ceilings, while PPC has two more Train probes than HC and therefore different training exposure. *(M6 Phase B v7 consumed 12/12 requests, 15/15 attempts, 8,155/30,720 tokens; training exposure difference disclosed in `docs/STATUS.md`.)*
- [x] Before each provider call, reject a serialized request-byte reserve plus output limit that exceeds remaining token budget; record the reserve and output cap per request. Treat actual usage above the proxy as a post-call overage and stop before subsequent requests; do not describe the token ceiling as absolute without a verified tokenizer/provider guarantee.
- [x] If a worker recovers an unfinished attempt with a dispatched provider request, persist `outcome_unknown` and block resume pending manual reconciliation. Do not use or assume provider idempotency keys; keep this separate from logical evaluation receipt idempotency.
- [x] Exercise missing key, timeout, HTTP 429, invalid response and persistence failure with a mock Provider; failures never trigger an implicit additional Provider request and unknown usage remains null while reserve is reported separately.
- [x] At new REAL experiment creation, freeze the complete first-party Python source bundle by content digest, persist its reference and manifest with evaluation identity v4/run manifest v5, and bind the bundle identity into comparison key, artifact provenance and receipts.
- [x] Execute and replay new REAL work only in a clean isolated interpreter loading the verified source ZIP; verify loaded module origins and reject missing, corrupt or wrong-path bundles before recovery, claim, scoring or certification. Never silently fall back to a worktree scorer.
- [x] Identity v4 packages the first-party `evoagent/**/*.py` dependency closure (including `evaluation/fake.py` and `core/mutation.py`) from actual working-tree bytes. Record Python/dependency/OS/Docker limitations separately; do not describe the source bundle as a complete runtime image.
- [x] Keep v1/v2/v3 historical identity and receipt semantics unchanged and read-only where unsupported. Do not backfill bundle identities into historical records; reject unsupported old identities before enqueue or state-changing recovery.
- [x] The immutable run manifest/evidence can recover the shared public task statement, examples and function signature, bound to its digest; it excludes Gate/Sealed cases, expected answers and score feedback. Strategy prompts remain separate candidate artifacts.
- [x] When the exact pinned Docker image is available, run both the model-generated source scoring case and `audit-score` offline replay in a real restricted container with no Provider/network access.

## Verified v1 release commands (2026-12-22, `EVOAGENT_ALLOW_REAL=0`)
```powershell
.\.venv\Scripts\python.exe -B -m pytest -v -rs --tb=short
.\.venv\Scripts\python.exe -m ruff check --no-cache evoagent tests
.\.venv\Scripts\python.exe -m mypy evoagent
.\.venv\Scripts\python.exe -B -m compileall -q evoagent tests
npm --prefix web run typecheck
npm --prefix web test
npm --prefix web run build
# Optional: set an absolute EVOAGENT_E2E_DIR outside .evoagent/ (defaults to os.tmpdir()/evoagent-playwright-e2e)
npm --prefix web run test:e2e
```
All commands above ran offline with `EVOAGENT_ALLOW_REAL=0` and no external API credentials (`pytest`: `284 passed, 0 failed, 2 skipped [WinError 1314 symlink], 1 warning [Starlette BlockingPortal]`; `vitest`: `8/8`; vanilla `test:e2e`: `1 passed / 0 failed / 0 skipped`). Full outputs, durations, and artifact SHA-256 digests are recorded in `docs/STATUS.md`.
