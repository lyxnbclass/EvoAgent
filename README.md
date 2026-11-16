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

The SQLite database and its WAL files are local runtime data and are ignored by Git. M1 runs in one process with SQLite WAL; it is not a multi-worker queue.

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

The final browser console remains mandatory for v1. It is scheduled for M5; M1 does not implement Web or API components.
