<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# F1/F2 Agent 编排器、工具注册与六类任务验收记录（2026-12-16）

覆盖原始编号 F1、F2。全部为本地工作区实现与验收（未 commit / push / deploy），未使用真实模型、真实银行/发票/客户数据或生产凭据；测试与评测基线均使用合成账套与合成数据。

## 1. 目标与边界

- **F1 编排器与工具注册**：新增 `app/agent` 模块，提供任务规划/路由（每次运行记录路由与调用步骤）、确定性工具注册表（六类任务）、显式模型网关边界（默认关闭并带调用/Token/成本预算硬拦截）、运行记录、降级转人工、人工接管、只追加审计与成本事实。
- **F2 六类任务**：
  1. `document_classification` 单据分类与字段补全（复用 `app.automation` 规则与 `AutomationService.run_document_classification`）；
  2. `template_matching` 收入确认/计提模板匹配（同上，模板必须唯一且启用、科目启用、期间开放）；
  3. `bank_match` 银行流水精确匹配与核销建议（复用 `AutomationService.run_bank_match` / `treasury.receipt_matcher` 五字段精确唯一规则）；
  4. `expense_reconciliation` 报销三方比对与差异解释（只读复用 `AnalyticsService.reimbursement_recon`）；
  5. `close_attribution` 月结检查归因（只读复用 `b04_close` 的 `get`/`list`/`_snapshot` 预检快照，不执行预检落库、锁期或发布）；
  6. `tax_policy_qa` 带出处税率/政策问答（复用 `TaxPolicyQaService.answer` 确定性政策库，计算类/无依据问题拒答）。
- **模型与金额边界**：模型与规则只做分类、抽取、解释与编排；**金额、税额、余额、匹配关系、科目映射全部来自显式输入或既有确定性引擎**。编排器与全部工具 `model_used=false`、`deterministic=true`；不调用任何真实模型，不臆造匹配或金额。
- **人工闸门**：写动作只能经“预览（指纹 + 30 分钟过期）→ 人工明确确认（`confirmed=true` + 幂等键）”执行；单据类仅调用既有 `DocumentService.create` 生成**草稿**（不提交/不审批/不生成凭证/不过账），银行匹配类仅“接受建议”（不写连接器匹配表、不改流水状态、不核销、不过账）。L2 为默认级别，L3 白名单由既有 `automation` 设置控制且默认关闭。
- **幂等/失败语义**：运行以 `(book, task_type, idempotency_key)` + 请求指纹幂等；同键重复执行重放结果（`idempotent_replay=true`），同键不同请求 409，运行中/失败不自动重发。写动作确认以 `idempotency_key` 幂等（回执重放），失败只记录 `confirm_failed` 回执与审计、不自动重试。所有运行、步骤、发现、预览、确认、复核、接管均写只追加事件与统一 `audit_events`。
- **权限隔离**：自动化类任务/写动作预览确认/复核/接管要求账套 `edit`（复核允许 `edit` 或 `review`）；只读比对、月结归因、政策问答及列表/详情/评测要求账套 `read`；跨事务所/公司/账套按既有 `AccessControl` 隔离，越权 403、不可见 404。
- **低置信转人工**：自动化低置信/缺字段/歧义/多候选/模板缺失/银行不唯一或部分匹配一律 `manual_review` 并进入统一异常池（`source_type='automation'`），异常池项可追溯；只读任务的差异、月结阻断项、拒答同样生成待人工复核发现并进入异常池，不隐藏不确定性。
- **模型网关边界**：`ModelGateway` 默认 `deterministic_only`，未注入提供方时拒绝任何模型调用；即使显式注入提供方，也在调用前按调用次数/Token/成本预算硬拦截，调用后记录真实用量并拒绝超预算结果；编排器自身不调用网关。无任何模型提供方、密钥或网络访问代码。

## 2. 后端实现

新增 `nexus_backend/app/agent/`：

- `models.py`：六类任务、运行/发现/动作/复核状态与标签；请求模型（`AgentRunCreate`、`DocumentTaskInput`、`TemplateMatchInput`、`ExpenseReconciliationInput`、`CloseAttributionInput`、`TaxPolicyQaInput`、`ActionPreview`、`ActionConfirm`、`FindingReviewRequest`、`RunTakeoverRequest`），金额用 `money_to_cents` 校验、日期/期间格式校验、`extra=forbid`；任务 `input` 中禁止携带 `book_id`/`idempotency_key`（422）。
- `tools.py`：确定性工具注册表（六个工具，含引擎、所需能力、写动作与边界、输入/输出说明、置信度策略、`model_used/auto_approval/auto_posting=false`）与策略原则；`get_tool`/`requires_edit`。
- `model_gateway.py`：`ModelBudget`、`ModelGatewayError`（带 `code`）与 `ModelGateway`；默认关闭；`invoke` 前检查调用/Token/成本预算，提供方返回值与用量校验、用量记录、超预算拒绝；`status()`/`usage()`/`within_budget()`。
- `service.py`：`AgentOrchestratorService(db, *, automation=None, analytics=None, close=None, tax_qa=None, exception_pool=None, model_gateway=None)`：
  - **运行编排**：校验输入与账套权限 → 写事务内按键幂等占位 `agent_runs`（`running`）并记录 `run_planned` 步骤 → 调用对应工具 → 工具异常统一降级为 `manual_review` 发现（`agent.degraded`）并转人工，不抛半途失败、不自动重试 → 写事务内落 `agent_run_steps`、`agent_findings`（按幂等 `dedup_key` 复用已有发现）、`agent_run_findings`、异常池升级、事件与审计（`agent.task.run`）→ 更新运行终态与结果快照。运行视图暴露 `model_used=false`、`deterministic=true`、`human_gate=true`、`writes_performed=0`。
  - **工具结果映射**：自动化建议 `suggested` → 待人工确认发现 + `create_draft`/`accept_match` 写动作（复用建议、不重复写建议）；`manual_review` → 待人工复核发现并转异常池；已确认/失败/驳回分别映射为确认/失败/驳回状态；自动化已关联异常池项时复用其 `exception_item_id`。只读任务生成只读发现（`action_kind=null`）并按差异/阻断/拒答转异常池。
  - **写动作**：`preview_action` 校验发现 `suggested`、对应自动化建议仍为 `suggested`，生成 sha256 指纹、30 分钟过期、期望建议版本与预览内容（含“仅草稿/仅接受匹配建议，不提交/不审批/不核销/不过账”等警告），使旧 prepared 动作过期，写事件与审计 `agent.action.preview`；`confirm_action` 校验 `confirmed=true`、指纹、未过期、幂等键与发现/建议当前状态，先以条件更新占位 `confirming`，再调用既有自动化确认；成功写 `confirmed` 动作 + 只追加回执 + 发现确认结果 + 事件/审计 `agent.action.confirm`，同幂等键重放同一回执；失败写 `confirm_failed` 回执/动作/发现与错误（不自动重试），过期/版本变化/状态变化均 409 且不执行。
  - **复核**：`review_finding` 仅对待处理发现，使用 `expected_version` 乐观并发；`acknowledged` 仅用于无写动作发现；`rejected`/`corrected` 需说明（2–500 字），`corrected` 可带修正内容；驳回自动化建议同步调用 `automation.reject`（同版本、原因），保留原建议历史；写只追加 `agent_reviews`、事件与审计 `agent.finding.review`。
  - **人工接管**：`takeover_run` 拒绝仍在执行的运行，已完成/降级/失败运行可一次性接管为 `taken_over` 并记录接管人/时间/原因、事件与审计 `agent.run.takeover`，重复接管 409。
  - **评测与成本基线**：`evaluation` 只从 `agent_runs/findings/reviews/actions` 事实表重算（不取埋点、不由模型生成），输出运行/发现/复核/动作分布、自动建议率、人工复核率、准确率、修正率、驳回率、确认成功率（分母 0 一律 `null`）、口径 `definitions`、成本事实（模型调用/Token/成本为 0、预算上限 0、`within_budget=true`）与模型网关状态；`overview` 汇总工具、策略、评测与计数；`list_tools` 附带工具注册表、模型网关状态与成本事实。
  - **F2 合成标注评测基线（2026-12-16 补修）**：新增 `nexus_backend/app/agent/baseline.py`（`BASELINE_ID=agent-labeled-baseline-v1`）提供六类任务的合成标注正/反例 42 条（13 正例 / 29 反例），覆盖低置信缺字段、类型歧义/冲突/不支持、模板歧义/未匹配/缺失、银行无唯一/金额不符/重复/拆分/回执不完整/对方不符、报销重复/金额不一致/缺票/歧义/未入账差异、月结阻断/缺报告/未复核/已关期、政策问答计算类/缺期间/期间歧义/缺依据/未生效/冲突/税种歧义拒答与有据可答；每条正/反例标注 `polarity`、`expected`（auto=预期自动通过/自动建议，manual=预期转人工/拒答/异常）与合成输入（无真实客户/银行/发票数据），预测由确定性规则现场重算（复用 `automation.rules.classify_document_request`、`AutomationService._resolve_template`、`receipt_matcher.match`、编排器报销/月结判定与 `tax_policy.qa` 纯函数），不调用模型；输出 `confusion_matrix`（TP/FP/FN/TN，正类为 auto）、`accuracy`、`recall`、`false_block_rate`（FN÷(TP+FN)，合法正例被错误转人工/拒答，等于 1-recall，明确不等同于事实表 manual_review_rate）、`false_accept_rate`（FP÷(FP+TN)）、`precision`（每项含 value/numerator/denominator，分母 0 返回 `null`）、`by_task`（六类任务各自正/反例数与混淆指标）、`definitions` 与逐条 `cases`；`evaluation()` 返回新增 `synthetic_baseline`、`human_correction_rate`（= agent_reviews 事实表 corrected÷reviewed，含 numerator/denominator/source，分母 0 为 `null`；解释标注基线不含人工修正记录，不参与该指标）、`baseline_metrics_source=synthetic_labeled_baseline`，并在 `definitions` 补充 recall/false_block_rate/human_correction_rate/合成基线口径；`GET /api/agent/evaluation?book_id=` 直接返回上述内容。前端评测看板属 F3 范围，本补修仅交付后端报告、定义与文档。
  - 审计动作：`agent.task.run`、`agent.action.preview`、`agent.action.confirm`、`agent.finding.review`、`agent.run.takeover`；事件表 `agent_events` 只追加。
- `router.py`：`/api/agent` 路由：`GET /tools`、`GET /overview?book_id=`、`POST /runs`、`GET /runs?book_id=`、`GET /runs/{run_id}`、`POST /runs/{run_id}/takeover`、`GET /findings?book_id=&status=&task_type=`、`GET /findings/{finding_id}`、`POST /findings/{finding_id}/actions/preview`、`POST /findings/{finding_id}/review`、`GET /actions/{action_id}`、`POST /actions/{action_id}/confirm`、`GET /evaluation?book_id=`。
- `main.py`：装配 `AgentOrchestratorService`（复用 `AutomationService`、`AnalyticsService`、`CloseService`、`TaxPolicyQaService`、`ExceptionPoolService`）并注册 `build_agent_router(actor)`。

### 数据模型（前向迁移，未改历史迁移）

- SQLite `nexus_backend/migrations/sqlite/261_agent_orchestrator.sql`：新增 `agent_runs`、`agent_run_steps`、`agent_findings`、`agent_run_findings`、`agent_actions`、`agent_action_receipts`、`agent_reviews`、`agent_events` 8 张表；CHECK/UNIQUE 约束、运行/发现/动作身份不可变与状态流转守卫、步骤/回执/复核/事件/关联只追加禁删禁改、同公司一致性写入守卫；不修改既有表。
- PostgreSQL `nexus_backend/migrations/postgres/355_agent_orchestrator.sql`：创建相同的 `accounting.agent_*` 8 张表，CHECK/UNIQUE、只追加与状态守卫触发器、强制 RLS 租户策略（`accounting.actor_firm()` / `accounting.company_visible(company_id)`）、公司写入门控与最小权限角色授权（只追加表仅 SELECT/INSERT）。
- `deploy/release/migration-review.json` 已按流程同步为当前 602 迁移文件候选指纹 `34a42e3db9670c4b5b043360564eef5ce9133a96da0ba5cb24001838ea3ab9bd`（342 PostgreSQL + 260 SQLite），`status=pending_postgres_apply`；旧 570 文件候选的 PG16/17 证据仅作 stale boundary，不覆盖 SQLite 246–261 / PostgreSQL 340–355（含 261/355）。

## 3. 测试与真实验证结果

统一使用项目 `.venv` Python 与 npm。新增 `nexus_backend/tests/test_f1f2_agent_orchestrator.py`（**18 用例**，含 2026-12-16 F2 评测补修）覆盖：工具注册表与策略（L2 默认、L3 默认关闭、无自动执行）、模型网关边界与预算硬拦截（默认拒绝、次数/Token/成本三类超预算 409 且不发送、用量记录、成本事实为 0）、单据分类/模板匹配仅草稿（预览指纹/确认/不提交不审批不生成凭证不过账）、低置信转人工入异常池与驳回同步、银行精确匹配确认仅接受建议（不改连接器匹配表与流水状态、不核销）、银行无唯一/拆分/部分/重复转人工、幂等重放/同键冲突/发现复用、报销比对与月结归因只读及异常落池、政策问答带引用与拒答转人工、动作过期与失败不重发、工具异常降级不重发、复核（知悉/驳回/修正）与版本冲突、人工接管、权限/跨账套隔离、评测事实指标（分母 0 为 `null`；`test_synthetic_labeled_baseline_metrics_and_zero_denominators` 覆盖 TP/FP/FN/TN 真实计算、六类任务标注正/反例细分、accuracy/recall/false_block_rate/false_accept_rate/precision 分子分母、零分母 `null`、低置信/无唯一匹配/拒答归类、确定性重算一致、人工修正率事实表口径与空表 null、评测 API 返回基线字段）、SQLite 261 迁移守卫与一致性、HTTP 路由全链路（含工具/概览/评测/发现）。

真实执行结果：

- 2026-12-16 补修后 `pytest nexus_backend/tests/test_f1f2_agent_orchestrator.py -q`：**18 passed**（73.04s，1 条既有 Starlette 弃用告警）。
- 2026-12-16 补修后 `pytest nexus_backend/tests/test_c7c8_automation.py -q`：**9 passed**（45.80s）。
- 基线首次实现前 `pytest nexus_backend/tests/test_f1f2_agent_orchestrator.py -q`：**17 passed**（76.76s）。
- 相关回归 `pytest test_c7c8_automation.py test_b8_b9_exception_pool_metrics.py test_b04_api.py test_e2e3e5_analytics.py test_e1e4_tax_workbench.py test_migration_structure.py test_migration_compatibility.py test_migration_idempotency_ledger.py test_release_migration_history.py test_release_deploy_contract.py -q`：**80 passed**（143.19s，1 warning；定稿后复跑 80 passed / 140.82s）。
- 迁移幂等/完整性补充 `pytest test_ag00_migration_idempotency.py test_qs01_migration_integrity.py test_migration_idempotency_scanner.py -q`：**25 passed**（1.26s）。
- `python scripts/check_migration_idempotency.py`：退出 0（126 条动态 DDL 提示需真实 PG 重放，含 `355_agent_orchestrator.sql`）。
- `ruff check nexus_backend/app/agent nexus_backend/tests/test_f1f2_agent_orchestrator.py`：All checks passed（补修后复跑目标文件 `nexus_backend/app/agent/baseline.py nexus_backend/app/agent/service.py nexus_backend/tests/test_f1f2_agent_orchestrator.py` 同样通过）。
- 当前任务未改前端：`npm run typecheck` 退出 0；`npm run lint` 退出 0；`npm run build` 成功（4.61s，TEMP 指向工作区 `tmp_test/esbuild-tmp` 以避开本机 esbuild 临时文件删除拒绝）。

## 4. 候选指纹与迁移复核状态

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`（未提交）。
- source：`2966` 文件 / `ef2c04caa863de3c574e112cac520ea3fe0d7dced39537e2b51739894bfedcef`（F2 评测补修后收尾快照，含并行成员改动；以 `scripts/release_candidate.py` 的 `candidate_fingerprint()` 重算；此前为 2965 文件 / `309c9ba7…`）。
- migration：`602` 文件 / `34a42e3db9670c4b5b043360564eef5ce9133a96da0ba5cb24001838ea3ab9bd`（342 PostgreSQL / 260 SQLite）。
- 2026-12-16 补修未新增或修改迁移文件，迁移指纹保持 602 文件 / `34a42e3d…`；`migration-review.json` 未改动，继续 `pending_postgres_apply`。
- `deploy/release/migration-review.json` 与上述 602 文件迁移指纹一致，`status=pending_postgres_apply`；未用旧候选 PG 证据覆盖新迁移，未手改回执。
- `worktree_clean=false`；未授权 commit / push / deploy；未运行真实 PG16/17 重放、远端 CI 或同候选发布门禁。

## 5. 改动文件

新增：`nexus_backend/app/agent/__init__.py`、`models.py`、`tools.py`、`model_gateway.py`、`service.py`、`router.py`、`baseline.py`（F2 评测补修）；`nexus_backend/migrations/sqlite/261_agent_orchestrator.sql`；`nexus_backend/migrations/postgres/355_agent_orchestrator.sql`；`nexus_backend/tests/test_f1f2_agent_orchestrator.py`；本文件。
修改：`nexus_backend/app/main.py`（装配服务与路由）；`nexus_backend/app/agent/service.py`（evaluation 增 synthetic_baseline/human_correction_rate/baseline_metrics_source/definitions）；`nexus_backend/tests/test_f1f2_agent_orchestrator.py`（新增合成基线测试与评测断言）；`deploy/release/migration-review.json`（同步 602 文件候选，`pending_postgres_apply`）；`docs/CURRENT_ACCEPTANCE.md`（登记 F1/F2 行）。

## 6. 剩余阻塞与边界

- 本候选 602 迁移文件（含 SQLite 261 / PostgreSQL 355）的真实 PostgreSQL 16/17 应用、RLS/触发器与幂等证据缺失，`migration-review.json` 保持 `pending_postgres_apply`；`release_gate.py` 缺同候选 PG/构建/恢复证据与人工批准，按设计阻断。
- 未新增前端页面/浏览器 e2e（F3 负责运行日志/回放与运营页面）；仅完成服务与 HTTP API、后端专项与相关回归。
- F2 合成评测基线的标注集与确定性重算已具备并可通过 `GET /api/agent/evaluation?book_id=` 获取；评测流程页面/看板与抽样质检仍属 F3 范围。基线为合成标注（非真实客户数据），用于回归确定性规则与指标口径，不替代真实试点评估（F4 需真实客户授权与数据，当前无授权即如实阻塞）。
- 模型网关仅为边界与预算守卫，不包含真实模型提供方；任何后续模型辅助任务必须经该边界并另行人工批准，不能绕过或由模型计算金额/税额/余额。
- 写动作边界：单据类只生成草稿，不提交/审批/生成凭证/过账；银行匹配只接受建议，不写连接器匹配表、不改流水状态、不核销；月结归因为只读快照，不执行预检落库/锁期/发布。L3 白名单默认关闭且由既有自动化设置控制。
