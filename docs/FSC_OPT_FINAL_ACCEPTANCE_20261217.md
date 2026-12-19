<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# FSC OPT01–OPT16 最终冻结与统一验收报告（2026-12-17）

## 1. 结论摘要与边界

- **本地技术验收结论**：最终冻结候选的静态检查、前端检查/构建/预算、PG16.15/PG17.11 动态门禁、P01 本地恢复、G2 恢复与容量、五个混合负载/恢复场景、浏览器验收与核心 E2E 的本地证据已归档；**全量 E2E 存在 9 例确定性失败（基线陈旧/测试未同步/真实 UI 密度失败）与高负载时序失败，未达到“全绿”**，详见第 2.3/2.4 节，不将其改写成通过。
- **申请发布条件**：**不满足**。`scripts/release_gate.py verify` 所需的迁移回执仍为 `pending_postgres_apply`（且为旧 612 文件候选），构建/恢复发布回执与人工批准、远端 CI 均未取得；`scripts/check_release_candidate.py --mode technical` 在同候选 PG16/17 证据上输出 `status=passed`、`scope=n02_n03_only`、`deployment_authorized=false`、`remote_state_verified=false`、`approval_verified=false`，仅为 N02/N03 技术预检，不是发布批准。
- **候选标识**（本地工作树字节，非提交号）：HEAD `e162cdf6dff33101187c64c6679cd95bc549dd5d`；`source_files=3103`、`source_sha256=b1bc46dfc86c86182513b424449a6277e3d6441786e7e20e0f39ab886cf77b10`；`migration_files=626`（354 PostgreSQL + 272 SQLite）、`migration_sha256=664fa05534c9c94fa7aaea42e4db1e046135cd45bb6ef75f3396dfbc37ce215e`。
- **工作树状态**：未提交（按要求不提交/不推送/不部署）；工作树包含 OPT01–OPT16 与补充修复产生的未提交/未跟踪文件（270 项 `git status --short`，含本轮验收文档与临时汇总脚本）。本报告与 `tmp_test/fsc-opt/20261217-final/` 在最终冻结后新增/修改，不计入上述产品候选指纹（`docs/`、`tmp_test/` 不在候选选择规则内）。最终冻结后未改产品/测试/配置；此前 t17 首轮为格式与 P01 修复做过的改动已包含在冻结指纹中，后续由 t18–t25 完成的改动同属最终候选。
- **环境边界**：全部实跑使用本地隔离库/端口/临时目录，使用虚构或合成数据；未接真实银行、税局、T+、对象存储、身份供应商、通知渠道或模型；未做真实生产切换/多节点/真机验收。所有外部未验项在第 10 节列明。

## 2. 最终统一验收结果

### 2.1 静态、前端与发布技术预检

| 检查 | 结果 | 关键数据/日志 |
|---|---|---|
| 候选指纹复算 | 通过 | `head=e162cdf6…`；3103 / `b1bc46df…`；626 / `664fa055…`；`logs/candidate_fingerprint.log` |
| `git diff --check` | exit 0 | 仅 CRLF 提示，无空白错误；`logs/git_diff_check.log` |
| `scripts/check_migration_idempotency.py` | exit 0（静态模式） | 真实 PG16/17 重放另见 2.2；`logs/migration_idempotency.log` |
| Ruff check / format / Bandit / env_doctor / public_artifacts / check_secrets / pg_sql_hygiene / check_test_env | 全部通过 | `logs/` 对应日志；ruff check `All checks passed!`；ruff format `616 files already formatted`；pg_sql_hygiene `3 passed` |
| Python 3.11 兼容与全模块导入 | 通过 | `tmp_test/fsc-opt/20261217-final/venv311`：`Python 3.11 static annotation scan: OK`、`Application import sweep: 534 module(s) OK`；`logs/python311_compat_final.log` |
| Prettier / ESLint / TypeScript | 通过 | `frontend_format_check.log`、`frontend_lint.log`（0 errors）、`frontend_typecheck.log` |
| Vitest | 通过 | 1760 passed；`frontend_test.log` |
| 生产构建 / 前端预算 / Vercel 构建测试 | 通过 | 构建 5.48s；`homeCss` 预算通过，`artifacts` 摘要 `da6cae65359cebcad72f4af5595f1fa6b18dc1b04fbabf7a343644e59a07251c`；`logs/frontend_build_win_patched.log`、`frontend_budget.log`、`frontend_vercel_build.log`、`frontend_e2e_gate.log` |
| `check_release_candidate.py --mode technical`（同候选 N02/N03 PG16/17） | exit 0（仅技术预检） | `schema=controlled-release-check-v1`、`status=passed`、`scope=n02_n03_only`、`readiness=n02_n03_technical_passed`、`worktree_clean=false`、`deployment_authorized=false`、`remote_state_verified=false`、`approval_verified=false`；`logs/release_candidate_technical_final.json` |

说明：Windows 主机 `%TEMP%` 对 esbuild 的 ACL 拒绝导致构建失败，t17 临时在 `node_modules/esbuild/lib/main.js` 应用阈值绕过（已备份原文件到 `/c/dsh-tmp/esbuild-main.js.orig`），并以 WSL Node 22 构建交叉验证；**最终已还原该文件**，该临时修改不属于候选源码指纹。

### 2.2 PostgreSQL 16.15 / 17.11 与恢复、容量

两个版本均使用独立隔离空库/升级路径，候选在开始与结束时一致。

| 门禁 | PG16.15 | PG17.11 | 证据位置 |
|---|---|---|---|
| AK05 动态门禁（含 unified/process/attempt/regression 组） | passed，172 passed（3/7/27/135） | passed，172 passed（3/7/27/135） | `pg16/ak05/summary.json`、`pg17/ak05/summary.json` |
| C01 租户/RLS/迁移完整性 | passed，34 passed | passed，34 passed | `pg16/c01`、`pg17/c01` |
| N02/N03 发布前技术门禁 | passed，45 + 56 = 101 | passed，45 + 56 = 101 | `pg16/n02n03`、`pg17/n02n03` |
| review-logical / review-policy | passed，2 / 28 | passed，2 / 28 | `pg16/review-logical`、`pg16/review-policy`、`pg17/…` |
| isolated CI（JUnit） | tests=60，failures=0，errors=0，skipped=0 | tests=60，failures=0，errors=0，skipped=0 | `pg16/isolated_ci.xml`、`pg17/isolated_ci.xml` |
| P01 本地恢复（regression/joint/identity） | 同候选同配置 passed：188/0 skipped、2/0、4/0（291.97s / 128.92s / 76.43s） | 同一 run 覆盖 PG16/17 | `pg-final/p01-rerun/reports/summary.json`；run `runs/3f48786f8fc54725bcb0157ef31975e5` |
| G2 恢复演练 | passed，16 项检查全 true，454 行 0 不一致 | passed，同左 | `pg16/final-g2-restore-drill/report.json`、`pg17/final-g2-restore-drill/report.json` |
| G2 500 家容量（4 phase ×500 请求） | passed：首 phase 6.283s，读 p95 129.76ms，导入 p95 189.87ms，0 错/拒，pool max 4，queued 640，gate 全 true | passed：6.552s，读 p95 136.86ms，导入 p95 191.62ms，0 错/拒，gate 全 true | `pg16/final-g2-capacity-report/report.json`、`pg17/final-g2-capacity-report/report.json` |
| QA 混合负载 200 家 | passed | passed | `pg16/final-qa-mixed-report/report.json`、`pg17/final-qa-mixed-report/report.json` |
| 五法人热点混合（60s/8 客户端、月末 5 批、2 进程、故障注入恢复） | passed | passed | `pg16/final-five-entity-report/report.json`、`pg17/final-five-entity-report/report.json` |

统一门禁日志：`logs/gates_pg16.log`、`logs/gates_pg17.log`（均 exit 0）。P01 使用新源/目标库与新桥/GoTrue 环境，详细日志在 `logs/p01_gate_rerun.log`；首次因 PATH 缺少 `pg_restore` 的失败保留于 `pg-final/p01/`，不计为通过。

### 2.3 浏览器验收、核心 E2E 与全量分片

| 运行 | 结果 | 说明/证据 |
|---|---|---|
| OPT 视口验收（`browser/acceptance.spec.ts`，新起隔离后端） | **12 passed / 0 failed / 0 skipped**（113.6s） | 五视口×五身份（1440×900、1280×720、820×1180、390×844、360×800）+ 三宽度事项表单（1440/390/360）+ 授权撤销 + 三宽度 loading 恢复；`tmp_test/fsc-opt/20261217-final/browser/report.json`、39 张截图 |
| 任务套件 `run_e2e.mjs --mode both --suite tasks` | dev 46 passed + preview 46 passed | `logs/e2e_tasks_rerun.log`；46/46 每模式 |
| 核心套件 `run_e2e.mjs --mode both`（106 用例/模式） | dev 105 passed、1 failed；preview **106 passed**；总状态 `passed=false`（`COMBINED_MODE_NOT_PASSED`） | run `test-reports/e2e-core/28e4ec8e-ac0b-459e-bf18-2b4e78bf5526`；preview `buildSha256=5a89dcf93ae5dec8b6b53ba53578a476e1540137dcc2babf1303aebab46ebea2`；dev 失败：`e2e/v09-navigation-history.spec.ts::mobile V09 多层后退再前进仍返回原事项，再返回待办保留筛选与第二页`；隔离单跑该用例 **1 passed（43.3s）**（`e2e-isolated/v09-mobile.log`） |
| QA 四浏览器（Chromium/Firefox/WebKit/mobile-webkit） | **96 passed / 0 failed / 0 skipped**（9.1m） | `tmp_test/qa-browser/report.json`；项目 chromium/firefox/webkit/mobile-webkit |
| 全量 E2E 四开发分片（每模式 631） | **607 passed / 24 failed / 0 skipped** | 分片：shard1 159/3、shard2-rerun 143/13、shard3 153/4、shard4 152/4；证据：`e2e-shards/dev-shard{1,3,4}/stdout.log`、`e2e-shards/dev-shard2-rerun/stdout.log`（`--reporter=line`，附 `artifacts/`；无 `report.json`）；`final-evidence-summary.json` 的 `e2e_dev_shards` |
| 全量 E2E 四预览分片（每模式 631） | **609 passed / 22 failed / 0 skipped** | 分片：shard1 157/5、shard2 144/12、shard3 154/3、shard4 154/2；证据：`e2e-shards/preview-shard{1..4}/report.json`（JSON stats，`source=report.json`） |

全量 E2E 失败与隔离复验明细（**未修改测试或产品来掩盖**）：

- **基线陈旧断言（与最终候选产品逻辑不一致、非本轮引入，共 5 例）**：
  - `e2e/imp02-shell.spec.ts` 4 例（桌面 1366/1440 与移动 390/375）：在 `/` 等待 `main button:not([disabled])`，但当前候选对 accountant/reviewer/firm_owner 的根路径新默认视角为 `/workspace/workbench`（RoleWorkbench，无 `<main>`）。该 spec 最后改动 `297a008e`，当前工作树无改动；`npx playwright test e2e/imp02-shell.spec.ts --config=playwright.imp02.config.ts --reporter=line` 复验 4 failed（28.7s）。`IMP02_BASE_URL=/workspace/home` 可绕过但仅作为现象定位。
  - `e2e/ux-r1a.spec.ts`（桌面）：从 `/` 期待 `accountant` 落在 `/workspace/firm`，实际按 `defaultWorkPerspective` 落在 `/workspace/workbench`；显式访问 `/workspace/firm` 可过。该 spec 最后改动 `297a008e`，工作树无改动。
- **当前工作树改动与测试未同步（1 例）**：`e2e/cashier-payment-desk.spec.ts:18` 隔离仍失败：给 `local-reviewer` 授予出纳被 API 409 拒绝，消息为“出纳不得由具备复核权限的账号担任（复核与出纳职责必须分离）。”该判断来自当前工作树未提交的 `nexus_backend/app/accounting/duty_roles.py` 新增校验（`treasury/roles.py:172` 同文案），spec 未同步；HEAD `e162cdf6` 的该文件无此判断。其余 4 组确定性失败涉及的 spec 经 `git status --porcelain` 核对均无工作树改动。
- **当前候选既有实现与测试定位不一致（2 例，HEAD 起既有）**：`e2e/imp08-analysis.spec.ts` 与 `e2e/imp08-analysis-real.spec.ts` 在隔离单跑仍因 strict mode 失败——`getByRole('button', { name: '子公司账套' })` 同时匹配主按钮 `<button aria-label="子公司账套" class="nav-item agent-primary-item">` 与“总账与凭证 子公司账套、凭证与对账”快捷按钮（`src/workspace-navigation.ts` 的 `accounting.label/hint` 与 `AgentNavigation.tsx:146` 的 `aria-label={item.label}` 自 HEAD 已存在，测试未更新）。
- **候选真实 UI 稳定失败（1 例）**：`e2e/v03-first-screen-density.spec.ts:191`（1366×768 企业财务首屏）隔离仍失败：主内容盒 `box.y + box.height = 805.75 > 768`，超出 37.75px，要求 `<=768`。未做基线二分，不断言引入任务；该问题与“768 宽平板约 10px 横向溢出”是不同观测，均保留。
- **高负载时序/测试隔离类（分片失败，单进程隔离通过）**：dev 中的 `b4-documents-workbench`（隔离 2 passed）、`b8-b9-exception-pool`（1 passed）、`stage10-ledgers`（1 passed）、`tasks0712` 1365/390（`tasks0712r` 2 passed）、`tax04-sources`（4 passed）、`v06-business-journey`（1 passed）、`v09-navigation-history::mobile`（核心 dev 失败、1 passed 43.3s）、`n04-tax-workpapers`、`opt15-five-role-pilot`（1 passed）、`p1-documents-workbench`（5 passed）；preview 中的 `accounting`、`assistant-delivery-pages`、`stage20-home-loading`、`tasks0712`×2、`v06-business-journey`、`opt15-five-role-pilot`×2、`p1-documents-workbench`×2、`q04-client-signing`×2。以上均在 `e2e-isolated/*.log` 隔离复验通过；隔离运行仅 `remaining` 的 2 例 `imp08-*` 与 `cashier` 1 例失败（对应上面的确定性组）。`taxkoa` 首次含 1 例 1280 超时、1 例 390 通过；`tasks0712` 首次因 `-g "0712 1366"` 未匹配（exit 1，被 `tasks0712r` 取代）；`taxkoa2` webServer 30s 启动超时（基础设施问题，不计测试结果）。
- **分片 2 原始 dev 运行**并发下无 JSON 输出，另有 `imp08`、`n04`、`opt15`、`p1-documents` 等失败；已用全新数据库与隔离端口单独重跑并保留 `report` 统计（`e2e-shards/dev-shard2-rerun/`：143 passed / 13 failed / 0 skipped，34.7m），最终统计以上表与 `final-evidence-summary.json` 为准；原跑记录保留不计为通过。
- **总体计数**：dev+preview 合计 1262 个执行用例中 52 个失败（24+22，含同一用例在两种模式或不同分片重复失败）；隔离后确定为上述 9 例确定性失败（5 基线陈旧 + 1 工作树校验未同步 + 2 既有定位不一致 + 1 真实 UI 密度），其余分片失败在隔离单进程/独立 DB 下通过。核心套件 dev 另 1 例 v09 移动失败、隔离通过；preview 核心 106 全过。不得将本结果表述为全量 E2E 全绿。

### 2.4 恢复场景与告警

- OPT14 最终证据：G2 恢复、G2 容量、QA 混合、五法人混合、告警本地接收器/既有告警/操作 API、恢复清单/先验失败模式均有记录；证据目录 `tmp_test/fsc-opt/20261217-final/`、`tmp_test/fsc-opt/20261217-opt14-env/`。
- 告警本地接收器与操作 API：50 passed（3.17s）；恢复清单与先验失败模式：87 passed（含 `test_opt14_recovery_inventory.py` 5 项）；真实对象存储/异地恢复/外部通知通道 **BLOCKED/NOT_RUN**。

## 3. 逐包实施与验收记录表（交付物 1）

| 包 | 复用/新增实施成果 | 验证与结果 | 证据 | 遗留/边界 |
|---|---|---|---|---|
| OPT01 候选、CI 与恢复基线 | 盘点并复用既有未提交修改；修 Python 3.11 导入/DutyRoleService.list 遮蔽、MD5 仅格式标识、Prettier/Ruff/Bandit、发布门禁；建 PG16/17 空库与旧版升级路径；持久台账 | 定向 10 passed（3.14）+ 8 passed（3.11）；最终静态全过；PG16/17 全量门禁通过 | `tmp_test/fsc-opt/20261216-opt01-baseline/`、`20261217-final/logs/`、本台账 | 真实外部服务/远端 CI 不在范围 |
| OPT02 资金来源与显式授权 | 新增 `361–362/267–268` 中 `362/268` 资金来源/授权迁移；`FundingService`、付款权限/职责分离、来源与制单审批校验、支付回写；t25 补付款岗位冲突门查基础 review | 定向 44 passed；`test_opt02_funding_sources.py` 等通过；PG16/17 AK05/C01 等覆盖 | `20261216-opt02/*`；台账 OPT02 段；t25 证据 `20261217-opt15-iss02-fix/` | 真实银行通道未接；历史已付无来源只能按证据回退 |
| OPT03 对账与复盘 | 新增 `361/267` 来源冻结迁移；`TplusReconService` 冻结源、差异追溯；D5 双轨只读对账签认/切换门 | D5 13 passed；PG 门禁通过 | `test_d5_tplus_recon.py`；台账 OPT03/D5 段 | 未接真实 T+ 数据；不自动调账/重推 |
| OPT04 演练隔离 | 新增 `364/270` 账套演练隔离迁移；演练/隔离校验 | `test_opt04_rehearsal_isolation.py` 4 passed；PG 门禁通过 | 台账 OPT04 段；`tmp_test/fsc-opt/` OPT04 证据 | 真实生产演练 NOT_RUN |
| OPT05 工时/直通率与试点判定 | v2 指标、工时事件、证据来源与授权校验；F4 正式门禁拒绝合成/空模板；11 指标卡与 B8/B9 隔离修复（t18） | `test_f4_taxi_pilot_kit.py` 21 passed；B8/B9 11 passed + 联跑 3 passed；指标卡 E2E 通过 | `20261216-opt05-metrics/`、`20261216-opt05-e2e/`；台账 OPT05 段 | F4 正式门禁对空/虚构数据 exit 2 阻塞；真实试点数据未取得，不扩面 |
| OPT06 五法人合并/内部交易 | `363/269` 工作底稿冻结迁移；合并范围/内部交易抵销/跨期调整校验；t24 五法人场景测试 | `test_h4_group_consolidation.py` 13 passed（含新增 8）；t24 3 项通过；PG 门禁通过 | 台账 OPT06 段、`20261217-opt06-08-gaps/` | 仅合成场景；完整合并报表/真实客户未验证 |
| OPT07 核销 | `366/272` 核销迁移（含押金/减免/银行流水规则）；只读合同/流水/回单匹配与人工复核；前端待办入口 | 后端 11 passed；`opt07-writeoff-todo.spec.ts` 2 passed；PG 门禁通过 | `20261216-opt07-*`；台账 OPT07 段 | 8 类银行格式为虚构/合同接口，未接真实银行，不支持免复核自动核销 |
| OPT08 税务外部事实 | `365/271` 外部申报事实迁移；只读事实投影与本地通道；t24 助手/集团进度只读消费、零税额/免缴/跨期/冲正场景 | `test_opt08_tax_external_facts.py` 6 passed（相邻 33 passed）；t24 3+5 项通过；PG 门禁通过 | 台账 OPT08 段、`20261217-opt06-08-gaps/` | 真实税局/外部回执未接；本地确认不显示为外部申报成功 |
| OPT09 账务 UX 导航 | 14 个导航分组与统一布局、搜索/快捷键/焦点/响应式；前端预算拆分（OPT19） | 10 E2E passed；vitest/typecheck/lint/build 全过；最终 vitest 1760 | `20261216-opt09-ui/`、`20261217-opt19-homecss/` | 768 宽度观测到约 10px 横向溢出（采用 820×1180 平板档并透明记录）；真机未测 |
| OPT10 待办队列 | 待办队列/分派/处理/返回原事项、快捷键与筛选保留 | 4 E2E passed；v09 移动返回用例隔离通过 | `20261216-opt10-queue/`；`e2e-isolated/v09-mobile.log` | 未做完整点击次数现场计时；真实用户未测 |
| OPT11 Agent 调查与接手 | 业务调查/证据/版本/权限/确认/回执；非银行四类入口（t23）；缓存有界 LRU/TTL（t20） | 129 passed；11 passed；`opt11-investigation-entrypoints.spec.ts` 8 passed（桌面+手机）；其他入口 E2E 通过 | 台账 OPT11 段、t20/t23 段与 `20261217-opt11-entrypoints/` | 真实模型/外部通道未接；本地规则/合成路径通过 |
| OPT12 记忆治理 | `367/273` 记忆治理迁移（R5/R6/R8 表/触发器/RLS）；撤销/过期即时失效、来源/授权与审计 | 相关后端 45 passed；Vitest 包含记忆治理；PG 门禁通过 | 台账 OPT12 段、`20261216-opt12-memory-governance/` | 真实长期运行/跨租户生产数据未验证 |
| OPT13 原始证据评测 | 原始证据任务、离线评测与门禁；35 样本离线回放 | 18 passed；离线门禁 passed | 台账 OPT13 段、`20261216-opt13-evidence-eval/` | 非真实模型准确率声明；仅离线合成/脱敏样本 |
| OPT14 容量、恢复、外部替代只读预检 | G2 恢复/500 家容量、QA 混合 200 家、五法人热点混合、告警本地接收器；恢复清单修复；P01 同候选验证 | 全部 passed（详见 2.2/2.4）；500 家 0 错、恢复 16 检查 true、60s 混合通过 | `20261217-final/pg16/final-*`、`pg17/final-*`、`20261217-opt14-env/` | 真实对象存储/异地恢复/外部通知/真实多节点 BLOCKED；60s 非长稳、p95 非生产 SLA |
| OPT15 出租车双期试点 | 五法人×五岗位×双期合成演练、缺岗/替补/撤权、切换与回退清单、授权与 F4 门槛；ISS-02 修复 | 本地 1 passed/2 skipped；PG16/17 2 passed；浏览器 2 passed；合成工件 7 CSV + 清单 | `docs/OPT15_TAXI_DUAL_PERIOD_PILOT_20261217.md`、`20261217-opt15/` | 真实试点未验证；F4 空模板门禁阻塞；真实切换回退仅清单核对 |
| OPT16 五法人复制与扩面决策 | 五法人双期复制验证、五 vs 六岗位对照、模板复制幂等续跑、集团范围、正式原件入口拒收 | 本地 4 passed/2 deselected；PG16 1 passed/5 deselected；PG17 1 passed/5 deselected | `docs/OPT16_FIVE_ENTITY_REPLICATION_20261217.md`、`20261217-opt16/` | 五岗位不足（需第六治理账号 F）；无浏览器 E2E；真实授权/原件/模板/外部通道 NOT_RUN；不给降配/定编/扩面结论 |

补充修复：OPT18（B8/B9 异常池指标卡与跨用例隔离 E2E 修复，`e2e/b8-b9-exception-pool.spec.ts` 更新，`b8-b9` 11 passed）、OPT19（首页 CSS 预算拆分，homeCss 145577→139902，预算门禁通过）、OPT20（OPT11 缓存有界化）均并入最终候选并在上表对应包/第 2 节验证。新增 SQL 编号：PostgreSQL `361–367` / SQLite `267–273`，一一对应 OPT03/OPT02/OPT06/OPT04/OPT08/OPT07/OPT12；无删除/清空历史 SQL 或 checksum 改动。

## 4. 五人岗位职责与权限矩阵（交付物 2）

以下矩阵基于 OPT15 实测与 `tmp_test/fsc-opt/20261217-opt15/matrix-5x5.csv`（25 行，字段含公司、人员、角色、事务所角色、账套角色、职责角色、能力、冲突、来源）。人员 A–E 为五岗位，F 为补足独立治理要求的第二管理员（无账套访问）。

| 人员/岗位 | 账套/角色与能力（合成演练实测） | 关键职责与限制 |
|---|---|---|
| A 事务所复核（负责人/独立复核备选） | 只读账套 + 模板 `independent_reviewer`；可执行独立复核/签认；不能作为付款制单/审批冲突兼任 | 独立复核需与经办/审批职责隔离；A 可承担模板评审 |
| B 经办（编辑） | 账套 `editor` 类能力；可制单/录入/上传 | 不可自审批/自确认；轮转制单 |
| C 经办（编辑） | 同 B，轮转承担录入/单据 | 与 B 分担而非自动覆盖双人控制 |
| D 财务/资金（含出纳授权测试） | 账套编辑/资金岗位授权对象；在显式授权下承担资金制单或出纳 | 制单≠审批；出纳与复核互斥（t25 补查基础 review，冲突返回 409）；E 作为所有者持复核时不可被授出纳 |
| E 所有者/复核 | 账套所有者 + 自主管理；含复核/审批/模板/申请/切换能力 | owner/admin 自动管理 edit=true，不能兼授 `independent_reviewer`（409）；E 请假后五人无法合规补位 |
| F 第二治理管理员（补充） | 无账套访问；独立管理员 | 负责模板评审与落地确认（6 次评审+10 次确认），证明双人控制需要第六账号；其治理工时单列 |

核心结论：**五岗位人员在“双人控制 + 独立复核”下不足**；`five_staff_sufficient=false`、`staff_required_accounts=6`。基础 `reviewer` 隐含 edit（ISS-01）与 owner/admin 自动 edit 不能兼独立复核是必须披露的产品/治理约束，不能通过改夹具或放宽断言掩盖。详细矩阵与能力证据见 OPT15 报告第 4–7 节与 `matrix-5x5.csv`。

## 5. 缺岗替补实测（交付物 3）

- **E 请假/撤权**：撤销 E 的授权后，五人对剩余工作无法合规补位（自确认/自审批被 409 拒绝；D 资金制单与 E 审批的授权撤销实测）；未预设“五人足够”。
- **临时独立复核替补**：引入独立复核替补后补位成功，恢复/撤销替补后权限立即按授权状态生效；临时复核不改变职责分离。
- **资金岗位**：D 资金制单与 E 审批授权撤销路径通过；付款岗位授予前检查目标有效 `review`/出纳互斥（t25），复核员被授出纳返回 409 且不写审计；降为 viewer 后可授、撤销后恢复同 id、升回 reviewer 再冲突。
- **第六治理账号 F**：模板评审与落地确认需独立管理员，F 完成评审/确认；F 无账套访问，不参与业务经办。
- 边界：以上为本地合成身份/授权演练，**不代表真实客户人事安排或真实授权系统**；真实组织可用性、请假替代成本、真实授权审批未验证。

## 6. 双期逐分对账（交付物 4）

- **实现**：D5（`docs/D5_DUAL_TRACK_RECON_20261216.md`，`TplusReconService`）提供只读日/月度双轨对账；标准表头 `科目编码,科目名称,期初余额,借方发生额,贷方发生额,期末余额`，各类金额解析到整数“分”逐分比较；差异分类包含 missing/extra/opening/debit/credit/closing/name，附凭证追溯与 CSV 导出；独立 review 需签认 `signature_sha256`，停用 T+ 门禁接入 D1，未通过返回 409；不自动调账或重推。
- **双期验证**：OPT15/OPT16 在 5 法人 × 2 账套 × 连续跨年双期（2026-12、2027-01）共 10 账套，每账套两期试算平衡逐分断言通过，10 份月结包/10 张唯一凭证/≥20 原件链路通过；D5 专测 13 passed（含差异分类、签认、停用门、隔离/权限）；详见 OPT15 `dual-period-checks.csv` 与 OPT16 双期结果。
- **边界**：D5 未接入真实 T+ 报表；OPT15/16 的双期为合成数据；未做真实客户跨期逐分对账，不宣称真实 T+ 切换/对账完成。

## 7. 效率指标字典与数据来源（交付物 5 的指标部分）

| 指标/字段 | 定义/口径 | 数据来源与硬约束 |
|---|---|---|
| STP（一次直通率） | 自动处理 + 一次通过 + 正式完成 + 无异常/人工改动/驳回 的样本占比；人工全程零驳回不得计为自动直通 | 样本明细 `f4_pilot_samples.csv`；逐单拆分自动处理/一次通过/正式完成/异常/人工改动/驳回，必须 `authorized_real` 来源与 `source_ref`/`authorization_ref` |
| 异常率 | 异常样本/有效样本；逐法人和账套 | B8/B9 自动化指标 + 样本核验；分母须为正整数，分子与比值须一致 |
| 人工分钟/单证 | 按工时事件流扣等待/空闲/并行重叠后的有效工时，含强制复核；隔夜等待不计 | `f4_pilot_worktime_events.csv` 工时事件流；流程历时与有效工时分列 |
| 人工处理时间下降率 | `(baseline − pilot) / baseline` | 同口径同期间；基线不得与试点同月；试点月须连续且不超过 2 个月 |
| 月结关账工作日 | 实际月结关账耗时（工作日） | 真实月结/成本核算记录；当前无真实数据则不得填 `authorized_real` |
| 单位成本 | 期间成本 / 有效单量 | 真实成本核算 + 业务量；来源不足时拒绝 |
| 人工修正/驳回率 | 人工修正或驳回单量 / 有效单量 | 样本明细逐单证据 |
| 越权写入次数 | 审计中越权写入事件计数（目标 0） | 审计/权限拒绝证据；不接受口头值 |
| 月结后对账差异（分） | 月结后账账/双轨对账差异金额（分） | D5 双轨对账报告；按分逐分比对 |
| 流程历时 vs 有效工时 | 流程自然历时单列，有效工时按事件流扣除等待/空闲/并行重叠 | 两者不得相加或混填；等待/加班/返工桶须标注实测或 NOT_SIMULATED/NOT_OBSERVED |

来源校验规则：任何 `provenance` 为 synthetic/demo/sample/test/合成/演示/示例/测试/虚构 的指标都被拒绝；必须有独立授权/证据链、样本唯一标识、分母非空正整数、比值与 value 一致、不得混法人/账套/流程版本或超授权范围；仅单月观测即使达标也只能输出 `single_month_observation_only`，必须连续双月才进入扩面判定（F4 门禁当前对空模板 exit 2 阻塞）。OPT15/16 的实际工时字段（接口耗时 0.645 分钟、模型折算 870 分钟、基线 216,000 分钟等）均标注为合成/非人工工时，不能当作真实效率结论。

## 8. 五人 vs 六人对照、扩面判定与试点结论

- **对照**（OPT16，`scenario-comparison.csv`，合成参数）：基线 = 15 人月 × 2 月 × 20 工作日 × 360 有效分钟 = 216,000 分钟；五账号情景不可执行；六账号（A–F）名义容量 86,400 分钟、模型折算 870 分钟（A 60、B 54、C 63、D 63、E 460、F 170），算术降幅 99.60%，但 `comparable=false` —— 基线无同量测时、试点无真实客户同量工时、未观测峰值/请假/复核等待/返工/加班/转移工时（六桶标注 `NOT_SIMULATED`/`NOT_OBSERVED`），客户组合与质量不可比。
- **扩大复制范围判定**：**不扩面**。依据：五岗位不足，需第六治理账号；真实授权、真实原件、对象存储/异地恢复、真实外部通道、真实双期签收与真实试点未验证；F4 正式门禁对空模板 exit 2；合成演练只支持“本地可运行、流程可走通、存在明确治理缺口”的结论，不支持降配、定编或扩大试点范围。
- **本地合成演练结论**：五法人×五岗位×连续跨年双期的流程、双人控制缺口、替补机制、职责冲突与数据隔离均可复现；真实试点未验证。

## 9. 发布门禁、SQL、风险与回退

- **申请发布条件**：不满足。`scripts/release_gate.py verify` 要求技术证据（同候选）、迁移回执 `status=verified` 且 `candidate_migration_sha256` 匹配、构建回执、恢复回执与人工批准；实际：`deploy/release/migration-review.json` 为 `pending_postgres_apply`、旧 612 文件候选 `39ebd12af88d9d77303b7ab6f68d8773ca4a8de9e7482498769ea23d29e15dd4`，与当前 626 文件 `664fa055…` 不一致（历史证据边界，未伪造/未手改）；构建/恢复**发布**回执与 release plan 未生成；远端 CI 未执行；`approval_verified=false`。技术预检只覆盖 N02/N03（`scope=n02_n03_only`）。
- **新增 SQL**：PG `361_opt03_recon_source_freeze.sql`、`362_opt02_funding_sources.sql`、`363_opt06_workpaper_freeze.sql`、`364_opt04_book_rehearsal_isolation.sql`、`365_opt08_tax_external_facts.sql`、`366_opt07_writeoff.sql`、`367_opt12_memory_governance.sql`；SQLite `267–273` 对应同名迁移。全部为 additive，不改历史 SQL/checksum；在 PG16.15/17.11 全量迁移与 SQLite 回归/幂等静态检查中通过。
- **主要风险/残余缺陷**：
  1. 全量 E2E 存在 9 例确定性失败（`imp02-shell` 4 例、`ux-r1a` 1 例基线陈旧；`cashier-payment-desk` 1 例与当前工作树 `duty_roles.py` 校验未同步；`imp08-analysis`/`imp08-analysis-real` 2 例 strict mode 既有定位冲突；`v03-first-screen-density` 1 例 1366×768 首屏盒高 805.75>768），以及并发负载下出现的时序/隔离失败（隔离单跑通过）；不得把“核心/任务/QA/视口验收通过”写成“全量 E2E 通过”，需后续任务修复测试/UI 并重跑（不在冻结阶段改候选）。
  2. 五岗位双人控制不足（需 F 或新增独立复核人）；基础 reviewer 隐含 edit、owner/admin 自动 edit 不能兼独立复核；模板复制非原子需幂等续跑；OPT11 缓存已改有界 LRU/TTL，但真实高并发长期内存行为未长稳。
  3. 平板 768 宽度存在约 10px 横向溢出（观测值），当前以 820×1180 作为平板验收档并在本报告透明披露；手机为视口模拟非真机。
  4. 真实外部依赖全部未验证：银行/T+/税局/对象存储/异地恢复/GoTrue 外部身份/通知/模型/真实客户数据；`git status` 未提交；`migration-review.json` 与远端 CI/人工批准缺失。
- **回退计划**：迁移回退策略 `forward_repair`（新增表均可前向修复，不删除历史数据）；本地验收服务在冻结后只停自有进程并保留证据；发布前须由人工在真实隔离环境重放迁移、重新生成同候选迁移/构建/恢复回执与 CI 结果，禁止手改回执或复用旧候选证据。

## 10. 未验证项/待补输入与证据索引

- **外部未验/BLOCKED**：真实客户授权与真实双期签收；真实银行/T+ 对账报表；真实税局外部申报/回执；对象存储与异地灾备恢复；真实身份供应商、外部通知通道、真实模型/Agent；真实多节点与生产 SLA/长稳；真实生产切换与回退实机演练；真机移动布局/软键盘；远端 GitHub CI 与人工发布批准。所需输入：真实授权书、真实脱敏/授权数据、真实外部凭据/隔离环境、人工审批与发布计划。
- **证据目录**：`tmp_test/fsc-opt/20261217-final/`（统一门禁/静态/前端/浏览器/分片/`final-evidence-summary.json`）、`tmp_test/fsc-opt/20261217-opt14-env/`、`20261217-opt15/`、`20261217-opt16/`、`20261217-opt06-08-gaps/`、`20261217-opt11-entrypoints/`、`20261217-opt15-iss02-fix/`、各包 20261216 目录；历史失败/重试日志保留，不计为通过。
- **环境遗留**：t17 临时修改的 `node_modules/esbuild/lib/main.js` 最终已还原（备份/还原后 sha256 `61ec0ba144ff93f4bf0e96ad6fab6f430ede0aa13e27ace8063ed63ba416b3cd`，补丁标记已清除）；`.codex/e2e` 历史临时库已移至 `tmp_test/fsc-opt/20261217-final/quarantine-codex-e2e`（保留，不删除）；已停止本任务 P01 WSL bridge（PID 42036，run `3f48786f8fc54725bcb0157ef31975e5`），18xxx/19xxx 端口无本任务监听残留；共享 `wslrelay.exe`（25496–25732 转发）与既有 8000 端口服务属共享/他人进程，保留未动；未清理他人进程或证据。

## 11. 最终交付物清单与可复现验证

1. **本最终验收报告**：`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217.md`（含逐包表、五人矩阵、缺岗替补、双期逐分、效率指标字典、五 vs 六与扩面判定）。
2. **逐包实施与验收记录表**：本报告第 3 节 + 台账 `docs/FSC_OPT_EXECUTION_STATUS_20261216.md`。
3. **最终统一验收证据摘要**：`tmp_test/fsc-opt/20261217-final/final-evidence-summary.json`（由 `collect_final.py` 汇总候选、静态、PG16/17、P01、G2、QA、混合负载、浏览器/QA/E2E 结果及失败明细）。
4. **`docs/CURRENT_ACCEPTANCE.md`**：只追加最终验收摘要行与边界，不改写历史行。
5. **台账**：`docs/FSC_OPT_EXECUTION_STATUS_20261216.md` 追加 OPT17（t17）最终验收段（命令、结果、失败/重跑、残余风险）。

主要复现命令与入口：

- 候选/静态：`python scripts/release_candidate.py`（使用 `candidate_fingerprint()`）、`git diff --check`、`ruff check`、`ruff format --check`、`python scripts/check_migration_idempotency.py`、`python scripts/check_release_candidate.py --pg16 <final-pg16-n02n03> --pg17 <final-pg17-n02n03> --mode technical`。
- 前端：`npm run format:check`、`npm run lint`、`npm run typecheck`、`npm run test`、`npm run build`、`npm run test:frontend-budget`、`npm run test:vercel-build`、`npm run test:e2e:gate`。
- 统一门禁：`python tmp_test/fsc-opt/20261217-final/run_pg_gates.py`（PG16/17：AK05/C01/N02N03/review-logical/review-policy/isolated CI）；`python scripts/run_p01_with_pg.py ...`（P01 本地恢复）；`python scripts/g2_capacity_gate.py --config .../g2cap/manifest.json --major 16|17 --out ... --companies 500 --levels 10,50 --rounds 1`；`python scripts/g2_restore_drill.py ...`；`python tools/capacity/qa_mixed.py ... --companies 200 --rounds 1`；`python tools/capacity/five_entity_mixed.py ... --seconds 60 --clients 8`。
- E2E：`node scripts/run_e2e.mjs --mode both --suite tasks`；`node scripts/run_e2e.mjs --mode both`；`npm run test:e2e -- --shard=N/4`（开发）；`E2E_FRONTEND_MODE=preview npm run test:e2e -- --shard=N/4`（预览）；`E2E_FRONTEND_MODE=preview npx playwright test --config=playwright.qa.config.ts`（四浏览器）；`browser/acceptance.spec.ts`（视口/表单/授权/loading）。
- 汇总：`python tmp_test/fsc-opt/20261217-final/collect_final.py`（生成/更新最终证据摘要）。

> 本报告所有通过结论均绑定上述本地隔离环境与合成数据；不等于可发布、可上线或真实业务验收。
