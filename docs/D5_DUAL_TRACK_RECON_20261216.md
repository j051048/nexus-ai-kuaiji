<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# D5 双轨并跑对账（只读对账、差异异常与停用 T+ 门）

## 1. 目标与边界

D5 在 D1/D3（账务权威与 T+ 标准导出批次回执）和 D2（T+ 期初迁移冻结快照）之上，提供公司级 **只读** 双轨并跑对账：

- 日核对（daily，指定核对日期 YYYY-MM-DD）与月度核对（monthly，按账套期间）任务，`scope_key` 唯一。
- 对账来源二选一：`tplus_report`（粘贴/导入 T+ 科目余额报表 CSV）或 `opening_migration`（读取该账套最近冻结的 T+ 期初迁移批次版本作为期初对照）。
- 我方账簿取数复用 `accounting` 引擎与既有科目余额/试算平衡口径（按科目逐项：期初、借方发生额、贷方发生额、期末），不改写凭证、不调整余额、不自动抹平差异。
- 差异逐项分类并写入差异表，附**追溯凭证**（我方账簿侧关联凭证号/摘要等来源证据），支持差异报告 CSV 下载（UTF-8 BOM）。
- 差异归零的月度对账须由**独立复核人**（具备 `review` 权限且不是该对账运行创建人）显式签认，签认记录含说明、签认人、时间与 `signature_sha256` 指纹，并写入只追加审计事件。
- **停用 T+ 门（deactivation gate）**：在账套所属公司内，每个账套都必须有已签认的月度对账（最新运行差异为 0、状态 `signed`），且不存在任何“最新运行仍有未归零差异”的对账任务，才允许把 `ledger_authority` 切回 `ours` 并停用 T+ 记账；D1 切换服务已接入该门（不通过返回 409）。
- 不做 T+ 实时推送/双向同步；不自动调账；不自动重推；不伪造 T+ 回执或签认；差异未归零、未独立签认前阻断停用 T+。

## 2. 数据模型（SQLite 258 / PostgreSQL 352）

新增迁移（未修改任何历史迁移或校验和）：

- `nexus_backend/migrations/sqlite/258_tplus_recon.sql`
- `nexus_backend/migrations/postgres/352_tplus_recon.sql`

表：

| 表 | 作用 | 关键约束/守卫 |
|---|---|---|
| `tplus_recon_tasks` | 对账任务（任务键唯一：firm/company/book/frequency/scope） | CHECK 频率/来源类型/状态；乐观版本 `version`；创建人/身份列不可变；防物理删除 |
| `tplus_recon_runs` | 对账运行版本（`(task_id, version_no)` 仅追加；`(task_id, idempotency_key)` 幂等唯一；`report_sha256`、`source_sha256`、`ledger_sha256` 指纹） | 只追加、禁更新/删除；幂等重放返回原运行；指纹不符 409 |
| `tplus_recon_differences` | 逐项差异（`category`、`field_name`、我方/对方/差额分值、`blocking`、`message`、`trace_json`） | 只追加、禁更新/删除；按运行删除守卫 |
| `tplus_recon_signoffs` | 独立签认（`run_id` 唯一、`signed_by`、`note`、`confirmed`、`signature_sha256`） | 只追加；签认人 != 运行创建人；运行差异为 0 且状态 balanced；签认后任务 `signed` |
| `tplus_recon_events` | 只追加审计事件（创建任务、创建运行、签认、阻断等） | append-only 触发器；写入统一审计（`audit_events`） |

PostgreSQL 352 在 `accounting.*` schema 下创建同构表，含 CHECK、只追加/身份不可变触发器、`ENABLE`+`FORCE ROW LEVEL SECURITY` 租户策略、最小权限角色授权、行守卫与公司写入门控，与既有 RLS/授权模式一致。迁移结构/兼容/幂等/完整性测试通过（详见 §6）。

## 3. 格式、分类与追溯

- 标准报表表头固定：`科目编码,科目名称,期初余额,借方发生额,贷方发生额,期末余额`（`formats.py`）；金额解析到分（最多两位小数，空值按 0，禁止非法格式/超范围），逐分比对；科目编码唯一性、行长度与必填列校验；非法内容拒绝并返回 422/校验错误。
- 差异分类：`missing_in_tplus`（我方有、T+ 缺失）、`extra_in_tplus`（T+ 多出）、`opening_diff`（期初差异）、`debit_diff`（借方发生额差异）、`credit_diff`（贷方发生额差异）、`closing_diff`（期末余额差异）、`name_diff`（科目名称差异，非阻断）。
- 逐项差异记录字段标签、我方值/对方值/差额、消息与追溯凭证摘要；`trace_json` 记录我方账簿侧凭证/分录证据（如凭证号、凭证字号等可追溯引用），差异报告 CSV 含“差异类别、差异字段、阻断、说明、追溯凭证”等列。
- 只读约束：D5 服务仅执行 `SELECT`（账簿/报表/期初快照/任务/运行/差异/签认），不写凭证、分录、余额、不改变异常池；对账运行不产生凭证或自动调账。差异进入对账差异表供人工回源核对；不自动重推。

## 4. 服务与 API（`nexus_backend/app/tplus_recon/`）

- `models.py`：请求模型（任务创建 `book_id/frequency/scope_date/source_type/note`；运行创建 `idempotency_key/expected_version/source_name/source_content/note`；签认 `expected_version/note/confirmed`）。
- `formats.py`：频率/来源/状态/类别标签、标准表头与示例、报表解析（分值）、字段标签、追溯摘要、差异报告 CSV 生成。
- `service.py`：`TplusReconService`（装配于 `application.state.tplus_recon`）：
  - 权限：读账套需账套权限；创建任务/运行需 `edit`（或相应账套权限），签认需 `review`；按 firm/company/book 作用域隔离；其他公司/事务所不可见（404/403）。
  - 任务：列表/概览（按账套）、创建（`scope_key` 唯一，重复/冲突按 409）、详情（含 `runs`、`latest_run`、`signoff`）。
  - 运行：`expected_version` 乐观并发；`idempotency_key` 幂等（同键同指纹返回 `idempotent_replay=true`，不同指纹 409）；版本号只增；来源 `tplus_report` 解析 `source_content`，`opening_migration` 读取该账套最近冻结的期初迁移批次版本并校验冻结回执；逐分比对生成差异与运行状态（`balanced`/`diff`）；更新任务状态（`pending`→`diff`/`balanced`，签认后 `signed`），签认后新运行须重新签认。
  - 签认：校验独立复核（`signed_by != run.created_by`）、`confirmed=true`、说明≥2 字、最新运行差异为 0 且状态 balanced、`expected_version`；计算 `signature_sha256`（绑定任务/运行/版本/差异指纹/签认人/说明）；写签认与只追加事件、统一审计；不自动调账、不伪造。
  - 概览：`counts`（total/pending/diff/balanced/signed）、`unresolved_diff_tasks`、任务列表、`deactivation_gate`、`permissions`、边界文案。
  - 差异报告 CSV：`build_diff_report_csv` + UTF-8 BOM 下载。
- `gate.py`：`deactivation_gate(conn, firm_id, company_id)` 返回 `ok`、`items`（`books_without_monthly_recon`、`unsigned_monthly_recon`、`unresolved_recon_differences`）与逐账套明细，说明文案明确“每个账套均有已签认月度对账、最新运行差异归零且无未归零任务”。D1 `app/tplus/service.py` 的 `switch_authority` 在目标为 `ours` 时调用 gate，不通过抛 409，阻断停用 T+ 记账。
- `router.py`（`/api/tplus-recon`）：
  - `GET /overview?book_id=`
  - `GET /tasks?book_id=`
  - `POST /tasks`（201）
  - `GET /tasks/{task_id}`
  - `GET /tasks/{task_id}/runs`
  - `POST /tasks/{task_id}/runs`（201）
  - `GET /runs/{run_id}`
  - `GET /runs/{run_id}/differences.csv`
  - `POST /runs/{run_id}/signoff`
- `nexus_backend/app/main.py` 已装配 `TplusReconService`、路由与启动初始化。

## 5. 前端

- `src/tplus-types.ts`：D5 类型与常量（`reconFrequencies`、`reconFrequencyLabels`、`reconSourceTypes`、`reconSourceTypeLabels`、`reconTaskStatusLabels`、`reconDiffCategoryLabels`、`reconDiffCategoryOrder`、`RECON_REPORT_HEADERS`、`RECON_REPORT_SAMPLE`、`RECON_DIFF_REPORT_HEADERS`、`reconBoundaryNote`、`reconSignIndependenceNote`、`ReconLibrary/ReconTask/ReconSignoff/ReconTraceEntry/ReconDifference/ReconTotals/ReconRun/ReconTaskDetail/ReconCounts/ReconOverview` 等）；校验/展示辅助函数（`reconTaskErrors`、`reconRunErrors`、`reconSignoffErrors`、`reconTaskTone`、`reconDiffTone`、`reconModeText`、`newReconIdempotencyKey`）。
- `src/TplusWorkbench.tsx`：在“账务权威与 T+ 导出”工作台新增第 4 个分区 **“双轨对账”**（`recon`），包含：
  - `ReconPanel`：边界与独立签认提示；双轨对账概览与计数；停用 T+ 门（`DeactivationGateView`：三项检查 + 逐账套门禁明细）；创建对账任务（频率/日期/来源/备注校验）；任务列表；任务详情、录入 T+ 报表或读取冻结期初快照、幂等键/来源名称/备注、运行对账；最新运行汇总、差异分类清单（`ReconDifferenceTable`：逐项差异、阻断、追溯凭证）、差异报告 CSV 下载（`apiBlob`）；独立签认（签认说明 ≥2 字、显式确认复选、无 review 权限/自签/存在差异时禁用并说明）；运行历史。
  - 空态与错误提示；不修改既有 D1/D3 分区与行为。
- `src/tplus.css` 复用既有 `tp-` 样式与通用 `lw-`/`dw-` 类，未新增依赖。
- `src/tplus.test.ts`：追加 D5 describe（常量/表头/示例/校验/色调/静态渲染包含“双轨对账”）。

## 6. 测试与真实验证结果

后端（项目 `.venv` Python）：

- `python -m pytest nexus_backend/tests/test_d5_tplus_recon.py -q` → **6 passed**（36.66s）：
  - 月度对账差异归零、重复运行幂等、只读不改账、输入校验；
  - 差异分类与追溯凭证、差异报告 CSV；
  - 独立签认、自签拒绝、停用门与不自动调账；
  - 权限/跨公司隔离/不可变守卫；
  - 期初迁移冻结快照来源与禁止上传；
  - HTTP 路由集成。
- `python -m pytest nexus_backend/tests/test_d1d3_tplus.py nexus_backend/tests/test_d2_tplus_opening.py nexus_backend/tests/test_d5_tplus_recon.py nexus_backend/tests/test_release_deploy_contract.py -q` → **37 passed**（79.70s）。
- `python -m pytest nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_ag00_migration_idempotency.py nexus_backend/tests/test_qs01_migration_integrity.py -q` → **25 passed**（13.75s）。
- `python scripts/check_migration_idempotency.py` → exit 0。
- `python -m ruff check nexus_backend/app/tplus_recon nexus_backend/app/tplus nexus_backend/tests/test_d1d3_tplus.py nexus_backend/tests/test_d2_tplus_opening.py nexus_backend/tests/test_d5_tplus_recon.py` → All checks passed（exit 0）。

前端（npm）：

- `npx vitest run` → **193 文件 / 1692 passed**（含 `src/tplus.test.ts` 11 passed）。
- `npx tsc --noEmit` → exit 0；`npx eslint src` → exit 0。
- `npm run build`（TEMP/TMP 指向工作区 `tmp_test/tmpbuild`）→ 成功（4.69s，仅有既有 chunk 体积提示）。
- `npx prettier --check` 针对 D5 改动文件通过（执行了 `--write` 保持格式）。

真实浏览器 e2e 未新增（D5 后端/前端单测与 HTTP 集成覆盖；既有 e2e 未受 D5 影响；可按需补真实浏览器用例）。

## 7. 迁移与复核

- SQLite 258：仅新增 `tplus_recon_tasks/runs/differences/signoffs/events` 五表、索引与守卫触发器，不修改既有表；全新 SQLite 库按全部 257 个 SQLite 迁移构建验证通过。
- PostgreSQL 352：新增同构 `accounting.*` 表，强制 RLS 租户策略、最小权限授权、只追加/身份触发器、行守卫与公司写入门控；**未在真实 PG16/17 实例执行**，仅本地迁移结构/兼容/幂等/完整性检查通过。
- `deploy/release/migration-review.json` 已同步：`candidate_migration_sha256=378360511275c5f4e3705d5eb578bf8c9fb4b00c2a114ed62cf22fc1e619d2de`（596 文件 = 339 PG + 257 SQLite），`status=pending_postgres_apply`；未使用 A1 旧 570 文件候选的 PG 证据覆盖当前迁移；未手改回执。

## 8. 候选指纹与迁移复核状态（收尾复算，2026-12-16 06:30）

通过 `scripts/release_candidate.py` 的 `candidate_fingerprint(ROOT)` 计算（工作区含并行未提交改动，指纹为本轮收尾快照）：

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`
- source：2916 文件 / `98b651c2f59b5a01f20a48fd3629368e2023494e0dd840e00092cb151049160e`（含并行成员改动，收尾快照）
- migration：596 文件 / `378360511275c5f4e3705d5eb578bf8c9fb4b00c2a114ed62cf22fc1e619d2de`（与 migration-review 一致）
- `worktree_clean=false`；未 commit/push/deploy。
- `scripts/check_release_candidate.py --mode technical` 缺少同候选 `--pg16`/`--pg17` 证据文件，按设计无法通过（未伪造；退出码 2/阻塞）。

## 9. 改动文件

新增：
- `nexus_backend/app/tplus_recon/__init__.py`
- `nexus_backend/app/tplus_recon/models.py`
- `nexus_backend/app/tplus_recon/formats.py`
- `nexus_backend/app/tplus_recon/service.py`
- `nexus_backend/app/tplus_recon/gate.py`
- `nexus_backend/app/tplus_recon/router.py`
- `nexus_backend/migrations/sqlite/258_tplus_recon.sql`
- `nexus_backend/migrations/postgres/352_tplus_recon.sql`
- `nexus_backend/tests/test_d5_tplus_recon.py`
- `docs/D5_DUAL_TRACK_RECON_20261216.md`

修改：
- `nexus_backend/app/main.py`（装配 TplusReconService/路由）
- `nexus_backend/app/tplus/service.py`（`deactivation_gate` 接入切换检查；`_authority_view` 返回门禁）
- `src/tplus-types.ts`、`src/TplusWorkbench.tsx`、`src/tplus.test.ts`
- `deploy/release/migration-review.json`（同步 D5 完成说明，保持 pending）
- `docs/CURRENT_ACCEPTANCE.md`（登记 D5 行、更新候选段落）

未修改任何历史迁移、校验和、其他成员既有改动。

## 10. 剩余阻塞与边界

- 未在真实 PostgreSQL 16/17 实例重放当前 596 文件迁移候选 → `migration-review.json` 保持 `pending_postgres_apply`；需独立 PG16/17 运行记录 339 个前向迁移 + 新迁移升级、RLS 与触发器检查。
- 未跑同候选远端 CI、构建/恢复证据与人工发布批准；未获授权 commit/push/deploy。
- D5 不连接真实 T+、不承诺 T+ 实时双向、不自动调账/自动重推/伪造签认；差异归零前不得停用 T+ 记账。
- 前端未新增真实浏览器 e2e 用例（后端/HTTP 集成与前端单测已覆盖；真实浏览器 e2e 可在后续统一回归中补跑）。
- 并行成员仍在同一工作区改动源码，候选指纹以最终收尾复算为准。
