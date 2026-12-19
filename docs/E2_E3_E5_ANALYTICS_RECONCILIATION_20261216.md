<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# E2/E3/E5 只读比对与经营分析（发票-报销-凭证比对、收入四方比对、经营分析与日报月报）

## 1. 覆盖范围与硬边界

本工作包覆盖：

- **E2**：发票池 ↔ OA 报销/付款 ↔ 凭证 三方比对（`GET /api/analytics/reimbursement`）。
- **E3**：业务应收 ↔ 账面收入 ↔ 开票 ↔ 申报 四方比对与月结检查清单（`GET /api/analytics/revenue`）。
- **E5**：单车 / 驾驶员 / 部门 / 项目多维经营分析、下钻明细（`GET /api/analytics/operating`、`GET /api/analytics/operating/{dimension}/{key:path}`）与经营日报（`GET /api/analytics/daily`）。

边界声明（接口、界面与本文档一致）：

- **全部只读**：所有接口均为 `GET`，事务内 `read` 权限校验后只执行 `SELECT`；不写入、不改动发票、报销、付款、凭证、申报、账簿、异常池或任何业务表，不追加业务审计以外的副作用。测试用"调用前后对业务表逐行快照完全一致"做硬断言。
- **金额逐分核对**：所有金额以整数分计算并同时输出数值与两位小数文本；差额=左口径−右口径；不使用浮点数累计。
- **可下钻**：进项发票给出原件地址（`/api/books/{book_id}/invoice-imports/{batch_id}/original`）；经营分析每个对象/未归集桶可下钻到业务收入、成本、账簿分录（附凭证号、日期、行号、科目、借贷分与净额）、欠费明细；收入比对列出差异明细及受影响的比对对。
- **公司/账套/期间隔离**：权限走 `AccessControl.book(conn, actor, book_id, "read")`，无权限返回 403/404；跨账套/跨公司数据不进入结果；所有查询固定 `book_id` + 期间（或日期区间）。
- **模型不计算金额/税额**：模块纯确定性 SQL 聚合与 Python 逐分运算，不调用模型、不编造税率或政策；不连接电子税局、不验证发票真伪、不做在线勾选。
- **不输出净利润**：共用费用与未归集项目未分配，账簿口径与业务口径存在时间差；经营分析与日报的 `net_profit_cents` 恒为 `null`、`net_profit_known=false` 并给出原因；毛利（业务收入−成本−费用）不称为净利润。
- 本任务**未新增/修改任何数据库迁移**（复用既有发票池、OA 事件/快照、付款台账、凭证、规费、租赁、税务底稿/申报表、主数据等表），`migration-review.json` 的 `candidate_migration_sha256` 与当前候选迁移指纹一致，保持 `pending_postgres_apply`。

## 2. 后端实现（`nexus_backend/app/analytics/`）

- `common.py`：只读公共工具——日期/期间校验、整数分与字符串格式化、`date_diff_days`、账龄分桶（`zero_30`/`days_31_60`/`days_61_90`/`over_90`/`unknown`）、发票"挂账→草稿→凭证"链查询（`invoice_booking`、`draft_chain`）、已确认增值税申报表销项净额读取（`latest_declared_vat`）、`fingerprint` 等。
- `reimbursement.py`：`ReimbursementReconService.reconcile(actor, book_id, period, as_of=None, batch_id=None)`（E2）。
  - 进项发票池来自 `invoice_import_batches.rows_json`：期间内 `direction=input` 的行为候选；同批次同发票键重复/`row.duplicate`/跨批次重复键记为 duplicate 并进入排除集（`duplicate_source` 标注 `batch_row`/`repeated_key`/`repeated_key_cross_batch`）；排除集与有效集之和等于期间内进项行数（`active_plus_excluded` 检查）。
  - 报销/付款记录来自 `business_events`（模板 `reimbursement`、状态 `finance_approved`/`handed_off`、`direction=expense`、本期 `occurred_on`、映射到本账套）、`oa_approval_snapshots`（同 `oa_event_id` 只取最新版本）、`payment_ledger_entries`。
  - 匹配顺序：① 付款记录 `invoice_no` 精确命中发票号；② 报销/付款附件 SHA-256 与发票批次文件指纹一致；③ 同一供方（`counterparty` 含销售方名称或供方文本相等，支持文本包含/部分匹配）+ 日期差 ≤31 天 + 含税金额逐分相等；多张发票 2–3 张组合求和命中；同供方唯一候选但金额不等标记 `composite_amount_mismatch`；其余不匹配。匹配为多候选时进 `risks`（`ambiguous_record`/`ambiguous_payment`），不自动指定。
  - 差异：`duplicate_invoice`（重复进项发票，blocking）、`record_without_invoice`（类别 `invoice_missing`）、`record_amount_mismatch`（类别 `amount_mismatch`，`diff_cents=记录金额−发票合计`，blocking）、`unreimbursed_invoice`（类别 `unreimbursed`）、`unbooked_invoice`（类别 `unbooked`，无已过账未红冲挂账凭证）；另有 `invoice_accrual_amount_mismatch`（挂账凭证费用净额与发票金额不符，blocking）。
  - 凭证链：挂账草稿/凭证由 `invoice_import_lines`/申请与 `vouchers` 追溯，只有已过账且未红冲才计 `booked`；`booking.accrual_state` 区分 `not_accrued`/`source_without_draft`/`no_draft`/`draft_missing`/`draft_pending`/`approved_unposted`/`posted`/`reversed`。
  - 输出：`mode=read_only`、`notice`、`book`、`period`、`as_of`、`rules`、`scope`、`invoices`、`excluded_invoices`、`records`（`oa_events`/`oa_snapshots`/`payment_entries`）、`differences`（`items`/`sets`/`by_category`/`blocking_count`）、`risks`、`month_end_unbooked`、`aging`（分桶计数与金额）、`totals`、`checks`（`active_plus_excluded`、`booked_plus_unbooked`、`matched_plus_unmatched`、`aging_matches_unbooked`、`unbooked_items_match_totals`、`all_active_have_original_url`、`differences_have_ids`）。每条差异带唯一 `id`（`e2:{type}:{ref_key}`）、`type`、`category`、`description`、`blocking`、金额/分、追溯字段与影响对象。
- `revenue.py`：`RevenueReconService.reconcile(actor, book_id, period, as_of=None)`（E3）。
  - 四口径：**业务应收** = 已复核规费批次（`tax_fee_batches.status='reviewed'`）的应收明细 + 已确认租赁计划行（`lease_plan_rows` 状态 `recognized` 且 `kind='revenue'`，跳过退款行并计数）；**账面收入** = 已过账且未红冲的损益类收入科目凭证行净额（贷−借），排除结账凭证（`periodic_runs.kind='closing'`）；**开票** = 发票池销项有效行不含税净额（红字取负，作废/重复排除，重复销项行产生 blocking 差异并从净额剔除）；**申报** = 最新已确认增值税申报表按行来源 `output_net` 汇总（草稿不采信；未确认或无 `output_net` 行时 `available=false` 并给出原因，相关比对为 `unavailable`）。
  - 六个比对对：`business_vs_book`、`business_vs_invoice`、`business_vs_declared`、`book_vs_invoice`、`book_vs_declared`、`invoiced_vs_declared`；每对给出 `left/right` 口径、金额（分与文本）、`diff_cents`、`status`（`matched`/`difference`/`unavailable`）、`categories`、`explained_by` 差异编号。
  - 差异类型：`fee_item_unbooked`（类别：草稿在途为 `timing`、未生成/缺失为 `omission`）、`fee_batch_amount_mismatch`（blocking）、`fee_batch_without_items`、`fee_batch_items_mismatch`（blocking）、`lease_revenue_unbooked`、`lease_revenue_amount_mismatch`（blocking）、`duplicate_invoice`（blocking）；对无法由明细差异解释的汇总差异生成 `aggregate_pair_diff`（按优先级取类别，无明细对应记 `other`）。
  - `month_end_checklist`：`ready` 仅当无差异、无汇总差异且申报可用；列出全部未结项（差异、汇总差异、申报不可用占位）及计数。
  - `checks`：`business_is_fee_plus_lease`、`book_total_is_sum_of_lines`、`invoiced_net_is_sum_of_active`、`declared_consistent`、`pair_diff_arithmetic`、`all_differences_have_ids`、`all_pairs_present`。
  - 输出：`measures`、`pairs`、`differences`、`aggregate_differences`、`month_end_checklist`、`business`、`book_revenue`、`invoiced`、`declared`、`rules`、`scope`、`checks`。
- `operating.py`：`OperatingAnalysisService`（E5）。
  - 维度：`vehicle`（单车）、`driver`（驾驶员）、`department`（部门）、`project`（项目），维度非法 422。
  - 收入 = 已复核规费应收（按批内行 `vehicle_id`/`driver_id` 或名称归集）+ 已确认租赁收入（按 `vehicle_external_id` 归集；驾驶员维度不摊租赁、全部进未归集）；成本 = 成本批次（维修/保险归成本，OA 归费用，其他归成本）；费用 = 已过账凭证费用/成本科目按辅助核算（`aux_json` 的 `vehicle`/`driver`/`employee`/`department`/`project`）归集，收入科目按辅助核算归集；未匹配主数据的辅助核算值进 `unknown_aux_values` 与未归集桶，不丢弃。
  - 行字段（均含分值与两位数文本）：`fees`、`lease_revenue`、`revenue`、`cost`、`expense`、`gross_profit`、`gross_margin`、`cost_breakdown`（维修/保险/OA/其他/账簿成本/账簿费用）、`arrears`（规费应收−未冲销核销）与账龄、`item_counts`；部门/项目不计算欠费（`arrears_cents=null`）。
  - `totals` 含 `net_profit_cents=null`、`net_profit_known=false`、`reason`；`checks`：`gross_is_revenue_minus_cost_expense`、`rows_plus_unassigned_reconciles`、`rows_unique_keys`、`all_rows_have_labels`，及按维度追加的 `fee_total_reconciles` / `lease_total_reconciles` / `arrears_aging_reconciles` / `gross_profit_reconciles` / `cost_total_reconciles` / `expense_total_reconciles` / `revenue_total_reconciles`。
  - `drilldown`：按 `key`（对象键、`unassigned`/`未归集`、对象名称）定位，返回 `summary`、`items`（`business_revenue`/`costs`/`ledger_lines`/`arrears`，凭证/规费/租赁项附 `voucher_state` 与 `voucher` 摘要）、`item_totals`、`unknown_aux_values`、`checks.summary_matches_item_totals`；找不到对象 404。
  - `daily`：按 `date_from..date_to` 逐日汇总已过账未红冲凭证的收入/成本/费用/毛利、凭证数、损益行数、`has_activity`；区间倒置或超过 62 天 422；`totals` 含净利润 `null` 与原因，`checks`：`days_count`、`days_sum_matches_totals`、`gross_arithmetic`。
  - `methodology` 口径说明随响应返回（各口径来源、去重、未归集、净利润边界）。
- `service.py`：`AnalyticsService` 门面（装配于 `application.state.analytics`），委托 `ReimbursementReconService`、`RevenueReconService`、`OperatingAnalysisService`。
- `router.py`：`build_analytics_router` 五个 `GET` 路由，全部 `actor_dependency` 认证后服务端做权限/隔离；`period` 长度 7、日期长度 10 的请求级校验；`main.py` 已装配服务与路由。

## 3. 前端（`src/AnalyticsWorkbench.tsx` 等）

- `src/analytics-types.ts`：四个分区元数据（发票比对/收入四方比对/经营分析/经营日报，各带口径提示）、只读提示文案（含"不修改……""模型不计算税额"）、维度与标签表、查询串工具（跳过空值并编码）、期间/日期校验、月末边界、金额文本与核对项文本工具，以及 E2/E3/E5 响应全量 TypeScript 类型。
- `src/AnalyticsWorkbench.tsx`：
  - 壳：标题「对账与经营分析」、账套选择、只读提示、未选账套空态；
  - 子分区 tab（四个）与筛选（期间、截止日、维度、日报起止）和"重新查询"；
  - **发票比对**：统计卡、核对项、差异表（类型/类别/阻断/金额/说明/追溯）、有效进项发票表（号码/日期/销售方/金额/匹配/已报销/已付款/已挂账/账龄/原件"打开原件"）、排除发票（重复/作废）、期末未挂账清单、账龄分桶、报销/付款记录及匹配依据；
  - **收入四方比对**：四口径卡、月结检查清单（ready 与未结项）、六对比对表（左/右/差额/状态/类别/解释差异）、差异表+汇总差异、核对项、业务/账面/开票/申报构成明细（含重复销项与未确认申报原因）；
  - **经营分析**：维度切换、总计卡（收入/成本/费用/毛利/欠费；净利润显示"不计算"与原因）、核对项、对象表（含"下钻"按钮与未归集桶）、未知辅助核算值、下钻明细四个子表（业务收入/成本/账簿分录/欠费）及 `item_totals` 与核对项、口径说明折叠；
  - **经营日报**：起止日期、区间与每日汇总、核对项、每日明细表；
  - 打开原件走 `apiBlob`；所有查询为只读 `api` GET，无 POST/PUT/DELETE 调用。
- `src/analytics.css`：`.an*` 只读分析样式（统计卡、标签、表格、核对项、提示、折叠）。
- 接入：`src/ledgers-types.ts` 的 `LedgerSection` 与 `ledgerSections` 新增 `analytics` 分区「对账与经营分析」；`src/DocumentsWorkbench.tsx` 引入并渲染 `<AnalyticsWorkbench>`（保留全部既有分区与路由）。
- 前端单测 `src/analytics.test.ts`（7 用例）：分区/维度/标签完整性与只读文案、查询串编码、期间与月末边界、差异类别/类型/核对项标签、`ledgerSections` 含 `analytics` 且 DocumentsWorkbench 已挂载、空白与带账套静态渲染不出现 `undefined`、工作台只做 GET 且覆盖五条分析接口与"打开原件/下钻/口径说明"。

## 4. 测试与真实验证结果

后端测试 `nexus_backend/tests/test_e2e3e5_analytics.py`（5 用例，使用项目 `.venv`）：

1. `test_e2_invoice_oa_voucher_three_way_reconciliation`：构造 4 行进项发票（含重复发票号、未报销、未挂账）、3 张已审批报销单（精确匹配 33.90、金额不符 25.00 vs 22.60、无发票 11.30）与挂账草稿，断言：重复发票仅排除副本且 `duplicate_source=repeated_key`、有效 3 张合计 67.80 元、报销 33.90 元精确匹配 `composite_exact` 且已报销未挂账、25.00 元记录产生 2.40 元差额阻断差异、11.30 元记录 `record_without_invoice`、`sets` 与类别/类型计数（7 类差异、2 项阻断）、未挂账 3 张合计 67.80 元、账龄 48 天落入 `31–60 天`、`all checks true`、只读快照前后一致；`other_book` 查询全空且 `checks` 全真；员工无权限 403/404；非法期间/日期 422。
2. `test_e3_business_book_invoice_declared_reconciliation`：业务收入 1,225.00 元（规费 225.00 + 租赁 1,000.00）、账面收入 1,225.00 元（应收确认后记账 1,225.00 元）、开票净额 1,000.00 元/税额 30.00 元、申报先为未确认（`available=false`，三对 `unavailable`）；断言 `business_vs_book` 一致、`business_vs_invoice` 差额 225.00 元且类别 `timing`（3 条规费 + 1 条租赁未记账解释）、`book_vs_invoice` 差额 225.00 元类别 `other`、差异 4 条全为 `fee_item_unbooked` ×3 + `lease_revenue_unbooked`、汇总差异 2 条、月结 `ready=false` 且未结 7 项、`checks` 全真；随后经工作台确认增值税申报表（已复核底稿、口径、模板、`confirmed=true` 独立确认）后复算：申报可用 1,000.00 元、`invoiced_vs_declared` 一致、`business_vs_declared` 与 `book_vs_declared` 差额 225.00 元、汇总差异 4 条、`checks` 全真；全程只读快照一致。
3. `test_e5_vehicle_and_driver_operating_analysis_and_drilldown`：规费批次（V1 90.00、V2 135.00）+ 租赁（V1 1,000.00）：单车视图 V1 收入 1,090.00 元（规费 90.00+租赁 1,000.00）、V2 135.00 元、合计 1,225.00 元、毛利 1,225.00 元、欠费 225.00 元、`checks` 全真；驾驶员视图 D1 90.00、D2 135.00、租赁 1,000.00 进未归集；V1 下钻返回业务收入 2 项（规费+租赁）、欠费 1 项、`summary` 与 `item_totals` 一致、`summary_matches_item_totals` 全真、`unassigned` 下钻 100.00 元租赁收入 1 项、未知 key 404、非法维度 422；只读快照一致。
4. `test_e5_department_project_and_daily_reports`：用已过账手工凭证构造部门/项目/无辅助费用（业务部 120.00、项目 P1 80.00、无辅助 50.00）：部门视图业务部费用 120.00 元、未归集 130.00 元、合计 250.00 元；项目视图 P1 费用 80.00 元、未归集 170.00 元；`checks` 全真；日报（3 天）每日 1 张凭证 1 行、合计 250.00 元、毛利 −250.00 元、净利润 `null`/`net_profit_known=false`、`checks` 全真；日期倒置与超过 62 天 422。
5. `test_analytics_http_routes_are_read_only_and_permission_checked`：真实 HTTP 全链路：管理员查询 `/api/analytics/reimbursement|revenue|operating|operating/{dimension}/{key}`、`/api/analytics/daily` 均 200；未认证 401；员工无账套权限 403/404；非法查询参数/维度 422；跨账套 404/空；前后业务表快照一致。

前端验证：`src/analytics.test.ts` 7 passed；全量 vitest **195 文件 / 1706 passed**；`npm run typecheck`、`npm run lint` 通过；`npm run build` 通过（4.43s，仓库内 TEMP）。

本轮真实命令与结果：

- `python -m pytest nexus_backend/tests/test_e2e3e5_analytics.py -q`（项目 `.venv`）→ **5 passed in 37.84s**。
- `python -m pytest test_e2e3e5_analytics.py test_tax_workpaper.py test_e1e4_tax_workbench.py test_tax06_fees.py test_tax13_leases.py test_business.py test_posting_service.py -q`（相关旧回归 + 新测试）→ **87 passed in 259.33s**。
- `python -m ruff check nexus_backend/app/analytics nexus_backend/tests/test_e2e3e5_analytics.py nexus_backend/app/main.py` → `All checks passed!`。
- `npx vitest run src/analytics.test.ts` → 7 passed；`npx vitest run` → 195 files / 1706 tests passed。
- `npm run typecheck`、`npm run lint` → 退出 0；`npm run build`（TEMP 指向仓库内 `tmp_test/build-temp-e2e3e5`）→ `✓ built in 4.43s`。

## 5. 迁移与复核状态

- 本任务**无新增/修改迁移**（纯只读分析 + 前端），历史迁移与校验和未动。
- 当前工作区候选（收尾快照，未提交、`worktree_clean=false`）：
  - HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`
  - source **2944 文件** / `1133521f09e4f5b0b258b4ac7c3dbd6f9f34cc080c036f69f58f0e040722290f`
  - migration **598 文件** / `73beafdf22b1f69858fd776112981d2e7b9e6a7e0fa3f6624ef39e08c569b5f5`
- `deploy/release/migration-review.json` 的 `candidate_migration_sha256`（`73beafdf…`）与当前 598 文件迁移候选一致，`status=pending_postgres_apply`（未手改回执，未用旧 570 文件 PG16/17 证据覆盖）；当前候选未在真实 PG16/17 上重放，缺少同候选 PG16/17 证据、远端 CI、恢复/构建证据与人工批准，`check_release_candidate.py` 按设计阻塞。
- 未 commit / push / deploy；未使用真实客户数据、真实税务局接口或生产凭据；未新增浏览器 e2e（后端 HTTP 集成测试与前端 vitest 覆盖）。
