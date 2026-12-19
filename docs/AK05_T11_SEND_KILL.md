<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# AK05 T11：发送后强杀与恢复

## 实现

- `nexus_backend/tests/ak05_child.py`：真实子进程 runner；
- 子进程使用真实 SQLite 队列 + 本地 `AttachmentStore` + 合成 provider；
- provider `extract_invoice` 写入 marker 后阻塞；
- 父进程检测 marker 后 `kill()`；
- 再启动恢复子进程；
- 恢复进程不得再次调用 provider。

## 结果

```text
test_ak05_send_kill_v4.py
1 passed
```

断言：

- 发送前 provider marker 已出现；
- 子进程被强杀；
- 恢复进程 returncode 0；
- counter 文件不存在，即恢复未重复发送；
- `ocr_attempts.phase='sending'`、`status='running'` 保留。

## 限制

- 只覆盖 OCR；
- 未做费用/供应商 HTTP 日志双边核对；
- 未覆盖 PG；
- 使用本地 SQLite 和合成 provider，不代表生产模型/线上。
