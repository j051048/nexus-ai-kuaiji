<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# OPT15 出租车双期试点：五法人×五岗位×跨年连续双期本地合成演练报告

> 任务：`t15 / OPT15`（执行人：pilot-verifier；attempt `f6854ad9-c1a1-466b-946a-b3ea80ac60d6`）。  
> 结论：**本地合成演练完成，真实试点未验证。** 本次全部主体、人员、账号、金额、时间与工时均为本机虚构合成样本；没有真实客户授权、真实签认阈值、真实样本或真实外部通道。授权/阈值/真实证据缺失时 F4 门禁仍按预期阻塞（退出码 2），本报告不构成真实试点通过、L3 扩大或推广建议。

## 1. 范围、边界与执行环境

- **范围**：5 家独立虚构法人（`OPT15合成法人1..5`），每家 5 个岗位 A–E，各自持有 2 个连续跨年期间账套（2026-12、2027-01），即 5 法人 × 2 期间 = 10 个账套-期间样本；10 本账套各有独立 book_id，同一法人同组 5 人跨两期连续作业。
- **流程版本**：`OPT15-local-synthetic-v1`；业务全部经真实后端 HTTP 契约（`nexus_backend/tests/test_opt15_pilot_dual_period.py` 复用 `p02_business_fixture.py` 的 `seed_nonzero_flow` 与 `complete_close_delivery`），不是纯单元 mock。
- **环境**：本地隔离 SQLite（pytest `tmp_path` + 隔离本地身份夹具）、隔离 PG16.15（127.0.0.1:25731）与 PG17.11（127.0.0.1:25732）；原件经本地适配器写入测试专属 `originals` 目录（`ACCOUNTING_ATTACHMENT_ROOT`），**仅为本地目录存储，不是对象存储**；未接真实服务/银行/税局/OA，未提交、未推送、未部署。
- **产品代码边界**：未修改产品代码或迁移（曾试加迁移，已删除并恢复旧库重迁移；最终 `git status` 无 274/368 残留）。本次只新增/修改测试、E2E 规格、报告与 `tmp_test` 证据。
- **真实端未验证（BLOCKED）**：真实客户授权（F4-01..18/A4）、签字阈值（F4S-01..03/九项阈值）、真实可追溯试点指标/样本/工时、对象存储与异地恢复、真实通知通道、真实客户签字与真实切换均未取得，全部保持 BLOCKED/NOT_RUN。

## 2. 五岗位与最终生效矩阵

每法人 5 人，A–E 为独立虚构账号；按产品规则逐账套配置职责岗位、资金授权、付款/凭证岗位与账套成员角色。最终能力由 `GET /api/books/{id}/permission-matrix` 逐账套逐人断言，全部 `conflicts == []`（E 的隐含编辑能力残余单列披露，不计入零冲突宣称）。

| 岗位 | 人员（合成） | 基础角色（事务所/账套） | 职责岗位/显式授权 | 最终能力（read/edit/review/export/pay/approve/voucher_prepare/voucher_review） | 演练职责 |
|---|---|---|---|---|---|
| A | 法人n-档案管理岗-A | reviewer / viewer | 职责岗 `archive_manager` | 1/0/0/1/0/0/0/0 | 出档与调度、原件归档（能力经矩阵断言） |
| B | 法人n-核算凭证经办岗-B | operator / editor | 职责岗 `accounting_operator`；凭证岗 `voucher_maker` | 1/1/0/0/0/0/1/0 | 凭证草稿编制、对账核销底稿、业务经办 |
| C | 法人n-税务经办岗-C | operator / editor | 职责岗 `accounting_operator` + `tax_operator` | 1/1/0/0/0/0/0/0 | 税务底稿、申报资料准备 |
| D | 法人n-资金经办出纳-D | operator / editor | 职责岗 `funds_operator`；付款岗 `cashier`；显式资金授权 `payment_maker`；部门审批人 | 1/1/0/0/1/0/0/0 | 资金支付/对账、部门审批（仅制单，不自批） |
| E | 法人n-复核员-E | reviewer / reviewer | **无职责复核岗**（授予 `review_supervisor` 被拒 409）；显式资金授权 `payment_approver` | 1/1/1/0/0/1/0/0 | 独立复核、过账、导出/出档签收校验、资金审批（基础 reviewer 隐含 edit=true 为已知残余） |
| 第六人（非五岗） | OPT15合成事务所负责人 | owner/管理员 | 事务所管理者 | 管理者能力 | 报告编制与预检（`report_preparer`/`preflight`），以及岗位授权/撤权操作 |

> 说明：实际 `complete_close_delivery` 链路中，`report_preparer`、`preflight` 使用了第六人 owner，`reviewer`/`poster`/`exporter`/`export_check` 使用 E，`employee`/`accountant` 使用 B，`department` 使用 D，`finance` 使用 C，客户签收使用各法人外部签收人（只读）。因此“仅靠五岗位独立完成所有正式动作”**未被本演练证明**；A 的导出能力仅由矩阵断言验证，实际导出动作由 E 执行。凡 owner/E 代办的额外工时在工时模型中应单列，不能伪装成五岗内完成。

## 3. 双期真实链路与隔离验证

`_prepare_matrix` 为 5 法人各建 2 个期间账套（2026-12、2027-01）、5 岗位团队、客户签收人与无关企业/外部账号；`_run_flows` 逐法人逐期通过 HTTP 执行：

开账与期初余额 → 导入与核验 → 单据与独立复核 → 过账 → 对账核销 → 税务底稿 → 月结与报表 → 试算/报表 → 出档 → 客户签收。

实际断言结果（SQLite 与 PG16/PG17 均通过）：

- 5 法人 × 2 期 = 10 个账套样本均完成；10 本账套全部 `close_status=locked`、`report_status=published`、`customer_acknowledged=true`、`package_version=1`，10 个唯一凭证、10 个唯一月结包；去重原件 ≥20 个（本地目录文件）。
- 每法人、每账套 5 岗位权限逐项匹配期望（`EXPECTED_CAPS`），`archive.managed=true`、`funding.mode=explicit`；跨法人隔离：下一法人经办读取本法人的权限矩阵/试算被拒（403/404），无关账号读取业务事件被拒（403/404）。
- 两期参数不同且连续跨年：2026-12 与 2027-01 使用各自期间、原始单据号、开账日、到期日与跨期负数开关（第二期跳过跨期负数用例），不是复制同一期数据。
- 电子原件与归档：本地隔离目录生成并去重，满足 `>=20` 原件断言；但对象存储版本/留存/跨域恢复未验证（BLOCKED）。

## 4. 职责分离、冲突拒绝与缺岗替补（逐项实测）

在法人 1 的账套上实测（其余法人同一矩阵由权限矩阵断言覆盖，但请假流程未逐法人重复）：

- **拒绝兼任**：B/C/D/E 授予 `review_supervisor` 均 409；A 授予 `accounting_operator` 409；E 授予 `accounting_operator` 409；D 授予 `archive_manager` 409；A 授予 `funds_operator` 409；B（非管理者）代授职责岗 403；D 授予 `treasury_approver` 409。以上均通过真实 HTTP 契约，失败响应不写权。
- **产品缺口 1（E 编辑能力残余）**：E 为满足独立复核与受限 PG 行级策略可用基础会员 `reviewer/reviewer`，但该基础角色隐含 `edit=true`，且因此不能授予职责复核岗（409）。本次以补偿控制（E 不编制本人复核的凭证、不用于编制/维护底稿）在合成演练中继续，并列为真实试点前必须由产品/合规关闭或书面接受的阻断发现。
- **产品缺口 2（付款岗位冲突检查漏查基础复核）**：E 被授予付款岗 `cashier` 返回 200（`treasury/roles.py` 仅检查职责岗，未检查基础 review 角色）；测试立即撤销授权并记录为真实产品缺口，不把它当作分离通过，也不在演练中让 E 付款。
- **流程约束**：正式过账/报告写操作需要 `review` 权限；B 无 `review`（仅职责经办），无法独自完成正式过账，实际由 E 复核并过账、owner 负责报告编制/预检；相关代办工时应单列，五岗独立全覆盖未成立。
- **E 请假与临时替补**：撤销 E 的账套成员资格后，E 的 read/edit/review/approve_payment 立即全部为 false，读取试算返回 403/404；A/B/C/D 申请复核主管均 409，五岗内无人可合规补位。显式新增独立 `reviewer` 临时替补后，替补 `review=true`、`pay=false`（同时披露其 `edit=true` 残余）；恢复 E 并撤销替补后，E 权限恢复、替补从矩阵移除。
- **资金岗位缺岗**：撤销 E 的 `payment_approver` 显式授权后 `approve_payment=false`，D 授予 `payment_approver` 409（制单人不能自批/自动补位）；撤销 D 的 `payment_maker` 授权后 `pay=false`。缺岗不自动补权，真实试点需签认替补名单、时限与撤权。

## 5. 指标口径、合成工时与参数化工作量对照

### 5.1 指标真实性（OPT05 口径与 F4 门禁）

- 比率按法人、账套、期间、流程版本、样本唯一标识核算，由分子/分母重算并与样本台账核对；分母包含失败、异常、转人工合格样本；无有效分母不得出结论；本期分组同时拆分自动处理、一次通过、正式完成、异常、人工改动、驳回（实现与测试见 `nexus_backend/tests/test_opt05_*`、`scripts/f4_pilot_gate.py` 及其测试，本任务未改动这些产品代码）。
- 展示分子、分母与来源更新时间；单月只作观测，连续双月才进入扩面判定；流程历时与有效工时分开（排除队列/补件/复核/机器等待、后台闲置、并行重复计时）。
- 本次对空模板运行 `scripts/f4_pilot_gate.py --as-of 2027-02-15`：退出码 2，`blocked_reasons` 明确列出 18 项未确认授权、3 项未签认签署、9 项未签认阈值、缺少真实指标/样本/工时证据；证明正式入口拒收空白/虚构证据。日志：`tmp_test/fsc-opt/20261217-opt15/f4-gate-blank-templates.log`。
- 合成数据与真实证据严格分层：所有 OPT15 CSV 均标注 `synthetic` / `SYNTHETIC-LOCAL-NO-REAL-AUTH` / `real_pilot=NO`；没有手填 `authorized_real=true`、没有手工 `authorized_real` 字段、未以合成样本填充 F4 真实模板。

### 5.2 合成工时拆分（非真实计时）

`tmp_test/fsc-opt/20261217-opt15/build_synthetic_artifacts.py` 生成 60 条事件（5 法人 × 2 期 × 5 岗位 + 10 条跨夜等待）与 50 行汇总：

- 有效工时参数：A 15、C 30、D 32、B 40+2×期、E 25+2×期（分钟/法人/期）；每法人每期有效 146（2026-12）与 150（2027-01）分钟，5 法人×2 期直接任务有效工时合计 **1,480 分钟**。
- 流程历时：E 独立复核每法人每期跨夜等待 960 分钟（有效工时 0），10 组合计等待 **9,600 分钟**；流程历时合计 **11,080 分钟**，与有效工时明确分列。
- **重要声明**：这些分钟数是脚本中的合成情景参数（`provenance=synthetic_scenario_parameter`），不是真实用户计时或真实试点观测；真实试点必须在授权后采集事件证据并由 F4 门禁校验。

### 5.3 参数化工作量对照（不得预设五人足够）

| 情景（合成假设） | 固定人数 | 名义在册容量（分钟/双月） | 直接任务有效工时 | 替补/交接工时 | 相对 15 人月名义容量 | 缺岗覆盖结论 |
|---|---:|---:|---:|---:|---:|---|
| 原十五人月口径（参数基线） | 15 | 216,000 | 待真实采集 | 待真实采集 | 0% | 仅公式基线，非真实测量 |
| 五人独立（无替补/第六人） | 5 | 72,000 | 1,480 | 0 | -66.67%（名义容量，非真实减员） | **不通过**：E 请假后无合格复核人，法人1账套月结/出档只能暂停或新增独立复核人；其他岗位不能合法代办 |
| 五人 + 合规临时独立复核替补 | 5+替补 | 72,000 | 1,480 | 960（2 班×480，合成参数） | -66.22%（含替补名义工时） | 合成测试验证替补可补位并按时撤权，但依赖可用替补与审批，增加交接；真实耗时未测 |
| 六人固定（每法人增备份复核岗） | 6 | 86,400 | 1,480 | 0 | -60.00%（名义容量） | 合成测试验证固定备份可覆盖缺岗；须评估成本/利用率，不能据此定编 |

> 结论：五人独立在复核岗请假场景不满足连续覆盖；替补或六人可覆盖控制风险但均未被证明是真实最优配置。真实定编须以真实试点采集的有效工时、等待、交接成本与缺岗频率校准，不得用本表合成假设定编。

### 5.4 证据工件清单

全部位于 `tmp_test/fsc-opt/20261217-opt15/`：

| 文件 | 行数 | 说明 |
|---|---:|---|
| `matrix-5x5.csv` | 25 | 5 法人 × 5 岗位最终能力/冲突/来源，`authorization_ref=SYNTHETIC-LOCAL-NO-REAL-AUTH` |
| `dual-period-checks.csv` | 10 | 每法人每期间样本唯一标识、流程版本与链路断言；原件为全局去重 ≥20，非按法人拆分 |
| `worktime-events-synthetic.csv` | 60 | 合成事件（有效工作、跨夜等待），分开记录 |
| `worktime-summary-synthetic.csv` | 50 | 每法人/期/岗位汇总、来源更新时间 |
| `scenario-comparison.csv` | 4 | 四人月/五人/五人+替补/六人参数化对照 |
| `weekly-issues-synthetic.csv` | 6 | 周问题清单（产品缺口、存储/授权阻塞），全部标注合成观察 |
| `f4-synthetic-evidence-manifest.csv` | 11 | 合成证据索引（路径、SHA-256、合成标记、是否存在） |

## 6. 浏览器真实页面证据（桌面 1440 与手机 390）

- `e2e/opt15-five-role-pilot.spec.ts` 通过真实前端页面（`/workspace/ledger` → 设置 → 分管权限矩阵 → 账套分工）操作用户授权与撤销：
  1. 选择吴倩（基础 reviewer 隐含 edit）+ 职责岗“复核主管”，PUT `/api/books/{id}/duty-roles/{uid}` 返回 409，页面显示“复核职责岗位必须与经办职责分离，不得授予已具备编辑权限或经办岗位的账号”。
  2. 通过真实 API 将虚构员工陈晓雨设为事务所 `reviewer` + 该书 `viewer`（无 edit 基础权限，用于验证档案管理岗），页面选择陈晓雨 + “档案管理” + 理由，点击“授予岗位职责”返回 200；矩阵行出现“档案管理”，授权记录 `data-state=active`，截图 `e2e-duty-role-1440.png`、`e2e-duty-role-390.png`。
  3. 刷新后重新选中该授权，点击“撤销所选岗位”返回 200；授权记录 `data-state=revoked` 含“档案管理”，矩阵行移除该岗位；`finally` 清理账套/事务所成员关系。
- 实跑 LOG：`e2e-opt15-5.log`（`npx playwright test e2e/opt15-five-role-pilot.spec.ts --reporter=line`，exit 0，**2 passed / 43.3s**，desktop 1440 与 mobile 390 各 1 例；截图在 2026-12-17 04:18 生成）。
- 失败留痕（不充当通过证据）：`e2e-opt15.log`～`e2e-opt15-4.log` 记录了逐步定位过程——初始 `/workspace/review` 不加载全局 workbench、表单重置后撤销未重新选择、成功提示使用 `ROLE_TEXT` 键名 `archive_manager` 而非中文标签导致断言超时；均已修复后重跑 `e2e-opt15-5.log` 通过。手机宽度为 390×900 视口模拟，非真实手机/真机。

## 7. 周问题清单与真实试点阻断项

详见 `weekly-issues-synthetic.csv`（6 项）：

1. **ISS-01**：E 基础复核隐含 edit → 职责复核主管授予 409；真实试点前需产品/合规确认补偿控制或改权限模型。
2. **ISS-02**：付款岗位冲突检查漏查基础 review，E 可被授 `cashier`（200，已立即撤权）→ 真实试点阻断项，需产品修复。
3. **ISS-03**：B 无 review 权限，正式过账/报告写操作需 E/owner 代办，五岗独立全覆盖不成立；需单列代办工时。
4. **ISS-04**：缺岗无自动补齐；E 请假仅演练法人1单账套，须暂停或显式独立替补并限时撤权；真实试点须签认替补名单与时限。
5. **ISS-05（BLOCKED）**：对象存储与异地恢复未配置，仅本地目录 `ACCOUNTING_ATTACHMENT_ROOT`；不得称为对象存储，真实试点前必须完成。
6. **ISS-06（BLOCKED）**：真实授权、签字阈值、真实样本、真实客户签认全部缺失；本次仅本地合成，不接真实服务。

## 8. 切换与回退演练

- **已完成（桌面推演/清单核对）**：对照 `docs/pilot/templates/f4_pilot_switch_rollback_plan.md` 核对切换/回滚步骤与触发条件（账务权威切换、L3 白名单仅人工操作、异常/越权写入触发回滚、冻结审计与差异归档）；本演练未改变任何 L3 白名单、账务权威或全局权限，仅在测试隔离账套内完成授权/撤销并清理。
- **未执行（NOT_RUN）**：真实环境账务权威切换、回滚实机执行、真实通知与签字确认未做，因为真实授权/阈值/对象存储/客户签认均缺失，且本环境不接真实服务；模板签字栏保持空模板，不能视为已签回滚方案。回退原则与步骤留待真实试点获批后由客户/事务所签字并执行。

## 9. 验证命令与结果

| 检查 | 命令摘要 | 退出码 / 结果 | 证据 |
|---|---|---|---|
| OPT15 SQLite 本地全链路 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt15_pilot_dual_period.py -k "not pg" -q` | exit 0；`1 passed, 2 deselected`（178.65s） | `local-test5.log` |
| OPT15 PG16 + PG17 | `OPT15_PG16_CONFIG=tmp_test/fsc-opt/20261217-opt15/pg16.json OPT15_PG17_CONFIG=tmp_test/fsc-opt/20261217-opt15/pg17.json .venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt15_pilot_dual_period.py -k "_pg" -q` | exit 0；`2 passed, 1 deselected`（326.46s） | `pg-test4.log` |
| 浏览器真实页面 | `npx playwright test e2e/opt15-five-role-pilot.spec.ts --reporter=line` | exit 0；`2 passed`（最终格式整理后复跑 41.8s，首轮通过 43.3s） | `e2e-opt15-5.log`、`e2e-duty-role-1440.png`、`e2e-duty-role-390.png` |
| F4 空模板门禁阻塞 | `PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe scripts/f4_pilot_gate.py --as-of 2027-02-15` | exit 2（预期 blocked：18 授权/3 签署/9 阈值/真实证据缺失） | `f4-gate-blank-templates.log` |
| 合成工件生成 | `.venv/Scripts/python.exe tmp_test/fsc-opt/20261217-opt15/build_synthetic_artifacts.py` | exit 0；7 个 CSV 生成并写入 SHA-256 清单 | `f4-synthetic-evidence-manifest.csv` |
| 格式与静态检查 | `npx prettier --check e2e/opt15-five-role-pilot.spec.ts`；`npx eslint e2e/opt15-five-role-pilot.spec.ts`；`.venv/Scripts/python.exe -m ruff check nexus_backend/tests/test_opt15_pilot_dual_period.py nexus_backend/tests/p02_business_fixture.py`；`.venv/Scripts/python.exe -m ruff format --check nexus_backend/tests/test_opt15_pilot_dual_period.py nexus_backend/tests/p02_business_fixture.py`；`git diff --check` | 全部 exit 0：Prettier 通过；ESLint 0 errors（1 条既有“文件未匹配配置故忽略”warning）；Ruff check 通过；Ruff format 两文件均已格式化；git diff --check 通过（仅并行文件 CRLF 提示） | 见台账 OPT15 段 |

## 10. 结论与未完成项

- **本地合成演练完成**：五法人×五岗位×连续跨年双期通过真实 HTTP API 在本地 SQLite 与隔离 PG16/PG17 上跑通；职责分离/冲突拒绝/缺岗替补/关键授权撤销/跨法人隔离有实测；桌面+手机真实页面授权撤销通过；合成指标/工时/问题清单/证据索引齐全；F4 门禁对空/虚构证据保持阻塞。
- **真实试点未验证**：无真实授权、无签字阈值、无真实样本/工时/签认，真实试点结论 NOT_RUN；对象存储/异地恢复 BLOCKED；真实切换/回滚 NOT_RUN。
- **产品缺口需关闭**：E 基础 reviewer 编辑残余与 `review_supervisor` 409；付款岗位冲突未检查基础 review；五岗独立无法覆盖全部正式动作（需 E/owner 代办并单列工时）。这些是真实试点前必须由产品/合规处理的阻断或风险项。
- **未做**：真实客户数据/外部服务/银行/税局/OA/通知；真实资产存储与恢复；真实手机真机（仅 390 视口模拟）；其余法人逐一请假演练（仅法人1单账套演练）；真实环境切换回滚。

## 11. 追加说明：ISS-02 付款岗位冲突门禁修复（t25，2026-12-17）

本段仅追加修复后的事实与复验证据；上文第 4 节（产品缺口 2）与第 7 节 ISS-02 的原始披露作为当时演练记录保留，不回改。

- **修复**：`nexus_backend/app/treasury/roles.py` 的 `PaymentRoleService.grant` 现在先读取目标账号在该账套的实际权限，`_check_duty_conflicts` 在授予 `cashier` 时若目标 `permissions["review"]` 为真（涵盖基础复核 `reviewer`、管理者自动管理、复核职责岗 `review_supervisor`、临时复核委托等）即返回 409，且不写岗位记录和审计事件；出纳与资金审批人、档案管理岗等既有冲突检查保持不变。`nexus_backend/app/accounting/duty_roles.py` 的 `DutyRoleService._conflicts` 同步对 `cashier` 持有者用 `AccessControl.permissions` 复核有效 `review` 能力并给出冲突提示，使职责矩阵与实际门禁口径一致。
- **回归覆盖**：`nexus_backend/tests/test_b05_payment_roles.py` 参数化断言 `(reviewer, reviewer)` 与 `(admin, reviewer)`（含管理者自动管理）授予 `cashier` 均为 409；并在同一测试中通过真实 HTTP 接口验证改权路径：基础复核员授出纳被拒→账套角色降为 `viewer` 后可授出纳→撤销→恢复为同一岗位 ID→再升回 `reviewer` 后权限矩阵 `conflicts` 出现“复核与出纳职责必须分离”，防止通过改权绕过冲突门禁。`nexus_backend/tests/test_opt02_funding_sources.py` 继续验证显式资金授权边界；`nexus_backend/tests/test_b05_payment_roles.py` 的测试夹具调整为独立出纳账号（原 `accountant` 不再兼任出纳），显式授权用例的制单人改用 `accountant`。
- **修复前留痕**（不充当通过证据）：`tmp_test/fsc-opt/20261217-opt15-iss02-fix/logs/prefix-bug-evidence-from-opt15-local-test3.txt`（摘自 t15 既有 `local-test3.log`，旧代码对 E 授予 `cashier` 返回 200，期望 409）。
- **复验命令与结果**（日志目录 `tmp_test/fsc-opt/20261217-opt15-iss02-fix/logs/`）：

| 检查 | 命令摘要 | 结果 | 日志 |
|---|---|---|---|
| 定向后端回归 | `.venv/Scripts/python.exe -m pytest tests/test_b05_payment_roles.py tests/test_b7_duty_roles.py tests/test_opt02_funding_sources.py -q`（在 `nexus_backend` 下） | exit 0；28 passed（103.71s） | `targeted-3files.log` |
| 格式化后复跑 | `.venv/Scripts/python.exe -m pytest tests/test_b05_payment_roles.py tests/test_opt02_funding_sources.py -q`（在 `nexus_backend` 下） | exit 0；20 passed（80.15s） | `targeted-post-format.log` |
| 付款岗位最终复跑 | `.venv/Scripts/python.exe -m pytest tests/test_b05_payment_roles.py -q`（在 `nexus_backend` 下） | exit 0；8 passed（34.86s） | `test-b05-payment-roles-final.log` |
| OPT15 本地全流程 | `.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt15_pilot_dual_period.py -q`（仓库根） | exit 0；1 passed, 2 skipped（200.30s；跳过项为未设 PG 配置的 PG 参数化用例） | `opt15-local2.log` |
| OPT15 隔离 PG16.15 + PG17.11 | `OPT15_PG16_CONFIG=tmp_test/fsc-opt/20261217-opt15/pg16.json OPT15_PG17_CONFIG=tmp_test/fsc-opt/20261217-opt15/pg17.json .venv/Scripts/python.exe -m pytest nexus_backend/tests/test_opt15_pilot_dual_period.py -k "_pg" -q`（仓库根） | exit 0；2 passed（320.27s） | `opt15-pg3.log` |
| 静态与空白检查 | `.venv/Scripts/ruff.exe check`（`roles.py`、`duty_roles.py`、`test_b05_payment_roles.py`、`test_b7_duty_roles.py`、`test_opt02_funding_sources.py`、`test_opt15_pilot_dual_period.py`）；`git diff --check`（同范围） | 均 exit 0；修改的 `roles.py`、`test_b05_payment_roles.py`、`test_opt02_funding_sources.py`、`test_opt15_pilot_dual_period.py` 经 Ruff format 检查通过 | 台账 t25 段 |

- **失败轮留痕（不计为通过）**：`opt15-pg.log`（PG 下测试脚本直接 `db.transaction()` 未传 actor 触发 `ValueError`）与 `opt15-pg2.log`（改用 `system=True` 后无该表权限）均为测试脚本读取方式问题；改为 `db.transaction(actor=env.owner_actor)` 经 RLS 读取同账套后 `opt15-pg3.log` 通过，断言口径未放宽。`duty_roles.py`、`test_b7_duty_roles.py` 在 HEAD 即存在 Ruff format 差异，未做无关整文件重排。
- **结论**：ISS-02 所披露的 `cashier` 授予漏查基础复核权限已修复并有 API、冲突矩阵、权限矩阵与 OPT15 本地/PG16/PG17 回归证据；ISSUE 记录中的其他缺口（ISS-01、ISS-03～ISS-06）不因本修复改变。本次未提交、未推送、未部署、不接真实服务。
