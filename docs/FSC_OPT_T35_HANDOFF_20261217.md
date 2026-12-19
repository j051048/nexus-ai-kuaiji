<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# t35 / 旧轮收尾独立交接（2026-12-17）

本文件按 V2 任务书 §0.1 生成，只记录事实，不改写原 `README.md`、不冒领 t35 任务、不重启任何测试。

## 1. 收尾材料与全量结果

| 项目 | 事实 | 判定 |
| --- | --- | --- |
| t35 原负责人材料 | `tmp_test/fsc-opt/20261217-backend-fix2/README.md` 已列改动、定向测试、环境与两次全量经过；§5「最终结果」仍为待填 | 材料收尾未完成，需原负责人补 §5 或由 captain 按本文件补独立说明 |
| 结构定向 | `green/targeted_structure.log`：63 passed in 18.48s | 通过（定向） |
| 账务及 PG 定向 | `green/targeted_accounting_pg.log`：65 passed in 73.96s | 通过（定向） |
| 备份单例定向 | `green/isolated_opt10_backup_green.log`：1 passed in 9.12s（使用 WSL 桥） | 通过（定向）；B 模式不启动/不复用该桥 |
| 第一次全量 | `green/full_green_attempt1_partial.log`：约 56% 处因 Windows 缺原生 `pg_dump` 的唯一失败被主动中止 | INTERRUPTED |
| 第二次全量 | `green/full_green.log`：18:55:50 启动，日志仅 2127 bytes，最后一个标记为 `[25%]`，末尾无总结、无 `full_green.xml`，用户叫停 | INTERRUPTED；映射验收 BLOCKED |
| 全量退出码/通过失败跳过数 | 无完整进程退出与 JUnit，不可推算或补造 | 留空/未知 |
| 268 历史迁移 | `git status` 无修改；文件头无 compatibility 注释，已恢复 HEAD 原字节；`migration_structure_debt.json` 有且仅有精确摘要条目（`6d6899381809320764e7fc7f1249ab370053951820d80d01b17bc13ce99155b3`） | 已恢复；只豁免该文件 |
| 其他 t33 改动 | 4 个 app 文件显式 `write_scope`、新 PG `368_opt_money_cents_bigint.sql`、3 个测试契约修复；均为未提交工作区内容 | 保留，归 t33 修改，不计本交接新增 |

**全量结论：t34/R5 未启动，t35 全量 BACKEND 为 `BLOCKED (INTERRUPTED)`，不得表述为通过。**

## 2. 环境遗留（仅只读检查）

- `tmp_test/fsc-opt/20261217-backend-fix2/pgtools/wsl_pg_server.py` 第 76 行 `Server(("0.0.0.0", PORT), Handler)`，而提示写 `127.0.0.1:25997`。
- 2026-12-17 20:43 只读检查：`netstat -ano` 显示 `127.0.0.1:25731` 与 `127.0.0.1:25997` 处于 LISTENING，PID `60668`；没有启动、停止或复用这些服务。归属与来源需负责人核查，状态记遗留待查。
- **后续不得复用此桥/客户端替身；需使用隔离环境中与主版本匹配的原生 `pg_dump`/`pg_restore`，服务只绑回环地址。**

## 3. 旧验收候选与交接边界

- R2/R3 的冻结候选均为旧 `e162cdf6…`；R3 结果是 dev 623/8、preview 622/9，非全绿。
- R4 候选 `4c852abb…`（source 3104/`2843e056…`，migration 626/`664fa055…`），在 `test_export_receipts_survive_close_and_remain_scoped` 的旧断言处失败，后续门禁中止。
- 外部提交/推送事件在 R4 §6 已记录；本交接只核对事实，未 fetch/reset/revert/强推，也不判断当前远端或操作者。
- t31 浏览器修补只有定向证据；t33/t35 后工作树已变化，旧候选与旧结果均不能替代新候选。
- 本交接开始前的 S0（后续可复核）：HEAD `4c852abb035c17dddf7094a05e4f45d29947e7c9`，source 3105/`c73707518ad17d683349d7020b9d5319ca1c8ceb7b9abe545b418585a4b090c5`，migration 627/`9053b08e850744db4ab36480ac732df7d9ddd0caea874a0d32c5e18b60ed36a8`（含 268 恢复、368 新迁移与 t33 改动）。
- `deploy/release/migration-review.json` 仍为 `pending_postgres_apply`（baseline digest 前缀 `39ebd12a`）。不得代签或改成 verified；新迁移应另走审签。
- 不把 R2/R3 历史全量结果拼接成新候选通过；不把定向结果写成全量通过。

## 4. 建议追加文字（只给路径，不直接写入他人台账）

- `docs/CURRENT_ACCEPTANCE.md` 追加：`[2026-12-17 V2 §0.1] t35 全量第二次运行于约 25% 被用户叫停，无完整 JUnit，状态 BLOCKED(INTERRUPTED)；t33/t35 工作树改动保留，不视为 R5。`
- `docs/FSC_OPT_EXECUTION_STATUS_20261216.md` 追加同上，并注明 t34/R5 未获授权、未启动。
- 原 `tmp_test/fsc-opt/20261217-backend-fix2/README.md` 的 §5 由原负责人补填完整退出码/计数或标记 `INTERRUPTED`。

## 5. 五节交接草表（带未完成状态）

1. **结论与现场可用性**：旧轮本地验收未完成；t35 全量为 BLOCKED(INTERRUPTED)，不能宣称不培训可用、全员可用或发布放行；真实客户试点、银行/税局/OA/T+ 均未验证。
2. **工作包/反例表**：OPT01–16 旧轮报告与 t1–t35 台账保留；本轮 V2 将按任务书重新建立 FIX01–08、十包及 R01–R10/CTRL-01 的定向证据，未完成项在 V2 主报告中逐项列。
3. **岗位与效率**：真实五岗能力矩阵、R10 双向职责、五人同组复制与真实工时基线均未在本交接中验证；不得把合成演练算作真实试点。
4. **候选与门禁**：旧候选见 §3；全量后端、全量 E2E、PG16/17 全门禁、恢复、容量均未在新候选上完成；V2 B 模式不启动这些全量门禁，只做定向验收后列出待跑命令。
5. **残余风险与下一步**：旧 WSL `pg_dump` 桥绑定 `0.0.0.0` 需安全核查且不得复用；`migration-review.json` 待审批；外部提交事件需负责人处理；按 V2 任务书顺序进入 §1 S0/G0/P0-01。

## 6. 责任声明

本文件由 captain 依据只读证据生成，不修改产品代码、测试或任何任务系统状态；t35 任务仍由原负责人收尾。
