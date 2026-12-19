<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# P1 单据链骨架验收（2026-12-15）

## 范围与定位

按 `docs/DEVELOPMENT_PLAN_20261215.md` 的 P1，先建立会计单据的统一数据模型、状态机和单号，再在第二轮补上前端单据工作台，为后续九种单据、附件证据以及“单据 ↔ 凭证”联动提供底座。凭证生成/红冲已由 [P1 单据生成凭证与红冲验收](P1_02_DOCUMENT_VOUCHERS_20261215.md) 补齐，证据附件上传与凭证岗位权限细化已由 [P1 证据附件与单据凭证岗位权限验收](P1_03_ATTACHMENT_EVIDENCE_ROLES_20261215.md) 补齐；本记录保留 P1_01 阶段的验证与候选。

用户请求：继续 P1，先做单据链的骨架——单据头/行、状态机和统一单号 `记-YYYYMM-序号`。

## 数据模型

新增前向迁移（不修改历史 SQL 与 checksum）：

- PostgreSQL：`nexus_backend/migrations/postgres/336_p1_document_chain.sql`
  - `accounting_documents`：事务所、企业、账套、单据类型、单号、状态、单据日期/期间、摘要、来源类型/ID、创建人、当前版本、红冲关联与预留的冲销标记。
  - `accounting_document_lines`：行号、科目、借贷方向（P1_02 通过前向迁移增加，默认借方）、借贷金额（分）、摘要与业务维度。
  - `accounting_document_events`：创建、修改、提交、通过、驳回、作废、红冲的追加事件。
  - `document_number_sequences`：按 `(firm, company, period)` 分配序号。
  - 所有表启用并强制 RLS，按事务所/企业隔离；写路径继续受公司写作用域与触发器保护；事件表仅允许追加。
- SQLite：`nexus_backend/migrations/sqlite/242_p1_document_chain.sql`，结构与约束对齐，并带不可变事件、状态/期间保护触发器。

## 状态机与约束

状态：`draft`、`submitted`、`approved`、`rejected`、`cancelled`、`reversed`。P1_01 阶段预留 `reversed`；P1_02 由已记账凭证红冲后启用。

| 操作 | 允许来源 | 说明 |
|---|---|---|
| 修改头/行 | 仅 `draft` | 每次修改递增 `version`，并发以 `expected_version` 拒绝 |
| 提交 | `draft`、`rejected` | 记录提交人，进入待复核 |
| 通过 / 驳回 | `submitted` | 复核人不得是创建人；要求会计期间开放 |
| 作废 | `draft`、`submitted`、`rejected` | 计入 `changed_by` 留痕；已通过单据不走作废（留给红冲） |
| 重提 | `rejected` | 生成新的版本与事件 |

- 单号格式 `记-YYYYMM-序号`，按事务所 + 企业 + 期间共享递增；序号在同一份单据内不再重排；单据跨月改期被禁止。
- 期间关闭后不能提交/通过/驳回，可以作废草稿或已提交单据。
- 非草稿单据的头字段（类型、日期、账套等）不可变；行只能在草稿态整体替换并留事件。
- 金额统一以“分”存储，避免浮点误差。

## 接口

挂在现有账套路由 `/api/books/{book_id}/documents`：

- `GET /`：过滤状态、类型、期间、关键字的分页列表。
- `POST /`：创建草稿并分配单号（201）。
- `GET /{document_id}`：头 + 行 + 事件。
- `PATCH /{document_id}`：按 `expected_version` 修改草稿头/行。
- `POST /{document_id}/submit`、`/approve`、`/reject`、`/cancel`：按状态机迁移并写事件。

P1_02 在上述路由下追加了生成凭证、复核生成凭证、申请红冲、复核红冲 4 个接口，详见 P1_02 文档。

权限沿用现有账套能力：建单/改单需编辑权，提交/作废沿用编辑权，通过/驳回需复核权；越权返回既有 403 语义，跨企业/无账套权返回 404。P1_03 起，生成凭证/申请红冲还需要 `voucher_prepare`（账套编辑权 + 单据凭证制单岗，或自动管理），复核并入账还需要 `voucher_review`（账套复核权 + 单据凭证复核岗，或自动管理），详见 P1_03。

## 前端单据工作台（第二轮）

- 路由与导航：新增 `/workspace/documents`“单据工作台”，登记 `documents` 视图并加入主导航（`accounting` 能力门控，不改变账套上下文）；六岗位视角均可到达，默认落地页对非 admin 且有视角的角色改为岗位工作台。
- 组件：`src/DocumentsWorkbench.tsx` + `src/documents-types.ts` + `src/documents-workbench.css`。
  - 顶部选择账套（仅展示当前已授权账套），按类型与状态筛选，20 条分页；表格列含单号、类型、日期、摘要/往来单位、金额、状态、操作。
  - 新建/编辑草稿：类型、单据日期、摘要、往来单位、多行（行摘要/方向/科目代码/金额），前端校验并映射为后端头/行/方向/金额（分）；编辑带 `expected_version`，并发冲突按接口错误提示。
  - 单据详情：头/行与事件流转记录（本地化时间、事件动作、状态迁移、操作人短标识、复核意见/作废原因），并展示 P1_02 的凭证生成/红冲申请与正式凭证关联面板。
  - 按状态与权限展示操作：提交复核、复核批准、驳回（需意见 ≥2 字）、作废（需原因 ≥2 字）；复核意见/作废原因统一输入框。所有动作成功后刷新列表与详情，错误显示状态提示。
  - 11 个 Demo 业务菜单入口索引（见 P0 文档第 3 项）；手机视口下表格转为卡片，无横向溢出。
- 请求路径：`api()` 自带 `/api` 前缀，单据接口使用 `/books/{book_id}/documents...`，不使用 `/api/api/...`。
- 缺陷修复：切换岗位视角后导航丢失角色文案（firm_owner 的“子公司账套”）；`perspectiveNav` 传递 role 后恢复。

## 验证

| 项目 | 结果 |
|---|---|
| `nexus_backend/tests/test_p1_01_document_chain.py` | **12 passed**（含凭证申请前的状态保护） |
| `nexus_backend/tests/test_p1_02_document_vouchers.py` | **6 passed**（P1_02 凭证生成与红冲） |
| 受影响过账/复核回归（6 个文件） | 74 passed / 1 warning |
| 迁移结构、幂等与发布历史（7 个文件） | 51 passed |
| 发布门禁与部署契约 | 96 passed |
| ruff check | 通过 |
| 前端单元（`npm test`） | 182 文件 / **1610 passed**（含 `src/p1-documents-workbench.test.ts` 10 用例） |
| e2e（`e2e/p1-documents-workbench.spec.ts`） | **3 passed**：草稿编辑→提交→独立复核批准、驳回后作废；六岗位视角切换；手机视口无横向溢出 |
| 同轮相关 e2e（另 6 个 spec） | **27 passed**（导航、角色首页、账套上下文与视角契约；连同单据工作台共 30 passed） |
| typecheck / lint / build | 通过 |

覆盖：单号连续性与账套共享、按期间隔离、草稿修改与版本冲突、提交/通过/驳回/重提/作废迁移、自审与提交人分离、非草稿不可改、期间关闭阻断、跨事务所隔离、数据库触发器直写保护、HTTP 路由权限。未跑 PostgreSQL 16/17；新增迁移在 `deploy/release/migration-review.json` 中为 `pending_postgres_apply`，发布门禁按设计继续阻断。

前端 e2e 截图：`tmp_test/p1-documents/documents-empty.png`、`documents-approved-and-cancelled.png`、`perspective-tax.png`、`documents-mobile.png`。

## 候选（P1_01 阶段；当前工作区候选见 P1_03）

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`（工作区未提交）
- source：2773 文件 / `b75861e7649920690f8244b2ef63269d97721514597811c8457b759814cf10da`
- migration：566 文件 / `d10fc45cd99d53bb9e6256c28cb17f93f1e36207b9bab21fe35d8b94b5cecbaa`

## 未做与下一步

- P1_03 已补证据附件；未做：证据附件的撤回/删除、单据生成凭证的对账报告/批量重试；九种单据类型目前仅登记三种（收入确认、收款核销、计提摊销），其余留待后续包。
- 未做：PostgreSQL 16/17 迁移与 RLS 实跑；待独立 PG 环境授权后补。
- 下一步：P2 业务单据；随后按计划补欠费结算、付款台账、摊销字典等余下单据类型。
