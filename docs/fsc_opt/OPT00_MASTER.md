<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](../CURRENT_STATUS.md) · [术语与核心概念](../TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](../SHARED_CENTER_USER_MANUAL.md)。

# OPT 总令：审计整改与工程底座（DeepSeek 分模块执行）

日期：2026-11-16。性质：代码实施工作令，不是上线许可或完成证明。完成后由独立验收方逐模块复查，复查以代码、测试和命令输出为准，不以你的报告为准。

依据：`docs/FSC_OPTIMIZATION_PLAN_20261116.md`。本目录是对 `docs/FSC_EXECUTION_MASTER_20261116.md` 的补充，不替代 FSC01–FSC12。两者冲突时以更严格的一方为准。

## 1. 怎么干

每个 OPT 文件由若干模块组成（如 OPT01-A、OPT01-B）。**一次只做一个模块**，做完写状态再做下一个。模块之间除非写明前置，否则互不依赖。

每个模块固定五步：

1. **核实现状。** 文件里给的路径和行号是 2026-11-16 的线索，代码在变。先搜索确认问题仍存在。已被别人修好就记录证据并跳过，不重做。
2. **先写失败测试。** 测试必须在修改前真的失败，保存失败输出。
3. **最小修改。** 只改本模块列出的范围。发现范围外的问题记入状态文件"顺带发现"，不动手。
4. **跑验收命令。** 把命令和实际输出尾部贴进状态文件。
5. **更新 `docs/fsc_opt/OPT_STATUS.md`。** 格式见第 4 节。

## 2. 不可突破的边界

沿用 FSC 总令第 3 节全部条款。特别强调：

1. **不修改任何已存在的迁移文件**，包括未提交的。一律新增前向迁移。编号临用前执行 `ls nexus_backend/migrations/postgres | tail -3` 和 `ls nexus_backend/migrations/sqlite | tail -3` 核对，取下一个。Postgres 和 SQLite 两边都要有对应迁移。
2. **不提交、不推送、不部署**，不执行 `git reset`、`git clean`、`git stash`、`git checkout -- <文件>`，不做全仓格式化。
3. **不让测试靠作弊变绿**：不删断言、不加 `skip`/`xfail`、不放宽超时、不用管理员直写代替服务流程。
4. **金额只用整数分**。后端不出现 `float` 参与金额；前端不出现 `parseFloat`、`Number(x) * 100` 参与金额。
5. **权限从服务端和数据库重新验证**。前端隐藏按钮不算权限控制。
6. **不访问真实模型、OA、HIS、T+、生产库**。只用本地隔离库和合成数据。
7. 其他智能体正在并行修改。每次编辑前重读文件；不覆盖别人的改动。

## 3. 执行顺序

| 顺序 | 文件 | 内容 | 前置 |
|---|---|---|---|
| 1 | OPT01_MONEY_MIGRATIONS.md | 金额列 64 位、迁移完整性、税额取整统一 | 无 |
| 2 | OPT02_CI_GATES.md | 本地可复现的门禁修绿、静态检查 | 无 |
| 3 | OPT03_AUDIT_TRAIL.md | 审计日志防改删、哈希链、读取下载留痕 | 无 |
| 4 | OPT04_ISOLATION_POSTING.md | RLS 补强、显式租户条件、企业级锁、重复过账约束 | OPT01 |
| 5 | OPT05_WORKERS_SCHEDULING.md | 批量 worker 部署、续租、队列化开账、定时触发、关账恢复 | 无 |
| 6 | OPT06_SEGREGATION.md | 禁用单人模式策略、管理与复核分离、断号巡检 | OPT03 |
| 7 | OPT07_STANDARDS_TAX.md | 报表模板数据化、企业会计准则模板、税费政策模型、通用别名 | OPT01 |
| 8 | OPT08_FRONTEND_MONEY_ENTRY.md | 前端统一金额模块、凭证录入效率 | 无 |
| 9 | OPT09_FRONTEND_WORKBENCH.md | 风险信号、高密度列表、常驻切换条、不可逆确认 | OPT08 |
| 10 | OPT10_SECURITY_ADMISSION.md | 备份加密、敏感字段脱敏、接口限流 | OPT03 |

OPT01、02、03、05、08 互不依赖，可任选先后；同一时间只改一个文件集合。

## 4. 状态文件格式

`docs/fsc_opt/OPT_STATUS.md`，每个模块一节，追加不覆盖：

```
## OPT01-A  <状态：完成 / 部分完成 / 阻塞 / 已被修复无需改动>

- 现状核实：<命令> → <关键输出一两行>
- 失败测试：<测试文件::用例名>，修改前输出：<失败摘要>
- 修改文件：<逐个列出，含新增迁移编号>
- 验收命令与输出：
  <命令>
  <输出最后几行，原样粘贴>
- 未做或未验证：<如实写，没有就写"无">
- 顺带发现：<范围外问题，没有就写"无">
```

规则：

- "完成"只在验收命令全部真实通过时使用。有任何一条没跑或没过，写"部分完成"并说明。
- PostgreSQL 用例因本机无库而跳过的，写明"PG 未验证"，不能算通过。
- 不写估计值、不写"应该可以"。只写实际执行过的命令和看到的输出。

## 5. 常用命令

```
python -m pytest nexus_backend/tests/<文件> -q
ruff check nexus_backend/app
ruff format --check <具体文件>
npm run typecheck
npm test
npm run lint
npm run format:check
```

PostgreSQL 用例按仓库现有 PG16/17 门禁方式运行（见 `.github/workflows/accounting.yml` 与现有 `*_postgres.py` 的环境变量约定）。
