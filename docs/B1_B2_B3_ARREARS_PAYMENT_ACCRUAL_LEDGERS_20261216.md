<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# B1–B3 欠费结算单、付款台账与计提摊销字典台账验收（2026-12-16）

覆盖工作包：`B1+B2+B3`（欠费结算单、付款台账、通用计提摊销字典/映射模板/台账）。本轮仅本地 SQLite 合成数据与本地 HTTP 验证，未提交、未推送、未部署，未使用真实客户数据、真实 OA/银行数据或生产凭据。

## 1. 范围与实现方式

三者均复用现有 `documents` 单据头/行、统一编号（`记-YYYYMM-序号`）、草稿→提交复核→独立复核批准→作废状态机、`PostingService` 凭证生成与红冲、证据附件、岗位权限（`voucher_maker` / `voucher_reviewer` 等）与账套隔离；未新增绕过统一状态机的审批或记账入口，未让台账直接写正式凭证，未在代码中计算税额或写死行业科目/税率。

### B1 欠费结算单（`nexus_backend/app/documents/arrears.py`）

- 数据源：复用 `SubledgerService.aging()` 与 `TaxFeeService.list_receivables()`（费用应收，按所属期间列示、不推断账龄）。账龄按 `due_date`（无则 `original_date`）相对截止日计算，`current/1_30/31_60/61_90/over_90` 五档；不重复计算、不编造账龄。
- `ArrearsService`：`aging`（按客户/账龄区间过滤）、`sources`（子账与费用应收来源汇总）、`create`（按客户校验、金额逐分、按账龄区间生成借方行+贷方合计行，写入 `arrears_settlement_profiles` 与 `ledger_audit_events`）、`list_documents`（按客户/合同/账龄区间/状态/期间查询）、`detail`、`update`（仅草稿，支持摘要与催收记录替换）、`add_collection`（仅草稿，追加催收记录：电话/函件/上门/短信/法务/其他，可记承诺日期与金额）。
- 提交/复核/驳回/作废复用 `documents` 统一入口；凭证生成与红冲完全复用 P1_02 `generate_voucher` / `review_voucher` / `request_reversal` / `review_reversal`，单据类型为 `arrears_settlement`。
- 路由 `/api/books/{book_id}/arrears`：`GET /aging`、`GET /sources`、`GET/POST /documents`、`GET/PATCH /documents/{id}`、`POST /documents/{id}/collections`、`POST /documents/{id}/submit|approve|reject|cancel`；`app.state.arrears` 由 `main.py` 装配。

### B2 付款台账（`nexus_backend/app/documents/payment_ledger.py`）

- 承接来源：`oa_paid_list`（OA 已付款清单）、`payment_request`（付款申请）、`manual`（其他），可关联 `OASnapshotService` 的 OA 快照（未填 OA 编号时继承快照事件号）并保存 `source_url` 用于跳转原 OA 记录。
- 字段：供应商/编码、收款账号、金额（分）、付款日期、发票状态（none/pending/received/verified/exception）与发票号/金额、预算编码与金额、核算科目与对方科目、辅助核算 JSON、来源行号/快照。导入时校验来源、OA 快照归属、发票金额一致性与核算映射，异常行仍可见并记录 `exception_reason`；按 `来源类型+来源单号+供应商+金额+日期+发票号` 查重，本次批次内重复与命中已有台账均标记为疑似重复并阻止生成单据。
- `update`：仅未关闭且未生成单据的记录可改；已生成单据后禁止改核算映射；补全异常行后可自动转为 normal（保留 import/exception 审计事件）；版本乐观锁冲突 409。`create_document`：要求映射完整、非重复、未关闭，生成 `payment_ledger` 类型单据（借核算科目、贷对方科目）并回写条目状态；`create_payment_order`：要求单据已独立复核批准，按台账记录幂等键交给 `treasury.PaymentService.create` + `submit`，单据需 `pay` 权限（出纳岗可制单），制单人与审批人由既有 `check_separation` 校验，不能同一人复核付款。
- 路由：`GET /api/books/{book_id}/payment-ledger`、`GET /api/payment-ledger`（跨账套按公司/期间/供应商查询）、`POST /import`、`POST /check-duplicates`、`GET/PATCH /{entry_id}`、`POST /{entry_id}/document`、`POST /{entry_id}/payment-order`；`app.state.payment_ledger` 由 `main.py` 装配。

### B3 通用计提摊销字典、映射模板与台账（`nexus_backend/app/documents/accrual_ledger.py`）

- 字典：编码/名称/分类（lease/insurance/repair/charging/other）/方法（straight_line/prepaid/accrued/deferred）/总金额/期数/有效期（YYYY-MM）/借贷科目/辅助核算/映射模板编码；支持草稿→启用→停用，新增版本要求 `effective_from` 晚于上一版本 `effective_to`，历史版本只读不可改。`build_schedule(total_cents, period_count, effective_from)` 按月均摊、最后一期吸收尾差（如 1000.00 / 3 期 = 333.33 + 333.33 + 333.34），保证逐分合计等于总额。
- 映射模板：按来源分类维护借贷科目与辅助核算，版本化、可停用、不可改历史版本；生成单据时模板借贷覆盖字典基础映射，模板辅助核算覆盖同名字典辅助核算（`{**dictionary_aux, **template_aux}`）。
- 计划与单据：`generate_plan` 按启用字典版本有效期生成 `accrual_plans`（幂等，已存在跳过）；`import_source_plan` 从租赁合同计划（`lease_contracts` + 租赁计划行）或固定资产/无形资产计提行（`periodic_assets`/`periodic_runs`）按有效期与期间金额生成计划，不复制第二套计提逻辑；`create_document_from_plan` 生成 `accrual_amortization` 单据（单据日期须在计划期间内，含月末推导），单据后续仍走统一提交/复核/凭证/红冲流程。`overview` 提供字典/模板/计划汇总。
- 路由 `/api/books/{book_id}/accrual-ledger`：`GET /overview`；字典 `GET/POST /dictionaries`、`GET/PATCH /dictionaries/{id}`、`POST /dictionaries/{id}/versions|activate|retire|generate-plan`；模板 `GET/POST /mapping-templates`、`GET/PATCH /mapping-templates/{id}`、`POST /mapping-templates/{id}/versions|retire`；计划 `GET /plans`、`POST /plans/import-source`、`GET /plans/{id}`、`POST /plans/{id}/document`；`app.state.accrual_ledger` 由 `main.py` 装配。

### 数据模型与迁移

新增一对前向迁移（未改历史迁移与校验和）：

- `nexus_backend/migrations/sqlite/246_p2_arrears_payment_accrual_ledgers.sql`：扩展 `accounting_documents.document_type` CHECK 为包含 `accrual_amortization`、`arrears_settlement`、`payment_ledger`（重建表并保留行，重建原有单据行/凭证/附件/单据守卫触发器），新增 `ledger_audit_events`、`arrears_settlement_profiles`、`payment_ledger_entries`、`accrual_dictionaries`、`accrual_dictionary_versions`、`accrual_mapping_templates`、`accrual_mapping_template_versions`、`accrual_plans` 及审计只增、版本不可变、删除守卫、归属公司写入门控触发器。
- `nexus_backend/migrations/postgres/340_p2_arrears_payment_accrual_ledgers.sql`：新增相同 8 张表（含 `accounting.ledger_audit_events`），全部 `ENABLE`/`FORCE ROW LEVEL SECURITY`，按账套/公司策略，含只增/不可变/关联守卫触发器与公司写入门控触发器；不改写、不删除既有行。

### 前端工作台与 Demo 入口

- `src/LedgersWorkbench.tsx` + `src/ledgers-types.ts` + `src/ledgers-workbench.css`：在 `/workspace/documents` 单据工作台内按 `section=arrears|payment|accrual` 展示欠费结算单（账龄区间筛选、客户、单据列表与详情、催收记录）、付款台账（公司/期间/供应商/异常筛选、导入、查重、条目编辑、生成单据/付款指令、OA 来源跳转）、计提摊销字典与台账（字典/模板/计划、生成计划、对接来源、生成单据）；所有写操作按钮按岗位权限与状态门控，错误与空态明确显示。
- `src/documents-types.ts` 中 `demoBusinessMenus` 新增/启用四个入口：欠费结算单、付款台账、计提摊销台账、计提摊销字典，均标记 ready 并指向真实路由/section，不伪装占位功能。
- `src/DocumentsWorkbench.tsx` 接入 `LedgersWorkbench`，原有收入确认/收款核销/计提摊销单入口与 P1 回归保持不变。

## 2. 改动文件清单

- 后端：`nexus_backend/app/documents/arrears.py`（新）、`nexus_backend/app/documents/payment_ledger.py`（新）、`nexus_backend/app/documents/accrual_ledger.py`（新）、`nexus_backend/app/documents/models.py`（新单据类型与共享模型）、`nexus_backend/app/main.py`（服务与路由装配）。
- 迁移：`nexus_backend/migrations/sqlite/246_p2_arrears_payment_accrual_ledgers.sql`（新）、`nexus_backend/migrations/postgres/340_p2_arrears_payment_accrual_ledgers.sql`（新）。
- 测试：`nexus_backend/tests/test_b1_b2_b3_ledgers.py`（新，14 个用例：11 个服务/流程 + 3 个 HTTP/权限）。
- 前端：`src/LedgersWorkbench.tsx`（新）、`src/ledgers-types.ts`（新）、`src/ledgers-workbench.css`（新）、`src/ledgers-workbench.test.ts`（新，10 用例）、`src/DocumentsWorkbench.tsx`、`src/documents-types.ts`、`src/p1-documents-workbench.test.ts`。
- 发布/验收登记：`deploy/release/migration-review.json`、`docs/CURRENT_ACCEPTANCE.md`、本文件。

## 3. 执行命令与真实结果

后端测试统一使用项目 `.venv` Python（`.venv\Scripts\python.exe`）。

| 命令 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b1_b2_b3_ledgers.py -q` | **14 passed**（57s；含 B1 账龄/单/凭证/红冲/校验/隔离、B2 导入/查重/异常/更新/OA 快照/单据审批/付款指令与职责分离、B3 尾差/字典/版本/模板/计划/单据/凭证/来源对接、B1–B3 HTTP 路由与权限 403） |
| `.venv\Scripts\python.exe -m pytest test_p1_01_document_chain.py test_p1_02_document_vouchers.py test_p1_03_document_evidence_roles.py test_a2_formal_seed.py test_b06_fee_chain.py test_b05_payment_http.py test_b05_payment_roles.py test_b05_payment_service.py test_b05_payment_tables.py test_tax13_leases.py test_k05_oa_boundary.py test_payment_rules.py -q` | **79 passed**（155s，1 warning 为 starlette TestClient httpx 弃用提示） |
| `.venv\Scripts\python.exe -m pytest test_migration_compatibility.py test_migration_structure.py test_migration_idempotency_ledger.py test_migration_idempotency_scanner.py test_migration_money_types.py test_ag00_migration_idempotency.py test_qs01_migration_integrity.py test_release_migration_history.py test_release_candidate.py test_release_gate.py test_access_scope_policy.py test_access_policy_pg_gate.py test_tax_accrual.py -q` | **213 passed**（96s） |
| `.venv\Scripts\python.exe -m ruff check nexus_backend/app/documents nexus_backend/app/main.py nexus_backend/tests/test_b1_b2_b3_ledgers.py` | 通过（All checks passed） |
| 更新 `migration-review.json` 后复跑 `test_release_migration_history.py test_release_candidate.py test_release_gate.py test_qs01_migration_integrity.py test_migration_structure.py test_migration_compatibility.py -q` | **157 passed**（68s），`migration-review.json` JSON 解析通过，候选指纹与迁移指纹未变，`check_migration_idempotency.py` 仍退出 0 |
| `.venv\Scripts\python.exe -m ruff check .` | 仅 `tools/` 下 17 个既有 F401/F811（ai_inference_lab、assistant_replay、imp07_eval、ocr_replay），与 B1–B3 无关，未修改；`nexus_backend` 全过 |
| `.venv\Scripts\python.exe scripts/check_migration_idempotency.py` | 退出 0（静态扫描）；`--strict-review` 退出 1：`340_p2_arrears_payment_accrual_ledgers.sql` 等含 dynamic_ddl（EXECUTE/DO 块），需真实 PostgreSQL 重放专项检查 |
| `.venv\Scripts\python.exe -c "from scripts.release_candidate import candidate_fingerprint; ..."` | 候选指纹见下 |
| `npm run typecheck` | 通过（exit 0） |
| `npm run lint` | 通过（exit 0） |
| `npx vitest run` | **183 文件 / 1621 passed**（含新增 `ledgers-workbench.test.ts` 10 用例与更新后的 `p1-documents-workbench.test.ts` 11 用例） |
| `npm run build`（`TEMP/TMP` 指向仓库内 `.tmp-build`） | 通过（vite build ~4.4s，DocumentsWorkbench chunk 约 108.5 kB） |
| `scripts/check_release_candidate.py --pg16 tmp_test/a1-pg-20261215/upgrade/pg16.json --pg17 tmp_test/a1-pg-20261215/upgrade/pg17.json --mode technical` | 按设计阻断：`PG evidence directory is missing or symbolic`（旧证据为文件且迁移指纹已变），未生成/未手改任何发布回执 |
| `release_gate.verify_migration(deploy/release/migration-review.json, candidate_fingerprint())` | 按设计阻断：`migration review has not passed`（当前 `status=pending_postgres_apply`） |

## 4. 迁移复核与候选指纹

当前候选（2026-12-16 本地，未提交、`worktree_clean=false`）：

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`
- source：2796 文件 / `bd022ea622b942f642fff1ed3d10f8aebd9486ff23afa7070aaf16c8cc3104a5`
- migration：572 文件 / `fdd50e8f65099b528dee00888b75bbc203934ea07c1bce0766306cfbd68f4fff`

`deploy/release/migration-review.json` 已按新迁移指纹更新为 `status = pending_postgres_apply`、`candidate_migration_sha256 = fdd50e8f65099b528dee00888b75bbc203934ea07c1bce0766306cfbd68f4fff`：

- A1 的本地一次性 PG16.15/17.11 实跑（`tmp_test/a1-pg-20261215/upgrade/pg16.json`、`pg17.json`）对应的是旧 570 文件 / `a7a68b7ba02f9b07d99f0c2e9f1ae0e89a621f021fd529d3d1f26c0ae50e0b01` 候选，仅覆盖到 339/245；不能覆盖新增的 SQLite 246 / PostgreSQL 340，已作为过期边界记录在 `apply_evidence`。
- 新迁移只在本地 SQLite 通过迁移重放、结构/兼容性/幂等静态检查与 14 个 B1–B3 用例；尚未在真实 PostgreSQL 16/17 上应用 327 个 forward 迁移与 340 升级、RLS/触发器校验，故保持 `pending_postgres_apply`，未使用旧候选 PG 结果冒充 `verified`。
- 发布门禁仍按设计阻断：`release_gate.verify_migration` 因 `status != verified` 拒绝；`check_release_candidate.py` 缺同候选 PG16/17 证据目录；远端 `accounting.yml` CI、N02/N03、P01 恢复、release-build、controlled-release-plan 与人工批准均未执行/未取得。未手改任何回执。

## 5. 剩余阻塞与边界

1. 未取得独立 PG16/17 实例对新候选（572 文件 / `fdd50e8f…`）实跑证据：`migration-review.json` 保持 `pending_postgres_apply`，`--strict-review` 与发布门禁按设计阻断；需要在真实 PG16/17 上完成空库 327 个 forward 迁移、基线升级 340、RLS/触发器校验后重跑并更新证据。
2. 未授权 commit/push/deploy；未触发或读取远端 `accounting.yml` CI；缺 controlled-release-check-v1 / release-build-v1 / P01 恢复证据 / release plan 与人工批准。
3. 付款台账的 OA 来源为合成快照与合成行数据；真实 OA/银行对接、真实客户数据与生产凭据未使用，也不在本次范围。
4. `tools/` 下 17 个 ruff 既有告警为仓库历史问题，未在本工作包修改。
5. 已知小缺口：付款台账 `import_rows` 在早期实现中对“同批重复行”数量统计仅计已有台账重复，已在本次修正为纳入同批重复行并补充用例；未发现其他未覆盖的 B1–B3 验收项。
