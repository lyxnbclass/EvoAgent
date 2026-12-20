# EvoAgent

EvoAgent is an independent, local-first project for evaluating coding-agent harness strategies. The final v1 deliverable is a working browser console backed by a reproducible evaluation engine. See PRD.md, TECHNICAL_DESIGN.md, and PLAN.md for the product and milestone boundaries.

## Implemented

M0 provides immutable Pydantic contracts, safe YAML configuration loading, versioned canonical JSON hashing, and deterministic non-executable fixtures.

M1 adds a persistent deterministic Hill Climb engine, explicit state transitions, a SQLite event log, immutable logical evaluation receipts, bounded retries, recovery, and a CLI. The DEMO produces one accepted candidate and one rejected candidate. It is synthetic fixture behavior, not evidence of coding-task performance. No candidate code, shell command, benchmark, or model API is executed.

M3 adds structured Train-only PPC probes, deterministic failure categories, behavior comparison and composition, plus a persistent trace-backed lesson store. Later generations retrieve earlier Train lessons when proposing probes. The composed candidate goes through the same frozen Gate scorer and immutable certification path as Hill Climb. M3 DEMO uses deterministic fixtures only; its outcomes are not coding-task performance evidence.

Strategies receive public train task descriptors, Train results and Train-derived lessons only. Gate labels remain inside the trusted deterministic evaluator and are used only for admission; Sealed tasks are never exposed to PPC or lessons. Candidate decisions use the persisted gate score. `run_manifest_hash` remains separate from the evaluation-only `score_comparability_key`.

## Local setup

Requirements: Python 3.12 or newer.

~~~powershell
python --version
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]" --index-url https://pypi.org/simple
~~~

On macOS or Linux, use python3 -m venv .venv and source .venv/bin/activate.

## Run the deterministic DEMO

~~~powershell
python -m evoagent demo --db .evoagent/demo.sqlite3
python -m evoagent ppc-demo --db .evoagent/ppc-demo.sqlite3
python -m evoagent list --db .evoagent/demo.sqlite3
python -m evoagent show --experiment-id YOUR_EXPERIMENT_ID --db .evoagent/demo.sqlite3
~~~

The evoagent console command is installed by the editable package as an equivalent entry point. To run a different validated config, use python -m evoagent run --config configs/demo.yaml --db .evoagent/demo.sqlite3. Resume an interrupted run with python -m evoagent resume --experiment-id YOUR_EXPERIMENT_ID --db .evoagent/demo.sqlite3.

The SQLite database and its WAL files are local runtime data and are ignored by Git. The M1 engine is single-process. M5a adds a durable job queue and health-reporting worker; M5b enables that worker to execute queued runs.

## M5b interactive dashboard

The React browser console uses the same Engine and SQLite records as the API and worker. Start the API, worker, and Vite app in three separate PowerShell terminals. Keep the same database path in each command:

~~~powershell
$env:EVOAGENT_DB = ".evoagent\m5b.sqlite3"
.\.venv\Scripts\python.exe -m uvicorn evoagent.api.app:app --host 127.0.0.1 --port 8000
~~~

~~~powershell
.\.venv\Scripts\python.exe -m evoagent.worker --db .evoagent\m5b.sqlite3
~~~

~~~powershell
npm --prefix web ci
npm --prefix web run dev
~~~

Open `http://127.0.0.1:5173/experiments`. The Vite server proxies `/api/v1` to the loopback API. Use **New experiment** to select a registered strategy and dataset, then create and start a DEMO run. Run requests are persisted before the API returns; the worker executes them asynchronously. Run controls support cancellation and checkpoint-based resume. M5a introduced the read-only views, comparison, lineage, and export pages; M5b adds experiment creation and run controls.

## M1 and M3 budget rules

max_attempts counts every role-specific evaluation attempt, including failed attempts and retries. The configured number of Hill Climb candidate variants is evaluated for every generation; all proposals must fit that cap. Configuration validation reserves at least 2 + max_generations * max_candidate_variants + max(0, max_generations - 1) attempts for the train and gate baseline, all candidate gate evaluations, and one train refresh between generations. Retries consume remaining slots; if none remain, the run fails before starting another evaluation. The deterministic evaluator does not consume or report real token, cost, or wall-time usage.

For PPC, `probe_count` must be at least 2. The validated attempt budget reserves 2 baseline attempts, every generation's Train probes and composed-candidate Gate evaluation, and a Train refresh between generations: `2 + max_generations * (probe_count + 1) + max(0, max_generations - 1)`. Probe scores are behavioral evidence only and never become certified Gate scores.

## Checks

~~~powershell
python -m pytest -q
python -m ruff check .
python -m mypy evoagent
python -m compileall -q evoagent
~~~

## Project documents

- PRD.md: product scope and v1 acceptance criteria
- TECHNICAL_DESIGN.md: architecture, contracts, persistence, and safety boundaries
- PLAN.md: milestone sequence and acceptance gates
- API_CONTRACT.md and UI_SPEC.md: future API and browser behavior
- QA_CHECKLIST.md: verification targets
- AGENTS.md: repository implementation constraints
- docs/STATUS.md: verified progress and actual command results
- docs/REFERENCES.md: prior art and attribution

M5a and M5b implement the browser console, API, durable worker, experiment creation, and interactive run controls. On 2026-12-20, M6 Phase B v7 completed the formal three-configuration REAL comparison (Hill Climb, PPC, and PPC+Regularization under the shared Frozen Source Bundle `sha256:a8398d92...`, Evaluation Identity v4, FrozenEvaluationContract v5, and Gate comparison key): 12/12 provider requests succeeded, 15/15 attempts completed, 8,155/30,720 budgeted tokens (26.55%) were consumed (`cost_usd=null`), and 11/11 offline Docker replays passed as consistent; `date-parse-v1` showed a 1.0/1.0 ceiling effect across all three arms (each retained baseline), so no algorithm superiority or performance gain is claimed. M7 has not started. See `docs/STATUS.md` for verified evidence and limitations.
