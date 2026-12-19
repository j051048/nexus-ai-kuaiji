<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# B11 九种单据名单口径、已确认单据类型契约与未实现候选盘点（2026-12-16）

覆盖工作包：`B11`。范围：规划/验收文档、Demo 业务菜单与现有引擎盘点。本轮**只新增文档与文档契约一致性测试**；不新增实现入口、不删除旧路由、不改无关代码、不改迁移与 `deploy/release/migration-review.json`；不编造未确认单据类型或会计规则；未使用真实客户数据、真实 OA/银行数据或生产凭据；未 commit/push/deploy。

## 1. 结论摘要

1. **“九种单据”的权威名单没有出现在仓库或团队任务资料中。** 团队任务 t11 的描述只写“九种单据中未实现的 6 种名单”，没有列出名称；captain 在 2026-12-16 的答复中也确认无法提供名单。仓库内唯一提到“九种单据”的规划/验收文字是 `docs/P1_01_DOCUMENT_CHAIN_20261215.md:5` 与 `:91`，它们只说明当时“仅登记三种（收入确认、收款核销、计提摊销）”，并未给出九种名称。结论：**九种单据权威名单待产品/技术确认**。
2. **已确认基线：当前代码已登记并实现 5 种单据类型**（`nexus_backend/app/documents/models.py:11-17`、`:39-45`）：`income_confirmation` 收入确认单、`receipt_settlement` 收款核销单、`accrual_amortization` 计提摊销单、`arrears_settlement` 欠费结算单、`payment_ledger` 付款台账。这 5 种共享统一单据头/行、状态机、编号、凭证与红冲、证据附件、岗位权限和账套隔离；逐类型契约见第 4 节。
3. **口径差异（不把“6”当作已确认事实）：**
   - 若原始“九种”= 当前已登记的 5 种，则未实现 4 种，但名称无权威依据；
   - 若原始“九种”仅含 P1_01 阶段登记的 3 种（收入确认、收款核销、计提摊销），则未实现 6 种，与 t11 描述的“6 种”字面一致；差额在于**欠费结算单、付款台账是否属于原始九种**，待产品/技术确认；
   - 在 P1_01 之后 B1–B3 已补上欠费结算单与付款台账，所以即使按“3 种基线”口径，当前也只剩 4 种未实现且仍无名单。两种口径都**不能**推出已被确认的未实现类型清单。
4. **未实现候选仅来自现有文档/引擎已经出现过的名称**（员工报销/费用报销、采购/费用支出、日常收支事项、付款申请、出入库单等），见第 5 节；它们是否属于“九种单据”、字段、状态迁移、凭证规则、权限、依赖、优先级与验收样例一律 **待产品/技术确认**，不构成开发承诺。
5. **Demo 业务菜单 11 项**中，6 项对应单据/台账入口（收入确认单、收款核销单、欠费结算单、付款台账、计提摊销台账、计提摊销字典），5 项是凭证/归档/报表入口而非单据类型；盘点见第 6 节（延续 B10 结论）。

## 2. 检索范围与证据

检索时间：2026-12-16（CST）。检索范围：`docs/`、`nexus_backend/app/`、`src/`、`scripts/`、`README.md`（排除 `node_modules`、`dist`、`tmp_test`、`.venv`、`.codex` 等生成/依赖目录）与团队任务表 `.agent-teams/nexus-shared-finance-program/team.json`（只读）。

| 检索词/对象 | 命中与结论 |
|---|---|
| `九种` / `九类` / `9 种` / `9种`（上述范围） | 仅命中 `docs/P1_01_DOCUMENT_CHAIN_20261215.md:5`（“为后续九种单据…提供底座”）、`:91`（“九种单据类型目前仅登记三种…其余留待后续包”）；另 `docs/rework/UPGRADE_85_STATUS.md:1214` 的“action ∈ 9 种”是工作流步骤动作枚举，与单据类型无关。**没有九种名称枚举**。 |
| `单据类型` / `document_type` / `DOCUMENT_TYPES`（规划文档） | `docs/P0_SHELL_WORKBENCH_20261215.md:37` 写“仅完成入口索引与三种单据类型的可用闭环”；`docs/DEMO_ALIGNMENT_ROADMAP_20261215.md:92` 写“五类业务单据：收入确认单、收款核销单、欠费结算单、付款台账、计提摊销台账（含字典模板与字典映射）”；`docs/P1_01_DOCUMENT_CHAIN_20261215.md:93` 写“下一步：P2 业务单据；随后按计划补欠费结算、付款台账、摊销字典等余下单据类型”。均未给出九种名单。 |
| 规划文档全文（`DEVELOPMENT_PLAN_20261215.md`、`DEMO_ALIGNMENT_ROADMAP_20261215.md`、`BUSINESS_ENTRY_ARCHITECTURE.md`、`P1_01`、`P0_SHELL_WORKBENCH_20261215.md`） | 无“九种单据”清单；`BUSINESS_ENTRY_ARCHITECTURE.md:27` 只列员工业务录入“首批最多三个模板：员工报销、采购 / 费用支出、日常收支事项”，并明确销售订单、工资、库存、固定资产、工程项目以后逐模块接入；`DEMO_ALIGNMENT_ROADMAP_20261215.md:92` 给出的是“五类业务单据”，不是九种。 |
| `nexus_backend/app/documents/models.py:11-17,39-45` | `DOCUMENT_TYPES` 只登记 5 种（收入确认单、收款核销单、计提摊销单、欠费结算单、付款台账）；`DocumentType` Literal 也只有这 5 个值。 |
| `src/documents-types.ts` | `documentTypes`（新建单据可选）只有 3 种：`income_confirmation`、`receipt_settlement`、`accrual_amortization`（`:3-22`）；`documentTypeLabel` 支持 5 种（`:65-74`）；`demoBusinessMenus` 有 11 项（`:978-1072`，B10 已盘点）。 |
| 团队任务表 `team.json` t11 描述及 captain 答复 | t11 只写“九种单据中未实现的 6 种名单”，无名称；captain 答复（2026-12-16）：“我手上的原始任务与计划中没有‘九种单据’的完整名单，无法提供额外名称。原始需求只写‘九种单据中未实现的 6 种’……不要强行凑名单。” |

**证据结论：** 无法从仓库、团队任务表或接手资料中获得“九种单据”的权威名单；本文件只登记可证实的事实，不补写、不猜测九种名称。

## 3. 统一单据契约（5 种共用，均有代码/文档依据）

### 3.1 单据头与行（`nexus_backend/app/documents/models.py:103-133`）

- 头字段：`document_type`（5 种枚举）、`document_date`（`YYYY-MM-DD`，期间取 `date[:7]`）、`summary`（1–200 字）、`counterparty`（≤120 字，默认空）、`currency`（固定 `CNY`）、`lines`（1–200 行）。
- 行字段：`summary`（1–200 字）、`account_code`（≤40 字，默认空；生成凭证时必填）、`direction`（`debit` 借 / `credit` 贷，默认借）、`amount`（金额文本，按分存储，必须大于零）、`payload`（行附加维度 JSON，≤4096 字符，规范化键排序）。
- 单号：`记-YYYYMM-序号`，按事务所 + 企业 + 期间共享递增（`docs/P1_01_DOCUMENT_CHAIN_20261215.md:33`）。
- 并发：修改/提交/复核等动作带 `expected_version` 乐观锁，版本冲突返回 409（`docs/P1_01_DOCUMENT_CHAIN_20261215.md:27`）。

### 3.2 状态机与约束（`docs/P1_01_DOCUMENT_CHAIN_20261215.md:23-36`；`nexus_backend/app/documents/service.py:1145-1250,1626-1680`）

状态：`draft` 草稿、`submitted` 待复核、`approved` 已批准、`rejected` 已驳回、`cancelled` 已作废、`reversed` 已红冲（P1_02 由凭证红冲后启用；`service.py:644-682` 在红冲凭证记账完成时把 `approved` 单据置为 `reversed`）。

| 操作 | 允许来源 | 说明 |
|---|---|---|
| 修改头/行 | 仅 `draft` | 整体替换行；非草稿头字段不可变；跨月改期被禁止 |
| 提交 | `draft`、`rejected` | 进入待复核，记录提交人 |
| 通过 / 驳回 | `submitted` | 复核人不得是创建人；要求会计期间开放；驳回需意见 ≥2 字 |
| 作废 | `draft`、`submitted`、`rejected` | 已通过单据不走作废，留给红冲；需原因 ≥2 字 |
| 重提 | `rejected` | 生成新版本与事件 |
| 红冲 | `approved`（经红冲凭证复核入账） | 原凭证保留，单据置 `reversed` |

所有动作写入只追加的 `accounting_document_events`；期间关闭后不能提交/通过/驳回，可以作废草稿或已提交单据。例外登记（B4）与附件证据（P1_03/B6）均挂在同一单据上，不绕过状态机。

### 3.3 凭证生成与红冲规则（`nexus_backend/app/documents/service.py:442-567,569-682`；`docs/P1_02_DOCUMENT_VOUCHERS_20261215.md`）

5 种单据生成凭证使用**同一套规则**（没有按单据类型写死科目/税率/金额）：

- 仅对 `approved` 单据申请生成凭证；申请需要 `voucher_prepare`，复核并入账需要 `voucher_review`，且属于人工复核队列，制单人与复核人必须不同（`manual_review` 独立复核；`service.py:569-603`、P1_02/P1_03）。
- 把单据行按 `科目 + 科目版本 + 辅助核算 JSON` 合并：同一科目及辅助维度不能同时出现借贷方向（422）；每行 `account_code` 必须对应长期账套中 `active` 且为末级的唯一科目（缺科目/多科目分别 422/409）；至少 2 条分录、借方合计 > 0 且借贷相等，否则 422（`service.py:442-520`）。
- 生成的凭证：`voucher_type='记'`，`voucher_date=document_date`，`description=f"{类型} {单号} {摘要}"[:500]`，幂等键 `doc-generation-{doc_id}-{attempt}`，来源引用为单据号（`service.py:521-533`）；经人工复核批准并记账后才成为正式凭证，不自动审批、不自动过账。
- 红冲：对原凭证的每条分录反向（借↔贷、金额不变），带 `relation_kind='reversal'`、`original_voucher_id`，`description=f"红冲{原凭证类型}字{原号}号 {原摘要}"[:500]`，幂等键 `doc-reversal-{doc_id}-{attempt}`（`service.py:536-567`）；红冲复核入账后单据转 `reversed`，原凭证保留。
- 撤回、批量申请与对账见 B5；凭证关联有数据库触发器/守卫保护（P1_02）。

### 3.4 权限（`nexus_backend/app/accounting/access.py:317-329`；`nexus_backend/app/documents/roles.py`；`docs/P1_03_ATTACHMENT_EVIDENCE_ROLES_20261215.md`）

- 建单/改单/提交/作废：账套 `edit` 权限；通过/驳回：账套 `review` 权限且复核人 ≠ 创建人（越权 403、跨企业/无账套权 404，见 P1_01）。
- 生成凭证/申请红冲：`voucher_prepare = auto_manage or (edit and voucher_maker 岗位)`；复核并入账/复核红冲：`voucher_review = auto_manage or (review and voucher_reviewer 岗位)`。岗位为单据凭证制单岗（`voucher_maker`）/单据凭证复核岗（`voucher_reviewer`），由事务所企业管理者/企业管理员在授予/撤销时留痕并写审计；授权要求被授权人已具备账套基础权限（编辑/复核），重复授予以幂等回放处理（`roles.py`、P1_03 测试）。
- 职责分离：授予岗位不强制互斥（同一人可被授两岗），但单张凭证的申请人与复核人必须在动作层不同（P1_02/P1_03/B7）；付款指令的制单/审批由 `treasury.payments.check_separation` 另行校验（B2）。

### 3.5 依赖与共用能力

- 长期账套科目（启用、末级、唯一）、开放会计期间（`accounting` 账套/期间服务）。
- 人工复核策略与队列（`ManualReviewService`）、凭证编号与记账（`PostingService`）、凭证查询/红冲链接（`accounting_document_vouchers`）。
- 证据附件（草稿阶段上传/下载/封存；B6 起支持批量与可审计撤回）、异常登记（B4）、凭证岗位（P1_03）、操作事件只追加审计。
- 数据库层：`accounting_documents`、`accounting_document_lines`、`accounting_document_events`、`document_number_sequences`、`accounting_document_vouchers`（P1 迁移 336/242 起，B4/B5/B6 前向扩展；具体迁移号与 RLS/触发器见各自验收文档）。

## 4. 已确认的 5 种单据逐类型契约

> 以下 5 种均为代码已登记并实现（`DOCUMENT_TYPES` 与 `DocumentType`），不是规划承诺。除特别说明外，状态迁移、权限、凭证规则与依赖均适用第 3 节统一契约。

### 4.1 `income_confirmation` 收入确认单

| 项目 | 已确认内容与证据 |
|---|---|
| 名称/类型 | 收入确认单 / `income_confirmation`（`models.py:12,40`；`src/documents-types.ts:4-9,67`） |
| 来源 | 工作台手工制单（`/api/books/{book_id}/documents` 创建）；`DocumentService._source_view` 对非台账生成单据返回 `kind=manual`“工作台手工制单”（`service.py:767-783`）。未发现独立的业务源引擎在代码中创建该类型（`rg income_confirmation nexus_backend/app` 仅命中 models 枚举）。 |
| 行字段 | 通用行字段（summary/account_code/direction/amount/payload），由制单人选择科目与方向；例如 A2 e2e 使用借 `1122`、贷 `6001`，金额 100.00（`e2e/a2-formal-voucher-flow.spec.ts`；A2 文档） |
| 状态迁移 | 通用状态机（第 3.2 节） |
| 凭证规则 | 通用规则（第 3.3 节）：按单据行借贷生成 `记` 字凭证；A2 真实浏览器流程生成凭证 `记字1号`，红冲生成 `记字2号`（A2 文档、e2e 截图） |
| 权限 | 通用权限（第 3.4 节）：建单 edit；复核 review；生成/红冲申请 voucher_prepare；复核入账 voucher_review |
| 依赖 | 长期账套科目（1122/6001 等末级启用科目）、开放期间、人工复核策略与凭证记账 |
| 验收样例 | `e2e/a2-formal-voucher-flow.spec.ts`（真实浏览器全链路：草稿+附件→提交→独立复核批准→岗位授权→申请生成凭证→复核入账→申请红冲→复核红冲→已红冲）；`e2e/p1-documents-workbench.spec.ts`（草稿编辑/提交/复核/驳回/作废/附件/岗位）；`nexus_backend/tests/test_p1_01_document_chain.py::test_create_assigns_unified_number_and_preserves_lines`、`::test_state_machine_approve_and_reject_paths`；`nexus_backend/tests/test_p1_02_document_vouchers.py::test_balanced_document_totals_debit_and_generates_posted_voucher`、`::test_reversal_posts_red_voucher_and_marks_document_reversed` |

### 4.2 `receipt_settlement` 收款核销单

| 项目 | 已确认内容与证据 |
|---|---|
| 名称/类型 | 收款核销单 / `receipt_settlement`（`models.py:13,41`；`src/documents-types.ts:10-15,68`） |
| 来源 | 工作台手工制单（`POST /api/books/{book_id}/documents`；`_source_view` 返回 manual）；文件盘点未发现独立银行流水/收款核销引擎在代码中自动创建该类型（`rg receipt_settlement nexus_backend/app` 仅命中 models 枚举；`test_p1_01_document_chain.py:606-640` HTTP 测试以该类型手工建单）。银行到账自动匹配/核销引擎属规划内容，当前未登记为本类型已实现来源。 |
| 行字段 | 通用行字段，由制单人选择科目与方向（例如借银行、贷应收等按实际业务填写，代码不写死科目） |
| 状态迁移 | 通用状态机 |
| 凭证规则 | 通用规则：按单据行生成 `记` 字凭证，可独立复核后红冲 |
| 权限 | 通用权限（edit/review + voucher_make/review 岗位） |
| 依赖 | 长期账套科目、开放期间、人工复核与凭证记账；外部银行流水导入/匹配目前不在此类型已确认范围内 |
| 验收样例 | `nexus_backend/tests/test_p1_01_document_chain.py::test_http_document_routes_and_self_review`（`:606-640` 用 `receipt_settlement` 建单与过滤）；`e2e/p1-documents-workbench.spec.ts`（通用单据工作台流程）；`docs/P1_01_DOCUMENT_CHAIN_20261215.md` 统一单据链验收 |

### 4.3 `accrual_amortization` 计提摊销单

| 项目 | 已确认内容与证据 |
|---|---|
| 名称/类型 | 计提摊销单 / `accrual_amortization`（`models.py:14,42`；`src/documents-types.ts:16-21,69`；B1–B3 文档 `docs/B1_B2_B3_ARREARS_PAYMENT_ACCRUAL_LEDGERS_20261216.md:23-28`） |
| 来源 | ① 工作台手工制单（可选类型之一）；② B3 计提摊销台账 `AccrualLedgerService.create_document_from_plan`（`nexus_backend/app/documents/accrual_ledger.py:1360-1462`）：从 `accrual_plans` 计划生成，计划来自启用的计提摊销字典（`generate_plan`）或从租赁合同计划（`lease_contracts`）/固定资产/无形资产计提行（`periodic_assets`/`periodic_runs`）导入（`import_source_plan`） |
| 行字段 | 通用行字段；台账生成时固定两行：借 `debit_account_code`、贷 `credit_account_code`，金额=计划金额（分），同摘要；行 `payload` 记录 `source=accrual_plan`、`plan_id`、`dictionary_id/code/name/version`、`version_method`、`mapping_template_code/version`、`period`、`source_kind`、`source_ref`、`auxiliary`（`accrual_ledger.py:1421-1461`）。映射模板启用时模板借贷科目覆盖字典基础映射、模板辅助核算覆盖同名字典辅助（`{**dictionary_aux, **template_aux}`）（`:1383-1416`）；单据日期须落在计划期间内（`:1380-1382`） |
| 状态迁移 | 通用状态机；计划仅 `planned` 状态可生成单据，已生成不可重复（`:1372-1373`） |
| 凭证规则 | 通用规则：按两行分录生成 `记` 字凭证；科目来自字典/模板版本，不自动计算税额或行业规则（B1–B3 文档） |
| 权限 | 通用权限；台账生成单据要求账套 `edit`（`accrual_ledger.py:1363`），后续提交/复核/凭证/红冲同上 |
| 依赖 | 计提摊销字典与版本、映射模板与版本、计划（`accrual_plans`）、长期账套科目、开放期间、人工复核/凭证 |
| 验收样例 | `nexus_backend/tests/test_b1_b2_b3_ledgers.py::test_b3_schedule_and_basis_validation`、`::test_b3_dictionary_activation_versions_and_plan_generation`、`::test_b3_mapping_templates_plan_documents_versions_and_vouchers`、`::test_b3_lease_and_asset_source_plan_import`、`::test_http_b3_accrual_ledger_endpoints`；`docs/B1_B2_B3_ARREARS_PAYMENT_ACCRUAL_LEDGERS_20261216.md:53-68` 记录 14 passed |

### 4.4 `arrears_settlement` 欠费结算单

| 项目 | 已确认内容与证据 |
|---|---|
| 名称/类型 | 欠费结算单 / `arrears_settlement`（`models.py:15,43`；B1–B3 文档；`src/documents-types.ts:996-1002` Demo 菜单） |
| 来源 | `ArrearsService.create`（`nexus_backend/app/documents/arrears.py:320-413`）：从 `SubledgerService.aging()` 的账龄区间选中项和/或 `TaxFeeService.list_receivables()` 的费用应收（需已复核）生成，写入 `arrears_settlement_profiles`（`:430-449`）。输入为 `ArrearsCreateRequest`（客户、截止日、`subledger_item_ids`、`fee_receivable_ids`、借贷科目 `debit_account_code`/`credit_account_code` 等，B1–B3 文档 :11-14） |
| 行字段 | 通用行字段；台账生成时按非零账龄区间各一行借方（`bucket` current/1_30/31_60/61_90/over_90，`payload.source=subledger_aging`），有费用应收时追加一行借方（`fee_receivable_ids`，`source=fee_receivables`），再加一行贷方合计（`source=arrears_settlement`）；借方科目= `debit_account_code`，贷方科目= `credit_account_code`（`arrears.py:367-402`）。档案表另存账龄快照与催收记录（催收方式电话/函件/上门/短信/法务/其他，可记承诺日期与金额，仅草稿可追加；B1–B3 文档 :12） |
| 状态迁移 | 通用状态机；修改与追加催收仅 `draft`（`arrears.py:541,563,621`；B1–B3 文档）；提交/复核/驳回/作废复用 documents 统一入口 |
| 凭证规则 | 通用规则：按单据行生成 `记` 字凭证并经独立复核；`service.py:816-830` 的 `_source_view` 返回 `kind=arrears_profile`、台账 section `arrears` |
| 权限 | 通用权限；建单/改单/催收按账套 `edit`，复核按 `review`，凭证按 `voucher_prepare/voucher_review`；服务层校验账套访问（`arrears.py` 使用 `self.documents.access.book(..., "edit")`） |
| 依赖 | 子账账龄（`SubledgerService`）、费用应收（`TaxFeeService`）、长期账套科目、开放期间、统一单据/凭证/人工复核；自有表 `arrears_settlement_profiles`（SQLite 246 / PostgreSQL 340，B1–B3 文档 :32-35） |
| 验收样例 | `nexus_backend/tests/test_b1_b2_b3_ledgers.py::test_b1_aging_buckets_customer_filters_and_sources`、`::test_b1_create_update_and_collection_records`、`::test_b1_document_chain_voucher_reversal_and_list_filters`、`::test_b1_validation_and_permission_guards`、`::test_http_b1_arrears_endpoints` |

### 4.5 `payment_ledger` 付款台账

| 项目 | 已确认内容与证据 |
|---|---|
| 名称/类型 | 付款台账 / `payment_ledger`（`models.py:16,44`；B1–B3 文档 :16-21；`src/documents-types.ts:1003-1010` Demo 菜单） |
| 来源 | `PaymentLedgerService` 台账条目：`POST /api/books/{book_id}/payment-ledger/import` 导入行，来源类型 `oa_paid_list`（OA 已付款清单）、`payment_request`（付款申请）、`manual`（其他）；关联 `OASnapshotService` 快照并保存 `source_url`（B1–B3 文档 :18；`payment_ledger.py:123-141,315-330`）；`create_document`（`payment_ledger.py:772-833`）从台账条目生成 `payment_ledger` 单据 |
| 行字段 | 台账条目字段：供应商/编码、收款账号、金额（分）、付款日期、发票状态 `none/pending/received/verified/exception` 与发票号/金额、预算编码/金额、核算科目 `account_code`、对方科目 `counter_account_code`、辅助核算 JSON、来源类型/单号/行号/快照、`source_url`、`status`（`imported` 已导入、`exception` 异常待处理、`document_created` 已生成单据、`closed` 已关闭）、`exception_reason`（`payment_ledger.py:20,35-39,431-485`；B1–B3 文档 :19）。生成单据时固定两行：借 `account_code`、贷 `counter_account_code`，金额相等，行 `payload` 记录 `source=payment_ledger`、`entry_id`、`supplier_name`、`invoice_no`、`auxiliary`（`payment_ledger.py:795-822`） |
| 状态迁移 | 台账条目：导入后 `imported` 或 `exception`（导入校验不通过则异常并记录原因）；补全异常后可转 normal/正常（保留审计）；生成单据后 `document_created`（回写 `document_id`）；没有单据的记录可关闭为 `closed`（已关闭不能生成单据）——见 `payment_ledger.py:376-377,678,842-846` 与 B1–B3 文档 :19-20。单据本身走通用状态机 |
| 凭证规则 | 通用规则。`create_document` 要求映射完整（双科目非空）、非重复/非疑似重复、未关闭、未生成过单据，且 `expected_version` 一致（`payment_ledger.py:776-785`）；随后按两行生成凭证；`create_payment_order` 要求单据已独立复核批准再交 `treasury.PaymentService`，需 `pay` 权限并由 `check_separation` 校验制单/审批不同人（B1–B3 文档 :20） |
| 权限 | 台账导入/改/生成单据需账套 `edit`（`payment_ledger.py:774`）；提交/复核/凭证/红冲同通用权限；付款指令另需 `pay` 与职责分离（B2 文档/测试） |
| 依赖 | OA 快照（`OASnapshotService`）、付款台账条目表 `payment_ledger_entries`、长期账套科目、应付/付款指令（`treasury.PaymentService`）、统一单据/凭证/人工复核；迁移 SQLite 246 / PostgreSQL 340（B1–B3 文档 :34-35） |
| 验收样例 | `nexus_backend/tests/test_b1_b2_b3_ledgers.py::test_b2_import_duplicates_exceptions_and_check`、`::test_b2_update_mapping_invoice_and_list_filters`、`::test_b2_oa_snapshot_document_approval_and_payment_order`、`::test_http_b2_payment_ledger_endpoints`；`e2e/b4-documents-workbench.spec.ts` 覆盖工作台含付款台账入口的回归（B4 文档） |

## 5. 未实现候选类型（全部待产品/技术确认，不编造）

以下名称仅因为**现有文档/规划文字中出现过**而登记为候选。它们是否属于“九种单据”、是否是会计单据（而非员工业务模板/子模块/台账）、以及字段、状态迁移、凭证规则、权限、依赖、优先级、验收样例，**均无权威依据，一律待产品/技术确认**；本表单不构成开发承诺或会计规则。

| 候选名称 | 现有出处（原文位置） | 现有性质 | 确认状态 |
|---|---|---|---|
| 员工报销 / 费用报销 | `docs/BUSINESS_ENTRY_ARCHITECTURE.md:27`（首批最多三个模板：员工报销、采购/费用支出、日常收支事项）；`docs/STAGE3_PILOT.md:19`；`docs/rework/ROUND_11_READINESS_REPORT.md:47`（报销单与工作流同事务绑定） | 员工业务录入三模板之一（`business_events` 业务事项，走员工提交/部门审批/财务核验/会计复核），**不是** `documents` 已登记类型；是否映射为会计单据类型待确认 | 待产品/技术确认（字段/状态迁移/凭证规则/权限/依赖/优先级/验收样例均待确认） |
| 采购 / 费用支出 | `docs/BUSINESS_ENTRY_ARCHITECTURE.md:27`；`docs/STAGE3_PILOT.md:19`（采购/费用，一般费用支出与待付款申请） | 员工业务录入模板之一；与付款台账导入来源 `payment_request` 是否存在映射关系未在代码中定义，待确认 | 待产品/技术确认 |
| 日常收支事项 | `docs/BUSINESS_ENTRY_ARCHITECTURE.md:27`；`docs/STAGE3_CONTRACT.md:40`（`daily_cashflow`，`payment_status=paid`，已实际收款或付款） | 员工业务录入模板之一（固定已收付），不是已登记单据类型 | 待产品/技术确认 |
| 付款申请 | `docs/B1_B2_B3_ARREARS_PAYMENT_ACCRUAL_LEDGERS_20261216.md:18`（付款台账承接来源 `payment_request` 付款申请）；`docs/DEMO_ALIGNMENT_ROADMAP_20261215.md:23`（单据流转矩阵“付款单”表述） | 目前是付款台账的导入来源类型/规划用语；未注册为单据类型；是否属于九种待确认 | 待产品/技术确认 |
| 出入库单 | `docs/upgrade_85/UPG06_INDUSTRY_AND_TPLUS.md:20`（贸易公司购销合同、出入库单与发票三单核对） | 行业模板规划中的三单核对单据；当前未注册为 `documents` 类型 | 待产品/技术确认 |
| 销售订单 | `docs/BUSINESS_ENTRY_ARCHITECTURE.md:27`（销售订单、工资、库存、固定资产、工程项目以后逐模块接入） | 规划中的后续业务模块，不是首批模板，也不是已登记单据类型 | 待产品/技术确认 |
| 工资 / 社保、库存、固定资产、工程项目 | `docs/BUSINESS_ENTRY_ARCHITECTURE.md:27`；`docs/AUDIT_VERTICAL_ACCOUNTING_AGENT_20261022.md:298,328`；`docs/FSC17_ACCEPTANCE_20261117.md:27`（资产卡片关联） | 规划/部分实现的模块或台账（如资产卡片），没有登记为单据类型；是否属于九种待确认 | 待产品/技术确认 |
| 合同台账 | `docs/DEMO_ALIGNMENT_ROADMAP_20261215.md:62,103`；`docs/DEVELOPMENT_PLAN_20261215.md:107`（印花税闭环：合同台账→税目→计提） | 印花税闭环的台账/页面规划，不是已登记单据类型 | 待产品/技术确认 |

补充说明：

- `docs/STAGE3_CONTRACT.md:40` 的 `daily_cashflow` 是员工业务模板 id，不是 `DOCUMENT_TYPES` 的枚举值；把员工业务模板直接当作“九种单据”候选属于猜测，本文件不这样认定。
- 上述候选的“来源、行字段、状态迁移、凭证规则、权限、依赖、优先级、验收样例”在现有文档/代码中没有可核验的完整契约，因此**全部标为待产品/技术确认**，未写入任何实现入口或开发承诺。
- “未实现 6 种”与本文件“已确认 5 种”的差额解释见第 1 节；在权威名单出现前，不把任何候选数量（4 或 6）当作已确认事实。

## 6. Demo 业务菜单盘点（11 项，延续 B10）

依据 `src/documents-types.ts:978-1072` 与 `docs/B10_DEMO_BUSINESS_MENUS_20261216.md:20`：

| # | 菜单 | 是否单据类型 | 当前状态/入口 | 说明 |
|---|---|---|---|---|
| 1 | 收入确认单 | 是（`income_confirmation`） | 已实现 / 新建单据入口 | 单据全链路可用 |
| 2 | 收款核销单 | 是（`receipt_settlement`） | 已实现 / 新建单据入口 | 单据全链路可用 |
| 3 | 欠费结算单 | 是（`arrears_settlement`） | 已实现 / 台账 `arrears` 分区 | B1 |
| 4 | 付款台账 | 是（`payment_ledger`） | 已实现 / 台账 `payment` 分区 | B2 |
| 5 | 计提摊销台账 | 对应 `accrual_amortization` 的来源台账 | 已实现 / 台账 `accrual` 分区 | B3 |
| 6 | 计提摊销字典 | 否（台账字典，生成计提计划） | 已实现 / 台账 `accrual` 分区 | B3 |
| 7 | 凭证生成 | 否（凭证功能入口） | 部分实现 / 账套页面 | T+ 真实推送未接入 |
| 8 | 电子凭证归档 | 否（档案功能） | 规划中 / 仅说明与回退 | 无独立档案中心 |
| 9 | 财务报表 | 否（报表） | 部分实现 / 正式账簿报表 | T+ 取数未接入 |
| 10 | 科目余额表 | 否（报表） | 已实现 / 正式账簿 | — |
| 11 | 经营报表 | 否（报表） | 部分实现 / 经营驾驶舱 | 多维损益未上线 |

说明：`src/documents-types.ts:3-22` 的 `documentTypes`（新建单据下拉）仍只有前 3 种；欠费结算单/付款台账由台账流程生成（`documentTypeLabel` 支持 5 种）。B11 不改动这些入口。

## 7. 本轮验收、候选指纹与迁移口径

- 改动文件：`docs/B11_DOCUMENT_TYPE_CONTRACT_20261216.md`（本文件）、`docs/CURRENT_ACCEPTANCE.md`（登记行）、`nexus_backend/tests/test_b11_document_type_contract.py`（文档契约一致性测试：已登记类型必须与 B11 已确认基线一致、未确认候选不得进入 `DOCUMENT_TYPES`、文档必须保留“九种单据权威名单待产品/技术确认”与候选“待产品/技术确认”标注）。
- 未新增/修改迁移；未修改 `deploy/release/migration-review.json`（B11 开工时读取为 `pending_postgres_apply`、`candidate_migration_sha256=38c02871…`，与当前工作区 582 文件迁移指纹 `d92bb1a5…` 不一致，按流程由 platform-backend 同步，不属于 B11 改动）。当前迁移仍缺同候选真实 PostgreSQL 16/17 实跑证据，保持 `pending_postgres_apply`。
- 执行记录（2026-12-16，项目 `.venv` Python 3.14.1）：
  - `.\.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b11_document_type_contract.py -q -p no:cacheprovider` → **5 passed in 0.31s**（exit 0）。
  - `.\.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_p1_01_document_chain.py nexus_backend/tests/test_p1_02_document_vouchers.py nexus_backend/tests/test_b1_b2_b3_ledgers.py -q -p no:cacheprovider` → **32 passed, 1 warning in 103.12s**（exit 0；warning 为 `.venv` 中 FastAPI TestClient 对 httpx 的 StarletteDeprecationWarning）。
  - `.\.venv\Scripts\python.exe -m ruff check nexus_backend/tests/test_b11_document_type_contract.py` → **All checks passed!**（exit 0）。
  - 本轮未改前端源码，未重跑 `npm` 全量 typecheck/lint/build；沿用 A3 验收记录中同仓库的通过结果，不把 B11 记为前端变更。
  - 指纹重算（`sys.path.insert(0,'scripts'); from release_candidate import candidate_fingerprint, worktree_clean`）：HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`、source **2836 文件** / `5bd93c5af103d26a9d1d41523d13b8d439c7e739ef61f96135e503b1b9e8e955`（已核对 inventory 含 `nexus_backend/tests/test_b11_document_type_contract.py`）、migration **582 文件** / `d92bb1a5456f979e734bf573ad3e4f9025725528ebdf0da541b2976c140651bf`、`worktree_clean=false`。其他工作包并行修改工作区，若随后重算 source 变化属并行改动，不改变 B11 的 scope 与结论；`docs/` 不在 source 指纹范围内。
  - 迁移复核状态：`deploy/release/migration-review.json` 未被 B11 修改；当前为 `pending_postgres_apply`（此前 `verified` 的 A1 PG16/17 证据只覆盖旧 570 文件 / `a7a68b7b…`，不能覆盖当前 582 文件迁移），不把旧候选 PG 证据用于新迁移。
- 剩余阻塞：① 九种单据完整名单及未实现类型清单待产品/技术确认；② 新迁移（582 文件 / `d92bb1a5…`）的 PG16/17 实跑与发布门禁所需同候选证据未取得；③ 未授权 commit/push/deploy（worktree 未提交）；④ 不使用真实客户数据/生产凭据。
