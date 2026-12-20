# EvoAgent — Local Web API Contract v1.0

**Target:** API v1, proposed only. Base path `/api/v1` on `127.0.0.1:8000`.

## Principles
- API is a façade over shared application services and durable records; do not duplicate business logic in routes.
- Return stable IDs, paginated lists and Pydantic-validated envelopes. Use a consistent error shape (`code`, `message`, `details`, `request_id`).
- Long tasks are created as jobs; no long-running synchronous HTTP handler and no reliance only on in-memory FastAPI background tasks.
- Only allow registered datasets and configured mutation targets; no arbitrary disk paths in requests.
- `Idempotency-Key` on job-creating POST operations prevents accidental duplicate start/resume from double clicks; store key + request fingerprint transactionally. Same key+same body returns original operation; same key+different body is a conflict.
- All scores in API include split, success numerator and denominator, measurement status and exact **score-comparability** contract hash. Missing numeric values are `null`.
- Per-task records may include `tool_call_count` and `model_response_digest` for REAL evaluations. These identify a sanitized provider tool action without storing model source, scorer tests, or credentials; unavailable token/cost values stay `null`.
- **Never use a whole experiment/run hash as the strategy `comparison_key`.** It would differ solely due to strategy selection, preventing HC/PPC comparisons. The API must expose both `run_manifest_hash` (per-run audit) and `score_comparability_key` (cross-strategy scoring comparison).

## Endpoints
| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | API + DB/worker health (worker status separate; endpoint is `/api/v1/health`) |
| `GET` | `/strategies` | Registered strategies + JSON schema/options |
| `GET` | `/datasets` | Allowed dataset IDs, revisions, split counts, digest |
| `POST` | `/experiments` | Validate and create immutable experiment definition |
| `GET` | `/experiments` | Paginated/list filters by strategy/status/dataset |
| `GET` | `/experiments/{experiment_id}` | Full experiment metadata, frozen run contract |
| `POST` | `/experiments/{experiment_id}/runs` | Queue run; `202 Accepted`, return job/run IDs |
| `POST` | `/runs/{run_id}/cancel` | Request cooperative cancellation; job state changed durably |
| `POST` | `/runs/{run_id}/resume` | Reconcile/requeue interrupted run, not duplicate it |
| `GET` | `/runs/{run_id}` | Status, phase, metrics summary and timestamps |
| `GET` | `/runs/{run_id}/generations` | Per-generation states and scores |
| `GET` | `/runs/{run_id}/candidates` | Candidate ancestry, verdicts, diff refs |
| `GET` | `/runs/{run_id}/tasks` | Paginated per-task results (non-secret fields only) |
| `GET` | `/runs/{run_id}/events` | Paginated/sanitized timeline events |
| `GET` | `/jobs/{job_id}` | Queued/running/progress/failure, heartbeat/attempt metadata |
| `POST` | `/comparisons` | Validate selected run IDs + compare under matching contract |
| `GET` | `/runs/{run_id}/export?format=json` | Machine-readable manifest and metrics |
| `GET` | `/runs/{run_id}/export?format=csv` | Safe CSV of task/metric records |
| `GET` | `/artifacts/{artifact_id}` | Fetch **only** allowlisted sanitized evidence by opaque ID |

## Example request/response schemas (illustrative, not operational)
**POST** `/experiments`:
```json
{
  "name": "coding-harness-evaluation",
  "dataset_id": "local-demo-v1",
  "model_profile_id": "fake-deterministic-v1",
  "strategy": "ppc",
  "regularization": {"enabled": true, "max_changed_lines": 40},
  "target_id": "approved-coding-agent",
  "budgets": {"max_generations": 3, "max_attempts": 10, "max_wall_seconds": 600, "max_tokens": 30000},
  "seed": 42
}
```

**202 Accepted** `/experiments/{id}/runs`:
```json
{
  "run_id": "run_001",
  "job_id": "job_001",
  "status": "queued",
  "run_manifest_hash": "sha256:<hex>",
  "score_comparability_key": "sha256:<hex>",
  "mode": "DEMO"
}
```

`POST /experiments/{id}/runs` and `POST /runs/{id}/resume` currently have no
request options. Omit the request body or send `{}`; both represent the same
empty request. A non-empty object, JSON `null`, array, or scalar is rejected
with `422 VALIDATION_ERROR`. The idempotency fingerprint covers the operation
and experiment ID, so repeating the key for the same operation and run returns
the original job, while reusing it for another run or operation returns
`409 IDEMPOTENCY_KEY_CONFLICT`.

**POST** `/comparisons`:
```json
{"run_ids": ["run_001", "run_002"], "require_equal_budget": true}
```
Return `409 INCOMPARABLE_CONTRACT` if frozen **evaluation** properties differ, with **which fields differ**. Return `409 UNEQUAL_SEARCH_BUDGET` only when `require_equal_budget=true` and optimization/search budget or train exposure differs. Return `409 MIXED_MODES` if DEMO and REAL are mixed. `422` for invalid arguments, `404` for unknown IDs, `409` for invalid state transitions, `503` for unavailable worker when a new run cannot be accepted.

Comparison response includes `score_comparability_key`, run-manifest hashes, source runs, evaluation role/split, task numerator/denominator, per-task outcomes, optimizer search budgets, costs (nullable), `score_comparable` and `equal_budget_comparison` flags. Same evaluator but mismatched search budgets may be described as a non-equal-budget comparison **only** when requested with `require_equal_budget=false`. API does not fabricate significance/confidence intervals.

## Data/security policies
- Local-only default; production network exposure requires auth, TLS, CORS/CSRF review and a separate threat model.
- Do not expose sealed test content, raw keys, evaluator source, private filesystem layout or unsanitized tool output. Sealed aggregate scores become visible only after a deliberately finalized holdout assessment; never exposed in optimization prompts.
- Reject unknown strategies, unknown datasets, malformed IDs, excessive pagination, unsafe paths, invalid budget values.
- For exports: escape spreadsheet formula-leading cell text (`=`, `+`, `-`, `@`) to avoid CSV injection when opened in spreadsheet software.
- UI reads persisted source-of-truth records; chart calculations use an authoritative metric schema, not hardcoded client formulas. Use explicit `mode: DEMO|REAL`, separate run/worker state, and `null` for unavailable prices and usage.

## Testing contract
Integration tests cover create -> enqueue -> worker -> status -> persisted output -> compare -> export; double-click idempotency; invalid transition; contract mismatch; cancellation/recovery; redaction; protected artifact denial; disabled network/paid APIs in tests.

## Stable logical identities (required tests)
- `evaluation_key = SHA256(versioned_canonical_json(candidate_tree_hash, eval_contract_hash, role, replicate_seed, run_scope))`. Retry/attempt ID is excluded. Database uniqueness enforced; a successful retry attaches one certified record to one key.
- `score_comparability_key = SHA256(versioned_canonical_json(frozen_eval_properties))`; this excludes `strategy`, `regularization`, `experiment_id`, `candidate_hash`, `run_manifest_hash`.
- Demonstrate: HC and PPC experiments with the same frozen evaluator are comparable despite different run-manifest hashes; a changed task digest is rejected. Include a test that DEMO and REAL cannot be compared as if equivalent.
- Every mutation response is either a real persisted new state or a 4xx/5xx error; HTTP handlers never fabricate successful background completion.
