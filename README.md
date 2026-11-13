# EvoAgent

EvoAgent is an independent, local-first project for evaluating coding-agent harness strategies. The planned v1 product is a working browser console backed by a reproducible evaluation engine. See PRD.md, TECHNICAL_DESIGN.md, and PLAN.md for the approved product and milestone boundaries.

## Implemented

M0 provides immutable Pydantic contracts, safe YAML configuration loading, versioned canonical JSON hashing, and deterministic non-executable fixtures. It does not run experiments. No engine, CLI, API, database, worker, sandbox, or web application is implemented yet.

The score comparability key is computed only from a FrozenEvaluationContract. The per-run manifest separately records strategy, target, budgets, and run seed. For the same frozen evaluation, Hill Climb and PPC therefore share a comparison key while retaining distinct manifest hashes.

## Local setup

Requirements: Python 3.12 or newer.

~~~powershell
python --version
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]" --index-url https://pypi.org/simple
~~~

On macOS or Linux, use python3 --version and python3 -m venv .venv, then source .venv/bin/activate.

## M0 checks

~~~powershell
python -m pytest -q
python -m ruff check .
python -m mypy evoagent
python -m compileall -q evoagent
~~~

The example config is configs/demo.yaml. Loading it validates typed data; it does not start a run or execute task code. Missing usage values in future records remain nullable, not zero.

## Project documents

- PRD.md: product scope and v1 acceptance criteria
- TECHNICAL_DESIGN.md: architecture, contracts, persistence, and safety boundaries
- PLAN.md: milestone sequence and acceptance gates
- API_CONTRACT.md and UI_SPEC.md: future API and browser behavior
- QA_CHECKLIST.md: verification targets
- AGENTS.md: repository implementation constraints
- docs/STATUS.md: verified progress and actual command results
- docs/REFERENCES.md: prior art and attribution

The final browser console is mandatory for v1. DEMO must eventually pass through the same engine and persisted records as other clients; M0 fixtures are only contract/test inputs and are not a mock scoring engine.
