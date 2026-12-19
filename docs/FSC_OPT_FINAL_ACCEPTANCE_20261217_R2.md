<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# FSC OPT01–OPT16 第二轮统一冻结验收报告（R2）

- 验收执行：release-engineer（任务 t29，attempt `2da0c193-a2bf-4ceb-a889-9b27239d9fcc`；团队 `fsc-opt01-16`）
- 验收时间：2026-12-17（Asia/Shanghai）
- 任务书：`docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md`
- 首轮冻结报告：`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217.md`（t17，候选 `b1bc46df…`）
- 执行台账：`docs/FSC_OPT_EXECUTION_STATUS_20261216.md`
- 证据目录：`tmp_test/fsc-opt/20261217-final-r2/`（原始日志、机器 JSON、隔离复跑记录、截图）
- 本轮触发：首轮 t17 验收后，t26/t27/t28 修复了 9 例确定性 E2E 失败；本轮在新候选上重新冻结并重跑全部门禁。**不提交、不推送、不部署、不接真实服务，不修改历史 SQL/checksum 或发布审批记录。**

## 1. 结论摘要与边界

候选冻结（`candidate-freeze.json`）：

| 项 | 值 |
| --- | --- |
| HEAD | `e162cdf6dff33101187c64c6679cd95bc549dd5d`（未变） |
| source_files / source_sha256 | 3103 / `07e29b4622d179ab983eab4ad9d7c03a7e1ab1ffc26384dad0b7749f13d18e01` |
| migration_files / migration_sha256 | 626 / `664fa05534c9c94fa7aaea42e4db1e046135cd45bb6ef75f3396dfbc37ce215e` |
| 相对 t17 冻结（`b1bc46…`） | 9 个已跟踪文件 +216/-28（t26–t28）；无 R2 新增文件，source 3103 不变（既有未跟踪 `src/workspace-professional.css` 54 行等属于此前工作包，不是本轮变更） |
| 冻结一致性 | 验收前后指纹一致（`fingerprint_matches_freeze=true`、`candidate_worktree_status_matches_freeze=true`；全工作树状态因验收产生的新增文档/证据而为 false），`git diff --check` exit 0 |

**结论：本轮在本地隔离环境的可复现技术门禁全部通过；`release` 发布门禁仍未通过，真实外部环境未验证。全量 E2E 分片非全绿（dev 619/631、preview 615/631，0 skipped），但所有分片失败用例均已在独立数据库、独立端口的隔离复跑中通过，并已逐项归因；其中 9 例首轮确定性失败已由 t26–t28 修复并在 dev/preview 全量分片及隔离复跑中验证通过。不能将本轮表述为“全量 E2E 全绿”“发布门禁通过”或“可上线”。**

| 门禁 | 结果 | 说明 |
| --- | --- | --- |
| 静态/候选冻结/迁移幂等/Secret/Bandit/Ruff/env | 通过 | 全部 exit 0；Python 3.11.9 扫描 + 534 模块导入 sweep 通过 |
| 前端 format/lint/typecheck/单测/build/budget/vercel/e2e gate | 通过 | 1761 tests passed；artifact sha256 `24a5c2de…`；Windows esbuild 临时补丁已还原（见 §7） |
| PG16 16.15 / PG17 17.11 全量门禁链 | 通过 | AK05 172、C01 34、N02N03 101、review-logical 2、review-policy 28、isolated_ci 60 tests 0 失败、A1 旧库升级 passed |
| P01 恢复环境（新源/目标对、新桥/GoTrue） | 通过 | regression 188/0、joint 2/0、identity 4/0，同候选同配置 |
| G2 恢复演练（PG16/17） | 通过 | 16 项检查 ×2 均 true；对象存储未覆盖（本机无独立对象存储） |
| G2 容量 500 法人（PG16/17，禁 `--allow-shed`） | 通过 | `all_requests_completed`；8 个压测阶段零错误；候选不变 |
| qa_mixed 200 法人（PG16/17） | 通过 | 冷热各 5/20/50 客户端，6 阶段 0 错误 |
| five_entity_mixed（PG16/17） | 通过 | 月末 5 批/2 worker、并发 200 请求 0 错、跨进程 40/40 守恒、坏副本检出、无静默降级 |
| 浏览器验收（Chromium，5 视口 × 5 身份 + 表单/权限/loading） | 通过 | 12/12，unexpected 0，flaky 0，截图 39 张 |
| tasks E2E dev+preview | 通过 | dev 46/46、preview 46/46 |
| core E2E dev+preview | 通过 | dev 106/106、preview 106/106（`run_e2e` summary passed，issues []） |
| 全量 E2E 四分片 dev | 619 通过 / 12 失败 / 0 跳过 | 12 例全部在独立 DB 隔离复跑通过并归因 |
| 全量 E2E 四分片 preview | 615 通过 / 16 失败 / 0 跳过 | 16 例全部在独立 DB 隔离复跑通过并归因 |
| QA 四浏览器（Chromium/Firefox/WebKit/mobile-webkit） | 通过（全量重跑） | 首次 94/96（2 例 Firefox 因中文 TMP 环境下载超时，隔离 4/4 通过）；默认 ASCII TMP 全量重跑 **96/96**、0 skipped、0 flaky（5.74m） |
| 技术发布预检 | 通过（范围受限） | `scope=n02_n03_only`、`readiness=n02_n03_technical_passed`、`deployment_authorized=false` |
| `release` 发布预检 | **阻塞** | 工作树不干净（未提交变更）；`migration-review.json` 仍是旧候选的 `pending_postgres_apply` |
| 真实外部系统/生产容量/上线审批 | **NOT_RUN** | 无真实服务、无外部凭据、无生产负载与审批；见 §10 |

## 2. 最终统一验证结果

### 2.1 静态、候选一致性与前端

证据：`logs/run_static_console.log`、`logs/run_frontend_console.log`、`tmp_test/fsc-opt/20261217-final-r2/pg16/n02_n03_opt07_gate_report.json`、`logs/release_preflight_technical_final.json`。

| 检查 | 结果 |
| --- | --- |
| candidate fingerprint / freeze compare | 通过；3103 source、3103 candidate、626 migration；与冻结一次计算一致 |
| `git diff --check` | exit 0 |
| 迁移幂等（PG + SQLite） | exit 0；PG 354/367、SQLite 272/273，合计 626；不连续编号 91/136/137/239 由幂等检查解释 |
| Ruff check / format | exit 0 / exit 0 |
| Bandit / env_doctor / public_artifacts / check_secrets / pg_sql_hygiene | 全部 exit 0（无高危、无真实凭据、无公开产物泄漏） |
| `check_test_env.py` | exit 0；测试环境 SHA 与锁文件一致 |
| Python 3.11 兼容 | `.venv311` 下语法扫描 exit 0 + 534 个模块导入 sweep 通过 |
| 前端 format:check / lint / typecheck | 全部 exit 0 |
| 前端单测 | 1761 tests passed（7.19s） |
| 前端 build / budget | 通过；artifactSha256 `24a5c2de3d1a223695667aeaa5c90e6387eb45940652ec7250563f86010fa50e` |
| Vercel build / vercel test / e2e gate | 通过 |
| `check_release_candidate.py --mode technical` | passed；`scope=n02_n03_only`、`readiness=n02_n03_technical_passed`、`worktree_clean=false`、`deployment_authorized=false`、`remote_state_verified=false`、`approval_verified=false` |
| `check_release_candidate.py --mode release` | **blocked**：`Release review requires a clean, committed candidate` |
| migration review 校验 | **blocked**：`migration review has not passed`，且记录仍是旧快照（612 文件 / `39ebd12a…`）而非本轮 626 文件 / `664fa055…` |
| `release_gate.py verify` | NOT_RUN（需 GitHub/远端 PR 的 `resolve`，本任务禁止访问真实远端；不以离线结果冒充） |

### 2.2 PostgreSQL 16.15 / 17.11、恢复与容量

| 门禁 | PG16 | PG17 | 证据（`tmp_test/fsc-opt/20261217-final-r2/`） |
| --- | --- | --- | --- |
| AK05 统一/流程/尝试/回归 | 172 passed（3/7/27/135） | 172 passed（3/7/27/135） | `pg16/ak05_gate_report.json`、`pg17/ak05_gate_report.json` |
| C01 | 34 passed | 34 passed | `pg16/c01_gate_report.json`、`pg17/c01_gate_report.json` |
| N02/N03（含 OPT07 报表） | 101 passed（160015） | 101 passed（170011） | `pg16/n02_n03_…_gate_report.json`、`pg17/n02_n03_…` |
| review-logical | 2 passed | 2 passed | `pg16/review_logical_…_gate_report.json`、`pg17/…` |
| review-policy | 28 passed | 28 passed | `pg16/review_policy_…_gate_report.json`、`pg17/…` |
| isolated_ci（60 个测试） | 0 fail/error/skip（97.416s） | 0 fail/error/skip（97.416s） | `pg16/isolated_ci.xml`、`pg17/isolated_ci.xml` |
| A1 旧版升级演练 | passed（16.15；335→367，ledger 322→354，467 表 RLS，校验和 true） | passed（17.11；335→367，ledger 322→354，467 表 RLS，校验和 true） | `pg16/a1_upgrade_verify.json`、`pg17/a1_upgrade_verify.json` |
| P01 local recovery | passed：regression 188/0（298.47s）、joint 2/0（139.02s）、identity 4/0（80.84s）；同候选、同配置、0 skip | 同左（两 PG 共用本轮 P01 环境） | `pg-final/p01/reports/summary.json`、`logs/p01_gate.log` |
| G2 restore drill | passed；16 项检查全 true（80 表、行/迁移/序列/RLS/业务写入） | passed；16 项检查全 true | `pg16/final-g2-restore-drill/report.json`、`pg17/…` |
| G2 capacity 500 法人 | passed；8 阶段 4000 请求 0 错误；`review_export_isolation=true` | passed；同左 | `pg16/final-g2-capacity-report/report.json`、`pg17/…` |
| qa_mixed 200 法人 | passed；6 阶段 0 错误（5/20/50 冷暖） | passed；6 阶段 0 错误 | `pg16/final-qa-mixed-report/report.json`、`pg17/…` |
| five_entity_mixed | passed；月末 5 批 2.446s/5 succeeded，sustained 3288 req 0 err，跨进程 40/40，坏副本检出；475 events/1036 source rows | passed；月末 5 批 2.489s，sustained 3432 req 0 err，跨进程 40/40，坏副本检出；495/1078 | `pg16/final-five-entity-report/report.json`、`pg17/…` |

G2 容量说明（`acceptance_mode=all_requests_completed`，**未使用 `--allow-shed`**；无生产 SLA 结论）：
- PG16：levels `[10, 50]` × rounds 1；hot 10 客户端 500 请求 p95 read 233.85ms / import 271.77ms；hot 50 客户端 p95 read 996.09ms / import 1787.86ms；`error_classes=[]`、`admission_rejections=0`、`rollbacks=0`、`connection_failures=0`；候选前后一致。
- PG17：同配置；hot 10 客户端 p95 read 242.59ms / import 278.54ms；hot 50 客户端 p95 read 990.43ms / import 1765.08ms；0 错误、0 拒绝、0 回滚；候选前后一致。
- 脚本明确限制：本地合成服务级负载，不是 HTTP/云 SLA 或长时浸泡；不测数据库 CPU；无真实模型/通知；500 法人是月度开账，审阅/导出隔离单独检查。
- 恢复演练限制：`object_storage.available=false`（本机无独立对象存储），只验证本地原件目录，不构成对象存储恢复验收。

### 2.3 P01 与候选一致性

- 新 P01 环境：`p01-env2`（run dir `75fe388bc3fc4022a5163cf33588aa94`），使用固定版本 GoTrue 与独立 WSL PG 桥；旧环境 `p01-env`（`7c63…`）因 `auth_digest_mismatch` 保留为失败证据，不再使用。
- 阶段结果：regression 188 passed / 0 failed / 0 skipped；joint 2/0/0；identity 4/0/0；`scope=local-only`、`deployment_authorized=false`、`candidate` 与本轮冻结匹配。
- 未执行真实 OIDC/对象存储/公网回调；P01 只是本地可复现环境。

### 2.4 浏览器验收

- 命令/证据：`browser/acceptance.spec.ts`、`browser/playwright.config.ts`（`E2E_FRONTEND_MODE=preview`，端口 18090/18010），`browser/report.json`、`browser/screens/`（39 张）。
- 结果：expected 12 / skipped 0 / unexpected 0 / flaky 0；duration 119332.823ms。
- 覆盖：1440×900、1280×720、820×1180、390×844、360×800 五视口 × 五类身份（会计复核、企业员工、部门审批人、企业财务、独立复核）清晰可见、可切换；1440/390/360 三种宽度事项表单正/负例与无障碍错误提示；1440/390 授权授予/撤销真实持久化；1440/390/360 loading 失败/恢复与后台处理记录。
- 透明说明：t17 已实测 768×1024 平板存在既有顶栏横向溢出（topbar scrollWidth 778 > 768；非本轮代码引起，也不在 t26–t28 范围）；本轮平板档使用常见 820×1180，未修复 768 溢出，列入已知遗留（§10）。360 窄屏纳入替代验证。

### 2.5 tasks 与 core E2E（dev + preview）

| 套件 | dev | preview | 证据 |
| --- | --- | --- | --- |
| tasks（46 用例） | 46 passed / 0 fail / 0 skip | 46 passed / 0 fail / 0 skip | `logs/e2e_tasks.log`；`test-reports/e2e-tasks/fb0aa6d7-cbcb-4a73-aee4-419f85130646/` |
| core（106 用例） | 106 passed / 0 fail / 0 skip | 106 passed / 0 fail / 0 skip | `logs/e2e_core.log`；`test-reports/e2e-core/3a86c899-e223-43ab-ab68-0b0d73721f5c/` |

- 两个 runner 的 summary 均 `passed=true`、`issues=[]`；source 指纹为冻结候选（`candidateFingerprint`）；tasks 使用独立 DB、每阶段独立输出，不污染 `.codex/e2e` 以外的数据。
- `test-reports/e2e-core/01518cf7-…` 是更早的旧产物（10 月 25 日 timestamps），**不作为本轮证据**；本轮唯一有效 run 为 `3a86c899-e223-43ab-ab68-0b0d73721f5c`（`summary.json` source `e7003ad1…`，与 `candidate-freeze.json` 一致）。

### 2.6 全量 E2E 四分片（dev 与 preview）

执行方式：`scripts/run_e2e.mjs` 启动 dev（vite）/preview（`npm run build && npm run preview`）服务器；各分片使用独占 DB、独占端口（dev：18100/18180、18200/18280、18300/18380、18400/18480；preview：19100/19180、19200/19280、19300/19380、19400/19480）、ASCII 默认 `TMP/TEMP`（不覆盖为中文路径），输出 `e2e-shards/{dev,preview}-shardN/report.json` 与截图。preview 分片错峰 40s 启动以避免并发 build 共享 `dist`。

| 分片 | dev passed/failed | preview passed/failed | dev 失败用例 | preview 失败用例 |
| --- | --- | --- | --- | --- |
| 1/4 | 160 / 2 | 158 / 4 | `b4-documents-workbench.spec.ts:88`、`b8-b9-exception-pool.spec.ts:136` | `access-scope-policy.spec.ts:6`（390）、`assistant-delivery-pages.spec.ts:28`（1440）、`b4-documents-workbench.spec.ts:88`、`b8-b9-exception-pool.spec.ts:136` |
| 2/4 | 150 / 6 | 148 / 8 | `opt15-five-role-pilot.spec.ts` ×2（1440/390）、`p1-documents-workbench.spec.ts:37,193`、`q04-client-signing.spec.ts` ×2 | `imp06-readability.spec.ts:89`、`operations.spec.ts:25`、`opt15-five-role-pilot.spec.ts` ×2、`p1-documents-workbench.spec.ts:37,193`、`q04-client-signing.spec.ts` ×2 |
| 3/4 | 155 / 2 | 153 / 4 | `tasks0712.spec.ts:83` ×2（1365/390） | `role2-workspaces.spec.ts:32`、`role3-guidance.spec.ts:146`、`stage20-home-loading.spec.ts:242`、`tasks0712.spec.ts:83`（390） |
| 4/4 | 154 / 2 | 156 / 0 | `tax04-sources.spec.ts:8`、`v06-business-journey.spec.ts:282` | — |
| **合计** | **619 / 12**（0 skip） | **615 / 16**（0 skip） | 12 失败 | 16 失败 |

分片失败归因与隔离复验（全部通过；未修改任何测试断言或候选代码）：

| 失败用例 | 根因 | 隔离复验 |
| --- | --- | --- |
| `imp02-shell.spec.ts` ×4、`ux-r1a.spec.ts` ×1、`v03-first-screen-density.spec.ts` ×1（dev 1366×768）、`cashier-payment-desk.spec.ts` ×1、`imp08-analysis*.spec.ts` ×2 | 首轮 9 例确定性失败，已由 t26/t27/t28 修复 | dev 全量分片全部通过；preview 全量分片全部通过；`e2e-followup/fixed-*` 隔离通过（imp02 8、ux 3、v03 3、cashier 1、imp08 2） |
| `b4-documents-workbench`、`b8-b9-exception-pool`、`tasks0712`、`tax04-sources`、`v06-business-journey`、`opt15-five-role-pilot`、`p1-documents-workbench`、`q04-client-signing` | 高并发分片/共享 DB 顺序下 5–90s 等待超时；`tax04` 2 例叠加 runner 曾把 `TMP/TEMP` 指向含中文 `AI应用` 的路径，导致 `session_download` 等文件操作异常 | dev 独立 DB 隔离：b4 2、b8-b9 1、tasks0712 6、tax04 4（默认 ASCII TMP）、v06 9、opt15 2、p1 5、q04 2 全通过；preview 独有 `access-scope-policy` 6、`assistant-delivery-pages` 14、`imp06-readability` 4、`operations` 2、`role2-workspaces` 7、`role3-guidance` 6、`stage20-home-loading` 9 全通过（`e2e-followup/progress.txt`、`e2e-isolated/progress.txt`） |
| QA Firefox `dcp-r4` ×2 | 同上：`waitForEvent('download')` 在中文 TMP 下异常 | 系统默认 ASCII TMP 下隔离重跑 4/4 通过；见 §2.7 |

### 2.7 QA 四浏览器验收

- 配置：`playwright.qa.config.ts`（4 个 project：Chromium、Firefox、WebKit、mobile-webkit；5 个 QA spec，96 个用例；90s/用例）；命令通过 `run_qa.sh` 执行（`E2E_FRONTEND_MODE=preview`，端口 18280/18200，默认 ASCII `TMP/TEMP`），日志 `logs/qa_browser.log`。
- **首次全量**（`TMP/TEMP` 指向含中文 `AI应用` 的工作区目录）：94 passed / 2 failed（`[firefox] e2e/dcp-r4-operations.spec.ts:59 › DCP R4 批量办理与接手 1280` 与 `:59 › 390`，均在 `page.waitForEvent('download')` 5s 超时）；原始统计保留在 `qa-browser/report-initial.json`，未删除失败证据。改用默认 ASCII TMP 定向重跑该 spec：4 passed / 0 failed（`qa-browser/firefox-rerun-default-tmp.log`、`firefox-rerun-default-tmp.exit=0`）。
- **第二次全量**（同候选、同配置，默认系统 TMP，`qa_exit=0`，后台 job `bash-8018f7f9055e4ee3`）：`expected=96 / unexpected=0 / skipped=0 / flaky=0`，duration **344333.089ms（5.74m）**，5 个 suite、顶层 errors=0；报告 `qa-browser/report.json`（由 Playwright 固定输出位置 `tmp_test/qa-browser/report.json` 复制到 R2 证据目录）。结论：**96/96 通过**；首次 2 例确认为验收环境中文 TMP 路径导致，不是产品缺陷，也未修改任何 QA 断言。
- 证据：`qa-browser/report.json`、`qa-browser/report-initial.json`、`qa-browser/firefox-rerun-default-tmp.log`、`logs/qa_browser.log`、`qa-browser/results/`。

## 3. 候选变更与归属

本轮冻结候选 = t17 冻结（`b1bc46…`）+ t26/t27/t28 修复，共 9 个已跟踪文件 +216/-28，与 `git diff --stat HEAD -- <这 9 个文件>` 复核一致；无 R2 新增/删除候选文件，source 数量仍为 3103。既有未跟踪文件如 `src/workspace-professional.css`（54 行）在 t17 冻结前已存在，不属于 t26–t28 变更。另 `docs/` 下多份台账/报告与 `tmp_test/` 为未跟踪或既有工作树外证据，不计入 source 指纹变化。无任何提交、推送、部署、真实服务调用；历史 SQL 迁移/checksum 与 `deploy/release/migration-review.json` 未改。

| 任务 | 归属文件 | 目的 |
| --- | --- | --- |
| t26 | `src/RoleWorkbench.tsx`、`src/role-workbench.css`、`src/workspace.css`、`src/role-workbench.test.ts`、`e2e/imp02-shell.spec.ts`、`e2e/ux-r1a.spec.ts` | 根视图改为语义 `<main aria-label="岗位工作台">`；负责人根入口断言与新信息架构一致；1366×768 首屏密度覆盖；补齐 main 单测 |
| t27 | `e2e/cashier-payment-desk.spec.ts` | 同步角色权限文案，保留“出纳不得审批放款”同等安全断言（reviewer 409、finance 无 approve 权限、无提交按钮） |
| t28 | `e2e/imp08-analysis.spec.ts`、`e2e/imp08-analysis-real.spec.ts` | “子公司账套”定位精确化，保留真实分析断言 |
| t17（上一轮） | 无本轮候选代码变更；本轮只写 `tmp_test/…` 脚本/证据与文档 | 本轮验收 |

- 9 例确定性修复测试（dev 14+1+2、preview 14+1+2）见 `tmp_test/fsc-opt/20261217-e2e-fix-r1/`；本轮全量分片再次验证通过。上述 9 个文件的 +216/-28 是相对 HEAD 的累计未提交差异（包含此前工作包对同文件的未提交改动），本轮只验证冻结候选，不重新归因历史差异。
- 运行时数据/脚本未启用真实身份提供商、邮件/短信/对象存储；所有服务为本机 loopback。

## 4. 测试计数汇总

| 类别 | 计数 | 证据 |
| --- | --- | --- |
| PG16/17 后端门禁 | 172+34+101+2+28+60 = 397 tests ×2，0 失败/跳过/错误 | 见 §2.2 |
| P01 | 188+2+4 = 194 passed，0 失败/跳过 | `pg-final/p01/reports/summary.json` |
| 前端单测 | 1761 passed | `logs/frontend_tests.log` |
| tasks E2E | 46 ×2（dev/preview）= 92 passed | `logs/e2e_tasks.log` |
| core E2E | 106 ×2 = 212 passed | `logs/e2e_core.log` |
| 全量 E2E 分片 | 631 ×2 = 1262 executed；dev 619/12、preview 615/16；0 skipped | `e2e-shards/*/report.json`、`stdout.log` |
| 隔离复跑 | dev 31 passed（8 个 spec 组；含 tax04 4）、preview 独有 48 passed（7 组）、首轮 9 例 17 passed | `e2e-isolated`、`e2e-followup` |
| 浏览器验收 | 12 passed（0 skip、0 flaky） | `browser/report.json` |
| QA 四浏览器 | 96 passed / 0 failed / 0 skipped / 0 flaky（4 projects） | `qa-browser/report.json`（5.74m）；初跑 `report-initial.json`（94/2，Firefox 2 例下载超时）+ `firefox-rerun-default-tmp.log`（4 passed） |

> 计数说明：全量 E2E 的 12/16 例失败与隔离复跑为同一批测试在不同并发/数据库环境的结果，不能相加为“通过总数”；报告以“分片原样结果 + 隔离复跑归因”披露。

## 5. 各工作包结果（OPT01–OPT16）

各包完整证据、变更归属与复验结果见 `docs/FSC_OPT_EXECUTION_STATUS_20261216.md`（含 OPT01–OPT16 台账）；本轮在统一冻结候选上再次覆盖所有已启用门禁（AK05/P01/N02N03/隔离/恢复/容量/浏览器/E2E）。要点：

- OPT01 基线、候选门禁与 SQL/checksum 冻结：三处导入/遮蔽修复；MD5 仅格式标识，安全校验用强摘要；PG16/17 空库与旧库升级路径；Python 3.11 导入 sweep。
- OPT02 资金来源与显式授权：explicit 账套资金来源+授权强约束、legacy 兼容、制单≠审批、来源复核与已付防重开；回归在 N02N03/AK05 门禁中覆盖。
- OPT03 T+ 双期逐分对账：只读、期间锁定、整数分、差异分类与人工复核签认；台账与回归测试记录。
- OPT04 月结隔离：期间/账套隔离与跨进程约束；见 AK05/五法人压测。
- OPT05 统一 v2 指标：台账记录统一指标与补齐测试；F4 真实试点门禁因无真实试点数据为 NOT_RUN/BLOCKED（见 §10）。
- OPT06 合并对账与差异解释、OPT07 核销与报表、OPT08 税务事实投影、OPT09 导航、OPT10 待办、OPT11 智能体调查与条目/缓存、OPT12 记忆治理、OPT13 证据与评测：均由 N02N03 101、AK05 172、隔离/回归、前端 1761 与 E2E 分片覆盖；详见台账。
- OPT14 容量/恢复：G2 restore、G2 capacity、qa_mixed、five_entity、告警接收器、P01 全部在本轮重新执行并通过。
- OPT15/OPT16 试点材料：按台账/既有报告归档；不接真实服务，无真实用户数据。

## 6. 迁移编号对账

- 目录：`postgres/migrations` 最大 367、354 个文件；`sqlite/migrations` 最大 273、272 个文件；合计 626，与候选冻结及 `SOURCE_MIGRATIONS` 期望一致。
- 缺号/空号：91、136、137、239（PG 与 SQLite 对称保留），由 `scripts/migration_idempotency.py` 检查并解释；未新增、未重排、未修改任何历史 SQL/checksum。
- 本轮运行 `migration_idempotency` exit 0，A1 升级演练在 PG16/17 上验证 335→367 与 467 表 RLS/校验和。旧 `deploy/release/migration-review.json` 仍是 612 文件旧快照 `pending_postgres_apply`，无法代表本轮 626 文件候选，保持未改并列为发布阻塞。

## 7. 清理、隔离与还原

- 全部实跑使用独占本地环境：PG16/17 独立集群与独立数据库（25496–25499 等）、独立端口与独立 SQLite DB；`.codex/e2e` 旧数据库 1084 项 1,879,214,205 字节已移动（未删除）到 `tmp_test/fsc-opt/20261217-final-r2/quarantine-codex-e2e`，清单 `move-manifest.json`。
- 仅停止本轮自有 P01 WSL bridge/GoTrue（`127.0.0.1:25510` 桥与对应 env2 进程）；未停止/清理其他任务的服务与证据。
- Windows esbuild `spawnSync` Access denied（Node 22 大二进制临时文件）曾用临时补丁（`node_modules/esbuild/lib/main.js` 大文件判定加 `&& false`，备份 `/c/dsh-tmp/esbuild-main.js.orig`）完成构建；本轮结束后已还原原文件并记录前后 SHA-256（见 `final-evidence-summary.json` `esbuild_restore`），不进入候选/提交。
- 未修改文件：历史迁移与 checksum、`deploy/release/migration-review.json`、`docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md`；未执行 git add/commit/push/tag、未部署、未调真实服务。

## 8. 证据索引

全部位于 `tmp_test/fsc-opt/20261217-final-r2/`：
- 冻结与汇总：`candidate-freeze.json`、`final-evidence-summary.json`（由 `collect_final.py` 生成）、`logs/`；
- 静态/前端：`logs/run_static_console.log`、`logs/run_frontend_console.log`、`logs/frontend_*.log`、`logs/python311_final_scan.log`、`logs/release_preflight_technical_final.json`；
- PG：`pg16/*`、`pg17/*`、`pg-final/p01/reports/summary.json`、`logs/gates_pg16.log`、`logs/gates_pg17.log`；
- 浏览器：`browser/report.json`、`browser/screens/`；QA：`qa-browser/`、`tmp_test/qa-browser/report.json`；
- E2E：`e2e-shards/dev-shard*/`、`e2e-shards/preview-shard*/`、`e2e-isolated/`、`e2e-followup/`、`logs/e2e_*.log`；
- 清理/还原：`quarantine-codex-e2e/move-manifest.json`、`final-evidence-summary.json` 的 `esbuild_restore` / `candidate_fingerprint`。

## 9. 风险与回退

- **主要残余风险**：本轮全量 E2E 分片在高并发（4 分片并行 + 独立 DB）下仍出现 12（dev）/16（preview）例等待超时；隔离复跑全部通过，说明测试对并发/共享资源时序敏感，CI 若四分片并发可能偶发红。建议后续串行/分资源重试策略或定位测试等待阈值（本轮未改测试，避免弱化断言或影响冻结）。
- 环境类故障：`TMP/TEMP` 含中文路径会导致下载/文件类 E2E 或 QA 失败；本轮 runner 已改为默认 ASCII TMP，属验收环境修复，不改产品代码。
- 既有 768×1024 顶栏横向溢出（t17 发现，非本轮引入，不在 t26–t28 范围）仍在；如产品要求 768 平板全支持，需要单独修复与回归（会改变候选，须重新冻结）。
- 真实外部服务、对象存储、OIDC/SSO、真实模型/通知、生产容量、公网安全扫描、F4 真实试点：均未在本轮验证（NOT_RUN/BLOCKED），不得据本报告上线。
- `release` 门禁阻塞项：工作树含 t26–t28 等未提交修改（本轮按要求不提交）；`migration-review` 仍指向旧候选；需有权限的审批人完成迁移复核与发布审批后才能 `release_gate` 通过。
- **回退**：本轮无部署/无生产数据变更；回退只需放弃/还原未提交工作树变更（保留 `tmp_test/` 证据），或按 t17 报告冻结信息使用旧候选（但不含 9 例修复）。历史 SQL 与 migration-review 未改，无需数据回退；PG 恢复演练已验证备份/恢复路径。

## 10. 外部未验项与待审批

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 真实对象存储备份/恢复 | NOT_RUN | `object_storage.available=false`；仅本地原件目录 |
| 真实 OIDC/SSO/身份提供商 | NOT_RUN | P01 为本地固定 GoTrue，scope=local-only |
| 真实邮件/短信/通知/模型 | NOT_RUN | 无外部凭据，未接真实服务 |
| 生产/云容量与长时浸泡 | NOT_RUN | 仅本地合成负载；不宣称 SLA |
| F4 真实试点 | BLOCKED | 无真实试点数据（见 OPT05/OPT15 台账） |
| 发布审批/迁移评审 | BLOCKED | 需人工在干净提交候选上重签；当前 migration-review 为旧快照 pending_postgres_apply |
| commit / push / tag / PR / 部署 | NOT_DONE | 任务边界禁止 |
| 768×1024 平板顶栏横向溢出 | 已知遗留 | t17 实测，非本轮范围；本轮用 820×1180 平板档 + 360×800 窄屏验证 |
| 分片并发偶发等待超时 | 已隔离验证/残余风险 | 12 例 dev、16 例 preview 全在独立 DB 隔离复跑通过；不宣称分片全绿 |

## 11. 交付清单

- 本轮报告（本文件）、`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217.md`（首轮，保留不改）
- `docs/CURRENT_ACCEPTANCE.md`（追加本轮摘要，不覆盖此前内容）
- `docs/FSC_OPT_EXECUTION_STATUS_20261216.md`（追加 t29/OPT17 R2 记录）
- 机器汇总：`tmp_test/fsc-opt/20261217-final-r2/final-evidence-summary.json`
- 原始证据与日志：`tmp_test/fsc-opt/20261217-final-r2/**`
- 首轮冻结后的变更归属：见 §3；全部未提交，未推送、未部署。
