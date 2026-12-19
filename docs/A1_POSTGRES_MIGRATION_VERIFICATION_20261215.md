<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# A1 PostgreSQL 16/17 实库迁移、RLS 与触发器验收（2026-12-15）

任务：`t1 [A1]`（覆盖原任务 A1：PostgreSQL 16/17 实库前向迁移、RLS、触发器与恢复约束验证）。

## 结论

- 在 **独立的一次性本地 PG16.15 与 PG17.11 实例**（WSL2 Ubuntu 22.04，端口 `25631`/`25632`，数据目录 `/home/flydao/.local/share/nexus-local-tests/a1-20261215-4ae40d86/pg16|pg17`，与其它任务的 `p02pg16/17` 25531/25532 分离）上完成真实验证。
- 两个版本均：空库应用全部 **326** 个 PostgreSQL 前向迁移，重复运行应用 **0** 个；从基线 335 构建的已有库升级应用 **336、337、338、339**，重复运行应用 **0** 个；`accounting.schema_migrations` 版本/校验和/兼容性标签与当前迁移文件一致。
- 两个版本均：`accounting` schema 的 **352** 张表全部启用并强制 RLS；6 张 P1 表的策略与守护触发器存在且与测试期望集合一致；4 个运行时角色无 `SUPERUSER`/`BYPASSRLS`/`CREATEROLE`/`CREATEDB`。
- 真实受限角色测试 `nexus_backend/tests/test_a1_postgres_rls_triggers.py`：PG16 **3 passed**、PG17 **3 passed**，0 skipped、0 failed。
- SQLite 空库应用 **244** 个迁移（版本 1–245，存在历史跳号），校验和一致，用生产适配器重新打开后记录稳定为 244。
- `deploy/release/migration-review.json` 已按上述实跑证据更新为 `verified`；`scripts/release_gate.py` 的 `verify_migration` 对当前候选返回通过摘要。**远端 CI、accounting.yml、n02/n03 发布门禁、recovery/build 技术证据与人工发布批准均未执行**，发布门禁仍按设计等待这些同候选证据。

## 候选指纹（本次证据生成时）

| 字段 | 值 |
| --- | --- |
| HEAD | `f509f5c3fc612c18c3fb94c75015d1feda962800` |
| source | 2785 文件 / `f05ef9331b5713d6be166402c854bcad0df8d112328015903f6a266f10c2e364` |
| migration | 570 文件（PostgreSQL 326 + SQLite 244）/ `a7a68b7ba02f9b07d99f0c2e9f1ae0e89a621f021fd529d3d1f26c0ae50e0b01` |

证据 JSON 内嵌同一候选指纹；后续任何源码变动都需要按仓库流程重算指纹并重跑受影响的 PG 验证，不得继续沿用本记录。

收尾复核（2026-12-15 23:12）：其它工作包并行改动使 `candidate_fingerprint()` 的 source 变为 2786 文件 / `9f1156ad8e7e5f1471a638a699047631d2a323482dd7a85a22abec21b2d7f9de`；HEAD 与 migration 指纹（570 文件 / `a7a68b7b…`）未变，`verify_migration` 仍通过。本轮 PG 证据对应上表证据生成时的同一 migration 指纹，最终发布候选需在全部工作包收敛后重算。

## 环境与隔离

- WSL2 Ubuntu 22.04，PostgreSQL 16.15（`/usr/lib/postgresql/16/bin`）与 17.11（`/usr/lib/postgresql/17/bin`），集群由当前 WSL 用户 `flydao` 以 `initdb` 初始化并用 `pg_ctl` 启动，进程只用于本次任务。
- 端口 `25631`（PG16）、`25632`（PG17）；`listen_addresses=0.0.0.0` 以便 Windows 主机经 `127.0.0.1` 回环转发连接；`fsync=on`、`synchronous_commit=on`、`full_page_writes=on`。
- `pg_hba.conf`：本机 socket `trust`（仅本地 socket 管理员运维），TCP `127.0.0.1/32` 与 `::1/128` 为 `scram-sha-256`。密码只存于 WSL 私有文件 `pw16`/`pw17` 和 Windows `%TEMP%\a1-pg-20261215\private\*.json`，均不在仓库内、不写入报告或日志。
- 通过 `scripts/ak05_postgres_gate.py prepare --allow-create-local-databases` 为每个版本创建 4 个隔离库（`unified/process/attempt/regression`）及受限登录角色（`ak05_runtime`/`ak05_worker`/`ak05_projection`，随机密码仅写入 `tmp_test` 私有配置目录）。测试由 `scripts/test_accounting_postgres_isolated.py` 运行，强制只允许配置内的四个本地 DSN、禁止外部 socket/DNS。

## 可复现命令

以下命令在仓库根目录执行；`$BASE` 为 WSL 内一次性目录，`$WIN` 为 Windows 侧私有配置目录（均不得提交）。

```bash
# 1) WSL 内初始化并启动两个一次性集群（以 flydao 用户执行）
BASE=$HOME/.local/share/nexus-local-tests/a1-<run>
mkdir -p "$BASE/pg16" "$BASE/pg17"
umask 077; printf '%s' '<本地随机口令>' > "$BASE/pw16"; printf '%s' '<本地随机口令>' > "$BASE/pw17"
/usr/lib/postgresql/16/bin/initdb -D "$BASE/pg16/data" --locale=C --encoding=UTF8 -U postgres \
  --pwfile="$BASE/pw16" --auth-local=trust --auth-host=scram-sha-256
/usr/lib/postgresql/17/bin/initdb -D "$BASE/pg17/data" --locale=C --encoding=UTF8 -U postgres \
  --pwfile="$BASE/pw17" --auth-local=trust --auth-host=scram-sha-256
/usr/lib/postgresql/16/bin/pg_ctl -D "$BASE/pg16/data" -l "$BASE/pg16/server.log" \
  -o "-p 25631 -k $BASE/pg16 -c listen_addresses=0.0.0.0 -c fsync=on -c synchronous_commit=on -c full_page_writes=on" start
/usr/lib/postgresql/17/bin/pg_ctl -D "$BASE/pg17/data" -l "$BASE/pg17/server.log" \
  -o "-p 25632 -k $BASE/pg17 -c listen_addresses=0.0.0.0 -c fsync=on -c synchronous_commit=on -c full_page_writes=on" start
# 2) 创建管理员库并写 Windows 私有配置（口令不进入仓库）
/usr/lib/postgresql/16/bin/psql -h "$BASE/pg16" -p 25631 -U postgres -d postgres \
  -c 'CREATE DATABASE ak01_local_ak05_a1admin_pg16'
/usr/lib/postgresql/17/bin/psql -h "$BASE/pg17" -p 25632 -U postgres -d postgres \
  -c 'CREATE DATABASE ak01_local_ak05_a1admin_pg17'
# 私有 JSON 形状：{"admin":"postgresql://postgres:<口令>@127.0.0.1:25631/ak01_local_ak05_a1admin_pg16"}
```

Windows 侧（项目 `.venv` Python）：

```powershell
$env:PYTHONIOENCODING = 'utf-8'
# 3) 建立每个版本的隔离库、受限登录与私有配置文件
.venv\Scripts\python.exe scripts/ak05_postgres_gate.py prepare --admin-config "$env:TEMP\a1-pg-20261215\private\pg16-admin.json" --major 16 --out tmp_test\a1-pg-20261215\pg16\prepare --allow-create-local-databases
.venv\Scripts\python.exe scripts/ak05_postgres_gate.py prepare --admin-config "$env:TEMP\a1-pg-20261215\private\pg17-admin.json" --major 17 --out tmp_test\a1-pg-20261215\pg17\prepare --allow-create-local-databases
# 4) 空库应用 + 基线 335 升级验证（每版本各建一个一次性库并在结束后删除）
.venv\Scripts\python.exe scripts/a1_postgres_upgrade_check.py --admin-config "$env:TEMP\a1-pg-20261215\private\pg16-admin.json" --major 16 --out tmp_test\a1-pg-20261215\upgrade\pg16.json
.venv\Scripts\python.exe scripts/a1_postgres_upgrade_check.py --admin-config "$env:TEMP\a1-pg-20261215\private\pg17-admin.json" --major 17 --out tmp_test\a1-pg-20261215\upgrade\pg17.json
# 5) 真实受限角色连接下的 RLS/触发器测试
.venv\Scripts\python.exe scripts/test_accounting_postgres_isolated.py --config tmp_test\a1-pg-20261215\pg16\prepare\regression.json nexus_backend/tests/test_a1_postgres_rls_triggers.py -q
.venv\Scripts\python.exe scripts/test_accounting_postgres_isolated.py --config tmp_test\a1-pg-20261215\pg17\prepare\regression.json nexus_backend/tests/test_a1_postgres_rls_triggers.py -q
```

## 实跑结果

### 1. 空库前向迁移与已有库升级（`scripts/a1_postgres_upgrade_check.py`）

脚本行为：校验管理员 DSN 为回环的显式隔离端口 AK05 库；创建两个一次性数据库（`ak01_local_ak05_a1verify_pg{major}_<uuid>_empty`、`..._upgrade`）；调用生产 `scripts.migrate_accounting.migrate()` 完成空库应用和幂等重跑；对升级库先用生产 `migrate()` 仅应用到 335 基线（通过运行时收窄 `migration_files` 列表实现，**不修改任何迁移文件**），确认 6 张 P1 表都不存在、基线 ledger 为 322 条，再恢复完整列表调用生产 `migrate()` 前向升级并重跑；全程校验 ledger 校验和/兼容性标签、表级 RLS 强制、P1 策略/触发器、运行时角色属性；最后 `DROP DATABASE ... WITH (FORCE)` 清理一次性库。输出 JSON 不包含 DSN/口令。

| 项目 | PostgreSQL 16.15 | PostgreSQL 17.11 |
| --- | --- | --- |
| `server_version_num` | `160015` | `170011` |
| 空库应用版本数 | 326（全部） | 326（全部） |
| 空库再次运行应用 | 0（幂等） | 0（幂等） |
| 升级库基线应用版本数 | 322（版本 ≤335） | 322（版本 ≤335） |
| 基线时 P1 表存在数 | 0/6 | 0/6 |
| 升级应用版本 | `[336, 337, 338, 339]` | `[336, 337, 338, 339]` |
| 升级后再次运行应用 | 0（幂等） | 0（幂等） |
| ledger 校验和/兼容性 | 326/326 一致 | 326/326 一致 |
| RLS 启用且强制表数 | 352/352 | 352/352 |
| P1 策略数 | documents 1、lines 1、events 2、vouchers 1、roles 3、attachments 2 | 同左 |
| P1 守护触发器数 | documents 2、lines 2、events 2、vouchers 2、roles 2、attachments 4 | 同左 |
| 运行时角色危险属性 | 4 个角色全部无 | 4 个角色全部无 |
| 结果 | `passed`，`errors: []` | `passed`，`errors: []` |
| 证据文件 | `tmp_test/a1-pg-20261215/upgrade/pg16.json` | `tmp_test/a1-pg-20261215/upgrade/pg17.json` |

脚本控制台输出（两版本相同结构）：

```json
{"status": "passed", "major": 160015, "server_version": "16.15 (Ubuntu 16.15-1.pgdg22.04+2)", "empty_applied": 326, "upgrade_applied": [336, 337, 338, 339], "errors": []}
{"status": "passed", "major": 170011, "server_version": "17.11 (Ubuntu 17.11-1.pgdg22.04+2)", "empty_applied": 326, "upgrade_applied": [336, 337, 338, 339], "errors": []}
```

### 2. 真实受限角色 RLS 与触发器直写保护（`nexus_backend/tests/test_a1_postgres_rls_triggers.py`）

测试 fixture 通过管理员连接迁移并准备两家事务所/公司/账簿/用户夹具；业务与越权断言用受限登录 `ak05_runtime`/`ak05_worker`（`NOINHERIT`、`NOSUPERUSER`、`NOBYPASSRLS` 等）连接，管理员只用于夹具和直写触发器反例。三个用例：

1. `test_all_postgres_migrations_applied_with_checksums_and_p1_structure`：实际服务器 major ∈ {16,17}；`migrate` 重跑为 `[]`，`status` 全部“已应用”；ledger 校验和与文件一致；6 张 P1 表与 `schema_migrations` 全部 RLS 启用且强制；P1 触发器集合、策略集合与显式期望完全相等；`accounting_app` 的 SELECT/INSERT/UPDATE/DELETE 授权矩阵、其它三个运行时角色零表权限、`PUBLIC` 零授权。
2. `test_forced_rls_isolates_firms_and_companies_for_reads_and_writes`：A 企业连接看不到也不能改写 B 企业的单据/行/事件/凭证关联/岗位授权/附件，跨企业 INSERT/UPDATE/DELETE 均被 RLS 拒绝；同企业内按草稿/已批准/岗位权限仍有预期读写门控。
3. `test_direct_admin_writes_are_blocked_by_p1_triggers`：以管理员直连（BYPASSRLS）仍被 P1 触发器拒绝：删除单据、修改单据身份字段（编号/账簿）、未递增版本编辑、非法状态迁移（草稿→已批准、已批准→草稿、已批准改摘要）等；同时验证合法的取消/版本递增写入可成功，证明拒绝来自触发器而非连接故障。

| 版本 | 结果 | 用时 | JUnit 证据 |
| --- | --- | --- | --- |
| PostgreSQL 16.15 | 3 passed，0 skipped，0 failed | 2.766s（进程 3.09s） | `tmp_test/ak05-pg-runs/fed794b3b8c04321bf8dfa423ca1bdc9/results.xml` |
| PostgreSQL 17.11 | 3 passed，0 skipped，0 failed | 2.737s（进程 3.06s） | `tmp_test/ak05-pg-runs/80cd35a7085e406b9d72b91c8951a868/results.xml` |

### 3. SQLite 并行前向迁移

- 244 个 SQLite 迁移（与 PostgreSQL 326 个合计 570 个迁移文件）；一次性脚本用生产 `Database` 适配器在空 SQLite 文件上应用：`sqlite_files 244 applied 244 checksums_match True min 1 max 245`；再次通过生产适配器打开：`sqlite_reopen_records 244 stable True`。
- 迁移结构/兼容/历史/幂等离线回归见下节。

### 4. 回归、扫描与 ruff

| 命令 | 结果 |
| --- | --- |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_qs01_migration_integrity.py nexus_backend/tests/test_ag00_migration_idempotency.py nexus_backend/tests/test_release_deploy_contract.py -q` | 47 passed |
| `.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_migration_idempotency_ledger.py nexus_backend/tests/test_migration_idempotency_scanner.py nexus_backend/tests/test_migration_money_types.py nexus_backend/tests/test_dcp_migration_diagnostics.py nexus_backend/tests/test_release_gate.py nexus_backend/tests/test_release_candidate.py nexus_backend/tests/test_plt00_release_gate.py nexus_backend/tests/test_next_p0_release_contract.py -q` | 176 passed |
| `.venv\Scripts\python.exe scripts/check_migration_idempotency.py` | 退出码 0；仅报告 30 条静态扫描无法判定的 `dynamic_ddl`/`do_block`，其中包含 336–339，需真实 PostgreSQL 重放 |
| `.venv\Scripts\python.exe scripts/check_migration_idempotency.py --strict-review` | 退出码 1（设计如此：上述动态 DDL 需真实 PG 重放；本轮 PG16/17 空库与升级实跑已覆盖 336–339 及全部前向迁移） |
| `.venv\Scripts\python.exe -m ruff check scripts/a1_postgres_upgrade_check.py nexus_backend/tests/test_a1_postgres_rls_triggers.py` | All checks passed |
| `.venv\Scripts\python.exe -m ruff format --check scripts/a1_postgres_upgrade_check.py nexus_backend/tests/test_a1_postgres_rls_triggers.py` | 2 files already formatted |
| `python -c "from scripts.release_gate import verify_migration; ..."`（当前 `migration-review.json` 与 `candidate_fingerprint()`） | 返回 `{'baseline_digest': 'c854339d3383158d2fa699ce0fc244a4a35dc36c12df1212ae693752e4ba8711', 'rollback': 'forward_repair'}`，无异常 |

## migration-review 状态

`deploy/release/migration-review.json`：

- `status`: `verified`（仅因本轮真实 PG16/17 实跑覆盖当前候选的全部 326 个 PostgreSQL 前向迁移、空库与 335→339 升级、RLS/触发器/权限验证）。
- `candidate_migration_sha256`: `a7a68b7ba02f9b07d99f0c2e9f1ae0e89a621f021fd529d3d1f26c0ae50e0b01`（未改变，本轮未新增或修改任何迁移文件）。
- `apply_evidence`: 说明 330–339/238–245 新增内容、SQLite 244 项应用、本轮本地一次性 PG16.15/17.11 空库/升级/幂等/RLS/角色结果、A1 测试 3/3 ×2 与证据路径，并明确 accounting.yml 与 n02/n03 CI 未运行。
- `notes`: 570 迁移文件（326 PG + 244 SQLite），PG 证据针对当前 migration sha 刷新，`release_gate.py` 仍需同候选 technical/build/recovery 证据与人工批准。
- 未手改任何回执或历史迁移；未 commit/push/deploy。

## 未验证与剩余阻塞

- **远端 CI / `.github/workflows/accounting.yml`、`n02_n03_postgres_gate` 的 n02/n03 套件、recovery/build 技术证据**：本轮未运行，属于其它工作包/发布流程；`release_gate.py verify` 也因此未做端到端通过，仅验证了 migration 回执解析与单测。
- 本轮 PG 证据来自本机 WSL2 一次性集群（非生产/托管实例），不包含远端状态验证或部署许可。
- 其它任务的 `p02pg16`/`p02pg17`（25531/25532）未被用于本任务，也未改动。
- 验收后已停止本轮启动的 `a1-20261215-4ae40d86` 两个集群（保留数据目录、私有配置与证据）；重跑按上节命令重新 `pg_ctl start` 即可。

## 证据与改动文件

- 新增：`nexus_backend/tests/test_a1_postgres_rls_triggers.py`（真实 PG16/17 迁移、强制 RLS 与触发器测试）
- 新增：`scripts/a1_postgres_upgrade_check.py`（空库应用 + 基线 335 升级的一次性隔离库验证脚本）
- 更新：`deploy/release/migration-review.json`（`pending_postgres_apply` → `verified`，补实跑证据）
- 新增：`docs/A1_POSTGRES_MIGRATION_VERIFICATION_20261215.md`（本文档）
- 更新：`docs/CURRENT_ACCEPTANCE.md`（登记本记录）
- 本地证据（未纳入版本控制）：`tmp_test/a1-pg-20261215/upgrade/pg16.json`、`pg17.json`；`tmp_test/a1-pg-20261215/pg16|pg17/prepare/`；`tmp_test/ak05-pg-runs/fed794b3b8c04321bf8dfa423ca1bdc9/`、`tmp_test/ak05-pg-runs/80cd35a7085e406b9d72b91c8951a868/`；Windows `%TEMP%\a1-pg-20261215\private\` 配置；WSL `~/.local/share/nexus-local-tests/a1-20261215-4ae40d86/` 集群。
