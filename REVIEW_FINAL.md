# EvoAgent — Final specification review v1.0

**Review basis:** v0.2 PRD, technical design, plan, API, UI, AGENTS and Codex start instructions from the earlier package. Review covers **document consistency and implementation feasibility**, not code quality or runtime validation. No finished application or real benchmark results have been verified by this review.

## Key fixes from v0.2

| Priority | Finding | v1.0 resolution |
|---|---|---|
| Critical | Whole run config/contract could be used as cross-strategy `comparison_key`, accidentally including strategy selection and blocking HC vs PPC | Explicitly separated `run_manifest_hash`, evaluator-only `score_comparability_key`, and `StudyFairnessMetadata` for equal-budget claims. Added API and M0 negative/positive tests |
| High | Web UI came after live benchmark work, delaying the actual desired user-facing artifact and risking premature real calls | M5a/M5b mandatory API+Worker+Web before M6 real benchmark; real Engine DEMO drives visual data |
| High | RSI name could overclaim recursive mechanism: only iterative Hill Climb or one PPC call present | Required bounded inner PPC k>=2 + evidence-backed cross-task/outer-generation lesson reuse; explicitly excluded self-modifying optimizer and weight updates |
| High | Resume/worker/evaluation retries may yield false "exactly once" promise | Separate `EvaluationAttempt`, immutable unique `CertifiedEvaluation`, stable logical eval key, worker lease/heartbeat/checkpoint + reconciled non-atomic side effects |
| High | Demo UI could falsely appear to demonstrate model gains | Real persistence pathway required; prominent DEMO labels, no paid calls for offline E2E, no invented metrics |
| High | Prompt/skills evolution and arbitrary code generation could be conflated | v1 mutation restricted to target/prompts and approved skills; untrusted tool code only in restrictive sandbox; host model credentials isolated |
| Medium | Difference between evaluation equality and fair experimental methodology not fully formalized | Score key ignores optimizer but equal-budget claims require comparable train exposure, proposer settings and search budgets; no mixed DEMO/REAL |
| Medium | Codex stage approvals/verification outputs could drift | M0-only first prompt, reusable next-stage prompt, explicit test gates and status log, no commits/pushes without consent |

## Feasibility judgment
- **Feasible for a focused single-user, local-first research app** with one durable SQLite Worker, Python engine, FastAPI and React+TypeScript.
- Not a trivial one-pass job. It includes state recovery, trusted evaluation, sandbox security, resource accounting, two-level PPC, UI/API, and reproducible real coding tasks. Codex should build stage-by-stage with human review.
- The **first usable browser version appears after M5b** (with real persisted offline DEMO experiments). Real external-model measurement and rigorous causal conclusions arrive later in M6, and depend on credentials, compute, task-set permissions and experiment design.
- A successful Web DEMO does not prove an RSI performance gain; no improvement percentage may be entered on a resume before observed real results.
- Docker helps isolation but cannot guarantee safety against malicious generated code; use an isolated non-sensitive development machine/VM for riskier workloads.

## Final release blocker list
1. A user must supply and approve any real LLM provider credentials and spend; never bundle or log secrets.
2. Local Python/Node/Docker environment capabilities need verification by Codex on actual developer machine.
3. Real Coding Task dataset/permissions/integrity need pinning in M6. Select a small legal subset before scaling.
4. Browser E2E, sandbox negative tests and restart/recovery smoke must pass before v1 claim.

## Verification conducted for THIS document pack
- All declared Markdown files are present and linkable from `README.md`.
- Milestone names and required UI/web milestone agree among PRD/PLAN/UI/API/AGENTS.
- Critical score comparability and two-level RSI requirements appear in product, design, tests and Codex M0 instructions.
- Generated ZIP integrity and exact file paths checked before release.

**This is an engineering-spec review. It does NOT claim that code, Docker execution, UI flows or any benchmark have been run.**
