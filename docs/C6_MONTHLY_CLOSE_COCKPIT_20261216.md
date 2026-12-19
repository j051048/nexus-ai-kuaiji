<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# C6 月结驾驶舱 v1 验收（2026-12-16）

覆盖工作包：`C6`（只读聚合服务与 API + 工作台页面 + 查询/前端/e2e 测试）。按公司/期间/状态筛选，展示收入确认、收款核销、欠费结算、付款台账、计提摊销、凭证、归档、报表、税务九个节点进度及逾期/异常，节点可跳转既有工作台。仅本地 SQLite 合成数据与真实浏览器 e2e；未提交、未推送、未部署，未使用真实客户数据或生产凭据，未手改任何回执。

## 1. 实现

### 只读聚合服务与 API（`nexus_backend/app/monthly/cockpit.py`、`workbench.py`、`workbench_router.py`）

- 新增 `CloseCockpitService(db, accounting, cases)`，在 `MonthlyWorkbenchService` 中装配为 `close_cockpit`，并新增只读方法 `cockpit(actor, period, company_id=None, status="all")`。
- `GET /api/monthly/cockpit`：`period` 必填（`YYYY-MM`），`company_id` 可选，`status` 为 `all|not_started|in_progress|blocked|complete`（FastAPI 查询参数校验 + 服务内再次校验）。
- 权限与公司隔离复用既有 `AccountingService._summary_scope(actor)`；非 owner/admin 仍追加岗位校验（`a.role IS NOT NULL` 且公司角色属于 owner/admin/finance），并限定 `b.period`。公司选项在按公司过滤前计算，避免筛选后选项丢失。
- 全部查询都在 `db.transaction(actor=actor)` 只读路径内，无任何 INSERT/UPDATE/DELETE，不绕过审批或状态机。逾期与异常聚合复用 `cases._scope_sql(actor)` 与既有账套范围。
- 九个节点均由真实事实表计算，不写死结果：
  - 单据节点（收入确认 `income_confirmation`、收款核销 `receipt_settlement`、欠费结算 `arrears_settlement`、付款台账 `payment_ledger`、计提摊销 `accrual_amortization`）：按 `accounting_documents` 状态计数；存在驳回为 `blocked`，仅有作废为 `not_started`，存在草稿/已提交为 `in_progress`，全部已批准/已红冲为 `complete`。
  - 凭证节点：按 `accounting_document_vouchers` 关联 `manual_review_requests`（排除 `manual_review_withdrawals`）统计应生成/已入账、应红冲/已红冲与待复核数。
  - 归档节点：按最新版本 `monthly_delivery_packages` 是否被 `monthly_delivery_acknowledgements` 签收。
  - 报表节点：按 `report_runs` 的 `draft/validated/reviewed/published/expired/superseded` 计算。
  - 税务节点：按最新 `tax_workpapers` 与 `tax_filings`（增值税/附加税费，`paid > filed > not_filed`）计算。
- 另返回 `overdue`（未关闭 `case_tasks` 与待处理 `material_requests`）与 `exceptions`（未解决 `exception_pool_items` + 本月 `document_exception_records` 计数），以及节点跳转目标 `destination`（单据 → `documents` + 单据类型；凭证 → `accounting`；归档/报表 → `delivery`；税务 → `delivery` + `tax`）。
- 响应包含 `read_only: true` 与说明字段，页面展示“只读汇总”，不提供任何写操作。

### 前端（`src/CloseCockpit.tsx`、`MonthlyClientWorkbench.tsx`、`DocumentsWorkbench.tsx`、`WorkspaceRouteContent.tsx`、`App.tsx`）

- `MonthlyClientWorkbench` 在“按月清单 / 矩阵总览 / 年度矩阵”之外新增第四个视图“月结驾驶舱”，期间沿用工作台期间并提供“驾驶舱期间”“驾驶舱公司筛选”“驾驶舱状态筛选”。
- `CloseCockpit` 调用真实 `/api/monthly/cockpit`，展示账套卡片与九节点状态；状态标签仅按真实计数显示（如“本月暂无单据”“尚未生成交付归档包”“底稿 未生成”等），不编造金额或进度。
- 节点跳转按服务端返回的 `destination` 执行：单据节点带 `documentType` 并进入单据工作台对应类型筛选，欠费/付款/计提等台账节点跳转到已有分区；凭证进入账套工作台；归档/报表/税务进入月结交付；不新增/删除旧路由。
- 筛选与跳转在后端校验权限与账套范围（隐藏 UI 不作为安全边界）；只读页面不发起任何写入请求（e2e 监听全部非 GET `/api/` 请求并断言为空）。
- `DocumentsWorkbench` 增加由驾驶舱跳转带入的 `documentType`/`section` 初始定位能力，仍走既有服务端查询与权限校验。

### 同步修复的相关旧回归

- 并行改动给 `AccountingService._summary_scope` 新增了 `voucher_maker`/`voucher_reviewer` 两列，而 `MonthlyWorkbenchService.list` 的 `no_book` UNION 分支未补列，导致 SQLite 下 `UNION ALL` 列数不一致、接口 503。已将 `no_book` 分支补充 `0 AS voucher_maker, 0 AS voucher_reviewer`（无账套即无岗位角色），未改动权限或其它逻辑。该修复属 C6 验证中发现的既有回归，已随本任务一并验证。

### 数据模型

- C6 未新增或修改任何数据库迁移/数据结构；无 SQLite/PostgreSQL 迁移变更，`deploy/release/migration-review.json` 维持既有记录，未手改。

## 2. 测试与命令结果

后端测试统一使用项目 `.venv` Python（`.venv\Scripts\python.exe`）。

| 命令 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_c6_close_cockpit.py -q`（并入组合运行） | **5 passed**（真实单据链聚合与筛选、逾期物料需求、逾期任务、越权账套隐藏、HTTP 路由与参数校验） |
| `pytest nexus_backend/tests/test_c6_close_cockpit.py nexus_backend/tests/test_stage17_monthly_workbench.py nexus_backend/tests/test_b4_documents_workbench.py -q` | **21 passed, 8 skipped**（62.20s；含旧月结工作台 11 passed 与 B4 回归 5 passed） |
| `python -m ruff check nexus_backend/app/monthly/cockpit.py nexus_backend/app/monthly/workbench.py nexus_backend/app/monthly/workbench_router.py nexus_backend/tests/test_c6_close_cockpit.py` | All checks passed |
| `npm run typecheck`（`tsc -p tsconfig.app.json --noEmit`） | 通过（exit 0） |
| `npm run lint`（`eslint src`） | 通过（exit 0） |
| `npx vitest run`（全量前端） | **191 文件 / 1677 passed**（5.79s；含 C6 新用例及 P1/B4 工作台回归） |
| `npm run build`（`TEMP/TMP` 指向仓库内 `.tmp-test-temp`） | 通过（4.25s；仅有既有 chunk 体积提示） |
| `npx playwright test e2e/c6-close-cockpit.spec.ts --reporter=line`（真实前后端 + 合成账套） | **1 passed**（修复 UNION 回归后复跑 26.7s） |

### e2e 覆盖与截图

- `e2e/c6-close-cockpit.spec.ts`：用 `accountant` 身份真实登录，创建合成企业与合成账套，在账套内通过真实 API 建收入确认单草稿，进入 `/workspace/monthly?period=2026-10` 的“月结驾驶舱”。
- 断言账套卡片真实展示九节点状态（收入“单据 1 张：草稿 1”、凭证、归档、报表、税务、欠费“本月暂无单据”等）；公司筛选以服务端 `company_id` 查询并只显示所选公司账套；状态筛选“有异常”为空态、“进行中”恢复；期间切到 2026-09 显示空态并回到 2026-10。
- 点击收入节点跳到单据工作台，账套与“收入确认单”类型筛选为选中态且列表含该单据；点击欠费节点跳到单据工作台“欠费结算”分区；全程监听 `/api/` 非 GET 请求为空（只读）。
- 截图 3 张存 `tmp_test/c6-close-cockpit/`：`01-cockpit.png`、`02-income-jump.png`、`03-arrears-section.png`。

## 3. 候选指纹与迁移复核

收尾重算（2026-12-16，受并行改动影响）：

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`
- source：**2875 文件 / `47d58aa987f34e605b4f3ac05b606801d51d4ed37f816ce1a11ec23a51682906`**
- migration：**588 文件 / `839cc5503d1c09aaf73f098297754f5da0ec14381346946f98252c999e3787a3`**
- 工作区未提交、`worktree_clean=false`（另有大量并行未提交改动，本任务未回退或覆盖）。
- `deploy/release/migration-review.json` 的 `candidate_migration_sha256` 与当前 migration SHA-256 一致，状态 `pending_postgres_apply`。A1 的 PG16/17 证据仅覆盖旧 570 文件候选，不能覆盖当前 588 文件迁移；C6 未新增迁移，未手改任何回执/证据。
- 未授权 commit/push/deploy；`check_release_candidate.py --mode technical` 要求显式 `--pg16/--pg17` 证据路径，当前无同候选 PG16/17 证据，命令以 exit 2 退出（未伪造参数或证据）；未运行同候选远端 CI、PG16/17 重放、恢复与构建证据；发布门禁仍按设计阻断，剩余阻塞同 A3/并行工作记录。
