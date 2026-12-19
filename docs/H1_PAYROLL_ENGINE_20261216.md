<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# H1 工资/社保通用引擎与合成数据页面化

## 1. 覆盖范围与硬边界

本工作包（t29，覆盖 H1）交付工资/社保通用引擎与页面化闭环：

- **政策版本**（`payroll_policy_versions`）：按账套登记个人所得税与社保参数版本，`draft`（待独立确认）→ `active`（现行生效）→ `superseded`（被新版本替代）；必须包含政策依据、授权机关、来源文号与原因；创建后须由**创建人以外**的复核人显式确认（`confirmed=true`、`expected_version`）才生效；新版本生效月份必须晚于上一版本且为上一版保留有效区间；同一期间不会混用两个生效版本。
- **工资项目规则**（`payroll_items`）：收入项/扣减项，计算方式仅 `fixed`（每期固定金额）、`per_unit`（单价分×数量）、`percent`（基本工资基点）；金额字段互斥校验；新规则替代旧规则并保留历史版本。
- **合成员工档案**（`payroll_employees`）：仅接受 `data_basis=synthetic` 的合成数据，证件号与收款账号必须为含 `*` 的脱敏文本，拒收真实证件号/账号；重复员工编号 409，不覆盖。
- **工资批次**（`payroll_runs` / `payroll_run_lines`）：由当前账套现行政策版本与工资项目规则确定性计算（整数分），逐员工保存收入/扣减明细、社保基数与个人/单位社保、应纳税所得额、税率档、速算扣除、个税、实发、单位成本；批次生成后不可修改，版本只增；复核须 `review` 权限、非制单人、显式确认、乐观并发，复核后不可变。
- **发放登记**（`payroll_payments`）：只登记人工发放事实（`external_ref` 唯一、金额须等于批次实发合计逐分一致、发放日期须在批次期间内、仅最近一次已复核批次），只追加不覆盖；系统不发起银行付款。
- **工资凭证申请**（`payroll_voucher_links`）：`accrual`（计提）与 `payment`（发放）两类，按七类科目映射构造既有 `ManualVoucher`，在写事务内调用 `ManualReviewService.prepare_in_transaction` 生成 **pending 手工凭证申请**，幂等重放；不自动审批、不自动过账，复核与过账继续走既有手工凭证独立复核与过账流程；发放凭证必须先登记发放事实。
- **页面化**：`src/PayrollWorkbench.tsx` 七分区接入账套工作台 `payroll` 分区（工资概览、政策版本、工资项目规则、合成员工、工资批次、发放登记、凭证申请与事件）。

硬边界（接口 `catalog`、界面与本文档一致）：

- **不写死任何法定税率、起征点、社保费率或缴费基数上下限**：`app/payroll/catalog.py` 只含枚举、标签与边界文案；引擎使用的全部参数来自本公司账套内已登记并独立确认的政策版本与工资项目规则；不判断政策适用性；无适用政策/工资项目规则/税率档时明确拒算（409），不自动套用缺省值。
- **模型不参与计算**：模块无 LLM 调用，无模型输出；金额与税额只由整数分确定性引擎 `app/payroll/engine.py` 计算（四舍五入到分，half-up），逐分核对；`catalog.statutory_rates_hardcoded=false`、`tax_filing_connected=false`。
- **不连接银行、不代发工资、不替代个人所得税申报**：无银行/税局接口，无外部 URL 调用；发放登记只是人工录入的发放事实；`auto_pay=false`、`auto_post=false`；个税申报不在本模块范围。
- **仅合成数据**：员工档案强制 `synthetic` 且脱敏；测试全部为合成政策参数、合成员工与合成工资项目，不使用真实客户工资数据或真实个人身份信息。
- **不自动审批/过账**：凭证仅生成既有手工凭证待复核申请（`posted=false`），复核（独立复核人）与过账由既有手工凭证 API 完成。

### 确定性计算口径（`app/payroll/engine.py`）

- `scale_bp(cents, rate_bp) = (cents * rate_bp + 5_000) // 10_000`（非负整数，四舍五入到分）。
- 应发 `gross = base_salary_cents + Σ 收入项`；收入项固定金额、按单位 `unit_price_cents × quantity`（非按单位项目填数量 422，按单位缺数量 422，未知数量编码 422）、按百分比 `scale_bp(base_salary, rate_bp)`。
- 扣减合计 `deduction = Σ 扣减项`（同样支持固定/按单位/按百分比）。
- 社保基数 `si_base = clamp(gross（或显式 si_base_cents）, base_floor_cents, base_ceiling_cents)`；单位/个人社保按各自侧别 `scale_bp(si_base, rate_bp)` 求和。
- 应纳税所得额 `taxable = max(0, gross − deduction − employee_si − basic_deduction_cents − special_deduction_cents)`。
- 个税：在政策版本的税率档中找到覆盖 `taxable` 的档（含下限/上限或开放上限），`iit = max(0, scale_bp(taxable, rate_bp) − quick_deduction_cents)`；无档覆盖明确 409 拒算。
- 实发 `net_pay = gross − deduction − employee_si − iit`（负数 422 拒绝）；单位成本 `employer_cost = gross + employer_si`。
- 政策参数校验：基本减除费用整数 0..1e12；1–100 档，序号从 1 连续、首档下限 0、后续档下限=上一档上限+1、上限≥下限、末档上限可空；社保基数 floor/ceiling 可空（floor≤ceiling）、项目 1–60、编码唯一、侧别 `employee|employer`、`rate_bp` 0..100000。

## 2. 后端实现（`nexus_backend/app/payroll/`）

- `catalog.py`：边界文案 `BOUNDARY`、`RUN_BOUNDARY`、`VOUCHER_BOUNDARY`、拒答文案 `REFUSAL`（无政策/无工资项目规则/无税率档/无政策依据）、项目类别、计算方式、侧别、凭证种类、政策/批次状态标签、七类凭证科目键与 `synthetic_only/auto_post/auto_pay/statutory_rates_hardcoded/tax_filing_connected` 标志；不含任何税率或政策数值。
- `engine.py`：纯函数 `scale_bp`、`validate_iit_params`、`validate_social_params`、`compute_payslip`（整数分确定性计算与逐员工明细），输入上限与数量校验（`LIMIT_CENTS=1_000_000_000_000`、`MAX_QUANTITY=1_000_000`）；异常均为确定性 422/409，不调用模型。
- `models.py`：Pydantic `InputModel`（未知字段拒绝）请求模型：`BracketInput`、`IitPolicyInput`、`SocialItemInput`、`SocialInsuranceInput`、`PolicyCreate`、`PolicyConfirm`、`ItemCreate`、`EmployeeCreate`、`RunLineInput`、`RunGenerate`、`RunReview`、`PaymentRegister`、`PayrollVoucherAccounts`、`VoucherLinkCreate`；金额以整数分跨边界；`data_basis` 仅 `Literal["synthetic"]`；`confirmed` 为 `StrictBool`。
- `service.py`：`PayrollService(db)`（约 1_800 行），复用 `AccessControl`、`ManualReviewService`、`PostingService`、`PostingService._binding` 等既有能力。
  - 权限：`catalog/overview/list_*` 需账套 `read`；政策创建/确认（创建需 `manage`，确认需 `review` 且非创建人）、工资项目/员工登记需 `manage`；批次生成/发放登记/凭证申请需 `edit`；批次复核需 `review` 且非制单人；跨账套/跨公司 404，权限不足 403。无账套授权成员无法读取任何接口。
  - 审计与事件：`audit_events` 写 `payroll.policy.create`、`payroll.policy.confirm`、`payroll.policy.supersede`、`payroll.item.create`、`payroll.item.supersede`、`payroll.employee.create`、`payroll.run.generate`、`payroll.run.review`、`payroll.payment.register`、`payroll.voucher.link`；`payroll_events` 只追加记录关键事实。
  - 政策：`create_policy`（`manage`、`confirmed=true` 拒绝对草案；无依据/来源/授权机关 422；新版本生效月份晚于旧版本并关闭旧版本 `superseded`；同期间不混用；写政策指纹）、`confirm_policy`（`review`、非创建人、`confirmed=true`、`expected_version` 乐观并发；确认时校验当前已生效区间不重叠；只有 `draft` 可确认）。
  - 工资项目：`create_item`（`manage`、字段互斥、唯一编码/版本只增，新版本生效月份晚于旧版本并关闭旧规则）。
  - 合成员工：`create_employee`（`manage`、`data_basis=synthetic`、证件号/账号须含 `*` 脱敏、员工编号同账套唯一）。
  - 批次：`generate_run`（`edit`、当前期间必须开放且未锁期；取当前期间生效政策版本与生效工资项目规则；员工不存在/跨账套 404；同员工重复 422；无政策版本/无规则 409；逐员工调用 `compute_payslip`；保存明细指纹、内容指纹、`run_fingerprint`、逐分合计；版本只增；写入 `payroll_runs`/`payroll_run_lines`/事件/审计）；`review_run`（`review`、非制单人、`confirmed=true`、`expected_version`；复核前复算并校验明细指纹/内容指纹/实发合计与明细一致，损坏即 409；仅 `draft→reviewed`）；`get_run`/`list_runs` 返回逐员工明细与快照。
  - 发放登记：`register_payment`（`edit`、`confirmed=true`、仅已复核批次、仅最近一次已复核批次、仅批次所属期间（且期间开放未锁期）、发放日期在期间内、金额与批次实发合计逐分一致、外部流水号唯一、同批次不得重复登记；只追加）。
  - 凭证申请：`create_voucher_link(actor, run_id, VoucherLinkCreate)`——`edit`；仅已复核且为最新版本批次；`voucher_kind=accrual` 生成计提申请（借 `expense` 应发+单位社保；贷 `payable_salary` 应发、`payable_social` 单位社保）；`voucher_kind=payment` 必须先完成发放登记（金额逐分一致；借 `payable_salary` 应发；贷 `payable_iit` 个税、`receivable_social` 个人社保、`other_deductions` 其他代扣扣减、`bank` 实发）；要求账套已绑定冻结期初（`PostingService._binding`）；构造 `ManualVoucher` 后在同一写事务调用 `ManualReviewService.prepare_in_transaction` 生成 `pending` 申请（不审批、不过账）；同批次同凭证种类幂等返回既有申请（`replayed=true`），命令键为 `payroll:{kind}:{run_id}:v{version}`，数据库对（账套、批次、种类）与（账套、命令键）唯一；凭证日期默认批次期间期末且必须同月。
  - 其余：`catalog`、`overview`、`list_policies`、`list_items`、`list_employees`、`list_runs`、`get_run`、`list_payments`、`list_voucher_links`、`list_events` 只读并返回范围说明 `scope`（账套、期间、期间状态、权限、边界文案）。
- `router.py`：`build_payroll_router(actor_dependency)`，前缀 `/api/payroll`，18 个端点（全部经 `actor_dependency` 认证后服务端校验权限/隔离）：
  - `GET /catalog`、`GET /overview`、`GET /policies`、`GET /items`、`GET /employees`、`GET /runs`、`GET /runs/{run_id}`、`GET /payments`、`GET /voucher-links`、`GET /events`。
  - `POST /policies`（201）、`POST /policies/{policy_id}/confirm`（200）、`POST /items`（201）、`POST /employees`（201）、`POST /runs`（201）、`POST /runs/{run_id}/review`（200）、`POST /payments`（201）、`POST /runs/{run_id}/voucher-links`（201）。
- `main.py`：装配 `application.state.payroll = PayrollService(database)` 并 `include_router(build_payroll_router(actor))`。
- 既有能力复用：手工凭证申请走 `ManualReviewService.prepare_in_transaction`（`nexus_backend/app/posting/manual_review.py`）；期初绑定校验走 `PostingService._binding`；统一审计写 `audit_events`。未改既有工资/税务引擎、未改其他成员模块。

## 3. 数据模型与迁移（SQLite 266 / PostgreSQL 360）

- 新增 `nexus_backend/migrations/sqlite/266_payroll_engine.sql` 与 `nexus_backend/migrations/postgres/360_payroll_engine.sql`；**未修改任何历史迁移或校验和**。编号经团队协调避让：SQLite 264 / PostgreSQL 358 属 H3 归档合规、SQLite 265 / PostgreSQL 359 属 H4 集团合并；H1 使用 266/360。
- 8 张新表（两库同构，SQLite 无 schema，PostgreSQL 在 `accounting` schema）：
  - `payroll_policy_versions`：账套/版本唯一，状态 `draft|active|superseded`，`title`、`effective_from`/`effective_to`、`authority`、`source_ref`、`basis`、`note`、`reason`、`params_json`（个税+社保参数）、`fingerprint`、创建/独立确认人（CHECK 确认人≠创建人）与时间、状态。
  - `payroll_items`：账套/编码/版本唯一，`category`、`calc_kind`、`fixed_cents|unit_price_cents|rate_bp` 互斥 CHECK、`description`、`effective_from`/`effective_to`、状态 `active|superseded`、创建/关闭字段。
  - `payroll_employees`：账套/编号唯一，合成姓名/部门/岗位/入职日期、脱敏证件号与账号、`data_basis='synthetic'` CHECK、备注、创建人与时间。
  - `payroll_runs`：账套/期间/版本唯一，`draft|reviewed`，政策版本引用与快照、人数、应发/扣减/社保/个税/实发/单位成本合计、明细指纹、内容指纹、`run_fingerprint`、创建人与独立复核人（CHECK 复核人≠创建人）、时间、说明；不可变。
  - `payroll_run_lines`：批次/员工唯一，保存基础工资、收入/扣减明细 JSON、社保基数与明细、个人/单位社保、应纳税所得额、税率档、税率/速算扣除、个税、实发、单位成本与行指纹；只增不可改删。
  - `payroll_payments`：批次/版本/指纹绑定，金额整数分、发放日期、外部流水号账套唯一、创建人与时间；只增不可改删。
  - `payroll_voucher_links`：批次/凭证种类唯一、账套/命令键唯一，绑定 `manual_review_requests(id, book_id, command_key)`、金额合计、创建人/时间；只增不可改删。
  - `payroll_events`：只追加事件（批次/政策/规则/员工/发放/凭证关联、动作、摘要、操作人、时间）。
- SQLite 触发器：政策 insert/update 守卫（账套、`draft→active→superseded` 单向、确认人≠创建人、状态与时间一致、不可删）、工资项目 insert/supersede 守卫（字段互斥、生效月份递增、旧版本关闭）、员工 insert 守卫与不可改删、批次 insert 守卫（草稿无复核字段、版本递增、期间开放未锁期）与 review 守卫（仅草稿→已复核、复核人≠制单人、内容不可改）、明细/发放/凭证关联/事件只追加 `no_update`/`no_delete` 守卫（凭证关联必须绑定存在的 `manual_review_requests`）。
- PostgreSQL 360：`ENABLE/FORCE ROW LEVEL SECURITY` 租户策略 `firm_id = accounting.actor_firm() AND accounting.company_visible(company_id)`；`REVOKE ALL` 后最小权限授权给 `accounting_app`（政策/项目/批次 `SELECT, INSERT, UPDATE`，员工/明细/发放/凭证关联/事件 `SELECT, INSERT`）；`*_guard()` 函数（`SET search_path=accounting,pg_catalog`，`RAISE EXCEPTION ... USING ERRCODE='55000'` + 必要 23514/23503 校验）与 `*_guard_trg`、`company_write_table_guard()` 公司写入门控触发器。未在真实 PG16/17 上执行（保持 `pending_postgres_apply`；SQLite 新库结构与迁移兼容/幂等测试通过）。

## 4. 前端（`src/PayrollWorkbench.tsx` 等）

- `src/payroll-types.ts`：七个分区（工资概览、政策版本、工资项目规则、合成员工、工资批次、发放登记、凭证申请与事件）、边界/批次/凭证/合成数据/政策提示文案、状态与类别标签、拒答文案、查询串编码、金额（分转两位小数/千分位）、基点、日期展示工具，以及全部响应 TypeScript 类型。
- `src/PayrollWorkbench.tsx`（壳标题「工资/社保」，账套选择、`scope` 权限与只读提示、合成数据提醒、未选账套空态；顶部七分区 tab）：
  - **工资概览**：政策/规则/合成员工/批次/发放登记/凭证申请数量与最新状态、`boundary`/`run_boundary`/`voucher_boundary` 与拒答目录；跳转提示。
  - **政策版本**：政策列表（待确认/现行/已替代、个税档摘要、社保项目、依据/文号/授权机关、生效区间、确认信息）、登记政策版本表单（由人工按合成口径逐行填写：基本减除费用、税率档表（序号/下限/上限/税率基点/速算扣除）、社保基数上下限与项目各侧费率；不预置任何法定数值）、独立确认表单（仅 `review` 且非创建人显示；`confirmed=true` + `expected_version`）。
  - **工资项目规则**：按类别/计算方式列出规则与生效区间；新建规则表单（固定金额/按单位单价/百分比基点，字段互斥校验；不自动推荐数值）。
  - **合成员工**：合成员工列表与登记表单（编号、姓名、部门、岗位、入职日期、脱敏证件号/账号，`data_basis=synthetic` 固定并提示不得录真实信息）。
  - **工资批次**：批次列表（期间、状态、人数、应发/个税/实发/单位成本合计、版本）、新建批次表单（按现行合成员工逐人填写基础工资、社保基数（可空）、专项附加扣除、各按单位项目数量；`quantities` 仅对 per_unit 规则显示）、批次详情（逐员工明细：收入项/扣减项、社保基数与明细、应纳税所得额、税率档/速算扣除、个税、实发、单位成本、行指纹）、复核表单（仅 `review` 且非制单人显示；`confirmed=true` + `expected_version`）。
  - **发放登记**：已复核最新批次的发放登记表单（金额默认批次实发合计但需人工确认、发放日期、外部流水号、备注、显式确认勾选；`confirmed=true`；只登记事实、不发起银行付款）与登记列表。
  - **凭证申请与事件**：已复核批次发起 `accrual`/`payment` 凭证申请表单（七类科目映射、凭证日期、摘要、原因；`payment` 提示必须先登记发放事实）；凭证关联列表（申请状态、`posted_voucher_id`、`replayed` 提示）；事件列表（只读）。
  - 所有写操作带 `book_id`，成功后重新加载概览与相关列表；均使用既有 `api` 封装，不访问外部 URL。
- `src/payroll.css`：`.pr*` 风格样式，复用账套工作台 CSS 变量。
- 接入：`src/ledgers-types.ts` 的 `LedgerSection` 与 `ledgerSections` 新增 `payroll` 分区「工资/社保」（提示包含合成数据、不代发、不自动过账）；`src/DocumentsWorkbench.tsx` 引入并渲染 `<PayrollWorkbench session books bookId onBookChange />`（保留全部既有分区与路由）。
- 前端单测 `src/h1-payroll.test.ts`（7 用例）：七个分区与边界文案完整；标签映射/拒答文案；查询串与金额/基点展示；`ledgerSections` 含 `payroll` 且 `DocumentsWorkbench` 已挂载；空白与带账套静态渲染不出现 `undefined`；覆盖全部工资接口且不含银行付款、电子税局直连、自动过账、模型调用或外部 URL。

## 5. 测试与真实验证结果

后端测试 `nexus_backend/tests/test_h1_payroll.py`（4 用例，全部合成数据，项目 `.venv`）：

1. `test_policy_item_employee_run_payment_lifecycle`：合成政策版本（基本减除费用 5,000.00 元；测试档 3%/10%/20% 与合成速算扣除；社保 8%+2%+0.5% 个人 / 16%+8%+0.5% 单位，基数下限 4,000.00 元、上限 20,000.00 元）与合成工资项目、三名合成员工：政策未确认不能计算 409、制单人自确认 403、非显式确认 422、确认后 `active`、新版本生效月份校验与旧版替代；项目字段互斥 422；员工必须合成与脱敏 422、重复编号 409；批次生成逐分结果：应发合计 4,030,000 分、个税 243,055 分、实发合计 3,386,495 分、单位成本 4,885,050 分；逐员工 E1 个税 15,555 分 / 实发 949,995 分，E2 应纳税所得额 0 / 个税 0 / 实发 321,500 分，E3 个税 227,500 分 / 实发 2,115,000 分 / 单位成本 3,060,000 分；重复生成结果一致（可复算）；复核权限 403、自复核 403、未确认 422、草稿不能复核、复核后不可改；发放登记未确认 422、金额不等 409、重复 409、外部流水号唯一、只能最近已复核批次；凭证申请：未登记发放时 payment 409、accrual 生成 pending 申请（借 6602 48,850.50、贷 2211.01 40,300.00、贷 2211.02 8,550.50；`posted=false`、`replayed=false`）、重复申请幂等 `replayed=true` 同申请 id、制单人不能审批自己的申请（403）、独立复核人批准、有权人过账生成凭证（`review_request_id` 一致）、试算平衡 `6602` 48,850.50 / `2211.01` −40,300.00 / `2211.02` −8,550.50；登记发放 3,386,495 分后 payment 申请（借 `2211.01` 40,300.00；贷 `2221.06` 2,430.55、贷 `2241.01` 3,664.50、贷 `2241.02` 340.00、贷 `1002` 33,864.95）经独立复核与过账；`_audit_actions` 校验全生命周期审计动作齐全。
2. `test_engine_boundaries_and_policy_refusals`：`scale_bp` 舍入边界、政策参数校验（档位连续/上下限/费率）、无政策版本/无工资项目规则/无覆盖税率档 409 拒算、未知工资项目 422、非按单位填数量 422、缺按单位数量 422、实发为负 422、重复员工 422、批次损坏指纹 409、政策参数损坏 409 等。
3. `test_scope_isolation_and_permission_boundaries`：无账套授权成员（非账套成员）读取 catalog/overview/各列表全部 404；非管理权限创建政策/工资项目/员工（accountant/finance）403；`accountant` 非他账成员读他账 404；跨账套员工用于本账套批次 404；无账套成员生成批次 404；财务（账套 editor，无 `review` 权限）复核批次 403 但可读 `overview`；另一账套可独立登记政策（`draft`）；事件列表只追加并包含当前批次的 `run.generate` 事件。
4. `test_http_payroll_voucher_flow`：真实 HTTP 全链路（`create_app` + TestClient + 合成账套夹具，冻结期初绑定）：未登录 401；无权限成员 403/404；`catalog` 边界文案、边界标志（`synthetic_only=true`、`auto_post=false`、`auto_pay=false`、`statutory_rates_hardcoded=false`、`tax_filing_connected=false`）、七类凭证科目键顺序；非管理创建政策 403、未确认 422、自确认 403、独立复核人确认 200；政策/项目/员工创建 201；生成批次 201（`net_pay=3,386,495`、`iit=243,055`）；复核 200（`posted=false`）、重复复核 409；未登记发放时 payment 凭证申请 409；计提凭证申请 201（`link.total_cents=4,885,050`、`request.status=pending`、含不审批/不直接记账说明、科目与金额逐分一致）；重复申请 201 `replayed=true` 同 request id；无权限成员申请 403/404；制单人自批准 403；独立复核人批准 200（`independent=true`）；有权人过账 201（`voucher.review_request_id` 一致）；试算表 `6602` 期末 4,885,050 分、`2211.01` −4,030,000 分、`2211.02` −855,050 分；错误金额发放登记 409、正确金额发放 201（文案含不发起银行付款）、重复发放 409；发放凭证申请 201（`link.total_cents=4,030,000`、借 `2211.01` 40,300.00、贷 `2221.06` 2,430.55、`2241.01` 3,664.50、`2241.02` 340.00、`1002` 33,864.95）经独立复核与过账；过账后试算 `2211.01` 0、`2211.02` −855,050、`2221.06` −243,055、`2241.01` −366,450、`2241.02` −34,000、`1002` 1,000,000−3,386,495；`overview`/`voucher-links`/`events` 200；跨账套/缺失资源 404。

真实验证命令与结果（项目 `.venv`，本轮实跑）：

- `python -m pytest nexus_backend/tests/test_h1_payroll.py -q` → **4 passed in 42.87s**。
- `python -m pytest nexus_backend/tests/test_h1_payroll.py nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_ag00_migration_idempotency.py nexus_backend/tests/test_qs01_migration_integrity.py nexus_backend/tests/test_release_migration_history.py -q` → **32 passed in 51.82s**。
- `python -m ruff check nexus_backend/app/payroll nexus_backend/app/main.py nexus_backend/tests/test_h1_payroll.py` → `All checks passed!`。
- `python scripts/check_migration_idempotency.py` → 退出 0（静态扫描；350–360 dynamic DDL 待真实 PostgreSQL 重放）。
- `npx vitest run src/h1-payroll.test.ts` → **7 passed**；`npx vitest run`（全量）→ **198 files / 1728 tests passed**（环境曾出现原生崩溃堆栈，重定向日志复跑 exit 0，`tmp_test/vitest-h1-full.log`）。
- `npm run typecheck`、`npm run lint` → 退出 0；`npm run build`（TEMP/TMP 指向仓库内 `tmp_test/temp`）→ 成功（4.94s）。
- 未新增浏览器 e2e：后端 HTTP 全链路测试与前端单测/静态渲染覆盖。

## 6. 迁移与复核状态

- 新增 SQLite 266 / PostgreSQL 360（8 张表：`payroll_policy_versions`、`payroll_items`、`payroll_employees`、`payroll_runs`、`payroll_run_lines`、`payroll_payments`、`payroll_voucher_links`、`payroll_events`）；未修改历史迁移与校验和。
- `deploy/release/migration-review.json` 已同步当前 **612 文件（347 PG + 265 SQLite）** 候选：`candidate_migration_sha256 = 39ebd12af88d9d77303b7ab6f68d8773ca4a8de9e7482498769ea23d29e15dd4`，`status = pending_postgres_apply`；记录新增三对（SQLite 264/PG 358 H3 归档合规、SQLite 265/PG 359 H4 集团合并、SQLite 266/PG 360 H1 工资引擎），旧 570 文件 PG16/17 证据仅 stale boundary，不覆盖当前候选；未在真实 PG16/17 上重放，未手改回执、未用旧证据覆盖。
- 当前工作区候选（收尾快照，未提交、`worktree_clean=false`）：
  - HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`
  - source 3021 文件 / `1d57c27e3c13f31f56102ee5f52244fc419d499ae035d6ccdfa0e8bfbf736c19`
  - migration 612 文件 / `39ebd12af88d9d77303b7ab6f68d8773ca4a8de9e7482498769ea23d29e15dd4`
- 未 commit / push / deploy；未使用真实客户工资数据、真实个人身份信息、银行或电子税局接口或生产凭据。
- 剩余阻塞：同候选真实 PG16/17 重放、远端 CI、恢复/构建证据、人工批准；`check_release_candidate.py --mode technical` 因缺同候选 PG16/17 证据按设计阻塞。
