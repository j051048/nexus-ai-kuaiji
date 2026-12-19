<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# E6 印花税闭环：合同台账、政策库税目映射、确定性底稿、申报缴纳登记、差异比对与计提凭证

## 1. 覆盖范围与硬边界

本工作包覆盖 E6 印花税闭环页面化：

- 合同台账（按账套/月份登记合同，仅作废不删除；同账套合同编号唯一）。
- 税目映射（合同类型 → 本公司政策库 `stamp_duty` 政策条目版本，带生效期与版本开关；不写死任何法定税目或税率）。
- 计提底稿（调用既有确定性引擎 `app.tax.engines.stamp_duty` 逐分计算；版本只增，独立复核）。
- 申报/缴款回执人工登记（只追加、不覆盖、不删除；不代申报、不代缴）。
- 差异比对（已复核底稿 × 已登记回执 × 当前合同台账，逐分比较；版本只增、可复算幂等）。
- 计提凭证（生成既有手工凭证待复核申请，走独立复核与人工过账链路，不自动审批、不自动过账）。

边界声明（接口 `catalog`、界面与本文档一致）：

- **不连接电子税局、不代申报、不代缴款、不生成或伪造回执**：申报/缴款回执只能人工登记；系统不校验回执真伪，不自动覆盖已登记记录；重复（同一底稿+类型+外部编号）一律 409。
- **模型不决定税目或税率、不计算税额**：合同类型到税目的映射只引用本公司政策库中人工维护的印花税条目快照；税率来自该条目 `rate_bp`（万分比）；税额只由既有确定性引擎 `stamp_duty()` 按整数分逐分计算（四舍五入到分），模块内不含任何税率表，无 LLM 调用。
- **政策版本可追溯**：映射保存政策条目引用与快照（条目 id、版本号、编码、名称、税率、依据、文号、来源、生效期、指纹），列表/详情实时比对当前政策库 `policy_matches_library`；政策库出现新版本后旧映射仍保留历史快照，新映射版本必须引用生效中的条目且生效月份不早于条目生效月份；同类型映射新版本生效月份必须晚于旧版本，旧版本自动 `superseded` 并写 `effective_to`。
- **底稿→模板（映射/政策）→回执→差异可复算**：底稿行记录合同、映射版本、政策条目版本与税率快照；差异记录 `expected_cents`（底稿合计）、`registered_cents`（回执合计）、`difference_cents`，同一事实重复比对得到相同差异集合与相同 `content_sha256`。
- **版本期间不混用**：映射/底稿/回执/比对均绑定账套与期间；底稿生成取账套当前期间有效合同与生成时生效映射；跨期合同、跨账套引用、跨公司引用一律拒绝（409/404）。
- **权限/隔离/审计**：映射建立需账套 `manage`；合同/底稿生成/回执登记/比对/凭证关联需 `edit`；底稿复核需 `review` 且复核人不得为制单人；凭证申请走既有人工凭证复核（独立复核人）；无账套授权成员 404/403；跨公司隔离；关键动作写 `audit_events`（`stamp.mapping.create`、`stamp.mapping.supersede`、`stamp.contract.create`、`stamp.contract.void`、`stamp.run.generate`、`stamp.run.review`、`stamp.record.register`、`stamp.reconciliation.create`、`stamp.voucher.link`）。
- **计提凭证是待复核申请**：`POST /api/stamp-duty/runs/{run_id}/voucher-link` 通过既有 `ManualReviewService.prepare_in_transaction` 生成手工凭证申请（借 `6403 税金及附加`、贷 `2221.04 应交印花税`），状态为 `pending`，不自动审批、不自动过账；重放同一底稿返回既有申请（`replayed=true`）；凭证明细沿用既有手工凭证复核/过账 API 独立完成。
- **合成数据**：测试与界面提示均使用合成合同/合成政策条目；不录入真实客户合同数据；未接真实税局接口。

### 减免建模口径

- 用户 E6 验收要求合成合同覆盖「多税目 / 税率 / 减免 / 无效合同」。本模块不写死税率、也不让模型判定减免，减免统一由公司政策库 `stamp_duty` 政策条目的 `rate_bp` 承载：
  - **免征**：维护 `rate_bp=0` 的政策条目，并在条目名称、文号/出处、计税依据中写明「免征」（如合成测试条目「免征印花税合同（合成 0‱ 免征）」、`authority=合成测试文号〔2026〕第2号（免征）`）；映射到对应合同类型后，既有引擎按 `rate_bp=0` 计算得到 0 分底稿行（合同仍保留在底稿行、合同数与快照中）。
  - **减征 / 优惠税率**：维护低于标准税率的政策条目并在名称、文号/出处、计税依据中写明优惠口径（如合成测试条目「借款合同（合成减半优惠 25‱）」、`authority=合成测试文号〔2026〕第3号（减半优惠）`）；映射生效期与政策条目生效期沿用同一套校验，税率只来自该条目版本。
- 既有确定性引擎 `app.tax.engines.stamp_duty`（`nexus_backend/app/tax/engines.py:158-188`）没有独立减免标志、减免幅度或扣除项字段；本工作包**不扩展税额计算逻辑**，只按政策库 `rate_bp` 逐分计算，减免通过政策库条目税率表达。
- 底稿行、`snapshot.mappings` 与 `policy_refs` 保留政策编码/名称/版本/税率/出处/指纹及映射版本；`0‱` 免征合同产生 0 元行且不改变合计计算规则，合同 → 底稿 → 比对 / 凭证链路完整可追溯。
- 测试覆盖：`test_exempt_and_reduced_rate_contracts_are_policy_driven`（免征 0‱ + 减半优惠 25‱ + 标准 30‱ 的合成合同，逐分结果、政策快照/版本、复核、回执与 clean 比对）；`test_http_stamp_duty_closed_loop`（HTTP 全链路中加入 0‱ 免征合同，验证 0 元行与凭证/试算结果一致）。

## 2. 后端实现（`nexus_backend/app/stamp_duty/`）

- `catalog.py`：边界文案 `BOUNDARY`、回执类型（`filing` 申报回执 / `payment` 缴款回执）、确定性差异码目录（`filing_missing`、`filing_amount_diff`、`payment_missing`、`payment_amount_diff`、`run_total_mismatch`、`contract_ledger_changed`，前五个 `blocking=true`，最后一个是非阻断提示重出底稿）与闭环流程说明；不包含任何税率或政策内容。
- `models.py`（Pydantic `InputModel`，未知字段拒绝）：`MappingCreate`、`ContractCreate`、`ContractVoid`、`RunGenerate`、`RunReview`（`expected_version`、`confirmed`、`note`）、`RecordRegister`（`record_type`、`external_ref`、`occurred_on`、`amount`、`confirmed`）、`ReconciliationCreate`、`VoucherLinkCreate`；金额均以十进制字符串跨边界并在服务层一次性转为整数分。
- `service.py`：`StampDutyService(db)`，依赖 `AccessControl`、`TaxPolicyLibraryService`、`ManualReviewService`、`PostingService`。
  - 通用：`_scope_view` 返回只读范围说明；`_audit` 写统一审计；`_policy_row` 校验政策条目属于同公司/同账套公司；`_mapping_fingerprint`/`_contract_fingerprint`/`_run_fingerprint` 计算内容指纹；`_verify_run_row` 在读取时复算底稿行合计与 `total_cents` 一致性（不一致即报底稿内容异常）。
  - `catalog(actor, book_id)`：需账套 `read`。
  - `overview(actor, book_id, period_value=None)`：返回期间、映射（当前生效数量、合同类型与税率摘要、缺失映射的合同类型）、合同（有效/作废计数与金额）、底稿（最新已复核版本与合计）、回执（申报/缴款笔数与合计、按最新已复核底稿匹配状态）、最新比对（版本、状态、差异与阻断计数）、凭证关联，以及 `closure`（`mapping_ready`、`missing_contract_types`、`run_reviewed`、`latest_reconciliation_clean`、`voucher_requested`）；只读。
  - `list_mappings(actor, book_id, period_value=None, contract_type=None, status=None)`：历史版本按 `version_no DESC` 返回，带政策条目当前引用与快照、`policy_matches_library`、`can_manage`；非法状态 422。
  - `mapping_options(actor, book_id, period_value=None)`：列出本公司政策库 `stamp_duty` 条目，标注 `usable`（当前生效、生效月不晚于期间、未失效）与不可用原因，供人工选择；不自动选择税率。
  - `create_mapping(actor, MappingCreate)`：需账套 `manage`；校验政策条目存在且为同公司 `stamp_duty` 条目（非印花税条目 409，不存在/跨公司 404）；生效月份不得早于条目生效月份（409）；不得引用已替代/已失效条目（409）；同合同类型新版本生效月份必须晚于已有版本（409），旧生效版本自动关闭为 `superseded`（`effective_to` 为上月，写 `stamp.mapping.supersede` 审计）；保存政策快照与指纹（`status=active`，`version_no` 递增）；写 `stamp.mapping.create`。
  - `list_contracts(actor, book_id, period_value=None, contract_type=None, status=None)` / `create_contract(actor, ContractCreate)` / `void_contract(actor, contract_id, ContractVoid)`：合同编号按账套唯一（重复 409）；金额非负（负值 422）；签订日期必须落在账套当前期间（跨期 409）；金额转分并保存指纹；作废仅允许 `active → void`（重复作废 409），记录原因/操作人/时间，不删除；列表返回有效/作废汇总。
  - `generate_run(actor, RunGenerate)`：需 `edit`；按账套当前期间取有效合同，按合同类型解析当前生效映射（缺失/失效映射 409 并列出合同类型，不静默按 0 处理）；只把 `{key: contract.id, kind: contract_type, cents: amount_cents}` 与 `{kind: snapshot.rate_bp}` 交给 `app.tax.engines.stamp_duty` 逐分计算；记录未映射/被作废排除项与排除原因；无合同允许生成零底稿（`total_cents=0`、`lines=[]`），后续不能生成凭证；版本号 `MAX+1` 只增；保存政策与合同快照、`source_digest`、指纹；写 `stamp.run.generate`。
  - `review_run(actor, run_id, RunReview)`：需 `review` 权限；`confirmed=true` 必须显式给出（否则 422）；`expected_version` 乐观并发（409）；独立复核人不得为底稿创建人（403）；只允许 `draft → reviewed`（重复复核 409）；只追加复核人/时间/说明；写 `stamp.run.review`。
  - `register_record(actor, run_id, RecordRegister)`：需 `edit`、`confirmed=true`（422）；只能对已复核底稿登记（草稿 409）；只允许针对该期间最新已复核版本底稿（旧版本 409，防止版本期间混用）；外部编号+类型在底稿内唯一（重复 409）；记录只追加（数据库触发器禁止 UPDATE/DELETE）；写 `stamp.record.register`；返回文案提示不可修改或删除、不校验真伪。
  - `create_reconciliation(actor, ReconciliationCreate)`：需 `edit`；默认取该期间最新已复核底稿（无则 409）；复算底稿合计与明细是否一致（不一致 → `run_total_mismatch`）；按底稿逐分比较申报/缴款回执合计（有税额而缺回执 → `filing_missing`/`payment_missing`；差额 → `filing_amount_diff`/`payment_amount_diff` 并记录 expected/registered/difference 分）；比较当前有效合同快照与底稿快照（数量/编号/类型/金额变化 → 非阻断 `contract_ledger_changed`）；计算 `filings_sha256` 与 `content_sha256`；版本号按账套/期间 `MAX+1` 只增；状态 `clean`（无差异）或 `differences`；写 `stamp.reconciliation.create`。
  - `create_voucher_link(actor, run_id, VoucherLinkCreate)`：需 `edit`；仅已复核底稿且 `total_cents > 0`（零底稿 409）；要求账套已绑定冻结期初（既有 `PostingService._binding` 校验）；构造凭证日期（默认期末，必须与账套期间同月）、摘要、借贷分录（借 6403 印花税费用 / 贷 2221.04 应交印花税，按 `accrual.accrual_lines`/`accrual_posting.manual_voucher` 既有机理生成 `ManualVoucher`），在同一写事务中调用 `ManualReviewService.prepare_in_transaction` 生成 `pending` 手工凭证申请；已有同底稿关联时幂等返回既有申请（`replayed=true`）；只写关联表，不审批、不过账；写 `stamp.voucher.link`。
  - `list_runs` / `get_run` / `list_records` / `list_reconciliations`：只读查询，附带复核状态、回执、比对、凭证申请状态（`request_status`/`request_status_label`/`posted_voucher_id`）等展示字段。
- `router.py`：`build_stamp_duty_router(actor_dependency)`，前缀 `/api/stamp-duty`，全部走 `actor_dependency` 认证后服务端做权限/隔离：
  - `GET /catalog`、`GET /overview`、`GET /mappings`、`GET /mappings/options`、`GET /contracts`、`GET /runs`、`GET /runs/{run_id}`、`GET /records`、`GET /reconciliations`。
  - `POST /mappings`（201）、`POST /contracts`（201）、`POST /contracts/{contract_id}/void`（200）、`POST /runs`（201）、`POST /runs/{run_id}/review`（200）、`POST /runs/{run_id}/records`（201）、`POST /reconciliations`（201）、`POST /runs/{run_id}/voucher-link`（201）。
- `main.py`：装配 `application.state.stamp_duty = StampDutyService(database)` 并 `include_router(build_stamp_duty_router(actor))`（位于税务工作台路由之后）。

## 3. 数据模型与迁移（SQLite 260 / PostgreSQL 354）

- 新增 `nexus_backend/migrations/sqlite/260_stamp_duty_closed_loop.sql` 与 `nexus_backend/migrations/postgres/354_stamp_duty_closed_loop.sql`；**未修改任何历史迁移或校验和**。
- 6 张新表（两库同构，SQLite 前缀无 schema，PostgreSQL 在 `accounting` schema）：
  - `stamp_duty_mappings`：账套/合同类型/版本号唯一，政策条目引用与快照（`policy_entry_id`、`policy_code`、`policy_name`、`policy_version_no`、`policy_rate_bp`、`policy_fingerprint`、`policy_authority`、`policy_basis`、`policy_source_ref`、`effective_from`、`effective_to`），状态 `active/superseded`，校验与指纹，创建人/关闭人。
  - `stamp_duty_contracts`：账套内合同编号唯一，期间=签订日期月份，金额整数分（0..1e12），状态 `active/void`，作废原因/人/时间，指纹，创建人/时间。
  - `stamp_duty_runs`：账套/期间/版本号唯一，状态 `draft/reviewed`，合同数、合计分、`lines_json`、`policy_refs_json`、`snapshot_json`、`source_digest`、指纹、原因、创建人与独立复核人（检查复核人非创建人）、时间与说明。
  - `stamp_duty_filings`：绑定底稿 id/版本/指纹与期间，`record_type` 仅 `filing/payment`，`external_ref` 3–100 字符，`occurred_on` 日期，金额整数分，账套内底稿+类型+外部编号唯一；只追加。
  - `stamp_duty_reconciliations`：绑定底稿 id/版本/指纹与期间，回执计数/合计、`filings_sha256`、`differences_json`、差异数/阻断数、状态 `clean/differences`、`content_sha256`；版本只增、只追加。
  - `stamp_duty_voucher_links`：账套/底稿唯一且账套/命令键唯一，绑定 `manual_review_requests(id,book_id,command_key)`，金额合计与创建人/时间；只追加。
- SQLite 触发器：映射 insert/close 守卫（账套范围、政策条目同公司且 `kind='stamp_duty'` 且生效区间覆盖映射生效月、版本只增、旧版本自动关闭才可新版本、关闭字段不可变）、合同 insert/void 守卫（期间/月份一致、当前期间与期间未锁、只作废不删除/不可改回）、底稿 insert/review 守卫（版本只增、草稿字段不可有复核人、复核人非创建人、复核后内容不可改）、回执/比对/凭证关联 insert 守卫（绑定已复核且最新版本底稿、账套/期间一致、凭证申请必须存在）及只追加 `no_update`/`no_delete` 触发器。
- PostgreSQL 354：`ENABLE/FORCE ROW LEVEL SECURITY` 租户策略（`firm_id = accounting.actor_firm() AND accounting.company_visible(company_id)`）、对 `accounting_app` 的 REVOKE/GRANT 最小权限、只追加与守卫触发器、`company_write_table_guard` 公司写入门控；未在真实 PG16/17 上执行（保持 `pending_postgres_apply`，静态结构与脚本检查通过）。

## 4. 前端（`src/StampDutyWorkbench.tsx` 等）

- `src/stamp-duty-types.ts`：七个分区（闭环概览、税目映射、合同台账、计提底稿、申报缴纳登记、差异比对、计提凭证）、边界/回执/凭证/合成数据提示文案、回执类型/差异码/底稿状态/凭证申请状态/映射状态/生效状态标签、查询串编码、期间与日期校验、金额文本（千分位两位小数，null 显示 `—`）与税率文本（万分比转百分比）工具，以及全部响应 TypeScript 类型。
- `src/StampDutyWorkbench.tsx`：
  - 壳：标题「印花税闭环」、账套选择、合成数据提醒、边界提示、未选账套空态；
  - 顶部七分区 tab，每个分区按权限显示操作入口；
  - **闭环概览**：合同/映射/底稿/回执/比对/凭证状态卡的 `closure` 清单（映射就绪、底稿已复核、比对 clean、凭证已申请）、缺失映射合同类型、映射税率摘要、最新比对差异、审计入口提示；
  - **税目映射**：合同类型筛选、当前/历史映射列表（政策条目版本、税率、依据/文号/来源、生效区间、`policy_matches_library` 实时比对标签）、建立新映射版本表单（选择政策库生效条目、生效月份、原因；只读账号不显示写入口）；
  - **合同台账**：按类型/状态筛选、有效/作废汇总、登记合同表单（编号、类型、对方、金额、签订日期、备注；前端金额格式校验）、作废操作（原因必填，仅作废不删除）；
  - **计提底稿**：底稿列表与详情（合同明细行：合同号/类型/金额/映射版本/政策条目/税率/税额/行指纹）、生成新版本表单、复核表单（仅复核角色、独立复核说明、`expected_version`、显式确认勾选）；
  - **申报缴纳登记**：底稿选择、现有回执列表（只读标记不可修改删除）、登记申报/缴款回执表单（类型、外部编号、日期、金额、备注、显式确认勾选）、明确"不代申报、不校验真伪"提示；
  - **差异比对**：比对记录列表与详情（状态、差异码、阻断标记、expected/registered/difference 分、底稿版本、回执合计、`content_sha256`）、发起比对（默认最新已复核底稿或指定底稿）、复算幂等提示；
  - **计提凭证**：已复核且有税额底稿的凭证关联列表、生成待复核手工凭证申请按钮（仅 `edit`）、申请状态/凭证号展示、明确"不自动审批、不自动过账"与跳转既有手工凭证复核页提示；
  - 所有写操作均带 `book_id`、成功后重新加载概览与相关列表；所有请求为既有 `api` 封装（不访问外部 URL）。
- `src/stamp-duty.css`：`.sd*` 风格样式（与既有工作台一致，复用账套工作台 CSS 变量）。
- 接入：`src/ledgers-types.ts` 的 `LedgerSection` 与 `ledgerSections` 新增 `stamp-duty` 分区「印花税闭环」（提示包含合同台账、不代申报、模型不决定税目/税率）；`src/DocumentsWorkbench.tsx` 引入并渲染 `<StampDutyWorkbench session books bookId onBookChange />`（保留全部既有分区与路由）。
- 前端单测 `src/stamp-duty.test.ts`（7 用例）：七个分区与边界文案完整；标签映射完整；查询串编码；期间/日期/金额/税率展示；`ledgerSections` 含 `stamp-duty` 且 DocumentsWorkbench 已挂载；空白与带账套静态渲染不出现 `undefined`；工作台覆盖全部印花税接口且不含自动申报、直连税局、自动过账或外部 URL 调用。

## 5. 测试与真实验证结果

后端测试 `nexus_backend/tests/test_e6_stamp_duty.py`（5 用例，全部使用合成合同与合成政策条目，项目 `.venv`）：

1. `test_policy_backed_mappings_snapshot_and_version_switch`：建立合成印花税政策条目（买卖合同 30‱、借款合同 50‱、销售增值税条目用于负例）；权限（`finance` 建映射 403，无账套成员 403/404）；只允许引用同公司 `stamp_duty` 条目（不存在 404、非印花税 409、生效月早于条目 409）；映射快照与实时政策比对；政策库新版本（25‱，2026-10 起）自动替代旧版后，旧条目不能新建映射（409）、生效月早于条目 409；新映射版本 2 生效 2026-10，旧版本 `superseded` 且 `effective_to=2026-09`、保留 50‱ 快照；重复版本 409；`list_mappings` 历史与状态/非法状态；`mapping_options` 只标可用条目；`overview` 摘要与审计动作 `stamp.mapping.create`×3、`stamp.mapping.supersede`。
2. `test_exempt_and_reduced_rate_contracts_are_policy_driven`：减免建模口径专属用例：合成政策条目包括标准采购 30‱、免征 `STAMP-EXEMPT`（`rate_bp=0`，名称/文号/依据写明免征）、减半优惠 `STAMP-LOAN-HALF`（`rate_bp=25`，名称/文号写明减半优惠），校验政策库 0‱ 条目与 `rate_text="0"`；建立映射并校验快照税率/名称/文号、`policy_matches_library=true`、`mapping_options` 三个条目均可用；登记免征合同 50,000.00、减半优惠借款合同 60,000.00、标准采购合同 1,000.00；底稿逐分结果：采购 300 分、减半借款 15,000 分、免征 0 分，合计 15,300 分 = 153.00 元，3 行；免征行 `contract_amount_cents=5,000,000`、`rate_bp=0`、`amount_cents=0`、政策编码/名称/版本/映射版本正确；`snapshot.mappings` 与 `policy_refs` 保留 0‱/25‱ 快照及政策指纹；独立复核、登记申报/缴款 153.00、clean 比对（无差异）与审计动作齐全。
3. `test_contract_ledger_exact_cents_and_reconciliation_closure`：登记 7 份合同（租赁 120,000.00、借款 500,000.00、采购 1,000,000.00 / 1,000.00 / 333.33、销售 200,000.00、未映射 transport 100.00）；金额转分；重复合同号 409、跨期签订 409、负金额 422、无权限员工 404；作废采购 1,000.00 与未映射合同（只作废不删除、重复作废 409、汇总有效 6/作废 1）；缺映射生成底稿 409（列 transport），跨期底稿 409；底稿 v1 逐分结果：租赁 120,000 分、借款 125,000 分、采购 300,000 分、采购 333.33 四舍五入 100 分、销售 60,000 分，合计 605,100 分 = 6,051.00 元、5 行；行内政策编码/版本/税率；复核权限 403、未显式确认 422、错误版本 409、员工 404、复核成功且独立复核标记，重复复核 409；回执未确认 422、员工 404、申报 6,051.00 与缴款 6,051.00 登记成功、重复外部编号 409、cannot mutate 文案；比对 v1 clean；新增合同 100.00 后比对 v2 仅 `contract_ledger_changed` 非阻断；多登记 1.00 申报回执后比对 v3 出现 `filing_amount_diff`（expected 605,100、registered 605,200、diff +100）阻断；底稿 v2 含 6 份合同合计 605,130 分 = 6,051.30 元，v1 保留原值；草稿/旧版本底稿不能登记回执或比对（409）；v2 复核后为 v2 登记申报 6,052.00（多 0.70）、缴款 6,051.00（少 0.30）；默认比对 v4 出现申报 +70 分、缴款 −30 分两项阻断差异及哈希；复算 v5 差异集合与 `content_sha256` 与 v4 一致；回执列表顺序；审计动作齐全。
4. `test_zero_contract_run_and_scope_isolation`：无合同生成零底稿（0 行/0 分），复核后可 clean 比对、生成凭证 409；另一公司账套映射/合同/底稿隔离为空、跨账套读取底稿 404、跨公司引用政策条目 404、另一账套可生成独立零底稿；无权限员工读接口全部 404；数据库层存在多版本底稿。
5. `test_http_stamp_duty_closed_loop`：真实 HTTP 全链路：未认证 401、无账套成员 403/404、目录接口返回边界文案与差异码目录；通过既有 `/api/tax-policy/entries` 建立合成印花税政策条目（含 0‱ 免征条目，校验 `rate_bp=0`、`rate_text="0"`）；`POST /api/stamp-duty/mappings`（复核人 403、经理 201，快照 30‱；免征映射快照 0‱ 且 `policy_matches_library=true`）；登记合同与作废（含 0‱ 免征合同 E6-EXEMPT-001 50,000.00）；生成底稿 3 份合同 600.00 元（100,000.00×30‱ + 60,000.00×50‱ + 50,000.00×0‱ 免征 0.00，免征行为 0 分且政策编码/名称/版本正确）；自审 403、未确认 422、独立复核人 200 已复核；登记申报/缴款回执 600.00 与重复 409；比对 clean；`/overview` 的 `closure` 全部就绪；`POST /runs/{id}/voucher-link` 生成 `pending` 手工凭证申请（`posted=false`、重放 `replayed=true` 且申请 id 相同）；通过既有 `/api/posting/manual-requests/{id}/approve`（制单人自审 403、独立复核人批准）与 `/post` 生成凭证（`review_request_id` 一致）；试算平衡表 `6403` 期末 600.00、`2221.04` 期末 −600.00；底稿详情凭证关联状态为已过账。

前端验证：`src/stamp-duty.test.ts` 7 passed；全量 vitest **196 文件 / 1713 passed**；`npm run typecheck`、`npm run lint` 通过；`npm run build` 通过（仓库内 TEMP）。

本轮真实命令与结果：

- `python -m pytest nexus_backend/tests/test_e6_stamp_duty.py -q`（项目 `.venv`，补充减免用例后复跑）→ **5 passed in 41.56s**（原 4 用例时 4 passed in 37.97s）。
- `python -m pytest test_e6_stamp_duty.py test_four_tax_stamp_status.py test_four_tax_package.py test_tax_four_engines.py test_tax_accrual.py test_e1e4_tax_workbench.py -q`（E6 + 既有印花税/税务工作台回归，补充减免用例后复跑）→ **46 passed in 72.27s**（原 45 passed 70.05s）。
- `python -m pytest test_migration_structure.py test_migration_compatibility.py test_ag00_migration_idempotency.py test_migration_idempotency_ledger.py test_migration_idempotency_scanner.py test_qs01_migration_integrity.py test_release_migration_history.py -q` → **56 passed in 14.35s**。
- `python scripts/check_migration_idempotency.py` → 退出 0（提示 125 处 dynamic DDL/DO 块待真实 PG 重放，含新增 354）。
- `python -m ruff check nexus_backend/tests/test_e6_stamp_duty.py`（补充减免用例后复跑）→ `All checks passed!`；此前 `ruff check nexus_backend/app/stamp_duty nexus_backend/tests/test_e6_stamp_duty.py nexus_backend/app/main.py` 亦通过。
- `npx vitest run src/stamp-duty.test.ts` → 7 passed；`npx vitest run` → 196 files / 1713 tests passed。
- `npm run typecheck`、`npm run lint` → 退出 0；`npm run build`（TEMP 指向仓库内）→ 成功。

## 6. 迁移与复核状态

- 新增 SQLite 260 / PostgreSQL 354（6 张表：`stamp_duty_mappings`、`stamp_duty_contracts`、`stamp_duty_runs`、`stamp_duty_filings`、`stamp_duty_reconciliations`、`stamp_duty_voucher_links`），未修改历史迁移与校验和。
- `deploy/release/migration-review.json` 已同步为当前 **600 文件（341 PG + 259 SQLite）** 候选：`candidate_migration_sha256 = 3c5d120951c19519b404e9d46ada7f4376b2cbb0b0c76656aa53989a1c25f400`，`status=pending_postgres_apply`。旧 570 文件 PG16/17 证据仅 stale boundary，不覆盖当前候选；当前候选未在真实 PG16/17 上重放，未手改回执、未用旧证据覆盖。
- 当前工作区候选（收尾快照，未提交、`worktree_clean=false`）：
  - HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`
  - source **2956 文件** / `b0e5aed8673390ba274820a0910a9fdf458bf6bd330c00cf6310cb434b64f3bd`（补充减免测试后重算；测试与文档改动不涉及迁移，migration 指纹保持 `3c5d1209…`，`migration-review.json` 未改）
  - migration **600 文件** / `3c5d120951c19519b404e9d46ada7f4376b2cbb0b0c76656aa53989a1c25f400`
- 未 commit / push / deploy；未使用真实客户数据、真实税务局接口、真实政策来源或生产凭据；未新增浏览器 e2e（后端 HTTP 集成测试与前端 vitest 覆盖）。
- 剩余阻塞：同候选真实 PG16/17 重放、远端 CI、恢复/构建证据、人工批准；`check_release_candidate.py --mode technical` 因缺同候选 PG16/17 证据按设计阻塞。
- 本次复核补充仅修改测试（`nexus_backend/tests/test_e6_stamp_duty.py`）与文档，不涉及后端业务代码、迁移或 `migration-review.json`。
