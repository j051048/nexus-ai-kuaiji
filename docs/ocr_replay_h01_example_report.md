<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# H01 票据字段离线回放报告

- 数据集：h01-synthetic-invoices / 2026-10-19.1
- 运行模式：mock；模型：none（未验证）
- 固定样本：4；范围外：1
- 状态：**regression**
- 基线全字段一致：1
- 候选全字段一致：1
- 候选修复样本：无
- 候选退步样本：无
- 字段修复：A1/gross_amount, A2/gross_amount
- 字段退步：A1/invoice_number, A2/invoice_number
- 关键退步：A1, A2
- 基线与候选证据合法数：4 / 4

## 字段准确率

| 字段 | 基线 | 候选 | 标注数 |
|---|---|---|---|
| invoice_number | 100.0% | 33.3% | 3 |
| issued_on | 100.0% | 100.0% | 3 |
| seller_tax_id | 100.0% | 100.0% | 3 |
| buyer_tax_id | 100.0% | 100.0% | 3 |
| gross_amount | 33.3% | 100.0% | 3 |
| net_amount | 100.0% | 100.0% | 3 |
| tax_amount | 100.0% | 100.0% | 3 |
| seller_name | 100.0% | 100.0% | 3 |
| buyer_name | 100.0% | 100.0% | 3 |
| currency | 100.0% | 100.0% | 3 |

## 限制与声明

仅比较冻结 OCR 文本到结构化字段；不验证图片识别、真实模型效果、会计复核或生产接入。

本报告仅用于离线比较，不授权规则发布、自动审核、记账或导出。
