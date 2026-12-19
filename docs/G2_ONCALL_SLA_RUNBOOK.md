<!-- doc-status: reference -->
> **文档状态：技术/运维参考（非发布结论）。** 本文步骤、字段或运维建议须结合当前候选、实际环境与发布门禁复核；文中旧日期、旧测试数、旧迁移水位或旧候选结论不构成当前验收/发布结论。现行口径：[当前状态索引](CURRENT_STATUS.md) · [当前验收索引](CURRENT_ACCEPTANCE.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md)。

# G2 值班与 SLA 运行手册（草案，2026-12-16）

范围：共享财务平台 PostgreSQL 账务库与本地存储原件备份的本地值班/SLA 操作。当前仅在本地隔离 PG16/PG17 验证了只读检查脚本；未接入真实告警平台，阈值未经客户/运维签认。

## 1. 角色与升级路径

| 层级 | 角色 | 触发 | 动作 |
|---|---|---|---|
| L1 | 值班工程师（当班） | 周期检查脚本非 0 或有告警 | 运行只读检查，记录时间/库/版本/输出；不直接改库、不手工过账、不擅自释放 hold |
| L2 | 平台/数据库负责人 + 业务负责人 | 违约持续、连接池耗尽、锁等待、恢复 hold、未知通知 | 按下方处置表人工评估；需要处置时走变更授权与留痕 |
| L3 | 事故指挥（负责人/授权人） | 数据完整性、恢复/切换、跨企业隔离事件 | 决定切换/恢复/停止写入，联系客户授权人；保留证据，禁止未授权发布/部署 |

- 未取得客户/运维签认的 SLA 时限；默认阈值只作为本地工程警戒线，不构成合同 SLA。
- 脚本不做自动修复（`automatic_action=false`），不会自动重试、自动过账、自动扩缩容或自动释放恢复 hold。

## 2. 只读检查

```powershell
$py = '<仓库根>\.venv\Scripts\python.exe'
& $py scripts\g2_oncall_check.py --config <本地隔离四角色配置.json> --out <输出.json>
```

- 输出 schema `g2-oncall-v1`，包含 `observed`、`thresholds`、`breaches`、`automatic_action: false`、`checked_at`、`server_major`、`database`。
- 退出码：0 = `status: ok`；2 = `status: attention`（有违约）；1 = 脚本/连接错误。
- 脚本只允许本地隔离地址（loopback 且非 5432，配置中的 admin URL 校验；拒绝远端/生产 DSN），仅为只读核对与本地演练工具；生产值班采集需另设经审批的只读账号与监控通道（本次未接入）。
- 可用 `--thresholds '{"connection_ratio":0.7}'` 在演练中覆盖阈值；正式阈值变更需评审并更新文档/测试。

## 3. 指标、默认阈值与处置

| 指标 | 默认阈值 | 数据来源 | 可能的含义 | 人工处置建议（需授权/留痕） |
|---|---|---|---|---|
| `restore_hold_rows` | > 0 违约 | `accounting.restore_state` hold=true | 恢复后处于隔离状态，服务/外发/worker 应被阻断 | 不要绕过 hold；按 `docs/BACKUP_RECOVERY.md` 核验数据库、原件、身份、权限、工作流、外发对账，经授权用 `scripts/release_recovery_hold.py` 留痕释放；未完成前禁止对外服务 |
| `lock_waiters` | > 0 违约 | `pg_stat_activity` wait_event_type='Lock' | 锁竞争或长事务阻塞 | 先查阻塞链、长事务与批处理窗口；不在业务高峰擅杀会话；必要时升级 L2 |
| `idle_in_transaction` | > 0 违约 | `pg_stat_activity` state='idle in transaction' | 应用持有事务未提交/连接泄漏 | 排查应用连接池/异常事务；仅在确认影响并获授权后处理会话 |
| `connection_ratio` | > 0.8 违约 | 使用连接数 / max_connections | 连接耗尽风险 | 排查连接池上限/泄漏/慢查询；调整连接池与超时需评审与回归；当前默认进程内池 max=4、等待 64 |
| `oldest_queue_age_seconds` | > 900 违约 | `monthly_open_batches/items` 的最早待处理项 | worker 停滞、队列积压 | 检查 worker 进程/心跳、批任务状态、数据库负载；人工重试需确认幂等键与租户归属 |
| `source_rejections` | > 0 违约 | `tax_cost_batch_rows.status='rejected'` | 源资料/税务成本批次拒绝 | 查拒绝原因与行级回执，退回材料补正，不静默改数 |
| `notification_unknown` | > 0 违约 | `delivery_notifications.state='unknown'` | 外发结果未知（可能重复/未送达） | 按通知幂等与回执对账处理；禁止盲目重发造成重复；核对 outbox/回执 |
| `unresolved_critical_alerts` | > 0 违约 | `ops_alerts` state<>'resolved' severity='critical' | 既有运营关键告警未关闭 | 查看告警详情与关联审计/任务，按告警处置流程关闭并留痕 |
| `active_workers`（仅观测，不设违约） | — | `worker_heartbeats` 90 秒内 active/idle | worker 是否存活 | 结合 `oldest_queue_age_seconds` 判断 |

## 4. 恢复后值班检查清单

1. 恢复隔离未解除前：确认服务/worker/外发均停；`restore_hold_rows=1` 属于预期，不按“违约”自动处理。
2. 完成 `docs/BACKUP_RECOVERY.md` 的核验后，经授权执行释放：核对 receipt/原始清单摘要、数据库/原件/身份/权限/工作流/外发对账 6 项；记录操作人、原因、时间、输出。
3. 释放后检查：`restore_hold_rows=0`；原件可读且 sha256 匹配；跨企业读取被拒；做一笔经批准的恢复后业务写入并检查幂等重复与账套隔离。
4. 记录备份时点、恢复完成时点、RTO 实测值；RPO 由备份排程决定（本次未验证 PITR/WAL 连续归档）。

## 5. 证据与限制

- 本地实跑：PG16（`tmp_test/g2-evidence-20261216-v3/oncall-pg16.json`）与 PG17（`oncall-pg17.json`）均 `status=ok`，observed 中仅 `connection_ratio=0.01`，其余为 0，`breaches=[]`；该观察只说明演练库空闲时基线状态。
- 未接入真实告警通道/短信/值班平台；未与客户签认 SLA 数值与响应时限；无生产只读监控账号与长期时序存储。上述均列为阻塞，待外部条件具备后补验。
- 不自动审批、不过账、不自动变更权限；不处理真实客户数据或生产凭据。
