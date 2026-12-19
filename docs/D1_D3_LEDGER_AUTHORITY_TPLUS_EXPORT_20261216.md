<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# D1/D3 ledger_authority 配置切换与 T+ 标准导出批次回执

日期：2026-12-16。范围：D1 + D3（不含 D2 T+ 期初迁移、D4 电子凭证档案中心、D5 双轨并跑对账）。

## 1. 目标与边界

- **D1 公司级账务权威（ledger_authority）**：公司配置 `ours`（默认，本系统账簿为权威）/`external`（外部 T+ 账簿为权威）。无配置行即 `ours`，默认不改变现有账务路径；仅新增配置、切换审计与显示字段。切换必须由管理者显式确认并填写原因、通过切换前检查、携带乐观版本号，且写入只追加事件与统一审计。`external` **不是**绕过独立复核/凭证审核/过账的开关，也不改变任何凭证、复核或入账规则。不做 T+ 实时推送/实时双向同步，仅以批次文件与回执交换。
- **D3 T+ 标准导出批次与回执**：按批次导出凭证文件（仅已记账凭证）与余额表，按版本保存内容指纹与明细；创建批次按幂等键去重，同批次重试不重复生成批次/版本；回执 CSV 做严格格式校验、按批次+版本+内容指纹绑定、逐项逐分核对，差异逐项进入统一异常池（`source_type=tplus_export`，`severity=blocking`）但**不自动重推、不自动重建、不自动关闭差异、不自动调账**；回执与差异全程可追溯；导出成功只是生成待交换文件，**不等于** T+ 已入账或已回执。
- 边界：不连接真实 T+、不使用真实客户数据/凭据、不伪造 T+ 回执；外部通道/真实生产直连属 H2 范围。

## 2. D1 设计与实现

### 2.1 数据模型（SQLite 255 / PostgreSQL 349）

- `ledger_authority_settings`：`(firm_id, company_id)` 唯一主键；`authority` CHECK `ours|external`；`version` 从 1 递增；`reason`（2–500 字）；`updated_by/updated_at`、`created_by/created_at`。无行=默认 `ours`、`version=0`。SQLite 触发器：`insert_guard`（初始必须 ours? 见迁移）、`identity_guard`（firm/company/created_by/created_at 不可改）、`no_delete`；PG 对应 `_guard_trg` 与公司写入门控 `_company_write`。
- `ledger_authority_events`（只追加）：id、firm_id、company_id、action（`switch_to_external` / `switch_to_ours`）、`from_authority`、`to_authority`、actor_id、reason、version、checks_json、created_at；SQLite `insert_guard`/`no_update`/`no_delete`，PG 仅 SELECT/INSERT 授权 + 守卫触发器。
- 当前模式/版本/审计只通过上述表，不修改既有账务表。

### 2.2 服务与 API（`nexus_backend/app/tplus/`）

- `authority.py`：`authority_summary(conn, firm_id, company_id)` 返回 `{authority, label, version, is_default, mode_note}`，供报表/交付/导出/T+ 响应注入显示模式（只读）。
- `service.py::TplusService`：
  - `get_authority(actor, company_id)`：需公司访问权限（`access.company(conn, actor, company_id)` 读）；返回当前模式、版本、`can_manage`、切换前检查结果 `checks`（`ok` + 明细）、审计事件摘要、`mode_note`、`connectivity="batch_file_no_realtime"`、`realtime_sync=False`、`boundary_note`；默认无行时 `authority="ours"`、`version=0`、`is_default=True`。
  - `switch_authority(actor, payload)`：公司级写事务 `write_scope="company"`；`access.company(conn, actor, company_id, manage=True)`（事务所 owner/admin 或公司 owner/admin，否则 403/404）；`confirmed` 必须为 `True`（否则 422「切换账务权威须显式确认，禁止静默切换」）；`reason` 2–500 字；`expected_version` 必须等于当前版本（否则 409「账务权威设置已被更新，请刷新后重试」）；目标模式与当前相同→409「账务权威已是该模式，无需切换」；检查未通过→409「切换前检查未通过：...」；通过后 UPSERT 设置（version+1），写 `ledger_authority_events`（action、from/to、actor、reason、checks_json）与统一 `audit_events`（`ledger_authority.switched`，book_id 为空，details 含 from/to/version/reason/event_id）。返回最新 view + `event_id`、`switched`。
  - 切换前检查 `_checks` 三项：`unresolved_blocking_exceptions`（本公司 `status<>'resolved'` 且 `severity='blocking'` 的异常池项数）、`unresolved_tplus_differences`（本公司 `source_type='tplus_export'` 且未解决的项数）、`open_export_batches`（本公司 `status<>'receipt_matched'` 的 T+ 导出批次数）。任一项非 0 即阻断切换。
  - 事件查询 `list_authority_events(actor, company_id)`（只读、公司隔离）。
- 路由（`nexus_backend/app/tplus/router.py`，prefix `/api/tplus`，通过 `app.main` 注入 `actor` 与 `application.state.tplus`）：
  - `GET /api/tplus/authority?company_id=`
  - `POST /api/tplus/authority/switch`
  - `GET /api/tplus/authority/events?company_id=`
  - `GET /api/tplus/overview?book_id=`
  - `GET /api/tplus/export-batches?book_id=&dataset=&status=&limit=&offset=`
  - `POST /api/tplus/export-batches`（201）
  - `GET /api/tplus/export-batches/{batch_id}?version=`
  - `GET /api/tplus/export-batches/{batch_id}/content?version=`
  - `POST /api/tplus/export-batches/{batch_id}/rebuild`
  - `POST /api/tplus/export-batches/{batch_id}/receipts`（201）
  - `GET /api/tplus/export-batches/{batch_id}/receipts`
- 权限：写操作统一要求账套 `review` 能力（`access.book(..., "review")`）；权威切换要求公司 `manage`；读要求公司/账套读权限；跨公司/跨所不可见（404/403）。

### 2.3 显示模式（报表/交付/导出）

- `app/reports/service.py`：报表列表逐行与报表详情视图附加 `ledger_authority`（`authority_summary`）。
- `app/accounting/service.py`：`list_exports` 与 `get_export` 附加 `ledger_authority`。
- `app/delivery/service.py`：`overview` 附加 `ledger_authority`。
- T+ 批次详情/概览/回执响应返回 `ledger_authority` 与批次生成时的 `authority_mode` 快照；这些均为只读附加字段，不改变原有字段、权限或账务路径。默认 `ours` 下所有原有行为不变。

### 2.4 前端

- `src/tplus-types.ts`：权威模式/检查/事件/批次/版本/回执/overview 类型、格式表头常量、状态与结果映射、查询串/金额格式化（只格式化分值，不重新计算金额）、切换与回执提交客户端校验；`ledgers-types.ts` 新增 `tplus` 分区；`pool-types.ts` 新增来源类型 `tplus_export`（"T+ 导出差异"）；`src/DocumentsWorkbench.tsx` 挂载 `TplusWorkbench`。
- `src/TplusWorkbench.tsx`：三个视图——「账务权威」（当前模式/版本、切换前检查明细、切换表单需管理者+显式确认+原因；无管理权限只读提示；切换历史事件）、「导出批次」（账套/数据集/状态筛选、新建批次含幂等键、批次详情含版本内容哈希与下载内容、重建版本表单；明确「已导出待回执不等于 T+ 已入账」）、「回执登记」（CSV 文本/回执引用、展示回执模板表头、逐项结果与差异、异常池关联；「不自动重推差异」提示）；无账套空态与加载/错误态。
- `src/tplus.css` 新增样式；`src/tplus.test.ts` 7 用例覆盖类型/标签/校验/格式表头/状态映射/静态渲染空态与账套内文案。

### 2.5 切换 SOP 与签章报送边界

**切换 SOP（ours ↔ external）**

1. **准备与核对**：通过 `GET /api/tplus/authority?company_id=` 查看当前模式、版本与切换前检查明细；在异常池处理未解决阻断异常与 `tplus_export` 差异；对未匹配回执的 T+ 导出批次完成回执登记或人工处理（差异归零前检查不通过）。需要留存的报表/导出文件先按显式操作生成，不自动推送。
2. **管理者发起**：由事务所 owner/admin 或公司 owner/admin 在公司范围内调用 `POST /api/tplus/authority/switch`，提交目标模式、`expected_version`、原因（2–500 字）并显式传 `confirmed=true`；非管理者、缺少确认、原因缺失、版本过期或检查未通过一律被服务端拒绝（422/409/403/404），**不存在静默切换**。
3. **落地与留痕**：切换成功后写入 `ledger_authority_events`（from/to、actor、reason、version、检查结果）与统一 `audit_events`（`ledger_authority.switched`），两者只追加、不可改删；报表/交付/导出响应中的 `ledger_authority` 显示模式随即可见。
4. **切换后边界**：`external` 只表示对外权威账簿在 T+，本系统仍按既有规则执行单据、独立复核、凭证生成/复核入账、交付与报表（**不得**把 `external` 当作绕过复核/审核/过账的依据）；系统不自动向 T+ 推送/拉取数据，也不承诺实时双向。
5. **签章报送**：对外报送（税务/银行/客户/监管）所需签章、电子签章/CA/时间戳、PDF/A/OFD 归档均不在 D1/D3 实现范围（电子签章合规属 H3 范围）。本系统**不自动签章、不自动报送**、不伪造签章或 T+ 回执；若使用 T+ 账簿对外报送，由 T+ 或其授权签章流程生成签章文件/报送回执，再由授权人员把 T+ 回执文件通过 D3 回执登记逐项核对、差异入异常池人工处理；使用本系统账簿对外报送时，由既定人工签章/报送流程处理，本系统仅提供报表与导出文件。
6. **切回 ours**：同样须通过检查归零、管理者显式确认与版本校验；历史模式切换事件完整保留，不得删除或覆盖。

## 3. D3 设计与实现

### 3.1 数据模型（SQLite 255 / PostgreSQL 349）

- `tplus_export_batches`：id、firm_id、company_id、book_id、period、dataset（`vouchers|trial_balance`）、format_version（`tplus-standard-v1`）、idempotency_key、request_fingerprint（64 hex）、current_version、status（`exported|receipt_diff|receipt_matched`）、content_sha256、filename、row_count、total_debit_cents、total_credit_cents、authority_mode（生成时权威模式快照）、note、created_by/created_at/updated_by/updated_at、version（乐观锁）。唯一约束 `(firm_id, company_id, book_id, idempotency_key)`；只允许更新有限列（状态/当前版本/内容摘要/计数/更新人时/乐观版本），身份列不可改，禁止删除。
- `tplus_export_versions`（只追加）：id、batch_id、version、content_text（完整 CSV 文本）、content_sha256、filename、row_count、total_debit_cents、total_credit_cents、reason、created_by/created_at；唯一 `(batch_id, version)`；禁止改删。
- `tplus_export_items`（只追加）：id、batch_id、batch_version、item_key、row_no、kind（`voucher|account`）、reference_id、payload_json、debit_cents、credit_cents、amount_cents、content_hash；唯一 `(batch_id, batch_version, item_key)`；禁止改删。
- `tplus_export_receipts`（只追加）：id、batch_id、batch_version、receipt_ref、receipt_sha256、content_text、result_status（`matched|diff`）、item_count、matched_count、diff_count、note、received_by/received_at；仅允许插入（同一批次版本可存在多份回执，但仅在尚未逐项匹配时允许登记更正回执，历史保留）。
- `tplus_export_receipt_items`（只追加）：id、receipt_id、batch_id、batch_version、item_key、external_ref、reported_debit_cents、reported_credit_cents、reported_closing_cents、receipt_status（成功/失败/空）、result（`matched|amount_diff|missing|extra|rejected`）、note、exception_item_id（关联异常池）、created_at；唯一 `(receipt_id, item_key)`。
- 异常池源类型扩展：SQLite 255 重建 `exception_pool_items` / `exception_pool_sources` 把 source_type CHECK 扩为含 `tplus_export`，保留全部列与行并逐字恢复全部守卫触发器（含外部表持有的 8 个触发器）；PG 349 对 `accounting.exception_pool_items` / `exception_pool_sources` 重建 CHECK 约束。`app/exception_pool/models.py` 增加来源标签「T+ 导出差异」，`service.py::_source_trace` 增加 `tplus_export` 分支（按 `source_id=receipt_item_id` 追溯批次/版本/回执/对象键/回执引用）。

### 3.2 标准格式与字段映射

格式版本 `tplus-standard-v1`；内容带 UTF-8 BOM、CRLF 行结束、金额两位小数（分值格式化，不重新计算金额）。

**凭证导出（vouchers）** 表头：
`对象键,凭证日期,凭证类型,凭证字号,摘要,科目编码,科目名称,借方金额,贷方金额,来源类型,来源单号,制单人,记账时间`

- 来源：当前账套已记账凭证（`vouchers` 及凭证明细），按 `voucher_date, voucher_type, voucher_no, id` 排序；无已记账凭证→409「当前账套没有可导出的已记账凭证」；凭证缺明细或借贷不平→409 拒绝导出。
- 每行=一条分录；`对象键=voucher.id`；`凭证字号`/科目编码/名称/摘要等取自凭证与科目；借/贷金额为分录金额两位小数；币种/来源/制单人/记账时间按凭证记录输出。
- 批次项（item）粒度=凭证：`item_key=voucher.id`，`debit_cents`/`credit_cents` 为该凭证借/贷合计，`amount_cents=debit_cents`。

**余额表导出（trial_balance）** 表头：
`对象键,科目编码,科目名称,科目类别,余额方向,期初余额,借方发生额,贷方发生额,期末余额`

- 来源：`PostingService.trial_balance_in_transaction` 的试算平衡行；无行→409「当前账套没有可导出的余额表数据」；按科目排序。
- 每行=科目；`对象键=account_id`；期初/发生额/期末均为两位小数；余额方向按科目余额方向输出。
- 批次项粒度=科目：`item_key=account_id`，`amount_cents=closing_cents`（期末余额），`debit_cents`/`credit_cents` 为发生额。

**回执（receipt CSV）** 表头必须精确等于：
`批次编号,批次版本,内容指纹,对象键,外部引用,借方金额,贷方金额,期末余额,回执状态,回执说明`

- 逐行绑定当前批次的 `current_version` 与版本内容 SHA-256（`内容指纹` 忽略大小写匹配 64 hex）、`批次编号=batch.id`。
- `回执状态` 仅允许 `成功`/`失败`；`对象键` 非空、≤200 且同一回执内不重复；`回执说明` ≤500；`外部引用` ≤120；金额非负、最多两位小数、拒绝科学计数/千分位等不严格写法。
- 按数据集限制列：`vouchers` 要求 `借方金额`、`贷方金额` 为数字且 `期末余额` 必须为空；`trial_balance` 要求 `期末余额` 为数字（可为负）且 `借方金额`、`贷方金额` 必须为空。
- 格式错误（表头不符、列数不符、空回执、批次/版本/指纹不匹配、对象键重复或为空、状态非法、金额格式非法、列限制不满足等）→422 拒绝整份回执，不落库、不改批次状态、不入异常池。

### 3.3 幂等、版本、回执与差异处理

- **创建批次**：幂等键 `(firm, company, book, idempotency_key)`；请求指纹 `sha256({book_id, period, dataset, format_version})`。已存在且指纹相同→返回既有批次详情并标记 `idempotent_replay=true`（不新增批次/版本/项）；指纹不同→409「导出幂等键已用于不同导出请求」。新建时写入 batch（version=1、status=exported）、version=1、全部 items，并记统一审计 `tplus_export.batch_created`。
- **重建版本（同批次重试）**：`POST /export-batches/{id}/rebuild`，需 `review` 权限；`expected_version` 必须等于批次当前 `version`（否则 409「导出批次已被更新，请刷新后重试」）；`status='receipt_matched'` 时 409「已回执匹配的批次不能重建；如确有变化请新建导出批次」；重新生成的内容 SHA-256、行数、借贷合计与当前版本完全一致→直接返回既有详情（`rebuilt=false, unchanged=true`），**不新增版本、不新增项**；内容有变化→新增版本 `current_version+1`、写入新版本与新 items、批次更新内容摘要/状态回到 `exported`/乐观 `version+1`，记录 `tplus_export.batch_rebuilt`。历史版本/项/回执/差异全部保留。
- **回执登记**：`POST /export-batches/{id}/receipts`，需 `review` 权限。对当前 `batch_version`：若已有回执的 `receipt_sha256` 与本次完全相同→幂等返回既有回执与差异（`idempotent_replay=true`），不重复写回执/回执项/异常池；若已有回执中存在 `result_status='matched'` 且本次内容不同→409「该批次版本回执已逐项匹配，无需重复登记」；若此前回执为差异（未匹配）则允许提交更正回执（新增回执行并保留历史）。逐项核对：
  - 导出项在回执中缺失→`missing`；
  - 回执状态 `失败`→`rejected`；
  - `vouchers`：回执借/贷金额（分）与导出项借/贷合计逐分不等→`amount_diff`；
  - `trial_balance`：回执期末余额（分）与导出项 `amount_cents` 逐分不等→`amount_diff`；
  - 回执对象键不在导出项中→`extra`；
  - 金额一致且状态成功→`matched`。
  回执 `result_status`：全部项 `matched` 且无 extra→`matched`，否则 `diff`；批次状态同步为 `receipt_matched` 或 `receipt_diff`（不自动重建、不自动重推、不更新 `tplus_export_items`/版本内容、不自动解决差异）；记统一审计 `tplus_export.receipt_registered`。
- **差异入异常池**：对每个非 `matched` 结果项，通过异常池 `dedup_key = tplus_export:{batch_id}:v{batch_version}:{item_key}` 幂等入池（重复提交/重复回执不重复建项）；`source_type=tplus_export`、`source_id=receipt_item_id`、`source_ref` 含批次/版本/回执引用/对象键；`severity=blocking`、`status=open`、`priority=high`；类别映射：`amount_diff→amount_mismatch`、`missing/extra→source_missing`、`rejected→other`；标题「T+ 回执差异（{类型}）：{对象标签}」。差异仅通过异常池人工流程处理（不自动重开/关闭/重推）；回执项 `exception_item_id` 可反查异常池项。
- **不做实时双向**：所有响应返回 `connectivity="batch_file_no_realtime"`、`realtime_sync=false` 与边界说明；导入/导出均为显式批次文件操作，无后台自动重推任务。

### 3.4 前端（续）

- 「导出批次」视图：批次列表（状态标签、当前版本、内容哈希、行数/借贷合计、权威模式快照）、新建批次表单（账套、数据集、幂等键）、批次详情（版本列表与下载/查看内容、逐版本 SHA-256、重建新版本表单带原因与 expected_version）、回执登记区（粘贴回执 CSV/回执引用、模板表头提示、提交后展示逐项结果与差异及异常池编号；「不自动重推差异，请到异常池人工处理」提示）。
- 「回执」数据不承诺 T+ 已入账；页面文案明示「已导出待回执不等于 T+ 已入账」「批次文件交换，不承诺实时双向」。

## 4. 迁移与复核

- 新增前向迁移：SQLite `255_tplus_ledger_authority.sql`、PostgreSQL `349_tplus_ledger_authority.sql`；未修改历史迁移/校验和。SQLite 255 重建异常池两张表扩 CHECK 并恢复全部触发器；SQLite 255 在空库全量（255 个 SQLite 迁移）与 254 升级路径均验证通过（升级仅应用 255/256，`ledger_authority_*`/`tplus_export_*`/`archive_packages` 表与守卫触发器存在、异常池 CHECK 含 `tplus_export`）。并行成员新增 SQLite 256 / PostgreSQL 350（D4 归档）已在同一候选内。
- `deploy/release/migration-review.json` 已同步为当前 592 文件候选（337 PostgreSQL + 255 SQLite，sha `6f5ea5cbd0997840686353b044b439ea08510b9f51423cfd4792eec8a23c9656`），`status` 保持 `pending_postgres_apply`：当前候选未在真实 PG16/17 实例重放；A1 的 PG16/17 证据只覆盖旧 570 文件候选（sha `a7a68b7b…`），仅作为 stale boundary，不覆盖新迁移（246–256 / 340–350）。未伪造 PG 证据。

## 5. 测试与真实验证结果

环境：项目 `.venv` Python / 本地 npm；SQLite 临时库 + FastAPI TestClient；未使用真实客户数据/凭据。

| 命令 | 真实结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_d1d3_tplus.py -q` | **7 passed, 1 warning in 37.60s**（覆盖：默认 ours/受控切换/权限/审计/隔离；切换前检查阻断至清理；凭证导出批次幂等与版本重建；回执差异入池/更正回执/不自动重推；回执格式校验与权限+并发版本；报表/交付/导出显示模式；HTTP 路由） |
| 相关旧回归组合（B8/B9 异常池、stage9 delivery、q05 export、plt05 export guards、p0_03 report export、r05 report export permissions、delivery_followups） | **92 passed, 1 warning in 308.87s** |
| 迁移/发布组合：`test_migration_compatibility.py`、`test_release_migration_history.py`、`test_ag00_migration_idempotency.py`、`test_qs01_migration_integrity.py`、`test_release_deploy_contract.py` | **40 passed in 12.26s**（256 语法错误修复后复跑） |
| `.venv\Scripts\python.exe scripts\check_migration_idempotency.py` | 退出 0（349–350 的 dynamic_ddl 提示需真实 PG 重放） |
| `ruff check` tplus/exception_pool/main/reports/delivery/accounting/测试 | All checks passed（退出 0） |
| `npm run typecheck` / `npx eslint` 目标文件 | 退出 0 |
| `npx vitest run src/tplus.test.ts` | 7 passed |
| `npx vitest run` | **192 文件 / 1684 passed** |
| `npm run build` | 成功 **4.53s**（仅既有 >500 kB chunk 提示） |

另：空库与 254 升级路径显式验证（上面 §4）结果为通过（升级后迁移总数 255，不重复应用）。

## 6. 候选指纹与迁移复核状态

- 候选快照（收尾重算）：HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`（未提交）；source **2889** 文件 / `f100cf9b131d9c2becf0973c80015946743c8f9334649723a07b318cd7476f4f`；migration **592** 文件 / `6f5ea5cbd0997840686353b044b439ea08510b9f51423cfd4792eec8a23c9656`；worktree_clean=false。
- 迁移复核：`status=pending_postgres_apply`，`candidate_migration_sha256` 与当前 592 文件候选一致；真实 PG16/17 重放、同候选发布门禁（技术/构建/恢复证据、远端 CI、人工批准）仍缺；check_release_candidate.py 需显式 PG16/17 证据（未伪造）。

## 7. 改动文件

新增：
- `nexus_backend/app/tplus/__init__.py`
- `nexus_backend/app/tplus/models.py`
- `nexus_backend/app/tplus/authority.py`
- `nexus_backend/app/tplus/service.py`
- `nexus_backend/app/tplus/router.py`
- `nexus_backend/migrations/sqlite/255_tplus_ledger_authority.sql`
- `nexus_backend/migrations/postgres/349_tplus_ledger_authority.sql`
- `nexus_backend/tests/test_d1d3_tplus.py`
- `src/tplus-types.ts`
- `src/TplusWorkbench.tsx`
- `src/tplus.css`
- `src/tplus.test.ts`
- `docs/D1_D3_LEDGER_AUTHORITY_TPLUS_EXPORT_20261216.md`

修改：
- `nexus_backend/app/main.py`（装配 TplusService / 路由）
- `nexus_backend/app/reports/service.py`、`nexus_backend/app/accounting/service.py`、`nexus_backend/app/delivery/service.py`（附加 `ledger_authority` 显示字段）
- `nexus_backend/app/exception_pool/models.py`、`nexus_backend/app/exception_pool/service.py`（`tplus_export` 来源标签与追溯）
- `src/ledgers-types.ts`、`src/pool-types.ts`、`src/DocumentsWorkbench.tsx`（挂载 T+ 工作台与异常池来源）
- `docs/CURRENT_ACCEPTANCE.md`、`deploy/release/migration-review.json`（按流程同步；迁移复核仍 pending）

## 8. 剩余阻塞与边界

- 未在真实 PostgreSQL 16/17 实例重放当前 592 文件迁移候选 → `migration-review.json` 保持 `pending_postgres_apply`；A1 旧证据不覆盖新迁移。
- 未跑同候选远端 CI、构建/恢复证据与人工发布批准；未获授权 commit/push/deploy。
- 未连接真实 T+ 或任何外部系统；不承诺 T+ 实时双向/自动推送/自动重推；导出成功不等于 T+ 已入账。
- 并行任务 D4 新增 SQLite 256 / PostgreSQL 350 已在当前迁移候选内（由 D4 负责人验收）；本次仅如实纳入候选指纹与 migration-review，不改其实现。
- D2（T+ 期初迁移）、D5（双轨并跑对账）、H4 等后续任务不在本工作包范围。
