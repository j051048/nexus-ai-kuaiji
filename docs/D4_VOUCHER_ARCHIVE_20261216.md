<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# D4 电子凭证档案中心 v1（归档包、缺件清单、指纹、检索、只读导出）

日期：2026-12-16。范围：D4（不含 D1/D3 账务权威与 T+ 导出、D2 T+ 期初迁移、D5 双轨并跑差异对账）。工作包：t19。

## 1. 目标、边界与复用

- **目标**：以期间内**最新冻结月度交付包**为归档依据，建立可检索、可导出的电子凭证归档：归档号 `ARC-YYYYMM-NNNN`、版本只增、归档指纹/依据指纹/条目指纹、缺件清单、按类别/状态/关键字检索、只读 ZIP 导出；归档包与条目**只增、不可改、不可物理删除**；新版本替代旧版本，旧版本保留可查、可下载（标记"已被替代"）；红冲/替代关系以条目字段呈现（单据的 `reversal_of_id`、生成凭证 `generation_voucher_id`、红冲凭证 `reversal_voucher_id`，凭证的 `reversal_of`/`relation_kind`，以及归档版本 `supersedes_id`）。
- **复用**：`MonthlyPackageService`（冻结/签收/快照/清单哈希）、`AccessControl`（账套与公司权限）、统一审计 `audit_events`、交付包向导与现有前端外壳导航。不重写账务内核，不生成第二套凭证或报表。
- **明确不在范围**：真实 PDF/A 转换、OFD 生成、电子签章、CA、可信时间戳、外部档案馆对接。归档 ZIP 内仅为数据库内的清单、证据引用与冻结交付包文件；README、接口 `statement` 与 UI 均明示。真实格式与签章需外部条件，未伪造、未以占位文字冒充实实现。
- **权限**：列表/详情/就绪检查需账套 `read`；建立归档、下载归档需账套 `export`。`export` 由 `AccessControl.book` 统一判定：未配置档案管理岗时沿用既有复核岗/管理者导出能力（`legacy_export`）；配置了 `archive_manager` 岗位时按岗位与既有角色规则判定。服务端逐请求校验，前端隐藏按钮不作为权限控制。公司普通财务成员只有只读能力，不能建立或下载归档。

### 1.1 红冲替代与锁期流程边界（重要）

- 现有账务控制下，会计期间经关账复核并锁期后，任何手工凭证的提交、复核与过账都会被拒绝（403，如「当前期间已关闭或已锁期，不能提交手工凭证」）；`CloseService.reopen` 明确返回 409（重开策略未批准，禁止重开已锁期）；系统不存在更正期或解锁路径。归档依据的冻结月度交付包又以账套已锁期并发布报表为前提（`MonthlyPackageService`）。因此当前产品规则下**无需放宽任何控制**的可测链路是：锁期前用真实服务完成建单→提交→独立复核→申请生成凭证→独立复核入账→申请红冲→独立复核红冲（单据 `reversed`）→重出表/关账/锁期/发布报表/冻结交付包→建立归档 V1、V2。严格的「V1 → 锁期后红冲 → V2」需要新增更正期/重开类产品规则变更，**不在 D4 范围**；本工作包未修改锁期/关账门禁，也未降低任何校验。
- 归档条目如实呈现红冲替代关系：普通红冲不设置单据的 `reversal_of_id`（该列仅为特殊替代场景预留，现有单据红冲流程不写入，实测为 `None`）；单据条目通过 `generation_voucher_id`/`reversal_voucher_id` 指向生成凭证与红冲凭证；凭证条目通过 `reversal_of`/`relation_kind` 表示红冲关系（生成凭证 `reversal_of=None`、`relation_kind=None`；红冲凭证 `relation_kind='reversal'` 且 `reversal_of=生成凭证 id`）；归档版本通过 `supersedes_id` 表达替代。
- 集成测试 `test_red_reversal_chain_is_archived_and_v1_stays_unchanged` 覆盖上述真实红冲链路与锁期门禁：锁期后 `generate_voucher` 403、`close.reopen` 409，且 V1 在建立 V2 后仍可下载、字节与哈希不变。

## 2. 数据模型（SQLite 256 / PostgreSQL 350）

- `nexus_backend/migrations/sqlite/256_voucher_archive.sql` 与 `nexus_backend/migrations/postgres/350_voucher_archive.sql`，均只新增对象，不改历史迁移/校验和。
- `archive_packages`：`id`、`archive_no`（8–32）、`book_id`、`firm_id`、`company_id`、`period`（`YYYY-MM` CHECK）、`version>0`、`source_package_id`/`source_package_version`/`source_manifest_sha256`（复合外键指向 `monthly_delivery_packages(id, book_id, firm_id, company_id)`）、`manifest_json`（`json_valid` 且 ≤200000 字节）、`manifest_sha256`、`items_sha256`、`basis_fingerprint`、`item_count`/`missing_count`、`supersedes_id`（自引用归档包）、`reason`（trim 3–1000）、`idempotency_key`、`request_fingerprint`、`created_by`/`created_at`；`UNIQUE(book_id, version)`、`UNIQUE(book_id, archive_no)`、`UNIQUE(book_id, created_by, idempotency_key)`、`UNIQUE(id, book_id, firm_id, company_id)`、`FOREIGN KEY(book_id, firm_id, company_id) REFERENCES books`。
- `archive_items`：`id`、`archive_id`、`book_id`/`firm_id`/`company_id`、`ordinal>=1`、`category`（`document|attachment|voucher|approval|bank_receipt|invoice|contract|report|delivery|tax`）、`kind`、`ref_id`/`ref_no`、`title`、`version`、`status`、`state`（`captured|missing`）、`sha256`、`size_bytes`、`missing_reason`、`detail_json`（`json_valid` 且 ≤20000 字节）；CHECK 保证 captured 必须有 ref_id 与 sha256、missing 必须无 ref_id/sha256 且填写原因；`UNIQUE(archive_id, ordinal)`；复合外键回指 `archive_packages(id, book_id, firm_id, company_id)`。
- SQLite：`archive_packages` 的 `BEFORE INSERT` 守卫（`accounting_actor_user()`、`accounting_actor_firm()` 与记录一致、账套复核/档案管理岗授权、来源冻结交付包与同账套一致、版本连续、归档号一致等）；`archive_items` 插入守卫校验归档存在、同账套、未越权写入；两表 `UPDATE`/`DELETE` 触发器一律 `RAISE(ABORT, ...)`（不可改、不可删）；`archive_packages` 插入时 `version = MAX+1`、`archive_no` 与期间/版本对应。触发器语法已按 SQLite `CASE ... THEN RAISE(...) END;` 规则复核并通过兼容性/结构/幂等测试。
- PostgreSQL：`accounting.archive_packages` / `accounting.archive_items` 启用并强制 RLS（`accounting.actor_firm()`、`accounting.company_visible(company_id)` 策略），仅授权 `accounting_app` SELECT/INSERT；`REVOKE ALL` 其他角色；`archive_packages_guard()`、`archive_items_guard()` 校验当前 actor、账套授权、来源包完整与版本连续；`archive_immutable()` 拒绝 UPDATE/DELETE；`company_write_table_guard` 公司写入门控触发器（`accounting.lock_company_write(firm_id, company_id)`）；所有函数仅授予使用所需角色，未放宽既有表权限。
- 规范 JSON：`json.dumps(..., sort_keys=True, ensure_ascii=False, separators=(",", ":"))`，SHA-256 小写十六进制。

## 3. 服务与 API

### 3.1 `nexus_backend/app/archive/service.py`（`ArchiveService`）

- 依赖 `Database`、`AccessControl`、`MonthlyPackageService._snapshot`；常量：`MAX_ITEMS=20000`、`PERIOD_PATTERN`、`CATEGORY_ORDER`（delivery、report、tax、document、attachment、voucher、approval、bank_receipt、invoice、contract）、中文 `CATEGORY_LABELS`、`STATE_LABELS`（captured 已归集 / missing 缺件）、`DOCUMENT_LABELS`（五种已确认单据类型）、`ARCHIVE_STATEMENT`（说明不含 PDF/A、OFD、电子签章或可信时间戳）。
- `readiness(actor, book_id)`：只读返回本期（账套期间）冻结交付包、是否可归档、`blockers`（如 `no_frozen_package`）、已有归档版本、`can_archive`（`export` 权限）及最近归档摘要；不创建任何记录。
- `_build_items(conn, book, package, snapshot)`：以冻结交付包快照（`files`）与数据库只读数据构建条目：
  - `delivery`：冻结交付包本身与清单文件（来自 `snapshot["files"]`，含 `manifest_sha256` 校验）；
  - `report`：已发布报表（`published_report.json`）；
  - `tax`：`tax_filings.json` 的当前申报证据；无则记缺件（`tax_filing`）；
  - `document`：本期全部会计单据（`reversal_of_id`、`generation_voucher_id`、`reversal_voucher_id`、附件数、状态等）；草稿→缺件 `document_submission`、待复核→缺件 `document_review`；已批准/已红冲单据缺附件→缺件 `document_attachment`、未生成凭证→缺件 `document_voucher`；
  - `attachment`：未撤回的有效单据附件（含 `sha256`、大小）；
  - `voucher`：本期凭证（含 `reversal_of`、`relation_kind`、`content_fingerprint`、`document_ids`）；
  - `approval`：OA 审批快照；
  - `bank_receipt`：银行回单/流水匹配证据；
  - `invoice`：发票导入批次证据；
  - `contract`：合同/租赁（`lease_contracts`）。
  条目数量上限 `MAX_ITEMS`，超限拒绝（409/422 由服务抛错），不静默截断。`add_missing` 记录缺件类别、编号、标题、原因与引用详情，计入 `missing_count`。
- `create(actor, book_id, request)`：
  - `export` 权限（`_company(actor, book_id, "export")`）；无冻结包 409；读取最新冻结包并 `_snapshot`；
  - 幂等键 `(book_id, created_by, idempotency_key)`：同键同请求指纹直接返回原归档；同键不同指纹 409「幂等标识已用于不同的归档请求」；
  - 版本 = 同账套同期间 `MAX(version)+1`；`archive_no = f"ARC-{period.replace('-', '')}-{version:04d}"`；`supersedes_id` 指向上一个版本；
  - `items_sha256` 为 canonical items 列表哈希；`basis` 包含账套/公司/期间、来源包 id/版本/`manifest_sha256`、报表标识/版本/内容哈希、`items_sha256`、条目与缺件数 → `basis_fingerprint`；
  - `manifest` 含 schema_version、archive_id/archive_no/version、账套/公司/期间、created_by/created_at、source_package_*、report_id/report_version、supersedes_id、basis_fingerprint、items_sha256、item_count/missing_count、reason、categories（各类计数）、statement；`manifest_sha256` 为 manifest 原文哈希；
  - 写 `archive_packages`、`archive_items` 与统一审计 `archive.create`（details 含 kind=voucher_archive、archive_no、version、item_count、missing_count、manifest_sha256、basis_fingerprint）。返回视图含 `is_current`/`status`（current|superseded）。
- `list(actor, book_id, *, period=None, q=None)`：`read` 权限，按期间和 ArchiveNo/说明/归档号关键字过滤，返回版本列表及当前版本标记。
- `detail(actor, book_id, archive_id, *, category=None, state=None, q=None)`：`read` 权限、同账套校验、归档存在校验；返回归档视图、条目（可按类别/状态/关键字筛选）、缺件汇总、来源包与指纹/声明，以及替代关系（`supersedes_id`、被谁替代）；不返回可修改入口。
- `download(actor, book_id, archive_id)`：`export` 权限；先校验 `manifest_json` 与 `manifest_sha256` 一致、条目与 `items_sha256` 一致；校验源交付包仍存在、版本与 `source_manifest_sha256` 一致（被篡改/缺失则 409「归档来源交付包缺失或已被改动」）；生成 **ZIP_STORED、固定时间戳 (1980,1,1)** 的只读 ZIP：`README.html`（归档声明、指纹、清单摘要、排除的格式）、`manifest.json`（原文，哈希等于 `manifest_sha256`）、`items.json`（canonical 列表，哈希等于 `items_sha256`）、`source/{path}`（冻结交付包文件，逐字节一致）；写审计 `archive.download`（details 含 sha256、size_bytes、archive_no、version）；事务内返回字节流。
- `_verified_manifest`、`_load_items` 拒绝任何被改写的归档数据；接口返回结构稳定，供 e2e/前端消费。

### 3.2 路由 `nexus_backend/app/archive/router.py`（`/api/books/{book_id}/archive`）

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/books/{book_id}/archive` | `read` | 归档列表；`period`（`YYYY-MM` 校验）、`q` ≤100 |
| GET | `/api/books/{book_id}/archive/readiness` | `read` | 就绪状态、冻结包、阻断项、可否归档 |
| POST | `/api/books/{book_id}/archive` | `export` | 建立归档（201）；`idempotency_key` 1–100、`reason` trim 3–1000；请求多余字段拒绝（`extra=forbid`） |
| GET | `/api/books/{book_id}/archive/{archive_id}` | `read` | 归档详情与条目；`category`/`state` ≤40、`q` ≤100 |
| GET | `/api/books/{book_id}/archive/{archive_id}/download` | `export` | 只读 ZIP；`Content-Disposition: attachment; filename="voucher-archive.zip"`、`X-Content-Type-Options: nosniff`、`Cache-Control: no-store` |

- 模型 `nexus_backend/app/archive/models.py`：`ArchiveCreate`（`extra="forbid"`、`idempotency_key` 1–100、`reason` strip 3–1000）；`nexus_backend/app/archive/__init__.py` 导出服务。
- `nexus_backend/app/main.py` 已装配 `app.state.archive = ArchiveService(database)` 并注册 `build_archive_router(actor)`；接入点与现有 delivery 路由同模式。

## 4. 前端与入口

- 新增 `src/ArchiveCenter.tsx`、`src/archive-center.css`、`src/archive-types.ts`：
  - 标题「电子凭证档案中心」；左侧「可归档账套」；顶部「本期归档就绪」显示冻结交付包版本/清单哈希、是否可归档、阻断项；
  - 归档说明输入（3–1000 字）+ 确认勾选后「建立归档」/「建立新版本归档」；无冻结交付包时按钮禁用并显示原因；
  - 归档记录列表（ArchiveNo、期间、版本、当前/已被替代、条目数、缺件数、指纹）与关键字检索；详情显示归档号 `ARC-YYYYMM-NNNN`、版本、`manifest_sha256`、`basis_fingerprint`、`items_sha256`、来源冻结交付包、建立时间/人、说明、替代关系；
  - 条目按类别/状态/关键字筛选（captured/missing），缺件显示原因；无结果文案「没有匹配的归档条目。」；
  - 「下载归档包（ZIP）」按钮调用只读导出；下载通知「已下载归档包 ARC-…（ZIP）。」；不提供编辑/删除按钮；
  - 明确声明「不包含 PDF/A、OFD、电子签章或可信时间戳」；
  - 所有按钮能力按服务端返回的 `can_archive`/`permissions` 渲染，实际动作仍由服务端再校验（隐藏 UI 不是权限控制）；
  - 错误与加载状态：显示服务端错误文案（403/404/409/422）；刷新/切换账套/切换期间可检索。
- 导航与菜单：`src/documents-types.ts` 将业务菜单 `voucher-archive` 由 planned 更新为已实现并指向视图 `archive`（说明仍写明不含 PDF/A/OFD/电子签章，真实格式与签章需外部条件）；`src/App.tsx`、`src/AgentNavigation.tsx`、`src/WorkspaceRouteContent.tsx`、`src/workspace-route.ts`、`src/workspace-navigation.ts`、`src/workspace-labels.ts` 注册 `archive` 视图（归属单据导航父级），删除旧路由均未移除。
- 旧测试同步：`src/b10-demo-business-menus.test.ts` 更新 `voucher-archive` 断言（菜单改为已实现、无 `fallbackView`）；`src/p1-documents-workbench.test.ts` 仍通过（11 个菜单映射与未开放能力断言）；`src/v09-navigation.test.ts` 动态校验 `navigationParents` 与 `workspaceViews` 一致，自动覆盖新增 `archive` 视图（文件未改）；`e2e/b10-demo-business-menus.spec.ts` 移动端导航改用 `openNavigation`，wizard 菜单断言同步真实状态。

## 5. 验证与结果

### 5.1 后端

- 新增 `nexus_backend/tests/test_d4_voucher_archive.py`（5 个测试）：
  - `test_archive_freezes_latest_package_and_downloads_readonly_zip`：冻结最新交付包→建归档→ZIP 内容/manifest/items 哈希与 `manifest_sha256`/`items_sha256` 一致→审计；
  - `test_archive_create_is_idempotent_and_versions_are_append_only`：同键幂等、同键不同请求 409、V1/V2 只增、`ARC-202610-0001`/`0002`、`supersedes_id`、旧版本 superseded、数据库 UPDATE/DELETE 抛 `sqlite3.IntegrityError`；
  - `test_archive_requires_frozen_package_read_access_and_export_rights`：无冻结包 409、`readiness.blockers` 含 `no_frozen_package`、公司财务成员只读 403 且 `can_archive=False`、无账套授权 404、跨账套 404、账套复核成员可建可下；
  - `test_archive_list_period_filter_and_source_package_integrity`：期间/关键字筛选 + 源交付包被篡改时下载 409。
  - `test_red_reversal_chain_is_archived_and_v1_stays_unchanged`（红冲替代全流程，2026-12-16 复核补充）：真实单据链（`close_case` 夹具中的制单人制单提交、独立复核人批准；财务 `finance` 申请生成凭证/红冲，会计 `accountant` 独立复核入账）生成凭证并红冲；重出表→独立复核→预检→关账复核→锁期→发布报表→冻结交付包（关联新报表）；建立归档 V1（`ARC-202610-0001`）、V2（`ARC-202610-0002`，`supersedes_id=V1`）；断言 V1 为 `superseded` 且两次下载字节相同、manifest 哈希仍为 V1 原值；V2 单据条目 detail 含 `status=reversed`、`reversal_of_id=None`、正确的 `generation_voucher_id`/`reversal_voucher_id`，生成凭证条目 `reversal_of=None`/`relation_kind=None`，红冲凭证条目 `reversal_of=生成凭证 id`/`relation_kind='reversal'`/`source_kind='reversal'`；锁期后仍可建单/提交/复核，但 `generate_voucher` 抛 403（文案含「已锁期」或「当前期间已关闭」），`close.reopen` 抛 409，随后 V1/V2 下载内容不变。复用 P1_02 真实服务与独立复核，不直接插凭证、不绕过复核。测试仅改测试文件，未改实现与迁移。
- 命令与结果（项目 `.venv` Python，2026-12-16 复核补充后重跑）：
  - `pytest nexus_backend/tests/test_d4_voucher_archive.py` → **5 passed（39.31s）**；
  - `pytest nexus_backend/tests/test_d4_voucher_archive.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_monthly_delivery_package.py nexus_backend/tests/test_qs01_migration_integrity.py nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_ag00_migration_idempotency.py` → **53 passed（140.66s）**；
  - `pytest nexus_backend/tests/test_p1_02_document_vouchers.py nexus_backend/tests/test_p0_close_dependencies.py nexus_backend/tests/test_monthly_delivery_package.py` → **71 passed（335.33s）**（相关旧回归）；
  - `.\.venv\Scripts\python.exe -m ruff check nexus_backend/app/archive nexus_backend/app/main.py nexus_backend/tests/test_d4_voucher_archive.py` → All checks passed；本轮复跑 `ruff check nexus_backend\tests\test_d4_voucher_archive.py` → All checks passed；
  - `python scripts/check_migration_idempotency.py` → exit 0（仅提示动态 DDL 需真实 PostgreSQL 重放）。
- 迁移说明：新增 SQLite 256 / PostgreSQL 350。SQLite 256 触发器中 `CASE ... THEN RAISE(...); END;` 的多余分号已修正为 `THEN RAISE(...) END;`（8 处），兼容性/结构/完整性测试在 52 passed 中通过；未修改任何历史迁移或校验和。
- 未执行：真实 PostgreSQL 16/17 实跑（无独立实例/授权），因此 `deploy/release/migration-review.json` 保持 `status: pending_postgres_apply`。

### 5.2 前端与 e2e

- 新增 `src/d4-voucher-archive.test.ts`；相关 `src/b10-demo-business-menus.test.ts`、`src/p1-documents-workbench.test.ts`、`src/v09-navigation.test.ts` 与 D4 测试共 **4 文件 / 35 passed**；全量 `npx vitest run` → **193 文件 / 1688 passed**。
- `npm run typecheck`、`npm run lint` → exit 0；`npm run build` → 成功（4.37s，构建时使用仓库内 TEMP，避免系统 TEMP 权限问题）。
- 新增 `e2e/d4-voucher-archive.spec.ts`（2 个测试）：
  1. 「D4 电子凭证档案中心：冻结依据、归档号/版本/指纹、缺件筛选、只读与 ZIP 导出」：真实后端 + 合成账套 + 真实冻结交付包流程；校验财务只读 403、无权限 404、建立 `ARC-202610-0001`（V1）、归档指纹/依据指纹/来源包/声明可见、缺件筛选与搜索、ZIP 下载后校验 PK 头及 `manifest.json`/`README.html`、建立 V2 后 V1 标记已被替代且仍可下载、无修改/删除入口、无横向溢出、刷新后仍可检索；
  2. 「D4 电子凭证档案中心：无冻结交付包时服务端阻止归档并显示缺件阻断」：无冻结包时 POST 409 且 UI 显示阻断项，移动端 390×844 无横向溢出。
- 命令与结果：`npx playwright test e2e/d4-voucher-archive.spec.ts` → **2 passed**；`npx playwright test e2e/b10-demo-business-menus.spec.ts` → 通过（含移动端折叠导航修复）；旧回归 `e2e/p1-documents-workbench.spec.ts` → **5 passed（46.5s）**。
- 截图 6 张存 `tmp_test/d4-voucher-archive/`：`01-readiness.png`、`02-archive-detail.png`、`03-missing-items.png`、`04-downloaded.png`、`05-superseded-version.png`、`06-no-package-mobile.png`。
- e2e 用固定合成数据（formal seed + 伪造演示账号），不使用真实客户数据或生产凭据；归档 ZIP 内容在测试中实际解析。

## 6. 候选指纹与迁移复核

- 重新计算（`scripts/release_candidate.py` 流程，未手改回执；2026-12-16 红冲替代测试补充后）：HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`；source **2915 文件 / `18c7eea9983d5f34ea96ec2da6583909327ad589b489bc339522419a63192ff0`**；migration **596 文件 / `378360511275c5f4e3705d5eb578bf8c9fb4b00c2a114ed62cf22fc1e619d2de`**；`worktree_clean=false`（基线未提交且其他成员并行改动）。本轮仅修改测试文件 `nexus_backend/tests/test_d4_voucher_archive.py` 与文档（文档不在 release_candidate 源清单），因此 source 指纹随测试变化；迁移指纹与上一记录一致（未被本轮改动），`deploy/release/migration-review.json` 未改动。此后任何源码改动须重新核对。
- `deploy/release/migration-review.json` 已按当前候选同步：`candidate_migration_sha256` 为 `378360511275c5f4e3705d5eb578bf8c9fb4b00c2a114ed62cf22fc1e619d2de`，**保持 `pending_postgres_apply`**；apply_evidence/notes 记录 596 文件（339 PostgreSQL + 257 SQLite），新增叙述 SQLite 258 / PostgreSQL 352（`tplus_recon`，D5 进行中），并保留 257/351、256/350、255/349 等候选对；旧 570 文件 PG 证据（`a7a68b7b…`）仅作 stale boundary，不覆盖当前迁移。
- 发布阻塞不变：无真实 PG16/17 实跑与同候选 CI 证据、无 commit/push/deploy 授权、无 release plan/人工批准；未手改任何回执或证据。

## 7. 剩余风险与未覆盖

- 真实 PostgreSQL 16/17 的应用、RLS、触发器、`GRANT` 与 258/352 动态 SQL 尚未在真实实例验证；`migration-review` 保持 `pending_postgres_apply`。
- 真实 PDF/A、OFD、电子签章、CA 与可信时间戳未实现（已明确声明，不用占位伪装）。
- e2e 使用合成数据与本地浏览器；真实客户数据、真实试点、生产凭据未使用。
- 归档是"建立时冻结"的快照：之后单据/凭证变化不会回写旧归档；如需体现后续红冲或补件，须建立新版本归档（`supersedes_id` 指向旧版），不修改旧版本；归档条目字段已携带红冲关系，但未实现自动触发新版本。
- 锁期后红冲被现有账务门禁（403）与重开禁止（409）阻断，严格「V1→锁期后红冲→V2」需产品规则变更（如更正期），不在 D4 范围；D4 测试在锁期前完成红冲再冻结归档，且未放宽任何控制（详见 1.1）。
- 未 commit、未 push、未 deploy。
