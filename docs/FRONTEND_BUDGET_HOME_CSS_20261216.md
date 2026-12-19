<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# 前端预算门禁：首页 CSS 超额修复（2026-12-16）

## 1. 背景与复现

- 触发来源：F3 行的本地验证记录显示仓库级 `frontend_budget.mjs` 报 `homeCss` 145234 > 145000（超 234 字节），其余预算（initial/home JS 与 gzip、initialCss）均通过。
- 复现命令：`node scripts/frontend_budget.mjs dist`（修改前 dist 为 2026-12-16 06:06 的构建产物）。
- 修改前结果（退出码 1）：

| 指标 | 字节 | 预算 | 结果 |
|---|---:|---:|---|
| initial.cssBytes | 86139 | 110000 | 通过 |
| home.cssBytes | 145234 | 145000 | **超出 234** |
| home.jsBytes | 600291 | 625000 | 通过 |
| home.jsGzipBytes | 190710 | 195000 | 通过 |
| violations | `["budget:homeCss"]` | - | 失败 |
| artifactSha256 | `b64e08c38316b9d6b629ad69fd878cdcbdaf66664f7459cf0ba3b9592615ecd5` | - | - |

- home CSS 闭包拆解（修改前）：`WorkspaceHome-Cjmha_X5.css` 1158（`oa-material-requests.css`）+ `index-B4WXvi-_.css` 86139（`tokens.css`、`styles.css`、`agent-shell.css`、`product-shell.css`）+ `workbench-focus-DCgWbz4z.css` 6935 + `workspace-CZBe08np.css` 49929 + `workspace-help-BXo4td9r.css` 1073 = 145234。
- 排查结论：F3 新增的 `.aev` 样式位于 `DocumentsWorkbench-*.css`，不在首页 CSS 集合。`src/product-shell.css`（未跟踪、2326 字节、P0 产品外壳全局样式，由 `src/main.tsx` 导入）位于 `index` 全局块，属于首页闭包；`src/workbench-focus.css` 由 `WorkspaceHome.tsx` 导入且含 `.review-workbench`/`.cockpit`/`.monthly-workbench` 等非首页规则，这是既有结构（非本任务新误引入），本任务未改动其归属，避免改变其他页面样式加载行为。
- 实际超额来源：`src/workspace.css` 长期保留的死规则累积（见第 2 节）；本任务未放宽或修改 `scripts/frontend_budget.mjs`、预算阈值或测量口径。

## 2. 改动

### 2.1 首页 CSS 死规则清理（唯一改变体积的改动）

文件：`src/workspace.css`。删除的规则在仓库 `*.ts` / `*.tsx` / `e2e` 中均无引用（全仓库 grep 仅出现在 CSS 与 `docs/IMP02_ACCEPTANCE_20261106.md` 的历史删除说明中），不改变任何在用元素的视觉或行为：

- `.workspace-kicker`（多段：主定义、后半段定义、`@media` 内缩略与 svg、媒体查询中的隐藏规则）；保留仍影响在用段落样式的 `:not(.workspace-kicker)` 复合选择器（当前 DOM 无该 class，保留选择器不影响任何元素）。
- `.workspace-briefings` 与 `.workspace-briefings-heading`（含子元素规则）；**保留** `.workspace-briefing-links`（仍被 `src/App.tsx:1962` 与 `src/WorkspaceHome.tsx:1432` 使用）。
- `.workspace-return`（单数）；**保留** `workspace-returned*`（`src/WorkspaceHome.tsx:584` 等在用）。
- 未新增/合并/派生任何规则，未改动选择器优先级、媒体查询条件、CSS 变量或 `workbench-focus.css`/`workspace-help.css`/`oa-material-requests.css`/`index` 全局块。

结果：重建后 home CSS 从 145234 字节降至 **144204 字节**（净减 1030 字节，低于 145000 上限 796 字节）；其余预算指标保持通过。

### 2.2 Prettier 格式修复（仅格式，无逻辑变化）

`npm run format:check` 在修改前列出 26 个未格式化文件。核实后仅格式化属于本成员已完成工作包（B4/B10/C6/D4）的 8 个文件，未触碰其他成员文件：

- `src/archive-types.ts`、`src/ArchiveCenter.tsx`、`src/d4-voucher-archive.test.ts`（D4）
- `src/b10-demo-business-menus.test.ts`（B10）
- `src/b4-documents-workbench.test.ts`（B4）
- `src/close-cockpit.test.ts`、`src/CloseCockpit.tsx`（C6）
- `src/documents-types.ts`（B4/B10/D4 共用）

剩余 18 个未格式化文件及归属判断（本任务未改，避免大范围改他人文件）：

| 文件 | 归属（依据） |
|---|---|
| `src/analytics-types.ts`、`src/AnalyticsWorkbench.tsx` | E2/E3/E5（`E2_E3_E5_ANALYTICS_RECONCILIATION_20261216.md`） |
| `src/automation-types.ts`、`src/AutomationWorkbench.tsx` | C7/C8（`C7_C8_AUTOMATION_TASKS_20261216.md`） |
| `src/b5-voucher-batch.test.ts`、`src/VoucherReconciliationPanel.tsx` | B5（`B5_BATCH_VOUCHER_RECONCILIATION_20261216.md`） |
| `src/ConnectorsWorkbench.tsx` | C1/C2–C4（`C1_CONNECTOR_FOUNDATION_20261216.md`、`C2_C3_C4_CONNECTOR_BUSINESS_LINKS_20261216.md`） |
| `src/DutyRolePanel.tsx` | B7（`B7_DUTY_ROLES_AND_SEPARATION_20261216.md`） |
| `src/e1e4-tax-workbench.test.ts`、`src/tax-workbench-types.ts`、`src/TaxWorkbench.tsx` | E1/E4（`E1_E4_TAX_WORKBENCH_POLICY_LIBRARY_20261216.md`） |
| `src/ledgers-workbench.test.ts`、`src/LedgersWorkbench.tsx` | B1–B3（`B1_B2_B3_ARREARS_PAYMENT_ACCRUAL_LEDGERS_20261216.md`） |
| `src/RoleWorkbench.tsx`、`src/work-perspectives.ts` | P0 外壳/既有（`P0_SHELL_WORKBENCH_20261215.md`） |
| `src/stamp-duty-types.ts`、`src/StampDutyWorkbench.tsx` | E6（`E6_STAMP_DUTY_CLOSED_LOOP_20261216.md`） |
| `src/App.tsx` | 共享入口（B10/C6/D4 均曾接线）；Prettier 会改动 9 行未格式化代码（`defaultWorkPerspective`/`perspectiveNav` 相关，非本次改动内容），为避免触碰共享文件与其他成员并行改动，**未格式化** |

上述 18 项使 `npm run format:check` 仍退出 1，需各归属成员自行格式化或后续统一处理；本任务未通过放宽检查或忽略文件规避。

## 3. 验证（最终候选，2026-12-16 12:12 前后）

- 构建：`TEMP`/`TMP` 指向仓库内 `.tmp-build` 后执行 `npm run build` → 退出 0（`tsc -p tsconfig.app.json --noEmit && vite build`，vite 4.27s；默认系统 TEMP 在本机 esbuild 临时文件清理权限失败，沿用仓库内 TEMP）。
- 预算门禁：`npm run test:frontend-budget` → 退出 0。
  - `node --test scripts/frontend_budget.test.mjs`：6 tests passed（未改测试）。
  - `node scripts/frontend_budget.mjs dist`：`status=passed`，`violations=[]`；initialJs 552765、initialGzip 171935、initialCss 86139；homeJs 600291、homeGzip 190727、homeCss 144204；`artifactSha256=12ed9ce5d9ab7abe57def7a80162b307a8c0bad0175909ad35ad2e6a492034b8`。未修改脚本或预算阈值（homeCss 上限仍为 145000）。
- TypeScript / ESLint：`npm run typecheck` → 退出 0；`npm run lint` → 退出 0。
- 前端测试：
  - 定向（workspace/home 相关 + B4 + B10 + C6 + D4 + F3 + 导航等 21 个文件）：`npx vitest run <21 files>` → 21 files / 245 passed。
  - 全量：`npx vitest run` → 197 files / 1721 passed（5.73s）。
- 格式检查：`npm run format:check` → 退出 1，剩余 18 个非本成员/共享文件（见 2.2）；本成员 8 个文件已通过 Prettier；`src/workspace.css` 不在未格式化列表。
- 未跑浏览器 e2e：本次仅删除无引用 CSS 规则与 Prettier 格式化，无交互/接口/路由变化；D4 既有 `e2e/d4-voucher-archive.spec.ts` 等未受本次改动影响，如需可按需重跑。

## 4. 候选指纹与门禁说明

- 当前工作区候选（2026-12-16 12:12 本地计算，`scripts/release_candidate.py`）：
  - HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`（未提交、`worktree_clean=false`）
  - source：2980 文件 / `8c71e5e6d20ff8e9a53ace8d8221e89cd9846a74fc6fee814f333db9662722c1`
  - migration：604 文件 / `77f150f50045fa5aa5b60d3c0525d0a2114e7533b10d17f27e13ece073ddf477`（与 F3 行一致，本任务未新增/修改迁移）
- 该 source 指纹相比 F3 行的 2978 文件 / `c8e17304…` 还包含并行的 F4 新增 `scripts/f4_pilot_gate.py` 与 `nexus_backend/tests/test_f4_taxi_pilot_kit.py`（非本任务改动）及本任务对 `src/workspace.css` 与 8 个格式化文件的修改；任何后续源码变化都需重新核对指纹。
- `deploy/release/migration-review.json` 未改动，仍为 `pending_postgres_apply`（迁移文件与 F3 候选一致：604 文件 / `77f150f5…`；无真实 PG16/17 当前候选重放证据）。未改 `scripts/frontend_budget.mjs` 与其测试/预算阈值，未改其他成员文件，未使用真实客户数据或生产凭据，未 commit/push/deploy，未手改任何回执/证据。

## 5. 剩余事项

- `npm run format:check` 仍有 18 个其他成员/共享文件未格式化（明细见 2.2），需由对应归属处理。
- 本次未新增浏览器 e2e；预算门禁修复不涉及行为变更。
- 仓库级发布门禁（同候选 PG16/17、远端 CI、人工批准）仍按既有阻塞不变，本任务未改变迁移复核状态。
