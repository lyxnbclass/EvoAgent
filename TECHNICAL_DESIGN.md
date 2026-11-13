# EvoAgent — Technical Design v1.0

**Status:** Reviewed target architecture. This document describes what to build, not functionality already present.

## 1. Architecture decisions
- **Independent Python implementation of harness-level RSI** (bounded task-level PPC and cross-task lesson reuse); scientific papers and OSS implementations are prior art, not source-code templates to copy.
- Keep **policy** (optimizer, analysis, proposer) separate from **mechanism** (evaluation, admission, immutable records, guardrails).
- Single local deployment: Python core + FastAPI API + durable single-machine worker + SQLite + artifact directory + Git candidate snapshots + React/TS frontend.
- No Redis, Celery, Kafka, PostgreSQL or microservices by default. Add them only after measured needs. A SQLite-backed persistent job queue and a dedicated worker process are sufficient for a single-user local research tool.
- Docker or equivalent constrained isolation is mandatory before running untrusted **tool commands and test code**; only deterministic fake execution before sandbox acceptance. The v1 trusted host agent loop owns model API calls and tool authorization; generated shell/test operations execute only inside the sandbox.
- CLI and Web API invoke the **same application services**, never two separate evolution implementations. DEMO must pass through actual Engine, Worker, SQLite, API and UI, even though the target behavior is deterministic.

## 2. Component architecture
```
React/TypeScript UI (web/)
       |  HTTP, polling (optional SSE later)
       v
FastAPI (evoagent/api/) -- validation and read endpoints
       |  insert/inspect durable Job records
       v
SQLite JobQueue <--- dedicated single-worker runner
       |                    |
       |                    v
       |             EvolutionEngine (persistent state machine)
       |               |          |                |
       |          Strategies   Trace/Feedback   Candidate snapshots
       |         HC / PPC       Analyzer            / Guardrails
       |               \          |               /
       |                EvaluationEngine (protected)
       |                       |
       v                       v
SQLite experiment store <-> Git snapshots + evidence/artifact files
       |
Report/Comparison Query Service -> API -> UI / CSV / JSON
```

The *worker* invokes the core and writes durable checkpoint events. Web requests enqueue a job and immediately return an ID; they do not hold an HTTP connection open for full benchmark execution.

## 3. Module ownership
| Package | Responsibility | Must NOT do |
|---|---|---|
| `core/` | state machine, application services, typed domain contracts | embed a particular strategy's optimizer prompt |
| `strategies/` | HillClimb, PPC proposals/probing, regularization filters | write certified scores, edit evaluator, consume sealed data |
| `runtime/` | model/tool interfaces, execution adapters, trace capture, process/container runner | decide accepted version |
| `analysis/` | classify evidence, hypotheses, repeated/unproductive actions | fabricate error certainty from LLM speculation |
| `evaluation/` | immutable evaluation contract, dataset identities, protected scorer, runner interface | allow candidate-controlled tests/rubrics |
| `storage/` | SQLite transactions, job queue, version/recovery records, artifact metadata | accept unvalidated arbitrary paths |
| `reporting/` | normalized metrics and comparability-aware read models | mutate evaluation records |
| `api/` | HTTP endpoints and validation/security | run lengthy experiments in request context |
| `web/` | experiment setup, status, compare, traces, lineage, export UI | calculate authoritative scores |

## 4. Domain contracts
Use Pydantic for external configs/API and typed internal models. Initial contracts:
- `ExperimentDefinition`: id, name, strategy id + parameters, target paths, dataset revision, model profile, budgets, run seed.
- `FrozenRunManifest`: immutable overall experiment/run snapshot including strategy ID/options, proposer model/profile, train set identity, optimization budget, seed, candidate target, versioning and the `EvalContract` digest. This **run manifest hash differs among strategies** and is for audit, not direct strategy score comparability.
- `ScoreComparabilityContract`: frozen model **used for target evaluation**, model settings, target runtime and tool limits, evaluator/scorer version, exact ordered evaluation task content hashes/split, DEMO/REAL evaluation mode, trial protocol, effective sampling seed(s) and task-level evaluation resource limits. **It excludes strategy ID, optimizer configuration, experiment ID, current candidate hash, candidate Git commit and timestamp.** The SHA256 canonical digest is `score_comparability_key`.
- `StudyFairnessMetadata`: model/settings used by the proposer, train task exposure and split, total optimization budget/attempt policy, experiment seed and whether multiple independent trials were performed. These need not affect `score_comparability_key`, but determine whether a **fair equal-budget experimental comparison** may be claimed.
- `Job`: id, experiment id, kind, status `queued/running/completed/failed/cancel_requested/cancelled/interrupted`, attempt number, heartbeat and stage checkpoint.
- `Generation`: run ID, number, selected parent ID, optimizer metadata, status.
- `Candidate`: id, parent ID, git commit/tree hash, changed allowed paths, diff digest, proposer ID, status.
- `TraceEvent`: run/task/stage IDs, ordinal, event kind, sanitized inputs/output digests, elapsed time, usage (nullable), evidence reference.
- `AnalysisReport`: observed signals, cited trace/evidence references, hypotheses, confidence (optional), optimization brief.
- `EvalContract`: typed, versioned implementation of `ScoreComparabilityContract`; immutable per evaluation role/split. `train`, `gate` and `sealed` are **different** evaluator roles and never directly compared as equivalent.
- `EvaluationAttempt`: unique attempt ID, logical evaluation key, status, task outcomes, duration, metrics, artifact digests, failure details.
- `CertifiedEvaluation`: one authoritative result per logical key, sourced from a verified completed attempt and immutable proof.
- `AdmissionDecision`: child ID, certified parent/child record IDs, decision, rule version, reason, timestamp.

Canonical JSON serialization + content hashing requires defined field ordering, Unicode normalization as needed, versioned schema and stable treatment of numbers; do not hash timestamps or randomly generated IDs as part of *evaluation contract identity*. Use reproducible SHA-256 over versioned canonical JSON. The `RunManifest` hash and `score_comparability_key` are separate functions; tests must show HC and PPC with identical evaluator properties have identical score comparability keys but different run-manifest hashes.

**Stable evaluation identity:** `candidate_tree_hash + eval_contract_hash + role + replicate_seed + run_scope`; the attempt UUID never belongs to the logical uniqueness key. Default run scope is one experiment execution to avoid cross-run accidental cache reuse.

## 5. Durable state and exactly-once semantics
Evolution state flow:
```
INITIALIZED -> BASELINING -> ANALYZING -> PROPOSING -> VALIDATING
  -> EVALUATING -> DECIDING -> RECORDED -> NEXT_GENERATION/COMPLETED
```
Jobs have independent statuses `queued | running | cancel_requested | cancelled | failed | interrupted | completed`. Candidate statuses are `proposed | invalid | evaluated | accepted | rejected`. Keep these separate from evolution phase states.
PPC uses a bounded train-only `PROBING/COMPOSING` subflow (k>=2) before independent gate evaluation; HillClimb may use baseline analysis too. Reject-before-evaluate is a terminal candidate branch, not a mandatory engine failure. A job can be cancelled at safe checkpoints or failed/interrupted and subsequently resumed.

- Persist transitions and side-effect intent in SQLite transactionally, with stable operation IDs and optimistic/unique constraints.
- Separate `EvaluationAttempt` (repeatable failed retry attempts, with distinct attempt IDs) from `CertifiedEvaluation` (unique immutable authoritative result keyed by `candidate_tree_hash + eval_contract_hash + evaluation_role/split + replicate_seed + run_scope`).
- `run_scope` defines whether the result is reusable/cached across runs; default scope is the experiment run to avoid accidental cache sharing. Multiple retries cannot create multiple certified records for one logical evaluation.
- A worker lease/heartbeat and reconciliation procedure must recover queued/running records after process death; never falsely mark incomplete work as scored.
- DB transaction alone cannot atomically include a Docker process or Git side effect: use idempotency keys + durable receipts + recovery reconciliation, not a claim of magical end-to-end exactly-once execution.

## 6. Strategies and regularization
Common `OptimizationStrategy.propose(parent, train_feedback, budget) -> CandidateProposal[]` with typed outputs.
- **HillClimb:** one lineage frontier, bounded candidate proposal; use the gate scorer to decide admission, never arbitrary optimizer-supplied scores.
- **PPC:** propose one or more candidates; perform k>=2 explicit inner iterations/probes on train-only sandboxed tasks and compare behaviors; compose a revised harness; gate independently certifies selected candidate. Train-derived, trace-cited lessons from successful/failed attempts persist and are selectively retrieved by a later task/generation. Test that this cross-task outer loop actually changes proposal context; do not claim improving the optimizer's own code.
- **Regularization module (ablation):** mutation-size cap, diff similarity/dedup, resource-aware candidate pruning; must apply the same defined budget policy in comparisons. Separate from core scoring and from security surface guardrails.

V1 mutation surface: explicitly declared `target/prompts/**` and approved `target/skills/**`, not arbitrary Python/evaluator/contract changes. Search methods and generated optimization text must stay data, never privileged instructions to the core.

## 7. Data splits, trusted evaluator and safety
- Train: permitted feedback for proposal/analysis.
- Gate: protected scoring and admission. Aggregate gate history should not be fed freely into candidate prompt; define exposure policy precisely and log it.
- Sealed: final holdout only; not per-iteration; never in strategy inputs or UI optimization control forms.
- Maintain frozen task content digests, scorer signature, candidate commit, model settings, runtime fingerprint, and failure semantics.
- Real execution: **trusted host runner** makes model API calls using host-held credentials and enforces a narrow tool interface; only candidate-generated shell commands/test code are sent into a restrictive sandbox. The sandbox has no API credentials or host Docker socket, network disabled by default, non-root user, CPU/memory/time/process limits, protected evaluator outside its mount, ephemeral writable workspace, and explicit cleanup. This allows live LLM calls without giving generated code network/credential access. Audit paths before and after mutation and prevent symlink/path traversal escapes. Never let tool instructions or candidate text redirect the trusted host to execute arbitrary code. Docker is a boundary with residual risk; do not run arbitrary hostile code on a sensitive host.
- Logs and traces: scrub tokens, credentials, and personally sensitive tool outputs; web API must never expose protected data. HTML-escape rendered logs and use opaque artifact IDs instead of arbitrary filesystem paths.

## 8. Storage and reproducibility
- SQLite (WAL; **one worker** doing writes to avoid unnecessary contention), with migrations and explicit uniqueness constraints.
- Git stores candidate tree/snapshot identity; a record must refer to an immutable commit/tree, not mutable branches or tags.
- Artifacts stored under `runs/<run-id>/...`, indexed by digest/path; validate manifest before report/replay. Never trust user-supplied relative path as direct filesystem location.
- Separate **run-level score**, **per-task outcomes**, **time/token/cost usage**, and **status**. Report success numerator/denominator with explicit treatment of timeout/infra failures; never silently exclude them.
- `Lesson` records contain source task/trace refs, assertion vs observed evidence, version/scope, confidence/status and optional expiry. Only evidence from allowed train roles may enter the reusable optimization memory; never store gate/sealed answers as lessons. Missing costs are null, not zero.
- `score_comparability_key` hashes only evaluator-controlled properties: exact evaluation task identities/split, DEMO/REAL mode, target execution model & settings, scorer/metric version, tool/runtime, task-level limits, evaluation seed/trial protocol. **Never include strategy ID/optimizer budget/parent candidate identity** in this key. Do not use the *whole run manifest hash* as the comparison key. HC/PPC/PPC+filters share a score key under matched evaluator contracts.
- `study_fairness_key` or equivalent metadata adds optimization/search budget, proposer model/settings, train task set/exposure, and seed design. Display budget mismatches explicitly; with mismatched search budgets, comparisons remain descriptive but **must not be labeled fair equal-budget experiments**. Mixed DEMO/REAL is never a certified comparison.

## 9. Web/API interaction and worker design
See `API_CONTRACT.md` and `UI_SPEC.md` for detail.
- API lists and creates experiments, enqueues run/resume/cancel operations, exposes status, candidates, evaluations, traces, comparisons and exports.
- Worker periodically claims pending SQLite job atomically; only one active local worker by default. Heartbeats allow recovery on process restart.
- FastAPI `BackgroundTasks` is **not** sufficient as the sole execution mechanism for durable long jobs. Use a separate persistent worker process.
- Frontend polls `GET /jobs/{id}` every 2–5 sec while active; SSE is optional later.
- Local dev: backend on `127.0.0.1:8000`, Vite frontend on `127.0.0.1:5173` (configurable); restrict CORS to this origin; never bind `0.0.0.0` without a deployment/security decision.
- Keep CLI for testing engine operations independent of the browser.

## 10. Repository shape
```
EvoAgent/
├── configs/                # schema-checked example configs
├── evoagent/
│   ├── api/                # FastAPI endpoints
│   ├── core/               # engine, contracts, state machine
│   ├── strategies/         # HillClimb, PPC, regularizers
│   ├── runtime/            # adapters, sandbox, trace capture
│   ├── analysis/           # evidence-grounded diagnostics
│   ├── evaluation/         # splits, evaluator, scoring, guardrails
│   ├── storage/            # SQLite, job queue, Git/artifacts
│   ├── reporting/          # comparisons and export
│   ├── worker.py           # durable queue worker entry
│   └── cli.py
├── web/                    # React + TS + Vite frontend
├── tasks/                  # reproducible task fixtures
├── tests/                  # unit, integration, security
├── docs/
├── PRD.md TECHNICAL_DESIGN.md PLAN.md API_CONTRACT.md UI_SPEC.md
└── AGENTS.md
```

## 11. Real-mode execution boundary and known limits
- M0/M1 use deterministic fakes. M2 proves sandbox constraints; M3/M4 validate algorithms with fakes; M5 exposes a complete DEMO UI; M6 adds opt-in real LLM and pinned coding-task workloads. Actual LLM performance is stochastic and not guaranteed.
- Do **not** run arbitrary downloaded repositories, generated shell commands or model-produced Python on the host. Constrain allowed operations, routes and tool execution even when a Docker daemon exists.
- Local browser UI should use the API server as sole source of truth. Web charts may aggregate read models but may not independently compute an authoritative gate score.

## 12. Deliberate deferrals
PostgreSQL; distributed queue; container orchestration; web authentication/public deployment; automated model training; multi-agent OO-Harness routing; every RSIHub Operator; advanced statistical testing before adequate repeated runs.
