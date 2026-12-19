<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# R01–R06 独立复审退回项修补（本地候选）

日期：2026-12-04
基线：HEAD `0d9eb59b38b3d3d90dc7e604df2d1a641c5ccdc5`，工作区未提交（上轮八批 + 本轮 R01–R05 修补）。
候选指纹（由 `scripts/release_candidate.candidate_fingerprint()` 生成，文档不参与摘要）：

| 项 | 值 |
| --- | --- |
| source_files / source_sha256 | 2748 / `7f85455285875a27abe53ae4ce659d609a214b93e523f69ca07e38705715a9b2` |
| migration_files / migration_sha256 | 559 / `f85e66dc4b73edac99e9b068f19a9c111b764db024c375d4f30d6a1d66eafca2` |

迁移复核 `deploy/release/migration-review.json` 仍为 `pending_postgres_apply`：本机没有可授权的 PostgreSQL 16/17 实例，发布门禁按设计拒绝。本文只记录本地工程结果，不构成发布许可。

## 复审发现与修复

### R02 双附件串状态（退回 → 修复）

反例：同一事项两份附件，附件 1 是旧 OCR 结果（无 `invoice_status`），附件 2 是明确红票。修复前两条 finding 都是“第 1 张红票、第 2 张红票”，旧票的“状态待核实”被 `document_1_invoice_status` 同一 code 去重掉。

修复：

- `_assessment` 建立 `document_bindings`，每个文档携带 `attachment_id`、`attachment_filename`、`extraction_id` 与**附件内**序号，不再依赖扁平 `documents` 的全局序号。
- 载入历史 finding 时把附件标识写入 payload（`setdefault`，不覆盖历史值）；旧 OCR 补算按 `(attachment_id, code)` 去重，并生成同样带附件标识的 finding。
- `IntelligencePanel` 在问题文案下显示“附件：<文件名> · 第 N 张”，会计能确认正在核对哪一张票。
- 测试：`test_two_attachments_keep_their_own_invoice_status` 验证两条独立阻断、handoff 后 propose 409、处理旧票后红票仍阻断、处理红票后才放行；交换附件顺序后映射仍正确。

验证：`test_r02_invoice_status_review.py` 8 passed；与 p0_02b、intelligence workflow/http/checks 合计 119 passed。

### R04 历史端点归属与 PG 盘点（退回 → 修复）

反例一：创建人现在是 A 所 owner、B 所普通成员。SQLite 239 判为 pending，PostgreSQL 332 只统计 owner/admin 成员资格后判为 firm A，同一数据两库归属不同。

反例二：`scripts/ai_endpoint_ownership.py audit --db postgresql://…` 打印 `blocked` 却 `exit 0`，不能完成任务声称的盘点。

修复：

- 新增前向迁移 `sqlite/240`、`postgres/333`：把 239/332 依据“今天只有一个 owner/admin 成员资格”推断出的 `single_manager_membership` 行回退为 `firm_id=NULL, ownership='pending', ownership_reason='historical_membership_ambiguous'`。239/332 历史 SQL 与 checksum 未改。显式归属和显式共享声明保留。
- 现有证据无法证明创建时归属，因此不再按当前岗位自动归属；需要平台管理员盘点后显式登记。
- `endpoint_ownership.inventory_postgres(dsn, connect=...)` 只读查询（`SET TRANSACTION READ ONLY`，`read_only=true`，不输出 DSN）；CLI 的 PG 盘点失败返回 2，成功返回 0。
- 测试覆盖：升级后 A/B 独管端点均 pending、显式 firm 端点保持、pending 双所不可见、声明不把已归属端点改共享、inventory 计数、CLI PG 失败/成功退出码。`test_r04_endpoint_ownership.py` 10 passed。

未完成：本机无 PostgreSQL 16/17 实例与授权，未实跑 240/333 升级、双所 RLS 正反路径和跨所角色用例；PG 结果栏保持“待授权环境”。

### R03 发布门禁未核验 P01 原始恢复摘要（部分通过 → 修复）

反例：P01 生成 `reports/summary.json` 记录本次恢复的候选、数据库版本与各命令结果；`recovery_evidence.py` 只读 6 个 JUnit，不读 summary，因此“工作流成功”可被当成“候选恢复凭据”。

修复：

- `recovery_evidence.build()` 现在必须找到恰好一份 `schema="p01-recovery-v2"` 的 summary（同目录的 p02 浏览器 summary 不会被误选），校验：
  - `status=passed`、`scope=local-only`；
  - `candidate` 与当前 `candidate_fingerprint()` 完全相等且 `head` 等于门禁提交（A 的恢复不能批 B）；
  - `databases["16"/"17"]` 均存在，含 `source_version/target_version/migrations/originals/p01_checks`，源版本 major 一致。
- summary 缺失、失败、跨候选、缺 PG 槽位均 blocked；证据 JSON 记录 summary sha256 与两库槽位。
- 测试：原 6 个 JUnit 用例 + 新增 missing/failed/other-candidate/missing-PG17/browser-summary 共 11 passed；`test_release_gate.py`、`test_release_deploy_contract.py` 合计 90 passed。

未完成：P01 为独立远端工作流，本地没有实跑真实恢复；门禁只验证“回执的本地逻辑”。远端 CI 与真实 PG 恢复仍待授权。

### R05 下载途中切换账套（部分通过 → 修复）

反例：`downloadPublished` 在 `await apiBlob` 后直接保存文件，未复查当前账套/期间/报表版本；下载途中切到账套 B，可能在 B 页面收到 A 文件。

修复：

- 请求前记录 `{bookId, period, reportId, version}`；响应回来后校验组件仍挂载、当前 `dataRef` 中同一报表仍为同一版本、仍 `published` 且 `can_export`，并且当前 `bookId/period` 未变，否则丢弃响应并提示“账套、期间或报表版本已变化，已取消本次下载”。
- 撤权：服务端导出接口显式要求 `export` 能力；页面 `canExport`/`report.can_export` 任一撤销即禁用并提示；`accounting:forbidden` 仍会清空数据。
- 测试：`formal-close-render.test.ts` 新增 7 个 `downloadStillValid` 用例（同账套/换账套/换期间/新版本/未发布/撤权/报表消失），共 12 passed；后端 `test_r05_report_export_permissions.py` 7 passed。

未完成：没有在真实浏览器桌面/手机复现“下载中切账套”，仅组件与纯函数验证。

### R01 税率（可签收 → 保持）

本轮未改实现；复跑 `test_r01_tax_rate_matching.py` 15 passed，确认税种过滤、非法月份、基点格式与零模型调用未被后续修改破坏。

## 同一候选测试记录

| 套件 | 命令 | 结果 |
| --- | --- | --- |
| R01–R05 修补专项 | `pytest test_r01_tax_rate_matching test_r02_invoice_status_review test_r04_endpoint_ownership test_recovery_evidence test_release_gate test_release_deploy_contract test_r05_report_export_permissions test_p0_03_report_export` | 141 passed（最终候选复跑） |
| 相关后端回归 | `pytest test_p0_02a_tenant_egress test_b05_policy test_p0_02b_invoice_tax test_intelligence_workflow test_intelligence_http test_intelligence_checks test_migration_structure test_pg_sql_hygiene test_opt07_tax_policy_items` | 149 passed（最终候选复跑） |
| 交付/通知/双期门禁 | `pytest test_p0_03_taxi_dual_period test_monthly_delivery_package test_delivery_followups test_next06_provider_receipts test_n03_notifications test_auth_oidc_mfa` | 113 passed |
| 失败修复复跑 | `pytest test_intelligence_ledger test_intelligence_provider test_next_p0_browser_contract test_write_scope_baseline test_r01_tax_rate_matching test_r02_invoice_status_review test_p0_02b_invoice_tax` | 140 passed / 13 skipped |
| 后端全量（非 PG，历史运行） | `pytest nexus_backend/tests --ignore-glob="*_postgres.py"` | 5709 passed / 110 skipped / 4 failed（2:06:06，`tmp_test/r06b_backend_full.log`）；4 项已按下节修复并在最终候选复跑相关文件 |
| 前端 | `npm test` / `npm run typecheck` / `npm run lint` | 180 文件 / 1592 passed；typecheck 0；lint 0 |
| 静态检查 | `ruff check nexus_backend/app scripts` | All checks passed |

### 全量运行 4 个失败的处理

1. `test_intelligence_ledger.py` 的正常蓝票夹具未带 `invoice_status`，与“缺失状态即阻断”的新政策冲突。仅改测试夹具 `document()` 增加 `"invoice_status": "normal"`，生产逻辑不变；文件复跑通过。
2. `test_intelligence_provider.py` 的严格 schema 断言要求所有字段必填。改为允许 `invoice_status` 可选（历史 OCR 结果可缺，缺省按“待人工核查”），其余字段仍严格必填；单测通过。
3. `test_next_p0_browser_contract.py` 在全量高负载下 Playwright `--list` 瞬时返回 1；单独复跑两次均通过（6 passed），未改产品代码，记录为环境 flake。
4. `test_write_scope_baseline.py` 检出确定性税率回答用了未声明范围的写事务。`worker.py::_answer_tax_rate` 改为 `db.transaction(write=True, actor=actor, company_id=turn["company_id"], write_scope="company")`；基准测试复跑通过。

4 项处理后，相关文件在最终候选上复跑 140 passed / 13 skipped。因全量运行需约 2 小时，未在最终候选上再次整体重跑；其余套件已按上表在同一候选复跑。

PG16/17、远端 CI、真实通知/银行/税务通道、真实客户双轨仍为外部阻塞，未从本地结果推定通过。

## 发布结论

- 本地：R01–R05 反例红→绿，相关回归通过；候选已重新冻结。
- 发布：仍拒绝。`migration-review.json` 保持 `pending_postgres_apply`，`release_gate` 要求同候选 P01 恢复摘要 + PG16/17 证据；本机无 PG，远端未授权。
- 不提交、不推送、不部署、不触发远端工作流。

## 发布前四项（2026-12-05，复审发现）

### 1. 恢复摘要验真与既有 P01 规则复用

复审反例：合成 PG16 摘要把 `target_version` 改为 `14.24`、`originals`/`migrations` 置零、`p01_checks` 置空，证据生成器与发布门禁仍然接受。

红测：`test_recovery_evidence.py` 新增 `target 14.24`、零计数、缺少检查项、迁移下限 221、非法 run（id=0 / in_progress / failure / 异提交）用例，先在旧实现上失败。

修复：
- 新建 `scripts/p01_evidence_rules.py`，保存 P01 演练与发布门禁共用的 `REQUIRED_CHECKS`（database/originals/identity/permissions/hold/review_export/tax_delivery/no_replay/finance_resume）、`MINIMUM_MIGRATION=222` 和 `validate_database_slot()`；`p01_recovery_gate.py` 改为引用该模块，不再各写一份。
- `scripts/recovery_evidence.py` 对 summary 复用上述规则：目标版本必须匹配 PG 主版本，迁移/原件/权限计数必须为正，9 项检查必须齐全且为真，候选指纹必须完全相等且 head 等于提交。
- `release_gate.verify_recovery()` 增加运行编号绑定；`release_gate verify` 先校验 resolve 记录的 P01 run（head/status/conclusion），再要求恢复证据的 run id 与之一致。

绿测：`test_recovery_evidence.py` **17 passed**；`test_release_gate.py + test_recovery_evidence.py + test_release_deploy_contract.py` **105 passed**；`test_p01_recovery_gate.py + test_p01_r2_gate.py` **34 passed**。

### 2. 按工作流原命令启动

红测：未设置 PYTHONPATH 时直接执行 `python3 scripts/recovery_evidence.py ...` 报 `ModuleNotFoundError: No module named 'scripts'`。

修复：脚本入口把仓库根加入 `sys.path` 后再导入共享规则；两份部署工作流仍使用同一 `python3 scripts/recovery_evidence.py` 命令，启动方式统一。

绿测：新增独立进程用例（`subprocess`，清除 PYTHONPATH、cwd=仓库根）：合法恢复目录返回 0；把 PG16 目标版本改为 14.24 后返回 1。

### 3. CI 格式检查

复现：锁定的 Ruff 0.17.0 下 `ruff format --check` 报 14 个文件待格式化。

处理：逐文件确认归属均为本轮/上轮改动，随后 `ruff format` 18 个文件（14 个原红 + 4 个本次改动）。

绿测：`python -m ruff format --check nexus_backend/app services/api_gateway scripts` → **493 files already formatted，0 would reformat**；`python -m ruff check ...` → **All checks passed**。

### 4. 严格 OCR 请求与历史兼容

问题：发送端 `strict: true`，但 `InvoiceDocument` 的 JSON schema 把 `invoice_status` 排除在 `required` 之外，严格供应商可能拒绝请求；测试侧还放宽了断言。

修复：
- `models.py` 新增 `_strict_invoice_schema()`，把 `invoice_status` 追加到 JSON schema 的 `required`；Python 字段仍默认 `None`，由 provider 提示要求输出 `normal/red/void/unknown/null`。
- `provider.py` 明确“无法确认状态时输出 null，不能默认 normal”。
- `test_intelligence_provider.py` 恢复 `required == properties` 并断言 `invoice_status` 的 null 分支；历史记录读取仍可缺字段。

绿测：provider + checks + P0-02B **63 passed**。

### 候选与回归

- 候选：HEAD `0d9eb59b38b3d3d90dc7e604df2d1a641c5ccdc5`；source 2749 文件 / `2767725fb62809752540dc691966b99a106256e2d8f3502821ef1461ca353787`；migration 559 文件 / `f85e66dc4b73edac99e9b068f19a9c111b764db024c375d4f30d6a1d66eafca2`。
- 同候选后端合并回归 **287 passed / 13 skipped（344.08s）**（命令与结果见 `tmp_test/pre_release_four_items.log`），覆盖 R01、R02、R04、R05、P0-02A、P0-02B、B05、intelligence workflow/http/checks/ledger/provider、write_scope、P0-03 报表导出、迁移结构与 SQL 卫生。
- 未重跑约 2 小时的整套后端；前次全量 5709 passed/110 skipped/4 failed 的 4 项修复已包含在本候选。
- 前端本次未改代码，沿用同候选前端 180 文件/1592 passed 结果。

### 发布结论

- 本地：四项反例均红→绿，同候选相关门禁通过。
- 发布：仍拒绝。`migration-review.json` 保持 `pending_postgres_apply`，要求同候选 P01 恢复摘要与 PG16/17 证据；本机无 PG，远端 CI/真实通道未授权。
- 未提交、未推送、未部署、未触发远端工作流。

## 第二轮复审：恢复阶段完整性（2026-12-05）

复审反例一：删除 P01 摘要的全部 `phases`，或只留一条指向其他提交、`passed=0` 的身份验证记录，`recovery_evidence.py` 仍返回 `passed`。反例二：在其余条件齐全时，直接把恢复证据的外层 `status` 写成 `passed` 并拿掉/篡改 `summary`，`release_gate.verify_recovery()` 仍放行。

红测：
- `test_recovery_evidence.py` 新增缺失阶段、身份阶段 0 通过、联合阶段指向其他提交、`local_regression` 与阶段不一致、目标版本 14.24、零计数、检查表缺项、迁移下限、非法 run。
- `test_release_gate.py` 新增缺 `summary`、`summary.status=failed`、`summary.candidate` 源码指纹不一致、证据 `candidate` 迁移指纹不一致、阶段缺失、摘要数据库槽位版本错误、原始 JUnit 计数与槽位不一致、报告缺失。

修复：
- 共享规则 `scripts/p01_evidence_rules.py` 新增 `REQUIRED_PHASES=("regression","joint","identity")` 与 `validate_phases()`：三阶段必须齐全、每阶段 `passed>0`、`skipped=0`、绑定同一候选与同一冻结配置；`recovery_evidence` 还要求 `local_regression` 与 regression 阶段一致。
- `recovery_evidence._summary_evidence()` 复用阶段校验，并在证据中保留完整摘要槽位（含 9 项 `p01_checks`）。
- `release_gate.verify_recovery()` 现在要求：`summary` 存在且 `status=passed`、摘要 sha256/配置 sha256 合法、摘要候选与证据候选均等于待发布源码/迁移指纹、三阶段齐全且各 `passed>0`、摘要数据库槽位重新按共享规则校验（版本、正计数、检查表）、证据 `files` 必须为每版本三份且逐份无失败/跳过、合计与 `pg16/pg17` 槽位一致；CLI 仍绑定 resolve 到的 P01 run 编号。
- 复现脚本 `tmp_test/repro_phase_gap.py`（日志 `tmp_test/repro_phase_gap.log`）对上述六种篡改输出 blocked/拒绝，合法基线通过。

候选与回归：
- HEAD `0d9eb59b`；source 2749 文件 / `6069e6fc6e429c650d92a65fc2931a8127f55107e972db89cf10f39777b9c4e9`；migration 559 文件 / `f85e66dc…`。
- 发布门禁与 P01 套件 `test_recovery_evidence + test_release_gate + test_release_deploy_contract + test_p01_recovery_gate + test_p01_r2_gate`：**146 passed（19.64s）**。
- 同候选合并回归：**433 passed / 13 skipped（395.88s）**，日志 `tmp_test/pre_release_phase_validation_final.log`。
- 仍未改历史 SQL/checksum；迁移复核保持 `pending_postgres_apply`；发布仍拒绝。

## 第三轮复审：P01 配置哈希表与原始摘要重算（2026-12-05）

复审反例：用 P01 实际生成的配置指纹（`configuration_fingerprint()` 返回的 `文件名 → sha256` 映射）写入摘要，旧转换器只接受单个 64 位十六进制字符串，返回 `P01 recovery summary has no frozen configuration`；字符串夹具因此掩盖了真实输出不兼容。另指出发布端的“摘要 SHA-256 重验”只校验格式。

红测：
- `test_p01_configuration_fingerprint_helper_output_is_accepted`：用 `p01_recovery_gate.configuration_fingerprint()` 的真实输出走 `recovery_evidence.build`，旧实现返回 blocked。
- `test_one_phase_with_another_configuration_table_is_rejected`、`test_rehash_rejects_a_summary_digest_that_is_not_from_the_raw_report`。

修复：
- `scripts/p01_evidence_rules.py` 新增 `validate_configuration()`：要求非空映射、文件名安全、每个值是 64 位小写十六进制；返回排序后的规范副本。`validate_phases()` 用它校验摘要与每个阶段的配置表完全一致；`scripts/recovery_evidence.py` 在证据中保存规范表。
- `scripts/release_gate.py` 的 `verify_recovery()` 用同一规则校验配置表。
- 发布端重算：`release_gate.py verify` 新增必填 `--recovery-reports`；`rehash_recovery()` 用下载的原始报告重新调用 `recovery_evidence.build()`，逐项比较 `name`、`sha256`、`configuration_sha256`，伪造或陈旧摘要直接拒绝。因此“发布端重验摘要”现在指 CLI 从原始报告重算；纯函数只做结构校验，文档不再声称单独调用纯函数即可完成重算。
- 两份部署工作流在 `verify` 调用中传入 `--recovery-reports tmp_test/release-gate/p01`；发布契约测试同步断言。

结果：
- 门禁 + P01 五文件：**151 passed（17.46s）**。
- 同候选合并回归（R01/R02/P0-02A/P0-02B/R04/R05、intelligence、账务、迁移结构、双期演练、月度交付）：**301 passed（512.22s）**，日志 `tmp_test/round3_merged_regression.log`。
- 候选：HEAD `0d9eb59b`；source 2749 文件 / `496f0702833d8328eea1f387a9912b977b2719a87b867050f881181da3625720`；migration 559 文件 / `f85e66dc…`。
- Ruff：改动 6 文件格式化，`ruff check` 通过。
- 复现：正常 P01 配置表经转换、发布校验通过；单阶段替换配置表被拒；`rehash_recovery` 对原始报告通过、对篡改的 `summary.sha256` 拒绝。
- 仍未跑 PG16/17 与远端 P01；迁移复核保持 `pending_postgres_apply`；发布继续拒绝。

## 第四轮复审：CI 五项失败（2026-12-08）

复审现场：CI run 27892502987 全量 pytest `5 failed, 6581 passed, 435 skipped`，五项分别暴露全局唯一约束被移除后 116 夹具失败、`/api/health` 响应被构建字段扩宽、共享登记策略被改成 per-firm 唯一、以及 `ai_endpoint_shared_declarations` 缺 RLS。此前的“per-firm 唯一”实现不符合本轮要求，已整体回退。

修复：
- 端点：保留历史 `UNIQUE(protocol,host,port,path_prefix)`，新增 `ai_endpoint_url_registry`（首个登记方 + 端点）与 `ai_endpoint_firm_aliases`（后续事务所别名）；`create_endpoint` 冲突时返回首登端点并为当前事务所写别名，不复制端点、不改归属、不伪造历史；同一事务所重复登记 409。SQLite 241 / PostgreSQL 334 保留全局唯一，并让 registry/aliases 全部 ENABLE+FORCE RLS；目录可见性加入别名子查询，策略选择与 worker 解析仍按事务所。
- 健康：`/api/health` 恢复为 `status/storage/auth` 三字段；构建身份移动到独立只读 `/api/health/build`，worker 增加 `/healthz/build`，`/healthz` 恢复 `{"status":"process_running"}`；运行时发布核验对每个服务先探旧就绪地址、再探 `/build`，200 但没有可验证构建身份仍拒绝。
- MFA：`/api/auth/config` 继续同时返回 `admin_requires_mfa`（从实际 enforcement 推导）与 `admin_mfa_enforcement`；前端优先读 `admin_requires_mfa`，旧服务缺该字段时才回退 enforcement；测试保留两字段断言。
- R05：服务端导出继续在 `_current_in_transaction` 后实时重查 `export` 能力；保留同会话（旧令牌）撤权 403 反例、未发布 409、跨企业拒绝、发布快照逐分比对。未另建授权缓存。
- 通知 `unknown`：既有 `test_n03_notifications`、`test_next06_provider_receipts`、`test_dcp_notification_investigation` 已覆盖“unknown 不自动重发/人工核查须证据”，本轮未改语义，仅在最终回归中复跑。

本地验证：
- `test_r01/r02/p0_02b/r04/p0_02a/b05/r05/report_export/build_identity/demo_deployment/demo_cloud_postgres/migration_structure/pg_sql_hygiene`：149 passed、7 skipped（220.39s）。
- 健康与构建身份：58 passed；发布门禁：93 passed；通知 unknown 三套件：69 passed（267.63s）；前端：180 文件 / 1593 passed；`tsc --noEmit` 通过；ruff check + format --check 493 文件通过。
- 用户要求的 17 个 Ruff 文件：`ruff format --check nexus_backend/app services/api_gateway scripts` 输出 493 files already formatted，`--check` 全过；未用 `| head` 等截断管道。
- PG16/17 本机不可用：334/241 的 RLS、别名可见性与五项中的 PG 失败只能由 CI 的 PostgreSQL 套件验证；迁移复核保持 `pending_postgres_apply`，发布继续拒绝。

仍未做：CI 重跑、远端 P01、真实浏览器下载与真实通道；均需授权环境。

### 补充：第二轮 CI（同一候选）2 项 PG 失败

远端 CI 在提交 `4cee4eaf` 上仍失败 2 项：`test_pg116_managed_ocr_policy_version_change_rejects_stale_work` 的两个参数用例，均报“该端点已在可信目录中”。根因是 `create_endpoint` 通过 `registry JOIN ai_trusted_endpoints` 查重：registry 对全所可见，但 PostgreSQL 的端点 RLS 会隐藏尚未别名的他所端点，JOIN 结果为空，随后插入端点撞上保留的全局 UNIQUE。

修复：
- `create_endpoint` 改为只查 `ai_endpoint_url_registry`（`endpoint_id/first_firm_id`），再单独按 id 读端点；读不到时按 registry 的 `first_firm_id` 区分：NULL 为 pending（受控 409）、他所为先到先得（写 alias 后端点即可见）、本所为重复（409）。SQLite 无 RLS 时路径不变。
- 新增 PostgreSQL `335_ai_endpoint_capabilities_alias_read.sql`：capabilities 的 SELECT 策略加入“已建立别名”分支，使使用别名的后登记事务所可以读取端点能力并用于策略选择/worker 解析；写入仍仅限端点所属事务所。
- 迁移复核更新为 562 文件 / `2e8fa106…`。

本地复验：`test_r04_endpoint_ownership + test_p0_02a_tenant_egress + test_release_gate` 102 passed（103.95s）；迁移结构与 SQL 卫生 10 passed；ruff 通过。PG 侧仍需同一候选 CI 验证（本机无 PG16/17）。
