<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# B6 单据证据附件：批量上传、可审计撤回与上传意图恢复验收（2026-12-16）

覆盖工作包：`B6`（证据附件批量上传逐项回执、不可物理删除的可审计撤回、封存后不可撤回、上传意图异步恢复接线）。本轮仅本地 SQLite 合成演示数据、本地 HTTP/服务测试、前端单元测试与真实浏览器 e2e；未提交、未推送、未部署，未使用真实客户数据或生产凭据。

## 1. 范围与实现方式

### 后端（`nexus_backend/app/documents/attachments.py`、`documents/router.py`；`nexus_backend/app/uploads.py`、`upload_bindings.py`）

- 撤回（`DocumentAttachmentService.withdraw`）：
  - 仅草稿状态、具备该账套 `edit` 权限、当前单据 `expected_version` 与 `version` 一致的请求可撤回；复核分离/已提交/已封存单据在服务端直接拒绝，不依赖前端隐藏按钮。
  - 撤回原因必填并去除首尾空白，长度须为 2–500 字符，否则返回 422；同一附件重复撤回返回 409；附件不存在或跨账套/跨公司返回 404。
  - 撤回记录写入只追加表 `document_attachment_withdrawals`（附件 id、原因、撤回人、撤回时间），**不修改、不删除** `accounting_document_attachments` 元数据行与对象存储原始字节；撤回后原附件从“当前证据附件”列表移除，同时在 `withdrawn_attachments` 中返回只读记录。
  - 撤回与单据版本递增在同一写事务内完成（`UPDATE accounting_documents SET version=version+1 ... WHERE id=? AND version=?`），并追加单据事件 `撤回证据附件：{filename}（原因：{reason}）`，供审计追溯。
  - 附件写入、下载、撤回继续按账套/公司隔离；原始文件读取仍需相应权限。
- 上传绑定：`upload_bindings.py` 的绑定用途加入 `document_attachment`，`uploads.py` 的 `DirectUploadPurpose` 同步扩展；通过既有两阶段上传意图（`upload_intents` → 绑定候选/确认）完成上传，`consumed` 后绑定不可变，重放同一 `upload_id` 按幂等语义返回既有结果，不重复登记附件或重复递增版本。
- 批量上传限制：单文件 10 MB、每单最多 10 个附件且合计不超过 50 MB（已撤回附件不占用有效附件配额与合计大小，但历史元数据保留）；超限在服务端拒绝（附件数量或合计 50 MB 超限返回 409，单文件超过 10 MB 返回 413），不依赖前端提示；单文件大小上限由 `AttachmentBodyLimitMiddleware` 与服务层共同兜底。
- 路由：
  - `POST /api/books/{book_id}/documents/{document_id}/attachments` 支持可选 `upload_id` 表单字段与直接文件上传，复用既有上传意图；`expected_version` 必填并做乐观并发校验。
  - `POST /api/books/{book_id}/documents/{document_id}/attachments/{attachment_id}/withdraw`，请求体含 `expected_version` 与 `reason`，返回 `{attachment, withdrawal, version, withdrawn: true}`。
  - 单据详情 `GET` 返回 `attachments`（有效）与 `withdrawn_attachments`（已撤回，含原因/撤回人/撤回时间），保持既有字段兼容。

### 前端（`src/DocumentsWorkbench.tsx`、`src/documents-types.ts`、`src/upload-client.ts`、`src/documents-workbench.css`）

- `documents-types.ts`：新增 `DocumentAttachmentWithdrawal`、`DocumentWithdrawnAttachment`、`DocumentAttachmentWithdrawResult`，并在 `DocumentDetail` 增加 `withdrawn_attachments`；`upload-client.ts` 的直传用途加入 `document_attachment`。
- `DocumentsWorkbench.tsx` 证据附件面板：
  - 文件选择支持多选并逐项顺序直传，`prepareDirectUpload(session, file, 'document_attachment')` 取得预签名地址后调用附件登记接口；每项显示独立回执（成功 / 同一附件已存在 / 失败及原因），失败不阻断其余文件；本地版本随每次成功响应推进，后续请求携带最新版本。
  - 对每个有效附件提供“撤回”入口（`aria-label="撤回附件 <filename>"`），打开撤回面板（`role="group" aria-label="撤回证据附件"`），填写原因后确认，带 `expected_version` 提交；显示服务端 422/409/403 错误。
  - 展示“已撤回证据附件”列表（`aria-label="已撤回证据附件"`），含原因、撤回人、时间与“已撤回”状态；已撤回附件不再出现在有效附件列表。
  - 单据离开草稿/封存后，上传与撤回入口不再显示；但服务端仍独立校验（见测试）。
  - 保留既有单文件上传文案与回执语义（`已选择：…`、`同一证据附件已存在，未重复上传。`、`单个证据附件不能超过 10 MB。`），未改动其他单据工作台入口。
- 未改动 B5 批量凭证/对账/撤回区域与 B4 待办/批量复核/异常区域（并行成员继续使用同一文件，合并后类型检查通过）。

### 数据模型与迁移

- 新增（未改历史迁移或校验和）：
  - SQLite `nexus_backend/migrations/sqlite/249_b6_document_attachment_withdrawals.sql`：重建 `upload_intents` 以在 CHECK 中接受 `document_attachment` 用途（保留既有行、绑定候选视图与守卫触发器），新增 `document_attachment_withdrawals` 表（唯一 `attachment_id`、原因 2–500 字符 CHECK、只追加/不可变/禁删触发器、公司写入门控），并更新附件相关的引用完整性。
  - PostgreSQL `nexus_backend/migrations/postgres/343_b6_document_attachment_withdrawals.sql`：扩展 `upload_intents` 用途约束与 `upload_binding_expected`/绑定视图 `document_attachment` 分支，新增 `accounting.document_attachment_withdrawals` 表、FORCE RLS、账套/公司隔离策略、只追加/不可变/禁删触发器与 `company_write_table_guard`。
- `deploy/release/migration-review.json`：当前工作区 578 个迁移文件（330 PostgreSQL / 248 SQLite），`candidate_migration_sha256=0f297df40b0858b6751d852e3844f6696d395070f0db2b9083876283adc56ad3`，覆盖 SQLite 249 / PostgreSQL 343；无当前 578 文件候选的真实 PG16/17 实跑证据，保持 `status=pending_postgres_apply`，未用旧候选 PG 证据覆盖新迁移；未手改任何门禁回执。

## 2. 改动文件清单

- 后端：`nexus_backend/app/documents/attachments.py`、`nexus_backend/app/documents/router.py`、`nexus_backend/app/uploads.py`、`nexus_backend/app/upload_bindings.py`（随 `nexus_backend/app/documents/` 目录整体为未提交新增）。
- 迁移：`nexus_backend/migrations/sqlite/249_b6_document_attachment_withdrawals.sql`、`nexus_backend/migrations/postgres/343_b6_document_attachment_withdrawals.sql`（新）。
- 后端测试：`nexus_backend/tests/test_b6_attachment_evidence.py`（新，4 个用例）。
- 前端：`src/DocumentsWorkbench.tsx`、`src/documents-types.ts`、`src/upload-client.ts`、`src/documents-workbench.css`。
- e2e：`e2e/b6-attachment-evidence.spec.ts`（新，1 个完整浏览器用例）。
- 发布/验收登记：`docs/CURRENT_ACCEPTANCE.md`、本文件。

## 3. 执行命令与真实结果

后端测试统一使用项目 `.venv` Python（`C:\Users\Fei\Desktop\AI应用\nexus-ai-kuaiji\.venv\Scripts\python.exe`）。

| 命令 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b6_attachment_evidence.py nexus_backend/tests/test_p1_03_document_evidence_roles.py nexus_backend/tests/test_p0_f10_manifest_routes.py nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_ag00_migration_idempotency.py nexus_backend/tests/test_migration_idempotency_scanner.py nexus_backend/tests/test_migration_money_types.py nexus_backend/tests/test_qs01_migration_integrity.py -p scripts.qa_no_skip -q` | **68 passed, 1 warning**（106.23s；B6 证据撤回/封存拒绝/批量限制/上传意图恰好一次 + P1_03 + 迁移结构与兼容/历史/幂等/金额类型） |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b4_documents_workbench.py nexus_backend/tests/test_p1_01_document_chain.py nexus_backend/tests/test_p1_02_document_vouchers.py nexus_backend/tests/test_upload_reference_binding.py nexus_backend/tests/test_upload_binding_http.py -p scripts.qa_no_skip -q` | **47 passed, 1 warning**（131.48s；B4/P1 单据链/凭证/上传绑定回归） |
| `.venv\Scripts\ruff.exe check nexus_backend\app\documents nexus_backend\app\uploads.py nexus_backend\app\upload_bindings.py nexus_backend\tests\test_b6_attachment_evidence.py scripts` | **All checks passed** |
| `.venv\Scripts\python.exe scripts\check_migration_idempotency.py` | 退出 0（静态扫描；343 等动态 DDL 标记为需真实 PostgreSQL 回放） |
| 指纹：`.venv\Scripts\python.exe -c "import sys, json; sys.path.insert(0,'scripts'); from release_candidate import candidate_fingerprint, worktree_clean; print(json.dumps({'candidate': candidate_fingerprint(), 'worktree_clean': worktree_clean()}, ensure_ascii=False))"` | 见 §4（并行成员持续改动时以收尾复算为准） |
| `npm run typecheck` | 通过（exit 0） |
| `npm run lint` | 通过（exit 0） |
| `npx vitest run`（较早一轮 B6 改动后） | **186 文件 / 1641 passed** |
| `npm run build`（`TEMP/TMP` 指向仓库内 `.tmp-build`） | 通过（4.34s，仅既有 chunk 体积提示） |
| 真实浏览器 e2e：`.venv\Scripts` 置于 PATH 最前、`TEMP/TMP` 指向仓库内 `.tmp-e2e`，`npx playwright test e2e/b6-attachment-evidence.spec.ts e2e/a2-formal-voucher-flow.spec.ts --reporter=line` | **2 passed**（50.2s：B6 批量上传逐项回执/撤回原因审计/原件留档/封存后不可撤回；A2 正式账套凭证全链路回归） |

### B6 用例覆盖要点

- `test_withdraw_is_auditable_append_only_and_keeps_original_bytes`：撤回写入追加记录、原子增版本、只追加事件，原元数据与原始字节保留且可审计；重复撤回 409；原因长度 422。
- `test_withdraw_rejected_once_document_leaves_draft`：提交/离开草稿后撤回在服务端被拒绝（不依赖 UI 隐藏）。
- `test_batch_upload_limits_are_enforced_server_side`：超过 10 个附件与超过 10 MB/类型/权限等在服务端校验；已撤回附件不占有效配额；重复上传去重。
- `test_http_document_attachment_upload_intent_is_replayable_exactly_once`：直接上传意图 + `document_attachment` 绑定，重放同一 `upload_id` 只登记一次、版本只递增一次。
- e2e：张丽敏（制单）走批量选 2 文件上传逐项回执、短原因撤回被拦、合法原因撤回后有效列表移除且“已撤回证据附件”显示原因/撤回人/时间、混合批次（重复+新文件）回执、提交封存后无上传/撤回按钮。

## 4. 候选指纹与迁移复核状态

- 收尾复算（2026-12-16 01:24 前后）：HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`；`worktree_clean=false`；source 2816 文件 / `9a06ab0bc199923fd2606404061a1c7f111a5ff2ef72fb2b025595bd6fa6272d`；migration 578 文件 / `0f297df40b0858b6751d852e3844f6696d395070f0db2b9083876283adc56ad3`。工作区并行成员仍可能继续改动，source 指纹会随最终合并变化；本文档不修改任何回执。
- `deploy/release/migration-review.json`：`status=pending_postgres_apply`，`candidate_migration_sha256` 与当前 migration 指纹一致；`verify_migration` 因 pending 抛出 `GateError: migration review has not passed`（预期，未绕过）。
- 仅本地 SQLite 合成数据验收；未取得独立 PG16/17 实例对 578 文件候选做实跑，故不标 verified、不用旧候选 PG 证据覆盖新迁移。
- 未 commit/push/deploy；未使用真实客户数据或生产凭据。

## 5. 剩余阻塞与说明

- 真实 PostgreSQL 16/17 对当前 578 文件候选（含本工作包 249/343）的迁移回放与迁移复核 `verified`：待可用独立 PG16/17 实例与授权。
- 远端 CI/发布门禁与部署授权不在本工作包范围。
- 本工作包浏览器 e2e 使用本地临时目录内的合成数据与临时存储，未新增依赖或外部服务。

## 6. 复核补充：合计 50 MB 与单文件 10 MB 拒绝测试（2026-12-16 02:00 前后）

复核对第 16 行“每单最多 10 个附件且合计不超过 50 MB”的覆盖检查发现原测试仅覆盖 10 个附件数量上限；补充如下（仅测试与文档，未动迁移、`deploy/release/migration-review.json` 或回执）：

- `test_attachment_aggregate_bytes_limit_rejects_without_insert_or_version_bump`：以元数据方式构造 5 个各 10 MB 原件（`store.put_original` 后设置 `size_bytes`，不写 50 MB 真文件），第 6 个 `add` 在合计超过 `MAX_ATTACHMENT_BYTES`（50 MB）时返回 409，断言有效附件仍为 5、合计等于 `MAX_ATTACHMENT_BYTES`、单据版本未递增。
- `test_single_document_attachment_over_10mb_is_rejected_before_storage`：`MAX_FILE_BYTES + 1` 字节在 `validate_attachment` 与 `store.put_original` 均被 413 拒绝，且不产生附件行。
- `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_b6_attachment_evidence.py -q`：**6 passed（33.86s）**（原 4 + 补充 2）。
- `.venv\Scripts\ruff.exe check nexus_backend\tests\test_b6_attachment_evidence.py`：All checks passed。
- 收尾候选指纹（2026-12-16 02:06 前后）：HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`；source 2833 文件 / `fe38fdd0d07f448e1ef2f85d1040dd3e91de982fbdcbdcd64cd46d6fe3993eb8`；migration 580 文件 / `38c02871f8c942ed9c429a14f0676184caf031d864bca0e97b525e003da1e190`。并行改动继续存在，最终以合并后复算为准；`migration-review.json` 保持 `pending_postgres_apply`，无当前候选 PG16/17 证据。
- 最终复算（2026-12-16 02:09 前后，其他成员并行新增迁移/源码）：source 2835 文件 / `3c2c61495748eff5af4424b0a18ac8882f43ce4c7fa3d7e70da2e8b927f8c90e`；migration 582 文件 / `ed2ef75e25b1affeb9f73b69a25e07d57506e9c129813c18e4139fd6ef790018`；`migration-review.json` 仍为 580 文件摘要且 `pending_postgres_apply`，由迁移负责人按流程同步，本工作包未改回执。
