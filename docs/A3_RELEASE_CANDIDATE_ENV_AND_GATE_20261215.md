<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# A3 发布候选收口：测试环境、候选指纹、本地门禁与迁移复核核对

- 日期：2026-12-15
- 范围：A3（固定测试环境与命令、重算唯一候选 HEAD/source/migration 指纹、核对 release_candidate 流程与 `deploy/release/migration-review.json` 一致性、复核 A1 PG 状态、复跑本地迁移/发布门禁/权限/恢复/合成基线检查、记录阻塞与所需授权）。
- 结论：**本地工程检查通过；发布门禁按设计保持阻断，未 commit / push / deploy，未改线上环境，未手改任何回执或 CI/PG 证据。** 本轮没有推送或发布授权，也没有独立 PG16/17 实例、远端 CI 运行或客户资料/授权。

## 1. 固定测试环境与命令

| 项目 | 固定值 |
| --- | --- |
| 仓库 | `C:\Users\Fei\Desktop\AI应用\nexus-ai-kuaiji` |
| HEAD | `f509f5c3fc612c18c3fb94c75015d1feda962800`（2026-12-12 03:36:18 +0800，「ci(deploy): deploy only on explicit operator dispatch」） |
| 后端解释器 | 项目 `.venv\Scripts\python.exe`：Python 3.14.1，fastapi 0.133.1 / starlette 1.8.0 / uvicorn 0.42.0 / pytest 9.1.1 / ruff 0.17.0（uv 0.11.21 建，`include-system-site-packages=false`） |
| 系统 Python（仅用于对照，不用于后端测试） | `C:\Users\Fei\AppData\Local\Programs\Python\Python314\python.exe`：Python 3.14.1，fastapi 0.109.0 / starlette 0.35.1 / uvicorn 0.40.0 / pytest 9.0.2 |
| Node / npm | Node v26.5.0 / npm 11.17.0 |
| e2e 浏览器依赖 | Playwright Chromium（webServer 调用 PATH 上的 `python`，运行 e2e 前须把 `.venv\Scripts` 放到 PATH 最前） |
| 构建临时目录 | 本机系统 TEMP 下 esbuild 写临时文件曾被拒绝，`npm run build` 用仓库内 `tmp_test\esbuild-tmp` 作为 TEMP/TMP 后通过（仅环境差异，不是代码问题） |

固定命令（`.venv` 必须显式指定；后端测试不使用系统 Python）：

```powershell
# 环境校验
.\.venv\Scripts\python.exe scripts\check_test_env.py
.\.venv\Scripts\python.exe scripts\env_doctor.py --json

# 后端分组回归
.\.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_qs01_migration_integrity.py nexus_backend/tests/test_ag00_migration_idempotency.py nexus_backend/tests/test_release_deploy_contract.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_migration_idempotency_ledger.py nexus_backend/tests/test_migration_idempotency_scanner.py nexus_backend/tests/test_migration_money_types.py nexus_backend/tests/test_dcp_migration_diagnostics.py nexus_backend/tests/test_release_gate.py nexus_backend/tests/test_release_candidate.py nexus_backend/tests/test_plt00_release_gate.py nexus_backend/tests/test_next_p0_release_contract.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_access_scope_policy.py nexus_backend/tests/test_directory.py nexus_backend/tests/test_plt06_graded_access.py nexus_backend/tests/test_admin_derived_permissions.py nexus_backend/tests/test_r05_report_export_permissions.py nexus_backend/tests/test_stage20_access_reads.py nexus_backend/tests/test_contact_only_access.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_recovery_evidence.py nexus_backend/tests/test_recovery_inventory_coverage.py nexus_backend/tests/test_recovery_port_lifecycle.py nexus_backend/tests/test_p01_recovery_business_contract.py nexus_backend/tests/test_p01_recovery_inventory.py nexus_backend/tests/test_finance_recovery_contract.py nexus_backend/tests/test_dcp_recovery_inventory.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_a2_formal_seed.py nexus_backend/tests/test_plt09_measurement.py nexus_backend/tests/test_p0_03_taxi_dual_period.py -q -p no:cacheprovider

# 迁移/指纹/门禁
.\.venv\Scripts\python.exe scripts\check_migration_idempotency.py
.\.venv\Scripts\python.exe -c "import sys, json; sys.path.insert(0, 'scripts'); from release_candidate import candidate_fingerprint, worktree_clean; print(json.dumps({'candidate': candidate_fingerprint(), 'worktree_clean': worktree_clean()}, ensure_ascii=False))"
.\.venv\Scripts\ruff.exe check nexus_backend scripts

# 前端
npm run typecheck
npm run lint
npm test
npm run build

# 定向 e2e（A2 全链路与 P1 回归，webServer 需 .venv Python 在 PATH 最前）
$env:PATH = "$PWD\.venv\Scripts;$env:PATH"
npx playwright test e2e/a2-formal-voucher-flow.spec.ts e2e/p1-documents-workbench.spec.ts --reporter=line
```

说明：`.venv` 与系统 Python 的差异是历史失败的根因（系统全局 fastapi 0.109.0 / starlette 0.35.1 不支持 `TestClient(client=...)` 等用法）。`scripts/e2e_runtime.ts` 的 webServer 使用 PATH 上的 `python`，所以跑 Playwright 时必须在命令级前置 `.venv\Scripts`，不能改测试或跳过用例来绕过。`ruff` 使用 `.venv\Scripts\ruff.exe`（0.17.0）。

## 2. 唯一候选指纹（2026-12-15 23:26 左右重算）

在仓库根目录通过 `scripts/release_candidate.py` 的 `candidate_fingerprint()` / `worktree_clean()` 重算（只读，不写 Git、不联网；`docs/` 不在 source 指纹范围内，故写验收文档不改变 source 指纹）：

```json
{
  "head": "f509f5c3fc612c18c3fb94c75015d1feda962800",
  "source_files": 2786,
  "source_sha256": "22e3c0c30d4d1025a98732d1c06c1d132a63d88c352c67508a62095b44bf3f3d",
  "migration_files": 570,
  "migration_sha256": "a7a68b7ba02f9b07d99f0c2e9f1ae0e89a621f021fd529d3d1f26c0ae50e0b01",
  "worktree_clean": false
}
```

`worktree_clean=false`：当前工作区相对 HEAD 有 126 项已修改/未跟踪文件（2026-12-15 23:37 重算；随协作成员并行改动可能变化；含 P0、P1_01/P1_02/P1_03、A1、A2 及其他协作成员的未提交改动）。按任务约束，**未获明确授权不得 commit / push / deploy**；候选指纹只描述本地字节，不代表发布批准。任何后续源码变化都必须重新核对指纹；本文件不把旧候选证据拼接成新候选结论。

## 3. 本地检查真实结果

| 检查 | 命令/对象 | 真实结果 |
| --- | --- | --- |
| 测试环境锁 | `.venv\Scripts\python.exe scripts\check_test_env.py` | 退出 0：`python 3.14.1`、`lock ...requirements.lock (36 packages)`、`environment matches lock` |
| 环境诊断 | `.venv\Scripts\python.exe scripts\env_doctor.py --json` | 退出 0；`not_checked`: `postgres16`、`postgres17`、`joint_recovery`、`browser`、`real_channels`、`production` |
| 迁移/发布历史 | 6 个测试文件（见 §1） | **47 passed**，9.92s，退出 0，无跳过 |
| 发布门禁/候选/幂等 | 8 个测试文件（见 §1） | **176 passed**，55.12s，退出 0，无跳过 |
| 权限与访问范围 | 7 个测试文件（见 §1） | **61 passed, 7 skipped**，108.78s，退出 0；skip 为需真实 PG/外部环境的用例，未伪造 |
| 恢复契约/证据/清单 | 7 个测试文件（见 §1） | **50 passed**，46.77s，退出 0；2 条既有 warning（StarletteDeprecationWarning、jwt 测试密钥长度提示），非本轮引入 |
| 种子与合成基线 | `test_a2_formal_seed.py`、`test_plt09_measurement.py`、`test_p0_03_taxi_dual_period.py` | **20 passed**，85.77s，退出 0 |
| 迁移幂等（静态+SQLite） | `.venv\Scripts\python.exe scripts\check_migration_idempotency.py` | 退出 0；30 条 `dynamic_ddl`（EXECUTE/DO $$/format()）静态扫描无法判定，标记为需真实 PostgreSQL 回放——A1 已在 PG16.15/17.11 实跑覆盖（§4） |
| 迁移复核一致性 | `verify_migration(migration-review.json, candidate_fingerprint())` | 返回 `{"baseline_digest": "c854339d3383158d2fa699ce0fc244a4a35dc36c12df1212ae693752e4ba8711", "rollback": "forward_repair"}`；receipt 的 `candidate_migration_sha256` 与当前 `migration_sha256` 相等，`status=verified` |
| ruff | `.venv\Scripts\ruff.exe check nexus_backend scripts` | `All checks passed!`，退出 0 |
| typecheck | `npm run typecheck` | 退出 0 |
| lint | `npm run lint` | 退出 0（无输出错误） |
| 前端单测 | `npm test` | **182 files / 1611 tests passed**，5.30s，退出 0 |
| 构建 | `npm run build`（TEMP=tmp_test\esbuild-tmp） | 退出 0，`✓ built in 3.98s` |
| 定向 e2e（同候选 source 指纹） | A2 文档记录：`npx playwright test e2e/a2-formal-voucher-flow.spec.ts e2e/p1-documents-workbench.spec.ts --reporter=line` | **6 passed**（A2 全链路 1 + P1 回归 5），48.5s；截图在 `tmp_test/a2-formal-voucher-e2e/`（10 张）并在 `docs/A2_FORMAL_LEDGER_SEED_AND_VOUCHER_E2E_20261215.md` 登记。该证据由 A2 任务在相同 HEAD/source/migration 指纹上产出，本任务未重复伪造 |

补充：`check_migration_idempotency.py --strict-review` 退出 1 是设计行为（动态 DDL 必须由真实 PostgreSQL 覆盖），A1 已在 PG16.15/17.11 实跑覆盖；本轮只重跑默认模式并记录退出 0。`npm run test:frontend-budget` 的既有预算告警属 FE01 外部门槛，本轮未修改预算、未把它算作通过。`scripts/release_gate.py verify` 与 `scripts/check_release_candidate.py` 的完整发布模式因缺少下述同候选证据而不能通过——本轮没有伪造运行目录，也没有手改任何回执。

## 4. release_candidate / migration-review 与 A1 PG 状态核对

- `deploy/release/migration-review.json`：`status=verified`，`candidate_migration_sha256=a7a68b7b…`（与当前 570 文件 migration 指纹一致），`baseline_digest=c854339d…`，`rollback=forward_repair`，`reviewed_by=lead`，`apply_evidence` 指向 2026-12-15 本地 A1 PG16.15/17.11 实跑（`tmp_test/a1-pg-20261215/upgrade/pg16.json`、`pg17.json`，`schema=a1-postgres-migration-check-v1`、`status=passed`、326 迁移空库 + 基线 335→336–339 升级、RLS/触发器/运行时角色、3/3×2 测试）；notes 明确 `accounting.yml` 与 n02/n03 远端门禁、technical/build/recovery 证据与人工批准尚未具备。
- **A1 状态**：A1 已完成本地一次性 PG16.15/17.11 实跑并落盘证据（详见 `docs/A1_POSTGRES_MIGRATION_VERIFICATION_20261215.md`）；A1 的证据 `candidate.source_files=2785 / source_sha256=f05ef933…` 生成时点早于 A2 最终登记（当前 2786 / `22e3c0c3…`），但 `migration_files=570 / migration_sha256=a7a68b7b…` 与当前完全一致——A1 后没有新增/修改迁移，因此**迁移指纹层面的 PG16/17 证据继续成立，migration-review 保持 verified**（本轮没有新迁移可触发 `pending_postgres_apply`，也未用旧候选证据覆盖新迁移）。但该证据**不能**当作当前 source 候选的同候选 technical/recovery/build 证据。
- 发布门禁要求的同候选证据（`scripts/release_gate.py` / `scripts/check_release_candidate.py`）当前均缺失：
  1. 远端 `accounting.yml` 在精确提交上的运行：verify、e2e (N) (4)、security、V07–V10 same-candidate dev and preview、AK05 PG16/17、N02/N03 PG16/17、Same-candidate evidence check 全部成功——当前工作区未提交/未推送，无法出现该运行；
  2. N02/N03 PG16/17 的 `summary.json`（schema `n02-n03-pg-gate-v1`、`status=passed`、候选/契约/迁移摘要一致、junit 原始报告）与 `controlled-release-check-v1`（technical 模式）——没有运行目录，`check_release_candidate.py` 无法通过；
  3. `release-build-v1`（build 阶段）与 `p01-recovery-evidence-v1` + P01 三阶段 JUnit（regression/joint/identity）——没有同候选远端/恢复运行证据；
  4. `controlled-release-plan-v1`（reviewed_by、platform checks、runtime heads、rollout/rollback 步骤）与人工发布批准——未提供。
- **所需外部条件/授权（均为阻塞而非本地通过）**：
  - 明确授权对当前候选做 commit / push（含决定是否先把全部未提交改动整理为提交）；
  - 授权并在 GitHub 上由操作员触发 `accounting.yml`（workflow_dispatch / main push），提供运行访问权限以核对 `resolve` 结果；
  - 可用于 N02/N03 与 P01 联合恢复的独立 PG16/17 实例（A1 的一次性本地 PG 集群已停止；需恢复/提供新实例并授权运行技术门禁与恢复证据采集）；
  - 发布计划与人工批准（reviewed_by / release_reference）、部署授权与线上回执核对；本轮均**没有**。
- `release_candidate.py` 无独立 CLI 主入口，重算指纹请使用 `candidate_fingerprint()` / `worktree_clean()`（见 §2 的 JSON 字段）；`check_release_candidate.py` 的 CLI 为 `--pg16 --pg17 --mode technical|release --release-plan --out`（`--out` 仅允许新建文件）。本轮未生成任何伪造运行目录或发布计划。

## 5. 发布说明（未发布）

- 当前候选只完成了本地 SQLite / 合成数据 / 本地 HTTP 与服务层的工程验证；**没有** commit、push、deploy、线上变更、真实客户数据、生产凭据或真实外部通道。
- 迁移复核：`deploy/release/migration-review.json` 沿用 A1 的同迁移指纹 PG16/17 实跑证据，保持 `verified`（针对迁移摘要 `a7a68b7b…`），但其中 notes 所列同候选 technical/build/recovery 证据与人工批准仍缺，发布门禁按设计阻断。
- 发布前必须在同一候选上重跑：PG16/17（N02/N03 与 AK05 相关门禁）、P01 联合恢复三阶段、远端 CI（含 e2e 桌面/手机 dev+preview、V07–V10）、构建证据与容量检查，并取得人工批准与部署授权后核对远端运行回执。在此之前，任何“已验证/可发布/已上线”的表述都不成立。
- 本文件不修改任何历史候选记录，也不以本轮本地通过推断远端 CI 或客户试点结论。

## 6. A3 改动文件

- 新增：`docs/A3_RELEASE_CANDIDATE_ENV_AND_GATE_20261215.md`（本文件）
- 更新：`docs/CURRENT_ACCEPTANCE.md`（追加 A3/A4 登记行与索引说明）
- 更新：`docs/pilot/BASELINE_KIT.md`、`docs/pilot/CUSTOMER_INPUTS.md`（追加 A4 清单交叉引用）
- 新增：`docs/pilot/A4_CLIENT_DATA_AUTHORIZATION_BASELINE.md`（A4 交付，见其自身文件）
- 无源码/迁移/测试/回执改动；未手改 `deploy/release/migration-review.json` 或任何 A1/A2/P1 证据文件。
