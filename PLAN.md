# EvoAgent — Implementation Plan v1.0 (Codex Milestones)

**Required v1 output:** working local web-based strategy evaluation platform + independently implemented harness-level RSI engine, with deterministic DEMO and opt-in real coding-task evaluations. **Execute one milestone per Codex session/task. Do not begin later milestones without review.**

## Development sequence

| Stage | Scope | Observable exit gate |
|---|---|---|
| **M0** | Repo scaffold, typed Pydantic contracts, config validation, stable hash, deterministic fixtures, tests/tooling | `pytest`, Ruff, typecheck, compile checks pass; no paid APIs, no Web or DB |
| **M1** | Deterministic Hill Climb, core state machine, SQLite models/event log, immutable logical evaluations, CLI and recovery | Both accepted/rejected DEMO candidates; crash/retry cannot duplicate a certified score |
| **M2** | Frozen evaluator/data splits, Git candidate snapshots, allowed mutation paths, sandbox adapter and security tests | Malicious mutation rejected; sealed hidden; sandbox smoke verifiably restricted; no unsafe host exec |
| **M3** | Trace collection, evidence-grounded analysis, PPC with bounded inner recursion and cross-task lesson store | PPC DEMO runs k>=2 probes on train-only input; composes new Harness; outer generations use prior train-derived lessons |
| **M4** | Regularization ablation, candidate dedup/size caps, Token/time/attempt budgets, metric normalization | HC/PPC/PPC+regularization run with same eval contracts; filters and caps have tests |
| **M5a** | FastAPI read endpoints + single SQLite Worker service + React UI read-only views and charts | API/DB/UI consistent, project pages build, comparable/incomparable handled, DEMO labels correct |
| **M5b** | Web create/start/cancel/resume + durable job queue, status polling, browser E2E | A user can create/run/inspect/compare/export from browser, restart services, preserve history |
| **M6** | Real model adapter + safe coding task runner + pinned benchmark recipe + empirical analysis | Opt-in REAL experiment recipe and honest report; reproducibility manifest + raw per-task evidence; no promised gain |
| **M7** | Release review, documentation, reproducibility, safety checks, UX polish and demo screenshots | Full `QA_CHECKLIST.md` passed, all real commands recorded and v1 release evidence produced |

**Hard dependency:** `M0 → M1 → M2 → M3 → M4 → M5a → M5b → M6 → M7`. The UI **is built before** external live benchmark work; it runs against the real, persisted deterministic DEMO engine. M6 never silently moves earlier because that would need external credentials/cost or unsafe workloads. There is no arbitrary host code execution at any milestone.

## M0 — Core contracts and bootstrap (the FIRST Codex task)
**In scope:**
- `pyproject.toml`, `evoagent/__init__.py`, `evoagent/core/contracts.py`, `evoagent/core/config.py`, `configs/demo.yaml`, `tests/` and minimal project README.
- Python >=3.12, Pydantic validation, YAML load with safe parsing, `pytest`, `ruff`, `mypy` (or choose exactly one type checker and document it).
- Define minimal typed schema for ExperimentDefinition, frozen evaluation contract, candidate, task result, evaluation attempt/certified evaluation, trace event, job, budgets. Definitions may be skeletal but not contradictory to Technical Design.
- Stable canonical JSON hashing with explicit version, unicode/number normalization rules, no ephemeral IDs/timestamps in evaluation contract identity. Demonstrate the same input yields the same hash under reordered dict keys.
- Config rejects unknown strategy, empty dataset, negative budget, unknown mutation targets, duplicate task IDs and invalid roles. Use no real secrets.
- Deterministic fake fixture helpers, tests and docs update.

**Out of scope:** SQLite, Engine, CLI beyond a help/import smoke, FastAPI, React, Docker, LLM API, external benchmarks.

**Acceptance commands (adapt ONLY to actual environment):** `python -m pytest -q`, `python -m ruff check .`, `python -m mypy evoagent`, `python -m compileall -q evoagent`; report actual outputs, not invented success.

## M1 — Deterministic minimal evolution engine
- Implement one explicit generation loop (`INITIALIZED → BASELINING → ANALYZING → PROPOSING → VALIDATING → EVALUATING → DECIDING → RECORDED`) with terminal and recovery states, persisted checkpoints and trace IDs.
- Implement version objects, SQLite migrations, repository/service layer, event log, deterministic fake runner/evaluator and one active Hill Climb frontier. The fake must generate measurable accepted and rejected candidates from fixtures.
- Distinguish `EvaluationAttempt` (any number of retries) from immutable `CertifiedEvaluation` (one record per logical key). Enforce DB uniqueness; DB vs external side effects reconciled via receipts, not assumed atomic.
- CLI lists/configures/runs deterministic demos and prints summaries from the same service layer planned for Web.
- **Gate:** run accept + reject fixture; kill/restart simulation; no duplicate certified evaluation; test abort and resume; no live generated code.

## M2 — Evaluation trust boundary and sandbox
- Define split identities (`train`, `gate`, `sealed`), content digests, gate admission and final-only sealed reporting; protect hidden labels/solutions and evaluator code from mutators.
- Snapshot allowed prompt/skill candidate files into Git; compare exact changes to allowlisted path surface; prevent symlink/path traversal.
- Introduce restricted sandbox for *untrusted generated commands*: non-root, no network or credentials, no host Docker socket, no privileged mode, bounded CPU/memory/PIDs/time, minimal mounts, ephemeral writable dir. The trusted host model adapter handles provider calls (later in M6), but untrusted tool commands NEVER run on the host.
- **Gate:** security negative tests; deterministic sandbox smoke; if Docker unavailable mark M2 incomplete and do not enable live execution. Docker alone is not a complete security guarantee.

## M3 — Task-level PPC and cross-task recursion
- Add structured per-step tool trace with provenance, time and measured/missing usage.
- Build deterministic failure classifier (facts) + optional hypothesis generator (labeled as hypotheses); candidate behavior comparison over **train only**.
- Implement `PPCStrategy`: propose k bounded candidate variants; probe train-only; compare behavior; compose candidate; evaluate through the shared frozen gate; repeat outer generation when eligible.
- Build a persistent, evidence-referenced **train-derived lesson store**; show at least one case where an outer generation reads a prior lesson and changes proposal behavior. Never put sealed or protected gate content into it.
- **Gate:** tests prove inner probe/compose and outer feedback reuse are real, with disjoint hidden gate/sealed data and immutable receipts. HC and PPC use the same scorer.

## M4 — Regularization and budget ablation
- Add `max_changed_files`, `max_changed_lines`, exact diff fingerprint dedup, candidate quality/safety rejection reasons and budgets (`tokens`, `wall_seconds`, `attempts`, `generations`).
- Enforce **hard limits** for known measured usage and explicit fallback/stop when provider usage is unknown (do not silently treat unknown as zero). Proposal heuristic is NOT certified score.
- `ppc+regularization` is PPC with toggled filters, **not a standalone novel algorithm**. Expose HC, PPC, PPC+filters as 3 configurations for experiments and ablations.
- **Gate:** filters reject duplicates and excess edits; budgets stop loops; comparison distinguishes optimizer/search costs from final agent task costs.

## M5a — Backend API + worker + read-only visual analytics
- Implement FastAPI, SQLite durable job polling service and explicit worker process (can stay idle until M5b). No lengthy execution in HTTP request or only in in-memory background task.
- Implement read services for run status, generations, per-task outcomes, candidate lineage, trace, reports, comparison and JSON/CSV export; centralize score calculations server side.
- Build Vite React/TS pages `/experiments`, `/experiments/:id`, `/compare`, `/lineage/:id`; initial read-only seeded DEMO data must be persisted via engine, not frontend hardcodes.
- **Gate:** pytest/API tests; web typecheck, build and view tests; mismatched score contracts rejected; charts match DB; unavailable usage N/A.

## M5b — Interactive web control & E2E
- Add `/experiments/new`, registered strategy+dataset selectors, immutable experiment creation, `POST runs` async enqueue, typed API client, Job worker claim/heartbeat and cancellation/resume endpoints.
- `Idempotency-Key` prevents duplicate jobs; Worker process death yields recoverable `interrupted`/requeue state rather than fabricated result; cancellable at safe stages.
- Browser Playwright E2E: create HC DEMO, run and inspect; create PPC DEMO and compare; show per-task diff, lineage and reason; download matching CSV/JSON; restart worker/API and retain history; reject contract mismatch and tamper attempt.
- **Gate:** all clicks act on persisted backend operations. No static fake success; default bind localhost; no secrets.

## M6 — Real opt-in model task and benchmark integration
- Provide a user-configured LLM model provider/profile with API credentials read only from protected environment/secrets; never from UI text stored in logs.
- Pin a legal, small reproducible Coding Task suite (or an approved public benchmark subset), deterministic task identity, baseline, evaluator versions and tool/runtime limits. Do not assume Terminal-Bench integration is free or simple.
- Run real limited coding tasks in the restricted sandbox; record real cost/usage only when measured. User explicitly opts in to live runs and their provider charges.
- Compare HC/PPC/PPC+filters under identical evaluator contract and declared search budget; repeat seeds when affordable; report regressions, variance, uncertainty and any failed experiments without cherry-picking.
- **Gate:** a verified reproducible real recipe and full per-task evidence exist. An actual performance improvement is an experimental question, not a release precondition.

## M7 — Final release validation
- Run the full test matrix from `QA_CHECKLIST.md`; document exact commands/results. Capture real application screenshots (not generated mock screenshots), local launch instructions, known limitations and attribution.
- Ensure `README.md` says what is implemented and how to reproduce a DEMO in browser; maintain `docs/STATUS.md` and release checklist.
- **Gate:** browser-based evaluation console + reproducible offline DEMO + safe real-mode path verified. If security/live model integration cannot pass, do NOT claim v1 complete; describe the achieved milestone instead.

## Required Codex handoff after EVERY milestone
1. Files changed and why; schema/API migrations and compatibility notes.
2. Actual commands executed, test results and known skipped checks.
3. DEMO/reproduction instructions and relevant evidence refs.
4. Security/data integrity risks and unresolved decisions.
5. Update `docs/STATUS.md` with verified facts only, then **STOP**. Do not commit, push, deploy or proceed to next phase unless separately authorized.
