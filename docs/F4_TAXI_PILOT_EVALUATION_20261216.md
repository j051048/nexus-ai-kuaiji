<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# F4 出租车试点双轨并跑与阶段评估（阻塞交付包）

> 状态：**BLOCKED — 缺少客户授权与真实数据**。按用户 F4 验收与任务约定，当前没有客户授权/真实数据/客户测试凭据/已签认阈值/签字，故如实标记阻塞并交付所需输入清单与模板，不伪造客户数据、签认或试点结果，不用合成演示冒充真实试点。
> 未 commit/push/deploy；未使用真实客户数据或生产凭据；未调用真实模型；未修改历史迁移或回执。

## 1. 本任务产出（可立即使用）

| 文件 | 说明 |
| --- | --- |
| `scripts/f4_pilot_gate.py` | 确定性只读阶段判定脚本：读取四份 CSV，校验授权/签认/阈值/指标完整性与来源，计算 9 项检查和建议结论；默认模板输入输出 `blocked`（退出码 2）；合成/演示/未验证来源 `rejected`（退出码 1）；只给建议，不自动扩大 L3、不改权限/白名单、不自动切换账务权威 |
| `docs/pilot/F4_TAXI_PILOT_KIT.md` | 运行手册：范围与边界、18 项输入/授权清单摘要、模板说明、6 步运行流程、判定口径、当前阻塞清单 |
| `docs/pilot/templates/f4_pilot_inputs_authorization.csv` | 客户输入/授权清单 F4-01..F4-18（责任方、格式、截止时间、状态=待客户输入、evidence_ref 为空） |
| `docs/pilot/templates/f4_pilot_signoffs.csv` | 门禁签认清单 F4S-01..F4S-03（均待签署；F4S-04 阶段评审可选），签字人/日期/证据为空 |
| `docs/pilot/templates/f4_pilot_decision_thresholds.csv` | 9 项阈值签认表（STP 试点/扩大、异常率、人工修正/驳回率、人工时间下降、月结天数、单位成本、越权写入、对账差异分）；`approved_target` 为空，待客户/事务所签认 |
| `docs/pilot/templates/f4_pilot_metrics.csv` | 指标采集表（仅表头）：基线 + 试点 1–2 个月 × 8 项指标；含 `company_id/book_id/process_version/numerator/denominator/updated_at`，`provenance` 必须为 `authorized_real`，须填 `source_ref`/`authorization_ref` |
| `docs/pilot/templates/f4_pilot_scope.csv` | 授权范围表（仅表头）：法人/账套/期间/流程版本/有效期/授权引用/证据 |
| `docs/pilot/templates/f4_pilot_samples.csv` | 样本明细表（仅表头）：sample_id 唯一，逐单拆分自动处理/一次通过/正式完成/异常/人工改动/驳回/直通 |
| `docs/pilot/templates/f4_pilot_worktime_events.csv` | 工时事件流水（仅表头）：事件类型/时间戳/类别/任务/人员，用于估算有效工时与等待时间 |
| `docs/pilot/templates/f4_pilot_evidence_manifest.csv` | 独立证据清单（仅表头）：evidence_ref 唯一、sha256、采集人/时间、授权引用、独立性与核验状态 |
| `docs/pilot/templates/f4_pilot_weekly_issue_log.csv` | 周报问题单/指标差异追溯表（仅表头；含 metric_record_id、source_ref、root_cause、owner、status、resolution） |
| `docs/pilot/templates/f4_pilot_stage_review_checklist.md` | 阶段评审检查表（范围授权/双轨对账/指标追溯/门禁判定/结论签字）；未勾选、待填写 |
| `docs/pilot/templates/f4_pilot_switch_rollback_plan.md` | 切换与回滚方案模板（触发条件、步骤、验证方式、回退点、通知、签字）；待填写、待签字 |
| `nexus_backend/tests/test_f4_taxi_pilot_kit.py` | 脚本与模板契约测试：默认阻塞、空模板不含伪造签认/证据、决策分支、来源/签认/指标/阈值校验、CLI 输出、文档/验收登记契约 |

## 2. 当前阻塞所需客户/事务所输入（与模板对应）

- **授权**：F4-01 试点范围与数据使用/保密授权书（含参与法人、账套、期间、有效期、签署人）、F4-18 月度包签收授权与签收方式。
- **范围与验收**：F4-03 参与法人/账套/期间与隔离边界、F4-04 验收人/签字人名单与验收标准。
- **阈值**：F4-05 9 项阈值签认（F4S-02）；未签认前 `approved_target` 为空即阻塞，不以开发计划默认值代替。
- **基线与采集**：F4-06 试点前一个完整月 PLT09 现状基线、F4-07 人工工时采集机制/填写人/复核人/保管人、F4-13 真实月结日历与责任人。
- **双轨与数据**：F4-08 双轨对账范围/频率/T+ 来源与签认人、F4-09 脱敏样例与字段字典、F4-10 测试环境/只读导出路径/访问名单、F4-17 脱敏与受控存放确认、F4-11 凭据安全交付与回收计划（按客户安全流程单独交付，不进入仓库/日志）。
- **政策与成本**：F4-12 五家法人核算政策/差异处理/锁期规则、F4-14 成本口径与单位成本核算范围。
- **评审与切换**：F4-15 周报/周例会机制与问题单责任、F4-16 切换/回滚方案签字（F4S-03）。
- **真实数据**：授权环境中的真实月结/工时/成本/双轨对账数据（当前完全未提供）；不得以合成数据或演示替代。

以上任一未就绪时，脚本返回 `blocked`（退出码 2），不计算达标结论。

## 3. 判定脚本契约（确定性、只读、无模型）

- `python scripts/f4_pilot_gate.py [--register ... --thresholds ... --metrics ... --signoffs ... --scope ... --samples ... --worktime ... --evidence ...]` 输出 JSON：
  - `status`: `evaluated`（退出码 0）/ `blocked`（退出码 2）/ `rejected`（退出码 1）。
  - `decision`（仅 `evaluated`）：`single_month_observation_only`（单月观测，不扩面）、`expand_l3_recommended`、`rollout_recommended_without_l3`、`extend_pilot_recommended`、`rollback_recommended`；同时输出 `checks`（逐校验逐试点月）、`checks_passed`（含 `consecutive_two_months` 与 `single_month_observation_only`）、`thresholds`、`metrics_summary`（含按法人/账套/流程版本分组的分子、分母、值、期间、来源、更新时间，样本分解与排除原因，流程历时与有效工时分列、等待/空闲/并行重叠分项）、`signoffs`、`notes`。
  - 始终返回 `model_used=false`、`deterministic=true`、`auto_config_changes=[]`、`auto_l3_enable=false`、`auto_permission_changes=[]`、`requires_human_approval=true`。
- 阻塞原因字段：`blocked_reasons`、`missing_inputs`（未提供/未确认/缺证据的 F4 项）、`unsigned_signoffs`（F4S-01..03）、`unsigned_thresholds`、`missing_metrics`（含 `pending:` 待采集行）。
- 校验与拒绝（`rejected`）：缺少文件/表头/列；阈值操作符错误或超出范围、`approved_target` 非数值（含 NaN/Infinity）、`stp_pilot_min > stp_expand_min`；指标 `provenance` 为 `synthetic/demo/sample/test/合成/演示/示例/测试/虚构` 或任何非 `authorized_real` 值；缺失 `source_ref`/`authorization_ref`；指标重复或记录 ID 重复；样本唯一标识重复；证据重复引用或 sha256 内容重复；混合法人/账套/流程版本或超出授权范围；分母为空/非正整数、分子缺失、比值与 value 矛盾（如 0/100 填 0.90）、比例不在 0–1、整数指标非整数/负数；基线与试点同月、试点月非连续/未来期/超过 2 个；基线指标多于一条或 ≤0；人工来源却填自动处理或直通、手工零驳回被计自动直通；指标人工分钟与事件流有效工时不一致、等于流程历时或计入隔夜等待；样本/证据缺少独立核验证据。
- 指标口径：STP、异常率、人工分钟/单证、人工处理时间下降率 `(baseline − pilot)/baseline`、月结关账工作日、单位成本、人工修正/驳回率、越权写入次数、月结后对账差异（分）；原始指标来源须为 B8/B9 自动化指标、D5 双轨对账、PLT09 现状基线与真实月结/成本核算。逐单拆分：自动处理、一次通过、正式完成、异常、人工改动、驳回，直通仅计系统自动+一次通过+正式完成+无异常/人工改动/驳回；流程历时与有效工时分开（有效工时按事件流扣除等待/空闲/并行重叠，包含强制复核，隔夜等待不计）；仅单月观测时即使达标也只输出 `single_month_observation_only`，必须连续双月才进入扩面判定。
- 建议逻辑：护栏失败（越权写入或对账差异超阈值）→ 回滚建议；主条件不全过 → 延长试点；主条件全过且连续双月且 STP ≥ 扩大目标 → 扩大 L3 建议；主条件全过但 STP 未达扩大目标或仅单月 → 单月观测/推广但不扩大 L3。L3 扩大始终保持白名单与默认关闭，仅生成草稿并人工审批；切换/回滚需人工按签字方案执行。

## 4. 双轨对账、指标采集与周报可追溯

- 双轨对账复用 D5 只读双轨对账（`docs/D5_DUAL_TRACK_RECON_20261216.md`）：差异归零且已独立签认才满足试点门禁；停用 T+ 检查接入 D1 门禁。
- 指标采集使用 `f4_pilot_metrics.csv`，每行保留 `source_ref`、`authorization_ref`、采集人/时间，来源限定授权环境导出；B8/B9 自动化指标、PLT09 现状基线与月度指标作为对照口径。
- 周报问题单使用 `f4_pilot_weekly_issue_log.csv`，每条含 `metric`、`expected_value/observed_value/difference`、`source_ref`、`metric_record_id` 与根因/责任人/期限/状态/解决结果/证据，确保指标差异可追溯；未关闭阻断问题单不得进入切换。
- 阶段评审使用 `f4_pilot_stage_review_checklist.md` 并在评审会后签署 F4S-04；切换/回滚方案采用 `f4_pilot_switch_rollback_plan.md`，必须由客户集团项目负责人/财务负责人与事务所负责人签字（F4S-03）。

## 5. 本地验证（合成单元测试夹具，不是试点证据）

- `pytest nexus_backend/tests/test_f4_taxi_pilot_kit.py -q`：21 passed（v2 夹具为单元测试合成行，不落盘为真实证据）。
- 默认模板运行 `scripts/f4_pilot_gate.py`：`status=blocked`、`decision=null`、退出码 2（18 项输入缺失、3 项签认未签、9 项阈值未签、基线/试点指标缺失）；空模板无签认/证据/指标行。
- 单元测试覆盖：空白模板阻塞、单月观测不扩面、连续双月的四种建议分支、分母为空/零、90% 却填 0/100、基线与试点同月、重复指标/重复样本、混合法人/账套/未授权、重复证据引用与 sha 重复、未来期/非连续期间/超 2 月、NaN/Infinity、未签阈值、错误授权、手填 `authorized_real` 无独立证据、人工全程零驳回不计自动直通、隔夜等待/流程历时与有效工时分离、并行与后台工时扣除、合成来源拒绝、缺列 schema 拒绝、CLI JSON 输出与文档契约。
- `ruff check scripts/f4_pilot_gate.py nexus_backend/tests/test_f4_taxi_pilot_kit.py`：All checks passed。
- 未新增迁移，未修改历史迁移/校验和；`deploy/release/migration-review.json` 保持当前 604 文件候选与 `pending_postgres_apply`（A1 旧 570 文件 PG16/17 证据仅覆盖旧候选，不覆盖当前 604 文件候选）；未手改回执。
- 候选指纹（收尾重算快照，受并行成员改动影响）：HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`；source 2980 文件 / `8c71e5e6d20ff8e9a53ace8d8221e89cd9846a74fc6fee814f333db9662722c1`；migration 604 文件 / `77f150f50045fa5aa5b60d3c0525d0a2114e7533b10d17f27e13ece073ddf477`；`worktree_clean=false`。
- 未 commit/push/deploy；未使用真实客户数据/生产凭据；未调用真实模型；未伪造客户数据/签认/试点结果。

## 6. 剩余阻塞与后续

1. 等待客户/事务所提供第 2 节全部授权、清单、阈值签认、真实数据、验收与签字文件；在此之前本任务保持阻塞，不产生达标结论。
2. 取得输入后由客户授权环境按 `docs/pilot/F4_TAXI_PILOT_KIT.md` 执行 1–2 个月双轨并跑并归档阶段判定 JSON 与评审签字。
3. 当前 604 文件迁移候选需在真实 PG16/17 重放并补齐同候选发布门禁/远端 CI/恢复构建证据与人工批准（非 F4 范围，未伪造）。
