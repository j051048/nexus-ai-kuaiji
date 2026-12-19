<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# B4 单据工作台 v1 补全验收（2026-12-16）

范围：`src/DocumentsWorkbench.tsx`、`src/documents-types.ts`、`src/documents-workbench.css`、`nexus_backend/app/documents/`、`nexus_backend/app/documents/models.py`、新迁移 SQLite 247 / PostgreSQL 341，以及前后端与浏览器测试。附带修复 A2 验收记录的既有缺陷（单据详情加载失败时错误提示不可见）。

## 实现

### 后端服务与路由

- **我的待办** `GET /api/documents/todos`（跨账套个人待办，`build_document_todos_router`）：只返回当前身份确实有权访问的账套内单据，并按职责分离（制单人与复核人不能是同一人）、岗位能力（`access` 能力判定）与状态机判定可办项；每条返回 `todo_kind`（`review` 待我复核 / `author` 待我完善）、`todo_kind_label`、`can_review` 与 `todo_counts` 统计。支持 `company_id`、`period`（`^20\d{2}-(0[1-9]|1[0-2])$`）、`status`、`kind`、`limit`、`offset` 筛选；权限与条件均在 SQL/服务端计算，前端仅消费结果。
- **单据列表筛选** `GET /api/books/{book_id}/documents`：在既有状态/类型筛选基础上支持 `period`（服务端正则校验）与分页，保留账套读取权限校验。
- **批量复核/退回** `POST /api/books/{book_id}/documents/batch/approve`、`POST .../batch/reject`：要求同一账套、逐项携带 `expected_version`；服务端对每一项单独校验读取权限、版本号、状态机与制单/复核分离，单笔失败不影响其他项，响应逐项回显成功/失败原因与失败项当前状态（前端展示部分失败）。复核与批量操作不跳过版本校验、不绕过职责分离。
- **异常原因登记** `POST /api/books/{book_id}/documents/{document_id}/exceptions`：类别限定为 `incomplete`（资料不完整）/`amount_mismatch`（金额或科目不一致）/`source_missing`（原始来源缺失）/`approval_missing`（审批或附件缺失）/`other`（其他），原因 2–200 字；写入只追加的 `document_exception_records` 并同时向 `accounting_document_events` 追加 `exception_recorded` 事件（备注含类别与原因），可由详情与审计追溯，不改变单据状态、不触发审批或过账。
- **详情扩展** `GET /api/books/{book_id}/documents/{document_id}`：追加 `exceptions`、`source`（手工制单 / 付款台账行 / 计提摊销计划 / 欠费结算档案，含 `kind`、`kind_label`、`record_id`、`source_ref`、`source_url`、`ledger_section`、`detail`、`reversal_of_id`）、`vouchers`（生成凭证与红冲的复核请求、状态、凭证号与金额）。
- **数据模型/迁移**：新增 SQLite `247_document_exception_records.sql` 与 PostgreSQL `341_document_exception_records.sql`（未修改任何历史迁移或校验和）。新增 `document_exception_records` 表（只追加/不可改守卫触发器、PostgreSQL RLS 与公司写入门控）；SQLite 重建 `accounting_document_events_v2` 动作 CHECK 并纳入 `exception_recorded`（复制保留既有事件行及索引/不可变触发器）；PostgreSQL 同步扩展 `accounting_document_events_action_check`。`models.py` 增加 `EXCEPTION_CATEGORIES`、`TodoKind`、批量/异常请求模型与相应长度校验。

### 前端单据工作台

- 列表/我的待办双模式：待办筛选含公司（账套）、期间、状态、待办类型；非法期间在前端拦截且不写入查询串；列表筛选含类型/状态/分页。待办勾选仅限服务端 `can_review` 的条目。
- 批量复核/退回：逐项请求携带列表加载时的版本号，批量请求限定同一账套；退回意见必填且不少于 2 字；结果面板逐项回显成功/失败原因与失败项当前状态（部分失败可见）。
- 异常原因登记：类别下拉与原因校验（≥2 字），提交后展示异常记录与新增流转记录，刷新/重新选择后仍可追溯。
- 跳转：原始来源（手工单/付款台账/计提摊销计划/欠费结算档案）提示；付款/计提/欠费来源可跳转对应台账分区；`source_url` 仅接受 `http/https`，新窗口打开并带 `rel="noreferrer"`；凭证按钮跳转总账与凭证视图并定位凭证；附件证据按钮滚动定位 `#dw-attachments`。
- **A2 既有缺陷修复**：详情请求失败且当前无已加载详情（`detail` 为空、`selectedId` 存在）时，渲染“单据详情加载失败”标题、`role="alert"` 错误文本（沿用全局 `errorMessage` 的安全文案，例如 500 时显示“服务暂时不可用，请稍后重新读取；若持续失败，请联系管理员。”）与“重试加载”按钮；重试后恢复详情。不再只依赖详情已存在时的错误条。对应浏览器测试通过重新进入工作台后选择单据触发注入的详情 500 与重试恢复验证，见 `tmp_test/b4-documents-workbench/06-detail-load-failure.png`。

## 测试

### 新增/更新测试

- `nexus_backend/tests/test_b4_documents_workbench.py`（5 用例）：待办只返回有权单据与筛选；批量逐项校验权限、版本、分离；异常记录审计与只追加；来源链接指回付款台账行；HTTP 待办/批量/异常路由。
- `src/b4-documents-workbench.test.ts`（9 用例）：筛选查询串、非法期间与 all、仅服务端可复核项可勾选、批量逐项携带版本、部分失败回显、异常类别与校验、来源 URL 仅 http/https、台账分区映射、待办入口与异常表单静态骨架。
- `src/p1-documents-workbench.test.ts`（11 用例，旧回归）：随本次修改复跑通过。
- `e2e/b4-documents-workbench.spec.ts`（2 用例）：真实浏览器走通待办筛选、权限隔离、批量复核部分失败（第二浏览器上下文在加载后修改单据导致 409 版本冲突）、批量退回、异常原因审计、附件/来源/凭证跳转与详情加载失败可见与重试恢复。截图 8 张存 `tmp_test/b4-documents-workbench/`（`01-accountant-todos.png` 至 `08-source-ledger-jump.png`）。

### 执行命令与真实结果

| 命令 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b4_documents_workbench.py nexus_backend/tests/test_p1_01_document_chain.py nexus_backend/tests/test_p1_02_document_vouchers.py nexus_backend/tests/test_p1_03_document_evidence_roles.py -p scripts.qa_no_skip -q` | `28 passed, 1 warning in 77.29s` |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_ag00_migration_idempotency.py nexus_backend/tests/test_migration_idempotency_scanner.py nexus_backend/tests/test_migration_money_types.py nexus_backend/tests/test_qs01_migration_integrity.py -p scripts.qa_no_skip -q` | `42 passed in 11.47s` |
| `.venv\Scripts\python.exe scripts/check_migration_idempotency.py` | 退出码 0（动态 DDL 标记需真实 PostgreSQL 重放） |
| `.venv\Scripts\python.exe -m ruff check nexus_backend scripts` | `All checks passed!`（仓库根 `ruff check .` 另报 `tools/` 下 17 个既有 unused-import/redefinition 告警，均非本次改动文件） |
| `npm run typecheck` / `npm run lint` | 退出码 0 |
| `npm run build` | 退出码 0（✓ built in 4.45s；仓库内 TEMP 规避系统 TEMP 权限问题） |
| `npx vitest run src/b4-documents-workbench.test.ts src/p1-documents-workbench.test.ts` | 2 files / 20 passed |
| `npx vitest run` | 185 files / 1634 passed（6.46s） |
| `npx playwright test e2e/b4-documents-workbench.spec.ts --reporter=line`（将 `.venv\Scripts` 置于 PATH 首位，使 Playwright webServer 使用的 `python` 为项目 `.venv`） | `2 passed (47.4s)` |

## 迁移复核与候选指纹

- 本次未新增迁移之外的改动；`deploy/release/migration-review.json` 当前状态 `pending_postgres_apply`，`candidate_migration_sha256` 为 `1dcc1dea67a2f8cee336369c7e9aee11ff1c2fac4e7fd3ab0fc7dc7723ba5dea`（576 个迁移文件，已包含 B4 SQLite 247 / PostgreSQL 341 与并行 B7 SQLite 248 / PostgreSQL 342）。A1 的 PG16.15/17.11 实跑证据仅覆盖旧 570 文件候选（`a7a68b7b…`），不能覆盖新迁移，因此保持 `pending_postgres_apply`；`scripts/check_migration_idempotency.py` 静态退出 0，动态 DDL 需在真实 PG16/17 实例重放后方可标 `verified`。未手改任何回执或证据。
- 候选指纹（收口时以 `scripts/release_candidate.py` 的 `candidate_fingerprint()` 计算，未提交，含并行成员同期改动）：HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`；source 2809 文件 / `8eaba22a9f1227070b84d2bfe0f565e55d694e44328a1dbddad42c5c99a08279`；migration 576 文件 / `1dcc1dea67a2f8cee336369c7e9aee11ff1c2fac4e7fd3ab0fc7dc7723ba5dea`；`worktree_clean=false`；`migration-review.json` 的 `candidate_migration_sha256` 与当前迁移指纹一致（`pending_postgres_apply`）。
- 未使用真实客户数据或生产凭据；未 commit/push/deploy；未修改历史迁移或校验和；未把占位功能冒充为已实现。批量与异常等权限/版本校验均在服务端完成，前端仅显示结果。
