<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# P1-01 交付件与通知证据：本地验收记录（2026-12-03）

## 结论

当前工作区候选（HEAD `0d9eb59b` + 未提交改动）上，本地完成了以下范围内的验收：

- 已发布报表可由会计导出一致的 **XLSX**，内容来自客户同一下载的冻结包（`published_report.json`），逐科目、逐金额与合计核对一致；未发布、已失效（输入变化）与跨企业版本不能导出。
- 通知与回执要求由**既有能力复验**覆盖，没有新增发送通道与数据库结构：签收回调 append-only、重复事件幂等、乱序按时间排序、同一事件号不同内容拒绝、回执永不改变通知状态或代替签收、超时/崩溃进入 unknown 且不自动重试、收件人/联系人/授权变化后再校验、同一包同收件人发送中去重、客户签收后停止提醒。
- **外部待验证**：真实 SMTP/IM 通道的四段证据（接受/送达/查看/签收），以及一名未参与开发的人按客户门户正常入口完成指定月份/版本的签收。PDF 版式未实现，客户确认的格式以 Excel 为准。

## 候选与证据

| 文件 | SHA-256（前 16 位） |
|---|---|
| `nexus_backend/app/reports/xlsx.py` | `4ba832ccb27ee475` |
| `nexus_backend/app/reports/service.py` | `8911239a42bed6ba` |
| `nexus_backend/app/reports/router.py` | `0eeb5b49b4a6c5c5` |
| `nexus_backend/tests/test_p0_03_report_export.py` | `6732e0a3a1dea249` |

HEAD 为 `0d9eb59b`；上述文件与批次 1–4 改动均未提交，因此本记录只绑定当前工作区指纹，不等于发布许可。

## 红测与绿测

- 先写验收用例（`nexus_backend/tests/test_p0_03_report_export.py`），首轮暴露两个真实缺陷并修正后才通过：
  1. 小节存在“未知”（未取得）金额时，最初把未知当 0 参与小计公式，使合计与权益归零；修正为“有未知则不生成 SUM，显示未取得”，合计/平衡校验/利润校验同步显示未取得。
  2. 关账流程会重生成报表（实际版本 v2），初始用例按 v1 断言失败；改为按实际 `report_version` 断言，未放宽业务语义。
- `pytest nexus_backend/tests/test_p0_03_report_export.py -q`：**3 passed**（50.13s）。
  - 纯渲染：负金额、真实零、未知、长企业名、5 个小计 SUM、打印标题第 1–4 行、负数为红色数字格式。
  - 集成：本地出租车演练（`test_p0_03_taxi_dual_period.drill`）走完 `seed_nonzero_flow` + `complete_close_delivery` 后导出 200；同一 URL 两次字节完全一致；解包客户下载的月包 zip，`published_report.json` 每个科目金额与 Excel 单元格逐分一致，差额为 0；未发布时 409；外人 403/404；第二家企业无法导出。
- 通知与回执既有套件：`nexus_backend/tests/test_next06_provider_receipts.py`、`test_n03_notifications.py`、`test_dcp_notification_investigation.py` 合计 **69 passed**（386.97s）。覆盖：签名/时间窗/事件头校验、重复事件幂等、乱序保留、同事件不同内容 409、回调不改变通知状态/不产生签收、错误账套与未知通知不可探测、claim 互斥与 fence、传输前重新鉴权、崩溃后 unknown 不重发、显式 not_sent 才可退避重试、收件人变化后旧回执失效、重复人工调查不重发。
- 冻结包与签收既有套件（本记录另行执行，见下方“运行记录”）：tampered manifest/file hash、旧版本下载不随新内容变化、跨企业/撤权、客户按精确 hash 幂等签收、非签收导入、复核人兼联系人不得自签、客户签收后不能更换联系人代签。

## 场景覆盖表

| 要求 | 本地证据 | 结论 |
|---|---|---|
| 未复核/已失效/跨企业版本不能导出 | 导出集成用例 409 + 外人 403/404；月度包既有 `test_generation_requires_current_review_and_exact_report`、`test_stale_report_blocks_new_package_but_frozen_download_unchanged` | 本地通过 |
| 收件人更换/撤权后旧回执/旧链接 | 既有 `test_changed_contact_cannot_sign_another_recipients_frozen_version`、`test_revoked_customer_membership_prevents_acknowledgement`、N03 收件人边界用例 | 本地通过（复验） |
| 重复回执、乱序回执、退信不造成重复外发或虚假签收 | 既有 `test_signed_event_is_stored_once_and_duplicate_is_idempotent`、`test_out_of_order_events_are_kept_in_time_order`、`test_receipts_never_change_notification_state_or_create_signature`、`bounced` 处理 | 本地通过（复验） |
| 发送后超时/结果未知 | 既有 `test_timeout_after_transport_entry_stays_unknown_and_never_retries`、`test_crash_after_send_marker_recovers_unknown_without_resend`、人工调查幂等用例 | 本地通过（复验） |
| 客户 PDF/Excel 与已发布报表逐行逐分一致 | 导出集成用例：Excel ↔ 冻结包 `published_report.json` 逐科目与合计 | 本地通过（Excel） |
| Excel 明细可重核合计 | 渲染用例的 SUM 公式与缓存值；未知时不公式化 | 本地通过 |
| 一名未参与开发的人按门户签收 | 需要真实参与者；当前仅有开发侧 API 用例 | 外部待验证 |
| 真实邮件/IM 四段送达证据 | 需要通道凭据与收件人授权；当前只有签名回调与本地渠道替身 | 外部待验证 |

## 运行记录

```text
.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_p0_03_report_export.py -q -p no:cacheprovider
3 passed, 1 warning in 50.13s

.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_monthly_delivery_package.py \
  nexus_backend/tests/test_delivery_followups.py -q -p no:cacheprovider
33 passed in 184.28s

.venv/Scripts/python.exe -m pytest nexus_backend/tests/test_next06_provider_receipts.py \
  nexus_backend/tests/test_n03_notifications.py nexus_backend/tests/test_dcp_notification_investigation.py \
  -q -p no:cacheprovider
69 passed, 1 warning in 386.97s
```

## 还缺什么、谁负责

| 缺口 | 需要谁提供 |
|---|---|
| 客户确认交付格式（Excel 已实现；若坚持 PDF，需表样与版式要求） | 出租车公司财务负责人 |
| 真实邮件/IM 通道与实名收件人（四段证据、退信演练） | 客户 IT/行政 + 事务所管理员 |
| 未参与开发的人按门户找到指定月份/版本并签收 | 客户签收人 |
| 真实两期资料、原系统报表与签收 | 客户财务（见 `pilot/CUSTOMER_INPUTS.md`） |
| 真实后台的 PDF 渲染与版式测试（本机无 Chromium） | 有浏览器/宿主授权的环境 |

## 已知限制

- 本验收为 API 级本地合成数据，不证明真实 SMTP/IM 送达，也不证明客户签收。
- XLSX 只覆盖资产负债表与利润表科目及合计；税表、附注与现金流量表仍是交付包内 JSON/CSV，未做 Excel 版式。
- 通知“送达/查看”完全依赖 provider 回执；没有回执时状态保持 accepted/unknown，不会推断为已送达或已查看。
