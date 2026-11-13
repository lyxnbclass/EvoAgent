# EvoAgent — Web Console UX/UI Specification v1.0 (required for v1)

**Status:** Target design, not implemented. UI data and metrics must come from persisted API records; fixture data must be labeled DEMO.

## 1. Goal and navigation
A local browser app for **running and comparing Agent evolution strategies**. Target routes:
- `/experiments` — experiments index + create action.
- `/experiments/new` — validated configuration form.
- `/experiments/:experimentId` — run overview with progress, logs, metrics and candidate detail.
- `/compare` — strict comparability-aware strategy evaluation.
- `/lineage/:experimentId` — candidate version relationships and evidence.

Responsive desktop-first UI, accessible labels, keyboard navigation, readable status colors with text, loading/empty/error states, and no reliance on color alone.

## 2. Experiments index
- Table columns: created date, experiment name, strategy, dataset/split, model label, current generation, status, latest score, elapsed time.
- Filter by status, dataset and strategy; search experiment ID/name.
- `New experiment` form: named dataset version, model/profile, strategy (HillClimb | PPC), regularization toggle, allowed targets, max generations, token/time/attempt budget, run seed.
- Form shows estimated API cost as **unknown unless price and usage assumptions are available**. Explain that live runs may incur external provider charges.
- Actions: create; start; request cancellation; resume interrupted run; inspect results. Destructive actions require confirmation.

## 3. Run detail
Header: experiment ID + strategy + status + immutable **run manifest hash** + **score comparability key** + DEMO/REAL label. Show current phase and recent transition time.

Cards: current gate score (with split + denominator), accepted generations, tokens consumed (if measured), wall time, evaluation cost (if reliable).

Charts/tabs:
- Per-generation primary score chart with parent/child points; accepted/rejected markers.
- Candidate table: candidate ID, parent, mutation diff summary, verdict, score, token/time, reason.
- Trace events: ordered trace/timeline, tool action summaries, failure category, links to sanitized evidence; show observed facts vs model hypotheses separately.
- Task outcomes: per-task pass/fail/timeout/infra error, regressions and new fixes.
- Job status: stage checkpoint, retries, reason on error; polling status acceptable (2–5 sec); optional SSE later.

Do not display hidden sealed task content, answers or secret prompts to optimization controls.

## 4. Strategy comparison (core resume/demo page)
Selection: at least two completed experiments. Group runs by **score_comparability_key** (the frozen evaluator-only key, not full run-manifest hash) and visibly prevent invalid direct comparisons (different dataset/evaluator/model/settings/metric). Comparisons with different search budgets or train exposure must show a prominent warning and cannot be described as fair equal-budget tests; with `require_equal_budget=true`, server rejects them. Mixed DEMO/REAL runs are always blocked.

Visuals required:
1. Bar chart: pass rate with task count denominator and split label.
2. Line chart: score across generations (with a clear note if generation budgets differ).
3. Scatter or paired table: success rate vs token cost/elapsed time; do not force unavailable points to zero.
4. Per-task matrix: baseline pass/fail, evolved pass/fail; show newly solved vs regressed cases.
5. Summary table: strategy, seed, score, tasks, tokens, runtime, regressions, eval contract hash, run status.
6. Export JSON and CSV matching the rendered values; a manifest explains hashes and unavailable metrics.

Show experimental uncertainty: distinguish one-off run from averaged multiple seeds; do not fabricate error bars or a statistical significance claim.

## 5. Candidate lineage view
- Tree or DAG: version ID -> children, with status, parent, score, exact commit/diff identity.
- Select node to inspect permitted changes and protected evaluation receipt; link to task regressions and evidence.
- Clearly distinguish **generated candidate**, **evaluated**, **accepted** and **rejected**. Never show rejection as an adopted ancestor.

## 6. UI data/error handling
- All API responses validated/typed; timestamps ISO 8601 UTC plus user's local rendering.
- Distinguish `0`, `null`, `not yet measured`, and `not available` in charts.
- On backend unavailable: show retryable error, not blank page.
- On run cancelled: display last persisted stage and resource usage.
- On incompatible comparison: explain exact differing contract keys.
- On multiple long running experiments: single worker queue status; avoid claiming concurrent execution.
- No run should start from a page render; only explicit user action. An experiment with only Hill Climb improvements should not be labeled as proof of two-level RSI; inspect PPC probe and lesson-reuse evidence in trace/run detail.

## 7. Frontend stack and testing
- React + TypeScript + Vite, React Router (or equivalent), fetch query layer, Recharts (or equivalent).
- Frontend typecheck + unit/component tests; Playwright E2E against deterministic backend fixture.
- A reusable typed API client avoids repeated manual JSON handling.

## 8. Acceptance walkthrough (must be demonstrable)
1. Start local backend worker + API + frontend.
2. Open `/experiments/new`; configure HillClimb DEMO with validated fields and click Start.
3. Follow live/periodic progress until completed; view accepted and rejected candidate examples.
4. Create PPC DEMO with the **same frozen evaluation contract**, run it, then open `/compare`.
5. Confirm two strategy records, scores, costs and per-task results match API/SQLite; export CSV/JSON.
6. Open lineage, inspect parent-child nodes and a rejection reason; inspect PPC inner probe traces and at least one reusable train lesson; restart services and confirm history remains.
7. Try comparing a different benchmark version; UI rejects the certified comparison with a clear explanation. Try same evaluation contract but unequal optimization budget: flag as non-equal-budget or reject when equal budget required.

## 9. Stretch features (not required)
- OAuth/login, cloud public hosting, multi-user roles, custom dashboards, LLM-generated report narratives, OO-Harness routing, distributed workers, WebSocket streaming.
