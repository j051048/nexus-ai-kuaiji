<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# P1-02B 最耗时操作：测量与最小改良（本地合成基线）

候选：HEAD `0d9eb59b` + 本批未提交改动。所有数字为 SQLite 本地合成基线，不是现场工时。

## 已测量并改良 1：组织页部门审批人
- 原实现：`src/BusinessOrganization.tsx` 先取 departments/members，再 `Promise.all` 逐部门取审批人 → 12 部门时 13 次请求。
- 新实现：`GET /api/companies/{id}/department-approvers` 一次返回部门与审批人（`app/business/service.py` + `api.py`），前端并行 2 次请求。
- 测量（12 部门、12 轮）：批量 1 请求 vs 逐部门 13 请求；p50 **57.8ms vs 698.9ms**；p95 **83.0ms vs 765.2ms**。`test_p1_02b_organization_measure.py` 2 passed；同时 `test_business_api.py` 6 passed、typecheck 通过、前端 1582 tests 通过。

## 已证明重复并实现 2：复核页逐张读版本
- 原实现：`src/ReviewPackageWorkbench.tsx` 对每张 draft 各发一次 `GET /books/{book}/drafts/{id}`（N 次）再 1 次 `POST /reviews/packages`。
- 新实现：`GET /api/books/{book}/draft-versions?ids=…`（一次最多 200 张，服务端一次查询、仍校验账套访问与 source_inactive），前端按账套合并为 1 次批量读取 + 1 次 POST。
- 正确性：`test_p0_03_taxi_dual_period.py` 内新增批量读取断言（一次返回所选凭证、状态/失效标记正确、无账套权限 403/404），该文件 3 passed（81.28s）。未做 p50/p95 计时，因此只声明“请求结构减少”，不声明耗时收益。

## 未测量，暂缓
- 大列表首屏、导出、锁等待等其余候选没有现场数据，未改代码。
- 真实人工分钟、返工与等待时间仍为空；不得据此发布节省人数或毛利结论。
