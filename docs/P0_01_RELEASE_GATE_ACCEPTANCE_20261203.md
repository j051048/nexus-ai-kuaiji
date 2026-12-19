<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# P0-01 发布只接受通过验收的同一版本（批次 1）

状态：本地工程验收通过；远端 CI、主机部署与真实回退未执行（无授权，且本机不具备隔离主机）。
日期：2026-12-03。
基线：`bb70179c`（上一轮审计候选）。实施时 HEAD 已前进到 `0d9eb59b38b3d3d90dc7e604df2d1a641c5ccdc5`（他人提交）。

## 候选绑定

本轮改动未提交，因此不能只用 HEAD 绑定。候选 = `0d9eb59b38b3d3d90dc7e604df2d1a641c5ccdc5` + 以下 15 个文件的 SHA-256：

| 文件 | SHA-256 |
|---|---|
| `.github/workflows/deploy-backend.yml` | `738275ca79aff1ff619ea5c5802e310c9f6f58fa054d4d5f31e3e9e5002e0a0b` |
| `.github/workflows/deploy-web.yml` | `de2d42f5a7a81ca06106a8916de5a652c574673d8bebafaa004861bd659787c1` |
| `nexus_backend/app/main.py` | `9ccb148cee63b01116bc15a8c762e82875f22a70e0c36e53d0e7d2c3749a31c2` |
| `nexus_backend/app/build_identity.py` | `8e96181d5dda6630ac4f78f17b9d11df55ed42cb34ca337c50818104b71cca5e` |
| `scripts/run_accounting_service.py` | `481059140d4286dc7ee8fd6cfab76fd911bf78cbe8c345da2646f464c5c0fdd2` |
| `scripts/release_gate.py` | `5abf39fe7baec06831c04d1cd8cb793e27f6171f44cf2b6570c5f26ca52eacc4` |
| `scripts/verify_release_runtime.py` | `a1d0818bacca8db22391ebfb3e5ba80cc22d22d1ee7e21c7a4ff0133a831d7fb` |
| `scripts/deploy_coolify.py` | `391f3dd4631f80277ba651517dafcf71e02ac0d73cb58bfd84a57d912d4b5bfd` |
| `deploy/release/migration-review.json` | `7f8ecbb2e01487c64cb4d6c142d52fcd80153a2da38410f4ce9d0c0368e22c19` |
| `deploy/web/build-image.sh` | `a58fee44ff4127058776473f87016f2874206acd28c034f3e5b2c052c965ef24` |
| `nexus_backend/tests/test_build_identity.py` | `01321eee07ccd07f4be98baea868b9542d055b1c76fdbce530f67069166ef540` |
| `nexus_backend/tests/test_release_gate.py` | `b390e82228b8d2038eb46adbda21a22349d8fd42caf0f59aca7e5e97faa05c0b` |
| `nexus_backend/tests/test_release_deploy_contract.py` | `8c7984da4bf2ee77250a56f907df4ee81afb13d967b9ea48cd023540a2603288` |
| `nexus_backend/tests/test_deploy_coolify.py` | `735e2b0fe1f100507528cdf86edc359ebfe1ca6cfb0f5d52f968ff07f1a43c81` |
| `nexus_backend/tests/test_demo_deployment.py` | `44208bf330db1c8d77038e3345e2c343bbd4a5648af7581026ffc5f810d859a3` |

归属：全部为本轮主代理改动。除上述文件外未触碰工作区；`accounting.yml` 等他人改动已在基线提交中，本轮未覆盖。

## 红测与绿测

红测（实现前）：`python -m pytest nexus_backend/tests/test_release_gate.py nexus_backend/tests/test_release_deploy_contract.py -q -p no:cacheprovider`
结果：collection error，`ImportError: cannot import name 'release_gate' from 'scripts'`；部署契约测试完全未收集。原因即目标缺口：仓库没有同候选发布门禁、没有运行时版本核验、部署工作流在 push main 直接触发。

绿测（实现后）：

```
python -m pytest nexus_backend/tests/test_build_identity.py \
  nexus_backend/tests/test_release_gate.py \
  nexus_backend/tests/test_release_deploy_contract.py \
  nexus_backend/tests/test_deploy_coolify.py \
  nexus_backend/tests/test_business_api.py \
  nexus_backend/tests/test_demo_deployment.py \
  nexus_backend/tests/test_telemetry_and_metrics.py \
  nexus_backend/tests/test_n02_n03_ci_contract.py -q -p no:cacheprovider
```

结果：177 passed，1 warning（38.07s），通过 177 / 失败 0 / 跳过 0。
`python -m ruff check` 上述脚本与测试：All checks passed。
两份部署工作流用 PyYAML 解析通过，触发仅 `workflow_run`（Accounting foundation completed，main）与 `workflow_dispatch`。
既有用例调整说明：`test_demo_deployment.py` 原先断言 worker 健康体等于固定 `{"status":"process_running"}`；新契约要求同一端点报告 `version/commit/role`，否则无法核验“200 但旧版本”。已改为断言完整身份，并保留“未初始化前不监听、未知路径 404、无数据库/业务状态声明”的语义；未放宽断言。

## 实际改动（复用与新增）

- 新增 `nexus_backend/app/build_identity.py`：所有可被探测的进程统一报告 `version/commit/role`；提交只接受 40 位小写十六进制，缺失或非法即 `unknown`，绝不默认通过。Coolify 的 `SOURCE_COMMIT` 可作为回退，显式 `ACCOUNTING_BUILD_COMMIT` 优先。
- `/api/health` 与 worker `/healthz` 增加身份字段；`FastAPI(version=...)` 与 `APP_VERSION` 单一来源。
- 新增 `scripts/release_gate.py`：只允许 `workflow_run` 的 `head_sha` 或手工显式提交；逐个核对必需 job（含 PG16/PG17 各自 N02/N03、4 个 e2e shard、security、V07–V10），失败/取消/跳过/缺证据一律阻塞；A 的验收证据不能批准 B；同候选检查结果、迁移复核、构建产物摘要分别绑定；结果明确 `remote_state_verified=false`、`approval_verified=false`。
- 新增 `scripts/verify_release_runtime.py`：API 与 worker 必须同时返回 200、正确角色、目标提交和目标版本；200 但旧版本、缺字段、错角色、非 JSON、远程明文 HTTP 均失败；只允许 loopback 明文（供 SSH 隧道）。
- 新增 `scripts/deploy_coolify.py`：先 pin 应用提交或镜像 tag 并核对回显，再触发部署并等待 `deployment_uuid` 到终态；排队、失败、取消、超时都不记成功。
- 重写 `deploy-backend.yml`、`deploy-web.yml`：两阶段（gate → deploy/build），deploy checkout 固定 gate 输出的提交；部署前再次读取并核对 `release-gate-receipt`；web 只构建一次 `dist.tar.gz` 并以 `时间戳-短提交` 镜像 tag 发布，运行镜像与 `/build.json` 双重核对。
- 新增 `deploy/release/migration-review.json`、`deploy/web/build-image.sh`（替代被 `.gitignore` 忽略、无法审查的宿主机脚本）。
- 健康字段的既有测试同步更新；新增 4 个测试文件覆盖门禁、契约、运行时核验与 Coolify 轮询。

## 仍缺什么

1. 未推送、未触发远端 CI；本轮的 177 项是本地结果，不能推断远端通过。
2. 未在隔离主机演练真实部署/回退；Coolify 应用需暴露 `ACCOUNTING_BUILD_COMMIT`（或 `SOURCE_COMMIT`）、`ACCOUNTING_BUILD_VERSION`，否则运行时核验会按设计失败。
3. 所需 secrets（`RELEASE_SSH_*`、`COOLIFY_*`、`RELEASE_*_HEALTH_URL`、`RELEASE_WEB_*`）尚未在仓库配置，且不允许在本地读取生产凭据。
4. 迁移复核的 `baseline_digest` 目前与当前摘要相同（`bb70179c..HEAD` 迁移零改动，已验证），这是本轮事实，不是通用规则；后续迁移变化必须重新走复核。
5. 手工触发仍需远端 Actions 页面提供 40 位提交；审核人需在部署前核对 `gate.json` 的 `candidate` 与真实发布意愿。门禁只能证明“同一候选通过”，不能替代人工批准。

下一责任人：具备仓库推送与主机访问权限的发布负责人；需先提交本轮改动，再按同候选触发 Accounting foundation，最后手工触发部署工作流。
