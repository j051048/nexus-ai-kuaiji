<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# P0-02B 红字/作废/状态不明票据与无依据税率：本地验收

日期：2026-12-03。候选：HEAD `0d9eb59b38b3d3d90dc7e604df2d1a641c5ccdc5` 加本记录列出的未提交改动（工作区不干净，不能把 HEAD 当作完整候选）。

## 目标

同一业务事实换成 XML 或扫描输入，红字、作废、状态不可判定与缺原票关联的控制仍然有效；模型给出正金额或高置信度也不能把矛盾原件变成正常蓝票。询问具体税率时，只有存在可定位、适用且带批准依据的税目记录才回答，缺纳税人身份、缺期间、缺依据或依据冲突时必须说清缺什么。

## 改动与绑定摘要

| 文件 | SHA-256 |
|---|---|
| `nexus_backend/app/intelligence/models.py` | `2e13dcb7aa8abdd3f0cdcf0649598d599ce7958a09813dd1feadfad469abb8c5` |
| `nexus_backend/app/intelligence/checks.py` | `c063be490aef39067f51e9b4097e67370555c5d3e32d9b7a702307a6c8acfdae` |
| `nexus_backend/app/intelligence/structured.py` | `06f3116c3b95838957495c009b0adf499742137baf4490dc91a688effc1337a8` |
| `nexus_backend/app/intelligence/provider.py` | `635b46fd1b5381d0d5bfa9ef29e2d8930cd698ccb4ff2fb10aa1c5d3d58ac34a` |
| `nexus_backend/app/intelligence/service.py` | `1babd9f46dc96eeea4e36909b33cd85ce61ca8334a42dc95df7ad1b1fabd9752` |
| `nexus_backend/app/assistant/tax_rates.py` | `f6010192207e6cb9bc2e72f876b512fa4526c94e6a34897a31def344d7a39858` |
| `nexus_backend/app/assistant/worker.py` | `5b4662a89e63dc6b578b130a2f68bc05c5f0e82aa83af0446a80f7432a6c21da` |
| `nexus_backend/tests/test_p0_02b_invoice_tax.py` | `dc8b601fa74928bc88fd315259678cd5d0c381525be458e7b449314027fb7382` |
| `nexus_backend/migrations/postgres/330_ai_endpoint_tenant_scope.sql` | `201028057e0ae9f5ba64b6ad7d1af32ee609a1022955e2ce2ef9b3d966e44124` |
| `nexus_backend/migrations/postgres/331_assistant_local_answers.sql` | `1a0d82ad60c4782be4058ea2b48c94acbb3d3ed80521546c4ac3e34365dac6d1` |
| `nexus_backend/migrations/sqlite/237_ai_endpoint_tenant_scope.sql` | `e307738464bcd4482662f8449ac59b682959489791cbb9245ffb107a9975067e` |
| `nexus_backend/migrations/sqlite/238_assistant_local_answers.sql` | `ed0f08c0913c7442820bc9a3c4d6bce7293d2399e24568807eff7b90f4311dd8` |
| `deploy/release/migration-review.json` | `1e3a21a4d74a164bd4af2390f9b8aff77af624660da17fb484ecf56eb74ee183` |

票据：`InvoiceDocument` 增加可选 `invoice_status`（normal/red/void/unknown），正常 XML 声明 normal，非 Y 状态继续在解析阶段拒绝；扫描结果中 red/void/unknown 生成 blocking finding，message 明确按冲销或调整流程人工处理并关联原票；制单入口在尚未关闭该 finding 时返回 409，会计关闭后才能生成建议。提示词升级为 `invoice-extraction-facts-v4`，要求模型显式输出状态。

税率：新增确定性 `app/assistant/tax_rates.py`，按公司取生效中的 `tax_profiles` 与该期间适用的 `tax_policy_items`，缺期间、缺纳税人档案、缺依据、同码冲突、多档需业务类型确认分别给出不同回答，齐全时输出税率、依据文号/批准人与有效期。worker 在调用模型前处理该类问题，先经过与聊天相同的外发政策检查，成功后以 `answered_locally` 审计标记完成，不伪造 `sent_at`，供应商调用数为 0。

迁移：SQLite 238 重建 `assistant_turns` 以放宽成功证据约束（普通回复仍必须有 `sent_at`，本地确定性回答必须 `answered_locally=1`），PG 331 增加同名列、替换约束并扩展 `assistant_finish`；两者均保留历史行可读与旧调用方式。迁移复核摘要更新为 555 个文件 `56de5c9f…`，状态保持 `pending_postgres_apply`。

## 红测与转绿

- 实现前：`test_p0_02b_invoice_tax.py` 5 failed + 7 errors（`InvoiceDocument` 无 `invoice_status`；税率链路不存在，chat 夹具缺依赖）。
- 首次实现后：10 failed + 2 passed。税率全部因 SQLite 成功约束拒绝“无 sent_at 的成功回复”而失败；票据三例因仍可生成建议而失败（阻断门缺失）。
- 修复过程中确认并修正两处测试自身问题：状态断言误用英文标签（改为断言 payload 的 `invoice_status`）；`handoff(verify_original=False)` 会额外留下 `original_unverified` blocking finding，场景改用已核验移交。
- 最终：`pytest nexus_backend/tests/test_p0_02b_invoice_tax.py -q` → **12 passed**。
- 相关回归：intelligence workflow/http、assistant meter、ak01 重试成本、tax policy items、P0-02A、b05 policy、迁移结构、pg_sql_hygiene → **108 passed**；assistant 上下文/事实/执行/事件/路由/任务/交付页与迁移兼容 → **96 passed**；批次1+2 核心（release gate、部署契约、Coolify、build identity、P0-02A、b05）→ **133 passed**。`ruff check` 全部改动文件通过。

## 已知限制与外部待验证

- PG16/17 上的 330（AI 端点租户 RLS）与 331（`assistant_finish` 七参函数）未在本机执行；需 `accounting.yml verify` 或 PG 门禁产生真实应用证据后，迁移复核才能回到 `verified`。在此之前发布门禁按设计阻断。
- 真实 OCR/视觉模型对红字、作废与 unknown 的识别准确率未测量；本轮固定的是“状态一旦给出或 XML 一旦声明，就不能静默入蓝票”。
- XML 夹具为合成 e-invoice；真实税局文件格式与多版本兼容仍需现场样本。
- 税率回答只覆盖已登记政策；真实政策文号与期间维护责任在事务所，需在试点资料清单中明确。
- 未推送、未触发远端 CI、未部署。
