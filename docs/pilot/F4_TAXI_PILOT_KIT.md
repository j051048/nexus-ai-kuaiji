# F4 出租车试点双轨并跑运行手册（输入/授权清单、脚本、检查表）

> **当前状态：阻塞（BLOCKED）**。截至目前没有客户授权、真实客户数据/脱敏样例、客户测试或只读凭据、已签认阈值、验收人名单或切换/回滚方案签字。
> 本手册、模板与 `scripts/f4_pilot_gate.py` 是运行准备物，不是试点完成证明；不得用合成/演示数据、代签或推定阈值冒充真实试点。

## 1. 目标与边界

- 范围：在真实月份做 1–2 个月出租车试点双轨并跑，按 STP、异常率、人工分钟、月结天数、单位成本判定是否扩大 L3 或推广（用户 F4 验收）。
- 判定只出**建议**：不自动扩大 L3、不自动切换账务权威、不自动改权限/白名单、不自动审批/核销/过账；L3 仍默认关闭且仅白名单内生成草稿，仍由人工审批。
- 模型不参与计算金额/税额/余额与判定；脚本离线、只读、无网络、无模型。
- 不产生真实凭证或调整分录；双轨对账复用 D5 只读双轨对账与 D1 停用 T+ 门。
- 禁止：伪造客户数据/签认/试点结果；未授权接触生产数据；用合成演示冒充真实试点；将凭据写入仓库/文档/截图。

## 2. 所需输入与授权清单（18 项，全部 `待客户输入`）

清单与逐项责任方、格式、截止时间见 `docs/pilot/templates/f4_pilot_inputs_authorization.csv`（F4-01 至 F4-18）。当前每项状态均为 `待客户输入`、`evidence_ref` 为空；未取得前不得开始真实采集或声称进度。

| 类别 | 清单编号 | 关键交付物 | 责任方（建议） |
| --- | --- | --- | --- |
| 授权 | F4-01、F4-18 | 试点范围与数据使用/保密授权书（含参与法人、账套、期间、有效期、签署人）；月度包签收授权 | 客户集团财务负责人/法务合规/各法人负责人 |
| 范围与验收 | F4-03、F4-04 | 参与试点法人/账套/期间与隔离边界；验收人/签字人名单与验收标准 | 客户集团财务负责人/各法人负责人 |
| 阈值签认 | F4-05 | 9 项阈值签认（`f4_pilot_decision_thresholds.csv`） | 客户验收人/事务所项目负责人 |
| 基线与采集 | F4-06、F4-07、F4-13 | 试点前一个完整月 PLT09 基线；人工工时采集机制/填写人/复核人/保管人；真实月结日历与责任人 | 客户各法人财务/共享中心负责人 |
| 双轨与数据 | F4-08、F4-09、F4-10、F4-17 | 双轨对账范围、频率、T+ 来源与签认人；脱敏样例与字段字典；只读导出路径/访问名单；脱敏与受控存放确认 | 客户信息部门/T+ 实施方/法务合规 |
| 凭据与环境 | F4-11 | 测试/只读账号凭据安全交付与回收计划（按客户安全流程单独交付，不进入仓库/日志） | 客户 IT/安全 |
| 政策与成本 | F4-12、F4-14 | 五家法人核算政策、差异处理与锁期规则；试点成本口径与单位成本核算范围 | 客户集团财务负责人/事务所项目负责人 |
| 机制与切换 | F4-15、F4-16 | 周报/周例会机制、问题单模板、指标导出责任人；切换/回滚方案签字 | 客户集团项目负责人/客户财务负责人/事务所负责人 |

## 3. 模板与文件

| 文件（`docs/pilot/templates/`） | 用途 | 当前状态 |
| --- | --- | --- |
| `f4_pilot_inputs_authorization.csv` | 输入/授权清单 F4-01..F4-18，列 status/evidence_ref | 18 行全部待客户输入 |
| `f4_pilot_signoffs.csv` | 门禁签认 F4S-01/02/03，可选 F4S-04 | 全部待签署，签字/日期/证据为空 |
| `f4_pilot_decision_thresholds.csv` | 9 项阈值签认（TH-01..09），`approved_target` 由客户填写 | 全部待签认，`approved_target` 为空 |
| `f4_pilot_metrics.csv` | 双轨试点指标采集（基线 + 试点 1–2 月 × 8 项） | 仅表头，0 行 |
| `f4_pilot_weekly_issue_log.csv` | 周报问题单与指标差异追溯 | 仅表头，0 行 |
| `f4_pilot_stage_review_checklist.md` | 阶段评审检查表（勾选项 + 签字表） | 未勾选、全部待填写/待运行 |
| `f4_pilot_switch_rollback_plan.md` | 切换与回滚方案（触发条件、步骤、通知、签字） | 待填写/待签字 |

指标定义沿用 `docs/B8_B9_EXCEPTION_POOL_AUTOMATION_METRICS_20261216.md`、`docs/SCORECARD.md`、`scripts/plt09_measurement.py`：STP、异常率、人工分钟/单证、月结关账工作日、单位成本、人工修正/驳回率、越权写入、月结后对账差异（分）。基线人工分钟来自 PLT09 现状基线（历史月、客户确认）。

## 4. 运行步骤（授权与数据齐备后）

1. **确认门禁输入**：F4-01..F4-18 状态为 `已提供/已确认/已签署` 且填写 `evidence_ref`；F4S-01..03 已签署；9 项阈值已签认且 `approved_target` 填写并附 `approved_by/approved_at/evidence_ref`。
2. **采集真实指标**：在客户授权受控环境按口径采集，逐行填写 `f4_pilot_metrics.csv`：
   - `provenance` 必须为 `authorized_real`（合成/演示/测试/示例一律拒绝，脚本退出码 1）；
   - `source_ref` 与 `authorization_ref` 必填以保持可追溯（对应授权书/受控导出路径/系统接口或导出文件）；
   - `status` 为 `已采集`；未采集行保持 pending，但会使门禁阻塞而不是跳过。
   - 至少 1 个且不超过 2 个试点月（`period` 为 `YYYY-MM`）；基线为 `phase=baseline` 的单条 `manual_minutes_per_document`。
3. **填写周报问题单**：`f4_pilot_weekly_issue_log.csv` 每项问题/指标差异记录 `week`、`period`、`metric`、`expected_value/observed_value/difference`、`source_ref`、`metric_record_id`、`root_cause`、`owner`、`due_date`、`status`、`resolution`、`evidence_ref`。
4. **运行判定**（只读）：
   ```
   .venv\Scripts\python.exe scripts\f4_pilot_gate.py
   ```
   - 退出码 0：`evaluated`，输出 `decision`：`expand_l3_recommended` / `rollout_recommended_without_l3` / `extend_pilot_recommended` / `rollback_recommended`（仅为建议）；
   - 退出码 2：`blocked`（缺授权/输入/签认/阈值/指标或待采集行），不计算达标结论；
   - 退出码 1：`rejected`（文件/表头/阈值/指标校验失败，或合成/演示来源，或超过 2 个试点月、基线无效等）。
   - 可用 `--register --thresholds --metrics --signoffs` 指定文件路径；输出 JSON 归档到评审材料，不得手改结果。
5. **阶段评审**：填写 `f4_pilot_stage_review_checklist.md`，按结论决定延续/整改/切换/回滚；评审结论由客户验收人与事务所签字（F4S-04）。
6. **切换/回滚**：仅按已签字的 `f4_pilot_switch_rollback_plan.md` 由人工执行；记录每一步验证与回滚点；任何越权写入或差异未归零立即触发回滚条件。

## 5. 判定口径（与脚本一致，阈值全部由客户签认）

- 正例/门禁条件（每项逐试点月检查）：`stp >= stp_pilot_min`、`exception_rate <= exception_rate_max`、`manual_time_reduction_rate = (baseline_manual_minutes_per_document - pilot_manual_minutes_per_document) / baseline_manual_minutes_per_document >= manual_time_reduction_min`、`month_close_days <= month_close_days_max`、`unit_cost <= unit_cost_max`、`human_correction_rejection_rate <= human_correction_rejection_max`。
- 硬性护栏：`unauthorized_writes <= unauthorized_writes_max`、`data_diff_cents <= data_diff_cents_max`。
- 建议逻辑：护栏失败 → `rollback_recommended`；主条件失败 → `extend_pilot_recommended`；主条件全过且 `stp >= stp_expand_min` → `expand_l3_recommended`；主条件全过但 STP 未达扩大目标 → `rollout_recommended_without_l3`。
- 未被客户签认的 `proposed_target` 不参与判定（`approved_target` 为空即阻塞）；不得用开发计划默认值代替签认。
- 建议不等于批准：L3 扩大需人工审批且保持默认关闭、仅生成草稿；推广/切换/回滚以客户与事务所签字为准。

## 6. 当前剩余阻塞（必须由客户/事务所补充）

1. 客户授权（F4-01/F4-18）与数据脱敏/受控存放/访问名单（F4-09/F4-10/F4-11/F4-17）。
2. 真实客户数据/脱敏样例与只读导出、T+ 报表或期初快照、真实工时/成本数据（尚未提供任何一项）。
3. 已签认的 9 项阈值（F4-05/F4S-02）与验收人/验收标准（F4-04）。
4. 切换与回滚方案签字（F4-16/F4S-03）、阶段评审签字（F4S-04）。
5. 测试/只读凭据（按客户安全流程单独交付，不进入仓库）。
6. 真实 PG16/17 应用与同候选发布门禁证据（全部迁移候选，`migration-review.json` 保持 `pending_postgres_apply`；F4 未新增/修改迁移）。

本任务不得以合成数据/演示替代上述阻塞项；取得后按本手册执行并留档。
