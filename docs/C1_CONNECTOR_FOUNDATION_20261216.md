<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# C1 连接器底座：统一适配器契约、模板版本、CSV 导入与错误池验收（2026-12-16）

## 1. 范围与实现方式

本项实现"连接器底座"能力，只做**模板登记与本地 CSV 适配**，不连接真实外部系统、不发起任何外部网络请求、不伪造接口回执；税务发票清单与 T+ 期初余额两个通道共用同一适配器契约，复用 `integrations` / `import_wizard` 的分隔符解析、文件存储与模板/版本思路，不重造任务系统。

### 后端（`nexus_backend/app/connectors/`）

- `adapters.py`：统一适配器契约 `ConnectorAdapter`（`channel`、`template_name`、`all_fields()`、`parse_row(values, options)`、`_external_key`），交付两个通道：
  - `tax_invoice_list`（税务发票清单登记模板）：发票代码、发票号码、开票日期、销方名称、购方名称、金额、税额、价税合计、发票状态；校验日期存在性/发票状态/金额与税额分位一致性；`_external_key` = 发票代码:发票号码。
  - `tplus_opening`（T+ 期初余额登记模板）：科目编码、科目名称、方向（借/贷）、期初余额、期间；校验科目名称长度、方向、金额分位。`get_adapter(channel)` 与 `adapter_contract()` 输出契约清单（给前端和 `/adapters` 接口使用）。
- `service.py`（`ConnectorService`）：
  - **模板版本登记**：`register_template(actor, book_id, payload)` 记录模板名称、通道、字段映射（header→canonical field）、选项与校验规则；同名模板版本递增，历史版本只读不可改，启用/停用显式操作；模板与账套隔离，登记前校验通道存在与映射必填字段。
- **导入任务**：`create_import`（模板版本绑定、CSV 文本/文件上传、幂等键、SHA-256 指纹），按状态机 queued→running→succeeded/failed/partial；同一幂等键不重复建任务；`run_import`/`run_due` 执行解析：使用 `import_wizard` 的 CSV 解析（UTF-8/UTF-8-SIG/GB18030 探测、`csv.Sniffer` 分隔符、表头归一化），逐行生成**行级回执**（原始行、规范化值、状态 valid/duplicate/skipped/invalid、错误码与消息），错误行进入错误池；已登记记录按 `external_key` 查重，重复行标记 duplicate 并保留证据，不重复入账；`cancel_import`/重试按状态与版本校验。
- **调度边界（重要）**：通道的 `schedule_minutes` / `next_run_at` 只是**到期调度配置**；`run_due` 仅由外部 cron/调度器或操作员调用 `POST /api/connectors/imports/run-due`（或工作台“执行到期调度”按钮）触发，**C1 不内置后台定时器**，也未接入现有 `scheduler.runner` 循环；UI 与文档不得表述为“自动定时执行”。`run_due` 仅把已登记且已到期的排队导入任务按顺序执行，不主动拉取外部系统。
  - **记录登记**：解析通过的行写入 `connector_records`（`unique(book_id, channel, external_key)`），接受后的记录以记录/行号/导入任务/模板版本可追溯，作为本地合成/脱敏验证数据，不自动生成凭证或过账。
  - **错误池**：`connector_errors` 汇聚错误行，支持 `takeover`（接管，记录处理人）、`retry`（提交更正 JSON 字段→重新校验→成功则解决并登记记录；失败保留错误并追加尝试次数/最近错误，不删除原始行）、`resolve`（人工忽略，备注至少 2 字）；错误处理全程写 `connector_audit_events` 与只追加的事件流水；未解决错误不能静默关闭、不能删除证据。
  - **审计**：`connector_audit_events` 记录模板登记/启停、导入创建与执行、错误接管/重试/忽略、通道配置更新，含操作者、前后状态、时间与对象引用。
  - **通道配置**：按账套保存通道启用/停用与默认模板（`PUT /channels/{channel}`），`GET /adapters` 返回契约与字段，`GET /overview` 返回通道数、模板数、导入任务统计（总数/已登记/重复跳过/校验失败）、待处理错误数与最近导入。
  - 权限沿用 `AccessControl` 账套 `edit`/`review` 能力与公司隔离；所有查询按账套作用域过滤，跨账套/跨公司不可见。
- `router.py`：`build_connectors_router(actor_dependency)`，前缀 `/api/connectors`，端点：`GET /adapters`、`GET /overview`、`GET /channels`、`PUT /channels/{channel}`、`GET /templates`、`POST /templates`、`POST /imports`、`GET /imports`、`POST /imports/run-due`、`GET /imports/{id}`、`POST /imports/{id}/run`、`GET /errors`、`GET /errors/{id}`、`POST /errors/{id}/takeover`、`POST /errors/{id}/retry`、`POST /errors/{id}/resolve`、`GET /audit`。
- `main.py`：装配 `ConnectorService` 并挂载连接器路由；契约测试与回归确认不改变既有路由。

### 前端（`src/`）

- `connectors-types.ts`：连接器、模板、导入任务、行级回执、错误、审计、概览、契约与表单类型；纯函数 `connectorDefaultMapping`、`emptyTemplateDraft`、`templatePayload`、`templateDraftErrors`、`connectorErrorActionState`、`errorCorrectionFields`、`parseCorrectionsJson`、`errorCorrectionText`、`connectorImportTone`、`connectorErrorTone`、`sampleCsvHeader`、`connectorsQuery`、`safeConnectorUrl`（仅放行 http/https）。
- `ConnectorsWorkbench.tsx`：账套台账分区下新增"连接器"工作台，五个分区（`role=group aria-label="连接器分区"`）：通道与概览、导入任务、错误处理、模板登记、审计日志。展示适配器契约与"模板登记模式，不连接外部系统，不虚构接口回执"提示；登记模板版本并查看版本列表（历史版本只读）；创建 CSV 导入任务、选择模板版本/幂等键、查看行级回执（有效/重复/校验失败）；错误处理可接管、填写更正 JSON 重试、人工忽略；审计日志与概览统计；无账套时显示"尚未选择账套"空态。
- `connectors.css`：连接器工作台样式（`cn-*` / `cn-metric-*` 等），沿用现有视觉变量。
- `ledgers-types.ts`：`LedgerSection` 增加 `'connectors'` 及分区描述。
- `DocumentsWorkbench.tsx`：台账分区渲染连接器工作台（传递当前账套 `bookId` 与切换函数）。

### 数据模型与迁移（新增前向迁移，未修改历史迁移/校验和）

- SQLite：`nexus_backend/migrations/sqlite/252_connectors.sql`
- PostgreSQL：`nexus_backend/migrations/postgres/346_connectors.sql`

新增表：`connector_channels`、`connector_templates`、`connector_imports`、`connector_import_rows`、`connector_records`、`connector_errors`、`connector_audit_events`。约束要点：

- 通道/导入状态/行状态/错误状态 CHECK；模板版本唯一与历史不可变守卫；已接受记录唯一（账套+通道+外部键）；错误行接管/重试/解决的状态流转守卫；审计事件只追加（禁止 UPDATE/DELETE）；删除守卫；公司写入门控。
- PostgreSQL 版本对七张表启用并强制 RLS，使用既有 `accounting.company_visible` / `accounting.book_allowed` 策略，`REVOKE ALL FROM PUBLIC` 后按最小权限授权（`accounting_app` SELECT/INSERT，必要更新仅授予对应表）。

## 2. 改动文件清单

- 后端新增：`nexus_backend/app/connectors/__init__.py`、`adapters.py`、`models.py`、`service.py`、`router.py`
- 后端修改：`nexus_backend/app/main.py`（装配服务、挂载路由）
- 迁移新增：`nexus_backend/migrations/sqlite/252_connectors.sql`、`nexus_backend/migrations/postgres/346_connectors.sql`
- 后端测试新增：`nexus_backend/tests/test_c1_connectors.py`
- 前端新增：`src/connectors-types.ts`、`src/ConnectorsWorkbench.tsx`、`src/connectors.css`、`src/connectors.test.ts`
- 前端修改：`src/ledgers-types.ts`、`src/DocumentsWorkbench.tsx`
- 真实浏览器 e2e 新增：`e2e/c1-connectors.spec.ts`（截图 6 张存 `tmp_test/c1-connectors/`）
- 回执同步：`deploy/release/migration-review.json`（状态保持 `pending_postgres_apply`）
- 文档：本文件；`docs/CURRENT_ACCEPTANCE.md` 登记 C1 行

## 3. 执行命令与真实结果

| 命令 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_c1_connectors.py -q` | **7 passed**（适配器契约与两通道、模板版本不可变、CSV 导入行级回执与重复跳过、错误池接管/更正重试/人工忽略、审计与概览、定时执行仅调度已登记队列、跨账套隔离、HTTP 路由） |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_c1_connectors.py nexus_backend/tests/test_b8_b9_exception_pool_metrics.py nexus_backend/tests/test_etax_connector.py -q` | **28 passed**，1 warning（57.18s） |
| `.venv\Scripts\python.exe -m ruff check nexus_backend/app/connectors nexus_backend/app/exception_pool nexus_backend/app/main.py nexus_backend/tests/test_c1_connectors.py` | 通过（All checks passed） |
| `.venv\Scripts\python.exe scripts\check_migration_idempotency.py` | 退出 0（静态扫描；动态 DDL 仍需真实 PostgreSQL 重放确认，见下） |
| `npm run typecheck` | 通过（exit 0） |
| `npm run lint` | 通过（exit 0） |
| `npx vitest run src/connectors.test.ts` | **11 passed** |
| `npx vitest run`（全量） | **189 文件 / 1666 passed** |
| `npm run build`（`TEMP/TMP` 指向仓库内目录） | 通过（vite build 4.37s，仅有既有 chunk 体积提示） |
| `npx playwright test e2e/c1-connectors.spec.ts --reporter=line`（真实前后端 + 合成账套） | **1 passed**（25.1s）：登记自定义发票模板版本 → 选择模板导入含 1 条有效行与 1 条非法日期的 CSV → 查看行级回执与 SHA-256/幂等键 → 错误处理中接管并更正日期重试成功（第 2 次尝试）解决 → 审计日志含模板登记/导入创建/错误重试 → 概览回看待处理错误 0、导入任务 1；截图 6 张存 `tmp_test/c1-connectors/` |
| `.venv\Scripts\python.exe -c "from scripts.release_candidate import candidate_fingerprint; ..."` | 见下（候选指纹） |
| `.venv\Scripts\python.exe scripts\check_release_candidate.py --pg16 <dir> --pg17 <dir> --mode technical` | 按设计 **blocked**（exit 1）：缺同候选 N02/N03 PG16/17 证据文件，未伪造证据；候选 HEAD/source/migration 指纹已输出 |

说明：e2e 中 `npx playwright test` 使用项目 `.venv\Scripts` 加入 PATH 以便启动后端；Playwright 单个测试设置 `test.setTimeout(240_000)`，修复了先前的元素严格匹配与 `getByLabel` 包装文本问题（为 `select`/`textarea` 增加 `aria-label`）。

## 4. 迁移与复核状态

- 当前迁移文件数 **584**（PostgreSQL 334 + SQLite 250），`candidate_migration_sha256 = 617850095eb1d254a97bb6633d791865f5daadb4af0f8fc97b5bedb5d1b023b7`。
- 本项新增 SQLite 252 / PostgreSQL 346；`deploy/release/migration-review.json` 已同步为新候选迁移指纹，状态维持 **`pending_postgres_apply`**：
  - A1 的本地 PG16.15/17.11 实跑证据（`tmp_test/a1-pg-20261215/upgrade/pg16.json`、`pg17.json`）仅覆盖旧 570 文件候选（`a7a68b7b…`），**不能**覆盖 SQLite 246–252 / PostgreSQL 340–346；不得用旧证据覆盖新迁移。
  - 需在真实 PostgreSQL 16/17 独立实例上重放当前 584 文件迁移（含 RLS/触发器）并经 `scripts/verify_migration` 等流程后方可升为 `verified`；本环境未取得该实跑授权/实例。
- 未手改任何回执或证据文件（`migration-review.json` 按仓库流程随候选指纹同步状态字段，未把状态改为通过）。

## 5. 候选指纹与发布阻塞

候选指纹（2026-12-16 收尾，含并行改动）：

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`（未提交，`worktree_clean=false`）
- source：**2849 文件** / `f306ed1453d59846bc58b212e602ddd4aff965b819ccf0721df02eeb03088001`
- migration：**584 文件** / `617850095eb1d254a97bb6633d791865f5daadb4af0f8fc97b5bedb5d1b023b7`

`check_release_candidate.py --mode technical` 输出 `controlled-release-check-v1`：`status=blocked`、`readiness=blocked`、`deployment_authorized=false`、`remote_state_verified=false`、`approval_verified=false`，errors 为缺 PG 证据文件；候选指纹与上面一致。

剩余阻塞与边界：

- 未授权 commit/push/deploy；未跑同候选远端 `accounting.yml` CI、N02/N03 PG16/17 新迁移证据、P01 恢复/构建三阶段证据、发布计划与人工批准。
- 仅使用本地合成/脱敏数据，未连接真实税务/T+ 通道或使用真实客户数据/生产凭据；连接器当前为"模板登记模式"，不宣称真实接口已对接。
- 外部通道真实对接与试运行以客户书面授权和测试/生产凭据到位为前提（A4 清单）。
