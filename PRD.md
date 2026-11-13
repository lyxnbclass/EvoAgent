# EvoAgent — Product Requirements Document

**Version:** 1.0 (final development baseline)  
**Status:** Proposed; no functionality is claimed implemented  
**Release target:** v1 = local, working **web-based Agent strategy evaluation console** backed by a real evolution/evaluation engine.

## 1. Product goal
**Official name:** EvoAgent — Multi-Strategy Coding Agent Recursive Self-Improvement (RSI) & Visual Evaluation Platform.

Build an independent, locally hosted research/engineering application that helps a developer evaluate **whether** and **why** a Coding Agent harness change improves performance. EvoAgent runs a reproducible evolution loop, supports multiple configurable optimization approaches, protects evaluation data, retains traceable experiment evidence, and exposes the results and experiment controls via a usable web interface.

**Scientific claim boundary:** v1 implements **harness-level recursive self-improvement**, not model-weight self-training or self-editing optimizer algorithms. Inner recursion: PPC repeats Propose–Probe–Compose on a task using train-only behavioral observations. Outer recursion: certified versions become candidate parents across tasks/generations and a persistent *train-evidence-backed* lesson store informs subsequent proposals. The product must demonstrably exercise both loops; simple one-off prompt editing or Hill Climb alone is insufficient for the RSI label.

This is **not** a plan to rebrand another repository or claim novelty for published algorithms. Cite public inspirations (RSIHub, Harness², RRSI and optionally OO-Harness) and implement the code independently; comply with licenses for any reused code.

## 2. Target user and end-to-end journey
A solo developer/researcher on a local workstation:
1. Open the browser-based EvoAgent Console.
2. Create an experiment: choose a task set, fixed model/runtime, an allowed mutation surface, a strategy, generation count and budgets.
3. Run a baseline and start optimization. See queued/running/completed/failed/cancelled status; view step-level progress and useful sanitized logs.
4. Review a candidate's modifications, trace diagnoses, accept/reject rationale, per-task outcomes and evidence.
5. Compare Hill Climb, PPC, and PPC + regularization under identical evaluation contracts and declared budgets.
6. Inspect charts, regression cases, costs and lineage; export a report and reproducibility manifest.
7. Restart the app and reopen prior experiments and reports without losing provenance.

The CLI must also support the same engine for testability and automation. The UI is **required for v1**, not an optional bonus.

## 3. v1 scope and strategy definitions
**S1 — Hill Climb control:** select a certified parent, generate a bounded mutation, evaluate on a frozen gate contract and adopt only if the explicit admission rule passes. It may use baseline failure evidence; it must not be misrepresented as a trace-free method.

**S2 — PPC-inspired recursive optimization:** propose candidate edits, perform at least 2 bounded inner probes/iterations on **train-only behavioral evidence**, compare observed behaviors, compose a candidate harness, then certify it via the protected gate evaluator. Accumulate only evidence-backed, train-derived lessons across outer generations/tasks and prove the next iteration uses them. No protected gate/sealed answers in prompts or lesson storage.

**S2+ — PPC with regularization and budget controls:** same S2 optimizer plus candidate deduplication, mutation-size constraints and budget-aware pruning. **This is an ablation/configuration variant, not automatically a third original algorithm.**

**Out of initial v1:** optimizer self-modification, arbitrary candidate Python code mutation, model weight fine-tuning (Evo²); all RSIHub recipes; OO-Harness dynamic routing; multi-tenant SaaS; public hosted service; multi-machine/distributed orchestration; arbitrary host execution of agent-generated code.

## 4. Functional requirements (must have by v1)
| ID | Requirement | Observable acceptance behavior |
|---|---|---|
| FR-01 | Experiment configuration, schema, immutable run snapshot | Invalid config rejected; reproducibility manifest stores model, prompts, budgets, dataset/evaluator hashes |
| FR-02 | Resumable evolution orchestration | Explicit states; bounded retries; restart does not create duplicate certified result |
| FR-03 | Strategy abstraction | Same engine runs Hill Climb and PPC using one contract; regularization controlled separately |
| FR-04 | Structured trace collection and evidence-based diagnosis | Events have task/stage IDs and provenance; hypotheses are marked separately from observations |
| FR-05 | Candidate snapshot, allowed edits and protection | Disallowed edit is rejected before evaluation; protected evaluator and sealed data are inaccessible to mutator |
| FR-06 | Frozen evaluator and dataset split management | train / gate / sealed held separately; sealed is not used for iterative selection |
| FR-07 | Admission and regression analysis | Candidate scored against comparable parent; explicit reason, per-task pass/fail and regression cases |
| FR-08 | Experiment storage, provenance and recovery | Persistent SQLite state + immutable candidate identity + evidence files; graceful recovery |
| FR-09 | Cost-aware evaluation and regularization | Token/time/attempt ceilings, deduplication; actual vs unavailable costs clearly distinguished |
| FR-10 | Local web console and API | Create/launch/cancel/resume runs; list, filter, inspect and compare experiments in browser |
| FR-11 | Visualizations and exports | Score-vs-generation, pass rate, latency/tokens, regression cases, candidate lineage, strategy comparison; export CSV/JSON |
| FR-12 | Real benchmark integration | Reproducible pinned task subset, raw per-task results, task-set identities, comparison methodology; model/API costs opt-in |
| FR-13 | Two-level RSI evidence | PPC k>=2 inner probes and a persisted train-derived lesson used by a subsequent outer task/generation, with tests and trace provenance |

## 5. Web-console acceptance criteria
Four required views (details in `UI_SPEC.md`):
- **Experiments**: list, status, searchable filters, create experiment, baseline/strategy selection and validated budgets.
- **Run detail**: job/phase status, progress and history, candidate diff, run logs/evidence, cancelled/failed diagnostics.
- **Strategy comparison**: selected runs with **matching evaluator/model/task contracts**, headline results and pass/cost/latency/regression charts. Incomparable runs must be blocked from a misleading shared chart or clearly marked and separated.
- **Candidate lineage**: parent-child versions, commit/diff hashes, accepted/rejected markers, per-task regressions and evidence links.

Controls must start real backend jobs, not UI-only simulations. Development fixture data must be conspicuously labeled **DEMO** and cannot be mixed with benchmark results.

## 6. Non-functional requirements
- Python 3.12+, typed contracts + Pydantic, pytest, Ruff, typechecking; deterministic tests needing no model credentials.
- Web: FastAPI HTTP API + React/TypeScript + Vite; web tests for critical flows and a browser E2E smoke test.
- A durable single-machine worker reads job state from SQLite. **Do not run lengthy evaluations as an HTTP request or rely only on in-memory background tasks.** The worker can restart/reconcile outstanding jobs.
- Local-first deployment, default **127.0.0.1** binding, restrictive CORS/origins and input validation; if later exposed beyond local, add authentication/authorization before doing so.
- Generated tool commands/test code never execute directly on host. The trusted host-side agent loop calls model APIs using protected credentials, then dispatches only authorized commands into restricted sandboxes (no direct sandbox network or credentials). Candidate sandboxes must restrict host mounts and apply CPU/memory/time limits. Containerization alone is not a comprehensive security guarantee.
- No API secrets in source code, trace storage, API responses or UI logs. Avoid rendering raw untrusted HTML and unsafe path traversal.
- Metrics must be defined consistently; never claim improved performance before experimental evidence.

## 7. Metrics and comparability rules
- Primary: task success / pass rate on a stated split with count and denominator, plus a declared treatment of infra failures/timeouts.
- Secondary: total tokens (only if provider reports them), wall time, dollar cost when priced reliably, number of tool invocations, pass-to-fail regressions, and budget consumption.
- Visual comparisons must identify benchmark revision, task IDs/split, evaluator contract, model and settings, budget, seed, sample count and run status. A cross-run comparison is **score-comparable** only if its **evaluation-only comparability key** matches; the key explicitly excludes strategy ID, mutation parameters, candidate hash and experiment ID. Fair equal-budget claims additionally require documented training/search budgets and task exposure to match. Different algorithms may have different exploration costs but must report them.
- Do not use sealed holdout for ongoing tuning; report sealed results only in final frozen assessment (and note if holdout has already been inspected).
- Missing usage/price data display as `N/A`, not zero.

## 8. Release boundary
- **M0–M1**: deterministic engine with CLI and fake data (no real generated code execution).
- **M2**: safe evaluator boundary and sandbox; **M3**: genuine two-level PPC + trace; **M4**: regularization/budget ablation.
- **M5a–M5b**: **mandatory functional web console, API and durable Worker**, including create/start/cancel/resume and browser E2E. A successful UI DEMO runs the real deterministic engine and persists records, not hardcoded charts.
- **M6**: opt-in real model + pinned coding-task evaluation recipe and honest experimental evidence.
- **M7**: release QA, screenshots of running application and reproducibility. OO-Harness dynamic routing is optional after v1, not an M7 deliverable.

## 9. Explicit success / failure conditions
v1 passes only when, from a clean checkout, a developer can:
1. Install dependencies, start worker + API + web app using documented commands.
2. Open browser, create a configured experiment, trigger a deterministic demo run and observe persisted progress.
3. Close/restart services, revisit the completed run, inspect correct candidate lineage and evidence.
4. Compare at least two strategies evaluated under the same frozen contract, with report/export matching raw stored results.
5. Try an invalid config, a prohibited mutation and a non-comparable comparison and see explicit safe rejection.
6. Run Python tests, frontend tests/build, API integration tests and browser E2E smoke without paid model credentials.

A fully functioning web console can be proven with deterministic fixtures before live benchmark results are available; **v1 full release also requires a verified safe, opt-in real-mode recipe**, but actual measured optimization gains are not guaranteed. Research-performance claims require observed real measurements. See `QA_CHECKLIST.md`.
