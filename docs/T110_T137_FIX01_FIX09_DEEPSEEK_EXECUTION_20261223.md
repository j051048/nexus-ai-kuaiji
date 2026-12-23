<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文为 2026-12-23 固定的修复委派书。用户指定本版时按下文执行。本文不证明任何修复、现场验收或发布审批已经完成。参见[当前状态](CURRENT_STATUS.md)及[当前验收](CURRENT_ACCEPTANCE.md)。

# 衡账共享财务中心 · FIX01–FIX09 集中修复执行单

## 直接给 DeepSeek 的总指令

你是这九包的实施负责人。先完整读本文件，再查当前代码与证据，随即实施。一次委派，持续完成调查、失败测试、最小修复、逐包回归、同一候选综合验证和交接。只做 FIX01–FIX09。用户有新要求时以新要求为准，叫停即停。不要在写完计划、修好第一包、测试刚启动或等用户回复“继续”时交卷。最后由 Codex 独立复验。

**业务目标**　出纳导入流水不会重复，核算会计能找到每一笔应收，财务主管能依据五家单位的实际证据判断月结进度。正式账务要能由上期期末逐分追到下期期初。每张正式对外交接凭证均须当前版本独立复核并由有权人导出。使用原系统的业务数据与客户 T+ 正式账分工不变。只在合成演练中验证内部过账能力。

**执行顺序**　开工先记录原始失败与分片基线。默认顺序为 FIX01 → 02 → 03 → 04 → 05 → 06 → 07 → 08 → 09。FIX08 先完成验收工具修复和小规模自证，FIX09 冻结后在同一候选实际执行 FIX08 的全部门禁。不能在冻结前跑完浏览器，再改了代码或测试还沿用旧结果。

| 批次 | 必要依赖 | 收口条件 |
|---|---|---|
| FIX01–02 | 共用导入向导，串行处理预览、映射和确认契约 | A–C 三类反例转绿，两库授权行为一致 |
| FIX03–04 | FIX03 人工核销可独立先做，FIX04 联调依赖 01–03 | D、E 转绿，按单位、账套和期间逐笔可达 |
| FIX05–06 | 可独立推进，导航最终返回依赖 04 | F、G 转绿，四项历史失败逐条有判定 |
| FIX07 | 现有正式账务链，联验 03、04、06 | 13 个月有正式账务及独立对照，异常月份可定位 |
| FIX08–09 | 工具反例可先做，最终执行依赖所有交付修改完成 | 测试清单对得上执行结果，拟交付字节、PG、五岗、恢复与独立审批状态分开出证 |

### 工作边界与中断恢复

1. 在实际主项目根目录工作，先读适用的 AGENTS.md 和[原任务书](T110_T137_DEEPSEEK_EXECUTION_20261222.md)相应条目。核对 `git rev-parse --show-toplevel`、`git rev-parse HEAD`、`git status --short --branch`、`git diff --stat`、`git diff --cached --stat`，记录未跟踪文件及待改文件的起始摘要。以当前磁盘内容增量修改。禁止覆盖、回退、格式化其他智能体改动，禁止 reset、clean、stash、切分支、清空暂存区、停止别人的进程。遇同文件并发改动，重读再合并，冲突仅暂停受影响部分。
2. **不暂存、不提交、不推送、不发 PR、不触发远端 CI、不访问现站、不部署、不操作现有库或服务。** 仅用新建的本机隔离 SQLite、PG16、PG17、身份服务、私有测试原件目录和合成数据。禁用外发，不连接真实模型、通知、OA、银行、税局、T+ 或其他外部服务。不得搜寻、读取、上传或拷贝历史客户真账、真实凭据和原件。T47、T65 等资料与单独授权。FIX10–12、真人试用、真实客户双轨、生产容量及建站均不在本轮。
3. 保留服务端逐单授权、企业与账套隔离、正式与演练隔离、制审分离、复核后授权导出、下载时再鉴权、冻结与锁期。A 档案员、B 核算会计、C 税务会计、D 出纳、E 财务主管五个独立身份。F 仅作另行授权的临时替岗。角色名不授予操作权，禁止共享会话、自审、管理员代办或自动放行。AI 只能依既有政策提供建议和草稿。结果未知先核实，严禁自动重发、重复计费或重复入账。
4. 禁改历史 SQL、checksum、已执行迁移、原审批登记及 `deploy/release/migration-review.json`。不代签、不改审批准入规则。先查现有表、约束、幂等键与迁移工具。确有不可替代的持久化缺口才增加新编号的前向迁移，重查并行编号，双库兼容、权限、旧数据、升级、防重与前向修复方案必须齐全。只应用于本轮临时库，新条目独立列待审。不得批量修整换行或直接修改历史业务数据。
5. 建立已被 Git 忽略的专属 `tmp_test/t110_t137_fix/<run-id>/`，下文记作 `RUN`。检查路径、盘符空间、端口及进程归属。写 `progress.md`、`manifest.json`，按包存证。记录本轮启动的资源，结束只停止自己的服务。私有配置、DSN、令牌、登录态、原始会话、未脱敏截图及私有夹具不得进入交接包。每包结束、长跑开始和中断时写明已经验证、正在运行的任务和日志、下一步及具体恢复命令。恢复时先检查进程和结果，不能重复启动长跑。
6. 每包执行“核对代码与旧断言 → 新增或复跑最小失败测试 → 保存红灯 → 最小修复 → 原命令转绿 → 相邻业务和反向验证”。先断言旧代码的错误行为会被测试捕获，再改产品。依赖、收集、启动或参数错误不算业务红灯。若当前已修复，保留正常对照并证明旧反例不再成立，不人为还原或造红。纯验收缺口先添加能识别空结果、假证据、错误状态的测试。禁止删断言、宽松匹配、改预算、延时刷绿、加豁免、跳过必跑项或扩大连接池。
7. 本轮可执行下文指定的本地专项、四个浏览器分片、五岗、隔离 PG 和联合恢复。**不恢复此前单独叫停的后端全仓 pytest 长跑**。若组合命令夹带超范围步骤，拆成等价的已授权步骤并记录差异。缺少本机资源时先排查可用的本地工具、合法配置和隔离替代，依然受阻时登记依赖与解阻步骤，继续无依赖包。结束前重查阻断，不能用其他库、SQLite、假身份或旧日志顶替。

### 独立验收基线

- 先查 `tmp_test/t110_t137/codex-verify-1223-a/AUDIT.md` 与同目录 `red2.xml`、`red2.log`、`offline.xml`、`extra.xml`、`team.xml`、`pg16-core.xml`、`pg17-core.xml`、`pg16-pilot.xml`、`pg17-pilot.xml`、`pw2.log` 至 `pw4.log`。两份旧交接在 `tmp_test/t110_t137/20261222-deepseek-01/HANDOFF.md` 与 `tmp_test/t110_t137/20261223-ag-01/HANDOFF.md`。均为只读线索。临时目录缺失时照下述合成条件重建，不依赖客户文件，也不把旧日志打包成新证据。
- 原验收 HEAD `01dc2d481c47a9dc7a20ed683f1e32858fbbf5ec`，工作区 44 项待处理。工作树源码 3,668 文件 `22db1c062a4d0d26806d78ef2f84fe449b0fb1fa8be7160dd9fd5bcabac0c899`，迁移清单 687 文件 `02f77d330e65f50c9d0162b0407a7a0b5480fd8b935b9dd618de492d79d674ce`。如现状不同，先列差异并重建基线，不回退。
- 编排本执行单时主目录已从上面的提交前进到 `4438b8b763b22de65cccbf5457aa66968b33b31a`，原 44 项已纳入该提交。复算工作树源码与迁移指纹仍与上行相同。Git 索引与工作树的实质差异 0，纯换行差异 308 处，其中 SQL 124 份。启动时以当时实际 HEAD、代码与权限为准，禁止重复套用旧补丁。
- 历史分组结果为离线 306 通过、4 失败，PG16 和 PG17 各 32 通过，前端专项 15 通过，浏览器专项 55 通过。按执行次数共 444 次，440 通过、4 失败。只用于找回原有覆盖。本次必须从实际 XML、JSON 和进程退出码统计，不能硬编码数量。
- 下文 `app/`、`tests/` 分别指 `nexus_backend/app/`、`nexus_backend/tests/`。相应文件改名时先检索位置。沿用现有组件、服务、策略、路由、日志和命令行入口，避免复制第二套系统。

## FIX01　银行账户确认、映射授权和流水防重

**先读**　`app/import_wizard/service.py` 的 `profiles、_resolve_bank_account、_rows、preview、confirm`、`app/writeoff/bank_formats.py`、现有银行账户档案和来源防重键、`src/ChineseImportWizard.tsx`、`tests/test_t117_excel_mapping.py`、`test_stage12_import_wizard*`、`test_t60_bank_recheck*`。先画清账户、映射版本、预览记录、流水唯一键和授权主体的关系。

**先红**

- A。同企业10月以 `statement` 分别保存合成账户 `111111118888` 和 `222222228888` 的映射，流水号为 S0、S1。11月同一份文件只有 `S2,2026-11-03,合成,测试,12.00,` 一行，表头按编号、日期、摘要、对方、收入、支出。使用有两月权限的用户先以 `****8888` 预览并确认，再用第一张卡完整号码重导。原 SQLite、PG17 均得到两条来源。新测试须先证明歧义不得确认，再明确选卡后由完整账号重导只能保留一条。
- B。另建仅有11月编辑权的用户，直接访问10月应被拒。原 SQLite 查11月映射仍返回两份旧配置和 `reused_from_book_id`，PG17 返回零份。分别覆盖同公司跨账套、不同公司同尾号、不同中心、演练与正式、预览后撤权和切换账户。验证无旧标识、旧模板内容或可推断的未授权信息。

**实施与绿灯**

- 掩码只用于展示。复用已有稳定账户或授权映射 ID，服务端核实归属、版本和实际账户。掩码匹配零个或多个时要求重新确认，禁止把掩码写入唯一键，禁止默认首项。保留首次无历史配置时合法导入和唯一映射的便利性。前端不得因恢复账户身份而获得未授权原号。
- 复用已授权同企业模板时区分企业共享模板和账套私有记录。解析、预览、确认、重新导入都使用相同的授权与身份解析。提交时重新核对来源文件摘要、账套、月份、模板版本、账户及权限。已保存的旧歧义预览不得绕过新规则。
- 文件、既有接口和并发重放使用统一业务键并在事务内防重。两个会话同时确认、响应丢失后重查、同号更正、不同账户合法同号分别验证。原始流水号相同但内容不同须转差异核对，不能吞掉更正，也不能仅凭日期、金额和对方认定重复。比对来源数、净额、后续单据、草稿和审计。旧歧义数据仅在合成库生成待核清单，禁止自动删并。

## FIX02　Excel 表头、明细、工作表和列映射

**先读**　`app/import_wizard/parser.py` 的 `_locate_header_index、_table、parse_xlsx、parse_file、convert_row`，沿用 FIX01 的预览确认契约、`src/ChineseImportWizard.tsx` 及 `src/bank-file.ts`。检查 UI、上传与确认能否传递工作表，不能只给解析函数补参数。

**先红 C**　用 `test_t117_excel_mapping.py` 的合成工作簿构造器。首行是交易编号、交易日期、摘要、交易对方、收入金额、支出金额。A001 收入 100 元，A002 收入 200 元。普通表和 A1:F1 合并标题各为正常对照。补以下反例。

1. 正常首行表头，E2:F2 合并第一笔收支明细。分别放一笔及两笔，验证首笔不会被当作表头而绕过限制。
2. 正式表头前放等宽六列说明“抬头、分行、币种、账户、起始、截止”。正式表头不可变成交易行。
3. A1:F1 大标题，E2:F2 合并为发生额，第三行再列收入、支出。另测前四列纵向合并。子标题不得成为空编号交易。
4. 同簿两份候选流水表、重复标题、0–6 行说明、错扩展名、前导零、日期序号、中文负号或括号负数、两列同时有值、公式和超限文件。

**实施与绿灯**　先确定候选表头和数据行边界，再检查合并范围。保留原文件、工作表、行列、原值和摘要。无法唯一识别时由用户预览确认，收支方向不清不得入库。显示可理解的原行列和修正方法。多表必须能在页面选择、返回重选、预览到确认保持一致，换表使旧预览失效。列名或顺序变化不能静默套用旧映射。保留资源限制，绝不执行宏、外链和公式。对无安全解析支持的旧格式明确拒绝并提供转换说明。两条正常数据确认结果为 2 笔、收入 30,000 分、支出 0 分。拒绝案例不得产生可办理的错误流水。两端完成选表、纠错重导、复用映射及防重。

## FIX03　核销完整检索与应收、退款稳定性

**先读**　`app/writeoff/service.py` 的 `_open_items`、概览、建议、分摊、确认和冲回，`app/tax/fees.py`，`src/WriteoffWorkbench.tsx`、`src/writeoff-helpers.ts`，`test_opt02_ctrl01_writeoff*`、`test_opt07_writeoff*`、`test_tax06_fees.py`。查固定 300 行上限如何影响展示、计数和合法候选。

**先红**

- D。账套内先建 300 笔较早的甲客户应收，第 301 笔为次日乙客户 950 元。验服务概览、按 ID 读取、按客户搜索及人工分摊。原概览为 300，前端找不到第 301 笔。扩到跨两页同时间戳、恰好 300、零项、已撤权和他企同号。
- 原红项 `test_fee_receivable_partial_and_full_bank_allocations`、`test_fee_refund_uses_expense_bank_and_reopens_receivable`。用可控时钟让三笔同期间应收同一时间创建。原来已结 90 元项可能排在第三，第一项为未结 85 元。先直接按应收 ID 检查分摊、台账、余额、退款后重开和冲回，区分错账、无序和断言选错对象。

**实施与绿灯**　服务端按同一授权过滤集返回准确总数、稳定分页与精确检索，排序有唯一键兜底。候选、已选择项跨页按 ID 与版本安全取回。不可删除上限后整库下发，不得用前端当前页推断全量余额。切换账套、筛选或撤权时清理不可用选择并重验。页面应能检索乙、查看来源、人工分摊并按权限办完，再验证余款和总数。保留明确排序契约，金额与状态断言绑定业务 ID，不准改为“任意一行已结”。补 1,130 元拆 800+330、700+430 合核、部分核销、退款、跨期、超额一分、旧版本和并发确认。重复确认不得重复分摊。

## FIX04　五类应收资料与五家单位月结进度

**先读**　`app/monthly/workbench.py` 的 `list、_facts、_row`，`app/monthly/batch.py`、`app/service_plans/service.py`、`app/fsc/evidence.py`、`app/delivery/monthly_package.py`，`src/monthly-stage-guide.ts`、`MonthlyClientWorkbench.tsx`、`useMonthlyData.ts`、`monthly-helpers.ts`、`ServicePlanMaterials.tsx`、`ImportCenter.tsx`。先扩展 `monthly-stage-guide.test.ts`、`test_stage17_monthly_workbench.py`、`test_stage17_monthly_postgres.py` 和 `test_t116_t122_stage2.py`。

**先红 E**　分别用前端纯函数、后端实际状态和浏览器验证下列互相矛盾的输入。若某组合被后端禁止，记录拒绝证据并保留前端防御测试。

| 合成状态 | 修复后必须看到 |
|---|---|
| 一份来源，缺失数 0，`required_pending=1`，已提交但待验收 | 待核对，能进入该事项 |
| 有来源，业务待移交、待审、已审、已导出均为 0，无制单依据 | 不得推定凭证已备齐 |
| 期间已关，交付结果未知或缺归档依据 | 关账与交接、归档分别显示，缺证阶段不得完成 |
| 仅汇总权、未知分母、无权明细、确认为无业务 | 分别表达，未知不能算零或显示 100%，不附送原件权限 |

**实施与绿灯**

- 从现有来源配置和服务计划派生出管系统、泛微 OA、银行网银、税务数字账户、计提摊销底稿五组应收项。至少按单位、账套、月份、来源和适用的账户、模板版本区分。展示应收、已收待核、已核对、缺失、异常和经有权确认不适用。更正、撤回和旧版本失效后进度回退，补齐后刷新。不得重复建待办或修改原系统数据。
- 主管看单位行和资料、核销、凭证、税务、T+ 交接、归档六列。多账套可展开且显示账套名、期间。后端在授权范围内完整汇总，禁止合并单页账套冒充全集团。每格显示可核实的数量或状态，进入后见责任岗、截止日、依据与下一步。返回恢复单位、月份、筛选、滚动位置并刷新目标行。沿用批量预检，逐企呈现异常，禁止自动关账。
- 五企一屏同时摆出双银行缺一户、核销差一分、T+ 未知、已归档、一企多账套，并用第二个用户验证部分授权。测过期模板、同名异内容、补传复算、无业务月、撤权、快速切换、批量双击和错误重试。桌面表格和手机逐户明细都要实点进原事项。记录列表与汇总查询次数，防逐单位重复读取。

## FIX05　资产草稿保护、快捷搜索和全菜单直达

**先读**　`src/PeriodRegister.tsx`、`FinanceOperationsPanel.tsx`、`AgentCommandPalette.tsx`、`FinanceRail.tsx`、`finance-items.ts`、`workspace-route.ts`、`WorkspaceContextBar.tsx`、`ImportCenter.tsx`、`e2e/navigation-rail.spec.ts`、`scripts/t81_browser_gate.cjs`。优先复用既有脏表单保护、菜单定义、权限裁剪和选账机制。

**先红**

- F。打开资产卡片管理，填卡片名称、金额等，收起“购置验收与资产变动”再展开，原名称丢失。重新填写，切换资产变动，原来无提示。测切换账套、返回、关闭、保存失败、取消切换和明确放弃。
- G。主管在 `/workspace/workbench` 用 Ctrl+K 搜“凭证审核”，点击唯一“凭证审核 总账”，原页面停留原处，无选账或提示。分别用鼠标、Enter、手机菜单和同名侧栏，覆盖已有账套、未选、多账套、无权和旧响应。
- 检查 390 宽度选择器已挂载但不可见、重复“我的工作”、同页多个可编辑选账器。资产旧编号 `4-2、4-3、4-7` 与新编号、存货九项、相同面板连续跳转、刷新与返回分别测。

**实施与绿灯**　折叠保留输入，离开未保存内容先提示，取消留在原单，保存成功再解除保护。换用户、撤权时不残留旧数据，禁止将财务明文放到跨会话公共缓存。展示去重与命令执行分离。入口必须打开目标、明确提示选账后接续，或按权限解释不可办。禁静默无响应或自动换账。输出逐菜单表，含岗位、授权前提、目标页签、动作、目标数据、返回方式。资产 9 项、存货 9 项和其他可见菜单都要验实际表单或业务内容，不能只看 URL、弹窗、页面非空。库存仍来自原系统，仓库单据只定位对应导入核对。手机先展开导航再验证可见、准确的单位和月份。桌面 1366/1440、手机 390、键盘与 200% 放大可操作，现有功能名称、权限、构建预算保留。

## FIX06　Agent 写事务与后端四项红灯

**先读**　`app/agent_runtime/memory.py` 的 `propose、decide`，`app/agent_runtime/store.py` 的 `start、command`，`app/accounting/database.py`、`app/accounting/time_budget.py`、`test_write_scope_baseline.py`、`test_task_read_deadline.py` 和 `test_akr_*`。先原样跑第 1 组命令保存失败。两项应收问题归 FIX03，本包负责四项合并复验，避免重复改同一文件。

- **写事务范围**　原检查明确列出上述四处。先补公司 A、B 的有权、无权、伪造目标、同名账套、已撤权、旧版本、重复命令、并发取消与接续测试。在运行记录、模板、账套或受控目标上确定真实所属公司。按现有 `transaction` 契约显式传入 actor、写入范围及必要的公司 ID。不能信任请求传入的归属。如果需要先读，取得写锁后重新检查企业、权限、目标状态、版本及关联关系，防止读写间撤权。保留合理的公司级只读调查入口。禁止简单加 `write_scope="global"` 消警、跳过检查或套系统身份。
- **断言实际副作用**　确认失败后无越权业务写入、无新增有效模板、不重复建运行实例、不重复消费 attempt 或费用。合法拒绝审计按原规则留痕。复验受限用户、worker、独立审批与撤权。写锁范围不能替代业务鉴权和 PG RLS。
- **截止时间**　原边界 `0.10000000000582077 > 0.1`。用受控单调时钟覆盖固定起点、大时钟基值、刚好到期、已过期、嵌套预算、异常退出恢复和调用者更短预算。先确认是测试精度还是产品超支。用整数时间单位、可精确表示的固定输入和严格上下界验证实际剩余预算。不得扩大 100ms 预算、调大连接池、sleep 或靠重复运行消除失败。过期零借连，退出后池默认设置不变。

## FIX07　连续 12 个月加跨年首月的正式账务验证

**先读**　`tests/test_t123_year_end_cycle.py`，`test_c01_period_bridge.py` 中 `prepare_bridge` 与差一分拒绝用例，`test_fsc13_closing_authority.py、test_b04_pilot.py、test_qs02_range_consistency.py、test_t04_range.py`。不要混淆同名的 `e2e/t123-foundation.spec.ts`，后者测基础设置。

**先红**　原 13 个月循环结束只有 13 张已批准草稿，正式凭证、正式分录、期间锁和承接桥均为零。保留原有防重、重复开期和对照企业断言，先加按企业、账套、期间、来源关联的真实业务结果断言，证明现状不能满足。不得以直接插入正式凭证、修改状态、伪造锁或把本月输入公式重复算一次通过。

**执行**

1. 使用本机合成企业甲及同号对照企业乙，2026-01 至 2027-01。固定一份独立期望账表与凭证样本，包含有余额期初、收付、应收跨月部分核销、费用或计提、至少一项辅助核算、损益和跨年未结项。按业务样本独立列出预期借贷、余额和结转值。对照企业的余额和权限作为隔离断言。
2. 通过服务或 API 走正式业务规则。按已有依赖使用 `app/posting/service.py` 的 `bind_opening`、制单及独立复核后的 `post_draft`，内部结转权限下走 `app/periodic/service.py` 的 `generate_closing → approve → post`。外部 T+ 为权威时另测拒绝内部重复结转。不得改变客户现行模式。
3. 使用 `app/reports/service.py` 出表、校验和独立复核，`app/b04_close/service.py` 依次 `preflight → review → lock → publish`。如重算改变来源，应重新取数和复核。次月冻结期初，按 `app/subledger/period_bridge.py` 的 `create_bridge` 真实承接未结明细。无未结项时明确不适用原因，不能为凑行数造桥。旧关账状态或交接包不替代正式期间锁。
4. 逐月查询 `vouchers、voucher_lines、internal_period_locks、subledger_period_bridges` 及报表版本与业务关联，核对 `trial_balance、account_ledger、aux_ledger` 和区间查询。校验每张借贷平衡、总账与明细及辅助账一致、分科目期末承接次月期初、损益结转前后、三表勾稽、现金流未分类及跨年年初口径。1 月本年累计须按规则重置，余额类依规定承接。每条差异能回到来源、凭证和版本。
5. 另建故障夹具。注入次月期初差 1 分、缺前期锁、旧版本审批、未核分类、重复执行、同人制审、跨户、撤权、锁期后写入。拒绝时指出首个异常月份和科目，不得留下半套期初或重复凭证。通过合法业务重做后可以继续。重复执行按既有契约幂等返回或明确拒绝，总数和金额不变。

**绿灯**　SQLite、PG16、PG17 各有 13 个月的结果清单及对照企业拒绝证据。输出 `year-check.csv` 和 `year-differences.json`，分库记录月份、正式凭证及分录数、借贷发生、期初期末、辅助余额、报表版本、锁期、承接、重放增量和差异。每月有设计的业务，不能靠全零通过。单列故障样本和正常样本。若现有正式链确有缺陷，先补针对该断点的最小失败测试再修复，不擅自编造会计政策。

## FIX08　校正假通过，证明每项测试实际执行

### 8.1 试点门禁

先看 `tests/test_t128_t137_stage45.py`、`test_f4_taxi_pilot_kit.py`、`scripts/f4_pilot_gate.py`。原用例传不支持的 `--out`，参数解析失败也会返回 2，原断言 `out.exists() or proc.returncode != 0` 错把它算成业务拦截。

- 修复前先证明错误命令、空输出、非 JSON、错误 schema、意外异常和无关拒绝原因均不能算验收通过。实际入口向 stdout 写 JSON。按脚本参数传入全套本机合成文件，捕获 stdout、stderr、退出码并验证契约。`blocked` 对应 2，`evaluated` 对应 0，后者只说明执行了评估，仍须核对具体判定及依据。区分输入无效、资料不足、已评估但不允许切换。不要给错误命令补假报告。
- 先建可正确评估的合成对照，然后一次只改变一个因素，分别缺一期、缺一家、无配对基线、仅成功样本、漏记返工、缺独立复核、同人签认、缺合格替岗、未解释差额一分。断言真实的阻断环节、原因及不可切换结果，不能全部被同一个空模板提前拦截。若原 F4 的范围只含首企，复用现有阶段清单补独立的扩面判定，不能把首企结论外推五家。保留未授权时真实审批和发布拒绝，合成输入绝不写入真人签认表。

### 8.2 浏览器与快检

- `scripts/check_playwright_shards.py` 旧逻辑只做 `--list`，`summarize([], [], [0,0,0,0])` 会错误成功。扩展现有脚本与 `tests/test_playwright_shard_manifest.py`，保留原清单用途，增加实际运行报告验证。先构造空全集、空必跑分片、仅清单、重复、漏项、错分片、跨候选、失败退出、半截 JSON、无结果、跳过和重试后通过。至少一套完整正确对照。确认本机与原 CI 可复用同一校验，不触发远端。
- 使用相同配置、项目和过滤条件采集预期集合。对照每片原始报告的 `tests[].results[]`、实际状态、退出码、全局错误和候选清单。按项目、相对路径、完整标题、稳定用例标识和必要的参数区分同名测试，重试按 attempt 单列。缺任何一片、空集、未执行、未解释的跳过、意外失败均不得全绿。重试通过标记偶发，保留首次失败，不能按多次成功累计。
- 原 783 仅作旧清单线索。新增用例后重新计算分母。普通浏览器、岗位专用配置、T81 独立登录三类分开计数。常规浏览器专项若已包含在分片，汇总不能冒充额外唯一覆盖。`scripts/check_secrets.py` 的 `.tmp` 优化需补已跟踪和未跟踪的应检文件反例，仅用合成标记，不读取真实密钥。保留既有耗时优化，不漏应检项。

## FIX09　冻结拟交付内容、全门禁复验和审批准备

**最后一个修改完成后再冻结。** 输出工作树、索引、拟交付副本三套清单的对应关系。拟交付字节可核验时优先在隔离副本上完成终验。如因仓库元数据、依赖、沙箱等原因只能测试工作树，明确写“工作树已测，拟交付副本未完整验证”，保留交付阻断。不得复制真实配置、伪造 Git 历史、暂存文件或改写脚本绕开候选校验。

1. 复用 `scripts/release_candidate.py`、`scripts/pilot_candidate.py` 和 `scripts/release_gate.py`。检查未跟踪依赖、二进制、脚本、配置、测试和文档。上轮较新的拟交付指纹为源码 `aafaa9b7…`、迁移 `30efd151…`，相对工作树 308 个文件只有换行不同，含 124 个 SQL。较早副本还缺 T123 后续修改。重新逐文件按原始字节和规范化行尾分别比较，规范化仅作诊断。任何实质差异逐份说明，不得用换行解释未核清内容。
2. 每个长跑前后重算当前被测内容指纹，记录源码、迁移、前端构建、命令、环境、起止时间、退出码和原始结果路径。发现候选漂移，保留原始结果，定位发生变化的文件并重新冻结。新候选重跑所有必需项。不得拿前一轮通过数字替换当前失败，不能把不同字节的工作树和交付副本拼成同一候选。
3. 按下节复跑离线、前端、四片、PG16/17、五岗两端和 P01。PG 每版独立新库，覆盖空库逐条安装、仓库标准升级、待审区间前的旧库升级及已登记字节不一致时拒绝。用受限应用与 worker 角色验证，不使用库主证明 RLS。用合成旧库验证校验差异，禁止碰历史文件原件或现有数据库。
4. 旧审批基线为 `pending_human_review`，待审 PG 393–402、SQLite 294–299 共 16 份，687 为当时迁移清单总文件数。按新清单重核编号、实际文件、摘要和最高版本。输出逐项影响、默认值、权限、回填、锁及停办风险、兼容范围、前向修复、恢复条件、验证证据、审批人和有效期待确认项。配置拒绝未签版本应当通过反向测试。独立审批、上线授权和客户试用另行决定。

## 复跑步骤和最小命令集

从仓库根目录执行。此处命令为行动入口，先确认本机解释器、脚本参数与测试用例是否有更新。Windows 优先使用项目 `.venv/Scripts/python.exe` 与 `npm.cmd`。将尖括号替换为本轮实际路径或参数，不能原样交给 shell。每组独立保存标准输出、错误、退出码、JUnit 或 JSON、首错与耗时。先保存原始失败，再使用新输出目录复跑。下列文件清单仅为起点，必须加入本轮新增与实际影响到的测试。

### 1　开工基线和本地回归

先在未改的候选上记录原四个红项及相关断言，单项定向复现无需每次跑全组。若不能稳定重现，加入前文同时间戳或固定时钟样本。修复完成再原命令复验。以下每条的输出文件均须放入独立的轮次目录。

~~~text
python -c "import json; from scripts.release_candidate import candidate_fingerprint; print(json.dumps(candidate_fingerprint()))"
python scripts/test_accounting_offline.py nexus_backend/tests/test_tax06_fees.py nexus_backend/tests/test_task_read_deadline.py nexus_backend/tests/test_write_scope_baseline.py nexus_backend/tests/test_stage12_import_wizard.py nexus_backend/tests/test_stage12_import_wizard_api.py -p scripts.qa_no_skip -q --junitxml=<RUN>/red-recheck.xml
python scripts/test_accounting_offline.py nexus_backend/tests/test_t117_excel_mapping.py nexus_backend/tests/test_t116_t122_stage2.py nexus_backend/tests/test_t123_year_end_cycle.py nexus_backend/tests/test_t128_t137_stage45.py nexus_backend/tests/test_t115_secrets_fast.py nexus_backend/tests/test_playwright_shard_manifest.py nexus_backend/tests/test_f4_taxi_pilot_kit.py -p scripts.qa_no_skip -q --junitxml=<RUN>/packages.xml
python scripts/test_accounting_offline.py nexus_backend/tests/test_five_ops.py -p scripts.qa_no_skip -q --junitxml=<RUN>/same-five.xml
python scripts/local_ci_check.py --tier fast --list
python scripts/local_ci_check.py --tier fast
~~~

- 读取旧 `offline.xml、red2.xml、extra.xml、team.xml` 的测试名重建原专项集合，按 FIX01–09 受影响模块扩充。即使旧临时文件不存在，也须覆盖原有账套选择、银行重核、核销、月结、独立复核、T+ 导出与读回、岗位委托、Agent、审批、发布、告警和隔离准备。新增测试不得遗漏。`test_five_ops.py` 核实主队伍去重后确为五个账号，五企连续两期各有业务。替岗另计，不得用各企业分别建五个人的用例冒充。
- 冻结时用 `python -m scripts.pilot_candidate --out <RUN>/projection`，输出目录必须尚不存在。保存 `inventory.json、projected.json、delta.json`。对照 `scripts.release_candidate.index_comparison`，逐处分类工作树、索引和交付差异。只读本地已有的跟踪引用，不 fetch、不改索引。若拒绝，记录原因并继续可独立完成的工作树验证。
- 终验运行 `python scripts/local_ci_check.py --tier main --list` 后实跑 `python scripts/local_ci_check.py --tier main`。核对格式、lint、类型、Ruff、Bandit、文档、迁移、构建、前端预算、浏览器工具契约及前端全量单测的实际结果。受首错中断的后续项单独执行，例如 `npm run docs:check`、`npm test`、`npm run build`、`npm run test:frontend-budget`。不得把仅列出步骤计为通过。执行 `git diff --check` 并逐份复核新增文件。禁止 `--tier full`。

### 2　PostgreSQL 16 与 17

分别核对版本、回环地址、临时数据目录、库名、身份权限，确认所有配置均指向本轮新建实例。确认无误后才连接。依仓库 AK05 流程建立、迁移本轮新库。下列隔离运行器不自动建库，不得对原有数据库执行初始化。各版本独立执行，参数 N 分别取 16、17。

~~~text
python scripts/a1_postgres_upgrade_check.py --admin-config <本轮AK05配置> --major <N> --out <RUN>/upgrade-<N>.json
python scripts/test_accounting_postgres_isolated.py --config <本轮PG配置> nexus_backend/tests/test_desk_book_choices_postgres.py nexus_backend/tests/test_fix03_tplus_postgres.py nexus_backend/tests/test_review_boundary_postgres.py nexus_backend/tests/test_t108_login_postgres.py nexus_backend/tests/test_t19_review_progress_postgres.py nexus_backend/tests/test_t60_bank_recheck_postgres.py nexus_backend/tests/test_t94d_staffing_postgres.py nexus_backend/tests/test_t95r_kernel_recovery_postgres.py nexus_backend/tests/test_stage12_import_wizard_postgres.py nexus_backend/tests/test_opt07_subject_aliases_postgres.py nexus_backend/tests/test_opt06_review_delegation_postgres.py -p scripts.qa_no_skip -q --junitxml=<RUN>/pg<N>-core.xml
~~~

- 保留 A1 默认升级基线及固有断言。另建合成旧库，验证 PG 392 到本轮最新版本、SQLite 293 到本轮最新版本的升级，必要时增加本轮新增迁移前一版本。用真实迁移链建旧库，验证业务数据、权限、防重及校验值。不能只改 A1 默认起点，不能修改旧 SQL。另跑两版所有新增 PG 反例、`test_opt02_ctrl01_writeoff_postgres.py`、`test_stage17_monthly_postgres.py` 和 AKR 权限、连续性、费用相关 PG 测试。
- 按 `tests/test_opt15_pilot_dual_period.py` 的夹具要求给本轮进程提供 `OPT15_PG16_CONFIG` 与 `OPT15_PG17_CONFIG`。实跑两版 `test_opt15_five_companies_five_roles_two_periods_pg` 参数实例并核对实际服务器版本。若按版分跑，只选择对应实例，完整报告中两版均须出现。对照 `tests/test_shared47.py` 的 `shared=True`，确认同五人路径另有证据，报告分别标明身份和数据库。用真实的受限身份保留跨中心、跨企业、跨月、撤权、自审、未授权下载反例。

### 3　浏览器真实执行

检查 `E2E_CORE_ACCEPTANCE、E2E_TASK_ACCEPTANCE` 等过滤变量及报告输出变量。只调整本轮子进程。端口或原件目录有冲突时使用隔离配置，不接管既有服务。先做专项回归，再在冻结候选跑四片，按 3、1、2、4 串行，避免争用。岗位专用配置独立运行。

~~~text
npm run test:e2e -- e2e/stage7.spec.ts e2e/t02-account-maintenance.spec.ts e2e/t123-foundation.spec.ts e2e/t39-workload.spec.ts
npm run test:e2e -- e2e/desk-import-reads.spec.ts e2e/desk-actions.spec.ts e2e/navigation-rail.spec.ts e2e/finance-navigation-scope.spec.ts e2e/t103-scope.spec.ts e2e/t104-107.spec.ts e2e/t107-approve.spec.ts e2e/t109-observation.spec.ts
npm run test:e2e -- --config playwright.desk.config.ts e2e/t44-sources.pw.ts e2e/t58-work-observations.pw.ts
python scripts/check_playwright_shards.py --shards 4 --out <RUN>/shards-list.json
npm run test:e2e -- --shard=<i>/4 --reporter=line,json --output=<RUN>/pw-<i>
~~~

每片单独设置 `PLAYWRIGHT_JSON_OUTPUT_FILE` 为本轮绝对路径 `<RUN>/pw-<i>.json`。生成清单时移除该设置，避免吞掉收集输出。保留四份实际报告和四份退出码，再用 FIX08 做集合与结果核验。另测新增场景、手机导航与本轮所有受影响岗位用例。首次启动超时必须保留证据，确认是应用、身份、测试服务或端口问题。

### 4　五岗独立登录与 P01 恢复

先阅读 `.github/workflows/p01-recovery.yml` 和脚本帮助，仅提取本机步骤，不下载身份资源、不调用远端工作流。使用已准备且校验通过的本地测试身份资产。每种用途单独 new-pair，读取命令返回的 `run_directory`，不要复用已写入五岗数据的恢复目标。

~~~text
python scripts/p01_local_recovery_env.py prepare --directory <本轮环境> --runtime-base <新建本机运行目录> --gotrue-root <已验证的本机测试身份目录>
python scripts/p01_local_recovery_env.py bootstrap --directory <本轮环境>
python scripts/p01_local_recovery_env.py new-pair --directory <本轮环境>
python scripts/p01_local_recovery_env.py bridge-start --directory <本次run_directory>
~~~

**五岗场景**　用第一组新库，按 T81 的实际环境约定令 `P01_CONFIG_DIR` 指向本次运行目录。先启动 API，等 `ready.json`，再以仅本轮有效的 `E2E_LOCAL_ISOLATION=1`、`ACCOUNTING_API_PROXY=http://127.0.0.1:18100` 启动本机前端。前两条各占一个进程，确认就绪后执行后两条。五岗输出目录需在 `tmp_test` 下且启动前不存在。

~~~text
python nexus_backend/tests/p02_browser_server.py --config <本次run_directory>/pg17-recovery_source.json --out <五岗目录> --t81 --trial
node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 18180 --strictPort
node scripts/t81_browser_gate.cjs <五岗目录> --trial
python scripts/t81_downloads.py <五岗目录>
~~~

五人各用独立测试身份和隔离会话。桌面与手机各验一遍，给出五岗 × 两端结果表。D 导入双银行和纠错，B 检索第 301 笔并核对、制单，C 核税务差异，E 独立复核，A 仅在有权时取得当前复核版本的交接包、核回执并追溯归档。按真实业务依赖办理，不强制五人复核同一笔。覆盖拒绝、撤权、版本变化、回执未知和重复领取。现有脚本未覆盖的路径补正式用例，核对目标对象与实际下载内容。不得以演示身份切换或 mock 成功响应代替。结束按原脚本停止自己的 API、前端和桥。

**联合恢复**　使用第二组全新源库与目标库，重新启动该组桥，运行下列独立入口。

~~~text
python scripts/p01_recovery_gate.py --all --config-dir <恢复run_directory> --out <本轮恢复目录> --phase-timeout 3600
~~~

核实 `regression、joint、identity` 三阶段齐全、有效用例非空、候选和冻结配置一致。PG16/17 逐版核实实际备份、向不同新目标恢复、原件摘要与会计数据一致、身份与 RLS、未解除冻结不得写入、核清未决事项后按正常权限办结一笔。原脚本缺项时另补本机演练，不改门禁为通过。保留原始计数、失败项、耗时、恢复到的数据点、未决费用和通知处理结果。使用本机测试授权流程，不代签正式审批。实际演练耗时不可当作生产 RPO/RTO 承诺。按脚本使用 `bridge-stop`、`stop`、`status` 核清本轮资源。

## 最后交付给 Codex 的材料

交接文件固定为 `tmp_test/t110_t137_fix/<run-id>/HANDOFF.md`。台账、报告采用相对路径，实际复跑命令必须替换所有占位符并隐藏私有参数。若有未完成项，仍需形成可审查的交接。最终答复先给交接文件实际绝对路径，再依次交付五部分。

1. **候选与边界**　起止 HEAD、工作树及交付副本指纹、差异清单、未跟踪依赖、每个文件的改动归属和未知项，历史 SQL、审批文件、用户原有工作未被改写的证据。
2. **九包逐项结论**　FIX01–09 各一行，写首个红灯、根因、实际改动、绿灯证据、未验范围。另附 A–G 及四个后端失败的“旧结果 → 新结果 → 测试名 → 原始日志”表。列明哪些只补测试，哪些修业务。不可用提交标题或文档自述替代运行结果。
3. **结果矩阵**　列命令、版本、数据库、候选、预期分母、执行、通过、失败、跳过、重试、退出码与耗时。附五岗两端结果、13 个月逐分核对、四片实际报告与合并校验、P01 三阶段两版恢复以及原件与恢复后办理记录。不要重复累计子集，不得隐藏失败。
4. **待批准与未完成事项**　列出最新独立审批清单、阻断、影响、最小解阻步骤和责任人待定项。T47、T65、真人上手、真机、客户 T+ 互认与真实渠道单列待验。没有真实工时数据不得宣称五人已能替代原团队。
5. **独立复验入口**　给出从空白隔离环境复现 A–G、四个红项、正式跨年对账和 F4 正反样本的最短操作。先列本地状态，再列放行状态。可用状态为已修复并验证、复用已验证、部分完成、失败、被阻断、待外部验证。必需门禁缺项时不得写整批通过。无论本地结果如何，都不得替用户或 Codex 批准发布。

交付后停止，不自动启动下一批，不提交、不推送、不部署。
