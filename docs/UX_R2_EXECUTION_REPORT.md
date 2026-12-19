<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# UX-R2 执行报告

## 状态

- UX-R2A 角色入口/上下文：核心契约通过。
- UX-R2B 批量、开户、助手、错误矩阵：未完成。

## 修复

1. 默认落地只在裸根 `/` 生效；显式 `/workspace/home` 刷新保留。
2. `selectBriefing` 按当前企业/账套/期间选择，不再 `briefings[0]`。
3. 报告多匹配/无匹配不猜测，提示先明确范围。

## 证据

```text
ux-r1a.spec.ts: 3 passed
workspace-presentation: 10 passed
frontend: 44 files / 355 passed
tsc/lint/build: pass
```

U01/U02：根入口、显式 home、cases 深链接。
U05–U07：报告按范围匹配、无匹配/多匹配不选第一份。
U03/U04/U08–U12：未新增专项浏览器证据。

## 未完成

- 批量部分成功逐项结果；
- 指定企业开户/A-B 隔离；
- 助手实际 mock 对话与 A→B 切范围；
- 401/403/MFA/撤权完整矩阵；
- 手机键盘焦点、错误关联；
- 请求数量对比。

未提交、未推送、未部署。
