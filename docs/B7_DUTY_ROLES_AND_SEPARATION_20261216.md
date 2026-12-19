<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# B7 岗位职责分离与权限矩阵验收（2026-12-16）

覆盖工作包：`B7`（权限与岗位分离：账套级职责岗位、职责冲突、出档分离、权限矩阵与界面）。本轮仅本地 SQLite 合成数据与本地 HTTP 验证，未提交、未推送、未部署，未使用真实客户数据或生产凭据。

## 1. 范围与实现方式

在既有 `AccessControl` / 账套成员授权 / 出纳与资金审批岗位 / 单据凭证岗位基础上，新增账套级职责岗位（核算经办、资金经办、税务经办、复核主管、独立复核人、档案管理），与账套基础读写权限正交；职责岗位与基础角色、付款岗位、凭证岗位的冲突由服务层拒绝并在权限矩阵中可见；已设置的档案管理岗接管出档/导出权。所有授权、撤销保留历史记录并写入审计事件，未另造绕过统一状态机的审批或记账入口，未放宽付款制单与审批、单据制单与复核的职责分离。

### 权限与职责分离规则（`nexus_backend/app/accounting/access.py`、`duty_roles.py`）

- 职责岗位常量：`DUTY_ROLES` = `accounting_operator`（核算经办）、`funds_operator`（资金经办）、`tax_operator`（税务经办）、`review_supervisor`（复核主管）、`independent_reviewer`（独立复核人）、`archive_manager`（档案管理）；`DUTY_MAKERS` = 核算/资金/税务经办，`DUTY_REVIEWERS` = 复核主管/独立复核人。
- 经办岗（核算/资金/税务）赋予账套编辑能力（`edit=True`），但 **不自动获得付款权限**（`pay` 仍只来自基础编辑权限/出纳/资金经办 + 事务所编辑岗或企业财务岗），因此核算经办不能直接制单付款；资金经办在满足编辑主体条件时获得 `pay`。
- 复核岗（复核主管/独立复核人）赋予独立复核能力；复核主管可执行付款审批（`approve_payment`），独立复核人不可；复核岗授予要求事务所复核员（`FIRM_REVIEWERS`：owner/admin/reviewer）或企业财务岗；`management_review_separation` 启用时，事务所管理者（owner/admin）不得被授予复核职责岗位（授予返回 409），且临时复核授权（delegated）不生效。
- 档案管理岗：`export` 仅授予档案管理岗（须具备事务所复核员或企业财务岗出档资格）与管理者；**一旦账套存在生效的档案管理岗，复核权限不再隐含导出权**（`archive_managed` 时非档案岗/非管理者的 `export=False`），未设置时沿用既有规则。档案管理岗授予时要求出档资格（事务所复核员或企业财务岗），并与经办、复核、资金、凭证岗位分离。
- 职责岗位仍受既有基础权限兜底：所有能力以账套 `read` 为前提。
- 现有岗位冲突在授予时拒绝：出纳与资金审批人互斥；资金审批人不得兼任经办岗；凭证复核岗不得兼任经办职责岗（`DUTY_MAKERS`）或档案管理；凭证制单岗不得兼任复核职责岗（`DUTY_REVIEWERS`）或档案管理；两凭证岗（`voucher_maker` 与 `voucher_reviewer`）在**授予级互不强制**，也未在授予级与付款岗位做交叉检查（保持既有 P1 单据凭证回归语义：旧测试对复核员同时授予两岗）；单据凭证的职责分离由 P1_02 在**单据凭证生成/复核动作层**强制：默认 `independent` 复核模式下，制单责任人不能独立复核本人手工凭证（HTTP 403，见 `nexus_backend/app/posting/manual_review.py` 与 `test_p1_02_document_vouchers.py`），仅当账套策略显式设为 `single_operator` 并按既有审批流留痕时例外。

### 职责岗位服务与路由（`nexus_backend/app/accounting/duty_roles.py`、`duty_roles_router.py`）

- `DutyRoleService`：
  - `list(actor, book_id)`：返回该账套全部职责岗位授权记录（含已撤销）、`can_grant`、角色目录 `roles_supported`。
  - `permission_matrix(actor, book_id)`：汇总账套成员（含事务所所有者/管理员、仅持有付款/凭证/职责岗位的账号），逐人给出事务所/企业/账套角色、职责岗位、付款与凭证岗位、生效能力 `capabilities`、冲突列表 `conflicts`、档案管理说明 `archive`、能力标签、岗位目录、`separation_rules`、`generated_at`。`capabilities` 复用 `AccessControl.permissions` 生成，公共字段与 `AccessControl.book` 的有效权限逐项一致（另含 `read`）；`delegated_reviewer` 按 `management_review_separation` 判定，分离启用时已批准的复核替补不生效。
  - `grant(manager, book_id, user_id, role, reason)`：须账套 `manage` 权限；被授权人必须已有该账套访问授权（`effective_book_access`），否则拒绝；校验目标岗位资格与冲突；写入 `book_duty_roles`（同 book/user/role 已存在生效或曾撤销记录时拒绝重复授予）；写审计事件 `duty_role.grant`。`revoke` 只把状态改为 `revoked` 并记录撤销人与时间，写 `duty_role.revoke`，历史行不删除。
  - 变更仅由事务所负责人/管理员或企业管理者执行；撤销/授予即时生效（下一次 `AccessControl` 解析即读取）。
- 路由（`/api/books/{book_id}`）：`GET /duty-roles`、`PUT /duty-roles/{user_id}`（body `{role, reason}`）、`POST /duty-roles/{role_id}/revoke`（body `{reason}`）、`GET /permission-matrix`；`main.py` 已装配 `app.state.service.db` 传入服务。

### 数据模型与迁移

新增一对前向迁移（未改历史迁移与校验和）：

- `nexus_backend/migrations/sqlite/248_b7_duty_roles.sql`：新增 `book_duty_roles`（id/firm_id/company_id/book_id/user_id/role/state/reason/granted_by/granted_at/revoked_by/revoked_at，角色与状态 CHECK，已撤销行必须带撤销人与时间，`UNIQUE(book_id,user_id,role)`，索引与禁止删除触发器）。
- `nexus_backend/migrations/postgres/342_b7_duty_roles.sql`：同结构表（`accounting.book_duty_roles`），`ENABLE/FORCE ROW LEVEL SECURITY`，`book_duty_roles_read/insert/update` 策略按事务所与 `book_allowed` 隔离、仅事务所/企业管理者可写且 `granted_by=actor_user()`，禁止删除函数与触发器、`batch2_company_write_gate`，并回收 PUBLIC/worker/system/projection 权限、仅授予 `accounting_app` SELECT/INSERT/UPDATE。

### 前端界面

- 新增 `src/DutyRolePanel.tsx`：`DutyRolePanel`（按 `session.scope_key:bookId` 读取 `/permission-matrix` 与 `/duty-roles`，含加载态与错误态）与 `DutyRoleMatrix`（职责分离规则、岗位目录、成员权限与冲突矩阵表格、授予/撤销表单：选择成员+岗位+理由，按 `can_grant` 门控；历史授权列表区分生效中/已撤销）。
- 新增 `src/duty-roles.css`（仅使用项目设计令牌，无硬编码色值）。
- `src/AccessManagement.tsx`：账套分工 Tab 内接入 `DutyRolePanel`，位于仅签收授权面板之后，对可读该账套的成员均可见。
- 新增 `src/duty-roles.test.ts`：4 个渲染/样式用例（权限矩阵、冲突与历史、只读隐藏授权控件、加载失败提示、CSS 令牌检查）。

## 2. 改动文件清单

- 后端：`nexus_backend/app/accounting/access.py`、`nexus_backend/app/accounting/duty_roles.py`（新）、`nexus_backend/app/accounting/duty_roles_router.py`（新）、`nexus_backend/app/treasury/roles.py`、`nexus_backend/app/documents/roles.py`、`nexus_backend/app/main.py`。
- 迁移：`nexus_backend/migrations/sqlite/248_b7_duty_roles.sql`（新）、`nexus_backend/migrations/postgres/342_b7_duty_roles.sql`（新）。
- 测试：`nexus_backend/tests/test_b7_duty_roles.py`（新，8 个用例：授予/撤销/重复授予与即时生效、资格与冲突拒绝、付款与凭证岗位冲突、档案管理导出门控、权限矩阵、HTTP 往返与 403/409、管理复核分离下权限矩阵与 `AccessControl.book` 逐项一致（含管理者与复核替补）、档案管理岗出档资格收紧（409））。
- 前端：`src/DutyRolePanel.tsx`（新）、`src/duty-roles.css`（新）、`src/duty-roles.test.ts`（新）、`src/AccessManagement.tsx`。
- 发布/验收登记：`deploy/release/migration-review.json`、`docs/CURRENT_ACCEPTANCE.md`、本文件。

## 3. 执行命令与真实结果

后端测试统一使用项目 `.venv` Python（`.venv\Scripts\python.exe`）。

| 命令 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b7_duty_roles.py -q` | **8 passed**（31.1s；1 warning 为 starlette TestClient httpx 弃用提示） |
| `.venv\Scripts\python.exe -m pytest test_access_scope_policy.py test_b05_payment_roles.py test_p1_02_document_vouchers.py test_business.py test_opt06_review_control.py test_p1_03_document_evidence_roles.py test_b7_duty_roles.py -q` | **78 passed**（160.6s） |
| `.venv\Scripts\python.exe -m ruff check nexus_backend/app nexus_backend/tests/test_b7_duty_roles.py`（复核修正后复跑） | 通过（All checks passed） |
| `.venv\Scripts\python.exe -m pytest test_b1_b2_b3_ledgers.py -q` | **14 passed**（57s） |
| `.venv\Scripts\python.exe -m pytest test_migration_structure.py test_migration_idempotency_ledger.py test_migration_compatibility.py test_qs01_migration_integrity.py test_release_migration_history.py -q` | **40 passed**（11s） |
| `.venv\Scripts\python.exe -m ruff check nexus_backend/app nexus_backend/tests/test_b7_duty_roles.py` | 通过（All checks passed） |
| `.venv\Scripts\python.exe scripts/check_migration_idempotency.py` | 退出 0（静态扫描；仅输出既有 dynamic_ddl 需真实 PG 重放的专项提示，未改扫描规则） |
| 更新 `migration-review.json` 后复跑 `test_release_migration_history.py test_release_candidate.py test_release_gate.py test_qs01_migration_integrity.py test_migration_structure.py test_migration_compatibility.py -q` | **157 passed**（70s） |
| `.venv\Scripts\python.exe -c "from scripts.release_candidate import candidate_fingerprint; ..."` | 候选指纹见下 |
| `release_gate.verify_migration(migration-review.json, candidate_fingerprint())` | 按设计阻断：`migration review has not passed`（当前 `status=pending_postgres_apply`，未生成/手改任何回执） |
| `npm run lint` | 通过（exit 0） |
| `npm run typecheck` | 通过（exit 0） |
| `npx vitest run` | **185 文件 / 1634 passed**（含新增 `duty-roles.test.ts` 4 用例） |
| `npm run build`（`TEMP/TMP` 指向仓库内 `.tmp-test-temp`） | 通过（vite build 4.29s，仅有既有 chunk 体积提示） |

## 4. 候选指纹与迁移复核状态

- 复核时间：2026-12-16 00:56（Asia/Shanghai）。工作区未提交，`worktree_clean=false`；HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`。
- 候选指纹（`scripts/release_candidate.py`）：source **2809 文件** / `8eaba22a9f1227070b84d2bfe0f565e55d694e44328a1dbddad42c5c99a08279`；migration **576 文件** / `1dcc1dea67a2f8cee336369c7e9aee11ff1c2fac4e7fd3ab0fc7dc7723ba5dea`。
- 说明：当前候选除本工作包新增的 SQLite 248 / PostgreSQL 342 外，还包含其他成员并行提交的 B1–B3（246/340）与 B4（247/341）迁移及各自源码改动，故指纹会随并行工作继续变化，需在任何后续改动后重新核对；本文件记录的是上述时点的唯一候选。
- `deploy/release/migration-review.json` 已同步为当前 576 文件候选指纹并保持 `status=pending_postgres_apply`：A1 的真实 PG16.15/17.11 证据仅覆盖 570 文件旧候选（sha256 `a7a68b7b…`），后续 572 文件候选亦无 PG 证据，均不能覆盖新的 247/341（B4）与 248/342（B7）迁移。B7 的 248/342 已在本地 SQLite 迁移重放/结构/幂等测试中通过，但尚未在真实 PostgreSQL 16/17 实例上重放与验证 RLS/触发器。`check_migration_idempotency.py --strict-review` 对含 dynamic_ddl 的迁移保持失败状态（需真实 PG 重放专项检查）。
- 未修改任何历史迁移或校验和。
- 发布阻塞与所需授权：未获 commit/push/deploy 授权；缺同候选远端 CI、N02/N03 PG16/17 证据、controlled-release-check-v1、release-build-v1、p01-recovery-evidence-v1、controlled-release-plan-v1 与人工批准；需要独立 PG16/17 实例以完成新迁移的实际应用与 RLS/触发器验证。

## 5. 剩余阻塞与后续

- 真实 PG16/17 未取得：B7 的 342 迁移以及并行新增的 340/341 迁移保持 `pending_postgres_apply`，不得以旧候选 PG 证据覆盖。
- 未 commit/push/deploy；未使用真实客户数据或生产凭据。
- 前端界面仅本地构建与 vitest 渲染测试验证，未新增浏览器 e2e 用例；权限矩阵与职责岗位界面在 `/workspace` 成员与账套授权 → 账套分工 Tab 中可达。

## 6. 复核意见修正记录（2026-12-16 00:56）

针对验收复核提出的三点意见完成修正，未修改历史迁移、未修改 `migration-review.json`（迁移摘要 `576 / 1dcc1dea…` 未变，仍为 `pending_postgres_apply`）、未 commit/push/deploy：

1. **权限矩阵与真实访问控制一致性**（`nexus_backend/app/accounting/duty_roles.py`）：
   - 修正 `_matrix` 中 `separation` 的取值（改用 `AccessControl.separation_required`），`delegated_reviewer` 按 `AccessControl.active_review_delegation(..., management_review_separation=separation)` 判定，与 `AccessControl.book` 完全一致；管理复核分离启用时已批准的复核替补不生效，关闭后立即恢复生效。
   - 权限矩阵成员补入事务所所有者/管理员（`memberships.role IN ('owner','admin')` 且账号启用的账号），即便其未被显式写入 `book_access` 也会列出，避免管理者在矩阵中缺失。
   - 新增测试 `test_permission_matrix_matches_access_control_under_management_separation`：开启管理复核分离 + 存在已批准复核替补，对管理者、复核替补、事务所复核员逐人断言 `matrix.capabilities` 与 `AccessControl.book` 的有效权限（补 `read`）逐项相等；同时断言分离启用时管理者被拒绝授予复核职责岗位（409），关闭分离后替补与管理者复核能力恢复且矩阵继续与访问控制一致。
2. **档案管理岗授予资格收紧**：`archive_manager` 仅授予具备出档资格的事务所复核员（`FIRM_REVIEWERS`）或企业财务岗；新增测试 `test_archive_manager_grant_requires_export_qualification`（operator 被 409 拒绝、无职责岗位、`export=False`）。
3. **凭证制单/复核分离口径统一**：保留 P1 回归语义（`voucher_maker` 与 `voucher_reviewer` 授予级不强制互斥、未在授予级与付款岗位交叉检查），文档明确实际分离由 P1_02 在动作层强制（默认 `independent` 模式禁止制单责任人独立复核本人手工凭证，HTTP 403；`single_operator` 仅为显式策略例外），对应既有回归 `test_p1_02_document_vouchers.py`（本次回归 78 passed 中包含该文件）与 `app/posting/manual_review.py` 校验逻辑，未放宽任何既有安全测试。
4. **复核后验证**（均使用项目 `.venv` Python）：`test_b7_duty_roles.py` 8 passed（31.1s）；权限/访问策略/付款/单据凭证/复核控制/证据岗位/B7 合并回归 78 passed（160.6s）；`ruff check nexus_backend/app nexus_backend/tests/test_b7_duty_roles.py` 通过。未改前端代码，前端沿用前次 lint/typecheck/vitest 185 文件 1634 passed/build 结果。候选 source 指纹因 `duty_roles.py` 与测试改动更新为 `2809 / 8eaba22a…`，migration 指纹未变。
