# EvoAgent — 验收进度

**当前结论：M0 验收通过（2026-11-12）。** PLAN.md 规定的 pytest、Ruff、mypy 和 compileall 命令均已在项目本地虚拟环境中真实执行并通过。M1 尚未开始。

| 里程碑 | 状态 | 验收证据 |
|---|---|---|
| M0 | 验收通过 | pytest 15 项通过；Ruff、mypy、compileall 均通过 |
| M1 | 未开始 | 本次仅记录下一阶段范围 |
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
| git status --short --branch --untracked-files=all | PASS — 仓库已初始化；尚无 commit；无暂存文件 |

安装时，默认配置的清华 PyPI 镜像对 setuptools 返回“无可用版本”。README 的安装命令因此明确使用官方 PyPI 索引；按此命令在本地 .venv 安装成功。mypy 首次发现 PyYAML 缺少类型存根，已将固定版 types-PyYAML 加入 dev 依赖并重装。Ruff 首次发现导入排序和旧式 TypeAlias，已修复。以上修复后四项验收命令全部重跑并通过。

## Git 与范围边界

此前目录没有 Git 元数据，已按本次要求执行 git init。当前分支显示为 master，仓库尚无 commit，所有项目文件显示为未跟踪状态；未暂存、未 commit、未 push。.venv 被 .gitignore 排除。

PRD 将 M0–M1 概括为确定性引擎/CLI 阶段，但 PLAN.md 明确将 Engine 和 CLI 排除在 M0 外；本次按 M0 的窄范围验收。M0 接受注册的 local-demo-v1 数据集，以满足 API_CONTRACT.md / QA_CHECKLIST.md 的未知数据集拒绝要求。

## 下一里程碑（仅摘要）

M1 计划实现确定性 Hill Climb engine、显式状态机、SQLite 持久化与事件记录、逻辑评测身份、CLI 和崩溃/重试恢复测试。本次没有开始 M1。
