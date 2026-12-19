<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# FSC V2 第一阶段 11 项入口缺口修复与本地验收

基于 4c852abb 与接手时已有的未提交工作树。范围为独立复审 V01–V11，使用本机隔离环境和虚构数据。未提交、未推送、未访问线上系统、未调用真实模型或银行。以下结果仅覆盖本轮定向验收，不构成 R5 冻结候选或发布授权。

## 逐项结论

| 项目 | 修复和复验要点 |
| --- | --- |
| V01 付款审批 | 通用外部状态推进拒绝批准。专用审批入口保留职责分离。PG 371 前向迁移限制初始状态、制单身份、合法迁移及两种资金政策下的当前审批人。以受限登录角色验证越权拒绝和独立审批正例。 |
| V02 回执防重 | 手工结算必须传 request_key、receipt_key。相同业务回单换请求键重投也不重复累计。不同回单可同额付款，退款单独核算。在途、未知和手工与自动回写冲突时阻断。绑定来源的银行成功回写 HTTP 请求必须传真实回单号。调用方需统一同一回单的编号，不能用不同编号替代同一张回单。 |
| V03 来源期间 | 台账、业务连接器写入核准期间，付款时复核。错期、历史无可靠期间均转人工，保留 OA 已付拦截。 |
| V04 外部主账 | 余额表回执不替代凭证回执。校验最新凭证批次的当前版本、逐项匹配、导出文件和当前应交付集合。已匹配后再增凭证必须重新核对。 |
| V05 口径期间 | 禁止部分覆盖后整条旧规则失效，禁止传入与单据不一致的期间。没有改写旧绑定。 |
| V06 合并调整 | 列表、详情、制单及幂等重放均检查调整涉及的来源账套。只有汇总权或缺少任一明细授权时不泄露分录和金额。 |
| V07 记忆 | 未选账套或目标不可读时返回空案例和零计数。明确选择有权账套后只取该账套。 |
| V08 T+ | 独立回执列表复用导出正文授权。下载前按版本再取数据，核对企业、账套、批次、版本及冻结字节摘要。403 清除旧正文和下载入口。桌面手机实际下载并逐字节核对。 |
| V09 缴款撤销 | 请求流水必须等于原核验流水，错传同额另一流水返回 409，原核验仍可按原流水撤销，审计与记录使用相同流水。保留支出方向和未支持税种的保守边界。 |
| V10 人工接手 | 调查尚未返回时，按当前用户、账套和请求键查找真实在途任务，以详情权限决定是否显示接手。双会话争抢只成功一次，旧执行结果丢弃。 |
| V11 切换与迟到响应 | 变更手工目标、期间、版本时失效旧请求和确认。刷新或接手失败清空旧状态。分别延迟运行、预览、刷新和确认响应后切换目标。服务端已确认的操作只保留一张待处理草稿，界面切换不会撤销已落库操作。 |

## 回归证据

复现先于修复。机器本地证据目录为 `tmp_test/ind11a/`，包括 `red.xml`、`red09.xml`、`red-auto.xml`、`red-replay2.xml`、`key-red.xml`、`pgRed16.xml`、`ui-red2.log`、`red-refresh.log`、`red-tplus.log`。早期批次的结果不与本次复验相加。

| 最后复验 | 结果 | 本地记录 |
| --- | --- | --- |
| SQLite 新库，入口、来源、台账、连接器及迁移结构 | 23 通过 | fresh275.xml |
| PostgreSQL 16.15 独立新集群 | 26 通过，0 跳过 | post27516.xml |
| PostgreSQL 17.11 独立新集群 | 26 通过，0 跳过 | post27517.xml |
| 前端全量单测 | 206 文件，1772 通过 | unit3.log |
| 受控延迟的在途调查和切换 | 8 通过 | ui275.log |
| T+ 下载与拒绝 | 2 通过 | tplus-green.log |
| 原有出纳、缴款、调查、切换、记忆回归 | 10 通过 | reg275.log |
| TypeScript、改动范围 ESLint 与 Ruff、git diff --check | 通过 | ts3.log、eslint3.log 及本地命令输出 |
| 前端正式构建与体积预算 | 首屏 JS gzip 172342 B，首页 192405 B，预算违规 0 | build2.log、budget.log |

Windows 默认临时目录第一次构建遇到 esbuild 文件访问拒绝。本轮将 TEMP、TMP 和输出目录改到本轮专用位置后通过，未修改全局环境或放宽预算。Vite 仍有大于 500 kB 的分块提示。

## 复跑说明

- SQLite 运行 `python scripts/test_accounting_offline.py`，指定 `nexus_backend/tests/test_fsc_v2_entry_integrity.py`、`test_fsc_v2_active_request.py`、`test_migration_structure.py` 和资金来源、台账、连接器对应的定向节点。精确节点见 fresh275.xml。
- PG 使用各自独立空集群、迁移账户和非超级用户且无 BYPASSRLS 的应用角色。分别运行 `python -m pytest -p scripts.qa_no_skip`，文件均位于 `nexus_backend/tests/test_<name>_postgres.py`。名称为 `fsc_v2_entry_integrity`、`opt02_fix01`、`opt02_ctrl01_writeoff`、`v2_p0_01_caliber`、`v2_fix02_layer2_authorization`、`fix03_tplus`、`fix04_fund_direction`、`v2_fix05_investigation`。本轮两个 PG 集群均已停止。
- 浏览器运行 `npx playwright test --config=playwright.investigation.config.ts`，另在默认配置运行 `e2e/fsc-receipt-download.spec.ts`、`opt02-fix01-cashier-desk`、`fix04-fund-source`、`opt11-investigation`、`fix05-investigation-scope`、`opt12-memory-governance` 各 spec。后五组本轮使用临时副本隔离截图路径。使用本机浏览器桌面和手机视口、本地 SQLite API，部分拒绝与竞态使用网络拦截。真实在途接手仅延迟本地执行，不伪造状态或审批权。PG 并发验证另行执行，未声称实机或浏览器直连 PG 全流程验收。
- 经授权只给未提交 SQLite 275 增加 `-- compatibility: incremental` 一行。删除这行后复算原 SHA-256 为 `6427b912f149c201802c0a0205cc1a91faf9c642795dad70de8ec1f011b076ff`，当前为 `6c1388c45b86a916b3eec23bfc0c2f6a09ea231263aa992abc1e4c910b3b9585`。使用新库复验，未修改旧库、校验台账或历史 SQL。已应用旧字节的临时库需要另建，禁止回写摘要绕过检查。

本次未重启已停止的全量后端长跑，未执行全量浏览器、联合恢复、容量和远端 CI。尚需在正式冻结候选后独立进行，发布评审状态不变。
