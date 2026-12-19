<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# P0 蓝色产品外壳与岗位工作台（2026-12-15）

依据：`docs/DEVELOPMENT_PLAN_20261215.md` 阶段 0；范围仅前端外壳与岗位工作台展示，不改后端权限、不加依赖、不改历史迁移。

## 本次交付

- **蓝色设计令牌**：`src/tokens.css` 重写为蓝色系（画布 `#f4f7fb`、品牌 `#2563eb`、深蓝侧栏 `#0f172a`、深色顶栏/浅色内容面）；`src/*.css` 约 65 个文件、约 2000 个历史绿色系色值统一迁移到 214–220 蓝色相，状态色恢复语义绿/琥珀/红/蓝；对比度约束（正文、状态、侧栏焦点环）保持通过。
- **产品外壳**：`src/product-shell.css` 细化深蓝侧栏、蓝色选中态、顶栏“岗位工作台”入口与移动端图标入口；沿用既有 `AgentNavigation`、顶栏、上下文条和职责分隔，不改变旧路由访问。
- **岗位工作台（新路由 `/workspace/workbench`）**：
  - `src/RoleWorkbench.tsx` + `src/role-workbench.css`：按当前岗位展示标题/职责、4 个指标（待我处理、等待他人/系统、已超期、服务企业）、三个页签（我的工作队列 / 智能体作业 / 流程与职责），以及岗位职责卡与“智能体协作”边界说明；所有任务读取走既有 `/workspace/tasks`，点击任务走既有 `openWorkspaceTask`，未新增数据接口或权限。
  - `src/AgentNavigation.tsx` 侧栏新增“岗位工作台”入口（激活态 `aria-current="page"`）；`src/App.tsx` 顶栏新增入口并纳入可导航视图；`src/workspace-route.ts`、`workspace-labels.ts`、`workspace-navigation.ts` 登记路由、标签与导航归属（不改变各角色主任务数量与顺序）。
- **测试**：新增 `src/role-workbench.test.ts`（路由归属、岗位标题/指标/三视图、权限失败重试、侧栏激活态）。

## 验证结果（2026-12-15）

- `npm run typecheck`：通过。
- `npm run lint`：通过。
- `npm test`：181 文件 / 1600 用例全部通过（原基线 180 / 1596）。
- `npm run build`：通过（需将 `TEMP/TMP` 指向工作区临时目录，规避本机 esbuild 清理系统临时目录的访问拒绝）。
- 浏览器实测（Playwright，临时脚本跑完已删除）：1440×1000 与 390×844，岗位工作台加载、三个页签点击、移动端无横向溢出均通过；截图见 `artifacts/p0-workbench-desktop.png`、`p0-workbench-agent.png`、`p0-workbench-flow.png`、`p0-workbench-mobile.png`。

## P0 收尾（第二轮，2026-12-15）

### 1. 六岗位视角与切换器

- 新增 `src/work-perspectives.ts`：出纳、核算会计、税务会计、复核主管、档案、管理层六个视角，每个视角声明标题、定位、职责与可见导航投影；视角只投影既有导航与文案，**不授予任何服务端权限**。
- `src/RoleWorkbench.tsx` 增加六视角切换（`aria-pressed` 状态），工作台标题、岗位职责、快捷入口与流程归属随视角切换；导航统一经 `perspectiveNav(perspective, capabilities, role)` 过滤并保留角色文案（如 firm_owner 的“子公司账套”）。
- 默认视角映射：accountant → 核算会计，reviewer → 复核主管，firm_owner / admin → 管理层，其他角色无默认视角；偏好按 `session.scope_key` 存本地存储，只影响界面呈现。

### 2. 默认落地页

- 裸登录 `/` 时：具有默认视角且不是 admin 的岗位进入 `/workspace/workbench`；admin 继续原有管理台入口。显式深链、搜索、提案/审批等带目标的跳转不重写；`roleHome`、各角色主任务与既有单测契约保持不变。

### 3. 11 个 Demo 业务菜单索引

- `DocumentsWorkbench` 增加“Demo 业务菜单（11 项）”索引区（`src/documents-types.ts` 的 `demoBusinessMenus`）：收入确认单、收款核销单、计提摊销台账可用并直接进入建单；凭证生成、电子凭证归档、财务报表、科目余额表、经营报表进入既有对应页面；欠费结算单、付款台账、计提摊销字典标注“规划中”并禁用。
- 说明：仅完成入口索引与三种单据类型的可用闭环，其余菜单的完整页面仍属 P2+，不是“全部已实现”。

### 4. 试点基线

- 不编造客户数据；继续复用 `docs/pilot/BASELINE_KIT.md`、`docs/pilot/templates/measurement_baseline.csv` 与 `scripts/seed_smoke_demo.py`。客户科目表、期间、样例集与验收人仍“待客户输入”；耗时/人工工时等指标埋点尚未实现，需在试点启动前补齐。

## 验证结果（第二轮，2026-12-15）

- `npm run typecheck`、`npm run lint`、`npm run build`：通过。
- 前端单元：182 文件 / 1610 用例通过（含 `src/p1-documents-workbench.test.ts` 10 用例；该文件在 P1_02 后增加 1 个用例）。
- e2e：定向 7 个 spec 合计 30 passed，其中 `e2e/p1-documents-workbench.spec.ts` 3 passed（单据全流程、六视角切换、手机无横向溢出）；其余 6 个 spec（`v04-v05-workspace`、`b02-workbench-context`、`b02-context-switch-guard`、`b06-role-home`、`role-identity`、`batch1-navigation`）合计 27 passed。
- 截图：`tmp_test/p1-documents/documents-empty.png`、`documents-approved-and-cancelled.png`、`perspective-tax.png`、`documents-mobile.png`。
- 仅本地 SQLite/预览构建；未跑 PostgreSQL 16/17、远端 CI、部署或真实客户试点。

## 尚未完成 / 下一步

1. 试点客户输入与指标埋点（P0 第 4 项最后一段；需客户数据与授权）。
2. 另外 8 个菜单的 Demo 级完整体验（欠费结算、付款台账、摊销字典、凭证生成 T+、归档中心、集团报表联动等）仍按 DEVELOPMENT_PLAN 进入 P2+；目前仅提供入口索引或由既有模块承接。
3. PG16/17 迁移与 RLS 实跑、远端 CI 与发布授权仍待独立环境。
