<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# Vercel / Zeabur / Supabase Demo 接入验证

本轮提供云端部署底座，没有创建云资源、填写真实密钥、推送代码或调用真实模型。所有业务资料为合成测试资料；模型与 Storage HTTP 响应由明确的测试服务提供。数据库权限测试使用专用 PostgreSQL 14，API 和 worker 使用不同受限登录。

## 已验证

| 检查 | 结果 |
| --- | --- |
| 全量后端回归（不提供 PG DSN） | 1,482 通过，480 可选 PostgreSQL 等用例跳过，575.31 秒 |
| 前端 Vitest | 30 文件、261 项通过 |
| 前端生产构建 | TypeScript 与 Vite 构建通过 |
| 专用 PostgreSQL 队列 / OCR 复用 / 自动建议 / 员工预填 / 助手费用 | 第一组 37 项通过 |
| 远端原件 + 实际 API 生命周期 / worker / 审核导出 / 调度 RLS | 最终 8 项通过（含 1 项生产配置构造） |
| 原生助手对话 / 费用 + 调度表 FORCE RLS 后复测 | 19 项通过，包含当时 7 项云端测试；与其他组有重复 |
| 混合 OCR / 分录 / 助手的数据库并发互斥 | 12 项通过，覆盖两个全局槽与企业互斥 |
| 上传、补件、旧账、中文导入 HTTP 与缓存设置收尾 | 28 项通过 |
| Vercel 网关 + 两家合成供应商真实 localhost HTTP | 85 项通过，其中网关 82、实际网络场景 3 |
| 远端原件离线备份、SHA 和恢复到新目录 | 备份恢复组 8 项通过 |
| 部署入口 / 私有存储 adapter | 72 项通过，其中部署 34、存储 38 |
| 四份服务环境范本 | 静态自检通过，API/worker DSN 分离；占位符不代表真实连接可用 |

全量回归运行过程中追加了调度表与 API 生命周期检查，随后单独执行上述最终 8 项；私有缓存设置修正后另跑 28 项 HTTP 收尾。各组计数不可直接相加。

## 验证的关键边界

- API、OCR/分录、助手和迁移进程均通过同一 storage factory；remote `root=None`，导入及旧账 store 通过 clone 复用 backend。两个独立客户端只共享合成远端对象，不共享本地目录。
- 私有 bucket metadata 检查、无覆盖上传、长度 / SHA 校验、公开 bucket / 重定向拒绝、原始供应商错误隐藏。新 secret key 使用 apikey；旧 service_role JWT 使用 apikey + Bearer。
- 员工本人、部门及企业授权仍先于原件下载；跨企业、非本人及撤权被拒绝。已发出但结果未知的模型任务不自动重发，费用保持待核验。
- 真实 PostgreSQL 上传元数据，独立 worker 领取和读取远端原件，OCR / 自动建议生成草稿；未审导出被拒绝，独立会计审核后才导出。
- 上传在真实 SQLite COMMIT 后丢失确认时，清理能力已关闭，不删除可能已被引用的原件；包括事项、员工预填、补件和流水文件。
- 新 PostgreSQL 072 只为内部助手公平调度表启用并强制 RLS、撤销直接 runtime / PUBLIC ACL，未修改已应用迁移。带 BYPASSRLS 的固定 SECURITY DEFINER 所有者仍能领取任务。四个角色的只读目录 / 迁移摘要 / FORCE RLS 自检均实际通过。
- Zeabur 入口按角色拒绝管理员 DSN 与另一服务 DSN；API 监听注入 PORT，后台初始化完成后才开放内部 `/healthz`，退出关闭探针。内部探针表示进程就绪，任务及企业状态仍由工作台监控。
- 备份从数据库快照读取引用元数据，再通过私有存储获取原件；清单不含密钥或连接。恢复仍落到新本地目录，不自动上传或切换云端 bucket。

## 尚未验证

当前主机和 WSL 均没有 Docker CLI，未构建 Docker 镜像。Compose 已解析且检查 DSN 隔离，实际镜像构建须在 Zeabur 或有 Docker 的机器执行。

尚未连接真实 Supabase 项目、Zeabur 或 Vercel 生产项目；须实际确认托管数据库的角色创建权限、完整迁移、Auth 用户与私有存储策略、网络和模型输出 / 真实报价。此前 Vercel 多服务本地联调记录见 [Vercel 验证](VALIDATION_VERCEL_20261013.md)，本轮未宣称完成真实云部署。

从零部署及首次业务验收见 [部署步骤](DEMO_VERCEL_ZEABUR_SUPABASE.md)。先用 2–3 家企业验证真实流程与会计处理时间；本轮不代表 200–500 家生产负载已验收。
