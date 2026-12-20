<!-- doc-status: current -->
# 衡账 · Nexus AI 会计工作台

> 文档状态：现行 · 2026-12-20 更新 · T72 候选 D：基线 `7a5b25a8` 加工作区改动，源码指纹 `578ed036`
> 当前结论：本地工程测试通过；**发布门禁仍为 `pending_postgres_apply`，未完成同候选生产验证，不得当作已上线系统**。先读 [当前状态索引](docs/CURRENT_STATUS.md)。

面向会计师事务所共享财务中心的多客户会计工作台。它把“共享中心管理后台”和“五岗财务工作空间”放在同一个产品里：前者管理事务所、企业档案、成员/账套授权、开通进度与审计；后者让出纳、核算会计、税务会计、财务主管/复核、档案员在同一套账簿、证据、复核和交付链路上办理客户业务。

当前仓库是本地可运行的完整工程与持续验收载体：`0.19.0` 的管理后台已经完成 P0–P2 改版（左侧导航、顶部上下文栏、总览工作台、企业档案表格化、企业详情页签化、角色与权限独立页、账套/账期术语统一）；工作空间具备账套与长期账套、单户/批次月度开期、业务单据、票据证据、复核、账簿报表、银行核销、月结交付归档和 T+ 文件交接等能力，并包含 T58–T64、T66–T71 的工时估算、自动核对与草稿控制、主动巡检、模板复用和五岗待办/权限/税务收尾能力（均为本地合成范围）。能力边界见 [FSC 能力地图](docs/FSC_CAPABILITY_MAP.md)。

## 文档导航（从这里开始）

| 想了解 | 先读 |
| --- | --- |
| 产品、系统当前究竟做到哪一步 | [当前状态索引](docs/CURRENT_STATUS.md) |
| 最新的本地验证证据与未通过项 | [当前验收索引](docs/CURRENT_ACCEPTANCE.md) |
| **给共享中心实际人员的使用说明书** | [共享中心使用说明书](docs/SHARED_CENTER_USER_MANUAL.md) |
| 账套、账期、月度开期、三层授权 | [术语与核心概念口径](docs/TERMINOLOGY_AND_CONCEPTS.md) |
| 有哪些能力、入口和不能做什么 | [FSC 能力地图](docs/FSC_CAPABILITY_MAP.md) |
| 全部文档的状态与索引 | [文档总索引](docs/DOCUMENTATION_INDEX.md) · [文档维护规则](docs/DOCUMENTATION_STANDARDS.md) |
| 2026-12-19 管理后台 P0–P2 已落地能力与操作 | [共享中心使用说明书](docs/SHARED_CENTER_USER_MANUAL.md)第 2 章 · [当前验收索引](docs/CURRENT_ACCEPTANCE.md)第 3 节 |
| 近期与当前专项证据（仅对应各自范围） | [T72 综合验收（当前候选 D）](docs/T72_ACCEPTANCE_20261220.md) · [T66–T71 五岗日常办理](docs/T66_T71_ACCEPTANCE_20261220.md) · [T19–T23 跟进](docs/T19_T23_FOLLOWUP_20261219.md) · [T24 前端跟进](docs/T24_FRONTEND_FOLLOWUP_20261219.md) · [T24 复验 F](docs/T24_RECHECK_F_20261219.md) |

> 说明：`docs/` 下除上述现行文档与明确列出的“现行专项材料”外，其余 2026-10 至 2026-12 的阶段报告、计划、返工记录、验收快照均已加“**历史快照（非现行口径）**”顶部提示。它们只保留沿革与原始证据，不能据其旧数字、旧角色名、旧账期文案或“可发布”字样判断当前状态。`docs/DOCUMENTATION_INDEX.md` 列出每篇状态。仓库中的 `AGENTS.md`、`.agents/`、`.codex/`、历史快照和第三方许可证不属于产品文档范围。

## 快速开始（本地合成环境）

前置：Node.js `^20.19.0 || ^22.13.0 || >=24`，Python 3.11+（后端测试按锁文件建独立虚拟环境，不混用系统 Python）。PowerShell / 仓库根目录：

```powershell
# 1) 后端：创建独立虚拟环境并按锁文件安装
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r nexus_backend\requirements.lock -r nexus_backend\requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir nexus_backend --host 127.0.0.1 --port 8000

# 2) 新终端：前端
npm ci
npm run dev
```

打开 <http://127.0.0.1:8080>。本地开发模式使用合成身份和虚构数据，前端通过 `/api` 代理访问 `127.0.0.1:8000`；`/admin` 是共享中心管理后台，普通工作空间在登录后进入。SQLite 数据默认位于 `nexus_backend/data/accounting.db`（不纳入 Git）；备份与恢复边界见 [BACKUP_RECOVERY.md](docs/BACKUP_RECOVERY.md)。

真实试点配置与生产部署不在本 README 展开：相关环境、认证、部署文档已统一标注为“**技术/运维参考（非发布结论）**”，须连同当前门禁、实际环境和对应版本的文档一起核对，不能依据旧文档直接发布。入口在 [文档总索引](docs/DOCUMENTATION_INDEX.md)。当前发布门禁与阻断项见 [当前验收索引](docs/CURRENT_ACCEPTANCE.md)。

## 常用验证

```powershell
npm run typecheck              # tsc 前端类型检查
npm run lint                   # eslint src
npm test                       # Vitest 全量；T72 候选 D 本地 230 文件 / 1,876 项通过
npm run docs:check             # 文档状态、索引、现行文档链接与术语检查
npm run build                  # 前端生产构建（发布还需独立门禁）

# 管理后台专项浏览器回归（本地合成环境，项目自带测试服务）
npx playwright test e2e/admin-shell-p0.spec.ts e2e/admin-detail-p1.spec.ts e2e/opt10-admin-sensitive.spec.ts e2e/admin-roles-p2.spec.ts

# 后端测试：先核对独立虚拟环境，再运行 SQLite/非 PG 用例
.\.venv\Scripts\python.exe scripts\check_test_env.py
.\.venv\Scripts\python.exe -m pytest nexus_backend\tests -q -p no:cacheprovider --ignore-glob="*_postgres.py"
```

- 后端锁环境说明见 [LOCAL_TEST_NOTES.md](docs/LOCAL_TEST_NOTES.md)（技术/运维参考，旧“红名单”数字不代表当前基线）。
- [当前验收索引](docs/CURRENT_ACCEPTANCE.md) 记录 T72 候选 D：PostgreSQL 16.15/17.11 各 55 项、SQLite 升级至版本 293（292 条迁移台账）、P01 联合恢复 194 项等本地合成范围。完整后端全量、远端 CI 与全量账务对等仍需发布候选重跑；迁移复核为 `pending_postgres_apply`。
- 默认 `npm run test:e2e` 只覆盖部分 spec；发布候选必须按发布套件覆盖管理后台、五岗工作空间、预算与门禁，不能以本 README 的专项命令代替。

## 当前实现一页速览

- **共享中心管理后台**：单共享中心范围的 SaaS 管理台。左侧导航（总览工作台 / 企业档案、共享中心人员、角色与权限、业态与绿通规则 / 操作记录）；顶部显示当前共享中心与当前负责人身份；总览四指标 + 企业服务 + 状态分布 + 最近操作 + 常用操作；企业档案真实表格化、搜索和状态筛选；企业详情 7 页签；角色与权限页明确三层 12 个内置角色、能力矩阵、6 个职责岗位与 4 条红线。**不是跨事务所平台超级后台，也不是自定义 RBAC 编辑器**。
- **五岗财务工作空间**：出纳、核算会计、税务会计、财务主管/复核、档案员；导航与按钮由权限决定，服务端始终重新校验。办理主线为资料收取与识别 → 草稿/业务事实 → 企业财务核验与移交 → 会计制单/复核 → 出纳收付/银行核销 → 税务与报表 → 月结、交付与归档。
- **账套、账期与月度开期**：一个自然月就是一个账期（`YYYY-MM`）；账套承载某账期的账务与权限，长期账套串联各月。单户“开启下一个月”与月度工作台“月初批量开期”（页面按钮为“批量开期”）都需人工触发；不是每月自动建账，也不为无历史的企业自动开首期。规则继承只生成候选、须核验后发布；不复制旧凭证/余额，新账套独立期初须核对。详见 [术语与核心概念](docs/TERMINOLOGY_AND_CONCEPTS.md)。
- **业务、核算与月结**：业务单据与附件、票据/OCR/XML 候选解析、审批与补件、独立复核、凭证账簿报表、银行流水导入/匹配/核销、固定资产与盘点、存货、T+ 文件交接与回执核验、月结预检/人工关期、月度交付包与电子档案。
- **专业模块的本地范围**：工资社保 H1（合成数据、不代发）、电子档案合规 H3（合成转换、不接真实 CA/TSA）、管理口径合并底稿 H4、行业合成模板与 Agent 编排/评测。没有接通真实银行支付、税局自动申报、真实客户签章或真实 T+ 原厂接口；不能用宣传口径替代能力地图。
- **试点边界**　[T24 复验 F](docs/T24_RECHECK_F_20261219.md) 的四项看板问题已在本地合成样本复验，真实文件互认、发布审批和远端 CI 仍待完成。实账以独立复核和授权导出的账簿、报表为准。首次文件试导入见[操作说明](docs/SHARED_CENTER_USER_MANUAL.md#首次拿到-u-盘文件时)。

## 2026-12-20 收尾（T58–T72）

- **T58–T64**：工时按账套/来源/办理类型统计并区分后台、闲置和线下补记；收入确认与计提摊销支持按单位、账套、单据类型独立批准的自动草稿；主动巡检按授权提示复查；多单位复用模板与同号定位。仍受白名单、独立复核和人工判断约束。
- **T66–T71**：五岗日常办理与待办联动修复，包括含税金额、应收明细与凭证同事务、重复票待办范围、核算/档案/税务岗位校验与人工登记、凭证与业务单据混合队列。保留原有授权与复核边界。
- **T72**：锁定 Starlette 1.8.0 消除 CPython 3.14 下 gzip 回收/关闭后 I/O 警告；浏览器测试改用项目 Python 并校验依赖版本；补齐 PostgreSQL CI 五岗专项清单、容量契约和过时断言。
- **验收与边界**：T72 候选 D 本地合成环境前端 230 文件 / 1,876 项、离线后端专项 311 项、PG16.15/17.11 各 55 项、预览五岗 85 项 + 发票税务 4 项、P01 联合恢复 194 项通过；容量 12 项通过但延迟保留风险。远端 CI、生产部署、真实客户资料与外部通道未验证，发布仍阻断。详见 [T72 综合验收](docs/T72_ACCEPTANCE_20261220.md)。

## 最近改版（P0–P2）

| 批次 | 已落地 | 验收/说明 |
| --- | --- | --- |
| P0 | 深色左侧导航、顶部上下文栏、总览工作台、企业列表表格化、移动端抽屉与卡片化、旧链接兼容 | 本地合成浏览器回归通过；见使用说明书第 2 章 |
| P1 | 企业详情聚合页与 7 页签、客户建档开通清单（按账期重检）、危险操作独立区、完整税号按需查看与审计 | 本地合成浏览器回归通过；不改变后端授权 |
| P2 | 角色与权限独立视图（`/admin/roles`，`manage_firm` 可见）、三层角色/职责岗位/红线说明、账套/账期术语统一 | 本地合成浏览器回归通过；角色页只读，授权仍在成员/分工页 |

## 目录速览

```text
src/                       React + TypeScript 前端（管理后台、工作空间、业务页面与样式）
nexus_backend/             后端应用、迁移、测试（app/admin、app/ledgers、app/monthly、app/accounting 等）
docs/                      现行入口、专项证据与历史快照（状态见 DOCUMENTATION_INDEX.md）
e2e/                       Playwright 浏览器验收脚本（含管理后台 P0–P2 回归）
scripts/                   构建/发布/门禁/运维脚本与 docs_check.mjs
config/                    非敏感前端运行配置
services/                  API 网关、PaddleOCR 独立服务等
deploy/                    发布门禁与部署辅助文件
```

## 边界与维护

- 本仓库是**候选实现与本地验收记录**，不是已发布生产系统。任何“已上线/已放行/真实客户已验收/生产容量已证明”的说法都必须先有同候选发布门禁与独立复核证据。
- 文档改版先读 [文档维护规则](docs/DOCUMENTATION_STANDARDS.md)，然后运行 `npm run docs:check`；状态或口径变更须同步 [当前状态索引](docs/CURRENT_STATUS.md)、[当前验收索引](docs/CURRENT_ACCEPTANCE.md) 与 [术语与核心概念](docs/TERMINOLOGY_AND_CONCEPTS.md)。
- 发现现行文档与代码冲突：以服务端权限/路由/数据库约束和最新可重跑验证为准，立即修正现行文档，不修改历史验收原文来“对齐”。
