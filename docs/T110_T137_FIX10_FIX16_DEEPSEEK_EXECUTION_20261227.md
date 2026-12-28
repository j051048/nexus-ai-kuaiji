<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 2026-12-27 固定的执行任务书。用户指定后按本版执行。本文不证明测试、客户签认或发布审批已完成。参见[当前状态](CURRENT_STATUS.md)及[当前验收](CURRENT_ACCEPTANCE.md)。

# 衡账 FIX10–FIX16　DeepSeek 一次委派、分包执行与同候选验收

## 直接给 DeepSeek 的总指令

你在衡账真实仓库内承担这七包的修复和本机验收。读完整份文件后直接动手，连续执行到 FIX16 交付。**已有 FIX10–15 提交，先复验、只修残余，最后完整跑完 FIX16。** 不要按旧提交从头重写，不要停在规划、一次快检、收集用例、输出下一步命令或等待“继续”。本轮执行范围就是本文件，旧[集中修复单](T110_T137_FIX01_FIX09_DEEPSEEK_EXECUTION_20261223.md)与[原任务书](T110_T137_DEEPSEEK_EXECUTION_20261222.md)只提供上下文。[共享中心方向评审](FSC_FILE_WORKFLOW_AND_PILOT_PRIORITIES_20261227.md)中的后续建设不自动授权。

目标是让五岗使用原系统导出文件连续办理。原表可以直接交给系统，异常能定位到人和原行，正常业务可按现行策略准备草稿，一笔业务只能处理一次。主管能区分“已经办好、待核对、资料不全、不适用、无权查看”。T+ 保持客户现行正式账来源。内部过账限合成演练。不能借此轮打开自动审批、自动核销、自动记账、自动发送、批量下载权限或替换现有业务系统。

| 顺序 | 包与优先级 | 前置条件 | 通过依据 |
|---|---|---|---|
| 预检 | 先排除本机环境阻断 | 记录当前版本与所有并行修改 | 工具、端口、身份资产、存储空间和隔离方案有记录 |
| 第一批 | FIX10 P0 账户身份与跨入口防重 → FIX11 P0 原表、映射和多表 | 同一导入服务串行修改 | 12 元仅一笔，错列拒绝，纠正后支出方向和原件坐标正确 |
| 第二批 | FIX12 P0 核销实办 → FIX13 P0 主管六列 | 使用前两包的正常、重复、异常样本 | 第 301 笔从查询到入账依据可追，五企有依据的进度与退回 |
| 第三批 | FIX14 P1 操作保护与 P0 浏览器回归 → FIX15 P0 对账和验收工具 | 保留现有业务流和已通过的路径 | 遗留失败都有根因和复测，错误证据会被拒绝 |
| 终验 | FIX16 P0 最终冻结、全套复验、交接 | 所有拟交付代码、测试、配置及工具已落盘 | 同一候选原始结果完整，人工审批单列 |

### 边界和长任务恢复

1. 先读仓库适用的 AGENTS.md。只在已确认的项目根目录操作。记录 `git rev-parse --show-toplevel`、`git rev-parse HEAD`、`git status --short --branch`、`git diff --stat`、`git diff --cached --stat` 与未跟踪依赖。逐个登记要改的文件、起始摘要及已有差异。写入前重新读最新内容，最小增量合并。遇不可安全合并的同一段落，只挂起该处，继续独立项。禁 reset、clean、stash、切分支、整文件回退、整仓格式化、覆盖或终止其他人的工作。
2. 不暂存、不提交、不推送、不发 PR、不触发远端 CI、不部署、不访问线上及旧库。只用本机回环地址、全新 SQLite、PG16/17、独立 GoTrue、受限 app/worker、独立原件目录和合成资料。不得读客户文件、服务器凭据或复制旧私有配置。禁真实模型、通知、OA、银行、税局、T+、外部 API、联网取依赖和上传日志。T47、T65、真人工时、真实客户双轨和真机试用留待另行授权。禁重启整套后端长跑、`--tier full` 及无范围的后端 pytest。本单明确要求的本地套件、前端全量、四分片、双库、T81、P01 须完整执行。
3. 不能改历史 SQL、checksum、已执行迁移、结构债务基线、审批内容及 `deploy/release/migration-review.json`，不能代签或将待审改为通过。以已有持久化和授权机制为先。确有不可替代的结构缺口时，仅新增未占号的前向迁移，先给出失败用例、权限、旧数据、回填、升级、兼容和恢复方案，只在本轮临时库应用，独立列待审。禁止更改原文件字节以消除换行差异。
4. A 档案员，B 核算会计，C 税务会计，D 出纳，E 财务主管。岗位称呼不授予权限。保持中心、企业、账套、期间、演练与正式数据隔离。制单人与独立复核人不得相同，只有当前版本独立复核通过且有导出权才可交接，下载再鉴权。撤权、锁期、换版、替岗到期必须立即生效。未知结果先核实，禁止自动重发或重复计费。
5. 创建唯一且已忽略的 `tmp_test/t110_t137_fix/<新run-id>/`，以下称 RUN，不能复用旧轮目录。分 `fix10` 至 `fix16` 保存。每包先写明预期、实际和最小复现，再写测试，跑到针对目标缺陷的失败，保存首错与原始结果，最小修复后用相同用例转绿并做负向和关联回归。已有修复先用原反例验证，已绿写“已有实现复验通过”，禁止故意改坏代码制造红灯。导入错误、夹具错误、端口冲突和超时不充当业务红灯。禁删断言、扩大超时、延时碰运气、跳过、篡改报告、只重跑绿项、固定金额或放宽前端预算。
6. 开工写 `progress.md`、`manifest.json`，记录每项依赖、命令、开始与结束、退出码、候选、证据、失败原因和下一步。每包结束及长跑前后更新，保存 PID、输出和心跳。上下文压缩或重启后先读台账并核对进程、产物和指纹，续跑未完项，禁止重复启动。预期耗时长不构成放弃理由。可修的失败当轮修复并重验。确有本机资源或权限阻断时写明具体缺口，继续其他项，最后照常交接。仅停止本轮启动的服务，保留脱敏证据，秘密、凭据和私有夹具排除在交付外。

### 证据地图与开工核查

本机以下路径从仓库根目录解析。只读脱敏报告及合成失败记录，不执行临时目录中的脚本，不直接运行旧回放命令中的固定端口、配置或输出路径。材料若被清理，用各包内的合成数据重建，缺历史原件要注明。

- `A = tmp_test/t110_t137_fix/codex-audit-1223-a/`。先读 `AUDIT.md`、`latest-fp.json`，再查各包指定原件。该轮工作树为 `19673ff8` 加未提交修改，末次源码 `3575f85e…`。
- `B = tmp_test/t110_t137_fix/20261223-fix-01/`。补交的 `HANDOFF.md`、`fix09/` 后于 A。后修候选 `e141601d…` 两库核心 XML 各 43 通过，OPT15 双库各 1 通过。四片 785 项有 5 项失败，T81 中断，P01 未通过。A 和 B 的同名结果不能互相覆盖。
- `C = tmp_test/t110_t137_fix/20261223-fix-02/`。先看 `HANDOFF.md` 和 `final/`。`be3af65a` 已有 FIX10–15 实现，记录离线 117、PG 每版 29、定向 Chromium 23、清单 787。31 个变更文件摘要不代表全部源码指纹，清单不代表执行。检查 `final/t81-browser.log` 与 `t81-downloads.log`，缺位置参数的失败没有进入业务。`final/final-ci-fast-commit.log` 后来已有 11/11，仍需当前环境复跑。报告写的审批状态与当前文件不同，直接读受保护文件，禁止改写。
- 编排时本机 HEAD 已到 `3ec38e44`，包含 `63c5e2f7` 共享 PG 与 CI 修复及手机旧草稿首屏改动。开工重读当前 HEAD 和上述提交间差异，不能回退。若更新版本已覆盖任务，保留并加验证。没有引用时按符号定位。下文 `app/`、`tests/` 分别指 `nexus_backend/app/`、`nexus_backend/tests/`。
- 先预检项目解释器、Python 3.11、Ruff、Bandit 1.7.10、Node/npm、本地 Playwright 及浏览器、兼容 `pg_dump/pg_restore/psql`、已校验本机身份资产。按 FIX16 的实际父子进程环境逐个检查版本与可调用路径。为四片、五岗和恢复留出独立目录、端口、空间和运行时间。不要到最后一次长跑才发现环境问题。

## FIX10　跨入口银行账户与流水防重

**读代码**　`app/accounting/bank_imports.py` 的 `canonicalize_bank_account、import_in_transaction`，`app/accounting/service.py` 的 `import_sources`，`app/import_wizard/service.py` 的 `profiles、_resolve_bank_account、preview、confirm`，`src/ChineseImportWizard.tsx`。复用 `test_fix01_bank_account_auth.py、test_fix10_bank_dedup_auth.py、test_fix07_year_end_postgres.py` 及 `e2e/stage9-bank-import.spec.ts`。证据看 `A/pg16-check.log`、`A/pg17-check.log` 和 `C/fix10/`。

**固定反例**　甲公司 2026-10 保存两个账户 `111111118888`、`222222228888`，同一 namespace `statement`，原流水号 S0、S1。11 月新账套使用下表，另建仅有 11 月权限账号、乙公司同号及另一个共享中心。均为合成数据。

~~~csv
编号,日期,摘要,对方,收入,支出
S2,2026-11-03,合成,测试,12.00,
~~~

1. 分别走向导、`POST /api/books/{book_id}/imports` 的实际路由和服务。两张同尾号卡时向导拒绝 `****8888`，旧通用入口曾接受，完整卡号重导后变成两笔共 2,400 分。补两种入口顺序、空格、连字符、前导零、合法非数字标识、同号不同卡和同号更正。通用入口不得以未解析掩码入库，向导仅允许唯一有权映射或有权人明确选择。两条同为 `****8888 · statement · v1` 时，用户须能凭已授权别名或银行信息分清，测试不查库替用户选 ID。
2. 仅有 11 月权的用户看不到 10 月私有模板、ID 或来源账套。分别对显式 ID 和唯一尾号预览，在确认前撤权、升版、切换账套、新增第二张同尾号卡。隐式解析失效应拒绝并要求重选，显式准确绑定且仍获权的正常场景保留。收集无副作用证据。
3. 两会话同时确认同一预览、不同预览确认同笔、响应丢失重查、同一文件更名及更正。稳定业务身份纳入真实账户、来源契约及交易号。来源别名另作显式映射，不盲并不同系统交易。内容不同转差异核查。演练不得污染正式，禁止自动合并或删除历史记录。

**验收**　SQLite、PG16、PG17 均检查存储与 HTTP 返回，合法 S2 最终仅 1 笔 1,200 分。核对来源、防重键、单据、草稿、审计、重复请求明细。异常不产生可办理的错误业务，已确认的重放不产生第二份业务结果。

## FIX11　原表直接上传、收支方向、版本与工作表

**依赖 FIX10**。查 `app/import_wizard/{parser,service,storage,router,models}.py`、`app/uploads.py`、`src/upload-client.ts`、`src/ChineseImportWizard.tsx`。沿用 `test_fix02_excel_sheets_headers.py、test_fix11_excel_mapping_safety.py、test_t117_excel_mapping.py` 与 `e2e/stage12-chinese-import.spec.ts`。证据看 `A/AUDIT.md` 第 2 项和 `C/fix11/`。

1. 上月沿用 FIX10 列序，本月用下表。带旧 profile_id 和旧列号走服务、HTTP、真实页面三条路径。原错为零错误、收入 100、支出 0 并确认成功。必须阻止静默确认，展示变化的列名、原行和实际金额。明确改正并重新预览后只产生支出 10,000 分。再测无映射、收入金额／支出金额、两列同时有值、借贷方向依来源约定、列名未知、列顺序变化、合并首笔 E2:F2、重复表头和说明行“账户、币种、方向、日期、金额、截止”。不得靠模糊匹配猜方向。

~~~csv
编号,日期,摘要,对方,支出,收入
Z1,2026-11-02,合成,测试,100.00,
~~~

2. 同一工作簿 A 表首笔 100 元、B 表首笔 200 元。先预览 A，再切 B，旧 A 确认必须失效。同一上传会话绑定用户、授权、企业、账套、月份、文件摘要、表名、表头、映射及版本。旧模板升级后应重验。隔离另一用户的合法预览。无稳定流水号时相同行号不误判，且改表名或复制同一业务不能无条件绕过防重。可疑相同项转核对。
3. 造正常双表和超过 2 MiB 的有效双表原件，原例 2,253,176 字节，使用合法不易压缩的合成内容，保留大小和解压上限。覆盖阈值上下、普通上传与两段上传、回退重选、更正重传、超限、公式、外链、伪扩展名。实际走 `UploadIntentService.store_content` 到选表、预览、确认和 `evidence`，不能只验证解析器成功。不得执行宏、公式或外部引用。
4. 固定正常两行 A001、A002 分别收入 100、200 元，合计 30,000 分。标题噪声、空行、分组头、重复表头、小计、合计不能误入账。能安全识别时保留原始行与处理原因，不能判定就列为异常，禁止自动填充合并的金额。按原表记录可继续、重复、异常、非交易行，互斥且可核总，收入支出分别核对。未提供控制合计须标明。无需出纳手改原表再传。

**验收**　两端可选择、改正、确认、查看原件坐标，结果含文件摘要、工作表、原始行列、模板版本。双库核查旧预览不会写入。无需新建另一套导入中心或自动启用识别供应商。

## FIX12　核销检索、分摊、撤权与冲回

**接 FIX10–11 的清洁流水**。重点看 `app/writeoff/service.py`、`router.py`、`app/tax/fees.py`、`src/WriteoffWorkbench.tsx`、`src/writeoff-helpers.ts` 和 `e2e/fix12-writeoff-item301.spec.ts`。证据看 `A/AUDIT.md` 第 3 项与 `C/fix12/`。已有浏览器用例拦截 overview、open-items 等，保留它用于慢响应与撤权测试，另补真实本机 API、存储和独立身份路径。

1. 用正常业务夹具创建同账套 300 笔较早甲应收，次日第 301 笔乙应收 950 元。断言总数 301，当前页可截断，按 ID 与客户能返回乙。页面搜索乙、选中、打开依据、实际保存分摊，独立角色按权处理后重读数据库核对核销单、应收余额、流水余款和重放。不得只验证下拉出现或前端试算为 0。
2. 同时刻分页、0／300／301 笔、关键词命中超过 50 笔、第一页选中再翻页、旧请求最后返回、新账套同名客户、撤权 403、请求失败重试。验证 `mergedOpenItems`、`createContext`、分页、选中项固定及过期处理。页内选项不等于全量，不能无上限下发。切换上下文先清旧选择、旧候选和金额。
3. 1,130 元拆 800+330，700+430 合核，部分收付、退款重开、冲回、超额 1 分、旧版本、双会话确认。对三笔同时创建应收按业务 ID 核对已结 90 元及未结 85 元，不能只验第一行。复跑 `test_tax06_fees.py` 的部分分摊和退款回归，以及 `test_opt02_ctrl01_writeoff_postgres.py`、`test_opt07_writeoff_workspace.py`。

**验收**　桌面和手机完成选择与实际办理，PG16/17 均保留金额、计数、版本和职责证据。确定性唯一匹配沿用现有规则给出建议，代付、拆单、多候选、一分差异不得自动核销。异常从待办直接到原单，返回仍保留授权内的筛选与位置。

## FIX13　五企六列月结与异常直达

**接 FIX10–12**。复用 `app/monthly/workbench.py` 的 `_facts、_row、stage_summary`、`app/accounting/admin_settings.py`、服务计划、`app/fsc/evidence.py`、`app/delivery/monthly_package.py`、`src/desk-collection.ts`、`src/MonthlyClientWorkbench.tsx`、`src/monthly-stage-guide.ts` 与 `useMonthlyData.ts`。用 `test_fix13_monthly_six_columns.py`、`test_stage17_monthly_workbench.py`、`test_stage17_monthly_postgres.py`、`src/fix13-monthly-matrix.test.ts`、`e2e/stage17-monthly.spec.ts`、`e2e/plt03-monthly-return.spec.ts`。证据看 `A/AUDIT.md` 第 4 项、`B/fix09/pw-3.json` 和 `C/fix13/`。

1. 旧接口 `intake_pending=null、closing.blockers=null` 曾导致已完成也无法亮灯。现版已有服务端摘要，先做双向验证。明确完成时即使私密计数不提供，也应由授权范围内完成证据显示完成。未知、无权、无业务、未开始分开。禁止简单地把 null 换成 0 或把一份来源等同资料齐全。
2. 对当前 `req_total==0 && src_count>0`、`verified>0` 参与归档判定的分支分别补反例。没有配置应收清单时核实适用规则和现有兼容契约，不能推断所有来源已齐。已关账、有一批成功回执但无有效归档依据不能宣称已归档。有旧包、过期包、撤回、缺原件、回执未知、更正后须回退。关账、交接、归档分别举证。
3. 按单位、账套、月份、来源、适用账户与模板版本归集业务系统、泛微 OA、银行网银、税务数字账户、计提摊销底稿。使用 `business/oa/bank/invoice/workbook` 及实际配置，台账 register 不默认加为第六项。必交待验收、已收缺证、重复文件、同名异内容、模板过期、经授权明确不适用、补件后复算均要覆盖。税务依据企业实际适用税种和期间，不能凭两种登记记录把所有税项判完，人工登记与外部核验分示。
4. 同一页放五家合成单位，分别覆盖双银行缺一户、差一分、T+ 未知、已有完整归档、同企多账套。主管看到资料、银行核销、凭证复核、税务核对、T+ 交接、归档六列，能展开每本账。第二个用户仅有部分企业或汇总权限。所有数字按完整授权集计算，记录查询次数、分页、筛选、快速切换和补传后刷新。维持已有查询上限，禁止逐企业循环读取。
5. 桌面点击单元格、手机展开同一单位，落到准确对象及授权内的责任岗位、截止时间、依据和下一步。无法办理时说明缺什么、找谁，不能无响应。返回刷新目标行并恢复筛选、月份、位置。批量预检按企业显示结果，不自动关账。

**验收**　修复或验证旧分片 3 的“资料收集：1 份来源”冲突。应分别建立有可靠完成依据与依据不足的样本，断言业务状态、文字、入口和详情。不能只换 CSS 或删掉 done 断言。用双库实数与两端画面对照，附五企六列真值表和一次补件前后变化。

## FIX14　未保存内容、折旧刷新、导航和五岗手机

**依赖 FIX13 的工作入口**。复用 `src/PeriodRegister.tsx`、`FinanceOperationsPanel.tsx`、`unsaved-guard.ts`、`FinanceRail.tsx`、`AgentNavigation.tsx`、`WorkspaceContextBar.tsx`、`App.tsx` 和 `scripts/t81_browser_gate.cjs`。证据看 `A/fresh-gui.log`、`A/pal.log`、`B/fix09/pw-{2,3,4}.json`、`B/fix09/t81-browser-gate.log`、`C/fix14/`。

1. 实际“固定资产→卡片管理→购置验收与资产变动→卡片名称”录入名称、编号、金额。折叠后再开保留。切到资产变动、总账凭证管理、另一单位、期间、路由返回、关闭，均不能静默丢失。逐一检查取消停原处、明确放弃、仅填编号、保存失败留稿、保存成功不再提示。不可叠弹窗或跨用户保留明文。撤权清除敏感内容。`e2e/fix14-asset-draft-guard.spec.ts` 和 `e2e/b02-context-switch-guard.spec.ts` 要真正覆盖此表单。
2. 同一页折叠期间由独立账号完成审批，展开必须刷新只读“折旧统计表”并见 `2,000.00`，未保存输入不得被重置。旧 `e2e/t07-desk.spec.ts` 的 1366 和 390 均失败，分别复跑。保留后台原系统库存导入边界，资产九项、存货九项逐菜单验可见业务内容与动作。
3. 从 `/workspace/workbench` 用 Ctrl+K 搜“凭证审核”，鼠标、Enter 与同名侧栏都能进入实际审核列表，或提示选账后继续。1366、1440、390 宽和 200% 放大验证，隐藏选账器不能获得焦点，权限变化后旧事项与原件不可见。保留最新 `e2e/imp04-mobile.spec.ts` 已存草稿金额和日期在手机首屏的回归。
4. 复现 `e2e/plt04-fee-variances.spec.ts` 的 PLT04-B 390，追踪 `DeliveryWorkbench.tsx` 动态加载失败，再查 `e2e/tax01-pilot.spec.ts` 的 TAX01 390 在 120 秒内未完成。分别保留冷启动与热运行的请求、控制台、首个未达到的条件、服务就绪、耗时与失败 trace。之前的失败仅作线索。若当前未复现，报告定向重复次数及整片结果，禁止过滤报错、无限刷新或断言 CPU 争抢就是原因。
5. T81 原来 B 在 `original-company390` 之后选择不可见控件超时，新版已有抽屉处理。用真实手机导航展开、点可见选项、验证目标单位与旧原件清除，不用 force 或脚本注入状态。再核实后续银行后台任务、收付、月结、交接、报表、档案和替岗均执行。完整登录及下载验收按 FIX16 跑。

**验收**　旧五项浏览器失败中，FIX13 负责月结一项，本包负责资产两项、规费一项、税务一项。分别记录初次结果、最后通过证据和保留风险。另给五岗导航抽屉与业务下载结果，不能合并计数。

## FIX15　跨年逐分核对、验收工具和环境阻断

**在 FIX16 冻结前完成**。先读 `tests/test_fix15_gates_and_reconcile.py`、`A/gate-probes.json`、`B/fix09/shards-verify.json`、`C/final/playwright-manifest.json`。按以下四组先验证现版，再修新发现的错误。

### 15A　PG 权限夹具和 13 个月账务

- `tests/test_fix07_year_end_postgres.py` 的旧错误为模块导入失败、非法中心角色 accountant 或账套角色 preparer。当前已有 operator/editor 修正。保留并证明两个授权断言实际执行，确认 `wizard.confirm` 的 remember 参数遵守真实布尔契约，补关闭记忆不会保存映射。不能改数据库角色约束迁就测试。
- 复用 `tests/test_t123_year_end_cycle.py`，2026-01 至 2027-01。旧样本 53 张正式凭证、119 分录、13 期锁、12 座承接桥、13 个发布报表。2026-12 银行期末 6,620,000 分，2027-01 期初承接，期末 6,820,000 分。上年末本年利润归零，次年 1 月 250,000 分，未分配利润 2,220,000 分。仅作原样本对照，禁止直接填结果。
- 现版已有期初加正式分录重算，查清 `replay_delta` 的实际含义。分别量化“重算与试算表差额”和“幂等重放前后业务增量”。独立读取总账、明细、辅助账、区间报表、原始明细、期间锁与承接，逐科目、期间、辅助维度验证，不能以总额抵平。用故障样本证明比较器真的报告首个异常月份、科目、对象、期望、实际和差额，失败时也要有可追溯记录。
- 覆盖 1 分差、删除前置条件的独立夹具、重复开期、锁期后写入、旧审批、撤权、自审、对照企业越权、外部结转模式拒绝重复内部结转。SQLite 和双 PG 分别保存 `year-check*.csv`、`year-differences*.json` 和拒绝记录。不可手写正式凭证、锁和状态造闭环。

### 15B　试点评估和凭据扫描

- 对 `scripts/f4_pilot_gate.py`、`test_t128_t137_stage45.py`、`test_f4_taxi_pilot_kit.py` 走实际 CLI，解析 stdout JSON、schema、退出码、状态、决定和具体原因。错误参数、意外异常、空输出或坏 JSON 均不得算业务拦截。合法双月全条件对照 `expand_l3_recommended`，仅差一分 `rollback_recommended`，仅单月 `single_month_observation_only`。不要用 `!= "expand_l3"` 代替精确判断。
- 每次只变一项，测试必签人不独立、无效日期、未来签名、缺一期、缺配对基线、漏记返工、只统计成功、缺替岗和缺独立复核。核验真实阻断分支。首企与五企扩面分开评估，脚本只输出建议，禁改真实签认记录。仅在测试临时目录生成合成样本。
- `scripts/check_secrets.py` 与 `test_t115_secrets_fast.py` 使用合成标记覆盖 .tmp 下已跟踪、未忽略的未跟踪、被明确忽略三种情况，按扫描契约验证，保留性能优化。

### 15C　四分片证据校验

- 通过 `scripts/check_playwright_shards.py` 真实 CLI 复现。造 Chromium 四个用例各归一片、同一候选的合法对照。再各做一次单报告包揽四项、四个编号全 1、交换归属、第 99 片、错项目 WebKit、缺一片、空清单、缺分片元数据、项目缺失、重复、漏项、跨候选、截断 JSON、无 results、非零退出、全局错误、跳过、重试才过。前述五种错误曾退出 0。每项需断言具体原因，重试标为偶发并保留首次错误。
- 现版已核部分片号和项目，继续核对 `--shards 4`、清单实际声明、配置、路径、完整标题、项目、稳定 ID、应归分片及实际结果的一致性。显式传 4 而清单缺 shard 信息或仅声明 1 片，完整验收必须拒绝。不能仅用并集和总数。保留清单模式，不得让仅列清单满足执行核验。
- Playwright 原生 JSON 通常没有顶层 candidate。禁止事后编辑原报告补字段。复用清单与校验器，必要时增加本地采集命令，启动前冻结候选，每片退出后立即记录原始 JSON 摘要、退出码、候选前后指纹、实际配置/项目、片号、起止及清单摘要到独立伴随文件。校验器核对原件、伴随文件和预期候选，缺绑定、篡改或错配即失败。验证可供本地和现有 CI 调用，不触发远端。

### 15D　先解决环境，再冻结

- 在实际运行进程中确认 Bandit 1.7.10。通过 `scripts/local_ci_check.py --bandit-python` 指定已有兼容解释器。优先本机已有工具和本地离线缓存，禁改系统环境或跳过检查。
- 上轮 Windows 进程找不到 `pg_restore`。优先使用本机已装兼容客户端，或在工具齐备的本机 Linux/WSL 环境完整执行原 P01 三阶段。验证真实子进程能读取本轮两版归档、回环地址、临时文件路径及 GoTrue 桥。不得用伪造工具、绕开版本校验或单独 dump/restore 宣告通过。

## FIX16　一次冻结，完成同一候选的所有必跑项

下面是最小执行集。按当前脚本帮助确认参数，在选定项目根目录执行。Windows 将 python 解析到项目 .venv/Scripts/python.exe，npm 使用 npm.cmd。尖括号表示本轮验证过的路径或参数，命令示例不能直接原样粘贴进 shell。将实际命令、参数和输出保存到交接目录，秘密只保存在独立私有临时目录，禁止进入日志。每组结束核验进程退出码、原始报告、实际通过数、错例及跳过原因。

### 16.1　候选与最终验证对象

- 最后一处代码、测试、构建和门禁修复落盘后，按以下入口记录完整应用范围，补记索引、未跟踪依赖、测试环境、文档、锁文件与构建摘要。不得仅对本轮变更文件或提交标题求摘要。`projection` 输出路径必须新建。

~~~text
git diff --check
python -c "import json; from scripts.release_candidate import candidate_fingerprint; print(json.dumps(candidate_fingerprint()))"
python -c "import json; from scripts.release_candidate import index_comparison; print(json.dumps(index_comparison()))"
python -m scripts.pilot_candidate --out <RUN>/fix16/projection
~~~

- 对照工作树、索引、`inventory.json、projected.json、delta.json`。原始字节逐文件比较，另做行尾诊断。旧 308 处含 124 份 SQL 只作线索。只读本地已有引用，禁止 fetch、伪造 Git 状态或对历史文件做换行改写。优先用全部拟交付字节的干净隔离副本终验，如投影缺 Git 元数据、运行依赖或文档，先解决本机可复现条件，不能把不同字节的证据拼接。确实只能使用工作树时，全部主门禁统一在该工作树完成，明确列“工作树已测，拟交付副本未完整验证”，保持交付阻断。
- 唯一候选绑定 HEAD、源码完整清单、迁移原始摘要、配置版本及构建摘要。每组及每个分片开始和结束都重算。输出按轮次隔离，不覆写旧记录。任一交付内容或测试文件变化，先记录差异与归属，受影响轮次作历史，重冻并完整重跑本节所有门禁。只重新生成独立临时数据或报告且验证对象字节未变时，可在同一候选下重做失败组，保留全部尝试。首次失败不得抹去。

### 16.2　本地回归

~~~text
python scripts/local_ci_check.py --tier fast --list
python scripts/local_ci_check.py --tier fast
python scripts/local_ci_check.py --tier main --list
python scripts/local_ci_check.py --tier main
python scripts/check_secrets.py
python scripts/test_accounting_offline.py <离线用例清单> -p scripts.qa_no_skip -q --junitxml=<RUN>/fix16/offline.xml
~~~

- 对比实际执行项，包含 Python 3.11、Ruff 检查与格式、Bandit、格式、Lint、TypeScript、文档、迁移幂等及 SQL 卫生、前端全量单测、新构建与该产物预算、Vercel 本地契约、E2E 工具契约。主流程提前退出时补做未运行项，解决原因后仍须重跑原入口。构建失败不得检查旧 dist 冒充本次预算结果。保留 `npm run docs:check`、`npm test`、`npm run build`、`npm run test:frontend-budget` 的单项证据或主流程相应日志。
- 从 `B/fix09/offline-locked.xml、release-gate-tests.xml、A/backend.xml、C/final/backend-core.xml` 抽取用例名，按当前仓库重建去重集合，加入全部新增、变更及受影响的套件。下段为文件名清单，执行时补 `nexus_backend/tests/` 前缀。按独立报告分组可节省重复运行。跨库参数先列 node ID，SQLite 在离线组，PG 在两库组，整体验证每个参数都运行，不能一律跳过。

~~~text
test_fix01_bank_account_auth.py test_fix02_excel_sheets_headers.py test_fix03_writeoff_search_and_fees.py
test_fix10_bank_dedup_auth.py test_fix11_excel_mapping_safety.py test_fix13_monthly_six_columns.py test_fix15_gates_and_reconcile.py
test_stage12_import_wizard.py test_stage12_import_wizard_api.py test_t60_bank_recheck.py test_t117_excel_mapping.py
test_t116_t122_stage2.py test_t123_year_end_cycle.py test_stage17_monthly_workbench.py test_opt07_writeoff_workspace.py
test_tax06_fees.py test_task_read_deadline.py test_write_scope_baseline.py test_five_ops.py
test_akr_access.py test_akr_cost.py test_akr_continuity.py test_akr_handoff.py
test_t128_t137_stage45.py test_playwright_shard_manifest.py test_f4_taxi_pilot_kit.py test_t115_secrets_fast.py
test_plt00_release_gate.py test_release_gate.py
~~~

- 确认既有四项后端失败继续通过，涵盖规费部分／全部核销、退款后重开、数据库等待不超预算和 Agent 企业写范围。验证未签迁移被发布门禁拒绝。拒绝符合预期只能说明门禁正常。

### 16.3　PG16、PG17、五企连续两期

- 各版为本轮创建新回环实例。检查真实服务器大版本、数据目录归属、端口、专用临时库名与 app/worker 角色。先用仓库既有 AK05 本地流程准备并迁移，隔离运行器只消费新配置。管理员限建库和夹具，业务验证走受限账号。不得接管、清空或迁移任何原有库。N 分别取 16、17。

~~~text
python scripts/a1_postgres_upgrade_check.py --admin-config <N版专用管理配置> --major <N> --out <RUN>/fix16/upgrade-<N>.json
python scripts/test_accounting_postgres_isolated.py --config <N版隔离配置> <PG用例清单> -p scripts.qa_no_skip -q --junitxml=<RUN>/fix16/pg<N>.xml
~~~

- 保留 A1 默认基线与断言。独立验证空库逐条安装、标准升级、真实历史链构成的合成 PG 392 和 SQLite 293 至当前最新版本、二次执行无新增、历史记录及权限保留。不要把 A1 默认前置条件直接套到 392。仅在本轮另建的合成夹具中模拟校验不一致，验证升级拒绝，禁止修改历史 SQL、实际 checksum 或现有库。独立保存具体报告，不能只引用已消失的进程输出。
- 按 `B/fix09/pg16-core.xml、pg17-core.xml`、`C/final/pg16-suite.xml、pg17-suite.xml` 和 A 的 core、monthly 两组做并集。下列每个短名拼为 `nexus_backend/tests/test_<短名>_postgres.py`。另加 `test_stage17_monthly_workbench.py` 的实际 PG 参数、FIX10–15 所有新增双库用例，保留 `63c5e2f7` 涉及的共享 PG 测试，各按其专用夹具单独跑。

~~~text
desk_book_choices fix03_tplus review_boundary t108_login t19_review_progress t60_bank_recheck
t94d_staffing t95r_kernel_recovery stage12_import_wizard opt07_subject_aliases opt06_review_delegation
opt02_ctrl01_writeoff stage17_monthly fix07_year_end akr_access akr_cost akr_continuity
~~~

- 为 SQLite、PG16、PG17 分别设本轮私有的 `FIX07_REPORT_DIR`，按实际测试用到的后缀分别收集三份跨年表和差异。给本轮进程设置 `OPT15_PG16_CONFIG`、`OPT15_PG17_CONFIG`，用专属新库运行 `python -m pytest nexus_backend/tests/test_opt15_pilot_dual_period.py::test_opt15_five_companies_five_roles_two_periods_pg -p scripts.qa_no_skip -q --junitxml=<RUN>/fix16/opt15.xml`。两版分别核对真实版本及用例。另验 `test_five_ops.py` 的同一组五人跨五企两期，勿以每家公司另建五人替代。

### 16.4　浏览器专项与四分片

先跑旧失败及本轮定向组，再串行执行普通全集四片。仅用本机隔离 Vite、API 和合成库，清除本轮子进程的过滤条件，核对 `E2E_CORE_ACCEPTANCE、E2E_TASK_ACCEPTANCE`、项目和 reporter。清单时不要设置 JSON 输出文件变量。确认没有第二套重负载浏览器或竞争服务。

~~~text
npm run test:e2e -- e2e/stage9-bank-import.spec.ts e2e/stage12-chinese-import.spec.ts e2e/fix12-writeoff-item301.spec.ts e2e/opt07-writeoff-todo.spec.ts
npm run test:e2e -- e2e/stage17-monthly.spec.ts e2e/plt03-monthly-return.spec.ts e2e/fix14-asset-draft-guard.spec.ts e2e/fix05-asset-command.spec.ts e2e/t07-desk.spec.ts
npm run test:e2e -- e2e/plt04-fee-variances.spec.ts e2e/tax01-pilot.spec.ts e2e/navigation-rail.spec.ts e2e/finance-navigation-scope.spec.ts e2e/imp04-mobile.spec.ts
npm run test:e2e -- --config playwright.desk.config.ts e2e/t44-sources.pw.ts e2e/t58-work-observations.pw.ts
python scripts/check_playwright_shards.py --shards 4 --out <RUN>/fix16/shards-list.json
npm run test:e2e -- --shard=<i>/4 --workers=1 --reporter=line,json --output=<RUN>/fix16/pw-<i>
~~~

- 最后一行按 **3 → 1 → 2 → 4** 实际执行四次，逐次将 `PLAYWRIGHT_JSON_OUTPUT_FILE` 设为当前片的绝对路径 `<RUN>/fix16/pw-<i>.json`，捕获该子进程真实退出码和输出，原报告只读封存。每片结束核对目录、无残留后继续。即使一片红也继续收集其他片的独立证据。单片重试保留初败。
- 运行 `python scripts/check_playwright_shards.py --shards 4 --verify-manifest <RUN>/fix16/shards-list.json --candidate <实测候选指纹> --report 1=<报告1>:<退出码1> --report 2=<报告2>:<退出码2> --report 3=<报告3>:<退出码3> --report 4=<报告4>:<退出码4> --out <RUN>/fix16/shards-verify.json`。按 15C 实现的真实采集/伴随文件接口补齐参数。禁止删 --candidate 求通过。完整校验应证明当前分母、实际唯一数一致，四片均非空，零漏重、零失败、零跳过、零未执行、零错片。重试才过单列，调查原因并做无重试验证。
- 785、787 均为历史清单，按本轮重算。专项与普通全集取并集时去重。岗位专用配置及下节 T81 各自单列。不能以“预计需要很久”结束任务。

### 16.5　五岗独立登录、下载与完整 P01

先读 `scripts/p01_local_recovery_env.py`、`scripts/p01_recovery_gate.py`、`nexus_backend/tests/p02_browser_server.py`、`scripts/t81_browser_gate.cjs`、`scripts/t108_browser_trial.cjs`、`scripts/t81_downloads.py`。仅用本机已校验的 GoTrue 资产。Linux/WSL 在数据库主机执行 prepare、bootstrap、status、stop。按实际操作系统转换私有路径，核查端口未占用。每个 new-pair 取本次返回的 run_directory，不能复用旧目录。

~~~text
python scripts/p01_local_recovery_env.py prepare --directory <ENV> --runtime-base <本轮新运行目录> --gotrue-root <已校验本机身份资产>
python scripts/p01_local_recovery_env.py bootstrap --directory <ENV>
python scripts/p01_local_recovery_env.py new-pair --directory <ENV>
python scripts/p01_local_recovery_env.py bridge-start --directory <PAIR1>
~~~

**第一组只用于五岗。** 设置 `P01_CONFIG_DIR=<PAIR1>`。HOST 必须是本轮项目 tmp_test 下尚未存在的新路径。先启动 API，等 `ready.json`。另一个进程设置 `E2E_LOCAL_ISOLATION=1` 和 `ACCOUNTING_API_PROXY=http://127.0.0.1:18100` 后启动前端，确认两端就绪。后两条严格传同一个 HOST 路径，先浏览器成功生成交付文件再校验。不得丢位置参数。

~~~text
python nexus_backend/tests/p02_browser_server.py --config <PAIR1>/pg17-recovery_source.json --out <HOST> --t81 --trial
node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 18180 --strictPort
node scripts/t81_browser_gate.cjs <HOST> --trial
python scripts/t81_downloads.py <HOST>
~~~

- 五个独立身份、独立会话、五家十本账套。真实本机身份与 API，禁改角色冒充登录、禁模拟业务成功响应。1400 与 390 均验 D 银行上传和交接、B 核销与制单及退补、C 税务差异、E 当前版本独立复核、A 授权领取及归档。补齐脚本未覆盖的专项。逐项核对原件、切换企业、撤权、关联版本、重复领取、未知回执、替岗与离岗。核实 bank-jobs、cash、months、pickup、statements、archives、absence 真实到达。做五岗 × 两端结果表，附脱敏证据和下载内容核对。前半截桌面通过不能代表整条链通过。
- 按脚本停止本轮 API、前端和第一组桥，执行 `bridge-stop --directory <PAIR1>`。重跑五岗要换新数据和新 HOST。第二组必须是全新的空恢复目标。

~~~text
python scripts/p01_local_recovery_env.py new-pair --directory <ENV>
python scripts/p01_local_recovery_env.py bridge-start --directory <PAIR2>
python scripts/p01_recovery_gate.py --all --config-dir <PAIR2> --out <本轮新恢复输出目录> --phase-timeout 3600
python scripts/p01_local_recovery_env.py bridge-stop --directory <PAIR2>
python scripts/p01_local_recovery_env.py stop --directory <ENV>
python scripts/p01_local_recovery_env.py status --directory <ENV>
~~~

- **完整恢复必须通过正式入口。** `regression、joint、identity` 三阶段均有有效执行、相同候选与冻结配置，零失败、零跳过。逐版核 PG16 与 17 源和目标不同、真实归档和还原、迁移与原件摘要、身份/MFA/撤权、受限业务读取、跨户拒绝、冻结期间拒写，核清未决事项后正常办完一笔。保留原始 JUnit、各阶段与每版记录、摘要和计数一致性证明。原生 WSL 演练、补跑两条身份测试、仅恢复成功摘要均不能替代。记录实际耗时和恢复到的数据点，不承诺生产 RPO/RTO。
- 任一步失败仍须清点并停止本轮拥有的资源。环境可修则修复后换全新源目标重跑完整入口。不得复用已写入的恢复目标。

## 交付与停点

交接固定为 `RUN/HANDOFF.md`，用相对路径链接本轮真实证据，逐条检测存在性和报告内容。交接首行给本机绝对路径。用户只需发起一次任务，持续执行到本轮所有可完成项结束。确有阻断也要交接，不擅自进入后续路线。

1. **候选清单**　起止 HEAD、工作树、索引、拟交付副本、构建和迁移指纹，改动归属和外部变化，受保护文件核查结果。
2. **逐包结果**　七行状态表，按旧反例和新增反例列测试名、初次失败、实际修改、复验数字及未覆盖边界。区分本轮修复、原已具备、实测失败、受阻、未执行。把旧五个浏览器失败、T81 断点和 P01 三阶段单列。
3. **同候选矩阵**　按命令给分母、执行、通过、失败、跳过、重试、退出码、耗时、运行环境、证据路径。附三库跨年对照、两期五人五企、五岗双端、四片及 P01 的实际结果。检查报告相互指向相同候选，禁止旧日志冒充新结果。
4. **剩余事项**　按 P0/P1 给影响、责任岗位、最小解阻步骤。独立迁移审批按实际文件重列，原清单为 PG 393–402、SQLite 294–299。T47/T65、真实样表、双轨、T+ 互认、模型和外部渠道单列。实测耗时区分系统等待与人工动作，不承诺节省人数或直通比例。
5. **独立复验入口**　给 Codex 可直接运行的本机命令、实际测试文件、参数说明、脱敏前置条件和首错定位。最终分别报告“本机工程验收”“拟交付内容验证”“真实试点及发布授权”。任一必要门禁失败、遗漏、候选漂移未解决或只有清单，均不能写整批通过。即使本机全绿，也保持待审，停止于本机交接。
