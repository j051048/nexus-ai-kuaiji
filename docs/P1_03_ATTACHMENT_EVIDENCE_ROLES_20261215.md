<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# P1 证据附件与单据凭证岗位权限验收（2026-12-15）

## 范围与用户请求

用户请求：继续 P1，做附件证据上传和单据生成凭证的权限细化。

本记录在 [P1 单据链](P1_01_DOCUMENT_CHAIN_20261215.md) 与 [P1 单据生成凭证与红冲](P1_02_DOCUMENT_VOUCHERS_20261215.md) 之上补齐两项：

- 草稿单据的证据附件上传、受控下载与封存展示；
- 单据生成凭证/红冲的独立岗位授权（制单岗、复核岗）与能力细化。

单据审批、凭证生成与红冲仍走独立复核；岗位授权只增加单据凭证链上的动作资格，不扩大账套编辑、复核、导出或管理范围。

## 数据模型与迁移

新增前向迁移，不修改历史 SQL 与 checksum：

- PostgreSQL 338、SQLite 244：`book_document_voucher_roles`
- PostgreSQL 339、SQLite 245：`accounting_document_attachments`

### 单据凭证岗位

`book_document_voucher_roles` 按 `(book_id, user_id, role)` 保持唯一：

- `role` 仅允许 `voucher_maker`（单据凭证制单岗）与 `voucher_reviewer`（单据凭证复核岗）。
- `state` 为 `active` 或 `revoked`；撤销只改状态，保留申请/撤销人、时间与理由，不删除历史。
- 数据库触发器禁止删除和改写身份字段；PostgreSQL 启用并强制 RLS，SQLite 用触发器实现等价隔离；写路径继续受公司写作用域保护。

### 证据附件

`accounting_document_attachments` 保存 `storage_key`、文件名、媒体类型、SHA-256、字节数、创建人与创建时间，并以 `(document_id, storage_key)`/唯一键绑定单据：

- 只允许关联同一事务所、企业、账套的单据；插入触发器要求单据处于 `draft`。
- 元数据插入后不可更新、不可删除，保持“原件留痕”。
- 数据库只负责证据元数据；文件名/类型白名单、10 MB 单文件上限、每单 10 个与合计 50 MB 上限由服务与 `AttachmentStore` 共同校验。

## 权限规则

`AccessControl.permissions` 新增两个能力键：

- `voucher_prepare`：`auto_manage` 或（账套 `edit` 且持有 `voucher_maker` 岗位）
- `voucher_review`：`auto_manage` 或（账套 `review` 且持有 `voucher_reviewer` 岗位）

其中 `auto_manage` 仍沿用既有规则：事务所管理者且未开启管理复核分离。单据工作台与 `book_choices` 会读取当前账套的岗位状态并输出这两个能力；`DocumentService` 的凭证申请/红冲申请改查 `voucher_prepare`，复核并入账改查 `voucher_review`。

岗位管理规则：

- 仅事务所所有者/管理员或企业所有者/管理员可授予/撤销；
- 被授权人必须已启用且已有该账套读取权，并且分别具备 `edit`（制单岗）或 `review`（复核岗）基础能力；
- 重复授予有效岗位返回原记录，不新增行；已撤销岗位再次授予会复用原记录并恢复 `active`；
- 授予/撤销理由 trim 后必须为 3–1000 字；
- 每次授予/撤销写入 `audit_events`，动作分别为 `document_voucher_role.grant`、`document_voucher_role.revoke`；
- 岗位与账套能力正交，不改变自动管理、复核分离、导出等既有判定。

## 证据附件规则

- 仅草稿单据可上传；需要账套 `edit` 能力与 `expected_version`，并校验会计期间开放。
- 文件写入 `AttachmentStore`（沿用单文件 10 MB 与既有文件头/类型校验）；服务上传前先做一次事务性预检，落库时在同一公司写作用域事务内复检草稿、版本与期间。
- 上传成功后单据版本加一，并追加 `updated` 事件（说明包含文件名）；重复附件（同文件名、SHA-256、媒体类型）返回原记录且不增加版本。
- 每单最多 10 个附件、合计不超过 50 MB；超过返回 409。
- 下载需要账套 `read` 能力，仅返回属于当前账套/单据的附件；响应附带 `Content-Disposition`、`Content-Security-Policy: sandbox; default-src 'none'`、`Cache-Control: private, no-store`、`X-Content-Type-Options: nosniff` 与 `X-Content-SHA256`。
- 附件不支持更新、删除或撤回；单据提交/复核后仍可下载，但不能再新增。
- 为控制变更面，本轮采用直接 multipart 上传，不新增 `upload_intents` 用途；既有上传意图/恢复绑定规则不变。附件路由已纳入 `AttachmentBodyLimitMiddleware` 的请求体上限匹配。

## 接口

| 方法与路径 | 作用 | 说明 |
|---|---|---|
| `POST /api/books/{book_id}/documents/{document_id}/attachments?expected_version=N` | 上传证据附件 | multipart 字段 `file`；201；需 `edit` + 草稿 |
| `GET /api/books/{book_id}/documents/{document_id}/attachments/{attachment_id}/content` | 下载证据附件 | 需 `read`；带安全响应头 |
| `GET /api/books/{book_id}/document-voucher-roles` | 查询岗位授权 | 返回全部历史记录、`can_grant`、`roles_supported` |
| `PUT /api/books/{book_id}/document-voucher-roles/{user_id}` | 授予岗位 | 请求体 `{ "role": "voucher_maker" \| "voucher_reviewer", "reason": "..." }` |
| `POST /api/books/{book_id}/document-voucher-roles/{role_id}/revoke` | 撤销岗位 | 请求体 `{ "reason": "..." }` |

`GET /api/books/{book_id}/documents/{document_id}` 的返回新增 `attachments` 元数据列表；单据列表接口保持轻量。

错误语义：无权限 403；跨事务所/无账套访问 404；状态、草稿封存、附件上限、目标缺少基础权限等业务冲突 409；理由/文件类型/字段问题 422。

## 前端单据工作台

- 详情区新增“证据附件”面板：展示 `n / 10`、文件名、大小、创建人/时间，支持下载；草稿且具备编辑权时显示上传按钮，上传使用 multipart 并刷新单据详情与列表。
- 凭证/红冲按钮按 `selectedBook.permissions.voucher_prepare` 与 `voucher_review` 控制；不能准备的用户看不到申请按钮，不能复核的用户看不到复核按钮。服务端仍独立校验。
- 新增“单据凭证岗位授权”折叠面板：所有能读账套的成员可查看现有岗位和历史；管理者可读取 `/books/{book_id}/members`、选择成员与岗位、填写理由后授予，或对记录填写理由撤销。授权成功后刷新岗位列表。
- 证据附件由 `EvidenceAttachments` 组件、岗位授权由 `VoucherRolesPanel` 组件承载；工作台在手机视口下仍保持无横向溢出。
- 类型层在 `src/types.ts` 扩展 `BookPermissions` 的凭证能力；`src/documents-types.ts` 增加附件、岗位与操作权限判定，供组件与测试共用。

## 验证

| 项目 | 结果 |
|---|---|
| `nexus_backend/tests/test_p1_03_document_evidence_roles.py` | **5 passed**（账号/岗位授予、拒绝与撤销复用；附件上传/下载/重复/封存/直写保护；复核岗隔离；HTTP 上传下载与错误语义） |
| 受影响后端回归（11 个测试文件，含 P1_03、P1_02、P1_01、目录权限、账套范围策略、过账与复核、税务计提 HTTP 等） | **127 passed / 1 warning**（使用项目 `.venv` Python；4m41s） |
| 迁移结构、幂等、金额类型与发布迁移历史（7 个文件） | **51 passed** |
| 发布门禁与部署契约 | **96 passed** |
| ruff check（新增/修改后端文件） | 通过 |
| 前端单元（`npm test`） | **182 文件 / 1611 passed**（`src/p1-documents-workbench.test.ts` 11 用例） |
| typecheck / lint / build | 通过 |
| 定向 e2e（7 个 spec） | **32 passed**（`e2e/p1-documents-workbench.spec.ts` 5 passed + 其余 6 个 spec 27 passed） |

说明：后端测试需使用项目 `.venv` 解释器（Starlette/FastAPI 版本与系统 Python 不同；系统 Python 3.14 + Starlette 0.35.1 不支持 `TestClient(client=...)`）。PostgreSQL 16/17 的迁移、RLS 与触发器实跑仍需独立 PG 环境与授权；新增 338/339 与 244/245 迁移在 `deploy/release/migration-review.json` 中保持 `pending_postgres_apply`，发布门禁按设计继续阻断。

演示种子能覆盖岗位授权和证据附件浏览器流程，但仍未初始化长期账套科目/冻结期初，因此“生成凭证 → 独立复核 → 红冲”的 UI 全链路仍由服务/API 与单元测试覆盖。

e2e 截图：`tmp_test/p1-documents/documents-evidence-attachments.png`、`tmp_test/p1-documents/documents-voucher-roles.png`。

## 候选

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`（工作区未提交）
- source：2781 文件 / `843155d2127ebc913c8076c7a79183390bf272739158790da81a12661d1d4998`
- migration：570 文件 / `a7a68b7ba02f9b07d99f0c2e9f1ae0e89a621f021fd529d3d1f26c0ae50e0b01`

## 未做与下一步

- 未做：附件删除/撤回、附件上传意图的异步恢复接入、单据批量上传证据、批量生成凭证/批量红冲。
- 未做：PostgreSQL 16/17 迁移、RLS 与触发器实跑；需独立 PG 环境授权后补。
- 未做：演示种子补齐长期账套科目与冻结期初，用于浏览器级凭证生成/红冲截图。
- 下一步：P2 业务单据扩展沿用同一“证据附件 → 单据 → 独立复核 → 凭证”路径，并继续使用显式的凭证岗位授权。
