<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# R5-0 基线与归属

## 实际基线

- HEAD：`baf3f414`
- 工作区：17 个已跟踪文件修改，另有 R4/PG 报告和 `138_projection_identity.sql` 未跟踪。
- 本轮不重置、不清理。

## AG01

- 生产 provider/service/meter/worker 相关修改仍冻结；
- 负责人接收状态：**pending**；
- 不以 Git author 推断归属；
- 不宣布 AG01 或联合生产接入通过。

## 本轮允许范围

- AG04：`tools/ai_inference_lab/investigation.py` 及其测试；
- AG05：`tools/ai_inference_lab/examples.py` 及其测试；
- UX：仅报告入口文件及测试；
- 不修改 C01、迁移、PG 投影及其测试。

## 已有未提交改动

PG/投影、AG04、AG05、UX 报告等属于前序轮次，保持原样，不回退。
