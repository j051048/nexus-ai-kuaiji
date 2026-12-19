<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# D2 T+ 期初迁移（批次 / 版本核验 / 冻结回执）

- 日期：2026-12-16
- 负责：authority-finance（t18，D2）
- 结论：本地工程验收通过；未 commit/push/deploy；未使用真实客户数据或生产凭据；未连接任何 T+ 系统。
- 新增迁移：`nexus_backend/migrations/sqlite/257_tplus_opening_migration.sql`、`nexus_backend/migrations/postgres/351_tplus_opening_migration.sql`（未改任何历史迁移与校验和）。

## 1. 范围与边界

D2 目标：将 T+ 的科目表、期初余额、往来余额、资产、合同/租赁五类期初资料一次性迁移进系统，支持批次、原件留存、版本化核验、差异清单导出与冻结回执。

- 复用既有基础设施：`AttachmentStore`（原件存储与 SHA-256）、`inspect_file`（CSV/XLSX 解析与格式校验）、`AccessControl.book`（账套 `read/edit/review` 权限）、`LedgersService._audit`（统一 `audit_events` 审计）与 `legacy_migration` 的“版本快照指纹 + 冻结回执”语义；迁移表独立新建（SQLite 257 / PG 351），**不修改 `legacy_migration`、任何历史迁移与服务**。
- 不写正式账套/凭证/余额表：本迁移只产出“核验通过的期初迁移记录与冻结回执”，不自动生成凭证、不自动入账、不自动核对或记账；后续启用/过账仍由既有账簿流程人工完成。
- 台账字段与精度：金额按精确十进制解析（拒绝负数、非法格式），金额一律以分（int cents）保存与比较；不做模型计算。
- 原件不可变：上传即存原件与 SHA-256；重传同一类别产生新上传记录并成为当前有效文件，旧版本与原件永久保留可追溯；冻结后禁止上传/重建/再次冻结。
- 期间约束：批次迁移截止期间 `cutover_period` 必须等于账套期间且账套期间为 `open`；期间关闭/冻结的账套不可新建批次或推进版本。

## 2. 数据模型（SQLite 257 / PostgreSQL 351）

SQLite 表（`nexus_backend/migrations/sqlite/257_tplus_opening_migration.sql`）：

- `tplus_opening_batches`：公司/账套/迁移截止期间/来源系统/外部账套/状态（`collecting`、`ready`、`blocked`、`frozen`）/`latest_version`/`frozen_version`/`frozen_fingerprint`/`create_key` 幂等键/乐观锁 `version`/创建与更新时间；`UNIQUE(book_id, create_key)`。
- `tplus_opening_uploads`：原始上传（类别、文件名、大小、SHA-256、存储键、媒体类型、上传人/时间），仅追加、不可改/删。
- `tplus_opening_files`：批次-类别-上传绑定；同类别切换有效上传时保留历史记录。
- `tplus_opening_versions`：版本号、状态（`ready`/`blocked`）、记录/差异/阻断计数、`snapshot_sha256`、`report_json`（含 `build_key` 与请求指纹，支持同键幂等重放），仅追加。
- `tplus_opening_records`：版本内迁移记录（类别、外部键、负载 JSON、行指纹），仅追加。
- `tplus_opening_differences`：版本内差异（类别/键/校验代码/严重级别/说明/行号），仅追加。
- `tplus_opening_receipts`：冻结回执（版本、`snapshot_sha256`、`receipt_sha256`、冻结人、时间、原因、备注），仅追加。
- `tplus_opening_events`：批次事件（`batch_created`、`batch_frozen` 等），仅追加。

守卫（SQLite 触发器，PG 对应 `*_guard_trg` 与公司写入门控 `*_company_write`）：

- 批次：身份字段（`firm_id/company_id/book_id/ledger_id/cutover_period/source_system_key/external_book_id/create_key/create_fingerprint/created_by/created_at`）不可改；禁止删除；冻结后不可变更；`version` 只增不减；状态/冻结字段只允许受控转换。
- 上传/文件/版本/记录/差异/回执/事件：禁止 UPDATE/DELETE（仅批次主表可递增版本与更新状态/冻结信息）；跨表插入校验归属与版本存在性。
- PostgreSQL：全部表 `ENABLE` + `FORCE ROW LEVEL SECURITY`，按租户 `firm_id` 策略、最小权限授权（`SELECT/INSERT` 或受控 `UPDATE`）、行守卫触发器与公司写入门控，与既有 `tplus_ledger_authority` 迁移风格一致。

## 3. 服务与 API（`nexus_backend/app/tplus_opening/`）

模块：`models.py`（模板定义、输入模型、差异码/状态常量）、`service.py`（`TplusOpeningService`，约 1600 行，无模型参与计算）、`router.py`（`/api/tplus-opening`）、`__init__.py`；`app/main.py` 装配服务与路由（`build_tplus_opening_router(actor)`）。

路由（全部要求登录身份；账套权限在服务内按 `AccessControl.book` 再校验）：

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/tplus-opening/templates` | read | 五类模板列定义、必填列、字段说明、示例 |
| GET | `/api/tplus-opening/batches?book_id=` | read | 批次列表（分页） |
| POST | `/api/tplus-opening/batches` | edit | 创建迁移批次（`create_key` 幂等、请求指纹不一致返回 409） |
| GET | `/api/tplus-opening/batches/{batch_id}` | read | 批次详情（版本摘要、当前有效文件、权限 `edit/review/can_freeze`） |
| POST | `/api/tplus-opening/batches/{batch_id}/uploads` | edit | multipart 上传 CSV/XLSX 模板原件（类别、`expected_version`、`upload_key` 幂等；CSV/XLSX 表头必填列校验） |
| POST | `/api/tplus-opening/batches/{batch_id}/builds` | edit | 依据当前有效文件构建新版本（`expected_version` 乐观锁、`build_key` 幂等重放），进行跨表/跨列校验并生成记录与差异 |
| POST | `/api/tplus-opening/batches/{batch_id}/freeze` | review 且独立 | 冻结最新 `ready` 版本并出具回执（`confirmed=true` 必须显式确认；批次与最新版本创建人不可自冻） |
| GET | `/api/tplus-opening/batches/{batch_id}/receipt` | read | 冻结回执与批次状态 |
| GET | `/api/tplus-opening/batches/{batch_id}/versions/{version}` | read | 指定版本详情（含差异列表） |
| GET | `/api/tplus-opening/batches/{batch_id}/records` | read | 版本迁移记录（类别过滤、分页） |
| GET | `/api/tplus-opening/batches/{batch_id}/differences` | read | 版本差异校验报告 |
| GET | `/api/tplus-opening/batches/{batch_id}/differences/download` | read | 差异清单 CSV（UTF-8 BOM，含校验代码/级别/说明） |

关键行为：

- 幂等：`create_key`（创建批次）、`upload_key`（上传）、`build_key`（构建）；同一幂等键不同请求内容返回 409；相同请求重放返回原结果并标记 `idempotent_replay=true`，不新增批次/版本/记录。
- 并发：创建/上传/构建/冻结均带乐观版本（`expected_version`）校验，版本过期返回 409；批量更新使用 `WHERE version=?` 防止丢失更新。
- 权限与隔离：所有查询/写入按 `book_id` 解析公司/账套并用 `AccessControl.book(conn, actor, book_id, capability)` 校验；跨事务所/跨公司不可见；只读成员不可上传/构建/冻结；复核冻结需 `review` 且独立（非批次创建人、非最新版本创建人）。
- 冻结回执：`receipt_sha256` 对批次、版本、`snapshot_sha256`、冻结人/时间、原因/备注计算；回执只追加；冻结后批次不可再上传/构建/冻结；审计事件 `tplus_opening.create/upload/build/freeze` 写入统一 `audit_events`（列 `details`）。

模板类别（至少提供 `accounts` 科目表 与 `balances` 期初余额；可选 `open_items` 往来余额、`assets` 资产、`contracts_leases` 合同与租赁）：

- `accounts` 必填列：科目编码、科目名称、科目类别、余额方向；可选上级科目编码、是否末级、辅助核算。
- `balances` 必填列：科目编码、会计期间、余额方向、期初余额；可选期初数量、辅助核算类型、辅助核算编码、来源编号。
- `open_items` 必填列：往来类型、单位名称、科目编码、会计期间、方向、金额；可选到期日、单据号、来源编号。
- `assets` 必填列：资产编号、资产名称、资产类别、原值、累计折旧、净值、入账日期；累计减值/来源编号等可选。
- `contracts_leases` 必填列：合同编号、合同类型、对方名称、开始日期、结束日期、合同金额、每期金额、期数、已执行期数；租赁负债/使用权资产等可选。

## 4. 校验规则与差异码

构建版本时对当前有效文件逐行解析并做跨表核验，差异按严重级别（blocking/warning）登记在版本差异中；存在 blocking 差异时版本 `result=blocked`、批次 `status=blocked`，不得冻结。

| 校验代码 | 触发条件 |
|---|---|
| `CATEGORY_MISSING` | 缺少 `accounts` 或 `balances` 必需类别 |
| `CATEGORY_NOT_PROVIDED` | 可选类别未提供（提示，不阻断） |
| `INVALID_ROW` | 行格式/类型/金额/日期/枚举值非法或超长 |
| `DUPLICATE_KEY` | 同类别内外部键（或来源键）重复 |
| `ACCOUNT_PARENT_UNKNOWN` | 科目上级代码不在科目表中 |
| `BALANCE_ACCOUNT_UNKNOWN` | 期初余额/往来/科目引用不存在 |
| `OPEN_ITEM_NO_BALANCE` | 往来余额没有对应科目期初余额 |
| `ASSET_NET_VALUE_MISMATCH` | 资产净值 ≠ 原值 − 累计折旧 − 累计减值 |
| `CONTRACT_SCHEDULE_MISMATCH` | 合同/租赁期数、每期金额与合同金额不一致，或已执行期数越界 |
| `LEASE_FIELDS_MISSING` | 租赁类型缺少租赁负债/使用权资产等必要字段 |
| `OPENING_NOT_BALANCED` | 期初余额借方合计 ≠ 贷方合计（逐分比较） |

跨类别核验还包含期间等于截止期间、余额方向合法、资产入账日期格式、合同开始不晚于结束等。

## 5. 测试与真实验证结果（项目 `.venv`）

新增测试：`nexus_backend/tests/test_d2_tplus_opening.py`（5 用例，复用 `test_p1_02_document_vouchers.py` 的合成 `docs` 账套夹具与只读成员构造）。覆盖：

1. `test_templates_batch_create_idempotency_and_permissions`：模板清单；创建批次幂等（同键同指纹重放不新增、同键异指纹 409）；只读成员（firm viewer + book viewer）创建被拒；期间不等/关闭被拒。
2. `test_upload_build_freeze_and_immutability`：上传科目表+期初余额与非法文件格式拒绝；上传幂等；构建版本（借贷不平阻断→修正后 ready）；记录/差异按类别可查；差异 CSV 下载（UTF-8 BOM、含“校验代码”）；冻结需 `confirmed=true`、需 `review` 权限、需独立复核人；冻结回执含快照/回执 SHA 并写 `audit_events(details)`；冻结后上传/构建/再冻结被拒；版本与回执不可改。
3. `test_blocking_differences_rebuild_then_freeze`：缺类别阻断、余额不平仍阻断、重建新版本不删除旧版本；补齐后新版本 ready 并可由独立复核人冻结；旧版本/差异/回执保留可追溯。
4. `test_cross_firm_isolation_and_read_permissions`：跨事务所成员不可见/不可操作；只读成员可读不可上传/冻结；复核岗位权限口径（`review=True`）。
5. `test_http_tplus_opening_routes`：`TestClient` + 真实 HTTP 会话鉴权全链路（GET templates → POST batches → multipart 上传 → POST builds → GET detail/receipt/records/differences/download → POST freeze 403/201 路径），验证 HTTP 路由、权限边界（employee 无访问、创建人 `can_freeze=false`、复核人 `can_freeze=true`）。

执行命令与真实结果：

- `& .\.venv\Scripts\python.exe -m pytest nexus_backend\tests\test_d2_tplus_opening.py -q` → **5 passed, 1 warning in 27.70s**（首次 5 个用例失败已定位并修复：只读权限夹具、`audit_events.details` 列名、差异 CSV bytes 解码、创建人独立性断言，未放宽任何业务校验）。
- 旧回归 + 迁移：`test_d2_tplus_opening.py test_d1d3_tplus.py test_stage13_migration_api.py test_stage13_migration_workflow.py test_stage13_legacy_settlements.py test_migration_structure.py test_migration_compatibility.py test_release_deploy_contract.py` → **85 passed, 1 warning in 186.31s**。
- `python -m ruff check nexus_backend\app\tplus_opening nexus_backend\app\main.py nexus_backend\tests\test_d2_tplus_opening.py` → `All checks passed!`（exit 0）。
- `python scripts\check_migration_idempotency.py` → exit 0（动态 SQL 对 349/350/351 的 `EXECUTE` 提示需真实 PostgreSQL 重放，属既有扫描器说明）。
- 未改动 `src/`、`e2e/`、`package.json` 等前端范围，故未新增/重跑前端构建（无前端影响）；未新增前端页面。

## 6. 迁移复核与候选指纹

- `deploy/release/migration-review.json` 已同步：候选迁移 594 文件（338 PostgreSQL + 256 SQLite），`candidate_migration_sha256=a92086fce0986bf24f5f31b028b7d3f592678050b1f87b46198064f4adf143b0`，状态保持 `pending_postgres_apply`；新增对 SQLite 257 / PostgreSQL 351（T+ 期初迁移表、只追加/防删/身份守卫、RLS、主键与租户策略、公司写入门控）的说明；A1 旧 570 文件 PG16/17 证据仅作 stale boundary，不覆盖当前 594 文件候选。
- 候选指纹（收尾复算，2026-12-16，迁移复核同步后）：HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`；source **2906 文件** / `faa9de3dd9a6ee86eb58578c69b07fa83a69bbf1b1a0a2a3e89ffa7ae8fc9764`（docs 不在 source inventory；并行成员在期间可能继续改动源码）；migration **594 文件** / `a92086fce0986bf24f5f31b028b7d3f592678050b1f87b46198064f4adf143b0`；`worktree_clean=false`。
- 未 commit / push / deploy。未使用真实客户数据、生产凭据或真实 T+ 连接。

## 7. 剩余阻塞与边界

- 新迁移（SQLite 257 / PostgreSQL 351）尚未在真实 PostgreSQL 16/17 实例重放；RLS、触发器、`EXECUTE` 动态策略与运行时角色权限证据待具备独立 PG16/17 实例后由迁移负责人按流程验证并更新 `migration-review.json`，当前保持 `pending_postgres_apply`。
- 缺同候选的 `check_release_candidate.py --mode technical` 所需 PG16/17 证据、远端 CI、恢复/构建证据与人工批准；未伪造任何门禁回执。
- `check_release_candidate.py --mode technical` 需显式 `--pg16/--pg17` 证据文件，当前缺失，未伪造。
- 外部条件（T+ 客户模板字段最终确认、客户授权与脱敏样例）未取得；当前模板按通用 T+ 标准期初字段设计，客户字段差异需在试点资料到位后按模板版本扩展（不改历史迁移）。
- 本次未新增前端工作台；若后续要求像 D1/D3 一样提供期初迁移页面，可复用 `/api/tplus-opening` 路由与既有原件下载能力补齐（当前通过 API + 测试验收）。
