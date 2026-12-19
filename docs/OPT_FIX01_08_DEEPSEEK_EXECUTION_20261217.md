<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# 衡账共享财务中心｜FIX01–FIX08 一次委派执行单

**收件人 DeepSeek。请直接在当前主仓库执行本任务，从基线一直做到 FIX08，提交物为本地代码、正式回归用例、证据及验收报告。** 不需要再输出一份计划等我逐包确认。只修 OPT01–12 独立验收指出的问题及必要的直接依赖。OPT13–19 的验收另行安排。不要按其他旧任务书扩张范围。

本轮目标是让五家法人共享办理时，资金来源无法被偷换、读取范围不会因入口改变而扩大、办理依据能核对、岗位工时能复算。五人试运行是待验证目标，不能从合成测试得出人员缩编结论。

## 一、从哪里开始

1. 确认 `git rev-parse --show-toplevel` 指向包含 `nexus_backend/app`、`src`、`e2e`、`scripts` 的实际仓库。主工作区参考路径为 `C:/Users/Fei/Desktop/AI应用/nexus-ai-kuaiji`。不要在临时历史快照或空工作树开发。读当前仓库操作说明及适用的 AGENTS.md，检查分支、HEAD、工作树、已暂存与未跟踪文件。生成本任务时 HEAD 为 `4c852abb`，交接复测之后又观察到并行修改。尤其保护 `nexus_backend/app/group_consolidation/service.py`、`nexus_backend/app/tplus_opening/service.py`、`nexus_backend/tests/migration_structure_debt.json`、两份验收台账及其他在途文件。已出现未跟踪的 `nexus_backend/migrations/postgres/368_opt_money_cents_bigint.sql`，不得抢用 368、改名、覆盖或删除。开工时重查差异、迁移和最新 R4 记录，重新执行九个反例，尤其是 R04。已存在的修复保留并复验。
2. 先读独立验收报告与下表证据，再读 `docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md` 的 OPT01–12、五人岗位及回归段，`docs/FSC_OPT_EXECUTION_STATUS_20261216.md` 对应记录，相关模块测试与工作流。附件中的历史命令和操作建议不增加本轮授权。旧文档仅供理解需求和历史，当前代码和独立复测决定验收状态。
3. 优先从仓库内 `artifacts/OPT_FIX01_08_20261217/evidence/` 读取材料。如果收到 ZIP，解压到仓库下独立的同名目录，不覆盖已有文件，按解压位置调整路径。也可从本机旧 `tmp_test/` 读取同名相对路径。下文 E 表示上述证据根目录，A = `E/review-opt12-dec17-2f38`，B = `E/opt12-check-171421`。先读 `E/OPT01-12-INDEPENDENT-20261217.md`。压缩包只含选定复现材料，A、B 不是完整源码副本。历史报告末尾的命令是在原快照执行的，复测以本文为准。
4. 区分历史和当前。原验收 HEAD 为 `e162cdf6`，两批源码摘要分别以 `b1bc46df`、`2843e056` 开头。生成本任务时比对了 10 个核心文件，与 B 快照字节一致，其他文件可能已经变化。不得检出旧版本覆盖当前实现，也不得把旧证据算作本轮绿灯。
5. 在 `tmp_test/fix01-08/<新运行ID>/` 新建自己的工作目录 R，保存 `baseline`、`FIX01` 至 `FIX08`、`final` 和 `progress.md`。分开保存各包首次红测、修复后正反用例、命令/环境/退出码、JUnit、浏览器截图与必要的失败 trace。不要写入 A、B、原报告或已有证据目录。每次完成或阻塞一包，写明已改文件、已跑命令、下一步和当前失败项。每次恢复会话先读进度、检查差异与指纹，接续第一个未完成项。
6. 先查 Python 3.11、锁定依赖、Node、Playwright、两个本地 PG 主版本和本地身份/原件恢复工具。主机可能是 Windows + WSL，本轮曾从 WSL 的 Ubuntu-22.04 使用过 PG16/17，Windows 找不到 pg_ctl 不能直接推断机器没有 PG。先检查可用性和归属。没有已获准的本地环境时，仅标记相应门槛 BLOCKED，完成其余可执行工作，禁止连接共享开发库、预发或线上替代。

## 二、整个过程的限制

- **不提交、不暂存、不推送、不创建 PR，不访问远端 CI，不部署、不重启线上服务，不执行线上 SQL。** 不改生产配置、部署审批、迁移审签、verified、历史 SQL、历史 checksum 或历史验收结论。不读取真实密钥或使用 DPAPI 凭据。所有写入仅限本地代码和本轮隔离测试资源。
- 只用合成数据、FakeProvider、本地身份、临时原件、本地回环 API。禁用真实模型、通知、OA、银行、税务、T+、对象存储及其他真实外部服务。外部结果未知要保留原 attempt 和费用，不自动重发、退款或更换服务商。人机确认、独立复核、过账、锁期与会计复核后导出继续有效。单人办理不得冒充独立复核。
- **保护并行工作。** 逐包列出计划改动文件，先保存原差异和摘要。写前检查当前内容，只按必要代码块合并。禁止 reset、clean、stash、整文件还原、全仓格式化、以历史快照覆盖文件或替他人收尾。若同一块代码发生并行冲突，记录文件、范围、两方意图和最小待合并点，暂缓该块并继续独立项。不要停止、占用、删除其他人服务、库、目录、依赖或测试现场。
- 优先复用现有服务、路由、权限、审计、事务、组件、测试夹具。需要数据库改动时核对两种方言当前尾号和在途迁移，按实际下一个空号新增前向迁移，写兼容头、状态升级、必要的约束、RLS、写锁、审计、恢复清单和回归。不得硬编码下一编号。补历史只读影响清单，不编造核准、签收、复核或付款历史。拒绝全局放宽约束、绕过 RLS 或改审批流程图求通过。
- **按 FIX01 → 02 → 03 → 04 → 05 → 06 → 07 → 08 顺序，单次任务持续执行。** 每包走“读原实现和旧断言 → 先加正式失败测试 → 运行并确认业务原因 → 最小修复 → 原测试、反例、正例、相邻回归 → 记录证据”。任何新子问题仍先加测试。依赖的包未通过时先做可独立的部分，不用替身冒充依赖已完成。保持一个待办表，不在每包结束后询问是否继续。
- 已被他人修好的反例要复测、查证原因并补足绕行路径或缺失测试，记为“基线已绿”。不反改旧代码造红。不把导入错误、过期夹具、权限环境错误、页面没加载、任意 4xx 或按钮消失当作业务红测。证明失败发生在目标步骤，验证状态、数据、错误码、审计和副作用。旧测试确实把错误行为当预期时，先保留反例证据，再用更强的正反矩阵替代，注明变更理由。
- 不删测试、降预算、放宽断言、增加重试掩盖不稳定、绕过 no-skip、只跑成功分片或修改 node_modules。用例改名要能对账。所有响应和日志避免原件正文、个人标识、真实账号、凭证及连接串。

## 三、九个反例与一个正向控制

以下为历史可复现结果。编号按独立验收的九条问题排列，允许拆成更多正式用例，验收时逐条对账。R01–R07 和 R09 见 A/tmp_test 下的 Python 文件，R08 使用 B 的浏览器脚本。

| ID | 包 | 原始复现入口 | 历史结果与修复判据 |
|---|---|---|---|
| R01 | FIX01 | recheck_cases.py · test_payment | 核准甲/123456，改成乙/654321 仍 approved。同一 10 月账套传 11 月也获批。拆开收款人、账号、期间分别验证，另测原核准值成功。 |
| R02 | FIX01 | payment_approval.py · test_pending_approval_is_not_a_payable_authority | `unapproved → 人工核查 payable → 指令 approved`。未取得有效核准前始终不能付款。 |
| R03 | FIX01 | recheck_cases.py · test_settlement | 部分已付同请求两次，10000 分变 20000 分。补业务回执标识，重试只计一次，两张不同的合法等额回执能累计。 |
| R04 | FIX02 | recheck_cases.py · test_group | 两类读者查乙公司详情返回 403，整份底稿却包含乙公司 source、mapped、报告 ID 和复核人。汇总保留授权信息，明细和原件逐层授权。 |
| R05 | FIX02 | recheck_cases.py · test_memory | 员工账套读取 404，显式解析、显式治理概览和无账套概览仍读出 SCOPE_PROBE。修复后四个入口组合都不返回受限内容。 |
| R06 | FIX03 | recheck_cases.py · test_tplus | 演练账套产生 exported 批次，无导出权人员取得凭证 CSV 547 字符和余额表 CSV 283 字符。拆成用途与权限两个独立验证轴。长度只作历史参考。 |
| R07 | FIX04 | recheck_cases.py · test_vat_sign | 30 元缴税，-3000 分出账被拒，+3000 分入账却为 paid_verified。分别用全新夹具断言两种结果，不能靠已占用阻止第二次。 |
| R08 | FIX05 | B/review-switch.cjs | 甲公司 2026-10 发起，切到乙公司 2026-11，迟到回包让 BOOK-A-INVOICE、A-VER-01、甲的期间及 RUN-A-ONLY 仍显示。修后乙只显示自己的范围。 |
| R09 | FIX06 | person_seconds.py · test_worktime_should_total_person_seconds | 同单两人投入 180 秒和 60 秒，重叠 60 秒，计为 180，正确合计 240 人秒。 |
| CTRL-01 | FIX01/08 | concurrent_writeoff.py · test_concurrent_confirm_only_one_can_consume_balance | 两人并发对 100 元应收各核销 80 元。保持一成功、一 409、余额 20 元。另补双 PG 会话。此行只是核销控制样例，不代表恢复门禁。 |

**证据索引**　A/current-negative.xml 有 7 条历史失败，A/approval-negative.xml 另有 1 条，B/switch-result.json 与 B/switch-result.png 是第 9 个独立现象。A/writeoff-race.xml 为控制样例。A/pg16-migration.json、pg17-migration.json 和两份 scope.xml 只能证明当时通用迁移与权限抽验。A/tmp_test/pgcases.py 是未实跑的 PG 草稿，先审查其夹具、授权和前置条件，禁止当作已验证脚本直接放行。B/browser.xml 是旧快照 28 条通过记录。

**交接复验**　包内 `checks/4c852abb/` 是生成任务书时再次使用包内脚本取得的结果。`observed.xml` 为八个预期失败，`control.xml` 为核销对照通过，`switch-result.json` 和同名截图为 R08 的旧结果仍可见。此轮没有重跑 PG。材料没有授权接入外部服务，执行时以现场基线为准。

### 复现方式

在当前仓库根目录使用合适的项目 Python。以下各行分别记录退出码。重现旧行为后，把用例沉淀到受版本管理的正式测试，运行不能长期依赖临时材料。

~~~powershell
$E = 'artifacts/OPT_FIX01_08_20261217/evidence'
$A = Join-Path $E 'review-opt12-dec17-2f38'
$B = Join-Path $E 'opt12-check-171421'
$R = Join-Path 'tmp_test/fix01-08' ([guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $R -ErrorAction Stop
$py = '.\.venv\Scripts\python.exe'
& $py -B scripts/test_accounting_offline.py "$A/tmp_test/recheck_cases.py" "$A/tmp_test/payment_approval.py" "$A/tmp_test/person_seconds.py" -p scripts.qa_no_skip -q --tb=short -o junit_logging=system-out "--junitxml=$R/observed.xml"
& $py -B scripts/test_accounting_offline.py "$A/tmp_test/concurrent_writeoff.py" -p scripts.qa_no_skip -q --tb=short -o junit_logging=system-out "--junitxml=$R/control.xml"
~~~

R08 的脚本读取进程当前目录下的 src 并写两个结果文件。使用包内 `run-switch-local.cjs`，从当前候选根执行 `node artifacts/OPT_FIX01_08_20261217/run-switch-local.cjs <R下新建前不存在的输出子目录>`。该副本只改变输出位置，保持离线 API、测试对象和判定。也可在独立候选副本根运行 B/review-switch.cjs 原版。原脚本退出 1 且 JSON 证实范围残留才算复现，退出 2 或缺失结果表示测试环境异常。保留原版证据。该用例使用真实组件和模拟响应，不证明后端允许跨企写入。

## 四、八个连续工作包

后端路径默认相对 `nexus_backend/app/`，前端相对 `src/`，后端测试相对 `nexus_backend/tests/`。列出的文件是先读入口，改动限于闭环所需。文件改名先定位现有实现。每包写清“失败原因、修复选择、未改的边界、如何证明没有误伤”。

### FIX01　资金来源、审批与结算防重｜P0｜R01–R03

**先读**　`treasury/service.py` 的 _check_source、create_in_tx、submit_in_tx、approve、advance_external、_apply、_settle_source，`treasury/funding.py` 的 apply_ledger_source、review_source、record_settlement，两个 router、`documents/payment_ledger.py`、`connectors/business.py`、`accounting/duty_roles.py`、`CashierPaymentDesk.tsx`、`LedgersWorkbench.tsx`、PG 362 与 SQLite 对应约束。查清从 OA、手工、台账、通用付款到银行回写的所有入口。复用 test_opt02_funding_sources、test_b7_duty_roles、test_c5_taxi_golden_month、cashier-payment-desk.spec.ts。

**先红**　R01 分别测只改收款人、只改账号、只改期间、来源未填账号却在指令补入、跨账套或换法人。R02 覆盖 unapproved、unknown、已付、待人工核实、核准被撤回、无显式资金授权及自批。R03 先按原脚本观察缺少稳定键的重复累计，再用真实业务字段模拟同一回执重投、两个不同回执分次等额付款、同键换金额/对象、付款与手工回写交叉、超额及重复退款。不要把原脚本两次同备注当作生产去重算法。

**修复**

1. 建立一个服务端核准判据，核实授权、主体、账套、业务期间、来源版本、核准状态、受款方及规范化账号。保留前导零。付款指令必须与核准事实一致。合法代付或跨期仅在已有明确依据时放行，变更需重新核准。无依据不默认。幂等键复用比对完整业务意图。
2. 业务人工核查不能替代原审批。在新建、提交、批准、对外执行前沿用同一校验，事务内重读权限、版本、剩余可付和在途占用，防止校验后变更。确认数据库允许的写入口没有旁路。保留既有企业锁顺序，资金发起和批准继续分离。
3. 以可追溯业务回执和稳定请求键登记结算，约束作用域、原指令和资金方向。相同业务重放返回原结果，幂等冲突不得覆盖，不同有效回执正常累计。人工与自动回写共用一次入账判据，余额、占用、回执及审计原子一致。扣款结果未知保留占用和人工核查路径，不能发第二次。已返回的真实外部结果即使来源后续变化也要能只读留痕和人工核对。
4. 前端从核准来源展示脱敏收款信息、已付、占用、剩余及原因。错误时保留现场，不能通过换入口绕过。历史矛盾单只生成脱敏影响清单，交有权人员处理。

**验收**　SQLite、HTTP、PG16/17 受限角色和双会话重放。测试不同键同回执、同键不同载荷、并发部分付款、批准前撤权、批准后变更、回写中断及未知状态。全链至少一笔合法付款经不同人办理、一笔退款。已付维修费 120 元与保险费 80 元仍是零新增指令，原件关联、记账正常。桌面手机实点发起、独立审批、失败回到来源。核对金额、事件、审计与外发次数。CTRL-01 继续通过。

### FIX02　集团明细与账套记忆授权｜P0｜R04、R05

**先读**　`group_consolidation/service.py` 的 _workpaper_view、get_workpaper、get_workpaper_summary、get_workpaper_entity、列表、导出及原件，`group_consolidation/router.py`、`assistant/memory.py`、`assistant/answer_router.py`、`assistant/answer_store.py`、`assistant/paths.py`、`accounting/access.py`、`group-consolidation.tsx`、`firm-insights-consolidation.tsx`、`MemoryGovernancePanel.tsx`。复用 test_h4_group_consolidation、test_opt06_five_entity_scenarios、test_opt12_memory_governance、test_task_rule_memory。

**先红**　建立事务所管理员、集团汇总读者、仅甲公司明细读者、无账套员工、已撤权用户和跨所用户。用虚构唯一标记逐层检查 JSON、下载、缓存和 DOM。对 R04 同时比较完整底稿与明细接口。R05 测指定有权账套、指定无权账套、不传账套、传另一企业账套，覆盖解析、治理、规则列表、回答历史、冲突与排除项。

**修复**　复用现有授权服务，先确定可见对象，再生成按权限裁剪的响应。汇总、明细、原件分授，导出再验独立能力。不得把原始冻结 JSON 直接返回给汇总读者，不改冻结内容或其指纹。保留合法授权的集团汇总，范围不齐说明缺口，不泄露受限对象名、ID、复核人、引用、金额或推导线索。账套级记忆先查当前 actor 对账套的权限，不传账套不得自动扩大范围。禁止无权规则进入解释、证据、日志、历史回放或缓存。检查集团授权有效期、撤销和同企业多账套。前端切换立即清空受限内容并防迟到响应。

**验收**　每类角色至少一条允许和一条拒绝，HTTP 原始载荷及 PG16/17 受限角色分别验证。验证授权前、授权后、撤权后、会话复用、跨期和并发撤权。桌面手机从集团或规则入口下钻、返回、刷新、切公司，正常授权者仍可办理，汇总读者可看核准汇总。原始附件继续按原件权限独立校验。

### FIX03　演练来源、T+ 文件和撤权下载｜P0｜R06，沿用 FIX02 的授权口径

**先读**　`tplus/service.py` 的 create_batch、get_batch_content、批次详情、历史版本、重建和回执，`tplus/router.py`、`tplus_recon/`、`payroll/service.py`、既有账套用途和来源谱系判定、`TplusWorkbench.tsx`、相关导出与归档调用点。重点复查 test_d1d3_tplus 中编辑人读文件的旧断言，兼顾 test_d5_tplus_recon、test_h1_payroll、test_opt04_rehearsal_isolation。

**先红**　原 test_tplus 将两个问题放在同一个循环，正式测试必须拆开。① 有导出权的人在演练账套创建正式批次必须失败。② 正式账套先由有权人生成已复核文件，再让 export=false 的编辑人或只读人员访问内容，必须失败。③ 有权人正常下载并对拍来源。④ 已生成后撤权、历史版本、混合合成来源、未知用途、旧链接、直调与批量重建。凭证和余额表分别验证。拒绝之前确认测试对象确实存在，不能因创建失败让下载测试虚绿。

**修复与验收**　服务端统一校验导出权、已复核条件、用途、来源版本、账套和企业范围。演练仅允许既有隔离演练链路，禁止混入正式批次、外部回执和正式交付。没有独立演练出口时直接阻断正式导出。历史按原策略留痕，不回填权限或伪造复核。合法查看批次元数据与读取文件内容分开，检查详情内嵌正文、缓存及下载链接。桌面手机验证真实下载内容、授权变化和失败提示。PG16/17 补撤权与下载、签认与补记/切换竞争。失效不能放行，合法重跑和重新签认仍能通过。

### FIX04　税款回执与资金方向｜P0｜R07

**先读**　`tax_workbench/facts.py` 的 fund_checks、资金核验写入、_verified_payment_funds 和聚合路径，税务回执及 PG 365 对应数据库约束，`subledger/service.py`、`writeoff/service.py` 的银行方向约定、`TaxWorkbench.tsx`。复用 test_opt08_tax_external_facts、test_opt08_tax_special_scenarios、test_opt08_assistant_group_tax_status 及分析、交付相邻用例。

**先红**　真实导入语义下核对借贷标志与正负号。用两套独立夹具测试 R07，30 元缴款对应 -3000 分可核验，+3000 分不得证明缴税。覆盖反向执行顺序、方向字段与符号矛盾、被排除流水、同额不同企业、错账套、错期间、重复引用、部分缴款、零税额、退税、撤销更正、旧版本与超额。不可只改旧测试中的符号。

**修复与验收**　先按现有统一语义校验真实资金方向，再比较核验金额与有效回执。禁止对两方向直接取绝对值，退税独立处理，无可靠方向则转人工。核验写入、重读、累计、撤销、更正及数据库约束统一口径。检查已错误核验的存量，保留原记录并隔离错误结论，不静默反写。四税逐项验证支持边界，税务页、经营分析、集团、助手、交付包结论一致。禁止把本地确认或回执登记写成外部成功。PG16/17 双会话争用同一流水只能有一个有效占用。桌面手机从差异直达原流水，核对后返回清单。无真实税局、银行请求。

### FIX05　Agent 切换、迟到结果与人工接手｜P0｜R08，依赖 FIX02

**先读**　`BusinessInvestigationPanel.tsx`、`AgentEvaluationWorkbench.tsx`、`DocumentsWorkbench.tsx`、现有 scoped-read、api 会话控制，及 `AnalysisEvidencePanel`、`WriteoffWorkbench`、`ExceptionPoolWorkbench`、`FormalClosePanel`、`AnalyticsWorkbench`、`TaxWorkbench` 所有调查入口。后端检查 `agent/router.py`、`agent/service.py`、`agent/tools.py`。复用 test_opt11_investigation 和两份 opt11 浏览器测试。

**先红**　用 B 的切换探针打底，再加真正挂载与路由测试。把迟到的调查、刷新、动作预览、确认回执分别挂起，切换 A→B、A→B→A、同企业跨账套、跨期、同账套换目标、注销重登、撤权后依次释放旧响应，包括失败响应。既测自动调查，也测手动入口。先确认 B 确实加载，并断言 B 可发起新的正常调查。

**修复**

- 将会话、法人、账套、期间、事项及版本绑定到每次请求。复用请求序号、作用域校验和取消机制。切换当帧隐藏旧内容，清理目标、期间、版本、结果、证据、幂等键、复选框、预览、备注、错误、回执和返回来源。所有 then/catch/finally 均校验是否仍属于当前请求。旧请求不能解锁新按钮。不要只依赖卸载或仅比较 bookId。
- 已发送命令必须保留其原始幂等和审计记录，状态未知只能在原授权范围核查，不在新账套自动重发。确认时服务端重查权限、对象、来源、租约和版本。冲突要求重新预览和人工确认，禁止自动提交。
- 核查现有 `/api/agent/runs/{id}/takeover` 和调用方，客户端已有前缀时不重复拼接。若业务页确实缺接管操作，在现有调查卡内按权限增加接管、原因、处理人、状态和返回入口。接管不增加权限，不自动写账。拒绝重复接管与迟到 worker 结算。保留受控草稿、独立复核及回执边界。

**验收**　原探针应正常结束且旧标记全部消失，正式测试还须验证乙公司选择后的正确期间、证据与办理状态。桌面与手机覆盖发票、银行、月结、收入、税务五类入口，银行至少实际走调查→预览→人工确认生成草稿→回执→回到原事项。PG16/17 用独立连接验证撤权、接手与迟到结算，只能有一次有效写入和相符的费用记录。接口交互用本地真实服务，延迟和冲突可受控注入，禁止接模型。

### FIX06　五人试点工时及扩面判定｜P1｜R09，承接 FIX01 的职责口径

**先读**　`scripts/f4_pilot_gate.py` 中 _estimate_task、_parse_worktime、_merge_segments、_sample_stats、汇总和扩面门槛，`exception_pool/metrics.py`、`ExceptionPoolWorkbench.tsx`、试点模板及口径版本。重点核查 test_f4_taxi_pilot_kit.py 约 1209 行起的并行用例和 test_b8_b9_exception_pool_metrics。

**先红**　原用例包含两个不同 operator_ref。用 R09 验证 180 + 60 = 240 人秒。增加同一人同单多任务重叠、不同人同单、同人跨单或跨法人重叠、临时支援、独立复核、跨日、暂停、等待、长时间空闲、重复事件、缺失结束与操作人无法识别。构造一个修正工时后由“可扩面”变成“未达标”的边界试点。

**修复与验收**　按真实人员身份对活动区间去重，再跨人累计。只在有可靠映射和授权的统计范围内识别同一人，不因同名合并不同法人账号，不跨范围泄露身份。对跨单重叠采用可解释归属口径，明细、分项与总计能对平，不同时向多个样本重复计时；识别或归属证据不足明确标未核实，不得给正面扩面结论。流程历时独立计算，等待单列，复核及支援计入总人时。保留历史版本和原值，提供新口径与样例差异，严禁改阈值凑通过。用固定分母重算指标，覆盖空分母、失败和人工干预、非连续账期、未签阈值。页面、下载与脚本使用同一口径。桌面手机能查看口径、分母和分项。纯离线运算无需强行制造 PG 用例，有数据库消费路径则两版本验证。不得采集真实工时或对外宣称五人已经足够。

### FIX07　工作台范围一致及首屏减负｜P1｜依赖 FIX01–06 稳定契约

**先读**　`DocumentsWorkbench.tsx`、`LedgersWorkbench.tsx`、`RoleWorkbench.tsx`、`WorkspaceRouteContent.tsx`、工作视角、导航、待办返回、样式与 `tokens.css`。以 B/tmp_test/fsc-opt/20261216-opt09-ui/after/ 的会计、手机与返回截图为基线。这里是额外体验整改，不计入九个业务反例。

**先红**　给以下问题建立用户可观察断言。顶栏未选择账套或期间为空，局部却可按 2026-10 账套操作。手机 390 宽管理视角列表标题曾在约 1580px。零选中却常驻完整批量工具。空页显示 1–0 / 0。业务界面露出 Demo 菜单、开发编号和部分实现说明。核算会计用例却以“管理层工作台”为成功断言。先用当前版本测量再调整，页面加载中不能算验收截图。

**修复与验收**

1. 明确登录所属单位、实际身份、岗位视角、正在办理的法人、账套和期间。共享中心概览可以看全体，具体操作要有唯一明确范围。全局筛选与局部账套业务含义不同则清楚标注，不静默切错企业。未选范围不允许误写，切换后不残留旧明细和已选批次。
2. 延续默认品牌和组件。保留角色化五类分组，把次要分区放进可发现的更多入口，优先展示我的待办、卡点和下一步。零选中时收起批量详情和次要按钮，有选中时显示数量与适用范围。删除普通业务页 Demo 和研发状态说明，保留原有功能入口、无障碍名称、深链接、键盘及完整审计信息。空队列准确显示 0 或隐藏范围，未知数不编成 0。
3. 桌面 1366×768、1440×900，手机 390×844、360×800，另测 200% 缩放、长名称、负数与长金额。普通默认状态下首屏能看见第一条可办理事项及主入口，空状态可见下一步。用实际元素位置、无横向溢出、点击可达和截图证明，记录首条距离、关键点击数与前后差异。缩放时允许正常纵向滚动，不压小字号或隐藏控制。
4. 以真正权限不同的账号分别测出纳、核算会计、税务会计、复核主管、档案及管理者，补企业员工。管理员切视角另测，不能充当低权限验证。保留待办→单据→办理→权威刷新→返回原筛选/页码/滚动/焦点→下一条。测刷新、后退前进、无权限、撤权、最后一条、输入法与弹窗快捷键，不自动审批。维持现有体积门槛。

### FIX08　同一候选总验收｜最后执行，依赖全部前包

**第一步，固化验收。** 将 R01–09 和 CTRL-01 纳入已有 pytest、Vitest、Playwright 与 PG 专项入口，测试需从干净代码检出运行，不能依赖 A、B 或本机固定路径。按仓库现有方式登记用例，保留既有门禁，不改部署触发。将新增测试与修复、迁移、配置全部计入候选，先记录 git 状态、差异、测试清单及版本。示例命令均在实际仓库根目录执行，先复核脚本 --help 和当前 CI，使用本地项目解释器及锁定依赖。独立记录每条结果，PowerShell 不得仅以上一组命令最后一条的退出码判绿。

~~~powershell
git status --short
git diff --check
& $py -B -c "import json; from scripts.release_candidate import candidate_fingerprint; print(json.dumps(candidate_fingerprint(), sort_keys=True))"
& $py scripts/check_python311_compat.py --require-python311
& $py scripts/check_migration_idempotency.py
& $py -m ruff check nexus_backend/app services/api_gateway scripts
& $py -m ruff format --check nexus_backend/app services/api_gateway scripts
& $py -m bandit -q -lll -r nexus_backend/app
npm.cmd run format:check
npm.cmd run lint
npm.cmd run typecheck
npm.cmd test
npm.cmd run build
npm.cmd run test:frontend-budget
npm.cmd run test:vercel-build
npm.cmd run test:e2e:gate
~~~

**第二步，离线后端。** 还原现有 CI 离线测试选择逻辑，按修改范围补齐全量离线回归与所有新增正式反例。把真正需要 PG、身份或浏览器的文件放到对应独立清单，不让离线跳过掩盖缺测。下列是最低定向清单，按实际文件位置展开。各运行使用独立 JUnit 路径，新增正式测试必须显式加到清单。外部授权项标 NOT_RUN，不拿模拟结果顶替。

~~~powershell
$names = @('opt02_funding_sources','b7_duty_roles','c5_taxi_golden_month','d1d3_tplus','d5_tplus_recon','opt04_rehearsal_isolation','h1_payroll','h4_group_consolidation','opt06_five_entity_scenarios','opt07_writeoff','opt07_writeoff_workspace','opt08_tax_external_facts','opt08_tax_special_scenarios','opt08_assistant_group_tax_status','opt11_investigation','opt12_memory_governance','task_rule_memory','f4_taxi_pilot_kit','b8_b9_exception_pool_metrics','opt01_archive_format_ids','python311_compat_gate','local_ci_tools','recovery_evidence')
$cases = $names | ForEach-Object { "nexus_backend/tests/test_$_.py" }
& $py -B scripts/test_accounting_offline.py @cases -p scripts.qa_no_skip -q --tb=short "--junitxml=$R/local-final.xml"
~~~

**第三步，PG16 与 PG17 真实隔离验证。** 两个主版本分别完成，不得只跑迁移和通用权限。每次使用新本机端口、独立实例或本轮专用隔离库，确认真实 server_version_num、数据库标识、运行角色非 superuser 且非 BYPASSRLS。准备工作可用本轮专用管理员，业务验证必须用受限 app/worker 等实际身份。复用仓库的本地创建、角色配置和隔离工具，检查目标是 127.0.0.1 的专用测试库；拒绝默认 DSN、共享库、外网数据库。连接配置只存在本机受控临时位置。先记录服务归属，只清理本轮资源。

- 每版用 `scripts/a1_postgres_upgrade_check.py` 跑空库和 335→最新，重入零新增，校验版本、摘要、兼容性、RLS、约束和恢复覆盖。该脚本要求基线两侧均有迁移且基线尚无 P1 单据表，保持 `--baseline-max 335`，不得将该脚本的基线直接改成 367 或最新版本。旧快照 PG 最高 367、SQLite 273，PG 354 是文件数量。若尾号变化，按现场重判。
- 本轮若新增迁移，另用项目既有迁移器和独立升级夹具从修复前尾号建库，写入虚构历史状态，再用完整迁移集前滚，验证历史记录、权限、旧稿阻断和幂等重入。没有新增时验证现有尾号重入，不虚构一次新增升级。SQLite 同样验证空库、旧版前滚与重入。
- 复用 `scripts/ak05_postgres_gate.py prepare` 与 `run`，用独立 regression 配置执行 `scripts/test_accounting_postgres_isolated.py`，每版新增真实业务矩阵。覆盖付款绑定/部分付款/撤权、两人抢同一核销余额、签认切换与补记、集团和记忆读权限、正式导出与撤权、缴款流水争用、调查人工接管与迟到 worker。并发使用两个连接或进程及明确信号同步，检查最终余额、状态和事件数量，不能用顺序调用代替。对要求数据库兜底的入口加受限 SQL 负例。新业务矩阵不能由旧的各 15 条测试替代。
- 参考命令中的尖括号和变量由你基于本轮环境解析，不带占位符运行。配置先核对且不得打印。AK05 原清单与专项业务用例分别在干净数据库运行，不能相互污染。

~~~text
python scripts/a1_postgres_upgrade_check.py --admin-config <本版独占管理配置> --major <16或17> --baseline-max 335 --out <本次独立报告.json>
python scripts/ak05_postgres_gate.py prepare --admin-config <本版独占管理配置> --major <16或17> --out <全新配置目录> --allow-create-local-databases
python scripts/ak05_postgres_gate.py run --manifest <配置目录/manifest.json> --out <全新报告目录>
python scripts/test_accounting_postgres_isolated.py --config <本版另行准备的regression.json> nexus_backend/tests/test_a1_postgres_rls_triggers.py nexus_backend/tests/test_access_scope_postgres.py <本轮PG业务测试文件列表> -p scripts.qa_no_skip -q --tb=short --junitxml=<本版业务.xml>
python scripts/p01_recovery_gate.py --all --config-dir <独立双版本恢复配置目录> --out <本次P01目录>
python scripts/p02_browser_gate.py --config-dir <tmp_test下本轮隔离浏览器配置目录> --out <tmp_test下尚不存在的P02输出目录>
~~~

- 按 .github/workflows/p01-recovery.yml 及 `scripts/p01_local_recovery_env.py` 准备本地源/目标、原件、身份及映射。核验 P01 的 regression / joint / identity 三阶段、冻结配置、同一候选、原件哈希、身份及角色、恢复冻结与受控解除、恢复后完成一笔虚构业务。已处理的回执、付款、模型及通知 attempt 不能因恢复自动重发。若缺依赖或权限，列明确切阻塞并保持未通过。

- 当前 P02 脚本读取 `wsl-bridge-private.json` 与 `pg17-recovery_source.json`，仅计 PG17。配置和新输出目录都须位于仓库 `tmp_test` 下，检查 18100、18180 及身份端口可用，冲突不要终止他人服务。PG16 业务专项独立实跑。若补 PG16 同链浏览器，用单独隔离配置和明确验证主版本的入口，禁止给 PG16 配置改名冒充 PG17。

**第四步，浏览器。** 先执行下列定向套件并加入所有新增正式场景，独立测试库、端口、浏览器输出目录。随后跑 core dev/preview、现有 dev 和 preview 四个分片以及 QA 跨浏览器门禁。复用 Playwright 原始配置、临时库和身份测试工具。不得使用会误连开发者现有账套的服务。隔离慢、冷启动超时要记为失败并查因，禁止以临时延长超时的结果放行。分片失败后单例成功只能用于定位，最终重跑完整失败分片。P02 与正式新增高风险链路须实测本地身份、PG、API 和原件，不能被纯截请求或组件快照取代。仅在必要的外部依赖和延迟故障点使用可控模拟。

~~~text
npm.cmd run test:e2e -- e2e/opt07-writeoff-todo.spec.ts e2e/opt09-accounting-ux.spec.ts e2e/opt10-task-queue.spec.ts e2e/opt11-investigation.spec.ts e2e/opt11-investigation-entrypoints.spec.ts e2e/opt12-memory-governance.spec.ts e2e/cashier-payment-desk.spec.ts e2e/b8-b9-exception-pool.spec.ts --workers=1
npm.cmd run test:e2e:core
npm.cmd run test:e2e -- --shard=1/4
node node_modules/@playwright/test/cli.js test --config=playwright.qa.config.ts --project=<chromium或firefox或webkit或mobile-webkit>
~~~

将分片号依次改为 1/4、2/4、3/4、4/4，各用一次 `E2E_FRONTEND_MODE=dev` 及 `preview`，输出、端口和数据库不得复用。覆盖桌面与手机，对比修复前后截图、关键接口响应、真实文件内容和返回队列。移动视口模拟与真机结果分列。

**第五步，对账并交付。** 在相同候选完成后重新计算源码/迁移指纹、清点变更归属和所有证据路径。中途发生并行变化则保留旧结果，重新冻结并验证最终候选。并行改动持续时在可验证的隔离候选副本完成，不抢占共享工作区，不伪造 Git 身份。主工作树不同就列出差异，不把几批不同摘要的报告合称通过。输出唯一的新报告 `docs/FIX01_08_ACCEPTANCE_<日期>_<运行ID>.md` 和 R 下的机器可读结果，旧台账由原负责人维护，除非确认没有并行修改才追加索引。验收报告不要包含密钥、连接串、真实原件或隐私信息。

## 五、最后一次回复按此顺序

1. 一句话给出“本地修复通过 / 有条件通过 / 未通过”，列仍阻碍正式办理的事项。本地验收与生产放行分开声明。
2. FIX01–08 八行表。列出修改范围、红测、修后结果、SQLite、PG16、PG17、桌面、手机、证据和遗漏。状态只用 PASS / FAIL / BLOCKED / NOT_RUN / N/A。单元性工作确不适用某环境时写明理由。
3. R01–R09 九行表和 CTRL-01 一行。写出旧结果、当前基线实测、修后结果、正式测试路径与断言，以及仍需客户确认的边界。分别报用例数、失败、跳过、重试、运行时间、候选摘要、环境和原始证据路径。修复后新契约导致旧脚本不能调用时必须给出迁移后的等价正式用例，不能把参数错误当修好。
4. 列出本轮新增或修改的文件、保留的并行修改、新迁移与回滚或前向纠错方案、剩余风险、下一步最小解除条件。无外发、无线上变更、无提交推送的事实按实确认。
5. **结束条件**　九项都已验证解决，正向链正常，所有必需门禁为同候选、正用例数、零失败、零跳过、零意外重试，才能声明本轮本地通过。否则继续排查与复测。若确有外部授权、环境或重叠编辑阻塞，先做完不依赖的全部任务，最后统一交付准确的阻塞记录，不循环空等。即使全绿也只交付本地结果，不执行发布。
