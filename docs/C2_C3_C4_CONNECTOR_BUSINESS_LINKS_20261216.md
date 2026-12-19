<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# C2–C4 连接器业务联动：出管模板/API 适配、银行流水回单与泛微 OA 导入验收（2026-12-16）

## 1. 范围与实现方式

本项在 C1 连接器底座（模板登记 + 本地 CSV 解析 + 行级回执 + 错误池）之上补齐三类业务通道的真实业务联动：接受行在**同一导入事务**内写入既有业务引擎（付款台账、银行流水行、银行回单匹配、异常池）并登记 `connector_record_links` 追溯；不连接任何真实外部系统、不发起外部网络请求、不使用真实客户数据/生产凭据、不伪造接口回执；导入数据不自动审批、不生成凭证、不自动关闭异常。C3 补充：精确匹配的"回单—流水"关系**不自动核销**，需复核权限人工确认后复用既有 `SubledgerService.match_bank_line` 绑定正式凭证的银行/现金分录（见 1.1）。

### 后端（`nexus_backend/app/connectors/`）

- `adapters.py`：新增 9 个通道适配器（统一 `ConnectorAdapter` 契约，渠道数由 2 扩为 11）：
  - **C2 出管**：`chuguan_contract`（出管合同：合同编号/客户名称/合同名称/签订日期/开始日期/结束日期/合同金额/合同状态）、`chuguan_receivable`（出管应收：应收单号/合同编号/客户名称/应收日期/到期日期/应收金额/收款状态）、`chuguan_receipt`（出管实收：收款单号/应收单号/合同编号/客户名称/收款日期/收款金额/银行流水号/收款方式）、`chuguan_settlement`（出管结算：结算单号/合同编号/客户名称/结算日期/结算金额/发票号码）、`chuguan_payment`（出管付款台账：付款单号/供应商/供应商编码/收款账户/付款金额/付款日期/发票状态/发票号码/发票金额/预算编码/预算金额/核算科目/对方科目/来源链接）。
  - **C3 银行**：`bank_statement`（银行流水：账号/流水号/交易日期/收付方向/发生金额/余额/对方户名/摘要）、`bank_receipt`（银行回单：账号/流水号/交易日期/收付方向/回单金额/对方户名/回单编号）。
  - **C4 泛微 OA**：`weaver_oa_paid`（已付款清单，增加审批单号字段）、`weaver_oa_approval`（审批结果：审批单号/申请人/部门/审批金额/提交日期/审批日期/审批状态/事由）。
  - 外部键：出管/付款台账按业务单号（付款台账含来源+单号），银行流水/回单按 `账号|流水号`（按银行/账号/日期防重）；日期存在性、金额分位、方向/状态枚举逐行校验，非法行进入错误行回执（`rejected`）而不是静默丢弃。
- `business.py`（新增）：业务联动核心 `apply_record()`，在同一连接/事务内执行，不嵌套其他服务的事务：
  - **C2 出管**：合同/应收/实收/结算登记为 `connector_records` 并在 `connector_record_links` 记录关联（`engine=contract_register / receivable_register`，`entity_type=connector_record`）；应收/实收/结算的合同号或应收单号必须在已登记记录中找到，找不到进入来源校验异常（`source_missing`）并入异常池；若指定账套，按外部键查找既有 `subledger_items` 记录关联（`engine=subledger`，`status=linked/unlinked`，只做查找关联，不自动新增子账）。
  - **C2/C4 付款台账**：出管付款台账与泛微 OA 已付款清单写入既有 `payment_ledger_entries`（复用 `documents/payment_ledger.py` 的 `_dedupe_key` 查重；`source_type=oa_paid_list`，`source_ref=<channel>:<付款单号>`，`oa_snapshot_id=connector:<记录ID>`），并写 `ledger_audit_events(action=imported)`；缺少核算/对方科目、已核验发票金额与付款金额不一致、疑似重复付款（关联既有记录 `duplicate_of`）均标记 `status=exception` 并生成异常池项；未指定账套则整行拒绝。泛微 OA 已付款清单额外校验审批单号：缺审批单号、审批结果未导入、审批状态非 `approved` 均进入 `approval_missing`；审批金额与付款金额不一致进入 `amount_mismatch`；**没有审批不得视为已批准**，审批通过且金额一致时台账仍只标记 `imported`，不生成单据/付款指令/凭证。
  - **C3 银行流水**：校验账套 `review` 权限与交易日期所属期间（`book.period`）；通过后插入/复用 `bank_statement_lines`（`external_ref=账号|流水号`、`status=unmatched`、`description=对方户名 流水号`），已存在则复用不重复落库；`external_ref` 相同防重。
  - **C3 银行回单**：把回单转为 `treasury.receipt_matcher.Receipt`，对账套内未匹配流水行调用 `receipt_matcher.match`，**仅五字段（账号/流水号/交易日/金额/对方户名）全部相等且唯一**时自动登记 `connector_bank_matches(status=matched)`（只登记匹配关系，不做核销入账；流水行保持 `unmatched`，核销需人工确认，见 1.1）；无候选/歧义/字段不完整一律 `status=manual` 并生成异常池项（类别按 `no_candidate→source_missing`、`ambiguous→other`、字段不完整→`incomplete`），不猜测、不自动核销。
  - **后到流水重试**：每次银行流水导入成功后执行 `retry_pending_matches`，把此前 `manual` 的回单按相同精确规则重算；仅精确唯一匹配转 `matched`，同时向异常池项追加评论（异常项仍保持开启，需人工确认），并在 `connector_record_links` 追加历史关联。
  - **异常池联动**：`ensure_pool_item` 在 `exception_pool_items` 以确定性去重键 `connector:<company_id>:<channel>:<sha1(external_key)[:24]>`（`pool_dedup_key`）登记或复用异常项，来源类型 `manual`/来源引用为通道外部键，写入 `exception_pool_sources` 与 `exception_pool_events`（只追加）；不删除证据、不静默关闭。`connector_errors.exception_item_id` 关联对应异常池项；错误重试成功后异常行解决，异常池项由责任人按既有异常池流程处理。
  - **导入任务模式**：`connector_imports` 绑定 `book_id`、`sync_mode`（`incremental` 日增量 / `full` 月末全量）与 `summary_json`；`full` 模式把本次接受行的来源键集合与上一次全量任务对比，在 `summary_json` 记录 `current_key_count`/`added_count`/`missing_count` 及新增/缺失键列表（缺失只列出供人工核对，不删除、不修改历史记录）；相同幂等键/相同文件指纹重复导入不重复登记（`connector_records` 按账套+通道+外部键唯一），重复行保留 `duplicate` 回执与关联说明。
- `service.py`：`create_import` 支持 `book_id` / `sync_mode`；`_execute_import` 逐行回执后对接受行调用 `apply_record`、`_persist_links` 写 `connector_record_links`，业务联动不通过的接受行由 `ensure_pool_item` 生成异常池项并回填链接；错误行 `exception_item_id` 关联异常项；新增 `list_records`（支持通道/来源键/账套/状态筛选）与 `list_bank_matches`（支持匹配状态筛选）；`overview` 增加业务登记/异常池/匹配统计，异常率口径保持固定（`rejected/(accepted+duplicate+rejected)`，分母为 0 时返回 `null` 并显示"—"）；错误重试（`retry_error`）对更正后的行重新校验并重新执行业务联动，失败保留原错误与尝试历史、不删除原始行；所有动作写 `connector_audit_events` 只追加审计。
  - 权限与隔离：导入/错误处理/通道更新要求公司管理或账套 `edit` 权限（`_can_manage`），银行流水落库另校验账套 `review`；查询按公司/账套作用域过滤，跨公司/跨账套不可见。
- `router.py`：新增 `GET /api/connectors/records`（业务登记记录，可按通道/来源键/账套/状态筛选）、`GET /api/connectors/bank-matches`（银行回单匹配关系，可按状态筛选）与 `POST /api/connectors/bank-matches/{match_id}/confirm-writeoff`（复核权限人工确认核销，见 1.1）。
- `models.py`：`CHANNELS` 扩展 11 通道与中文标签；新增 `SYNC_MODES`（`incremental` 日增量 / `full` 月末全量）及响应/请求模型字段（`book_id`、`sync_mode`）。
- 路由与业务引擎复用：`access.AccessControl` 权限、`treasury.receipt_matcher` 精确匹配、`SubledgerService.match_bank_line` 银行对账绑定、`bank_statement_lines`、`payment_ledger_entries` + `ledger_audit_events`、`subledger_items`、`exception_pool_items/sources/events` 均为既有实现，未重造任务系统或业务状态机。

### 1.1 C3 补充（复核后修复）：人工确认核销桥接与未完成边界

复核指出原实现只登记匹配关系、未对接既有核销流程。现补充：

- `ConnectorService.confirm_bank_writeoff(actor, match_id, BankWriteoffConfirm(voucher_line_id, note))`（`POST /api/connectors/bank-matches/{match_id}/confirm-writeoff`）：
  - 仅对 `status=matched`（五字段精确唯一匹配）的匹配关系开放；`manual`（模糊/无候选）一律 409 拒绝，继续在异常池人工处理。
  - 必须有该账套 `review` 复核权限（`access.book(..., "review")`，制单/编辑权限 403）；仅允许绑定同一账套、已过账凭证中的银行/现金分录（`1001`/`1002` 开头）、金额一致且未被其他流水行使用的凭证分录。
  - 实际核销动作**复用既有 `SubledgerService.match_bank_line`**：把 `bank_statement_lines.status` 从 `unmatched` 置为 `matched` 并写入 `matched_voucher_line_id`，不新增第二套核销逻辑；不自动生成凭证、不自动过账、不跳过复核。
  - 追加只增的 `connector_record_links(engine=subledger, entity_type=bank_statement_line, status=matched, entity_id=<流水行ID>, record_id=<回单记录ID>)` 与 `connector_audit_events(action=bank_writeoff.confirmed)`；若该匹配由异常池项转来，向异常项追加评论但异常项保持 `open`，仍需按异常池流程人工处理。
  - 幂等：同一匹配重复确认同一凭证分录返回 `idempotent=true` 且不重复写关联/审计；改绑其他凭证分录 409；凭证分录被其他流水行占用或金额/科目不符 409/422。
- `GET /api/connectors/bank-matches` 返回 `writeoff_confirmed` 与 `writeoff`（关联的分录/备注/确认人与时间）。
- **未完成/边界（如实记录）**：
  - 仍未对接 `settlements` 结算核销流程与 `subledger_allocations` 应收应付核销：这些流程依赖正式 `sources`/草稿单据/凭证、往来单位主数据与定金核销计划，连接器原始流水行不在其数据模型中；在"导入不自动生成凭证/不过账、不绕过复核"的约束下无法自动写入，需先由业务方在既有流程建立正式单据与凭证后再做人工确认核销绑定。自动核销/收付款核销对接在 C3 验收中标记为**部分完成（核销入口已对接既有银行对账，自动核销与 settlement/subledger 应收应付核销流未对接）**，不宣称已自动核销。
  - 直接写 `bank_statement_lines` 与 `SubledgerService.add_bank_line` 的等价性：两者写入同一表、同一列集合与同一 `status=unmatched` 默认值；差异在于连接器写入 `external_ref=账号|流水号`（用于防重）与 `period` 归属账套期间，而 `add_bank_line` 不写 `external_ref`。连接器在同一导入事务内完成行写入与回执登记，避免逐行跨服务事务嵌套；风险是未来若 `bank_statement_lines` 新增服务侧校验（如银行账户映射校验）需同步 `business.py`，当前通过迁移结构测试与 C2C4 测试覆盖列结构、状态与引用完整性。

### 前端（`src/`）

- `connectors-types.ts`：通道联合类型扩为 11 通道并附中文标签；新增同步方式类型/标签、`ConnectorRecord`、`ConnectorLink`、`BankMatch`、`ImportSummary` 等类型与纯函数/查询参数构造。
- `ConnectorsWorkbench.tsx`：
  - 导入表单新增"账套"选择与"同步方式"（日增量/月末全量），提交时传 `book_id`/`sync_mode`；任务列表/详情展示账套、同步方式、汇总计数与失败原因。
  - 新增**业务登记与匹配**分区（`role=group aria-label="连接器分区"` 的 6 个分区之一）：业务登记记录列表（通道/来源键搜索/账套筛选）展示记录、业务引擎关联（付款台账/银行流水行/回单匹配/出管关联/异常池）及原单据跳转、错误/异常原因；银行回单匹配列表（按匹配状态筛选）展示回单与流水行匹配关系及人工原因。
  - 记录/匹配筛选控件带 `aria-label`（通道、来源键搜索、账套、匹配状态），概览文案与提示明确"模板登记模式，不连接外部系统，不虚构接口回执"及业务联动范围。
- `connectors.test.ts`：补充 C2–C4 类型/标签/查询构造等用例（共 12 个）。

### 数据模型与迁移（新增前向迁移，未修改历史迁移/校验和）

- SQLite：`nexus_backend/migrations/sqlite/253_connector_business_links.sql`
- PostgreSQL：`nexus_backend/migrations/postgres/347_connector_business_links.sql`

变更要点：
- 6 张既有连接器表（`connector_channels`/`connector_templates`/`connector_imports`/`connector_records`/`connector_errors`/`connector_audit_events`）的通道 CHECK 扩为 11 通道；SQLite 通过重建表并复制全部行、随后恢复全部守卫触发器（只增/身份/不可变/删除守卫/公司写入门控）完成；PostgreSQL 用 `DROP CONSTRAINT IF EXISTS` + `ADD CONSTRAINT` 原地替换，`CREATE TABLE IF NOT EXISTS` 幂等。
- `connector_imports` 新增 `book_id`（FK books）、`sync_mode`（CHECK IN ('incremental','full')，默认 `incremental`）、`summary_json`（默认 `{}`）；`connector_errors` 新增 `exception_item_id`（FK `exception_pool_items`）。
- 新增 `connector_record_links`（追加型业务关联：通道/账套/记录/引擎/实体类型/实体 ID/状态/详情，唯一键 + 作用域/记录索引，`no_update`/`no_delete` 守卫）与 `connector_bank_matches`（回单与流水行匹配关系：`matched`/`manual`、原因、详情、关联异常池项、版本字段；更新守卫要求标识列与版本不变，`matched` 后不可改，`manual`→`matched` 需递增版本并保持同公司/同账套引用，禁止删除）。
- PostgreSQL 新表启用并强制 RLS（`company_visible`/`book_allowed` 策略）、`REVOKE ALL FROM PUBLIC` 后按最小权限授予 `accounting_app`，并挂 `company_write_table_guard` 触发器；SQLite 新表带只增/不可变/删除守卫与关联完整性触发器。

## 2. 改动文件清单

- 后端新增：`nexus_backend/app/connectors/business.py`
- 后端修改：`nexus_backend/app/connectors/adapters.py`、`models.py`、`service.py`、`router.py`
- 迁移新增：`nexus_backend/migrations/sqlite/253_connector_business_links.sql`、`nexus_backend/migrations/postgres/347_connector_business_links.sql`
- 后端测试：新增 `nexus_backend/tests/test_c2c4_connectors_business.py`；更新 `nexus_backend/tests/test_c1_connectors.py`（通道数 2→11、C1 回归适配）
- 前端修改：`src/connectors-types.ts`、`src/ConnectorsWorkbench.tsx`、`src/connectors.test.ts`
- 真实浏览器 e2e 新增：`e2e/c2c4-connectors.spec.ts`（截图 8 张存 `tmp_test/c2c4-connectors/`）
- 回执同步：`deploy/release/migration-review.json`（状态保持 `pending_postgres_apply`）
- 文档：本文件；`docs/CURRENT_ACCEPTANCE.md` 登记 C2–C4 行与候选说明

## 3. 执行命令与真实结果

| 命令 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest nexus_backend\tests\test_c2c4_connectors_business.py -q` | **9 passed**（35.01s；含 C2 五通道契约与关联校验、付款台账导入与重复导入、银行流水/回单精确匹配与人工异常、OA 审批与已付款清单异常、月末全量汇总与错误重试、隔离/权限/概览、HTTP 路由、人工确认核销桥接） |
| `.venv\Scripts\python.exe -m pytest nexus_backend\tests\test_c1_connectors.py nexus_backend\tests\test_c2c4_connectors_business.py nexus_backend\tests\test_migration_structure.py nexus_backend\tests\test_p1_01_document_chain.py nexus_backend\tests\test_p1_02_document_vouchers.py nexus_backend\tests\test_p1_03_document_evidence_roles.py -q` | **46 passed**，1 warning（107.88s） |
| `.venv\Scripts\python.exe -m pytest nexus_backend\tests\test_migration_structure.py nexus_backend\tests\test_release_migration_history.py nexus_backend\tests\test_migration_compatibility.py -q` | **16 passed**（11.40s） |
| `.venv\Scripts\python.exe -m ruff check nexus_backend\app\connectors nexus_backend\app\main.py nexus_backend\tests\test_c1_connectors.py nexus_backend\tests\test_c2c4_connectors_business.py` | 通过（All checks passed） |
| `.venv\Scripts\python.exe scripts\check_migration_idempotency.py` | 退出 0（静态扫描；344–347 的 DO/EXECUTE 动态 DDL 仍需真实 PostgreSQL 重放确认） |
| `.venv\Scripts\python.exe -m pytest nexus_backend\tests\test_release_deploy_contract.py -q` | **19 passed**（0.20s，候选指纹与 `migration-review.json` 同步后仍通过） |
| `.venv\Scripts\python.exe scripts\check_release_candidate.py --pg16 tmp_test\a1-pg-20261215 --pg17 tmp_test\a1-pg-20261215 --mode technical` | 按设计阻断（exit 1）：`status=blocked`，`errors=["Evidence file is missing or symbolic"]`；旧 A1 PG 证据不匹配当前 586 文件候选，`deployment_authorized=false`，未发现可用的同候选 N02/N03 PostgreSQL 16/17 证据 |
| `npm run typecheck` | 通过（exit 0） |
| `npm run lint` | 通过（exit 0） |
| `npx vitest run`（全量） | **189 文件 / 1667 passed** |
| `npm run build`（`TEMP/TMP` 指向仓库内目录） | 通过（vite build 4.46s，仅既有 chunk 体积提示） |
| `npx playwright test e2e/c2c4-connectors.spec.ts --reporter=line`（真实前后端 + 合成账套） | **1 passed**（30.4s）：概览新通道卡片 → 导入出管付款台账（1 接受 + 1 缺科目映射，未生成单据/凭证）→ 业务登记记录见付款台账关联 → 导入银行流水（2 行）→ 导入银行回单（1 条五字段精确匹配 + 1 条无候选转人工）→ 匹配列表见人工项 → 导入 OA 审批（1 条通过）→ 导入 OA 已付款清单金额不一致（进异常池）→ 导入 OA 已付款清单缺审批单号（进异常池）→ 异常池工作台见三类连接器异常；截图 8 张存 `tmp_test/c2c4-connectors/` |
| `npx playwright test e2e/c1-connectors.spec.ts --reporter=line` | **1 passed**（26.5s，C1 回归） |
| `.venv\Scripts\python.exe -c "from scripts.release_candidate import candidate_fingerprint; ..."` | 见下（候选指纹） |

e2e 说明：测试使用临时合成账套与合成 CSV，不连接真实银行/OA/出管系统；修复了记录筛选控件缺少 `aria-label` 导致 `getByLabel` 匹配不到的问题（为通道/来源键搜索/账套/匹配状态补 `aria-label`）。

## 4. 迁移与复核状态

- 当前迁移文件数 **586**（PostgreSQL 334 + SQLite 252），`candidate_migration_sha256 = bd4dec87768ca11d1a2a530575bc4027672e467a0a57162440ddef9ad4980f22`。
- 本项新增 SQLite 253 / PostgreSQL 347；`deploy/release/migration-review.json` 已同步为新候选迁移指纹，状态维持 **`pending_postgres_apply`**：
  - A1 的本地 PG16.15/17.11 实跑证据（`tmp_test/a1-pg-20261215/upgrade/pg16.json`、`pg17.json`）仅覆盖旧 570 文件候选（`a7a68b7b…`），**不能**覆盖 SQLite 246–253 / PostgreSQL 340–347；不得用旧证据覆盖新迁移。
  - 需在真实 PostgreSQL 16/17 独立实例上重放当前 586 文件迁移（含 RLS/触发器/新表/CHECK 放宽）并经 `scripts/verify_migration` 等流程后方可升为 `verified`；本环境未取得该实跑授权/实例。
- 未修改任何历史迁移或校验和；未手改回执/证据文件（`migration-review.json` 按仓库流程随候选指纹同步状态字段，未把状态改为通过）。

## 5. 候选指纹与发布阻塞

候选指纹（2026-12-16 收尾，含并行改动）：

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`（未提交，`worktree_clean=false`）
- source：**2854 文件** / `1a83ea66ad1fd448f825f98619bf3b19e29f8e10fc72b9d0494407bb22d4b555`（复核补充后收尾重算；此前为 `a9d1f411…`）
- migration：**586 文件** / `bd4dec87768ca11d1a2a530575bc4027672e467a0a57162440ddef9ad4980f22`

（source 指纹受并行改动影响；最终以收尾重算为准。`docs/` 不计入 source 指纹，本文件与 `CURRENT_ACCEPTANCE.md` 的收尾补记不改变候选指纹。）

剩余阻塞与边界：

- 未授权 commit/push/deploy；未跑同候选远端 `accounting.yml` CI、N02/N03 PG16/17 新迁移证据、P01 恢复/构建三阶段证据、发布计划与人工批准。
- 仅使用本地合成/脱敏数据，未连接真实出管/银行/泛微 OA 系统或使用真实客户数据/生产凭据；出管/银行/OA 通道当前为"模板登记 + 本地 CSV 联动"模式，不宣称真实接口已对接或已自动核销/审批。
- C3 边界：五字段精确唯一匹配后只登记回单—流水匹配关系，不自动生成凭证/不过账、不自动核销；人工确认核销（需复核权限）复用既有 `SubledgerService.match_bank_line` 绑定正式凭证银行分录；与 `settlements`/`subledger_allocations` 的应收应付核销流未对接（见 1.1），此项在验收中为部分完成。
- 真实通道对接与试点以客户书面授权、脱敏样例与测试/生产凭据到位为前提（A4 清单）；客户样例未到位前保持本地合成验证边界。
