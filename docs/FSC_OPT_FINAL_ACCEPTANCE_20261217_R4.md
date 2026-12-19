<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# FSC OPT01–OPT16 最终候选全量验收报告（R4，t32）— BLOCKED

- 验收执行：release-engineer（任务 t32，attempt `3810b974-8129-4c51-aa2c-fe8f72e1659f`；团队 `fsc-opt01-16`）
- 验收时间：2026-12-17（Asia/Shanghai）
- 任务书：`docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md`
- 证据目录：`tmp_test/fsc-opt/20261217-final-r4/`
- 前轮报告（不覆盖、不改写）：`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217_R2.md`、`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217_R3.md`、`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217.md`
- **状态：BLOCKED / 中止。** 在“后端完整回归”发现确定性失败后，按 captain“任一失败如实记录并停下回报，不得以放宽/跳过/重试/拼旧报告通过”的明确指示，停止其余门禁并收尾；**本轮不构成全量验收通过，也未完成全部门禁**。下轮须在新候选上从零重跑，不能拼接 R2/R3 或本轮部分结果。

## 1. 候选冻结与工作树

| 项 | 值 |
| --- | --- |
| HEAD | `4c852abb035c17dddf7094a05e4f45d29947e7c9` |
| source_files / source_sha256 | 3104 / `2843e056b3ffa74ca0ad529d21123c8c88702c3bf77baef20b998092e7c54327` |
| migration_files / migration_sha256 | 626 / `664fa05534c9c94fa7aaea42e4db1e046135cd45bb6ef75f3396dfbc37ce215e` |
| 冻结文件 | `tmp_test/fsc-opt/20261217-final-r4/candidate-freeze.json`、`logs/freeze_metadata.txt` |
| 冻结时工作树 | 仅 `M docs/FSC_OPT_EXECUTION_STATUS_20261216.md`（已有 t31 台账追加 24 行，不属于候选指纹）；`git diff --check` exit 0 |
| 相对 `e162cdf6` | `4c852abb` 提交 286 files changed, 59789 insertions(+), 3740 deletions(-)（包含 t25–t31 改动及文档/测试；外部提交见 §6） |
| 本轮候选修改 | 无。未修改源码/测试/配置/迁移/历史 SQL/checksum/`deploy/release/migration-review.json`；仅新增本报告、追加验收记录与 `tmp_test` 证据 |

## 2. 阻断项：后端完整回归确定性失败

- 执行命令与 CI `.github/workflows/accounting.yml:73-81` 一致（由 `tmp_test/fsc-opt/20261217-final-r4/run_backend_full.sh` 启动；忽略 8 个 PG 专项文件）：
  `python -m pytest nexus_backend/tests -q --ignore=... --junitxml=tmp_test/fsc-opt/20261217-final-r4/backend-full-regression.xml`
- 全量进程运行到约 6% 时出现第 1 个 `F`（此前其余为通过/跳过），为避免继续浪费时间按指示终止；完整通过/失败总数未取得。
- 已对首个失败做隔离复验（独立执行，确定性复现）：
  - 用例：`nexus_backend/tests/test_accounting.py::test_export_receipts_survive_close_and_remain_scoped`
  - 结果：`1 failed in 16.51s`，exit 1；证据 `tmp_test/fsc-opt/20261217-final-r4/logs/backend_failure_isolated.log`
  - 失败位置：`nexus_backend/tests/test_accounting.py:356`
  - 断言：`assert detail == receipt`
  - 差异：`detail` 在 `detail.pop("ledger_authority")` 后仍比 `receipt` 多两个字段：`read_only: False`、`synthetic_lineage: False`（其余 6 项相同）。
- 根因（只读定位，未修改）：
  - `nexus_backend/app/accounting/service.py:1633-1638` 的 `get_export()` 返回 `purpose`、`rehearsal`、`synthetic_lineage`、`read_only`、`ledger_authority`。
  - `nexus_backend/tests/test_accounting.py:354-356` 仅 `pop("ledger_authority")` 后即断言与 `receipt` 全等，未同步处理新增的两个字段。
  - `git blame` 显示服务与测试相关行均由当前 HEAD 提交 `4c852abb` 引入（author/committer `j051048`，2026-12-17 14:19:30 +0800）。
- 结论：这是当前冻结候选上确定性、可复现的后端回归失败；CI 的同一条命令也会失败。因候选冻结且禁止修改产品/测试，无法在本轮修复，不通过跳过/放宽断言/只重试的方式掩盖。

## 3. 已完成的通过项（仅这些项）

| 门槛 | 结果 | 证据/说明 |
| --- | --- | --- |
| 静态与迁移检查（12 项） | **全部 exit 0** | `candidate_fingerprint`、`git_diff_check`、`migration_idempotency`、`ruff_check`、`ruff_format_check`、`bandit`、`python311_compat --require-python311`、`env_doctor`、`public_artifacts`、`check_secrets`、`pg_sql_hygiene`、`check_test_env`；`logs/static_exits.txt` 与各日志 |
| 前端（9 项） | **全部 exit 0** | Prettier format:check、ESLint、tsc typecheck、Vitest（204 files / 1761 tests passed）、生产 build、frontend-budget、vercel-build、e2e:gate（111 pass / 0 fail / 0 skip）；`logs/frontend_exits.txt`；构建于 14:32 完成 |
| 生产构建夹具边界 | **通过** | 构建后 `dist` 256 files；`find/grep dist` 未发现 `auth-scope` harness 文件或内容（`PROD_DIST_CONTAINS_AUTH_SCOPE_HARNESS=no`，`logs/prod_dist_check.log`） |
| PG16/17 fresh 库准备 | **passed** | `logs/prep_exits.txt`：`prep_pg16 exit=0`、`prep_pg17 exit=0`；生成 `private/pg16|17/{ak05,n02n03,c01,review_policy,review_logical,isolated_ci,g2cap,restore,qamixed,five}/` 配置（仅新建库） |
| A1 空库/旧升级校验 | **PG16、PG17 均 passed** | `pg16/a1_upgrade_verify.json`（server_version_num `160015`）、`pg17/a1_upgrade_verify.json`（`170011`）；`a1_pg16/17.log`、`logs/a1_exits.txt` |

## 4. 因失败而中止、未取得结果的门槛（不得引用 R2/R3 充当结果）

- 后端完整回归：中止于约 6%，仅确认首个确定性失败；完整计数/其余测试是否失败未取得（未完成）。
- PG16.15 / PG17.11 全链路（AK05、N02/N03、C01、review policy/logical、isolated_ci）：fresh 库已准备，但门禁进程在 AK05 起步阶段被终止，**无本轮结果**。
- P01 恢复三阶段（regression/joint/identity）：`prepare`→`bootstrap`→`new-pair`→`bridge-start` 已完成，新建只读源/空目标对 `runs/a67e6f376127418f9ad75653b1c4273c`（环境 `825ddd0349984027afe7b25b7ee4f005`，pinned GoTrue sha256 `c66b5efc…`）；P01 门禁启动后因中止被终止，**无结果**；P02 浏览器门禁未启动。
- G2 500 家容量/恢复演练、QA 混合 200 家、五法人混合、官方 G2 容量与恢复、QA 四浏览器 96、五身份×五视口浏览器 12、core/tasks E2E（106/46×2）、全量 E2E dev 4 片 + preview 4 片（631×2）：**均未运行/无本轮结果**。
- 发布技术预检、迁移复核与发布门禁：**未运行/仍不满足**。`deploy/release/migration-review.json` 保持旧快照 `pending_postgres_apply`（612 文件 `39ebd12a…`，对应当前 626 文件/`664fa055…` 不匹配，不代签）；候选 HEAD 虽有提交，但工作树非干净且后端回归失败；人工迁移复核/发布批准/远端 CI 均不存在，发布门禁 **blocked**。
- 真实外部项：对象存储恢复、真实 OIDC/SSO、通知/模型、真实 T+/税局回执、真实试点、生产/云容量与长时浸泡等仍 **NOT_RUN / BLOCKED**。

## 5. 环境、清理与自保边界

- 运行环境：Windows 主机 + WSL Ubuntu-22.04；Python `.venv` 3.14.1（后端/包管理）、受限解释器 3.11 sweep；Node/npm/Vite；PG16.15@25731、PG17.11@25732 共享集群仅创建新库；P01 使用 WSL 自建 PG16/17 四集群（25496–25499）及 pinned GoTrue（25511+）。
- **esbuild 临时补丁已还原**：构建/测试前按前轮经验临时修改 `node_modules/esbuild/lib/main.js` 大输入阈值（为规避 Windows esbuild 临时文件 `Access is denied`，`input.length > 1024 * 1024 && false`），原文件备份 `logs/esbuild-main.js.orig-r4`；收尾 `cp` 还原并核对 sha256=`61ec0ba144ff93f4bf0e96ad6fab6f430ede0aa13e27ace8063ed63ba416b3cd`（与原文件一致）。`node_modules` 不计入候选指纹。
- **进程清理**：本轮启动的后台任务（后端回归、P01、PG16/17 门禁）全部终止；静态、前端、PG 准备、A1 已完成。P01 bridge 已停止；四集群因中止时存在单次 claim 未用 `p01_local_recovery_env.py stop`，改为 WSL `pg_ctl -m fast -w stop` 直接停止，数据保留、未删除；`p01-env2` 已被中止的 gate 标记为 single-use claim（`gate-claim.json` / `gate-active.json`），**不得复用**，下轮须新建环境/run。目标 host 端口（18000–19480、P02/browser/QA 等）与 P01 端口 25496–25512 均空闲。未停止共享服务或清理他人证据；保留作废的 `p01-env`（默认 GoTrue hash 不符，未 bootstrap）。
- 旧 E2E 数据库：`.codex/e2e` 原有 66 项、280,313,357 字节全部移动（未删除）到 `tmp_test/fsc-opt/20261217-final-r4/quarantine-codex-e2e-pre-run/`，`move-manifest.json` 记录；当前 `.codex/e2e` 为空（本轮未启动 E2E，未产生新库）。
- 未提交、未推送、未部署、未接真实服务；未执行 `git reset/revert/force-push`；未改历史 SQL/checksum 与 `migration-review.json`。

## 6. 外部提交与约束偏离记录（事实记录，不追责、不改写历史）

- 2026-12-17 14:19:30 +0800 工作区出现提交 `4c852abb035c17dddf7094a05e4f45d29947e7c9`（author/committer `j051048 <290234316@qq.com>`，父 `e162cdf6`，提交信息 `feat(fsc): 完成 OPT01-OPT16 优化项落地与验收材料`）。
- 14:19:41 观察到 `origin/main` 被推送到该提交（`main 4c852abb [origin/main]`）。
- 该提交非本成员（release-engineer）所为：本轮仅执行只读 git 查询与验收命令，未执行任何 `git add/commit/push`；captain 已记录事件且 t30/t31 成员均书面否认。本轮按 captain 指示以当前 HEAD `4c852abb` 冻结验收，不 reset/revert，不改写历史，不 force-push。
- 约束偏离/风险：候选仓库在验收准备阶段被外部提交并推送至远端；虽工作树内容与此前一致，但行为违反“不提交、不推送”的任务边界，且提交后暴露的后端回归失败说明该提交树本身需修复；发布门禁因此更不可能通过，需人工复核与后续新候选重新验收。原 `e162cdf6` 不能作为候选替代，也不能拼接其旧证据。

## 7. 后续与解除阻断条件

1. 由具备相应权限的成员/负责人修复后端回归失败：二选一——让 `AccountingService.get_export()` 对外契约与测试期望一致，或在测试中同步处理新增只读字段（不得删除/放宽其他断言）；并排查完整后端回归是否还有其他失败。
2. 修复后形成新候选并重新冻结全部指纹；在干净、无未授权提交/推送风险的流程下从零重跑：静态、后端完整回归、前端全量、PG16/17 门禁链、P01/P02、G2 容量/恢复/QA 混合/五法人混合、QA 四浏览器、五身份×五视口、core/tasks、全量 E2E dev 4 片 + preview 4 片（严格串行、0 skip/0 flaky），以及发布预检与迁移复核。
3. 发布门禁解除前需人工更新并通过 `deploy/release/migration-review.json`（当前旧快照不匹配，禁止代签），并满足干净已提交候选、批准与远端 CI 等发布条件；真实外部项仍需真实环境/授权，不能以本地合成结果代替。
4. 本轮证据保留于 `tmp_test/fsc-opt/20261217-final-r4/`（`candidate-freeze.json`、`logs/`、`private/`、`p01-env/`、`p01-env2/`、`browser/`、`run_*.sh` 等）；不得删除或拼接篡改。

---

**最终状态：BLOCKED（未通过）。** 后端完整回归在当前候选上确定性失败；其余门禁按指示中止，未完成。发布门禁 blocked；真实外部项 NOT_RUN。
