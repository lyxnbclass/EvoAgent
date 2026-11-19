# EvoAgent — 验收进度

**当前结论：M0–M5b 已验收（2026-11-19）。** M5b 完成网页创建实验、幂等异步队列、worker 执行/取消/恢复与浏览器 E2E。后端全量回归 108 passed、1 skipped；Ruff、mypy、compileall、前端 8 项测试、typecheck、生产构建和 Playwright E2E 通过。Edge E2E 实际创建并运行 Hill Climb 与 PPC DEMO，覆盖重复提交、取消/恢复、worker 意外退出/重启、任务结果、策略比较、谱系、JSON/CSV 下载、不兼容评分字段中文提示及 API/worker 重启后的历史记录。M5a 的不兼容比较浏览器场景已补验。所有实验记录均为确定性 DEMO fixture，不代表真实编码性能提升。

| 里程碑 | 状态 | 验收证据 |
|---|---|---|
| M0 | 验收通过 | pytest 15 项通过；Ruff、mypy、compileall 均通过 |
| M1 | 验收通过 | 32 项测试通过。Ruff、MyPy、compileall、git diff --check 通过。DEMO 生成 Accepted/Rejected 版本，SQLite 中有 5 个 attempt 和 5 条唯一认证结果。 |
| M2 | 验收通过 | 全量 pytest 58 passed、2 skipped；Ruff、MyPy、compileall、diff 检查通过。固定容器 smoke 退出码 0，隔离报告通过，清理后无容器残留。真实 symlink 创建受 Windows 权限限制，确定性拒绝测试通过；真实 junction 在提升权限测试中通过。 |
| M3 | 验收通过 | 修复 lesson 必须由匹配的已完成 Train probe attempt 支持，且在读取策略上下文前重验。全量 pytest 64 passed、2 skipped；Ruff、MyPy、compileall、diff 检查通过。独立新库 DEMO：4 个 Train 探针、2 次 Compose、9 个 attempt、5 条唯一认证；两处恢复断点均通过。 |
| M4 | 验收通过 | 在原 M4 验收上补修 wall-time 截止与 token 启动前预检。全量 pytest 84 passed、1 skipped；Ruff、mypy、compileall、diff 检查通过。复测了 1 秒 / 0.4 秒慢评测取消、max_tokens=1 零 attempt、stop/reserve、部分用量、重试恢复、5/6 attempt 对照及过滤开关对照。 |
| M5a | 实现及浏览器验收通过 | 只读 API、SQLite 持久任务轮询/idle worker、四个 React 页面、JSON/CSV 导出已完成。99 passed、1 skipped；Ruff、mypy、compileall、前端 typecheck、6 项页面测试和 build 通过。三策略 DEMO 与 SQLite/API/导出一致；不匹配评分契约返回 `409 INCOMPARABLE_CONTRACT`。详情、谱系、比较和语言切换均有页面验收记录。 |
| M5b | 验收通过 | M5b API、worker 和网页交互已分批提交；108 passed、1 skipped，Ruff/mypy/compileall、Vitest 8 项、typecheck、build、Playwright E2E 均通过。详见下方 M5b 验收记录。 |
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

## M2 实现与验收状态

- **候选快照：** 通常每个实验在数据库目录旁的 `.cand/<experiment-id>/` 独立 Git 仓库保存候选树；Windows 数据库路径过长时，改用 `LOCALAPPDATA/EvoAgent/<数据库路径摘要>/<experiment-id>`，避免 Git 子进程工作目录越过 Windows 路径限制，并在相同数据库和本机用户数据目录下保持可恢复。Git 命令启用 `core.longpaths`。候选记录父提交、树 ID、实际变更路径及 diff SHA-256；SQLite 保存独立的不可变 Git 收据（schema v6），并持久化最终冻结与 Sealed 授权记录。Git 子进程不读取用户/系统 Git 配置，并在发现非空或重解析点钩子目录时失败关闭。源仓库不会被候选提交修改。
- **变更边界：** 评测前按父候选与新候选的内容计算真实差异，并复核 Git 暂存区/提交后的实际 diff。只接受配置明确允许的 `target/prompts/**` 与具名 `target/skills/<name>/**`；拒绝越界、空 diff、路径遍历、大小写碰撞、Windows 保留设备名/非法字符、符号链接、junction/reparse point、非普通文件和硬链接。
- **评测数据：** Run manifest v2 固化 train、gate、sealed 各自的任务数与内容摘要；split 变化进入 run manifest，而不会把 train/sealed 泄漏到 gate 的 `score_comparability_key`。策略只接收去掉期望标签的 train 反馈，Gate 仅由可信评测器用于准入。Sealed 只对已完成实验的 Accepted Gate-certified frontier 开放：可信服务从 SQLite 读取准入、冻结和授权记录，重新核验候选 Git commit、父提交、树和真实 diff 后才返回数据；普通评测入口仍拒绝 Sealed。自造内存凭据、未持久化授权、虚假或错配的 Git 收据均有拒绝测试。
- **Docker 边界：** 新增 `sandbox-smoke`，只运行固定无害探针，不接受任意用户命令。容器请求显式固定到已核验的本机端点：Windows 本机 Docker npipe 可接受，远端 TCP 和远端 npipe 均拒绝；禁网络、无挂载、非 root、只读根文件系统、丢弃 capabilities、禁提权，并对 CPU、内存、PID、运行时间和临时可写目录设限；容器退出后强制清理。Docker 不可用时失败关闭，没有宿主机执行回退，也没有开启真实任务代码执行。
- **实际容器验收：通过。** Codex 默认沙箱访问本机 npipe 时被拒绝（`permission denied`）；在获准的本机执行上下文中，`docker version` 成功并报告 Docker Desktop 4.92.0、Engine 29.8.0、context `desktop-linux`、linux/amd64。按仓库文档运行固定无害 `sandbox-smoke`，命令退出码为 **0**。报告确认 UID 65532（非 root）、有效 capabilities 为 0、`no_new_privs=true`、根文件系统只读、受限 tmpfs 可写、网络不可用、Docker socket 不可见、内存上限 128 MiB、PID 上限 16、CPU 上限 0.5。清理检查 `docker ps -a --filter name=evoagent-smoke-` 退出码为 **0** 且无匹配容器，确认 smoke 容器已删除。没有宿主机回退。

### M2 实际命令与结果

本轮环境为 Windows、Python 3.14.6；全套 Python 检查使用仓库 `.venv`。未带 `.venv` 的全局 `python -m pytest` 不含 pytest，因此不是验收运行环境。

| 命令 | 结果 |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q -rs` | PASS — 58 passed、2 skipped，324.50 秒。默认权限下真实 symlink 测试因 Windows `WinError 1314` 跳过，真实 junction 测试因 `Access is denied` 跳过；确定性 symlink-mode 与直接覆盖 `FILE_ATTRIBUTE_REPARSE_POINT` 分支的模拟测试通过。获准提升权限后单独重跑：真实 junction 测试通过，真实 symlink 测试仍因 `WinError 1314` 跳过。 |
| `.\.venv\Scripts\python.exe -m ruff check .` | PASS — All checks passed |
| `.\.venv\Scripts\python.exe -m mypy evoagent` | PASS — 23 个源文件无类型问题 |
| `.\.venv\Scripts\python.exe -m compileall -q evoagent` | PASS — 退出码 0 |
| `git -c core.fsmonitor=false diff --check 4339aa7` | PASS — 无空白错误 |
| 长路径修复前对照：旧布局 `git -C <数据库目录>/.cand/<experiment-id> init`，数据库路径长 291 字符 | REPRODUCED — Git 返回 `Filename too long` |
| 修复后：`.\.venv\Scripts\python.exe -m evoagent demo --db <同一 291 字符临时数据库路径>` | PASS — CLI DEMO 完成；SQLite 状态 `completed`，5/5 attempts 为 `completed`，5 条认证记录且 5 个 evaluation key 唯一。候选仓库使用数据库路径摘要确定的短本机用户数据目录。 |
| 默认沙箱的 `docker version` | BLOCKED — 退出码 1，访问本机 npipe 返回 `permission denied`。获准提升权限后同命令 PASS — Docker Desktop 4.92.0，Engine 29.8.0，context `desktop-linux`，linux/amd64。 |
| `docker pull python:3.12-slim-bookworm` | PASS — 下载文档指定镜像，digest `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`。 |
| 首次固定 fixture 调用 | FAIL — 退出码 1；原始 Docker 拒绝 `--pid=private`（`invalid PID mode`）。修复后重跑。 |
| 修复后：`.\.venv\Scripts\python.exe -m evoagent sandbox-smoke --image python:3.12-slim-bookworm` | PASS — 实际容器命令退出码 0；uid=65532、cap_eff=0、no_new_privs=true、rootfs_read_only=true、tmpfs_writable=true、network_blocked=true、docker_socket_visible=false、memory=134217728、pids=16、cpu=0.5。 |
| `docker ps -a --filter name=evoagent-smoke-` | PASS — 清理核验退出码 0，无匹配容器；smoke 自动清理完成，无残留。 |

### 本轮修复

- **Docker 端点：** Windows 本机 `npipe:////./pipe/<pipe-name>` 被接受；远端 npipe 和 TCP 被拒绝，均有回归测试。
- **Sealed 授权：** SQLite schema 升至 v6，冻结与授权记录不可替换、更新或删除。Sealed 访问依赖持久化 Gate 准入、冻结和授权、完成态最终 frontier，以及再次核验通过的 Git 收据；普通评测入口拒绝 Sealed。
- **Windows 长路径：** 保留短数据库路径下数据库旁候选仓库布局；过长数据库路径改用本机用户数据目录中的确定性仓库位置。旧布局在同一长路径上复现 `Filename too long`，修复后 CLI DEMO 完整结束并核实 5 个完成 attempt 和 5 条唯一认证记录。
- **Reparse point：** 自动化测试直接覆盖 `FILE_ATTRIBUTE_REPARSE_POINT` 分支并通过。真实 symlink 与 junction 分开记录：symlink 因 `WinError 1314` 在默认及提升权限执行中均未能创建，故为跳过；junction 默认权限下因 `Access is denied` 跳过，提升权限后实际创建并通过。PLAN.md 的 M2 Gate 要求安全负向测试；QA_CHECKLIST.md 要求 symlink traversal fail-closed。仓库测试已确定性验证 symlink 拒绝分支，并直接验证 Windows reparse-point 分支，真实 junction 也验证通过。两份验收文档没有把“必须能创建真实 symlink”列为结项门槛，因此这一权限限制已披露但不阻断 M2 结项。
- **M1 回归：** 全量测试通过 v4→v5→v6 迁移与既有收据保留、认证幂等、中断恢复、Hill Climb frontier 保持；实际 CLI DEMO 完成 5 个 attempt 并写入 5 条唯一认证记录。

**M2 最终结论：** 代码复审通过；固定 fixture 容器 smoke 已在 Codex 可连接本机 Docker 引擎的获准执行上下文中通过，隔离属性与清理结果均有实际证据，M2 整体验收通过。真实 symlink 因 Windows `WinError 1314` 未能执行，作为环境限制记录；确定性 symlink/reparse-point 拒绝测试通过，真实 junction 提升权限后通过。M2 未执行真实 LLM、外部 benchmark 或任何用户/模型生成命令；M3 的 PPC 验证继续使用确定性 fixtures。

## M3 实现与验收

- **结构化轨迹：** 新增持久化 `TraceEvent` 记录，包含阶段、任务/候选/attempt 身份、来源 provenance、事实分类、证据摘要、耗时，以及可空的 token/cost。未知 usage 保持 `null`，CLI 显示 `N/A`。确定性失败分类把 pass、behavioral failure、timeout、infrastructure error 映射为事实，不生成假设。
- **PPC 状态流：** Engine 在 `PROPOSING → PROBING → COMPOSING → VALIDATING → EVALUATING` 中持久化每个阶段。每代依据 `probe_count`（范围 2–10）生成 Train 探针；执行前验证变更白名单并保存 M2 Git 快照。探针使用 Train 评测 attempt，记录行为与结果比较，探针本身不接受 Gate 认证。Compose 只产生一个新 Harness 候选，之后复用原有 `_certify` 冻结 Gate 评分与不可变收据路径。
- **Lesson 持久化隔离修复：** `PPCProbeEvidence.lesson_summary` 从探针结果生成摘要。`save_trace_events` 按实验冻结配置确认 task ID 属于 Train，并要求执行轨迹引用已完成的 Train attempt；attempt、候选及轨迹的实验、候选、代次必须匹配，任务结果必须覆盖冻结 Train 集合。逐任务轨迹中的结果摘要、失败分类、事实和用量也要与 attempt 结果一致。没有 attempt 的提案/流程事件可以保存，但不能充当执行证据。`save_train_lesson` 从通过验证的 probe 中重新选胜者并校验 lesson 的结论、摘要、任务和证据轨迹；`list_train_lessons` 读取时再次验证，无效历史 lesson 不进入策略上下文。
- **恢复与 schema：** 回归测试覆盖 probe 已落库后和 lesson 已落库后中断；恢复跳过已完成 probe、保持单条 lesson 与认证。该修复没有新增 SQLite schema 版本；M3 使用的 schema v8 迁移测试将旧 schema v1–v7 升级，并核对已有认证、attempt 与状态事件保留不变。
- **隔离与认证验证：** 回归测试拒绝 Gate/Sealed task 被误标 Train、缺失 attempt、错配实验/候选/代次、伪造任务结果摘要、伪造 lesson 摘要/结论，以及将提案事件用作 lesson 证据；也验证合法 Train lesson 保存、读回并被下一代复用。策略上下文、轨迹和 lesson 不含 Gate/Sealed task ID 或标签；只有 Compose 候选进入与 Hill Climb 共用的冻结 Gate 认证路径。Hill Climb 与 PPC 使用同一冻结评估契约时，`score_comparability_key` 相同。
- **有/无 lesson 对照：** 在相同第二代输入下，带 lesson 的探针行为顺序为 `improve → regress`，去掉 lesson 后为 `regress → improve`；第一条候选文件内容也不同。差异由已验证 lesson 改变提案顺序和候选内容标记产生。
- **独立 M3 DEMO：** `.evoagent/m3-fix-acceptance-venv-20261116.sqlite3`，实验 `experiment-7751a96c03f54d1db1867000397dfaa0` 完成。每代 2 个 Train probe，共 4 个；2 个 Compose；attempt 为 6 个 Train + 3 个 Gate；认证为 2 个 Train + 3 个 Gate，按 evaluation key 共 5 条唯一记录。两条 lesson 的证据分别回指同实验、同候选、同代次的已完成 Train attempt；第二代两个提案都记录读取第一代 lesson。SQLite `integrity_check=ok`。DEMO 未报告 token/cost，显示为 `N/A`；分数是确定性 fixture 行为，不是实际性能结论。

### M3 实际验证命令与结果

环境：Windows、仓库 `.venv`、Python 3.14.6。

| 命令 | 结果 |
|---|---|
| `\.venv\Scripts\python.exe -m pytest -q -rs` | PASS — 64 passed、2 skipped，524.19 秒。跳过项：真实 symlink 创建返回 `[WinError 1314]`；junction 创建返回 `Access is denied`。确定性 symlink 拒绝及 reparse-point 测试通过。 |
| `\.venv\Scripts\python.exe -m ruff check .` | PASS — All checks passed |
| `\.venv\Scripts\python.exe -m mypy evoagent` | PASS — 24 个源文件无类型问题 |
| `\.venv\Scripts\python.exe -m compileall -q evoagent tests` | PASS — 退出码 0，覆盖新增策略与测试文件 |
| `git -c core.fsmonitor=false diff --check` + 未跟踪 Python 文件尾随空白扫描 | PASS — 跟踪 diff 无空白错误；新增 `evoagent/strategies/ppc.py`、`tests/test_ppc.py` 无尾随空白 |
| `\.venv\Scripts\python.exe -m evoagent ppc-demo --db .evoagent\m3-prepush-verification-20261116.sqlite3` | PASS — 两代完成，4 个 Train 探针、2 条 lesson（第二代两次提案复用 lesson）、9 个 attempt、5 条认证结果；usage 为 `N/A`。 |

**系统临时目录复现记录：** 在 `%TEMP%\evoagent-m3-tmp-repro-75efd89e5d8c4a7c8beb22a4d499e4d5\ppc-demo.sqlite3` 执行时，候选 Git 仓库 `git init` 失败；原始错误为 `CandidateSnapshotError: Git candidate snapshot operation was rejected`（`evoagent/storage/candidate_git.py:677`，退出码 1），同类系统临时路径再次运行可复现。之后读取失败库还出现 `sqlite3.OperationalError: unable to open database file`，因此不采信该库的计数。改用上表仓库支持路径后 DEMO 成功；当前限制仅记录为本机系统临时目录路径下的 Git 初始化失败，未推断其更底层原因。

**M3 结论：** PLAN.md 的 M3 Gate 已验证，lesson 持久化来源隔离修复及恢复验证通过。M3 使用确定性 harness-level Propose–Probe–Compose；本轮没有实现 M4 正则化、资源预算强制，也没有实现 API/Web/Worker 或真实模型执行。Windows 无法创建真实 symlink/junction 的限制已如实披露，确定性安全拒绝用例通过。

## M4 实现与验收

- **正则化消融：** PPC 配置可启用 `max_changed_files`、`max_changed_lines` 和精确 diff 去重；普通 PPC 不启用这些过滤。候选变更在 Gate 评测前校验，按路径、旧内容和新内容的精确字节计算 SHA-256 fingerprint。已见过的相同 diff、超出文件/行数上限、以及不安全变更都会被拒绝，并将可追溯原因保存在候选记录中；被过滤候选不进入 Gate 认证。
- **预算机制：** 在创建 attempt 和调用 evaluator 前检查 token、wall-time、attempt 与 generation 预算。评测器可提供本次预算用量上界；否则 `reserve` 按每个可能缺失的 input/output 字段计入预算，`stop` 在没有上界时于启动前拒绝。默认策略为 `reserve`，每个未知字段预留 1,024 tokens。reserve 只参与预算核算，实测缺失值仍显示 `N/A`。失败重试各占一个 attempt 和一笔相应预算；已完成 attempt 从 SQLite 复用，恢复不会重复创建探针或再次扣同一 attempt。
- **wall-time 截止：** 启动每次评测前，以已持久化 attempt 用量计算剩余秒数并传入独立 evaluator worker。worker 自带截止 watchdog；超时时父进程终止并回收 worker，将 attempt 记为失败且不生成认证。1 秒上限、每次 sleep 0.4 秒的复测启动 3 个 attempt：前 2 个完成，第 3 个超时失败，没有第三条认证。
- **开销归一：** summary 将 Train 评测记录为 search 开销、Gate 评测记录为 final evaluation 开销，分别报告 attempts、wall time、input/output tokens、reserve 和 cost；全局预算使用量汇总两类。DEMOs 的 token/cost 原始字段缺失，因此显示 `N/A`，预算只计显式 reserve。
- **评分与 M3 保持：** Hill Climb、PPC、PPC+regularization 继续走同一个冻结 Gate scorer。对照 DEMO 的 `score_comparability_key` 相同，run manifest hash 各不相同。M3 恢复断点、Train lesson 来源/证据验证和认证幂等测试均包含在本轮全量回归中；M4 未改变这些边界。
- **三配置 DEMO：** `.evoagent/m4-repair-ablation.sqlite3` 中三个实验均完成：Hill Climb 5 attempts / 5 certified evaluations，PPC 9 / 5，PPC+regularization 9 / 5。三者共享 score key `sha256:4722954b1ffbd218d52c30480e6a2fdbf3edded5fd35c0cc8b48d1e147d05b1f`，run manifest hashes 不同。SQLite `PRAGMA integrity_check` 返回 `ok`，共有 3 个 experiment、23 个 attempts、15 条 certifications；Train/Gate 分桶及 reserve 与缺失用量均按预期显示。
- **过滤开关对照：** 同一父版本、数据集、seed、预算、候选序列下，两个 PPC 实验都完成 6 个 Train probe（含 baseline 共 7 个 Train attempts）。关闭过滤时 Gate 实际 attempt 为 3（含 baseline）；启用过滤时为 2。启用组将 generation 2 精确重复 diff 和 generation 3 超过 2 行上限的候选写为 INVALID，原因分别包含 `exact duplicate diff` 和 `max_changed_lines exceeded`；合法 generation 1 改动仍进入 Gate。未过滤组对 generation 2 的同树候选复用既有认证，所以重复过滤本身没有再减少一次物理 Gate 调用；少掉的 1 次实际调用来自超限候选。
- **报告预算对照：** CLI summary 展示 `max_tokens`、`max_wall_seconds`、`max_attempts`、`max_generations`、未知用量策略与 reserve。三配置 DEMO 报告“Gate scores comparable: yes / Search budgets identical: yes”。另以 `max_attempts=5` 与 `6` 运行对照，两者 comparability key 相同，CLI 报告预算不同。

### M4 实际验证命令与结果

环境：Windows、仓库 `.venv`、Python 3.14.6。

| 命令 | 结果 |
|---|---|
| `\.venv\Scripts\python.exe -m pytest -q -rs --junitxml=.evoagent\m4-repair-pytest.xml` | PASS — 84 passed、1 skipped，651.66 秒。唯一跳过：Windows `[WinError 1314]` 无法创建真实 symlink；M2 确定性拒绝用例通过。JUnit 报告保存在新文件 `.evoagent/m4-repair-pytest.xml`。 |
| `\.venv\Scripts\python.exe -m ruff check .` | PASS — All checks passed |
| `\.venv\Scripts\python.exe -m mypy evoagent` | PASS — 26 个源文件无类型问题 |
| `\.venv\Scripts\python.exe -m compileall -q evoagent tests` | PASS — 退出码 0 |
| `git -c core.fsmonitor=false diff --check` | PASS — 无空白错误 |
| `\.venv\Scripts\python.exe -m evoagent ablation-demo --db .evoagent\m4-repair-ablation.sqlite3` | PASS — 三配置均完成；Gate 分数可比、预算相同；共享 score key、run manifest 各异；SQLite integrity check 为 `ok`。 |
| `\.venv\Scripts\python.exe -m pytest tests/test_m4.py::M4RegularizationTests::test_filter_toggle_uses_same_inputs_and_reduces_gate_attempts -q` | PASS — 1 passed；Train probes 6/6、Train attempts 7/7、Gate attempts 3/2，超限与重复候选拒绝原因落库。 |

**限制：** deadline 能终止并回收 evaluator worker 本身；当前执行器不对 evaluator 另外创建的子进程建立 Windows Job Object / 进程树约束。M4 只运行不会创建子进程的确定性 fixture，不能据此声称未来任意 evaluator 或真实任务的子进程也能被一并清理；真实任务执行仍未启用。Windows symlink 用例仍因权限被跳过。

**M4 结论：** PLAN.md 的 M4 Gate 已复测通过。此轮只处理 M4 预算与报告，不开始 M5 API/Web/Worker，也不执行真实模型或生成代码。确定性 DEMO 只证明状态机、过滤器、预算与持久化记录行为，不构成性能提升结论。

## M5a 实现与验收

- **只读 API：** FastAPI 从现有 Engine/SQLite 领域记录构建实验列表与详情、run、代次、候选、Train/Gate 任务、Train 轨迹、比较及 JSON/CSV 导出。Gate 分数从认证任务结果统一汇总；`run_manifest_hash` 与 evaluation-only `score_comparability_key` 分开。比较单独返回 Gate 可比性和搜索预算相同性，拒绝 DEMO/REAL 混比及评分契约不匹配；CSV 公式前缀安全转义。Sealed 任务详情被拒绝，Train/Gate 与 Sealed 保持隔离。
- **SQLite worker：** schema v9 保存带幂等键的持久 job、租约、心跳和恢复元数据。独立 `python -m evoagent.worker` 入口在 M5a 仅登记 worker 心跳、轮询和检查过期租约，不 claim 或执行 job；HTTP 只读接口暴露健康和 job 状态。
- **浏览器仪表盘：** Vite/React/TypeScript 提供 `/experiments`、`/experiments/:id`、`/compare`、`/lineage/:id`。列表、分数图、候选/任务/轨迹、预算与用量、策略对照、任务矩阵和导出链接均读取真实 API；未知 token/cost 显示 `N/A`，预算 reserve 单独显示。M5a 不包含创建/启动/取消/恢复交互。
- **DEMO SQLite：** `.evoagent/m5a-acceptance.sqlite3` 中 Hill Climb、PPC、PPC+regularization 三条实验均完成且共享 Gate 契约。API 与 SQLite 逐项核对的 Gate 分数均为 `2/2 = 1.000`；input/output tokens 与 cost 为 `null`；reserve 分别为 16,384、24,576、24,576 tokens，三者预算为 2 generations、10 attempts、300 seconds、50,000 tokens、1,024 tokens/unknown field。JSON 导出任务数分别为 8、12、12，CSV 行数与 JSON/API 任务记录一致。比较接口返回 `gate_scores_comparable=true`、`search_budgets_identical=true`，三个 run manifest hash 不同而 score key 相同。
- **契约拒绝验证：** 在同一 SQLite acceptance 库中创建了一个未运行的不同 Gate task digest 实验。实际 HTTP `POST /api/v1/comparisons` 返回 `409 INCOMPARABLE_CONTRACT`，差异字段为 `evaluation_tasks`；拒绝发生在比较结果生成前。该验证记录仍为未运行 DEMO 定义，不包含额外 evaluator 执行。
- **本机服务：** API `127.0.0.1:8000` 健康返回 API/DB `ok`、worker `online`；Vite `127.0.0.1:5173/experiments` 返回 HTTP 200，页面入口含 React root。API、worker、Vite 在验收后保持运行供本地检查。
- **首次加载错误修复：** 浏览器初始截图中，详情页的代次分数区域及谱系页的运行事件区域显示红色 `INVALID_API_RESPONSE`。FastAPI 清理同步请求依赖时，SQLite 连接可能在不同线程关闭；为请求连接设置 `check_same_thread=False`，并补充跨线程关闭回归测试。修复后新开页面直接复验成功，没有使用 Retry 恢复。

### 浏览器逐页验收（2026-11-17）

| 页面 | 操作 | 实际结果 |
|---|---|---|
| `/experiments` | 在本机浏览器打开实验列表 | 页面显示 SQLite/API 数据标记和 4 条记录：3 条已完成策略 DEMO 与 1 条用于评分契约拒绝验证的 initialized DEMO；3 条已完成记录 Gate 均为 2/2（100%）。没有红色加载错误。 |
| `/experiments/experiment-e80866ff32a342dd8deb825895178444` | 从列表打开 `demo-hill-climb` 详情；修复后另开页面直接复验，不点 Retry | 页面和代次图加载，无 `INVALID_API_RESPONSE`。Gate 为 2/2（100%），代次 2/2；tokens 与 cost 显示 N/A，wall time 0.02 s，预算 50,000，reserve 16,384。 |
| `/lineage/experiment-e80866ff32a342dd8deb825895178444` | 从详情进入候选谱系；修复后直接打开复验 | 页面与时间线加载，无红色错误。显示 3 个候选：根候选 Gate 1/2、第一代 2/2、第二代 0/2 且 Rejected；关系由持久化父候选 ID 表示。 |
| `/compare` | 选择 Hill Climb、PPC、PPC+regularization 三条已完成 DEMO 并执行对照 | Gate scores comparable 显示 Comparable，search budget 显示 Identical；三条均为 2/2（100%），Gate 矩阵的 gate-001 和 gate-002 均 Pass。tokens/cost 为 N/A；reserve 为 16,384 / 24,576 / 24,576。页面明确标注 DEMO 和单次观察限制。 |
| 语言切换 | 查看页头语言按钮；页面测试中从 English 切换到中文、跨页面导航，再切回 English | 浏览器复验页以中文显示，按钮提供“切换为英文”；6 项 Vitest 用例中的语言测试验证双向切换、`localStorage` 保存以及跨页面保留。 |

用户提供的修复前截图保留为问题发现依据；最终详情和谱系结果来自修复后的本机浏览器直接加载。比较页中的 JSON/CSV 操作链接可见；文件内容一致性由真实 API 导出检查完成，未将其记作浏览器下载操作。

### 本机复现启动（Windows PowerShell）

以下命令在仓库根目录运行；先选一个新的 SQLite 路径，并在 API 和 worker 命令中保持一致。API、worker、Vite 分别在独立终端启动：

```powershell
.\.venv\Scripts\python.exe -m evoagent ablation-demo --db .evoagent\m5a.sqlite3
```

```powershell
$env:EVOAGENT_DB = ".evoagent\m5a.sqlite3"
.\.venv\Scripts\python.exe -m uvicorn evoagent.api.app:app --host 127.0.0.1 --port 8000
```

```powershell
.\.venv\Scripts\python.exe -m evoagent.worker --db .evoagent\m5a.sqlite3
```

```powershell
npm --prefix web run dev
```

在浏览器打开 `http://127.0.0.1:5173/experiments`。运行过验收数据的原数据库是 `.evoagent/m5a-acceptance.sqlite3`；运行产物位于 Git 忽略的 `.evoagent/` 目录。

### M5a 实际命令与结果

环境：Windows、Python 3.14.6、Node/npm、本地 `.venv`。代码提交：`99971a7`（只读 API）、`e5275c7`（SQLite worker）、`058ab77`（比较/谱系/导出）、`07dc2f0`（只读仪表盘）、`95942d6`（SQLite 跨线程关闭修复）、`d515a77`（中英文切换）。

| 命令/检查 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest -q` | PASS — 99 passed、1 skipped；另有 Starlette/AnyIO 弃用告警。唯一跳过为 `test_windows_junction_in_candidate_storage_fails_closed`：Windows junction 创建返回 `Access is denied`。 |
| `.venv\Scripts\python.exe -m pytest tests/test_api_read.py -q` | PASS — 10 passed，78.85 秒；Starlette/AnyIO 弃用告警。 |
| `.venv\Scripts\ruff.exe check evoagent tests` | PASS — All checks passed |
| `.venv\Scripts\python.exe -m mypy evoagent` | PASS — 32 个源文件无类型问题 |
| `.venv\Scripts\python.exe -m compileall -q evoagent tests` | PASS — exit code 0 |
| `npm run typecheck`（`web/`） | PASS — `tsc --noEmit` |
| `npm test`（`web/`） | PASS — 6 个页面组件测试通过，含语言切换/跨页保留及不匹配契约差异字段展示 |
| `npm run build`（`web/`） | PASS — Vite 生产构建完成 |
| `.venv\Scripts\python.exe -m evoagent ablation-demo --db .evoagent\m5a-acceptance.sqlite3` | PASS — 三策略 DEMO 全部完成；共享 score key，run manifest hash 各异；token/cost 为 N/A。 |
| `.venv\Scripts\python.exe .evoagent\m5a_acceptance.py` | PASS — 本机 HTTP API 与 SQLite 对照评分、用量、reserve、预算及 JSON/CSV；契约不匹配返回 409；worker 在线。 |
| `GET http://127.0.0.1:8000/api/v1/health`；`GET http://127.0.0.1:5173/experiments` | PASS — API/DB 正常且 worker 在线；Vite 返回 HTTP 200。 |
| 本机浏览器打开详情页、谱系页和策略对照 | PASS — 修复后直接新开详情和谱系页面，无需 Retry；按上表记录 Gate、N/A 用量和 reserve。 |

### 2026-11-19 补充验收与修复

- **导出文件（用户本机浏览器实测）：** 用户报告从页面点击 JSON、CSV 后均成功下载，并提供下载内容。JSON 中实验 ID 为 `experiment-e80866ff32a342dd8deb825895178444`，聚合 Gate 为 `2/2 = 1.0`，usage 为 5 attempts、16,384 reserved tokens，input/output tokens 与 cost 均为 `null`。CSV 提供 8 条任务记录，与随附 JSON 的 `tasks` 在实验 ID、候选/代次、角色、任务 ID、结果和逐任务 score 上一致；基线 Gate 行为 0.5/0.5，第一代为 1/1，第二代为 0/0。CSV 的 wall/token/cost 空字段对应 JSON/API 的 `null`，没有被写成 0。下载动作来自用户浏览器报告；字段核对依据用户提供的下载内容及既有 API/SQLite 验收记录。
- **中文错误与跨页语言（本机浏览器复测）：** 用户提供的修复前截图显示侧栏和按钮为中文，但错误正文 `experiment was not found` 未翻译。原因是前端词典只含另一条 API 文案 `The requested experiment was not found.`。为实际 API 错误字符串增加 `未找到该实验。` 映射后，本机页面 `/experiments/not-found-audit` 显示中文错误、`NOT_FOUND` 错误码和“重试”按钮；从中文切换到英文再切回中文后进入 `/compare`，页面仍为中文。`web/src/App.test.tsx` 的 404 组件用例和现有跨页语言组件用例也通过。
- **策略比较（本机浏览器实测）：** 选中三条已完成 DEMO 后，页面分别展示 Gate 分数可比性“可比”和搜索预算“相同”；三条 Gate 均为 2/2。用量/费用为 N/A，reserve 分别为 PPC+regularization 24,576、PPC 24,576、Hill Climb 16,384。API/SQLite 验收脚本已有对应服务端数据核对；本轮浏览器核对了页面状态与三条记录。
- **不兼容比较的证据边界：** 当前浏览器数据库中的契约不匹配样本为 initialized 状态，而 `/compare` 只提供已完成记录，因此本轮无法在真实页面选择该样本来展示服务端差异字段。既有实际 HTTP 验收记录为 `409 INCOMPARABLE_CONTRACT`、`differing_fields=["evaluation_tasks"]`；本轮中文组件测试用模拟的服务端响应验证 `evaluation_tasks` 字段及中文错误文案。真实浏览器不兼容比较截图仍待有已完成不兼容样本时补验。
- **本轮修复及复测：** 仅增加 API 错误文案翻译，并补足对应组件覆盖；没有改 API、SQLite 或策略逻辑。最终 `.\web` 下 `npm test` 通过 7 项，`npm run typecheck` 通过，`npm run build` 通过。新增比较断言首次运行时误把本地预检查提示当作 API 错误正文；按页面实际流程修正断言后，完整测试通过。

### M5a 当时限制及后续补验

- Windows junction 测试因当前账户权限返回 `Access is denied` 而跳过；本次没有通过提权重跑该项。
- M5a 验收时尚未配置或运行 Playwright E2E；M5b 已通过真实 Edge 浏览器补验创建、运行、比较、下载、取消/恢复及重启保留历史。中文不兼容比较实际显示差异字段 `evaluation_tasks`，证据见 M5b E2E 记录。
- M5a worker 当时只报告心跳并保持 idle；M5b 已实现队列执行、取消和检查点恢复，见下方记录。
- DEMO 为确定性 fixture，不是模型或编码任务表现；没有调用真实模型或执行候选代码。

## M5b 网页创建与异步运行验收

- **网页创建：** `/experiments/new` 从注册策略和数据集创建实验，并将实验配置持久化；页面使用类型化 API 客户端。DEMO 启动请求携带 `Idempotency-Key`，API 将运行任务持久化到 SQLite 后返回 `202 Accepted`，独立 M5a worker 负责执行。重复点击/重试相同键与相同请求体会返回原 job，不重复排队；不同请求体冲突。
- **执行、取消与恢复：** worker 复用持久租约、心跳和 Engine 检查点。取消后可以恢复；worker 在 baseline 已认证后被强制退出，租约过期并重启后，同一任务恢复完成，baseline attempt 和认证仍各为两条（没有重复认证或重复执行已完成 baseline）。终态页面刷新任务、候选、代次和事件，显示 SQLite 持久化状态。
- **本机启动命令（Windows PowerShell）：** 从仓库根目录分别在三个终端启动 API、worker 和 Vite；保持同一 SQLite 路径。打开 `http://127.0.0.1:5173/experiments`，选择已注册策略和数据集后可创建 DEMO 实验并启动运行。

```powershell
$env:EVOAGENT_DB = ".evoagent\m5b.sqlite3"
.\.venv\Scripts\python.exe -m uvicorn evoagent.api.app:app --host 127.0.0.1 --port 8000
```

```powershell
.\.venv\Scripts\python.exe -m evoagent.worker --db .evoagent\m5b.sqlite3
```

```powershell
npm --prefix web run dev
```

### M5b 实际检查与结果

环境：Windows、Python 3.14.6、Node/npm、仓库 `.venv`、Microsoft Edge。Playwright 使用隔离 SQLite `.evoagent/m5b-playwright-1qzXoD/acceptance.sqlite3`，API `127.0.0.1:18000`、Vite `127.0.0.1:15174`；没有复用或修改其他本机服务的数据。

| 命令/检查 | 结果 |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q` | PASS — 108 passed、1 skipped，679.72 秒；唯一跳过为 Windows 无权限创建真实 symlink（`WinError 1314`）；另有一条 Starlette/AnyIO 弃用告警。 |
| `.\.venv\Scripts\python.exe -m pytest tests/test_api_control.py tests/test_api_read.py tests/test_worker.py -q` | PASS — 24 passed，92.80 秒。 |
| `.\.venv\Scripts\python.exe -m ruff check .` | PASS — All checks passed。 |
| `.\.venv\Scripts\python.exe -m mypy evoagent` | PASS — 36 个源文件无类型问题。 |
| `.\.venv\Scripts\python.exe -m compileall -q evoagent tests` | PASS — 退出码 0。 |
| `npm test`（`web/`） | PASS — Vitest 8 项通过。 |
| `npm run typecheck`（`web/`） | PASS — `tsc --noEmit`。 |
| `npm run build`（`web/`） | PASS — TypeScript 检查及 Vite 生产构建完成。 |
| `npm run test:e2e`（`web/`） | PASS — 提交前复跑 Playwright 1 项通过，1.3 分钟；Edge Chromium，报告 `.evoagent/m5b-playwright-results.json`。 |
| Playwright：创建 Hill Climb、相同 `Idempotency-Key` 重提、取消后恢复 | PASS — 两次启动响应均为 202 且指向同一 job；取消状态持久化，恢复后完成。 SQLite 核对 job 数为 2、baseline attempt/certification 各 2。 |
| Playwright：baseline 后 worker 退出并重启 | PASS — 重启后任务完成，`attempt_number=2`；DB 核对只有 1 个 job、baseline attempt/certification 各 2。 |
| Playwright：Hill Climb 与 PPC DEMO、结果/谱系/比较/导出 | PASS — 两条策略实验完成；逐任务 Gate 矩阵和 PPC 第二代 lesson/evidence 可见；JSON 有 8 个 task、CSV 有 8 条任务行；策略评分可比。 |
| Playwright：中文不兼容对照及服务重启 | PASS — 中文错误具体指出 `evaluation_tasks`；停止并重启 API/worker 后，实验列表仍可见 Hill Climb、PPC、崩溃恢复实验及不兼容 DEMO。 |
| `git diff --cached --check`、最终 `git diff --check` | PASS — 提交前暂存差异和最终工作树差异无空白错误。 |

**浏览器证据：** `.evoagent/m5b-playwright-ujUaq4/evidence.txt` 记录本次 Hill Climb、PPC、不兼容样本 ID 和比较截图路径；截图为 `comparison.png` 与 `incompatible-compare-zh.png`。Playwright 数据库、截图和 JSON 报告均是本地验收产物，不纳入提交。E2E 驱动文件为 `web/e2e/interactive_runs.spec.ts`，并含隔离 worker harness、DEMO seed 与 SQLite 结果核验脚本。

**边界与待验证项：** M5b 验收只使用确定性本机 DEMO fixture；没有调用真实模型、执行模型生成代码或声称性能提升。真实 symlink 用例仍受 Windows 权限限制而跳过；该项不属于 M5b 功能 Gate。M6、M7 未开始。

## Git 与范围边界

M0 初始提交为 `3efe2f814870ad493eef47c165f673e3e237d092`，M1 最终验收基线为 `4339aa72446ce1af2151fd31e9639f4007cea8de`（`fix: finalize M1 recovery and certification integrity`）。M1 运行生成的 SQLite 文件在 Git 忽略的 `.evoagent/` 目录中。

## 后续里程碑（仅摘要）

M0–M5b 已验收。M6、M7 未开始。本轮停留在 `feat/m5b-interactive-runs` 本地分支；未推送、合并 main 或重写历史。

### 2026-11-19 审核 P1/P2 修复与复测

- **P1 租约隔离：** SQLite schema 升至 v11，为每次领取生成独立 `lease_token`。Engine 把 `JobLease(job_id, experiment_id, worker_id, token)` 作用域传给所有 store 写事务；事务在 `BEGIN IMMEDIATE` 后校验 job 状态、租约身份和过期时间，再执行状态转换、`fail_experiment`、attempt 与认证等写入。旧 worker 失租时以 `JobLeaseLostError` 退出，Engine 不再把实验标记为失败；CLI 不带 job lease 的直接运行保持原行为。v10 数据库迁移会为仍运行中的 job 赋新 token。
- **P1 回归场景：** `test_lost_worker_cannot_write_after_same_worker_id_reclaims_job` 暂停旧 worker 于 `ANALYZING`，强制租约过期后用相同 worker ID 再领取；新 worker 推进到 `PROPOSING` 后释放旧 worker。旧 worker 的状态转换、`fail_experiment`、已完成 attempt 和认证写回均被拒，新 worker 完成同一 job；job `attempt_number=2`，baseline attempt 与认证记录前后 ID 不变。另覆盖取消请求先于完成写入时，当前租约仍可正确提交完成状态。
- **P2 请求体契约：** `POST /experiments/{id}/runs` 与 `POST /runs/{id}/resume` 没有可配置请求项；省略 body 和 `{}` 是同一有效请求。非空字段、JSON `null`、数组、标量及非 JSON 内容返回 `422 VALIDATION_ERROR`。相同 key 和相同有效操作重提返回原 job；用同 key 请求另一个实验/操作返回 `409 IDEMPOTENCY_KEY_CONFLICT`。OpenAPI 与 `API_CONTRACT.md` 已同步这一口径。
- **P2 SQLite 核对：** API 测试并发发出 8 个相同 key 请求，均返回 `202` 和同一 job；省略 body 后以 `{}` 重试也复用原 job。非支持 body 不创建 job，跨实验复用 key 返回 409；SQLite 中对应实验最终各只有 1 个 job 和 1 条 job request 记录。
- **E2E harness 与故障注入：** `web/e2e/worker_harness.py` 的 checkpoint 控制包装器接收并透传 worker 租约。最终复跑前，沙箱内启动 API 被回环连接 `EACCES` 阻止；沙箱外首次运行到 crash-recovery 用例时，baseline 阶段约 5.7 秒，而夹具在开始执行前就把租约缩到 3 秒，导致 worker 在 `ANALYZING` 心跳时先失租，预期 marker 未产生。修正为先完成该 checkpoint 心跳，再将夹具租约缩短到 3 秒并写 marker，确保测试实际覆盖旧 worker 退出、租约过期和重启接管。最终沙箱外完整 Playwright 通过，覆盖创建、API/worker 运行、取消恢复、worker 接管、比较、JSON/CSV 导出、中文 `evaluation_tasks` 不兼容提示和服务重启后历史保留。

| 本轮命令/检查 | 实际结果 |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q` | PASS — 114 passed、1 skipped，900.71 秒；1 条 Starlette/AnyIO 弃用告警。此前开发会话的 108 passed、1 skipped 是历史结果，与本轮分开记录。 |
| 跳过项 `tests/test_m2_guardrails.py::CandidateGitSnapshotTests::test_symlink_in_candidate_worktree_fails_closed` | SKIPPED — Windows `WinError 1314`：当前账户没有创建 symlink 的权限；同一原因的定点复跑确认。 |
| `.\.venv\Scripts\python.exe -m ruff check .` | PASS — All checks passed。 |
| `.\.venv\Scripts\python.exe -m mypy evoagent` | PASS — 33 个源文件无类型问题。 |
| `.\.venv\Scripts\python.exe -m compileall -q evoagent tests web/e2e` | PASS — 退出码 0。 |
| `npm test`（`web/`） | PASS — Vitest 8 项通过。 |
| `npm run typecheck`（`web/`） | PASS — `tsc --noEmit`。 |
| `npm run build`（`web/`） | PASS — TypeScript 检查及 Vite production build 完成。 |
| `npm run test:e2e`（`web/`，沙箱外） | PASS — Playwright 1 项通过，约 1.3 分钟；Edge Chromium、隔离 SQLite。最新沙箱内复跑因回环 `EACCES` 受阻；首次沙箱外复跑发现上述夹具租约时序问题，修正后全流程通过。 |
| P1/P2 定点回归 | PASS — worker/API 专项 28 passed；随后新增迁移、同 ID 接管、取消完成竞态、并发入队、OpenAPI 与 body 校验用例也通过，并纳入上述全量 pytest。 |
| `git diff --check 01bf3d3...HEAD` | PASS — 累计提交差异无 whitespace errors。 |

本轮全量 pytest 的 114 passed、1 skipped 是最新结果；没有把开发会话的 108 passed、1 skipped 计入本轮。测试数据库、Playwright 报告/截图、构建产物和既有 `web/.vite/` 均未纳入提交；既有未跟踪文件保留。修复仍限于 M5b，不开始 M6。
