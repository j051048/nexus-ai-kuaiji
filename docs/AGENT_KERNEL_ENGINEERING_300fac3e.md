<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本记录对应基于 `300fac3e` 的工作区验收。产品口径见[当前状态索引](CURRENT_STATUS.md)、[术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md)和[共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# Agent 内核分阶段工程验收

执行[升级方案](AGENT_KERNEL_UPGRADE_PLAN_300fac3e.md)时，用户授权隔离合成数据用于工程验收。任何试点仍须会计与 QA 独立封存标签、业务与研发及测试共同签认、真实盲评。这里没有生产发布、客户资料、真实供应商请求或节省工时结论。

## K0 校准与路由

- [修改前快照](kernel_k0_before.json)记录 Python、依赖锁、源文件散列、迁移目录末版、提示词与工具清单。SQLite 用锁文件创建的 Python 3.14.1 环境。系统解释器依赖不一致，沙箱回环受限导致 TestClient 阻塞的两次尝试已终止，不计入通过数。
- 修改前八套用例共 203 项。固定三路径和五类调查为其中的场景映射，不重复累加。旧分类 42/42、路由 21/21、独立保留集 10/10。另四条已知问句仅 2/4，失败为 probe-2 和 probe-4。报告保留失败状态。
- 新规则只在完整只读分句匹配时识别待复核及导出原因。混合请求要求拆开发送，含糊办理要求澄清，两者都使用原来的拒绝与审计分支。没有自动转交、写入、跳过预览或放开模型工具调用。回退仅需撤回 `assistant/routing.py` 的差异，不改库。
- [评测集](../nexus_backend/tests/evals/kernel_v1.py)和[冻结校验](../nexus_backend/tests/test_kernel_baseline.py)固定了 3 个场景各 30 开发、30 工程验证和 40 个控制条件。公司、账套及来源按样例分开。模板可见，校验冻结集不等于实际跑通 220 个业务任务。收入与 T+ 只准备需求样例，实施在 K5。独立盲评须另选公司、模板和来源，由业务及 QA 保管标签。
- 失败按越权、未确认副作用、重复或迟到、污染、计费、证据不足、结论错误和超时分类。交付核验当前版本签收，中间通知不能替代。收入按结算减到账再减已关联手续费复算。T+ 区分本版回执和对账报告。缺证追问或停下，冲突交人，过期失效，撤权隐藏。
- 每场景阈值 27/30、关键引用与金额全对、控制零失败。最多 6 次读、3 次规划、输入 12000 和输出 1200 token、活跃 45 秒、单步 5 秒、等待 24 小时，真实支出限额 0。首个进度 P95 目标 2 秒。签认后另按原方案三次盲测，至少 28/30 一致，增益至少 3/30 或两名会计交叉换序计时节省至少 20% 且质量不降。计时包括查找、核验和纠错，另记排队、等待、补件和失败。

### K0 复算

使用 `nexus_backend/requirements.lock` 安装隔离依赖，在仓库根执行。原始快照须在原始代码上重跑，原版预期因四个探针有两项失败而返回非零。候选检查适用于 K0 工作树，后续改动受保护文件会使对比失败。

~~~powershell
python -m pytest -q --junitxml=tmp_test/base.xml nexus_backend/tests/test_assistant_routing.py nexus_backend/tests/test_assistant_routing_eval.py nexus_backend/tests/test_f1f2_agent_orchestrator.py nexus_backend/tests/test_opt11_investigation.py nexus_backend/tests/test_plt08_full_suite.py nexus_backend/tests/test_assistant_investigation.py nexus_backend/tests/test_dcp11_investigation.py nexus_backend/tests/test_ag04_investigation.py
python scripts/kernel_baseline.py tmp_test/base.xml
python -m pytest -q --junitxml=tmp_test/candidate.xml nexus_backend/tests/test_assistant_routing.py nexus_backend/tests/test_assistant_routing_eval.py nexus_backend/tests/test_kernel_baseline.py nexus_backend/tests/test_kernel_routing.py nexus_backend/tests/test_stage15_conversations_api.py
python scripts/kernel_baseline.py --candidate tmp_test/candidate.xml
~~~

**K0 工程通过。** [最终候选](kernel_k0_after.json) 83 项通过，额外四个问句 4/4，24 份保护文件未变。阶段内另跑 338 项联合回归通过，含助手费用、办理、会话和旧调查，与上述套件有重复。收窄新增动词匹配过程中出现一次“现在帮我直接审批”漏判，已修复并计入最终 83 项。

## K1 工具与授权

**K1 工程通过。** 旧派发回归 29 项通过（F1/F2、OPT11）。[新适配测试](../nexus_backend/tests/test_kernel_registry.py) 5 项通过，覆盖注册失败、无业务写入、同名客户、跨中心、跨账套、期间、撤权、来源变化、复核和签收。原型静态渲染测试 2 项通过，TypeScript 检查通过。人工可用性签认保留到试点前。

首版使用交付跟进页的复核权限。只发布聚合值，不展示原始票据或签收人。待复核按有明确制单人的当前版本草稿计数，未完成复核和记账的总数另列。按原月结检查重算开放期依赖。多包须明确版本，旧版不宣称本期完成。无法确认签收时不作已签收结论。旧任务专用映射与四项调查只读工具分开，调查不可调用旧任务。回退可单独还原旧派发，停用新入口，无需撤回已确认业务。

## K2 持久运行与恢复

**K2 工程通过。** SQLite 294、PostgreSQL 394 只新增控制表。PG 16.15 与 17.11 分别空库安装、从 393 升级，重复迁移无新增。旧迁移数为 380，版本末号与数量不同。专用测试角色分别执行新建、读取、旧草稿读写、拒绝跨用户和其它中心、并发 20 次同键去重、双工作进程与过期回写。每版 2 项通过。SQLite、HTTP、原统一后台 27 项通过，另有真实子进程领取后退出和多批次补选各 1 项通过。全程没有真实模型调用。

- [申领与执行](../nexus_backend/app/agent_runtime/worker.py)按公司轮转，每次领取执行一个步骤。租约 15 秒，步骤间续期。读取和版本核验分开，六步计入调查步骤，授权和证据复算不计为新的调查步骤。超时结果不提交。调度器复用原后台线程和停机机制。
- [控制接口](../nexus_backend/app/agent_runtime/router.py)按登录人授权，接管仅限原任务持有人且仍有复核权限。重复操作要求幂等键和请求体一致。接管原因参与审计指纹，不存自由文本。按运行 ID 和最后一个序号续读。新旧活动分区展示。
- `ACCOUNTING_KERNEL_ENABLED=1` 和 `ACCOUNTING_KERNEL_BOOKS` 逗号分隔的精确账套 ID 必须同时配置，独立统一工作进程还须显式追加 `kernel` 到原有 `ACCOUNTING_UNIFIED_ROLES`。默认均不启用。停止领取后可在仍授权的页面取消或接管，随后关闭入口，旧队列和表不删除。这里未更改任何生产设置。

## K3 计量与规划

**K3.1 工程通过。** SQLite 295、296 与 PostgreSQL 395、396 分步升级和重跑。旧聊天与调查共同竞争企业余额，调查预留绑定每次请求，发送标记后不得按未发释放。SQLite 计量、旧助手费用、识别和分录等 47 项通过，另有 1 项带旧费用数据的升级测试通过。PG16 和 17 各 17 项通过，加固后分别重跑 4 项通过。合成三次独立请求得到三条费用，合计 66 微元，不产生实际支出。运营用量区分聊天次数、调查数和调查请求数。

**K3.2–K3.4 工程通过。** [受控选择器](../nexus_backend/app/agent_runtime/provider.py)仅支持代码注入，应用和后台均未注入真实模型。只传枚举、候选序号和核验布尔值。测试使用合成输入和 HTTP 模拟传输。26 项含 5 个时点 × 取消、接管、撤权，另有 5 项进程丢失模拟，旧助手和共享传输等回归 149 项均通过。已发送结果未知或崩溃遗留预留均保留核对，禁止自动重发。测试客户端出现 Starlette 弃用提醒。真实规划、真实费用与盲评均未验收。

## K4 交付调查与对照

### 交付边界

- [结论验证](../nexus_backend/app/agent_runtime/verifier.py)与[后台提交](../nexus_backend/app/agent_runtime/worker.py)分别处理判定和落库。每条已核实事实关联步骤号，步骤对应范围、来源类型、字段和来源版本。任务核验结束可以得出未签收、无交付包或月结阻断。只有当前版本的签收证据可以显示已签收。缺记录、截断、冲突或过期不会显示绿色完成。待复核与待记账不能互相推断。
- 全局助手和交付页从[调查入口](../src/agent-runtime/StartInvestigation.tsx)显式启动。活动页提供本人最近记录，评测页运营看板限定当前账套并只读展示。[明细](../src/agent-runtime/KernelHistory.tsx)提供重读、取消、补选、接管、费用及证据回放。多批次只补选可见版本。接管理由存固定代码，其他自由文本仅参与幂等校验。历史记录最多显示最近 20 条。
- [明细与回放](../nexus_backend/app/agent_runtime/store.py)都重新授权。明细会重读来源并验证历史结论，回放只查当时的步骤、版本、事件和费用，不执行调查工具。来源变化后原结论隐藏，明确重新调查才产生关联任务。当前网页重新聚焦时会重新核对，服务端每次请求都检查权限。
- 浏览器测试曾发现从具体企业页面打开助手后，手动选择的新企业会被原页面强制覆盖。修复为仅在页面企业实际变化时同步。撤权测试中移除管理员的账套授权后仍保有中心级权限，改用仅持账套复核权的会计验证撤权，不改原权限语义。

### 评测结果

[逐例对照及控制映射](kernel_k4_engineering.json)由[配对运行](../nexus_backend/tests/test_kernel_verifier.py)和[结果校验脚本](../scripts/kernel_eval.py)生成。每条用独立合成企业和账套。固定调查使用原 SampleReader，规则和脚本使用同一组模拟读取适配器，运行真实 SQLite 状态机、后台、授权、证据复算和回放。适配器对真实表的读写隔离、客户签收和预检变化另有集成测试。模板和预期公开。开发和验证集都不作为独立盲评。

| 路径 | 开发 30 条 | 验证 30 条 | 验证集本地耗时 |
| --- | --- | --- | --- |
| A 旧固定调查 | 完整 20、阻断 9、部分 1 | 完整 20、阻断 9、部分 1 | 仅核对两侧共有的打开状态与阻断项 |
| B 确定性运行时 | 30 条符合预期 | 30 条符合预期 | 受理 P95 67 毫秒，首个持久步骤 P95 597 毫秒，最终读取 P50 822 毫秒、P95 1379 毫秒 |
| 脚本化选择 | 30 条符合预期 | 30 条符合预期 | 5 次脚本选择，最终读取 P50 818 毫秒、P95 1344 毫秒 |
| C 真实规划 | 未执行 | 未执行 | 未批准外发，模型效果与人工节省未知 |

A 的完整表示旧调查已输出答复，不能据此推断已签收或把它折算为新验收成功率。B 和脚本结果包含按预期追问、冲突停下和过期，无真实请求或真实支出。计时包括本地步骤与回放查询，不含浏览器展示、后台积压和人工等待。首个持久步骤只代表服务端进度。不得由本次延迟推算生产 SLA。脚本路径没有增加匹配数，维持规则路径。

五组各 8 项控制条件均映射到通过的断言。一个测试可以覆盖多个条件。联合回归 257 项通过，另有 1 项配对测试覆盖 60 条交付样例。PG16 和 PG17 最终各 19 项通过，含原助手费用、办理、受限工作进程和回放。已停止两套临时数据库。本轮未运行全仓后端套件。

### 复现与试点条件

在仓库根使用锁定依赖的隔离 Python。下列命令以 PowerShell 为例，使用新建测试库，不接已有业务库。对照脚本拒绝丢失的配对、失败、跳过或缺少控制断言的报告。生成结果保留在临时目录，供与本次快照比对。

~~~powershell
$cases = 'kernel_baseline kernel_routing kernel_registry kernel_runtime kernel_resume kernel_http kernel_attempt_costs kernel_cost_upgrade kernel_planner kernel_replay kernel_controls assistant_routing_eval f1f2_agent_orchestrator opt11_investigation ag04_investigation'.Split(' ') | ForEach-Object { "nexus_backend/tests/test_$_.py" }
python -m pytest -q --junitxml=tmp_test/kfinal.xml $cases
python -m pytest -q --junitxml=tmp_test/k4eval.xml nexus_backend/tests/test_kernel_verifier.py
python scripts/kernel_eval.py tmp_test/kfinal.xml tmp_test/k4eval.xml --out tmp_test/kernel_k4_engineering.json
npm.cmd test
npm.cmd run build
npm.cmd run test:frontend-budget
npm.cmd run test:e2e -- --config=playwright.kernel.config.ts
~~~

浏览器配置沿用原项目的本机地址与随机数据库，使用独立的合成账套前缀和仅用于测试的后台。可用 `KERNEL_TEST_PYTHON` 指向已安装锁定依赖的测试解释器。PG 需另用项目隔离数据库测试角色执行两份 kernel PostgreSQL 套件及原 stage15 办理和费用 PostgreSQL 套件。部署顺序为先追加迁移，后替换兼容应用及后台，最后按试点条件决定是否启用，不能直接在未迁移的费用表上运行新应用。

**试点暂不开放。** 入口及规划分别受控。交付场景只提供单账套的复核岗只读能力。调查没有签收、复核、过账、支付、申报或导出工具。任何真实试点均须会计和 QA 独立封存、盲评及签认。动态规划还须批准真实模型、数据与支出上限，完成同集重复三次、独立人工计时及费用核销，满足质量、安全和增益门槛后才可评估启用。未知结果只核对账单，不重发。发现越权、错误金额、无依据引用、未经确认办理或重复计费立即停止候选。

### 最终判定

**K4 隔离工程验收通过，试点资格未签发。** 除上方配对、PG 和联合回归外，以下检查通过。重复执行的同一测试不累计为新场景。

- 旧财务风控 26 项。覆盖 [凭证过账](../nexus_backend/tests/test_posting_service.py)、[独立复核](../nexus_backend/tests/test_review_policy_service.py)、过期预检锁期拒绝、客户按版本签收、复核人与联系人同人限制、跨企业及撤权下载。另重跑并扩充 [多批次补选](../nexus_backend/tests/test_kernel_resume.py)与[回放](../nexus_backend/tests/test_kernel_replay.py) 2 项，验证等待期间新增交付版本使旧调查失效、缓存结果异常时隐藏结论。
- 前端 237 个文件、1922 项测试。TypeScript、Vite 构建和前端资源预算均通过。[浏览器套件](../playwright.kernel.config.ts)分两批通过共 10 项。8 项覆盖 1366 和 390 两种宽度下的真实本机 API、刷新找回、证据展开、迟到响应、排队取消、理由接管，以及原全局助手与人工回执流程。另 2 项通过[合成多批次响应](../e2e/investigation.kernel.ts)验证显式选择和过期后关联新任务，多批次数据库路径由后端集成测试覆盖。未做独立会计可用性评审。
- 快照可从两份 JUnit 结果复算。以原结果的内存副本注入跳过、删除控制测试、删除配对和错误结论四类异常，报告生成器均拒绝。
- 新 Python 模块及其测试的 Ruff 检查、修改的前端文件 ESLint、Git 空白与文档检查均通过。构建提示原印花税模块同时使用静态和动态导入。测试有 Node 本地存储实验性提示及测试客户端弃用提醒，均未造成失败。

## K5 结算、T+ 与原页面衔接

[场景读取](../nexus_backend/app/agent_runtime/cases.py)通过 SQLite 297、PG 397 扩展同一运行、事件和证据存储。原交付请求保留旧幂等摘要。启用全局开关和准确账套后，还需 `ACCOUNTING_KERNEL_SCENARIOS` 显式列出 `settlement,tplus_receipt,tplus_report` 中允许的项。三个场景独立授权和调度，默认关闭且只用规则。原页面跳转另由 `ACCOUNTING_KERNEL_HANDOFF=1` 控制。

- 仅核查用户选定的结算组。本期来源按账套和来源类型列出，银行多候选须选择。沿用现有来源版本和手续费关联服务，金额按分和收支方向复算。手续费需支出方向、同期、已有且有效的三方关联。来源表按原系统人民币口径工作，不推断外币汇率。未核实费用不抵扣。列表最多 40 项，不把截断当全量。
- T+ 交接复用原导出正文权限和当前凭证文件校验，只读本版最新回执。双轨报告使用原报告新鲜度检查与差异行投影。报告与签认分离，预检独立回到迁移页。原入口承担所有办理、过期重做及回执幂等。调查只允许核实后跳转同一公司、账套和期间。
- [冻结样例](../nexus_backend/tests/test_kernel_case_matrix.py)收入和 T+ 分别 30/30 开发、30/30 工程验证。此为合成观察契约和验证器的测试，部分异常由夹具直接提供冲突、缺失或过期观察，不能外推成真实数据识别率。另有 [2 项集成](../nexus_backend/tests/test_kernel_scenarios.py)使用本地真实表和模拟业务记录，覆盖多银行来源补选、手续费关联与失效、回执拒绝以及独立双轨报告。旧结算、T+ 与办理回归 59 项，K0–K4 兼容测试 126 项。PG 16、17 升级重复执行通过，两版各 19 项测试通过。

**K5 工程通过。** 桌面和手机组件、补选、取消、接管和新增双轨报告路径 6 项浏览器测试，组件 2 项及 TypeScript 检查通过。无真实供应商调用，未开放试点。

## K6 受控模板与主动复查

[模板服务](../nexus_backend/app/agent_runtime/memory.py)和[提醒入口](../nexus_backend/app/agent_runtime/notices.py)采用 SQLite 298、PG 398。两个功能分别受 `ACCOUNTING_KERNEL_MEMORY=1` 和 `ACCOUNTING_KERNEL_INSPECTIONS=1` 控制，均默认关闭，继承调查账套范围和原权限。

- 认可修正通过 `POST /api/agent-runtime/runs/{rid}/corrections` 提交，固定条件为交付复核和凭证同时阻断。只允许调整两项读取次序，不能改变必查证据、验证器或退出条件。候选附原序、换序、缺任一证据和待复核为零共五条对照记录。账套模板列表及审批走 `GET /api/agent-runtime/books/{book_id}/templates` 与同路径追加 `/{tid}` 的 POST。需独立主管和版本校验，本期未单独增加审批管理页面。冲突时停用建议，支持到期、撤销、回退，旧任务保留绑定版本。
- 复用原异常池的资料、关账检查，只有用户在[账套巡检](../src/BookChecks.tsx)手动点击才创建规则调查。按人员、账套、来源和版本去重。相同问题连续复查和发起十次均只留一条有效提醒、一份调查。补件通过后由原巡检关闭相应提醒，原资料状态保持已接受，旧调查失效。无定时模型调用。
- [生命周期与复查](../nexus_backend/tests/test_kernel_memory.py)、HTTP 权限与旧巡检合计 11 项通过。PG 16 和 17 双库迁移重跑和各 5 项回归通过，使用分离的 API 和工作进程账号。组件 2 项和类型检查通过。

**K6 工程通过。** 1366 和 390 像素浏览器各 1 项通过，覆盖导入合成流水、生成草稿、触发关账提醒、手动发起、回放费用和卡片宽度。未启用真实账套。

## K7 限定只读并行与容量决策

容量测量结束后，[业务工作进程](../nexus_backend/app/agent_runtime/worker.py)只保留串行入口。只有测试目录中的 [TrialWorker](../nexus_backend/tests/kernel_parallel_trial.py) 支持并行度 2。部署入口、环境变量、前端和模型均无放行路径。无额外数据库迁移。

- 仅当规则调查已完成交付和月结两步，并且后续恰为待复核与凭证状态，实验才创建两个受限读取。每个子任务只接收一个白名单工具、不可变范围和一次读取权，不得派生、变更范围、增加额度或执行审批。共用父任务 6 次读取、45 秒上限，进一步受工具截止及当前租约限制。不涉及多步模型判断。
- [并行读取器](../nexus_backend/app/assistant/parallel_reads.py)沿用数据库截止和异常分类，内核分配独立的两个线程名额，不占旧助手名额。名额不足在派发前退回串行。每支独立连接，父任务重查当前权限、租约、来源及证据。步骤和事件按原次序在一个事务内写入，记录各自耗时，父任务按墙钟计时。两支不一致走人工复核。
- [SQLite 风控](../nexus_backend/tests/test_kernel_parallel.py)与原并行读取共 20 项通过，含并发取消、撤权、截止、租约失效、关闭、整批回滚、降级及冲突。PG 16 和 17 各 6 项内核测试通过，包括[应用和工作进程分离的一致性对照](../nexus_backend/tests/test_kernel_parallel_postgres.py)。原助手另 5 项首次因缺四角色配置跳过，分别在独立 AK05 库按真实四角色补跑，两版各 5 项通过。
- [关停演练](../nexus_backend/tests/test_kernel_shutdown.py)从关闭规划、新建及领取开始，等待真实 15 秒租约到期，验证旧任务不能续租或发布，保留未决费用并按合成回单核销。原回执重试未重复生成草稿，两张原草稿仍待复核，旧聊天、原调查和费用报表可用。单机合成演练 16.412 秒，未重启任何生产服务。

### 容量测量口径

[混合负载](../nexus_backend/tests/test_kernel_capacity_postgres.py)运行于独占的本机 PG17 隔离集群，以应用、工作进程、投影和管理四种独立登录验证目标。用原统一调度、真实 OCR 队列、分录建议服务和聊天服务，Python 供应商网络连接禁用。合成供应商每次延时 40 毫秒。原队列每轮 17 条 OCR、17 条分录建议、16 条聊天，各占一家测试企业。准备数据时为分录输入创建独立发票号，使用原人工复核接口模拟核验无文本层的图片。每个模式独立创建测试企业，不混用工作项。

串行和双分支各测试 10 家企业，每家 5 个账套，每账套两轮各 1 个任务。第一轮 50 个任务叠加 50 项原队列工作，第二轮 50 个任务仅调查。双重阻断和待复核投影使用合成夹具。调度、权限、凭证状态读取、事务、事件、费用检查均走本地服务与数据库。P95 从整批已入队、工作进程启动至首次观测终态，按最近秩计算，每 40 毫秒轮询，包含排队，不含造数、入队和手工准备。不能作为单次线上响应时间承诺。

### 容量结果与验收决定

[机器可读报告](kernel_k7_capacity.json)保留原始毫秒数与各队列明细。下表均为 P95，单位为秒。

| 工作方式 | 调查整体 | 调查混合批次 | 调查单独批次 | 旧队列 | 旧队列相对复测基线 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 首次关闭内核 | — | — | — | 45.58 | — |
| 串行 | 63.69 | 64.10 | 34.11 | 27.99 | +4.43% |
| 双分支实验 | 57.49 | 57.94 | 28.97 | 28.45 | +6.16% |
| 再次关闭内核 | — | — | — | 26.80 | 基线 |

- 首轮与复测基线相差较大，采用耗时更短的复测值做保守比较。两种方式对旧队列的影响均在 10% 内。各模式各测一轮，关闭组另复测一次。未控制缓存和所有主机干扰，不据此宣称稳定提速。
- 两种模式共 200 个调查，含复测的四轮旧队列共 200 个任务，逐个达到预期终态。校验了调查的全部证据范围、版本与步数、原队列终态与企业、供应商模拟调用和计量条数，以及草稿、凭证、签收记录数量。未发现跨企业结果、永久遗失或重复业务动作。调查无模型费用。真实支出上限仍未签认。
- 造数调试时，聊天依据被后续草稿改变，分录也遇到图像原文未验证。保留原检查，改用分企业负载、独立票号与合成复核记录后重跑完整三组。调试失败轮未计入样本。

**K7 完成功能与容量评估，并行性能门槛未通过。** 100 个调查的整体 P95 仅缩短 9.75%，低于 20%。容量数据来自收回实验入口前的测量。生产代码没有并行度配置，实验仅供测试复现。未引入模型子任务，未开放试点。后续若再评估，先拆分排队、租约领取和证据复查耗时，再决定是否值得并行。不得为提速省略写入前权限与来源检查。

### 复测方法

仅在项目独立 AK05 本机四角色配置已验证且无其他工作项的测试环境执行容量套件。应用、工作进程、投影、管理员身份由隔离运行器提供。不得指向生产。关停演练使用独立 SQLite 测试库。

~~~powershell
python -m pytest -q nexus_backend/tests/test_kernel_shutdown.py --junitxml=tmp_test/stop.xml
$env:ACCOUNTING_KERNEL_CAPACITY='1'
python -m pytest -q -rs nexus_backend/tests/test_kernel_capacity_postgres.py --junitxml=tmp_test/cap.xml
python -m pytest -q -rs 'nexus_backend/tests/test_kernel_capacity_postgres.py::test_load[0]' --junitxml=tmp_test/repeat.xml
python scripts/kernel_capacity.py tmp_test/cap.xml tmp_test/stop.xml --repeat-off tmp_test/repeat.xml
~~~

[判定脚本](../scripts/kernel_capacity.py)拒绝缺失、失败、跳过或分母不完整的结果。读取报告时检查 `performance_gates` 以及 `parallel_release`。即使隔离性能达标，脚本也不会代签真实成本、会计盲测或业务准入。

### 收回实验入口后的复核

- [基于 300fac3e 的工作区](AGENT_KERNEL_UPGRADE_PLAN_300fac3e.md)使用 SQLite 298 和 PostgreSQL 398。交付策略 `delivery-1`，结算、交接及双轨策略分别为 `settlement-1`、`tplus_receipt-1`、`tplus_report-1`。新增读取工具均为第 1 版。K5–K7 候选为规则读取，不涉及模型或提示词版本。
- 场景验证器 120 项，结算和 T+ 真实数据库集成 2 项，K6 模板及巡检 2 项，K7 读取和故障测试 10 项，容量报告边界测试 2 项，关停演练 1 项，合计 137/137。再次演练用时 16.709 秒。PG17 收回入口后再测 11/11。旧过账、复核、锁期、交付权限和客户签收风控 26/26。前端 1,922/1,922、类型检查、生产构建及资源预算通过。Ruff、ESLint、Prettier、文档和 Git 空白检查通过。
- 容量报告记录的是性能决策所依据的实验，收回入口后未重复整轮压测。浏览器数据为本机临时账套和指明的模拟响应。使用的 Python 测试环境在忽略目录中，依据仓库锁定依赖建立。测试客户端弃用提醒、Node 实验特性与弃用提示未影响测试结果。

- K0–K4 与原助手联合回归 257/257。另重跑交付配对套件并用 [kernel_eval.py](../scripts/kernel_eval.py) 复算。规则和脚本规划在 30 个开发样例及 30 个保留样例上均逐项匹配，隔离、权限、重复、污染、费用五组各 8 个控制条件均有通过的支撑测试。脚本规划仍为合成桩。
- [浏览器套件](../playwright.kernel.config.ts)两批共 30/30。调查及交付 12 项，原助手事件、账套导航及银行回单业务调查 18 项。覆盖断线恢复、未知结果不重发、迟到响应、权限收回、切换账套、人工确认生成草稿和回到原始回单。临时 PostgreSQL 集群已停止。未改动生产数据或配置。
