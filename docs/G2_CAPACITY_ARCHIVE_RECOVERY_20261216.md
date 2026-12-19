<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# G2 容量、归档策略与备份恢复演练验收（2026-12-16）

任务：t28 [G2] 500 家企业容量/并发压测、归档与分片策略评估、备份恢复演练（RPO/RTO/完整性）、值班与 SLA。

本记录只陈述本次实际执行与真实观察；未执行或外部条件缺失的部分明确标为阻塞，不以 SQLite、合成脚本或历史候选结果替代真实 PostgreSQL / 对象存储证据。

## 1. 结论摘要

| 项目 | 结果 | 说明 |
|---|---|---|
| 500 家企业本地隔离 PG16 容量门禁 | passed | 500 家、10/50 并发、非热点/热点各 4 阶段，共 2000 次请求，零错误、零准入拒绝、零重复开账 |
| 500 家企业本地隔离 PG17 容量门禁 | passed | 同上；真实 PG17.11 |
| 备份→清空/新建空库→恢复→完整性→隔离释放→恢复后业务写入 | PG16、PG17 均通过 | 真实 `pg_dump`/`pg_restore`，本地原件目录（非对象存储） |
| 值班/SLA 只读检查 | PG16、PG17 均 `status=ok` | 0 项违约；脚本不自动修复、不自动扩缩容 |
| 对象存储备份/异地副本 | **阻塞** | 本机没有 Supabase/MinIO/S3 服务、凭据或客户端；只验证了本地存储适配器 |
| 生产/独立 CI 上同候选 PG16/17 重放 | **未执行** | 证据来自本地隔离 PG 集群的冻结快照；远端 CI、人工批准未取得 |
| 归档/分片实际改造 | 未实现（仅评估建议） | 现有归档中心由 D4/H3 各自交付；本任务不冒充分片已上线 |

## 2. 候选与证据边界（重要）

证据不是在工作区持续变动的最新文件上跑的，而是在写入代码后冻结的快照副本上跑的：

| 证据 | 冻结目录 | head | source 文件/摘要 | migration 文件/摘要 |
|---|---|---|---|---|
| 500 家容量 PG16/PG17 | `tmp_test/g2-snapshot-20261216-v2` | `f509f5c3fc612c18c3fb94c75015d1feda962800` | 3017 / `07e9338bd6fa0d56b8b4f822d65fb03e100b30060a4bd025db60afa36f12f586` | 612 / `39ebd12af88d9d77303b7ab6f68d8773ca4a8de9e7482498769ea23d29e15dd4` |
| 恢复演练 + oncall PG16/PG17 | `tmp_test/g2-snapshot-20261216-v3` | `f509f5c3fc612c18c3fb94c75015d1feda962800` | 3021 / `8f35fb3fa91ffff9489f8c7a2834e243fccd3627619be0984974ec0e3be8be66` | 612 / `39ebd12af88d9d77303b7ab6f68d8773ca4a8de9e7482498769ea23d29e15dd4` |

- 两个快照的迁移文件集合与当前候选一致（612 文件；347 个 PostgreSQL 前向迁移 + 265 个 SQLite 迁移，摘要 `39ebd12a…`，即 `deploy/release/migration-review.json` 当前登记的候选迁移集）。
- 但 source 摘要不同：工作区其他成员在并行修改被测代码/测试/文档；容量证据跑在 source 3017 的快照，恢复/oncall 证据跑在 source 3021 的快照。最终工作区候选见 `docs/CURRENT_ACCEPTANCE.md` 登记行。**这些证据不能宣称是最终工作区同候选全量验收**。
- 工作区在快照后新增了本任务的 `scripts/g2_restore_drill.py`、`nexus_backend/tests/test_g2_restore_drill.py`、验收文档等；`scripts/g2_restore_drill.py` 在快照 v3 中同步了修复后才运行恢复演练。
- `deploy/release/migration-review.json` 仍为 `pending_postgres_apply`：本次是本地隔离实例的运行，不是独立 CI/生产库上的同候选重放；未手改回执，也未覆盖其他成员的迁移登记。

## 3. 环境与可复现前置

- 操作系统：Windows 宿主机，项目 `.venv` Python 3.14.1；WSL Ubuntu-22.04 内运行本地隔离 PostgreSQL。
- PG16：`16.15 (Ubuntu 16.15-1.pgdg22.04+2)`，集群目录 `/home/flydao/.local/share/nexus-local-tests/a1-20261215-4ae40d86/pg16/data`，端口 `25631`，`listen_addresses=0.0.0.0`，`fsync=on`、`synchronous_commit=on`、`full_page_writes=on`，`max_connections=100`、`shared_buffers=128MB`、`work_mem=4MB`。
- PG17：`17.11 (Ubuntu 17.11-1.pgdg22.04+2)`，同目录下 `pg17/data`，端口 `25632`，其余参数相同。
- 集群是本地隔离单机集群，**不是**生产高可用环境；没有流复制、WAL 归档、PITR 演练。
- 隔离库配置：使用 `scripts/ak05_postgres_gate.py prepare --admin-config <四角色源配置> --major 16|17 --out <目录> --allow-create-local-databases` 在既有隔离集群内新建 `ak01_local_ak05_ci_pg{16,17}_{运行}_{unified,process,attempt,regression}` 库与受限登录角色。四角色配置含本地临时密码，位于 `tmp_test/g2-pg-v2/pg16|pg17/prepare/`，不上传不受控位置。
- 备份/恢复客户端：Windows 上 `pg_dump`/`pg_restore` 必须与目标主版本一致。本次 PG16 使用下载的 PostgreSQL 16.11 Windows 二进制（`C:\Users\Fei\AppData\Local\Temp\nexus-g2-pg16\pgsql\bin`，来源 `https://get.enterprisedb.com/postgresql/postgresql-16.11-1-windows-x64-binaries.zip`），PG17 使用本机已有的 17.11 二进制（`C:\Users\Fei\AppData\Local\Temp\nexus-stage21-pg17\pgsql\bin`）。混用 17 客户端还原 PG16 会因 `SET transaction_timeout = 0` 被 PG16 拒绝（`unrecognized configuration parameter "transaction_timeout"`）。
- WSL 不可从 Windows Python `subprocess` 直接调用（`Wsl/E_ACCESSDENIED`，`wsl.exe`/`bash.exe`/`cmd /c wsl` 均复现）；仅 PowerShell 能 `wsl -d Ubuntu-22.04 -- bash -lc ...`。因此容量/恢复脚本直接经 TCP `127.0.0.1` 连接隔离 PG，备份/恢复客户端走 Windows 二进制；如集群被停止，须在 PowerShell 用 `pg_ctl ... -w start` 拉起后再跑。
- 本地合成数据与测试密钥：所有企业、用户、凭证、原件均为合成数据；备份加密使用本地临时生成的 32 字节测试密钥（仅环境变量，不写入仓库、不代表生产密钥）。

## 4. 500 家企业容量与并发

脚本：`scripts/g2_capacity_gate.py`（基于既有 `scripts/qa_mixed.py`、`scripts/dcp10_capacity.py`、`scripts/ak05_postgres_gate.py` 的真实 PG 入口）。

### 4.1 工作负载

- 通过管理连接初始化 500 家合成企业（每家含事务所/用户/公司/账套）；业务请求经受限 `accounting_app` 角色。
- 阶段：客户端并发 10、50；热点开关 `hotspot=false`（均匀分散）与 `hotspot=true`（集中同一账套）；每阶段 500 请求（75% 读 `get_book`，25% 导入源数据），共 4 阶段 2000 请求。
- 认证注册由 `accounting_app` 发起；连接池参数沿用 `Database` 默认 `ACCOUNTING_DB_POOL_MAX=4`、`MAX_WAITING=64`、`TIMEOUT=5s`（未调优）。
- 月结开账批次受模型约束单批最多 200 家（`MAX_COMPANIES=200`，`CreateMonthlyOpenBatch.companies` 的 `max_length`）。脚本把 500 家拆成 `[200, 200, 100]` 三批，每批 2 个 worker 任务，共 6 个任务由 2 个独立 worker 进程排空（`BatchWorker.run_once`）；等待全部 `monthly_open_batch_items` 成功。
- 通过条件：`zero_errors`、`zero_admission_rejections`、`conservation`（500 成功、500 新账套、0 重复账套、500 新开期间）、`candidate_unchanged`（运行前后候选指纹一致）。`gate.max_p95_ms` 为空，**不设拍脑袋延迟 SLA**；p95 仅作观测。
- 另做跨企业隔离检查（其他企业读取返回空/被拒）、导出 409、复核后导出与幂等重试检查。

### 4.2 结果（真实 PG16 / PG17）

PG16（`tmp_test/g2-evidence-20261216-v2/capacity-pg16/report.json`，`status=passed`，候选见第 2 节）：

| 阶段 | 秒 | 错误/准入拒绝 | 读 p95 ms | 导入 p95 ms | 池排队请求数 |
|---|---:|---:|---:|---:|---:|
| 10 并发，非热点 | 6.193 | 0 / 0 | 128.83 | 180.03 | 638 |
| 50 并发，非热点 | 5.985 | 0 / 0 | 520.67 | 939.88 | 635 |
| 10 并发，热点 | 8.811 | 0 / 0 | 202.01 | 236.25 | 637 |
| 50 并发，热点 | 10.573 | 0 / 0 | 973.17 | 1738.85 | 632 |

- 初始化 500 家耗时 99.938s；6 个 worker 任务排空 83.115s（入队 0.618s，批次 200/200/100），全部 `succeeded=500`、新账套 500、重复账套 0、新开期间 500。
- `pg_stat_activity` 采样 1341 次：最大连接 12、最大活跃 5、最大锁等待 1；数据库大小 41,286,679 → 54,582,295 字节。
- 事务统计：50 并发非热点/热点分别 1250/2500 次采样事务，0 回滚、0 连接失败；锁等待 p95 约 3.3ms（热点 50 并发 max 49.065ms）。

PG17（`tmp_test/g2-evidence-20261216-v2/capacity-pg17/report.json`，`status=passed`）：

| 阶段 | 秒 | 错误/准入拒绝 | 读 p95 ms | 导入 p95 ms | 池排队请求数 |
|---|---:|---:|---:|---:|---:|
| 10 并发，非热点 | 5.878 | 0 / 0 | 123.20 | 171.21 | 640 |
| 50 并发，非热点 | 6.053 | 0 / 0 | 527.02 | 976.56 | 629 |
| 10 并发，热点 | 8.639 | 0 / 0 | 204.65 | 241.06 | 642 |
| 50 并发，热点 | 10.343 | 0 / 0 | 974.01 | 1740.48 | 631 |

- 初始化 500 家耗时 87.477s；worker 排空 78.944s（入队 0.567s），500 成功/500 新账套/0 重复/500 新开期间。
- 采样 1395 次：最大连接 12、最大活跃 4、最大锁等待 2；数据库大小 41,293,491 → 54,097,587 字节。

### 4.3 瓶颈观察（只陈述测量）

- 50 并发时每个阶段 500 个请求约 630+ 次进入连接池等待（`pool_delta.requests_queued`），读/导入 p95 相对 10 并发上升约 4–8 倍；连接池上限 4、等待队列 64、超时 5s 是当前进程内主要排队点。50 并发下 0 次池超时错误。
- 数据库侧活跃连接不超过 5，锁等待很小（p95 ~3.3ms）；瓶颈首先在应用进程内连接池排队，而不是锁竞争。
- 单机、单库、默认参数下的 500 家企业合成压测不能满足生产容量承诺；`gate.note` 明确“Local synthetic completeness gate; p95 is measured, not a production SLA”。生产前的连接池/进程数调优需在真实生产级 PG/硬件上复测。
- 2026-11 的历史 200 家结果（如 `docs/QA05_R1_CAPACITY_20261102.md`）属于旧候选、旧数据，不作为本候选结论。

### 4.4 复现命令（PowerShell，占位符替换本地路径）

```powershell
$root = '<仓库根>'; $py = "$root\.venv\Scripts\python.exe"
# 1) 在冻结快照（或工作区）运行，要求四角色配置来自 ak05_postgres_gate.py prepare
Set-Location "$root\tmp_test\g2-snapshot-20261216-v2"
& $py scripts\g2_capacity_gate.py --config "$root\tmp_test\g2-pg-v2\pg16\unified.json" --major 16 `
  --out "$root\tmp_test\g2-evidence-20261216-v2\capacity-pg16" --companies 500 --levels 10 50 --rounds 1
& $py scripts\g2_capacity_gate.py --config "$root\tmp_test\g2-pg-v2\pg17\unified.json" --major 17 `
  --out "$root\tmp_test\g2-evidence-20261216-v2\capacity-pg17" --companies 500 --levels 10 50 --rounds 1
git status --short   # 快照用于固定候选；工作区并行改动时不要在变动的同一目录中途混跑
```

准备隔离配置（先有含 `admin/app/worker/projection` 的四角色源配置；本次用 A1 阶段准备出的隔离库配置作为 `--admin-config`，具体路径见 artifact）：

```powershell
& $py scripts\ak05_postgres_gate.py prepare --admin-config <四角色源配置.json> --major 16 `
  --out "$root\tmp_test\g2-pg-v2\pg16" --allow-create-local-databases
```

## 5. 归档与分片策略评估

- 现有归档能力由其他任务交付：D4 电子凭证档案中心（`docs/D4_VOUCHER_ARCHIVE_20261216.md`，SQLite 256 / PostgreSQL 350）与 H3 长期归档合规扩展（`docs/H3_ELECTRONIC_SIGNATURE_CA_TIMESTAMP_ARCHIVE_COMPLIANCE_20261216.md`，SQLite 264 / PostgreSQL 358）。G2 不重复实现归档功能，只在恢复完整性里覆盖当前 347 个 PG 迁移创建的全部 453 张表（含归档相关表）。
- 容量测量显示 500 家企业、453 张表时单库约 54MB（合成数据、空账期），单机单库在 50 并发下功能完整但 p95 因连接池排队升至 0.97–1.74s。**建议顺序**：
  1. 先做连接池/进程数与超时调优，并在生产级 PG、真实数据量下复测；当前单进程池 4 导致的排队是首要成本。
  2. 对历史归档，把月结后不可变凭证/附件转入既有档案中心，热库只保留活跃期间数据，降低主库大表与备份体积；这是利用现有 D4/H3 能力，不需要新建分片体系。
  3. 分片（按 `firm_id` 拆分数据库/模式、或读副本分担报表读）仅在单库经调优后仍不能满足生产 SLA 或单库容量达到实际硬件上限时评估；本任务**未实现**任何水平分片、跨库路由、副本一致性或分片备份恢复。若实施，必须先有生产容量基线、租户分布与故障切换方案，并单独验收。
  4. 任何归档/分片方案保持“跨企业隔离不下降、恢复可验证、不可变档案不丢失”的前提；不能以分片为由放松 RLS 或最小权限。
- 归档与分片结论均为基于本次本地合成压测的工程建议，不是生产容量或合规承诺。

## 6. 备份、恢复与恢复隔离演练

脚本：`scripts/g2_restore_drill.py`（调用既有 `scripts/backup_accounting.py`、`scripts/release_recovery_hold.py`、恢复隔离机制和附件存储）。

### 6.1 演练步骤（每版本真实执行）

1. 取容量 unified 库为源（有 500 家 + 1 家额外合成企业；含可恢复的合成原件 `upload_intents`/本地存储对象），设置本地测试 `ACCOUNTING_BACKUP_KEY`（32 字节 base64，仅环境变量），对源库做加密、带安全清单的备份；`pg_dump` 使用 `--schema=accounting` 与 `REPEATABLE READ READ ONLY` 快照。
2. 通过管理连接新建空目标库 `ak01_local_ak05_g2r_{major}_{token}`（校验为空，非空拒绝恢复）。
3. 用 `pg_restore --no-owner --no-privileges --single-transaction` 恢复到目标库；验证迁移账本、原件字节、关联引用、序列与安全所有权（`security_verified=true`）。
4. 恢复后、释放前检查：数据库 `restore_state.hold=true` 阻断（`Database.assert_restore_hold` 抛错）、原件目录恢复验证标记使 `restore_hold_active`/`enforce_restore_hold` 生效。
5. 核对恢复隔离与 RLS：跨企业读取/账套访问被拒（owner 可见 1 条、other 可见 0 条，`get_book` 返回不存在/拒绝），原件读取权属一致。
6. 使用 `release_recovery_hold.release_local_hold` 做本地演练释放：先核对 39 项 pending inventory 的 sha256、数据库/原件/身份/权限/工作流/外发对账 6 项检查全为真、receipt 安全校验为真后，才写入释放审计并清除 hold/重命名 receipt。
7. 释放后验证：hold 已清除、标记失效、恢复原件可读且 sha 一致；**恢复后的真实业务写入**：对恢复出的企业导入一笔合成源数据（首次 imported=1、duplicates=0），重复提交得到 duplicates=1，账套可读取、其他企业仍不可见。
8. 全表逐表行计数比对：源库与恢复库同迁移集下 453 张表行数完全一致，无多余表，迁移账本一致。

### 6.2 结果

| 项目 | PG16 | PG17 |
|---|---|---|
| 报告 | `tmp_test/g2-evidence-20261216-v3/restore-pg16-final3/report.json` | `tmp_test/g2-evidence-20261216-v3/restore-pg17-final/report.json` |
| 源库 → 目标库 | `ak01_local_ak05_ci_pg16_1d784f2fbbd2_unified` → `ak01_local_ak05_g2r_16_d6fec450b0` | `ak01_local_ak05_ci_pg17_240323d0a5ff_unified` → `ak01_local_ak05_g2r_17_44c4484235` |
| 客户端 / 服务器 | pg_dump/pg_restore 16.11 / PG 16.15 | pg_dump/pg_restore 17.11 / PG 17.11 |
| 迁移数 / 表数 | 347 / 453 | 347 / 453 |
| 源库合成数据 | 1005 账套、5 upload_intents | 1001 账套、1 upload_intent |
| 备份耗时 / 文件数 | 1.006s / 6 | 1.057s / 2 |
| 加密 / 安全清单 | true / true | true / true |
| 恢复耗时 | 7.585s | 5.366s |
| restore_id | `a571d822dd15ba3abff1ea3d816c7bc3` | `5d643b9385d0a9574dff4fcacf25f55c` |
| `security_verified` / 序列校验 | true / 2 个序列（未调用 nextval） | true / 2 个序列（未调用 nextval） |
| 恢复后 hold 阻断 | DB 行 hold=true，assert 抛错；marker active/enforced | 同左 |
| 逐表完整性 | 453 表、28778 行、0 不匹配、0 多余表 | 453 表、28881 行、0 不匹配、0 多余表 |
| 迁移账本一致 / 恢复原件找到 | true / true | true / true |
| 释放 inventory | 39 项，sha256 `5d3479cf539eeb41fbacf5c149ef62e39fe5b011d40c6940f9a6df6fd162aa25` | 39 项，sha256 `78475f84e4f8b7b482f02f1bfef5a3374fb9973816c13eb5de7b5f2ef0218d50` |
| 释放结果 | `released_local_only=true`，6 项检查全列，receipt 重命名 | 同左 |
| 释放后 | DB hold=false、marker 不再 active、原件 sha 匹配 | 同左 |
| 恢复后业务写入 | 首次 `{imported:1,duplicates:0}`，重试 `{imported:0,duplicates:1}`；owner 可见 1、other 0 | 同左 |

- 两个版本 `report.json` 的 16 项 `checks` 全部为 true，`candidate_start == candidate_end`（快照 v3 候选）。
- **RPO/RTO 边界**：本次演练的 RTO 只测得了“从完整备份恢复到隔离新库并解除 hold”的墙钟时间（备份 1.0–1.1s、恢复 5.4–7.6s，均为合成小库、单机本地磁盘），不含生产网络、存储、审批和切流时间；RPO 由备份时点决定，本次**未**实现或演练 WAL 持续归档/PITR、无 RPO 保障声明。生产 RPO/RTO 需结合业务签认的备份频率与切换流程另行确定。
- 演练在真实 PG16/PG17 上完成并通过；数据全为合成数据；原件存储为本地目录适配器。**对象存储未验证**：本机无 Supabase/MinIO/S3 等服务或凭据（`ACCOUNTING_STORAGE_*=SUPABASE_*` 等均未配置，MinIO/S3 CLI 不可用），因此“对象存储桶备份/跨桶复制/离线异地恢复”标记为阻塞，不能由本地目录结果推断。

### 6.3 复现命令

```powershell
$root = '<仓库根>'; $py = "$root\.venv\Scripts\python.exe"
# 设置本地测试主密钥（32 字节 base64；不要使用生产密钥，不要提交）
$env:ACCOUNTING_BACKUP_KEY = '<base64-32-bytes>'
Set-Location "$root\tmp_test\g2-snapshot-20261216-v3"
& $py scripts\g2_restore_drill.py --config "$root\tmp_test\g2-pg-v2\pg16\unified.json" --major 16 `
  --out "$root\tmp_test\g2-evidence-20261216-v3\restore-pg16-final3" `
  --capacity-report "$root\tmp_test\g2-evidence-20261216-v2\capacity-pg16\report.json" `
  --pg-bin "C:\Users\Fei\AppData\Local\Temp\nexus-g2-pg16\pgsql\bin" `
  --source-storage "$root\tmp_test\g2-evidence-20261216-v3\source-originals"
& $py scripts\g2_restore_drill.py --config "$root\tmp_test\g2-pg-v2\pg17\unified.json" --major 17 `
  --out "$root\tmp_test\g2-evidence-20261216-v3\restore-pg17-final" `
  --capacity-report "$root\tmp_test\g2-evidence-20261216-v2\capacity-pg17\report.json" `
  --pg-bin "C:\Users\Fei\AppData\Local\Temp\nexus-stage21-pg17\pgsql\bin"
```

注意：`--source-storage` 用于复用先前由合成原件持有的目录，避免历史失败运行遗留的 `upload_intents` 行引用丢失；若在干净源库上首次运行可省略。恢复 marker 在 `restore_dir` 根，原件在 `restore_dir/originals`，检查 marker 时传 `restore_dir/originals` 作为 `attachment_root`（父目录即 restore_dir）。每次演练会新建目标库并保留供复核；清理时只删除本次新建的隔离目标库。

## 7. 值班与 SLA

只读工具：`scripts/g2_oncall_check.py`。值班手册见 `docs/G2_ONCALL_SLA_RUNBOOK.md`。

- 检查项与默认阈值：`restore_hold_rows=0`、`lock_waiters=0`、`idle_in_transaction=0`、`connection_ratio=0.8`、`oldest_queue_age_seconds=900`、`source_rejections=0`、`notification_unknown=0`、`unresolved_critical_alerts=0`。
- 只读查询 `pg_stat_activity`、`accounting.restore_state`、`monthly_open_batches/items`、源拒绝、通知 unknown、`ops_alerts`、`worker_heartbeats`，不修改数据库；`automatic_action=false`，不会自动重试、自动过账、自动变更权限或释放 hold。
- 退出码：0=ok，2=有违约/关注，1=脚本错误。输出 `g2-oncall-v1` JSON。
- 实跑（快照 v3，真实隔离库）：
  - PG16 `tmp_test/g2-evidence-20261216-v3/oncall-pg16.json`：`status=ok`，observed 除 `connection_ratio=0.01` 外全 0，`breaches=[]`，`server_major=16`，库 `ak01_local_ak05_ci_pg16_1d784f2fbbd2_unified`。
  - PG17 `tmp_test/g2-evidence-20261216-v3/oncall-pg17.json`：`status=ok`，observed 除 `connection_ratio=0.01` 外全 0，`breaches=[]`，`server_major=17`，库 `ak01_local_ak05_ci_pg17_240323d0a5ff_unified`。
  - `checked_at=2026-12-16T13:44:53+0800`。
- 单位测试 `nexus_backend/tests/test_g2_oncall_check.py` 6 passed、`nexus_backend/tests/test_g2_restore_drill.py` 10 passed（`pytest -q` 合计 16 passed in 0.32s）；`ruff check` 5 个 G2 脚本/测试文件通过。
- 外部值班平台（PagerDuty/短信/IM 群/告警路由）与客户签认的 SLA 数值在本环境未接入/未取得，**阻塞**；当前仅提供本地只读检查、默认阈值与人工值班手册，不宣称已完成生产告警闭环。

## 8. 剩余阻塞与后续

1. **对象存储**：无独立对象存储（Supabase/MinIO/S3）实例与凭据，对象存储备份、跨桶/异地归档和恢复未验证 → 阻塞，需提供隔离测试桶、凭据交付方式与网络白名单后补跑。
2. **生产级独立 PG / 同候选复验**：本次为本地 WSL 单机隔离 PG16/17，非独立 CI/生产实例；工作区仍在变化，证据对应冻结快照 source 3017/3021，不是最终工作区候选。需要在冻结的最终候选上通过远端 CI/独立 PG16/17 重跑迁移、容量、恢复与 oncall，并同步迁移复核；当前 `migration-review.json` 保持 `pending_postgres_apply`。
3. **值班平台与 SLA 签认**：未接入真实告警通道、未取得客户/运维对阈值和响应时限的签认 → 阻塞；只读工具与手册可先供人工试点。
4. **归档/分片实施**：仅为评估建议，未实现分片、WAL 归档/PITR、跨地域副本；需结合生产容量基线与业务批准另行立项。
5. 未 commit/push/deploy；未使用真实客户数据或生产凭据。
