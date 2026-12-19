<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# B8/B9 异常池 v1 与自动化指标 v1 及试点埋点验收（2026-12-15/16）

覆盖工作包：`B8`（统一异常池 v1，复用 cases/intelligence 与单据异常事件）+ `B9`（自动化指标 v1：直通率、异常率、人工分钟、待处理量、超时；口径固定、可从单据事件重算、埋点不阻塞业务）。本轮仅本地 SQLite 合成数据、本地 HTTP/服务测试、前端单元/渲染测试与真实浏览器 Playwright e2e（真实前后端 + 合成演示账套），**未提交、未推送、未部署，未使用真实客户数据或生产凭据**。

## 1. 范围与实现方式

### 后端：异常池（`nexus_backend/app/exception_pool/`）

- `models.py`：异常池状态/来源/分类/严重程度/优先级/解决代码/动作的固定枚举与中文标签；请求模型 `PoolManualCreate`、`PoolAssign`、`PoolClaim`、`PoolStart`、`PoolComment`、`PoolResolve`、`PoolReopen`、`PoolMerge`；SLA 时间归一化 `normalize_due_at`（裸日期按 Asia/Shanghai 当日 23:59:59 结束，统一转为 UTC ISO）。
- `service.py`（`ExceptionPoolService`）：
  - **不重造任务系统**：工单来源只读取既有 `case_tasks`（`kind='exception'` 且 `state<>'closed'`），不复制/改动 cases 状态机；智能发现只读取既有 `intelligence` 服务的 `exceptions()` 结果；单据异常只读取既有 `document_exception_records`、凭证申请撤回只读取既有 `manual_review_withdrawals` + `manual_review_requests` + `accounting_document_vouchers`。来源记录全部保留在原业务表，不删除、不改写原业务状态。
  - `sync(actor, company_id=None, book_id=None)`：汇总来源入池。去重键 `document:{book}:{document}:{category}`、`document_voucher:{book}:{document}:{kind}:{request}`、`case:{case_id}`、`intelligence:{event_id}:{code}`、`manual:{company}:{idempotency_key}`；同一来源重复同步计入 `unchanged`；不同来源命中同一去重键时合并来源（`merged`）并追加 `exception_pool_sources` 与 `merged` 审计事件，不覆盖原来源。已入池项在来源消失时**不会被自动关闭**。
  - **显式跨来源合并（补修）**：`merge(actor, item_id, payload)` 仅管理人可操作，用 `expected_version`/`duplicate_version` 乐观并发校验把同一公司内另一条未解决的重复异常（不同来源亦可）并入目标项：被合并项置为 `resolved`、`resolution_code='duplicate'`、写 `merged_into/merged_at/merged_by`，合并链接此后不可改动；目标项保留自身状态，版本递增，并追加 `merged` 审计事件；被合并项的全部来源、事件、追溯记录保留，其来源与追溯（带 `merged_from_item_id` 标记）并入目标详情与 `merged_items` 快照，可通过 `merged_target` 从被合并项定位目标。已合并项不能单独重开（409）、不能再作为分派/解决/合并目标（409）；后续同步命中同一去重键或同一来源时归到存活目标。数据库触发器（SQLite/PG）强制合并链接不可变、被合并项必须保持 duplicate 已解决且备注至少 2 字、目标必须为同公司未合并项；来源原业务记录一律保留，不删除证据。
  - 权限：`company` 可见性校验（`AccessControl`）；管理权限（分派/解决/重开/人工登记/同步）限于事务所 owner/admin、企业 owner/admin/finance 或拥有该企业任一套账 `review` 权限者；被分派人可处理/解决自己的异常；普通成员仅可查看与备注。被分派人必须是活跃用户且有企业访问权。
  - 显式生命周期：`open(待处理) → acknowledged(已认领) → in_progress(处理中) → resolved(已解决)`，`reopen` 仅管理人可操作并写审计；认领要求 `open` 且未被分派给他人；解决必须提交 `resolution_code`（fixed/false_positive/duplicate/accepted）与 `resolution_note`；全部写操作用 `expected_version` 乐观并发（冲突 409）并追加只追加的 `exception_pool_events`（collected/merged/assigned/claimed/started/commented/resolved/reopened）。
  - 追溯：`_source_trace` 按来源类型返回原单据/原凭证申请/原异常工单/原智能事件/人工登记追溯对象；原记录不可用时返回 `available=false` 的明确提示，不编造；来源仍在时附带原单据摘要（单号、类型、期间、状态、账套）供前端跳转。
  - `list`（company/book/status/source_type/category/assignee/overdue/mine/q/分页，返回 counts 与 as_of）、`get`（含 sources/events/traces/permissions）、`assignees`。
- `router.py`：`GET /api/exception-pool`、`POST /api/exception-pool/sync`、`POST /api/exception-pool/items`、`GET /api/exception-pool/assignees`、`GET /api/exception-pool/items/{item_id}`、`POST /api/exception-pool/items/{item_id}/assign|claim|start|comments|resolve|reopen|merge`；`GET /api/automation-metrics`。

### 后端：自动化指标（`nexus_backend/app/exception_pool/metrics.py`）

`AutomationMetricsService.compute` 从权威业务表重算，**不从埋点表取任何指标值**：

| 代码 | 名称 | 分子 | 分母 | 时间窗/口径 |
|---|---|---|---|---|
| `straight_through_rate` | 直通率 | 窗口内提交且未被驳回、未登记单据异常、当前凭证申请未撤回，且生成凭证已记账（`voucher_id` 存在）的单据数 | 窗口内提交的单据数（按 `submitted` 事件时间落入窗口去重） | 单据事件时间（UTC ISO8601，半开区间 `[from, to)`） |
| `exception_rate` | 异常率 | 窗口内提交且存在单据异常记录或当前凭证申请已撤回的单据数 | 同口径提交单据数 | 同上 |
| `manual_minutes` | 人工处理分钟 | 窗口内 `approved` 事件与其对应单据最近一次 `submitted` 事件的时间差之和（分钟，1 位小数；`document_count` 为覆盖单据数） | — | 按 `approved` 事件时间落入窗口；对应 `submitted` 须在批准之前 |
| `pending_count` | 待处理量 | 截至 `as_of` 未解决异常池项 + 待独立复核单据 + 待复核/已批准未记账凭证申请 | — | 快照口径（各组成部分返回于 `components`） |
| `overdue_count` | 超时数 | 截至 `as_of` 未解决且 `due_at` 已过的异常池项数 | — | 快照口径 |

- 默认窗口：`from` 为 Asia/Shanghai 当月 1 日 00:00 转 UTC，`to` 为当前 UTC；`date_from`/`date_to` 支持 ISO 时间；非法时间或 `from >= to` 返回 422；窗口与口径定义随响应 `definitions` 一并返回。
- 分母为 0 时 `value=null`、`display="—"`，不冒充 0%；按公司/单据类型/期间分组（`by_document_type`、`by_period`）返回提交数、直通数、直通率、异常单据数与异常率。
- 指标查询范围：`company_id`（必须可见）、`book_id`（可选，账套须可见）、`document_type`、`period`（`YYYY-MM`），仅返回当前身份可见公司的数据。

### 埋点（`nexus_backend/app/exception_pool/telemetry.py`）

- `record_metric_event` 写入只追加的 `automation_metric_events`；在独立事务与异常捕获中执行，**任何埋点失败只记录日志，不影响业务事务、返回结果与指标计算**；指标值始终由单据事件与异常池事实重算，响应 `telemetry` 块仅为观测计数与说明。
- 已接埋点（`METRIC_EVENT_TYPES` 固定枚举）：`DocumentService` 的 `document_submitted`、`document_approved`、`document_rejected`、`document_cancelled`、`document_exception_recorded`、`voucher_requested`、`voucher_posted`、`voucher_withdrawn`、`voucher_reversal_requested`、`voucher_reversal_posted`；异常池的 `pool_item_collected`、`pool_item_assigned`、`pool_item_claimed`、`pool_item_resolved`、`pool_item_reopened`。埋点只记录公司/账套/对象引用与事件关联字段（如复核意见、异常分类、凭证种类、被分派人），不含金额、税号、银行账号等无关敏感字段。

### 数据模型与迁移

- 新增 SQLite `nexus_backend/migrations/sqlite/250_exception_pool_metrics.sql` 与 PostgreSQL `nexus_backend/migrations/postgres/344_exception_pool_metrics.sql`（均为前向迁移，**未修改任何历史迁移或校验和**）。
- 补修新增 SQLite `nexus_backend/migrations/sqlite/251_exception_pool_merge.sql` 与 PostgreSQL `nexus_backend/migrations/postgres/345_exception_pool_merge.sql`：为 `exception_pool_items` 增加可空 `merged_into`/`merged_at`/`merged_by` 列与索引，并创建合并守卫触发器（合并链接不可变且需目标/时间/操作人；被合并项任何更新必须保持 `resolved` + `duplicate` + 备注≥2 字；目标须为同公司未合并项；SQLite/PG 均拒绝直接回退合并链接或把已合并项改回未解决）。
- 新表：`exception_pool_items`、`exception_pool_sources`、`exception_pool_events`、`automation_metric_events`。SQLite 侧含只增/事件不可变/禁止删除/公司写入门控与审计触发器；PostgreSQL 侧 `ENABLE/FORCE ROW LEVEL SECURITY`、企业/账套策略、守卫与公司写入门控触发器、按角色授权。
- `deploy/release/migration-review.json` 已同步为当前 582 文件迁移候选（332 PG + 250 SQLite，`migration_sha256=d92bb1a5456f979e734bf573ad3e4f9025725528ebdf0da541b2976c140651bf`，登记含 SQLite 250/251 / PostgreSQL 344/345），保持 `status=pending_postgres_apply`。A1 的 PG16/17 实跑证据只覆盖旧的 570 文件候选（`a7a68b7b…`），**不能覆盖本候选新迁移**；未手改任何回执或证据。

### 前端

- `src/pool-types.ts`（新）：异常池/指标类型与标签、查询串构造（`poolQuery`/`metricsQuery`）、制度化的展示辅助（`poolStatusTone`、`poolSeverityTone`、`poolTraceSummary`、`poolTraceDocumentId`、`poolTimeText`、`newIdempotencyKey`）。前端不重算指标值，只展示服务端返回的 `display`/`numerator`/`denominator`/`components`。
- `src/ExceptionPoolWorkbench.tsx`（新）：在单据工作台内新增“异常池”“自动化指标”分区。
  - 异常池：按状态/来源/只看超期/只看我的/关键字筛选；同步来源；异常列表（来源、分类、严重/优先级、状态、分派人、要求完成与超期、更新时间）；人工登记（标题/分类/严重程度/优先级/要求完成时间/来源说明/异常说明，幂等键）；详情展示来源、原单据/凭证/证据追溯（可跳回原单据）与完整处理记录；按权限显示认领、分派（对象/优先级/要求完成时间）、开始处理、备注、解决（代码+说明）、重新打开；错误与成功通过 `role=alert`/`role=status` 可见；未解决的异常不提供“关闭”捷径。
  - 自动化指标：期间/开始/结束时间筛选；五张指标卡（直通率、异常率、人工处理分钟、待处理量、超时数，含分子/分母/组成项与来源）；按单据类型、按期间分组表；指标口径定义表；埋点观测块（明确“不参与指标计算”）；窗口内无提交单据时比率显示“—”并明确提示“不代表 0% 直通”。
- `src/exception-pool.css`（新）：仅使用现有设计令牌的布局与卡片样式。
- 接线：`src/ledgers-types.ts` 的 `LedgerSection`/`ledgerSections` 新增 `exceptions`（异常池）与 `metrics`（自动化指标）；`src/DocumentsWorkbench.tsx` 在 `section` 为这两个分区时渲染 `ExceptionPoolWorkbench`，共享当前账套选择，点击“打开原单据”回到单据链并选中原单据。

## 2. 改动文件清单

- 后端：`nexus_backend/app/exception_pool/__init__.py`、`models.py`、`service.py`、`metrics.py`、`telemetry.py`、`router.py`（均新）；`nexus_backend/app/documents/service.py`（仅追加埋点调用 `_emit_metric_safe`，业务逻辑与返回值未改）；`nexus_backend/app/main.py`（装配 `ExceptionPoolService`/`AutomationMetricsService` 与路由）。补修：`models.py` 增加 `PoolMerge`；`service.py` 增加 `merge()`、`_surviving_item()`、合并追溯/来源规则与 `merged_items`/`merged_target`/`can_merge`；`router.py` 增加 `POST /api/exception-pool/items/{item_id}/merge`。
- 迁移：`nexus_backend/migrations/sqlite/250_exception_pool_metrics.sql`、`nexus_backend/migrations/postgres/344_exception_pool_metrics.sql`（新）；补修新增 `nexus_backend/migrations/sqlite/251_exception_pool_merge.sql`、`nexus_backend/migrations/postgres/345_exception_pool_merge.sql`（新）。
- 后端测试：`nexus_backend/tests/test_b8_b9_exception_pool_metrics.py`（新，9 个用例：异常池汇聚/去重合并/不静默关闭/人工登记/分派认领处理解决重开与权限/超时/追溯与审计；指标口径分子分母、窗口边界、重算与埋点缺失不影响指标、空数据与分组；HTTP 往返与 403/409/422；补修新增显式跨来源合并（服务层：跨来源合并保留来源/追溯/事件/审计、重复合并与已合并项重开/再合并被拒、数据库触发器拒绝回退合并链接与改回未解决）与 HTTP 合并流程（不同来源合并、权限 403、幂等/冲突 409、被合并项详情与 `merged_items`、列表 counts 与指标 `pool_open` 一致））。
- 前端：`src/pool-types.ts`（新）、`src/ExceptionPoolWorkbench.tsx`（新）、`src/exception-pool.css`（新）、`src/ledgers-types.ts`、`src/DocumentsWorkbench.tsx`。
- 前端测试：`src/b8-b9-exception-pool.test.ts`（新，11 个用例：查询串、状态/严重度样式、追溯摘要与不可用追溯、上海时区时间显示、幂等键、分区登记、两个分区服务端渲染、指标报告展示、空提交不冒充 0%、工作台导航入口）。
- 浏览器 e2e：`e2e/b8-b9-exception-pool.spec.ts`（新，1 个全链路用例，真实前后端 + 合成演示账套，不 mock 接口、不直接插库）。截图 8 张存 `tmp_test/b8-b9-exception-pool/`：`01-pool-list.png`、`02-pool-detail.png`、`03-original-document.png`、`04-assigned.png`、`05-resolved.png`、`06-manual-overdue.png`、`07-metrics.png`、`08-metrics-all-periods.png`。
- 发布/验收登记：`deploy/release/migration-review.json`（由并行成员按 580 文件候选同步，本工作包复核一致）、`docs/CURRENT_ACCEPTANCE.md`、本文件。

## 3. 执行命令与真实结果

后端测试统一使用项目 `.venv` Python（`.venv\Scripts\python.exe`）。

| 命令 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b8_b9_exception_pool_metrics.py -q` | **7 passed**, 1 warning（35.91s） |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b8_b9_exception_pool_metrics.py nexus_backend/tests/test_p1_01_document_chain.py nexus_backend/tests/test_p1_02_document_vouchers.py nexus_backend/tests/test_p1_03_document_evidence_roles.py nexus_backend/tests/test_b4_documents_workbench.py nexus_backend/tests/test_b5_batch_voucher_reconciliation.py -q` | **40 passed**, 1 warning（125.17s；含 B8/B9 7 项与 P1 单据链/凭证/岗位、B4、B5 回归） |
| `.venv\Scripts\python.exe -m ruff check nexus_backend/app/exception_pool nexus_backend/app/documents/service.py nexus_backend/app/documents/router.py nexus_backend/app/main.py nexus_backend/tests/test_b8_b9_exception_pool_metrics.py` | 通过（All checks passed） |
| `.venv\Scripts\python.exe scripts/check_migration_idempotency.py` | 退出 0（静态扫描；PG 动态 DDL 提示由真实 PG 重放专项覆盖） |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_release_candidate.py nexus_backend/tests/test_release_gate.py nexus_backend/tests/test_qs01_migration_integrity.py nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_migration_idempotency_ledger.py nexus_backend/tests/test_migration_idempotency_scanner.py -q` | **185 passed**（73.17s；含当前 580 文件迁移候选与 `migration-review.json` 一致性校验） |
| `npm run typecheck` | 退出 0 |
| `npm run lint` | 退出 0 |
| `npx vitest run` | **188 files / 1655 passed**（含 B8/B9 新增 11 用例） |
| `npm run build`（仓库内 `TEMP`/`TMP`） | 通过（`✓ built in 4.49s`） |
| `npx prettier --check src/ExceptionPoolWorkbench.tsx src/pool-types.ts src/exception-pool.css src/b8-b9-exception-pool.test.ts e2e/b8-b9-exception-pool.spec.ts src/ledgers-types.ts` | 通过；共享文件 `src/DocumentsWorkbench.tsx` 存在他项并行改动区域的既有格式差异，未越权重排 |
| `npx playwright test e2e/b8-b9-exception-pool.spec.ts --reporter=line`（PATH 前置 `.venv\Scripts`） | **1 passed**（30.2s）；截图 8 张 |

### e2e 实际走通的链路

会计复核身份 → 单据工作台新建草稿 → `#dw-exceptions` 登记“金额或科目不一致”异常原因 → 提交复核 → 切到“异常池” Tab → 同步异常来源（汇聚单据异常）→ 列表显示来源/分类/状态 → 打开详情看到来源与单据异常记录追溯 → “打开原单据”跳回单据链并显示原单据及“登记异常”事件 → 回到异常池 → 认领 → 分派（选择被分派人/高优先级/要求完成时间）→ 开始处理 → 添加备注 → 解决（fixed + 说明）→ 重新打开（备注）→ 人工登记（source_missing / blocking / high / 过去的要求完成时间）→ 列表与详情显示“已超期”、阻断、未解决仍保留（`未解决 1`、`已超期 ≥1`）→ 切到“自动化指标” Tab：五张指标卡、按单据类型/按期间分组、指标口径定义表、埋点观测块、窗口内提交数 ≥1、`Asia/Shanghai` 与事件时间口径文本、“—不代表 0% 直通”说明（空提交时）→ 清空期间重新查询仍为服务端返回值 → 回到异常池确认人工异常仍为“待处理”。全程无 mock、无直接插库、无绕过独立复核或自动过账。

### e2e 回归说明

- `e2e/b4-documents-workbench.spec.ts` 单独运行通过；`e2e/p1-documents-workbench.spec.ts` 单独运行 **5 passed**（38.8s）。
- 同库组合跑 `b4 + p1 + b5` 时首轮出现 2 项失败（`b4:88`、`p1:37`），`b4 + p1` 组合 6 passed / 1 failed（`p1:37`）；`p1` 单独复跑 5 passed，`b5` 在组合跑中通过。该现象与 B5 验收文档记录的“同库多 spec 组合运行导致 p1 待复核单据 strict mode 冲突/时序”一致，与本次新增分区无代码交集（新增分区按钮与文档列表无冲突）；本工作包未修改 b4/p1/b5 相关逻辑。

### B8 补修（显式跨来源合并）追加验证（2026-12-16 02:09 起，项目 `.venv`）

| 命令 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b8_b9_exception_pool_metrics.py -q` | **9 passed**, 1 warning（42.67s；含补修新增 2 个合并用例；首轮因 SQLite 合并守卫未拦住“把已合并项改回未解决”的原始 SQL 而 1 failed，补强 251/345 触发器后通过） |
| `.venv\Scripts\python.exe -m ruff check nexus_backend/app/exception_pool nexus_backend/tests/test_b8_b9_exception_pool_metrics.py nexus_backend/migrations` | All checks passed |
| `.venv\Scripts\python.exe scripts/check_migration_idempotency.py` | 退出 0（静态扫描；`--strict-review` 对 dynamic_ddl 仍待真实 PG 重放） |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_qs01_migration_integrity.py nexus_backend/tests/test_ag00_migrate_status.py nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_migration_idempotency_ledger.py -q` | **41 passed**（11.36s；含 582 文件迁移结构/兼容/幂等/历史校验） |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_release_candidate.py nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_migration_compatibility.py -q` | **64 passed**（65.14s） |
| 候选复算（`scripts/release_candidate.py` 的 `candidate_fingerprint()`） | migration **582 文件** / `d92bb1a5456f979e734bf573ad3e4f9025725528ebdf0da541b2976c140651bf`；`migration-review.json` 已同步为该指纹并保持 `pending_postgres_apply` |

补修未改前端文件，上一节前端 typecheck/lint/vitest/build 与 e2e 结果仍为同一前端代码；后端回归（P1 单据/凭证/岗位、B4、B5）未重跑，合并改动仅涉及新异常池模块与新增列/触发器，不改变既有表结构与单据业务逻辑。

## 4. 边界与剩余阻塞

- 未提交、未推送、未部署；未修改历史迁移、校验和、回执或他人改动；未使用真实客户数据、生产凭据或真实银行/OA 通道。
- 真实 PostgreSQL 16/17 上对当前 582 文件候选（含 SQLite 250/251 / PostgreSQL 344/345）的新迁移重放、RLS/触发器/运行时角色验证未执行，`migration-review.json` 保持 `pending_postgres_apply`；`check_release_candidate.py` 所需同候选 PG16/17 与技术/构建/恢复证据、人工批准仍缺，发布门禁按设计阻断。合并守卫仅有 SQLite 触发器实测（测试中验证拒绝原始 SQL 回退），PostgreSQL 侧触发器函数已编写但尚未在真实 PG 运行。
- 智能发现来源只读取 `IntelligenceService.exceptions()` 既有结果；在无真实模型调用或未产生 finding 的环境中该来源为空，异常池不会编造智能异常；真实渠道与真实客户试点仍需 A4 所列客户授权与资料。
- 指标默认窗口为本月（Asia/Shanghai）；跨月/历史对比需要调用方显式传 `from`/`to`，本轮 e2e 与测试均按固定合成数据与当前时间窗验证，不宣称已测量真实客户的人工分钟或异常率。

## 5. 收尾候选指纹（2026-12-16 02:15，受并行成员改动影响，按仓库脚本复算）

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`（未提交，`worktree_clean=false`）
- source：**2836 文件** / `5bd93c5af103d26a9d1d41523d13b8d439c7e739ef61f96135e503b1b9e8e955`（并行成员持续改动，B5 文档记录时曾为 2826 / `b041c943…`；本工作包只改 `nexus_backend/app/exception_pool/`、新增 SQLite 251 / PostgreSQL 345、测试、`deploy/release/migration-review.json` 与文档）
- migration：**582 文件** / `d92bb1a5456f979e734bf573ad3e4f9025725528ebdf0da541b2976c140651bf`（332 PG + 250 SQLite；与 `migration-review.json` 的 `candidate_migration_sha256` 一致，状态 `pending_postgres_apply`）
