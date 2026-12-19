<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# B04 执行报告：试点子账、期末草稿、报表与月结

日期：2026-10-18
基线：`a9daee5b`（B03 外部提交后的 HEAD）
性质：SQLite/HTTP 隔离技术原型；**未提交、未推送、未部署、未切换真实账本**

---

## 0. 结论

B04 的基础纵向链路已在 SQLite/HTTP 跑通：

- 长期未结事项、部分核销、撤销、账龄、控制勾稽；
- 银行流水匹配与调整记录；
- 固定金额计提、直线折旧/摊销、基础损益结转草稿；
- 资产负债表/利润表/基础现金流量表快照；
- 月结预检、复核、锁期、发布，锁期后 B03 拒绝记账。

**但不能宣布 B04 完整通过：**

- B03 的 PostgreSQL/并发/故障注入/红字/拆分未验收；
- B04 自身 PostgreSQL 106 未运行；
- 未实现完整银行调节、年度结转/跨年、重开、附件/PDF、最小前端；
- 未做并发预检/锁期/发布、撤权竞争、真实恢复；
- 会计模板/政策未经会计负责人确认。

---

## 1. B03 前置验收表

| B03 前置 | 状态 | 证据/缺口 | B04 影响 |
|---|---|---|---|
| 期初绑定冻结版本 | **通过（SQLite/HTTP）** | binding + fingerprint + 锁期拒绝 | 报表/结转可用 |
| 审核/记账/外部交付三轴 | **通过** | 不改 drafts/exports，posting 独立 | 月结可复用 |
| 正式凭证不可改 | **通过（SQLite）** | 触发器 + 测试 | 报表事实稳定 |
| 原子命令/编号/幂等 | **通过（SQLite/HTTP）** | 同键重放、不同内容冲突、失败不占号 | 期末草稿可复用 B03 |
| 并发发号/锁期/撤权竞争 | **未验证** | 无真实 PostgreSQL 并发 | 月结不能签收并发 |
| 故障注入/响应丢失 | **未验证** | 只有命令查询模拟 | 发布/锁期不能签收故障恢复 |
| 冲销/调整 | **通过（基础）** | 全额反向冲销、调整关系 | 更正基础可用 |
| 红字/拆分合并/部分更正 | **未实现** | B03 明确缺口 | B04 损益/现金流不能覆盖 |
| 账簿一致性 | **通过（SQLite）** | 期初+分录、余额表/明细 | 报表取数基础 |
| 分页/跨期权限 | **未实现** | 服务层过滤，无伪完整余额控制 | 报表权限不能签收 |
| PostgreSQL 105/104 | **未验证** | 4 条测试 skip | B04 106 同样未验证 |
| 备份恢复 | **部分** | 仅验证新表随 SQLite 快照存在 | 无业务数据恢复 |

**结论**：B04 只能做合成/隔离原型；不启用真实企业月结或发布。

---

## 2. 实际完成范围

### 2.1 子账与银行

- `subledger_items`：长期应收/应付/预收/预付，控制科目+版本、往来方、原日期/到期日、金额、来源。
- `subledger_allocations`：关联 B03 已记账收付款凭证；不重复生成收付款分录。
- `subledger_allocation_reversals`：撤销核销，保留原分配。
- 部分核销、幂等键、超额拒绝、账龄（历史 as_of）、控制科目勾稽。
- `bank_statement_lines` / `bank_recon_adjustments`：流水匹配正式现金分录；调整项不自动生成凭证。
- API：`/api/subledger/*`。

### 2.2 期末草稿

- `periodic_rules`：固定金额计提配置。
- `periodic_assets`：直线法折旧/摊销基础（原值、残值、月数、开始期间、费用/累计科目）。
- `periodic_runs` / `periodic_drafts` / `periodic_draft_lines`：确定性草稿、输入指纹、复核、记账回执。
- 结转：按损益类科目余额生成“本年利润”结转草稿；排除已记账 closing 凭证，避免循环。
- 所有草稿必须复核后调用 B03 `post_manual`，不直接写正式凭证。
- API：`/api/periodic/*`。

### 2.3 报表

- `report_templates`：小企业基础模板 v1（技术候选）。
- `report_runs`：期间、模板版本、输入指纹、内容 JSON、哈希、状态、版本、复核/发布。
- 资产负债表、利润表、基础现金流量表；勾稽检查：
  - 资产=负债+权益（+未结利润）；
  - 现金净变动=经营+投资+筹资+未分类；
  - 未分类现金流阻止核验。
- 发布需锁期；发布后内容快照不可变；API `/api/reports/*`。
- 报表输入变化后旧报表不能复核/发布（测试覆盖）。

### 2.4 月结

- `internal_close_runs`：预检、复核、锁期、发布状态；检查项 JSON。
- `internal_period_locks`：内部锁期；B03 `_book` 检查，锁期后拒绝记账。
- 预检阻断：未记账期末草稿、未审核草稿、子账控制差异、银行未处理、试算不平、报表勾稽/未分类。
- 复核人≠预检人；锁期重新校验报表 fingerprint；重开明确 409。
- API：`/api/b04-close/*`。

---

## 3. 明确未实施/未验证

| 项 | 状态 |
|---|---|
| 完整银行余额调节表/未达账滚动 | **未实现** |
| B02 期初未结事项自动导入 | **未实现** |
| 合并付款/多凭证核销/手续费拆分 | **未实现** |
| 辅助维度控制勾稽 | **未实现** |
| 固定资产处置/变更/减值/补提 | **未实现** |
| 工资、存货、成本核算 | **本批不实施** |
| 年度结转/利润分配/跨年 | **未实现** |
| 红字/拆分/部分更正/跨期更正 | **未实现** |
| 报表比较期/本年累计/附注/权益变动表 | **未实现** |
| 现金流复杂拆分/非现金交易 | **未实现**（未分类阻断） |
| PDF/Excel 文件生成/归档 | **未实现** |
| 最小前端 | **未实现**（只有 API） |
| PostgreSQL 106/105/104 | **未运行** |
| 并发预检/锁期/发布/撤权 | **未验证** |
| 故障注入/真实恢复 | **未验证** |

---

## 4. 子账、核销与总账勾稽契约

- 未结事项跨月保留，不按月复制。
- 核销只改变事项余额/分配关系，**不生成第二张收付款凭证**。
- 分配合计 ≤ 事项剩余、≤ 收付款凭证控制科目金额；同一事项+凭证唯一。
- 撤销核销新增反向记录，不覆盖原分配。
- 账龄按显式 `as_of`，不按查询当天重写历史。
- 控制勾稽：应收/预付按借方；应付/预收按贷方；差异阻断月结。
- 银行流水匹配要求金额/方向一致；未解释差异不能自动配平。
- **限制**：银行 `passed` 目前只要求流水全匹配且无 open 调整，未强制账面-对账单差额等于已批准调整；完整调节表未完成。

---

## 5. 计提/结转政策与幂等

- 计提：固定金额；折旧/摊销：直线法；结转：损益类→本年利润。
- 生成键：`book_id + run_key`；相同依据重复生成返回原草稿。
- 草稿版本递增；复核人≠编制人；记账后回写正式凭证。
- 已记账结转参与总账，但报表计算排除 closing 凭证；避免重复结转。
- 依据变化自动失效不完整：当前按 run_key 复用，变更需人工处理；未实现完整“依据变化→旧审核失效”。
- 结转不支持红字/负数损益、辅助维度、年度利润分配。

---

## 6. 报表公式与版本

- 唯一来源：B03 绑定期初 + 已提交正式分录。
- 资产=负债+权益+未结利润；利润=收入−费用；现金净变动=经营+投资+筹资+未分类。
- 模板/内容/输入指纹版本化；已发布内容不可变。
- 报表生成不等于发布；复核不等于月结完成。
- 未实现：比较期、YTD、附注、权益变动表、PDF、历史权限下的完整快照授权。

---

## 7. 月结状态与权限

```
draft → preflight_failed / preflight_passed → reviewed → locked → published
```

- 预检阻断项不可“忽略”放行；无可解释例外机制。
- 复核/锁期/发布重新鉴权 + 版本检查；锁期后 B03 拒绝记账。
- 重开明确拒绝，未实现影响分析/后续期间依赖。
- 旧 `closing` 交付工作流未改；B04 内部月结与其并列但语义不同。

---

## 8. 修改文件、迁移、兼容/回退

**新增**

- `nexus_backend/app/subledger/{models,service,router}.py`
- `nexus_backend/app/periodic/{models,service,router}.py`
- `nexus_backend/app/reports/{models,service,router}.py`
- `nexus_backend/app/b04_close/{models,service,router}.py`
- `nexus_backend/migrations/postgres/106_b04_subledger_reports_close.sql`
- `nexus_backend/migrations/sqlite/081_b04_subledger_periodic_reports.sql`
- `nexus_backend/tests/test_b04_pilot.py`
- `nexus_backend/tests/test_b04_api.py`
- `docs/B04_SUBLEDGER_REPORTS_CONTRACT.md`
- `docs/B04_EXECUTION_REPORT_20261018.md`

**修改**

- `nexus_backend/app/main.py`：注册 B04 services/routes。
- `nexus_backend/app/posting/service.py`：B03 记账检查内部锁期。
- `nexus_backend/tests/test_stage10_backup_recovery.py`：恢复快照检查 B03/B04 新表。

**兼容/回退**

- 新表增量，旧 drafts/exports/settlements/closing 不改。
- 回退应用可忽略新表；已发布报表/锁期事实保留。
- 回退不删除历史；真实回退未验证。
- `exported` 未回填 `posted`；真实企业账本归属未改。

---

## 9. 实际测试命令与结果

```powershell
$env:PYTEST_PLUGINS='tmp_test.pytest_plugin'
.\.venv\Scripts\python.exe -m pytest `
  nexus_backend/tests/test_monthly_briefing.py `
  nexus_backend/tests/test_ingestion_service.py `
  nexus_backend/tests/test_stage10_backup_recovery.py `
  nexus_backend/tests/test_restore_hold.py `
  nexus_backend/tests/test_accounting.py `
  nexus_backend/tests/test_review_boundary_postgres.py `
  nexus_backend/tests/test_posting_service.py `
  nexus_backend/tests/test_posting_api.py `
  nexus_backend/tests/test_opening_service.py `
  nexus_backend/tests/test_opening_api.py `
  nexus_backend/tests/test_stage10_ledgers.py `
  nexus_backend/tests/test_b04_pilot.py `
  nexus_backend/tests/test_b04_api.py -q
```

结果：**98 passed, 4 skipped**。

- B04 定向：`test_b04_pilot.py` 3 + `test_b04_api.py` 1 = **4 passed**。
- B03/B02/旧长期账套：22 passed。
- B01 回归：72 passed，4 skipped（PostgreSQL 边界）。
- `ruff check`、`ruff format --check` 通过。

未运行：

- PostgreSQL 106/105/104、RLS、真实受限角色；
- 并发预检/锁期/发布、撤权竞争；
- 故障注入、真实响应丢失、进程崩溃；
- 真实业务数据恢复；
- 前端类型检查/构建/E2E；
- 全量仓库测试。

---

## 10. 连续月份/年中/跨年样本

| 样本 | 结果 |
|---|---|
| 单月期初+记账+计提+折旧+结转+报表+锁期 | **合成通过** |
| 连续两个月 | **未覆盖** |
| 年中启用/YTD | **未覆盖**（B03 仅基础 opening） |
| 跨年/年初余额 | **未覆盖** |
| 两个企业/同企业两账套 | B01/B02/B03 有隔离测试；B04 未新增双租户报表测试 |
| 合并付款/部分核销 | 部分核销通过；合并/手续费未实现 |
| 银行未达账滚动 | **未覆盖** |

**不能声称** B04 已通过连续月份、年中启用或跨年验收。

---

## 11. 并发、故障、PostgreSQL、恢复证据

| 项 | 证据 |
|---|---|
| 报表复核后新增记账→旧报表失效 | **测试通过**（`输入已变化`） |
| 锁期后 B03 记账拒绝 | **测试通过**（`内部锁期`） |
| 超额核销拒绝 | **测试通过** |
| 重复全额冲销拒绝 | B03 测试通过 |
| 失败不消耗编号 | B03 测试通过 |
| 期末草稿同依据重复生成 | run_key 复用（基础） |
| 并发发号/锁期/发布 | **未验证** |
| 故障注入/进程崩溃 | **未验证** |
| PostgreSQL RLS/约束 | **未验证** |
| 恢复后业务数据/余额/关系/文件 | **仅验证新表存在，未验证业务数据** |

---

## 12. 会计负责人待确认

1. 适用准则/报表模板及生效期间（当前仅技术候选）。
2. 现金流量表分类规则：经营/投资/筹资、借款本金/利息、退款/更正。
3. 损益结转：月度/年度、哪些科目、辅助维度、利润分配。
4. 银行对账：未达账项定义、调节表格式、差异批准规则。
5. 子账控制科目、预收预付重分类、账龄基准。
6. 折旧/摊销政策、资产处置/变更、尾差。
7. 月结阻断项/可解释例外/重开政策。
8. 报表附注、比较期、权益变动表是否纳入试点。
9. 税务差异/申报准备范围。
10. 哪些企业实际存在工资/存货/固定资产，需阻止“完整月结”宣称。

开发 AI 自拟样本，不冒充会计负责人确认。

---

## 13. 后续真实试点验收需补齐

- B03/B04 PostgreSQL 迁移、RLS、真实受限角色和并发。
- 故障注入、响应丢失、进程崩溃、恢复。
- 最小前端（月结任务、子账、报表预览/复核/发布）。
- 完整银行对账、跨期/跨年、合并付款、辅助控制。
- 红字/拆分/部分更正。
- 会计模板/政策确认和双企业/连续月份金标准。
- 报表 PDF/归档、附注、历史权限快照。
- 真实企业切换审批（B08）；本批不执行。

---

## 14. 完成状态分类

| 项 | 分类 |
|---|---|
| 长期未结事项/部分核销/撤销/账龄/控制勾稽 | **已实现，SQLite 验证** |
| 银行匹配/调整记录 | **基础实现，SQLite 验证** |
| 计提/直线折旧摊销/基础结转草稿 | **已实现，SQLite 验证** |
| 报表快照/勾稽/复核/发布 | **基础实现，SQLite/HTTP 验证** |
| 月结预检/复核/锁期/发布 | **基础实现，SQLite 验证** |
| 旧 B01-B03 回归 | **通过** |
| PostgreSQL/并发/故障/恢复 | **未验证** |
| 年度/跨年/完整银行/完整固资/工资/存货 | **未实现** |
| 最小前端 | **未实现** |
| 会计确认 | **待确认** |
| 真实账本切换 | **本批不做** |

**结论**：B04 是试点纵向技术原型，不是完整 B04 验收，也不是真实企业可立即切换的月结系统。
