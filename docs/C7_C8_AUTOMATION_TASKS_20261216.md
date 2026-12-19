<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# C7/C8 首批 L2 自动化任务 A/B 验收记录（2026-12-16）

覆盖原始编号 C7、C8。全部为本地工作区实现与验收（未 commit / push / deploy），未使用真实模型、真实银行/发票/客户数据或生产凭据；测试与评测基线均使用合成账套与合成票据/流水数据。

## 1. 目标与边界

- **C7 单据分类与字段补全、收入确认/计提模板匹配**：对单据文本/明确字段做规则分类与字段补全，识别收入确认（`income_confirmation`）与计提摊销（`accrual_amortization`）模板；证据完整且唯一匹配的标准场景生成自动建议，人工确认后复用既有 `DocumentService.create` 生成草稿；缺字段、歧义、低置信、多模板或无模板一律转人工并入异常池。
- **C8 银行流水精确匹配与核销建议、发票转凭证建议**：复用 `treasury/receipt_matcher` 的五字段精确规则（账号、流水号、交易日期、发生金额、对方户名全部精确且唯一）生成匹配建议；模糊、无候选、重复/多候选、拆分/部分金额、字段不完整一律转人工并入异常池；确认只记录“接受建议”，**不写核销、不动银行流水/回单匹配表**。发票转凭证建议复用 `invoices` 的确定性科目映射（销项：应收/收入/销项税；进项：应付/费用/进项税），缺科目/金额异常转人工，确认只经 `InvoiceImportService.accrue` 生成挂账草稿。
- **确定性引擎边界**：模型/规则只做分类、抽取、解释与编排；**金额、税额、余额、科目映射全部由确定性规则/既有引擎计算**。`parse` 金额为整数分，税额与合价一致性由规则校验；歧义/多候选不猜。自动化服务不调用任何真实模型（`evaluation_mode=rule_based_synthetic_baseline`、`model_used=false`）。
- **人工闸门**：L2 建议必须由有权人确认/驳回；L3 白名单默认关闭，开启且命中白名单时仅自动生成**草稿**（不提交、不审批、不生成正式凭证、不过账、不核销）。没有自动审批、自动核销、自动过账路径。
- **幂等/审计/失败语义**：任务运行以 `(book, task_type, idempotency_key)` 幂等重放不重复写入；确认尝试单独记录（`started → succeeded/failed`），失败不自动重发；每个运行、建议、确认与设置变更均写只追加 `automation_events` 审计，不静默写库。
- **权限隔离**：任务运行与确认/驳回要求账套 `edit`；设置读取要求 `read`，L3 设置变更要求 `manage`；列表/详情/评测按账套读取权限与事务所/公司/账套范围隔离。

## 2. 后端实现

新增 `nexus_backend/app/automation/`：

- `rules.py`：确定性规则。单据类型关键词与显式类型；金额/税额/日期/对方户名抽取与歧义检测（多个候选即 `amount_ambiguous` 等）；置信度计算（显式类型 0.9、关键词 0.85、不支持类型 0.2；缺字段/歧义/冲突逐项扣 0.15 且封顶 0.6；无问题加 0.1；`auto_eligible = 无原因 & 受支持类型 & 金额税额完整 & confidence >= 0.8`）；收入确认/计提摊销凭证行构造（`1122` 应收账款 / `6001` 主营业务收入 / `2221` 应交税费—应交增值税（销项税额）；计提按模板 `debit_account_code`/`credit_account_code`）；发票进销项科目映射；计提模板类别识别。
- `models.py`：`DocumentClassificationRequest`（`source_text` 2–4000 字、可选显式类型/日期/对方/金额/税额/模板/幂等键）、`BankMatchRequest`、`InvoiceVoucherRequest`（`batch_id`）、`SettingsUpdate`（`l3_enabled`、`l3_whitelist`、`reason` 2–500、`expected_version`）、`SuggestionConfirm`（`expected_version`、可选备注）、`SuggestionReject`（`expected_version`、原因 2–500）。
- `service.py`：`AutomationService`
  - 设置：默认 `L2`；`l3_enabled=false`；`l3_whitelist` 仅允许 `income_confirmation`/`accrual_amortization`；启用 L3 必须指定至少一个白名单类型；`expected_version` 乐观并发（409）；写审计事件。
  - 任务运行：`run_document_classification`、`run_bank_match`、`run_invoice_voucher`。每次运行落 `automation_runs`（请求指纹、幂等键、状态、摘要），建议落 `automation_suggestions`（任务类型、证据 JSON、载荷 JSON、置信度、规则 ID、状态、异常池项 ID），自动转人工项同步写入异常池（`source_type='automation'`，去重/reopen 语义沿用异常池）并记录 `exception_item_id`；L3 命中白名单时逐个走同一确认路径生成草稿，失败记 `confirm_failed` 与错误，不自动重试。
  - 确认/驳回：`confirm` 先校验权限与建议状态；人工确认建议（或 L3 白名单）才进入写动作；同一幂等确认重复提交返回 `confirmation_replayed=true` 且不重复写；成功结果写 `result`（如生成的草稿单据 ID/批次草稿）；低置信/已转人工建议拒绝确认（409）；失败记录 `confirm_failed`/`last_error` 且不自动重发；驳回写原因并保留历史。
  - 评价基线：`evaluation` 仅从建议/确认事实表统计（不读取埋点、不使用模型）：建议总数、自动建议/转人工数及比率（分母为 0 返回 `null`，界面显示 `—`）、异常池关联数、按任务分组、确认尝试成功/失败/进行中与成功率、当前设置；并随响应返回口径定义 `definitions` 与策略摘要。
- `router.py`：`/api/automation` 路由：`GET /overview`、`GET/PUT /settings`、`POST /tasks/document-classification/runs`、`POST /tasks/bank-match/runs`、`POST /tasks/invoice-voucher/runs`、`GET /runs`、`GET /suggestions`、`GET /suggestions/{id}`、`POST /suggestions/{id}/confirm`、`POST /suggestions/{id}/reject`、`GET /evaluation`。
- `main.py`：装配 `AutomationService` 与路由器（复用 `DocumentService`、`InvoiceImportService`、`ExceptionPoolService`、账套访问控制）。

### 数据模型（前向迁移，未改历史迁移）

- SQLite `nexus_backend/migrations/sqlite/254_automation_tasks.sql`：新增 `automation_settings`、`automation_runs`、`automation_suggestions`、`automation_confirm_attempts`、`automation_events`（只追加/禁删/身份与状态守卫）；重建 `exception_pool_items` 与 `exception_pool_sources` 将 `source_type` CHECK 扩为含 `automation`，复制全部既有行；**同时在 DROP TABLE 前删除并在 RENAME 后按原定义逐字重建 5 个外部触发器**：`exception_pool_events_insert_guard`（250）、`connector_errors_insert_guard` / `connector_errors_identity_guard` / `connector_bank_matches_insert_guard` / `connector_bank_matches_update_guard`（253），避免 SQLite `ALTER TABLE ... RENAME` 校验其他表触发器时失败；已在全新空库 001→最新、从 253 已应用库升级两种路径验证。
- PostgreSQL `nexus_backend/migrations/postgres/348_automation_tasks.sql`：创建 `accounting.automation_settings`、`automation_runs`、`automation_suggestions`、`automation_confirm_attempts`、`automation_events`，CHECK、只追加触发器、强制 RLS 租户策略与最小权限授权；`exception_pool_items`/`exception_pool_sources` 的既有 RLS 策略保持；未修改 247–253 / 341–347 历史迁移与校验和。
- `deploy/release/migration-review.json` 当前为 588 迁移文件候选指纹 `839cc5503d1c09aaf73f098297754f5da0ec14381346946f98252c999e3787a3`（335 PostgreSQL + 253 SQLite），`status=pending_postgres_apply`；旧 570 文件候选 PG16/17 证据仅作 stale boundary，不覆盖 254/348 及 246–253/340–347 新迁移。

## 3. 前端工作台接入

- 新增 `src/automation-types.ts`（类型、标签、查询串、依据文本与比率展示辅助；分母为 0 显示 `—`）。
- 新增 `src/AutomationWorkbench.tsx`：单据工作台内“自动化建议”分区（`DocumentsWorkbench` 按 `section==='automation'` 渲染），包含账套选择、任务运行表单（单据分类/银行流水匹配/发票转凭证）、建议列表（状态徽标、级别、置信度、规则 ID、依据/异常原因、异常池编号、载荷、最近错误、确认/驳回按钮）、L2/L3 设置与评测基线展示、策略与边界提示（明确“不自动审批、不自动核销、不自动过账”与“失败不自动重发”）；无账套时显示明确空态。确认/驳回使用 `expected_version`。
- `src/automation.css`（仅使用既有设计令牌与 `dw-*` 基础类）。
- `src/ledgers-types.ts` 增加 `automation` 分区；`src/pool-types.ts` 的异常池来源增加 `automation`（自动化建议）；`src/DocumentsWorkbench.tsx` 挂载。
- 新增 `src/automation.test.ts`（5 用例）：分区与任务/单据类型契约、查询串、依据/比率展示（null→`—`）、空态与策略提示、账套选定后的运行入口渲染。

## 4. 测试与真实验证结果

统一使用项目 `.venv` Python 与 npm；新增测试 `nexus_backend/tests/test_c7c8_automation.py`（9 用例）覆盖：规则精确分类与字段补全→确认仅草稿；低置信/缺字段→转人工+异常池且不可确认；计提模板唯一匹配/缺模板/多模板；L3 白名单默认关闭、权限与仅草稿；银行精确匹配建议确认不写核销、不动连接器匹配与流水状态；重复/拆分/部分/无候选/缺字段转人工；发票转凭证缺科目映射转人工、确认生成草稿；权限/隔离与评测基线（分母为 0 时 `null`）；HTTP 路由与权限隔离（401/403/隔离 404）。

真实执行结果：

- `pytest nexus_backend/tests/test_c7c8_automation.py -q`：**9 passed**（41.13s）。
- 相关回归 `pytest test_b8_b9_exception_pool_metrics.py test_c1_connectors.py test_c2c4_connectors_business.py test_invoice_imports.py test_p1_02_document_vouchers.py -q`：**46 passed**（124.41s，含 1 条既有 Starlette 弃用告警）。
- 迁移测试 `pytest test_migration_structure.py test_migration_compatibility.py test_migration_idempotency_scanner.py -q`：**26 passed**（12.66s）。
- `python scripts/check_migration_idempotency.py`：退出 0（348/347 等动态 DDL 需真实 PG 重放）。
- `ruff check nexus_backend/app/automation nexus_backend/tests/test_c7c8_automation.py nexus_backend/app/exception_pool/service.py nexus_backend/app/main.py`：All checks passed。
- 前端：`npm run typecheck` 退出 0；`npm run lint` 退出 0；`npx vitest run`：**190 文件 / 1672 passed**（6.14s）；`npm run build` 成功（4.48s，仅既有 chunk 体积提示）。说明：本机默认 TEMP 下两次构建出现 `[vite:esbuild-transpile] remove ...Access is denied`（esbuild 临时文件删除被环境拒绝，与源码无关），将 `TEMP/TMP` 指向工作区目录后构建成功。
- 无自动化工作台的浏览器 e2e：本轮仅做前端单元/SSR 与既有组件回归，未新增真实浏览器 e2e；此项为未覆盖边界，不宣称已做。

## 5. 候选指纹与迁移复核状态

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`（未提交）。
- source：`2870` 文件 / `5dcb06934694c52d7a570b849e779381ace41baddf12f560d6239efcec31b3b3`（含并行成员改动，收尾时以 `scripts/release_candidate.py` 的 `candidate_fingerprint()` 重算）。
- migration：`588` 文件 / `839cc5503d1c09aaf73f098297754f5da0ec14381346946f98252c999e3787a3`（335 PostgreSQL / 253 SQLite）。
- `deploy/release/migration-review.json`：与上述 588 文件指纹一致，`status=pending_postgres_apply`；未用旧候选 PG 证据覆盖新迁移。
- `worktree_clean=false`；未授权 commit / push / deploy；未运行同候选发布门禁与真实 PG16/17 应用。

## 6. 改动文件

新增：`nexus_backend/app/automation/__init__.py`、`models.py`、`rules.py`、`service.py`、`router.py`；`nexus_backend/migrations/sqlite/254_automation_tasks.sql`；`nexus_backend/migrations/postgres/348_automation_tasks.sql`；`nexus_backend/tests/test_c7c8_automation.py`；`src/automation-types.ts`、`src/AutomationWorkbench.tsx`、`src/automation.css`、`src/automation.test.ts`；本文件。
修改：`nexus_backend/app/main.py`（装配自动化服务与路由）；`src/ledgers-types.ts`；`src/pool-types.ts`；`src/DocumentsWorkbench.tsx`；`docs/CURRENT_ACCEPTANCE.md`（登记本行）；`deploy/release/migration-review.json`（按流程同步至 588 文件候选，`pending_postgres_apply`）。

## 7. 剩余阻塞与边界

- 本候选 588 迁移文件的真实 PostgreSQL 16/17 应用与 RLS/触发器/幂等证据缺失，`migration-review.json` 保持 `pending_postgres_apply`；`release_gate.py` 缺同候选 PG/构建/恢复证据与人工批准，按设计阻断。
- 未运行同候选发布门禁、远端 CI、浏览器 e2e 自动化测试。
- C7 仅支持已确认的两种单据类型（收入确认、计提摊销）；其他类型按“不支持类型”转人工，未编造扩展类型。
- C8 银行匹配只给建议、不执行核销；连接器 C3 自动核销流仍未对接（沿用既有边界），发票转凭证只生成挂账草稿，不生成正式凭证、不审核、不过账。
- L3 白名单自动草稿仅限白名单单据类型且只生成草稿；默认关闭；设置变更需 `manage` 权限与理由审计。
