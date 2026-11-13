# Influences, prior art and attribution

EvoAgent is planned as an **independently implemented application** using published methods as conceptual inspiration. Re-using an algorithmic *idea* is different from copying implementation code. When copying or adapting source files, comply with the original licenses, including copyright and NOTICE/attribution requirements; record exactly which files were reused before release.

## Relevant source repositories and ideas
- [RSIHub — simple-agent-lab/RSIHub](https://github.com/simple-agent-lab/RSIHub): evaluator-owned mechanisms, operator/recipe composition, frozen evaluation, Git candidate lineage, reproducible experiments. This is a design reference, not a repository to simply rename.
- [Harness² — google-research/harness2](https://github.com/google-research/harness2): Propose–Probe–Compose within tasks and persistent cross-task harness improvement. EvoAgent's proposed PPC is an **inspired implementation**, not a claim to have invented the original PPC method.
- RRSI (Regularized Recursive Self-Improvement): regularization/overfitting-control motivations. Concrete EvoAgent filter rules and experiment evidence must be described as our implementation, not attributed fabricated research results.
- OO-Harness and Evo²: research context only, not v1 features.

**Scientific scope:** v1 = harness-level RSI with bounded PPC + across-task lessons. No LLM weight training and no claim of a new general RSI algorithm. Citations to papers or repo ideas should be retained in final public README/project write-up.
