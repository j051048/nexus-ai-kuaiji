<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](../CURRENT_STATUS.md) · [术语与核心概念](../TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](../SHARED_CENTER_USER_MANUAL.md)。

# 三端首屏密度改造（第一轮）

范围：员工手机首页、企业财务核验队列、集团负责人驾驶舱，加公共页头与页面标题。
基线 `51416a9b`。本轮只动「上半屏的空间分配」，不改权限、金额、流程语义。

## 一、实施计划与落地对照

| 页面 | 计划（清单文档口径） | 落地 |
| --- | --- | --- |
| 员工手机首页 | 顶部保留「所属单位 · 岗位」；主操作第一眼可见；退回件优先读原因/待改项；采购与日常收支降为次入口；无待办只留一行 | 删除标题下重复的「今天要提交什么？」说明块；三种模板按钮在 1366 一行、375 两列（提交报销整行）；退回件改为琥珀条：单号 + 退回原因 + 下一步 + 「去补件」；空态只留一行「当前筛选下没有待处理事项」 |
| 企业财务核验 | 只留一个标题「待核验」；核验下一项进队列表头；筛选一行；单据直出；1366×768 首屏 ≥3 条 | 删除独立 hero「核验资料并移交会计」；三个入口（核验下一项 / 查看待核验事项 / 资料清单）进队列表头；队列表头行与筛选行各压到 4px 间距；行高 124→95，隐藏非首屏必需的「处理说明」折叠行；第三条底边 853→745 |
| 集团驾驶舱 | 第一行期间与覆盖家数；第二行需协调企业 + 原因 + 责任人 + 入口；趋势自然上移 | 「本月服务进度」由三张统计卡改为一行：服务客户/已开通账套/待完成月结/已完成月结 + 客户进度按钮；`需要你协调` 紧随其后，首屏可读到第一家的阶段、服务单、主办、期限与「需协调：…」 |
| 公共页头/标题 | 区分「我属于哪个单位」与「正在处理哪家公司」；财务标题只留一个词 | 财务 `h1` 改为「待核验」，完整岗位名保留在 sr-only；员工保留单位与岗位；顶栏与切换器未动 |

## 二、代码改动

- `src/WorkspaceHome.tsx`：`workspace-dense` 密度开关；财务标题与副标题策略；删除财务 hero 与员工重复说明块；队列表头三入口；退回件琥珀条（`returnedTasks` / `returnedLead` / `financeStatus` 派生）；队列 eyebrow 用 `financeStatus` 表达「下一项已就绪 / 权限已更新 / 正在读取」。
- `src/workspace.css`：新增 `.workspace-dense` 密度段、`.workspace-returned` 退回件样式、手机模板按钮两列与不折行；删除已无引用的 `.workspace-primary-finance*` 规则与两条命中新首个子元素的旧规则（后者曾把模板按钮压成窄列）。
- `src/FirmCockpit.tsx`：`.cockpit-summary-inline` 一行覆盖口径；`.cockpit-coverage` 用等宽数字；「客户进度」按钮仍按有无客户切主/次操作。
- `src/cockpit.css`：驾驶舱标题、一行汇总与客户卡密度。
- 测试：`src/workspace-home-focus-render.test.ts`、`src/role-workspaces-visual.test.ts`、`src/role-workspace.test.ts`、`src/firm-cockpit-focus.test.ts` 按新结构更新（断言强度不变）；`e2e/v02-role-workspaces.spec.ts` 财务用例与 `e2e/role2-workspaces.spec.ts` 财务主任务对齐新结构；新增 `e2e/v03-first-screen-density.spec.ts`（375×812 / 1366×768 三例）。

## 三、真实验收（本轮实测）

- 员工 375×812：`提交报销` 与 `去补件` 的底边均在 812 内，退回件标题与原因同屏可读，无横向溢出。
- 财务 1366×768：`h1=待核验`、`.workspace-primary-finance` 为 0 个、队列表头「核验下一项」可见、`.workspace-task` 4 条、前 3 条底边 ≤768（实测 745）。
- 集团 1366×768：`全所运营概览` 区域高度 ≤110、覆盖口径行可见、`需要你协调` 第一家含企业名 / 「需协调：」/「主办：」、其入口按钮在 768 内。
- 门禁：`tsc --noEmit` 0 错、`eslint` 0 告警、`vitest` 177 文件 / 1556 用例通过、`build` 通过、`test:frontend-budget` passed（initialGzip 169,825 / 176,000、homeCss 138,619 / 145,000，未改预算脚本）、`playwright e2e/v03 + e2e/v02` 10 passed。
- 截图：`tmp_test/v03/{employee-first-screen-375,finance-first-screen-1366,firm-first-screen-1366}.png`、`tmp_test/v02/current/*-home-{desktop,mobile}.png`。

## 四、边界与已知遗留

- 未提交、未推送；HEAD 仍为 `51416a9b`。
- `e2e/role2-workspaces.spec.ts:56`（`heading 事务所人员`）、`:107`/`:156`（`全所工作台由事务所负责人管理`）、`e2e/firm-operations.spec.ts:35`（`navigation 客户服务`）在 HEAD 已陈旧（`git grep` 在 HEAD 的 `src` 中无对应文案），不属本轮回归，本轮未改其断言。
- 36 个视图里本轮只动了三张首页；对账、月结、补件、批量与低频设置按同一套密度规则在后续轮次推广。

## 五、下一轮建议起点

1. 财务队列：手机端把「全部事项类型 / 全部授权企业」收进「更多筛选」，让首屏直接到第一条单据。
2. 集团驾驶舱：加一张「主趋势图」槽位并定义空态与读取失败态（当前只有汇总与需协调列表）。
3. 员工：把退回件的待改字段定位到具体输入框（当前跳转到单据详情）。
