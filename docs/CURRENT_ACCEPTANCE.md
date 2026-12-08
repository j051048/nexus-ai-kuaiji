# 当前验收索引

本索引区分本地工程验收与发布许可，不合并不同候选的通过记录。

| 记录 | 用途 | 状态 |
|---|---|---|
| [CI 五项失败与复审收口](R01_R06_REVIEW_REMEDIATION_20261204.md) | 发布门禁、健康响应兼容、AI 端点共享登记、MFA 字段一致、报表导出撤权与通知 unknown | 当前工作区候选（HEAD `431b3814`，source 2751 文件 / `3fed5aef…`，migration 561 文件 / `e361e3e0…`，未提交）本地通过：后端相关 149 passed / 7 skipped（220.39s）、健康与构建身份 58 passed、发布门禁 93 passed、通知 unknown 69 passed、前端 180 文件 / 1593 passed、typecheck/lint/ruff 通过。五项 CI 失败已本地修复，待同一候选 CI 与 PG16/17 复验；迁移复核 `pending_postgres_apply`，发布继续拒绝 |
| [发布只接受同一通过版本](P0_01_RELEASE_GATE_ACCEPTANCE_20261203.md) | 同候选发布门禁、API/worker 运行版本核验、Coolify pin 与部署回执 | 当前工作区候选（`0d9eb59b…` + 15 个文件 SHA-256，未提交）本地通过：177 passed、0 失败、0 跳过；ruff 通过；两份部署工作流 YAML 解析通过。未推送、未跑远端 CI、未在主机部署或回退。运行时核验要求部署环境提供构建提交，否则按设计拒发 |
| [管理员身份与模型外发授权](P0_02A_IDENTITY_EGRESS_ACCEPTANCE_20261203.md) | 强制二次验证前后端一致、生产环境全场景外发阻断、AI 端点按事务所隔离 | 当前工作区候选（`0d9eb59b` + 10 个文件摘要，未提交）本地通过：222 passed、0 失败、0 跳过；ruff 通过。覆盖 AAL1/AAL2 × enforce/warn/off、聊天/视觉/分录零调用、双事务所端点隔离。PG16/17 RLS 与管理员 MFA 登记/恢复流程未在真实环境演练；迁移复核状态为 `pending_postgres_apply`，发布门禁按设计保持阻断 |
| [红字/作废/状态不明票据与无依据税率](P0_02B_INVOICE_TAX_ACCEPTANCE_20261203.md) | 发票状态风险阻断制单、非正常票不得静默入蓝票、具体税率必须有适用依据 | 当前工作区候选（`0d9eb59b` + 13 个文件摘要，未提交）本地通过：批次文件 12 passed；相关 intelligence/assistant/迁移回归 108+96 passed；批次1+2 核心 133 passed；ruff 通过。PG16/17 上 330/331 未执行，迁移复核保持 `pending_postgres_apply`，发布门禁按设计阻断；真实 OCR 状态识别准确率未测量 |
| [首企出租车公司双账期本地演练](P0_03_TAXI_DUAL_PERIOD_ACCEPTANCE_20261203.md) | 同一企业两个连续账期走完交资料→核验→制单→复核→月结→报表→交付→签收；第二家企业同名材料不串户；未完成银行对账可见 | 当前工作区候选（HEAD `0d9eb59b` + 批次1–4 未提交改动）本地通过：`test_p0_03_taxi_dual_period.py` 3 passed（79.65s）。这是 API 级合成演练：客户未授权、未提供两期资料/表样/签收人，真实双轨尚未开始；对照模板为 `pilot/P0_03_TAXI_COMPARISON_TEMPLATE_20261203.csv`，原系统值与客户签收待填。未推送、未跑远端 CI | 
| [已发布报表 Excel 与通知/签收证据](P1_01_REPORT_EXPORT_NOTIFICATION_ACCEPTANCE_20261203.md) | 已发布报表导出 XLSX 与冻结包逐分一致、未发布/失效/跨企业不可导出；通知回执幂等、乱序、超时未知、换人撤权不自签 | 当前工作区候选（`0d9eb59b` + 4 个文件摘要，未提交）本地通过：导出 3 passed（50.13s）、通知与回调 69 passed（386.97s）、冻结包与跟进 33 passed（184.28s）。PDF 版式、真实 SMTP/IM 四段送达、未参与开发人员实签未验证；未推送、未跑远端 CI | 
| [员工/财务/负责人界面按任务验收](P1_02A_TASK_UI_ACCEPTANCE_20261203.md) | 375×812 员工退回闭环、1366×768 财务原件核验与独立审核、集团与移动无溢出 | 当前工作区候选本地通过：employee-flow 与 review-focus 精确视口 21 passed（1.9m），另定向 29+11 passed。集团“双法人异构+上月有/本月缺账套+副驾返回”组合仅部分覆盖，真实用户与设备未验证。未推送 |
| [最耗时操作测量与改良](P1_02B_HOTSPOT_ACCEPTANCE_20261203.md) | 部门审批人 N+1、复核页逐张读版本；只声明有测量的收益 | 当前工作区候选本地通过：批量审批人 1 请求 vs 13，p50 57.8ms vs 698.9ms、p95 83.0ms vs 765.2ms；复核页改 1 次批量读取（未计时）；组织测量 2 passed、业务 API 6 passed、前端 1582 passed。真实工时未采集 |
| [P2 容量、凭证编号、测试迁移与维护](P2_CAPACITY_MAINTENANCE_ACCEPTANCE_20261203.md) | 记录可测部分与“暂缓”决定，避免无证据重构 | 本地通过：凭证编号/过账幂等 4 passed、迁移结构与 SQL 卫生 10 passed。无 PG 实例，池等待/锁等待/事务时长未测；池与过账锁粒度调整暂缓 |
| [P01 配置指纹与摘要重算](R01_R06_REVIEW_REMEDIATION_20261204.md) | P01 实际输出的配置哈希表必须能被证据转换与发布端接受；发布 CLI 从原始报告重算摘要，不信任仅格式正确的 `sha256` | 同一本地候选（HEAD `0d9eb59b`；source `496f0702…` 2749 文件；migration `f85e66dc…` 559 文件）本地通过：门禁+P01 151 passed；合并回归 301 passed（512.22s，`tmp_test/round3_merged_regression.log`）；P01 真实 `configuration_fingerprint()` 输出经转换、发布校验通过；单阶段配置表替换、篡改摘要均拒绝。PG16/17 与远端 P01 未授权；迁移复核保持 `pending_postgres_apply`，发布门禁按设计拒绝 |
| [恢复阶段与发布端复核](R01_R06_REVIEW_REMEDIATION_20261204.md) | 恢复证据必须含本地回归/联合恢复/身份三阶段；发布端重验摘要、候选与迁移指纹、原始报告计数与运行编号 | 同一本地候选（HEAD `0d9eb59b`；source `6069e6fc…` 2749 文件；migration `f85e66dc…` 559 文件）本地通过：发布门禁/P01 五文件 146 passed；同候选合并回归 433 passed/13 skipped（395.88s，`tmp_test/pre_release_phase_validation_final.log`）；复现脚本 `tmp_test/repro_phase_gap.log` 对缺阶段、0 通过、异提交、错版本、缺/篡改摘要、报告计数不符全部拒绝。PG16/17 与远端 P01 未授权；迁移复核保持 `pending_postgres_apply`，发布门禁按设计拒绝 |
| [发布前四项复核修复](R01_R06_REVIEW_REMEDIATION_20261204.md) | 恢复摘要复用 P01 规则并绑定候选/运行编号；脚本入口脱离 PYTHONPATH；CI Ruff 格式；严格 OCR 必填且允许 null | 同一本地候选（HEAD `0d9eb59b`；source `2767725f…` 2749 文件；migration `f85e66dc…` 559 文件）本地通过：恢复证据 17 passed、发布门禁 105 passed、P01 34 passed；同候选后端合并回归 287 passed/13 skipped；ruff format 493 文件 0 待格式化、check 全过；provider/checks/P0-02B 63 passed。四项反例（14.24/零计数/空清单、无 PYTHONPATH 导入、格式红、strict 缺必填）均红→绿；PG16/17、远端 P01、真实通道未授权，迁移复核保持 `pending_postgres_apply`，发布门禁按设计拒绝 |
| [独立复审退回项修补 R02/R04/R03/R05](R01_R06_REVIEW_REMEDIATION_20261204.md) | 双附件发票状态各自阻断、历史端点不按今天岗位自动归属、PG 盘点失败退出非 0、发布门禁校验 P01 原始恢复摘要、Excel 下载途中切账套/撤权不落盘 | 同一本地候选（HEAD `0d9eb59b`；source `7f854552…` 2748 文件；migration `f85e66dc…` 559 文件）本地通过：R01–R05 专项 141 passed、相关后端回归 149 passed、交付/通知/双期门禁 113 passed；全量后端曾为 5709 passed/110 skipped/4 failed，4 项已修复并在本候选复跑相关文件 140 passed/13 skipped；前端 180 文件/1592 passed、typecheck 0、lint 0、ruff 通过。R02 双附件与 R04 跨所归属反例已红→绿；PG16/17 升级与 RLS、远端 P01、真实浏览器桌面/手机下载切换未授权/未跑；迁移复核保持 `pending_postgres_apply`，发布门禁按设计拒绝 |
| [独立复审 R01–R06 修补](R01_R06_INDEPENDENT_REVIEW_ACCEPTANCE_20261204.md) | 税率按税种/期间/依据、缺失发票状态人工核查、发布候选与 P01 恢复门禁、历史端点归属、Excel 下载权 | 同一本地候选（HEAD `0d9eb59b`；source `bab39dc9…` 2746 文件；migration `e93fa22…` 557 文件）本地通过：同候选后端综合 432 passed、75 passed 八文件复现；前端 180 files/1585 passed；typecheck/lint/ruff 通过。R01–R05 反例均已红→绿。PG16/17、远端 CI、真实通道与浏览器 e2e 未授权或未跑；迁移复核保持 `pending_postgres_apply`，发布门禁按设计拒绝，未手改回执 |
| [财务办理 P0–P2 改良](FINANCE_REFINEMENT_ACCEPTANCE_20261109.md) | 资产差额核对、旧稿月结衔接、办理聚焦、财务恢复与混合容量 | 当前候选 `a260f017…` 本地通过：离线 378、前端 1349，PG16/17 各 37+34+32+35；财务两模式各 19、任务各 20、真实 PG 浏览器 8；完整恢复含资产/核销继续办理、HTTP50、两组 200 家及 30 分钟持续混合读写通过。未提交推送或上线 |
| [财务办理续批](FINANCE_CONTINUATION_ACCEPTANCE_20261108.md) | 往来核销、跨期计提、月度服务单往返、持续门禁与恢复容量 | 历史候选 `c337ee9c…` 本地通过；其只读容量与未覆盖新增财务表的恢复记录不替代本轮混合容量和恢复结论 |
| [两项红灯与独立环境收口](FINANCE_CLOSURE_ACCEPTANCE_20261108.md) | 历史迁移夹具、首屏体积、C01 默认新库与同候选证据 | 历史候选 `2633dc19…`；离线 334、前端 1322、PG16/17 各 34+14、两模式桌面手机通过；首屏 gzip 174883，原预算通过。其当时未重跑的完整恢复/容量不能直接继承为当前结论 |
| [财务内核复用与办理入口](FINANCE_AGENT_FINAL_ACCEPTANCE_20261107_kernel-reuse.md) | 往来账龄、资产计提与独立复核记账、尾差/有效期/审计/刷新 | 历史候选 `36e164d9…`；两项保留失败已在 2026-11-08 收口并重跑相关回归，旧记录不改写为通过 |
| [07–12 同候选恢复与容量](TASKS0712_RECOVERY_CAPACITY_ACCEPTANCE_20261107.md) | 完整恢复、PG16/17、50 并发 HTTP、200 家批量及 30 分钟连续读取；重跑 01–12 和浏览器 | 历史候选 `66eb1619…` 本地通过；本轮源代码已变化，不继承为当前完整恢复/容量结论 |
| [试点与内功 07–12](TASKS0712_ACCEPTANCE_20261107.md) | 统计、能力边界、录入、测试、自检、运行、助手证据；保留 01–06 固定回归 | 历史候选 `82d79c20…`；固定回归已随当前恢复与容量验收重跑，旧记录保留 |
| [邀请、回执与政策 04–06](TASKS0406_ACCEPTANCE_20261107.md) | 受控邀请、送达证据、审核分类；保留 01–03 回归 | 历史候选 `31d2256d…` 的本地验收；固定用例已随 07–12 重跑 |
| [待办办理 01–03](TASKS0103_ACCEPTANCE_20261107.md) | 待办直达、返回刷新、持续门禁 | 历史候选 `aae0f107…` 的本地验收；固定用例已随 04–06 重跑 |
| [IMP 最终修补](IMP_REPAIR_ACCEPTANCE_20261106.md) | 上一候选的完整恢复、分析与容量证据 | 历史本地验收；不是本轮候选的全量发布证明 |
| [IMP07–09 阶段记录](IMP_INTEGRATED_STATUS_20261106_imp0709-r2.md) | 保存问题发现与修复经过 | 已被最终修补报告取代，保留原始数值 |
| [IMP09 阶段容量](IMP09_INTEGRATED_ACCEPTANCE_20261106_imp0709-r2.md) | 保存旧候选负载结果 | 已被最终修补报告取代，不能引用为当前容量 |

任何后续源码变化都需重新核对候选指纹。远端 CI、生产发布、真实渠道与真实客户试点均不得由本地通过推断。

## 持续门禁与执行入口

- 改动快检：`python scripts/test_accounting_offline.py nexus_backend/tests/test_task_journey.py nexus_backend/tests/test_delivery_followups.py nexus_backend/tests/test_dcp_reliability_gate.py -p scripts.qa_no_skip -q`；`npx vitest run src/task-journey.test.ts src/delivery-followups.test.ts src/workspace-progress.test.ts src/workspace-types.test.ts src/firm-inbox-contract.test.ts`。
- 双版本动态门禁：复用 `scripts/ak05_postgres_gate.py prepare` 创建显式本地隔离库，再对每个版本执行 `python scripts/dcp_reliability_gate.py --suite tasks --major 16 --config <本地四角色配置> --out <本次新目录>`，17 同理。配置不可上传；报告仅保留配置摘要。固定 35 个用例（01–03 的 13 项 + 04–06 的 17 项 + 07–12 的 5 项），拒绝跳过、重复、替换、错版本及运行中候选变化。
- 桌面／手机、开发／构建预览：`node scripts/run_e2e.mjs --mode both --suite tasks`。复用既有运行器和精确用例验证器，固定 20 个用例／模式，拒绝跳过和重试变绿。构建与源码摘要随报告保存。
- 04–06 快检增加 `nexus_backend/tests/test_tasks0406_invites.py`、`test_tasks0406_receipts.py`、`test_tasks0406_review.py` 和 `src/tasks0406.test.ts`；实际最终测试清单和证据见 04–06 报告。
- 夜间／完整集成继续使用已有 Accounting foundation、QA 与 P01 门禁，不另造一套业务测试。
- 07–12 新增 `local-quick.yml` 和 `env_doctor.py --json`，快速反馈不替代完整门禁。层级约定见 `scripts/test_layers.json` 和 [本地说明](TASKS0712_LOCAL_GUIDE.md)。
- 发布前：对同一完整候选重跑所需 PG、联合恢复、浏览器及容量门槛，获授权推送后核对远端 CI；本轮没有推送或发布授权。

CI 的 Accounting foundation 已接入 tasks PG16/17 矩阵和两个浏览器模式；工作流文件接线不等于远端已经执行通过。

2026-11-09：finance 固定门槛现为 37 项（原 27 + 资产核对 10），沿用既有 PG16/17 工作流入口。完整恢复最低迁移 PG 222 / SQLite 139，新增八类财务表的非空恢复与恢复后继续办理断言。最终证据见本轮报告；远端 CI 尚未运行。

2026-11-08：C01 直接执行 `python scripts/c01_postgres_gate.py --config <本地四角色源配置> --out <新的证据目录>`，入口自动新建一个独立库，不再直接向源库累积夹具。私有配置独立存放；固定 34 项、最小权限、迁移完整性和无跳过要求不变，证据改为完整前后端候选。其他门禁仍沿用各自既有准备流程，不能据此视为都已采用新入口。
