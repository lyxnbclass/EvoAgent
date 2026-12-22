# EvoAgent — 验收进度

**当前结论（2026-12-22）：M0–M7 v1 发布验收全部完成（分支 `feat/m7-final-release`，基于已合并 PR #6 `15d96466e9e78c948642586c95398f3fdf8ed95d`）。** 离线静态检查（`compileall`、`ruff`、`mypy` 43 源文件、`git diff --check`）、无休眠单次全量离线 `pytest`（`284 passed, 0 failed, 2 skipped, 1 warning`，`1376.24s`）、前端 `typecheck` / `vitest`（`8/8`） / `build`，以及完成 `.evoagent/` 解耦与 `waitForWeb()` ANSI 修复后的 **vanilla** Playwright E2E（`1 passed / 0 failed / 0 skipped`，`101.08s`，未设 `NO_COLOR`/`FORCE_COLOR`）均全部通过，真实 Edge 浏览器截图保存在 `.evoagent/` 之外；`.evoagent/` 维持严格未触碰（139 个顶层条目）。M6 正式 `model-generated-shared-context-v2` 三策略（Hill Climb / PPC / PPC+Regularization）REAL 对照实验（`offline-prep-v7`）及 11/11 收据离线 Docker 复评（`REPLAY-20261220-002`）已归档：三组共享同一冻结身份 v4、FrozenEvaluationContract v5 与 Gate comparison key（`sha256:3a7494b1...`），12/12 请求成功、15/15 attempts 完成、实耗 8,155 / 30,720 预算 tokens（26.55%）、0 失败/0 未决/0 残留容器。`date-parse-v1` 在 `deepseek-flash` 上存在明显 ceiling effect（三组 Train/Gate baseline 均为 1.0，均按规则保留 baseline），不据此声称算法优劣或性能提升；`cost_usd` 为 `null`（N/A）；旧 `reference-v1` 与历史 `model-generated-train-once-v1` 记录保持只读隔离。完整 2026-12-22 M7 验收证据与已知限制详见文末。

| 里程碑 | 状态 | 验收证据 |
|---|---|---|
| M0 | 验收通过 | pytest 15 项通过；Ruff、mypy、compileall 均通过 |
| M1 | 验收通过 | 32 项测试通过。Ruff、MyPy、compileall、git diff --check 通过。DEMO 生成 Accepted/Rejected 版本，SQLite 中有 5 个 attempt 和 5 条唯一认证结果。 |
| M2 | 验收通过 | 全量 pytest 58 passed、2 skipped；Ruff、MyPy、compileall、diff 检查通过。固定容器 smoke 退出码 0，隔离报告通过，清理后无容器残留。真实 symlink 创建受 Windows 权限限制，确定性拒绝测试通过；真实 junction 在提升权限测试中通过。 |
| M3 | 验收通过 | 修复 lesson 必须由匹配的已完成 Train probe attempt 支持，且在读取策略上下文前重验。全量 pytest 64 passed、2 skipped；Ruff、MyPy、compileall、diff 检查通过。独立新库 DEMO：4 个 Train 探针、2 次 Compose、9 个 attempt、5 条唯一认证；两处恢复断点均通过。 |
| M4 | 验收通过 | 在原 M4 验收上补修 wall-time 截止与 token 启动前预检。全量 pytest 84 passed、1 skipped；Ruff、mypy、compileall、diff 检查通过。复测了 1 秒 / 0.4 秒慢评测取消、max_tokens=1 零 attempt、stop/reserve、部分用量、重试恢复、5/6 attempt 对照及过滤开关对照。 |
| M5a | 实现及浏览器验收通过 | 只读 API、SQLite 持久任务轮询/idle worker、四个 React 页面、JSON/CSV 导出已完成。99 passed、1 skipped；Ruff、mypy、compileall、前端 typecheck、6 项页面测试和 build 通过。三策略 DEMO 与 SQLite/API/导出一致；不匹配评分契约返回 `409 INCOMPARABLE_CONTRACT`。详情、谱系、比较和语言切换均有页面验收记录。 |
| M5b | 验收通过 | M5b API、worker 和网页交互已分批提交；108 passed、1 skipped，Ruff/mypy/compileall、Vitest 8 项、typecheck、build、Playwright E2E 均通过。详见下方 M5b 验收记录。 |
| M6 | 验收通过（含 2026-12-20 REAL 对照/复评与 2026-12-22 无休眠全量回归） | 2026-12-20 `offline-prep-v7` 完成 `model-generated-shared-context-v2` 正式三策略 REAL 对照（`deepseek-flash` / `date-parse-v1`，统一冻结源码包 `sha256:a8398d92...`、Eval Identity v4 `sha256:2a195d67...`、Gate comparison key `sha256:3a7494b1...`）：12/12 请求成功、15/15 attempts 完成、实耗 8,155/30,720 tokens（26.55%），`REPLAY-20261220-002` 离线 Docker 复评 11/11 `consistent`（HC 5/5、PPC 3/3、PPC+Reg 3/3）、0 额外请求、0 残留容器。`date-parse-v1` 存在 ceiling effect（三组均为 1.0/1.0、保留 baseline），不作性能提升结论，`cost_usd=null`。2026-12-20 首轮全量 `pytest` 因宿主休眠触发 1 项超时（独立复跑通过），已由 2026-12-22 无休眠单次全量 `pytest`（`284 passed, 0 failed, 2 skipped, 1 warning`）补齐闭环。 |
| M7 | 验收通过（2026-12-22） | 分支 `feat/m7-final-release`（基于 PR #6 `15d96466...`）完成 Playwright E2E 目录解耦（`EVOAGENT_E2E_DIR` / `os.tmpdir()`）与 `waitForWeb()` ANSI 剥离修复；全套离线验证通过：`compileall`/`ruff`/`mypy`（43 文件）/`git diff --check`、无休眠单次全量 `pytest`（`284 passed, 0 failed, 2 skipped, 1 warning`，`1376.24s`）、前端 `typecheck`/`vitest`（8/8）/`build`、vanilla `npm run test:e2e`（`1 passed / 0 failed / 0 skipped`，`101.08s`）；真实 Edge 浏览器截图（`comparison.png`、`incompatible-compare-zh.png`）存于 `.evoagent/` 之外；`.evoagent/` 139 条目严格未触碰；`QA_CHECKLIST.md`、`README.md` 与本文档同步归档。 |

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

**边界与待验证项：** 本段记录的是 2026-11-19 的 M5b 验收；该轮只使用确定性本机 DEMO fixture，没有调用真实模型、执行模型生成代码或声称性能提升。真实 symlink 用例仍受 Windows 权限限制而跳过；该项不属于 M5b 功能 Gate。当时 M6、M7 尚未开始。

## Git 与范围边界

M0 初始提交为 `3efe2f814870ad493eef47c165f673e3e237d092`，M1 最终验收基线为 `4339aa72446ce1af2151fd31e9639f4007cea8de`（`fix: finalize M1 recovery and certification integrity`）。M1 运行生成的 SQLite 文件在 Git 忽略的 `.evoagent/` 目录中。

## 后续里程碑（仅摘要）

M0–M5b 已验收；M6 离线实现已完成，真实运行验收待完成；M7 未开始。本轮在 `feat/m6-real-evaluation` 本地分支；未提交、推送、合并 main 或重写历史。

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

本轮全量 pytest 的 114 passed、1 skipped 是 2026-11-19 审核结果；没有把开发会话的 108 passed、1 skipped 计入该轮。测试数据库、Playwright 报告/截图、构建产物和当时已有的 web/.vite/ 均未纳入提交；该轮修复范围限于 M5b，当时没有开始 M6。

## M6 离线实现与验收（2026-11-20）

- **Provider 与凭据边界：** 新增 OpenAI-compatible Chat Completions provider profile；配置只保存 endpoint/model/settings。可信 Worker 从 EVOAGENT_PROVIDER_API_KEY 读取凭据，provider 错误不转发响应正文，响应大小和 tool-call 参数均有限制并禁用 HTTP redirect。Docker 子进程使用清洁环境，不接收 provider key、挂载、网络或 Docker socket。SQLite/API/网页/JSON/CSV 只持久化 usage（缺失时为 null）、工具调用数及模型响应摘要，不保存原始 tool-call 代码或凭据。
- **REAL 开关与 Worker：** REAL 默认关闭；CLI 的 queue-real 还要求显式 --allow-real，并先运行 Docker smoke、核对 isolation report，再冻结本地镜像 digest 后排队。持久 Worker 只有在 EVOAGENT_ALLOW_REAL=1 时才执行 REAL job；API 网页创建仍只开放 DEMO。REAL 预检在创建 evaluation attempt 前检查 provider 凭据和 sandbox，因此缺少凭据或隔离环境时不会产生评分 attempt。
- **日期解析 benchmark：** 新增已注册数据集 evoagent-coding-mini-v1@date-parse-v1。逻辑任务 ID 为 date-parse-v1，记录拆分为 date-parse-v1-train 与 date-parse-v1-gate。Train prompt 带两个公开例子；Gate 输入、预期异常和 baseline 评分只由可信 scorer 持有，不传给 provider、proposer 或 lesson store。评分复用现有 attempt、certification、SQLite Worker 和 DEMO/API 导出模型。
- **离线单任务真实运行方案（2026-11-21 DeepSeek 配置，未执行）：** Profile 为 deepseek-official-flash，provider 为 openai-compatible，配置的模型 ID 为 deepseek-flash；provider_endpoint 是完整请求 URL https://api.deepseek.com/chat/completions（适配器直接 POST 到该 URL）。策略为 Hill Climb、1 generation、1 candidate。任务为逻辑 ID date-parse-v1（Train date-parse-v1-train，Gate date-parse-v1-gate）。固定 attempt 上限为 3（Train baseline、Gate baseline、candidate Gate）；只有 candidate Gate 调用 provider，因此全次运行最多 1 次 provider/tool call。失败 attempt 消耗预算；请求错误发生在第 3 个 attempt 时没有剩余槽位，因此不会触发第二次 provider 请求。单次输出上限 512 tokens，总运行 token 预算 8192，缺失 usage 时每个未知字段预留 1024 tokens；单任务上限 30 秒、provider request timeout 15 秒、总 wall-time 120 秒。凭据仍只从可信 Worker 的 EVOAGENT_PROVIDER_API_KEY 环境变量读取。
- **费用核验：** 本轮未发起 provider 请求。实现会读取可用的 token usage，但 cost_usd 保持 null；当前应用没有 provider 价格表或账单核对接口，因此无法从该运行记录核实实际费用。未来获准运行时须以 provider 账单另行核对。
- **真实运行准备命令（只作方案，未执行）：** Windows PowerShell 已确认 Docker Engine 29.8.0；本地 smoke 已验证 python:3.12-slim-bookworm 镜像。当前 YAML 已切换至 DeepSeek official endpoint 与 deepseek-flash。后续获准调用真实 provider 时，在受保护环境向 Worker 注入 EVOAGENT_PROVIDER_API_KEY，先用以下命令运行本地 smoke 并排队，再在 Worker 终端设 EVOAGENT_ALLOW_REAL=1 启动同一数据库的 Worker。API key 只由受保护环境注入 Worker，不写入 YAML、命令参数或日志；queue-real 本身不发送 provider 请求。此次仅进行本地配置预检，没有排队、启动 Worker 或访问外部服务；M6 真实运行验收待完成。

~~~powershell
.\.venv\Scripts\python.exe -m evoagent queue-real --config configs\m6-date-parse.yaml --db .evoagent\m6-deepseek-real.sqlite3 --allow-real
$env:EVOAGENT_ALLOW_REAL = "1"
.\.venv\Scripts\python.exe -m evoagent.worker --db .evoagent\m6-deepseek-real.sqlite3
~~~

### M6 实际检查与结果

| 命令/检查 | 实际结果 |
|---|---|
| M4 定向复跑 | 修复前稳定复现：1 failed，attempt 数为 2，预期 3。 |
| 同环境基线：47af825 | PASS — 从提交归档到 .evoagent/m4-baseline-47af825，使用相同 .venv、Windows 主机运行同一 M4 测试：1 passed，8.36 秒。 |
| M4 修复后定向复跑 | PASS — 1 passed，6.82 秒。原因是 M6 曾把 DEMO evaluator worker 初始化移入 wall-time deadline；将初始化恢复到 deadline 计算前后后，M4 的 3 次 attempt 预期通过。REAL coding evaluator 仍走独立直接调用路径。 |
| 用户补充的 M6 检查 | Windows PowerShell 确认 desktop-linux ServerVersion 29.8.0；此前 M6 定向测试 12 passed、0 skipped、1 warning，27.79 秒。 |
| .\.venv\Scripts\python.exe -m pytest tests\test_m6_real_evaluation.py -q -s | PASS — 13 passed、0 skipped、1 warning，35.74 秒；测试实际调用模拟 provider 和 Docker 隔离容器，直接加载 configs/m6-date-parse.yaml。 |
| M6 date-parse-v1 阶段遥测 | PASS — before_run：0 attempts / 0 requests；Train baseline 回调：1 running / 0 requests；Gate baseline 回调：1 completed + 1 running / 0 requests；candidate Gate 回调：2 completed + 1 running / 1 request；最终：3 completed / 1 request。候选 Gate 通过并完成 Hill Climb。 |
| M6 provider 失败重试注入 | PASS — Train 与 Gate baseline 完成后，candidate Gate 的唯一 provider 请求返回模拟瞬时错误；第 3 attempt 失败后耗尽 max_attempts=3，运行失败关闭，没有第 4 attempt，也没有第 2 个 provider request。 |
| .\.venv\Scripts\python.exe -m pytest -q | PASS — 最终全量回归 127 passed、1 skipped、1 warning，874.73 秒。唯一 skip 是 Windows symlink 权限用例；M6 两个真实 Docker 容器用例均执行通过。 |
| .\.venv\Scripts\python.exe -m pytest tests\test_config.py tests\test_m6_real_evaluation.py -q | 历史预检 — 21 passed、2 skipped，7.24 秒；当时 Docker daemon 尚不可用。随后启用本地 Docker 并扩展重试/阶段遥测测试，最终结果见上方 13 passed。 |
| .\.venv\Scripts\python.exe -m ruff check . | PASS — All checks passed。 |
| .\.venv\Scripts\python.exe -m mypy evoagent | PASS — 36 个源文件无类型问题。 |
| .\.venv\Scripts\python.exe -m compileall -q evoagent tests web\e2e | PASS — 退出码 0。 |
| npm test（web/） | 与后端/其他 Node 检查并行的首次运行因 Node 子进程 spawn/内存错误失败；串行复跑 PASS — Vitest 8 项通过。 |
| npm run typecheck（web/） | PASS — tsc --noEmit。 |
| npm run build（web/） | 与其他 Node 检查并行的首次运行因 Node heap OOM 失败；串行复跑 PASS — TypeScript 检查和 Vite production build 完成。 |
| npm run test:e2e（web/，本机隔离服务） | PASS — Playwright 1 项通过，1.4 分钟；覆盖 M5b DEMO 创建、幂等排队、取消/恢复、worker 崩溃接管、比较、JSON/CSV 导出及重启后历史。第一次沙箱内运行因回环 EACCES 失败；按权限流程在沙箱外运行。适配 Worker 新构造参数后最终复跑通过。 |
| Docker Desktop / 本机 smoke | PASS — 提升权限只读 docker info 返回 ServerVersion 29.8.0；M6 用例对本地镜像执行 smoke 并固定 digest，随后真实受限容器测试完成。初始沙箱直接访问命名管道会返回 permission denied，故 Docker 测试通过本机授权上下文执行；没有拉取镜像或访问外网。 |
| git -c core.fsmonitor=false diff --check | PASS — 无 whitespace errors。 |

未调用外部模型、未产生费用、未提交或推送。Playwright 数据、Vite cache web/.vite/ 和初始工作区中的特殊名称未跟踪文件均保留在本地；没有清理这些工作区内容。

### 2026-11-21 单次 M6 真实试跑授权结果

- 用户授权仅运行一次 `gpt-4.1-mini / date-parse-v1 / Hill Climb`，预算为最多 3 个评测 attempt、最多 1 次 provider 请求、关闭自动重试、输出 512 tokens、总预算 8192 tokens、请求超时 15 秒、单任务 30 秒、总 wall-time 120 秒。
- 启动前仅检查受保护进程环境变量是否存在，结果为 `EVOAGENT_PROVIDER_API_KEY` 缺失；未读取或显示凭据值。`EVOAGENT_ALLOW_REAL=1` 未启用，`.evoagent/m6-real.sqlite3` 不存在。
- 按缺少凭据时失败关闭的要求，在 `queue-real` 前停止。没有创建数据库、排队 job 或 experiment，也没有启动 Worker 或发送 provider 请求；此次真实运行未开始，run ID 不存在，评测 attempt 为 0、provider 请求为 0。token 用量未产生（记录为 null），`cost_usd` 为 null。此结果不是 provider 返回的请求错误；缺少受保护凭据是未能启动的原因。
- M6 真实运行验收仍待完成。待受保护环境可向可信 Worker 提供该变量后，才可继续执行这次单次授权；不得将凭据粘贴到聊天、命令参数、配置或日志。

### 2026-11-21 DeepSeek 本地配置预检

- `configs/m6-date-parse.yaml` 现在使用 Profile `deepseek-official-flash`、模型 `deepseek-flash`、provider `openai-compatible`。由于运行时对 `provider_endpoint` 原样发送 POST，请求地址配置为 `https://api.deepseek.com/chat/completions`；`https://api.deepseek.com` 是官方主机地址。
- 保留 `max_attempts=3`、`max_generations=1`、`max_candidate_variants=1`、`max_tool_calls=1`、输出上限 512、总 token 预算 8192、单请求超时 15 秒、单任务 30 秒和总 wall-time 120 秒。尝试计划仍是 Train baseline、Gate baseline、candidate Gate；仅最后一个 candidate Gate attempt 请求 provider。配置没有单独的自动重试开关，预算与阶段编排使 provider 请求失败后没有额外 attempt 可重试。
- 本地配置解析与字段断言预检：PASS — REAL 配置合法；确认策略、profile、模型、完整请求 URL 和预算值。没有构造 provider 请求或读取 EVOAGENT_PROVIDER_API_KEY。

~~~powershell
.\.venv\Scripts\python.exe -c "from evoagent.core.config import load_config; c=load_config('configs/m6-date-parse.yaml'); p=c.evaluation.model; assert c.strategy_id.value == 'hill_climb' and p.profile_id == 'deepseek-official-flash' and p.model_id == 'deepseek-flash' and p.provider_endpoint == 'https://api.deepseek.com/chat/completions'; assert c.budgets.max_attempts == 3 and c.budgets.max_tokens == 8192 and p.settings.max_output_tokens == 512 and p.request_timeout_seconds == 15 and c.evaluation.task_limits.max_wall_seconds == 30 and c.budgets.max_wall_seconds == 120; print('config=valid')"
~~~

- 这是本地配置检查，不代表外部端点连通性、模型名可用性或 DeepSeek 账户权限已经验证；没有读取凭据、访问网络、排队或启动 Worker。此次没有 provider 请求或费用。

### 2026-11-21 DeepSeek 首次排队失败

- 用户在受保护的 PowerShell 会话中配置了 EVOAGENT_PROVIDER_API_KEY 与 EVOAGENT_ALLOW_REAL=1；凭据值没有出现在输出或仓库文件中。
- 用户执行上方记录的 `queue-real` 命令返回 `evoagent: Docker engine is unavailable`。CLI 在打开 SQLite、创建 experiment/job 之前先执行 Docker smoke，因此该命令没有排队，也没有创建评测 attempt 或 provider 请求。
- 随后启动的 Worker 报告每 2 秒轮询。启动时没有已排队 job；因此没有 provider 请求、token 用量或费用。修复本机 Docker Engine 后，可用同一配置和数据库重新执行 `queue-real`；当前 Worker 可接收新 job，不要再启动第二个 Worker。

### 2026-11-21 DeepSeek 单次试跑结果

- `docker info` 确认 Docker Desktop Server Version 29.8.0 后，用户执行已记录的 DeepSeek `queue-real` 命令成功入队；容器镜像固定为 `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`。REAL job 由先前启动的 Worker 接手。
- Run/experiment ID：`experiment-3c268a8746f54ce5adf9e0983a7368f2`；Job ID：`job-c2cc1da661cb464bafc12dd178dd1b81`。终态：experiment `failed`，job `failed`；数据库错误为 `AttemptBudgetExceeded`，原因 `evaluation failed and max_attempts leaves no retry slot`。

| attempt | 阶段 | 结果 | provider 请求 |
|---|---|---|---|
| 1 | Train baseline | completed，task outcome `pass` | 0 |
| 2 | Gate baseline | completed，task outcome `fail` | 0 |
| 3 | candidate Gate | failed，未生成 scorer task result；attempt 错误为 `retryable deterministic evaluator failure` | 1 次请求尝试 |

- SQLite 在失败 attempt 上没有持久化 provider 请求计数或响应 usage。请求次数 1 是根据 candidate Gate 的单次 provider 调用路径及第 3 attempt 失败状态判断；provider adapter 没有 HTTP 自动重试，且 max_attempts 已耗尽，因此没有第二次请求。Provider 的具体 HTTP/传输错误被安全地归一化，没有状态码或响应正文可供进一步定位。
- input_tokens、output_tokens 和 `cost_usd` 均为 null；未收到可用 usage，应用无法核实实际费用。一次 provider 请求尝试可能产生费用，不能据此认定为零费用。没有重新排队或重试；此次运行的真实评分 Gate 仍未完成。

### 2026-11-21 后续 job 的凭据预检失败

- 用户在新 PowerShell 窗口检查到 EVOAGENT_PROVIDER_API_KEY 缺失，但随后仍成功运行 `queue-real`；该命令不验证 provider 凭据，因此创建了 experiment `experiment-6307fd92f1294bbeb1daf616f76163b6` 与 job `job-71e34c4bcb6047b48cebbbc0bf15bf20`。
- Worker 领取该 job 后以 `ProviderCredentialError` 失败。只读 SQLite 核对：job `failed`、experiment `initialized`、评测 attempt 数为 0；这第二个 job 没有发出 provider 请求。不同 PowerShell 会话的进程环境变量互不继承；本次没有读取或保存凭据值。
- 之后没有再排队、恢复或重试。两次 DeepSeek job 合计 provider 请求尝试仍为 1（来自上一个 candidate Gate 失败 attempt），应用无法核实费用，`cost_usd` 仍为 null。

### 2026-11-21 DeepSeek 离线诊断修复与本地预检

- **保留既有运行记录：** 本轮没有打开、迁移或写入两个失败 job 所在的 SQLite 数据库；没有排队、恢复、重试或启动 Worker。`experiment-3c268a8746f54ce5adf9e0983a7368f2` / `job-c2cc1da661cb464bafc12dd178dd1b81` 与 `experiment-6307fd92f1294bbeb1daf616f76163b6` / `job-71e34c4bcb6047b48cebbbc0bf15bf20` 保持原记录。第一次试跑的具体 HTTP/传输根因没有证据，仍标记为未知；本次诊断改进不回填旧记录。
- **请求契约复核：** 用 mock 捕获 `configs/m6-date-parse.yaml` 的 DeepSeek 请求，确认地址 `https://api.deepseek.com/chat/completions`、模型 `deepseek-flash`、`max_tokens: 512`、具名 `submit_code` `tool_choice` 及 `thinking: {"type":"disabled"}`。模拟 HTTP 失败时 `_open_without_redirects` 仅调用一次；适配器没有 HTTP 自动重试。所有 provider HTTP 测试都 mock 传输层，没有访问 DeepSeek。
- **安全诊断：** provider 失败统一写成不含敏感内容的 `provider_failure category=<...> stage=<...> http_status=<代码或none>`。类别包括 `missing_key`、`http_error`、`connection_error`、`timeout` 和 `invalid_response`；阶段分别定位到凭据预检、provider HTTP 响应、连接、请求超时、响应解析或工具参数。HTTP 状态码仅在收到 HTTP 错误响应时记录。失败 attempt 写入现有 `evaluation_attempts.error` 列，experiment 写入 `last_error`，job 与 Worker 失败诊断也复用该安全记录；不保存 API Key、Authorization header 或原始请求/响应正文。attempt API 模型仍不暴露内部 error 字段；本地 SQLite attempt 行和 experiment `last_error` 可用于诊断，Worker 控制台也会打印同一安全记录，job API 错误保持通用文案。
- **本机预检：** `preflight-real` 在同一 PowerShell 进程环境里只输出 Key `configured/missing`、REAL `enabled/disabled` 和 Docker sandbox 验证状态；空白 Key 按缺失处理。它不打开 SQLite、不入队、不请求 provider。Docker smoke 只检查本地镜像（`--pull=never`）并用 `--network=none` 启动临时隔离容器。测试通过 mock 验证没有 provider 请求或 SQLite 写入。本轮没有运行实际预检命令、排队或启动 Worker。

下次获准试跑时，在已经注入受保护 Key、且将用于启动 Worker 的同一个 PowerShell 会话中先预检。只有预检退出码为 0 才继续排队；以下命令未在本轮执行，数据库路径应选一个新的、未被两个历史 job 使用的文件：

~~~powershell
$env:EVOAGENT_ALLOW_REAL = "1"
.\.venv\Scripts\python.exe -m evoagent preflight-real --config configs\m6-date-parse.yaml
if ($LASTEXITCODE -ne 0) { throw 'REAL preflight failed; no job was queued.' }
.\.venv\Scripts\python.exe -m evoagent queue-real --config configs\m6-date-parse.yaml --db .evoagent\m6-deepseek-next.sqlite3 --allow-real
if ($LASTEXITCODE -ne 0) { throw 'Queue failed; Worker was not started.' }
.\.venv\Scripts\python.exe -m evoagent.worker --db .evoagent\m6-deepseek-next.sqlite3
~~~

### 本轮实际命令与结果

| 命令 | 结果 |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest tests\test_m6_real_evaluation.py -q -s` | PASS — 18 passed、1 warning，37.19 秒；包括 DeepSeek mock 请求体、单次 HTTP 失败、错误分类/持久化、无 Key 与空白 Key、REAL 默认关闭、本地预检及 M6 流程。测试未访问 DeepSeek。 |
| `.\.venv\Scripts\python.exe -m ruff check .` | PASS — All checks passed。 |
| `.\.venv\Scripts\python.exe -m mypy evoagent` | PASS — 36 个源文件无类型问题。 |
| `git -c core.fsmonitor=false diff --check` | PASS — 无 whitespace errors。 |

唯一 warning 是 Starlette 测试客户端对 `anyio.abc.BlockingPortal` 的弃用提示。未执行全量 pytest；本轮未读取或修改既有 SQLite、没有外部请求、没有真实试跑、没有费用、没有提交或推送。

### 2026-11-22 M6 DeepSeek 单任务 REAL smoke 已通过

- 只读核对 `.evoagent/m6-deepseek-next.sqlite3`，job `job-39069acc915342a19e41847f66b5ee07` 与 experiment `experiment-3dbcac1f014b434cae756bc8bc0dbbc4` 均为 `completed`。模型为 `deepseek-flash`，任务为 `date-parse-v1`。

| 评测阶段 | attempt 状态 | 任务结果 | 认证分数 |
|---|---|---|---:|
| Train baseline | completed | pass | 1.0 |
| Gate baseline | completed | fail | 0.0 |
| Candidate Gate | completed | pass | 1.0 |

- Candidate Gate 对应的候选状态为 `accepted`，记录的接纳原因是 Gate pass rate 高于 active parent。候选成为 experiment 的 frontier。
- Candidate Gate 记录 `tool_call_count=1`；结合该 benchmark 每次工具调用发出一个 provider 请求、HTTP 层没有自动重试，本次共 1 次 provider 请求。输入用量 424 tokens，输出用量 177 tokens，`cost_usd=null`。baseline 两个 attempt 的 provider 用量为 null。
- 上述读取使用 SQLite `mode=ro` 和 `PRAGMA query_only=ON`；既有成功记录及此前两个失败 job 的记录均保留。此次本地收尾不重新运行该试跑。

### 三策略对照预算与公平性（早期准备稿；离线验收见下方）

依照 PLAN M6 和现有策略配置，将每种策略设为独立 experiment，固定同一 scorer/model/runtime/task contract。任务集使用 `evoagent-coding-mini-v1@date-parse-v1`，含 Train `date-parse-v1-train` 与受保护 Gate `date-parse-v1-gate`；不把 Gate 案例或答案传给 proposer、lesson store 或报告正文。三策略使用同一 `deepseek-official-flash / deepseek-flash` profile、同一 provider endpoint、同一日期解析 scorer 与 Docker image digest；`run_seed=20261120`、`evaluation_seed=101`、`proposer_profile_id=deterministic-proposer-v1`。Gate 分数是固定 Gate 集上的 pass fraction；候选仅在 Gate 分数严格高于当前 active parent 时接纳。策略配置不同，但共同的冻结评测契约应使 `score_comparability_key` 一致，`run_manifest_hash` 各自记录策略配置。

共同限额按每个策略 experiment 计算：

- `max_generations=1`，`max_attempts=5`；五次计划槽覆盖两个 baseline attempt 和最多三次策略评测。
- `max_tokens=10240`，未知用量按 `unknown_token_reserve=1024` 预留；每个模型响应最多 512 output tokens。覆盖五个 attempt 的所有输入/输出字段均缺失时的保留量（5 × 2 × 1024）。
- 每任务最多 1 次工具调用；provider request timeout 15 秒、单任务 wall-time 30 秒、experiment wall-time 120 秒。provider HTTP 失败不可重试；所有失败 attempt 消耗 attempt 预算。

| 策略 | 策略设置 | 最多评测 attempt | 最多 provider 请求 |
|---|---|---:|---:|
| Hill Climb | `max_candidate_variants=3`；两个 baseline 后最多评测三个候选 Gate | 5 | 3 |
| PPC | `probe_count=2`；两个 baseline、两个 Train probe、一个 composed candidate Gate | 5 | 3 |
| PPC + regularization | `probe_count=2`，启用现有 regularization filters；过滤器可使实际调用少于上限 | 5 | 3 |

单 seed 三策略整组的上限为 15 次评测 attempt、9 次 provider 请求、30,720 总 token 预算和顺序执行时 360 秒 wall-time；每次 provider 调用输出上限 512 tokens，因此合计 output 上限为 4,608 tokens。这里的 provider request 上限按一次评测 attempt 最多调用一次模型计算；provider HTTP 失败没有自动重试，sandbox/评测失败若触发引擎重试也会消耗上述 attempt 槽。

这是单 seed 探索性对照，不足以支持因果提升结论：PPC 与 PPC+regularization 比 Hill Climb 多两个 Train probe，因此训练暴露结构不同。按项目的等预算要求，任何因果结论前还需预先设计可比的 training exposure 和多个配对 seed/trials，并如实报告失败、回归与缺失用量。该准备稿写入时尚未生成或运行三份配置；后续离线配置和 queue/Worker 验收见下文，没有真实 provider 请求。

### 2026-11-22 M6 本地收尾复验

- **M4 一秒 wall-time 用例：** 使用 `EVOAGENT_ALLOW_REAL=0`、移除 provider key，并从测试进程移除全部 `GIT_CONFIG_*` 环境项后，`tests/test_m2_guardrails.py::CandidateGitSnapshotTests::test_candidate_commit_has_isolated_parent_tree_and_traceable_diff` 通过（1 passed，26.77 秒）。上次全量复跑的唯一失败是临时仓库 `git init --quiet` 收到 `missing config value GIT_CONFIG_VALUE_0`。相同用例清理继承环境后通过，证据指向进程环境中的 Git 命令行配置污染；未发现代码回归证据。
- **全量后端回归：** 同样在 `EVOAGENT_ALLOW_REAL=0`、移除 `EVOAGENT_PROVIDER_API_KEY` 和所有 `GIT_CONFIG_*` 的进程环境中运行。结果为 132 passed、1 skipped、1 warning，耗时 928.98 秒（15:28）；没有失败。唯一 skip 是 `tests/test_m2_guardrails.py:179` 的 Windows symlink 创建因 `WinError 1314` 权限不足；唯一 warning 是 Starlette `TestClient` 使用的 `anyio.abc.BlockingPortal` alias 弃用提示。
- **安全与范围：** 本次只跑本地 pytest，没有启动 Worker、排队、访问 provider 或费用；未读取、迁移或写入 M6 SQLite。REAL 测试开关保持关闭，provider 凭据从测试进程移除。已核验的 DeepSeek smoke 记录与三策略对照准备稿保持不变；本轮未提交或推送。
- **差异检查：** 仓库 Git fsmonitor IPC 曾返回错误，因此使用 `git -c core.fsmonitor=false diff --check`；退出码 0，无 whitespace errors。

| 命令 | 结果 |
|---|---|
| `tests/test_m2_guardrails.py::CandidateGitSnapshotTests::test_candidate_commit_has_isolated_parent_tree_and_traceable_diff`（REAL=0；移除 provider key 与 `GIT_CONFIG_*`） | PASS — 1 passed，26.77 秒。 |
| `\.venv\Scripts\python.exe -m pytest -q -rs`（REAL=0；移除 provider key 与 `GIT_CONFIG_*`） | PASS — 132 passed、1 skipped、1 warning，928.98 秒；跳过与警告原因见上。 |
| `git -c core.fsmonitor=false diff --check` | PASS — 退出码 0，无 whitespace errors。 |

### 2026-11-23 M6 生成代码工件与离线复评

- **修复的可复现性阻断：** 旧链路只把 `submit_code.source` 放在 evaluator 局部变量中交给 Docker，SQLite receipt 仅有 `model_response_digest`，无法恢复被评分的代码。现在顺序为：Provider tool response → 严格解析 `source` → SHA-256 内容寻址工件 → 读回并逐字节比对 → Docker 评分 → attempt 事务保存工件证据 → certification 事务关联评分 receipt。Candidate Git 快照仍表示 prompt/skill candidate，与生成代码工件分开保存。
- **工件与 SQLite：** 输出文件位于 `<sqlite 文件>.artifacts/sha256/<摘要前两位>/<完整摘要>.py`，上限 100 KB。临时文件写入并 fsync 后，以 Windows 同目录 no-replace rename / POSIX no-replace hard link 原子发布；相同内容幂等，已有路径内容冲突或读取摘要不符会失败。SQLite schema v12 新增 `model_output_artifacts` 与 `certified_output_artifacts`，保存 artifact、task、candidate、attempt、role、receipt 及不含 Provider endpoint/凭据和 host 环境的模型、任务版本、scorer、镜像摘要、sandbox/task 参数、seed 与 candidate Git commit provenance；触发器拒绝错误 receipt/evidence 关联。工件字节不写入 SQLite、Trace、普通 API、导出或 proposer 输入。
- **失败与历史数据：** 空响应、无效代码、Provider 失败、工件持久化失败和进程中断均不产生成功 receipt。文件系统与 SQLite 不能构成单一事务；SQLite 提交失败可能留下无 DB 引用的内容寻址文件，但 attempt 会失败/在恢复时标记为中断，无法认证。旧 M6 receipt 没有源代码工件时，复评明确返回 `history_incomplete`，不从 `model_response_digest` 猜测或重建代码。本轮没有打开、迁移或写入既有 `.evoagent/m6-threeway.sqlite3`。
- **离线复评：** `python -m evoagent audit-score --db <sqlite> --receipt-digest sha256:<64位十六进制>` 使用 SQLite `mode=ro` + `query_only`，按 receipt 定位并校验 artifact、candidate/attempt/receipt 关系、task digest、scorer/runtime provenance 和本机固定 Docker image digest；之后只用受限 Docker runner 重新评分，不构造 Provider、不修改实验记录。结果为 `consistent`、`inconsistent`、`unavailable` 或 `history_incomplete`。
- **M6 定向回归：** `tests/test_m6_real_evaluation.py` 与 `tests/test_m6_strategy_comparison.py` 合计 25 passed、6 skipped、1 warning（18.81 秒）。覆盖 mock Provider、保存/取回/幂等/篡改/内容冲突/中断后重试、评分字节一致、receipt 离线复评、历史不完整、错误 task/image 拒绝、无密钥泄露、API 不暴露生成源码以及 artifact-to-receipt SQLite 约束。6 个 skip：Windows 下创建 artifact/Candidate symlink 无权限（2 项）；本机未缓存固定 `python:3.12-slim-bookworm` 镜像，Docker 实际容器用例跳过（4 项）。1 个 warning 为 Starlette/AnyIO `BlockingPortal` alias 弃用。
- **全量后端回归：** REAL 设为 0、移除 `EVOAGENT_PROVIDER_API_KEY` 并清理进程继承的 `GIT_CONFIG_*` 后，`python -m pytest -q -rs` 首次为 136 passed、7 skipped、4 failed、1 warning（885.01 秒）。4 个失败均为迁移测试仍断言 schema v11；新建工件表后正确版本是 v12。将 `tests/test_engine.py` 和 `tests/test_worker.py` 的旧断言更新为 v12 后，重跑对应迁移测试为 4 passed（123.47 秒）；全量 pytest 未在断言更新后重新跑。7 个初次 skip 包括上述 symlink 权限与缺少 Docker image；无真实 Provider 请求。
- **静态检查：** `python -m ruff check evoagent tests` PASS；`python -m mypy evoagent` PASS（39 source files）；`python -m compileall -q evoagent tests` PASS；`git -c core.fsmonitor=false diff --check` 无 whitespace error，Git 仅报告 `QA_CHECKLIST.md` 和 `TECHNICAL_DESIGN.md` 的 LF→CRLF 工作区转换提示。
- **未完成验证与运维限制：** 本轮没有真实固定镜像可供离线 Docker 复评分，因此生产默认 Docker 重放路径由 mock/scorer/容器参数用例覆盖，但没有执行真实容器复评。数据库备份或移动时必须连同 `.artifacts` 目录保存；目前没有 artifact orphan GC/备份打包器。历史 M6 源码缺失记录持续是 `history_incomplete`。无 P1 代码阻断；上述 Docker 实际复评与工件备份/清理仍是 P2 运维验证项。

### 2026-11-22 M6 三策略配置与 queue/Worker 离线验收

- **新增配置：** `configs/m6-date-parse-hill-climb.yaml`（`hill_climb`，3 个候选）、`configs/m6-date-parse-ppc.yaml`（`ppc`，2 probes，regularization 关闭）、`configs/m6-date-parse-ppc-regularization.yaml`（`ppc`，2 probes，regularization 开启）。保留原 `configs/m6-date-parse.yaml` 的单任务 smoke 配置（3 attempts / 8192 tokens）及所有已存在试跑数据库不变。
- **共同契约：** 三份文件共用 `evoagent-coding-mini-v1@date-parse-v1` 的 Train/Gate task IDs 与 digest、DeepSeek profile/model/endpoint、evaluator/metric、初始 target/mutable path、proposer profile、`run_seed=20261120`、`evaluation_seed=101`、Docker image tag 与所有任务限制。三份 config 的 Gate `score_comparability_key` 相同，run manifest 分别记录策略设置。`queue-real` 在每次本地 Docker smoke 后冻结镜像 digest；下表的实际三组入队结果使用相同 digest。
- **统一预算：** 每组 `max_generations=1`、`max_attempts=5`、`max_tokens=10240`、未知字段按 1024 tokens 预留、模型输出上限 512、请求超时 15 秒、单任务 30 秒、每组 wall-time 120 秒。每组固定一条 Train 与一条 Gate task；每个 provider-backed attempt 最多一次工具调用，故每组请求上限为 3。

正常配置经真实本机 `queue-real` CLI 入队、真实 `PersistentWorker.poll_once()`/Engine 执行；使用临时 SQLite、本地 mock provider 和已验证的受限 Docker 容器执行编码任务。所有 mock 响应均未提供 usage，实际 token usage 保留 null，记账采用 reserve：

| 组别 | Train/Gate/总 attempts | Train/Gate/总 mock 请求 | Train/Gate/总 token 预算记账 |
|---|---:|---:|---:|
| Hill Climb | 1 / 4 / 5 | 0 / 3 / 3 | 2048 / 8192 / 10240 |
| PPC | 3 / 2 / 5 | 2 / 1 / 3 | 6144 / 4096 / 10240 |
| PPC + regularization | 3 / 2 / 5 | 2 / 1 / 3 | 6144 / 4096 / 10240 |
| **三组总计** | **15 attempts** | **9 mock 请求** | **30720 token 上限** |

- **边界用例：** 临时副本将 regularization 的 `max_changed_lines` 设为 1；PPC 完成两个 Train probe，composed candidate 被标为 INVALID，没有该候选的 Gate attempt 或请求。此用例共 3 Train + 1 baseline Gate attempts、2 Train / 0 Gate mock 请求，记账 8192 reserved tokens。配置文件保留正式 ablation 阈值 500。
- **请求失败：** Mock provider 在 Hill Climb 的第一个候选 Gate 请求返回 429。Worker 记录 Train baseline + Gate baseline + 1 个失败 Gate attempt，实际 1 次 Gate mock 请求，无重试；失败 attempt 计入 5 次上限，用量缺失按 reserve 记为 6144 tokens。
- **隐私/费用：** 测试进程 `EVOAGENT_ALLOW_REAL=0`，provider key 缺失；Worker 测试工厂只注入 mock provider，HTTP opener 被断言阻断。总真实 provider 请求为 0、费用为 0；SQLite 与候选仓库均在临时目录清理，既有试跑数据库未访问。
- **公平性限制：** 三组评测/总资源预算一致，但请求分配按策略原生流程不同（Hill Climb 的 3 个 candidate Gate 对比 PPC 的 2 个 Train probe + 1 个 Gate）。单 seed 仍只支持探索性报告；不能据此宣称因果提升。过滤拦截专测不是三组主预算计数的一部分。

| 命令 | 结果 |
|---|---|
| `\.venv\Scripts\python.exe -m pytest tests\test_m6_strategy_comparison.py -q -s`（REAL=0、无 key；本机 Docker 上下文） | PASS — 4 passed、0 skipped，142.08 秒；覆盖配置比较、三组 queue/Worker、过滤拦截和 HTTP 失败。默认受限沙箱首轮为 1 passed、3 skipped（无法连接 Docker Desktop），随后在本机 Docker 执行上下文完整复跑。 |
| `\.venv\Scripts\python.exe -m pytest tests\test_m6_real_evaluation.py -q -s`（REAL=0、无 key；本机 Docker 上下文） | PASS — 18 passed、1 warning，40.43 秒；warning 是 Starlette/AnyIO `BlockingPortal` 弃用提示。 |
| `\.venv\Scripts\python.exe -m ruff check tests\test_m6_strategy_comparison.py` | PASS — All checks passed。 |
| `git -c core.fsmonitor=false diff --check` | PASS — 退出码 0，无 whitespace errors。 |

### 后续正式三策略 REAL 对照命令（准备时尚未执行；后续结果见 2026-11-23 核验）

在同一个受保护 PowerShell 会话中提供 `EVOAGENT_PROVIDER_API_KEY`，并确认以下 SQLite 路径不存在或为空。先逐份预检，再入队三组，最后由同一个 Worker 顺序执行：

~~~powershell
$env:EVOAGENT_ALLOW_REAL = "1"
$comparisonDb = ".evoagent\m6-date-parse-three-strategy.sqlite3"

foreach ($config in @(
    "configs\m6-date-parse-hill-climb.yaml",
    "configs\m6-date-parse-ppc.yaml",
    "configs\m6-date-parse-ppc-regularization.yaml"
)) {
    .\.venv\Scripts\python.exe -m evoagent preflight-real --config $config
    if ($LASTEXITCODE -ne 0) { throw "REAL preflight failed for $config; nothing queued." }
}

\.venv\Scripts\python.exe -m evoagent queue-real --config configs\m6-date-parse-hill-climb.yaml --db $comparisonDb --allow-real
if ($LASTEXITCODE -ne 0) { throw "Hill Climb queue failed." }
\.venv\Scripts\python.exe -m evoagent queue-real --config configs\m6-date-parse-ppc.yaml --db $comparisonDb --allow-real
if ($LASTEXITCODE -ne 0) { throw "PPC queue failed." }
\.venv\Scripts\python.exe -m evoagent queue-real --config configs\m6-date-parse-ppc-regularization.yaml --db $comparisonDb --allow-real
if ($LASTEXITCODE -ne 0) { throw "PPC + regularization queue failed." }

\.venv\Scripts\python.exe -m evoagent.worker --db $comparisonDb
~~~

### 2026-11-23 M6 三组 REAL 对照逐 attempt 复算与 Hill Climb 同分理由修正

- **只读核验范围：** 使用 Python `sqlite3` 以 URI `file:.evoagent/m6-threeway.sqlite3?mode=ro` 和 `uri=True` 打开数据库，按 job ID 读取 `jobs`、`experiments`、`evaluation_attempts` 和 `candidates`。逐条读取 `task_results_json` 的 `input_tokens`、`output_tokens`、`cost_usd`、`tool_call_count` 与 `model_response_digest`；原始 SQLite 保持不变。本轮没有启动 Worker、重新排队或调用 DeepSeek。
- **策略及结果：** Job `job-d866f95054574bbfbe9b167383f3f8ec` 的 manifest 为 `hill_climb`，Job `job-ac204eb2a20244c8b0df295ec3c4baa2` 为 `ppc` 且 regularization 关闭，Job `job-5ce19dc01ab543068b7ff5bce8fe11e4` 为 `ppc` 且 regularization 开启。三组 Job/Experiment 均完成，配置都为 5 attempts 上限、10240 token 上限及每次未知用量 1024 token reserve。三组 `score_comparability_key` 相同：`sha256:12b0760671606c194ce5e21d58c85164d8cf30cfa85eecd640e38e03d428c391`。

| 策略 | 角色 | `attempt_id` | 输入/输出 tokens | Provider 请求 | `cost_usd` |
|---|---|---|---:|---:|---:|
| Hill Climb | Train baseline | `attempt-8045045b74d74c18bfe70a401dc6b4ec` | null / null | 0 | null |
| Hill Climb | Gate baseline | `attempt-a85d4bb6ad5c4b209d69032cef251146` | null / null | 0 | null |
| Hill Climb | Gate v1 | `attempt-6997806424ee4163b76c9ed9d2f2116c` | 424 / 236 | 1 | null |
| Hill Climb | Gate v2 | `attempt-166f8b5960264854b80d116c1dda9f0d` | 425 / 183 | 1 | null |
| Hill Climb | Gate v3 | `attempt-4d9a9e5a88db4948a6b8fbc3c06bce55` | 425 / 185 | 1 | null |
| PPC | Train baseline | `attempt-3bb4faae79bb4fcfbf56f5c8db939842` | null / null | 0 | null |
| PPC | Gate baseline | `attempt-09a30704ab7442bebe670aeffb22d42c` | null / null | 0 | null |
| PPC | Train probe 1 | `attempt-e29e48ae0c514903b1e8f51ad05a49c0` | 454 / 184 | 1 | null |
| PPC | Train probe 2 | `attempt-5c3dae8649204a7c8bcd899fda83222c` | 453 / 229 | 1 | null |
| PPC | composed Gate | `attempt-1fa1436ecb67453989f04c1a50e5f699` | 436 / 185 | 1 | null |
| PPC + regularization | Train baseline | `attempt-d02b7d219d16435fbe63c7e33dcd4c28` | null / null | 0 | null |
| PPC + regularization | Gate baseline | `attempt-2754500648b34bccb2173064a2d88a97` | null / null | 0 | null |
| PPC + regularization | Train probe 1 | `attempt-9357dad5a1bf4ff7a8dff0472c1ce609` | 454 / 253 | 1 | null |
| PPC + regularization | Train probe 2 | `attempt-7e73c9f4ea2040d49260c63faba79afa` | 453 / 207 | 1 | null |
| PPC + regularization | composed Gate | `attempt-fb88e620ad50401a884e3422327ce9dd` | 436 / 185 | 1 | null |

基线 attempt 的 usage 为 null 是因为这些 fixture baseline 没有发起 provider 请求；九个实际模型响应均有 input/output usage，费用仍均为 null。按实际请求汇总如下，PPC 两组的 composed Gate 输入各 436 tokens 均已计入总数：

| 策略 | Gate baseline → final frontier | 候选结果 | Train/Gate attempts | Train/Gate provider 请求 | Train 输入/输出 | Gate 输入/输出 | 总输入/输出 | 费用 |
|---|---:|---|---:|---:|---:|---:|---:|---|
| Hill Climb | 0.0 → 1.0 | v3 接纳；v1、v2 均为 1.0 并列，未进入单一 frontier | 1 / 4 | 0 / 3 | null / null | 1274 / 604 | 1274 / 604 | null |
| PPC | 0.0 → 1.0 | 两个 Train probe 完成，composed candidate 接纳 | 3 / 2 | 2 / 1 | 907 / 413 | 436 / 185 | 1343 / 598 | null |
| PPC + regularization | 0.0 → 1.0 | 两个 Train probe 完成，composed candidate 接纳；本记录未发生拦截 | 3 / 2 | 2 / 1 | 907 / 460 | 436 / 185 | 1343 / 645 | null |
| **合计** | — | — | **15 attempts** | **9 requests** | — | — | **3960 / 1847** | **null** |

- **修正汇总：** 之前的对话汇总将输入 token 报为 3088，漏计 PPC 与 PPC + regularization 两个 Gate attempt 的 436 tokens，因此少计 872；核实后的输入总数为 3960，输出总数 1847 不变。每组 3 次请求，三组合计 9 次，恰好达到而未超过 9 次上限。每组未知用量 reserve 配置为 1024 tokens；实际 provider 请求均有 usage，因此没有模型请求触发该预留。费用不能从应用记录核实，保持 null。
- **同分选择规则：** `EvolutionEngine._decide` 在超过父 frontier Gate 分数的候选中按 `(score, candidate_id)` 取最大值；同分时以字典序较大的 `candidate_id` 作为稳定 tie-break。该规则与本次 Hill Climb 的 v1/v2/v3 都为 1.0、最终选择 v3 一致，也符合现有单 frontier 测试预期。原 SQLite 中 v1/v2 的决策说明仍保留原文（“a higher-scoring candidate...”），因为本轮按要求不改数据库；代码已将此拒绝理由改成不声称分数更高的通用文案，并新增同分回归用例。
- **结论限制：** 这是单 seed 结果；PPC 两组比 Hill Climb 多两个 Train probe，仍不能据此声称等训练暴露或因果提升。单 seed 对照作为已完成的探索性 REAL 记录保留。

| 命令/检查 | 实际结果 |
|---|---|
| Python SQLite 只读查询，URI `file:.evoagent/m6-threeway.sqlite3?mode=ro`，逐 job/experiment/attempt 读取 | PASS — 15 个 attempt 全部 completed；逐 attempt usage 与 Gate 汇总见上表；原数据库未修改。 |
| `.\.venv\Scripts\python.exe -m pytest tests\test_engine.py::EvolutionEngineTests::test_equal_score_loser_reason_does_not_claim_a_higher_score -q`（修复前） | 预期 RED — 1 failed，仅拒绝理由仍声称有更高分候选；分数相同及 v2 frontier 选择断言通过。 |
| `.\.venv\Scripts\python.exe -m pytest tests\test_engine.py::EvolutionEngineTests::test_equal_score_loser_reason_does_not_claim_a_higher_score -q`（修复后） | PASS — 1 passed，29.32 秒。 |
| `.\.venv\Scripts\python.exe -m pytest tests\test_engine.py -q` | PASS — 15 passed，319.25 秒；无 skip、无 warning。 |
| `.\.venv\Scripts\python.exe -m ruff check evoagent\core\engine.py tests\test_engine.py` | PASS — All checks passed。 |
| `git -c core.fsmonitor=false diff --check` | PASS — 退出码 0，无 whitespace errors。 |

### 2026-11-23 M6 generation-zero REAL model baseline comparability修复

- **独立审核 P1 根因：** 旧 `CodingBenchmarkEvaluator` 的 generation 0 直接使用内置 `baseline_source`，该路径不调用 Provider；旧 REAL 实验随后用模型生成的 candidate 与此 fixture baseline 比分。两者的代码生成来源不同，Gate 差值不能解释为优化收益。历史 REAL SQLite 与 receipt 保留原样；其 `reference-v1` 结果不作为模型优化前成绩，也不能与新 model-baseline 协议的实验作收益比较。
- **基线协议：** 增加显式 `reference-v1` 与 `model-generated-train-once-v1`。DEMO/确定性 fixture 继续使用 `reference-v1`；新 REAL 实验只允许 `model-generated-train-once-v1`，旧 reference-baseline REAL job 不允许按新语义恢复。协议写入 Experiment config、run manifest、模型输出 provenance 和 FrozenEvaluationContract；`score_comparability_key` 纳入协议，因此 reference 与 model baseline 的分数不可混比，三种策略在同一协议下仍共享 score key。
- **一次生成、两种评分：** date-parse-v1 的 Train/Gate task 共享一个逻辑任务 ID，但使用不同 role 和独立 scorer cases；模型请求只接收任务 statement/公开输入，不接收私有评分 cases。Generation 0 使用未经优化的初始 prompt，在 Train 发出一次 Provider 请求；可信 evaluator 把返回代码写入内容寻址工件、读回逐字节校验后用于 Train 评分，并让 Gate evaluator 再读同一工件进行 Gate 评分，不需要第二次 baseline 请求。该复用仅属于同一个 baseline candidate 的 Train→Gate 评分；所有 candidate 仍各自请求并保存独立输出工件。
- **证据链与隔离：** provider request 记录关联 experiment/candidate/attempt/task/role、状态和有则记录的 token usage；artifact evidence 记录 SHA-256、任务 digest、模型/镜像/scorer 参数、初始 baseline candidate 和来源 attempt；`certified_output_artifacts` 把工件证据分别关联 Train 与 Gate receipt。Gate receipt 不用于 proposer context：Engine 的 `_training_feedback` 仅读取 Train certification，测试确认序列化 proposer context 无 Gate role/隐藏案例/Gate 分数。Gate 仍由 evaluator/storage 用于 admission。
- **任务完整性与失败边界：** Worker/REAL preflight 和每次评测都会把 YAML `input_digest` 与当前内置任务内容摘要比较；不匹配时在 Provider request 和评分 certification 前失败。缺 Key、timeout、HTTP 429、无效 tool 响应、工件/SQLite 持久化失败均有明确诊断；Provider 调用失败后没有隐式 HTTP 重试，缺失 token/cost 仍为 null，预算 reserve 单独记账。
- **三策略预算（每个 seed、每组）：** Hill Climb 为 5 attempts、最多 4 requests（Train model baseline 1 + 至多 3 个 candidate Gate）、10,240 tokens；PPC 为 5 attempts、最多 4 requests（Train model baseline 1 + 2 个 Train probe + 1 个 composed Gate）、10,240 tokens；PPC + regularization 与 PPC 相同上限。三组合计最多 15 attempts、12 requests、30,720 tokens；每次输出最多 512 tokens，故显式 output ceiling 为每组 2,048、合计 6,144 tokens。请求槽与预算由 SQLite/Worker 执行并可按 attempt 核对。三组资源上限一致，但 PPC 两组比 Hill Climb 多两个 Train probe，训练暴露不相同；单 seed 不能支持等训练暴露或因果收益结论。
- **Docker 离线复评：** 本机 Docker Desktop Engine `29.8.0 linux` 可用；实际固定镜像 `python:3.12-slim-bookworm` 的 ID 为 `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`。启用的测试通过真实受限容器评分 mock Provider 生成的源代码，并通过真实 Docker 执行只读 `audit-score` receipt replay；无外网 Provider 请求。
- **本轮范围：** 未访问 DeepSeek、未修改或迁移历史 SQLite、未排队、未恢复 Worker、未提交/推送/合并、未开始 M7。费用为 0（无真实 provider 请求）。

| 命令/检查 | 实际结果 |
|---|---|
| Docker Desktop `docker info --format '{{.ServerVersion}} {{.OSType}}'` | PASS — `29.8.0 linux`；固定镜像已在本地，ID 与记录一致。沙箱直接访问 Docker named pipe 返回 permission denied；获准宿主执行后查询和容器用例通过。 |
| `EVOAGENT_ALLOW_REAL=0`、移除 `EVOAGENT_PROVIDER_API_KEY` 与所有继承的 `GIT_CONFIG_*` 后，`.\.venv\Scripts\python.exe -m pytest tests\test_m6_real_evaluation.py tests\test_m6_strategy_comparison.py -q -rs` | PASS — 37 passed、1 skipped、1 warning，189.45 秒。唯一 skip 是 Windows symlink 创建权限；1 warning 是 Starlette/AnyIO `BlockingPortal` 弃用。固定 Docker 任务执行和 audit-score 离线复评均实际运行通过。全量 pytest 与静态检查仍待本轮最终验证。 |

**剩余问题：** 本轮修复了新 REAL 实验的 P1 基线不可比问题。历史 REAL 实验仍为静态 reference baseline，只有重新运行 model-baseline 协议才能产生可比较的模型基线，历史分数不追溯改写。未解决的 P2 运维项是 artifact 文件目录的 orphan GC/备份打包仍需另行实现；Windows symlink 专项安全用例因 OS 权限 skip。三策略单 seed 的训练暴露差异仍限制可作出的科学结论。

上方 189.45 秒的 M6 定向记录属于此前一次复跑；本轮最终 M6 定向复跑结果为下节所列的 181.32 秒，最终全量结果也已补在下节。

#### 最终全量回归与当前状态（2026-11-23）

- **全量 pytest 第一次结果：** 在 `EVOAGENT_ALLOW_REAL=0`、无 provider key、清理全部继承 `GIT_CONFIG_*` 后运行 `pytest -q -rs`，结果为 145 passed、6 skipped、5 failed、1 warning（921.55 秒）。失败包括 M4 wall-time 测试夹具缺少新 `provider_requests` 字段、三个 PPC Git 临时快照/引用错误，以及 Docker daemon 不可用时容器清理超时。为 M4 测试夹具补入 `provider_requests=0`；三个 PPC 失败用例在同样清理环境下独立复跑为 3 passed，未复现；Docker daemon 可用后容器集成复跑通过。
- **最终全量 pytest：** 再次以 REAL=0、删除 `EVOAGENT_PROVIDER_API_KEY`、清除所有 `GIT_CONFIG_*` 的 PowerShell 进程执行 `pytest -q -rs`，**149 passed、7 skipped、0 failed、1 warning，851.61 秒**。7 个 skip：2 项 Windows symlink 权限不足；5 项运行到 M6 模块时 Docker daemon 已停止，测试按设计报告 Docker unavailable。warning 为 Starlette/AnyIO `BlockingPortal` 弃用。
- **M6 定向最终复跑：** Docker Desktop 启动且固定镜像可访问后，执行 `pytest tests/test_m6_real_evaluation.py tests/test_m6_strategy_comparison.py -q -rs`，37 passed、1 skipped、0 failed、1 warning（181.32 秒）。mock provider 路径、三策略 request/attempt/token ledger、digest mismatch、失败不重试、artifact/receipt、Train/Gate 隔离及容器测试均覆盖；唯一 skip 为 Windows symlink 权限。
- **真实 Docker 离线复评：** `tests/test_m6_real_evaluation.py::DockerCodingTaskRunnerTests::test_simulated_provider_result_is_scored_and_persisted_by_real_container -q -rs` 最终代码复跑 1 passed（26.55 秒）。测试使用模拟 Provider，在固定 `python:3.12-slim-bookworm` 容器评分生成代码，并用 `audit-score` 实际 Docker 回放已持久化 receipt；回放前后 Provider 请求数不变。容器设置 `--network=none`，没有 DeepSeek/API 调用。
- **静态检查：** `python -m ruff check evoagent tests` PASS；`python -m mypy evoagent` PASS（39 source files）；`python -m compileall -q evoagent tests` PASS；`git -c core.fsmonitor=false diff --check` PASS（退出码 0）。Git 对 `QA_CHECKLIST.md`、`TECHNICAL_DESIGN.md`、`tests/test_hashing.py` 提示下次写入时 LF 将转 CRLF，没有 whitespace error。
- **统计口径与历史记录：** 2026-11-22/23 的 REAL smoke 和三策略 SQLite 均按 `reference-v1` 静态 baseline 运行；原数据库、receipt、attempt 与接纳结果完整保留。本次没有补写/迁移历史 SQLite。旧实验的 Gate 分数不能解释为真实模型优化前成绩，不能与新 `model-generated-train-once-v1` 实验合并汇总或宣称优化收益。新三策略预算比旧 9-request 实验多出每组 1 个模型 baseline 请求，理论上限为 12 requests、15 attempts、30,720 tokens。
- **仍未解决的 P2/科学限制：** 生成工件目录仍需独立的 orphan GC 和数据库+工件目录备份打包流程；Windows symlink 权限用例仍无法在本机执行。PPC 与 HC 的 Train probe 暴露不同，当前预算匹配只表示相同资源 ceiling，不代表等训练暴露；单 seed 不能支持因果收益结论。没有发现新的未修复 P1；M7 未开始。

### 2026-11-25 M6 第二轮独立审核 P2 跟进

- **保留的审核事实：** 第二轮独立审核报告全量 pytest 为 **148 passed、6 skipped、2 failed、1 warning**。当前工作区没有该次审核运行的完整 traceback/stderr，因此本节不把新的复跑结果改写成那次审核的结果，也不对缺少证据的历史错误声称已确认根因。
- **Docker sandbox cleanup：** 当前 Windows Docker CLI 为 29.8.0、context 为 `desktop-linux`；`docker info` 的 Client 信息可读，但 Server 连接 `npipe:////./pipe/dockerDesktopLinuxEngine` 失败（系统找不到文件）。固定镜像检查与孤儿容器查询也因同一 daemon pipe 失败，所以无法确认本轮固定镜像是否仍在本机，无法核验容器是否创建、启动、强制停止/删除或是否遗留孤儿。当前证据属于 Docker engine unavailable；不能将审核中的失败定性为真实 cleanup 缺陷，也不能算真实容器 cleanup 通过。
- **Sandbox 修正与证据：** `DockerSandbox._remove_container` 现在区分 Docker CLI/engine 不可用与实际清理拒绝：环境断开时抛 `DockerUnavailableError` 并写明 cleanup 未核实；清理超时或非 engine 的清理失败抛 `SandboxSmokeFailed`；engine 明确返回容器不存在视为已清理。smoke 超时仍在 `finally` 执行 `docker rm --force`，清理失败始终 fail closed。mock 测试覆盖超时后调用 force cleanup、engine 断开、清理拒绝。由于当前 daemon 不可用，容器级 stop/delete 与孤儿检查仍未覆盖。
- **PPC 临时 Git snapshot/checkout：** 审核只留下“临时 Git snapshot/checkout 失败”的摘要，没有失败用例名、退出码或 stderr。复跑前可观察到继承的 `GIT_CONFIG_*` 使仓库级 `git status` 打印 `fsmonitor_ipc__send_query` 错误；候选快照执行使用 allowlist 环境并移除这些变量。本轮给回归用例注入 `GIT_CONFIG_COUNT`/`KEY`/`VALUE`，确认这些值不会传入 Git 子进程。清洁环境下 `CandidateGitSnapshotTests` 与 PPC 测试通过，但这不能证明它就是审核失败的唯一原因；历史 PPC 失败根因仍未能从现有证据确定。
- **Token 预算边界：** 三策略各组配置仍为 `max_provider_requests=4`、`max_attempts=5`、`max_tokens=10240`，没有扩大调用预算。SQLite 事务式请求预留和 attempt 计数是硬约束。DeepSeek 请求体会收到 `max_tokens: 512`；这是 provider 输出参数，不能保证远端一定遵守。请求前将最终序列化 JSON 的 UTF-8 字节数作为输入预算代理，加上输出限额，与剩余预算比较并在超限时拒绝 dispatch。该字节代理不是 DeepSeek tokenizer 的经验证精确值，所以**总 token ceiling 仍是保守预留/事后结算约束，不是绝对硬上限**。usage 缺失时按逐请求输入字节 reserve 与输出限额记账；若返回实测用量超过预留，记入实际值并在之后的请求预留检查中停止继续 dispatch。用量无效或缺失仍为 null，不记为零。修正一条旧测试断言，使它按两个 provider request ledger 的实际输入预留与输出限额相加（合计 3,445），不再期待旧固定 reserve 4,096。
- **Worker 未决请求：** Schema v14 为 Provider request 保存 `dispatched_at`、预留、输出限额和 `outcome_unknown`。HTTP dispatch 前先持久化请求；恢复发现已 dispatch 但未结算的请求时标记结果未知并阻断自动恢复，避免将可能已收费的请求当作未调用。未假设 DeepSeek 支持供应商幂等键；逻辑 evaluation/receipt 幂等与供应商请求幂等仍分开。当前安全策略是停止并等待人工核对，没有自动清除 unknown 状态的操作命令。
- **定向回归：** 清理 REAL、Provider Key 和继承的 `GIT_CONFIG_*` 后，`pytest tests\test_m2_sandbox.py tests\test_m2_guardrails.py::CandidateGitSnapshotTests tests\test_ppc.py -q -rs` 为 **25 passed、2 skipped**（138.80 秒）；两个 skip 是 Windows symlink `[WinError 1314]` 与 junction `Access is denied`。`pytest tests\test_m6_real_evaluation.py tests\test_m6_strategy_comparison.py -q -rs` 为 **39 passed、6 skipped、1 warning**（36.45 秒）；1 个 skip 是 Windows symlink 权限，5 个 skip 是 Docker engine unavailable。warning 为 Starlette/AnyIO `BlockingPortal` 弃用。
- **单次全量回归：** 在 `EVOAGENT_ALLOW_REAL=0`、移除 `EVOAGENT_PROVIDER_API_KEY`、清除全部继承 `GIT_CONFIG_*` 后，沙箱外本机执行 `pytest -q -rs`，结果为 **161 passed、7 skipped、0 failed、1 warning，811.83 秒**。7 个 skip 是 2 个 Windows symlink 创建权限用例和 5 个需要 Docker 的 M6 集成用例；没有把它们算作通过。junction 用例在该全量运行中没有 skip。沙箱内 Starlette TestClient 的 AnyIO portal 曾卡在 Windows asyncio socketpair；同一 mock-only 用例在获准的本机上下文通过。
- **静态检查：** `ruff check evoagent tests` 首次发现一个随异常类型断言更新后遗留的未使用导入，删除后重跑为 PASS（All checks passed）。`mypy evoagent` PASS（39 source files）；`compileall -q evoagent tests` PASS。源码和文档修改前的 `git -c core.fsmonitor=false diff --check` 退出码为 0，只报告既有文件 LF→CRLF 提示；文档更新后再次执行的结果见下表。
- **本轮范围与结论：** 所有 Provider 测试使用 mock；没有调用 DeepSeek、真实 Provider、排队/恢复实验或修改历史 SQLite；没有费用、提交或推送。新协议的代码级 mock 与 token/恢复逻辑测试通过，但由于 Docker Server 和固定镜像当前无法核实，且审核 PPC 原失败无完整追踪，**尚不建议开展新协议 REAL smoke**。需先恢复 Docker Desktop daemon、核对固定镜像并完成真实容器 smoke/清理，再对历史 Git 失败拿到完整日志后确认归因。

| 命令/检查 | 本轮实际结果 |
|---|---|
| `docker info` | FAIL — Docker Client 29.8.0 可读；Server 连接 `dockerDesktopLinuxEngine` pipe 失败。 |
| `docker image inspect --format '{{.Id}}' python:3.12-slim-bookworm` | 未能检查镜像 — daemon pipe 不存在。 |
| `docker ps -a --filter name=evoagent-smoke --format '{{.ID}} {{.Status}} {{.Names}}'` | 未能检查孤儿容器 — daemon pipe 不存在。 |
| `.\.venv\Scripts\python.exe -m pytest tests\test_m2_sandbox.py tests\test_m2_guardrails.py::CandidateGitSnapshotTests tests\test_ppc.py -q -rs` | PASS — 25 passed、2 skipped，138.80 秒。 |
| `.\.venv\Scripts\python.exe -m pytest tests\test_m6_real_evaluation.py tests\test_m6_strategy_comparison.py -q -rs` | PASS — 39 passed、6 skipped、1 warning，36.45 秒。 |
| `.\.venv\Scripts\python.exe -m pytest -q -rs` | PASS — 161 passed、7 skipped、0 failed、1 warning，811.83 秒；一次完整运行。 |
| `.\.venv\Scripts\python.exe -m ruff check evoagent tests`（删除未使用导入后） | PASS — All checks passed。 |
| `.\.venv\Scripts\python.exe -m mypy evoagent` | PASS — 39 source files。 |
| `.\.venv\Scripts\python.exe -m compileall -q evoagent tests` | PASS — exit code 0。 |
| `git -c core.fsmonitor=false diff --check`（文档更新前） | PASS — exit code 0；有既有 LF→CRLF 提示。 |

### 2026-11-25 M6 最后一轮 Docker 与恢复安全验证

- **Docker Client/Server：** 当前 Docker CLI `29.8.0`、API `1.56`、context `desktop-linux` 可读取；`docker info` 和 `docker version` 的 Server 查询均以退出码 1 结束，错误为找不到 `npipe:////./pipe/dockerDesktopLinuxEngine`。因此本机 Docker Server 目前不可连接。
- **镜像身份：** 当前 `configs/m6-date-parse*.yaml` 只配置 `python:3.12-slim-bookworm` tag，`container_image_digest` 尚未冻结。历史验收记录的 digest 是 `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`，但本轮 `docker image inspect` 因 daemon pipe 不可用，无法核对本地 tag 是否仍解析到该 ID。没有用其他镜像代替，也没有通过 queue-real 产生新的 freeze。
- **容器盘点：** `docker ps -a --filter name=evoagent` 同样无法连接 daemon，当前无法确认是否存在 `evoagent-*` 遗留容器。本轮没有删除任何容器。
- **Docker 集成执行分类：** 下列 5 个测试都实际启动了 pytest，但在 Docker preflight 阶段因 `Docker engine is unavailable` 被 skip；这属于**环境无法运行**，不是集成通过或代码失败：
  - `DockerCodingTaskRunnerTests.test_real_local_container_executes_only_when_engine_is_available`
  - `DockerCodingTaskRunnerTests.test_simulated_provider_result_is_scored_and_persisted_by_real_container`
  - `M6QueueWorkerStrategyTests.test_queue_real_worker_reports_all_three_strategy_budgets`
  - `M6QueueWorkerStrategyTests.test_regularization_rejection_skips_composed_gate_request`
  - `M6QueueWorkerStrategyTests.test_provider_failure_is_not_retried_by_worker`
- **真实 Docker 结论：** 本轮没有真实容器 create/start/stop/delete 验收，无法确认超时后的 Docker force cleanup、非 root、无网络、只读根文件系统、cgroup 限制或孤儿容器清理；也没有通过真实 Docker 对 mock Provider 工件执行评分或 `audit-score` offline replay，因而本轮不能声称源码与实际容器评分输入已复核一致。历史文档保留 2026-11-23 在本地 engine 可用、image ID 为上述 digest 时的真实 Docker/offline replay 通过记录；它不是本轮环境的当前验证。
- **mock Provider 请求安全：** 单独复跑 7 项预算/恢复用例，**7 passed、0 skipped、1 warning（28.99 秒）**。覆盖逐请求预算边界、累计请求 cap（每组最多 4 次）、缺失与无效 usage 保留未知、实测用量超预留后停止后续请求、dispatch 后 Worker 崩溃将状态标为 unknown 并阻断自动重发。没有使用真实 Provider。
- **预算声明：** `max_provider_requests=4` 是持久化硬上限；`max_tokens=10240` 使用输入字节预留和 provider usage 事后记账，仍不是经 tokenizer 和远端执行保证的硬 token ceiling，也不是绝对费用上限。缺失 usage 按 reserve 记账；已知用量超过预留会阻止之后的新请求，但不能撤销已发请求的成本。
- **M6 定向与全量回归：** 关闭 REAL、移除 API Key 并清除 `GIT_CONFIG_*` 后，M6 全模块为 **39 passed、6 skipped、0 failed、1 warning（45.65 秒）**；skip 是 5 个 Docker integration 和 1 个 Windows symlink 权限用例。随后只运行一次完整 `pytest -q -rs`，结果为 **161 passed、7 skipped、0 failed、1 warning（957.83 秒）**。7 个 skip 为 5 个上述 Docker integration 与 2 个 Windows symlink 创建权限用例；没有将环境 skip 计作通过。warning 为 Starlette/AnyIO `BlockingPortal` 弃用。
- **最终静态检查：** `ruff check evoagent tests` PASS；`mypy evoagent` PASS（39 source files）；`compileall -q evoagent tests` PASS；`git -c core.fsmonitor=false diff --check` 在串行重跑时 PASS（exit code 0，有既有 LF→CRLF 提示）。第一次并行启动 compileall/diff check 时 PowerShell 因资源不足未能启动/返回 Out of memory；串行复跑均通过。
- **REAL smoke 就绪状态：** **尚未具备新协议 REAL smoke 的完整环境条件。** M6 mock 逻辑及未知请求恢复安全用例通过，但 Docker Server 不可用，当前固定镜像 ID 和容器清理也未能核实。需要 Docker Desktop Server 恢复后，先确认当前 tag 对应的 digest 与既定冻结环境一致，再实际运行 sandbox smoke、评分和 offline replay；如果 digest 不同，必须停止并解决镜像身份，不能替换评测环境。
- **剩余独立审核点：** 原第二轮 PPC 临时 Git 失败没有保存 traceback，本轮清洁环境 Git/PPC 测试通过但仍无法还原那次具体失败；token ceiling 仍是预留/结算而非硬费用上限；unknown Provider request 目前安全阻断恢复，但没有自动人工 reconciliation 命令。以上应在宣称 M6 最终 REAL 验收前单独审查。

| 命令/检查 | 本轮实际结果 |
|---|---|
| `docker info` / `docker version` | Client `29.8.0`、context `desktop-linux` 可用；Server 连接 named pipe 失败，exit code 1。 |
| `docker image inspect --format '{{.Id}}' python:3.12-slim-bookworm` | 环境无法运行 — Docker Server pipe 不存在，当前 image ID 未核实。 |
| `docker ps -a --filter name=evoagent --format '{{.ID}} {{.Status}} {{.Names}}'` | 环境无法运行 — 未能盘点遗留容器；未删除容器。 |
| 5 个 Docker integration tests（清单见上文） | **5 skipped** — 在 Docker preflight 明确报 engine unavailable；没有真实容器结果。 |
| 7 个 Provider request/token/Worker recovery 定向用例 | PASS — 7 passed、0 skipped、1 warning，28.99 秒。 |
| `.\.venv\Scripts\python.exe -m pytest tests\test_m6_real_evaluation.py tests\test_m6_strategy_comparison.py -q -rs` | PASS — 39 passed、6 skipped、0 failed、1 warning，45.65 秒。 |
| `.\.venv\Scripts\python.exe -m pytest -q -rs` | PASS — 161 passed、7 skipped、0 failed、1 warning，957.83 秒；单次完整运行。 |
| `.\.venv\Scripts\python.exe -m ruff check evoagent tests` | PASS — All checks passed。 |
| `.\.venv\Scripts\python.exe -m mypy evoagent` | PASS — 39 source files。 |
| `.\.venv\Scripts\python.exe -m compileall -q evoagent tests` | PASS — 串行重跑，exit code 0。 |
| `git -c core.fsmonitor=false diff --check`（文档更新前） | PASS — 串行重跑，exit code 0；有既有 LF→CRLF 提示。 |

### 2026-11-25 M6 Docker 恢复后的最终集成验证

- **执行位置与 Docker 身份：** Codex 限制沙箱内访问 Docker named pipe 时返回 permission denied；在用户授权的本机宿主 PowerShell 执行上下文中，`docker info --format '{{.ServerVersion}} {{.OSType}}'` 返回 `29.8.0 linux`。因此先前失败是沙箱访问权限限制，不是 Docker Server 故障。`python:3.12-slim-bookworm` 的 image ID 为 `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`，与历史 M6 记录一致；本轮未使用其他镜像。
- **容器盘点：** 测试前和测试后均以只读 `docker ps -a --filter name=evoagent` 检查，结果为空。没有删除既有容器；测试创建的临时容器由运行器清理。
- **真实隔离与生命周期：** `DockerSandbox.smoke()` 和真实编码任务运行使用上述固定 image ID。smoke 报告验证了 UID 65532（非 root）、零 effective capabilities、`no-new-privileges`、只读根文件系统、`/tmp` 限定 tmpfs、网络关闭、Docker socket 不可见，以及 128 MiB 内存、16 PIDs、0.5 CPU 限制。任务测试通过真实 Docker 创建并运行容器，正常结束后没有残留。
- **超时与 fail-closed：** 新增 `DockerCodingTaskRunnerTests.test_real_timed_out_task_forces_container_cleanup`：让隔离容器导入一个持续运行的 Python 模块，实际得到 `timeout`，捕获到运行器执行 `docker rm --force`，随后只读查询确认该唯一容器已不存在。`tests/test_m2_sandbox.py` 和 M6 测试中的 cleanup 拒绝、Docker 断连场景以 mock 验证 fail-closed；本轮没有人为断开真实 Docker Server 或模拟真实 daemon 删除拒绝。
- **Mock Provider 评分与离线复评：** `test_simulated_provider_result_is_scored_and_persisted_by_real_container` 使用本地模拟 Provider、临时 SQLite 和真实 Docker 对生成代码评分；baseline Train/Gate 共用已保存的同一源工件。随后 `audit-score` 通过同一固定镜像复评已保存 receipt，结果 `consistent`，原分数与复评分数相同；回放前后 Provider 请求数都为 2，未额外发请求。没有调用 DeepSeek，也没有读写历史 SQLite 或排队真实 job。
- **定向 Docker/M6 回归：** 在 `EVOAGENT_ALLOW_REAL=0`、无 `EVOAGENT_PROVIDER_API_KEY`、清除测试进程全部 `GIT_CONFIG_*` 后，执行 `.\.venv\Scripts\python.exe -m pytest tests/test_m2_sandbox.py tests/test_m6_real_evaluation.py tests/test_m6_strategy_comparison.py -q -rs`：**57 passed、1 skipped、0 failed、1 warning，207.63 秒**。该运行实际执行了原先跳过的容器 smoke、真实 Docker 评分/offline replay、三策略 queue/Worker、正则化 Gate 请求拦截、Provider 失败不重试，以及新增长期容器超时清理用例。唯一 skip 是 Windows symlink 权限不足。新增 timeout 用例单独执行 `.\.venv\Scripts\python.exe -m pytest tests/test_m6_real_evaluation.py::DockerCodingTaskRunnerTests::test_real_timed_out_task_forces_container_cleanup -q -rs` 也为 **1 passed，9.59 秒**。
- **测试断言修正与中间异常：** 首次单独执行原 5 个 Docker 用例时，3 passed、2 failed；失败是两个 token 预算测试仍写死旧的 6144/4096 常量，与当前按请求输入字节 reserve + 输出限额计算的 ledger 不一致。测试现已改为逐条累加持久化 `input_token_reserve + output_token_limit`，并校验不超过配置预算；生产记账逻辑未改。第一次全量运行曾得到 147 passed、2 skipped、2 failed、1 warning，随后 pytest 在生成失败 traceback 时触发 `MemoryError` / `INTERNALERROR`；其中三策略 Worker 单独复核一次出现 `CandidateSnapshotError`，随后的单测和最终全量均通过，未能确认该次快照错误的根因。另一次尝试没有返回可读取的进程终态，不计入测试结果。
- **唯一完整全量结果：** 最后一次完整执行 `.\.venv\Scripts\python.exe -m pytest -q -rs`，设置 `PYTEST_ADDOPTS=--tb=no`（仅关闭 traceback 展示，不改变测试执行），**167 passed、2 skipped、0 failed、1 warning，1260.82 秒**。两个 skip：`tests/test_m2_guardrails.py` 和 `tests/test_m6_real_evaluation.py` 中创建 symlink 时分别被 Windows 拒绝；warning 为 Starlette/AnyIO `BlockingPortal` 弃用。
- **静态检查：** `.\.venv\Scripts\python.exe -m ruff check evoagent tests` PASS；`.\.venv\Scripts\python.exe -m mypy evoagent` PASS（39 source files）；`.\.venv\Scripts\python.exe -m compileall -q evoagent tests` PASS；文档追加后的 `git -c core.fsmonitor=false diff --check` PASS（exit 0），仅有 `QA_CHECKLIST.md`、`TECHNICAL_DESIGN.md`、`tests/test_hashing.py` 的既有 LF→CRLF 提示。
- **本轮边界：** 全部 Provider 请求均为 mock，REAL 环境开关为 0、API Key 不存在、测试子进程不继承 `GIT_CONFIG_*`。历史失败和 Docker 不可用记录保留在本节之前；没有修改旧 SQLite、提交或推送。

### 2026-11-26 M6 新协议 REAL smoke 与验收差距核对

- **实验记录（最新独立审核确认）：** 数据库 `.evoagent/m6-baseline-smoke-20261126.sqlite3` 中的 experiment `experiment-e173808383f5424badda8667dfb620cb`、job `job-7b3ec9c375c64b2a8a1fb0e79a26e021` 均已完成。协议为 `model-generated-train-once-v1`，模型 `deepseek-flash`，策略 Hill Climb，任务为 `date-parse-v1` 的 Train/Gate 划分。
- **评分和用量：** Baseline Train `1.0`、Baseline Gate `1.0`、Candidate Gate `1.0`；候选因没有严格超过 frontier baseline 而被拒绝。共 3 次评测 attempt、2 次 Provider 请求。Baseline Train 为 434 input / 232 output tokens；Candidate Gate 为 424 / 188；合计 **858 input / 420 output tokens**。Baseline Gate 使用 Train baseline 工件复评，没有第三次模型生成。`cost_usd=null`；本地 Provider ledger 是执行证据，没有 DeepSeek 供应商账单作独立费用佐证。
- **工件与收据：** 固定镜像 `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`。Baseline 源工件 `sha256:6ec4875ef1691dc8935514f37cc1fa486b255503e19cf976bba2a4a2b7539464`（753 bytes），Candidate 源工件 `sha256:044d8947b0e7eaf106753fb6194a0cdfbb4d7f9cbef64f6e23cbb0525ce8db00`（552 bytes）。三张收据经真实 Docker 离线复评均为 `consistent`：Train baseline `sha256:ccbb45c530ccdf45969fb3fb0d88d2af8891523414d2b94d0b1ba2d11456f7a1`；Gate baseline `sha256:4b2c120bc999c9c3b304eb921c7cedc301b1110e2069c8a2d555c20fe649ee49`；Candidate Gate `sha256:56cdbc3704d0b0affe374021ab24a23f9d11d86c4eff741e134502acda972374`。配置中的 Train/Gate task input digest 分别为 `sha256:60700c183a433843d5cc429cd2a538f2ccc48a5c71a8701e087a789a5b59c3e7` 和 `sha256:6018f480f1461da3a47e4121e4ddffe489d78a529758b584e4dedb0bdcc054b2`。
- **审计复核入口：** 独立审核使用只读离线评分路径；receipt digest 与固定 image ID 是可复核引用。三个 receipt 的入口分别为：
  - `python -m evoagent audit-score --db .evoagent/m6-baseline-smoke-20261126.sqlite3 --receipt-digest sha256:ccbb45c530ccdf45969fb3fb0d88d2af8891523414d2b94d0b1ba2d11456f7a1`
  - `python -m evoagent audit-score --db .evoagent/m6-baseline-smoke-20261126.sqlite3 --receipt-digest sha256:4b2c120bc999c9c3b304eb921c7cedc301b1110e2069c8a2d555c20fe649ee49`
  - `python -m evoagent audit-score --db .evoagent/m6-baseline-smoke-20261126.sqlite3 --receipt-digest sha256:56cdbc3704d0b0affe374021ab24a23f9d11d86c4eff741e134502acda972374`
  本次文档更新没有重新运行这些命令；SQLite 保留的是原实验记录，未在本轮修改。独立审核的 `consistent` 结论已记录，但该次 audit stdout 没有另存为独立 transcript。
- **结论边界：** 本次是一个任务、一个策略、一个 seed 的 smoke。它验证新协议生成 baseline、同一 baseline 工件 Train/Gate 评分、候选请求、收据及离线重评的完整路径；所有成绩同为 `1.0`，因此没有模型优化收益证据，也不能回答哪种策略更优。

#### PLAN.md M6 Gate 逐项核对

| 验收要求原文 | 实现位置与对应测试 | REAL / mock / Docker 证据 | 状态 | 剩余缺口 |
|---|---|---|---|---|
| “Provide a user-configured LLM model provider/profile with API credentials read only from protected environment/secrets; never from UI text stored in logs.” | `evoagent/core/config.py`、`evoagent/runtime/provider.py`、`evoagent/worker.py`；`tests/test_m6_real_evaluation.py::test_provider_reads_key_only_when_calling_and_keeps_usage_nullable`、missing-key 与 API secret redaction 用例 | REAL：本次 DeepSeek request ledger 有 2 次请求记录；mock：Key 缺失、异常脱敏、HTTP 失败和无自动重试；Docker：模型调用在可信宿主，评分容器不接收凭据 | 通过 | `cost_usd` 无供应商账单佐证；实际费用保持 null。 |
| “Pin a legal, small reproducible Coding Task suite (or an approved public benchmark subset), deterministic task identity, baseline, evaluator versions and tool/runtime limits.” | `evoagent/evaluation/coding_tasks.py`、`coding_benchmark.py`、`scoring.py`、三个 `configs/m6-date-parse-*.yaml`；`test_any_task_digest_mismatch_fails_before_baseline_provider_request`、冻结配置测试 | REAL：date-parse Train/Gate task digest 与 scorer/runtime 配置有记录；Docker：固定 image ID `935c3c5b…03df` | 部分通过 | 目前证据只覆盖一个 repo-owned 逻辑任务；PLAN 没有写死多个任务数量，但任务多样性和区分力有限。 |
| “Run real limited coding tasks in the restricted sandbox; record real cost/usage only when measured. User explicitly opts in to live runs and their provider charges.” | `evoagent/cli.py`、`evoagent/worker.py`、`evoagent/runtime/sandbox.py`、`coding_benchmark.py`；M6 queue/Worker 和真实 Docker 评分测试 | REAL：本次 opt-in run 有 3 attempts、2 requests、858/420 tokens；Docker：三张 receipt 离线重评 `consistent` | 部分通过 | 单任务 smoke 已完成；费用未测量所以为 null，不能报告实际美元成本。 |
| “Compare HC/PPC/PPC+filters under identical evaluator contract and declared search budget; repeat seeds when affordable; report regressions, variance, uncertainty and any failed experiments without cherry-picking.” | `configs/m6-date-parse-hill-climb.yaml`、`m6-date-parse-ppc.yaml`、`m6-date-parse-ppc-regularization.yaml`；`tests/test_m6_strategy_comparison.py::test_three_configs_share_frozen_real_evaluation_contract`、`test_queue_real_worker_reports_all_three_strategy_budgets`、`test_regularization_rejection_skips_composed_gate_request` | mock：三策略的 5-attempt / 4-request 路径、regularization 拦截和 token ledger 已通过；REAL：旧三策略 SQLite 属于 `reference-v1`，本次新协议 REAL 只有 Hill Climb 一组 | 未通过（新协议比较尚缺） | 需在同一新协议、冻结契约和预算下实际运行 HC/PPC/PPC+regularization。PLAN 只说“when affordable”重复 seed，没有固定 seed 数；若不重复，需如实写单 seed 不确定性。 |
| “Gate: a verified reproducible real recipe and full per-task evidence exist. An actual performance improvement is an experimental question, not a release precondition.” | `evoagent/core/engine.py` baseline/certification；`coding_benchmark.py`；`evoagent/storage/model_artifacts.py`、`sqlite_store.py`；M6 offline replay | REAL：本次 run ID、任务 digest、request/attempt/token、baseline/candidate artifact digest 和 3 个 receipt digest 已保留；Docker：三张收据均 `consistent` | 通过（限本次单策略/单任务 recipe） | smoke 成绩不是策略比较；audit stdout 未归档为独立 transcript。整体 M6 仍因上一条未完成而未通过。 |

#### QA_CHECKLIST.md M6 相关条目

| QA 要求原文 | 实现/测试证据 | REAL / mock / Docker 证据 | 状态 | 缺口 |
|---|---|---|---|---|
| “User opt-in + model credentials outside repository, no surprise paid API calls.” | queue-real 双重 opt-in、Worker REAL 默认关闭、Provider 只从受保护环境读取 Key；M6 missing-key/preflight tests | 本次明确授权的 2 次请求；mock 默认关闭 REAL 与缺 Key 拒绝 | 通过 | 账单不能由应用独立核验，cost 保持 null。 |
| “At least one small legally usable, pinned coding-task suite and safe constrained runner produce raw per-task results and a reproducibility manifest.” | `coding_tasks.py`、`coding_benchmark.py`、`sandbox.py`、run manifest/SQLite；M6 task digest、queue/Worker 和 Docker 集成测试 | REAL：date-parse-v1 Train/Gate 的原始结果、digest 与 recipe 记录；Docker：固定镜像执行及离线复评通过 | 部分通过 | 一个逻辑任务已形成可复现 recipe；尚未覆盖不同类型任务。 |
| “Exact model-generated source bytes are atomically stored by SHA-256, verified on read, and proven byte-identical to the bytes scored in Docker; Candidate Git snapshots remain separate.” | `evoagent/storage/model_artifacts.py`、`coding_benchmark.py`；content-addressed save/read、modified artifact 和真实 Docker评分测试 | REAL：baseline/candidate artifact SHA 已记录；Docker：baseline 与 candidate receipt audit 一致 | 通过 | 本次文档记录 digest，不复制生成源码。 |
| “A read-only offline audit locates the saved source by receipt, verifies task and runtime identity, re-scores in the pinned sandbox without Provider calls, and refuses missing or mismatched historical evidence.” | `evoagent/evaluation/offline_replay.py`、`cli.py`；`audit-score` 测试和 fail-closed 历史证据测试 | Docker：本次 3 张 receipt 均 `consistent`；离线审计没有新增 Provider 请求 | 通过 | 本次独立审计 transcript 未另存；receipt/image 引用可重复核对。 |
| “Evaluation is run against an exact data/task-scoring/runtime contract; report total optimizer spend vs final evaluation spend separately.” | frozen evaluation contract、`summarize_usage`、SQLite request ledger；`test_three_configs_share_frozen_real_evaluation_contract` | REAL：Train 434/232、Gate Candidate 424/188 tokens 分开记录；Baseline Gate 重用 Train 工件 | 部分通过 | token 与请求有分角色记录；实际费用未被供应商账单核验，`cost_usd=null`。 |
| “HC/PPC/PPC+filter comparisons are labeled honestly; if repeated samples not feasible, report single-run uncertainty and do not invent significance.” | 三策略 configs/mock Worker 测试；STATUS 已区分旧 `reference-v1` 与新模型 baseline | REAL：本次只运行 HC；旧 REAL 三策略结果不得混用 | 未通过（新协议对照缺失） | 需至少一次新协议三策略对照；单 seed 只能报告探索性差异与不确定性。 |
| “Test commands and actual outputs are included in docs/STATUS.md. Screenshots are captured from the working browser, not synthetic dashboard mockups.” | 本文件保留历次 pytest/Ruff/mypy/compileall/Docker 命令结果；M5b 有真实 Edge/Playwright 证据 | REAL/Docker：本次已有 SQLite/audit 证据；M5b 浏览器截图来自工作浏览器 | 部分通过 | 没有为本次新协议 REAL smoke 单独归档浏览器结果页截图；本轮未重跑任何测试。 |
| “DEMO/reference baseline stays deterministic and has no Provider request or model-output artifact; a new REAL run refuses `reference-v1` and requires `model-generated-train-once-v1`.” | `coding_benchmark.py`、`engine.py`；`test_fixture_reference_baseline_does_not_call_provider_or_create_model_artifact`、`test_new_real_experiment_rejects_the_reference_baseline_protocol` | mock：reference 无 Provider、REAL 拒绝旧协议；本次 REAL manifest 使用新协议 | 通过 | 历史 `reference-v1` 实验继续与新协议隔离。 |
| “The model baseline uses the generation-zero unoptimized prompt and the configured Provider/model/settings/tool protocol; its generated source is immutable, verified on read, and linked to the baseline candidate, Train request/attempt, Train receipt and Gate receipt.” | `engine.py`、`coding_benchmark.py`、`model_artifacts.py`、`sqlite_store.py`；`test_model_baseline_uses_one_train_request_and_only_train_feedback`、artifact integrity tests | REAL：Baseline Train artifact、request、receipt digest 已核；Docker：Train/Gate baseline receipts 一致 | 通过 | — |
| “For a task with matching Train/Gate logical identity, generate the baseline source once and score that exact source through the common trusted Train/Gate scorer path; Gate evaluation creates no second baseline model request.” | `coding_benchmark.py::_train_baseline_result`、`engine.py::_baseline`；model baseline mock test | REAL：Baseline Train 和 Gate 均 1.0，使用同一 artifact；2 次总 Provider 请求中 baseline 只请求一次 | 通过 | — |
| “Candidate outputs are separate Provider requests/artifacts. Proposer input is derived from Train certification only; assert Gate cases, Gate receipts and Gate score are absent from proposer/lesson input.” | `engine.py::_training_feedback` / `_strategy_context`、`coding_benchmark.py`；`test_model_baseline_uses_one_train_request_and_only_train_feedback`、API non-disclosure test | REAL：Candidate Gate 是独立请求/工件；mock：proposer context 不含 Gate score/cases/receipt | 通过 | — |
| “Reject configured task digests that differ from the embedded task definitions before the first provider request or certified score.” | `coding_benchmark.py::validate_task_fixtures`、worker preflight；`test_any_task_digest_mismatch_fails_before_baseline_provider_request` | mock：digest 错配在 Provider 请求和 attempt/certification 前拒绝 | 通过 | — |
| “Reference and model-generated baseline protocols produce distinct `score_comparability_key` values; the three strategies using one protocol and frozen model/scorer/tasks/runtime produce one shared key.” | `evoagent/core/hashing.py`、config manifests；`tests/test_hashing.py::test_reference_and_model_baseline_protocols_are_not_score_comparable`、三策略 frozen contract test | mock/config：reference 与 model baseline key 不同；三份新协议 config key 相同。REAL 三策略尚未执行 | 通过（协议/配置层） | 新协议三策略 REAL 执行证据仍缺；旧三策略不能替代。 |
| “With `max_attempts=5`, `max_provider_requests=4`, `max_tokens=10240`, and `max_output_tokens=512`, each strategy is bounded at 5 attempts, 4 requests and 10,240 budgeted tokens; three strategies are bounded at 15 attempts, 12 requests and 30,720 tokens. Report that these are matched resource ceilings, while PPC has two more Train probes than HC and therefore different training exposure.” | 三份 `configs/m6-date-parse-*.yaml`；`test_three_configs_share_frozen_real_evaluation_contract`、`test_queue_real_worker_reports_all_three_strategy_budgets` | mock：HC/PPC/PPC+reg 正常路径每组 5 attempts / 4 requests；合计 15 / 12。PPC 比 HC 多 2 次 Train probe | 通过（资源预算配置和 mock 记账） | 每组配置记账预算不等于硬费用上限；新协议 REAL 三策略尚未跑。 |
| “Before each provider call, reject a serialized request-byte reserve plus output limit that exceeds remaining token budget; record the reserve and output cap per request. Treat actual usage above the proxy as a post-call overage and stop before subsequent requests; do not describe the token ceiling as absolute without a verified tokenizer/provider guarantee.” | `runtime/provider.py::provider_input_token_reserve`、`sqlite_store.py` request reservation、`budgets.py`；M6 token boundary/missing usage/overage tests | mock：边界、缺失 usage、超额后停发均覆盖；真实调用记录 usage 858/420 | 通过（实现按契约执行） | 输入预留是序列化 UTF-8 字节数，不是 DeepSeek tokenizer 计数；10,240 不是严格 token 或费用上限。 |
| “If a worker recovers an unfinished attempt with a dispatched provider request, persist `outcome_unknown` and block resume pending manual reconciliation. Do not use or assume provider idempotency keys; keep this separate from logical evaluation receipt idempotency.” | `worker.py`、`sqlite_store.py` provider request ledger/recovery；`test_worker_recovery_blocks_a_dispatched_request_with_unknown_outcome` | mock：dispatch 后模拟 Worker 崩溃，恢复标为未知并阻断自动重发 | 通过 | 人工 reconciliation 仍需运维/用户检查 Provider 账单或记录；没有自动供应商对账接口。 |
| “Exercise missing key, timeout, HTTP 429, invalid response and persistence failure with a mock Provider; failures never trigger an implicit additional Provider request and unknown usage remains null while reserve is reported separately.” | `runtime/provider.py`、M6 diagnostics/ledger；missing key、timeout/429/invalid response、persist failure 和 no retry tests | mock：上述失败分类与一次请求上限覆盖；本次真实请求成功 | 通过 | — |
| “When the exact pinned Docker image is available, run both the model-generated source scoring case and `audit-score` offline replay in a real restricted container with no Provider/network access.” | `runtime/sandbox.py`、`coding_benchmark.py`、`offline_replay.py`；真实 Docker M6 integration tests | Docker：固定 image ID `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`；本次 3 receipt offline replay `consistent` | 通过 | 本项完成的是单任务 smoke 的真实容器评分/replay，不替代三策略新协议 REAL 比较。 |

#### Benchmark 区分力与后续实验

- `date-parse-v1` 的 model baseline Gate 已为 `1.0`，分数上限同为 `1.0`。在严格超过 baseline 才接纳的规则下，候选没有可提升空间；本次同分拒绝是规则预期结果，存在明显 ceiling effect。
- 再在这个任务上跑三策略，仍能回答是否有策略导致 Gate 回退、候选能否保持满分、各策略产生多少请求/attempt/token/时间、regularization 会不会拦截候选，以及过程结果是否稳定；不能证明策略带来能力提升。当前日期解析任务可保留作容易的锚点任务。
- 最小的区分力扩展建议（本轮只提案，不新增或运行）：保留 `date-parse-v1`；增加 `inventory-aggregate-v1`（重复 SKU、退货/负数、缺失值的聚合，容易/中等）；再增加 `csv-normalize-v1`（引号、空行、格式错误及确定性错误策略，中等/较难）。全部用仓库自有代码与固定依赖，不下载或执行任意外部 benchmark；先明确任务输入格式、输出契约、测试器及难度，再冻结版本和 digest。
- 每个逻辑任务各自固定 Train、Gate 和最终 Sealed 样本。Train 反馈可给 proposer；Gate 案例、分数、receipt 和 admission 结果只留可信 evaluator/storage；Sealed 只对最终冻结候选运行。任务定义/评分器/Prompt 在揭示 Gate 结果前冻结。看到 Gate 后若修改任务或 Prompt，必须作为新 task/scorer/protocol revision 另开实验，不能继续当同一比较，也不能把旧 Gate 结果回灌 lesson store。
- 配对 seed 方案：每个 seed block 都为 HC、PPC、PPC+regularization 使用相同 task/scorer/runtime/model/settings、相同 `run_seed` 与 `evaluation_seed`，对三策略执行顺序随机化并逐 seed 报告 paired per-task score delta、回退、request/token/time 与不确定性。当前 request payload 没有向 DeepSeek 发送 seed；相同 seed 只配对应用/任务设置，不能保证供应商生成相同输出。多 seed 若不经济，报告单 seed 及其局限，不做显著性结论。PPC 两组比 HC 多 2 次 Train probe，这是算法定义导致的训练暴露差异；当前配置匹配的是资源上限，不是训练暴露。
- **共享 model baseline 评估：** 现有 `_baseline` 在每个 experiment 下创建并核验 baseline artifact/request/attempt/receipt；Provider 请求的 `run_scope` 和预算归属于各自 experiment。跨策略共享 baseline 文件可减少 2 次 baseline 生成（当前 12 次理论总请求降至 10 次），也可减少初始候选方差，但当前实现没有跨实验 provenance、预算分摊或共同 baseline protocol，不可手工复制文件后宣称仍是独立可比试验。若以后采用共享方案，须显式记录一个共享 baseline 来源/请求及每个 experiment 的引用，规定 setup 成本分摊，并变更协议/manifest；本轮与现有预算均不采用共享。

#### 当前三策略预算（现有单任务配置，不是费用保证）

| 策略 | Attempt 构成（上限） | Provider 请求构成（上限） | 每组上限 |
|---|---|---|---|
| Hill Climb | 1 Train baseline + 1 Gate baseline + 最多 3 个 candidate Gate = **5 attempts** | 1 次 baseline Train + 最多 3 次 candidate Gate；baseline Gate 复用 Train 工件 = **4 requests** | 10,240 budgeted tokens；每请求 `max_tokens=512`，输出参数合计最多 2,048 |
| PPC | 1 Train baseline + 1 Gate baseline + 2 Train probes + 1 composed candidate Gate = **5 attempts** | 1 baseline Train + 2 probe Train + 1 candidate Gate = **4 requests** | 同上 |
| PPC + regularization | 无拦截时与 PPC 相同：**5 attempts**；若 filter 拒绝 composed candidate，则测试实测 4 attempts | 无拦截最多 4 requests；filter 在 Gate 前拦截时，baseline Train + 2 probes = **3 requests** | 同上 |
| 合计（三个策略各一个 seed） | **15 attempts** | **12 requests**（一次策略比较的理论最大值） | **30,720 budgeted tokens**；最多 6,144 个输出 token 参数额度 |

`max_provider_requests=4` 由持久化 ledger 在发请求前硬拦截。token 预算的预留按请求 JSON 的 UTF-8 字节数近似输入 token，再加配置的 512 输出限制；未知 usage 计入 reserve，发现实际 usage 超预留后阻止后续请求。该值不是 tokenizer 验证的硬 token ceiling，也不是严格费用上限。若把任务扩到三个逻辑任务，代码会在每个相应 role attempt 内对每个 task 生成 Provider 请求；按当前策略形状，估算每组会从 4 增至最多 12 requests、整轮从 12 增至最多 36，且需要重算输入 reserve 和 token budget。此估算不代表配置已更改或批准扩预算。

#### 下一步与 Git 工作区状态

- **完成 PLAN 最低 M6 对照的下一步：** 使用现有三个 `model-generated-train-once-v1` 配置和相同 frozen contract 做一轮新协议 REAL 对照，单 seed 最多 12 次 Provider 请求、15 attempts、每组 10,240 budgeted tokens；报告满分任务的 ceiling effect、PPC 多出的 Train exposure、三组差异和单 seed uncertainty，不宣称收益。若希望回答“优化是否能改善 coding 能力”，先实现并冻结新增任务及对应预算，之后再开始该实验。
- 未来命令（仅供之后经授权的真实对照，本轮未执行）：在仓库目录中先确认 Docker Server 与冻结镜像，再用一个新的、被 `.gitignore` 忽略的 DB 排队三个策略：
  ```powershell
  $comparisonDb = '.evoagent/m6-model-baseline-threeway.sqlite3'
  .\.venv\Scripts\python.exe -m evoagent queue-real --config configs\m6-date-parse-hill-climb.yaml --db $comparisonDb --allow-real
  .\.venv\Scripts\python.exe -m evoagent queue-real --config configs\m6-date-parse-ppc.yaml --db $comparisonDb --allow-real
  .\.venv\Scripts\python.exe -m evoagent queue-real --config configs\m6-date-parse-ppc-regularization.yaml --db $comparisonDb --allow-real
  ```
  随后在已安全配置 `EVOAGENT_PROVIDER_API_KEY` 的同一 Worker 会话中设置 `$env:EVOAGENT_ALLOW_REAL = '1'` 并运行 `\.venv\Scripts\python.exe -m evoagent.worker --db $comparisonDb`。这些命令是后续方案，不是本轮执行记录；预算是上限，并非必须耗尽。
- **本次 Git 只读快照：** 分支 `feat/m6-real-evaluation`；`git -c core.fsmonitor=false status --short --branch` 显示 27 个已修改跟踪文件、14 个未跟踪条目，没有已暂存条目。已修改文件包含 M6 核心（`evoagent/core/{budgets,config,contracts,engine}.py`、`evoagent/runtime/{provider,sandbox}.py`、`evoagent/evaluation/fake.py`、`evoagent/storage/{sqlite_store,candidate_git}.py`、`evoagent/worker.py`、`evoagent/cli.py`、M6 tests/configs/docs），也包含 API、Web、M2/M4/M5b 等其他范围；未跟踪含 4 份 M6 YAML、`coding_benchmark.py`、`coding_tasks.py`、`offline_replay.py`、`scoring.py`、`model_artifacts.py`、`tests/test_m6_real_evaluation.py`、`tests/test_m6_strategy_comparison.py`，以及 `web/.vite/` 和未识别文件 `tic evolution engine•`。完整文件名见本次 `git status` 输出；未识别文件不要直接纳入。
- **建议将来分开审查/提交（本轮没有提交）：** (1) baseline/provider/artifact/ledger 核心与其单测；(2) Docker sandbox 生命周期与安全测试；(3) 三策略 YAML、预算与 queue/Worker 对照测试；(4) API/UI 对 M6 证据字段的兼容改动；(5) PLAN/QA/STATUS 文档证据。M2/M4/M5b 的独立修复应按对应范围拆开，不要随 M6 整批带入。提交前先逐文件复核已有改动和 staged diff。
- **不要纳入版本控制：** `.evoagent/` 的 REAL SQLite/WAL/SHM、模型生成的源码工件、密钥/Authorization、`.venv`、`web/.vite/`、本地测试/浏览器报告和输出；`.evoagent/` 当前被 ignore。保留源 SQLite 和工件原样。本轮仅更新本文件，没有运行 pytest、Ruff、mypy 或 REAL job。
- **M6 尚缺与建议：** 新协议 HC/PPC/PPC+regularization 的实际 REAL 对照是按 PLAN 明确列出的未完成项；重复 seeds 只有在费用可承受时要求，不是固定多 seed 数量；PLAN/QA 没有明确规定必须多个 benchmark task，但新增异质任务是解决 date-parse ceiling effect、增强结论区分力的必要后续。历史 `reference-v1` 三策略实验不能替代新协议对照。

### 2026-11-26 CandidateSnapshotError 离线修复与部分提交恢复

- **历史故障事实保持不变：** 实验 `experiment-f07109a5d8074e238fbb425b9faf3f28` / Job `job-bf51796ee25e4e908630f7ce90886859` 的既有审核证据仅能将失败定位到 candidate commit/ref 发布与 SQLite snapshot 登记窗口。历史 REAL 数据库和对应 Git/artifact 工件本轮未打开或修改；没有证据确认是 `update-ref` 或其他某一条命令导致原故障，根因仍为未知。
- **改动范围：** `evoagent/storage/candidate_git.py` 为 `CandidateSnapshotError` 增加结构化诊断，包括安全 operation、error category、exit code、最多 80 字符且脱敏的 stderr、completed/pending operations，以及 commit/ref/SQLite 是否完成。Git 命令失败、超时和启动失败分别分类。操作名只允许受限小写字符集。Git 子进程仍使用清洁环境、禁用 hooks/fsmonitor，并关闭用户级配置。
- **敏感数据边界：** 复用 Worker 已有的 `diagnostic_record` 持久化路径，将完整的安全诊断写进本地 job 错误记录；`engine.py` 给 experiment 状态事件和普通 API 的 `last_error` 使用不含 stderr 的安全摘要。API/export schema 没有新增字段；错误消息、stdout、数据库公开状态不包含 API Key、Authorization 凭据、Gate/Sealed 内容或源码。测试覆盖复合环境变量名、Bearer 凭据、敏感输出标记及 job 错误长度限制。
- **恢复协议：** commit/ref 与 SQLite 不构成跨系统原子事务。ref 尚缺时只恢复唯一匹配的 commit；核验 experiment 隔离仓库、candidate commit subject/ID、parent、tree、变更路径、diff 和候选文件字节后，使用只允许填补空 ref 的 compare-and-swap 发布。ref 已存在而 SQLite 行缺失时，重新核验现有 commit 并幂等补写 SQLite snapshot 行。多条匹配 commit、parent/内容/ref 不一致或竞争 ref 均拒绝恢复，不重写候选，不调用 Provider，不认证不完整快照。
- **故障注入结果：** A（commit 后、ref 发布前中断）从临时 Git 仓库辨认原 commit 并补 ref，通过；B（ref 已发布、SQLite snapshot 行写入前崩溃）临时 Worker 停止/租约过期/重启后补齐 snapshot，通过；恢复后完整 mock run 是 3 次 attempt、3 张认证、2 次正常 Provider 请求，没有重复认证或快照阶段请求。另覆盖不可达 commit、重复候选不产生额外 commit、不覆盖其他 ref、候选字节/parent/ref 冲突 fail-closed，以及 Git 与 SQLite 故障诊断持久化。
- **定向检查：** `.\\.venv\\Scripts\\python.exe -m pytest -q tests/test_m2_guardrails.py` 曾得 **12 passed、2 skipped**；最终版本又由完整 suite 覆盖。最终故障诊断定向命令（M2 stderr 脱敏 + Worker SQLite snapshot 失败阶段）为 **2 passed、0 failed、1 warning**。
- **M6 定向回归：** `.\\.venv\\Scripts\\python.exe -m pytest -q -rs tests/test_m6_real_evaluation.py tests/test_m6_strategy_comparison.py`：**48 passed、1 skipped、0 failed、1 warning，206.85 秒**。跳过项是 Windows symlink 创建权限不足。该执行实际通过本地 Docker 容器运行、超时强制删除、mock Provider 生成代码 Docker 评分及离线 receipt replay；Provider 全部为 mock。
- **完整回归：** `.\\.venv\\Scripts\\python.exe -m pytest -q -rs` 单次完整执行：**173 passed、2 skipped、0 failed、1 warning，1212.01 秒**。两个 skip 均为 Windows symlink 创建权限限制（M2 与 M6 各一个）；warning 为 Starlette 对 AnyIO `BlockingPortal` 别名的弃用提示。未将 skip 记为通过。
- **静态检查：** `.\\.venv\\Scripts\\ruff.exe check .`：All checks passed；`.\\.venv\\Scripts\\mypy.exe evoagent`：39 source files，无问题；`.\\.venv\\Scripts\\python.exe -m compileall -q evoagent`：通过；`git -c core.fsmonitor=false diff --check`：通过，只有既有 LF→CRLF 提示。
- **测试执行位置与边界：** 默认 Codex 沙箱的 Windows `TestClient` 本地 socketpair/accept 阶段受限而停滞；WSL 返回 `E_ACCESSDENIED`。最终 M6 与全量回归在获准的本机执行上下文运行，REAL=0、移除 Provider Key、清除 `GIT_CONFIG_*`。测试期间没有 DeepSeek/外部 Provider 请求、REAL job 排队或历史数据库访问。
- **剩余风险：** 仍无法从历史证据确定原 REAL 故障的具体触发命令。Git 与 SQLite 无法原子提交；如果 Git 对象已被清理、仓库损坏或出现歧义，恢复会安全失败，需要人工检查。CAS 只防止 ref 被覆盖；CandidateGitStore 未引入跨进程仓库锁，多个 Worker/Engine 同时写同一实验的共享 index/HEAD 仍有竞争风险；产品运行仍应保持单 Worker。Windows 文件锁导致的 Git 失败会留有结构化诊断并 fail-closed，但本轮没有并发写入压力测试。已失败的历史 Job 不会自动重排或恢复。
- **受控 REAL 对照条件：** 单 Worker、新数据库和新 candidate Git 根路径下，CandidateSnapshotError 的两类部分提交窗口均已由临时故障注入验证，M6 Docker 执行路径也已离线通过；因此具备开展一次新鲜、受控 REAL 对照的技术条件。该结论不证明旧 Job 根因已确认，也不授权或执行真实请求；若遇到 ref/parent/字节/provenance 不一致，必须停止并人工核验。

### 2026-11-26 CandidateSnapshotError 诊断 P2/P3 补充修复

- **本轮边界：** 只改候选 Git 快照诊断传播和自动化覆盖；没有调用 DeepSeek、排队/恢复 REAL Job，也没有打开或修改历史 `.evoagent` 数据库、candidate 快照或模型工件。测试进程设 `EVOAGENT_ALLOW_REAL=0`、移除 `EVOAGENT_PROVIDER_API_KEY` 与 `GIT_CONFIG_*`；调用 Provider 的测试均使用 mock。
- **阶段与操作状态：** `candidate_git.py` 统一追踪 `completed_stage`、`failed_stage`、`pending_stage` 及 commit/ref/SQLite 的 `not_started|succeeded|failed|unknown` 状态。commit 成功后 HEAD `rev-parse` 失败会保留 `git_commit_state=succeeded`、ref/SQLite 未开始；`update-ref` 命令失败且 ref 查询也失败会保留 `candidate_ref_state=unknown` 并要求 `candidate_ref_reconciliation`；snapshot verification 中的预期 `OSError` 转为 `CandidateSnapshotError`，记录 `filesystem_error` 与准确失败阶段。候选快照提交和发布后，Engine 将 SQLite 登记失败记为 `failed`，无法读回确认时记为 `unknown`，其最后成功阶段为 `snapshot_verification`。恢复扫描有单独的 `interrupted_commit_recovery` 阶段。
- **500 字符 JSON：** `serialize_bounded_diagnostic` 先脱敏、限各字段，再以完整 JSON 序列化；超长优先缩短 stderr，不能满足极端上限时退回明确的可解析 JSON（无法容纳诊断对象时为 `{}`）。输出使用 JSON Unicode 转义，避免孤立 surrogate 造成 SQLite 编码错误。测试覆盖 80 个非 ASCII 字符、中文/emoji/转义、超长 stderr、脱敏先于限长、精确 500 字符，以及 SQLite Job 错误实际写入再读回后仍可 `json.loads`。`SQLiteStore.fail_job` 的二次截断不会切断已限制在 500 字符内的该记录；`fail_attempt` 与 `fail_experiment` 的其他错误目前写入的是受控短文本/provider 分类摘要，不写 CandidateSnapshotError JSON。API Job 错误仍仅返回通用状态文案，experiment `last_error` 仍使用不含 stderr 的安全摘要，Trace 和 JSON/CSV export schema 未新增诊断字段。
- **未知异常与 P3 歧义：** 非预期异常由 Worker 写成 `worker_error` JSON，含 `unexpected_exception` 和 `manual_reconciliation`，不再只存异常类名，也不会自动当作可恢复快照。新增两条多匹配恢复回归：临时 Git 仓库中两个 commit 具有同一候选的 subject、parent、tree 和字节时，恢复以 `ambiguous_candidate_commit` fail-closed；Worker 级测试确认不发布 ref、不写 SQLite snapshot/certification、不多发 Provider 请求。结构化错误中 stderr 仅本地 Job 记录保存，Worker stdout、API 状态和导出不包含它。
- **新增覆盖：** 新增 9 个诊断/故障注入测试（M2 guardrails 7 个，M6 Worker 2 个），并更新已有 Worker Git/SQLite 阶段断言。定向故障命令 `python -m pytest -q tests/test_m2_guardrails.py tests/test_m6_real_evaluation.py -k 'commit_success_then_rev_parse_failure or update_ref_failure_with_unreadable_ref or snapshot_verification_oserror or multiple_unpublished_commits or unicode_and_oversized_stderr or serializer_can_fill_exact_limit or sqlite_job_error_roundtrip or ambiguous_candidate_recovery or unexpected_snapshot_exception or worker_persists_sqlite_snapshot_failure_stage'`：**9 passed、0 failed、59 deselected、1 warning**。之后完整 M2 Git guardrails：**19 passed、2 skipped、0 failed**；两个 skip 是 Windows symlink/junction 权限不足。
- **M6 / Worker 定向回归：** `.\.venv\Scripts\python.exe -m pytest -q -rs tests/test_m6_real_evaluation.py tests/test_m6_strategy_comparison.py`：**50 passed、1 skipped、0 failed、1 warning**；唯一 skip 是 Windows symlink 权限不足。当前执行环境 Docker Server 为 `29.8.0`，固定镜像 `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df` 存在，`python:3.12-slim-bookworm` 本地 tag 解析到同一 ID；真实 Docker smoke、timeout 强制删除、mock Provider 评分和离线 receipt replay 均执行成功。只读盘点没有发现遗留 EvoAgent 测试容器。`.\.venv\Scripts\python.exe -m pytest -q -rs tests/test_worker.py`：**15 passed、0 skipped、0 failed**。
- **静态检查：** `.\.venv\Scripts\ruff.exe check .`：通过；`.\.venv\Scripts\mypy.exe evoagent`：39 source files、无问题；`.\.venv\Scripts\python.exe -m compileall -q evoagent`：通过；`git -c core.fsmonitor=false diff --check`：通过，有既有 LF→CRLF 提示。
- **一次完整回归及交叉核验：** `.\.venv\Scripts\python.exe -m pytest -q -rs` 单次执行 **171 passed、11 failed、2 skipped、1 warning，1090.41 秒**。11 个失败的错误输出集中在 Git 子进程 `fatal: not enough memory for initialization`，引发候选快照与后续策略/Worker 用例失败。随后 `.\.venv\Scripts\python.exe -m pytest --lf -q -rs` 对同一 11 项隔离复跑，**11 passed、173 deselected、0 failed、1 warning，423.82 秒**。这支持“长时间全量执行期间 Git 子进程资源波动”的判断，但系统拒绝提供可用物理内存计数，故不能把资源根因视为已证明；全量命令本身仍记录为未通过。两次 pytest warning 均为 Starlette 对 AnyIO `BlockingPortal` 别名的弃用提示。全量两个 skip 分别为 M2、M6 的 Windows symlink 权限限制。
- **交付判断：** 本轮新增诊断、边界和 fail-closed 用例通过；M6 与 Worker 定向组通过，Docker 离线评分/replay 通过。由于完整 pytest 仍有 11 个未在同一次完整执行中通过的失败，且可用内存证据受限，暂不把全量验收标记为通过，也不建议据此直接进入新的 REAL smoke。应在资源稳定的受信任宿主取得一次全量干净结果后再评估；始终使用单 Worker、新数据库和 mock/REAL 运行授权边界。

### 2026-11-26 M6 全量 pytest Git 内存初始化失败专项诊断

- **保留历史结果：** 上一轮 `171 passed、11 failed、2 skipped` 和其后 11 项隔离通过的记录保持原样。原全量 pytest 的 stdout/stderr 未完整归档；本节不把缺失的异常补猜成 Git 内存错误。原失败清单的持久副本为本机忽略目录 `.evoagent/diagnostics/20261126-resource-investigation/original-full-failure-manifest.json`，其中顺序来自失败后重跑前的 `.pytest_cache/v/cache/lastfailed` 插入顺序，只能作为记录顺序，不能证明原运行的精确发生顺序。
- **原始 11 项失败证据：**

| 记录顺序 | 测试 | 可保留的异常和 Git 证据 |
|---:|---|---|
| 1 | `tests/test_m6_real_evaluation.py::DockerCodingTaskRunnerTests::test_simulated_provider_result_is_scored_and_persisted_by_real_container` | `CandidateSnapshotError`；Git `status`，退出码 128；stderr：`fatal: not enough memory for initialization`。 |
| 2 | `tests/test_m6_strategy_comparison.py::M6QueueWorkerStrategyTests::test_provider_failure_is_not_retried_by_worker` | `AssertionError`：期望 3 attempts、实际 0；下层 Git `rev-list` 退出码 128，同一条 Git stderr。 |
| 3 | `tests/test_m6_strategy_comparison.py::M6QueueWorkerStrategyTests::test_queue_real_worker_reports_all_three_strategy_budgets` | 只保留测试 ID；异常、Git 命令、退出码及 stderr 均未知。 |
| 4 | `tests/test_m6_strategy_comparison.py::M6QueueWorkerStrategyTests::test_regularization_rejection_skips_composed_gate_request` | 只保留测试 ID；异常、Git 命令、退出码及 stderr 均未知。 |
| 5 | `tests/test_ppc.py::PPCEngineTests::test_persistence_rejects_hidden_unbound_and_forged_train_evidence` | `CandidateSnapshotError`；Git `show`，退出码 128；stderr：`fatal: not enough memory for initialization`。 |
| 6 | `tests/test_ppc.py::PPCEngineTests::test_recovery_after_lesson_persisted_keeps_one_lesson_and_certificate` | 只保留测试 ID；异常、Git 命令、退出码及 stderr 均未知。 |
| 7 | `tests/test_ppc.py::PPCEngineTests::test_recovery_after_probe_persisted_reuses_attempt_and_certificate_budget` | 只保留测试 ID；异常、Git 命令、退出码及 stderr 均未知。 |
| 8 | `tests/test_ppc.py::PPCEngineTests::test_recovery_reuses_completed_probe_and_retries_only_running_probe` | 只保留测试 ID；异常、Git 命令、退出码及 stderr 均未知。 |
| 9 | `tests/test_ppc.py::PPCEngineTests::test_train_probes_compose_gate_candidate_and_reuse_persistent_lesson` | 只保留测试 ID；异常、Git 命令、退出码及 stderr 均未知。 |
| 10 | `tests/test_worker.py::PersistentSQLiteWorkerTests::test_cancel_at_engine_checkpoint_and_resume_without_repeating_baseline` | 取消预期在 Git `init` 错误后失败；Git 退出码 128，stderr 为同一条内存初始化错误。保存的摘录没有更精确的 Python 异常类型。 |
| 11 | `tests/test_worker.py::PersistentSQLiteWorkerTests::test_lost_worker_cannot_write_after_same_worker_id_reclaims_job` | `AssertionError`：checkpoint timeout；Worker 输出 `git_start_failed`。这是 Git 进程启动阶段的 Python `OSError`，没有 Git 退出码；底层 Win32/OSError 编号和 stderr 未持久化。 |

已知 `fatal: not enough memory for initialization` 是 Git 子进程自己的 stderr，并以退出码 128 返回；已保存的 traceback 中没有 Python `MemoryError`。第 11 项是另一个启动失败类别。原始全量 transcript 缺失，不能确认其余 6 项是否都由同一 Git 错误引起。

- **宿主和进程资源基线：** 原失败前的本机快照记录 16 GiB 物理内存、memory load 85%、可用物理内存约 2.26 GiB、commit charge 约 26.3/29.8 GiB、可用 commit 约 3.45 GiB。只读清点到 3 个早于该测试日启动、父 PID 已不存在的 `git.exe`，各有 141 个句柄和约 54–60 MiB 私有内存；三者合计约 168 MiB。TEMP 有 778 个 `tmp*` 目录、24 个空的 `evoagent-hooks-*` 目录，目录时间早于受控复跑。它们可能增加宿主压力，但没有证据证明这些项目由原失败测试创建。
- **原失败节点同序组合复跑：** 使用真实 Docker、`EVOAGENT_ALLOW_REAL=0`、未设置 Provider Key、无 `GIT_CONFIG_*`，按上表顺序运行 11 个 nodeid：**11 passed、0 failed、1 warning，pytest 371.02 秒**；warning 为 Starlette 的 `BlockingPortal` 弃用。运行期间最低可用 commit 约 1.04 GiB、最低可用物理内存约 1.25 GiB；Python 测试进程树峰值约 91.9 MiB / 356 handles，采样到的并发 Git 子进程最多 3 个。TEMP 的 778 / 24 数量前后不变；Docker 版本与容器列表前后不变。该复跑降低了可重复性疑虑，但不能单独证明代码无缺陷。
- **完整受控回归：** 在同样关闭 REAL、移除 Provider Key 和 `GIT_CONFIG_*` 的受信任 Windows 执行环境运行一次 `pytest -q -rs --tb=long`。**182 passed、2 skipped、0 failed、1 warning，pytest 1516.40 秒**。两个 skip 都是 Windows symlink 权限不足（M2 guardrail 与 M6 real evaluation）；warning 是 Starlette 对 AnyIO `BlockingPortal` 别名的弃用。没有 Docker skip，Docker 测试实际执行。
- **完整回归资源曲线：** 运行开始时 memory load 76%、可用物理内存 3.73 GiB、commit charge 26.20/29.76 GiB、可用 commit 3.56 GiB。1373 个一秒采样中，最低可用物理内存 1.10 GiB（load 93%）；最低可用 commit 1.12 GiB（charge 28.64/29.76 GiB）；运行结束时可用物理内存 1.40 GiB、可用 commit 1.48 GiB。测试进程树 Python 私有内存峰值约 102.6 MiB、句柄峰值 371；按 5 分钟区间的 Python 内存中位数约 73.9–90.4 MiB，没有持续增长趋势。系统进程数在 439–468 间波动。采样到 1330 个不同的测试树 Git PID，测试树同时存活最多 3 个；一秒采样会漏掉短于采样间隔的进程，1330 是观测计数，不是完整调用数。测试退出后没有留下 pytest 树 Git 子进程。
- **Docker、临时资源及文件清理：** 完整回归前后 Docker Server 均为 `29.8.0`，Docker 引擎报告内存 8,204,099,584 bytes；`docker ps -a` 前后均为同 3 个、已停止且与 EvoAgent 无关的旧容器，列表没有新增项。资源日志在测试约 15–18 分钟区间观察到 Docker CLI 子进程；当时 commit 可用量下降，最低物理内存样本也落在该区间附近，但 commit 最低点在随后，因此不能把宿主压力单独归因于容器。TEMP `tmp*` 仍为 778、hook 目录仍为 24；24 个 hook 目录均为空且都早于运行创建。本次正常执行没有观察到临时目录净增或残留测试容器。原先 3 个旧 Git 进程在完整回归前后相同，属于运行前已存在的后台/孤儿进程，不是本次 pytest 留下的进程。
- **Git 调用生命周期检查：** `CandidateGitStore._git` 使用 `subprocess.run(..., timeout=15, stdin=DEVNULL, capture_output=True, shell=False)`；Python 在超时分支会终止并等待子进程，管道由 `subprocess.run` 回收。未发现生产代码中的无界 `Popen` 路径。`tests/test_m2_guardrails.py::run_git` 测试 helper 使用 `subprocess.run(capture_output=True)` 但没有 timeout；这会使挂住的测试 Git 命令阻塞用例，不过本轮没有观察到该情况，也没有证据将它关联到内存初始化失败，因此没有为本次诊断额外改测试代码。pytest 配置未启用 xdist；没有发现 Git 子进程累计增长或本轮临时目录增长证据，因此没有改 CandidateGitStore，也没有新增源代码测试。剩余 24 个旧 hook 目录的创建者/生命周期不可还原，本轮没有删除。
- **根因判断：** 新的 11 项组合在较低的可用 commit 下通过，完整 pytest 也曾在可用 commit 降至 1.12 GiB 时通过。因此“全量测试必然耗尽内存”或某个固定 commit 阈值都不成立。原失败期间没有连续采样，故无法证实精确触发点。最有证据支持的解释是 Windows 宿主当时有较高且波动的系统级 commit 压力，Git 初始化或进程启动遭遇瞬时资源分配失败；3 个长期 Git 孤儿和旧 hook 目录是可见的背景负担，但单独不足以证明根因。不能排除文件/进程竞争或其他外部负载，原失败根因仍标记为“未完全确定”，不以隔离复跑通过取代历史失败。
- **静态检查：** `ruff check .` 通过；`mypy evoagent` 对 39 个源文件无问题；`python -m compileall -q evoagent tests` 通过；`git -c core.fsmonitor=false diff --check` 退出码 0。diff check 只显示既有文件的 LF→CRLF 提示。
- **诊断材料：** 原失败清单、原始基线、定向/全量 stdout 与 stderr、每秒 JSONL 采样和派生统计保存在 `.evoagent/diagnostics/20261126-resource-investigation/`，该目录受 `.gitignore` 忽略。全量监控摘要中的 Python/Git 私有内存聚合字段没有读出 OrderedDictionary 值；上述内存/句柄峰值从原始 `*.resources.jsonl` 的逐进程数据重新计算，原始日志未改写。无密钥写入这些日志。
- **后续只读观察：** 2026-11-27 10:16（Asia/Shanghai），完整 pytest 结束数小时后宿主内存已回到 80% load、可用 commit 4.98 GiB；Docker Desktop 当时已停止，因此该时间点的 Docker 查询失败，不影响前夜 Docker 可达期间的测试结果。另观察到一条 10:12 启动、父进程已不存在的 Git 进程；它不在全量测试结束时的进程清单里，不能归因于 pytest，本轮同样未清理。
- **交付判断：** 本轮真实证据不支持 CandidateGitStore 子进程/临时目录在正常完整执行中的持续泄漏；全量和原失败组合均已单次/同序复跑通过。该证据可以交独立审核复核诊断，但旧 11 项失败的确切根因仍未知，不能写作永久修复或完全消除资源波动。没有调用真实 Provider、启动 REAL Worker、重排历史 Job、修改历史 SQLite/候选快照/模型工件或提交代码。

### 2026-11-28 Hill Climb REAL smoke 与 2026-11-29 协议/provenance 修复

- **HC REAL smoke 结论：单策略 REAL smoke 证据链通过。** 用户提供的 Windows 宿主复评结果已记录；本轮仅以 SQLite `mode=ro`、`PRAGMA query_only=ON` 核对 `.evoagent/m6-hc-smoke-20261127.sqlite3` 的已存在记录，没有修改数据库。文件名日期为历史命名，实验发生于 **2026-11-28 08:59 UTC**。Experiment `experiment-6e4b559efa754256894e6f45f7a0d596`、Job `job-b83d65f7b0b34be0b065a256ecc491b7` 均 completed；协议 `model-generated-train-once-v1`，模型 `deepseek-flash`，策略 Hill Climb，任务 `date-parse-v1`，seed `20261120`。
- **本次配置与实际消耗：** max generations 1；attempt 上限 3，实际 3 completed attempts、3 certified receipts；provider 请求上限 2，实际 2 succeeded requests；`max_tokens=8192`、`unknown_token_reserve=1024`、单次输出上限 512 tokens；task wall limit 30 秒、整轮 wall limit 120 秒。实记 usage 为 858 input、363 output、1,221 total tokens，`cost_usd=null`。本地 ledger 是 Provider 请求/usage 证据，不是供应商账单。
- **评分与 admission：** Baseline Train 1.0、Baseline Gate 1.0、Candidate Gate 1.0。候选没有严格超过 baseline，因此按策略拒绝。该结果不表示策略性能提升。
- **收据及离线复评：** 三张 receipt 均经用户 Windows 宿主使用固定 Docker 环境复评为 `status=consistent`、`original_score=1.0`、`replayed_score=1.0`、`reason=scores_and_task_outcomes_match`；复评前后数据库 SHA-256 不变。receipt：
  - Train baseline：`sha256:8d4940df8ae2b55b8c6bbfbe46370a78d285eb3150740cdfaf4e92b304a92852`
  - Gate baseline：`sha256:0078f83e77fc0837d24bb270e2fc88b985fe36d85220bfed99ea80d6d2ad4566`
  - Candidate Gate：`sha256:8b51e59c0b20f207a54c283e540fb0acefe86a567f6a2c4c560fe61640665ad0`
  Candidate Git snapshot、artifact SHA-256 与 SQLite 绑定经独立审核确认一致；本次 smoke 没有复现历史 `CandidateSnapshotError`，但这不能确定或修正旧失败的具体根因。
- **新协议：** 保持历史 `model-generated-train-once-v1` 的角色级提示语义；新增 `model-generated-shared-context-v2`，为同一逻辑任务提供一致冻结的公开 statement/examples。baseline 仍只生成一次 Train 代码并由 evaluator 用同一工件评分 Gate；candidate 另行请求。Gate cases、期望值、收据分数及 admission feedback 不进入 prompt。`queue-real` 和 `preflight-real` 现在只接受 v2；历史 v1 SQLite receipt 仍用原 v1 digest 验证。四份 M6 REAL YAML 已切到 v2，协议字段进入 comparability key，故 v1/v2 不会混合比较。
- **评分 provenance：** v2 receipt version 2 包含当前工作树 scorer identity manifest 和 manifest digest。Manifest 对以下完整源文件字节计算 SHA-256：`evoagent/core/contracts.py`、`evoagent/evaluation/coding_benchmark.py`、`coding_tasks.py`、`execution.py`、`scoring.py`、`evoagent/runtime/sandbox.py`；同时绑定 scorer/evaluator ID、冻结 task ID/input digest、runtime image identity 与 task limits。摘要按当前磁盘字节计算，不依赖 Git HEAD，因此未提交修改会改变身份。v2 的 FrozenEvaluationContract version 3 将同一 identity digest 纳入 `score_comparability_key`，scorer 代码或评分配置变化后不会被当作同一评分契约。SQLite 在写入时验证 receipt version 和身份；只读 offline replay 在 Docker 运行前重新计算并比对。v2 artifact provenance 还绑定 scorer identity digest 和 public-context digest。旧收据与 version-2 comparison contract 不回填字段、不重新签名；API/导出仍只输出现有安全 task view，不返回工件源码、Gate case 或 scorer stderr。
- **本地测试：** `EVOAGENT_ALLOW_REAL=0`；各测试 PowerShell 会话移除 `EVOAGENT_PROVIDER_API_KEY` 和全部继承的 `GIT_CONFIG_*`；provider 使用 `SimulatedCodingProvider` 或 mock。定向命令 `.\.venv\Scripts\python.exe -m pytest tests/test_scorer_identity.py tests/test_m6_strategy_comparison.py::M6StrategyConfigTests::test_three_configs_share_frozen_real_evaluation_contract tests/test_m6_real_evaluation.py::RealPreflightTests::test_preflight_rejects_legacy_generation_context_before_docker tests/test_m6_real_evaluation.py::RealModeSafetyTests::test_model_baseline_uses_one_train_request_and_only_train_feedback tests/test_m6_real_evaluation.py::RealModeSafetyTests::test_v2_freezes_shared_public_context_and_binds_scorer_identity -q -rs`：**7 passed、1 warning，18.29 秒**。
- **相关回归：** `.\.venv\Scripts\python.exe -m pytest tests/test_engine.py tests/test_worker.py tests/test_m6_real_evaluation.py tests/test_m6_strategy_comparison.py tests/test_scorer_identity.py -q -rs -k 'not worker_persists_tool_call_results_and_api_never_exposes_secret_or_gate_data'`：**78 passed、7 skipped、1 deselected、1 warning，614.95 秒**。7 skips：1 个 Windows symlink 创建限制、6 个 Docker 集成场景因 Codex 沙箱不能连接本地 Docker Engine / 无法确认 image 而跳过；warning 为 Starlette/AnyIO `BlockingPortal` 弃用。1 个 deselected 是下方有界 API 诊断用例。该结果不是全量 pytest。
- **比较键最终复验：** 在 V2 FrozenEvaluationContract v3 加入 scorer identity digest 后，重跑 `tests/test_hashing.py`、`tests/test_scorer_identity.py`、三策略配置、legacy preflight、V1/V2 baseline 与 receipt 测试：**15 passed、1 warning，20.93 秒**。其中核实 V1 contract 仍为 version 2 且不带 scorer digest，V2 contract 带 scorer digest，评分配置变化会改变 V2 comparability key。
- **最终静态检查：** `.\.venv\Scripts\ruff.exe check evoagent tests` PASS；`.\.venv\Scripts\mypy.exe evoagent` PASS（41 个源文件）；`.\.venv\Scripts\python.exe -m compileall -q evoagent tests` PASS；`git -c core.fsmonitor=false diff --check` PASS（exit 0；只有既有 LF→CRLF 提示）。本轮没有执行全量 pytest。
- **Windows API/socketpair 有界诊断：** 单独运行 `tests/test_m6_real_evaluation.py::RealModeSafetyTests::test_worker_persists_tool_call_results_and_api_never_exposes_secret_or_gate_data`，外层 PowerShell 设 60 秒 `WaitForExit`，超时后终止测试进程。该用例未完成，不能计为通过。stdout/stderr 留在忽略目录 `.evoagent/diagnostics/m6-protocol-provenance-20261129/`。Docker 只读连通性查询在 Codex 执行环境返回 `permission denied ... dockerDesktopLinuxEngine`；这区分为执行沙箱权限限制，不能据此断言宿主 Docker Server 故障，也没有申请提权。
- **范围与结论：** 本次没有发出真实 Provider 请求、启动真实 Worker、排队/恢复 job、改动任何历史 SQLite/artifact/receipt/Candidate Git snapshot、清理旧诊断目录或执行 Git 提交。P0/P1 未发现。V2 已解决未来 REAL 请求的公共任务上下文不一致，并用 scorer identity 绑定 receipt、artifact provenance 与比较键；历史 V1 prompt 仍是 Train 带例子、Gate candidate 不带例子，因保护历史语义不回写，属于解释旧实验时的 P2 限制，V1 数据不可与 V2 混合。当前仍有 v2 REAL smoke 未执行、PPC 与 PPC+Regularization REAL 实验及最终三策略对照未完成；沙箱 Docker 权限和 API 有界诊断未完成是本地验证限制，不记作通过。代码已具备独立审核条件；M6 验收仍待完成。

### 2026-11-29 M6 v2 identity freeze 独立审核修复（离线）

- **范围与安全：** 本轮响应独立审核 P1-1/P1-2 和 P2-A/B/C。每条 pytest/static 命令运行前均设置 `EVOAGENT_ALLOW_REAL=0`、移除 `EVOAGENT_PROVIDER_API_KEY` 和所有继承的 `GIT_CONFIG_*`。Provider 测试仅用 `SimulatedCodingProvider` / mock；策略 Worker 路径显式阻断真实 HTTP。没有触碰历史 REAL 数据库、artifact、receipt 或 Candidate Git 仓库；没有真实 Provider 请求、队列新的 REAL job、提交或推送。
- **身份冻结：** 新 REAL 实验创建时存完整 `EvaluationIdentityManifest` JSON、manifest digest 和 `RunManifest v4`，并将 identity digest 纳入 `FrozenEvaluationContract v4` / `score_comparability_key`。身份 v3 同时绑定工作树源码 SHA-256、解析后的评测配置及可恢复公开任务上下文。创建 INSERT 前在 SQLite 事务内复核身份；Worker 在领取执行和恢复前验证；SQLite 在 attempt 创建/完成、Provider reserve/dispatch、artifact evidence 写入和 certification receipt 登记边界再次验证。漂移会 fail closed；已 dispatch 请求的 ledger、状态和 usage 不被覆盖，也不会自动重发；漂移时不生成新的认证收据。实验 identity JSON、digest 与 run manifest 有不可变触发器和读取完整性校验。
- **身份 v3 固定源码清单（20 个规范化路径）：** `evoagent/core/budgets.py`、`config.py`、`contracts.py`、`engine.py`、`engine_contracts.py`、`hashing.py`；`evoagent/evaluation/coding_benchmark.py`、`coding_tasks.py`、`execution.py`、`offline_replay.py`、`receipts.py`、`scorer_identity.py`、`scoring.py`、`splits.py`；`evoagent/runtime/provider.py`、`sandbox.py`；`evoagent/storage/candidate_git.py`、`model_artifacts.py`、`sqlite_store.py`；`evoagent/worker.py`。路径版本表由 manifest contract 固定，构建时读取当前工作树字节（包括未提交内容），不依赖 Git HEAD。它是源码和冻结评测配置 provenance，不证明完整宿主 OS、Python 解释器/依赖或 Docker Engine 环境。
- **历史兼容：** 旧 `model-generated-train-once-v1` 实验仍可只读读取原 manifest/comparison key/receipt digest，identity 字段保持 NULL 且不回填；SQLite 14→15 升级只增加 nullable 列和触发器，不改旧 digest/receipt。旧 v1 REAL 不可新建、排队或恢复。之前的 `evoagent-evaluation-identity-v2` manifest 继续按原 17 文件路径表解析并验证原配置绑定；新 v3 verifier 不会把它升级或重签，旧 identity-v2 记录无法作为当前 v3 实现继续执行/复评，因此 fail closed。新 REAL 入口由 Engine、SQLite create/enqueue 和 Worker 同时要求 `model-generated-shared-context-v2`。
- **公开上下文：** `RunManifest v4` 和 identity manifest 保存规范化的 statement、examples、logical task ID、function name/signature，并绑定 `public_context_digest` 与 identity digest；候选/system prompt 仍由单独候选工件表示。身份创建只从受信任务定义生成公开上下文，不存 Gate/Sealed cases、预期答案或评分反馈。端到端 mock 测试可从冻结证据恢复公开上下文，并确认这些隐藏内容不在证据或 proposer context 中。
- **策略 Worker 测试修正：** evaluator factory 显式传入配置中的 v2 baseline protocol。`MockCodingProvider` 不再从 `Example:` 文本猜 Train/Gate；测试按 SQLite `provider_requests.role` 统计调用。`queue-real` 测试夹具通过 mock Docker smoke 提供测试 image digest（策略 YAML 本身在队列前尚未 pin digest），不会要求本机 Docker，也不把其结果冒充真实容器验证。
- **身份/协议故障注入：** 覆盖 freeze A → Worker 前变 B、interrupted Job 恢复时变 B（不重复请求）、Provider 已成功后工件/attempt/receipt 边界变 B（保留请求和 token、阻止新评分/认证）、实验 identity digest 被篡改后读取报完整性错误、v1 历史行读取且 schema 升级不改历史 hash、旧 identity-v2 结构仍可读但不用于当前 v3 执行。源码隔离篡改测试逐一覆盖 scorer_identity、receipts、hashing、sqlite_store、model_artifacts、offline_replay，以及 budgets、engine_contracts 和 splits；每个变更都改变身份并使验证拒绝。
- **定向测试实跑：**
  - `pytest -q -rs --tb=short tests/test_scorer_identity.py <五个 identity drift 故障注入用例> <v1/v2 兼容用例> tests/test_m6_strategy_comparison.py`：**19 passed、0 failed、0 skipped、1 warning，120.26s**。warning 是 Starlette/AnyIO `BlockingPortal` 弃用。
  - `pytest -q -rs --tb=short tests/test_m6_strategy_comparison.py tests/test_worker.py`：修正夹具后 **19 passed、0 failed、0 skipped，158.76s**。修正前首轮 **7 failed、12 passed**：3 个策略用例对 YAML 中待由 mock Docker pin 的 image digest 作了错误前置断言，另 4 个 Worker migration 用例仍期待 schema 14；均已修正并重跑该命令。
  - `pytest -q -rs --tb=short tests/test_m6_real_evaluation.py -k 'not worker_persists_tool_call_results_and_api_never_exposes_secret_or_gate_data'`：**51 passed、4 skipped、1 deselected、1 warning，95.11s**。skip 为 1 个 Windows symlink 权限限制、3 个 Docker 集成用例因 Codex 沙箱不能连接 Docker Engine/确认本地 image；deselected 的 HTTP TestClient 用例有先前 60 秒有界 timeout 记录，本轮不计作通过，也没有再次等待。
  - `pytest -q -rs --tb=short tests/test_scorer_identity.py tests/test_engine.py tests/test_m2_guardrails.py tests/test_hashing.py`：实跑 **47 passed、2 skipped、1 failed，395.04s**；唯一失败是 `test_migrations_preserve_and_protect_receipts` 的旧 schema 14 断言。将它同步到 schema 15 后，`pytest -q -rs --tb=short tests/test_engine.py::EvolutionEngineTests::test_migrations_preserve_and_protect_receipts` 对七种历史版本复跑 **1 passed，129.99s**；没有重跑该整组，因此整组仍按原始结果记录。
- **环境/回归边界：** `docker info --format '{{.ServerVersion}}'` 从 Codex 执行环境返回 `permission denied ... dockerDesktopLinuxEngine`；这是执行沙箱对 Docker named pipe 的权限限制，不构成 Docker Server 故障证据。M6 实际容器创建/删除、timeout cleanup、固定镜像离线 replay 本轮均未验证。M2 两个 skip 是 symlink `WinError 1314` 和 junction Access denied。既有 HTTP/socketpair 测试上次 60 秒超时；本轮仅将该用例 deselect，未把 timeout 计为 passed。全量 pytest 未运行；定向测试之间有重叠，不汇总成一个综合 pass 数。
- **静态检查最终结果：** 环境隔离后 `ruff check .` PASS；`mypy evoagent` PASS（41 source files）；`python -m compileall -q evoagent tests` PASS；`git -c core.fsmonitor=false diff --check` PASS（exit 0，只有既有 LF→CRLF 提示）。首次 Ruff/mypy 曾发现 import 排序及 4 处类型问题，修复后以上为最终结果。
- **剩余问题与交接：** 没有已知的 P0/P1 代码失败，但需独立审阅身份 v3 路径表、schema 14→15 additive migration、请求 dispatch 与工作树改动之间的极小 TOCTOU 窗口，以及所有跨边界校验顺序。P2：Codex 沙箱无法做真实 Docker 集成；HTTP TestClient/socketpair 用例曾有界超时；本轮没有全量 pytest。P3：Starlette/AnyIO deprecation warning。实现和 mock 证据可交独立审核；REAL smoke 仍须待独立审核、宿主 Docker 验证和授权，不代表本轮可直接运行。

### 2026-11-30 M6 不可变执行源码包修复（离线）

- **威胁模型与边界：** 本轮解决正常开发期间工作树变更、已导入模块与工作树磁盘源码版本不同、Worker 错误 `sys.path` 回退，以及源码包损坏造成的执行身份混淆。新 REAL 执行在独立解释器中从内容寻址 ZIP 加载，验证模块真实 `__file__` 来源；Worker 和 Replay 用同一 ZIP。它不防御可任意写入进程直接篡改 SQLite 与源码包，也不证明第三方依赖、Python 发行版、宿主 OS、Docker Engine 或完整运行时未变。
- **源码包与身份：** `SourceBundleStore` 从实验创建时的实际 `evoagent/**/*.py` 工作树字节构建确定性 ZIP；路径按规范化 POSIX 名称排序，manifest 记录每个源码 SHA-256/字节数，并用规范 JSON 求摘要。ZIP 在 `<db>.source-bundles/sha256/<prefix>/<digest>.zip` 下通过同目录临时文件、落盘校验及原子 no-replace 发布；文件只读属性仅作意外修改防护，每次入队、执行、恢复、认证及 Replay 前会验证 ZIP 摘要与 manifest。打包全部第一方 Python 模块，因此包括 `evaluation/fake.py`、`core/mutation.py`、Worker、策略、scorer、SQLite、receipt、artifact、sandbox 和 Replay 依赖。仓库 `evoagent/` 当前无运行时非 Python 包资源；配置文件从 run manifest/实验配置读取，不从包路径旁加载。
- **Worker 执行闭环：** 父 Worker 只读取 Job/实验冻结身份并核验包，随后启动 `python -I` 子进程。子进程先用标准库校验 ZIP，再将 ZIP 放到 `sys.path` 前端，加载 engine、策略、coding evaluator、scorer、fake、mutation、Provider、sandbox、artifact、SQLite、receipt 与 Replay 模块，并逐项检查 `evoagent` 已加载模块来源均为该 ZIP。领取、过期恢复、Provider 账本、评分、认证和 receipt 插入都发生在这个冻结子进程中。评测过程中工作树变更不会替换已加载的冻结模块；损坏/丢失包会 fail closed。已 dispatch 请求仍保留 ledger/usage，不会隐式重发。
- **恢复顺序修复：** SQLite 新增统一 REAL 执行身份预检，覆盖 enqueue、claim 和 attempt recovery。`reconcile_expired_jobs()` 现在在同一 SQLite 写事务内先找出所有将被改写的过期实验，核对 v2 shared-context 协议、identity v4、RunManifest v5、bundle 内容和当前冻结模块加载来源，然后才改 Job 状态。旧 identity v2/v3 与旧协议不会先被标成 interrupted/cancelled；历史 failed Job 不会被重新恢复。现有 schema 列足够保存 v4 identity、bundle ref/digest 和 v5 RunManifest，本轮没有新增 schema migration 或回填历史记录。
- **Replay 与历史兼容：** 新 v4 receipt 的 `audit-score` 以 SQLite `mode=ro` 读取历史 bundle ref/digest，验证后用相同的 `python -I` ZIP bootstrap 运行冻结 Replay；v4 包缺失或不匹配返回 unavailable/integrity error，不回退当前工作树 scorer。identity v2/v3 的 JSON、digest 与既有兼容处理未重签或升级；v1 记录保持只读兼容路径，不伪造 bundle 身份。Evaluation identity v4、RunManifest v5、FrozenEvaluationContract v5 将 bundle 关联到 comparison key、artifact provenance、receipt；策略 ID 仍不进入 score comparability key。
- **故障注入/回归命令：** 每个测试进程设置 `EVOAGENT_ALLOW_REAL=0`、移除 `EVOAGENT_PROVIDER_API_KEY` 并清除全部 `GIT_CONFIG_*`。模拟 Provider/沙箱只在临时源码 ZIP 中提供，实验数据库、artifact 和 candidate Git 均位于临时目录。
  - `pytest -q -rs --tb=short tests/test_source_bundle.py tests/test_m6_strategy_comparison.py tests/test_m6_real_evaluation.py tests/test_worker.py tests/test_scorer_identity.py -k 'not worker_persists_tool_call_results_and_api_never_exposes_secret_or_gate_data'`：**84 passed、4 skipped、1 deselected、0 failed、1 warning，287.49s**。覆盖 ZIP 确定性/真实子进程导入来源、工作树 A→B、认证插入交错、包损坏与 dispatch 后 ledger 保留、Replay、identity 依赖变更、旧 v2 enqueue/recovery 阻断、三策略 Worker、M6 请求预算和 Worker/identity 回归。
  - 最终代码静态检查：`ruff check evoagent tests`：**通过**；`mypy evoagent`：**42 个源文件通过**；`python -m compileall -q evoagent tests` 与 `git -c core.fsmonitor=false diff --check`：**通过**。Ruff/mypy 首轮分别发现未排序导入/超长行和 3 个类型收窄问题，均已修复；其后合并测试与最终四项检查通过。
  - 包 A/A→B、dispatch 后损坏、旧 identity v2 恢复顺序及真实 ZIP 子进程四个关键用例在最终格式/类型修正后再次定向执行：**4 passed，27.62s**。开发阶段该恢复测试夹具先后因 SQLite Job CHECK 和 FOREIGN KEY 约束失败；补齐合法过期 lease/worker 行后重新通过，未涉及生产逻辑失败。
- **未完成/超时：** M6 文件不排除已知 Windows API/socketpair 测试的整文件执行在约 4 分钟无最终摘要后被手动终止；该 invocation 不计 pass/fail。随后将 `test_worker_persists_tool_call_results_and_api_never_exposes_secret_or_gate_data` 单独设 45 秒外部超时，结果 **1 timeout，未通过**；该用例在 84 项合并命令中明确 deselect。完整 `pytest` 本轮未运行。
- **Docker 环境：** Codex 执行环境的 Docker Client 显示 29.8.0，但 `docker info` Server 查询及固定 image inspect 均因 `permission denied ... dockerDesktopLinuxEngine` 失败。这是当前执行沙箱访问限制，不能断言 Docker Server 停止；本轮没有核实 `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df` 是否仍在本机，也没有用别的镜像替代。4 个 skip 中 3 个是需要本地 Docker 的真实容器评分、timeout 清理及 mock Provider + Docker 评分/离线 Replay；另 1 个为 Windows symlink 权限。它们不算通过。
- **宿主 PowerShell 待补（当时记录，已由后续宿主验收取代）：** 当时列出的三个节点包括工作树直接调用 Engine 的评分测试；该节点后来改成缺少 Frozen Worker 上下文时必须拒绝，真实评分/Replay 改由 Frozen Worker 集成节点覆盖。最终七节点实际结果见 2026-12-01 后续记录。
- **交付判断：** 未发现新的已确认 P0/P1 缺陷；源码包/Worker/Replay 闭环及旧身份恢复顺序有临时 SQLite 和真实冻结模块加载证据，可交独立审核。P2：当前沙箱未完成 Docker 容器验证；Windows API/socketpair 用例 45 秒 timeout；完整 pytest 未运行。P3：Starlette/AnyIO `BlockingPortal` deprecation warning。新协议 REAL smoke 仍须待独立审核和宿主固定镜像验证，不因本轮 mock 结果自动获准。

### 2026-11-30 M6 Worker 进程树生命周期与 Smoke 预算核验（离线）

- **安全边界：** 所有 pytest/static 命令均设置 `EVOAGENT_ALLOW_REAL=0`、移除 `EVOAGENT_PROVIDER_API_KEY` 并清除继承的 `GIT_CONFIG_*`。Provider 使用临时 Frozen Source Bundle 中的 mock；所有 SQLite、artifact 和候选仓库均为临时目录。为了覆盖 `queue-real`/Worker 实际路径，测试在临时 SQLite 中创建了 REAL-mode 测试 job，但没有真实 Provider 请求；没有在用户/历史数据库排队或运行真实 REAL job，没有修改历史数据、提交或推送。
- **Worker 进程树：** Windows 冻结 Worker 通过 `PROC_THREAD_ATTRIBUTE_JOB_LIST` 在创建时原子加入 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` Job Object，并在主线程恢复前完成关联；显式句柄列表不把 Job Object 句柄传给子进程。启动/关联失败不恢复子线程；正常退出、取消和超时都终止并等待 Job 中进程退出。Windows 等待使用不超过 100 ms 的轮询，使 Python 能处理中断信号。Linux 仍使用独立 session/process group、父进程死亡信号和组终止路径；本轮在 Windows 主机执行，Linux 路径没有真实 OS 集成运行。该保障管理本地进程，不等于撤销已经 dispatch 的供应商请求，也不自动终止 Docker daemon 持有的容器。
- **真实 Windows 进程故障注入：** `pytest -s -q -rs --tb=short tests/test_process_supervision.py tests/test_source_bundle.py` 最终 **24 passed、0 failed、0 skipped，60.00 秒**。正常完成、超时、真实 Ctrl+C、父进程硬终止、Job 初始化/关联失败注入、Frozen ZIP 实际导入来源、恢复与预算路径均有覆盖。初始化/关联失败用 mock OS API 注入，验证失败时不恢复/执行子线程；Worker 入口关联错误测试确认 Job 仍 queued、attempt=0、Provider requests=0；没有人为制造真实 Windows Job Object API 故障。真实 Ctrl+C 子进程及孙进程 PID `3492, 39792` 已验证退出；独立硬停监督器 PID `16680` 以 return code `1` 退出。外层 Worker PID `20064` 被硬停后，冻结 Worker PID `2840` 和其孙进程 `28144` 均退出；尚未 dispatch 的场景外层 PID `43332` / 冻结 Worker PID `48032` 退出且 Provider requests=0。dispatch 后未收到响应时，外层 PID `20064` return code `1`，冻结 Worker `2840` 与孙进程 `28144` 退出；账本先记录 `requests=1, status=reserved, dispatched=true`，恢复后为 `outcome_unknown=true`、仍只有 1 request、`retry_requests=0`，Job failed，不伪造供应商结果。PID 来自本次 Windows 实际独立进程测试，不是 mock PID。
- **结算用量恢复：** 外层 Worker PID `25060` return code `1` 后，冻结 Worker PID `4376` 已退出。Provider ledger 中已结算的 1 次请求仍为 `succeeded`，保留 `120 input / 80 output` tokens；Worker 恢复后请求总数仍为 1，未重复发送。真实请求可能仍在供应商侧处理或计费；本地停止不构成供应商取消，也不证明实际费用为零。
- **Docker 生命周期边界：** `DockerSandbox` 为本次 `experiment_id/job_id` 标签化容器，恢复前只按这两个精确标签清理并复核；Docker 不可用、清理失败或仍有容器时恢复 fail closed。外层进程树的退出本身不能杀死 Docker daemon 已接收的容器；容器可能留到下一次安全恢复流程核验清理。Codex 当前执行环境对 `npipe:////./pipe/dockerDesktopLinuxEngine` 返回 `permission denied`，因此本轮不能确认 Server 版本、固定镜像是否本机存在，也不能只读盘点遗留容器；这是执行沙箱权限结果，不是 Docker Server 故障或镜像缺失的证据。
- **Smoke 配置：** 原 `configs/m6-date-parse.yaml` 已是 Hill Climb、`model-generated-shared-context-v2`、3 attempts、2 provider requests、8192 budgeted tokens，但没有冻结 Docker image digest，故不满足全部冻结要求。新增且保留独立的 `configs/m6-date-parse-hc-smoke.yaml`，固定镜像 `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`，其余为同协议、3 attempts、2 requests、8192 budgeted tokens；临时 SQLite + Frozen Worker/mock Provider 测试实际记录 3 attempts、2 requests。identity v4 / RunManifest v5 在临时实验创建测试中核验。三策略完整配置未被覆盖，仍各自保持 5 attempts、4 requests、10240 budgeted tokens，理论总上限 12 requests。`max_tokens` 是本地预算记账及预留规则，不是供应商严格 token 或费用上限。
- **ZIP 与 sandbox 测试：** 同一 Source Bundle 定向组验证大小写折叠冲突路径、symlink/FIFO 非普通成员均被拒绝。`pytest -q -rs --tb=short tests/test_m2_sandbox.py`：**15 passed**，包括精确 job 标签清理、timeout cleanup、Docker 清理失败关闭及网络/非 root/只读文件系统/资源限制命令断言；这些是 mock/subprocess 断言，不代替实际 Docker daemon 验证。
- **M6 Worker/预算回归：** `pytest -q -rs --tb=short tests/test_m6_real_evaluation.py -k 'not worker_persists_tool_call_results_and_api_never_exposes_secret_or_gate_data'`：**51 passed、4 skipped、1 deselected、1 warning，97.32 秒**。3 个 Docker 容器集成用例因当前环境无法访问 Docker Engine/image 而未执行，1 个 skip 是 Windows symlink 创建权限；已知 API TestClient/socketpair 用例本轮按既有有界 timeout 风险排除，不计通过。`pytest -q -rs --tb=short tests/test_m6_strategy_comparison.py tests/test_worker.py`：**20 passed、0 failed、0 skipped，182.19 秒**，覆盖 HC/PPC/regularization 配置及 Worker 路径、attempt/provider budget、三策略单 seed 共 12 请求。该组测试校正了过时断言：有实际 Provider usage 时按已知 input/output 记账，缺失字段才使用 request reserve/output limit；预留容量和已用 token 分开核对。开发中首轮曾有 3 个断言失败，最终完整组合重跑通过。
- **测试迭代记录：** 首轮 Source Bundle 组合中活 Worker 用例在 source-tree pytest 进程触发冻结身份预检，未到达 PID 断言；测试现只在该 PID 隔离用例中旁路身份 verifier，仍真实检查活进程阻断，冻结来源由独立集成用例验证。新增真实 Ctrl+C 用例首次暴露 Windows 无限期 Win32 wait 无法及时交付 Python 中断；改为短间隔轮询后最终组合全过。三策略第一轮预算断言把所有 Provider 调用都按完整预留额记账，mock Provider 有已知 120/80 用量时因此失败；按已知用量与缺失字段预留额分别计算后整组通过。随后一个任务结果断言发现 baseline 重用项 token 字段为空、生成项为 120/80 的合法混合形态，已修正为分别允许两种记录；账本用量单独核算。上述首轮失败均保留为诊断事实，没有把单项重跑拼成整体通过。
- **静态检查：** 最终 `ruff check evoagent tests` 通过；`mypy evoagent` 通过（43 个源文件）；`python -m compileall -q evoagent tests` 通过；`git -c core.fsmonitor=false diff --check` exit 0（仅既有 LF→CRLF 提示）。测试使用 Python 3.14.6 / pytest 8.4.2；仓库要求 Python >=3.12。
- **宿主 Docker 补验命令（当时计划，已由下方最终七节点命令取代）：** 此处之前列出的 `test_simulated_provider_result_is_scored_and_persisted_by_real_container` 曾直接调用 Engine；该节点已从当前测试文件移除。不要照旧命令执行，使用下方七节点最终命令。原来的 sandbox 访问拒绝、固定镜像待验证和容器清单待检查均保留为历史执行环境事实。
- **交付判断与剩余风险：** 本地 Windows Job Object 生命周期、真实 Frozen Worker 子进程/孙进程退出、dispatch/usage ledger 与不重发、Smoke 两请求上限、ZIP 负面验证已通过。仍未完成实际 Docker daemon cleanup/offline replay、Server/镜像和遗留容器核验；宿主补跑前不宣称 Docker cleanup 或固定镜像通过。Windows API/socketpair timeout 风险仍独立未解；本轮没有运行全量 pytest。没有发现新的 P0/P1；P2 为 Docker 宿主验证及 API 测试 timeout 边界；P3 为 M6 REAL 多策略对照尚未执行。新 Smoke 配置仅已离线核验，不构成 REAL 实验授权或许可。

### 2026-12-01 M6 Frozen Worker 真实 Docker 集成补验测试

- **本轮范围：** 只新增/收紧测试与本状态记录，没有改生产实现。新测试用 `configs/m6-date-parse-hc-smoke.yaml` 和固定镜像 `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`。原三项 Docker 用例现在也要求同一个固定 digest，不再接受从本机动态发现的其他镜像。临时 SQLite、artifact、Source Bundle、Candidate Git 根和容器标签均按测试独立生成；没有读取或写入历史实验数据。
- **新增节点：** `tests/test_m6_frozen_docker_integration.py` 包含三个真实 Docker 节点：`test_frozen_worker_real_docker_scoring_and_offline_replay`、`test_hard_stop_during_real_docker_evaluation_records_container_state`、`test_frozen_recovery_cleans_exact_job_containers_before_unknown_request_stops`，以及一个可离线运行的 `test_test_bundle_injects_provider_without_replacing_docker_or_replay`。测试 bundle 仅替换 Provider factory；冻结 ZIP 中的 `sandbox.py`、`worker.py`、`offline_replay.py` 与项目源码字节一致。Worker 仍经真实 `PersistentWorker` 启动 Frozen ZIP 子进程，Replay 仍从 receipt 绑定的 Frozen ZIP 启动；Provider double 只记录调用序号/PID，不写 prompt 或生成源码。所有进程、Docker CLI 和容器操作均有超时；清理只使用本测试观察/创建并记录的容器 ID，不运行全局 prune。
- **预期宿主证据：** 第一个节点检查 Frozen Worker 的 3 次 completed attempt、3 张绑定相同 bundle identity 的收据、最多 2 次 mock Provider 请求；实际 Offline Replay 逐张复评三张收据并要求 `consistent`，复评前后比较 SQLite、artifact tree 与 bundle ZIP SHA-256，且调用数不增加；同时核对测试前后 `evoagent-task-*` / `evoagent-smoke-*` 容器清单没有新增项。第二个节点等到带精确实验/job 标签的真实 `evoagent-task-*` 评分容器处于 running 后硬停外层进程，记录容器 ID/状态/两个标签、确认冻结 Worker 退出、用量仍为 434/185 tokens、没有 receipt 或额外 Provider 请求；daemon 若自然移除 `--rm` 容器会明确记录。第三个节点在临时 REAL 测试 job 上制造已 dispatch、响应未知的 mock 请求，并创建精确标签的真实长运行容器和另一个 scope 的对照容器；恢复 Worker 必须实际删除目标容器、保留对照容器，随后将请求留在 `outcome_unknown`、Job 失败、保留 1 个 FAILED TRAIN attempt、无 receipt、Provider 调用仍为 1。
- **Docker 失败关闭覆盖：** `tests/test_m2_sandbox.py` 的精确标签删除、daemon 断连、删除拒绝用例，加上本轮新增的 `test_recovery_fails_closed_when_container_remains_after_force_remove`，均通过 mock 验证恢复遇到 Docker 不可用、删除未确认或复查后容器仍存在时 fail closed。它们不是 Docker daemon 集成证据。
- **本轮实际结果：** `pytest --collect-only` 收集 7 个节点。包含新增文件和原三项 Docker 节点的目标运行结果为 **1 passed、6 skipped、0 failed、1 warning**；唯一通过是 Provider-only bundle fixture 检查，6 个真实 Docker 节点均因当前执行环境不可用而跳过，未运行真实容器/真实 Docker Replay。另运行 fixture + 4 个 Docker 清理/失败关闭用例为 **5 passed、0 failed、0 skipped**。`ruff check tests/test_m6_frozen_docker_integration.py tests/test_m6_real_evaluation.py tests/test_m2_sandbox.py` 通过；三文件 `py_compile` 通过；`git diff --check` 通过（仓库既有 LF→CRLF 提示）。测试运行设置 `EVOAGENT_ALLOW_REAL=0`，删除 Provider Key 和继承的 `GIT_CONFIG_*`；没有发送真实 Provider 请求。
- **执行环境证据与限制：** 从 Codex 执行环境查询 Docker Server、固定镜像和测试容器列表的三条命令均返回 `permission denied while trying to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine`。这是沙箱访问 named pipe 的权限限制，不能证明 Docker Server 已停止、镜像缺失或存在残留容器。pytest skip 文案来自 sandbox 的统一不可用异常；具体宿主权限证据以这三条直接 Docker 查询为准。本轮没有取得真实 Docker cleanup、Frozen Worker 评分、offline replay 或遗留容器清单证据。
- **Windows 宿主 PowerShell 补验命令：** 在具备 Docker Desktop named-pipe 权限的宿主运行。脚本先检查 Engine 和固定 image ID；不匹配即停止，不拉取或替换镜像。执行前后打印 EvoAgent 标签容器清单并显示差异，不自动删除清单中的既有容器。测试中的 Provider factory 是 mock，测试不运行 `queue-real`：

```powershell
$ErrorActionPreference = 'Stop'
if (Test-Path variable:PSNativeCommandUseErrorActionPreference) {
    $PSNativeCommandUseErrorActionPreference = $false
}
Set-Location -LiteralPath 'D:\code\EvoAgent'
$env:EVOAGENT_ALLOW_REAL = '0'
Remove-Item Env:EVOAGENT_PROVIDER_API_KEY -ErrorAction SilentlyContinue
Get-ChildItem Env: | Where-Object { $_.Name -like 'GIT_CONFIG_*' } | ForEach-Object {
    Remove-Item "Env:$($_.Name)" -ErrorAction SilentlyContinue
}

docker info
if ($LASTEXITCODE -ne 0) { throw 'Docker Engine is not reachable; stop without running tests.' }
$expectedImage = 'sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df'
$actualImage = (& docker image inspect --format '{{.Id}}' python:3.12-slim-bookworm).Trim()
if ($LASTEXITCODE -ne 0 -or $actualImage -ne $expectedImage) {
    throw "Pinned image mismatch or unavailable. Expected $expectedImage; got $actualImage."
}

$containerFormat = '{{.ID}} {{.Names}} {{.State}} {{.Image}} {{.Label "evoagent.experiment_id"}} {{.Label "evoagent.job_id"}}'
$before = @(docker ps -a --format $containerFormat)
if ($LASTEXITCODE -ne 0) { throw 'Could not read the pre-test container inventory.' }
'Containers before tests:'
$before

$nodes = @(
    'tests/test_m6_real_evaluation.py::DockerCodingTaskRunnerTests::test_real_local_container_executes_only_when_engine_is_available',
    'tests/test_m6_real_evaluation.py::DockerCodingTaskRunnerTests::test_real_timed_out_task_forces_container_cleanup',
    'tests/test_m6_real_evaluation.py::DockerCodingTaskRunnerTests::test_direct_real_engine_run_requires_frozen_worker_context',
    'tests/test_m6_frozen_docker_integration.py::FrozenDockerIntegrationTests::test_test_bundle_injects_provider_without_replacing_docker_or_replay',
    'tests/test_m6_frozen_docker_integration.py::FrozenDockerIntegrationTests::test_frozen_worker_real_docker_scoring_and_offline_replay',
    'tests/test_m6_frozen_docker_integration.py::FrozenDockerIntegrationTests::test_hard_stop_during_real_docker_evaluation_records_container_state',
    'tests/test_m6_frozen_docker_integration.py::FrozenDockerIntegrationTests::test_frozen_recovery_cleans_exact_job_containers_before_unknown_request_stops'
)
& .\.venv\Scripts\python.exe -m pytest -q -rs --tb=short @nodes
$pytestExit = $LASTEXITCODE

$after = @(docker ps -a --format $containerFormat)
if ($LASTEXITCODE -ne 0) { throw 'Could not read the post-test container inventory.' }
'Containers after tests:'
$after
'Container inventory changes:'
Compare-Object -ReferenceObject $before -DifferenceObject $after
if ($pytestExit -ne 0) { throw "Docker integration pytest failed with exit code $pytestExit." }
```

- **阶段状态（本次宿主补验之前）：** 当时未发现可复现的生产代码缺陷，但真实 Docker 验收尚未完成；后续宿主补验结果见紧接的复核记录。P2 仍包括此前 Codex 沙箱 named-pipe 权限限制和独立的 Windows API/socketpair timeout 记录。

### 2026-12-01 M6 宿主 Docker 三项失败复核与定向修复

- **问题 1 — 旧评分测试绕过 Frozen Worker：** 原 `test_simulated_provider_result_is_scored_and_persisted_by_real_container` 在工作树中直接调用 `EvolutionEngine.run()`，不具备 Identity v4 所需的 Frozen Source Bundle 活动上下文。该旧测试已替换为 `test_direct_real_engine_run_requires_frozen_worker_context`，断言低层直接运行在创建 attempt、dispatch Provider 或写 receipt 前失败；真实评分和 Replay 由 `test_frozen_worker_real_docker_scoring_and_offline_replay` 通过 `PersistentWorker → Frozen ZIP 子进程 → 固定 Docker 镜像` 覆盖。未伪造冻结上下文，也未修改生产实现。
- **问题 2 — 恢复时 attempt 数量断言错误：** `EvolutionEngine._execute_attempt` 会先持久化 RUNNING attempt，再调用 evaluator/Provider。恢复测试在 Provider 已 dispatch、响应仍被 mock hold 时杀进程，因此数据库确实应有一个 attempt；`recover_running_attempts` 将它置为 FAILED，并将已 dispatch 的 request 标为 `outcome_unknown`。原先“0 attempt”断言已改为核验恰好 1 个 FAILED TRAIN attempt、诊断为 `provider_request_status=outcome_unknown`、Provider 请求数仍为 1、无认证收据。它是恢复账本的正确事实，不是额外重试。
- **问题 3 — WinError 1455 与异常清理：** 硬停止测试此前每 50ms 执行一次 `docker ps`，并对每个候选容器额外启动 `docker inspect`；最长轮询会创建大量短命 Docker CLI 进程。现在每 500ms 用一次按 running 状态和 experiment/job 标签过滤的 `docker ps` 直接读取容器名、状态和标签，避免逐容器 inspect。finally 清理会分别停止已知外层/冻结 Worker PID，继续尝试移除已记录 ID，即使容器枚举失败也不会跳过已知资源；按本测试的容器 ID 精确删除并复查，不运行 prune。清理异常作为 note 附在原始测试异常上，不覆盖 WinError 1455 等主因。新增离线用例验证单次 CLI 轮询与 1455 清理异常不遮蔽主异常。此前的 WinError 1455 没有进程/资源采样日志，不能证明轮询是唯一根因；本次减轻了轮询进程压力后，已调整虚拟内存的宿主上完整目标测试未再复现。
- **attempt 根因回归：** `RealModeSafetyTests.test_worker_recovery_blocks_a_dispatched_request_with_unknown_outcome` 现也明确检查一条 FAILED TRAIN attempt 及 `outcome_unknown` 诊断。attempt 在 Provider 调用前建立、在恢复时失败关闭的路径得到 mock 回归验证。
- **宿主 Docker 结果：** 在 Windows PowerShell 进程中通过授权的 Docker named-pipe 访问执行。Docker Server `29.8.0`；固定镜像 `python:3.12-slim-bookworm` 的 image ID 为 `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`。最终选定的七个节点实际运行 **7 passed、0 failed、0 skipped、1 warning，69.29 秒**：固定镜像本地评分、超时容器清理、直接 Engine 路径拒绝、Frozen bundle fixture、Frozen Worker 实际 Docker 评分与冻结包 Offline Replay、外层硬停止、按精确 experiment/job 标签恢复清理。硬停止与恢复节点检查了真实容器状态、Provider ledger、不重发及认证数量；Replay 检查 `consistent` 且不改变数据库/工件或 mock 调用数。Provider 均为测试 mock，REAL 环境开关为 0，Provider Key 已移除。
- **恢复与轮询辅助测试：** `test_worker_recovery_blocks_a_dispatched_request_with_unknown_outcome`、`test_running_container_poll_uses_one_filtered_cli_call`、`test_docker_cli_cleanup_error_does_not_mask_primary_failure`：**3 passed、0 failed、0 skipped、1 warning**。状态提示中的 attempt 现按 1 个 FAILED TRAIN 解释。
- **最终清单与静态检查：** 测试后 `docker ps -a --filter name=evoagent` 无输出；没有残留 EvoAgent 命名容器。目标 Ruff、目标文件 `compileall`、`mypy evoagent`（43 个源文件）和 `git -c core.fsmonitor=false diff --check` 均通过；diff check 仅有既有 LF→CRLF 提示。当前未运行全量 pytest 或完整 M6 测试套件。
- **七节点宿主复跑命令：** 这七个节点由下面的显式 node ID 固定。REAL 关闭、Provider Key 与 `GIT_CONFIG_*` 清除；镜像不匹配即停止，不拉取或替换镜像。容器清单只读展示，脚本不删除清单中的任何既有容器：

```powershell
$ErrorActionPreference = 'Stop'
$env:EVOAGENT_ALLOW_REAL = '0'
Remove-Item Env:EVOAGENT_PROVIDER_API_KEY -ErrorAction SilentlyContinue
Get-ChildItem Env: | Where-Object { $_.Name -like 'GIT_CONFIG_*' } | ForEach-Object {
    Remove-Item "Env:$($_.Name)" -ErrorAction SilentlyContinue
}
Set-Location -LiteralPath 'D:\code\EvoAgent'

docker info --format '{{.ServerVersion}}'
if ($LASTEXITCODE -ne 0) { throw 'Docker Engine unavailable.' }
$expected = 'sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df'
$actual = (& docker image inspect --format '{{.Id}}' python:3.12-slim-bookworm).Trim()
if ($LASTEXITCODE -ne 0 -or $actual -ne $expected) {
    throw "Fixed image mismatch: expected $expected; got $actual."
}

$format = '{{.ID}} {{.Names}} {{.State}} {{.Image}} {{.Label "evoagent.experiment_id"}} {{.Label "evoagent.job_id"}}'
$before = @(docker ps -a --filter name=evoagent --format $format)
if ($LASTEXITCODE -ne 0) { throw 'Could not read pre-test container list.' }
$nodes = @(
    'tests/test_m6_real_evaluation.py::DockerCodingTaskRunnerTests::test_real_local_container_executes_only_when_engine_is_available',
    'tests/test_m6_real_evaluation.py::DockerCodingTaskRunnerTests::test_real_timed_out_task_forces_container_cleanup',
    'tests/test_m6_real_evaluation.py::DockerCodingTaskRunnerTests::test_direct_real_engine_run_requires_frozen_worker_context',
    'tests/test_m6_frozen_docker_integration.py::FrozenDockerIntegrationTests::test_test_bundle_injects_provider_without_replacing_docker_or_replay',
    'tests/test_m6_frozen_docker_integration.py::FrozenDockerIntegrationTests::test_frozen_worker_real_docker_scoring_and_offline_replay',
    'tests/test_m6_frozen_docker_integration.py::FrozenDockerIntegrationTests::test_hard_stop_during_real_docker_evaluation_records_container_state',
    'tests/test_m6_frozen_docker_integration.py::FrozenDockerIntegrationTests::test_frozen_recovery_cleans_exact_job_containers_before_unknown_request_stops'
)
& .\.venv\Scripts\python.exe -m pytest -q -rs --tb=short @nodes
$pytestExit = $LASTEXITCODE
$after = @(docker ps -a --filter name=evoagent --format $format)
if ($LASTEXITCODE -ne 0) { throw 'Could not read post-test container list.' }
'Container inventory changes:'
Compare-Object -ReferenceObject $before -DifferenceObject $after
if ($pytestExit -ne 0) { throw "Docker integration tests failed with exit code $pytestExit." }
```

- **状态：** 本轮三个宿主测试问题已定向修复并在真实固定 Docker 环境通过。此次没有新建 REAL job、没有调用 DeepSeek、没有改历史数据库/工件，也没有提交或推送。原 Windows API/socketpair timeout 风险与 M6 PPC / Regularization REAL 对照仍是独立事项。

### 2026-12-04 M6 v2 Hill Climb REAL Smoke 正式验收归档与三策略准备

- **范围与来源：** 本轮只读检查 `AGENTS.md`、`PLAN.md`、`TECHNICAL_DESIGN.md`、`QA_CHECKLIST.md`、`docs/STATUS.md`、`README.md`、`PRD.md`、M6 配置与有关实现；只修改本状态文件和 README 阶段描述。独立审核结论及宿主 Docker Replay 的运行输出来自用户接续记录；本轮另以只读 SQLite、日志、文件哈希和代码检查交叉核验。没有重放、调用 Provider、排队 REAL Job、启动 Worker 或改动历史证据。
- **正式 PASS 范围：** 2026-12-02 v2 HC 单策略 REAL smoke，2026-12-04 宿主 Docker Offline Replay 3/3 consistent 后，由原 Conditional PASS 升为 **PASS**；这不是 M6 整体通过。数据库 `.evoagent/m6-hc-v2-smoke-20261202-164815-287be6da/run.sqlite3`，Experiment `experiment-3ac37536bcef45f1a14d4fef6a9ee1b8`、Job `job-ab0e73f8e7d542ae979f5725a97b7d18` 均 completed。配置 `configs/m6-date-parse-hc-smoke.yaml` SHA-256 `12D0D4FE27C7DCA911CE477E263887A9981D87ABF4940D1F5B61003FEC614774`；数据库 SHA-256 `5113175EB9DD3BA1AFC29BF561D8B808F5561111035BC785AA750504A12CF671`，本轮实测匹配接续记录。
- **真实用量与结果：** `openai-compatible / deepseek-flash`，baseline protocol `model-generated-shared-context-v2`。SQLite 只读查询显示 2 次真实 Provider 请求均 succeeded（baseline Train 434/185 input/output tokens，Candidate Gate 466/184）；input 900、output 369、total 1269。两请求各保留 1220、1357 tokens；接续记录的总 token reserve 3601 包含未发生 Provider 请求的 baseline Gate 本地预算保留，预算上限 8192。3 次 completed attempts、3 张 certified receipts；Baseline Train/Gate、Candidate Gate 均 1.0。Baseline Train/Gate 指向同一模型工件 SHA-256 `8574f462...`，Candidate 指向独立工件 `30f57f76...`；本轮逐个校验磁盘工件 SHA-256。Candidate 因 1.000 未严格超过 parent 1.000 被 rejected，frontier 仍为 baseline。本次无策略性能提升；date-parse baseline 满分存在 ceiling effect。`cost_usd` 未提供可靠价格，保持 null/N/A。
- **冻结身份与证据：** Evaluation Identity v4 digest `sha256:ca8fbb3418487af3ef772b3f14639dbfb620dcca2a019c108936955a3720e436`；RunManifest v5 hash `sha256:8f66a69aa8211f79b9147dd53b3f4fc9631c50af2609ec4f7b16539b9d85a4e3`；FrozenEvaluationContract v5 的 Gate comparison key `sha256:543e7f00a8a743f4d87fefccacc85378003c4a673fadeed3ef181ff474e1fcc2`。本轮从存储 JSON 重算 manifest/key，并核对 identity digest。Frozen Source Bundle `sha256:8844f5d43de8d02b7b94a43820efa4375843f84035e7ccd13b94c45e8fee7fb9` 的 ZIP SHA-256 匹配，ZIP 测试通过，身份列出 43 个源码成员。三张 v4 receipt digest `sha256:d26fda8fb27d48ae723929e50aa3e6ecaf62f11a7edac09cd14d970ba2687047`、`sha256:67e55f0890df93cb36788bc04e0d5010cf2121a80c1ff8d12c42a2a8ae26db8e`、`sha256:8eff24d56086ea4b82004dea7d83f1b6461f4bbf5714b1960e1646c859b50c1e` 均从 SQLite 内容重算匹配。`PRAGMA integrity_check=ok`，`foreign_key_check` 无违规。独立审核另报告 43 个源码成员逐文件、Candidate Git commit/tree/blob/parent 和 provenance 均核验通过，未发现 P0/P1；这些独立审核步骤并非本轮重跑。
- **宿主 Replay：** 用户提供的真实 Windows PowerShell 输出记录 Docker Server `29.8.0`、固定 image ID `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`；三张 receipt 均 `status=consistent`、original/replayed score 1.0、`scores_and_task_outcomes_match`。本轮只读日志 `audit-score-v2-bb7e825fc76642ff9ca97601b5504a1e.log` 逐张核对。宿主总结为 Provider requests 2→2、attempts 3→3、receipts 3→3、数据库和 43 个证据文件未改变、新增残留容器 0、既有容器移除 0、REAL 保持关闭。当前数据库哈希与接续记录一致；本轮未独立复核宿主容器清单或 43 个证据文件的前后快照。独立审核 P2 是此前 Codex 无 Docker 访问的验收条件，已由宿主 Replay 补足；P3 是 `worker.log` 未涵盖宿主监控脚本的完整收尾过程，证据范围仍须保留说明。
- **正式三配置只读检查：** `m6-date-parse-hill-climb.yaml` 为 `hill_climb` / `max_candidate_variants=3`；`m6-date-parse-ppc.yaml` 为 `ppc` / `probe_count=2` / regularization disabled；`m6-date-parse-ppc-regularization.yaml` 为 `ppc` / `probe_count=2` / regularization enabled，后两者的 max_changed_files=10、max_changed_lines=500 相同。三者同为 REAL、v2 protocol、同一 DeepSeek profile/endpoint、temperature 0、top_p 1、max_output_tokens 512、timeout 15 秒；同一 date-parse-v1 Train/Gate task digest、evaluator/metric、公开上下文来源、evaluation_seed=101、run_seed=20261120、generation=1、proposer_profile=`deterministic-proposer-v1`、可变路径 `target/prompts/agent.md`。各为 max_provider_requests=4、max_attempts=5、max_tokens=10240、max_wall_seconds=120、unknown_token_policy=reserve、unknown_token_reserve=1024；总配置上限为 12 请求、15 attempts、30720 本地预算 tokens。Smoke 则是 2 请求、3 attempts、8192 tokens，不能当作正式 HC 对照。
- **准入阻断与公平性：** 三份正式 YAML 的 `container_image_digest` 均为空，而 Smoke 配置已固定上述 digest；`EvolutionEngine.create_experiment` 对 REAL 缺 digest 明确拒绝，Worker 也要求 digest。因此原样配置**未具备 REAL 实验准入条件**。应经单独授权后，在正式实验前为三份配置固定相同且实际本地可用的 image ID，分别使用全新独立 SQLite 与 candidate Git 根目录，单 Worker、严格串行；冻结创建后核对 identity/source bundle 和三个 Gate comparison key 一致。该 key 仅哈希 FrozenEvaluationContract（包含评测模型、镜像、任务、identity/source bundle），排除策略/预算/候选/run ID；RunManifest hash 则含策略、预算、run seed，预期各不相同。当前未创建正式实验，不能宣称其实际 key 已一致。按持久化 Provider ledger、attempts、Train/Gate 分桶 tokens/reserve、PPC probe/lesson 记录报告不同训练暴露与反馈；同额上限不等于实际相同的调用数或因果公平。预算预检和已 dispatch 请求的恢复保护在代码中可见，但意外失败可能提前耗尽 attempts/时间；正式运行仍需逐实验核账，避免自动重试或重排未知结果。不要把三个配置描述为三个原创算法；第三个是 PPC regularization 消融。
- **剩余 M6 验收：** 正式 HC/PPC/PPC+regularization REAL 对照尚未执行；需在新数据库验证实际 comparison key、预算、训练暴露、失败/重试账本及逐任务证据，必要时采用重复 seed/任务以评估波动。date-parse 多次 baseline 满分，只适合验证真实策略与可信评分链路；不能单凭它证明策略优劣或提升。全量 pytest 与 Windows API TestClient 隐私测试仍待最终 M6 验收；本轮按授权未运行。README 已修正 M6 阶段描述；未改生产代码、配置、历史数据库或证据，未提交/推送/合并。

### 2026-12-04 M6 正式三策略配置冻结与 REAL 准入准备

- **本轮边界：** 只给三份正式 YAML 的 `evaluation.runtime.container_image_digest` 增加与已通过 Smoke 相同的 `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`，并更新本状态记录。未改生产代码、任务、seed、模型/采样、协议、策略阈值或预算；`EVOAGENT_ALLOW_REAL=0`、移除 Provider Key，未 queue、启动 Worker、执行 REAL/历史 Smoke、改历史数据库或提交。
- **实际配置解析/静态核验：** 使用 `.\.venv\Scripts\python.exe` 调用 `load_config`（`yaml.safe_load` + `ExperimentDefinition.model_validate`）、内存 `build_source_bundle`、`build_evaluation_identity`、`build_run_manifest`、`score_comparability_key`。三份解析通过；源码包摘要 `sha256:8844f5d43de8d02b7b94a43820efa4375843f84035e7ccd13b94c45e8fee7fb9`，43 个成员。三组内存计算的 Evaluation Identity v4 digest 同为 `sha256:ca8fbb3418487af3ef772b3f14639dbfb620dcca2a019c108936955a3720e436`，Gate comparison key 同为 `sha256:543e7f00a8a743f4d87fefccacc85378003c4a673fadeed3ef181ff474e1fcc2`；正式 queue 后仍必须核对实际存储字段，不能把静态计算冒充已创建实验。RunManifest v5 hash 分别为 HC `sha256:a1b49cfe61b3b73d053a6bbb77be46f5aa58d506abfd19021f998302a98e6ea5`、PPC `sha256:7284a8e0ca16352289006ad21be97c55b7274bd06991f03d16123a2b857a0faa`、PPC+reg `sha256:2eb1ced874f46975a166ef5ca4df68653878d64db7f8f5b1a53141fae82e1288`，按策略设置不同而应不同。
- **配置 SHA-256：** HC `024F4C68A3FD9B051123209356F94E6A33F780FE4E917B7289E81C48386BD971`；PPC `D984D1D4FBA0FCC7D40607A0D3F915265E8B2FCD098384E36A5C228AAE708C7C`；PPC+regularization `C859A95626414B8E4FA1B6223335A7E36EC7DFC9803358EFEE42F34E89749714`。三组同为 v2 protocol、同一 Provider/model/settings、Train/Gate/evaluator/公开上下文、run seed 20261120、evaluation seed 101；每组 generation 1、4 Provider 请求、5 attempts、10240 tokens，总上限 12/15/30720。
- **正常一代预算：** 三组 Baseline Train 1 request/1 attempt，Baseline Gate 复用同一模型工件、0 request/1 attempt。HC 的每个候选 Gate 1 request/1 attempt，三候选合计 3/3；总 4 requests/5 attempts。PPC 两个 Train Probe 各 1/1，Compose 仅本地策略合成/记录，0/0，最终 composed Gate 1/1；总 4/5。PPC+reg 正常路径相同；若合成候选被 filter 拒绝，则跳过 Gate，最多 3 requests/4 attempts。任何失败、已耗费时间或未知 token reserve 可令闭环提前停止；这些是无失败且实际 token/wall 仍在限额内的容量计算，不能视为保证完成。Provider 请求后失败不会自动重试模型调用；预算耗尽在下一 attempt 前拒绝，持久 Job/实验记录失败诊断。
- **消融可观测性：** Regularization 在两次 probe 和 Compose 后、最终 Candidate Gate 前的 `_validate_candidates` 作用于 composed candidate 相对 parent 的文件 diff，限制 changed paths ≤10、changed lines ≤500，并检查本实验已有候选的 exact diff fingerprint。当前 mutable path 仅 `target/prompts/agent.md`，文件数上限无法触发；确定性 PPC 只向该文件追加少量 marker，500 行阈值预计也不触发，但正式结果仍需核对实际 diff。若拒绝，`candidates.status=invalid`、`decision_reason` 记录具体阈值或 duplicate、无该候选 Gate request/receipt；若通过，现有持久记录只显示配置 enabled、候选 diff 与 Gate 继续，没有单独的“filter checked”事件。可能出现 PPC 与 PPC+reg 均通过且评分相同、消融对结果无可观察影响；不得声称 regularization 改善性能。
- **下一阶段准入计划（未执行）：** 获单独 REAL 授权后，在受信任 Windows PowerShell 5.1 宿主核对 `docker context show` 为 `desktop-linux`、Docker Server、本地 image ID、物理内存及系统 commit 可用额、无其他 Worker、三配置哈希及源码包摘要。安全地向仅 Worker 的进程环境输入 Key，不回显、不写命令参数/日志；使用 `.venv` Python。以三份全新独立 SQLite 先 `queue-real --config <yaml> --db <sqlite> --allow-real`，queue 后、启动 Worker 前通过只读 SQLite 比较 `experiments.evaluation_identity_digest`、`evaluation_identity_json` 内 source/public/config digest、`run_manifest_json` 内 FrozenEvaluationContract v5、`comparability_key`；各 `manifest_hash` 与 strategy/options 应不同。三个队列分属独立 DB，Worker 只能依次启动一个；每组结束并验证 ledger/attempt/receipt/容器后才启动下一组。任何失败停止、保留原始日志，不自动重试、resume 或继续下一组。最后清除 Key、设 REAL=0；保存数据库、冻结源码包、工件、收据、Candidate Git 和监控记录。正式 queue 后才可确认实际冻结身份一致。
- **开放项：** 本轮没有启动 Docker 或跑 pytest；不能证明此刻宿主镜像/资源/Worker 清单符合准入。PPC 与 HC 的训练请求数和反馈不同，等预算上限不等同等计算成本。date-parse baseline ceiling effect 仍限制性能优劣解读；正式 REAL 实验及全量 pytest、Windows API 隐私测试待单独验收。

### 2026-12-20 M6 Phase B v7 正式三策略 REAL 对照完成与离线 Docker 复评验收

- **本轮边界与审核来源：** 本节归档经独立审核确认的 2026-12-20 M6 Phase B v6/v7 源码最小修复、离线准备、三策略正式 REAL 执行与离线 Docker 复评事实。本次文档更新保持 `EVOAGENT_ALLOW_REAL=0`，未运行 REAL/Worker、未访问 `.evoagent/` 或任何封存目录、未打开 SQLite、未改动其他文件、未执行 Git 写操作。
- **两项最小源码修复（`FIX-20261220-001..004`：PASS，66 passed，ruff / mypy / `git diff --check` PASS）：**
  - `evoagent/worker.py`（SHA-256 前缀 `87b224aa...`）：白名单化退出码 78、80–93 及 `unknown_bootstrap`，并增加安全单行 JSON stderr 诊断。
  - `evoagent/runtime/sandbox.py`（SHA-256 前缀 `4f430c51...`）：将按精确标签执行的只读 Docker 容器盘点超时从 5s 放宽至 15s（保留 `from exc`，不增加重试）。
  - `tests/test_m6_frozen_failure_diagnostics.py`（SHA-256 前缀 `cd236830...`）：覆盖冻结子进程失败诊断与相关回归。
- **冻结身份（v6/v7 共用）：**
  - Frozen Source Bundle（44 文件，776,600 B）：`sha256:a8398d92aaedea3feca3768cee81e4201e5d1164ffefc6aebc9b89daca5c8cef`
  - Evaluation Identity v4：`sha256:2a195d675e1a02234ef553b50c51e1c10e468957413f7913a6576dc88eba8f1f`
  - FrozenEvaluationContract v5：`b084015a3a346e4895d804b2fb6537c3315ab91b7890537f9391daf6f01de6eb`
  - Gate comparison key：`sha256:3a7494b1be9eef48b082b1e3b2063a55da0cae7601591e62f99467436047ae28`
- **v6 先导记录（已封存）：** `offline-prep-v6` / `phaseb-v6` `hc-pilot`（`REAL-20261220-007/008`、`REPLAY-20261220-001`）突破原先 5 秒容器盘点超时限制，2/4 次 Provider 请求成功（1,348 tokens）、产生 2 张收据，随后被 1024 MB 可用内存门限拦截中断（当时可用 1,007 MB）；离线 Docker 复评 2/2 `consistent`。证据目录保持原样封存，不并入 v7 汇总。
- **v7 正式三策略 REAL 实验（`offline-prep-v7`，`PREP-20261220-039/040`：PASS）：** 在 `model-generated-shared-context-v2` 协议、`deepseek-flash` 模型、`date-parse-v1` 任务与既定三策略资源上限（单组 4 requests / 5 attempts / 10,240 budgeted tokens；三组合计 12 requests / 15 attempts / 30,720 budgeted tokens）下，三组串行独立完成。**总消耗：12/12 次 Provider 请求成功、15/15 次 attempt 完成、实耗 8,155 / 30,720 tokens（26.55%）、0 failed / 0 reserved / 0 `outcome_unknown`，`cost_usd=null`（无供应商账单佐证）。**

| 策略组 | Experiment ID / Job ID | 状态（步数） | 请求 / Attempts | Probes / Lessons / Traces | `receipt_version=4` 收据 / 工件 / `.cand` | 实耗 Tokens（入+出） | Provider 耗时（均值） | 分数（Train/Gate）与 Frontier | 离线 Docker Replay |
|---|---|---|---|---|---:|---:|---:|---|---|
| Hill Climb（`hill_climb`） | `experiment-547ebd8f81c64582a15275fdd64fd93e` / `job-2f8531ba9a63460f998239c615983785` | completed（9 steps） | 4/4 / 5/5 | 0 / 0 / 0 | 5 / 5（4 文件） / 49 | 2,706（1,834+872） | 7,146.2ms（1,786.5ms） | 1.0 / 1.0；`frontier=baseline` | 5/5 `consistent`（`REAL-20261220-009/010`） |
| PPC（`ppc`） | `experiment-2179483a9afc49db969d56fd0922b992` / `job-5c8ac0aed8e34003b18f2724465181e1` | completed（11 steps） | 4/4 / 5/5 | 2 / 1 / 8 | 3 / 5（3 文件，去重） / 49 | 2,762（1,819+943） | 3,720.3ms（930.1ms） | 1.0 / 1.0；`frontier=baseline` | 3/3 `consistent`（`REAL-20261220-011/012`） |
| PPC+Reg（`ppc+reg`） | `experiment-f632528166f0487dab5e72f074da5545` / `job-454bffa918714826857da784afe1a63b` | completed（11 steps） | 4/4 / 5/5 | 2 / 1 / 8（reg 通过：1 file ≤ 10） | 3 / 5（4 文件） / 49 | 2,687（1,819+868） | 4,402.6ms（1,100.7ms） | 1.0 / 1.0；`frontier=baseline` | 3/3 `consistent`（`REAL-20261220-013/014`） |
| **三组汇总** | 3 个独立 DB / 冻结包一致 | **3/3 completed** | **12/12 / 15/15** | — | **11 张收据** | **8,155 / 30,720（26.55%）** | — | 均保留 baseline | **11/11 `consistent`** |

- **全量离线 Docker 复评（`REPLAY-20261220-002`）：** **PASS — 11/11 `consistent`**（HC 5/5、PPC 3/3、PPC+Reg 3/3），退出码 0，0 额外 Provider 请求，0 残留容器。PPC 与 PPC+Reg 各为 3 张认证收据（Train baseline、Gate baseline、composed candidate Gate），另 2 个 Train-only probe 按设计属于非认证行为证据，与认证收据互斥。
- **外部控制脚本修复（位于 `evoagent/` 源码之外）：**
  - `phaseb-v7-remaining`（`PHASEB-20261220-017/018`：PASS，24/24）：修复 `stop_exact_worker()` 中 Windows `.venv` launcher 子进程轮询误报 20s 超时的问题。
  - `phaseb-v7-ppcreg`（`PHASEB-20261220-019/020`：PASS，25/25）：修复 `check_ledger()` 中 PPC Train-only probe 与认证收据互斥划分不变量，以及工件哈希/字节数核验。
- **证据封存完整性：** 全部封存证据目录保持完好，包含早先 10 个历史目录、`offline-prep-v7`（hc / ppc / ppc-reg）与 `phaseb-v7-ppcreg`。历史 `reference-v1` 和 `model-generated-train-once-v1` 记录均保持只读隔离。
- **科学结论边界与开放项：**
  - **Ceiling effect：** `date-parse-v1` 在 `deepseek-flash` 上三组 Train 与 Gate baseline 均得 1.0，达到分数上限；在“严格超过 baseline 才接纳”的规则下，三组均正确保留 baseline。本实验验证了真实模型端到端执行、冻结源码包、预算账本、PPC Train 探针/lesson 复用、regularization 过滤路径及 11/11 离线 Docker 复评闭环，**不构成任何算法优劣或性能提升结论**。
  - **公平性与消融定位：** `ppc+reg` 是 PPC 开启正则化过滤的可配置消融，而非第三种独立算法；本轮 1 file ≤ 10 合法通过未触发拦截。三组匹配的是资源上限（4 requests / 5 attempts / 10,240 budgeted tokens），但 PPC / PPC+Reg 含 2 次 Train probe 而 HC 含 3 次 candidate Gate，训练暴露结构不同；单 seed 结果不足以评估统计显著性。`cost_usd` 为 `null`（N/A），须以供应商账单另行核对。
  - **待收尾项（M6 结项 / M7 前置）：** (1) 2026-12-20 post-fix 离线静态检查与前端 `typecheck`/`test`/`build` 均已通过，`README.md` 阶段描述已同步，详见下方回归小节；(2) 本轮单次全量 `pytest` 因宿主休眠约 2h11m 致 `test_frozen_worker_real_docker_scoring_and_offline_replay` 触发 240s 超时（独立唤醒复跑 49.40s 通过），故仍需在宿主不休眠条件下取得一次零失败全量 `pytest`，Playwright `npm run test:e2e` 因硬编码写 `.evoagent/` 经批准跳过（待允许写临时运行目录时另验），Windows symlink 权限跳过（`WinError 1314`）仍属系统权限限制（历史 `test_worker_persists_tool_call_results_and_api_never_exposes_secret_or_gate_data` 本轮在宿主全量 `pytest` 中已通过）；(3) M6 REAL 结果的浏览器真实截图归属 QA_CHECKLIST M6–M7 / M7 验收；(4) 工件目录 orphan GC 与 DB+工件备份打包仍为 P2 运维项；(5) 如需真实策略区分力，后续可在新任务/多 seed 协议下扩展更难编码任务。

### 2026-12-20 Post-Fix 全量离线回归与 README 同步

- **范围与隔离边界：** 更新 `README.md` 第 87 行 M6 状态摘要以同步 `offline-prep-v7` 与 `REPLAY-20261220-002` 事实；执行 post-fix 离线后端静态检查、全量 `pytest` 及前端 `typecheck`/`test`/`build`。全程保持 `EVOAGENT_ALLOW_REAL=0`、`PYTHONDONTWRITEBYTECODE=1`，清除所有 `*API_KEY`/`*PROVIDER_KEY`/`*SECRET`/`*TOKEN` 与 `GIT_CONFIG_*` 环境变量；未运行 REAL Provider、未改动源码/测试/配置/`.gitignore`、未打开或写入 `.evoagent/`（目录条目数保持 139）、未删除 `tic evolution engine*` 或 `web/.vite/`、未执行任何 Git 写操作。
- **环境：** Windows 宿主、Python `3.14.6`（`D:\code\EvoAgent\.venv\Scripts\python.exe`）、pytest `8.4.2`、Ruff `0.14.3`、mypy `1.18.2`、Docker Engine `29.8.0`（固定镜像 `python:3.12-slim-bookworm` = `sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df`）、Node/npm（Vite `7.1.7`、Vitest `3.2.4`、TypeScript `5.9.3`）。

| 检查项 | 实际命令 | 退出码 | 耗时 | 观测结果 |
|---|---|---:|---:|---|
| 字节码编译 | `D:\code\EvoAgent\.venv\Scripts\python.exe -B -m compileall -q evoagent tests` | `0` | `0.30s` | PASS — 无错误输出 |
| Ruff 检查 | `D:\code\EvoAgent\.venv\Scripts\python.exe -m ruff check --no-cache evoagent tests` | `0` | `0.73s` | PASS — `All checks passed!` |
| MyPy 类型检查 | `D:\code\EvoAgent\.venv\Scripts\python.exe -m mypy --cache-dir "%TEMP%\evoagent-mypy-cache-closeout" evoagent` | `0` | `10.84s` | PASS — `Success: no issues found in 43 source files` |
| Git 空白检查 | `git -c core.fsmonitor=false diff --check` | `0` | `0.18s` | PASS — 无空白错误（仅 3 处既有 LF→CRLF 提示） |
| 全量离线 `pytest` | `D:\code\EvoAgent\.venv\Scripts\python.exe -B -m pytest -v -rs --tb=short -o "cache_dir=%TEMP%\evoagent-pytest-cache-closeout"` | `1` | `9333.86s`（pytest `9332.30s`；含约 2h11m 宿主休眠） | **283 passed、1 failed、2 skipped、1 warning**（286 collected）。失败项为 `tests/test_m6_frozen_docker_integration.py::FrozenDockerIntegrationTests::test_frozen_worker_real_docker_scoring_and_offline_replay`：`outer.communicate(timeout=240)` 在宿主休眠窗口（`14:52Z–17:04Z`）触发 `subprocess.TimeoutExpired`。2 项 skip 为 Windows symlink 权限限制（`tests/test_m2_guardrails.py:713` `[WinError 1314]`、`tests/test_m6_real_evaluation.py:2722` `OSError`）；1 项 warning 为 Starlette `BlockingPortal` 弃用。此前记录的 `test_worker_persists_tool_call_results_and_api_never_exposes_secret_or_gate_data` 本轮 **PASSED**。测试前后 `docker ps -a --filter name=evoagent` 均为 0 残留容器。 |
| 超时项独立唤醒复跑 | `D:\code\EvoAgent\.venv\Scripts\python.exe -B -m pytest -v -rs --tb=short -o "cache_dir=%TEMP%\evoagent-pytest-cache-closeout" tests/test_m6_frozen_docker_integration.py::FrozenDockerIntegrationTests::test_frozen_worker_real_docker_scoring_and_offline_replay` | `0` | `50.54s`（pytest `49.40s`） | PASS — **1 passed**；复跑前后 `docker ps -a --filter name=evoagent` 均 0 残留容器。不替代上方全量退出码 `1` 记录。 |
| 前端 TypeScript 检查 | `npm run typecheck`（`web/`） | `0` | `9.20s` | PASS — `tsc --noEmit` 无报错 |
| 前端单元测试 | `npm test`（`web/`） | `0` | `28.85s`（vitest `23.36s`） | PASS — `1 test file passed`、`8 passed (8)`（`src/App.test.tsx`） |
| 前端生产构建 | `npm run build`（`web/`） | `0` | `4.65s`（vite `1.08s`） | PASS — 53 modules transformed，`dist/` 构建成功 |
| 前端 Playwright E2E | `npm run test:e2e`（`web/`） | 未执行（SKIPPED） | — | **经协调者批准跳过**：`web/playwright.config.ts` 与 `web/e2e/interactive_runs.spec.ts` 虽仅跑离线 DEMO，但硬编码写入 `.evoagent/m5b-playwright-*`、`.evoagent/m5b-playwright-output` 与 `.evoagent/m5b-playwright-results.json`，与本轮严格保持 `.evoagent/` 不变的要求冲突；未改动 E2E 配置或用例。 |

- **如实披露的限制与结论：** 本轮所有静态检查、前端 typecheck/unit/build、以及全量 286 项中的 283 项 + 独立复跑的 1 项均通过，且未发现生产代码或测试缺陷；但因全量单次执行期间宿主休眠触发 1 项 240s 超时、2 项 Windows symlink 权限跳过以及 Playwright E2E 因 `.evoagent/` 写入冲突跳过，不将本轮标注为“单次零失败全量通过”。后续在不休眠宿主下重跑单次全量 `pytest` 并在允许写临时目录时补跑 `npm run test:e2e` 即可闭环。

## 2026-12-22 M7 最终发布验收

- **基线与变更范围：** 分支 `feat/m7-final-release` 基于已合并 PR #6 提交 `15d96466e9e78c948642586c95398f3fdf8ed95d`。本阶段未修改任何 `evoagent/` 后端源码或 `tests/` 测试用例，仅包含两项离线 E2E 稳健性改动与三份发布文档收尾：
  - **Playwright E2E 与 `.evoagent/` 解耦（`web/playwright.config.ts`、`web/e2e/interactive_runs.spec.ts`）：** 将 E2E 运行库、截图、`playwright-output` 与 `playwright-results.json` 从硬编码的 `.evoagent/` 改为 `EVOAGENT_E2E_DIR` 环境变量指定目录，未设置时默认写入系统临时目录 `os.tmpdir()/evoagent-playwright-e2e`，确保 E2E 执行不触碰已封存的 `.evoagent/` 证据目录。
  - **`waitForWeb()` ANSI 剥离修复（`web/e2e/interactive_runs.spec.ts`）：** M7-VERIFY-001 首次 vanilla E2E（Attempt 1）暴露 `webOutput.includes("Local:   http://127.0.0.1:15174/")` 在 Playwright 默认彩色 worker 环境下因 Vite 输出 ANSI 转义序列而超时失败（exit 1）。现于匹配前剥离 CSI/OSC ANSI 转义序列，同时完整保留 `30_000ms` 超时、子进程提前退出检查与 stderr 诊断输出，无需 `NO_COLOR=1` / `FORCE_COLOR=0` 即可稳定通过。
- **执行环境与隔离守卫：** 全程在 Windows 宿主（Python `3.14.6` / `.venv`、Docker Engine `29.8.0`、Node/npm、Vite `7.1.7`、Vitest `3.2.4`、TypeScript `5.9.3`、Playwright `1.65.1` / Edge Chromium）执行，严格设 `EVOAGENT_ALLOW_REAL=0`、`PYTHONDONTWRITEBYTECODE=1`，清除所有 `*API_KEY` / `*PROVIDER_KEY` / `*SECRET` / `*TOKEN` 与 `GIT_CONFIG_*` 环境变量；0 次 REAL Provider 请求，0 次读取/写入/打开 `.evoagent/`（前后严格保持 `139` 个顶层条目），测试前后残留 Python 进程为 `0`，Docker 容器列表保持原有 3 个无关已退出历史容器不变（0 个新增/残留 `evoagent` 容器）。

### M7-VERIFY-001 & M7-RELEASE-001 实际命令与结果

| 阶段 / 检查项 | 实际命令 | 退出码 | 耗时 | 观测结果 |
|---|---|---:|---:|---|
| 字节码编译（M7-VERIFY-001） | `.\.venv\Scripts\python.exe -B -m compileall -q evoagent tests` | `0` | `0.76s` | PASS — 无错误输出 |
| Ruff 检查（M7-VERIFY-001） | `.\.venv\Scripts\python.exe -m ruff check --no-cache evoagent tests` | `0` | `1.40s` | PASS — `All checks passed!` |
| MyPy 类型检查（M7-VERIFY-001） | `.\.venv\Scripts\python.exe -m mypy --cache-dir "$env:TEMP\evoagent-mypy-cache-m7" evoagent` | `0` | `14.71s` | PASS — `Success: no issues found in 43 source files` |
| Git 空白检查（M7-VERIFY-001） | `git -c core.fsmonitor=false diff --check` | `0` | `0.09s` | PASS — 无空白错误 |
| 无休眠单次全量离线 `pytest`（M7-VERIFY-001） | `.\.venv\Scripts\python.exe -B -m pytest -v -rs --tb=short -o "cache_dir=$env:TEMP\evoagent-pytest-cache-m7"` | `0` | `1376.24s`（外层 `1377.46s`） | **PASS — `284 passed, 0 failed, 2 skipped, 1 warning`**（286 collected）。2 项 skip 为非提权 Windows symlink 创建限制（`tests/test_m2_guardrails.py:713` `[WinError 1314]`、`tests/test_m6_real_evaluation.py:2722` `OSError`）；1 项 warning 为 Starlette `BlockingPortal` 弃用提示。含全部 M6 真实固定 Docker 评分与离线 Replay 用例通过，0 残留容器。 |
| Playwright E2E 修复前 Attempt 1（vanilla，M7-VERIFY-001） | `npm run test:e2e`（`web/`，`EVOAGENT_E2E_DIR=$env:TEMP\evoagent-m7-e2e`，未设 `NO_COLOR`/`FORCE_COLOR`） | `1` | `34.19s` | **FAIL — `0 passed / 1 failed / 0 skipped`**；暴露 `waitForWeb()` 在 Vite ANSI 彩色输出下超时缺陷。 |
| Playwright E2E 修复前 Attempt 2（`NO_COLOR=1 FORCE_COLOR=0`，M7-VERIFY-001） | `npm run test:e2e`（`web/`，`NO_COLOR=1`、`FORCE_COLOR=0`、`EVOAGENT_E2E_DIR=$env:TEMP\evoagent-m7-e2e`） | `0` | `99.51s`（Playwright 内部 `98291.898ms`） | **PASS — `1 passed / 0 failed / 0 skipped / 0 flaky`**；产出首套真实 Edge 浏览器截图与 `playwright-results.json`。 |
| 前端 TypeScript 检查（M7-RELEASE-001） | `npm run typecheck`（`web/`） | `0` | `2.92s` | PASS — `tsc --noEmit` 无报错 |
| 前端单元测试（M7-RELEASE-001） | `npm test`（`web/`） | `0` | `5.02s` | PASS — `1 test file passed`、`8 passed (8)`（`src/App.test.tsx`） |
| 前端生产构建（M7-RELEASE-001） | `npm run build`（`web/`） | `0` | `3.91s`（vite `941ms`） | PASS — `53 modules transformed`，`dist/` 构建完成 |
| Playwright E2E 修复后 **vanilla**（M7-RELEASE-001） | `npm run test:e2e`（`web/`，仅设绝对路径 `EVOAGENT_E2E_DIR=$env:TEMP\evoagent-m7-e2e-vanilla`，`NO_COLOR` 与 `FORCE_COLOR` 均未设置） | `0` | `101.08s`（Playwright 内部 `99920.225ms`） | **PASS — `1 passed / 0 failed / 0 skipped / 0 flaky`**；验证 ANSI 剥离修复后 vanilla 环境下无需色彩抑制环境变量即可全流程通过（创建、幂等重试、取消/恢复、worker 崩溃恢复、Hill Climb vs PPC 对照、JSON/CSV 下载、中文不兼容契约拒绝 `evaluation_tasks`、API/worker 重启保留历史）。 |

### M7 真实浏览器截图与外部归档证据（`.evoagent/` 之外）

所有截图均由真实 Edge Chromium 浏览器在运行中的本地 FastAPI + SQLite Worker + Vite 控制台抓取，已逐张校验 PNG 头、分辨率并人工核视，归档于仓库 `.evoagent/` 之外的持久化临时目录：

| 批次 | 文件名 | 持久化路径 | 字节数 | 分辨率 | SHA-256 |
|---|---|---|---:|---|---|
| M7-VERIFY-001（Attempt 2） | `comparison.png` | `C:\Users\Lenovo\AppData\Local\Temp\evoagent-m7-e2e-artifacts\comparison.png` | `160,215` | `1280x2103` | `34ADD7DFDFEF58C9C3266BEF8E92083E826C764991642E80EB3ACAD69B3F295E` |
| M7-VERIFY-001（Attempt 2） | `incompatible-compare-zh.png` | `C:\Users\Lenovo\AppData\Local\Temp\evoagent-m7-e2e-artifacts\incompatible-compare-zh.png` | `73,207` | `1280x799` | `512A61E26B480C09E4982E6B1D4F93837A1E43E4ECF196FBBFB996DEA56EE24C` |
| M7-RELEASE-001（Post-fix vanilla） | `comparison.png` | `C:\Users\Lenovo\AppData\Local\Temp\evoagent-m7-e2e-artifacts\vanilla\comparison.png` | `160,090` | `1280x2103` | `C4F7A62C4769AAE753FC3208CFE0D11A4427286B73D5237452827CA1E38295A5` |
| M7-RELEASE-001（Post-fix vanilla） | `incompatible-compare-zh.png` | `C:\Users\Lenovo\AppData\Local\Temp\evoagent-m7-e2e-artifacts\vanilla\incompatible-compare-zh.png` | `73,124` | `1280x799` | `A2245667465C070DE89589301D0C7A16AF0F8C7714EC5CC17A93B86B36FEAD37` |
| M7-RELEASE-001（Post-fix vanilla） | `evidence.txt` | `C:\Users\Lenovo\AppData\Local\Temp\evoagent-m7-e2e-artifacts\vanilla\evidence.txt` | `290` | text | `5936666E88DEB5619AE937813EE7CE28EB31117BB3E4811192E05FC47501093E` |
| M7-RELEASE-001（Post-fix vanilla） | `playwright-results.json` | `C:\Users\Lenovo\AppData\Local\Temp\evoagent-m7-e2e-artifacts\vanilla\playwright-results.json` | `4,068` | json | `C6CF6840C1C550ADFFCF7E646A6FF8C475AC4526EE0F78C313560C6A59FCF784` |

### 已知限制与诚实边界（v1 发布披露）

- **非提权 Windows symlink 跳过：** 全量 `pytest` 中 2 项真实 OS symlink 测试（`tests/test_m2_guardrails.py:713` 与 `tests/test_m6_real_evaluation.py:2722`）因 Windows 账户缺少符号链接特权（`WinError 1314`）跳过；确定性 symlink / reparse-point 拒绝分支测试及提权真实 junction 测试均已通过。
- **`cost_usd=null`（N/A）：** 未集成供应商实时计费 API，系统按约束保持未知费用为 `null`（UI/导出展示 `N/A`，绝不写作 `0`）；实际开销须以供应商账单另行核对。
- **M6 `date-parse-v1` ceiling effect 与单 seed 限制：** 2026-12-20 `offline-prep-v7` 三组（HC / PPC / PPC+Reg）在 `deepseek-flash` 上 Train/Gate baseline 均达 `1.0/1.0`，三组按严格改进规则保留 baseline，不构成任何算法优劣或性能提升证据；三组为单 seed、匹配资源上限（`4 requests / 5 attempts / 10,240 budgeted tokens`），且 PPC / PPC+Reg 含 2 次 Train probe 与 HC 的 3 次 candidate Gate 训练暴露结构不同。
- **M7 浏览器截图边界：** 本次归档的真实 Edge 截图来自离线 DEMO 控制台全流程（`comparison.png`、`incompatible-compare-zh.png`）；已封存的 `.evoagent/` 目录（含 M6 REAL SQLite）全程严格保持 139 条目未触碰，未在浏览器中打开。
- **`EVOAGENT_E2E_DIR` 相对路径说明（P3）：** `web/playwright.config.ts` 与 `web/e2e/interactive_runs.spec.ts` 使用 `path.resolve(EVOAGENT_E2E_DIR)`，若传入相对路径将相对于当前进程工作目录解析；建议显式传入 `.evoagent/` 之外的绝对路径，或留空使用默认 `os.tmpdir()/evoagent-playwright-e2e`。
- **第三方弃用告警：** `pytest` 存在 1 条 Starlette `testclient.py:45` 对 AnyIO `BlockingPortal` 别名的 `DeprecationWarning`，非本仓库代码错误。
- **安全与运维边界：** 默认 `EVOAGENT_ALLOW_REAL=0` 且服务仅绑定 `127.0.0.1`；Docker 隔离不能替代内核级多租户安全边界；Frozen Source Bundle 绑定第一方 `evoagent/**/*.py` 源码而非完整 OS/Python/Docker 镜像；工件 orphan GC 与 DB+工件归档打包仍为后续运维增强项。
