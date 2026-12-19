<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# P0-02A 管理员身份与模型外发授权：本地验收

记录日期：2026-12-03（Asia/Shanghai）
工作区基线：HEAD `0d9eb59b`，未提交；本记录只绑定下列文件摘要，不代表远端 CI 或生产授权。

## 目标

1. 界面标示的“管理员强制二次验证”必须与服务端实际策略一致；覆盖未完成验证（AAL1）、已完成验证（AAL2）、warn 与 off。
2. 生产环境企业未配置 AI 外发政策时，聊天、票据识别（含视觉）、分录建议都必须在调用供应商之前被阻断，调用数为零，且不能留下已收费的假象。
3. 事务所 A 管理员不能读取、使用或改变事务所 B 的私有 AI 端点；平台共享端点只读。

## 绑定文件（SHA-256）

| 文件 | SHA-256 |
|---|---|
| `nexus_backend/app/auth/admin_security.py` | `16de0bf5aa39d3830a2654596d8d5adb89c3ca15c7b123b866d9987dea21f877` |
| `nexus_backend/app/intelligence/endpoints.py` | `a6c3b7f749b31121c4698b27ec1c3c4d2c05d94e7174d7b6c34c97bd986fd056` |
| `nexus_backend/app/main.py` | `d9b1fc2880cca00e162f79d43256cee0731b62eab09f3851b9bdf6acf6171efb` |
| `nexus_backend/migrations/postgres/330_ai_endpoint_tenant_scope.sql` | `201028057e0ae9f5ba64b6ad7d1af32ee609a1022955e2ce2ef9b3d966e44124` |
| `nexus_backend/migrations/sqlite/237_ai_endpoint_tenant_scope.sql` | `e307738464bcd4482662f8449ac59b682959489791cbb9245ffb107a9975067e` |
| `nexus_backend/tests/test_p0_02a_tenant_egress.py` | `4c41c52b1b5a006002cb47920784fbff2514eea34f9ce2b1abecb86be06a4dce` |
| `nexus_backend/tests/test_b05_policy.py` | `57d6b2e98c11b0d99c022f0e1a67137672771d37b3728ab28bb4ea2dfd9c0ef2` |
| `nexus_backend/tests/test_migration_structure.py` | `36ed52faf9fdcb9222208dfb031f2053ecc5878dfd6a26f508ca8bc047990ecf` |
| `nexus_backend/tests/test_postgres_integration.py` | `d50c80c003d96f6d25626804daecd98d62e9b8e48d81ff62bcaafe9758740369` |
| `deploy/release/migration-review.json` | `691c571e2a39ee53d20e4c30fda62450e904bb39cf3afa09a0e005328d73d79d` |

## 红测

先写测试再实现，首次运行按预期失败：

- `test_admin_gate_enforces_exactly_the_reported_policy`：`/api/auth/config` 在 supabase+warn 下仍返回 `admin_requires_mfa=true`，而服务端放行；`/api/operations/ai/endpoints` 的 POST 不在 MFA 覆盖范围。
- `test_production_*_stops_before_the_provider`：生产环境未配置政策时，OCR（图片/视觉路径）仍被允许、供应商被调用；分录建议与聊天同理。
- `test_a_firm_cannot_...`：端点表没有 `firm_id`，B 能看到并引用 A 的端点。

## 实现

1. `admin_mfa_required(mode, environ)` 成为唯一判断：仅 supabase 且 `ACCOUNTING_MFA_ENFORCE=enforce` 为真；`/api/auth/config` 同时返回 `admin_requires_mfa` 与 `admin_mfa_enforcement`；中间件与配置共用该判断。`requires_admin_mfa` 补 `POST /api/operations/ai/endpoints`（未扩大 `HIGH_RISK_ACTIONS` 的 5 条固定契约）。
2. 生产环境未配置 managed 政策时，`check_send` 对所有场景（含 chat）阻断；`ACCOUNTING_AI_REQUIRE_MANAGED_POLICY` 不能再在生产关闭该门禁。OCR 图片、视觉识别、分录建议、聊天都在发送前经过同一入口，调用数零；聊天失败记为 `policy_rejected`，不创建已发送成本。
3. `ai_trusted_endpoints` 增加可空 `firm_id`：写入恒为本所；列表、读取、策略引用、`check_send` 候选都按“本所或平台共享（NULL）”过滤；共享端点没有写入 API。PG 迁移 330 以 `actor_firm()` 的读/插策略替换旧的 PUBLIC `USING(true)`；SQLite 迁移 237 仅加列并由服务层过滤。
4. `deploy/release/migration-review.json` 的候选迁移摘要更新为 553 个文件；状态改为 `pending_postgres_apply`，因为 PG16/17 的 RLS 与迁移证据须由授权 CI 产生。**因此同候选发布门禁当前会按设计阻断发布**，直到该状态恢复 `verified`。

## 绿测

```
pytest test_p0_02a_tenant_egress.py test_b05_policy.py test_pg_sql_hygiene.py test_catalog.py \
  test_migration_structure.py test_release_gate.py test_release_deploy_contract.py \
  test_build_identity.py test_demo_deployment.py test_n02_n03_ci_contract.py test_deploy_coolify.py
→ 222 passed, 0 failed, 0 skipped (48.98s)
ruff check <改动文件> → All checks passed
```

覆盖：AAL1/AAL2 × enforce/warn/off 的 403 与配置一致性；生产未配置政策时 chat/视觉 OCR/分录建议的供应商调用数为 0；A/B 端点隔离（列表、读取 404、策略引用 409、候选匹配）；共享端点双所可读可用；既有 B05 政策回归。

## 外部待验证与已知限制

- 本机没有可用的 PG16/17 实例，330 的 RLS 策略只做了静态审查；需在授权 CI 的两个 PG 版本、受限角色下验证双事务所、双企业、撤权竞态与“已尝试发送”计费证据。
- 管理员 MFA 的登记、恢复与 warn→enforce 切换是运维流程，前端 `AdminMfaGate` 未改；本次只保证服务端与配置一致，未在真实 Supabase 项目演练。
- `ai_trusted_endpoints` 的 `(protocol,host,port,path_prefix)` 仍是全局唯一，两家事务所不能各自登记完全相同的 URL；平台共享端点目前只能由迁移/运维种入。
- 未推送、未触发远端 CI、未改动生产配置。
