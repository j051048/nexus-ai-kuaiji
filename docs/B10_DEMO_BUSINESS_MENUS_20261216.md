<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# B10 Demo 业务菜单状态与入口对齐验收（2026-12-16）

覆盖工作包：`B10`（11 个 Demo 业务菜单的真实状态标注、按岗位能力可达、规划中项可达空态、正式账簿深链与移动端体验对齐）；同时记录 `B6` 复核补充（合计 50 MB 与单文件 10 MB 的服务端限制测试）。本轮仅本地 SQLite 合成演示数据、本地 HTTP/服务测试、前端单元测试与真实浏览器 e2e；未提交、未推送、未部署，未使用真实客户数据或生产凭据。

## 1. 实现方式

### 状态与能力模型（`src/documents-types.ts`）

- `DemoBusinessState` 为 `implemented | partial | planned`，中文标签分别为 `已实现`、`部分实现`、`规划中`；每条菜单必须填写 `note`（当前真实范围与未实现部分），不再用单一 `ready` 伪装全部能力。
- `DemoBusinessMenu` 增加 `requires`（`accounting` / `operations`）、`formalBooksPanel`（`statements` / `trial-balance`）与 `fallbackView`（规划中项可前往的现有能力）；规划中项不得携带 `view` / `documentType` / `section` 等可直达目标。
- 新增纯函数 `demoBusinessMenuVisible` / `visibleDemoBusinessMenus`：仅在展示层按 `canOpenAccounting` / `canOpenOperations` 过滤入口；服务端授权仍是最终边界，隐藏入口不替代接口鉴权。

### 11 项菜单真实状态与入口

| 菜单 | 状态 | 真实范围（`note` 摘要） | 点击行为 | 可见要求 |
|---|---|---|---|---|
| 收入确认单 | 已实现 | 单据草稿、复核、凭证与红冲全链路 | 新建 `income_confirmation` 单据 | 无 |
| 收款核销单 | 已实现 | 单据草稿、复核、凭证与红冲全链路 | 新建 `receipt_settlement` 单据 | 无 |
| 欠费结算单 | 已实现 | 账龄汇总、催收登记、复核凭证 | 切换到台账 `arrears` 分区 | 无 |
| 付款台账 | 已实现 | OA 快照挂接、异常行、单据/付款单联动 | 切换到台账 `payment` 分区 | 无 |
| 计提摊销台账 | 已实现 | 计划、来源计划导入、单据生成 | 切换到台账 `accrual` 分区 | 无 |
| 计提摊销字典 | 已实现 | 版本化字典与映射模板、启停 | 切换到台账 `accrual` 分区 | 无 |
| 凭证生成 | 部分实现 | 账套内生成/复核/红冲已可用；用友 T+ 真实推送与回读未接入（仅合成 54 列适配与本地回执桩） | `navigate('accounting')` | `canOpenAccounting` |
| 电子凭证归档 | 规划中 | 尚无独立电子档案中心（PDF/A、OFD、电子签章、档案号）；仅有账套内凭证与月度交付包/冻结文件 | **不跳转**；展示规划中空态，仅提供“前往账套核对现有凭证”（`fallbackView='accounting'`）与“知道了” | `canOpenAccounting` |
| 财务报表 | 部分实现 | 账套内正式三表、复核与 XLSX 导出可用；T+ 取数模式未接入 | `onOpenFormalBooks(book, 'statements')`→正式账簿并打开 `#formal-close` | `canOpenAccounting` |
| 科目余额表 | 已实现 | 正式账簿科目余额表与凭证钻取 | `onOpenFormalBooks(book, 'trial-balance')`→正式账簿默认科目余额表 | `canOpenAccounting` |
| 经营报表 | 部分实现 | 集团经营驾驶舱与指标可用；单车/驾驶员/项目多维损益与日报/月报未上线 | `navigate('insights')` | `canOpenOperations` |

### 工作台（`src/DocumentsWorkbench.tsx`、`src/documents-workbench.css`）

- 新增可选属性 `canOpenAccounting`、`canOpenOperations`（默认 `false`）与 `onOpenFormalBooks(target, panel)`；`WorkspaceRouteContent` 传入 `canSeeAccounting`、`canFirmOperations` 与 `openFormalBooks`。未传能力时按最小权限展示 6 项，不默认放开。
- 菜单标题保留 `Demo 业务菜单（11 项）`，副标题显示 `对齐用友演示；按真实实现标注状态，当前岗位可见 {n} / 11 项`；角标使用三类真实状态样式，按钮 `title` 为完整 `note`。
- 规划中项（电子凭证归档）点击后显示可见的 `.dw-demo-empty`（`role="status"`）：`{label} · 规划中` + `note` + 现有能力入口 `前往账套核对现有凭证` + `知道了`；若缺少当前账套或正式账簿跳转回调，也给出可见说明而非静默失败。
- 正式账簿跳转要求当前选中账套；`财务报表` 深链 `#formal-close`，`科目余额表` 不带 hash。未删除任何旧菜单/旧路由。

### 应用与正式账簿（`src/App.tsx`、`src/WorkspaceRouteContent.tsx`、`src/FormalBooksWorkbench.tsx`）

- `App.openFormalBooks(target, panel)`：先记录工作台来源（`progress.capture(workspaceRoute)`），再以 `/workspace/formal-books?book=…&company=…&period=…` 路由（`statements` 追加 `#formal-close`）；不使用 `navigate()` 吞掉 hash，不改无关入口。
- `FormalBooksWorkbench` 在已取得 `period` 作用域后读取 `#formal-close` 并一次性打开正式月结与报表发布面板，同时监听 `hashchange`；无 `period` 时不强行打开，避免空面板；原 `finance` / `book` 查询参数逻辑保持不变。
- 权限边界：入口隐藏只是展示层；正式账簿、凭证、经营数据接口仍按既有服务端鉴权，e2e 以会计复核（事务所 owner）与独立复核两类真实身份验证 11/11 与 10/11 差异。

### B6 复核补充（仅测试与文档，未动迁移与回执）

- `nexus_backend/tests/test_b6_attachment_evidence.py` 新增：
  - `test_attachment_aggregate_bytes_limit_rejects_without_insert_or_version_bump`：以元数据方式构造 5 个各 10 MB 原件（`store.put_original` 后设置 `size_bytes`，不写 50 MB 真文件），第 6 个在合计超 50 MB 时 `add` 返回 409，断言有效附件仍为 5、合计等于 `MAX_ATTACHMENT_BYTES`、单据版本未递增。
  - `test_single_document_attachment_over_10mb_is_rejected_before_storage`：`MAX_FILE_BYTES + 1` 字节在 `validate_attachment` 与 `store.put_original` 均返回 413，且不产生附件行。
- `docs/B6_DOCUMENT_ATTACHMENT_EVIDENCE_20261216.md` 第 16 行已写明“单文件 10 MB、每单最多 10 个附件且合计不超过 50 MB”。

## 2. 测试与命令结果

后端测试统一使用项目 `.venv` Python（`.venv\Scripts\python.exe`）。

| 命令 | 结果 |
|---|---|
| `npx vitest run`（全量前端） | **188 文件 / 1655 passed**（5.83s；含 B10 新 3 用例与 P1 工作台回归） |
| `npm run typecheck` | 通过（exit 0） |
| `npm run lint` | 通过（exit 0） |
| `npm run build`（`TEMP/TMP` 指向仓库内 `.tmp-test-temp`） | 通过（4.29s；仅有既有 chunk 体积提示） |
| `npx playwright test e2e/b10-demo-business-menus.spec.ts e2e/b4-documents-workbench.spec.ts --reporter=line --workers=1`（`TEMP/TMP` 指向仓库内 `.tmp-test-temp`） | **5 passed（59.4s）**：B10 新增 3（会计复核 11 项状态与跳转、独立复核 10 项权限限制、390×844 移动端）+ B4 工作台回归 2 |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b6_attachment_evidence.py -q` | **6 passed（33.86s）**：B6 原 4 + 复核补充 2（合计 50 MB 拒绝、单文件 >10 MB 拒绝） |
| `.venv\Scripts\ruff.exe check nexus_backend\tests\test_b6_attachment_evidence.py` | All checks passed |

### e2e 覆盖与截图

- 会计复核（事务所 owner）：11 项均可见，逐项校验标签与状态（已实现 7 / 部分实现 3 / 规划中 1）；点击“电子凭证归档”出现 `电子凭证归档 · 规划中` 空态与现状说明，按钮可达，`知道了` 关闭；点击“财务报表”跳到 `/workspace/formal-books?book=…` 且带 `#formal-close`，正式账簿标题可见并直接显示“正式月结与报表发布”；返回单据工作台点击“科目余额表”跳转但不带 `#formal-close`，正式月结面板不渲染，账簿类型“科目余额表”为选中态。
- 独立复核：主导航进入单据工作台后显示 `当前岗位可见 10 / 11 项`，“经营报表”入口为 0，其余账套入口保留且状态标签不变。
- 390×844 移动端：菜单可滚动到并点击，规划中空态可见，正式账簿 `#formal-close` 面板可见。
- 截图 7 张存 `tmp_test/b10-demo-business-menus/`：`01-accountant-menu-status.png`、`02-archive-planned-empty.png`、`03-statements-formal-close.png`、`04-trial-balance.png`、`05-reviewer-restricted-menu.png`、`06-mobile-archive-empty.png`、`07-mobile-formal-close.png`。
- 说明：首次运行 B10 spec 时独立复核用例因切换身份后默认落在复核收件箱而失败（页面仍正常）；修正用例先经主导航进入单据工作台后单独复跑 1 passed（22.8s），随后全套 5 passed。未放宽任何断言。

### 单元测试覆盖（`src/b10-demo-business-menus.test.ts`）

- 分类与 `note`：11 项数量、三类状态集合、部分实现/规划中项的真实限制文案、规划中项无可直达目标且仅有 `fallbackView='accounting'`。
- 能力过滤：无能力 6 项；仅账套 10 项且不含“经营报表”；仅经营 7 项；全能力 11 项；逐项 `demoBusinessMenuVisible` 校验。
- 首屏渲染：全能力渲染出现三类状态标签、可见数量 `11 / 11`；默认最小能力渲染 `6 / 11` 且不出现无权限项。

## 3. 候选指纹、迁移复核与剩余阻塞

- 收尾复算（2026-12-16 02:06 前后）：HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`；`worktree_clean=false`；source 2833 文件 / `fe38fdd0d07f448e1ef2f85d1040dd3e91de982fbdcbdcd64cd46d6fe3993eb8`；migration 580 文件 / `38c02871f8c942ed9c429a14f0676184caf031d864bca0e97b525e003da1e190`。工作区并行成员仍在改动，最终合并后需重算；本工作包未新增迁移、未改历史迁移/校验和，未手改 `deploy/release/migration-review.json`。
- `deploy/release/migration-review.json` 当前 `status=pending_postgres_apply`，`candidate_migration_sha256` 与 580 文件候选一致；A1 的旧候选 PG16/17 证据不覆盖当前新迁移，仍待同候选真实 PG16/17 实跑与复核。
- 收尾最终复算（2026-12-16 02:09 前后，其他成员在此期间新增迁移/源码）：source 2835 文件 / `3c2c61495748eff5af4424b0a18ac8882f43ce4c7fa3d7e70da2e8b927f8c90e`；migration 582 文件 / `ed2ef75e25b1affeb9f73b69a25e07d57506e9c129813c18e4139fd6ef790018`；`migration-review.json` 此时仍记录 580 文件摘要（`38c02871…`）且为 `pending_postgres_apply`，需由迁移负责人按发布流程同步，本工作包未改回执。
- 未 commit/push/deploy；未使用真实客户数据、生产凭据或真实 T+ 接口。
- 剩余限制（已在菜单中如实标注）：电子凭证归档无独立档案中心（PDF/A/OFD/签章/档案号未实现）；凭证生成 T+ 真实推送与回读未接入；经营报表多维损益与日报/月报未上线；T+ 取数模式未接入。
