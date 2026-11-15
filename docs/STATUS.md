# EvoAgent — 验收进度

**当前结论：M1 最终审核通过（2026-11-15）。** M0 已验收并提交至 GitHub；M1 的确定性 Hill Climb、SQLite、CLI、恢复和隔离验收均已完成。本文件记录真实命令结果。M2 尚未开始。

| 里程碑 | 状态 | 验收证据 |
|---|---|---|
| M0 | 验收通过 | pytest 15 项通过；Ruff、mypy、compileall 均通过 |
| M1 | 验收通过 | 32 项测试通过。Ruff、MyPy、compileall、git diff --check 通过。DEMO 生成 Accepted/Rejected 版本，SQLite 中有 5 个 attempt 和 5 条唯一认证结果。 |
| M2 | 未开始 | — |
| M3 | 未开始 | — |
| M4 | 未开始 | — |
| M5a | 未开始 | — |
| M5b | 未开始 | — |
| M6 | 未开始 | — |
| M7 | 未开始 | — |

## M0 交付

- **新增：** pyproject.toml、.gitignore、evoagent/__init__.py、evoagent/core/__init__.py、evoagent/core/contracts.py、evoagent/core/config.py、evoagent/core/hashing.py、evoagent/fixtures.py、configs/demo.yaml、tests/test_config.py、tests/test_hashing.py。
- **更新：** README.md 和本文件。
- **契约：** 不可变 Pydantic 模型覆盖实验配置、策略选项、预算、数据集/任务 fixture、冻结评测属性、run manifest、candidate、task result、evaluation attempt/certified evaluation、trace event 和 job。
- **边界校验：** 使用 yaml.safe_load；只接受注册的策略、目标和 local-demo-v1 数据集；拒绝空数据集、重复 task ID、未知/无效 role、不安全 mutation path；普通实验只用 gate 做认证，sealed 仅保留给最终评估。预算包含 generation、attempt、wall-time、token 上限；PPC 至少需要 2 个 probe、train fixture，以及覆盖 baseline、probes 和 gate candidate 的 attempt 预算。
- **哈希：** canonical JSON schema 为 evoagent.canonical-json.v1。对象键排序，字符串/键规范到 Unicode NFC，数组保留顺序，整数值浮点统一为整数；拒绝非有限数字和 NFC 后重名的对象键。score_comparability_key 只接受 FrozenEvaluationContract，该模型不包含 run/candidate/experiment ID 或时间戳。run_manifest_hash 另含 strategy、target、run seed、proposer profile、数据集 digest 和预算。
- **范围：** 未添加 Engine、CLI、Web、API、数据库、Docker、benchmark 下载或 provider 调用；没有执行 candidate/generated code。fixture 只保存确定性描述与结果。

## 实际命令与结果

环境：Python 3.14.6；项目本地 .venv 安装 Pydantic 2.13.4、PyYAML 6.0.3、pytest 8.4.2、Ruff 0.14.3、mypy 1.18.2、types-PyYAML 6.0.12.20261111。

| 命令 | 结果 |
|---|---|
| .\.venv\Scripts\python.exe -m pip install -e ".[dev]" --index-url https://pypi.org/simple | PASS — editable EvoAgent 与全部固定运行/开发依赖安装成功 |
| python -m pytest -q | PASS — 15 passed |
| python -m ruff check . | PASS — All checks passed |
| python -m mypy evoagent | PASS — Success: no issues found in 6 source files |
| python -m compileall -q evoagent | PASS — exit code 0，无错误输出 |
| git status --short --branch --untracked-files=all | PASS — M0 验收当时仓库已初始化，尚无 commit、无暂存文件；后续在独立授权任务中创建了下方记录的 M0 初始提交 |

安装时，默认配置的清华 PyPI 镜像对 setuptools 返回“无可用版本”。README 的安装命令因此明确使用官方 PyPI 索引；按此命令在本地 .venv 安装成功。mypy 首次发现 PyYAML 缺少类型存根，已将固定版 types-PyYAML 加入 dev 依赖并重装。Ruff 首次发现导入排序和旧式 TypeAlias，已修复。以上修复后四项验收命令全部重跑并通过。

## M1 交付

- 新增：evoagent/core/engine.py、evoagent/core/engine_contracts.py、evoagent/analysis.py、evoagent/strategies/hill_climb.py、evoagent/evaluation/fake.py、evoagent/storage/sqlite_store.py、evoagent/cli.py、evoagent/__main__.py，以及 engine/CLI 测试。
- 更新：evoagent/core/config.py、evoagent/core/contracts.py、pyproject.toml、.gitignore、README.md 和本状态文档。
- 状态机：INITIALIZED → BASELINING → ANALYZING → PROPOSING → VALIDATING → EVALUATING → DECIDING → RECORDED → NEXT_GENERATION，并支持 INTERRUPTED 恢复、FAILED 与 COMPLETED 终态。SQLite 状态事件带 run 级 trace ID。
- 持久化：SQLite schema v4，支持从 v1、v2、v3 迁移，记录实验定义/检查点、候选快照、EvaluationAttempt、CertifiedEvaluation 和状态事件。认证表以逻辑 evaluation key 为主键；DB trigger 阻止认证结果被更新、删除或通过 INSERT OR REPLACE 替换，并要求来源 attempt 已完成且与认证对应。相同候选树共用一条认证记录，两个候选均可查看已认证分数。key 由候选树摘要、冻结评测契约摘要、role、evaluation seed 和 experiment run scope 构成，不包含 attempt ID。
- 策略与信任边界：Hill Climb 只有一个活动 frontier。StrategyContext 只含父版本的内容/身份、公开训练任务摘要和 train 结果；父版本的 Gate 分数/准入状态不会传入策略。策略不可访问数据集 fixture 标签；可信 fake evaluator 才读取 fixture 标签。Sealed 任务不评测。没有执行候选代码、shell 命令或 provider 请求。
- 准入：仅当候选 Gate pass rate 严格高于当前 frontier 时晋升；确定性 DEMO 基线分数为 0.5，第一代候选为 1.0（Accepted），第二代候选为 0.0（Rejected）。这些是合成 fixture 行为，不代表实际编码性能提升。
- 预算：max_attempts 计入所有角色评测 attempt，包括失败与重试。Hill Climb 配置至少需要 2 + max_generations × max_candidate_variants + max(0, max_generations − 1) 次，分别覆盖 train/gate baseline、每代所有候选的 Gate 评测和代际 train refresh。重试消耗额外剩余槽；下一次 attempt 前检查硬上限，预算用尽则失败关闭。多候选数受 max_candidate_variants 限定。
- CLI：python -m evoagent demo、run、resume、list、show；CLI 与同一个 Engine/SQLite store 交互。

## M1 最终审核命令与结果

环境为 Linux、Python 3.12.14，使用 pyproject.toml 中固定的运行与开发依赖。审核以 GitHub `review/m1` 的提交 `3e08de7` 为起点，复跑原提交的 29 项测试后，在下述修复版本上重新验收。

| 命令 | 结果 |
|---|---|
| `python -m pytest -q` | PASS，32 passed |
| `python -m ruff check .` | PASS，All checks passed |
| `python -m mypy evoagent` | PASS，17 个源文件通过类型检查 |
| `python -m compileall -q evoagent` | PASS，退出码 0 |
| `git diff --check` | PASS，M0 基线至最终 M1 的完整差异无空白错误 |
| `python -m evoagent demo --db .evoagent/m1-audit-final.sqlite3` | PASS，实验状态为 completed，5 个已完成 attempt 和 5 条唯一认证记录（3 条 Gate、2 条 Train），16 个状态事件共享一个 trace ID |
| 对 DEMO 数据库执行 `PRAGMA integrity_check` 和 `PRAGMA foreign_key_check` | PASS，完整性检查结果为 ok，无外键错误 |

审核修复补齐了中断与恢复的检查点验证、认证及 attempt 的 SQLite 替换保护，以及同一候选树跨候选 ID 的认证读取。增加回归测试覆盖旧 schema 迁移后保留记录、错误状态跳转、重复提案共用认证，以及评测返回无效数据时正确结束 attempt。已有测试继续覆盖中断后复用认证、运行中 attempt 重试、Gate/Sealed 隔离和预算限制。

## Git 与范围边界

M0 初始提交为 `3efe2f814870ad493eef47c165f673e3e237d092`，M1 实现提交为 `3e08de7`。M1 运行生成的 SQLite 文件在 Git 忽略的 `.evoagent/` 目录中。

## 下一里程碑（仅摘要）

M2 计划实现更完整的评测信任边界、候选 Git 快照和安全限制执行器。M1 未实现 Docker sandbox、Git candidate snapshots、Web/API、PPC、真实 LLM 或外部 benchmark，也没有进入 M2。
