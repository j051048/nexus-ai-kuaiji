<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# 批次 G 检查点

- 候选：2143/`882bd4...`；migration 375/`882f13...`；HEAD `781fd934...`。
- G1：外部证据 152/235、API/UI/门禁；SQLite 23/74.41s、PG16/17 各 5、浏览器 2/25.5s。
- G2：六阶段投影；单测 3、stage17 1/6.8s、workbench 5/22.1s；截图 artifacts/stage17-monthly-six-stages-*。
- G3：仅两期账簿 2/19.5s；完整联合链未做。
- P01：`tmp_test/tax-g/p01-g` passed；188/165.914s、2/94.524s、4/59.519s；migrations 223、max 235、九项 true。
- 环境：PG 25496–25499、bridge 25510 仍在运行；下一步收尾并进入 H。
- 未提交/推送/部署。
