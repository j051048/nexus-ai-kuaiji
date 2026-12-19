<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# G1 行业模板包与配置复制流程（多业态金样）

> 全部模板配置与测试数据均为**合成/虚构**（业态科目名、客户、金额均为虚构演示值），仅用于模板契约、版本治理、复制流程与回归验证；不代表任何真实客户、不作为真实申报/入账依据。未使用真实客户数据、生产凭据或真实外部通道；未按业态复制仓库或分支；未写死客户配置；未绕过独立复核、岗位授权、期初绑定或账务权威切换检查。

## 1. 范围与结论

- 工作包：G1「行业模板包和复制流程」。覆盖原始需求：科目与辅助、单据模板、计提字典、税种口径、岗位授权、期初迁移、对账规则的**版本化模板**；`配置→合成/脱敏验证→小批量并跑→权威账切换` 的流程与金样测试；同一套代码与配置驱动多业态，不复制代码。
- 交付：
  - `deploy/industry-templates/taxi_transport.json`（出租车客运）；
  - `deploy/industry-templates/property_service.json`（物业服务）；
  - `deploy/industry-templates/advertising_service.json`（广告服务）；
  - `deploy/industry-templates/hospital_group.json`（医院/集团）；
  - `nexus_backend/app/industry_templates/{__init__,models,service,router}.py`（模板包/应用版本化服务与 HTTP 路由）；
  - `nexus_backend/app/main.py`（仅新增模块导入、`app.state.industry_templates` 与 `include_router` 接线）；
  - `nexus_backend/migrations/sqlite/263_industry_template_packs.sql`、`nexus_backend/migrations/postgres/357_industry_template_packs.sql`（前向迁移，两张新表）；
  - `nexus_backend/tests/test_g1_industry_templates.py`（14 个用例）；
  - 本文件与 `docs/CURRENT_ACCEPTANCE.md` 登记；同步 `deploy/release/migration-review.json`（保持 `pending_postgres_apply`）。
- 结论：4 个业态（≥2 个要求）使用**同一套代码路径、同一份模板契约**通过合成金样；每个业态均实际执行 `模板包登记→提交评审→独立评审发布→应用脱敏验证→模板复制（正式期初政策/科目/期初包/校验/提交 + 计提字典激活 + 三类岗位授权）→第二名管理者确认落地（批准政策、批准并冻结期初、绑定正式期初）→模板单据试点（制单→独立复核→生成凭证→复核入账）→试点核对→账务权威切换（`external` 通过；`external→ours` 在缺 D5 月结签认时被阻断并如实记录 blocked）`。模板版本只增、旧版本不可变、评审与确认均要求不同人，权限/跨事务所隔离，全部经既有服务入口，无手工插库、无模型计算金额、无伪造税额政策。

### 500 字以内摘要

> 新增版本化行业模板包与账套应用流程：`industry_template_packs`（firm 级、`template_key` 版本只增、草稿→待评审→发布/驳回→被替代、`config_sha256`、脱敏来源须 `authorization_ref`、禁止 `sql/formula/script/command/eval/exec`、发布后不可变、评审须非创建人）与 `industry_template_applications`（`validated→prepared→confirmed→pilot_passed→completed/blocked`，确认须非创建人且非准备人、company/book 归属校验、幂等键）。模板 JSON 统一包含 7 类配置：科目与辅助、单据模板、计提字典、税种口径引用、岗位授权、期初迁移、对账规则。4 个合成业态（出租车、物业、广告、医院集团）用同一代码/契约全部跑通；期初经 `OpeningService` 全生命周期并由第二名管理者确认；岗位经凭证/资金/职责岗位服务真实授予；试点单据走独立复核和凭证复核；账务权威切换调用 `TplusService.switch_authority`，缺 D5 对账时 blocked 不伪造成功。新增 SQLite 263 / PostgreSQL 357（RLS/守卫/最小权限）；14 个 G1 用例、迁移 16 用例、相关旧回归 43 用例、发布/迁移套件 157 用例通过，ruff 通过。PG16/17 未实跑，migration-review 保持 `pending_postgres_apply`。

## 2. 模板包契约（统一 schema，4 业态共用）

模板配置 JSON（`config`）字段与校验（`models.py`，`extra="forbid"`）：

| 配置段 | 模型 | 覆盖的 G1 要求 | 说明 |
|---|---|---|---|
| `policy` | `TemplatePolicy` | 期初迁移/复制边界 | `standard_kind`（默认 `small_enterprise`）、`taxpayer_kind`（默认 `small_scale`）、`formal_book_system`（`local`/`external`/`unassessed`，默认 `local`）、`formal_book_system_name`、`fiscal_year_start_month`；生效期由账套期间年份推导（`YYYY-01`～`YYYY-12`） |
| `accounts` | `TemplateAccount` | 科目与辅助 | `code/name/category/normal_balance/auxiliary_requirements`；必须覆盖模板单据/计提引用的科目；至少 2 个 |
| `document_templates` | `TemplateDocument` | 单据模板 | `document_type`（既有 `income_confirmation`/`receipt_settlement`/`accrual_amortization` 等）、借贷科目、`sample_amount`、`day`（1–28）、`counterparty`；借贷科目必须已定义；`counterparty` 同时填入单据行 `payload` 以满足 `counterparty` 辅助核算要求 |
| `accrual_dictionaries` | `TemplateAccrual` | 计提字典 | `code/name/category/method/total_amount/period_count/debit_account_code/credit_account_code`；生成计划与由计划生成单据均走 `AccrualLedgerService` |
| `tax_basis` | `TemplateTaxBasis` | 税种口径 | 只声明 `tax_type`（`vat_output`/`surtax`/`culture_fee`/`agriculture_deduction`/`cit_prepayment`/`stamp_duty`）、`taxpayer_type` 与 `selection:"latest_active_in_library"`，**不写死税率/文号**；实际申报/缴款仍以公司自己的经确认政策库条目为准 |
| `role_grants` | `TemplateRoleGrant` | 岗位授权 | `system`（`document_voucher`/`payment`/`duty`）+ `base_role`（`editor`/`reviewer`/`viewer`）+ `role`；只向该账套上已有对应基础访问角色的成员授予岗位，并复用既有岗位规则的冲突/资格校验（`document_voucher` 仅允许 `voucher_maker`/`voucher_reviewer`） |
| `opening_migration` | `TemplateConfig` 内 | 期初迁移 | `mode`（`zero`/`provided`）与逐科目 `opening_lines`（`year_opening`/`ytd_debit`/`ytd_credit`/`opening`，金额非负、`year_opening+ytd_debit-ytd_credit=opening`，覆盖全部科目）；经 `OpeningService` 导入、校验、提交、批准、冻结并由 `PostingService.bind_opening` 绑定 |
| `reconciliation_rules` | `TemplateReconRule` | 对账规则 | 声明性规则（`code/name/engine/match_fields/description`），不新建对账引擎；引擎/字段只作为模板契约，实际执行仍由既有连接器/双轨对账等引擎完成 |
| `pilot` | `TemplateConfig` 内 | 小批量并跑 | `document_date` 等试点计划参数；`_build_pilot_plan` 只生成单据草稿载荷，不自动提交/审批/过账 |

校验还包括：`schema_version=1`；`industry_code` 形如 `^[a-z][a-z0-9_]{2,49}$`；编码唯一性；单据/计提/期初引用的科目必须存在；`accounts` 2–200 个；`document_templates`≥1；`accrual_dictionaries`≤50；`opening_lines`≤500；`role_grants`≤30；`reconciliation_rules`≤30；`match_fields` 1–8 个且唯一。`TemplateConfig` 的键值递归禁止 `sql/formula/script/command/eval/exec`（`_forbidden_in`）。脱敏数据（`data_classification=desensitized`）必须带 ≥4 字符 `authorization_ref`。

4 个业态配置（合成）：

| 文件 | 业态码 | 科目数 | 单据模板 | 计提字典 | 税种口径 | 对账规则 |
|---|---|---|---|---|---|---|
| `taxi_transport.json` | `taxi_transport` | 6（1002/1122/2202/2221/6001/6602） | 收入确认 1200.00（1122→6001）、收款结算 1000.00（1002→1122） | 车辆保险 1200.00×12、车辆维修 600.00×6 | 增值税销项/附加/印花税（小规模参考、仅声明） | `bank_statement_unique`/`bank_receipt_unique`/`oa_paid_unique` |
| `property_service.json` | `property_service` | 7（+2203） | 物业费 2400.00、收款 2000.00 | 电梯维修 600.00×6、物业保险 1200.00×12 | 增值税销项/附加/印花税 | `bank_statement_unique`/`bank_receipt_unique`/`chuguan_receipt_unique` |
| `advertising_service.json` | `advertising_service` | 7（+2203） | 广告收入 3000.00、收款 2500.00 | 媒体租赁 2400.00×12、制作保险 1200.00×12 | 增值税销项/文化事业费/附加/印花税（一般纳税人参考） | `bank_statement_unique`/`bank_receipt_unique`/`oa_approval_unique` |
| `hospital_group.json` | `hospital_group` | 8（+1601/2241） | 医疗收入 5000.00、收款 4500.00 | 设备维修 1200.00×12、医疗保险 2400.00×12 | 增值税销项/附加/印花税 | `bank_statement_unique`/`oa_approval_unique`/`oa_paid_unique` |

> 注：税种口径段仅保存“税种/纳税人类型/引用政策库最新有效条目”的声明，不包含任何具体税率、文号或税额计算；税种实际税率与申报计算仍只由经确认的政策库条目及既有确定性引擎给出，模型不参与。

## 3. 版本化与治理

- 模板包状态机（DB 触发器强制）：`draft → submitted → published | rejected`；`published → superseded`（发布新版本时旧版本自动替代）。草稿/待评审/发布后内容不可变（`CHECK` 与 content 守卫触发器）；发布/驳回后不可再改；删除被禁止（只允许通过新版本替代）。状态、身份与评审分离由 `industry_template_packs_guard()`（SQLite 触发器 + PostgreSQL 函数）约束；同一 `(firm_id, template_key)` 版本号唯一，同一 `template_key` 仅一个已发布版本。
- 服务层（`IndustryTemplateService`）：
  - `create_pack`：要求事务所管理者（`AccessControl.require_manager`），版本号自动取该 `template_key` 最大版本 +1（草稿重名不受理），计算 canonical JSON 的 SHA-256；
  - `submit_pack`：草稿→待评审，需 `expected_version`；
  - `review_pack`：需管理者、非创建人（`行业模板包评审必须由另一名事务所管理员完成`）、`expected_version`；`publish` 时将同 firm 同 key 的原 published 置 `superseded`，`reject` 保留历史；
  - `get_pack`/`list_packs`：firm 范围读取。
- 模板包应用（`industry_template_applications`）状态机：`validated → prepared → confirmed → pilot_passed → completed`；`pilot_passed → blocked`（权威切换被前置检查阻断），`blocked → completed`；`blocked` 可重复尝试。应用记录绑定 `company_id`/`book_id`、`pack_id`、`template_key`/`pack_version`/`pack_sha256`、幂等键（每账套唯一）。创建人、准备人、确认人分离由服务校验 + DB 触发器双重保障（确认人不能是创建人/准备人）。
- 复制流程阶段：
  1. **创建应用（脱敏/合成验证）** `create_application`：管理者 + 账套 `manage`；验证发布包存在、账套期间开放、尚无期初包、尚未绑定正式期初、账户/计提编码不冲突；写入 `validation_json`（全部检查项、科目/岗位/计提数量、试算平衡校验），状态 `validated`。此阶段**不写任何账套数据**。
  2. **准备（真实复制入口）** `prepare_application`：管理者；经 `OpeningService` 创建正式政策、创建模板科目、创建期初包、导入期初版本并 `validate_version`/`submit_version`；经 `AccrualLedgerService.create_dictionary` + `change_dictionary_status("activate")` 激活计提字典（生效期间对齐账套期间）；经 `DocumentVoucherRoleService`/`PaymentRoleService`/`DutyRoleService` 向该账套基础角色匹配的成员授予模板岗位（无匹配成员的授权会阻断并给出原因）；状态 `prepared`。此阶段**不批准政策、不批准/冻结期初、不绑定期初**。
  3. **确认落地** `confirm_application`：另一名事务所管理者（非创建人且非准备人）；调用 `approve_policy`、`approve_version`、`freeze_version` 与 `PostingService.bind_opening`；状态 `confirmed`，记录绑定 id。
  4. **试点计划/核对（小批量并跑）** `pilot_plan` 只返回由模板生成的单据草稿载荷（带 `[业模试点 <app-id8>]` 摘要标记与合成金额）；测试中用制单人创建→提交→另一人复核→申请凭证→复核入账；`verify_pilot` 校验带标记的试点单据均已批准、凭证均已过账、制单/复核/凭证复核彼此分人、试算借贷平衡；通过后状态 `pilot_passed`。
  5. **账务权威切换** `switch_authority`：管理者；读取 `TplusService.get_authority`；若目标即当前权威则标记 `already_current`；否则调用真实 `TplusService.switch_authority`（`confirmed=True`、当前版本、原因）；若 `AccountingError` 发生（前置检查/停用 T+ 的 D5 月度对账门阻断）则状态 `blocked` 并记录原始错误信息，**不伪造成功**；成功后记录切换结果并 `completed`。
- 全部动作写统一 `audit_events`（`industry_template.pack.*`、`industry_template.application.*`）。

## 4. 金样与验证（4 业态 × 同一代码）

- 测试文件：`nexus_backend/tests/test_g1_industry_templates.py`（14 个用例）：
  - `test_industry_template_directory_has_at_least_two_industries`：目录至少 2 个业态，每个 `config` 通过 `TemplateConfig` 且 `industry_code` 与文件名一致；
  - `test_every_industry_config_uses_the_same_template_contract[4 参数]`：4 个业态统一契约、7 类配置段均存在且为合成分类；
  - `test_template_config_rejects_unknown_reference_and_desensitized_without_authorization`：拒绝未定义科目引用、脱敏无授权引用；
  - `test_pack_requires_independent_review_and_new_version_supersedes_old`：同一管理者评审被拒（409）、另一名管理者发布成功、v2 发布后 v1 变 `superseded` 且内容不可变、v1 应用仍按 `pack_sha256` 校验、非管理者/另一事务所 403/404；
  - `test_verified_application_and_roles_are_scoped`：应用创建要求 `manage`（只读/跨公司 403/404）、重复幂等键返回 `replayed=True`、账套已绑定/编码冲突被拒、只读成员不能创建/准备/确认；
  - `test_industry_template_runs_same_code_path[4 业态]`：4 个业态分别以 `external`/`ours` 目标权威完整跑通 `publish → validate → prepare → confirm → pilot chain → verify → switch → completed`；断言政策、科目（含辅助核算要求）、期初绑定、计提字典与激活、三类岗位实际授予、试点单据/凭证、试算平衡、`completed` 状态与切换结果；
  - `test_switch_blocked_is_recorded_without_faking_success`：先把公司权威切到 `external`，再以 `ours` 为目标的切换因缺 D5 月度对账签认被 `TplusService` 拒绝（409），应用记录 `blocked`、`blocked_reason` 非空、`authority_switch.switched=False`、公司权威仍为 `external`；
  - `test_industry_template_http_routes_are_wired`：真实 `create_app(seed=True)` + `local_client`，GET/POST `/api/industry-templates/packs` 与 GET 详情/应用列表接线可用、响应契约与哈希一致。
- 实际命令与结果（项目 `.venv` Python 3.14.1）：
  - `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_g1_industry_templates.py -q` → **14 passed**（51.49s，1 个既有 starlette TestClient 弃用警告）；
  - `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_ag00_migration_idempotency.py -q` → **16 passed**（13.43s）；
  - `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_p1_01_document_chain.py nexus_backend/tests/test_p1_02_document_vouchers.py nexus_backend/tests/test_p1_03_document_evidence_roles.py nexus_backend/tests/test_b7_duty_roles.py nexus_backend/tests/test_b11_document_type_contract.py nexus_backend/tests/test_opening_service.py nexus_backend/tests/test_opening_api.py -q` → **43 passed**（125.95s）；
  - 更新 `migration-review.json` 后：`.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_release_candidate.py nexus_backend/tests/test_release_gate.py nexus_backend/tests/test_qs01_migration_integrity.py nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py -q` → **157 passed**（78.86s）；
  - `.venv\Scripts\python.exe -m ruff check nexus_backend/app/industry_templates nexus_backend/tests/test_g1_industry_templates.py nexus_backend/app/main.py` → All checks passed；
  - `.venv\Scripts\python.exe scripts/check_migration_idempotency.py` → 退出 0（静态扫描；日志中 350–357 的 `dynamic_ddl` 提示需真实 PostgreSQL 重放专项检查，与既有约定一致）；
  - 未新增/改动前端代码，未运行浏览器 e2e（G1 为配置/服务/迁移范围的行业模板包；未把规划功能伪装为已实现）。

## 5. 迁移与候选指纹

- 新增前向迁移（未修改任何历史迁移或校验和）：
  - `nexus_backend/migrations/sqlite/263_industry_template_packs.sql`（sha256 `95d88f4d50f64f16ae6fd002efd515861df2911156a4292afb91b955bc08ccfc`）：新表 `industry_template_packs`、`industry_template_applications`、索引与守卫触发器（仅增不改）；兼容头 `-- compatibility: incremental`；
  - `nexus_backend/migrations/postgres/357_industry_template_packs.sql`（sha256 `7a20dc7aa1458165b061e0d9d8a4872baf336f365ca78658a28e7d2719810038`）：同样的 `accounting.industry_template_*` 表、CHECK、守卫函数/触发器、强制 RLS 租户策略（firm 级读 `firm_id=actor_firm()`，写 `firm_id=actor_firm() AND firm_manager(actor_firm())`；应用表读含 `company_visible(company_id)`，写含 `firm_manager`）、`company_write_table_guard` 公司写入门控与最小权限 `GRANT SELECT,INSERT,UPDATE TO accounting_app` / 收回 PUBLIC 等；
  - 迁移结构/兼容/幂等静态检查通过（16 passed）；PG 迁移的 `DO/EXECUTE` 动态 RLS 块按既有规则需真实 PG16/17 重放验证。
- 候选指纹（2026-12-16 收尾复算，未提交、`worktree_clean=false`；受并行改动影响，快照值）：
  - HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`；
  - source：`2991` 文件 / `271a1a38e34438cc660eaa5838ac8aa05260c449a266d5f4c5ff892c89e4541c`（G1 新增模块/配置/迁移/测试/文档并登记 `CURRENT_ACCEPTANCE.md` 前后的收尾快照，受并行改动影响；此前的中间快照为 `2991` 文件 / `2826be31002ebe2517b952ac4f9eb527a7bdf6885f62e9ee829ccff1cd078057`）；migration：`606` 文件 / `ecc51c09cc4b6798d810e3486730b2a56d0c5636df82625ec5d4eff6426d176f`（262 SQLite + 344 PostgreSQL）。
- `deploy/release/migration-review.json` 已按新迁移指纹同步：`status = pending_postgres_apply`、`candidate_migration_sha256 = ecc51c09…`；604 文件旧候选（`77f150f5…`）作为上一轮记录，A1 的旧 570 文件 PG16/17 实跑证据（`a7a68b7b…`）仍仅作 stale boundary，**不覆盖**新增的 SQLite 263 / PostgreSQL 357；未手改任何回执为 `verified`。`scripts/release_gate.verify_migration(...)` 因 `status != verified` 按设计阻断（`migration review has not passed`）。
- `scripts/check_release_candidate.py` 未伪造同候选 PG16/17 证据目录；存在 `PG evidence directory is missing or symbolic` 一类按设计阻塞（与既有候选同口径）。

## 6. 剩余阻塞与边界

1. **真实 PG16/17 重放**：当前候选 606 文件 / `ecc51c09…`（含 SQLite 263 / PostgreSQL 357）尚未在独立 PG16/17 实例实跑（含 344 个 forward 迁移、基线升级、RLS/触发器/公司写门与动态 DDL 校验）；`migration-review.json` 保持 `pending_postgres_apply`，`release_gate.verify_migration` 继续阻断。
2. **远端 CI、P01 恢复、release-build、controlled-release-plan 与人工批准**未取得/未执行；未授权 commit/push/deploy，工作区改动均未提交。
3. **真实客户数据/授权**：`docs/pilot/A4_CLIENT_DATA_AUTHORIZATION_BASELINE.md` 中客户资料与授权仍 `待客户输入`；本次 4 个业态模板均为合成配置（`data_classification=synthetic`），未使用真实客户配置或真实政策文号/税率。
4. **模板与既有引擎的边界**：模板中的 `reconciliation_rules` 为声明式配置（字段引用既有引擎），不在本项内新建对账/税额计算引擎；税种口径只声明引用政策库条目，不落具体税率/文号；模型/自动审批/自动过账均未介入（试点单据仍须人工制单→独立复核→凭证复核）。
5. **G1 未新增前端页面**：模板包服务与 HTTP API 已提供（14 用例含 HTTP 接线）；行业模板运营界面如需要，作为后续界面工作包单独评估。
6. **D5 依赖**：`external→ours` 切换受 D5 月度对账签认门阻断，已在 `test_switch_blocked_is_recorded_without_faking_success` 中如实记录为 `blocked`；未绕过 D5 门禁。
