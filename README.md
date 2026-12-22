# EvoAgent

EvoAgent is an independent, local-first project for evaluating coding-agent harness strategies. The final v1 deliverable is a working browser console backed by a reproducible evaluation engine. See PRD.md, TECHNICAL_DESIGN.md, and PLAN.md for the product and milestone boundaries.

## Implemented (M0–M7 v1 release)

- **M0:** Immutable Pydantic contracts, safe YAML configuration loading, versioned canonical JSON hashing (`run_manifest_hash` separated from evaluation-only `score_comparability_key`), and deterministic non-executable fixtures.
- **M1:** Persistent deterministic Hill Climb engine, explicit state transitions, SQLite event log, immutable logical evaluation receipts, bounded retries, recovery, and CLI. DEMO outcomes are synthetic fixture behavior, not coding-task performance evidence.
- **M2:** Frozen `train`/`gate`/`sealed` splits, isolated candidate Git snapshots, strict allowlisted mutation paths (`target/prompts/**` and approved `target/skills/**`), symlink/reparse-point fail-closed checks, and a restricted Docker sandbox (`sandbox-smoke`).
- **M3:** Structured Train-only PPC probes, deterministic failure categories, behavior comparison and composition, and a persistent trace-backed lesson store. Later generations retrieve earlier Train lessons; composed candidates enter the same frozen Gate scorer and immutable certification path as Hill Climb. Gate labels and Sealed tasks are never exposed to strategies or lessons.
- **M4:** Regularization ablation (`ppc+regularization`, a configurable PPC filter variant with file/line caps and exact diff dedup — not a third algorithm), hard attempt/wall-time/token budgets, explicit unknown-usage reserve/stop accounting (`null`/`N/A`, never zero), and Train-search vs Gate-final spend separation.
- **M5a–M5b:** Loopback FastAPI (`127.0.0.1`), durable SQLite job queue with leases/heartbeats/idempotency/crash recovery, React/TypeScript/Vite browser console (`/experiments`, `/experiments/new`, `/experiments/:id`, `/compare`, `/lineage/:id`), JSON/CSV exports with CSV formula escaping, bilingual EN/ZH UI, and Playwright E2E coverage.
- **M6:** Opt-in REAL evaluation (`EVOAGENT_ALLOW_REAL=0` by default) under `model-generated-shared-context-v2`, Frozen Source Bundle / Evaluation Identity v4 / RunManifest v5, isolated `python -I` frozen-ZIP worker execution, pinned Docker scoring, and read-only `audit-score` offline replay. On 2026-12-20, Phase B v7 completed the formal three-configuration REAL comparison (`deepseek-flash` / `date-parse-v1`: 12/12 provider requests succeeded, 15/15 attempts completed, 8,155/30,720 budgeted tokens consumed, `cost_usd=null`, 11/11 offline Docker replays `consistent`). All three arms hit a `1.0/1.0` ceiling effect on `date-parse-v1` and retained baseline, so no algorithm superiority or performance gain is claimed.
- **M7 (2026-12-22):** Final release validation passed offline with `EVOAGENT_ALLOW_REAL=0`: `compileall`, `ruff`, `mypy` (43 files), `git diff --check`, awake single-shot `pytest` (`284 passed, 0 failed, 2 skipped, 1 warning`), web `typecheck`/`vitest` (8/8)/`build`, and vanilla Playwright E2E (`1 passed / 0 failed / 0 skipped`, decoupled from `.evoagent/` via `EVOAGENT_E2E_DIR` / `os.tmpdir()`) with real Edge Chromium screenshots archived outside `.evoagent/`. See `docs/STATUS.md` and `QA_CHECKLIST.md`.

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

## Interactive browser DEMO (clean checkout)

The React browser console uses the same Engine and SQLite records as the API and worker, with `EVOAGENT_ALLOW_REAL=0` by default and no external API credentials required. From a clean checkout, start the API, worker, and Vite dev server in three separate PowerShell terminals using the same database path:

~~~powershell
$env:EVOAGENT_ALLOW_REAL = "0"
$env:EVOAGENT_DB = ".evoagent\demo-console.sqlite3"
.\.venv\Scripts\python.exe -m uvicorn evoagent.api.app:app --host 127.0.0.1 --port 8000
~~~

~~~powershell
$env:EVOAGENT_ALLOW_REAL = "0"
.\.venv\Scripts\python.exe -m evoagent.worker --db .evoagent\demo-console.sqlite3
~~~

~~~powershell
npm --prefix web ci
npm --prefix web run dev
~~~

Open `http://127.0.0.1:5173/experiments`. The Vite server proxies `/api/v1` to `http://127.0.0.1:8000`. Use **New experiment** to create and start deterministic Hill Climb, PPC, or PPC+regularization DEMO runs, inspect candidate lineage and Train lessons, compare compatible runs, and export JSON/CSV reports. (You can also pre-populate a three-configuration DEMO database with `.\.venv\Scripts\python.exe -m evoagent ablation-demo --db .evoagent\demo-console.sqlite3` before starting the API and worker.)

## M1 and M3 budget rules

max_attempts counts every role-specific evaluation attempt, including failed attempts and retries. The configured number of Hill Climb candidate variants is evaluated for every generation; all proposals must fit that cap. Configuration validation reserves at least 2 + max_generations * max_candidate_variants + max(0, max_generations - 1) attempts for the train and gate baseline, all candidate gate evaluations, and one train refresh between generations. Retries consume remaining slots; if none remain, the run fails before starting another evaluation. The deterministic evaluator does not consume or report real token, cost, or wall-time usage.

For PPC, `probe_count` must be at least 2. The validated attempt budget reserves 2 baseline attempts, every generation's Train probes and composed-candidate Gate evaluation, and a Train refresh between generations: `2 + max_generations * (probe_count + 1) + max(0, max_generations - 1)`. Probe scores are behavioral evidence only and never become certified Gate scores.

## Checks

~~~powershell
$env:EVOAGENT_ALLOW_REAL = "0"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy evoagent
.\.venv\Scripts\python.exe -m compileall -q evoagent tests
npm --prefix web run typecheck
npm --prefix web test
npm --prefix web run build
# Playwright E2E writes to os.tmpdir()/evoagent-playwright-e2e by default (never .evoagent/).
# To choose a custom output directory, pass an absolute path via EVOAGENT_E2E_DIR:
# $env:EVOAGENT_E2E_DIR = "$env:TEMP\evoagent-e2e"
npm --prefix web run test:e2e
~~~

## Known limitations

- **Default offline safety:** `EVOAGENT_ALLOW_REAL` defaults to `0` and all web services bind to `127.0.0.1`. Opt-in REAL runs require `--allow-real`, a pinned Docker image digest, and provider credentials supplied strictly via environment variables outside Git/logs/UI.
- **M6 `date-parse-v1` ceiling effect & single-seed scope:** The 2026-12-20 M6 REAL three-arm comparison reached `1.0/1.0` baseline across Hill Climb, PPC, and PPC+regularization, so all arms retained baseline. It validates the reproducible execution/replay pipeline, not algorithmic superiority. Matched resource ceilings do not imply identical training exposure (PPC executes two Train probes vs Hill Climb's three candidate Gate evaluations).
- **Unknown monetary cost (`cost_usd=null`):** No vendor billing API is integrated; unknown cost and token fields remain `null` (`N/A` in UI/exports) and never default to `0`.
- **Non-elevated Windows symlinks:** Two real OS symlink tests skip on non-elevated Windows (`WinError 1314`); deterministic symlink/reparse-point fail-closed tests and elevated junction tests pass.
- **Runtime & tooling boundaries:** Frozen Source Bundle (Identity v4) pins first-party `evoagent/**/*.py` bytes rather than the full OS/Python/Docker image; Docker provides restricted local isolation, not multi-tenant security. `pytest` currently emits one upstream Starlette `BlockingPortal` deprecation warning. When setting `EVOAGENT_E2E_DIR`, use an absolute path because relative paths resolve against the current working directory.

## Attribution and scope

EvoAgent is an independently implemented local-first application for **harness-level** prompt/skill optimization (bounded task-level PPC probes + evidence-backed cross-task lesson reuse), not LLM weight fine-tuning or general self-improving AI. Conceptual influences (RSIHub, Harness², RRSI) and licensing rules for any future code reuse are documented in `docs/REFERENCES.md`.

## Project documents

- `PRD.md`: product scope and v1 acceptance criteria
- `TECHNICAL_DESIGN.md`: architecture, contracts, persistence, and safety boundaries
- `PLAN.md`: milestone sequence and acceptance gates
- `API_CONTRACT.md` and `UI_SPEC.md`: API and browser console contracts
- `QA_CHECKLIST.md`: verified v1 release acceptance checklist
- `AGENTS.md`: repository implementation constraints
- `docs/STATUS.md`: verified milestone progress, actual commands, outputs, and limitations
- `docs/REFERENCES.md`: prior art, attribution, and scientific scope
