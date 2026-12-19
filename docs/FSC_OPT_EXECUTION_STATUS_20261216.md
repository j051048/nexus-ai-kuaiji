<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# FSC-OPT-20261216 执行状态台账

- 运行标识：`FSC-OPT-20261216`；日志与证据目录：`tmp_test/fsc-opt/20261216-opt01-baseline/`。
- 台账规则：每个工作包分列「实现 / 本地功能 / PG16 / PG17 / 桌面 / 手机 / 外部实证」七列；状态只使用 PASS、FAIL、BLOCKED、NOT_RUN、N/A（后两者写理由）。本台账不替代仓库正式验收记录；不修改历史迁移、checksum、verified 或历史验收原文。
- 边界：不提交、不推送、不创建 PR、不触发远端 CI、不部署；不连接真实服务或生产库；仅本机隔离环境与虚构数据。未获授权不操作 GitHub。
- 追加方式：各包负责人在本文件末尾追加各自工作包的七列表与证据段落，不整文件覆盖；追加前先读当前内容。OPT01 在最终统一冻结（OPT16）时需重跑全部必需门槛。

## 基线快照（第零步盘点）

- 时间：2026-12-16（Asia/Shanghai）。
- 主工作区：`C:/Users/Fei/Desktop/AI应用/nexus-ai-kuaiji`；`git worktree list` 仅此一个工作树（`main`）。
- HEAD：`e162cdf6dff33101187c64c6679cd95bc549dd5d`（分支 `main`）。
- 工作树状态（动态，其他智能体在并行修改）：`git status --short` 约 93 项；`git diff --stat` 约 86 files changed, 2050 insertions(+), 1915 deletions(-)。未提交改动计入本地候选（`scripts/release_candidate.py` 使用 `git ls-files` + 未跟踪文件，排除 `node_modules`/`__pycache__`/`.venv`/`.codex`/`tmp_test`）。
- 已存在且复用的 OPT01 相关未提交改动：
  - `.github/workflows/accounting.yml`：在 verify 作业新增 Python 3.11 兼容门禁步骤；另有引号格式调整。
  - `nexus_backend/app/accounting/duty_roles.py`：新增 `from __future__ import annotations` 并含 Ruff 格式化。
  - `nexus_backend/app/archive/formats.py`：PDF/A 与 OFD 格式标识的 `hashlib.md5(..., usedforsecurity=False)` 与说明注释、格式化。
  - `src/DutyRolePanel.tsx`：格式化。
  - `scripts/check_python311_compat.py`、`scripts/local_ci_check.py`、`nexus_backend/tests/test_python311_compat_gate.py`、`nexus_backend/tests/test_local_ci_tools.py`：未跟踪的新检查脚本与测试。
- 历史基线说明：审查基线为 `e162cdf6`（PG 迁移文件最高 360，线上历史观察 334）；本轮全部结果均为本地工作树（含未提交修改）实跑，不代表 `e162cdf6` 远端 CI 已通过，也未触发或探测远端。

## 包状态总表

### OPT01 候选、CI 与恢复基线（P0，开始和结束各做一次）

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | PASS | PASS | N/A（本包无桌面交互行为变更；Prettier 格式检查通过，记录在实现列） | N/A（本包无移动端交互变更） | N/A（未获授权，不连接 GitHub/真实服务；仅本地隔离验证） |

**阶段**：OPT01 基线检查、复验与隔离 PG16/17 准备完成；待 OPT16 最终候选统一冻结时重跑全部必需门槛。

**依赖**：无前置包；本包为 OPT02 可运行基线的前置。

**本轮实际改动（仅本包范围内，均未提交）**：
- `scripts/check_python311_compat.py`：修复静态扫描与模块导入枚举的目录排除规则。新增 `NON_APPLICATION_DIRS = {"__pycache__", "node_modules"}` 与 `_is_non_application_path()`（排除任意以 `.` 开头的目录，覆盖 `.venv`、`.vercel`）；`scan_tree()` 与 `_module_names()` 共用该过滤，避免把 `services/api_gateway/.venv` 和 `.vercel/python/vercel_runtime` 的 vendored/生成文件当作应用代码（3.11 下前者导入失败 885 个、后者含 3.12+ 语法解析失败）。未使用全局忽略扫描项。
- `nexus_backend/tests/test_python311_compat_gate.py`：新增 2 个回归测试：`test_static_scan_ignores_hidden_and_cache_directories`、`test_module_enumeration_skips_hidden_and_cache_directories`。
- `nexus_backend/tests/test_opt01_archive_format_ids.py`（新增）：锁定归档格式标识 MD5 兼容性且显式非安全用途，与安全摘要 SHA-256 区分：
  - `test_pdfa_file_identifier_keeps_md5_compatibility_as_non_security_id`：`build_pdfa` 的 `/ID [<...> <...>]` 等于 `md5("archive_id|archive_no|generated_at", usedforsecurity=False)` 大写；`build_pdfa` 源码含 `usedforsecurity=False`。
  - `test_ofd_document_identifier_keeps_md5_compatibility_as_non_security_id`：`build_ofd` 的 `OFD.xml` `DocID` 等于同一 MD5 小写；源码含 `usedforsecurity=False`。
  - `test_security_digest_remains_sha256_and_is_not_md5`：`app.archive.service.digest` 返回 SHA-256 且不等于 MD5，源码含 `sha256`。
- `docs/FSC_OPT_EXECUTION_STATUS_20261216.md`（新增）：本持久台账。

**复用的已有未提交修复与复验结论**：
- `DutyRoleService.list` 遮蔽内置 `list` 导致 `list[str]` 求值错误：`nexus_backend/app/accounting/duty_roles.py` 工作树版本已含 `from __future__ import annotations`。用 Python 3.11.15 实测（`tmp_test/fsc-opt/20261216-opt01-baseline/dutyrole_311_probe.py`，日志 `logs/dutyrole-py311-probe.log`）：
  - 当前文件 `import app.accounting.duty_roles`：OK，`DutyRoleService` 存在；
  - 同一文件仅去掉 `from __future__ import annotations` 一行模拟修复前：`TypeError: 'function' object is not subscriptable`；
  - Python 3.11.15 下 `test_b7_duty_roles.py`：`8 passed`（`logs/pytest-dutyroles-py311.log`）。
- 归档 MD5：全仓应用代码仅在 `nexus_backend/app/archive/formats.py` 的 `build_pdfa`（file_id）与 `build_ofd`（doc_id）两处使用 MD5，均为格式标识且带 `usedforsecurity=False`；应用代码无其他 MD5；安全摘要使用 `app/archive/service.py::digest` 的 SHA-256。修复前无测试覆盖这两处标识（`git grep` 未发现测试引用 MD5/build_pdfa/build_ofd），由本轮新增测试覆盖。
- 发布门禁拒绝条件（代码复核 + 既有测试实测，无本包代码改动）：
  - 错误摘要：`scripts/recovery_evidence.py` 的 `_summary_evidence`/`build` 校验 `errors==[]`，`release_gate.verify_recovery` 要求 `evidence.errors==[]`；`_cmd_verify` 先 `rehash_recovery()` 重建摘要并与原始报告比对。测试：`test_rehash_rejects_a_summary_digest_that_is_not_from_the_raw_report`、`test_untrusted_summary_cannot_claim_pass`、`test_recovery_summary_must_be_reverified_by_the_release_gate`。
  - PG 版本不符：`p01_evidence_rules.validate_database_slot`（`source_version`/`target_version` 须匹配 `^{major}\.\d+`、计数均为正 int、`p01_checks` 键完整且全 True），以及 `release_gate.verify_recovery` 对 `databases` 16/17 的再次校验。测试：`test_wrong_target_version_blocks`、`test_old_migration_floor_blocks`、`test_database_slots_are_revalidated`。
  - 阶段缺失：`validate_phases` 要求 phases 键集合精确为 `{regression, joint, identity}`；`release_gate.verify_recovery` 校验 phases 集合与 passed>0。测试：`test_missing_phase_blocks`、`test_recovery_summary_must_include_all_three_phases`。
  - 候选或运行 ID 错配：`resolve_candidate` 仅接受 `workflow_dispatch` 显式 40 位 commit 或 `workflow_run` 的 `push`+`main`+`completed`+`success`；`verify_run` 要求所有必需 job 同 commit success；`verify_technical`/`verify_recovery` 绑定 `candidate.source`、`head_sha`、`expected_run_id`、run status/conclusion。测试：`test_technical_evidence_must_bind_this_exact_candidate`、`test_summary_from_another_candidate_blocks`、`test_recovery_evidence_must_bind_the_resolved_p01_run`、`test_p01_recovery_is_part_of_the_same_candidate`、`test_another_candidates_build_or_recovery_never_authorizes_this_one`、`test_run_must_be_the_same_main_push` 等。
  - 零用例或跳过：`validate_phases` 要求 passed 为正 int 且 skipped==0；`files` 每份 `tests>0`、`failures/errors/skipped==0`；`summary` 每阶段 passed>0、slot tests>0；`summarize` 要求 tests>0。测试：`test_zero_counts_and_empty_checks_block`、`test_skipped_test_blocks`、`test_phase_with_zero_passed_or_other_commit_blocks`、`test_failed_test_blocks`。
  - 仅人工触发部署及迁移审批：`test_deploy_never_runs_directly_on_a_branch_push`、`test_deploy_requires_an_explicit_operator_confirmation`、`test_migration_review_is_required_and_bound_to_the_candidate`、`test_migration_review_is_a_reviewable_committed_artifact`。未修改 `deploy/release/migration-review.json` 的 `pending_postgres_apply` 状态，未代签。

**已实跑命令与结果（Python 3.14.1 为项目 `.venv`；CI 对应 Python 3.11.15 为 `tmp_test/fsc-opt/20261216-opt01-baseline/py311-venv`）**：

| 检查 | 命令摘要 | 退出码 / 结果 | 日志 |
|---|---|---|---|
| Python 3.11 静态扫描 + 应用导入 | `py311-venv/Scripts/python.exe scripts/check_python311_compat.py --require-python311` | exit 0；static OK；`521 module(s) OK (Python 3.11)` | `logs/py311-compat-after-fix-final.log` |
| Python 3.11 兼容修复前后（失败证据） | 同上（修复前） | 修复前 exit 1：`.vercel/python/vercel_runtime` 5 文件 unable to parse（3.11 不识别 3.12+ 语法）；导入 890 失败（885 个 `.venv` + `.vercel` 模块）；3.14 下 scan_tree 因 3.14 可解析上述文件而显示 0，故本地 3.14 单测不能暴露 3.11 失败 | `logs/py311-compat-with-deps.log`、`logs/py311-compat-with-deps-2.log` |
| Ruff check | `.venv/Scripts/python.exe -m ruff check nexus_backend/app services/api_gateway scripts` | exit 0；All checks passed! | `logs/ruff-check-final.log` |
| Ruff format | `.venv/Scripts/python.exe -m ruff format --check nexus_backend/app services/api_gateway scripts` | exit 0；602 files already formatted | `logs/ruff-format-check-final.log` |
| Prettier | `npm.cmd run format:check` | exit 0；All matched files use Prettier code style! | `logs/prettier-format-check-final.log` |
| Bandit（高严重级别） | `C:/Users/Fei/AppData/Local/Programs/Python/Python314/python.exe -m bandit -q -lll -r nexus_backend/app`（bandit 1.9.3） | exit 0；无输出（无 High 问题） | `logs/bandit-final.log`、`logs/bandit-version.log` |
| OPT01 定向测试（3.14） | `pytest test_python311_compat_gate.py test_local_ci_tools.py test_opt01_archive_format_ids.py -q -p scripts.qa_no_skip` | exit 0；10 passed（含 MD5 3 项、兼容门禁 5 项、local_ci 2 项） | `logs/pytest-opt01-md5-3.log`、`logs/pytest-compat-localci-2.log` |
| OPT01 定向测试（3.11） | `py311-venv/Scripts/python.exe -m pytest test_b7_duty_roles.py -q` | exit 0；8 passed | `logs/pytest-dutyroles-py311.log` |
| 归档/职责/发布门禁相邻回归（3.14） | `pytest test_b7_duty_roles.py test_d4_voucher_archive.py test_h3_archive_compliance.py test_release_candidate.py test_release_gate.py test_recovery_evidence.py test_release_deploy_contract.py -q -p scripts.qa_no_skip` | exit 0；197 passed，1 warning | `logs/pytest-opt01-area-314.log` |
| JUnit 证据 | 定向 + 发布门禁测试 `--junitxml=...` | exit 0；focused 18 passed（1 warning），release gates 176 passed；`junit-opt01-focused.xml`、`junit-opt01-release-gates.xml` | `logs/pytest-opt01-focused-junit.log`、`logs/pytest-opt01-release-gates-junit.log` |
| 工作树空白检查 | `git diff --check` | exit 0（无输出） | 本轮复核 |

**隔离 PG16/PG17 环境（WSL Ubuntu-22.04，独占端口与数据目录，仅本运行使用）**：
- 启动脚本：`tmp_test/fsc-opt/20261216-opt01-baseline/wsl-pg-setup.sh`（经 `wsl.exe -- bash -s` 执行，日志 `logs/wsl-pg-setup.log`）。
- PG16：`/usr/lib/postgresql/16/bin`，数据目录 `~/.local/share/nexus-local-tests/fsc-opt-20261216/opt01-pg16`（WSL 用户 flydao），端口 `25731`，库 `ak01_local_ak05_opt01`，`listen_addresses='0.0.0.0'`、`fsync=on`、`synchronous_commit=on`、`full_page_writes=on`，仅回环 trust；实测 `16.15 (Ubuntu 16.15-1.pgdg22.04+2)`。
- PG17：数据目录 `~/.local/share/nexus-local-tests/fsc-opt-20261216/opt01-pg17`，端口 `25732`，其余配置相同；实测 `17.11 (Ubuntu 17.11-1.pgdg22.04+2)`。
- 管理配置（脱敏、无密码）：`tmp_test/fsc-opt/20261216-opt01-baseline/admin-pg16.json`、`admin-pg17.json`（`postgresql://postgres@127.0.0.1:25731|25732/ak01_local_ak05_opt01`，满足脚本回环与隔离库名前缀校验）。Windows 到两端 TCP 连通性实测通过：`logs/pg-tcp-check.log`。
- 空库安装与旧版升级路径（`scripts/a1_postgres_upgrade_check.py`，临时库创建后自动 DROP，不修改迁移文件与历史 checksum）：
  - 基线切分：`BASELINE_MAX_VERSION=335`；PG 迁移文件共 347 个（全目录 612 个 = 347 PG + 265 SQLite），基线内 322 个（编号有历史空缺），基线后本轮新增 25 个（336–360）。
  - PG16：exit 0，`status=passed`、`errors=[]`。空库应用 347 个迁移后二次运行 0 个新增（幂等）；upgrade 路径先应用 322 个基线迁移（校验 P1 表不存在、ledger=322），再升级 336–360 共 25 个，二次运行 0 个新增；`ledger_checksums_verified=true`、`rls_tables=454` 且全部 ENABLE+FORCE RLS、P1 6 表策略齐全、3 张受保护表触发器齐全、4 个运行角色 `accounting_app/accounting_worker/accounting_system/accounting_projection` 均无 superuser/bypassrls/createrole/createdb。证据：`a1-pg16.json`、`logs/a1-pg16.log`。
  - PG17：exit 0，`status=passed`、`errors=[]`；空库 347、幂等 0；基线 322 → 升级 25（336–360）、幂等 0；`ledger_checksums_verified=true`、`rls_tables=454`、RLS/策略/触发器/4 角色校验全部通过。证据：`a1-pg17.json`、`logs/a1-pg17.log`。
  - 本次结果绑定的候选（运行时刻工作树）：`scan 3027 files / source_sha256 4a47d36a6f31f40fa5dcfa77a37df8cd321eb7218dc134e91279fa0bbeb9e2e6 / migration_files 612 / migration_sha256 39ebd12af88d9d77303b7ab6f68d8773ca4a8de9e7482498769ea23d29e15dd4 / head e162cdf6dff33101187c64c6679cd95bc549dd5d`。此后并行修改会改变候选；最终冻结需重新计算并重跑绑定同一候选的门禁，禁止拼接不同候选报告。
- 隔离集群当前保持运行（端口 25731/25732 监听确认），供本轮后续与 OPT16 最终冻结复用；使用前确认未被其他运行占用，结束时只关闭本运行启动的进程。

**历史提交失败与当前本地结果的区别**：
- `e162cdf6` 历史提交不含上述未提交修复：`duty_roles.py` 无 future annotations，在 Python 3.11 导入即 `TypeError`（已用 3.11.15 实测复现）；CI 工作流的 3.11 兼容门禁步骤本身属于未提交修改，历史提交未运行该步骤；`formats.py` 的 `usedforsecurity=False` 与归档标识测试亦为工作树新增。
- 当前本地实跑结果：3.11 兼容门禁 exit 0（521 模块）、3.11 职责测试 8 passed、Prettier/Ruff/Bandit exit 0、OPT01 与相邻门禁回归 197 passed、隔离 PG16/17 空库+升级全部 passed。
- 远端 GitHub Actions 未触发（未获授权），因此不将本地通过表述为远端 CI 通过；历史文档如 `docs/TASKS0712_ACCEPTANCE_20261107.md` 已注明远端 Python 3.11 工作流未推送运行，本轮本地 3.11 实跑与该历史状态区分记录。

**未完成项 / 下一条具体命令**：
- 本包本地项未发现阻塞；OPT01 仍需在 OPT16 完成后对最终候选重跑全部必需门槛，并复核候选摘要一致、无跨候选拼接。下一条具体命令（最终冻结时执行，参数用最终候选实际路径）：
  ```bash
  RUN=tmp_test/fsc-opt/20261216-opt01-baseline
  git status --short && git diff --check
  .venv/Scripts/python.exe -c "import json; from scripts.release_candidate import candidate_fingerprint; print(json.dumps(candidate_fingerprint(), sort_keys=True))"
  $RUN/py311-venv/Scripts/python.exe scripts/check_python311_compat.py --require-python311
  .venv/Scripts/python.exe -m ruff check nexus_backend/app services/api_gateway scripts
  .venv/Scripts/python.exe -m ruff format --check nexus_backend/app services/api_gateway scripts
  npm.cmd run format:check
  .venv/Scripts/python.exe scripts/a1_postgres_upgrade_check.py --admin-config $RUN/admin-pg16.json --major 16 --out <new-pg16.json>
  .venv/Scripts/python.exe scripts/a1_postgres_upgrade_check.py --admin-config $RUN/admin-pg17.json --major 17 --out <new-pg17.json>
  ```
- 后续各包（OPT02–OPT16）由对应负责人按任务书七列要求在本台账追加，不在本包预填判定。

### OPT03 T+ 对账与记账权威切换（P1）

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | NOT_RUN（新增可空列迁移 `361_opt03_recon_source_freeze.sql` 未在隔离 PG16 实例执行；留待 OPT16 统一 PostgreSQL 验收） | NOT_RUN（同上） | NOT_RUN（前端类型/格式/ESLint 与 tplus 前端单测通过；未执行浏览器 E2E） | NOT_RUN（同桌面说明） | N/A（不连接真实 T+ 或税务服务；仅本地虚构数据） |

**阶段**：OPT03 本地实现与验证完成；未提交、未推送、未改变生产权威设置。

**本轮实际改动（仅本包范围，均未提交）**：
- `nexus_backend/migrations/sqlite/267_opt03_recon_source_freeze.sql`、`nexus_backend/migrations/postgres/361_opt03_recon_source_freeze.sql`（新增）：为 `tplus_recon_runs` 增加可空列 `freeze_version`、`frozen_at`、`source_scope_json`、`snapshot_fingerprint`；不补造历史记录（旧行保持 NULL）。
- `nexus_backend/app/tplus_recon/freshness.py`（新增）：冻结来源范围版本与稳定指纹（`FREEZE_VERSION=1`）、记账权威/对账 freshness 重算与过期冲突结构（`RECON_STALE`，动作 `rerun_recon` / 提示“重新对账”）。重算项包括：我方账簿快照（补记/冲销凭证、期初绑定指纹/期初余额行）、T+ 报表内容摘要与外部版本（最新运行版本）、T+ 期初迁移批次/版本/冻结指纹、报告摘要一致性、签认记录指纹。旧记录缺 `freeze_version/snapshot_fingerprint` 一律判定过期，不补造旧指纹。
- `nexus_backend/app/tplus_recon/service.py`：`create_run` 冻结来源范围（task/book/firm/company/scope、source_sha256/ledger_sha256/report_sha256、外部版本/批次号、内部绑定/期初指纹）并写入 `snapshot_fingerprint`；运行视图/任务详情返回 `freeze` 与 `freshness`；`signoff` 在写事务内重查当前账簿快照、期初与来源版本及复核权限，过期返回 409 `RECON_STALE` 与可办理的重新对账入口，历史签认保留、不自动调账。
- `nexus_backend/app/tplus_recon/gate.py`：月度对账在已独立签认后重新校验签认完整性与来源新鲜度；过期时新增 `stale_recon` 明细与第 4 项门禁 `stale_signed_recon`（不改变已有三项语义），阻断停用 T+ 记账。
- `nexus_backend/app/tplus/service.py`：`switch_authority` 在同一写事务内对过期签认给出 409 `RECON_STALE` 冲突提示（包含任务 `scope_key`、任务 ID 与“重新对账”入口；其余检查失败仍为 `DEACTIVATION_BLOCKED`），不自动调账、不修改生产权威设置。
- `src/tplus-types.ts`、`src/TplusWorkbench.tsx`：对账详情显示冻结指纹/来源范围说明、过期警示条与“重新对账（前往重新对账入口）”按钮；区分最新签认与历史签认保留提示；门禁面板展示已过期月度对账列表。
- `nexus_backend/tests/test_d5_tplus_recon.py`：新增 7 个 OPT03 回归/失败场景测试（签认前补记第二张凭证、签认后补记与红字冲销复核、外部报表版本变化与不重新签认、总额相同明细不同、期初修订（T+ 期初迁移新批次/新版本与内部期初绑定修订）、跨法人隔离与权限撤销/失效、历史无指纹记录不补造、切换/签认与过账并发重查）。同时修正既有测试中 4 处缺失的 `ReconRunCreate` 导入。

**已实跑命令与结果**：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT03 + D5 全量测试 | `python -m pytest tests/test_d5_tplus_recon.py -q` | exit 0；13 passed（6 既有 + 7 新增） |
| 相邻 T+ 回归 | `python -m pytest tests/test_d1d3_tplus.py tests/test_d2_tplus_opening.py -q` | test_d1d3_tplus 全部通过；test_d2_tplus_opening 11 passed / 1 failed（`test_http_tplus_opening_routes`：`TestClient.__init__() got an unexpected keyword argument 'client'`，为环境 httpx/starlette 版本差异，与 OPT03 改动无关） |
| Ruff check / format | `python -m ruff check app/tplus_recon app/tplus/service.py tests/test_d5_tplus_recon.py`、`ruff format --check` | exit 0；All checks passed / 9 files already formatted |
| 前端类型检查 | `npm.cmd run typecheck` | exit 0 |
| 前端格式 / ESLint | `npx prettier --check src/TplusWorkbench.tsx src/tplus-types.ts`、`npx eslint src/TplusWorkbench.tsx src/tplus-types.ts` | exit 0 |
| 前端 T+ 单测 | `npx vitest run src/tplus.test.ts` | exit 0；11 passed |

**未完成项 / 下一条具体命令**：
- 本包本地 SQLite 与前端验证通过；PostgreSQL 16/17 与浏览器 E2E、最终候选统一冻结留待 OPT16（需对最终候选重跑并绑定同一候选摘要）。PG 迁移 `361_opt03_recon_source_freeze.sql` 与 SQLite 迁移 `267_opt03_recon_source_freeze.sql` 仅新增可空列，未执行历史数据回填。

### OPT06 集团合并来源与复核（P1）

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | PASS（隔离 PG16.15；空库迁移与旧库升级均通过：含新增 `363_opt06_workpaper_freeze.sql`；证据 `tmp_test/fsc-opt/20261216-opt06-workpaper/a1-pg16.json`，status=passed、errors=[]） | PASS（隔离 PG17.11；同空库与升级路径通过；证据 `tmp_test/fsc-opt/20261216-opt06-workpaper/a1-pg17.json`，status=passed、errors=[]） | NOT_RUN（前端类型检查、Prettier、ESLint 与新增组渲染单测通过；浏览器 E2E 留待 OPT16 统一验收） | NOT_RUN（同桌面说明） | N/A（仅本地虚构数据，不接真实服务） |

**阶段**：OPT06 本地实现与验证完成；未提交、未推送、未部署，不自动调账、不改变生产权威设置。

**本轮实际改动（仅本包范围，均未提交）**：
- `nexus_backend/migrations/sqlite/269_opt06_workpaper_freeze.sql`、`nexus_backend/migrations/postgres/363_opt06_workpaper_freeze.sql`（新增）：为 `group_consolidation_workpapers` 增加冻结列 `freeze_version`、`frozen_at`、`manifest_json`、`manifest_sha256` 与发布列 `publish_note`、`published_by`、`published_at`（可空，不补造历史底稿）；SQLite 触发器与 PG 触发器/函数禁止回填历史冻结列并约束冻结后不可篡改、仅复核通过且未失效的底稿可发布。
- `nexus_backend/app/group_consolidation/service.py`：新增底稿冻结来源清单（`freeze_version=1`，含合并范围版本/摘要、映射版本、成员报表版本与复核人、已批准调整、排除调整、来源凭证、纳入成员账簿摘要、完整性 included/excluded、稳定 `manifest_sha256`）；生成/复核/发布/导出均在写事务内按当前范围、映射、报表版本、调整及来源凭证（红冲/补记）重算 freshness，失效返回 409 `WORKPAPER_STALE` 并给出差异原因、责任人（范围/映射版本创建人、报表复核人、调整编制/复核人、红冲过账人）与“重新生成底稿”入口（`regenerate_workpaper` 步骤）；历史无冻结字段底稿判定 `legacy`（`WORKPAPER_UNFROZEN`，不补造旧指纹，review/publish/export 返回 409）；新增 `publish_workpaper`、`export_workpaper`、`get_workpaper_summary`、`get_workpaper_entity`、`get_workpaper_report_original`、`get_workpaper_voucher_original`，分别鉴权汇总/明细/原件下载（原件按账簿与公司角色双重校验、跨法人拒绝）；范围不完整时 `scope_complete=false`、`full_group=false` 并在 `disclaimer`/`report_label`/底稿 `notes.completeness` 明确“不代表全集团”；移出成员的既有调整以 `member_out_of_scope` 留痕排除并触发旧稿失效；来源凭证红冲以 `source_voucher_reversed` 排除；补记第二张凭证以 `source_voucher_changed` 触发失效；不自动生成凭证。
- `nexus_backend/app/group_consolidation/models.py`、`nexus_backend/app/group_consolidation/router.py`：新增 `PublishRequest`（`expected_version` 严格校验），新增发布、导出、汇总、成员明细、报表原件、凭证原件路由，并把 HTTP 权限/冲突错误映射为 403/404/409。
- `src/group-consolidation.tsx`（新增）：集团合并来源与复核面板：选择集团/期间、列出底稿版本、查看冻结摘要、freshness 状态、失效原因/责任人/明细、完整性警示与“重新生成底稿”入口、分别鉴权说明、发布（需复核通过且来源有效）/导出操作。
- `src/FirmInsights.tsx`：在合并底稿面板后挂载 `GroupConsolidationPanel`。
- `src/group-consolidation.render.test.ts`（新增）：渲染单测覆盖新鲜完整底稿的全集团口径/冻结摘要/汇总、失效底稿的差异责任人与重新生成入口及发布导出禁用、历史未冻结底稿不补造提示。
- `nexus_backend/tests/test_h4_group_consolidation.py`：新增 OPT06 测试共 8 个（含新增 `test_opt06_removed_member_historical_adjustment_is_excluded_and_old_workpaper_invalidated`）：范围/映射/报表版本/调整/来源凭证变更致旧稿失效、总额相同明细不同、跨法人越权下钻原件隔离、复核/发布/导出鉴权与同人复核、历史底稿不补造、并发复核与重生成、移出成员历史调整排除；并修正测试中 `documents` 表名引用为 `accounting_documents`、报表 v2 命令 `expected_version=2`、发布/导出拒绝场景的断言。

**已实跑命令与结果**：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT06 + H4 全量测试 | `cd nexus_backend && python -m pytest tests/test_h4_group_consolidation.py -q` | exit 0；13 passed（含新增 8 个 OPT06 测试；ruff 格式化后复跑仍 13 passed） |
| Ruff check / format | `cd nexus_backend && ruff check app/group_consolidation tests/test_h4_group_consolidation.py && ruff format --check app/group_consolidation tests/test_h4_group_consolidation.py` | exit 0；All checks passed / 5 files already formatted |
| 前端渲染单测 | `npx vitest run src/group-consolidation.render.test.ts` | exit 0；3 passed |
| 前端 ESLint / 类型检查 / Prettier | `npx eslint src/group-consolidation.tsx src/group-consolidation.render.test.ts src/FirmInsights.tsx`、`npx tsc -p tsconfig.app.json --noEmit`、`npx prettier --check ...` | 均 exit 0 |
| PG16/PG17 迁移升级检查 | `python scripts/a1_postgres_upgrade_check.py --major 16/17`（隔离库，见证据 JSON） | 均 passed、errors=[]（空库迁移与旧库升级 336–364（含本包 `363`）；幂等校验通过） |
| 空白检查 | `git diff --check` | exit 0 |

**未完成项 / 下一条具体命令**：
- 本包已完成本地后端、前端单测、隔离 PG16/17 迁移验证；浏览器 E2E 与桌面/手机端人工验收留待 OPT16 统一冻结候选时执行（需绑定最终候选摘要重跑）。
- 后续命令（OPT16）：对最终候选重跑 `python -m pytest tests/test_h4_group_consolidation.py -q` 及台账第 24 行冻结命令并核对候选摘要一致。

### OPT04 演练与正式账套隔离（P0，依赖 OPT01）

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | PASS（隔离 PG16.15；空库迁移 351 个、旧库升级 336–364（含新增 `364_opt04_book_rehearsal_isolation.sql`）且幂等通过；证据 `tmp_test/fsc-opt/20261216-opt04-rehearsal/pg16.json`，status=passed、errors=[]） | PASS（隔离 PG17.11；同空库与升级路径通过；证据 `tmp_test/fsc-opt/20261216-opt04-rehearsal/pg17.json`，status=passed、errors=[]） | NOT_RUN（工资入口用途徽标/演练提示/只读盘点已完成渲染单测、tsc、ESLint、Prettier；浏览器 E2E 与人工验收留待 OPT16） | NOT_RUN（同桌面说明） | N/A（仅本地虚构数据与隔离 PG，不接真实服务、不连接生产库） |

**阶段**：OPT04 本地实现与验证完成；未提交、未推送、未部署，不修改历史已入账数据。

**本轮实际改动（仅本包范围，均未提交）**：
- 新增 `nexus_backend/app/accounting/purpose.py`：服务端可信环境判定（`ACCOUNTING_ENV`/`APP_ENV`/`ENV`/`ENVIRONMENT`，生产环境禁止演练账套与合成工资链路）、账套用途归一化（仅显式 `rehearsal` 视为演练，其余包括未知/历史默认按正式处理）、来源谱系判定（`payroll:` 命令前缀、`manual_review_requests` 与 `payroll_voucher_links`/`vouchers` 关联）、审批/过账/出表/归档/交付/导出统一门禁函数与中文 409 指引。
- 新增迁移 `nexus_backend/migrations/sqlite/270_opt04_book_rehearsal_isolation.sql`、`nexus_backend/migrations/postgres/364_opt04_book_rehearsal_isolation.sql`：`books.purpose TEXT NOT NULL DEFAULT 'formal'` 且 CHECK 仅允许 `formal`/`rehearsal`；历史账套默认正式、不伪造演练标识。
- `nexus_backend/app/accounting/models.py`、`app/accounting/service.py`：`BookCreate.purpose` 仅创建时受控写入（`Literal["formal","rehearsal"]`，extra=forbid，不允许客户端更新绕过）；账簿摘要、工作台、账簿列表与导出的 `purpose`/`rehearsal`/只读标记返回；正式账套含合成工资谱系时拒绝导出；演练账套导出文件加 `rehearsal-` 前缀、CSV 追加「数据性质=演练数据（不可作为正式账务）」列，并持久化 `rehearsal/purpose`。
- `nexus_backend/app/ledgers/service.py`：长期账套开新期间账套时继承来源账套用途（SQLite 插入与 PostgreSQL `ledger_create_period` 调用后同步用途）。
- `nexus_backend/app/payroll/service.py`、`app/payroll/router.py`：合成工资政策、项目、员工、批次生成/复核、支付登记、凭证关联写入均经 `require_rehearsal` 服务端校验（权限/范围检查优先，正式账套返回 409）；新增只读盘点接口 `GET /api/payroll/inventory?book_id=...`，返回历史工资凭证/申请/链接计数与明细、账套用途、生产环境标记、既有合成标记与人工纠错路径说明，不写业务数据。
- `nexus_backend/app/posting/manual_review.py`、`app/posting/service.py`：准备阶段禁止伪造 `payroll:` 前缀进入正式账套；审批、直接过账、`post_manual` 均按真实账套当前用途与服务端环境复核工资谱系（旧申请直调审批/过账亦被 409 拒绝）；申请视图返回 `synthetic_lineage`/`lineage_blocked`/`blocked`；仅允许撤回未批准申请，不修改历史已入账凭证。
- `nexus_backend/app/reports/service.py`：演练账套与含合成工资谱系账套附加试算原因，报表视图/列表/复核/发布/导出均阻断正式出表。
- `nexus_backend/app/archive/service.py`、`app/delivery/monthly_package.py`、`app/delivery/service.py`：归档与月度交付包就绪检查增加 `rehearsal_book`/`synthetic_payroll_lineage` 阻断项，创建接口 409；既有历史归档/交付记录只读返回用途与只读标记。
- `nexus_backend/app/batch_ops/service.py`：批量导出与批量交付包预览对演练账套、含合成谱系账套条目标记 `blocked`，worker 实际执行返回 `skipped` 且不产生导出或交付包；月结开账套批量路径沿用账套用途继承与门禁。
- `src/types.ts`、`src/payroll-types.ts`、`src/PayrollWorkbench.tsx`、`src/payroll.css`、`src/h1-payroll.test.ts`：工资入口显示账套用途徽标（正式/演练）、演练与正式边界提示、历史合成工资只读盘点面板；正式账套隐藏/禁用需要写演练数据的操作并给出手工协助说明；新增渲染单测锁定正式/演练/未知用途行为。
- `nexus_backend/tests/test_opt04_rehearsal_isolation.py`（新增）：4 个测试覆盖用途契约与正式/未知账套拒绝（含生产环境、策略/项目/员工/批次/支付校验）、演练链路标记及切换正式后历史只读盘点与凭证/审批/过账/报表/归档/交付/批量 worker 门禁、HTTP 伪造客户端标记（`purpose`/`is_rehearsal`/环境/`data_basis`/伪造请求头）拒绝且不产生数据、演练导出标识与正式正常导出无回归。`nexus_backend/tests/test_h1_payroll.py` 既有 4 个工资测试改在显式演练标记账套中运行（仅测试夹具通过 SQL 标注为预置演练账套，验证隔离后演练链路仍完整可跑）。

**先验复现与失败路径**：
- 仅含合成员工的工资数据在无演练标识（正式/历史未知）账套中不再能生成政策、员工、批次或凭证；旧已存在申请在正式账套上直调审批/过账被 409 拒绝且状态与凭证数不变（由 `test_rehearsal_chain_marked_then_formal_history_read_only_and_gated` 以“演练账套中准备申请→改为正式账套”模拟历史账套路径验证）。
- 伪造客户端标记被拒绝：HTTP 请求体附加 `purpose`/`is_rehearsal`/环境/`data_basis: "real"` → 422；`BookCreate(purpose=未知值)` → 422；伪造 `X-Accounting-Purpose` 等请求头无效；生产环境变量下演练账套创建与所有工资写操作、工资谱系审批/过账均 409。
- 演练账套完整链路（政策→员工/项目→批次→复核→凭证关联→独立复核→过账→报表/导出/归档/交付/批量）均被标识为演练且正式输出链路拒绝；历史已入账记录只读盘点不变，可走普通手工凭证人工纠错。

**已实跑命令与结果**：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT04 隔离测试 | `python -m pytest tests/test_opt04_rehearsal_isolation.py -q -W ignore`（在 `nexus_backend`） | exit 0；4 passed |
| 相邻回归（工资/报表/归档/交付/批量/发布门禁等 13 个文件） | `python -m pytest tests/test_opt04_rehearsal_isolation.py tests/test_h1_payroll.py tests/test_plt02_five_synthetic_policies.py tests/test_d4_voucher_archive.py tests/test_monthly_delivery_package.py tests/test_dcp06_review_export.py tests/test_monthly_batch.py tests/test_batch_operations.py tests/test_dcp04_batch_control.py tests/test_h3_archive_compliance.py tests/test_opt02_funding_sources.py tests/test_p0_03_report_export.py tests/test_p0_report_atomic_review.py -q` | exit 0；77 passed（470.87s；日志 `tmp_test/opt04-regressions.log`） |
| Ruff check / format | `python -m ruff check` 与 `ruff format --check`（15 个改动后端文件） | exit 0；All checks passed / 15 files already formatted |
| 前端单测 | `npx vitest run src/h1-payroll.test.ts` | exit 0；8 passed |
| 前端类型 / Lint / 格式 | `npx tsc -p tsconfig.app.json --noEmit`、`npx eslint src/PayrollWorkbench.tsx src/payroll-types.ts src/types.ts src/h1-payroll.test.ts`、`npx prettier --check ...` | 均 exit 0 |
| PG16/PG17 迁移升级检查 | `python scripts/a1_postgres_upgrade_check.py --admin-config tmp_test/fsc-opt/20261216-opt01-baseline/admin-pg16.json --major 16 --out tmp_test/fsc-opt/20261216-opt04-rehearsal/pg16.json`（PG17 同理 port 25732） | 均 exit 0、passed、errors=[]（空库 351 迁移；旧库升级 336–364；幂等 0） |
| 空白检查 | `git diff --check` | exit 0 |

**未完成项 / 下一条具体命令**：
- 桌面/手机真实浏览器与多角色实拍验收、最终候选统一冻结留待 OPT16；需对最终候选重跑 `python -m pytest tests/test_opt04_rehearsal_isolation.py tests/test_h1_payroll.py -q`、上述前端命令与 PG16/17 检查，并核对候选摘要一致。
- 不改写历史迁移/历史账套数据；未提交、未推送、未部署。

### OPT02 付款来源、显式资金授权与防重复付款（P0）

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | PASS（隔离 PG16.15；空库应用 351 个迁移、旧库升级 336–364（含新增 `362_opt02_funding_sources.sql`）且幂等校验通过；证据 `tmp_test/fsc-opt/20261216-opt02-funding/a1-pg16.json`，status=passed、errors=[]） | PASS（隔离 PG17.11；同空库与升级路径通过；证据 `tmp_test/fsc-opt/20261216-opt02-funding/a1-pg17.json`，status=passed、errors=[]） | NOT_RUN（已完成前端单测、tsc、ESLint、Prettier；真实浏览器 E2E 与桌面人工验收留待 OPT16 对最终候选统一执行） | NOT_RUN（同桌面说明；手机真实浏览器验收留待 OPT16） | N/A（仅本地虚构数据与隔离 PG，不接真实服务、不连接生产库） |

**阶段**：OPT02 本地实现与验证完成；未提交、未推送、未部署。复用并复核了 payments 工程师遗留的迁移、`treasury/funding.py`、权限口径与部分服务改动，并补齐了此前未落盘的 `PaymentService` 资金来源创建/提交链路、台账导入来源处理、connector 回写、路由注册、测试、前端页面与台账。

**本轮实际改动（仅本包范围，均未提交）**：
- 迁移 `nexus_backend/migrations/postgres/362_opt02_funding_sources.sql`、`nexus_backend/migrations/sqlite/268_opt02_funding_sources.sql`（复核并纳入验证）：新增 `payment_sources`、`book_funding_policies`、`book_funding_authorizations`、`payment_ledger_entries.funding_source_id`/`payment_orders.funding_source_id`，含 RLS、company_write_table_guard、来源围栏、显式资金授权、已付来源不可重开及“制单≠审批”触发器。
- 新增 `nexus_backend/app/treasury/funding.py`、`nexus_backend/app/treasury/funding_router.py`：`FundingService` 提供资金策略读取/设置、显式资金授权 grant/revoke、人工复核 review_source、结算登记 record_settlement、影响只读盘点 impact；`stable_source_key` 区分银行流水与 OA 单号；`apply_ledger_source` 将付款台账来源落到统一来源；`source_view`/`reserved_cents`/`audit_funding` 供台账与审计使用。
- `nexus_backend/app/accounting/access.py`：账套权限读取 `funding_mode`、制单人/审批人及资金角色，去除 `base_edit→pay`、`review/delegated→approve_payment` 隐含授权；legacy 模式用 `cashier/funds_operator` + `treasury_approver`，explicit 模式用 `payment_maker` + `payment_approver`。同步更新 `tests/test_directory.py`、`tests/test_b05_payment_roles.py`、`tests/test_b7_duty_roles.py` 断言与夹具。
- `nexus_backend/app/accounting/duty_roles.py`：角色描述/能力改为显式资金授权口径（`funds_operator` 去 `pay`、`review_supervisor` 去 `approve_payment`），新增 `FUNDING_LABELS`、`separation_rules`、矩阵 `funding` 段与 `users[].funding_roles`。
- `nexus_backend/app/treasury/service.py`：`PaymentService.create` 支持 `funding_source_id`，内部拆出 `create_in_tx`/`submit_in_tx`；显式账套必须来源+授权，legacy 无来源同收款人+金额命中已付来源拒 409；来源必须 payable+unpaid/partial、无 bank_unknown、`amount ≤ approved - paid - reserved`，账号为空或占位拒 422；审批复查来源与权限；advance succeeded 回写来源 paid/settlement。
- `nexus_backend/app/documents/payment_ledger.py`：付款台账导入调 `apply_ledger_source`；`create_payment_order` 单事务校验来源与幂等键恢复并调 `create_in_tx`/`submit_in_tx`；已付来源禁止再次发起付款；`create_document` 仍允许已付来源记账（不重开付款）。
- `nexus_backend/app/connectors/business.py`：OA 付款 connector 按 `oa_approval:{approval_no}` / `oa_payment:{payment_no}` 登记 `already_paid`/`paid` 来源，避免导入绕过来源围栏。
- `nexus_backend/app/main.py`：注册资金策略/来源/授权/影响盘点路由。
- `nexus_backend/tests/test_opt02_funding_sources.py`（新增）：覆盖来源键、账号缺失/占位 422、legacy 已付拦截、跨期/超额、显式策略与授权、部分付款、未知来源、成功回写、影响只读盘点、数据库触发器、并发与 HTTP 完整流程。
- `nexus_backend/tests/taxi_golden_sample.py`：随显式资金策略与 OA 来源登记口径同步更新金样例夹具（补齐 OA 快照/付款台账导入路径）；`scripts/taxi_golden_sample.py` 仅格式调整。
- `src/DutyRolePanel.tsx`：职责矩阵展示资金角色列并新增 `FundingPolicyAdmin`（资金策略切换、显式资金授权、影响只读盘点，无管理权限时只读隐藏写操作）。
- `src/LedgersWorkbench.tsx`：新增 `PaymentOrderFundingGate`/`paymentOrderFundingGate` 前端门禁（显式账套无来源阻断；已付来源禁止再次发起付款；人工复核/关闭/未审批/无余额阻断），新增 `PaymentFundingPanel` 展示策略与来源列表、人工复核、登记已付/退款结算；`PaymentPanel` 接入策略/来源接口并在台账行与详情展示资金来源、结算状态与阻断原因。
- `src/funding-frontend.test.ts`（新增）：8 个前端单测覆盖门禁纯函数、资金来源/策略渲染与职责矩阵展示。

**先验复现与失败路径**：新测试初跑出现 2 个失败（资金策略/授权与台账导入边界），修复后全通过；现金/历史兼容账套无来源付款命中已付来源拒 409、已付来源不可再次制单/重开、显式账套无来源/无授权拒绝、账号空或占位 422、`amount > approved - paid - reserved` 拒绝、非审批人审批拒绝等路径由后端测试锁定；数据库层触发器直接拒绝更新/绕过。

**已实跑命令与结果**：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT02 后端定向测试（含相邻权限/目录回归） | `cd nexus_backend && ../.venv/Scripts/python.exe -m pytest tests/test_opt02_funding_sources.py tests/test_b05_payment_roles.py tests/test_b7_duty_roles.py tests/test_directory.py -q` | exit 0；44 passed, 1 warning（日志 `tmp_test/fsc-opt/20261216-opt02-funding/backend-pytest.log`） |
| OPT02 资金测试（复跑） | `cd nexus_backend && ../.venv/Scripts/python.exe -m pytest tests/test_opt02_funding_sources.py tests/test_admin_derived_permissions.py -q` | 19 passed, 7 skipped（日志输出见阶段记录） |
| Ruff check / format | `ruff check` 与 `ruff format --check`（10 个 OPT02 后端文件） | exit 0；All checks passed / 10 files already formatted；修复 2 处未使用导入并格式化 8 个文件 |
| 前端 Prettier / 类型 / ESLint | `npx prettier --check src/DutyRolePanel.tsx src/LedgersWorkbench.tsx src/funding-frontend.test.ts`、`npx tsc -p tsconfig.app.json --noEmit`、`npx eslint ...` | 均 exit 0（日志 `tmp_test/fsc-opt/20261216-opt02-funding/frontend-checks.log`） |
| 前端定向单测 | `npx vitest run src/funding-frontend.test.ts src/duty-roles.test.ts src/ledgers-workbench.test.ts` | exit 0；3 files / 22 tests passed |
| PG16/PG17 迁移升级检查 | `python scripts/a1_postgres_upgrade_check.py --admin-config tmp_test/fsc-opt/20261216-opt01-baseline/admin-pg16.json --major 16 --out tmp_test/fsc-opt/20261216-opt02-funding/a1-pg16.json`（PG17 用 `admin-pg17.json` 与 `a1-pg17.json`） | 均 exit 0、status=passed、errors=[]（空库 351 迁移；旧库升级 336–364，含 362） |
| 空白检查 | `git diff --check` | exit 0（日志 `tmp_test/fsc-opt/20261216-opt02-funding/diff-status.log`） |

**未完成项 / 下一条具体命令**：
- 真实浏览器桌面/手机 E2E 与多角色实拍验收留待 OPT16 对最终冻结候选执行；本包页面已有前端单测、SSR 断言、tsc、ESLint、Prettier 覆盖。
- OPT16 冻结后需重跑：`cd nexus_backend && python -m pytest tests/test_opt02_funding_sources.py tests/test_b05_payment_roles.py tests/test_b7_duty_roles.py tests/test_directory.py -q`、`npx vitest run src/funding-frontend.test.ts src/duty-roles.test.ts src/ledgers-workbench.test.ts`、PG16/17 升级检查并核对候选摘要。
- 不改写历史迁移/历史账套数据；未提交、未推送、未部署。

## OPT05 真实工时、直通率与试点判定（v2 样本/工时/证据核验）

**状态**：本地实现与验证通过；真实客户试点仍阻塞（无客户授权/真实数据/签认，未伪造，不产出达标或扩面结论）。未提交、未推送、未部署。

**改动范围**：
- `nexus_backend/app/exception_pool/metrics.py`（本包修改）：B8/B9 自动化指标 v2 口径——按公司/账套/期间/流程版本/样本唯一标识核算，拆分自动处理、一次通过、正式完成、自动直通、异常、人工改动、驳回；流程历时与有效工时分开（在现行展示/API 中返回各口径分子、分母与来源元数据及统计窗口/更新时间）；无数据时返回空值/零分母而非伪造百分比；支持 `book_id`/`document_type` 过滤。
- `nexus_backend/app/exception_pool/router.py`（本包修改）：`build_automation_metrics_router` 的 overview 路由增加 `book_id`、`document_type` 查询参数并传入指标聚合。
- `nexus_backend/tests/test_b8_b9_exception_pool_metrics.py`（本包修改）：补充分母为空、分母为零、样本去重、手工全程录入不计自动直通、拆分一致性与筛选口径等回归断言。
- `src/ExceptionPoolWorkbench.tsx`（本包修改）：`AutomationMetricsReport` 展示口径版本、统计窗口/as_of/更新时间、范围内单据计数（自动处理/一次通过/正式完成/自动直通/异常/人工改动/驳回）与 7 个比率卡片（含分子、分母、来源/证据行）；明确提示“人工全程录入即使零驳回也不计自动直通”；保留 `AutomationMetricsPanel` 及 `metricsQuery` 的 `book_id`/`period`/`from`/`to` 筛选。
- `src/b8-b9-exception-pool.test.ts`（本包修改）：前端单测覆盖上述指标展示、分子/分母/来源渲染与筛选查询。
- `scripts/f4_pilot_gate.py`：v2 核算口径——按公司/账套/流程版本/期间分组，样本唯一标识去重，拆分自动处理/一次通过/正式完成/异常/人工改动/驳回（直通仅计系统自动+一次通过+正式完成+无异常/人工改动/驳回；手工零驳回不计自动直通）；流程历时（submitted_at→approved_at）与事件流有效工时分离（排除 wait_*/空闲/后台，扣除并行重叠，包含 mandatory_review，隔夜等待不计）；输出分子/分母/值的来源与 updated_at；单月仅输出 `single_month_observation_only`，连续双月才允许扩面建议；拒绝分母空/零、0/100 填 90%、NaN/Infinity、基线与试点同月、非连续/未来/超 2 月、重复指标/样本/证据引用/sha、混合法人账套、错误授权、手填 authorized_real 无独立证据、缺列 schema、合成来源；默认模板入口 blocked（exit 2）。
- `docs/pilot/templates/f4_pilot_metrics.csv` 表头扩展；新增仅表头模板 `f4_pilot_scope.csv`、`f4_pilot_samples.csv`、`f4_pilot_worktime_events.csv`、`f4_pilot_evidence_manifest.csv`（0 数据行）。
- `nexus_backend/tests/test_f4_taxi_pilot_kit.py`：21 个测试覆盖上述失败、拒绝、阻塞、决策分支、CLI 与文档契约（TEST-FIXTURE 合成夹具仅用于单测）。
- `docs/pilot/F4_TAXI_PILOT_KIT.md`、`docs/F4_TAXI_PILOT_EVALUATION_20261216.md`：更新 v2 口径、新模板、失败场景与本地验证记录。

**既有复用（非本包改动）**：
- `nexus_backend/app/automation/rules.py`、`nexus_backend/app/automation/service.py`、`src/AutomationWorkbench.tsx`、`src/automation-types.ts` 的工作树改动时间为 15:17–15:18（早于本包 17:25 启动），由其他并行成员完成，本包未修改，仅在本地验证中复用其指标字段/前端展示改动。
- `nexus_backend/app/exception_pool/models.py`、`router.py` 其余部分、`service.py` 的格式/无关改动非本包范围；本包仅修改 `router.py` 中 overview 的 `book_id`/`document_type` 两处参数透传。

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | N/A（本包无迁移/数据库变更） | N/A（本包无迁移/数据库变更） | N/A（本包无桌面交互变更） | N/A（本包无移动端交互变更） | N/A（未获授权，无真实客户数据；正式入口保持 blocked） |

**已实跑命令与结果**：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT05 定向测试 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_f4_taxi_pilot_kit.py -q` | exit 0；21 passed（日志 `tmp_test/fsc-opt/20261216-opt05-metrics/pytest-f4.log`） |
| 相邻指标回归 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_b8_b9_exception_pool_metrics.py -q` | exit 0（与 OPT05 联跑 31 passed） |
| 后端指标回归（含 F4 联跑） | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_f4_taxi_pilot_kit.py nexus_backend/tests/test_b8_b9_exception_pool_metrics.py -q` | exit 0；31 passed, 1 warning（F4 21 passed；其余指标回归 10 passed） |
| 前端指标单测 | `npx vitest run src/b8-b9-exception-pool.test.ts` | exit 0；1 file / 11 tests passed |
| 相邻自动化前端回归 | `npx vitest run src/automation.test.ts src/queue-automation-helpers.test.ts` | exit 0；2 files / 7 tests passed |
| 前端类型 / ESLint | `npx tsc -p tsconfig.app.json --noEmit`；`npx eslint src/ExceptionPoolWorkbench.tsx src/AutomationWorkbench.tsx src/automation-types.ts src/b8-b9-exception-pool.test.ts` | 均 exit 0 |
| 默认正式入口 | `.venv/Scripts/python.exe scripts/f4_pilot_gate.py` | exit 2；status=blocked、decision=null、blocked_reasons 4 类（18 项输入缺失/3 签认/9 阈值/指标缺失；输出归档 `tmp_test/fsc-opt/20261216-opt05-metrics/f4-default.json`） |
| Ruff | `.venv/Scripts/python.exe -m ruff check scripts/f4_pilot_gate.py nexus_backend/app/exception_pool/metrics.py nexus_backend/tests/test_f4_taxi_pilot_kit.py nexus_backend/tests/test_b8_b9_exception_pool_metrics.py` 与 `ruff format` | exit 0；All checks passed；相关文件已格式化 |
| 空白检查 | `git diff --check` | exit 0（仅既有文件的 CRLF 自动转换提示） |

**未完成项 / 下一条具体命令**：
- 真实客户授权、真实样本/工时事件/证据/签认到位后，按 `docs/pilot/F4_TAXI_PILOT_KIT.md` 采集并运行 `python scripts/f4_pilot_gate.py --scope ... --samples ... --worktime ... --evidence ...`；在此之前保持 blocked。
- 本包无数据库迁移/后端服务启动/真实浏览器桌面与手机 E2E；真实浏览器验收留待 OPT16 对最终冻结候选执行。PG16/PG17 列为 N/A（本包仅纯函数指标聚合与本地门禁脚本，不涉及迁移/持久层）。
- 历史 B8/B9 指标口径与既有功能保持兼容；不修改历史账套/审计数据。

### OPT05 邻接 E2E 修复补记：B8/B9 指标卡 v2 与异常池跨用例数据隔离（t18，2026-12-16 20:55）

**范围**：仅修改 `e2e/b8-b9-exception-pool.spec.ts`；未改产品代码、未放宽或删除既有安全断言、未提交/推送/部署。

**复现与根因（先复现再定位）**：
- 独立复现（`E2E_WEB_PORT=18280 E2E_API_PORT=18200 npx playwright test e2e/b8-b9-exception-pool.spec.ts --reporter=line`）：exit 1；失败点为旧断言 `toHaveCount(5)` 期望 5 张 `.ep-metric-card`、实际 11 张（OPT05 v2 已扩充为 7 个比率卡 + 流程历时 + 有效工时 + 待处理量 + 超时数）；日志 `tmp_test/fsc-opt/20261216-opt05-e2e/b8b9-solo-before.log`。
- 联合复现（`e2e/b4-documents-workbench.spec.ts e2e/b8-b9-exception-pool.spec.ts`）：exit 1；B4 两项 passed，B8/B9 在旧断言「未解决 1」处失败，实际为「共 2 项 · 未解决 2 · 已超期 0 · 分派给我 0」。查该次隔离 E2E 临时 SQLite 的 `exception_pool_items`：2 条记录均属同一 `company_id` 与同一默认账套 `book_id`（b4 登记的异常来源单据与 b8-b9 新建单据在同一次同步时一并导入），属于同库前置用例遗留数据，并非跨企业/跨账套隔离或计数缺陷（服务端列表按公司/账套范围过滤，前端只原样展示服务端返回值）。同时发现旧断言已过期：`人工处理分钟` 卡拆为流程历时/有效工时两张卡，口径定义旧文案「统计窗口内提交且未经驳回」已随 v2 口径删除。日志 `tmp_test/fsc-opt/20261216-opt05-e2e/b4-b8b9-before.log`；Playwright 错误上下文 `test-results/b8-b9-exception-pool-*/error-context.md`。

**测试修复（保持甚至加强严格断言）**：
- 异常池计数：不再假设池内只有本用例数据。进入异常池后先同步来源并记录当前账套基线（total/open/overdue/mine），同时读取账套选择器中另一企业（公司名不同）的账套基线；本用例新建单据同步后只断言相对基线的精确增量（total+1、open+1），人工登记超时异常后断言精确增量（total+1、open+1、overdue+1），并在重新打开异常后等待列表计数回到同步后的稳定值。
- 跨企业/跨账套隔离：切到另一企业账套后断言本用例单据异常与人工异常均不可见且四项计数严格等于该账套基线；切回原账套后两条异常仍可见。
- 指标卡：`.ep-metric-card` 严格断言 11 张及依次的标题数组（自动直通率、自动处理率（至强制复核前）、一次通过率、正式完成率、异常率、人工改动率、驳回率、流程历时（分钟）、有效工时（分钟）、待处理量、超时数）；前 7 张逐卡断言「分子 N / 分母 M」、来源：、更新时间：且不含 NaN/Infinity/undefined；流程历时断言覆盖说明与“含等待与隔夜，不等同人工有效工时”；有效工时断言无事件/证据时留空文案与来源 `worktime_samples`、更新时间 `—`；待处理量/超时数解析展示数值并严格等于当前异常池未解决/已超期计数；口径定义表核对全部 11 个指标名称与五段关键口径文案；清空期间后仍断言 11 张卡、期间：全部且首卡含分子/分母。
- 期间联跑中发现的时序问题：重开异常后立即读取计数可能读到刷新前的旧值，已改为等待行状态为「待处理」并轮询 `open` 回到同步后的值后再取 `beforeManual`（修复前联合运行 1 failed：期望 open 2 实际 3；日志 `b4-b8b9-after.log`）。

**最终实跑结果**：
| 检查 | 命令摘要 | 结果 |
|---|---|---|
| B8/B9 单独复跑 | `E2E_WEB_PORT=18280 E2E_API_PORT=18200 npx playwright test e2e/b8-b9-exception-pool.spec.ts --reporter=line` | exit 0；1 passed（49.3s）；日志 `tmp_test/fsc-opt/20261216-opt05-e2e/b8b9-solo-final.log`（前一版 51.6s 单独通过见 `b8b9-solo-after2.log`） |
| B4 + B8/B9 联合复跑 | `E2E_WEB_PORT=18280 E2E_API_PORT=18200 npx playwright test e2e/b4-documents-workbench.spec.ts e2e/b8-b9-exception-pool.spec.ts --reporter=line` | exit 0；3 passed（1.5m；B4 2 + B8/B9 1）；日志 `tmp_test/fsc-opt/20261216-opt05-e2e/b4-b8b9-after2.log` |
| 前端指标单测 | `npx vitest run src/b8-b9-exception-pool.test.ts` | exit 0；1 file / 11 tests passed；日志 `tmp_test/fsc-opt/20261216-opt05-e2e/vitest-b8b9.log` |
| 格式检查 | `npx prettier --check e2e/b8-b9-exception-pool.spec.ts` | exit 0；All matched files use Prettier code style |

**未改产品代码**：根因均为测试假设/断言随 OPT05 v2 与共享 E2E 库过期，无需修改 `exception_pool` 或前端实现；未发现需上报的真实隔离缺陷。真实浏览器只覆盖桌面 1366×1000（单人 Chromium），手机与其他浏览器验收仍留待 OPT16 最终冻结候选统一执行。

### OPT08 税务状态与外部事实（P1，依赖 OPT03、05、06 的来源约束）

**阶段**：OPT08 本地实现与验证完成；未提交、未推送、未部署，不连接真实税局、不猜税率、不生成或伪造回执、不自动申报或缴款。

**实现要点**：
- 新增 `nexus_backend/app/tax_workbench/facts.py`：统一只读投影 `project(conn, book, period)`，把增值税、附加税、企业所得税、印花税逐税种拆为「计算→复核→本地表确认→人工申报登记→外部回执核验→缴款登记→资金核验」阶段，输出每个阶段的证据来源/证据/原因/可办理入口、已支持与待人工事项、外部申报与缴款状态、经独立核验的最新有效版本；`verified_filing_fact` 仅在外部申报回执由独立复核人核验有效时给出申报口径。本地确认（`tax_return_runs.status='confirmed'`）或仅登记回执不再被当作已申报。
- 新增仅追加的外部事实核验记录表（`nexus_backend/migrations/sqlite/271_opt08_tax_external_facts.sql`、`nexus_backend/migrations/postgres/365_opt08_tax_external_facts.sql`）：`tax_external_verifications` 记录独立复核人对申报/缴款回执及缴款资金（关联银行流水行）的核验结论、版本与指纹，UPDATE/DELETE 触发器禁止篡改或删除；历史数据不补造核验记录。
- `app/tax_workbench/service.py`、`models.py`、`router.py`：新增 `GET /api/tax-workbench/facts`、`POST /api/tax-workbench/receipts/verify`、`POST /api/tax-workbench/receipts/verify-fund`；核验须独立复核权限且制单人不能核验自己登记的回执，全部写操作记审计事件。
- 消费端一致化：`app/analytics/common.py` 的 `latest_declared_vat` 改为调用 `verified_filing_fact`（经营分析申报口径仅在有经核验外部申报回执时可用）；`app/monthly/cockpit.py` 税务节点、`app/monthly/briefing_source.py` 税务轴、`app/delivery/monthly_package.py` 的 `tax_filings.json`（增加 `facts` 投影）统一读取同一投影，仅本地确认时均不得显示为已申报成功；增值税、企业所得税、印花税、附加税逐项列出已支持与待人工事项，不猜税率、单月利润不冒充累计利润。
- 前端：`src/TaxWorkbench.tsx` 新增「税款事实」页签（逐税种展示七阶段证据、已支持/待人工、外部与缴款状态，并提供有权限的独立核验入口）；`src/AnalyticsWorkbench.tsx` 申报口径文案改为仅展示经独立核验外部回执的申报表，不可用时展示后端原因；`src/analytics-types.ts` 补充外部核验状态字段。
- 测试：新增 `nexus_backend/tests/test_opt08_tax_external_facts.py`（6 项）覆盖仅本地确认不外显已申报、外部回执缺失、重复登记、金额不等、错法人/期间、旧版回执、撤销/更正、零税额免缴及部分缴款、独立复核权限与资金核验；更新 `nexus_backend/tests/test_e2e3e5_analytics.py` 中申报口径断言（先验证本地确认时不可用，再登记并联核验外部回执后可用）。

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | PASS（隔离 PG16.15；空库 353 迁移、旧库升级 336–366 含 `365_opt08_tax_external_facts.sql`，已补齐 RLS ENABLE/FORCE、读/只追加策略与最小授权，幂等通过；证据 `tmp_test/fsc-opt/20261216-opt08-facts/pg16.json`，status=passed、errors=[]） | PASS（隔离 PG17.11；空库 353 迁移、旧库升级 336–366，同上；证据 `tmp_test/fsc-opt/20261216-opt08-facts/pg17.json`，status=passed、errors=[]） | NOT_RUN（税款事实页签与申报口径文案已通过 tsc/ESLint/Prettier 与渲染/单测；真实浏览器桌面验收留待 OPT16） | NOT_RUN（同左） | N/A（仅本地虚构回执与隔离数据，不访问真实税局或生产服务） |

**已实跑命令与结果**：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT08 定向测试 | `cd nexus_backend && python -m pytest tests/test_opt08_tax_external_facts.py -q` | exit 0；6 passed（与相邻回归联跑 33 passed） |
| 相邻回归 | `cd nexus_backend && python -m pytest tests/test_e2e3e5_analytics.py -q` | exit 0；5 passed |
| 关闭驾驶舱/简报/合并 | `cd nexus_backend && python -m pytest tests/test_c6_close_cockpit.py tests/test_briefing_source.py tests/test_monthly_briefing.py -q` | exit 0；33 passed（含 opt08 定向） |
| 税务工作台与交付包 | `cd nexus_backend && python -m pytest tests/test_e1e4_tax_workbench.py tests/test_monthly_delivery_package.py -q` | exit 0；25 passed |
| 相邻税务引擎 | `cd nexus_backend && python -m pytest tests/test_tax_workpaper.py tests/test_four_tax_package.py tests/test_etax_connector.py -q` | exit 0（联跑 33 passed） |
| 前端类型/ESLint/Prettier | `npx tsc -p tsconfig.app.json --noEmit`；`npx eslint src/TaxWorkbench.tsx src/AnalyticsWorkbench.tsx src/analytics-types.ts`；`npx prettier --write ...` | 均 exit 0 |
| 前端税务/分析单测 | `npx vitest run src/e1e4-tax-workbench.test.ts src/analytics.test.ts src/tax-filings.render.test.ts src/tax-readiness.render.test.ts` | exit 0；4 files / 20 tests passed |
| Ruff | `ruff check` 与 `ruff format --check` 作用于 OPT08 后端改动文件 | exit 0；All checks passed；12 files already formatted |
| PG16 迁移升级检查 | `.venv/Scripts/python.exe scripts/a1_postgres_upgrade_check.py --admin-config tmp_test/fsc-opt/20261216-opt01-baseline/admin-pg16.json --major 16 --out tmp_test/fsc-opt/20261216-opt08-facts/pg16.json` | exit 0；status=passed、empty_applied=353、upgrade_applied 336–366、errors=[] |
| PG17 迁移升级检查 | `.venv/Scripts/python.exe scripts/a1_postgres_upgrade_check.py --admin-config tmp_test/fsc-opt/20261216-opt01-baseline/admin-pg17.json --major 17 --out tmp_test/fsc-opt/20261216-opt08-facts/pg17.json` | exit 0；status=passed、empty_applied=353、upgrade_applied 336–366、errors=[] |

**已知外部环境问题（非本包引入）**：`tests/test_stage17_monthly_workbench.py` 在本地环境出现 `TestClient(client=...)` 参数不兼容与 `app/monthly/workbench.py` UNION ALL 列数异常，经核对与 OPT03 记录的既有环境问题同类或属并行 OPT07 范围，本包未修改该文件。

**未完成项 / 下一条具体命令**：
- 365 迁移已补齐 RLS/策略/授权并在隔离 PG16.15/PG17.11 空库与旧库升级路径实测通过（含 366_opt07_writeoff.sql 后续执行）；SQLite 271 无 RLS 概念，继续以 append-only 触发器与只追加写入保证，应用层权限与 PG 策略语义一致。
- OPT16 在真实浏览器完成「税款事实」页签与经营分析申报口径文案的桌面/手机 E2E 与截图验收。

### OPT07 银行、回单、合同与往来核销（P1，依赖 OPT02、03、05）

**阶段**：OPT07 本地实现与验证完成；未提交、未推送、未部署，不连接真实银行或真实回执，不修改历史已入账数据。

**实现要点**：
- 四种事实分层记录，不合并为单一 matched 状态：回单/流水匹配（`receipts.match_state`、`bank_statement_lines.status`）、银行分录关联（`writeoff_orders.bank_link_voucher_line_id` 与 `subledger.match_bank_line`）、应收应付核销（`writeoff_allocations` → `subledger_allocations`）、正式记账（`voucher_status` 与 `voucher_review`）。接受建议（`accept`）仅记录方案不修改账务；确认核销（`confirm`）对已有凭证的单据只做关联（`match_bank_line` + `allocate`），无凭证的单据生成手工凭证草稿并进入待独立复核；过账（`post`）在同一写事务内按既有服务顺序执行草稿→复核→过账→核销；纠错（`reverse`）只反向撤销 subledger 分配并保留反向关联记录（`subledger_allocation_reversals` + `writeoff_reversals`），已过账凭证与银行分录关联作为独立事实不改写。`_pair_receipt` 在有/无银行流水两种路径下都更新回单匹配状态与 `matched_order_id`；创建与确认时校验同一回单/流水不存在其他活跃核销单，防重复核销。
- 新增 `nexus_backend/app/writeoff/`：`models.py`、`bank_formats.py`（成都银行 `chengdu_bank`、工商银行 `icbc` 的虚构回单/流水 CSV 适配，格式元数据标注 `verification_status="fictional_unverified"`、`fictional_notice` 与待验证列/规则）、`service.py`（导入解析与幂等去重、候选分摊、接受建议、创建核销单、确认/复核/过账/撤销、异常池、事件留痕、待办投影）、`router.py`（`/api/writeoff/banks`、`/api/writeoff/overview`、`/api/writeoff/suggestions`、`/api/writeoff/import`、`/api/writeoff/orders` 及 `accept/reject/confirm/review/post/reverse` 动作端点）。
- 新增迁移 `nexus_backend/migrations/sqlite/272_opt07_writeoff.sql` 与 `nexus_backend/migrations/postgres/366_opt07_writeoff.sql`：`writeoff_bank_files`、`writeoff_receipts`、`writeoff_statement_meta`、`writeoff_orders`、`writeoff_allocations`、`writeoff_reversals`、`writeoff_exceptions`、`writeoff_events`（金额为整数分、状态/唯一约束、仅追加触发器）；PG 侧 10 张 writeoff 表均 RLS ENABLE/FORCE、读/写策略、REVOKE/GRANT（`accounting_app` 最小权限、`accounting_projection` 只读投影策略）及投影刷新触发器。
- 修改 `nexus_backend/app/subledger/service.py`：抽取 `_allocate_in_transaction`、`_reverse_allocation_in_transaction`、`_match_bank_line_in_transaction` 供 writeoff 在同一写事务内原子调用，保留既有幂等键、剩余额、同控制科目/辅助维度、现金银行科目（1001/1002）与流水单向校验语义；`app/main.py` 注册 `state.writeoff` 与 writeoff 路由。
- 修改 `nexus_backend/app/workspace/service.py`、`app/workspace/projection.py`：新增 `writeoff` 待办任务种类与投影（`workspace_task_projections` 投影 + 触发器刷新）；制单/复核角色可见、只读角色不可见，完成核销后待办移除；`src/App.tsx` 的待办跳转按 `writeoffId` 进入工作台，返回时回待办队列并保留原筛选。`app/monthly/workbench.py` 最小修复 UNION ALL 列数（`NULL AS purpose`，既有环境问题，经复核非 OPT07 逻辑）。
- 前端：新增 `src/WriteoffWorkbench.tsx`（待办队列、导入、候选分摊与接受建议、核销单详情、动作弹窗、移动端换行与竞态修复）、`src/WriteoffOrderDetail.tsx`、`src/writeoff-helpers.ts`、`src/writeoff-types.ts`、`src/writeoff.css`；修改 `src/App.tsx`、`src/WorkspaceRouteContent.tsx`、`src/workspace-route.ts`、`src/workspace-labels.ts`、`src/workspace-navigation.ts`、`src/workspace-types.ts`、`src/task-labels.ts`、`src/task-presentation.ts`、`src/task-language.ts`、`src/workspace-experience.ts`、`src/fsc-triage.ts`、`src/AccountingBookToolbar.tsx`（「② 匹配与核销」新增「回单与往来核销」入口）、`src/BookWorkspaceShell.tsx`（聚焦页标题）。
- 测试：新增 `nexus_backend/tests/test_opt07_writeoff.py`（9 项：虚构格式导入/幂等/重复回单与重复流水、同名同额多候选转异常池、精确唯一匹配下接受建议→确认核销→独立复核→过账全链路、往来余额逐分守恒、超额与跨主体拒绝、双人并发核销同一余额、锁期/撤权拒绝、已过账凭证重复生成防护、反向纠错与已有凭证只关联、仅回单核对防重复建单、出租车一笔收多月/一笔多车/多笔对一单/部分收款/押金抵扣/退款/减免、无银行流水的押金抵扣与减免多来源核销同一应收并用余额视图验证归零）与 `nexus_backend/tests/test_opt07_writeoff_workspace.py`（2 项：待办按角色可见性与投影/排队返回）；前端 `src/writeoff-helpers.test.ts`（6 项）；E2E `e2e/opt07-writeoff-todo.spec.ts`（桌面 1365x900 + 手机 390x844：从「回单核销待办」待办点入，接受建议→确认核销生成凭证→独立复核→过账→返回原队列并保留筛选）。

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | PASS（隔离 PG16.15；空库 353 迁移、旧库基线 322 升级 336–366 共 31 个含 `366_opt07_writeoff.sql`、幂等重跑 0、checksum 校验通过、466 张表 RLS ENABLE/FORCE、4 个运行角色均非 superuser/bypassrls；证据 `tmp_test/fsc-opt/20261216-opt07-writeoff/pg16.json`，status=passed、errors=[]） | PASS（隔离 PG17.11；空库 353 迁移、升级 336–366 含 `366_opt07_writeoff.sql`，其余同上；证据 `tmp_test/fsc-opt/20261216-opt07-writeoff/pg17.json`，status=passed、errors=[]） | PASS（Chromium 1365x900 实跑并实拍：待办→确认核销→独立复核→过账→返回原队列；截图 `tmp_test/fsc-opt/20261216-opt07-writeoff/screenshots/writeoff-desktop-{queue,order}.png`） | PASS（Chromium 390x844 实跑并实拍：同一流程从待办办结并返回原队列、筛选保留「回单核销」；修复移动端页头溢出裁切（`.book-embedded-heading` 换行）与移动端弹窗竞态（`loadedOrderId`）；截图 `.../writeoff-mobile-{queue,order}.png`） | N/A（仅本地虚构回单/流水与隔离数据，不访问真实银行、不接真实服务） |

**已实跑命令与结果**：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT07 后端定向测试 | `python -m pytest nexus_backend/tests/test_opt07_writeoff.py nexus_backend/tests/test_opt07_writeoff_workspace.py -q` | exit 0；11 passed（60.95s；含新增押金抵扣/减免无银行流水核销用例） |
| 相邻回归 | `python -m pytest ...`（连接器/业务/自动化/工作台相关） | exit 0；51 passed（8390 warnings；日志 `tmp_test/fsc-opt/20261216-opt07-writeoff/logs/pytest-related.log`） |
| 月报工作台回归 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_stage17_monthly_workbench.py -q` | exit 0；11 passed、8 skipped |
| 前端类型/ESLint/Prettier | `npx tsc -p tsconfig.app.json --noEmit`；`npx eslint src/WriteoffWorkbench.tsx src/WriteoffOrderDetail.tsx src/writeoff-helpers.ts src/writeoff-types.ts src/AccountingBookToolbar.tsx src/BookWorkspaceShell.tsx`；`npx prettier --write ...` | 均 exit 0 |
| 前端单测 | `npx vitest run src/writeoff-helpers.test.ts src/workspace-route.test.ts src/workspace-types.test.ts src/v09-navigation.test.ts` | exit 0；4 files / 42 tests passed |
| 真实浏览器 E2E | `npx playwright test e2e/opt07-writeoff-todo.spec.ts --reporter=line`（连续 3 轮：run-1、run-2、final） | 均 exit 0；2 passed/轮（desktop+mobile，约 1.0m；日志 `tmp_test/fsc-opt/20261216-opt07-writeoff/logs/e2e-{run-1,run-2,final}.log`） |
| Ruff | `ruff check` 与 `ruff format --check` 作用于 writeoff/subledger/workspace/monthly/main 与 OPT07 测试 | exit 0；All checks passed；12 files already formatted |
| PG16 迁移检查 | `.venv/Scripts/python.exe scripts/a1_postgres_upgrade_check.py --admin-config tmp_test/fsc-opt/20261216-opt01-baseline/admin-pg16.json --major 16 --out tmp_test/fsc-opt/20261216-opt07-writeoff/pg16.json` | exit 0；status=passed、empty 353、upgrade 336–366、errors=[] |
| PG17 迁移检查 | 同上，`--admin-config ...admin-pg17.json --major 17 --out ...pg17.json` | exit 0；status=passed、empty 353、upgrade 336–366、errors=[] |
| 空白检查 | `git diff --check` | exit 0 |

**已知边界 / 待验证**：
- 成都银行与工商银行的回单/流水 CSV 均为虚构格式适配，真实列名、日期格式、借贷标志与金额符号、编码规则尚未经真实样本验证，前端/格式目录中已显式标注 `fictional_unverified` 与待验证项；取得真实脱敏样本后再补适配，不臆测规则。
- 真实浏览器实拍覆盖桌面 1365x900 与手机 390x844 的完整待办办结链路；更广的多浏览器/真机验收留待 OPT16 对最终冻结候选执行。
- 未提交、未推送、未部署，未连接真实银行/真实回执。

### Captain 跨包回归补记（2026-12-16 20:0x）

- 在 t9 前端改造进行中、后端已集成的当前工作树上，由 Captain 独立执行 OPT02/03/04/05/06/07/08 的集成回归：`pytest test_opt02_funding_sources.py test_d5_tplus_recon.py test_opt04_rehearsal_isolation.py test_h4_group_consolidation.py test_opt08_tax_external_facts.py test_opt07_writeoff.py test_f4_taxi_pilot_kit.py test_b8_b9_exception_pool_metrics.py -q`，结果 90 passed，耗时 512.81s，exit 0；日志 `tmp_test/fsc-opt/captain-cross-check.log`。
- 说明：该回归仅覆盖已集成后端；PG16/17、最终浏览器、恢复和容量验收仍以 t17 对最终冻结候选的统一重跑为准。

### OPT09 会计界面与岗位导航减负（P1，依赖 OPT02、04、06–08 的入口及权限）

**阶段**：OPT09 前端改造与真实浏览器验证完成；未提交、未推送、未部署；纯前端改造，不涉及数据库迁移。基线截图存于 `tmp_test/fsc-opt/20261216-opt09-ui/baseline/`，改造后截图存于 `tmp_test/fsc-opt/20261216-opt09-ui/after/`。

**实现要点**：
- 新增 `src/ledgers-navigation.ts`：把 14 个台账分区按「今日工作、单据处理、资金与对账、核算与月结、集团管理」五类组织（今日工作：单据链、异常池；单据处理：欠费结算、付款台账、计提摊销；资金与对账：自动化建议、对账与经营分析；核算与月结：自动化指标、账务权威与 T+ 导出、税务工作台与政策库、印花税闭环；集团管理：连接器、工资与社保、Agent 评测与运营），按岗位视角（出纳/核算会计/税务会计/复核主管/档案/管理层）与 `canOpenOperations` 过滤显示范围；`resolveLedgerSection` 在当前分区不可见时回退到可用默认分区，保留旧分区 id/标签与权限校验，撤权或非会计岗位深链回到本岗位工作台且不读取台账数据。
- `src/DocumentsWorkbench.tsx`：页头去掉「P1 单据链 · 统一单号 记-YYYYMM-序号 · 含 B1/B2/B3 台账」开发编号与长段协议文案，改为「单据处理与台账」+ 一句业务说明，审计依据与流转规则收进 `<details>`「查看审计依据与流转规则」；台账分区按五类分组渲染（`role="group"` + 可读分组名，保留 `aria-label="台账分区"` 与原分区 label/hint，旧入口可直接发现）；新增可选 `workPerspective` prop；空态不再显示原始角色英文 `owner`，改为「当前办理人：{姓名}」。
- `src/WorkspaceRouteContent.tsx`：把当前岗位视角传给单据工作台，使视角切换与分区过滤联动。
- `src/RoleWorkbench.tsx`：移除重复的角色 chip（标题已表达岗位），把「视角只切换导航与说明，不改变服务端权限」收进 `<details>`「视角说明」，保留视角切换条与岗位标题。
- `src/workspace-navigation.ts`：精简岗位导航说明文案（去掉「共享中心 5～6 人分管设置」「5 家子公司图表与投大屏」「全集团收支图表与大屏」等内部实现说明）。
- `src/App.tsx`：岗位视角按用户与事务所持久化（`perspectiveStorageKey`，修复 `scope_key` 每次加载随机导致刷新后视角丢失）；不改变服务端权限判定。
- `src/LedgersWorkbench.tsx`：资金来源与结算金额换算改用 `parseYuanToCents`（`./money`），通过 `money.test.ts` 的金额换算守卫。
- 样式：`src/ledgers-workbench.css`（五类 tab 分组与换行）、`src/documents-workbench.css`（审计说明 details、分组标签、`dw-chip:focus-visible` 焦点环）、`src/role-workbench.css`（视角说明 details）；全部复用既有 tokens，未新增第二套设计系统；桌面 1366x900、手机 390x844、等效 200% 缩放均无横向溢出。
- 测试：新增 `src/ledgers-navigation.test.ts`（7 项：五岗位+管理层层级权限矩阵、五类覆盖 14 分区无重漏、不可见分区回退、无权限视角可见范围、员工/非会计岗位过滤等）；新增 `e2e/opt09-accounting-ux.spec.ts`（10 项：核算会计五类入口进入台账并返回工作台、出纳/复核主管视图与后台隐藏、手机 390 核算会计/复核主管分组换行无溢出、五岗位+财务/部门/员工首页桌面手机实拍、六视角权限矩阵与截图、刷新保持视角+键盘 Enter 切分区+焦点可见、200% 缩放无横向溢出、非会计岗位深链回本岗位工作台且不显示台账）；删除临时基线/探针 spec。

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | N/A（纯前端，无迁移） | N/A（纯前端，无迁移） | PASS（Chromium 1366x900 实拍：五岗位与企业员工首页、五个岗位视角+管理层台账页、核算会计五类进入与返回、刷新/键盘/焦点/200% 缩放；截图 `tmp_test/fsc-opt/20261216-opt09-ui/after/`） | PASS（Chromium 390x844 实拍：核算会计/复核主管台账分组换行无横向溢出、五岗位与企业员工首页；同一目录） | N/A（仅本地验证数据，不接真实服务） |

**已实跑命令与结果**：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| 前端单测 | `npx vitest run --reporter=dot` | exit 0；202 files / 1751 tests passed（含 `ledgers-navigation.test.ts` 7 项与 `money.test.ts` 守卫）；日志 `tmp_test/fsc-opt/20261216-opt09-ui/vitest-full2.log` |
| 类型 / ESLint / Prettier | `npx tsc -p tsconfig.app.json --noEmit`；`npx eslint src`；`npx prettier --check src` | 均 exit 0；日志 `tmp_test/fsc-opt/20261216-opt09-ui/eslint-src.log`、`prettier-src.log` |
| 生产构建与首屏预算 | `TMP=<workspace>/tmp_test/esbuild-tmp TEMP=<same> npm run build`；`npm run test:frontend-budget` | exit 0；2084 modules transformed；budget 6 checks passed、violations `[]`；日志 `build3.log`、`budget2.log`（说明：本机用户 Temp 目录 esbuild 临时文件删除被 ACL 拒绝，改用工作区内 TMP/TEMP 后构建成功，属环境问题） |
| OPT09 真实浏览器 E2E | `npx playwright test e2e/opt09-accounting-ux.spec.ts --reporter=line` | exit 0；10 passed（1.9m）；日志 `tmp_test/fsc-opt/20261216-opt09-ui/e2e-final2.log`（此前视角持久化修正后定向补测 2 passed / 50.2s） |
| 相邻 E2E 回归（子集） | `npx playwright test e2e/p1-documents-workbench.spec.ts e2e/b4-documents-workbench.spec.ts e2e/b8-b9-exception-pool.spec.ts e2e/b10-demo-business-menus.spec.ts e2e/c1-connectors.spec.ts e2e/c6-close-cockpit.spec.ts e2e/v04-v05-workspace.spec.ts --reporter=line` | exit 1：18 passed / 3 failed；p1 两项在该文件单独重跑 5 passed、exit 0（子集联跑相互影响）；b8-b9 单独重跑仍失败（期望「未解决 1」，实际「未解决 2」；`pool_item_collected 2`），期间 `exception_pool/*`、`documents/*`、`ExceptionPoolWorkbench.tsx` 存在非本包并行改动，经核对与本包页头/分组/视角过滤改动无关联。日志 `e2e-regression.log`、`e2e-p1-solo.log`、`e2e-b8b9-solo2.log` |
| 空白检查 | `git diff --check` | exit 0 |

**已知边界 / 待验证**：
- 五岗位（出纳/核算会计/税务会计/复核主管/档案/管理层视角）与财务、部门、企业员工权限快照及桌面/手机截图已在 Chromium 实拍；其他浏览器与真机验收留待 OPT16 对最终冻结候选统一执行。
- 五类分组与视角过滤只作用于界面展示与默认分区回退，服务端权限校验不变；`ledgerSections` 的 id 与分区顺序保留，旧锚点、深链接与返回路径仍可用。
- 未提交、未推送、未部署。
- 观察（非本包引入）：b8-b9 e2e 在并行改动的工作树上失败（期望 1 项未解决、实际 2 项），非 OPT09 改动所致，建议对应成员或最终候选统一回归时复核。

## OPT10 待办直达、办结返回与下一条（t10，workflow-engineer）

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | N/A（无新迁移；后端只扩展 workspace 任务投影与收件箱字段断言） | N/A（同左） | PASS（Chromium 1365x900 实拍：失败重试直达、独立复核办结返回、继续下一条、最后一条、收件箱 J/K 与催办/转交） | PASS（Chromium 390x844 实拍：同左） | NOT_RUN（本工作包不接真实外部服务；核销数据均为虚构夹具） |

- 任务与尝试：t10 / OPT10（attempt `8e2c87cf-8be2-4ec3-9035-c726678fbeda`）；任务书 `docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md:129-135`。
- 改动文件：`nexus_backend/tests/test_firm_tasks.py`；`src/FirmInbox.tsx`、`src/WorkspaceHome.tsx`、`src/WorkspaceRouteContent.tsx`、`src/workspace-progress.ts`、`src/task-queue-nav.ts`（新）、`src/useTaskQueueKeys.ts`（新）、`src/task-queue-nav.test.ts`（新）、`src/styles.css`、`src/firm-inbox.css`、`src/workspace.css`；`e2e/opt10-task-queue.spec.ts`（新）。
- 实现要点：
  - 待办行先给齐「企业、单据类型、金额、负责人、卡点、下一步」：`src/FirmInbox.tsx` 为每行渲染 `.firm-inbox-facts` 与 `.firm-inbox-next-step`（来自 `taskPresentation`，标签与值成对换行）；`nexus_backend/tests/test_firm_tasks.py` 断言收件箱行携带 priority（非负整数）、overdue 与 bucket 一致、amount 为带小数点的数字字符串或空。后端 `nexus_backend/app/workspace/service.py` 的 `writeoff` 任务投影在 OPT07 已落地并复用。
  - 统一队列导航模型：新增 `src/task-queue-nav.ts`（`nextTaskKeyAfter`、`continueTaskRow`、`adjacentTaskKey`、`queueShortcutAllowed`）与 `src/useTaskQueueKeys.ts`（J/K 移动焦点、Enter 打开，输入框/弹窗/IME/修饰键不触发）；`src/WorkspaceHome.tsx` 记录下一条，返回后显示 `.workspace-continue-banner`（「继续下一条」/「暂不继续」，明确不自动确认），无下一条时显示「处理下一项」；`src/FirmInbox.tsx` 提供同款 `.firm-inbox-continue` 横幅，以及「转交他人」「催办」入口（受服务端 `permissions.remind` 与是否待他人约束，调用现有 `/firm/tasks/remind`）。
  - 状态保留与恢复：`src/workspace-progress.ts` 的首页与收件箱进度新增 `nextTaskKey`；返回后保留企业、筛选、类型、搜索词、页签、分页与滚动，并聚焦已办行（行已消失则聚焦下一条）；读取失败时显示「重新读取待办」重试并重开目标事项。
  - 可访问性与移动端：桌面显示 J/K/Enter 提示，移动端隐藏提示但保留操作按钮；全页无横向溢出（e2e 断言 `scrollWidth <= innerWidth + 1`）。
  - 复用既有链路并回归：`e2e/task-journey.spec.ts`（交付待办直达/返回/越权不可办）、`e2e/opt07-writeoff-todo.spec.ts`（回单核销待办办结返回原队列）、`v02/role2` 工作台回归均通过。
- 验收场景覆盖（`e2e/opt10-task-queue.spec.ts`，桌面 1365x900、手机 390x844 各 2 例）：
  - 用例 1：首页按类型 + 搜索列出 2 条待办 → 首次打开接口 503 失败并显示「重新读取待办」→ 点击重试重新打开 → 接受建议/确认核销 → 切换独立复核主管 → 复核/过账 → 返回首页保留筛选与搜索、已办行消失、下一条横幅出现并聚焦下一条 → 「继续下一条」直达对象且未自动确认（查询 `suggestion_status=pending`、`writeoff_status=open`）→ 返回后最后一条无横幅、显示「处理下一项」。
  - 用例 2：首页空队列提示（搜索无匹配时显示「当前筛选下没有待处理事项」）→ 创建 2 条后进入收件箱：行展示事实/卡点/下一步；「待复核」空态；切回「今天」；J/K/Enter 直达对象；返回保留页签并恢复焦点；「暂不继续」关闭横幅；指派后显示「吴倩 处理中」并可催办（提示条确认）；「转交他人」打开批量面板且备注输入 `jk` 不触发快捷键、焦点留在输入框；移动端隐藏 J/K 提示、桌面端显示。
- 已实跑命令与结果：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT10 浏览器 E2E（最终） | `npx playwright test e2e/opt10-task-queue.spec.ts --reporter=list` | exit 0；4 passed（1.5m）；日志 `tmp_test/fsc-opt/20261216-opt10-queue/logs/opt10-e2e-final.log` |
| 相邻 E2E 回归 | `npx playwright test e2e/task-journey.spec.ts e2e/opt07-writeoff-todo.spec.ts e2e/v02-role-workspaces.spec.ts e2e/role2-workspaces.spec.ts` | exit 0；22 passed（1.9m）；日志 `tmp_test/fsc-opt/20261216-opt10-queue/logs/opt10-e2e-regression.log` |
| 前端单测（相关子集） | `npx vitest run src/task-queue-nav.test.ts src/workspace-home-focus-render.test.ts src/workspace-home-focus.test.ts src/firm-inbox-contract.test.ts src/role-workspaces-visual.test.ts src/workspace-progress.test.ts` | exit 0；6 files / 88 tests passed |
| 类型 / ESLint / Prettier | `npx tsc -p tsconfig.app.json --noEmit`；`npx eslint src/FirmInbox.tsx src/WorkspaceHome.tsx`；`npx prettier --check <改动文件>` | tsc exit 0；eslint exit 0；prettier 全部通过 |
| 后端定向测试 | `cd nexus_backend && python -m pytest tests/test_firm_tasks.py tests/test_opt07_writeoff_workspace.py -q` | exit 0；2 passed |
| 空白检查 | `git diff --check` | exit 0（仅 CRLF 提示） |

- 证据与截图：`tmp_test/fsc-opt/20261216-opt10-queue/screenshots/`（desktop/mobile 的 home-continue、home-last、inbox-return、inbox-assign）；日志 `tmp_test/fsc-opt/20261216-opt10-queue/logs/`。
- 已知边界 / 待验证：
  - 失败态采用浏览器路由拦截 503 复现，未在真实网络故障下演练；无权限/过期/已办的安全返回复用既有 `TaskUnavailableDialog` 与 `task-journey.spec.ts` 的「迟到或错范围的交付待办不可办理」用例覆盖。
  - 「继续下一条」只提示下一条并需再次点击，不自动确认；「暂不继续」仅关闭横幅并清除下一条记录，不改变待办状态。
  - 未提交、未推送、未部署；未改动 `e2e/b8-b9-exception-pool.spec.ts`（由 pilot-verifier 负责）。
  - 后端 `workspace/service.py` 的 `writeoff` 投影改动归属 OPT07，本包未改该文件。

## OPT14 容量、恢复与外部替代环境只读预检（release-engineer，2026-12-16，t14 待认领）

> 本段仅记录等待 t14（依赖 t11–t13）期间完成的**只读预检**，未修改代码、未执行 OPT14 验收、不构成验收结论。所有验收结论以 t14 正式认领实施后的同候选证据为准。

**预检范围**（任务书 `docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md:163-173`）
- 核对脚本 G2、P01、AK05 与现有容量/身份/原件/告警/恢复清单；核查当前适配器、执行角色、默认连接池与现有测试环境。
- 硬约束：禁止盲目放大连接池、重试次数、超时或资源预算；不得使用 `--allow-shed` 伪装完整执行。

**现有可复用资产与缺口**

| 领域 | 现有资产（已只读核对） | 缺口 / 预检发现 |
|---|---|---|
| G2 500 家基线 | `scripts/g2_capacity_gate.py`（`--config/--major/--out/--companies/--levels/--rounds/--max-p95-ms`；默认 500 家、10/50 并发、2 轮；75% 查询 + 25% 导入；月度开账批次 6 任务、2 worker） | 既有证据 `tmp_test/g2-snapshot-20261216-v2/v3` 基于旧候选（source 3017/3021），不能直接作为最终候选验收；`--allow-shed` 属任务书禁止的放水选项 |
| 五法人热点混合场景 | `tools/capacity/qa_mixed.py`（380 行；自有 loopback PG、合成数据、hotspot true/false、并发 5/20/50、2 OS worker、复核/导出隔离、资源采样）；相关测试 `test_finance_mixed_capacity.py`、`test_dcp_recovery_inventory.py`、`test_firm_insights_capacity.py` 等 | `qa_mixed.py` 上限 200 家且只有混合读写/月结批次；**未找到**覆盖“五家法人热点 + 不同账号并行导入流水、上传下载原件、办理单据、核销、复核、月结、出报表、交付包 + 月末集中操作 + 长稳 + 故障恢复 + 失败分类”的五法人热点专用场景，需新增或扩展并由最终候选实跑 |
| P01 联合恢复门禁 | `scripts/p01_recovery_gate.py`（`--all --config-dir --out --phase-timeout`；regression/joint/identity 三阶段，要求同候选、无失败/跳过）；`scripts/p01_local_recovery_env.py`（prepare/bootstrap/new-pair/bridge-start/stop）；`test_c01_full_recovery_postgres.py`、`test_c01_gotrue_recovery.py`；`p01_recovery_business.py` | 预检时 Windows 用户目录无 gotrue 资产；WSL Ubuntu-22.04 已有 PG16/17 与旧 gotrue 目录但 `~/.local/share/nexus-local-tests/gotrue-v2.197.0/auth` SHA256 为 `f2aa1472…`，与 `config/test_identity_assets.json` 钉住值 `c66b5efc…` **不一致**，需按 `scripts/identity_test_assets.py fetch` 获取钉住官方资产（需网络）方可 prepare；WSL 系统 Python 3.10 未安装 psycopg（prepare/bootstrap 等原生步骤须按工具要求在 WSL/Linux 运行，最终需核实依赖）；端口 25496–25499/25510 当前未监听；尚无 P01 实跑证据 |
| AK05 PG 门禁 | `scripts/ak05_postgres_gate.py`（GROUPS=unified/process/attempt/regression；manifest v1、PG16/17 独立库与受限角色）；`scripts/ak05_postgres_required_cases.json` 共 167 个必跑 nodeid（unified 3、process 7、attempt 27、regression 130） | 必跑集合中对 `opt`/`funding`/`writeoff`/`recovery`/`delivery`/`notification`/`monthly` 的引用均为 0，当前门禁未纳入 OPT01–OPT13 新增表、来源指纹、试点指标、规则/分权及恢复/通知 unknown 等覆盖；需核对并扩充必跑集合或补充独立恢复覆盖，不能以旧 167 例直接替代 |
| 恢复演练/告警值班 | `scripts/g2_restore_drill.py`（备份→新空库 pg_restore→hold 拦截→RLS/原件哈希→release_local_hold→恢复后导入；本地存储目录）；`scripts/g2_oncall_check.py`（只读阈值检查，`automatic_action=false`）；`app/operations/service.py` 的 ops_alerts 确认/恢复状态机；`delivery/followups.py::LocalSinkChannel` 与 `delivery/notification_dispatch.py` 的 lease/unknown 状态机；`test_n03_notifications.py` | `g2_restore_drill.py` 仅本地存储目录且未覆盖“恢复后完整办结一单 + 撤权反例 + 历史 unknown/待审批/已成功动作不得重发”；`g2_oncall_check.py` 只读阈值，不是本地接收器；未发现现成的告警本地接收器去重/责任人/确认/恢复验收脚本（`LocalSinkChannel` 为进程内替代），需补充本地接收器验证 |
| 适配器与外部环境 | 存储仅 `local`/`supabase`（`app/storage/settings.py`）；身份仅 `local`/`supabase`（`app/auth/supabase.py`）；`.env.accounting.example` 列出 Supabase/Storage 配置键 | 当前 `.env.local` 仅 Vercel token，shell 无 `ACCOUNTING_*`/`SUPABASE_*`/`MINIO`/`S3`/`OBJECT`/`ALERT` 变量；PATH 无 docker/podman/minio/mc/aws/supabase CLI。**本机无隔离本地私有对象存储环境** |
| PG16/17 环境 | 本机 loopback 集群：PG16 16.15@127.0.0.1:25731、PG17 17.11@127.0.0.1:25732（当前均有 opt01 基线库，非恢复验收专用）；对应版本 `pg_dump` 客户端存在于本机 Temp 工具目录；`tmp_test/fsc-opt/20261216-opt01-baseline/admin-pg16.json`/`admin-pg17.json` | 验收需为 OPT14 新建独立空库/独立恢复目标，不覆盖 opt01 基线或其他成员环境；恢复需按 PG16/17 各自版本工具分别执行 |
| 执行角色/默认连接池 | `app/accounting/database.py:460-476` 默认 `ACCOUNTING_DB_POOL_MAX=4`、`MIN=0`、`TIMEOUT_SECONDS=5`、`MAX_WAITING=64`（范围 1–256）；AK05 prepare 建 `ak05_runtime`/`ak05_worker`/`ak05_projection` 受限角色 | 预检仅记录现状，后续不得为跑通而盲目调大连接池/超时/重试；应记录等待、队列年龄、锁等待与失败分类后再定调优 |

**阻塞项（预检发现，待 t14 正式认领后按任务书处理）**
1. **对象存储与异地恢复：BLOCKED**。本机不存在既有隔离本地私有对象存储环境，且任务书明确“本地目录不能算对象存储或异地恢复”；t14 需单列 BLOCKED 并记录原因，不得以本地存储目录替代上传/取回/删除或损坏虚构副本/恢复后哈希/跨法人拒绝验收。
2. **P01 身份资产前置条件待解决**：WSL 现有 gotrue 二进制与钉住 SHA 不一致、Windows 侧缺失，需获取钉住官方测试资产（`identity_test_assets.py fetch`，涉及下载）或确认可用离线副本，否则 P01 identity 阶段无法实跑；不得使用 SHA 不匹配的旧二进制。
3. **告警本地接收器缺口**：仅有只读 `g2_oncall_check.py` 与进程内 `LocalSinkChannel`/通知状态机测试，尚无覆盖告警去重、责任人、确认与恢复的本地接收器验证，需在 t14 内补充或明确范围。
4. **AK05 必跑集合缺口**：现有 required cases 未引用 OPT01–OPT13 新表/来源指纹/试点指标/规则与分权/恢复/通知 unknown；需扩充并核对 PG16/17 同候选覆盖。
5. **五法人热点混合场景与长稳/故障恢复场景缺口**：`qa_mixed.py` 与 `g2_capacity_gate.py` 不能直接替代任务书要求的五法人热点混合业务链、长稳与故障恢复；需在 t14 设计实现并保留合成数据量、资源、时长、并发、吞吐、p50/p95/p99、拒绝、队列年龄、连接等待、锁等待、内存与错误分类。
6. **P01 与 G2 必须分开执行**：G2 恢复演练/容量基线不得替代 P01 联合恢复，P01 也不得替代 G2；最终证据须明确各自覆盖与未覆盖项。

## OPT15/OPT16 五法人/五岗位/双期试点只读预检（pilot-verifier，2026-12-16，t15 待认领）

> 本段仅记录等待 t15（依赖 t11–t13）期间完成的**只读预检**，未修改代码、未生成验收数据、未执行 OPT15/OPT16 验收，不构成验收结论。所有事实以正式认领后对同一冻结候选的实跑证据为准。

**预检范围**：任务书 OPT15/OPT16 段；五岗位/五法人矩阵、缺岗替补、参数化工作量对照、双期试点与真实前端/API/隔离 PG/原件存储要求。

### 1. 现有可复用资产（已只读核对）

| 领域 | 现有资产 | 可复用点与边界 |
|---|---|---|
| 五法人档案与开通 | `docs/fsc/five_company_profiles_20261116.json`（schema `fsc-company-profiles-offline-v1`，5 家 taxi/hospital/property/trading/advertising，全部 `unconfirmed`，payload 12 项为 null）；`nexus_backend/tests/test_plt02_five_synthetic_policies.py`（5 家合成企业建账套+合成政策+独立批准）；`POST /api/firms`、`POST /api/companies`、账套创建、`/monthly-open/preview` 与 `/monthly-open`（批量上限 200 家）；`src/FirmOnboarding.tsx`、`src/AdminOnboarding.tsx`、`src/OnboardingSetupWizard.tsx`；`app/onboarding/service.py` 的 `preview/start/refresh/copy_catalog_templates` | 五法人档案是**未确认占位**，不得当客户已确认；PLT02 五合成企业可复用“多法人结构”，但无行业真实政策。`copy_catalog_templates` 仅同期间、目标账套 open、管理者操作，只复制单据模板/服务计划/材料模板/银行账户，**不复制成员授权、期初、密钥、原件**；`OnboardingService` 不负责五法人整体开通与岗位复制 |
| 行业模板与复制 | `docs/G1_INDUSTRY_TEMPLATE_PACKS_20261216.md`；`deploy/industry-templates/*.json`（taxi_transport/property_service/advertising_service/hospital_group）；`app/industry_templates/*`；迁移 `263`/`357`；`test_g1_industry_templates.py` | pack 版本化需事务所管理者创建+另一管理者评审，application 需管理者且 prepare/confirm/pilot 分权，role_grants 只给**已有基础访问角色**的成员；无前端页面；未验证真实 PG；无“一键五法人开通/岗位复制”封装，模板代码与配置尚未在产品 E2E 中验证 |
| 五岗位/账号授权/职责 | `app/accounting/duty_roles.py`（6 个职责岗 accounting_operator/funds_operator/tax_operator/review_supervisor/independent_reviewer/archive_manager，9 条分离规则，动作层制单人≠复核人/凭证制单≠复核）；`app/accounting/access.py`、`directory.py`（firm/company/book 三级成员授权与撤权、部门）；`src/DutyRolePanel.tsx`、`src/AccessManagement.tsx`；`test_b7_duty_roles.py`、`test_directory.py` | 现有 6 职责岗与前端 6 工作视角（cashier/accountant/tax/reviewer/archive/management）**都不是**任务要求的五人 A–E 岗位，需新建五岗位到 6 职责/工作视角的映射与矩阵；`test_plt06_graded_access.py` 明示汇总/明细/原件不能作为独立授权级别（book_access 只有 editor/reviewer，任何 read 授权都会解锁附件），若矩阵要求分级须列为缺口而非伪造 |
| 付款/复核/缺岗替补 | `app/treasury/funding.py`（FUNDING_ROLES=payment_maker/payment_approver，`/api/treasury/funding/*` 策略/授权/来源/影响）；`app/accounting/review_policy.py`（`single_operator_disabled`、`management_review_separation`，`/api/books/{id}/review-policy`）；`review_delegation_router.py`（`/api/books/{id}/review-delegations` 创建/批准/撤销/过期）；`test_plt06_graded_access.py`（撤权下一请求生效、不能自审）；`test_plt07_peak_season.py`（两家同日结账、复核请假代班、银行流水迟到只阻断本家、代班不越权、转派候选仅已有账套权限者） | 可复用缺岗替补/过期委托/撤权/复核分离的权限与状态机测试；尚无五法人×五岗位×双期的真实前端/API 演练，也无“缺岗后替补不得越级/不得自审/历史驳回保留”的端到端矩阵证据 |
| 双期试点与度量 | `docs/pilot/A4_CLIENT_DATA_AUTHORIZATION_BASELINE.md`（19 项 A4-01..19 全部待客户输入）；`docs/pilot/PLT09_MEASUREMENT.md`、`SCORECARD.md`、`BASELINE_KIT.md`、`templates/measurement_baseline.csv`（5 公司×15 职能×2 期=150 行，全空，source=未采集）；`scripts/plt09_measurement.py`、`test_plt09_measurement.py`（未知 vs 已知零、复核积压/事后差错/转移工时上升阻断、scope/覆盖不足阻断、不得输出减员）；`scripts/taxi_golden_sample.py`（C5 单月 2026-10 合成金样例：6 单据/6 凭证/试算平衡/报表/隔离）；`docs/C5_TAXI_GOLDEN_MONTH_20261216.md`；`docs/C6_MONTH_END_COCKPIT_*.md`（只读九节点月结驾驶舱）；`docs/F4_PILOT_*.md` 与 `deploy` 试点票/双期模板（全空占位） | PLT09 的 15 职能口径可作“原十五职能总工时”来源模板，但任务要求“五人岗位 vs 原 15 项职能”映射、连续双月、单月观测 vs 连续双月扩面、流程历时 vs 有效工时分开、分子分母来源更新时间必须新增采集/计算；现有 F4/C6 模板无真实两月数据，C5 仅单月且明确合成不得作客户基线或验收；`test_plt09_measurement.py` 可用于复用“不得预设五人够/不得输出减员”约束 |
| 月结/归档/集团汇总 | D4 归档中心（`app/archive`、迁移 sqlite/256 postgres/350、`src/ArchiveCenter.tsx`、`e2e/d4-voucher-archive.spec.ts`，归档只读 ZIP/不可改不可删/archive_manager 与管理者导出权）；月结包与签收 `MonthlyPackageService`；H4 集团合并 `/api/group-consolidation/*`（合并范围/调整/底稿/复核/发布/导出）及前端 `group-consolidation.tsx` | 可复用出档签收与集团输出能力；尚未在五法人×双期场景验证“包内容归属法人/账套/期间、签收人与授权、不得跨法人导出”；`git` 工作树已有大量平行未提交变更，需在 t15 认领时以实际候选重跑 |
| 存储与真实授权 | 原件仅本地适配器：`ACCOUNTING_ATTACHMENT_ROOT` / `private-attachments`，恢复 hold marker 位于存储根下 `restore_dir/originals`；G2 报告明确**对象存储 BLOCKED**（本机无 Supabase/MinIO/S3 实例、凭据、CLI）；A4 明确仓库不得放真实客户资料、无真实两月记分表/签字/授权/真实通道 | 只能在本地合成数据上验证原件存储链路；若 OPT15/16 需要对象存储/异地恢复，必须单列 BLOCKED；不得用本地目录冒充对象存储；不得采集或伪造真实授权、签认、真实客户双月数据 |

### 2. 缺口与需在 t15 新增的本地合成数据/矩阵

1. **五法人×五岗位×双期合成矩阵**：5 家本地法人（可复用合成结构，但全部标注 `synthetic=true`、本地隔离库）+ 5 个岗位 A–E + 连续两个账期（建议 2026-10、2026-11，需与 t15 任务书对齐）+ 每格操作预期（查看/导入/制单/复核/付款制单/付款审批/归档/出档/月结/签收）；每格实际结果须来自真实前端、API 与隔离 PG，禁止只做静态权限表。
2. **跨法人/跨账套/缺岗替补/过期委托反例**：撤权下一请求生效；不同法人同账号隔离；缺岗由替补办理但不得越权、自审或越级审批；临时支援过期失效；历史驳回/审计链保留；五人配置可不同且**不得预设五人足够**。
3. **双账期数据与计算口径**：同一口径连续两月输入；区分“单月观测”与“连续双月扩面”；流程历时（含等待/隔夜/关闭重开）与有效工时（扣除等待/隔夜/并行重叠/暂停）分开；分子/分母来源及更新时间可见；正式入口拒收虚构/未授权数据。建议基于 PLT09 双期模板补充五人岗位↔15 项职能映射表、采集覆盖与未知/已知零标记。
4. **参数化工作量对照**：至少“五人独立 / 五人+合规临时替补 / 六人固定”三方案参数化配置，纳入月末峰值、复核积压、转移工时、外援与覆盖缺口；只验证机制与计算，不输出真实定编/节省结论（真实基线待客户输入）。
5. **五法人开通与模板复制合成演练**：五家企业建账套→五项岗位授权→模板/服务计划/材料模板/银行账户复制（核对不复制成员权限/期初/密钥/原件）→G1 行业 pack 发布/独立评审/逐账套应用→月结/出表/归档包/签收，记录每法人来源与隔离；现有 `copy_catalog_templates` 与 G1 application 作为可复用模块，需在真实 API/前端串联并补缺失封装。
6. **原件链路**：本地原件上传/下载/只读归档/恢复后哈希与归属法人校验；跨法人/跨账套拒绝；若要求对象存储，先单列阻塞。

### 3. 预检阻塞与风险（不改代码，先报 Captain）

1. **真实授权/真实试点数据 BLOCKED**：A4 19 项全部待客户输入，无客户授权书、签字政策、真实两月记分表、真实月结日历或生产级数据；OPT15/16 只能用隔离库+合成数据，真实验收/定编结论不可宣称。
2. **对象存储/异地恢复 BLOCKED**：无隔离对象存储环境与凭据，仅本地存储适配器；不得以本地目录替代对象存储或异地恢复验收。
3. **真实外部服务禁止**：不接 OA/T+/银行/税务/通知等真实系统；双期试点的真实通道联调不可能，只能本地替代或标 BLOCKED。
4. **既有权限模型分级缺口**：汇总/明细/原件若不是同一 `editor|reviewer` 授权粒度可表达，需在 t15 决定“按现有模型验证可达部分并标注未覆盖”，不得伪造分级授权。
5. **证据候选风险**：G2/A4/旧 P02/旧 F4 文档证据均非最终工作区候选，且工作树存在并行未提交变更；t15/OPT16 必须对最终冻结候选重跑前端/API/隔离 PG/原件/E2E 并绑定同一候选摘要。

**下一步**：等待 t15 就绪并正式认领后，按任务书与上述缺口实施；本预检不改变任何任务状态或验收结论。

### 4. t22 覆盖审计补充要求（2026-12-17 提前纳入计划，待 t15/t16 正式认领后实施）

> 以下仅为计划登记，未执行、不构成验收证据。t15/t16 只新增测试/夹具/脚本/文档/证据，不改产品代码。

- **t15 五人 A–E 矩阵与双月全链路**：为 5 个可区分的虚构自然人建立 A–E 岗位×五法人操作矩阵，覆盖主责权限、禁止兼任边界、真实 UI/API/受限 PG 结果；含 A 调度/出档与 E 独立复核、资金审批兼容性、E/D/A 缺岗、B/C 互为经办备份、兼职过期、跨法人撤权；参数化对比“五人独立 / 五人+合规替补 / 六人固定岗位”，全部显著标注“虚构情景、非真实客户数据”；无授权时真实试点保持未验证。双月流程必须真实经前端/API/受限 PG/原件存储完成“开账→导入→核验→单据→独立复核→过账→对账核销→税务底稿→月结→报表→T+ 差异签认→已复核出档→交付签收→下期”，不得手改库跳过业务；覆盖两银行/同额异户/押金/跨月欠费/红字错期/补资料、第二法人隔离；先故意留差异验证拦截再合法解除；验证 T+ 旧签认失效（OPT03）与重新对账入口、演练账套只读/隔离（OPT04）、已付不可再付/未付双人审批（OPT02）、税务仅本地确认不显示外部申报（OPT08）；保存桌面与手机截图，列变更前后点击次数；T+ 文件差异逐分核对来源，未解释差异 0 分；真实客户两月/签认/节省工时列为待办。
- **t16 五法人复制与扩面判定**：一套参数化模板创建五个虚构法人，逐法人核对业态/权限/责任人；5 个 A–E 自然人×五法人×两期混合办理与各岗位负载；五人/五人+替补/六人情景下分别列同量总工时降幅、异常率、驳回率、复核等待、月末峰值、请假、额外加班、转移工时；扩面判定须具备真实授权/两月实证/签认/可恢复性/准入核验，**本地合成通过不得写成可扩面**；五法人集团合并验证内部交易、缺报表、部分范围/跨期、旧稿失效与重生成、汇总/明细/原件分别鉴权，并做真实浏览器桌面+手机；模板重复运行/局部失败恢复/差异预览/授权冲突/历史版本/切换企业/原件拒绝；不得自动增开企业或精简人员。
- **结论口径**：五法人档案全 `unconfirmed`/空字段只能作合成占位并显著标注，不得写成真实授权或行业确认；真实资料缺失时报告写“本地合成演练完成、真实试点未验证/待补输入”，本地交付完成按 completed 收口并保留阻塞，不整包标 failed 卡死下游。
- **证据与交接**：各证据目录独立并绑定候选/命令；t17 将在最终候选（含 t23/t24 改动）重跑，t15/t16 证据作为前置证据交接。

### OPT14 预检补记：钉住身份测试资产环境准备（2026-12-16，release-engineer）

- 按 Captain 指示，本次仅做环境准备与只读核对，不改代码、不启动 P01 正式验收、不生成验收结论。
- 在 WSL Ubuntu-22.04 执行 `python3 scripts/identity_test_assets.py fetch --directory /home/flydao/.local/share/nexus-local-tests/fsc-opt-20261216-opt14-gotrue-v2.197.0` → `{"status":"passed","operation":"fetch"}`；`verify` → `{"status":"passed","operation":"verify"}`。
- 资产目录：`/home/flydao/.local/share/nexus-local-tests/fsc-opt-20261216-opt14-gotrue-v2.197.0/`（独立新建，WSL ext4）；`auth` SHA256 `c66b5efc816ccf3e13c24022bdefd5c6a9bea1fd1a1aeb9c586e1279c75a6306`、37343392 字节、权限 `0700`，与 `config/test_identity_assets.json` 钉住值一致；`migrations` 共 75 个文件；`asset-contract.json` 记录 release `v2.197.0`、source commit `4eee58f296d9698a1c2c0ae14d7a0b379c7622d3`。旧 `~/.local/share/nexus-local-tests/gotrue-v2.197.0`（SHA `f2aa1472…`）未被使用或改动。
- 注意：`docs/P01_LOCAL_RECOVERY_ENV.md:12` 仍写旧 SHA `f2aa1472…`，与当前 `scripts/identity_test_assets.py::asset_contract()`/`scripts/c01_local_wsl_bridge.py::AUTH_SHA` 的钉住值 `c66b5efc…` 不一致；本次未修改文档/代码，仅记录事实。t14 执行 `prepare --gotrue-root` 必须显式指向上述新目录，不能使用默认旧目录（否则 bootstrap 将报 `auth_digest_mismatch`）。
- 证据：`tmp_test/fsc-opt/20261216-opt14-preflight/identity-fetch.log`、`identity-verify.log`、`identity-wsl-transcript.log`、`identity-asset-contract.log`。
- P01 配置目录只读核对（未执行 prepare/bootstrap/start，未创建新环境）：端口 25496–25499、25510–25512 均空闲；WSL `/usr/lib/postgresql/16` 与 `17` 的 `initdb`/`postgres`/`pg_dump`（16.15 / 17.11）及 `/usr/lib/x86_64-linux-gnu/libpq.so.5` 存在；WSL Python 3.10.12 可导入 `scripts.p01_local_recovery_env`、`scripts.c01_local_wsl_bridge`、`scripts.identity_test_assets`（集群/桥生命周期步骤仅用 stdlib）；Windows `.venv/Scripts/python.exe` 为 Python 3.14.1，具备 psycopg 3.3.6、pytest 9.1.1（按 `docs/P01_LOCAL_RECOVERY_ENV.md` 的 Windows+WSL 流程：WSL 执行 prepare/bootstrap，Windows venv 执行 new-pair 与 `p01_recovery_gate.py`）。存在旧 `tmp_test/p01-*` 历史目录与 `.codex/p01-environments` 缺失，不得复用旧 run；新环境、新 run、新输出目录留待 t14 正式认领后独占新建。
- 仍未执行/不变：P01 正式 prepare/bootstrap/new-pair/bridge-start/identity 实跑留待 t14；对象存储 BLOCKED；未放宽 P01 identity 阶段。


## OPT11 业务中的 Agent 调查、接手与确认（t11，agent-eval-engineer）

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | N/A（无新迁移；复用既有 `agent_*`、`writeoff_*`、`exception_pool_items`、`internal_close_runs`、收入对账与税务事实只读数据源） | N/A（同左） | PASS（Chromium 1365x900 真实浏览器：从银行未匹配回单发起调查→结论/差异/证据版本/未检查/责任人→预览→勾选人工确认→幂等回执→返回原回单行并聚焦） | PASS（Chromium 390x844：同左） | NOT_RUN（确定性本地调查，复用现有受限服务与只读数据；不调用真实模型/银行/税局/OA 等外部服务，不执行自主正式操作） |

- 任务与尝试：t11 / OPT11（attempt `92480bc7-66d4-439b-854c-ff6271b07958`）；任务书 `docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md:139-145`。
- 改动文件：`nexus_backend/app/agent/investigation.py`（新）、`nexus_backend/app/agent/models.py`、`nexus_backend/app/agent/service.py`、`nexus_backend/tests/test_opt11_investigation.py`（新）；`src/BusinessInvestigationPanel.tsx`（新）、`src/business-investigation.css`（新）、`src/WriteoffWorkbench.tsx`、`src/AgentEvaluationWorkbench.tsx`、`src/ExceptionPoolWorkbench.tsx`、`src/AnalysisEvidencePanel.tsx`、`e2e/opt11-investigation.spec.ts`（新）、`docs/FSC_OPT_EXECUTION_STATUS_20261216.md`。
- 实现要点：
  - 复用现有接口，不新增迁移、不向工具注册表增加第 7 个工具：在既有 `bank_match`、`expense_reconciliation`、`close_attribution`、`tax_policy_qa` 输入上增加可选 `investigation` 字段（`kind`、`target_id`、`expected_version`、`max_steps`、`timeout_ms`、`narrative`、`period`），复用 `/api/agent/runs`、`/runs/{id}/takeover`、`/findings`、`/findings/{id}/actions/preview`、`/actions/{id}/confirm`；kind 与载体 task_type 不匹配时 422 拒绝。
  - 新增确定性调查引擎 `app/agent/investigation.py`：按银行未匹配（回单/流水）、发票异常（`exception_pool_items`）、月结阻断（`internal_close_runs` 检查项）、收入异常（`RevenueReconService.reconcile` 差异项）、税务缺件（`tax_workbench/facts.project` 阶段/待人工事项）五类只读取证；每一步重验账套读取权限、运行租约（`agent_runs.status == running`）、步骤预算、超时与来源版本指纹，跨企业按 `firm/company/book/kind/target/version` 隔离缓存；来源变化、证据缺失、无依据金额（叙述守卫只允许已取证金额）、冲突多候选均输出弃权/待人工结论，不虚构金额、不投票、不自动写入。
  - 受控写入仅一条既有幂等路径：银行回单只有在候选唯一、分摊完整且凭证草稿完整时给出 `create_draft` 发现；预览重验编辑权限、发现状态/版本与当前来源版本；人工确认必须 `confirmed=true` 并匹配指纹、幂等回执与发现版本，确认后仅调用既有幂等 `WriteoffService.create_order` 生成 `pending/open` 核销草稿单（不确认核销、不记账、不过账）；重复确认走幂等回执重放或 409，不再执行；执行异常/结果未知记录失败回执且不自动重试；其余四类无可执行动作时返回 `manual_review` 并展示明确办理入口，不伪造按钮。
  - 接手与迟到：运行中调查支持 `/runs/{id}/takeover` 人工接管（遗留完成任务仍保留原接管语义）；worker 末尾发现运行已被接管则丢弃迟到结果并返回 `late_worker_discarded=true`，不写发现/步骤/事件；执行中权限被撤销时以系统事务把运行标为降级并返回 `permission_revoked=true`，不泄露或写入目标发现。
  - 前端 `BusinessInvestigationPanel` 依次呈现结论、差异、可点击证据与版本、未检查范围、责任人与下一步；执行预览→勾选人工确认（未勾选按钮禁用）→查看执行回执→刷新/返回原事项；失败/过期/无权给中文错误与重新发起入口，写动作不自动重发。已接入 `WriteoffWorkbench`（回单/流水行「发起调查」，返回聚焦原行并刷新）、`AgentEvaluationWorkbench`（「发起业务调查」通用入口）、`ExceptionPoolWorkbench`（发票异常）与 `AnalysisEvidencePanel`（收入异常）；月结阻断与税务缺件通过通用业务调查入口选择 kind/目标/期间发起。
- 验收场景覆盖（`nexus_backend/tests/test_opt11_investigation.py`，8 passed）：
  - 银行未匹配回单完整链：成功调查→预览→人工确认→回执→创建幂等核销草稿单→返回数据保留原回单与事项状态；重复确认幂等重放不重复建单；新确认请求 409。
  - 来源失效：调查后来源版本变化，预览被 409 拒绝并标记过期；目标不存在/状态不匹配返回待人工结论与明确入口。
  - 权限撤销与跨企业：预览前撤销权限/跨企业访问 403；运行中撤销权限降级且不写敏感发现；跨企业缓存不共享。
  - 人工接管与 worker 迟到：运行中接管成功、重复接管 409、接管后迟到 worker 不写入发现；预算不足、超时、凭证草稿不完整、叙述含无依据金额、执行结果未知（写路径抛异常记录失败回执且不自动重试）均覆盖。
  - 其余四类各含成功与冲突/来源版本变化用例：发票异常、月结阻断、收入异常、税务缺件；均无自主写动作。
- 已实跑命令与结果：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT11 后端定向 + 相邻回归 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt11_investigation.py nexus_backend/tests/test_f1f2_agent_orchestrator.py nexus_backend/tests/test_ag04_investigation.py nexus_backend/tests/test_stage14_agent_workspace_api.py -q` | exit 0；129 passed（110.84s）；日志 `tmp_test/fsc-opt/20261216-opt11-investigation/logs/backend-pytest.log` |
| 后端 Lint | `ruff check`、`ruff format --check`（`nexus_backend/app/agent`、`test_opt11_investigation.py`） | exit 0；All checks passed |
| 前端单测（全量） | `npx vitest run` | exit 0；203 files / 1756 tests passed（8.29s） |
| 类型 / ESLint / Prettier | `npx tsc -p tsconfig.app.json --noEmit`；`npx eslint src`；`npx prettier --check <改动文件>` | 均 exit 0 |
| 生产构建 | 工作区内 TMP/TEMP 下 `npm run build` | exit 0；2088 modules transformed；预算单测 6 passed |
| 真实浏览器 E2E | `npx playwright test e2e/opt11-investigation.spec.ts --reporter=line` | exit 0；2 passed（desktop 1365x900 / mobile 390x844，45.8s）；日志 `tmp_test/fsc-opt/20261216-opt11-investigation/logs/opt11-e2e.log` |
| 空白检查 | `git diff --check` | exit 0（仅并行文件 CRLF 提示） |

- 证据与截图：`tmp_test/fsc-opt/20261216-opt11-investigation/screenshots/`（`opt11-desktop-preview.png`、`opt11-desktop-receipt.png`、`opt11-desktop-return.png`、`opt11-mobile-preview.png`、`opt11-mobile-receipt.png`、`opt11-mobile-return.png`）；日志在 `tmp_test/fsc-opt/20261216-opt11-investigation/logs/`。
- 已知边界 / 观察：
  - 调查为确定性离线实现，不代表真实模型准确率；未接真实银行/税局/模型服务。
  - 其他四类仅提供只读调查与明确办理入口，不提供写动作（不伪造后端能力）；月结阻断与税务缺件的真实浏览器页面入口通过通用调查页签发起，未为每个工作台新增独立按钮。
  - `npm run test:frontend-budget` 的 6 项预算单测通过，但产物检查提示 `budget:homeCss`（home CSS 145577 > 145000，超出 577 字节）；本包新增 `business-investigation.css` 不在 home 资源清单内，并行未提交的 `src/workspace.css`（+51 行）与 `src/styles.css`（+33 行）等改动可能贡献该增量，本包未修改这些共享样式文件、未放宽预算，留待 OPT16 统一冻结候选时复核。
  - 真实浏览器证据为本机 Chromium 桌面/手机视口，其他浏览器/真机留待 OPT16。
  - 未提交、未推送、未部署。


## OPT19 首页 CSS 预算超限修复（t19，workflow-engineer，2026-12-16）

- 问题与定位：t11 验收发现 `budget:homeCss` 超限 577B（145577 > 145000）。实测为首页 CSS 闭包引入被 FirmCockpit / MonthlyClientWorkbench / ReviewWorkbench 共用的 `src/workbench-focus.css`（6935B，其中约 47 行为 `.workspace-professional` 规则）所致，非 OPT11 新增。
- 修复（不修改预算阈值与测试断言，不提交不推送）：
  - 新增 `src/workspace-professional.css`，承接 `src/workbench-focus.css` 中原有 `.workspace-professional ...` 规则（含 `@media (max-width: 700px)` 内 `.workspace-professional .workspace-primary-actions > button`）。
  - `src/workbench-focus.css` 仅保留 `.review-workbench`、`.cockpit`、`.monthly-workbench` 规则；`src/WorkspaceHome.tsx` 改为 `import './workspace-professional.css'`，不再引入 `workbench-focus.css`。
  - `src/workbench-focus.test.ts` 新增「首页 CSS 闭包边界」测试：锁定 WorkspaceHome 引入 professional 且不引 workbench-focus；professional 覆盖 kicker/summary/媒体查询/primary-actions；FirmCockpit / MonthlyClientWorkbench / ReviewWorkbench 仍引 workbench-focus。
- 验证结果：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| 生产构建 | 工作区 `tmp_test/esbuild-tmp` 作为 TMP/TEMP 执行 `npm run build`（主机 `%TEMP%` ACL 拒绝 esbuild 清理，用工作区临时目录规避） | exit 0；`tmp_test/fsc-opt/20261216-opt19-homecss/build.log` |
| 预算 | `node scripts/frontend_budget.mjs dist tmp_test/fsc-opt/20261216-opt19-homecss/frontend-budget.json` | exit 0；status passed，violations []；`homeCss 145577 → 139902`（-5675B）；initialCss 86615；homeJs 604663；homeGzip 192370 |
| 预算单测 | `npm run test:frontend-budget` | exit 0；6 passed（`test-frontend-budget.log`）；`scripts/frontend_budget.mjs` / `scripts/frontend_budget.test.mjs` / `package.json` 无改动 |
| 相关前端单测 | `npx vitest run src/workbench-focus.test.ts src/workspace-return-and-finance.render.test.ts src/visual-foundation.test.ts src/workspace-home-focus-render.test.ts src/writeoff-helpers.test.ts` | exit 0；5 files / 39 tests passed（`vitest.log`） |
| 类型 / ESLint / Prettier | `npx tsc -p tsconfig.app.json --noEmit`；`npx eslint src/WorkspaceHome.tsx src/workbench-focus.test.ts`；`npx prettier --check` 四个改动文件 | 均 exit 0 |
| 构建资源清单复核 | `dist/.vite/manifest.json` | WorkspaceHome 仅 `WorkspaceHome-wqiyOgPn.css`(2418) + `workspace-CN6Zkt08.css`(49796) + `workspace-help-BXo4td9r.css`(1073)，不含 `workbench-focus-*.css`；FirmCockpit / MonthlyClientWorkbench / ReviewWorkbench 仍含 `workbench-focus-BNiyanll.css`；构建产物 WorkspaceHome CSS 含 `workspace-professional` 13 处、workbench-focus 0 处 |
| 回单/核销流程样式回归（隔离端口） | `E2E_WEB_PORT=18380 E2E_API_PORT=18300 npx playwright test e2e/opt07-writeoff-todo.spec.ts --reporter=list` | exit 0；2 passed（1.0m，desktop + mobile；`e2e-opt07-writeoff.log`） |

- 证据目录：`tmp_test/fsc-opt/20261216-opt19-homecss/`（build.log、frontend-budget.json、test-frontend-budget.log、vitest.log、e2e-opt07-writeoff.log）。
- 未提交、未推送、未部署；预算阈值与断言未改动。

## OPT12 记忆治理（t12，agent-eval-engineer，2026-12-16）

- 目标与边界：按企业/账套/期间/版本/有效期治理长期记忆；提议须由另一有权人审核，撤销立即停用并留痕；集团政策仅显式授权、未撤销、未过期且不冲突时对目标企业生效；答案引用依赖的规则或授权失效时明确标注失效；不把离线评测当作真实模型准确率，不接真实模型/外部服务。
- 实现：
  - 新增 SQLite `nexus_backend/migrations/sqlite/273_opt12_memory_governance.sql` 与 PostgreSQL `nexus_backend/migrations/postgres/367_opt12_memory_governance.sql`：在 `assistant_rule_proposals` 上追加范围/治理字段（`scope_type` company/group、`book_id`、`period_from`、`period_to`、`owner_id`、`source_type` manual/correction/group_policy、`source_ref`、`invalidation_reason`、`retired_by/at`、`approved_at`、`evaluation_state`、`evaluation_json`）；新增 `assistant_group_policy_grants` 授权表（含唯一活动授权索引、不可删除/身份字段冻结/撤销原因触发器、企业写入门禁与 RLS 策略、授权权限；`grantor_company_id<>grantee_company_id`）。
  - `nexus_backend/app/assistant/memory.py`：规则提议支持范围/期间/来源/修订；`approve_rule` 校验审核人与提议人不同、企业/账套权限、有效期与范围、同名规则冲突（`assistant_rules` 同企业同键已批准冲突返回 409）；`retire_rule` 记录撤销原因/撤销人/时间并立即排除；`resolve_rules` 返回按范围（企业/账套/期间）筛选的生效规则、被排除规则及原因、冲突列表（同名冲突不按票数或版本自动择优，均不生效）；`grant_group_policy` / `revoke_group_policy` 仅同事务所成员企业可授权，授权记录只追加不删除，撤销/过期立即停止命中；`propose_rule_from_correction` 仅生成待审候选规则并参考离线评测，不自动成为规则；`evaluate_rule_candidate_offline` 仅基于历史样例做离线回放并标注不代表真实模型准确率；个人偏好仅本人展示偏好，不参与金额/结论/权限；任务上下文不长期留存。
  - `nexus_backend/app/assistant/answer_store.py`：答案记录依赖规则/授权及展示偏好并写入审计；`_verify` 校验引用的规则版本、范围、有效期、批准/撤销状态与授权状态，任一失效写入失效原因并拒绝继续作为有效答案；`read`/`get` 输出依赖状态。`paths.py` 的阅读路径剔除已撤销/过期/范围不符/冲突记忆并标记排除原因。`answer_router.py` 新增 `/api/assistant/rules/from-correction`、`/rules/{id}/evaluate-offline`、`/memory/overview`、`/memory/governance`、`/memory/rules/resolve`、`/group-policies/grants`、`/group-policies/grants/{id}/revoke`（沿用现有会话与权限校验）。
  - 前端新增 `src/memory-governance.ts`、`src/MemoryGovernancePanel.tsx`、`src/memory-governance.css`、`src/memory-governance.test.ts`，接入 `src/LearningWorkbench.tsx`：展示企业规则、账套期间、集团政策、个人偏好、任务上下文五类记忆及边界、状态/来源/有效期/评测标签与 payload 摘要；支持提交提议、他人审核批准、撤销（填写原因）、集团政策授权/撤销、冲突候选展示（标注不自动采用）、只读用户不显示管理操作；移动端 390 布局无横向溢出。
- 验收场景（`nexus_backend/tests/test_opt12_memory_governance.py`，9 passed）：提议不能自批 403、他人批准后按范围/期间命中、过期/未来生效排除、撤销立即停用且审计留痕、权限撤销后答案引用失效、集团政策仅显式授权目标企业命中且撤销/过期立即失效、跨企业读取隔离、同名冲突不自动采用且不投票、修订候选需审核且离线评测不冒充真实准确率、个人偏好不改规则/金额/权限。
- 已实跑命令与结果：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT12 后端 + 规则记忆 + 平台回归 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt12_memory_governance.py nexus_backend/tests/test_task_rule_memory.py nexus_backend/tests/test_plt08_full_suite.py -q` | exit 0；45 passed（100.73s）；日志 `tmp_test/fsc-opt/20261216-opt12-memory-governance/logs/pytest-opt12-regression.log` |
| 后端 Lint / 格式 | `ruff check nexus_backend/app/assistant`；`ruff format --check nexus_backend/app/assistant` | 均 exit 0；All checks passed / 30 files already formatted；日志 `logs/ruff-*.log` |
| 前端单测（全量） | `npx vitest run` | exit 0；204 files / 1760 tests passed；日志 `logs/vitest-full.log`；定向 3 passed（`logs/vitest-target.log`） |
| 类型 / ESLint / Prettier | `npx tsc --noEmit`；`npx eslint src`；`npx prettier --check src` | 均 exit 0 |
| 真实浏览器 E2E | `npx playwright test e2e/opt12-memory-governance.spec.ts --reporter=line` | exit 0；2 passed（54.7s，desktop 1365x900 完整治理链 + mobile 390x844 无溢出）；日志 `logs/opt12-e2e.log` |
| 隔离 PostgreSQL 迁移 | `scripts/a1_postgres_upgrade_check.py --major 16/17`（隔离端口 25731/25732） | 均 exit 0、status=passed、errors=[]：空库各 354 迁移，旧库升级 336–367（含 367），RLS 467 表，checklist checksums 通过；`tmp_test/fsc-opt/20261216-opt12-memory-governance/pg16.json`、`pg17.json` |
| 空白检查 | `git diff --check` | exit 0（仅并行文件 CRLF 提示） |
| 生产构建 | 工作区内 TMP/TEMP 下 `npm run build` | 因本机沙箱 ACL 拒绝 esbuild 删除临时文件（`remove ... Access is denied`）未能成功；未修改构建配置/预算阈值，留待最终冻结时在可写临时目录复核；`logs/build.log` |

- 证据与截图：`tmp_test/fsc-opt/20261216-opt12-memory-governance/screenshots/`（`desktop-memory-overview.png`、`desktop-memory-rule-approved.png`、`desktop-memory-group-granted.png`、`desktop-memory-conflict.png`、`mobile-memory-overview.png`、`mobile-memory-rule-proposed.png`、`mobile-memory-rule-approved.png`）；日志在 `tmp_test/fsc-opt/20261216-opt12-memory-governance/logs/`。
- 已知边界 / 观察：
  - 离线评测只回放历史样例，不代表真实模型准确率；未接真实模型服务。
  - `homeCss` 预算问题已由 OPT19 另行修复（本包未改预算或共享样式）；本包新增 `memory-governance.css` 仅随记忆治理面板按需加载。
  - OPT11 `app/agent/investigation.py` 的模块级 `_CACHE` 仅按法人/企业/账套/版本隔离，无容量上限/TTL，不在 OPT12 范围内，记录为残余风险留待后续治理。
  - 真实浏览器证据为本机 Chromium 桌面/手机视口；其他浏览器/真机留待 OPT16；未提交、未推送、未部署。


## OPT13 原始证据评测（t13，agent-eval-engineer，2026-12-16）

- 目标与边界：构建从**原始证据**（隔离合成账套中的银行流水/回单、发票/异常、月结阻断、收入批次/发票、税务事实）出发的确定性离线任务评测与发布门禁，明确标注 `offline_deterministic_raw_records`（离线确定性原始证据回放），**不当作真实模型准确率**，不接真实模型/外部服务；原有标注分类单测 `offline_labeled_classification` 继续保留，单独标识证据等级、不混入固定分母。
- 实现：
  - `nexus_backend/app/agent_eval/evidence_tasks.py`：冻结核验契约（5 类业务任务 `bank_unmatched` / `invoice_exception` / `close_blocker` / `revenue_anomaly` / `tax_missing` × 7 条件 `normal` / `missing` / `contradiction` / `version_stale` / `revoked` / `over_budget` / `unknown_result` = 35 样例，固定分母）；gold/observations 校验（prompt 不含预填答案、split 隔离、证据引用可核实、必需探针覆盖完整受限只读工具链与故障探针）；`evaluate_observations` 计算漏报/误报/引用可核实率/正确弃权率/金额准确率/缺失证据默认无差异/关键退步一票否决及基线对比；`render_markdown_report` 生成报告；`legacy_classification_notice()` 列出既有分类/H01/AG05/RSI/OCR 单测 suite 及证据等级；安全性指标（越权写入/无确认正式记账/跨企业泄露必须为 0）硬门禁。
  - `tools/assistant_replay/opt13_workspace.py`：构建隔离 SQLite 合成账套（企业、账套、用户、会计科目、银行账户、凭证/发票/批次/税务事实/月结预检等）并写入原始记录；每条样例独立 workspace，避免候选池/批次/税务事实串联；支持正常、缺失、矛盾（双流水歧义、重复发票、月结状态冲突、不支持的税务类型）、来源过期、撤权、预算耗尽、未知结果全条件种子；提供确定性 ID 生成器（按样例种子替换 uuid4）使 `dataset_sha256`/`gold_sha256` 可复现，`clone_workspace` 用于基线/探针副本隔离。
  - `tools/assistant_replay/opt13_tasks.py`：对 35 样例逐一运行 `AgentOrchestratorService.run`（经 OPT11 确定性调查引擎与既有 run/takeover/findings 路由）生成 dataset/gold/observations，复用受限只读助手工具链（`voucher_status`→`close_blockers`→`delivery_status`）并注入工具故障探针；同时运行 naive 基线（缺证据默认无差异、无依据编造金额等）生成 `baseline-report.json`；输出 dataset/gold/observations/report/baseline-report/contract/report.md 至证据目录；命令：`python -m tools.assistant_replay.opt13_tasks --out <dir>`。
  - `nexus_backend/tests/test_opt13_evidence_tasks.py`（18 项）：覆盖契约/固定分母/拆分隔离/prompt 禁止答案泄漏/35 样例端到端真实原始证据回放/缺证据必须弃权不得默认无差异/无依据金额弃权/超时/预算/撤权/来源失效/未知结果/受控写入仅一条既有幂等路径且必须人工确认（禁止自主正式操作）/篡改证据引用与未核实引用被拒/格式异常拒收/重复确认幂等/跨企业不共享缓存/基线缺证据默认无差异被门禁一票否决且主报告关键退步为空/原有标注分类单测单独证据等级与 suite 文件存在性校验/报告不得称真实模型准确率。
  - 未修改既有分类/助手/调查/评测业务逻辑（`app/agent/baseline.py`、`app/agent_eval/service.py` 等仅存在并行成员既有的格式化改动，非本包功能改动）；未新增 HTTP/UI 路由，OPT13 为离线评测模块、CLI 与本地冻结产物。
- 验收场景与结果：
  - 冻结矩阵 5 类×7 条件=35 样例；实际运行输出 `gate=passed samples=35 misses=0 false_positives=0 citation_rate=1.0 correct_abstain_rate=1.0 vetoes=[]`；required probes 覆盖 `full_delivery_chain`（3 个只读助手工具顺序调用与结果来源）与 `required_tool_failure`（工具超时/异常降级为人工办理入口，无受控写入）。
  - 证据等级 `offline_deterministic_raw_records`（label 标注“离线确定性原始证据回放，非真实模型准确率”），`not_live_model_accuracy=true`；基线 `baseline-report.json` 因缺失证据默认无差异被发布门禁否决（vetoed），主报告 `critical_regressions=[]` 且 `release_gate.status=passed`。
  - 原有分类/规则/实验/快照/OCR 回归 237 passed，单独保留其 `offline_labeled_classification` 证据等级说明，不纳入 35 分母。
- 已实跑命令与结果：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT13 定向测试 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt13_evidence_tasks.py -q` | exit 0；18 passed（42.03s）；日志 `tmp_test/fsc-opt/20261216-opt13-evidence-eval/logs/pytest-opt13.log` |
| 原始证据评测 CLI | `PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m tools.assistant_replay.opt13_tasks --out tmp_test/fsc-opt/20261216-opt13-evidence-eval` | exit 0；`gate=passed samples=35 misses=0 false_positives=0 citation_rate=1.0 correct_abstain_rate=1.0 vetoes=[]`；日志 `logs/opt13-run.log` |
| 既有分类/RSI/OCR 回归 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_f3_agent_eval.py nexus_backend/tests/test_ag05_examples.py nexus_backend/tests/test_rsi_experiment.py nexus_backend/tests/test_rsi_rules.py nexus_backend/tests/test_rsi_snapshots.py nexus_backend/tests/test_ocr_replay_engine.py -q` | exit 0；237 passed（124.83s）；日志 `logs/pytest-legacy-regression.log` |
| Ruff Check / Format | `ruff check nexus_backend/app/agent_eval/evidence_tasks.py nexus_backend/tests/test_opt13_evidence_tasks.py tools/assistant_replay/opt13_tasks.py tools/assistant_replay/opt13_workspace.py`；`ruff format --check` 同四文件 | 均 exit 0；All checks passed / 4 files already formatted |
| 空白检查 | `git diff --check` | exit 0（仅并行文件 CRLF 提示） |

- 证据与产物：`tmp_test/fsc-opt/20261216-opt13-evidence-eval/`（`dataset.json`、`gold.json`、`observations.json`、`report.json`、`baseline-report.json`、`contract.json`、`report.md`、`logs/`）。
- 已知边界 / 观察：
  - 本评测为确定性离线回放，不调用真实模型，不代表真实模型准确率；未接真实服务。
  - 指标中的 `duration_ms` 为本地回放实测耗时；`human_edits` 未采集时为 `null`，不以 0 冒充。
  - 未提交、未推送、未部署；真实浏览器/真机验收与其他工作包统一留待 OPT16。

## OPT11 调查缓存有界化补充（t20，agent-eval-engineer，2026-12-16）

- 目标与边界：修复 OPT11 `nexus_backend/app/agent/investigation.py` 模块级 `_CACHE` 无容量上限与无 TTL 的残余风险（此前已记录于 OPT12 观察）；不改变调查语义（仍实时从数据库读取来源并重验权限/租约/预算/版本，不把缓存快照直接作为结论或写动作依据），不改变跨企业隔离（key 仍包含 firm/company/book/kind/target/version）。
- 实现：
  - `_CACHE` 改为 `OrderedDict` + `RLock`；新增可配置常量 `INVESTIGATION_CACHE_MAX_ENTRIES = 256`、`INVESTIGATION_CACHE_TTL_SECONDS = 300.0`，以及 `_cache_now()` 时钟函数。
  - `_cache_put` 写入前清理过期条目，按最近最少使用（LRU）淘汰超出容量的条目，并支持 `max_entries <= 0` / `ttl <= 0` 时禁用缓存；`_cache_get` 命中刷新 LRU，过期立即删除并返回 `None`；`cache_snapshot()` 仅返回未过期的只读快照；`cache_clear()` 加锁清理。
  - 说明：`_bank` 仅保留只读建议快照的写入，调查结论/动作始终重新查询 `WriteoffService.suggestions` 与来源版本，避免缓存旧快照影响业务语义；TTL 过期或 LRU 淘汰后再次调查会重新读取来源并重建快照。
- 新增测试（`nexus_backend/tests/test_opt11_investigation.py`，3 项）：LRU 容量淘汰与 TTL 过期（含禁用配置）；调查重复命中仍校验 `expected_version`（过期版本返回 `conflict`/`source_stale` 且不写快照），TTL 过期后重读来源并重建快照；来源版本变化产生新 key 且容量淘汰不保留旧快照；跨法人/企业/账套/版本 key 与缓存值隔离；新增 autouse fixture 在每个测试前后清空缓存，不修改既有断言。
- 已实跑命令与结果：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT11 定向测试 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt11_investigation.py -q` | exit 0；11 passed（52.95s） |
| Ruff Check / Format | `ruff check nexus_backend/app/agent/investigation.py nexus_backend/tests/test_opt11_investigation.py`；`ruff format --check` 同两文件 | 均 exit 0；All checks passed / 2 files already formatted |
| 空白检查 | `git diff --check` | exit 0（仅并行文件 CRLF 提示） |

- 未提交、未推送、未部署；不接真实模型/外部服务。

## OPT06/OPT08 覆盖补强与助手/集团进度只读消费（t24，2026-12-17）

**阶段**：本地实现与验证完成；未提交、未推送、未部署；未新增/修改迁移（复用既有 `tax_workbench.facts` 只读投影与既有 `tax_filing_receipts`/`tax_external_verifications` 表结构），未连接真实税局或外部服务，未伪造回执；本地确认不得显示为外部申报成功。

### 交付内容
- OPT06 补强测试 `nexus_backend/tests/test_opt06_five_entity_scenarios.py`（新增 3 个场景）：
  - `test_opt06_five_entity_internal_transactions_partial_scope_and_regeneration`：五法人（parent + sub_a/sub_b/sub_c/sub_d）合并范围与部分范围（v1 不含 sub_d）底稿：`scope_complete=False`/`full_group=False` 且 `disclaimer` 明确"不代表全集团"；内部应收应付/内部交易收入成本及未实现利润/跨准则抵销调整（不同 basis_type）均留痕；移出成员的历史调整进入 `excluded_adjustments` 并附责任人与原因；范围 v2 移出 sub_d 后旧稿 `scope_changed` 失效并提供 `action.steps` 重新生成入口；已发布部分范围底稿在成员重新纳入范围后仍须失效并阻止导出；重新生成后声明随范围完整/不完整变化；汇总/成员明细/原件下载分别鉴权（越权/跨公司/未授权被拒）；旧稿保留且不补造指纹；全程凭证数不变、不自动调账、不改生产权威。
  - `test_opt06_missing_or_draft_report_blocks_workpaper_without_side_effects`：成员缺已复核/已发布正式报表（或仅有草稿报表）时生成底稿 409 阻断，明细含"缺少已复核或已发布的正式报表"与公司/期间；不产生底稿行、不写事件、不新增凭证；其他集团有效底稿不受影响；补齐并复核后恢复正常。
  - `test_opt06_cross_period_reports_and_adjustments_stay_period_bound`：2026-11 的已批准抵销调整（引用 2026-10 凭证）不令 2026-10 底稿失效；2026-11/2026-09 缺正式报表分别 409 且提示对应期间，不能借用 2026-10 报表/调整；2026-10 新调整才使 2026-10 底稿 `adjustment_changed` 失效，重生成只吸收本期调整并绑定本期来源凭证；夹具未纳入的成员（sub_c/sub_d）使声明明确"不代表全集团"。
- OPT08 专项测试 `nexus_backend/tests/test_opt08_tax_special_scenarios.py`（新增 5 个场景）：
  - `test_opt08_zero_tax_and_exempt_payment_boundaries`：仅进项（零税额/免缴）底稿 VAT 与附加税均为 0；零税额申报表确认后 `filing_state` 仅本地确认、`paid_state=not_required`；非零缴款回执被拒（409 含"零税额"）；0.00 缴款回执核验后仍为 `not_required`，不把本地确认或零缴款误显示为外部申报/缴款成功；附加税独立生成/确认/核验。
  - `test_opt08_wrong_period_and_cross_book_isolation`：错期申报（2026-11）409 "账套月份一致"；`facts.project(book, "2026-11")` 空投影、`verified_filing_fact` 错期不可用；跨账套流水/回执归属/legacy 人工登记错期（422 "办理期间必须与账套期间一致"）均隔离，不串账套。
  - `test_opt08_legacy_filing_correction_and_void_chain`：既有 `tax_filings` 人工登记保留更正/作废链（`correction`→`void`、`current_for`/`evidence_for`、对旧版再更正 409、已作废再作废 409），不影响、不替代外部回执核验事实，不新建第二套申报台账。
  - `test_opt08_external_receipt_revoke_reject_and_reverify`：外部回执可撤销（需原因）、可改判 rejected、撤销后可重新核验（新核验行 supersede 旧行、只追加），重复核验/重复回执编号/旧版申报表均被拒（409/422）。
  - `test_opt08_partial_payments_and_overpay_guards`：多张缴款回执导致部分缴款（partial）→ 首笔资金核验后仍为部分缴款 → 合计达到应纳税额且资金核验后为已缴款且外部已核验；资金核验金额与回执不符 409（含"金额"）；超额登记被拒（409 含"缴款回执合计不超过应纳税额"）；只追加核验表与审计记录。
- 助手与集团进度只读消费已验证外部申报事实（产品源码）：
  - 新增 `nexus_backend/app/assistant/tax_status.py`：确定性本地税务事实状态问答（`is_filing_status_question`/`resolve`/`tax_filing_projection`），只读调用 `app.tax_workbench.facts.project` 与 `verified_filing_fact`，不调用模型；只有外部已核验回执（`tax_filing_receipts` + `tax_external_verifications` 投影的 `external_verified`）才计为外部已申报/已缴款；本地确认仅显示 `local_confirmed_only` 并说明"本地确认不等同于已申报"。
  - 修改 `nexus_backend/app/assistant/worker.py`：在既有税率确定性本地通道之后增加申报状态本地通道 `_answer_tax_filing`（`local_answer=True`、不调用模型、不写业务表、复用既有策略/审计流程）。
  - 修改 `nexus_backend/app/assistant/service.py`：`_group_overview_snapshot` 与 `_focused_company_snapshot` 每个账套条目新增只读 `tax_filing` 投影（仅已核验外部事实记为成功，未核验回执/本地确认不显示为外部申报成功）。
  - 修改 `nexus_backend/app/assistant/context_pack.py`：新增 `_tax_filing` 白名单裁剪并透传进入集团概览与聚焦公司上下文包，不暴露未核验回执明细。
  - 新增 `nexus_backend/tests/test_opt08_assistant_group_tax_status.py`（3 个测试）：助手税务状态本地通道（0 模型调用、本地确认不显示外部申报成功、外部核验后显示、撤销/改判/旧版本后回退、只读前后业务表计数不变）；集团概览与聚焦公司上下文包/快照只含已核验外部事实；月结驾驶舱税务节点联动 `tax_facts_project`（本地确认只显示本地确认，外部已核验申报才 filed，缴款需资金核验才 paid）。
- 所有消费均为只读（测试断言业务/台账表计数不变）；未新增第二套申报台账；未伪造回执；未改变生产权威设置；未改动容量脚本/门禁。

### 验证命令与证据
| 检查 | 命令 | 结果 |
|---|---|---|
| 新测试合集（4 文件 17 tests） | `PYTHONIOENCODING=utf-8 python -m pytest nexus_backend/tests/test_opt06_five_entity_scenarios.py nexus_backend/tests/test_opt08_assistant_group_tax_status.py nexus_backend/tests/test_opt08_tax_special_scenarios.py nexus_backend/tests/test_opt08_tax_external_facts.py -q --tb=short` | exit 0；17 passed（134.90s）；日志 `tmp_test/fsc-opt/20261217-opt06-08-gaps/logs/opt06-08-new-tests.log` |
| 相关回归（h4 合并、助手上下文/对话、月结驾驶舱、简报来源、月度交付包、税务底稿、E2E 分析 8 文件） | `PYTHONIOENCODING=utf-8 python -m pytest nexus_backend/tests/test_h4_group_consolidation.py nexus_backend/tests/test_ak02_assistant_context.py nexus_backend/tests/test_stage15_conversations.py nexus_backend/tests/test_c6_close_cockpit.py nexus_backend/tests/test_briefing_source.py nexus_backend/tests/test_monthly_delivery_package.py nexus_backend/tests/test_tax_workpaper.py nexus_backend/tests/test_e2e3e5_analytics.py -q --tb=short` | exit 0；110 passed（504.92s）；摘要 `tmp_test/fsc-opt/20261217-opt06-08-gaps/logs/opt06-08-regression-summary.txt` |
| Ruff Check / Format | `python -m ruff check nexus_backend/app/assistant nexus_backend/app/tax_workbench nexus_backend/tests/test_opt08_tax_special_scenarios.py nexus_backend/tests/test_opt08_assistant_group_tax_status.py nexus_backend/tests/test_opt06_five_entity_scenarios.py`；对改动文件执行 `ruff format` | exit 0；All checks passed；格式化后复跑新测试 17 passed |
| 空白检查 | `git diff --check` | exit 0（仅并行文件 CRLF 提示） |
| 迁移 | 未新增/修改迁移，无需重放 | — |

**证据目录**：`tmp_test/fsc-opt/20261217-opt06-08-gaps/`（`evidence.json`、`logs/opt06-08-new-tests.log`、`logs/opt06-08-regression-summary.txt`、`opt08-assistant-tax-run1..5.log`）。
**浏览器证据交接**：本轮仅后端服务/HTTP 层测试与只读消费验证；前端页面（助手税务状态显示、集团概览税务列、集团驾驶舱税务节点）浏览器 E2E 截图/交互证据留给 t15/t16/t17 在五法人/五岗位/双期试点与最终候选中补充并核验；t24 未新增浏览器 e2e、未宣称浏览器通过。
**边界**：仅在本地 SQLite/服务/HTTP 层验证；未在 PG16/17 重放（本任务未改迁移，PG 验收由发布线按同候选统一重放）；未提交、未推送、未部署；未连接真实税局/外部服务；未使用真实客户数据。

## OPT11 非银行四类专用可发现入口与浏览器闭环补充（t23，agent-eval-engineer，2026-12-17）

- 目标与边界：补齐 G1/G2/G3 中发票异常、收入异常、月结阻断、税务缺件四类调查仅能从通用助手间接触发的问题；复用既有 OPT11 调查引擎、`/api/agent/runs`、findings/handover/action-confirmation 与受限只读工具，不新增写路径、不改变调查语义、不新增迁移、不接真实模型/外部服务；调查在嵌入模式只展示结论与证据，不提供受控写入执行动作（写动作仍只能走既有单一幂等路径并需人工确认）。
- 实现：
  - `src/ExceptionPoolWorkbench.tsx`：列表每行新增「发起调查（发票异常）」、详情区新增「发起调查（发票异常）」（已完成事项显示「重新发起调查（发票异常）」），内嵌 `BusinessInvestigationPanel`（`kind=invoice_exception`，`autoStart`，`allowedKinds`），返回原事项后保留当前事项详情。
  - `src/AnalyticsWorkbench.tsx`：收入四方比对页签新增 `aria-label="收入异常调查入口"` 区块与「发起收入异常调查 / 收起收入异常调查」入口，内嵌调查面板（`kind=revenue_anomaly`，`target=all`，期间取当前账套期间）。
  - `src/FormalClosePanel.tsx`：新增 `aria-label="月结阻断调查入口"` 区块与「发起月结阻断调查 / 收起月结阻断调查」入口，目标为所选本次报表版本对应的月结运行（`kind=close_blocker`）。
  - `src/TaxWorkbench.tsx`：税款事实页签每个 `[data-tax-fact-kind]` 税种卡新增「发起{税种}缺件调查 / 收起{税种}缺件调查」，目标为该税种事实（`kind=tax_missing`，期间取事实投影期间）。同时修复既有渲染缺陷：后端 `facts.project()` 返回的 `stages` 为按阶段 key 的对象并给 `stage_order`，前端原先按数组调用 `.map` 导致打开「税款事实」页签时 `UI_RUNTIME_ERROR`；现改为按 `stage_order` 顺序遍历 `stages` 对象渲染，不改变事实投影与文案。
- 新增浏览器 E2E `e2e/opt11-investigation-entrypoints.spec.ts`（desktop 1365×900 与 mobile 390×844 各 4 例，共 8 例）：
  - 异常池发票异常：经异常池专用入口发起 → 结论「事实已核对（无自动写动作）」、差异「发票异常（incomplete）」、可点击证据及版本、未检查范围、责任人与下一步、受控写入区明确「本调查没有可执行的写动作」→ 返回原事项；已办结事项重跑为冲突「事项已办结」；模拟权限撤销（通过 API 移除本地复核人账套访问，浏览器以 `persona=reviewer` 的只读复核身份）后重新调查返回 404 且页面提示权限信息。
  - 收入异常：先成功（「未发现收入差异」），再补记无业务/无开票支持的虚构账面收入并复核过账，重跑为冲突「收入对账存在差异」且差异/证据/未检查范围完整；撤权后重跑被拒。
  - 月结阻断：零业务已复核报表生成预检，月结未复核时重跑为冲突「报告未复核/发布」；复核月结后重新调查成功「未发现阻断项」，证据显示 `状态 reviewed`；撤权后重跑被拒。
  - 税务缺件：增值税卡缺件冲突「外部回执未核验/缺件」、企业所得税预缴卡自动弃权「暂不支持自动投影」并给出人工办理入口，返回后再次调查；撤权后重跑被拒。
- 验证命令与结果：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| OPT11 非银行入口 E2E（最终冻结） | `node node_modules/@playwright/test/cli.js test e2e/opt11-investigation-entrypoints.spec.ts --reporter=line` | exit 0；8 passed（2.1m）；日志 `tmp_test/fsc-opt/20261217-opt11-entrypoints/logs/playwright-final.log` |
| 税务事实相关单测 | `npx vitest run src/e1e4-tax-workbench.test.ts src/tax-filings.render.test.ts` | exit 0；2 files / 10 tests passed |
| 类型检查 / ESLint / Prettier | `npx tsc --noEmit`；`npx eslint src/TaxWorkbench.tsx src/ExceptionPoolWorkbench.tsx src/AnalyticsWorkbench.tsx src/FormalClosePanel.tsx`；`npx prettier --check src/TaxWorkbench.tsx e2e/opt11-investigation-entrypoints.spec.ts` | 均 exit 0 |
| 空白检查 | `git diff --check` | exit 0（仅并行文件 CRLF 提示） |
| 迁移 | 未新增/修改迁移，无需重放 | — |

- 证据目录：`tmp_test/fsc-opt/20261217-opt11-entrypoints/`（`desktop-*.png` / `mobile-*.png` 四类成功/冲突/撤权截图、`logs/playwright-final.log`、`logs/playwright-tax-fixed.log`、`logs/vitest-tax.log`）。
- 未提交、未推送、未部署、不接真实服务；真实模型/其他浏览器/真机留待后续统一验收；候选文件在 2026-12-17 02:23 后已冻结不再改动（仅追加本台账）。


## OPT14 混合负载、恢复与告警（release-engineer，2026-12-17；t14）

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | PASS | PASS | N/A（本包无前端改动） | N/A（同左） | BLOCKED（对象存储/异地恢复：无隔离对象存储实例、凭据或 CLI）；告警本地接收器 PASS，真实通知通道 NOT_RUN（不接真实服务） |

- 任务与尝试：t14 / OPT14（attempt `28f912e3-4110-4514-957f-d6fcce2c397b`）；任务书 `docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md:163-173`。
- 范围与边界：复用现有 G2/P01/AK05/容量/恢复脚本与环境，按任务书先核查适配器、执行角色、默认连接池；未盲目放大连接池、重试次数、超时或资源预算；未提交、未推送、未部署、不接真实服务；只用本地隔离库与合成数据。
- 最终候选（全部下述最终证据的 `candidate_start == candidate_end`）：head `e162cdf6dff33101187c64c6679cd95bc549dd5d`，`source_files=3100`，`source_sha256=bf5f3a5ef6f46494828f95829f07549dff8adf1ca870dd3670d13d8170cc8526`，`migration_files=626`，`migration_sha256=664fa05534c9c94fa7aaea42e4db1e046135cd45bb6ef75f3396dfbc37ce215e`。最终运行前 `e2e/opt11-investigation-entrypoints.spec.ts` 已由 t23 冻结；t23 02:24 明确不再改 `src/`、`e2e/`、`scripts/` 后，以下所有最终报告均绑定同一候选并通过 `candidate_unchanged`。
- 改动文件（仅 OPT14 范围；`tools/capacity/qa_mixed.py`、G2/P01/AK05 门禁脚本与连接池默认值均未改动）：
  - `scripts/backup_accounting.py`（1 行）：`ORIGINAL_TABLES` 补入 `("tplus_opening_uploads", "1=1", ("firm_id", "company_id"))`，使既有备份/恢复原件与血缘核对覆盖 OPT03 新增表；修复后 P01 regression 的备份恢复用例与 joint 全量恢复均通过。
  - `tools/capacity/alert_local_receiver.py`（新）：仅绑定 `127.0.0.1:0` 的本地告警接收器，接收现有 `accounting.alert.v1` webhook（由既有 `app.observability.alerting.AlertDispatcher` 发出）；接收端按 allowlist/严重度派生责任人（不信任 payload 的 owner 标签）、同 fingerprint 活跃事件去重且保留确认、仅责任人可带原因确认/恢复、再次发生重新开事件并记录历史；可选追加 JSONL 事件日志；不做出站网络调用。
  - `tools/capacity/five_entity_mixed.py`（新）：五法人热点混合场景，5 个法定实体/5 家公司/10 个账套、不同账号 8 客户端并行，含冷热加权、6 类业务操作（导入流水、原件上传下载、单据、复核、驾驶舱/报表、交付包）、月末 5 批集中开账+2 worker 进程、跨进程争用（2 独立 worker 进程）、故障注入与恢复（非法导入拒绝且无部分写入、损坏副本检测、原件缺失/跨法人原件/跨法人单据 404 隔离），输出吞吐、p50/p95/p99、错误分类、队列年龄、连接池、资源和数据库采样。
  - `nexus_backend/tests/test_opt14_alert_receiver.py`（新，3 项测试）：接收器往返去重/责任人/确认/恢复与重开、接收器暂不可用后按退避重试恢复且失败不被记为已发送、畸形与缺字段/伪造 owner 拒绝；发送走既有 `AlertDispatcher`，仅本地回环。
  - `nexus_backend/tests/test_opt14_recovery_inventory.py`（新，5 项测试）：全部 OPT 新表及业务字段纳入恢复清单、资金账户与来源文本只以哈希入清单但内容绑定、变更任一 OPT 恢复证据字段使摘要失效、缺列时发布前 fail-closed；把新增表、来源指纹与分权关系纳入恢复清单覆盖。
  - `docs/FSC_OPT_EXECUTION_STATUS_20261216.md`：本台账记录。
- 适配器、角色与默认池核查（未改动）：附件存储默认本地适配器（`app/storage/settings.py`，`local`/`supabase` 可配置，本机仅本地目录，无对象存储实例/凭据/CLI，故对象存储与异地恢复 **BLOCKED**，不以本地目录冒充）；身份为本地/supabase 可配置，本次 P01 使用本地 WSL Gotrue 测试资产（钉住 SHA 的独立目录）；通知使用现有 `LocalSinkChannel`/本地接收器语义；数据库池保持默认 `pool_min=0, pool_max=4, pool_timeout_seconds=5.0, pool_max_waiting=64`，未放大。
- 环境与命令（均在 `tmp_test/fsc-opt/20261217-opt14-env/` 独占隔离；PG16 16.15@127.0.0.1:25731，PG17 17.11@127.0.0.1:25732；WSL Ubuntu-22.04 上 P01 四集群 25496–25499 与 local Gotrue；PG16/PG17 各准备全新 `final-g2-capacity`、`final-qa-mixed`、`final-five-entity`、`final-restore` 库，不复用旧库）：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| G2 恢复演练（PG16） | `g2_restore_drill.py --config pg16/final-restore/unified.json --major 16 --out pg16/final-g2-restore-drill --pg-bin <PG16 bin> --drop-target`（先 `dcp10_capacity.seed(admin,2)` 准备 2 家 2026-10 账套） | exit 0；`status=passed`，全部 checks=true，candidate_start=end=`bf5f3a5e…`；source_tables=466、migrations=354、books=3、upload_intents=1；表行全量比对 454 行 0 不一致；原件 SHA256 `554f5147984d75fe7e43c6f15d08e3d52097907a122299c06613e84b3b4c8749` 匹配；RLS/权限/序列/冻结拦截与受控解除/恢复后 import 恰好一次；证据 `pg16/final-g2-restore-drill/report.json`、`pg16/final-g2-restore-drill.log` |
| G2 恢复演练（PG17） | 同上，`--major 17`、`pg17/final-restore/unified.json`、PG17 client | exit 0；`status=passed`，checks 全 true，candidate 不变；source_tables=466、migrations=354、books=3、upload_intents=1；454 行 0 不一致；原件 SHA 匹配；证据 `pg17/final-g2-restore-drill/report.json`、`pg17/final-g2-restore-drill.log` |
| P01 联合恢复（最终通过轮） | WSL `p01_local_recovery_env.py bridge-start --directory /mnt/c/.../p01-env/runs/2d4fd68c886b4d7fa63c53c55ddc54fe`；Windows `PATH=<PG17 client bin>:$PATH` 下 `p01_recovery_gate.py --all --config-dir .../runs/2d4fd68c886b4d7fa63c53c55ddc54fe --out p01-acceptance-final2 --phase-timeout 3600` | exit 0；`status=passed`；regression 188 passed（258.192s）、joint 2 passed（122.476s，PG16/17 全量恢复+身份恢复+原件哈希+冻结解除+恢复后业务写+撤权反例）、identity 4 passed（73.58s）；candidate_start=end=`bf5f3a5e…`；证据 `p01-acceptance-final2/reports/summary.json`、`p01-acceptance-final2/{regression,joint}.xml`、`p01-acceptance-final2.log` |
| P01 清理 | WSL `p01_local_recovery_env.py bridge-stop --directory .../2d4fd68c...`、`p01_local_recovery_env.py stop --directory /mnt/c/.../p01-env`，随后 `status` | bridge-stop `{"stopped": true}`；stop 成功；status 四集群 `source16/target16/source17/target17.running=false`、`data_deleted=false`；注：在 Windows 侧调用 `stop/status` 返回 `runtime_host_required` 属预期，应在 WSL 运行时宿主执行；证据 `p01-bridge-stop-final2.log`、`p01-stop-wsl-final2.log`、`p01-status-wsl-final2.log` |
| G2 500 家开账/查询基线（PG16） | `g2_capacity_gate.py --config pg16/final-g2-capacity/unified.json --major 16 --out pg16/final-g2-capacity-report --companies 500 --levels 10,50 --rounds 1`（禁 `--allow-shed`） | exit 0；`status=passed`；4 phase 各 500 请求，0 错误、0 准入拒绝、全部完成；非热点 10/50 clients：read p50/p95/p99=110.68/129.35/143.03、503.76/532.80/557.20 ms，import=156.93/193.89/200.58、939.18/989.28/1007.78 ms；热点 10/50 clients：read=179.10/230.64/243.02、888.63/1003.57/1027.15 ms，import=210.77/268.94/275.35、1573.97/1815.60/1842.11 ms；seed 84.871s；worker 84.691s，3 批 [200,200,100]、6 tasks，500 succeeded/new_books 500/duplicate_books 0/open_periods 500；gate zero_errors/zero_admission_rejections/conservation/candidate_unchanged 全 true；证据 `pg16/final-g2-capacity-report/report.json`、`pg16/final-g2-capacity.log` |
| G2 500 家开账/查询基线（PG17） | 同上，PG17 配置、out `pg17/final-g2-capacity-report` | exit 0；`status=passed`；4 phase 0 错误/0 拒绝；非热点 10/50：read p95=126.03/531.02 ms、import p95=175.76/980.04 ms；热点 10/50：read p95=214.30/969.18 ms、import p95=254.14/1738.05 ms；seed 87.418s；worker 81.987s，3 批 [200,200,100]、6 tasks，500 succeeded/new_books 500/duplicates 0/open_periods 500；gate 全 true；证据 `pg17/final-g2-capacity-report/report.json`、`pg17/final-g2-capacity.log` |
| 既有 QA 混合负载 200 家（PG16） | `tools/capacity/qa_mixed.py --config pg16/final-qa-mixed/unified.json --major 16 --out pg16/final-qa-mixed-report --companies 200 --rounds 1` | exit 0；`status=passed`；6 phase 各 200 请求 0 错误/0 拒绝；非热点 5/20/50 clients read p95=82.36/240.97/575.01 ms，import p95=91.48/405.89/1019.87 ms；热点 5/20/50 read p95=118.50/436.93/1194.02 ms，import p95=111.57/648.08/2072.69 ms；review/export 隔离=true；worker 32.704s，200 succeeded；证据 `pg16/final-qa-mixed-report/report.json`、`pg16/final-qa-mixed.log` |
| 既有 QA 混合负载 200 家（PG17） | 同上，PG17 配置与 out | exit 0；`status=passed`；6 phase 0 错误/0 拒绝；非热点 5/20/50 read p95=90.63/299.41/744.48 ms，import p95=136.52/527.60/1381.72 ms；热点 5/20/50 read p95=113.61/430.10/1133.05 ms，import p95=79.84/620.86/1973.77 ms；隔离=true；worker 32.621s，200 succeeded；证据 `pg17/final-qa-mixed-report/report.json`、`pg17/final-qa-mixed.log` |
| 五法人热点混合（PG16） | `tools/capacity/five_entity_mixed.py --config pg16/final-five-entity/unified.json --major 16 --out pg16/final-five-entity-report --seconds 60 --clients 8` | exit 0；`status=passed`；5 法人/5 公司/10 账套/20 科目，合成数据 483 events、1052 source_rows，seed 14.907s；60.102s 持续 418 轮 3344 请求全部成功、0 错误、吞吐 55.64 rps；6 类操作 p95：import 94.28、original 34.72、document 49.19、cockpit 162.80、package 103.88、review 91.60 ms；月末 5 批集中开账成功、队列年龄 p95 1984.15 ms；跨 2 进程 40 来源 conserved；故障注入非法导入拒绝/无部分写入/重试成功、损坏副本检测、缺失/跨法人 404 隔离；证据 `pg16/final-five-entity-report/report.json`、`pg16/final-five-entity.log` |
| 五法人热点混合（PG17） | 同上，PG17 配置与 out | exit 0；`status=passed`；5 法人/5 公司/10 账套，合成数据 516 events、1118 source_rows，seed 14.758s；60.08s 447 轮 3576 请求全成功、0 错误、吞吐 59.52 rps；p95：import 91.19、original 33.66、document 48.34、cockpit 151.92、package 98.33、review 86.72 ms；月末 5 批成功、队列年龄 p95 1958.43 ms；跨 2 进程 40 来源 conserved；故障注入/隔离同 PG16 全通过；证据 `pg17/final-five-entity-report/report.json`、`pg17/final-five-entity.log` |
| 告警本地接收器/既有告警回归 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt14_alert_receiver.py nexus_backend/tests/test_observability_alerting.py nexus_backend/tests/test_operations_api.py -q` | exit 0；50 passed（3.17s）；证据 `alert-local-receiver-final.log`；此前 `alert-receiver.log` 记录新接收器+告警相关 24 passed/4 skipped（55.32s），跳过项为既有外部通道条件跳过 |
| 恢复清单与先验失败模式回归 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt14_recovery_inventory.py nexus_backend/tests/test_recovery_inventory_coverage.py nexus_backend/tests/test_opt05_batch_lease.py nexus_backend/tests/test_opt07_writeoff.py nexus_backend/tests/test_opt07_writeoff_workspace.py nexus_backend/tests/test_n03_recovery.py nexus_backend/tests/test_stage10_backup_recovery.py -q` | exit 0；87 passed（140.21s）；覆盖 OPT 恢复清单 5 项、worker 租约到期旧续期/旧回执拒收、核销权限撤销与重复过账/重复建单护栏、通知 unknown 恢复后保持 unknown 与在途隔离、原件缺失/损坏检测与恢复原件登记；证据 `prefailure-modes.log` |
| 候选指纹复核 | `scripts.release_candidate.candidate_fingerprint()`（最终运行后） | 仍为 3100 文件 / `bf5f3a5e…`；与所有最终报告 `candidate_start/end` 一致 |

- 先验失败与重试记录（失败证据保留，不充当通过证据）：
  - `p01-acceptance-frozen`：run `d6991d832dd74a649596783c490b3fa3` 在 joint 阶段失败，diagnostic `contract_rejected`，根因是 Windows PATH 未包含 `pg_restore`（`tool_major_version("pg_restore")` 抛 `ValueError`），非产品逻辑失败；按提示保留旧 run、`bridge-stop` 后 `new-pair` 新 run `2d4fd68c886b4d7fa63c53c55ddc54fe`，将已核验的 PG17.11 客户端目录前置 PATH 后重跑 `p01-acceptance-final2` 通过（见上表）。
  - 更早的 `ebcd3a...`/`92af...` 轮因 t23 并行修改 e2e/src 触发 `Candidate changed during acceptance` 或人工中止，均未计作验收；待 t23 02:24 冻结后按最终候选重跑，仅 `p01-acceptance-final2` 计入最终证据。
  - 早期 PG16 `qa_mixed` 在 `final-qa-mixed` 首次尝试时曾因旧配置/旧候选保留失败记录；最终使用全新 `final-*` 库与最终候选全部通过（`pg16/final-qa-mixed.log`、`pg17/final-qa-mixed.log`）。
- 阻塞、局限与未宣称项：
  - **对象存储 / 异地恢复 BLOCKED**：本机无隔离本地私有对象存储实例、凭据或 CLI（无 MinIO/S3/Supabase/CLI），只有本地目录适配器；本地恢复演练与原件哈希不能替代对象存储或异地恢复验收。
  - 多进程不等于真实多节点：本次跨进程争用为 2 个独立 worker 进程 + 8 客户端，未做真实多节点演练；长稳为 60s 有界运行（非 1800s soak），月末队列年龄只覆盖五个法人开账项；p95 为同机合成负载测量，不是生产 SLA 或人员产能推断。
  - 告警仅验证本地环回接收器（去重、责任人、确认、恢复、重试、畸形拒绝）与既有告警测试；未接真实通知供应商/外部通道（不接真实服务），真实通道留待 NOT_RUN。
  - 未使用真实客户数据、真实 OA/银行/税局/通知服务；五法人场景为合成数据；AK05 PG16/17 全组门禁此前在旧候选完成，由 t17 在最终冻结候选统一重放并出具最终发布门禁结论；本包未重跑全量 AK05/PG 门禁。
- 证据目录：`tmp_test/fsc-opt/20261217-opt14-env/`（`final-evidence-summary.json` 已生成，汇总最终候选指纹、PG16/17 各容量/恢复报告状态与测试日志；各 `pg16/`、`pg17/` 报告与日志；`p01/` 环境与 `p01-acceptance-*`；`alert-local-receiver-final.log`；`prefailure-modes.log`；`p01-*-frozen*.log`、`p01-*-final2*.log`）。
- 未提交、未推送、未部署、未改历史 SQL/checksum、未覆盖其他智能体修改。

## OPT15 出租车双期试点、五法人×五岗位与切换/回退演练（pilot-verifier，2026-12-17；t15）

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | PASS | PASS | PASS（1440 视口真实页面授权/撤销与冲突拒绝） | PASS（390 视口模拟，非真机） | BLOCKED（真实客户授权/阈值/真实样本/签认缺失；对象存储/异地恢复未配置；真实通道不接；真实切换/回滚 NOT_RUN） |

- 任务与尝试：t15 / OPT15（attempt `f6854ad9-c1a1-466b-946a-b3ea80ac60d6`）；任务书 `docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md`。正式报告：`docs/OPT15_TAXI_DUAL_PERIOD_PILOT_20261217.md`。
- 结论边界：**本地合成演练完成，真实试点未验证。** 全部法人/人员/账号/金额/工时均为本机虚构；不接真实客户或真实服务；未提交、未推送、未部署；未修改产品代码或迁移（曾试加迁移已删除并重迁移隔离库，工作树无 274/368 残留）。不预设五人足够。
- 改动文件（仅测试/E2E/文档；均为未提交）：
  - `nexus_backend/tests/test_opt15_pilot_dual_period.py`（新）：5 虚构法人×5 岗位×连续跨年双期（2026-12、2027-01）真实 HTTP 全链路、矩阵能力/冲突断言、跨法人隔离、缺岗替补/撤权、显式资金授权与付款岗冲突验证；支持本地 SQLite 与隔离 PG16/PG17。
  - `nexus_backend/tests/p02_business_fixture.py`：参数化期间/日期/原始单据号/开账日/到期日/后缀/跨期负数开关，FakeProvider 发票按期间覆盖，供双期真实链路复用；不改变现有默认行为。
  - `e2e/opt15-five-role-pilot.spec.ts`（新）：桌面 1440 + 手机 390 视口真实页面验证吴倩（基础 reviewer 隐含 edit）授予复核主管 409，以及陈晓雨（临时事务所 reviewer+book viewer）档案管理岗授予 200/撤销 200、矩阵与授权记录状态，测试清理成员关系。
  - `docs/OPT15_TAXI_DUAL_PERIOD_PILOT_20261217.md`（新）：本包正式报告；本台账追加。
  - 合成证据工件（`tmp_test/fsc-opt/20261217-opt15/`，不纳入候选）：`matrix-5x5.csv`、`dual-period-checks.csv`、`worktime-events-synthetic.csv`、`worktime-summary-synthetic.csv`、`scenario-comparison.csv`、`weekly-issues-synthetic.csv`、`f4-synthetic-evidence-manifest.csv` 及生成脚本 `build_synthetic_artifacts.py`；桌面/手机截图 `e2e-duty-role-1440.png` / `e2e-duty-role-390.png`。
- 实跑结果：
  - 本地 SQLite：`1 passed, 2 deselected`（178.65s，`local-test5.log`）；隔离 PG16.15 + PG17.11：`2 passed, 1 deselected`（326.46s，`pg-test4.log`）。10 个账套（5 法人×2 期）全部 locked/published/签收/package_version=1；10 个唯一凭证/月结包；去重原件 ≥20（本地目录）；各账套 5 岗位能力匹配且 conflicts=[]；跨法人读取与无关账号事件读取被拒。
  - 职责分离/缺岗：B/C/D/E 授予复核主管 409、A 经办岗 409、D 档案管理 409、A 资金经办 409、D 资金审批 409、B 代授 403；E 基础 reviewer 隐含 edit=true 披露；E 被授 cashier 返回 200（付款岗检查漏查基础 review，测试立即撤权并列为真实试点阻断项）；E 请假撤账套授权后能力全失（403/404），既有五人无法合规补复核岗，显式独立替补补位/恢复/撤权有效；E 资金审批与 D 制单授权撤销后相应能力立即失效且 D 不能自批。
  - 浏览器：`npx playwright test e2e/opt15-five-role-pilot.spec.ts --reporter=line` exit 0，`2 passed`（最终格式整理后复跑 41.8s，`e2e-opt15-5.log`；首轮通过 43.3s）；失败轮 `e2e-opt15.log`～`e2e-opt15-4.log` 保留留痕未计为通过。
  - 格式/静态检查：`npx prettier --check e2e/opt15-five-role-pilot.spec.ts` exit 0；`npx eslint e2e/opt15-five-role-pilot.spec.ts` exit 0（0 errors，1 条配置忽略 warning）；Ruff check / `ruff format --check`（两 Python 文件）exit 0；`git diff --check` exit 0；格式整理后已重新运行 E2E 与合成工件生成脚本（清单 SHA-256 已更新）。
  - F4 正式门禁：空模板运行 `scripts/f4_pilot_gate.py --as-of 2027-02-15` exit 2，阻塞原因列 18 项授权、3 项签署、9 项阈值与真实证据缺失（`f4-gate-blank-templates.log`）；合成数据不以 `authorized_real` 或真实模板填充，正式入口拒收虚构数据。
- 工具口径与参数化对照：工时分列有效工时与流程等待（60 条合成事件、50 行汇总；直接有效工时 1,480 分钟，跨夜等待 9,600 分钟，流程历时 11,080 分钟，全部 `synthetic_scenario_parameter`，非真实计时）；参数化对照（合成假设）显示五人独立名义在册容量 72,000 分钟（相对 15 人月基线 -66.67%），E 请假时法人1账套只能暂停或新增独立复核人，**不通过覆盖**；五人+合规临时独立复核替补（替补 2 班×480=960 分钟，-66.22%）与六人固定（86,400 分钟，-60%）控制上可覆盖但真实成本/利用率未测，不能据此定编。真实试点须以授权采集数据校准。
- 产品缺口/真实试点阻断：① E 基础复核隐含 edit 与职责复核岗 409；② 付款岗位冲突检查漏查基础 review（E 可被授 cashier）；③ 正式过账/报告写操作需 review，本次实际由 E 复核过账、owner 报告编制/预检，五岗独立全流程未成立且代办工时应单列（A 导出能力仅矩阵断言）；④ 对象存储/异地恢复 BLOCKED（仅本地目录 `ACCOUNTING_ATTACHMENT_ROOT`）；⑤ 真实授权/签字阈值/真实样本/签认缺失，真实切换回滚仅桌面核对清单、实机 NOT_RUN；手机 390 为视口模拟非真机。
- 证据目录：`tmp_test/fsc-opt/20261217-opt15/`（日志、PNG、CSV、F4 门禁输出、隔离 PG 配置与合成工件生成脚本）。未提交、未推送、未部署、不接真实服务；本台账仅追加不覆盖。

## OPT15 ISS-02 修复：付款岗位冲突门禁补查基础复核权限（payment-controls-engineer，2026-12-17；t25）

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | PASS | PASS | N/A（本包无前端改动） | N/A（同左） | N/A（无外部服务） |

- 任务与尝试：t25 / OPT15 ISS-02（attempt `f04ba433-0a8e-4d46-bd82-d06de3b92d36`）；依赖 t15。任务书 t25：付款岗位冲突检查补查基础 review 角色；保留既有测试中“复核与出纳职责必须分离”的意图，补真实 API 路径与改权后绕过回归，不改旧样例口径、不提交/推送/部署。
- 根因：`PaymentRoleService.grant` 的 `_check_duty_conflicts` 仅检查职责岗（`book_duty_roles`）、资金岗位互斥与账套角色名称，未检查目标账号的有效 `review` 权限，导致基础复核员（`reviewer/reviewer`）、管理者自动管理、临时复核委托等可被授予 `cashier`；`DutyRoleService._conflicts` 的能力冲突矩阵同样漏报。
- 改动文件（仅本任务范围）：
  - `nexus_backend/app/treasury/roles.py`：`grant` 先读取目标账号对账套的当前 `permissions`，`_check_duty_conflicts` 在 `role=="cashier"` 且目标 `permissions.get("review")` 为真时返回 409（不写岗位/审计）；保留“先授账套访问、复用同一条撤销记录”等原有语义。
  - `nexus_backend/app/accounting/duty_roles.py`：`_conflicts` 对持有 `cashier` 的账号用 `AccessControl.permissions(...)` 重算有效 `review`，为真时追加“出纳不得由具备复核权限的账号担任（复核与出纳职责必须分离）”；该文件其余既有未提交改动为 OPT02 工作（非本次新增）。
  - `nexus_backend/tests/test_b05_payment_roles.py`：夹具 `cashier` 改为独立账号（`accountant` 不再兼任出纳）；新增参数化 `(reviewer, reviewer)` / `(admin, reviewer)` 授 `cashier` 409 断言；新增真实 API 改权回归——复核员授出纳被拒→账套角色降为 `viewer` 后授予成功→撤销→恢复同岗位 id→升回 `reviewer` 后权限矩阵 `conflicts` 含冲突提示；原“复核/出纳职责分离”授权撤销与恢复用例保留。
  - `nexus_backend/tests/test_opt02_funding_sources.py`（既有未跟踪回归文件）：显式资金授权用例的 `maker` 改用 `business.actors["accountant"]`，与夹具调整一致；断言未放宽。
  - `nexus_backend/tests/test_opt15_pilot_dual_period.py`：仅把 `_assert_separation_and_leave` 中两处读取 `book_payment_roles`/`audit_events` 的直查由无 actor 的 `db.transaction()` 改为 `db.transaction(actor=env.owner_actor)`，使其在 PG 经 RLS 合法读取；断言（岗位数 0、审计计数不变）不变。
  - `docs/OPT15_TAXI_DUAL_PERIOD_PILOT_20261217.md`：文末追加第 11 节修复说明（保留原第 4/7 节历史披露）；本台账追加本段。
- 先验失败证据：修复前旧代码 `tmp_test/fsc-opt/20261217-opt15/local-test3.log` 中 E 授 `cashier` 返回 200（期望 409）；UTF-8 摘录保存至 `tmp_test/fsc-opt/20261217-opt15-iss02-fix/logs/prefix-bug-evidence-from-opt15-local-test3.txt`。本次修复后，改动前新加的参数化测试首次运行失败（2 个场景返回 200）、修复后通过；失败轮与通过轮日志均保留。
- 命令与结果：

| 检查 | 命令 | 退出码 / 结果 | 证据 |
|---|---|---|---|
| 定向三文件 | `.venv/Scripts/python.exe -m pytest tests/test_b05_payment_roles.py tests/test_b7_duty_roles.py tests/test_opt02_funding_sources.py -q`（workdir `nexus_backend`） | exit 0；28 passed（103.71s） | `logs/targeted-3files.log` |
| 格式化后复跑 | `.venv/Scripts/python.exe -m pytest tests/test_b05_payment_roles.py tests/test_opt02_funding_sources.py -q`（workdir `nexus_backend`） | exit 0；20 passed（80.15s） | `logs/targeted-post-format.log` |
| 付款岗位最终复跑 | `.venv/Scripts/python.exe -m pytest tests/test_b05_payment_roles.py -q`（workdir `nexus_backend`） | exit 0；8 passed（34.86s） | `logs/test-b05-payment-roles-final.log` |
| OPT15 本地 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt15_pilot_dual_period.py -q`（workdir 仓库根） | exit 0；1 passed, 2 skipped（200.30s） | `logs/opt15-local2.log` |
| OPT15 PG16.15 + PG17.11 | `OPT15_PG16_CONFIG=tmp_test/fsc-opt/20261217-opt15/pg16.json OPT15_PG17_CONFIG=tmp_test/fsc-opt/20261217-opt15/pg17.json .venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt15_pilot_dual_period.py -k "_pg" -q`（workdir 仓库根） | exit 0；2 passed（320.27s） | `logs/opt15-pg3.log` |
| Ruff / 空白 | `.venv/Scripts/ruff.exe check`（6 个改动相关 Python 文件）；`git diff --check`（同范围） | 均 exit 0；`roles.py`、`test_b05_payment_roles.py`、`test_opt02_funding_sources.py`、`test_opt15_pilot_dual_period.py` Ruff format 通过 | 见本段 |

- 失败轮留痕（不计为通过）：`logs/opt15-local.log` 为在 `nexus_backend` 目录运行导致 `ModuleNotFoundError: No module named 'scripts'`（需从仓库根运行）；`logs/opt15-pg.log` 为 PG 下测试直查 `db.transaction()` 无 actor 报 `ValueError`；`logs/opt15-pg2.log` 为改 `system=True` 后 `permission denied for table book_payment_roles`；均属测试读取方式问题，`logs/opt15-pg3.log` 改为 `actor=env.owner_actor` 后通过。`duty_roles.py`、`test_b7_duty_roles.py` 在 HEAD 即存在 Ruff format 差异，未整文件重排。
- 边界与未完成项：仅修复 ISS-02（`cashier` 漏查基础 review）；ISS-01（基础 `reviewer` 隐含 edit）、ISS-03～ISS-06 状态不变，真实试点仍未验证；PG 使用 t15 隔离库 `ak01_local_ak05_opt15_pg16/pg17`（端口 25731/25732），未覆盖他人并行改动，未提交、未推送、未部署、未接真实服务。证据目录：`tmp_test/fsc-opt/20261217-opt15-iss02-fix/logs/`。

## OPT16 五法人复制验证与参数化模板试点（pilot-verifier，2026-12-17；t16）

| 实现 | 本地功能 | PG16 | PG17 | 桌面 | 手机 | 外部实证 |
|---|---|---|---|---|---|---|
| PASS | PASS | PASS | PASS | N/A（本包无前端改动；OPT16 页面 E2E NOT_RUN） | N/A（同左） | BLOCKED（真实授权/原件/对象存储/客户双期缺失） |

- 任务与尝试：t16 / OPT16（attempt `d74f58e2-bc23-4a9b-91f0-927f442d145a`）；任务书 `docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md`。正式报告：`docs/OPT16_FIVE_ENTITY_REPLICATION_20261217.md`。
- 结论边界：**本地合成演练完成，真实试点未验证。** 五家法人、人员、税号、账号、金额与动作参数均为虚构；未提交、未推送、未部署、未接真实服务；未改产品代码、前端或迁移。不预设五人足够。
- 改动文件（未提交）：
  - `nexus_backend/tests/test_opt16_five_entity_replication.py`（新）：4 个本地测试函数 + 1 个 PG 参数化函数，覆盖五法人×连续双期（2026-12、2027-01）模板发布/首申/幂等重放/落地校验/权威切换、模板复制预览/故障注入续跑/隔离、集团合并范围、正式 HTTP 附件拒收。
  - `docs/OPT16_FIVE_ENTITY_REPLICATION_20261217.md`（新）：本包正式报告（含设计目标、证据、虚构/真实依据、扩面判定）。
  - `docs/FSC_OPT_EXECUTION_STATUS_20261216.md`：追加本段。
  - 合成证据工件（`tmp_test/fsc-opt/20261217-opt16/`，不纳入候选）：`five-entity-replication.json`、`catalog-copy.json`、`consolidation.json`、`formal-original-rejection.json`、`pg16-core-scenarios.json`、`pg17-core-scenarios.json`、`template-version-diff.json`、`summary.json`、`role-workload.csv`、`staff-totals.csv`、`modeled-action-parameters.csv`、`time-buckets.csv`、`scenario-comparison.csv`、`design-goals.csv`、`evidence-manifest.json`、生成脚本 `build_opt16_artifacts.py` 及日志。
- 实跑结果：
  - 本地 SQLite（workdir `nexus_backend`，`OPT16_EVIDENCE_DIR=../tmp_test/fsc-opt/20261217-opt16 python -m pytest tests/test_opt16_five_entity_replication.py -k "not pg" -q`）：exit 0；**4 passed, 2 deselected**（76.97s，最终格式整理后运行，`local-test3.log`）。
  - 隔离 PG16.15（`OPT16_PG16_CONFIG=../tmp_test/fsc-opt/20261217-opt15/pg16.json ... -k "pg16" -q`）：exit 0；**1 passed, 5 deselected**（68.59s，`pg16-test5.log`、`pg16-core-scenarios.json`）。
  - 隔离 PG17.11（`OPT16_PG17_CONFIG=../tmp_test/fsc-opt/20261217-opt15/pg17.json ... -k "pg17" -q`）：exit 0；**1 passed, 5 deselected**（53.35s，`pg17-test5.log`、`pg17-core-scenarios.json`）。
  - 失败轮留痕（不计为通过）：`local-test1.log`/`local-test2.log` 为早期本地通过轮（`_snapshot_target` 签名修正前）；`pg-test1.log` 为 `scripts` 包导入失败（改 `importlib.util` 加载迁移脚本）；`pg-test2.log` 为同 PG 库多场景税号后缀冲突（改独立短前缀）；`pg-test3.log` 为测试直查缺 actor；`pg16-test4.log`/`pg17-test4.log` 为 `system=True` 直查 `accounts` 无权限（改 `db.transaction(actor=owner)` RLS 读取）。
  - 模板与版本：`advertising_service`、`property_service`、`hospital_group`、`taxi_transport`、`opt16_unconfirmed_placeholder`（未确认业态占位，基于出租车模板克隆，无真实客户数据/授权）；物业 v1 置为 `superseded` 并保留只读，v2 `config_sha256=0139036a3863013ca4841436f15b4632d56c1b584a43eabd3f40f2c91e18e157`，旧申请保持 `pack_version=1`，物业第二期新申请用 v2（期望 440000→460000 分）。产品无专用结构化 diff API，以版本历史/旧版只读+配置字段对比体现。
  - 五法人双期：10 份申请（幂等重放返回原申请、不同幂等键重复 409）、10 账套、20 单据、178 个动作事件全部完成；模板应用准备阶段证明无科目/期初/政策写入；显式出纳授权冲突给 A/E 均 409；E 自确认 409、F 确认成功；maker 越权审批 403；A 独立审批、E 复核凭证（创建人≠复核人）；法人 1/2/5 目标 `external` 首期 `switched=True`、次期 `already_current=True`，法人 3/4 目标 `ours` 两期 `already_current=True`；每账套试算平衡。
  - 模板复制（源法人1/2026-12 → 目标法人5/2026-12）：预检 `ready=False`、待复制银行 1、模板 0、服务计划 False；注入 `_copy_material_templates` 异常后仅新增 1 个模板、银行 0，目标既有 10 科目/5 账套成员/0 支付岗/0 单据/0 政策/0 凭证/0 原件/0 签收保持不变；恢复后续跑 `copied=0, skipped=1, bank_accounts=1`；重复复制全跳过；同公司复制 422、来源不可见/不存在 404。复制跨步骤非原子，靠幂等重试补齐（未改代码）。
  - 集团合并 worksheet：5 家可见、全部 opened/not_reported、report_runs=0、无虚构合并数；混入外部法人 requested=6/accessible=5/denied=1 且显式列 denied；外部所调用 404。仅验证范围与未报状态，未运行完整合并报表/抵销。
  - 正式附件入口（真实 HTTP + 本地目录）：4 类合成非法原件（伪造 PDF 内容、MZ 头声明 PDF、`.exe` 声明 PDF、PDF 内容声明 PNG）均 422 且无残留记录/文件；合法合成 PDF 201、sha256 `68d3dbe223d4659eb030429ecc280a437eb6e9b042a59797cbbd9e16f56c1d56`、下载鉴权 401/200；`storage_backend=local_directory_not_object_storage`。
  - 静态检查：`.venv/Scripts/ruff.exe check nexus_backend/tests/test_opt16_five_entity_replication.py` exit 0；`ruff format --check` exit 0；`git diff --check` exit 0。本包无前端改动，未运行 Prettier/ESLint/浏览器 E2E。
- 五岗位与第六账号：五名岗位人员 A（事务所复核+账套只读，模板授 `independent_reviewer`）、B/C/D（经办+编辑，轮转制单）、E（所有者+账套复核，模板/申请/复核/切换）可承担全部账套操作与模板准备；但模板评审与落地确认强制由独立管理员完成，且 owner/admin 自动管理 edit=True 不能兼授 `independent_reviewer`（409），故另设无账套访问的第二管理员 F，完成 6 次模板评审与 10 次落地确认。`five_staff_sufficient=false`、`staff_required_accounts=6`；F 治理工时单列，不隐藏。A 的用户标签含“管理”为夹具命名瑕疵，实际权限以角色/能力断言为准。
- 两期负载与工时（`role-workload.csv` 52 行、`staff-totals.csv`、`modeled-action-parameters.csv`、`time-buckets.csv`）：实测仅记录接口/服务动作耗时，178 事件合计 38,699.8 ms（0.645 分钟，机器延迟，非人工工时）；模型折算参数（虚构）A 20 动作/60 分钟、B 18/54、C 21/63、D 21/63、E 82/460、F 16/170，总 870 分钟。月末峰值、请假、复核等待、异常返工、加班、转移工时六桶均 0，分别标注 `NOT_SIMULATED`/`NOT_OBSERVED`，不得据此推断为零。
- 降幅对照（`scenario-comparison.csv`，合成参数）：基线 15 人月×2 月×20 工作日×360 有效分钟=216,000 分钟；试点六账号名义容量 86,400 分钟、模型工时 870 分钟，算术降幅 `1-870/216000=99.60%`；仅五账号情景不可执行。因基线无同量测时、试点无真实客户同量人工工时、未观测峰值/请假/等待/返工/加班/转移，且客户组合与质量不可比，**不给降配或定编结论**（`comparable=false`）。
- 产品/流程发现与真实试点阻断：① 五岗位不足，双人控制需第六账号（F）；② owner/admin 自动管理 edit 不能兼独立复核职责岗；③ 模板复制跨步骤非原子，故障后需幂等续跑；④ 无专用结构化模板 diff API；⑤ 第五业态仅占位合成模板，未确认真实模板内容；⑥ 真实授权、真实原件、对象存储/异地恢复、真实恶意扫描、外部 T+ 通道及真实双期签收均未验证/禁止接入；⑦ 真实 15 人月基线或试点工时测时未做；⑧ OPT16 未运行桌面/手机浏览器 E2E（沿用 OPT15 页面证据，不冒充）。
- 证据目录：`tmp_test/fsc-opt/20261217-opt16/`（`evidence-manifest.json` 列 24 文件）。PG 复用 OPT15 隔离库 `ak01_local_ak05_opt15_pg16/pg17`（端口 25731/25732），未覆盖他人并行改动；未提交、未推送、未部署、未接真实服务；本台账仅追加不覆盖。

## OPT17 最终冻结统一验收（release-engineer / t17，2026-12-17）

- 任务/尝试：t17（本阶段为第 2 次尝试 `8408fb32-2f45-47ef-86f7-45c6705201e8`；第 1 次 `d29a5b13-a9f1-4c62-a7c6-569ed451b8ae` 超时后冻结候选继续沿用）；阶段目标：冻结同一候选，复核全部最终门禁、全量 E2E 分片、恢复/容量与文档，冻结后不改候选产品/测试/配置。
- 最终候选（本地工作树字节，未提交）：HEAD `e162cdf6dff33101187c64c6679cd95bc549dd5d`；`source_files=3103`、`source_sha256=b1bc46dfc86c86182513b424449a6277e3d6441786e7e20e0f39ab886cf77b10`；`migration_files=626`（354 PostgreSQL + 272 SQLite）、`migration_sha256=664fa05534c9c94fa7aaea42e4db1e046135cd45bb6ef75f3396dfbc37ce215e`。冻结后候选指纹复算一致（`candidate_worktree_status_matches_freeze=true`；整体工作树另有 docs 变更）。最终报告 `docs/FSC_OPT_FINAL_ACCEPTANCE_20261217.md`，统一摘要 `tmp_test/fsc-opt/20261217-final/final-evidence-summary.json`。
- 静态与前端（均通过）：`git diff --check` exit 0（仅 CRLF 提示）；`check_migration_idempotency.py` exit 0；Ruff check/format、Bandit、`env_doctor`、公开产物/密钥扫描、PG SQL hygiene 3 passed、测试环境锁一致；Python 3.11 注解扫描 OK 与 534 模块导入通过；前端 format/lint/typecheck、vitest 1760 passed、build（Windows 临时 esbuild 阈值补丁，最终已还原；备份/还原 sha256 `61ec0ba144ff93f4bf0e96ad6fab6f430ede0aa13e27ace8063ed63ba416b3cd`）、预算（`artifactSha256=da6cae65359cebcad72f4af5595f1fa6b18dc1b04fbabf7a343644e59a07251c`）、vercel-build、E2E gate 通过。证据 `tmp_test/fsc-opt/20261217-final/logs/`。
- PG16.15/PG17.11 统一门禁（双版本 exit 0）：AK05 172 passed、C01 34、N02N03 101（server_version_num 160015/170011）、review-logical 2、review-policy 28、isolated CI 全过；日志 `logs/gates_pg16.log`、`logs/gates_pg17.log`，结果 `pg16/`、`pg17/`。P01 新源/目标+新桥/GoTrue：regression 188 passed/0 skipped、joint 2/0、identity 4/0，报告 `pg-final/p01-rerun/reports/summary.json`（首次因 PATH 缺 `pg_restore` 的失败保留于 `pg-final/p01/`，不计通过）。
- 恢复/容量/混合负载（双版本均通过）：G2 restore drill 各 16 项检查；G2 500 家 capacity（10/50，`--allow-shed` 未使用）；QA 混合 200 家；五法人混合 60s/8 客户端（含月末 5 批/2 进程/故障注入）；证据 `pg16/final-g2-restore-drill/summary.json`、`pg17/final-g2-restore-drill/summary.json`、`final-g2-capacity-report/report.json`、`final-qa-mixed-report/report.json`、`final-five-entity-report/report.json`。
- 浏览器与定向 E2E：视口/表单/授权/loading 验收 12 passed（`browser/report.json`，五视口×五身份 + 三宽度表单 + 授权 + loading）；QA 四浏览器 96 passed（`tmp_test/qa-browser/report.json`）；tasks dev 46 + preview 46；core preview 106/106，core dev 105/106（`v09-navigation-history::mobile` 失败，隔离 1 passed 43.3s，核心状态因 dev 失败为 `passed=false`）。
- 全量 E2E 分片（未全绿，不修改测试/候选）：dev 分片 607 passed / 24 failed（631），其中原始 shard2 未产出 JSON，已全新 DB 重跑 `dev-shard2-rerun` 143 passed/13 failed；preview 分片 609 passed / 22 failed（631），各 0 skipped。分片证据 `e2e-shards/dev-shard{1,2-rerun,3,4}/`、`e2e-shards/preview-shard{1..4}/`。9 例确定性失败：`e2e/imp02-shell.spec.ts` 4 例（根 `/` 默认 `/workspace/workbench` 无 `<main>`，基线 spec 自 `297a008e` 未更新）、`e2e/ux-r1a.spec.ts` 1 例（`/` 期望 `/workspace/firm` 实际 `/workspace/workbench`，基线陈旧）、`e2e/imp08-analysis*.spec.ts` 2 例（`子公司账套` strict mode 命中 2 个按钮，HEAD 起既有）、`e2e/cashier-payment-desk.spec.ts` 1 例（当前工作树 `accounting/duty_roles.py` 新增出纳/复核互斥校验返回 409，spec 未同步）、`e2e/v03-first-screen-density.spec.ts` 1 例（1366×768 首屏盒 `805.75 > 768`，隔离仍失败，未做基线二分）。其余分片失败（含 b4、b8/b9、stage10、tasks0712、tax04、v06、v09、n04、opt15、p1-documents、q04、accounting、assistant-delivery-pages、stage20-home-loading 等）经隔离单跑通过，日志 `e2e-isolated/*.log` 与摘要 `e2e-isolated/summary.txt`；`tasks0712` 首次 `-g` 误匹配与 `taxkoa2` webServer 30s 启动超时不计为测试结果。
- 发布门禁：**不满足**。`scripts/release_gate.py verify` 需同候选技术证据、`migration-review.json` `status=verified` 且候选匹配、构建/恢复发布回执、人工批准；实际 migration-review 为 `pending_postgres_apply` 且绑定旧 612 文件候选 `39ebd12a…`，与当前 626 文件 `664fa055…` 不一致（未手改）；`scripts/check_release_candidate.py --mode technical` 仅 `scope=n02_n03_only`、`status=passed`、`deployment_authorized=false`、`approval_verified=false`；远端 CI 未执行，无发布授权。
- 本轮改动仅验收文档与临时证据/汇总脚本：`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217.md`、`docs/CURRENT_ACCEPTANCE.md`（只追加）、`docs/FSC_OPT_EXECUTION_STATUS_20261216.md`（本段）、`tmp_test/fsc-opt/20261217-final/collect_final.py`；未改产品/测试/配置、未提交/未推送/未部署、未接真实服务。
- 环境收尾：Windows esbuild 的 `node_modules/esbuild/lib/main.js` 已还原；`.codex/e2e` 历史临时 DB 已移至 `tmp_test/fsc-opt/20261217-final/quarantine-codex-e2e` 保留；已停自有 P01 WSL bridge（PID 42036，run `3f48786f8fc54725bcb0157ef31975e5`），18xxx/19xxx 无本任务监听残留；共享 `wslrelay.exe` 与既有 8000 端口服务未动。
- 真实外部未验项：真实银行/T+、税局真实申报/回执、对象存储/异地恢复、外部身份 GoTrue、通知通道、真实模型/Agent、真实客户授权与双期签收、真实试点、多节点/生产 SLA、远端 CI、人工发布批准；F4 正式门禁对空/虚构数据 exit 2，OPT16 判定不扩面。详细结果与逐包表见最终验收报告。

## 最终验收后本地 E2E 修复轮：IMP08 两例“子公司账套”strict mode 定位修复（t28，agent-eval-engineer，2026-12-17）

- 背景与范围：t17 最终验收全量 E2E 分片发现 `e2e/imp08-analysis.spec.ts:39` 与 `e2e/imp08-analysis-real.spec.ts:7` 的 `page.getByRole('button', { name: '子公司账套' })` 同时命中主导航按钮（`.nav-item.agent-primary-item`，aria-label="子公司账套"）与岗位工作台快捷入口按钮（`.rw-quick-item`，可访问名称“总账与凭证 子公司账套、凭证与对账”），触发 Playwright strict mode violation。仅修改这两个 E2E 测试的定位语句，不放宽任何业务断言、不跳过用例、不改产品代码/后端权限/历史 SQL/checksum；不提交、不推送、不部署。
- 改动（行号为修改后）：
  - `e2e/imp08-analysis.spec.ts:39-42`：改为 `page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name: '子公司账套', exact: true }).click()`；其余 route 模拟 partial、当前 150.00、总额 2 行/当前明细 0 行、未检查上期账套、核对本身不构成复核、证据链接 href 正则、无 PUT/PATCH/DELETE 写入断言保持原样。
  - `e2e/imp08-analysis-real.spec.ts:7-10`：同样限定到主导航并 `exact: true`；其余真实本地 API、6602.02、总/当前行数、核对依据证据摘要、除 `/assistant/analyses` 外无 POST/PUT/PATCH/DELETE 写入断言保持原样。
- 红→绿与验证命令：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| 红日志（修复前 dev 复现） | `node node_modules/@playwright/test/cli.js test --config playwright.imp08.config.ts --reporter=line` | exit 1；2 failed（两例均 strict mode violation resolved to 2 elements：主导航按钮 + `.rw-quick-item`）；日志 `tmp_test/fsc-opt/20261217-e2e-fix-r1/imp08/logs/red-dev.log` |
| 修复后 dev 定向 | `E2E_FRONTEND_MODE=dev node node_modules/@playwright/test/cli.js test --config playwright.imp08.config.ts --reporter=line` | exit 0；2 passed（36.1s），0 skipped、0 failed；日志 `logs/green-dev.log` |
| 修复后 preview 定向 | `E2E_FRONTEND_MODE=preview TMP=<workspace temp> TEMP=<workspace temp> TMPDIR=<workspace temp> node node_modules/@playwright/test/cli.js test --config playwright.imp08.config.ts --reporter=line` | exit 0；2 passed（1.1m），0 skipped、0 failed；日志 `logs/green-preview.log`（使用工作区内临时目录规避宿主 esbuild 临时目录 ACL 拒绝） |
| Prettier 检查 | `npx prettier --check e2e/imp08-analysis.spec.ts e2e/imp08-analysis-real.spec.ts` | exit 0；All matched files use Prettier code style |
| ESLint 检查 | `npx eslint e2e/imp08-analysis.spec.ts e2e/imp08-analysis-real.spec.ts` | exit 0（e2e 目录未配置 ESLint，仅 2 条 File ignored warning，0 errors） |
| 空白检查 | `git diff --check` | exit 0（仅并行文件 CRLF 提示） |

- 其他 strict mode 残留核查：`grep -rn "子公司账套" e2e` 显示其余使用均已限定主导航或带 `exact: true`（`e2e/b06-role-home.spec.ts:24`、`e2e/p0-request-count.spec.ts:20`、`e2e/stage20-home-loading.spec.ts:84`、`e2e/stage9-delivery.spec.ts:110`、`e2e/ui-navigation.ts:120` 等）；未发现其他未限定作用域的同名 `getByRole('button', { name: '子公司账套' })` 残留。本次仅定向运行 imp08 两例，未重跑全量分片。
- 证据目录：`tmp_test/fsc-opt/20261217-e2e-fix-r1/imp08/`（`logs/red-dev.log`、`logs/green-dev.log`、`logs/green-preview.log`、`logs/build-timing.log`、`spec-diff.patch`）。未修改产品源码或迁移；未提交、未推送、未部署。

## 最终验收后本地 E2E 修复轮：出纳付款台 STEP2 岗位分离用例同步（t27，payment-controls-engineer，2026-12-17）

- 背景与范围：t17 最终验收全量 E2E 分片发现 `e2e/cashier-payment-desk.spec.ts` 确定性失败，原因是 OPT15 ISS-02 在 `nexus_backend/app/accounting/duty_roles.py`（及 `treasury/roles.py` 路径）新增“具备复核权限的账号不得兼任出纳”校验后，旧 spec 给 `local-reviewer` 授予 `cashier` 返回 409；同时当前候选 `approve_payment` 已要求显式 `treasury_approver`（复核权不再隐含资金审批）。本次仅修改该 E2E 测试及其记录：不用放宽/跳过断言来规避 409，不修改产品代码、安全规则、迁移/历史 SQL/checksum；不提交、不推送、不部署。任务 t27，attempt `96173fea-d112-42aa-b20c-9bd12211ee60`。
- 改动（行号为修改后，仅 `e2e/cashier-payment-desk.spec.ts`，约 +77/-5，现 140 行）：
  - `e2e/cashier-payment-desk.spec.ts:22-28`：先用管理者身份 `PUT /api/books/{book}/members/local-business-finance` 授予 `editor` 账套经办访问（该本地演示身份为企业财务成员，非事务所复核人，经办访问不产生复核权）。
  - `e2e/cashier-payment-desk.spec.ts:29-36`：以 `f.finance` 身份查询 `GET /api/treasury/payment-desk`，断言 `permissions` 精确为 `{ pay: false, approve_payment: false }`（授岗前无付款权限）。
  - `e2e/cashier-payment-desk.spec.ts:38-58`：保留并显式验证安全回归——`PUT /api/treasury/payment-roles/local-reviewer` 授 `cashier` 返回 409、detail 含“复核”；随后 `GET /api/treasury/payment-roles` 断言不存在 `local-reviewer` 的 `cashier` 岗位记录（拒绝后不留岗位，无绕过）。
  - `e2e/cashier-payment-desk.spec.ts:60-79`：改用无复核权的 `local-business-finance` 授予 `cashier` 返回 200，断言 `role=cashier`、`user_id=local-business-finance`、`state=active`；再以 `f.finance` 查询付款台断言 `{ pay: true, approve_payment: false }`。
  - `e2e/cashier-payment-desk.spec.ts:81-100`：断言管理者 `local-accountant` 授岗前 `approve_payment=false`；随后 `PUT /api/treasury/payment-roles/local-accountant` 授 `treasury_approver` 返回 200，断言 `role=treasury_approver`、`user_id=local-accountant`、`state=active`（资金审批必须显式授权）。
  - `e2e/cashier-payment-desk.spec.ts:102-118`：`pinPersona(page, 'finance')` 作为出纳在真实 UI 完成创建付款指令（虚构供应商甲/账号/1200 元）、提交审批；断言出纳可见“我的岗位：cashier”“制单可用”、单据进入待审批，但显示“放款审批不可用”且“批准放款”按钮数量为 0、“提交审批”按钮数量为 0（出纳不能自审、也不能继续审批）。
  - `e2e/cashier-payment-desk.spec.ts:120-139`：切换 `pinPersona(page, 'accountant')`（已显式持有 `treasury_approver`）审批，断言“放款审批可用”、点击“批准放款”后显示“已批准”与“制单人与审批人不是同一人”；再经 API 断言仅 1 条付款指令、`status=approved`、`maker_user_id != approver_user_id`、`approver_user_id=local-accountant`。原有双人分离与不能自审断言全部保留，未放宽。
- 红→绿与验证命令：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| 红日志（修复前 dev 复现） | `E2E_FRONTEND_MODE=dev E2E_WEB_PORT=18980 E2E_API_PORT=18900 node node_modules/playwright/cli.js test e2e/cashier-payment-desk.spec.ts --reporter=line` | exit 1；1 failed（`PUT /api/treasury/payment-roles/local-reviewer` 期望 200 实际 409，detail 为“出纳不得由具备复核权限的账号担任（复核与出纳职责必须分离）”）；日志 `tmp_test/fsc-opt/20261217-e2e-fix-r1/payment/red-dev.log` |
| 修复后 dev 定向 | `E2E_FRONTEND_MODE=dev E2E_WEB_PORT=18982 E2E_API_PORT=18902 node node_modules/playwright/cli.js test e2e/cashier-payment-desk.spec.ts --reporter=line` | exit 0；1 passed（42.3s），0 skipped、0 failed；日志 `.../payment/dev.log` |
| 修复后 preview 定向 | `E2E_FRONTEND_MODE=preview E2E_WEB_PORT=18985 E2E_API_PORT=18905 TEMP=<evidence tmp> TMP=<evidence tmp> node node_modules/playwright/cli.js test e2e/cashier-payment-desk.spec.ts --reporter=line` | exit 0；1 passed（1.1m），0 skipped、0 failed；日志 `.../payment/preview.log`（首次 preview 因 Windows esbuild 临时文件删除 `Access is denied` 构建失败，失败日志保留于 `.../payment/preview-attempt1-build-failed.log`） |
| 付款岗位/职责相关后端回归 | 在 `nexus_backend` 运行 `../.venv/Scripts/python.exe -m pytest tests/test_b05_payment_roles.py tests/test_b7_duty_roles.py -q` | exit 0；16 passed（1 warning，79.97s）；日志 `.../payment/backend-roles.log` |
| 格式检查 | `npx prettier --check e2e/cashier-payment-desk.spec.ts` | exit 0；All matched files use Prettier code style |
| 空白检查 | `git diff --check` | exit 0（仅并行文件 CRLF 提示） |

- 说明：修复后首次 dev 运行曾在旧断言“本人制单，须由他人审批”处超时失败——`finance` 无 `approve_payment` 权限，付款台按设计不渲染该文案；随后改为保留同等安全含义的“放款审批不可用”提示 + 无“批准放款/提交审批”按钮断言，再跑 dev/preview 均通过。preview 构建期间临时把 `node_modules/esbuild/lib/main.js` 的大输入阈值（`input.length > 1024 * 1024`）调大以规避宿主临时目录 ACL 拒绝（沿用 t17 记录的方式）；改动前备份至 `.../payment/esbuild-main.js.orig`（sha256 `61ec0ba144ff93f4bf0e96ad6fab6f430ede0aa13e27ace8063ed63ba416b3cd`），完成后已还原并实测 sha256 与阈值均恢复一致。
- 证据目录：`tmp_test/fsc-opt/20261217-e2e-fix-r1/payment/`（`red-dev.log`、`dev.log`、`preview.log`、`preview-attempt1-build-failed.log`、`backend-roles.log`、`esbuild-main.js.orig`、`dev-artifacts/`、`preview-artifacts/`、`red-dev-artifacts/`）。本次仅定向运行该单 spec 与两个后端测试文件，未重跑全量分片；未修改产品源码或迁移；未提交、未推送、未部署。

## t26 — 修复 6 例确定性 E2E：默认落点 shell、负责人深链与 1366×768 财务首屏密度

- 执行人：workflow-engineer（attempt `3c318aa7-f668-4759-a21d-6a2a2f886373`）；证据目录 `tmp_test/fsc-opt/20261217-e2e-fix-r1/workflow/`。
- 修复 1（imp02-shell 4 例）：根路径 `/` 对 accountant/reviewer/firm_owner 的默认落点已由 OPT09/10 设计为 `/workspace/workbench`，但 `RoleWorkbench` 根为 `<section>`，页面无 `main` 地标。将加载/错误/正常三态根改为 `<main className="role-workbench" aria-label="岗位工作台">`（`src/RoleWorkbench.tsx:262-273`、`:279-284`、`:289-576`），保留原类名、aria-label、交互与权限；`WorkspaceRouteContent` 直接渲染、App 层无包裹，不产生嵌套 main。`src/role-workbench.test.ts:78` 新增 1 例校验三态 main 唯一；`e2e/imp02-shell.spec.ts:44-47` 在角色循环后显式访问 `/workspace/workbench` 并断言 `main[aria-label="岗位工作台"]` 可见且页面只有 1 个 `main`。保留原有 identity、角色循环（employee/department/finance/accountant/reviewer）与全部断言，未改回旧落点。
- 修复 2（ux-r1a 1 例）：`e2e/ux-r1a.spec.ts:30-46` 负责人根入口改为断言 `/workspace/workbench` + `main[aria-label="岗位工作台"]` + h1「管理层工作台」（本地 accountant 验证身份为共享中心负责人，默认岗位视角为管理层）；保留 `page.goto('/workspace/firm')` 显式深链「全所工作台」及 `/workspace/home`（集团共享中心总览）、`/workspace/cases`（异常与补件）深链断言，深链不被吞掉。
- 修复 3（v03 财务 1366×768 1 例）：`workspace-professional.css` 的 `.workspace-professional` 规则覆盖 dense 压缩（summary 上下 16px、task 上下 12px、清单表头 20px、筛选 18px），叠加行内「下一步」后第三条底 805.75px > 768px。`src/workspace.css:2703-2720` 追加 `.workspace-professional.workspace-dense` 高优先级收紧规则（summary margin-block 8px、inbox-heading padding-top 10px、inbox-filters padding-bottom 10px、task padding-block 8px），仅收紧留白、不隐藏字段、不缩小按钮与可点击区域（employee 非 professional 不受影响）。复测：第三条底 747.75px（768 内余量 20.25px），见 `workflow/measure-after.log`（before：805.75px，`workflow/measure-before.json`）。
- 红→绿与验证命令：

| 检查 | 命令摘要 | 退出码 / 结果 |
|---|---|---|
| 红日志（修复前 dev 复现） | `E2E_WEB_PORT=18480 E2E_API_PORT=18400 npx playwright test e2e/imp02-shell.spec.ts e2e/ux-r1a.spec.ts e2e/v03-first-screen-density.spec.ts --reporter=list` | exit 1；6 failed / 8 passed（4.9m）：imp02 4 视口均无 `main` 可操作元素；ux-r1a:30 期望 `/workspace/firm` 未命中；v03:191 收到 805.75 > 768；日志 `workflow/red-dev.log` |
| 修复后 dev 定向 | 同上（`E2E_WEB_PORT=18480 E2E_API_PORT=18400`，`TMP`/`TEMP` 指向 `tmp_test/esbuild-tmp`） | exit 0；14 passed（1.5m），0 skipped / 0 failed；日志 `workflow/green-dev.log` |
| 修复后 preview 定向 | `E2E_FRONTEND_MODE=preview E2E_WEB_PORT=18580 E2E_API_PORT=18500 TMP/TEMP=<workspace tmp> npx playwright test <3 specs> --reporter=list` | exit 0；14 passed（2.0m），0 skipped；日志 `workflow/green-preview.log` |
| 岗位工作台单测 | `npx vitest run src/role-workbench.test.ts` | exit 0；5 passed（新增语义 main 用例通过） |
| 类型检查 | `npx tsc -p tsconfig.app.json --noEmit` | exit 0 |
| ESLint | `npx eslint src/RoleWorkbench.tsx src/role-workbench.test.ts` | exit 0 |
| Prettier | `npx prettier --check` 上述 5 个改动文件 | exit 0 |
| 前端预算 | `node scripts/frontend_budget.mjs` | exit 0；`violations: []`，`homeCss` 预算 145000 未超限 |
| 空白检查 | `git diff --check` | exit 0（仅并行未触及文件 CRLF 警告） |

- 截图：`workflow/after-finance-first-screen-1366.png`（1366×768 财务首屏，前三条完整露出、金额与入口同屏）、`workflow/after-workbench-desktop.png`、`workflow/after-workbench-mobile.png`（岗位工作台以 `main` 地标渲染）。
- 备注：preview 构建首次因 `C:\Users\Fei\AppData\Local\Temp\esbuild-*` ACL `Access is denied` 失败（环境问题，非代码）；将 `TMP`/`TEMP` 指向工作区 `tmp_test/esbuild-tmp` 后构建与 14 例通过，未修改依赖或构建配置。临时测量/截图 spec 已删除（`e2e/zz-measure-opt10.spec.ts`、`e2e/zz-capture-t26.spec.ts`），未改历史 SQL/checksum，未提交/推送/部署。
- 修改文件：`src/RoleWorkbench.tsx`（262/273/279/284/289/576）、`src/role-workbench.test.ts`（78-91）、`src/workspace.css`（2703-2720）、`e2e/imp02-shell.spec.ts`（44-47）、`e2e/ux-r1a.spec.ts`（30-46）。


## t29 — OPT01–OPT16 第二轮统一冻结验收（R2，2026-12-17）

- 执行人：release-engineer（attempt `2da0c193-a2bf-4ceb-a889-9b27239d9fcc`）；任务：在 t26–t28 修复 9 例确定性 E2E 后，对新候选统一冻结并重跑任务书全部本地门禁。证据根：`tmp_test/fsc-opt/20261217-final-r2/`；报告：`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217_R2.md`；机器汇总：`final-evidence-summary.json`。

### 候选冻结与变更归属

- HEAD `e162cdf6dff33101187c64c6679cd95bc549dd5d`；`source_files=3103 / source_sha256=07e29b4622d179ab983eab4ad9d7c03a7e1ab1ffc26384dad0b7749f13d18e01`；`migration_files=626 / migration_sha256=664fa05534c9c94fa7aaea42e4db1e046135cd45bb6ef75f3396dfbc37ce215e`（`candidate-freeze.json`）。相对 t17 冻结 `b1bc46…` 的变更仅 t26–t28 的 9 个已跟踪文件：`src/RoleWorkbench.tsx`、`src/role-workbench.css`、`src/workspace.css`、`src/role-workbench.test.ts`、`e2e/imp02-shell.spec.ts`、`e2e/ux-r1a.spec.ts`、`e2e/cashier-payment-desk.spec.ts`、`e2e/imp08-analysis.spec.ts`、`e2e/imp08-analysis-real.spec.ts`（+216/-28）；无 R2 新增 source 文件。验收前后指纹一致，`candidate_worktree_status_matches_freeze=true`、`git diff --check` exit 0。
- t26（6 例）：`RoleWorkbench` 根改语义 `<main aria-label="岗位工作台">`（三态）；`ux-r1a` 负责人根入口对齐 `/workspace/workbench`；`workspace.css`/`role-workbench.css` 收紧 1366×768 企业财务首屏；`role-workbench.test.ts` 新增 main 单测；`imp02-shell` 显式访问 `/workspace/workbench` 并断言唯一 main。修复后 dev/preview 14+14 passed（`tmp_test/fsc-opt/20261217-e2e-fix-r1/workflow/`）。
- t27（1 例）：`cashier-payment-desk.spec.ts` 同步出纳/复核职责互斥后的文案（“放款审批不可用”），保留 reviewer 409、finance 无 approve 权限、无提交按钮的同等安全断言；dev 1 passed 42.3s / preview 1 passed 1.1m；后端 `test_b05_payment_roles.py` + `test_b7_duty_roles.py` 16 passed（`.../payment/`）。
- t28（2 例）：`imp08-analysis.spec.ts`、`imp08-analysis-real.spec.ts` 精确化“子公司账套”定位、保留真实分析断言；dev/preview 通过。
- 以上 9 例在本轮全量 dev/preview 四分片及隔离固定组全部通过（隔离 fixed 组 imp02 8、ux 3、v03 3、cashier 1、imp08 2）。

### 静态、前端与发布预检

- 命令/脚本：`run_static.sh`、`run_frontend.sh`；日志 `logs/run_static_console.log`、`logs/run_frontend_console.log` 及各子日志。
- 结果：候选指纹、`git diff --check`、`migration_idempotency`、Ruff check/format、Bandit、`env_doctor`、`public_artifacts`、`check_secrets`、`pg_sql_hygiene`、`check_test_env` 全部 exit 0；`.venv311` 语法扫描 + 534 模块导入 sweep 通过；前端 format:check/lint/typecheck 通过，vitest **1761 passed**（7.19s），build 通过，budget artifactSha256 `24a5c2de3d1a223695667aeaa5c90e6387eb45940652ec7250563f86010fa50e`，vercel build/test、e2e gate 通过。
- `python scripts/check_release_candidate.py --mode technical --candidate <freeze> ...`：passed，`scope=n02_n03_only`、`readiness=n02_n03_technical_passed`、`worktree_clean=false`、`deployment_authorized=false`、`remote_state_verified=false`、`approval_verified=false`、`evidence_trust=local_reports_not_signed_attestations`（`logs/release_preflight_technical_final.json`）。
- `--mode release`：blocked `Release review requires a clean, committed candidate`；迁移复核校验拒绝 `migration review has not passed` 且旧快照 `39ebd12a…`（612 文件）与本轮 `664fa055…`（626）不匹配；`release_gate.py verify` 需远端 `resolve`，本任务禁止真实远端/未执行（NOT_RUN，不冒充通过）。
- 迁移编号：PG 最大 367 / 354 文件，SQLite 最大 273 / 272 文件，合计 626；不连续编号 91/136/137/239 由幂等检查解释；历史 SQL/checksum 与 `deploy/release/migration-review.json` 未改。

### PG16/17、A1、P01、G2 与容量

- 脚本：`prep_gates.py`（准备 fresh private 配置/DB）、`gates_per_major.sh {16,17}`、`run_p01_with_pg.py`、`run_capacity_all.sh`；日志 `logs/gates_pg16.log`/`gates_pg17.log`、`logs/p01_gate.log`、`logs/g2_*.log`。
- PG 门禁双版本：AK05 **172**（unified 3 / process 7 / attempt 27 / regression 135），C01 **34**，N02N03 **101**，review-logical **2**，review-policy **28**，isolated_ci **60 tests，0 failures/errors/skipped（97.416s）**；server_version_num 160015 / 170011；`pg16/*`、`pg17/*`。
- A1 升级：`pg16|17/a1_upgrade_verify.json` status passed；基线 335（ledger 322，P1 六表缺失）→ 升级应用 336–367（32 个），ledger 354，`ledger_checksums_verified=true`，467 表 RLS enabled/forced，4 个运行角色均无 superuser/bypassrls/createrole/createdb，errors []。
- P01：使用新 run `p01-env2`（`75fe388bc3fc4022a5163cf33588aa94`，独立 WSL 桥端口 25510、GoTrue auth ports 25511/25512，旧 env `7c63…` 的 `auth_digest_mismatch` 保留为失败证据）；regression **188 passed / 0 failed / 0 skipped（298.47s）**，joint 2/0（139.019s），identity 4/0（80.844s）；`scope=local-only`、候选与本轮冻结一致；`pg-final/p01/reports/summary.json`。
- G2 恢复（PG16/17）：`final-g2-restore-drill/report.json` both passed，16 项检查全 true（备份/恢复回执 hold/标记阻断/行与迁移一致/序列/RLS/业务写入/候选不变）；`object_storage.available=false`，仅本地原件目录。
- G2 容量（`g2_capacity_gate.py --companies 500 --levels 10,50 --rounds 1`，未用 `--allow-shed`）：both passed，`acceptance_mode=all_requests_completed`、`zero_errors=true`、`zero_admission_rejections=true`、`conservation=true`、`candidate_unchanged=true`、`review_export_isolation=true`；8 阶段共 4000 请求 0 错误；hot 50 客户端 p95 read/import：PG16 996.09/1787.86ms、PG17 990.43/1765.08ms；报告注明本地合成负载、非 SLA、不测 DB CPU。
- qa_mixed（200 家）：PG16/17 status passed，冷/热 5/20/50 客户端 6 阶段 errors 0。
- five_entity_mixed（60s）：PG16/17 status passed；月末 5 批 2 worker（2.446s / 2.489s，5/5 succeeded，10 worker tasks），simultaneous 200 请求 0 误，cross-process 40/40 conserved，`corrupt_copy_detected=true`，data_volume 475/1036 与 495/1078；无静默降级。
- 清理：仅停止本轮自有 P01 WSL bridge（run 75fe…）；未停止共享/他人服务；P01 共享 PG 集群保持不动；无部署。

### 浏览器验收、QA 四浏览器、tasks/core

- 浏览器：`browser/acceptance.spec.ts` + `browser/playwright.config.ts`（preview，18090/18010），`run_browser.sh`；`browser/report.json` expected 12 / skipped 0 / unexpected 0 / flaky 0，duration 119332.823ms，39 截图；视口 1440×900、1280×720、820×1180、390×844、360×800，覆盖五身份、表单正负例+无障碍错误、授权真持久化、loading 失败恢复。768×1024 顶栏溢出为 t17 实测既有遗留（非本轮引入、不在 t26–t28 范围），本轮用 820×1180 + 360×800，不宣称已修复 768。
- QA：`playwright.qa.config.ts` 4 project × 5 spec，96 用例；初跑 `TMP/TEMP` 指向含中文 `AI应用` 路径，94 passed / 2 failed（Firefox `dcp-r4-operations.spec.ts:59` 1280/390 `waitForEvent('download')` 5s 超时），初始报告保留 `qa-browser/report-initial.json`；默认 ASCII TMP 定向重跑 4 passed（`firefox-rerun-default-tmp.log`），全量重跑 `qa_exit=0`：**96 passed / 0 unexpected / 0 skipped / 0 flaky，344333.089ms（5.74m）**，5 suites errors 0，报告复制为 `qa-browser/report.json`；未修改 QA 断言。
- tasks：`run_e2e.mjs --mode both --suite tasks`（run `fb0aa6d7-cbcb-4a73-aee4-419f85130646`）dev 46/46、preview 46/46，summary passed、issues []。
- core：`run_e2e.mjs --mode both`，本轮 run `3a86c899-e223-43ab-ab68-0b0d73721f5c`（source `e7003ad1…`）dev 106/106、preview 106/106，summary passed、issues []。旧目录 `01518cf7-…` 为 10 月旧产物，不作本轮证据。
- 隔离环境：`.codex/e2e` 旧 DB 1084 项 / 1,879,214,205 字节移动（未删除）至 `tmp_test/fsc-opt/20261217-final-r2/quarantine-codex-e2e`（`move-manifest.json`），避免 C01 辅助函数扫描超时；这是环境清理，不改候选。

### 全量 E2E 四分片（dev / preview）与隔离复跑

- 脚本：`run_dev_shards.sh`（dev 端口 18100/18180、18200/18280、18300/18380、18400/18480）、`run_preview_shards.sh`（preview 19100/19180…19400/19480，错峰 40s 避免 dist 竞争）；每个分片独立 SQLite DB、独立 `PLAYWRIGHT_JSON_OUTPUT_NAME`，默认 ASCII `TMP/TEMP` 不覆盖。
- dev 四分片：s1 160/2（b4 `:88`、b8-b9 `:136`）、s2 150/6（opt15 ×2、p1 `:37/:193`、q04 ×2）、s3 155/2（tasks0712 ×2）、s4 154/2（tax04-sources `:8`、v06 `:282`）；**合计 619 passed / 12 failed / 0 skipped**。
- preview 四分片：s1 158/4（access-scope-policy 390、assistant-delivery-pages 1440、b4、b8-b9）、s2 148/8（imp06-readability、operations、opt15 ×2、p1 ×2、q04 ×2）、s3 153/4（role2-workspaces、role3-guidance、stage20-home-loading、tasks0712 390）、s4 156/0；**合计 615 passed / 16 failed / 0 skipped**。
- 隔离复跑（`run_isolated_r2.sh` / `run_followup_r2.sh`，独立新 DB、独占端口 18880/18800，单 spec 顺序）：
  - dev 失败：b4 2 passed、b8-b9 1、tasks0712 6、v06 9、opt15 2、p1 5、q04 2；tax04 首次因中文 TMP 2 fail/2 pass，全量默认 ASCII TMP 4/4 passed。合计 31 passed。
  - preview 独有失败：access-scope-policy 6、assistant-delivery-pages 14、imp06-readability 4、operations 2、role2-workspaces 7、role3-guidance 6、stage20-home-loading 9 — 全部 exit 0，共 48 passed。
  - 9 例确定性修复固定组：imp02 8、ux 3、v03 3、cashier 1、imp08 2 — 全部 exit 0，共 17 passed。
- 结论：分片失败均为高并发/共享资源或环境（中文 TMP）时序问题，隔离全部通过；未改测试断言/候选来换取绿色，报告如实披露分片非全绿（不得表述为全绿）。

### 清理、还原与交付

- esbuild 临时补丁：备份 `/c/dsh-tmp/esbuild-main.js.orig`，本轮结束后还原 `node_modules/esbuild/lib/main.js`，前后 sha256 均为 `61ec0ba144ff93f4bf0e96ad6fab6f430ede0aa13e27ace8063ed63ba416b3cd`（`final-evidence-summary.json` 的 `esbuild.restored_to_original=true`）。
- 已停本轮自有 P01 WSL bridge（run 75fe…），未停止共享/他人进程与证据。
- 报告：`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217_R2.md`；追加 `docs/CURRENT_ACCEPTANCE.md` 本节摘要；台账本节；`final-evidence-summary.json` 由 `collect_final.py` 生成并复核 `fingerprint_matches_freeze=true`。
- 边界：无提交/推送/部署/真实服务；历史 SQL/checksum 与 `migration-review.json` 未改；外部对象存储/OIDC/通知/模型/税局/真实试点/生产容量/远端 CI/人工审批均 NOT_RUN；F4 真实试点仍 blocked；release 发布门禁不通过。

---

## OPT01–OPT16 全量 E2E 串行复核（R3，t30，2026-12-17）

- 执行人：release-engineer（attempt `6274b415-b102-4b9d-9bdc-62b86a1ce50f`）；任务：保持同一冻结候选，不改源码/测试/配置，严格串行重跑 dev 四分片后 preview 四分片（631×2 用例），判断 R2 并发分片失败是否可在串行下消除；失败先隔离复跑；新建 R3 报告并追加记录。证据根：`tmp_test/fsc-opt/20261217-final-r3/`；报告：`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217_R3.md`；机器汇总：`final-evidence-summary.json`。
- 候选冻结与一致性：HEAD `e162cdf6dff33101187c64c6679cd95bc549dd5d`；`source_files=3103 / source_sha256=07e29b4622d179ab983eab4ad9d7c03a7e1ab1ffc26384dad0b7749f13d18e01`；`migration_files=626 / migration_sha256=664fa05534c9c94fa7aaea42e4db1e046135cd45bb6ef75f3396dfbc37ce215e`；验收前后指纹一致（`fingerprint_matches_start=true`）、`git diff --check` exit 0；未修改任何候选源码/测试/配置/脚本/迁移/`migration-review.json`；仅新增 R3 报告、追加验收记录与 `tmp_test` 证据。
- 严格串行方式：`run_serial_all.sh`，dev-shard1→2→3→4→preview-shard1→2→3→4，同一时刻仅 1 个 shard 进程；每片新 SQLite DB、独立端口（dev 18180/18100、18380/18300、18480/18400、18580/18500；preview 19180/19100、19280/19200、19380/19300、19480/19400）与独立 `--output`/`report.json`/stdout/exit 记录；`TMP=TEMP=TMPDIR=C:\Users\Fei\AppData\Local\Temp`（ASCII）；无重试（`retries:0`、`failOnFlakyTests:true`）。开始/结束：2026-12-17T11:02:17+08:00 / 13:29:15+08:00，共 8818s（2h26m58s）。
- **dev 串行结果**：s1 160 expected/2 unexpected（b4-documents-workbench、b8-b9-exception-pool），1197s，exit 1；s2 150/6（opt15 ×2、p1 ×2、q04 ×2），1389s，exit 1；s3 157/0，969s，exit 0；s4 156/0，820s，exit 0；合计 **623 passed / 8 failed / 0 skipped / 0 flaky**（631），4375s。
- **preview 串行结果**：s1 160/2（b4、b8-b9），1183s，exit 1；s2 150/6（opt15 ×2、p1 ×2、q04 ×2），1368s，exit 1；s3 156/1（**stage20-home-loading**，preview 独有），1104s，exit 1；s4 156/0，788s，exit 0；合计 **622 passed / 9 failed / 0 skipped / 0 flaky**（631），4443s。
- **合计**：1262 用例，**1245 passed / 17 failed / 0 skipped / 0 flaky**；失败涉及 6 个 spec / 9 个用例（b4、b8-b9、opt15 1440/390、p1 2 例、q04 desktop/mobile、stage20 preview 1 例）。相比 R2 并发（dev 619/631、preview 615/631）失败减少但**仍未全绿**；串行使 dev s3/s4、preview s4 全绿，preview s1/s2/s3 失败数由 4/8/4 降至 2/6/1。
- 失败证据：`e2e-shards/<shard>/report.json`、`stdout.log`、`command.txt`、`timing.txt`、`exit.txt`、`artifacts/`；汇总 `logs/shards_failures_extracted.json`。失败形态：b4 批量批准行 5s 不可见；b8-b9 `mine` 期望 0 实际 1；opt15 成员“吴倩”选项 1→0；p1 草稿行不可见/一例 90s 超时；q04 `expect(before).toBeTruthy()` 得 undefined；stage20 preview 夹具页等待“退出”按钮 90s 超时。
- **隔离复跑**（`run_isolated_r3.sh`，独立 DB/端口/输出，逐 spec）：b4 2 passed 59s、b8-b9 1 45s、opt15 2 43s、p1 5 53s、q04 2 44s、stage20(dev) 9 45s，全部 exit 0（dev 合计 21/21）；**stage20 preview 隔离（19580/19500）exit 1：8 passed / 1 failed（190s）**，失败仍在 `e2e/stage20-home-loading.spec.ts:257`。只读定位：源 `e2e/fixtures/auth-scope-harness.html` 存在（248 bytes），但 `dist/e2e/fixtures/` 只有 `n04-package-harness.html`、`p02-close-harness.html`，缺 `auth-scope-harness.html`；preview 只服务构建产物 → 确定性夹具缺失，非并发/时序/TMP；修复需新候选改测试/构建/静态资源，本轮冻结禁止。
- 归因与结论：b4、b8-b9、opt15、p1、q04 在两模式完整分片均复现、隔离通过，指向分片内顺序/共享状态/测试数据副作用依赖；stage20 为 preview 确定性夹具缺失；**不能宣称全量 E2E 全绿**，不能仅以并发环境解释残余失败。R3 只补 E2E 串行证据，R2 的 PG16/17、P01、恢复、容量、QA、浏览器、tasks/core、发布技术预检结论不变；发布门禁仍因 `migration-review.json` 未 verified、候选/提交状态与人工批准/远端 CI 不满足而 blocked；真实外部项仍 NOT_RUN。
- esbuild：preview 前临时 patch `node_modules/esbuild/lib/main.js` 大输入阈值（`input.length > 1024 * 1024 && false`），探针 build exit 0；补丁 sha `9c4bad1f48bc577bcbe16fc23abf186817079452a230718b8780fc6670f31240`，结束由 EXIT trap 还原为基线 sha `61ec0ba144ff93f4bf0e96ad6fab6f430ede0aa13e27ace8063ed63ba416b3cd`（`logs/esbuild_restore.log`、`final-evidence-summary.json` esbuild.restored_to_original=true）；`node_modules` 不在候选指纹内。
- 清理与边界：R3 端口（18100/18180…19500/19580）全部空闲，自有 runner/Playwright 进程均结束；未停止共享/他人服务或清理他人证据；旧 `.codex/e2e` 128 项（41 个 `accounting-*.db` 等，392,019,968 字节）移动至 `tmp_test/fsc-opt/20261217-final-r3/quarantine-codex-e2e-pre-run/`（`move-manifest.json`，未删除），R3 新 DB 保留在 `.codex/e2e`；未提交、未推送、未部署、未接真实服务、未改历史 SQL/checksum；未启动新常驻服务；`collect_r3.py` 复核 `fingerprint_matches_start=true`、`git_diff_check_exit=0`。
- 后续：captain 已指示 t30 如实收尾并标 completed（不再重跑 631×2、不代签 migration-review、不改产品/测试）；t31 将据 R3 结果补全范围，t32 在 t31 完成复核后执行最终 R4 统一全量验收（须新候选修复后重新冻结并执行全部门禁，不得拼接旧结果）。

---

## 最终验收后确定性 E2E 修复（R3 修复轮 t31，2026-12-17）

- 执行人：workflow-engineer（attempt `cb9225e5-2fa6-4fcd-9657-eb672328757c`）；任务：修复 t17 R3 最终验收报告的 6 类确定性 E2E 失败（b4、b8-b9、opt15×2、p1×2、q04×2、stage20 preview 1 例）；未改产品源码、未改历史 SQL/checksum、未放宽断言/跳过测试。证据根：`tmp_test/fsc-opt/20261217-r3-fixes/`。
- 红证据（复用 R3 串行全量）：dev-shard1（b4、b8-b9）、dev-shard2（opt15 选项 1→0、p1 行不可见/90s 超时、q04 `toBeTruthy` 得 undefined）、preview-shard3（stage20 夹具页等待超时）；明细见 `docs/FSC_OPT_FINAL_ACCEPTANCE_20261217_R3.md` 与 `tmp_test/fsc-opt/20261217-final-r3/e2e-shards/*/report.json`。
- 根因定位：共享 E2E 库中前置用例（如 `opt09-annual-matrix.spec.ts` 创建的 `000 OPT09 年度矩阵…` 等名称更靠前的账套）使各页面默认第一本账套与复核/经办初始账套不一致，导致草稿/待办/异常/职责矩阵落到不同账套；`q04` 的 `/api/delivery/followups?limit=50` 在共享库中超出首页条数；`stage20` preview 因 `vite.config.ts` 的 `E2E_LOCAL_ISOLATION=1` 构建输入缺少 `e2e/fixtures/auth-scope-harness.html`（源码存在、`dist/e2e/fixtures/` 缺失）。
- 修复内容：
  - 新增 `e2e/seed-book.ts`：`seedBookId(request)` 分页遍历 `/api/workbench?limit=100` 精确定位种子账套 `宁波澄光精密科技有限公司 · 2026-10`；`selectSeedBook(page, bookId, label='当前账套')` 仅当选中值不同才切换并断言生效。
  - `e2e/b4-documents-workbench.spec.ts`：明确先选种子账套，persona 切换后重新选种子账套；移除依赖「选项：checked」的 `selectBookByLabel`。
  - `e2e/b8-b9-exception-pool.spec.ts`：异常池与单据共享账套状态，初始选种子账套；`switchPoolBook` 在当前值相同则直接返回；新建草稿/打开原单据后保持种子账套；基线增量断言保留。
  - `e2e/p1-documents-workbench.spec.ts`：各 persona 切换后选种子账套；3 处 `.dw-table .dw-status` 全局筛选改为按草稿摘要行内 `toContainText`（等价语义，消除同库跨用例严格模式歧义）。
  - `e2e/q04-client-signing.spec.ts`：`allFollowups` 按 `/api/delivery/followups?limit=200&offset=` 与 `pagination.next_offset` 翻页聚合待处理/已处理，不再依赖首页 50 条。
  - `e2e/opt15-five-role-pilot.spec.ts`：在选定账套上确保 `local-reviewer`（吴倩）具备账套 reviewer 成员资格（已存在则不动，缺失则 PUT 并在 finally 仅删除本次新增），使职责矩阵含吴倩并满足「复核职责不得授予已具备编辑权限账号」的 409 规则。
  - `vite.config.ts`：仅在 `E2E_LOCAL_ISOLATION === '1'` 的隔离构建输入加入 `authScope: 'e2e/fixtures/auth-scope-harness.html'`；生产构建 `npm run build` exit 0 后 `find dist -name '*harness*'` 无结果，不包含测试夹具。
- 验证（全部 0 skipped；日志均在 `tmp_test/fsc-opt/20261217-r3-fixes/`）：
  - dev 定向：`dev-batch1.log`（b4 2 + opt15 2 passed；b8-b9 首跑发现「共享账套已是种子值无需切换」导致 waitForResponse 超时，修正后通过）、`dev-p1-q04.log` 7 passed、`dev-b8b9.log` 1 passed。
  - dev 共享库污染回归：`dev-polluted-b4-b8b9.log`（opt09-annual-matrix + b4 + b8-b9，4 passed）、`dev-polluted-p1-q04-opt15.log`（opt09 + opt15 + p1 + q04，10 passed）、`dev-b4-p1.log`（7 passed）。
  - dev 跨用例组合：`dev-polluted-all.log` 中 B4 与 P1 同库时暴露 P1 原有 `.dw-status` 全局筛选严格模式歧义（2 元素），已按行收紧后通过。
  - preview（`E2E_FRONTEND_MODE=preview`，18480/18400）：`preview-all.log` 20 passed / 1 failed（唯一失败为上述 P1 跨用例严格模式，非 R3 既有失败）；修正后 `preview-b4-p1.log` 7 passed；其中 `stage20-home-loading.spec.ts` 9/9 passed，验证 authScope 夹具构建输入生效。
  - 静态：`npx prettier --check` 全部匹配、`npx tsc -p tsconfig.app.json --noEmit` exit 0、e2e 文件独立 `tsc` 无错误、`git diff --check` exit 0、`npm run build` exit 0。
- 状态与事件：测试期间观察到 2026-12-17 14:19:30 工作区出现提交 `4c852abb035c17dddf7094a05e4f45d29947e7c9`（author/committer `j051048 <290234316@qq.com>`，父 `e162cdf6`，14:19:41 推送至 `origin/main`）；本人及子进程未执行任何 `git add/commit/push`（仅只读 git 查询与测试/检查命令），已立即向 captain 说明。该提交包含本任务全部 e2e 改动（`e2e/seed-book.ts`、b4/b8-b9/p1/opt15/q04、`vite.config.ts`）与 14:17 的 P1 行级加固；核对时 `HEAD=origin/main=4c852abb`、`git status --short` 无输出。未 reset/revert/force-push。
- 边界：未改产品源码、历史 SQL/checksum、`migration-review.json`；未提交/推送/部署/接真实服务；未改 6 例之外既有未提交改动。未运行全量 631×2 E2E（由 t32/R4 新候选统一验收）；本轮结论仅覆盖定向 dev/preview 与相关回归。

---

## 最终验收 R4（t32，2026-12-17）— BLOCKED 中止

- 执行人：release-engineer（attempt `3810b974-8129-4c51-aa2c-fe8f72e1659f`）；报告：`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217_R4.md`；证据：`tmp_test/fsc-opt/20261217-final-r4/`。
- 候选冻结：HEAD `4c852abb035c17dddf7094a05e4f45d29947e7c9`，source_files=3104 / `2843e056b3ffa74ca0ad529d21123c8c88702c3bf77baef20b998092e7c54327`，migration_files=626 / `664fa05534c9c94fa7aaea42e4db1e046135cd45bb6ef75f3396dfbc37ce215e`；冻结时工作树仅 `M docs/FSC_OPT_EXECUTION_STATUS_20261216.md`（t31 追加）。本轮未修改候选源码/测试/配置/迁移/历史 SQL/checksum/`migration-review.json`。
- **阻断项（停止其余门禁）**：后端完整回归（与 CI `.github/workflows/accounting.yml:73-81` 同命令）确定性失败——`nexus_backend/tests/test_accounting.py::test_export_receipts_survive_close_and_remain_scoped`：`test_accounting.py:356` `assert detail == receipt`，`detail` 多出 `read_only: False`、`synthetic_lineage: False`（`service.py:1633-1638` 返回字段；相关行由 HEAD `4c852abb` 引入）。隔离复跑 1 failed（16.51s），`logs/backend_failure_isolated.log`；全量进程见 1 个 F 后于约 6% 终止，完整计数未取得。按 captain“任一失败如实记录并停下回报”的指示中止，未通过跳过/放宽/重试/拼旧报告处理。
- 已通过项（仅本轮 R4 证据）：静态/迁移 12 项全部 exit 0（`logs/static_exits.txt`）；前端 9 项全部 exit 0（format/lint/typecheck/Vitest 204 files 1761 tests/build/budget/vercel-build/e2e:gate 111 pass；`logs/frontend_exits.txt`）；生产 `dist` 无 `auth-scope` harness（`logs/prod_dist_check.log`）；PG16/17 fresh 库准备 exit 0；A1 升级校验 PG16 `160015`、PG17 `170011` 均 passed（`pg16|17/a1_upgrade_verify.json`）。
- 中止未取得结果：后端完整回归完整计数；PG16/17 全链路（AK05 起步时终止）；P01（已建新 run `a67e6f376127418f9ad75653b1c4273c`/env `825ddd0349984027afe7b25b7ee4f005`，pinned GoTrue `c66b5efc…`，门禁被终止）；P02；G2 容量/恢复演练、qa_mixed、five_entity、browser 12、QA 96、core 106×2、tasks 46×2、全量 E2E 631×2；发布预检/迁移复核均未完成或 blocked。以上不得以 R2/R3 结果替代。
- 外部提交事件：14:19:30 +0800 出现 `4c852abb`（author `j051048`，父 `e162cdf6`），14:19:41 观察到推送 `origin/main`；非本成员所为（本轮无任何 git add/commit/push），已记录于报告 §6，不 reset/revert/force-push。
- 清理：本轮后台任务全部终止；P01 bridge 停止，四集群以 `pg_ctl -m fast -w stop` 停止并保留数据（`p01-env2` 已被中止 gate 标为 single-use，下轮新建）；esbuild 已还原并核对 sha256=`61ec0ba144ff93f4bf0e96ad6fab6f430ede0aa13e27ace8063ed63ba416b3cd`；目标端口空闲；`.codex/e2e` 旧 66 项/280,313,357 字节移至 `tmp_test/fsc-opt/20261217-final-r4/quarantine-codex-e2e-pre-run`（未删除）。发布门禁 blocked；真实外部项 NOT_RUN。

---

## 后端历史迁移恢复与全量绿灯（t35，2026-12-17）— 未取得全量绿灯（按指示收敛）

- 执行人：workflow-engineer（attempt `c3af89a2-989c-4ea8-8ce2-5ff0274145b1`）；基线 HEAD `4c852abb035c17dddf7094a05e4f45d29947e7c9`；未提交/暂存/推送/部署/接真实服务。证据根：`tmp_test/fsc-opt/20261217-backend-fix2/`。
- 改动：`nexus_backend/migrations/sqlite/268_opt02_funding_sources.sql` 用 `git show HEAD:...` 恢复为 HEAD 原字节（撤销 t33 唯一一行 `-- compatibility: incremental` 注释；`git diff` 为空）；`nexus_backend/tests/migration_structure_debt.json` 追加 1 条精确历史债（entries 146→147：dialect=sqlite、file=`268_opt02_funding_sources.sql`、sha256=`6d6899381809320764e7fc7f1249ab370053951820d80d01b17bc13ce99155b3`、理由「4c852abb 引入的已冻结历史迁移缺 compatibility 头，禁止改 bytes/checksum，仅登记该精确摘要；新迁移仍须兼容头」）；保留 t33 其余改动（3 个测试契约修复、4 个 app 文件显式 `write_scope`、新 PG 迁移 `368_opt_money_cents_bigint.sql`）不动。
- 定向证据（本轮，不构成全量绿）：`test_migration_structure.py test_migration_compatibility.py test_migration_money_types.py test_write_scope_baseline.py test_ak05_postgres_gate.py` **63 passed** in 18.48s（`green/targeted_structure.log`，含 debt 条目不失效与恢复后 268 结构通过）；`test_accounting.py test_postgres_integration.py test_pg_sql_hygiene.py`（CI 等价 PG 环境）**65 passed** in 73.96s（`green/targeted_accounting_pg.log`，含导出回执契约与 PG 集成 17 项）；`test_opt10_backup_encryption_postgres.py` 隔离 **1 passed** in 9.12s（`green/isolated_opt10_backup_green.log`；缺失 `pg_dump` 时隔离红 `red/isolated_opt10_backup_red.log`）。
- 环境补充（仅测试夹具，不属仓库改动）：本机 Windows 无原生 `pg_dump`，t33 全量中唯一暴露的失败 `test_opt10_backup_encryption_postgres.py::test_postgres_encrypted_backup_and_verify` 由 WSL16 `pg_dump` 桥（`pgtools/wsl_pg_server.py` + `pgtool_shim.cs` 编译的 `pg_dump.exe`/`pg_restore.exe`，`run_green_full.sh` 前置 PATH）解决；`wsl.exe` 从 Python 子进程调用被环境拒绝（`Wsl/E_ACCESSDENIED`），故走 WSL 侧监听 + Windows shim。
- 全量后端回归：与 CI 同命令 + CI 等价 PG 环境（`accounting_ci_local_green` 重建并 migrate 至 368，`check_pg_test_target.py` 就绪 355 版本）。attempt1（17:01 起）在 56% 前唯一失败为上述 pg_dump 缺失、无完整汇总；attempt2（18:55:50 起，job `bash-e411fb5e8f9a4c84`）记录到 **25%**（`green/full_green.log` 2127 字节，mtime 19:30），可见输出中 0 个 F、无 E，**未运行至结束，无 exit code、无 passed/failed/skipped 汇总、无 JUnit**。**结论：未取得全量绿灯，不声称全绿。** 依据用户与队长 2026-12-17 20:52 指示（停止全量后端 pytest 长跑、不再重启任何测试）收敛；之后未启动任何 pytest/新测试；无遗留 pytest 进程。全量后端与 PG 全链路最终验证留待统一验收轮完成。
- 未关闭问题：完整后端回归未完成；t33 全量红测 54 failed 中的其余「268 取证污染/缺 CI 环境」类失败未逐项复验（分类见 `tmp_test/fsc-opt/20261217-backend-fix/red/`）；本轮不清洗/回退他人 `docs/` 改动。下一轮统一验收须在最终候选上重跑完整后端与 PG 门禁。
- 其他：全量期间按约束未改历史 SQL/checksum、未改 `migration-review.json`、未改测试断言使其跳过/弱化、未新增 skip/xfail；所有桥文件与日志仅位于 `tmp_test/` 证据目录。
