<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# E1/E4 税务工作台与税务政策库确定性问答

## 1. 目标与边界

本工作包覆盖 E1（申报表模板、申报口径版本、申报表草稿与独立确认、申报/缴款回执人工登记与 CSV 导入、税会差异复算）与 E4（版本化税务政策库：税率/税目/依据/生效期/引用查询，以及只取本库且带出处的确定性问答）。

明确边界（界面、接口与本文档一致声明）：

- **不连接电子税局**，不做登录、CTe 报送、自动申报、代缴款；**不生成、不伪造**任何申报回执或缴款回执。回执只能由人工登记或人工导入 CSV，来源标记为 `manual` / `import`。
- 申报表**确认（confirm）仅表示本地复核确认**，不代表已向税务机关报送；申报状态恒为 `not_filed`（未报送）。
- **模型不计算税额、不选税率、不编造政策**：申报表金额仅由已复核税务底稿的确定性汇总按模板行的符号映射汇总；政策问答只从本政策库与已登记的纳税人档案读取事实并给出条目出处，缺期间/纳税人/税种/依据或不唯一时明确拒答，绝不把过期政策当作现行政策回答。
- 模板、申报口径、申报表、回执、差异复算均按版本冻结，新版本不得与旧版本生效月份重叠（版本期间不混用）。
- 复用既有 `app/tax/workpaper.py` 增值税底稿引擎与 `tax_profiles`、`tax_workpapers`（不修改旧引擎、不改变旧接口行为）；政策条目 `tax_policy_entries` 与旧 `tax_policy_items`（OPT07）并存互不覆盖，问答解析复用 `app/tax/rates.py` 的税种词表与期间解析口径。
- 所有读写经账套 `AccessControl.book` 权限（read/edit/review）、firm/company 作用域隔离与统一 `audit_events` 追加审计；不修改发票、报销、凭证、申报、账簿状态（本模块仅写自身 E1/E4 表与审计）。

## 2. 数据模型（SQLite 259 / PostgreSQL 353）

新增前向迁移（未修改任何历史迁移或校验和）：

- `nexus_backend/migrations/sqlite/259_tax_return_policy_workbench.sql`
- `nexus_backend/migrations/postgres/353_tax_return_policy_workbench.sql`

| 表 | 作用 | 关键约束/守卫 |
|---|---|---|
| `tax_return_templates` | 申报表模板（按 `book_id + tax_kind + template_key` 版本化，`version_no` 只增） | `effective_from` 同模板版本不得重叠生效；`status`（active/superseded）守卫；身份/创建人列不可变；防物理删除；指纹 `template_fingerprint` |
| `tax_basis_versions` | 申报口径版本（按 `book_id + tax_kind` 版本化；绑定模板版本与政策条目引用，`applicable_from/applicable_to`） | 生效期间不得重叠；关闭（`effective_to`）后 `status=superseded`；已冻结口径不可改；政策引用 JSON 不可变 |
| `tax_return_runs` | 申报表草稿（按 `book_id + tax_kind + period` 版本化；绑定底稿版本/口径版本/模板版本与行金额快照；`status` draft/confirmed；`confirmed` 字段） | 只追加新版本；草稿生成后底稿/口径/模板/政策引用/行金额任一变化则版本失效，确认前校验当前性；独立确认需非生成人、`review` 权限、`expected_version` 乐观并发、显式 `confirmed=true`；`total_cents` 仅来自底稿确定性汇总 |
| `tax_receipt_import_batches` | 回执 CSV 导入批次（幂等键、请求指纹、行数、文件 SHA-256、错误数） | 幂等重放返回原批次；同键异指纹 409；来源字段限定 manual/import |
| `tax_filing_receipts` | 申报回执/缴款回执（手工登记与导入；`receipt_type` filing/payment；`external_ref` 唯一受限；`occurred_at` 日期；`amount_cents` 逐分） | 只追加，不更新/不删除；绑定申报表 ID 与版本、`source`（manual/import）；同申报表同类型同 `external_ref` 唯一；写入审计 |
| `tax_variance_runs` | 税会差异复算运行（`book_id + period + tax_kind` 版本化；逐项差异明细 JSON + 差异码 + 指纹） | 只追加、不更新/不删除；复算只读底稿/口径/模板/申报表/回执并重算差异；不修改任何上游数据；`expected_version` 乐观并发由业务层校验 |
| `tax_policy_entries` | 税务政策库条目（税率/比率、税种类别 `kind`、`code`、`name`、`rate_bp`、`basis`、`authority`、`source_ref`、适用纳税人类型、`effective_from`/`effective_to`、`status`） | 同 `book_id + kind + code + effective_from` 唯一；生效期间范围校验；`effective_to` 关闭后不得再改；只追加条目 + 状态守卫；物理删除守卫；条目指纹 `entry_fingerprint` |

SQLite 259 仅新增上述 7 张表、索引与守卫触发器（不改既有表）；全新库从全部 258 SQLite 迁移前向应用与 258→259 升级路径均由迁移结构/兼容/完整性/幂等测试覆盖。PostgreSQL 353 在 `accounting.*` schema 下创建同构表，含 CHECK、只追加/身份不可变触发器、`ENABLE`+`FORCE ROW LEVEL SECURITY` 租户策略、最小权限角色授权（`accounting_app` 按表 SELECT/INSERT/UPDATE 或只增表 SELECT/INSERT）、行守卫与公司写入门控。

## 3. E1 业务规则（`nexus_backend/app/tax_workbench/`）

- `models.py`：请求模型（`TemplateCreate`/`TemplateLineInput`、`BasisCreate`/`BasisClose`、`ReturnGenerate`/`ReturnConfirm`、`ReceiptRegister`/`ReceiptImport`、`VarianceRunCreate` 等；税种 `TaxKind = vat | surtax`；行来源 `output_net/output_tax/input_net/input_tax/tax/surtax`；行符号 `±1`）。
- `service.py`：`TaxWorkbenchService`（装配于 `application.state.tax_workbench`；复用 `TaxWorkpaperService` 只读校验底稿）：
  - `catalog(actor, book_id)`：税种/状态/回执类型等目录与边界文案（只读）。
  - `overview(actor, book_id, period)`：总览（生效口径、最新模板、最新申报表、回执统计、最近差异复算、`latest_returns`），金额字符串输出。
  - **模板**：`create_template`（`edit`/管理能力，校验 `effective_from` 不早于账套期间或不与既有版本重叠、行 code 唯一、行数 1-20、总计行须在行中、依据与原因必填；同 `template_key` 新版本自动将旧版本标记 superseded 并保留历史），`list_templates`（可按 `tax_kind`/`status`/`period`/`keyword` 过滤），`get_template`。模板创建后不可修改、不可删除。
  - **申报口径**：`create_basis`（`tax_kind`、`name`、`filing_cycle` monthly/quarterly、`template_id` 必须是该账套同税种且 `active` 的模板、`policy_entry_ids` 必须属于同一公司且对该期间有效、`applicable_from` 不与同税种既有生效口径重叠；自动关闭前一个同税种口径并将其 `applicable_to` 设为前一个月；写口径快照指纹）；`close_basis`（显式关闭、版本校验、原因必填、写审计）；`list_bases`/`get_basis`。
  - **申报表**：`generate_return`（`edit` 权限；期间=账套期间且账套期间打开、未锁定/未关账；必须有当前期间生效的申报口径、绑定模板版本有效、同税种同期间至少有一份**已复核（reviewed）**底稿；按模板行从已复核底稿确定性汇总金额（符号 `+1/-1` 映射），逐分求和，不调用模型；生成 `draft` 新版本并记录底稿/口径/模板/政策引用指纹；`expected_version` 保护不适用于生成新版本但同期间底稿变化会生成新版本；`total` 必须等于模板总计行求和；写审计）；`list_returns`/`get_return`；`confirm_return`（`review` 权限、必须非本次申报表生成人、`expected_version` 匹配当前版本、`confirmed=true` 显式确认、`note` 可选；确认前 `_verify_return` 重新校验底稿/口径/模板/政策引用/行金额当前一致，任一变化 409 要求重新生成；确认仅本地确认，状态 draft→confirmed，`filing_status` 恒 `not_filed`，写审计）。
  - **回执**：`register_receipt`（人工登记：绑定同公司申报表、`receipt_type` filing/payment、`external_ref` 3-100 字、`occurred_at` 日期、`amount` 金额逐分校验、`confirmed=true` 显式确认；来源 `manual`；同申报表同类型同 `external_ref` 唯一冲突 409；写审计；不伪造、不连接税局）；`import_receipts`（CSV 导入：幂等键 `idempotency_key` + 请求指纹，重放返回原批次 `replayed=true`，同键异指纹 409；逐行校验申报表/类型/外部编号/日期/金额/确认列，非法行入错误明细且整批不部分落库；成功行写 `tax_filing_receipts` 且 `source=import`、记录批次 ID；回执批量不可删除）；`list_receipts`/`list_import_batches`。
  - **差异复算**：`recompute_variance`（`edit` 权限；期间/税种校验；只读收集已复核底稿、生效口径与政策引用、模板行、申报表当前版本、申报回执与缴款回执，按确定性规则逐项重算并生成差异码：底稿/申报表缺失、申报表版本过期（底稿/口径/模板变化）、行金额与底稿汇总不等、总额不等、政策引用缺失或已过期、申报回执缺失/金额不符、缴款回执缺失/金额不符、回执外部编号重复等；每个差异含 code、message、return_value/current_value（分）、明细；写 `tax_variance_runs` 新版本与指纹；不改上游任何状态）；`list_variances`/`get_variance`。
- 版本期间不混用：模板 `effective_from` 只能为该模板下一版本晚于上一版本；口径生效区间首尾相接不重叠；申报表按期间版本化且确认前校验当前口径/模板/底稿指纹，任何跨期换版都会使旧申报表确认被 409 拒绝。

## 4. E4 政策库与确定性问答（`nexus_backend/app/tax_policy/`）

- `models.py`：`PolicyEntryCreate`（`book_id`、`kind` ∈ vat_output/surtax/culture_fee/agriculture_deduction/cit_prepayment/stamp_duty、`code`、`name`、`rate_bp` 0–100000、`basis`、`authority`、`source_ref`、`taxpayer_type` all/small_scale/general、`effective_from`、`note`、`reason`）、`PolicyEntryRetire`、`PolicyQaRequest`（`question`、可选 `period`、可选 `taxpayer_type`）；`LIBRARY_BOUNDARY_NOTE`、`QA_BOUNDARY_NOTE`。
- `library.py`：`TaxPolicyLibraryService`（装配于 `application.state.tax_policy`）：
  - `list_entries(actor, book_id, ...)`（按 `kind`/`taxpayer_type`/`period`/`status`/`keyword`/`as_of` 过滤；`status_at(row, period)` 计算某期间状态：有效/已过期/未生效，不把过期政策当现行；响应带条目周期状态与历史）；`get_entry`（含条目历史版本/变更记录与当前状态）；`references`（引用查询：哪些申报口径版本引用了该条目、哪些申报表使用、哪些差异复算记录引用该条目、问答事件计数；跨公司/跨账套不可见）；`create_entry`（需 `edit` 能力；同 `book_id+kind+code+effective_from` 唯一；同 code 新版本自动关闭旧版本 `effective_to` 为前一个月或显式关闭；`rate_bp` 整数万分比，`rate_text` 展示为百分比；写指纹与审计）；`retire_entry`（显式失效：必须给出 `effective_to` 且不早于 `effective_from`，仅一次，已失效不可再改；写审计；不删除条目，保留历史可追溯）。
  - `period`/`previous_month`/`status_at`/`cite`（引用结构：entry_id、kind、kind_label、code、name、rate_bp、rate_text、basis、authority、source_ref、taxpayer_type/label、effective_from/effective_to、status、fingerprint 等）与 `entry_fingerprint`。
- `qa.py`：`TaxPolicyQaService`（`deterministic=True`、`model_used=False`、`calculation_performed=False`；**不调用任何模型**、不计算税额；每次问答写 `audit_events`（action `tax.policy.qa`，含问题摘要 SHA-256、结果码、期间、纳税人类型、引用条目 ID、是否拒答））：
  - 解析顺序：先拒绝计算类请求（`CALCULATION_PATTERN` → 结果码 `policy_not_calculation`，说明只引用政策库不计算税额，指向经确认的税务引擎/已复核底稿）；期间只能来自显式参数或问题文本，**绝不默认取今天**；缺失期间 `policy_missing_period`、多期间 `policy_ambiguous_period`、与显式期间冲突 `policy_conflict_period` 均拒答；纳税人类型来自显式参数/问题文本/当前生效税务档案，冲突或多值拒答（`policy_conflict_taxpayer`/`policy_missing_taxpayer` 等）；税种必须唯一可识别（`policy_missing_kind`/`policy_ambiguous_kind`）；从本账套公司政策库中按 kind + taxpayer_type（all 或匹配）+ 期间有效性筛选，0 条 `policy_missing_basis` 拒答、多条且无法唯一确定 `policy_ambiguous_basis` 拒答、唯一命中但 `rate_bp` 无效或依据缺失 `policy_missing_basis` 拒答；唯一命中返回 `policy_grounded`，回答包含税种、纳税人类型、期间、税率/比率、文号/依据与有效期，并带 `citations`（本库条目出处）与免责声明。无任何来源依据时明确拒答，不猜测。
- `router.py`（`/api/tax-policy`）：
  - `GET /entries?book_id=...`（过滤参数：kind/taxpayer_type/period/status/keyword/as_of）
  - `POST /entries`（201）
  - `GET /entries/{entry_id}?book_id=...`
  - `GET /entries/{entry_id}/references?book_id=...`
  - `POST /entries/{entry_id}/retire`
  - `POST /qa`

## 5. 服务路由（`/api/tax-workbench`，`nexus_backend/app/tax_workbench/router.py`）

- `GET /catalog?book_id=`、`GET /overview?book_id=&period=`
- `GET /templates?book_id=&tax_kind=&status=&period=&keyword=`、`POST /templates`（201）、`GET /templates/{template_id}?book_id=`
- `GET /bases?book_id=&tax_kind=&status=&period=`、`POST /bases`（201）、`GET /bases/{basis_id}?book_id=`、`POST /bases/{basis_id}/close`
- `GET /returns?book_id=&period=&tax_kind=&status=`、`POST /returns`（201）、`GET /returns/{return_id}?book_id=`、`POST /returns/{return_id}/confirm`
- `POST /receipts`（201）、`POST /receipts/import`、`GET /receipts?book_id=&return_id=&period=&tax_kind=`、`GET /receipt-batches?book_id=`
- `POST /variances`（201）、`GET /variances?book_id=&period=&tax_kind=&return_id=`、`GET /variances/{variance_id}?book_id=`

`nexus_backend/app/main.py` 已装配 `TaxWorkbenchService`、`TaxPolicyLibraryService`、`TaxPolicyQaService` 与两个路由，未改动既有 `/api/tax/*` 路由。

## 6. 前端

- `src/tax-workbench-types.ts`：类型/常量/纯函数（税种、状态、回执类型、政策类型标签、`taxQuery`、`newReceiptIdempotencyKey`、`effectiveRangeText`、`policyAsOfText`、`policyEffectiveTone`、`varianceTone`、`qaTone`、`qaResultLabel`、`policyRefsToIds`、`parseTemplateLines`、`linesJsonText`、`receiptCsvSample`、八分区配置 `taxWorkbenchTabs`、边界声明文案等）。
- `src/TaxWorkbench.tsx` + `src/tax-workbench.css`：税务工作台与政策库，含 8 个分区：**总览**（只读汇总、最新申报表、边界声明）、**模板**（版本列表/新建模板行编辑/查看）、**申报口径**（生效区间/绑定模板与政策引用/关闭）、**申报表**（由已复核底稿生成草稿、独立确认需复核权限+显式确认+版本、申报状态恒为未报送）、**回执登记**（人工登记/CSV 导入/批次/回执列表，明确手工/导入来源）、**差异复算**（逐项差异明细、差异码、当前/申报值）、**政策库**（版本、生效期、依据、文号、引用查询、作废/失效、周期状态）、**政策问答**（问题/期间/纳税人类型、答案+出处引用、明确拒答提示、边界声明、不出现模型计算税额入口）。
- `src/ledgers-types.ts`：账套工作台分区新增 `tax`（"税务工作台与政策库"）；`src/DocumentsWorkbench.tsx` 接入 `<TaxWorkbench>`（账套选择共享，保留旧分区与旧路由）。
- 界面提示与禁用逻辑：无复核权限/为生成人时禁用确认；缺月度底稿提示先复核底稿；所有字典/模板/政策版本只追加，不提供删除入口；明确声明不连接电子税局、不代申报、不代缴款、不伪造回执、模型不计算税额。
- 测试：`src/e1e4-tax-workbench.test.ts`（7 用例：常量/边界文案/纯函数/模板行解析与回执示例/分区挂载/静态渲染无 undefined/八分区配置）。

## 7. 权限、隔离与审计

- 账套访问统一走 `AccessControl.book`：模板/口径/申报表/回执登记与导入/差异复算写操作需编辑能力（`edit`）或账套管理者；申报表确认需 `review` 且非生成人；回执登记需编辑能力与显式确认；政策条目创建/失效需 `edit`；政策问答与查询需 `read`；跨事务所/跨公司/无账套授权 404/403，服务端为最终边界。
- 所有写操作写统一 `audit_events`（action 包括 `tax.template.create`、`tax.basis.create`/`close`、`tax.return.generate`/`confirm`、`tax.receipt.register`/`import`、`tax.variance.recompute`、`tax.policy.create`/`retire`、`tax.policy.qa`），带对象 ID、账套、操作者、摘要指纹与原因。
- 旧引擎回归：`TaxWorkpaperService` 与旧 `/api/tax/*` 路由未修改；`test_tax_workpaper.py`、`test_tax_api.py`、`test_n04_tax_contract.py`、`test_opt07_tax_policy_items.py`、`test_p0_02b_invoice_tax.py` 等旧测试通过。

## 8. 验证记录（项目 `.venv`，实际结果）

- E1/E4 专项：`pytest nexus_backend/tests/test_e1e4_tax_workbench.py` → **5 passed**（模板/口径期间不混用、申报表确认/回执导入/差异复算、权限隔离与审计、政策库版本/引用/确定性问答、HTTP 路由）。
- 迁移与发布契约：`pytest test_e1e4_tax_workbench.py test_migration_structure.py test_migration_compatibility.py test_qs01_migration_integrity.py test_release_migration_history.py test_ag00_migration_idempotency.py test_migration_idempotency_ledger.py test_migration_idempotency_scanner.py` → **61 passed**（40.73s；含全新 SQLite 库应用全部 258 个迁移、259 升级路径与 PG 结构/RLS/守卫静态校验）。
- 旧回归：`pytest test_n04_tax_contract.py test_opt07_tax_policy_items.py test_tax_workpaper.py test_tax_api.py test_p0_02b_invoice_tax.py test_next05_filing_evidence.py test_dcp08_filings.py test_dcp08_readiness.py test_n02_voucher_snapshot.py test_n02_input_boundaries.py test_n02_source_contract.py` → **110 passed**（293.15s；11 个文件，项目 `.venv`）。
- `scripts/check_migration_idempotency.py` → 退出 0（仅既有 PostgreSQL dynamic DDL 诊断提示，含 353）。
- `ruff check nexus_backend/app/tax_policy nexus_backend/app/tax_workbench nexus_backend/app/main.py nexus_backend/tests/test_e1e4_tax_workbench.py` → All checks passed。
- 前端：`npm run typecheck` 退出 0；`npm run lint`（eslint src）退出 0；`npx vitest run` → **194 文件 / 1699 passed**（含 `src/e1e4-tax-workbench.test.ts` 7 passed）；`npm run build` → 成功（4.62s，TEMP 指向仓库内临时目录以避开本机 esbuild 临时文件删除拒绝）。
- 未使用真实客户税务数据/资料/凭据；未连接电子税局或任何外部政策源；未提交/推送/部署。

## 9. 迁移复核与候选指纹

- `deploy/release/migration-review.json`：`status` 保持 **`pending_postgres_apply`**（未在真实 PostgreSQL 16/17 实例上应用当前候选；旧 570 文件候选 PG 证据仅 stale boundary，不覆盖 SQLite 246–259 / PostgreSQL 340–353 新迁移；未伪造、未手改状态为 verified）。
- 当前候选迁移指纹（收尾重算）：**598 文件**（340 PostgreSQL + 258 SQLite），`migration_sha256 = 73beafdf22b1f69858fd776112981d2e7b9e6a7e0fa3f6624ef39e08c569b5f5`，已同步 `candidate_migration_sha256` 与说明；HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`；source 2932 文件 / `5ed5d078087058fd624543df65a6156b9157e518c9f1650c727698d1baffe7b6`（`worktree_clean=false`，受并行改动影响，仅为本轮收尾快照）。
- `scripts/check_release_candidate.py --mode technical` 需要显式 `--pg16/--pg17` 证据，当前缺少同候选 PG16/17 实跑证据，按设计阻断（未用旧证据覆盖）。

## 10. 剩余阻塞与边界

- 当前 598 文件候选需真实 PostgreSQL 16/17 空库前向迁移 + 升级 + 强制 RLS/触发器/权限实跑证据；远端 CI、恢复/构建证据、release plan 与人工批准均缺失；未授权 commit/push/deploy。
- 未新增浏览器 e2e（后端 HTTP 集成测试与前端单测/静态渲染覆盖；真实浏览器交互未验证）。
- E1 范围仅增值税（vat）与附加税（surtax）模板与申报底稿汇总；企业所得税、印花税等税种申报表模板与旧 `/api/tax/*` 申报（`tax_filings`）流程保持原状，未在本工作包扩展。
- 政策库仅保存经人工确认并录入的政策条目（不引入外部/未授权政策源，不自动抓取）；问答只引用本库，过期/不适用条目明确拒答；不计算税额、不代申报。
