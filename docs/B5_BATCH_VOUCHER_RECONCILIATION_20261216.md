<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# B5 单据凭证批量申请、撤回与对账报表验收（2026-12-16）

覆盖工作包：`B5`（批量凭证/红冲申请、失败重试、撤回本人待复核凭证申请、凭证对账报表与工作台界面）。本轮仅本地 SQLite 合成数据、本地 HTTP/服务测试、前端单元/渲染测试与真实浏览器 Playwright e2e（真实前后端 + 合成数据），未提交、未推送、未部署，未使用真实客户数据或生产凭据。

## 1. 范围与实现方式

在既有 `DocumentService` / `ManualReviewService` / `PostingService` 的统一单据状态机、凭证来源关联与独立复核链路上扩展，不另造审批或记账入口，不改动正式凭证过账逻辑（模型不计算金额，金额取自单据行并由 `PostingService` 校验平衡）。

### 后端（`nexus_backend/app/documents/`）

- `models.py`：新增批量凭证/红冲、跨账套重试与撤回请求模型（`DocumentBatchVoucher`、`DocumentBatchReversal`、`BatchVoucherKind`、`DocumentCrossBookBatchRetryItem`、`DocumentCrossBookBatchRetry`、`DocumentVoucherWithdrawal`），复用既有批量条目 `DocumentBatchItem`（`document_id` + `expected_version`）与凭证关联视图字段。
- `service.py`：
  - `batch_voucher` / `batch_reversal`（共用 `_run_voucher_batch`）：逐项校验版本与权限（失败项单独记录原因，不中断其余项），对通过项走既有凭证申请/红冲申请流程（保持职责分离与凭证唯一来源约束），返回逐项结果、成功/失败计数与失败清单，不自动复核或入账。
  - `retry_voucher_batch`：跨账套只重试失败项，按条目携带的 `book_id`、`document_id`、`expected_version` 与 `kind`/`reason` 重新发起，逐项校验账套范围与权限；已成功项不重复生成。
  - `withdraw_voucher_request`（生成/红冲）：先校验账套 `edit` 权限与单据/凭证关联存在，再调用既有 `ManualReviewService.withdraw`（按请求 `request_version`/`expected_version` 乐观并发校验、仅制单人本人可撤回、仅待复核状态可撤回、同原因重复撤回幂等、版本变化返回 409；保留原申请历史并写入撤回记录与 `manual.withdraw` 审计，不删除记录）；撤回后再次申请生成/红冲会递增 `attempt` 并保留历史；已入账申请不可撤回。
  - `voucher_reconciliation`：按账期与可选单据类型汇总单据的凭证关联阶段（未申请/待复核/已入账/已撤回/已红冲等），逐分核对单据金额与生成凭证金额、红冲凭证金额；输出阶段分布、金额合计、`needs_attention`、`anomalies` 与逐单明细，不编造数据。
  - 所有写操作沿用账套 `book_id` 隔离、审计事件与统一单据编号规则。
- `router.py`：
  - `POST /api/books/{book_id}/documents/batch/voucher`、`POST /api/books/{book_id}/documents/batch/reversal`（批量申请生成凭证/红冲）。
  - `POST /api/documents/batch/retry`（单据待办路由，跨账套重试失败项）。
  - `GET /api/books/{book_id}/documents/voucher-reconciliation`（对账报表，支持期间、单据类型与分页）。
  - `POST /api/books/{book_id}/documents/{document_id}/voucher/withdraw`、`POST /api/books/{book_id}/documents/{document_id}/reversal/withdraw`（撤回凭证/红冲申请）。

### 前端

- `src/documents-types.ts`：新增对账报表/批量结果/撤回相关类型与纯函数：`voucherBatchSummary`、`voucherBatchResultLine`、`retryVoucherBatchItems`、`voucherReconciliationQuery`、`reconciliationVoucherLabel`、`voucherAmountCheckLabel`、`voucherReportStages/Label`、`canWithdrawVoucherRequest`。
- `src/DocumentsWorkbench.tsx`：
  - 单据列表新增“凭证对账”模式（与“全部单据/我的待办”并列），渲染 `VoucherReconciliationPanel`；对账明细可跳转单据详情。
  - 列表页新增批量凭证申请面板：勾选已批准/已红冲单据（按服务端版本提交），类型选择按钮文本为“批量类型：生成凭证/批量类型：红冲”（避免与单张动作“申请生成凭证”同名导致 A2 e2e 选择器冲突），“批量申请生成凭证/批量申请红冲”两个动作按钮常驻并各自按对应类型提交，批量红冲需填写原因；提交后展示逐项成功/失败原因，可按失败项或全部失败项重试，不自动复核或入账。
  - 单据详情的凭证卡片新增撤回入口：仅当当前用户为制单人、具备编辑权限且申请待复核时显示“撤回生成凭证申请/撤回红冲申请”，填写原因确认撤回；失败错误在详情内可见；第 2 次及以上申请显示“第 N 次申请”。
- `src/VoucherReconciliationPanel.tsx`（新）：对账概览（单据数、金额、阶段分布、异常数与金额校验）、分页明细表（单号/类型期间/摘要/单据金额/阶段/生成申请/红冲申请/金额校验/异常项/查看单据）、期间筛选与加载/错误态。
- `src/documents-workbench.css`：新增批量面板、对账页与撤回表单样式（仅使用设计令牌，无硬编码色值）。

### 数据模型与迁移

本工作包**未新增或修改任何迁移**（复用既有 `accounting_documents` / `accounting_document_lines` / `accounting_document_vouchers` / `manual_review_requests` / `manual_review_withdrawals` 等结构及既有触发器）；未改历史迁移或校验和。当前工作区迁移集合因其他成员并行工作为 580 个文件（含 B4 SQLite 247 / PostgreSQL 341、B7 SQLite 248 / PostgreSQL 342、B6 SQLite 249 / PostgreSQL 343、B1–B3 SQLite 246 / PostgreSQL 340、B8/B9 异常池 SQLite 250 / PostgreSQL 344），`deploy/release/migration-review.json` 已同步为 580 文件候选指纹并保持 `status=pending_postgres_apply`，B5 未使用任何旧候选 PG 证据覆盖新迁移。

## 2. 改动文件清单

- 后端：`nexus_backend/app/documents/models.py`、`nexus_backend/app/documents/service.py`、`nexus_backend/app/documents/router.py`。
- 后端测试：`nexus_backend/tests/test_b5_batch_voucher_reconciliation.py`（新，5 个用例：批量生成/红冲与部分失败重试、撤回权限/版本/幂等/历史保留与再次申请递增、跨账套隔离、对账报表阶段与逐分金额校验及异常、HTTP 往返与 403/409）。
- 前端：`src/documents-types.ts`、`src/DocumentsWorkbench.tsx`、`src/VoucherReconciliationPanel.tsx`（新）、`src/documents-workbench.css`。
- 前端测试：`src/b5-voucher-batch.test.ts`（新，7 个用例）。
- 浏览器 e2e：`e2e/b5-voucher-batch-withdraw.spec.ts`（新，1 个全链路用例，真实前后端 + 合成演示账套，不 mock 凭证/撤回接口、不直接插库、不绕过独立复核）；截图与日志见 `tmp_test/b5-e2e/`。
- 发布/验收登记：`deploy/release/migration-review.json`、`docs/CURRENT_ACCEPTANCE.md`、本文件。

## 3. 执行命令与真实结果

后端测试统一使用项目 `.venv` Python（`.venv\Scripts\python.exe`）。

| 命令 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b5_batch_voucher_reconciliation.py -q` | **5 passed**（服务/HTTP、权限分离、跨账套隔离、对账金额与尾差场景） |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b5_batch_voucher_reconciliation.py nexus_backend/tests/test_p1_01_document_chain.py nexus_backend/tests/test_p1_02_document_vouchers.py nexus_backend/tests/test_b4_documents_workbench.py -q` | **28 passed**（80.78s） |
| `.venv\Scripts\python.exe -m ruff check nexus_backend/app nexus_backend/tests/test_b5_batch_voucher_reconciliation.py` | 通过（All checks passed） |
| `.venv\Scripts\python.exe scripts/check_migration_idempotency.py` | 退出 0（静态扫描；仅既有 dynamic_ddl 需真实 PG 重放专项提示） |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_release_candidate.py nexus_backend/tests/test_release_gate.py nexus_backend/tests/test_qs01_migration_integrity.py nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py -q` | **157 passed**（70.38s；更新 `migration-review.json` 后复跑） |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_release_candidate.py nexus_backend/tests/test_release_gate.py nexus_backend/tests/test_qs01_migration_integrity.py nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_migration_idempotency_ledger.py nexus_backend/tests/test_migration_idempotency_scanner.py -q` | **185 passed**（73.94s；同步 580 文件候选与 `migration-review.json` 后复跑，含 SQLite 250 / PostgreSQL 344 并行新迁移） |
| `npm run lint` | 通过（exit 0） |
| `npm run typecheck` | 通过（exit 0） |
| `npx vitest run` | **186 文件 / 1641 passed**（含新增 `b5-voucher-batch.test.ts` 7 用例；定向 3 文件 27 passed） |
| `npm run build`（`TEMP/TMP` 指向仓库内 `.tmp-test-temp`） | 通过（vite build 4.30s，仅有既有 chunk 体积提示） |
| `.venv\Scripts\python.exe -c "from scripts.release_candidate import candidate_fingerprint; ..."` | 候选指纹见下 |
| `npx playwright test e2e/b5-voucher-batch-withdraw.spec.ts --reporter=line` | **1 passed**（40.5s；真实前后端 + 合成账套；日志 `tmp_test/b5-e2e/e2e.log`） |
| `npx playwright test e2e/a2-formal-voucher-flow.spec.ts --reporter=line`（A2 回归复跑） | **1 passed**（41.8s；修复 B5 批量类型 chip 与 A2 单张按钮同名选择器冲突后） |
| `npx eslint src` / `npx tsc --noEmit -p tsconfig.json`（合并 B6/B8/B9 并行改动后的最终工作区） | 通过（exit 0） |
| `npx vitest run`（最终工作区复跑） | **186 文件 / 1641 passed**（B5 7 用例通过；修复批量面板动作按钮恢复为“批量申请生成凭证/批量申请红冲”两个常驻按钮后） |

未运行真实 PostgreSQL 16/17 实例验证新迁移（无独立实例）。

### 浏览器 e2e（2026-12-16 补充，真实浏览器 + 真实前后端 + 合成数据）

`e2e/b5-voucher-batch-withdraw.spec.ts` 使用合成演示账套“宁波澄光精密科技有限公司 · 2026-10”，三个不同账号分工：张丽敏（制单/会计）创建并提交单据，吴倩（独立复核）复核批准，周敏（财务，授 `voucher_maker`）申请生成凭证/撤回/再次申请/对账查看，吴倩（授 `voucher_reviewer`）复核入账，另以无权限账号验证隔离。覆盖步骤与断言：

1. 张丽敏在“单据工作台”创建收入确认单草稿并提交；吴倩在详情中复核批准（制单与复核分离）。
2. 周敏在“凭证岗位”面板被授予 `voucher_maker`（无 `voucher_reviewer`），在单据详情点击“申请生成凭证”，凭证卡片显示“待复核”及“撤回生成凭证申请”入口（截图 `03-finance-generation-pending-withdraw-entry.png`）。
3. 吴倩（复核人、非制单人）打开同一单据不显示撤回入口（截图 `04-reviewer-no-withdraw-entry.png`）；通过接口以非制单人/复核岗/无权限账号尝试撤回，分别被拒：`{"detail":"只有当前待审版本的制单责任人可以撤回"}`（非制单人、复核岗）、`{"detail":"账套不存在或无权访问"}`（无权限账号）。
4. 周敏以过短原因撤回，界面显示“撤回原因不能少于 3 个字。”错误（截图 `05-finance-withdraw-short-reason-error.png`）；补足原因后确认撤回，详情显示“已撤回”与撤回原因，原申请历史保留（`manual_review_requests` 原记录状态为 withdrawn，撤回记录写入 `manual_review_withdrawals`，审计事件 `manual.withdraw`），截图 `06-finance-generation-withdrawn.png`。
5. 切换“凭证对账”模式，对账明细显示该单据“已撤回”阶段及撤回原因（截图 `07-finance-reconcile-withdrawn-reason.png`）。
6. 周敏再次点击“申请生成凭证”，详情显示“第 2 次申请”与新的待复核申请（`attempt` 递增、新复核请求，原请求历史仍在；截图 `08-finance-generation-reattempt.png`）。
7. 吴倩以复核人身份复核入账，详情显示记字凭证号（截图 `09-reviewer-posted.png`）；周敏再次查看时已入账凭证不显示撤回入口（截图 `10-finance-posted-no-withdraw.png`），接口直接撤回被拒：`{"detail":"只能撤回未审核的当前版本，已审凭证请走冲销或调整"}`，最终详情（截图 `11-final-detail.png`）。
8. 其余截图：`01-accountant-draft-created.png`、`02-accountant-voucher-roles.png`。

补充说明：与 B6/A2/B4/P1 e2e 同批（同一新建合成库）运行 `e2e/a2-formal-voucher-flow.spec.ts e2e/b4-documents-workbench.spec.ts e2e/b5-voucher-batch-withdraw.spec.ts e2e/b6-attachment-evidence.spec.ts e2e/p1-documents-workbench.spec.ts` 时为 9 passed / 1 failed：`e2e/p1-documents-workbench.spec.ts:64` 的“待复核”状态定位因前面 spec 在同一库遗留的另一张待复核单据出现 strict mode 双匹配（跨 spec 共库数据干扰，非 B5 功能失败）；随后单独运行 `npx playwright test e2e/p1-documents-workbench.spec.ts --reporter=line` 为 **5 passed**（41.6s，日志 `tmp_test/b5-e2e/e2e-p1.log`）。A2 e2e 曾因 B5 批量类型 chip 文本“申请生成凭证”与单张动作按钮同名触发选择器冲突，已通过将 chip 改为“批量类型：生成凭证/批量类型：红冲”修复，A2 回归复跑 1 passed。B5 后端相关回归（B5 + P1 单据/凭证/证据岗位 + B4 + 迁移/兼容/幂等/发布历史）在本轮合并工作区复跑 79 passed（108.52s，项目 `.venv`）。

## 4. 候选指纹与迁移复核状态

- 复核时间：2026-12-16 01:50（Asia/Shanghai）。工作区未提交，HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`。
- 候选指纹（`scripts/release_candidate.py`，收尾复算）：source **2826 文件** / `b041c94347d83bcf1c1dfcbbd5435afa8433d05c10215c70a93295a54147f201`；migration **580 文件** / `38c02871f8c942ed9c429a14f0676184caf031d864bca0e97b525e003da1e190`。（历史快照：首次 source 2816 文件 / `0e1015b1…`，578 文件迁移时 source 2816 文件 / `ca192470…`；其后其他成员并行源码改动使 source 摘要变化，B8/B9 新增 SQLite 250 / PostgreSQL 344 使迁移由 578/`0f297df4…` 变为 580/`38c02871…`。）
- 说明：B5 未新增迁移；580 文件候选包含其他成员并行新增的 SQLite 246–250 / PostgreSQL 340–344（B1–B3 台账、B4 异常原因、B7 职责岗位、B6 附件撤回记录、B8/B9 异常池与指标），故迁移指纹随并行工作更新；本文件记录上述时点的唯一候选。
- `deploy/release/migration-review.json` 已同步为 580 文件候选指纹（`38c02871…`），保持 `status=pending_postgres_apply`：A1 的真实 PG16.15/17.11 证据仅覆盖 570 文件旧候选（sha256 `a7a68b7b…`），不能覆盖 572/576/578/580 候选的新迁移（246/340、247/341、248/342、249/343、250/344）；`scripts/check_migration_idempotency.py` 静态退出 0，`--strict-review` 因 dynamic_ddl 保持失败状态直至真实 PG 重放；`scripts/check_release_candidate.py` 因缺同候选 PG16/17 证据目录无法通过参数校验（未手改任何回执）。
- 未修改任何历史迁移或校验和；未手改任何发布回执/证据。
- 发布阻塞与所需授权：未获 commit/push/deploy 授权；缺同候选远端 CI、N02/N03 PG16/17 证据、controlled-release-check-v1、release-build-v1、p01-recovery-evidence-v1、controlled-release-plan-v1 与人工批准；需要独立 PG16/17 实例完成新迁移实际应用与 RLS/触发器验证。

## 5. 剩余阻塞与后续

- 权限与隔离：批量申请/重试/撤回/对账均按账套 `book_id` 隔离并校验账套能力；撤回仅限制单人本人、有待复核申请与编辑权限；复核入账仍由独立复核人通过既有 `review_voucher` 完成，不提供自动复核或自动过账。
- 后续：真实 PG16/17 新迁移重放与 RLS/触发器验证；同候选远端 CI 与发布证据补齐后由人工批准发布。
