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
- `ScoreComparabilityContract`: frozen model **used for target evaluation**, model settings, target runtime and tool limits, evaluator/scorer version, exact ordered evaluation task content hashes/split, DEMO/REAL evaluation mode, trial protocol, effective sampling seed(s), task-level evaluation resource limits, and the generation-zero baseline protocol. Reference and model-generated baselines have different score semantics and therefore different `score_comparability_key` values. **The key excludes strategy ID, optimizer configuration, experiment ID, current candidate hash, candidate Git commit and timestamp.**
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
- **REAL generated-code artifacts:** keep Candidate Git snapshots as the immutable prompt/skill candidate version. Separately persist the exact `submit_code.source` module as UTF-8 bytes under `<database>.artifacts/sha256/<first-two-hex>/<sha256>.py`. Publish through a flushed temporary file with an atomic no-replace operation (POSIX hard link; Windows same-directory rename); verify SHA-256 and byte length on every read. A generated task result is not completed unless the bytes read back from this store are exactly the bytes passed to the Docker scorer. The SQLite `model_output_artifacts` row binds artifact, experiment, candidate, attempt, task, role, task digest and safe replay provenance; `certified_output_artifacts` binds that evidence to the immutable receipt. Source is never stored in SQLite, Trace, ordinary API, proposer context or export. No Provider response envelope, key, authorization header or process environment is stored.
- **Generation-zero baseline protocol:** `reference-v1` is the deterministic in-repository fixture baseline for DEMO and deterministic tests. Historical `model-generated-train-once-v1` remains role-scoped: Train prompts carry Train examples while Gate candidate prompts do not. Future REAL configs use `model-generated-shared-context-v2`, which freezes one logical-task public statement and public-example set for both the unoptimized generation-zero Train request and later candidate requests. The v2 public context excludes scorer cases, expected outputs, receipts and admission feedback. The trusted caller generates baseline code once on Train, stores and verifies the immutable artifact, scores it on Train, then the evaluator scores that same artifact against independent Gate cases without another model request. Candidate code is generated separately. Protocol ID participates in the frozen comparison key, so v1 history cannot mix with v2 results.
- **Gate isolation:** the proposer context is constructed from Train certification only. Gate cases, Gate score receipts and admission outcomes stay in the evaluator/storage path and do not enter proposer prompts or lesson storage. The date-parse task digest is checked against the embedded trusted task definition during preflight and again before evaluation; a mismatch fails before an attempt can be certified or a model request is made.
- SQLite and the artifact directory cannot share one transaction. The source file is made durable first; a later SQLite failure leaves no completed attempt or receipt and marks the attempt as persistence-failed. A process interruption before receipt commit is reconciled as interrupted and cannot be certified. It may leave an unreferenced content-addressed file; audit refuses any receipt without a complete DB link. Keep the database and its `.artifacts` directory together when backing up or moving an experiment.
- **Provider request recovery and budgets:** the SQLite ledger reserves a request slot and a token allowance before dispatch, then persists `dispatched_at` immediately before HTTP. If recovery finds a dispatched request attached to an unfinished attempt, it marks the outcome unknown and blocks resume for manual reconciliation; no provider idempotency support is assumed. Logical evaluation receipt idempotency remains separate from provider request idempotency. Attempt and provider-request counts are durable hard limits. The output limit is sent as the provider's documented generation parameter. When no verified model tokenizer is available, the input allowance uses the serialized UTF-8 request-body byte length as a conservative proxy plus the configured output limit; this is a preflight/accounting bound, not a provable token ceiling. Missing usage is charged that per-request reserve, and measured usage above reserve blocks later requests while preserving the actual usage.
- **Historical evaluation identities:** the v2/v3 working-tree identity definitions and their recorded digests remain versioned for reading historical evidence. The v3 manifest records source/config provenance but does not freeze executable code. No historical identity or receipt is rewritten when the execution mechanism changes.
- **Frozen executable source bundle for new REAL runs:** experiment creation copies the complete first-party `evoagent/**/*.py` source set from the actual working tree, including uncommitted bytes, into a deterministic ZIP. Canonical POSIX paths are sorted; each member has a byte length and SHA-256 in a canonical manifest, and the ZIP itself is SHA-256 addressed under `<database>.source-bundles/sha256/<prefix>/<digest>.zip`. Publication uses a same-directory temporary file, verification and atomic no-replace publication; read-only file attributes are an additional accident-prevention measure. New REAL evidence uses evaluation identity v4, run manifest v5 and frozen evaluation contract v5. They bind the bundle digest/reference and manifest digest into the run identity, score comparison key, artifact provenance and receipt. The source set includes mechanism dependencies such as `evaluation/fake.py` and `core/mutation.py`; packaging all first-party Python modules avoids an incomplete hand-maintained import list. Non-Python runtime assets are not included; current scoring/replay paths do not load package data files. Third-party Python dependencies, Python build, OS and Docker Engine remain environment constraints, not part of the bundle identity.
- **Frozen execution and recovery:** a new REAL Worker first validates the persisted identity and complete bundle, then starts a clean `python -I` child. Its bootstrap verifies the archive before adding it to `sys.path`; the child imports the engine, strategies, evaluator, sandbox adapter, artifact and SQLite code from that ZIP and checks every loaded `evoagent` module origin. The child performs claim/recovery, Provider accounting, evaluation and receipt insertion with those same imported modules. A worktree edit after creation cannot replace the running code. A missing, corrupt or mismatched bundle fails closed before recovery or claim; after dispatch, request ledger and usage remain persisted and no request is repeated. This addresses normal development drift, loaded-module/worktree mismatch and accidental import-path fallback. It does not defend against an arbitrary process that can rewrite both the SQLite evidence and bundle files.
- **Offline receipt replay:** v4 `audit-score` opens the existing database read-only, obtains the receipt's frozen v4 bundle reference, verifies the bundle and launches the same isolated ZIP-loading bootstrap in replay mode. It never falls back to the current working-tree scorer when a v4 bundle is missing or corrupt, and the replay child uses the frozen scoring and receipt implementation. Historical v1/v2/v3 records keep their existing compatibility paths and are not relabeled as bundle-backed receipts. Replay makes no Provider request and does not modify experiment rows. Source-bundle identity is provenance for first-party code bytes and frozen evaluation inputs, not proof of the Python dependencies, host OS, Docker Engine or full runtime environment.
- Separate **run-level score**, **per-task outcomes**, **time/token/cost usage**, and **status**. Report success numerator/denominator with explicit treatment of timeout/infra failures; never silently exclude them.
- `Lesson` records contain source task/trace refs, assertion vs observed evidence, version/scope, confidence/status and optional expiry. Only evidence from allowed train roles may enter the reusable optimization memory; never store gate/sealed answers as lessons. Missing costs are null, not zero.
- `score_comparability_key` hashes only evaluator-controlled properties: exact evaluation task identities/split, DEMO/REAL mode, target execution model & settings, scorer/metric version, tool/runtime, task-level limits, evaluation seed/trial protocol and baseline protocol. **Never include strategy ID/optimizer budget/parent candidate identity** in this key. Do not use the *whole run manifest hash* as the comparison key. HC/PPC/PPC+filters share a score key under matched evaluator contracts; fixture/reference and model-generated baselines do not.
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
