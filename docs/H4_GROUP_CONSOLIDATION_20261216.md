<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# H4 多准则/合并报表基础能力（合并底稿，t32）

日期：2026-12-16
任务：t32 [H4] 多准则/合并报表基础能力（长期）
执行：authority-finance（attempt `af50f7aa-2920-4041-acb6-d31e6ba29b7b`）

## 1. 范围与边界

本项实现**管理口径合并底稿**：以合并主体、合并范围版本、跨准则科目映射版本、经独立复核的调整分录（含内部交易抵消）为依据，只读取各单体账套**已复核/已发布**的正式报表与**已批准且有依据**的调整，按整数分确定性汇总，输出合并资产负债表/利润表与少数股东权益计算，并可逐项追溯到单体报表运行与来源凭证。

明确边界：

- **只读单体法定账**：不写回任何单体账簿、不生成或修改凭证、不自动过账；不改既有正式报表、月结、交付与凭证流程。
- **合并底稿不是法定审计报告**：界面与 API 文案均标注“管理口径汇总”“不构成法定审计报告”，集团法定合并报表与审计调整不在本项范围。
- **模型不参与计算**：合并金额、抵消分录、少数股东权益全部由确定性整数分代码计算，无模型调用、无模型推断。
- **不无依据生成抵消**：调整必须登记依据类型与外部依据编号（`basis_type`/`basis_ref`），并至少关联一条**已过账凭证**（`group_consolidation_adjustment_sources` 校验凭证属于本事务所、且在合并范围公司内）；缺少依据或来源时拒绝（409/422）。
- **合成集团数据**：测试全部使用合成公司、合成凭证与合成报表，不使用真实集团数据。
- **不修改历史迁移**：新增 SQLite 265 / PostgreSQL 359，不改动既有迁移与校验和。

## 2. 数据模型（SQLite 265 / PostgreSQL 359）

新增 10 张表（`nexus_backend/migrations/sqlite/265_group_consolidation_h4.sql`、`nexus_backend/migrations/postgres/359_group_consolidation_h4.sql`）：

| 表 | 用途与要点 |
|---|---|
| `group_consolidation_groups` | 合并主体（名称 2–80、目标准则 `small_enterprise|enterprise`、报告币种三位大写、状态、备注、`version`）；不删除，内容变更走版本与审计。 |
| `group_consolidation_scopes` | 合并范围版本（`version` 只增、`status` `active|superseded`、`content_sha256`、备注），每个合并主体仅一个活动版本。 |
| `group_consolidation_scope_entities` | 范围成员（`company_id`、可选 `parent_company_id`、`ownership_bp` 1–10000 万分比、备注、`company_name_snapshot`）；插入后不可改删，归属校验公司与母公司属于本事务所。 |
| `group_consolidation_mapping_versions` | 目标准则的科目映射版本（`target_standard`、`version` 只增、`status` `active|superseded`、`content_sha256`）。 |
| `group_consolidation_mapping_lines` | 映射行（来源准则/报表/行编码/行名称 → 目标报表/类别/编码/名称，`sign_multiplier` ±1）；插入后不可改删；同版本内来源键唯一。 |
| `group_consolidation_adjustments` | 调整分录/抵消分录（`period`、`kind` `cross_standard|elimination`、`description`、`basis_type` `policy_mapping|intercompany_balance|intercompany_transaction|other_document`、`basis_ref`、`status` `draft|approved|rejected`、借贷合计、`content_sha256`、幂等键、复核人/复核时间/说明）。 |
| `group_consolidation_adjustment_lines` | 调整行（报表 `balance_sheet|profit_statement`、类别 `asset|liability|equity|income|expense`、行编码/名称、借方/贷方分、可选 `entity_company_id`）。借贷必须平衡（至少 2 行）；仅草稿可改。 |
| `group_consolidation_adjustment_sources` | 调整来源凭证（公司、`voucher_id`、备注），校验公司属于合并范围、凭证已过账且属于本事务所；插入后不可改删。 |
| `group_consolidation_workpapers` | 合并底稿版本（`period`、`version` 只增、`status` `draft|reviewed|rejected|superseded`、`content_json`、`summary_json`、`content_sha256`、幂等键、复核人/时间）。 |
| `group_consolidation_events` | 只追加审计事件（创建/范围/映射/调整/复核/底稿/复核；`id`、`firm_id`、`group_id`、`object_type`、`object_id`、`action`、`actor_id`、`details_json`、`created_at`）；无更新/删除。 |

保护机制：

- SQLite：每个表附带 `insert_guard`/`no_delete`/内容与状态守卫触发器（范围成员、映射行、调整行、调整来源、事件不可改删；底稿仅在草稿态可更新、审批后不可变；版本只增）。
- PostgreSQL：同结构 `accounting.*` 表，`ENABLE+FORCE ROW LEVEL SECURITY` 的租户策略、公司写入门控（`firm_id` 绑定当前租户上下文）、最小权限授权、`*_guard_trg` 守卫触发器（版本/状态/复核分离/不可变与只追加）；RLS 与触发器动态 DDL 属 `check_migration_idempotency.py` 的 `dynamic_ddl` 提示项，需真实 PG16/17 重放验证。
- 全部查询/写入按 `firm_id` 隔离；跨事务所读取返回 404/空集。

## 3. 业务规则

### 3.1 权限与职责分离

- 读取（`overview`/详情/列表/事件/映射查询）需事务所成员读权限；写操作（建集团、范围版本、映射版本、建调整）需**事务所管理者角色**（`require_manager`，`FIRM_MANAGERS = {"owner", "admin"}`）。
- 调整复核与底稿复核需**管理者且非创建人**（独立复核），`expected_version` 乐观并发；提交者不可自审；无权限返回 403，跨所/不存在返回 404。
- 审计事件只追加，记录 actor 与动作。

### 3.2 合并范围与版本

- 合并主体下每新增一次范围即生成新版本，旧版本置 `superseded`；`content_sha256` 记录范围内容指纹；实体公司必须属于本事务所，子级 `parent_company_id` 必须存在于同一范围，`ownership_bp` 为 1–10000 的整数基点（万分比）。
- 范围/映射/调整/底稿的幂等与版本校验：重复提交同一幂等键返回原结果；内容指纹不同但幂等键相同返回 409。

### 3.3 调整分录（含内部交易抵消）

- 新建调整仅允许 `draft`，校验：期间格式、行数 ≥2、行类别与报表匹配、借贷合计相等且每行至少有借或贷一方为正、金额不超过 1e15 分；`basis_type`/`basis_ref` 必填（`basis_ref` 4–120 字符），`sources` 至少一条且凭证存在、已过账（`vouchers.status='posted'`）、公司属于合并范围。
- `cross_standard` 用于跨准则口径调整，`elimination` 用于内部交易/往来抵消；两者都必须有依据与来源凭证，不存在无依据自动生成。
- 复核：仅 `draft` 可复核，`approve` → `approved`，`reject` → `rejected`；复核后内容不可改；每个期间仅已批准调整进入底稿。
- 调整行以借方/贷方增量作用于合并底稿：资产负债表资产类借增贷减、负债/权益类贷增借减；利润表收入类贷增借减、费用类借增贷减；利润表调整同步影响“未结转利润”与“少数股东权益”的调整后利润。

### 3.4 科目映射（跨准则）

- 映射按目标准则（`small_enterprise|enterprise`）版本化，每份映射含来源准则/报表/行编码 → 目标报表/类别/行编码与方向系数（±1）。
- 当单体账套执行的准则与合并目标准则不同，底稿必须存在覆盖该单体所有报表行的活动映射；缺少映射或映射不完整时拒绝生成（409，提示缺映射/缺行），不静默按同名科目合并。
- 映射后金额按整数分汇总；映射版本内容变更生成新版本（旧版本 `superseded`），已复核底稿保存的是当时映射内容快照（`mapping` 字段含版本、指纹、行数）。

### 3.5 正式报表来源与可追溯性

- 底稿仅采用各单体公司该期间状态为 `reviewed` 或 `published` 的正式报表运行；未复核/未发布/缺少报表时拒绝（409），并给出公司名提示；不读取草稿或试算表。
- 内容中保存每个单体的来源：报表运行 ID、版本、状态、复核人、内容指纹；每个调整的 ID/依据/来源凭证列表；映射版本信息。`source` 部分保留来源报表的 `assets_cents` 等与报表运行信息，支持从合并数追溯到单体报表与来源凭证。

### 3.6 合并计算与少数股东权益

- 资产负债表：`assets = Σ单体资产 ± 调整`；`liabilities`、`equity` 同理；`unclosed_profit` 为各单体未结转利润之和 ± 调整；`total_liabilities_equity = liabilities + equity + unclosed_profit`；生成时做勾稽校验（不通过则拒绝，不生成“看起来平衡”的结果）。
- 利润表：`revenue`、`expense` 取自单体利润表 ± 调整（收入/费用增减按方向）；`profit = revenue - expense`。
- 少数股东权益：对合并范围内每个纳入子公司（`ownership_bp < 10000`）按**调整后净资产**与**调整后利润**分别计算：`minority = floor(adjusted × (10000 - ownership_bp) / 10000)`（向下取整到分），**取整余数归母公司**；母公司自身（`ownership_bp=10000`）不计算少数股东。调整后净资产/利润仅包含明确归属该子公司的调整行（`entity_company_id` 指定）；未指定公司的调整只影响合并合计，不摊入任何子公司的少数股东权益计算。
- 底稿输出包含：`statements`（`balance_sheet`/`profit_statement`）、`entities`（每个单体映射前后与报表来源）、`adjustments`、`mapping`、`minority`（按公司）、`summary`（资产/负债/权益/未结转利润/收入/费用/利润/少数股东合计）、`checks`（勾稽检查）、`trace`。
- 底稿版本：同一期间新生成即 `version+1` 并将旧版本 `superseded`；已复核版本不可改；复核人须为管理者且非创建人；幂等键重复提交返回相同底稿（`replayed=true`）。

### 3.7 期间与隔离

- 期间统一 `YYYY-MM` 校验；范围/调整/底稿均绑定期间或公司。跨事务所（另一 firm）读取集团返回 404、列表为空；读取他人账套的调整/底稿返回 404；无权限写/复核返回 403。
- 整个流程只读：测试断言调用前后 `vouchers`、`report_runs`、`accounting_documents`、`ledger_accounts`、`audit_events` 的计数不变（不产生法定账务写入）。

## 4. API

在 `nexus_backend/app/main.py` 装配 `group_consolidation` 路由（前缀 `/api/group-consolidation`，`GroupConsolidationService`）：

- `GET /overview`：合并主体列表、活动范围要点、映射列表、权限与边界文案。
- `POST /groups`，`GET /groups/{group_id}`
- `POST /groups/{group_id}/scopes`，`GET /groups/{group_id}/scopes`
- `GET/POST /groups/{group_id}/adjustments`，`GET /adjustments/{adjustment_id}`，`POST /adjustments/{adjustment_id}/review`
- `GET/POST /groups/{group_id}/workpapers`，`GET /workpapers/{workpaper_id}`，`POST /workpapers/{workpaper_id}/review`
- `GET /groups/{group_id}/events`
- `POST /mappings`，`GET /mappings`，`GET /mappings/{mapping_id}`

HTTP 测试通过真实 FastAPI 应用 + 测试账号认证覆盖“建集团/范围 → 建映射 → 建调整 → 调整复核 → 生成底稿 → 底稿复核 → 事件查询”链路；非管理者 403、跨所 404。

## 5. 测试与验证结果（真实执行，项目 `.venv`）

- `nexus_backend/tests/test_h4_group_consolidation.py`：**6 passed**（95.79s；收尾复跑 6 passed，86.04s），用例：
  1. `test_group_scope_versioning_validation_and_permissions`：权限（viewer/preparer 不可建集团/范围/映射、不可复核）、版本递增与旧版 `superseded`、公司归属/父级/持股比例校验、幂等重放、非法输入（422）、事件只追加不可删、跨所隔离。
  2. `test_workpaper_consolidates_formal_reports_and_reviews`：三家公司（母公司 100%、子公司 A 80%、子公司 B 60%）合成报表；合并资产 67,800 分、负债 21,800 分、未结转利润 46,000 分、收入 60,000 分、费用 14,000 分、利润 46,000 分；少数股东 A 3,000 分、B 9,200 分；独立复核（创建人不可自审）、复核后不可改、新版本替代旧版、来源可追溯、无正式报表/未复核报表时拒绝。
  3. `test_adjustments_require_approval_evidence_and_separation`：调整必须有校验后的依据与已过账来源凭证；借贷不平/无来源/未批准不可入底稿；管理者独立复核；复核后不可改；草稿与已批准调整对底稿的影响；底稿勾稽。
  4. `test_cross_standard_mapping_required_and_versioned`：缺映射/映射缺行（2202 缺失）拒绝；映射 v2 补齐后跨准则合并 4 家（含企业准则子公司 C）通过；合并资产 84,750 分、负债 26,750 分、未结转利润 58,000 分、收入 75,000 分、费用 17,000 分、利润 58,000 分；少数股东 A 3,000、B 9,200、C 4,800 分；映射版本与指纹、内容快照保存。
  5. `test_permissions_isolation_readonly_and_no_statutory_writes`：viewer/outsider 权限边界、跨所列表为空、读取他人调整/底稿 404、生成底稿/复核前后法定账簿/报表运行/单据/科目/审计表计数不变（只读）。
  6. `test_http_group_consolidation_routes`：真实 HTTP 全链路与错误码。
- 迁移结构/兼容/幂等/完整性/发布迁移历史：`test_migration_structure.py test_migration_compatibility.py test_ag00_migration_idempotency.py test_qs01_migration_integrity.py test_release_migration_history.py` **28 passed**（16.07s，仓库根运行并设置 `PYTHONPATH=nexus_backend`）。
- `scripts/check_migration_idempotency.py`：退出 0（静态扫描；349–360 的 `DO/EXECUTE` 动态 RLS/DDL 需真实 PG 重放）。
- 相关旧回归：`test_p0_report_atomic_review.py test_plt02_report_modes.py test_b04_api.py test_r05_report_export_permissions.py test_p0_03_report_export.py` **25 passed**（183.33s）。
- `ruff check app/group_consolidation tests/test_h4_group_consolidation.py`：All checks passed。
- 未改动前端（本项为后端/迁移能力，未新增页面），前端 typecheck/lint/build 不受影响未重跑。
- 未使用真实集团数据、真实客户数据或生产凭据；未 commit/push/deploy。

## 6. 迁移复核与候选指纹

- 迁移复核：`deploy/release/migration-review.json` 当前 `candidate_migration_sha256=39ebd12af88d9d77303b7ab6f68d8773ca4a8de9e7482498769ea23d29e15dd4`（612 文件 = 347 PostgreSQL + 265 SQLite，含 SQLite 265 / PostgreSQL 359 H4），`status=pending_postgres_apply`；旧 570 文件候选的 PG16/17 证据仅作 stale boundary，不覆盖当前候选；H4 未手改回执。
- 收尾复算（2026-12-16，`scripts/release_candidate.py`）：HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`；source **3022 文件** / `907fb92a1d01a180422da1204ae64406adce7e1872b1fdcdb6e4337f0e3e8db5`；migration **612 文件** / `39ebd12af88d9d77303b7ab6f68d8773ca4a8de9e7482498769ea23d29e15dd4`；`worktree_clean=false`（并行改动与未提交工作区；指纹随并行改动可能变化，以本行记录的快照为准）。
- 剩余阻塞：同候选真实 PG16/17 重放（含 RLS、公司写门、触发器）、远端 CI、发布技术/构建/恢复证据与人工批准；无外部条件时保持 `pending_postgres_apply`，不伪造证据。
