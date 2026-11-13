# Codex Repository Instructions — EvoAgent

This is a **single-user, local-first, independent coding-agent harness-level RSI and visual evaluation platform**. The final v1 deliverable is a **working browser-based strategy evaluation console**, not CLI-only. See `README.md` for the document map.

## Reading / hierarchy
- Read `PRD.md`, `TECHNICAL_DESIGN.md`, `PLAN.md` and, for API/UI stages, `API_CONTRACT.md` and `UI_SPEC.md`.
- `PLAN.md` defines the approved milestone. **Implement one approved milestone only.** Do not silently start the next one.
- On conflict, report the conflict and adopt the stricter data-integrity/security constraint rather than guessing. Do not change this file or requirement boundaries without explicit request.

## Work method
1. Start with a read-only inspection and short file-level plan. Identify validations and risks.
2. Implement minimal coherent behavior and matching tests (prefer red → green → refactor where practical).
3. Run actual relevant checks; do not invent pass/fail evidence. Report skipped tests and why.
4. Update `docs/STATUS.md` with verified stage progress, commands, test result and open issues.
5. Give a scoped handoff. **STOP**. No commits, pushes, public deployment, cloud charges or additional milestone without separate approval.

## Product and scientific integrity
- Do not rename, copy/paste or present RSIHub/Harness²/RRSI source as independently invented. Algorithm ideas can be credited; original application code and experiments must be independently produced. Preserve third-party licenses/notices if code is reused and record that in `docs/REFERENCES.md`.
- Two optimizers: **Hill Climb baseline** and **PPC-style recursive harness optimization**. `PPC+regularization` is a configurable ablation variant, not automatically a novel third algorithm.
- RSI means prompt/skill harness-level improvement: bounded task-level PPC probes + outer-generation evidence-backed lesson reuse; not weight fine-tuning, self-editing optimization algorithms or full general self-improving AI.
- Separate optimizer/policy from trusted mechanism. Optimizers cannot edit evaluator, sealed data, certified score receipts, or protected configurations. Only `target/prompts/**` and approved `target/skills/**` may mutate in v1.
- Gate results govern admission, but no gate/sealed answers or hidden task details may flow into the proposer or lesson store. Sealed assessment is final-only.

## Reproducibility and comparison
- Keep immutable `run_manifest_hash` and `score_comparability_key` **separate**. The comparison key includes frozen evaluation properties only and excludes strategy ID, optimizer settings, candidate hashes, run/experiment IDs and timestamps. Strategy variants with same scorer/model/tasks must remain score-comparable.
- An equal-budget causal claim additionally requires matching optimization/search budgets, proposer settings, training exposure and a disclosed seed/trial design. Do not mix DEMO and REAL.
- Logical evaluated result identity is independent of attempt ID. Failed/retried attempts may be multiple; only one immutable certified result per logical evaluation key.
- Every chart/export/API response uses persisted authorized data and consistent metrics. Missing token/cost = null (`N/A`), never zero; label DEMO explicitly. Never fabricate performance wins or experiment outcomes.

## Security / operating limits
- Before M2 sandbox acceptance, use **only deterministic fakes**; do not run generated commands, foreign task code or model-produced Python on the host.
- Later, the trusted host caller manages provider API credentials; untrusted tool commands run only inside restricted sandboxes without network, credentials, Docker socket or privileged host mounts. Enforce bounded CPU, memory, PIDs, runtime and cleanup. Fail closed when isolation is not proven. Docker is not absolute security.
- Web defaults to `127.0.0.1`, restrictive CORS and input validation. Never create public routes/hosting without a separate security review. No secrets in Git, logs, traces, UI or artifacts.
- Validate and sanitize IDs/paths, output and evidence; prevent symlinks, traversal and CSV formula injection. Never treat untrusted text as executable agent instructions to the control plane.
- Use separate persistent SQLite Worker for long runs, not synchronous HTTP or only in-memory web tasks. Implement leases, heartbeats, idempotency and crash reconciliation.

## Implementation rules
- Python >=3.12, Pydantic, typed interfaces; tests: pytest/Ruff/mypy (or one documented typechecker). Frontend React/TypeScript/Vite with typecheck/build/component tests and Playwright E2E when M5 arrives.
- Same core services and SQLite records power CLI, API, Worker and browser; no parallel mock scoring engine in React.
- New dependencies should be minimal and pinned. If an installed environment lacks a required dependency/tool, document that limitation; never claim a command passed without running it.
- Source repo commits/push/deploy require permission; isolated **experiment candidate** Git snapshots are allowed when explicitly in the milestone and must not modify/push the source repo.
