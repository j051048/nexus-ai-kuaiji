<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# 共享财务中心第二阶段本地验收

2026-12-18，覆盖 P0-02、P0-03 和 FIX07 的岗位首页、单据直达、返回和界面密度。以同一位会计能从首页找到下一件要办的事为准。使用合成数据。基准 HEAD 为 `4c852abb035c17dddf7094a05e4f45d29947e7c9`，包含并行开发的本地工作树，未冻结发布候选。

## 业务变化

- 服务端从现有授权计算可用岗位。普通人员只看到有效授权的岗位，管理者可切换观察角度。岗位筛选先于队列计数和分页，切换视角不会授予权限。业务单据沿用已有的本人草稿、退回、独立复核和开放账期判定。
- 出纳进入付款台账，核算会计和复核主管进入单据链，税务进入税务工作台，档案岗可查账务权威与 T+ 导出依据，管理层进入对账与经营分析。电子凭证档案中心保留在更多业务入口。员工、部门审批和企业财务保留原业务授权入口。
- 从本人单据行一次点击进入对应账套和版本。搜索、页码、滚动和焦点在本次登录同一岗位范围内保留。办结后重新读取，原项移出时移焦到仍可处理的项。重新登录不继承上一会话的搜索词。刷新按链接对象与版本重新核对，旧版不能直接操作。网络失败给出重试，未知数不当零。
- 单据台账合并范围栏，收起审计说明、次要业务入口和未选择时的批量按钮。保留键盘进入、退出还焦、选中后批量申请和复核提示。锁期状态使用真实接口的 `runs` 字段。不存在指定期间账套时禁止误选其他期间办理。
- 未改 SQL、历史校验和、正式入账和导出授权。没有连接真实模型、外发通知、银行或税局，没有推送和部署。

## 失败复现与验证

证据在本地 `tmp_test/desk2/`。先出现的回归见 `red-svc.xml`、`docRed.xml`、`desk-red16.xml`、`role-red.log`、`red-ui.log`。后续补测见 `kpi-red.log`、`scope-red2.log`、`scope-nav-red.log`。覆盖高优先级异岗任务淹没本岗、出纳误认核算会计、有单据待办计数为零、手机企业选择器仅 18 px、锁期字段错读和侧栏丢失期间。负金额用例校验 -123 分显示为 -1.23。

| 验收范围 | 结果 | 本地证据 |
| --- | --- | --- |
| SQLite、岗位队列、单据、企业隔离、调查接手 | 49 通过，零跳过 | local-final.xml |
| PostgreSQL 16 与 17 全新隔离集群，非超级用户、无 BYPASSRLS 的应用账户 | 各 39 通过，零跳过，已停本轮实例 | full-16.xml、full-17.xml |
| 前端单元测试、类型和静态检查 | 206 文件共 1772 项通过，类型与本轮源码 ESLint 通过 | unitfinal.log、tsfinal.log、lintfinal.log |
| 生产构建及体积 | 首屏 JS gzip 172773 B，首页 192832 B，首页 CSS 140219 B，未调整预算。仍有大于 500 kB 的分块警告 | buildfinal.log、budgetfinal.log |
| 六个独立本地身份，四种视口和两条附加路径 | 26 通过，包括真实提交复核、旧链接拒绝、缺期间阻断、第二页办理后返回及 503 重试 | role7.log、role7/ |
| 12 条单据的布局与键盘操作 | 1 通过，含六种视口 | density7.log、density7/ |
| 既有壳层、岗位、未保存切换、异常重试、批量、复核和办结返回 | 初跑 40 项中 39 通过，1366 宽身份栏溢出 4 px。修复后重跑含失败项的 12 项均通过。去重覆盖 40 项，未把重跑当成新增用例 | reg3.log、reg4.log |
| 在途人工接手、刷新拒绝、目标切换及延迟回包 | 8 通过，桌面与手机分别覆盖调查、预览、刷新和人工确认 | scope-late.log |

浏览器用 Chromium 和合成身份，连接本地 API 与 SQLite。测试注入了读取失败、迟到响应和部分来源场景。PostgreSQL 由独立后端套件验证。原有浏览器脚本使用独立输出目录的副本，改写测试导入相对路径和截图目录，未改动测试标准。

## 首屏对比

同一生成方法创建 12 张授权单据，金额为 1,256,000.00 元。截图基线在 `red-ui/`，复验在 `density7/`，文件名为 `ledger-宽度.png`。

| 视口 | 首条单据顶部，改前 → 改后 | 改后首屏完整条数 |
| --- | --- | --- |
| 1366×768、1440×900 | 881.8 → 245.1 px | 12 |
| 390×844、360×800 | 1604.7 → 626.8 px | 1 |
| 683×768 窄宽模拟 | 1259.9 → 548.6 px | 1 |
| 768×1024 | 1272.0 → 470.9 px | 4 |

## 复跑范围与边界

- SQLite 使用 `python -m pytest`，文件为 `nexus_backend/tests/test_<name>.py`，名称依次为 `fsc_role_desk fsc_desk_document stage12_workspace opt07_writeoff_workspace b4_documents_workbench fsc_v2_entry_integrity fsc_v2_active_request v2_fix02_layer2_authorization v2_fix05_investigation_scope`。
- PG 两版使用 `-p scripts.qa_no_skip`，文件为 `nexus_backend/tests/test_<name>_postgres.py`，名称依次为 `fsc_role_desk stage12_workspace v2_fix02_layer2_authorization opt02_fix01 fsc_v2_entry_integrity v2_fix05_investigation fix03_tplus fix04_fund_direction opt02_ctrl01_writeoff v2_p0_01_caliber`。
- 浏览器分别运行 `playwright test --config=playwright.desk.config.ts` 和 `playwright test e2e/fsc-desk-density.spec.ts`。调查回归使用 `playwright test --config=playwright.investigation.config.ts`。原有脚本覆盖 b02、b06、b10、b4、b5、imp02、opt09、opt10-task-queue、p1-documents-workbench、v03。
- 本次 32 个源码及测试文件的本地摘要清单在 `role-desk-files.json`，只用于核对本轮文件。未执行 R5 后端全量、所有浏览器、恢复和容量联合门禁。未宣称银行、税务、电子档案等所有下游页面均已改版，也没有真人无培训试用、五人产能或生产发布结论。
