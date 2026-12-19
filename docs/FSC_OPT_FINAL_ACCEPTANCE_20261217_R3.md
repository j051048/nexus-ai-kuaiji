<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# FSC OPT01–OPT16 全量 E2E 串行复核报告（R3，t30）

- 验收执行：release-engineer（任务 t30，attempt `6274b415-b102-4b9d-9bdc-62b86a1ce50f`；团队 `fsc-opt01-16`）
- 验收时间：2026-12-17（Asia/Shanghai）
- 任务书：`docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md`
- 同候选既有报告：`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217_R2.md`（t29；**不覆盖、不改写其结论**）
- 首轮冻结报告：`docs/FSC_OPT_FINAL_ACCEPTANCE_20261217.md`（t17）
- 执行台账：`docs/FSC_OPT_EXECUTION_STATUS_20261216.md`
- 证据目录：`tmp_test/fsc-opt/20261217-final-r3/`
- 触发原因：R2 的全量 E2E 四分片在并发执行下非全绿（dev 619/631、preview 615/631），隔离复跑全部通过。本轮在同一冻结候选上**不修改任何源码、测试或配置**，改为严格串行执行四分片（先 dev 1→4，再 preview 1→4），复跑完整 631×2 用例以判断串行是否可全绿。

## 1. 结论摘要与边界

候选冻结（`tmp_test/fsc-opt/20261217-final-r3/logs/candidate_fingerprint_start.json` 与 `final-evidence-summary.json` 的 `candidate.end_fingerprint`）：

| 项 | 值 |
| --- | --- |
| HEAD | `e162cdf6dff33101187c64c6679cd95bc549dd5d`（未变） |
| source_files / source_sha256 | 3103 / `07e29b4622d179ab983eab4ad9d7c03a7e1ab1ffc26384dad0b7749f13d18e01` |
| migration_files / migration_sha256 | 626 / `664fa05534c9c94fa7aaea42e4db1e046135cd45bb6ef75f3396dfbc37ce215e` |
| 验收前后指纹 | 一致（`fingerprint_matches_start=true`）；`git diff --check` exit 0 |
| 候选修改 | 无；本轮未修改源码/测试/配置/迁移/发布审批；仅新增验收报告、追加验收记录与 `tmp_test` 证据 |

**结论：本轮串行全量 E2E 仍未全绿，不能表述为“全量 E2E 全绿”或“发布门禁通过”。**

- **dev**：631 用例中 **623 passed / 8 failed / 0 skipped / 0 flaky**（4 个分片均独立 DB、独立端口、单进程串行；s1、s2 失败，s3、s4 通过）。
- **preview**：631 用例中 **622 passed / 9 failed / 0 skipped / 0 flaky**（s1、s2、s3 失败，s4 通过）。
- **合计**：1262 用例，1245 passed / 17 failed / 0 skipped / 0 flaky；串行总耗时 **8818 秒（2 小时 26 分 58 秒）**。
- 相比 R2 并发四分片（dev 619/631、preview 615/631），严格串行**减少但仍未消除**失败：dev 失败 12→8，preview 失败 16→9；dev s3/s4、preview s4 实现全绿，但 s1/s2 的 8 例与 preview s3 的 1 例仍复现。
- 隔离复跑：R3 全量失败涉及的 5 个 spec 在 dev 隔离模式全部通过（21 用例）；`stage20-home-loading` 在 dev 隔离通过（9/9），但在 **preview 隔离重跑仍失败 1/9**，是 preview 模式可复现的确定性残余，不是并发时序问题。
- 因此 R2“分片非全绿、不可宣称全绿”的结论不变；R3 进一步证明剩余失败不能仅归因于四分片并发，至少包含分片内共享数据/顺序依赖（b4、b8-b9、opt15、p1、q04）与 preview 专用夹具缺失（stage20）。

## 2. 执行环境与串行方式

| 项 | 值 |
| --- | --- |
| 系统 / Shell | Windows（Git Bash / MSYS） |
| Node | `v26.5.0` |
| 临时目录 | 显式 ASCII：`TMP=TEMP=TMPDIR=C:\Users\Fei\AppData\Local\Temp` |
| 串行 runner | `tmp_test/fsc-opt/20261217-final-r3/run_serial_all.sh` |
| 隔离方式 | 每个 shard 为独立 Playwright 进程：独立生成 SQLite DB（`.codex/e2e/accounting-${mode}-${uuid}.db`）、独立端口、独立 `--output` 与 `report.json` |
| 严格串行 | `dev-shard1` → `dev-shard2` → `dev-shard3` → `dev-shard4` → `preview-shard1` → `preview-shard2` → `preview-shard3` → `preview-shard4`；任一时刻只运行 1 个 shard 进程 |
| 命令模板 | `E2E_FRONTEND_MODE=<dev|preview> E2E_WEB_PORT=<port> E2E_API_PORT=<port> PLAYWRIGHT_JSON_OUTPUT_NAME=tmp_test/fsc-opt/20261217-final-r3/e2e-shards/<shard>/report.json node node_modules/playwright/cli.js test --shard=<n>/4 --output tmp_test/fsc-opt/20261217-final-r3/e2e-shards/<shard>/artifacts --reporter=json` |
| 开始 / 结束 | 2026-12-17T11:02:17+08:00 / 2026-12-17T13:29:15+08:00 |

### 2.1 esbuild 临时环境规避（不进候选）

本机原始 esbuild 在 `npm run build` 时因宿主 Temp ACL 拒绝清理临时文件而失败（探针日志 `tmp_test/fsc-opt/20261217-final-r3/logs/build_probe.log`，`[vite:esbuild-transpile] remove C:\Users\Fei\AppData\Local\Temp\esbuild-...: Access is denied.`）。沿用历史台账已记录的临时规避方式：仅在 preview 阶段把 `node_modules/esbuild/lib/main.js` 的大输入阈值 `input.length > 1024 * 1024` 临时改为 `input.length > 1024 * 1024 && false`，让 esbuild 走管道而非大临时文件；dev 阶段使用原文件。

- 补丁前/后 sha256：`61ec0ba144ff93f4bf0e96ad6fab6f430ede0aa13e27ace8063ed63ba416b3cd`（基线）→ `9c4bad1f48bc577bcbe16fc23abf186817079452a230718b8780fc6670f31240`（补丁）；预先探针 `npm run build` exit 0（`logs/build_probe_patched.log`）。
- 运行结束由 EXIT trap 自动还原；记录于 `logs/esbuild_restore.log` 与 `final-evidence-summary.json` 的 `esbuild.restored_to_original=true`，当前 sha256 与基线一致（`61ec0ba1…`）。`node_modules` 不属于候选指纹，未修改任何候选文件。

## 3. 四分片执行结果

每个分片均保存 `command.txt`、`timing.txt`、`exit.txt`、`stdout.log`、`report.json` 及失败 artifacts，位于 `tmp_test/fsc-opt/20261217-final-r3/e2e-shards/<shard>/`。

### 3.1 dev（四分片严格串行）

| 分片 | 端口（web/api） | 起止（本地） | 耗时 | expected | unexpected | skipped | flaky | exit | 结果 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| dev-shard1 | 18180 / 18100 | 11:02:17–11:22:14 | 1197s（19m57s） | 160 | 2 | 0 | 0 | 1 | 2 failed |
| dev-shard2 | 18380 / 18300 | 11:22:14–11:45:23 | 1389s（23m09s） | 150 | 6 | 0 | 0 | 1 | 6 failed |
| dev-shard3 | 18480 / 18400 | 11:45:23–12:01:32 | 969s（16m09s） | 157 | 0 | 0 | 0 | 0 | **157/157 passed** |
| dev-shard4 | 18580 / 18500 | 12:01:32–12:15:12 | 820s（13m40s） | 156 | 0 | 0 | 0 | 0 | **156/156 passed** |
| **dev 合计** | — | — | **4375s（72m55s）** | **623** | **8** | **0** | **0** | — | **623/631 passed，8 failed** |

### 3.2 preview（四分片严格串行）

| 分片 | 端口（web/api） | 起止（本地） | 耗时 | expected | unexpected | skipped | flaky | exit | 结果 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| preview-shard1 | 19180 / 19100 | 12:15:12–12:34:55 | 1183s（19m43s） | 160 | 2 | 0 | 0 | 1 | 2 failed |
| preview-shard2 | 19280 / 19200 | 12:34:55–12:57:43 | 1368s（22m48s） | 150 | 6 | 0 | 0 | 1 | 6 failed |
| preview-shard3 | 19380 / 19300 | 12:57:43–13:16:07 | 1104s（18m24s） | 156 | 1 | 0 | 0 | 1 | 1 failed |
| preview-shard4 | 19480 / 19400 | 13:16:07–13:29:15 | 788s（13m08s） | 156 | 0 | 0 | 0 | 0 | **156/156 passed** |
| **preview 合计** | — | — | **4443s（74m03s）** | **622** | **9** | **0** | **0** | — | **622/631 passed，9 failed** |

> 说明：expected + unexpected = 各片用例数（160/150/157/156），四片合计 631；无跳过、无 flaky、无重试（配置 `retries: 0`、`failOnFlakyTests: true`）。

## 4. 失败清单（共 17 次失败，涉及 6 个 spec / 9 个用例）

以下 1–5 组在 dev 与 preview 全量分片中**以相同形态复现**；第 6 组仅 preview 复现。

| # | spec / 用例 | 全量失败位置 | 失败现象（Playwright report.json 错误摘要） | 隔离结果 |
| --- | --- | --- | --- | --- |
| 1 | `e2e/b4-documents-workbench.spec.ts` · B4 单据工作台：我的待办筛选、权限隔离与批量复核/退回部分失败回显 | dev-shard1、preview-shard1 各 1 | `.dw-table tr` 过滤文本 `B4 批量批准 A <时间戳>` 5s 内不可见（element not found） | **dev 隔离 2/2 passed**（59s） |
| 2 | `e2e/b8-b9-exception-pool.spec.ts` · B8/B9 异常池：汇聚、分派、认领、处理、解决、重开与自动化指标口径展示 | dev-shard1、preview-shard1 各 1 | 指标断言 `mine` 期望 0、实际 1（对象对比失败） | **dev 隔离 1/1 passed**（45s） |
| 3 | `e2e/opt15-five-role-pilot.spec.ts` · OPT15 职责岗位真实页面授权撤销与矩阵 1440 / 390 | dev-shard2、preview-shard2 各 2 | 岗位职责与权限矩阵中“职责岗位成员”下拉的“吴倩”选项计数期望 1、实际 0（两个视口均同） | **dev 隔离 2/2 passed**（43s） |
| 4 | `e2e/p1-documents-workbench.spec.ts` · P1 单据工作台：草稿编辑、提交、独立复核批准与驳回后作废；P1 单据凭证岗位：授予与撤销记录保留 | dev-shard2、preview-shard2 各 2 | 前者 `tr` 过滤文本 `E2E 收入确认 <时间戳>（修订）` 5s 不可见；后者 90s 测试超时 | **dev 隔离 5/5 passed**（53s） |
| 5 | `e2e/q04-client-signing.spec.ts` · 客户在桌面上查看资料包内容、留下查看痕迹并签收 / 手机同用例 | dev-shard2、preview-shard2 各 2 | `expect(before).toBeTruthy()` 得到 `undefined`（用例第 61–63 行附近） | **dev 隔离 2/2 passed**（44s） |
| 6 | `e2e/stage20-home-loading.spec.ts` · 退出后晚回的bootstrap不能恢复旧身份，重新选择员工只保留新scope | **preview-shard3** 1 | 90s 超时：`waiting for getByRole('button', { name: '退出', exact: true })`；位于 `e2e/stage20-home-loading.spec.ts:257`（`page.goto('/e2e/fixtures/auth-scope-harness.html')` 之后） | **dev 隔离 9/9 passed**；**preview 隔离 8 passed / 1 failed（exit 1，190s）——确定性复现** |

### 4.1 stage20 preview 确定性失败定位（只读核查，未改代码）

- 全量 preview-shard3 与 preview 隔离重跑均在同一用例、同一行（`e2e/stage20-home-loading.spec.ts:257`）等待“退出”按钮到 90s 超时。
- 源文件 `e2e/fixtures/auth-scope-harness.html` 存在（248 bytes），但 preview 构建产物 `dist/e2e/fixtures/` 仅含 `n04-package-harness.html`、`p02-close-harness.html`，**缺少 `auth-scope-harness.html`**；dev 服务器可直接提供源 `e2e/fixtures/`，preview 只服务构建产物，因此该页在 preview 下无法加载完整夹具。
- 结论：该例是 **preview 模式专用夹具未进入构建产物的确定性缺陷**（非并发、非时序、非中文 TMP）；修复需改测试/构建配置或产品静态资源（超出 t30“不得修改测试/源码/配置”的约束，未在冻结候选上处理）。

### 4.2 隔离复跑结果（`tmp_test/fsc-opt/20261217-final-r3/e2e-isolated/`）

每例为独立 Playwright 进程（新 DB、独占端口、独立输出），runner 为 `run_isolated_r3.sh`，统计来自各目录 `report.json`：

| 隔离用例 | 模式 | 端口 | exit | passed | failed | skipped | 耗时 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| b4-documents-workbench | dev | 18680/18600 | 0 | 2 | 0 | 0 | 59s |
| b8-b9-exception-pool | dev | 18780/18700 | 0 | 1 | 0 | 0 | 45s |
| opt15-five-role-pilot | dev | 18880/18800 | 0 | 2 | 0 | 0 | 43s |
| p1-documents-workbench | dev | 18980/18900 | 0 | 5 | 0 | 0 | 53s |
| q04-client-signing | dev | 19080/19000 | 0 | 2 | 0 | 0 | 44s |
| stage20-home-loading | dev | 18680/18600 | 0 | 9 | 0 | 0 | 45s |
| stage20-home-loading-preview | preview | 19580/19500 | **1** | 8 | **1** | 0 | 190s |

- dev 隔离合计 21/21 passed；`stage20-home-loading` preview 隔离 8/9 passed、1 failed。

## 5. 与 R2 的关系与归因边界

- **同候选、同用例集**：R3 与 R2 使用同一 `HEAD e162cdf6…`、同一 `source 3103/07e29b…`、同一 `migration 626/664f…`；R3 只补充“四分片严格串行”的执行证据，不重跑其他门禁，不改写 R2 报告或其“非全绿”结论。
- **串行消除了部分并发失败**：R2 并发时 dev s3（tasks0712 ×2）、s4（tax04-sources、v06）及 preview 多片失败；R3 串行后 dev s3/s4、preview s4 均全绿，preview s1/s2/s3 失败数也从 R2 的 4/8/4 降至 2/6/1。这说明部分 R2 失败确实来自高并发/共享端口或资源竞争。
- **但仍非全绿**：b4、b8-b9、opt15、p1、q04 在 dev 与 preview 的完整分片内均失败、隔离运行则通过，指向**分片内用例顺序/共享 SQLite 状态/共享数据副作用**依赖；stage20 在 preview 全量与 preview 隔离均失败，指向**preview 夹具缺失**。上述问题无法在“不修改测试/源码/配置”的冻结候选上修复。
- 因此：
  - 不能将 R3 表述为“全量 E2E 全绿”或“631×2 全部通过”；
  - t30 的目标（严格串行复跑并如实报告）已执行完成，但验收结论是**未全绿、存在确定性残余失败**；
  - 后续若要全绿，需要新候选修改测试隔离/夹具/构建配置（或修复真实产品缺陷），再重新冻结并重跑完整门禁；不得通过跳过、放宽断言或拼接旧结果达成。

## 6. 清理、环境与证据

- **候选指纹复核**：`collect_r3.py` 重新调用 `scripts.release_candidate.candidate_fingerprint()`，与 `logs/candidate_fingerprint_start.json` 完全一致（`fingerprint_matches_start=true`）；`git diff --check` exit 0。工作树状态摘要与开始时的差异仅为 Git 对未跟踪 `nexus_backend/app/writeoff/` 的目录/文件显示方式，不是候选文件改动。
- **esbuild**：已还原，当前 sha256 `61ec0ba144ff93f4bf0e96ad6fab6f430ede0aa13e27ace8063ed63ba416b3cd`，与 `/c/dsh-tmp/esbuild-main.js.orig` 一致；`final-evidence-summary.json` 记录 `esbuild.restored_to_original=true`。
- **旧 DB 隔离**：运行前将旧 `.codex/e2e` 全部 128 项（41 个 `accounting-*.db` 及附件，392,019,968 字节）移动至 `tmp_test/fsc-opt/20261217-final-r3/quarantine-codex-e2e-pre-run/`（含 `move-manifest.json`，未删除）；全部 R3 分片与隔离例子此生成新 DB。
- **自有资源清理**：R3 串行 runner、隔离 runner 及所有 Playwright 浏览器进程均已结束；R3 使用的 18100/18180…19500/19580 端口全部无监听；未停止共享服务或历史/他人进程。未启动新的常驻服务（esbuild 补丁已在结束时还原）。
- **未改边界**：未修改任何产品源码、e2e 测试、测试配置、脚本、依赖或迁移；未修改 `deploy/release/migration-review.json`；未提交、未推送、未部署、未接真实服务。
- **证据文件**：
  - 汇总：`tmp_test/fsc-opt/20261217-final-r3/final-evidence-summary.json`（由 `collect_r3.py` 生成；含候选、分片 stats/失败列表、隔离结果、esbuild、隔离清单）
  - 运行脚本：`tmp_test/fsc-opt/20261217-final-r3/run_serial_all.sh`、`run_isolated_r3.sh`、`collect_r3.py`
  - 日志：`tmp_test/fsc-opt/20261217-final-r3/logs/`（`serial_progress.log`、`isolated_progress.log`、`esbuild_restore.log`、`build_probe*.log`、`shards_failures_extracted.json`、`git_status_*.txt`、`candidate_fingerprint_start.json`）
  - 分片原始结果：`tmp_test/fsc-opt/20261217-final-r3/e2e-shards/{dev,preview}-shard{1..4}/`
  - 隔离原始结果：`tmp_test/fsc-opt/20261217-final-r3/e2e-isolated/<case>/`

## 7. 残余风险与后续建议

1. **不能宣称全量 E2E 通过**；当前候选在严格串行下仍有 8（dev）/9（preview）例失败，且至少 5 个 spec 的失败在两种模式下稳定出现。
2. **preview 夹具缺失（stage20）**是确定性缺陷，会阻断任何“preview 全量分片全绿”的声明；需在新候选将 `auth-scope-harness.html` 正确纳入 preview 可服务资源或调整测试访问路径。
3. **分片内顺序/共享状态依赖（b4、b8-b9、opt15、p1、q04）**需要测试数据隔离或重新设计断言；若其中任何一项对应真实产品回归，则必须在修复前视为待定位缺陷，不能仅凭隔离通过就归为“环境问题”。
4. R2 的其他门禁（PG16/17、P01、恢复、容量、浏览器、QA、静态/前端、发布技术预检）结论不受本轮影响；发布门禁仍因 `migration-review.json` 人工审批/干净提交候选等条件未满足而 blocked；真实外部项仍未验证。
5. 后续 R4 统一全量验收应在新的修复候选冻结后重新执行所有门禁，不可复用 R2/R3 的失败或部分通过结果拼接成全绿。
