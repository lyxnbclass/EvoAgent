# First Codex task — implement M0 ONLY

You are working in the root of a new **EvoAgent** repository. This is an independent Python + React/TypeScript **Coding Agent harness-level RSI and web-based strategy evaluation** project. The FINAL v1 must have a real browser console, but this task is ONLY **M0: core contracts and scaffold**.

**First read completely:** `AGENTS.md`, `README.md`, `PRD.md`, `TECHNICAL_DESIGN.md`, `PLAN.md`, `API_CONTRACT.md`, `UI_SPEC.md`, `QA_CHECKLIST.md`, and `docs/STATUS.md`.

1. Inspect the actual repository tree and local Python environment. Before editing, briefly describe: intended files, selected Python test/type tools, Pydantic model shapes, hash canonicalization strategy, and detected specification conflicts. No need to ask for a second approval for ordinary M0 edits; the user authorizes implementing M0 in this turn.
2. Implement **only M0** in `PLAN.md`:
   - `pyproject.toml`, importable `evoagent/` package, typed Pydantic contracts/config parser, `configs/demo.yaml`, deterministic fixtures, basic tests, and local install/setup instructions.
   - A versioned canonical JSON SHA-256 hashing helper with tests showing key-order invariance; do not hash timestamps/ephemeral identifiers in the score comparability key.
   - Negative validation tests for unknown strategies, unknown targets, empty datasets, duplicate task IDs, invalid roles, negative/overlarge budgets and impossible configs.
   - Preserve separation between per-run manifest hash and evaluation score comparability hash; demonstrate same frozen evaluation but different strategy IDs produce the **same comparison key** and **different run-manifest hashes**.
3. Run the exact M0 checks specified by `PLAN.md`, or identify tooling unavailable and show actual error rather than a fabricated successful test.
4. Update `docs/STATUS.md` with file summary, executed commands/results, design decisions and remaining blockers. Summarize the next milestone, but **DO NOT START M1**.

**Hard limits:** no Web app, API, DB, Docker, benchmark download, provider API call, generated code execution, existing OSS source copy, Git commit/push or deployment at M0. Never write secrets. Stop after a truthful M0 handoff with changed paths and test outputs.
