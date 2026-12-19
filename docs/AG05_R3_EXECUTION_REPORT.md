<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# AG05-R3 执行报告

## 状态：R4-3 身份/分母/检索指定部分通过。

## 新增

- manifest 类型校验：
  - dataset/policy/prompt/context/split/sample_ids 必须是正确类型；
  - split 只允许 train/dev/test/holdout；
  - sample_ids 非空、唯一。
- `validate_manifest` 拒绝 bool 冒充字段、未知 split、重复样本。
- `evaluate_samples` 支持 `expected_scope`：
  - 候选企业/账套等身份与冻结范围不一致即拒绝。
- 保留：冻结分母、missing/unknown、绝对安全门槛、风险 FN/FP 拆分、
  H01 manifest/result 薄适配、逐样本报告。

## 测试

```text
test_ag05_examples.py: 23 passed
```

## 未完成

- 金标驱动的 self-reported 字段消除；
- H01 结果级正向完整夹具；
- test/holdout 来源 hash 泄漏全矩阵；
- ContextPack 正式组合（当前有 AG03 负向对照）；
- 完整逐样本 JSON/Markdown 字段。

