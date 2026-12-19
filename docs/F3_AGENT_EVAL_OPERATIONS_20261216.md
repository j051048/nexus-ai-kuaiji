<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# F3 Agent 评测、运营与审计回放验收记录（2026-12-16）

覆盖原始编号 F3。全部为本地工作区实现与验收（未 commit / push / deploy），未使用真实模型、真实客户数据或生产凭据；评测集默认使用合成标注基线，脱敏样本必须带授权引用且入库前脱敏。

## 1. 目标与边界

- **评测模块**：新增 `nexus_backend/app/agent_eval/` 模块，提供评测集与不可变版本、确定性评测运行、门槛判定（accuracy/recall/false_block_rate/false_accept_rate）、按任务细分、样本级结果与 SHA-256 指纹。
- **运营与质检**：按期间对 Agent 发现进行确定性抽样（`sha256(seed:finding_id)`）生成质量批次、脱敏快照；独立复核人逐样本评级（良好/需修正/差），版本并发校验；生成月度质量报告与质量门槛，汇总运行、发现、复核、动作、成本事实。
- **运营看板与成本预算**：`ops_dashboard` 从事实表与既有编排器模型网关状态重算运行/发现/动作/复核/质检/合成评测/成本预算与门槛，全部只读，不写业务表、不调用模型、不自动变更权限或扩张 L3。
- **审计回放**：按 `AgentRun` 重放运行、步骤、发现、事件、统一审计（脱敏后），返回 `replay_sha256` 与只读说明；可还原工具调用链与人工接管记录，不重新执行工具、不写库。
- **模型与数据边界**：不调用任何真实模型，`model_used=false`、`deterministic=true`、`reproducible=true`、`real_data=false`；评测运行只依据已保存的标注用例与确定性判定现场重算，不编造分数、不使用真实客户/银行/发票数据；`synthetic` 用例禁止出现手机号/邮箱/身份证号（PII 检测拒绝 422），脱敏样本必须声明 `authorization_ref` 且入库前经 `redact_data` 脱敏并记录脱敏字段。
- **权限与隔离**：所有读写经 `AccessControl` 账套范围校验与公司隔离；评测集/版本/运行/质检批次/报告创建与生成要求账套 `edit`，样本复核要求独立复核人（`review` 能力且非发现创建人）与 `expected_version` 乐观并发；跨事务所/公司/账套不可见 404 或越权 403；评测结果不改变任何权限（`auto_permission_changes=[]`）。
- **幂等/失败语义**：创建/生成入口支持 `idempotency_key` 与请求指纹；同键同请求重放返回原对象（`idempotent_replay=true`），同键不同请求 409；重复执行评测最多保留可追溯记录，不修改既有历史版本；不自动重试或自动补分。

## 2. 后端实现

新增 `nexus_backend/app/agent_eval/`：

- `models.py`：请求/响应模型与常量（来源 `synthetic`/`redacted_samples`、等级 `good`/`needs_correction`/`bad`、门槛默认值 `EVAL_DEFAULT_THRESHOLDS`/`QUALITY_DEFAULT_THRESHOLDS`、Pydantic `extra=forbid`、期间/用例字段校验）。
- `redaction.py`：脱敏策略 `agent-redaction-v1`，识别邮箱/身份证/银行卡/手机号与敏感字段键，`redact_data` 返回脱敏结果与掩码记录，`find_pii_kinds` 检测合成集 PII 违规。
- `service.py`：`AgentEvaluationService(db, *, orchestrator=None)`：
  - 评测集/版本：`create_eval_set`、`list_eval_sets`、`get_eval_set`、`create_eval_version`；版本只增不可变，合成来源直接读取 `app.agent.baseline.SYNTHETIC_CASES`（42 条标注用例）并二次校验结构与 PII；脱敏来源要求 `authorization_ref` 且逐条脱敏后保存；用例 SHA-256 指纹。
  - 评测运行：`create_eval_run`、`list_eval_runs`、`get_eval_run`；现场逐条 `evaluate_case` 得到 TP/FP/FN/TN 与 accuracy/recall/false_block_rate/false_accept_rate/precision（含分子/分母/样本数，分母 0 返回 `null`），按六类任务细分；门槛检查 `passed`/`failed`/`insufficient_data`，`blocked` 标记超限项；`auto_permission_changes=[]`、`governance_note`；记录 `result_sha256`、脱敏与用例指纹；幂等重放。
  - 质量抽样：`create_quality_batch`、`list_quality_batches`、`get_quality_batch`、`review_quality_sample`；按期间事实表发现确定性排序取前 N 条，脱敏快照；`review_quality_sample` 校验独立复核人、版本、未评级，写评级/备注/复核人/时间与版本+1，全部评完后批次转 `completed` 并计算质量通过率/低质量率。
  - 质量报告：`generate_quality_report`、`list_quality_reports`、`get_quality_report`；按账套/期间版本递增生成，聚合运行、发现、复核、动作、质检批次、最新合成评测与成本预算事实；门槛结果 `passed`/`failed`/`insufficient_data`，`report_sha256`，幂等重放；不自动授予权限。
  - 运营看板与回放：`ops_dashboard` 只读返回运行/发现/动作/复核/质检/合成评测/成本预算/门槛/定义；`replay_run` 返回运行的步骤、发现、事件、脱敏审计、`replay_sha256`、`replay_version=agent-replay-v1`、`read_only=true`、`redaction` 与 `auto_permission_changes=[]`，不重新执行工具、不写业务数据。
  - 审计动作：`agent.eval.set_create`、`agent.eval.set_version`、`agent.eval.run`、`agent.quality.batch_create`、`agent.quality.batch_lookup`、`agent.quality.sample_review`、`agent.quality.report_generate`（写入既有 `audit_events`）。
- `router.py`：`/api/agent-eval` 路由：`GET/POST /sets`、`GET /sets/{id}`、`POST /sets/{id}/versions`、`POST /runs`、`GET /runs`、`GET /runs/{id}`、`GET /runs/{id}/replay`、`POST/GET /quality/batches`、`GET /quality/batches/{id}`、`POST /quality/samples/{sample_id}/review`、`POST/GET /quality/reports`、`GET /quality/reports/{id}`、`GET /operations`；其中回放路由校验账套访问后调用 `AgentOrchestratorService.get_run` 与 `replay_run` 的只读重放。
- `main.py`：装配 `AgentEvaluationService`（注入既有 `AgentOrchestratorService`）并注册 `build_agent_eval_router`；应用状态挂载 `state.agent_eval`。

### 数据模型（前向迁移，未改历史迁移）

- SQLite `nexus_backend/migrations/sqlite/262_agent_eval_ops.sql`：新增 `agent_eval_sets`、`agent_eval_set_versions`、`agent_eval_runs`、`agent_quality_batches`、`agent_quality_samples`、`agent_quality_reports` 6 张表；CHECK/UNIQUE 约束、身份不可变与状态流转守卫（批次单向完成、样本仅一次独立评级）、只追加表禁改禁删、同公司一致性写入守卫；不修改既有表。
- PostgreSQL `nexus_backend/migrations/postgres/356_agent_eval_ops.sql`：创建相同 `accounting.agent_eval_*` / `accounting.agent_quality_*` 表，CHECK/UNIQUE、只追加与状态守卫触发器、强制 RLS 租户策略（`accounting.actor_firm()` / `accounting.company_visible(company_id)`）、公司写入门控与最小权限角色授权。
- `deploy/release/migration-review.json` 已同步当前 604 文件候选（343 PostgreSQL + 261 SQLite）指纹 `77f150f50045fa5aa5b60d3c0525d0a2114e7533b10d17f27e13ece073ddf477`，`status=pending_postgres_apply`；旧 570 文件候选 PG16/17 证据仅作 stale boundary，不覆盖 SQLite 246–262 / PostgreSQL 340–356（含 262/356）。未手改回执。

## 3. 前端实现

- 新增 `src/agent-eval-types.ts`：常量标签（六类任务、五个分区、来源、等级、门槛/运行/发现状态）、类型、`agentEvalQuery`、`agentEvalRateText`（`null → "—"`）、`agentEvalRatioText`（`百分比（分子/分母）`）、`isAgentEvalPeriod`、`parseAgentEvalCases`（拒绝非法 JSON/非对象）。
- 新增 `src/AgentEvaluationWorkbench.tsx`：挂载于单据工作台新分区 `agent-eval`（`src/ledgers-types.ts` 和 `src/DocumentsWorkbench.tsx`），包含五个分区：运营看板、评测集与评测运行、抽样质检、质量报告、审计回放；无账套空态；按钮按账套 `edit`/`review` 权限门控；创建评测集/版本/运行/质检批次/报告与样本复核均带幂等键；回放输入 Agent 运行 ID 并展示只读脱敏结果；界面固定展示“L2 默认、L3 白名单默认关闭”“不调用模型、不计算金额/税额/余额、不自动审批/核销/过账、不自动修改权限”“只读事实重算”“脱敏”“独立复核人”等边界说明。
- 新增 `src/agent-eval.css`（设计令牌样式，未改全局样式）；新增 `src/agent-eval.test.ts` 8 用例（分区挂载、标签、指标文本 null、查询/期间/用例 JSON 校验、空态与选账套渲染、接口与边界静态断言）。
- 未新增浏览器 e2e；前端通过 vitest SSR/静态契约测试与 typecheck/lint/build 验证，页面仅调用 `/api/agent-eval/*` 与 `/api/agent/runs`，不调用模型、不做权限变更。

## 4. 测试与真实验证结果

统一使用项目 `.venv` Python 与 npm。新增 `nexus_backend/tests/test_f3_agent_eval.py`（**7 用例**）覆盖：合成评测集与版本创建（42 用例、版本不可变、指纹、幂等与同键冲突）、脱敏样本与 PII 拒绝、评测运行现场重算（指标/分子分母/按任务细分/门槛与 `blocked`）、零分母 `null`、幂等重放、权限与跨账套隔离、质检批次确定性抽样/独立复核人/版本冲突/完成后禁止再评、质量报告门槛与幂等、运营看板只读与成本事实、审计回放只读/脱敏/`replay_sha256` 一致、SQLite 262 迁移守卫与一致性；并补充 HTTP 路由全链路断言。

真实执行结果（2026-12-16）：

- `pytest nexus_backend/tests/test_f3_agent_eval.py -q`：**7 passed**（38.70s，1 条既有 Starlette 弃用告警）。
- `pytest nexus_backend/tests/test_f3_agent_eval.py nexus_backend/tests/test_f1f2_agent_orchestrator.py -q`：**25 passed**（93.69s）。
- `pytest test_migration_structure.py test_migration_compatibility.py test_release_migration_history.py test_qs01_migration_integrity.py -q`：**25 passed**（13.75s）。
- `python scripts/check_migration_idempotency.py`：退出 0（动态 SQL 提示含 356 等 PG 迁移，需真实 PG 重放）。
- `ruff check nexus_backend/app/agent_eval nexus_backend/app/main.py nexus_backend/tests/test_f3_agent_eval.py`：All checks passed。
- `npm run typecheck` 退出 0；`npm run lint` 退出 0；`npx prettier --check` 本任务 6 个前端文件通过。
- `npx vitest run src/agent-eval.test.ts`：**8 passed**；全量 `npm test`：**197 文件 / 1721 passed**（5.28s）。
- `npm run build`：首次在默认 `%TEMP%` 下 `vite:esbuild-transpile` 删除临时文件被本机拒绝（`Access is denied`），设置 `TEMP/TMP` 为工作区 `tmp_test/esbuild-tmp` 后构建成功（3.97s，仅既有 chunk 体积提示）。
- `node scripts/frontend_budget.mjs dist`：退出 1，报告 `budget:homeCss` 145234 > 145000（超出 234 字节）；新增 `.aev` 样式位于 `DocumentsWorkbench-*.css` 而非首页 CSS，该超额由并行前端样式改动共同导致，本任务未改首页样式，未放宽预算门禁。
- `npm run format:check`：退出 1，26 个并行/既有文件未格式化（本任务新增/修改文件已通过 prettier 检查）。

## 5. 候选指纹与迁移复核状态

- HEAD：`f509f5c3fc612c18c3fb94c75015d1feda962800`（未提交，`worktree_clean=false`）。
- source（写文档前收尾重算）：`2978` 文件 / `c8e173043d494948bb4fe19ad150248cc39aea9aa73aba9c702b55afe77b0a3e`。
- migration：`604` 文件 / `77f150f50045fa5aa5b60d3c0525d0a2114e7533b10d17f27e13ece073ddf477`（343 PostgreSQL / 261 SQLite）。
- `deploy/release/migration-review.json` 与上述 604 文件迁移指纹一致，`status=pending_postgres_apply`；未用旧候选 PG16/17 证据覆盖新迁移，未手改回执。
- 未授权 commit / push / deploy；未运行真实 PG16/17 重放、远端 CI 或同候选发布门禁。

## 6. 改动文件

- 后端新增：`nexus_backend/app/agent_eval/__init__.py`、`models.py`、`redaction.py`、`service.py`、`router.py`；`nexus_backend/tests/test_f3_agent_eval.py`。
- 迁移新增：`nexus_backend/migrations/sqlite/262_agent_eval_ops.sql`；`nexus_backend/migrations/postgres/356_agent_eval_ops.sql`。
- 后端/配置修改：`nexus_backend/app/main.py`（装配服务与路由）；`deploy/release/migration-review.json`（同步 604 文件候选，`pending_postgres_apply`）。
- 前端新增：`src/agent-eval-types.ts`、`src/AgentEvaluationWorkbench.tsx`、`src/agent-eval.css`、`src/agent-eval.test.ts`；修改 `src/ledgers-types.ts`、`src/DocumentsWorkbench.tsx`（新增 `agent-eval` 分区与挂载）。
- 文档：本文件；`docs/CURRENT_ACCEPTANCE.md`（登记 F3 行与候选说明）。

## 7. 剩余阻塞与边界

- 本候选 604 迁移文件（含 SQLite 262 / PostgreSQL 356）的真实 PostgreSQL 16/17 空库前向应用、升级、RLS/触发器与幂等证据缺失，`migration-review.json` 保持 `pending_postgres_apply`；`release_gate.py` 缺同候选 PG/构建/恢复证据与人工批准，按设计阻断。
- 未执行 F3 浏览器 e2e；前端以 vitest SSR/静态契约、typecheck、lint、build 验证。`frontend_budget.mjs` 的 `homeCss` 超额来自并行前端样式，需由对应负责人处理，本任务未放宽门禁。
- 评测为合成标注基线 + 事实表重算，不替代真实客户试点评估；F4 需真实客户授权与数据，当前无授权即如实阻塞。
- 不调用真实模型、不使用真实客户/银行/发票数据或生产凭据；模型网关仍默认 `deterministic_only`，L3 白名单默认关闭，评测结果不自动改变权限。
