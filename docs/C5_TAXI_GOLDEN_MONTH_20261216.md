<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# C5 出租车业务链端到端金样例（合成完整月 2026-10）

> 全部数据为**合成/虚构**（客户、供应商、账号、人员均为虚构名称），仅用于回归与格式说明；不代表任何真实客户、不作客户验收、不作真实申报或入账依据。未使用真实客户数据、生产凭据或真实外部通道；未绕过独立复核与岗位授权；未手工插入单据/凭证/台账记录（全部经既有服务 API 及单据状态机产生）。

## 1. 范围与结论

- 工作包：C5「出租车业务链端到端金样例」，依赖 B6–B11、C1–C4，整合 B1–B3 台账（欠费结算单、付款台账、计提摊销）与 C2–C4 连接器业务联动，形成可重复执行的完整月金样例。
- 交付：`nexus_backend/tests/taxi_golden_sample.py`（共享运行器 `run_golden`，创建全新 SQLite 库并走真实服务/HTTP 权限边界）、`scripts/taxi_golden_sample.py`（CLI，写出确定性金样例 JSON）、`nexus_backend/tests/test_c5_taxi_golden_month.py`（6 个测试）、`docs/pilot/templates/taxi_golden_2026-10.json`（金样例模板，schema `nexus.taxi.golden/1`，`synthetic: true`）。
- 结论：合成出租车公司 2026-10 完整月跑通「出管合同/应收/实收 + 银行流水/回单 + OA 审批/已付款 → 付款台账 → 收入确认 / 收款结算 / 欠费结算（账龄）/ 付款台账单据与付款指令 / 计提摊销 → 独立复核 → 凭证生成与复核入账 → 试算平衡与正式报表（validate + 独立 review）」；金额逐分核对一致、重复导入不重复入账、跨公司/跨事务所隔离、权限矩阵（403/404）符合既有职责分离；无迁移改动。

### 500 字以内摘要（试点金样例）

> 合成出租车有限公司 2026-10（期初全零，6 科目正规期初绑定）。出管导入合同 1 份 1,600.00、应收 2 张 800.00（含 1 行金额更正失败恢复）、实收 2 张 720.00；银行流水 4 行（收 720.00 / 支 200.00，净 52,000 分），回单 2 张精确匹配；OA 审批 2 张、已付款 2 张共 200.00，重复导入 2 行全部去重不重复入账。经制单→独立复核→凭证申请→复核入账形成 6 张单据 6 张凭证：收入确认 800.00（借 1122 贷 6001）、收款结算 720.00（借 1002 贷 1122）、欠费结算 80.00（1_30 账龄，借 1122 贷 6001）、付款台账 120.00 与 80.00（借 6602 贷 1002，付款指令由制单申请、独立复核批准）、保险计提摊销 100.00（300.00/3 期，借 6602 贷 2202）。试算平衡借贷各 1,900.00；报表 formal/reviewed：收入 880.00、费用 300.00、利润 580.00、经营现金流 520.00、期末现金 520.00，勾稽全通过，资产 680.00 = 负债 100.00 + 权益/未结转利润 580.00。另有 6 类越权（403）与 2 类跨账套/跨事务所（404）拒绝断言。合成样例，非客户基线。

## 2. 合成场景（可复现）

- 事务所：`合成出租车金样事务所`；公司：`合成出租车有限公司`（另建同事务所第二家公司账套用于隔离）；账套期间 `2026-10`；6 科目（1002 银行存款、1122 应收账款、2202 应付账款、2221 应交税费、6001 主营业务收入、6602 管理费用）全零期初经 `OpeningService` 导入/校验/提交/复核批准/冻结并由 `PostingService.bind_opening` 绑定。
- 账号与岗位（均为虚构）：
  - `taxi-owner`：事务所 owner，账套 manager；
  - `taxi-maker`：operator + 账套 editor，授予 `voucher_maker`；
  - `taxi-reviewer`：reviewer + 账套 reviewer，授予 `voucher_reviewer`；
  - `taxi-cashier`：operator + 账套 viewer，授予 `cashier`（付款指令制单）；
  - `taxi-viewer`：operator + 账套 viewer（只读）；
  - `taxi-outsider`：另一事务所 owner（跨事务所/跨账套 404 校验）。
- 连接器导入（C1–C4 统一通道，CSV 合成内容，`ConnectorService.create_import`）：
  - `chuguan_contract`：1 条（HT-2026-001，1,600.00）；
  - `chuguan_receivable`：2 条（YS-202610-001 500.00；YS-202610-002 初始坏行金额 `abc`，第一次导入 `partial`，经 `retry_error(corrections={"amount": "300.00"})` 更正后 `accepted_rows=2`，恢复不丢行、不重行）；
  - `chuguan_receipt`：2 条（SK-202610-001 500.00 对应 BANK-STMT-001；SK-202610-002 220.00 对应 BANK-STMT-002）；
  - `bank_statement`：4 行（账号 622200001234；STMT-001 收 500.00、STMT-002 收 220.00、STMT-003 支 120.00 合成维修厂、STMT-004 支 80.00 合成保险公司）；
  - `bank_receipt`：2 行（同账号/流水号/日期/方向/金额/对方户名），五字段精确唯一匹配 2 条 `connector_bank_matches`（仅登记匹配关系，不代替核销复核，不自动过账）；
  - `weaver_oa_approval`：2 条（SP-202610-001 120.00 已通过；SP-202610-002 80.00 已通过）；
  - `weaver_oa_paid`：2 条（FK-202610-001 关联 SP-202610-001，2026-10-18，6602/1002，120.00；FK-202610-002 关联 SP-202610-002，2026-10-22，6602/1002，80.00）；
  - 相同内容的 OA 已付款 CSV 用新幂等键**重复导入**：`duplicate_rows=2`，`payment_ledger_entries` 仍 2 条，不重复入账。

## 3. 完整月单据链（制单/复核为不同账号，全部经状态机）

| # | 单据号 | 类型 | 日期 | 金额（分） | 行（借/贷） | 凭证号 | 说明 |
|---|---|---|---|---|---|---|---|
| 1 | 记-202610-0001 | 收入确认单 `income_confirmation` | 2026-10-15 | 80000 | 借 1122 应收账款 80000 / 贷 6001 主营业务收入 80000 | 记字1号 | taxi-maker 创建提交 → taxi-reviewer 复核批准 → maker 申请凭证 → reviewer 复核入账 |
| 2 | 记-202610-0002 | 收款结算单 `receipt_settlement` | 2026-10-20 | 72000 | 借 1002 银行存款 72000 / 贷 1122 应收账款 72000 | 记字2号 | 同上，独立复核 |
| 3 | 记-202610-0003 | 欠费结算单 `arrears_settlement` | 2026-10-15 | 8000 | 借 1122 应收账款 8000 / 贷 6001 主营业务收入 8000 | 记字3号 | 子账事项：合成出租车客户甲（CUST-TAXI-A），原日期 2026-08-15，到期 2026-09-15，as_of 2026-10-15 → 账龄桶 1_30；同上复核 |
| 4 | 记-202610-0004 | 付款台账单据 `payment_ledger`（OA FK-202610-001） | 2026-10-18 | 12000 | 借 6602 管理费用 12000 / 贷 1002 银行存款 12000 | 记字4号 | OA 已付款 → 付款台账 → 生成付款台账单据 → 复核 → 凭证；另由 taxi-cashier 基于已批准单据创建付款指令（pending_approval）→ taxi-reviewer 独立批准（approved，制单/审批分离） |
| 5 | 记-202610-0005 | 付款台账单据 `payment_ledger`（OA FK-202610-002） | 2026-10-22 | 8000 | 借 6602 管理费用 8000 / 贷 1002 银行存款 8000 | 记字5号 | 同上，付款指令同样经独立批准 |
| 6 | 记-202610-0006 | 计提摊销单据 `accrual_amortization` | 2026-10-31 | 10000 | 借 6602 管理费用 10000 / 贷 2202 应付账款 10000 | 记字6号 | 保险摊销字典 300.00 / 3 期（2026-10..2026-12，直线，尾差归末期），启用→生成计划→按 2026-10 计划生成单据（30000 分分 3 期为 10000+10000+10000）→复核→凭证 |

- 每张单据均经历 `created → submitted → approved → 生成凭证（pending）→ 复核入账（posted）`，事件与凭证行在 `run_golden()` 返回的 `documents` 中逐分记录（含单号、摘要、amount_cents、凭证 `voucher_no`、借贷行与金额）。
- 岗位授权通过既有 `DocumentVoucherRoleService.grant` 与 `PaymentRoleService.grant`（含 grant 理由）；未绕过独立复核：单据批准人 ≠ 制单人，凭证复核人 ≠ 凭证制单人，付款指令审批人 ≠ 创建人。

## 4. 逐分核对结果（金样例模板 `docs/pilot/templates/taxi_golden_2026-10.json`）

- 试算平衡（`trial_balance`）：1002 借 52000；1122 借 16000；2202 贷 10000；6001 贷 88000；6602 借 30000；合计借 190000 = 贷 190000（2221 全零，不在非零行中）。
- 未结转利润 = 88000 − 30000 = 58000；资产 = 52000 + 16000 = 68000；负债 + 权益 + 未结转利润 = 10000 + 0 + 58000 = 68000，平衡。
- 报表（`ReportService.create` → `validate` → `review`，由 taxi-reviewer 独立复核）：`mode=formal`、`status=reviewed`、收入 88000、费用 30000、利润 58000、经营现金流 52000、期末现金 52000、三项勾稽检查 `True`、未分类现金 0。
- 连接器：合同 1 条 160000；应收 2 条 80000（更正行 1）；实收 2 条 72000；银行流水 4 条（流入 72000 / 流出 20000 / 净 52000）；回单精确匹配 2；OA 审批 2；OA 已付款 2（重复导入 2 行去重）；第二家公司 OA 已付款记录 0、单据 0。
- 单据 6 张合计 190000 分（80000+72000+8000+12000+8000+10000），与试算发生额一致。

## 5. 权限矩阵与隔离（`test_payment_orders_and_permission_matrix` 等断言）

| 场景 | 期望 | 实际 |
|---|---|---|
| 只读 viewer 创建单据 | 403 | 403 |
| 制单人 taxi-maker 自批自己的单据 | 403 | 403 |
| 制单人 taxi-maker 复核自己申请的凭证 | 403 | 403 |
| 只读 viewer 创建付款指令 | 403 | 403 |
| 出纳 taxi-cashier 批准付款指令（无复核权限） | 403 | 403 |
| taxi-maker 访问同事务所第二家公司账套的单据 | 404 | 404 |
| 另一事务所 taxi-outsider 访问本公司账套单据 | 404 | 404 |

全部断言为真实服务层/HTTP 权限（`AccessControl`）拒绝，未使用 mock。

## 6. 验证命令与真实结果（2026-12-16，项目 `.venv` Python）

| 检查 | 命令 | 结果 |
|---|---|---|
| C5 测试 | `.\.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_c5_taxi_golden_month.py -q -p no:cacheprovider` | **6 passed**（72.11s） |
| 金样例 CLI 与确定性 | `.\.venv\Scripts\python.exe scripts\taxi_golden_sample.py`（重跑前后 SHA-256 对比） | 退出 0；输出「6 张单据、6 张凭证、试算平衡 190000 = 190000 分、报表 reviewed/formal、利润 58000 分」；金样例文件 SHA-256 `F528621BB97CAEBAF6C9C35955DB1C02F7E78A3B14B5C00755E5A290C66117DD`，重跑前后一致 |
| 相关旧回归 | `.\.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_p1_01_document_chain.py nexus_backend/tests/test_p1_02_document_vouchers.py nexus_backend/tests/test_p1_03_document_evidence_roles.py nexus_backend/tests/test_b1_b2_b3_ledgers.py nexus_backend/tests/test_c1_connectors.py nexus_backend/tests/test_c2c4_connectors_business.py nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_qs01_migration_integrity.py nexus_backend/tests/test_migration_idempotency_ledger.py nexus_backend/tests/test_migration_idempotency_scanner.py nexus_backend/tests/test_ag00_migrate_status.py -q` | **104 passed**（162.41s，1 warning） |
| ruff | `.\.venv\Scripts\python.exe -m ruff check nexus_backend/tests/taxi_golden_sample.py nexus_backend/tests/test_c5_taxi_golden_month.py scripts/taxi_golden_sample.py` | All checks passed! |

说明（阻塞与恢复过程，如实记录）：C5 首次运行期间，并行任务 t16（C7/C8）正在写入 `nexus_backend/migrations/sqlite/254_automation_tasks.sql`，导致全新 SQLite 库在迁移 254 报 `error in trigger exception_pool_events_insert_guard: no such table: main.exception_pool_items`（max applied 253）、以及 `app/automation/service.py` 的 `DocumentCreate` 导入错误，令新建库测试与 `app.main` 导入暂时失败；已通知 agent-platform 并跟踪修复（其补 DROP/RECREATE 外部触发器、修正导入）。修复后 C5 6 passed、旧回归 104 passed。本 C5 未修改任何迁移、未改 254/348 或历史迁移。

## 7. 迁移与候选指纹

- C5 本身**未新增或修改任何迁移**；当前工作区候选（2026-12-16 收尾复算，`scripts/release_candidate.py` 的 `candidate_fingerprint()`，含并行 t16 新增 SQLite 254 / PostgreSQL 348）：
  - HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`（未提交）
  - source：2865 文件 / `8df9a1fdafc04f1178091acc3bccf9b660d3acce64d053ca11d2cdfa96f8ff9d`（收尾复算快照；受并行 t16 新增测试影响，以仓库脚本复算为准）
  - migration：588 文件 / `839cc5503d1c09aaf73f098297754f5da0ec14381346946f98252c999e3787a3`
  - `worktree_clean=false`
- `deploy/release/migration-review.json`：读取为 `status=pending_postgres_apply`，`candidate_migration_sha256=bd4dec87768ca11d1a2a530575bc4027672e467a0a57162440ddef9ad4980f22`（对应 586 文件候选，尚未包含并行 t16 的 SQLite 254 / PostgreSQL 348），由 t16 按其收尾同步当前 588 文件候选并保持 `pending_postgres_apply`；C5 未改动该文件、未手改回执。A1 的 PG16/17 证据仅覆盖旧 570 文件候选，**不能**覆盖当前 588 文件候选，因此迁移复核保持 pending，不标 verified。
- 未执行 `check_release_candidate.py` 的发布技术门禁（缺同候选 N02/N03 PG16/17 证据等）；候选指纹以本文件 §6/§7 与 `docs/CURRENT_ACCEPTANCE.md` 为准。C5 未改前端源码；收尾时复跑 `npx tsc --noEmit -p tsconfig.json`、`npx eslint src`、`npm run build` 均通过（exit 0，build 4.51s），C5 变更仅涉及测试、脚本、模板与文档。

## 8. 改动文件

- 新增：`nexus_backend/tests/taxi_golden_sample.py`
- 新增：`scripts/taxi_golden_sample.py`
- 新增：`nexus_backend/tests/test_c5_taxi_golden_month.py`
- 新增：`docs/pilot/templates/taxi_golden_2026-10.json`
- 新增：`docs/C5_TAXI_GOLDEN_MONTH_20261216.md`（本文件）
- 更新：`docs/pilot/A4_CLIENT_DATA_AUTHORIZATION_BASELINE.md`（合成样例与金样例现状：C5 产出与复现命令）
- 更新：`docs/CURRENT_ACCEPTANCE.md`（新增 C5 行并更新 A4 行金样例状态）

## 9. 剩余边界与阻塞

- 金样例为**合成**，不替代客户真实数据或客户验收；真实出管/银行/OA/T+ 脱敏样例、真实 T+ 期初与凭证余额、授权与测试凭据仍待客户输入（见 A4 清单）。
- G1 多业态行业模板包（至少两个业态同一代码与配置）尚未完成（依赖 F4/F 系列），待 G1 复用本金样例。
- 当前候选 SQLite 254 / PostgreSQL 348 尚未在真实 PG16/17 实跑；`migration-review.json` 保持 `pending_postgres_apply`，待迁移负责人按流程同步；同候选远端 CI、恢复/构建证据、发布计划与人工批准均未具备；未授权 commit/push/deploy。
- C3 自动核销与应收应付核销流未对接（部分完成边界），C5 未声称该链路已自动核销。
