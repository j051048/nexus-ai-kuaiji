<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# OPT16 五法人复制验证与参数化模板试点（本地合成演练）

- 日期：2026-12-17；任务：t16 / OPT16；执行：pilot-verifier（attempt `d74f58e2-bc23-4a9b-91f0-927f442d145a`）。
- 任务书：`docs/OPT01_OPT16_DEEPSEEK_EXECUTION_PROMPT_20261216.md`。状态：本地合成演练完成，真实试点未验证；未提交、未推送、未部署、未接真实服务。
- 本包不改产品代码、不改前端、不新增迁移；新增后端测试夹具与文档/证据工件。

## 1. 结论摘要

1. **本地合成演练完成，真实试点未验证。** 在本地 SQLite 与隔离 PG16.15、PG17.11 上，使用 5 家虚构法人（甲乙丙丁戊）、连续跨年双期（2026-12、2027-01）、10 个账套、20 份单据完成参数化模板发布、首次申请、重复运行、复制、切换 T+ 权威、集团范围核验与正式附件入口拒收测试。
2. **五名岗位人员不足，需要第六个账号。** 五名岗位人员 A–E 可承担全部账套操作与模板准备，但产品强制模板评审与落地确认由与创建者不同的独立管理员完成，且所有者/管理员的自动管理权限不能兼任独立复核职责岗（A 若为 owner/admin 会因 `base edit=True` 授 `independent_reviewer` 被 409）。故另设无账套操作权限的 F（事务所第二管理员）完成 6 次模板评审与 10 次落地确认；`five_staff_sufficient=false`、`staff_required_accounts=6`。不能预设五人足够，也不能把 F 的治理工时隐藏为“无”。
3. **参数化模板支持五法人复制，但只限结构/规则。** 4 个既有官方模板（广告、物业、医院集团、出租车）+ 1 个**未确认业态占位合成模板**（基于出租车模板克隆并改 `industry_code`/名称，不含真实客户数据或真实授权）。复制只复制模板结构、科目、岗位规则、服务计划（如有）、模板（如有）和银行账户；不复制事务所成员关系、账套访问、真实授权、科目余额、期初、凭证、原件与签收。测试中断言目标账套既有 `accounts=10`、`book_access` 5 条原样、`company_memberships=0`、`payment_roles=0`、`documents=0`、`policies=0` 不变。
4. **首次申请、重复运行、部分失败恢复、权限冲突、历史版本、公司切换、集团范围与原件拒收均有实测证据**，同时存在明确限制：复制跨步骤非原子（模板落库后后续步骤失败需幂等重试补齐）；无专用结构化模板 diff API（以版本历史/旧版只读+配置对比体现）；集团仅验证 worksheet 范围与未报状态，未运行完整合并报表/抵销；原件仅本地目录入口，非对象存储/真实原件/恶意扫描验收。
5. **实际降幅算术值 99.60%，但不给降配/定编结论。** 同口径 15 人月参数基线为 216,000 分钟（15 人×2 月×20 工作日×360 有效分钟/日）；试点按显式虚构动作参数折算模型工时 870 分钟；1−870/216,000=99.60%。但基线只有名义容量公式、无同量真实测时；试点是本地合成 5 法人×2 期及接口调用，非真实客户同量人工工时；实测事件耗时合计 0.645 分钟仅为服务/接口延迟；月末峰值、请假、复核等待、异常返工、加班、转移工时均**未模拟/未观测**。工作量、客户组合、质量均不可比，**不降配、不定编**。

## 2. 范围与任务设计

- **法人（虚构）**：合成甲广告有限公司、合成乙物业有限公司、合成丙医院有限公司、合成丁出租车有限公司、合成戊未确认业态有限公司（均为 OPT16 虚构，税号 `SYN-OPT16-*`）。
- **期间**：2026-12、2027-01；每家法人两个账套。
- **模板键**：`advertising_service`、`property_service`、`hospital_group`、`taxi_transport`、`opt16_unconfirmed_placeholder`。
- **版本与差异**：物业模板在两期之间发布 v2：首张单据模板 `sample_amount` 由 2400.00 改为 2600.00（`config_sha256=0139036a3863013ca4841436f15b4632d56c1b584a43eabd3f40f2c91e18e157`）；v1 保留为 `superseded`，旧申请保持 `pack_version=1`，物业第二期新申请使用 `pack_version=2`（期望入账金额由 440000 分变为 460000 分）。`template-version-diff.json` 记录此合成差异；产品无专用 diff API，依赖版本历史与配置对比。
- **五岗位人员 A–E（合成）**：
  - A：事务所复核员 + 账套只读（viewer）；模板自动授 `independent_reviewer` 职责岗，负责单据独立复核。
  - B/C/D：事务所经办（operator）+ 账套编辑（editor）；模板授 `voucher_maker`、`cashier`、`accounting_operator` 职责/资金岗；按轮转承担 20 份单据的制单与凭证生成。
  - E：事务所所有者 + 账套复核（reviewer）；模板创建/提交/申请/准备/凭证复核/权威切换；模板授 `voucher_reviewer`。
  - 第六账号 F：事务所第二管理员（admin，无账套访问）；独立模板评审与落地确认，满足双人控制。
- **流程（每个账套-期间真实服务层调用）**：模板发布（E 创建/提交，F 评审发布）→ 应用创建（含幂等重放；同输入重放返回原申请，不同幂等键重复 409）→ 准备（验证阶段 policies/accounts/opening 均为 0）→ 显式出纳授权冲突校验（给 A/E 授 cashier 均 409，与 OPT15 ISS-02 修复后一致）→ E 自确认 409 → F 确认 → 读取 pilot_plan → B/C/D 创建并提交单据（2 张/账套）→ maker 越权审批 403 → A 独立审批 → maker 生成凭证 → E 复核凭证（`posted`，创建人与复核人不同）→ E pilot verify → E 切换账务权威 → 每账套试算平衡，借贷合计等于模板示例金额之和 → 跨法人 outsider 访问返回 404、账套访问被拒。
- **T+ 权威目标**：法人 1、2、5 目标 `external`（首期 `switched=True`，第二期 `already_current=True`、`switched=False`）；法人 3、4 目标 `ours`（两期均 `already_current=True`、`switched=False`）。
- **复制场景**：源为法人1/2026-12，目标为法人5/2026-12；目标预置 10 个科目、5 个账套成员、0 支付岗/单据/政策；源有 1 个差旅模板（6602.03 借 / 1002 贷，借贷各 200.00）与 1 个银行账户实体；`OnboardingService.copy_catalog_templates` 执行前先 `preview`（待复制银行 1、模板 0、服务计划 False，`ready=False`，无写入）；随后在 `_copy_material_templates` 注入 `RuntimeError("模拟复制中断（OPT16 合成故障注入）")`，验证模板已落库 1 条、银行 0、其余资源快照不变；恢复后重试 `copied=0, skipped=1, bank_accounts=1, bank_accounts_skipped=0`；再次重复全部跳过；同公司复制 422、来源不可见/不存在 404。
- **集团合并**：E 调 `ConsolidationService.worksheet(2026-12, 五法人)`；5 家可见、全部 `opened` 且 `book_count=1`、`reviewed_book_count=0`、`reporting_status=not_reported`；`report_runs=0`、无虚构合并数；混入外部法人后 requested=6/accessible=5/denied=1 且 `denied_companies=[外部法人]`；外部所账号调用返回 404（不泄露法人存在）。
- **正式附件入口**：`create_app(seed=True, attachment_root=本地临时目录)` + 真实 HTTP 附件上传/下载测试；4 类合成非法原件（伪造 PDF 内容、MZ 头 PDF、`.exe` 声明 PDF、PDF 内容声明 PNG）均 422 并匹配关键字、无残留附件记录/文件；合法合成 PDF 201、sha256 校验、版本递增、原件落盘本地目录，下载无令牌 401/有令牌 200；`storage_backend=local_directory_not_object_storage`。

## 3. 实跑结果

测试文件：`nexus_backend/tests/test_opt16_five_entity_replication.py`（新增，未提交）。覆盖 4 个本地测试函数 + 1 个 PG 参数化函数（PG16/PG17 各一例）。

| 环境 | 命令（workdir `nexus_backend`） | 结果 | 日志/证据 |
|---|---|---|---|
| 本地 SQLite | `OPT16_EVIDENCE_DIR=../tmp_test/fsc-opt/20261217-opt16 python -m pytest tests/test_opt16_five_entity_replication.py -k "not pg" -q` | exit 0；**4 passed, 2 deselected**（76.97s，最终格式整理后运行） | `tmp_test/fsc-opt/20261217-opt16/local-test3.log`；`five-entity-replication.json`、`catalog-copy.json`、`consolidation.json`、`formal-original-rejection.json` |
| 隔离 PG16.15 | `OPT16_PG16_CONFIG=../tmp_test/fsc-opt/20261217-opt15/pg16.json OPT16_EVIDENCE_DIR=../tmp_test/fsc-opt/20261217-opt16 python -m pytest tests/test_opt16_five_entity_replication.py -k "pg16" -q` | exit 0；**1 passed, 5 deselected**（68.59s） | `pg16-test5.log`；`pg16-core-scenarios.json` |
| 隔离 PG17.11 | `OPT16_PG17_CONFIG=../tmp_test/fsc-opt/20261217-opt15/pg17.json OPT16_EVIDENCE_DIR=../tmp_test/fsc-opt/20261217-opt16 python -m pytest tests/test_opt16_five_entity_replication.py -k "pg17" -q` | exit 0；**1 passed, 5 deselected**（53.35s） | `pg17-test5.log`；`pg17-core-scenarios.json` |

失败轮留痕（不计为通过）：`pg-test1.log` 为 `scripts` 包导入失败（改为 `importlib.util` 显式加载 `scripts/migrate_accounting.py`）；`pg-test2.log` 为同一 PG 库三场景复用相同后缀致税号唯一冲突（改为 `r/c/w` 前缀短后缀）；`pg-test3.log` 为测试直查缺 actor 报 `ValueError`；`pg16-test4.log`/`pg17-test4.log` 为 `system=True` 直查 `accounts` 被拒（改为 `actor=owner` RLS 合法读取）。`pg16-test5.log`、`pg17-test5.log` 为通过轮。`local-test1.log`/`local-test2.log` 为早期本地通过轮（`_snapshot_target` 签名修正前），最终以 `local-test3.log` 为准。

格式/静态检查（最终测试文件）：`.venv/Scripts/ruff.exe check nexus_backend/tests/test_opt16_five_entity_replication.py` exit 0；`.venv/Scripts/ruff.exe format --check` exit 0；`git diff --check` exit 0。本包无前端改动，未运行 Prettier/ESLint/浏览器测试。

## 4. 五法人×两期五岗位负载与工时

证据：`role-workload.csv`（52 行：6 个账号 × 法人 × 期间 + 模板发布行）、`staff-totals.csv`、`modeled-action-parameters.csv`、`time-buckets.csv`、`five-entity-replication.json` 中 178 条真实计时事件（仅记录各服务/接口动作的 `perf_counter` 毫秒耗时）。

| 账号 | 角色定位 | 动作数 | 实测服务耗时（ms） | 虚构参数折算分钟 | 关键动作 |
|---|---|---:|---:|---:|---|
| A | 事务所复核 + 账套只读（独立复核职责岗） | 20 | 2,409.0 | 60.0 | 20 次单据审批（每账套 2 单） |
| B | 事务所经办 + 账套编辑（轮转制单） | 18 | 1,944.8 | 54.0 | 6 单制单/提交/生成凭证 |
| C | 同上 | 21 | 2,335.5 | 63.0 | 7 单制单/提交/生成凭证 |
| D | 同上 | 21 | 2,380.8 | 63.0 | 7 单制单/提交/生成凭证 |
| E | 所有者 + 账套复核 | 82 | 26,836.7 | 460.0 | 模板创建/提交 6+6、应用创建/准备/计划/验证/切换各 10、凭证复核 20 |
| F（第六账号，治理） | 第二管理员，无账套访问 | 16 | 3,316.9 | 170.0 | 模板独立评审 6、落地确认 10 |

- 合计 178 个动作事件，实测服务耗时 38,699.8 ms（0.645 分钟，机器/接口延迟，**不是人工工时**）；显式虚构动作参数折算 870 分钟（14.50 小时），仅用于演示口径，不是时间研究。
- 每法人每期的具体动作明细见 `role-workload.csv`；B/C/D 按 `(法人序号+期间序号+单据序号)%3` 轮转制单，负载分别为 18/21/21 次动作，A 为 20 次独立审批，E 为 82 次（含跨法人模板与治理动作），F 为 16 次治理动作。
- **月末峰值、请假、复核等待、异常返工、额外加班、转移工时**：本次 `time-buckets.csv` 六桶全部为 0，依据分别是 `NOT_SIMULATED`（峰值、请假、加班、转移）与 `NOT_OBSERVED`（复核等待、异常返工），**不得以 0 推断这些工时为零**。测试中授权/复核均同步即时完成，无真实人工排队；黄金链路无驳回/返工；F 为固定治理账号，不属于转移工时。

## 5. 同口径对照与降幅（算术计算，不用于定编）

来源：`scenario-comparison.csv`。

| 情景（合成） | 固定账号数 | 名义在册容量（分钟/双月） | 直接模型工时（分钟） | 相对 15 人月基线算术降幅 | 可比性 | 定编/降配结论 |
|---|---:|---:|---:|---:|---|---|
| 原十五人月参数基线 | 15 | 216,000 | 未采集（仅有公式） | 0.00% | 否 | 仅公式基线，不据此定编 |
| 试点：五岗位 + 第六治理账号 | 6 | 86,400 | 870 | **99.60%** | 否 | **不降配/定编**；仅记录算术结果 |
| 仅五岗位（无第六账号） | 5 | 72,000 | 不可执行 | — | — | 不可执行：模板评审/落地确认双人控制缺岗 |

- 算术：`1 - 870 / 216000 = 99.5972%`（取两位 99.60%）。基线 216,000 分钟 = 15 人×2 月×20 工作日×360 有效分钟/日，沿用 OPT15 台账的合成参数口径。
- **不可比原因**：① 基线为设计假设，无同量真实测时；② 试点是本地合成夹具与接口动作计时，不等于真实客户同量业务的人工工时；③ 未观测月末峰值、请假、复核等待、异常返工、加班、转移；④ 客户组合、行业差异、质量/返工率与真实双期签收均未验证。故不给降配或定编结论，真实试点须以授权采集数据校准。

## 6. 设计目标、证据、依据与扩面判定

完整逐项表见 `tmp_test/fsc-opt/20261217-opt16/design-goals.csv`；摘要：

| 设计目标 | 证据 | 依据 | 结果/判定 |
|---|---|---|---|
| 参数化模板供 5 法人复用（含未确认业态占位） | 5 个模板发布；占位模板明确标注；“第五个法人为未确认业态占位合成模板，不含真实客户数据或真实授权” | 合成 | 通过（合成演练）；不扩面（真实第五业态/授权缺失） |
| 只复制结构/规则，不复制成员/真实授权/余额/密钥/原件/期初/签收 | 复制快照对照 + 故障注入后目标资源不变 | 合成 | 通过（服务层）；不扩面（无真实授权迁移；非原子，靠幂等续跑） |
| 首次申请 + 重复运行幂等 | 10 账套首申、幂等重放、不同 key 409、pack_version v1/v2 断言 | 合成 | 通过；不扩面（真实首户需授权签收） |
| 部分失败恢复 | 注入异常后模板已持久化、其余未变；重试补齐银行并跳过模板；重复复制全跳过 | 合成 | 通过（限本地服务层，不证明生产灾备） |
| 差异/落地预览 | preview 资源计数/blockers，无写入；v1→v2 字段差异与历史版本可读 | 合成 | 部分通过：落地预览+历史版本有；无专用结构化 diff API |
| 权限冲突 | A/E 授 cashier 均 409；自确认 409；maker 越权审批 403；A 不兼管理员 | 合成 | 通过（服务层强制） |
| 历史版本 | 物业 v1 superseded 保留，旧申请 v1、新申请 v2 | 合成 | 通过 |
| 公司切换 | 5 法人×2 期 authority 目标/状态断言（switched / already_current） | 合成 | 通过（合成演练） |
| 集团合并范围诚实 | 5 可见/0 拒绝、全部 `not_reported`、report_runs=0、外部法人显式 denied、外所 404 | 合成 | 通过（仅 worksheet 范围/未报状态）；未运行完整合并报表/抵销 |
| 正式入口拒收虚构原件 | 4 类 422 拒收、无残留；合法合成 PDF 201+sha256+本地落盘/下载鉴权 | 合成（本地目录） | 通过（本地入口）；对象存储/防病毒未验证；不扩面 |
| 五岗位两期混合办理/负载 | 178 事件、10 账套、20 单据；六账号需求与 F 治理工时披露；`role-workload.csv` | 合成 | 演练完成，识别五岗位不足；不预设五人足够 |
| 降幅计算与定编 | 216,000 分钟基线，870 分钟模型工时，算术降幅 99.60%，不可比 | 合成参数 | 已算算术值；不降配/不定编 |
| 峰值/请假/等待/返工/加班/转移 | `time-buckets.csv` 六桶均 0 且注明未模拟/未观测 | 未观测 | GAP，不扩面 |
| 真实客户双期连续运行/签收/授权 | 无 | 无真实证据 | BLOCKED/NOT_RUN，禁止扩面 |
| 浏览器桌面/手机页面 | 未单独执行 OPT16 页面；仅服务层与本地 HTTP 入口 | 合成后端证据 | NOT_RUN（OPT16 浏览器）；沿用 OPT15 页面证据，不冒充 OPT16 浏览器验收 |

## 7. 产品/流程发现与边界

- **产品发现（未改产品代码，仅记录）**：
  1. 模板双人控制要求独立管理员评审/确认；owner/admin 的自动管理权使其 `base edit=True`，不能兼任 `independent_reviewer` 职责岗（409）。因此实际需要“五岗位 + 第二管理员”六个账号；若强行只用五人只能让 owner/admin 代为复核确认或取消职责分离，本演练拒绝该做法并如实披露。
  2. `OnboardingService.copy_catalog_templates` 步骤跨事务：模板复制成功后若后续银行/材料模板复制失败，不会回滚已复制模板；依赖幂等重试跳过已复制项恢复。建议后续评估显式检查点/补偿事务，但本包未改代码。
  3. 产品无专用模板差异 diff 接口；当前通过版本历史、旧版只读与配置字段对比实现可追溯。
  4. 第五业态没有真实已确认模板，本次仅用出租车模板结构克隆为占位并明确标注，不代表真实第五业态模板内容。
- **真实试点阻断/未完成项**：
  - 真实客户授权、客户资料、真实原件与双期签收：缺，真实试点未验证。
  - 对象存储/异地恢复：仍未配置（原件仅本地目录 `ACCOUNTING_ATTACHMENT_ROOT`/临时目录）；真实恶意扫描/病毒防护未验证。
  - 外部 T+ 通道：禁止接入，未执行真实切换/回滚；权威切换仅本地模拟状态。
  - 真实工时测量：未对 15 人月基线或试点人员做时间研究；月末峰值、请假、复核等待、异常返工、加班、转移工时均未观测。
  - 浏览器：OPT16 本轮未运行桌面/手机页面 E2E，仅服务层+本地 HTTP 附件入口实测。
  - 集团合并：只验证 worksheet 范围与未报状态，未执行完整合并报表、抵销和审计出具。
- **未提交/未推送/未部署**：所有测试、文档与证据均为本地变更；无真实服务连接；PG 复用 OPT15 隔离库 `ak01_local_ak05_opt15_pg16/pg17`（端口 25731/25732），不覆盖他人并行改动。

## 8. 证据索引（`tmp_test/fsc-opt/20261217-opt16/`）

- 测试日志：`local-test3.log`（SQLite 4 passed）、`pg16-test5.log`（PG16 1 passed）、`pg17-test5.log`（PG17 1 passed）；早期失败/中间轮日志 `local-test1.log`、`local-test2.log`、`pg-test1.log`、`pg-test2.log`、`pg-test3.log`、`pg16-test4.log`、`pg17-test4.log` 保留留痕。
- 证据 JSON：`five-entity-replication.json`（178 条事件、10 申请、模板版本、六账号结论）、`catalog-copy.json`（preview/故障注入/续跑/隔离快照）、`consolidation.json`、`formal-original-rejection.json`、`pg16-core-scenarios.json`、`pg17-core-scenarios.json`、`template-version-diff.json`、`summary.json`。
- 汇总表：`role-workload.csv`、`staff-totals.csv`、`modeled-action-parameters.csv`、`time-buckets.csv`、`scenario-comparison.csv`、`design-goals.csv`、`evidence-manifest.json`（SHA-256 清单）。
- 生成脚本：`build_opt16_artifacts.py`（从上述实测 JSON/CSV 派生，虚构参数在脚本中显式标注）。
- 本台账：`docs/FSC_OPT_EXECUTION_STATUS_20261216.md` 的 OPT16 段（仅追加）。
