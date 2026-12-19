<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# P1 单据生成凭证与红冲验收（2026-12-15）

## 范围与用户请求

用户请求：继续 P1，做单据生成凭证和红冲功能。

本记录在 [P1 单据链骨架](P1_01_DOCUMENT_CHAIN_20261215.md) 和前端单据工作台之上，补齐“已批准单据 → 人工复核 → 正式凭证”和“正式凭证 → 红字冲销凭证 → 单据已红冲”的闭环。单据审批本身不自动记账；生成凭证和红冲都走独立的人工复核，不在服务端绕过既有证明链。

## 数据模型与迁移

新增前向迁移，不修改历史 SQL 与 checksum：

- PostgreSQL：`nexus_backend/migrations/postgres/337_p1_document_vouchers.sql`
- SQLite：`nexus_backend/migrations/sqlite/243_p1_document_vouchers.sql`

内容：

- `accounting_document_lines` 增加 `direction`（`debit`/`credit`，NOT NULL，默认 `debit`，带 CHECK）。历史行自动按借方回填。
- 新增 `accounting_document_vouchers`：
  - 同一单据的 `generation`/`reversal` 各只有一条关联（`UNIQUE(document_id, kind)`）。
  - 关联记录带 `attempt`、`review_request_id`（唯一、外键指向 `manual_review_requests`）与 `voucher_id`（唯一、外键指向 `vouchers`）。
  - 只允许指向同一账套的单据、手工凭证复核申请和正式凭证；凭证记账前 `voucher_id` 必须为空。
  - 插入后身份字段、创建信息与账套归属不可修改，`attempt` 只能递增，已绑定的 `voucher_id` 不可改；禁止删除。
  - PostgreSQL 表启用并强制 RLS，写路径受公司写作用域触发器保护；SQLite 用触发器实现等价保护。

## 业务规则

### 生成凭证

1. 仅 `approved` 单据可申请；需要账套编辑权，并校验 `expected_version`。
2. 生成前不绕过账簿前置条件：由现有 `ManualReviewService` 校验会计期间开放、冻结期初绑定与复核政策。
3. 单据行按当前长期账套的启用末级科目映射 `account_code`；行 `payload` 作为辅助核算维度；同一科目 + 版本 + 辅助维度且同一方向的金额合并，借贷方向冲突或缺少科目会明确拒绝。
4. 借贷必须平衡，至少两行；凭证类型为 `记`，日期取单据日期，摘要由单据类型、单号和摘要组成（截断到 500 字符）；凭证命令键 `doc-generation-{document_id}-{attempt}`。
5. 申请先落入 `manual_review_requests`（待复核），不直接写 `vouchers`。申请人撤回后再次申请会递增 `attempt` 并生成新申请，旧申请及理由保留。
6. 复核人必须与手工凭证制单人分离；复核通过并正式记账后，关联记录写入 `voucher_id`。如果复核从通用手工凭证队列完成，`manual_review.post_in_transaction` 会调用单据关联收口，单据详情同步看到凭证。
7. 已记账关联再次申请会幂等返回当前详情，不生成第二张凭证；并发/重复申请通过关联表唯一约束与命令幂等键避免重号或重复记账。

### 红冲

1. 先决条件：单据已批准，生成凭证已正式记账；需要账套编辑权与 `expected_version`。
2. 红冲凭证逐行取原凭证的科目、科目版本、辅助维度与来源引用，借贷方向对调；`relation_kind=reversal`，关联 `original_voucher_id`；凭证日期取单据日期，凭证类型沿用原凭证，摘要以“红冲记字N号”开头；命令键 `doc-reversal-{document_id}-{attempt}`。
3. 仍先生成待复核的手工红字凭证申请，由另一位复核人批准并入账；同一原凭证只能有一张有效的红字冲销凭证（沿用 `voucher_relations` 与手工复核规则）。
4. 红冲凭证记账时，在同一个数据库事务内将单据从 `approved` 改为 `reversed`（版本加一，追加“红冲”事件，原因进入事件说明）；`reversed` 为终态，不允许再提交、作废、再次生成或重复红冲。
5. 如果原凭证已被其他入口红冲，本功能不会再生成第二张红冲凭证，并返回冲突错误。

### 权限与并发

- P1_02 阶段生成/红冲申请需要账套 `edit` 能力，复核并入账需要账套 `review` 能力；自审仍被拒绝。P1_03 已细化为：生成/红冲申请需要 `voucher_prepare`（账套 `edit` + 单据凭证制单岗，或自动管理），复核并入账需要 `voucher_review`（账套 `review` + 单据凭证复核岗，或自动管理），详见 P1_03。
- 所有单据写操作以 `expected_version` 乐观锁；单据头/行在非草稿态不可变；关联记录撤销/重提时不删除历史人工复核申请。
- 人工复核申请的撤回仍由既有手工凭证复核入口完成；前端单据工作台暂未增加“撤回申请”按钮，但服务端支持撤回后重新申请。

## 接口

在既有 `/api/books/{book_id}/documents` 路由下增加：

| 方法与路径 | 作用 | 请求体 |
|---|---|---|
| `POST /{document_id}/voucher` | 生成凭证申请（进入独立复核） | `{ "expected_version": N }` |
| `POST /{document_id}/voucher/approve` | 复核并记账生成凭证 | `{ "expected_version": N, "reason": "..." }` |
| `POST /{document_id}/reversal` | 申请红冲（进入独立复核） | `{ "expected_version": N, "reason": "...至少3字" }` |
| `POST /{document_id}/reversal/approve` | 复核并记账红冲凭证 | `{ "expected_version": N, "reason": "..." }` |

`GET /{document_id}` 的返回新增 `vouchers.generation` 与 `vouchers.reversal`：包含关联状态、复核申请人/版本/状态、凭证摘要与分录预览；已记账时包含凭证号、凭证类型、日期、金额与分录。列表接口保持轻量。

凭证参数与错误语义：

- 单据缺少科目编码或科目未启用/非末级：422；借贷不平衡或同一科目/辅助维度混用借贷方向：422；单据状态、期间、期初绑定或复核政策不满足：409；无权限/跨企业：沿用 403/404。
- 生成/红冲提交成功返回完整单据详情；重复点击已申请成功的单据返回同一详情。
- 新路由复用现有单据 API 的服务端能力核对；落库事务使用公司写作用域，正式凭证仍由 `PostingService` 写 `vouchers`/`voucher_lines`/`voucher_relations`，不直接伪造凭证证据。

## 前端单据工作台

- 单据行表单新增“方向”选择（借/贷，默认借），明细列展示方向；表头金额按借方合计，并显示借贷合计与是否平衡；编辑草稿时回填方向。
- 详情区新增凭证流程面板：
  - 生成凭证申请状态：未申请、待复核、已批准待记账、已记账、已撤回；显示复核申请人和预览分录。
  - 已记账时显示凭证号、凭证类型、凭证日期、单据生成/红冲关联与摘要，可继续发起红冲。
  - 红冲需要填写原因（至少 3 字）；待复核 / 待记账显示“复核并入账”按钮，但由当前申请人本人准备的复核申请不会显示该按钮，改为提示需要另一位有复核权的会计复核。
  - 复核意见输入框用于生成凭证/红冲复核；失败时展示后端错误，成功后刷新列表与详情。
- 操作按钮按业务可执行状态显示；无账套初始化（无长期账套科目/冻结期初）时后端返回明确错误，前端不做假成功。
- 前端只消费接口字段，不在浏览器推断凭证号、借贷平衡或复核权限；真正的次数与凭证仍以服务端为准。

## 验证

| 项目 | 结果 |
|---|---|
| `nexus_backend/tests/test_p1_02_document_vouchers.py` | **6 passed**（凭证申请/记账、红冲、不平衡与状态保护、数据库关联保护、撤回后重提） |
| `nexus_backend/tests/test_p1_01_document_chain.py` | **12 passed**（含草稿单据提前申请凭证返回 409 检查） |
| 受影响过账与复核回归（6 个文件：过账服务、复核政策、结账、责任数据库、税务计提 HTTP、旧稿补核） | **74 passed / 1 warning**（198.51s） |
| 迁移结构、幂等、金额类型、发布迁移历史（7 个文件） | **51 passed** |
| 发布门禁与部署契约 | **96 passed** |
| ruff check | 通过（新增/修改后端文件） |
| 前端单元（`npm test`） | **182 文件 / 1610 passed**（`src/p1-documents-workbench.test.ts` 10 用例） |
| typecheck / lint / build | 通过 |
| 定向 e2e（7 个 spec） | **30 passed**（单据工作台 3 + 回归 27） |

说明：SQLite 与本地 HTTP 路径已覆盖；PostgreSQL 16/17 的迁移、RLS 与触发器实跑仍需独立 PG 环境与授权，不在本轮本地结论内。新增迁移在 `deploy/release/migration-review.json` 中保持 `pending_postgres_apply`，发布门禁按设计继续阻断。

演示种子没有初始化长期账套、科目和冻结期初，因此本地保存的 e2e 截图覆盖的是单据列表/草稿表单/审批与作废流程；凭证生成与红冲的 UI 状态和按钮逻辑由前端单元、以及后端 API/服务测试覆盖，未用该演示种子伪造一套正式账套来截图。

## 候选（P1_02 阶段；当前工作区候选见 P1_03）

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`（工作区未提交）
- source：2773 文件 / `b75861e7649920690f8244b2ef63269d97721514597811c8457b759814cf10da`
- migration：566 文件 / `d10fc45cd99d53bb9e6256c28cb17f93f1e36207b9bab21fe35d8b94b5cecbaa`

## 未做与下一步

- P1_03 已补附件证据上传与凭证岗位权限细化；未做：单据批量生成凭证、跨账套/多个账套批量重试、红冲申请的 GUI 撤回入口。
- 未做：PostgreSQL 16/17 迁移与 RLS 实跑；需独立 PG 环境授权后补。
- 未做：在演示种子中补齐长期账套科目与冻结期初，以便浏览器 e2e 覆盖“生成凭证 → 独立复核 → 红冲”全链路截图。
- 后续：在 P2 业务单据扩展中沿用同一“单据 → 手工复核 → 凭证”路径，避免另造记账与复核入口。
