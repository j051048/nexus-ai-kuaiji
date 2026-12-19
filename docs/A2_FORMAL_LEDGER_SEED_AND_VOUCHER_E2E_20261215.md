<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# A2 演示种子补齐正式账套与凭证全链路 e2e 验收（2026-12-15）

任务：`t2 [A2]`（覆盖原任务 A2：在合成演示种子中补齐长期账套科目与冻结期初，并以真实浏览器 e2e 验证单据→凭证→红冲全链路）。范围：种子、测试夹具、e2e 用例、验收文档与截图。

## 结论

- **种子**：新增 `nexus_backend/app/accounting/formal_seed.py`，在本地合成演示账套上通过 `OpeningService` / `PostingService` / `LedgersService` 的真实业务入口补齐：生效核算政策（小企业会计准则/小规模/本地账簿，制单人与复核人为不同账号）、12 个末级科目、全零期初（导入→核验→提交→独立复核核准→冻结→绑定账套）。复核人为事务所 `reviewer`（吴倩 `local-reviewer`），独立于制单人（张丽敏 `local-accountant`）；全流程幂等，重复执行不新增记录；仅 SQLite 本地演示执行（`database.is_postgres` 为真时跳过，不触碰真实库）。
- **种子接线**：`nexus_backend/app/main.py` 在 `ACCOUNTING_SEED=1` 且 `ACCOUNTING_SEED_FORMAL=1` 时于启动阶段调用 `bootstrap_formal_demo(database)`；`scripts/seed_smoke_demo.py` 同步调用并打印补齐结果；`scripts/e2e_runtime.ts` 的隔离环境加入 `ACCOUNTING_SEED_FORMAL: '1'`（不设置该变量时保持原有行为）。
- **真实浏览器 e2e**：新增 `e2e/a2-formal-voucher-flow.spec.ts`，在 Playwright 真实浏览器中（独立一次 e2e 服务与全新 SQLite 库）用**三个不同本地账号**走完：张丽敏（制单）建草稿 + 上传证据附件 → 张丽敏提交复核 → 吴倩（复核）独立复核批准 → 周敏（企业财务、仅账套编辑权、未授凭证岗位）被岗位拦截 → 张丽敏在“单据凭证岗位授权”面板授予周敏 `voucher_maker`、吴倩 `voucher_reviewer` → 周敏申请生成凭证（待复核，预览借 1122 应收账款 / 贷 6001 主营业务收入，各 ¥100.00）→ 吴倩复核并入账（记字 1 号，已记账）→ 周敏申请红冲（红字分录方向相反：贷 1122 / 借 6001，原因 ≥3 字，短原因被界面拦截）→ 吴倩复核红冲并入账（记字 2 号，已记账，单据状态 已红冲）→ 详情可见两张凭证、事件留痕（提交复核/复核批准/approved → reversed/红冲凭证 记字2号）、证据附件封存。
- 岗位授权与可见动作符合 P1_03：授岗前周敏界面不出现制单/复核/红冲动作并提示「当前账号未获得相应单据凭证岗位，相关动作已隐藏」；仅制单岗看不到复核按钮，仅复核岗看不到申请生成凭证/申请红冲/复核红冲按钮。未绕过独立复核或岗位授权，未直接插凭证。
- 全部新增/相关旧测试通过：A2 种子 4 passed，P1 单据链 12 + 凭证 6 + 证据与岗位 5 + 旧种子回归 1 = 28 passed（项目 `.venv` Python，1 warning）；演示回归 45 passed；`ruff check` 通过；`npm run typecheck` / `lint` / `build` 通过；e2e 6 passed（A2 全链路 1 + P1 单据工作台回归 5，48.5s）。**未提交、未推送、未部署**（无授权）。

## 改动文件

| 文件 | 说明 |
| --- | --- |
| `nexus_backend/app/accounting/formal_seed.py`（新增） | `bootstrap_formal_demo(database, book_ids=None)`：为演示账套补齐并批准政策、建立演示模板引用的 12 个末级科目（1002 银行存款、1122 应收账款、2202 应付账款、2211 应付职工薪酬、2221 应交税费、2241 其他应付款、6001 主营业务收入、6602.01–04/99 管理费用明细，均为 `small_enterprise` / 本地账簿，年度生效）、导入全零期初并驱动至 `frozen`、以 `PostingService.bind_opening` 绑定账套（写入 `posting.opening.bind` 审计）；确保复核人 `local-reviewer` 为事务所 reviewer 且为长期账套管理人（`LedgersService.grant_manager`）；幂等（已有 active 政策/科目/期初包/冻结版本/绑定时不重复写入）。 |
| `nexus_backend/app/main.py`（修改） | 启动播种段：在 `bootstrap` / `bootstrap_business_demo` 之后，仅当 `ACCOUNTING_SEED=1` 且环境变量 `ACCOUNTING_SEED_FORMAL=1` 时调用 `bootstrap_formal_demo(database)`。 |
| `scripts/seed_smoke_demo.py`（修改） | 冒烟演示种子末尾调用 `bootstrap_formal_demo(db)` 并打印“正式账套：N 个演示账套已补齐政策、科目与冻结期初并完成绑定。” |
| `scripts/e2e_runtime.ts`（修改） | 隔离后端环境新增 `ACCOUNTING_SEED_FORMAL: '1'`，使 e2e 全新库启动即带冻结期初。 |
| `nexus_backend/tests/test_a2_formal_seed.py`（新增，4 用例） | ① 三个演示账套均存在 active 期初绑定，版本 `frozen`，政策/版本/科目/全零期初行/复核人管理人/绑定审计均正确；② 重复执行计数与返回结果不变（幂等）；③ `is_postgres=True` 时直接返回 `[]` 且不访问数据库；④ 种子原因常量稳定含“合成/期初”。 |
| `e2e/a2-formal-voucher-flow.spec.ts`（新增） | 真实浏览器全链路 e2e（见下）。 |
| `docs/CURRENT_ACCEPTANCE.md`（修改） | 追加 A2 记录行；不改动其他工作包的行。 |

未新增或修改任何迁移、表结构或历史数据；未修改 `deploy/release/migration-review.json`（其当前 `verified` 对应 A1 在同一候选迁移指纹上的 PG16/17 实跑，见下）。

## 种子细节

- 只处理 `LOCAL_ACTOR.firm_id` 下的演示账套（`books` 表，左连接 `ledger_periods`；无长期账套时由 `LedgersService.ensure_book_in_transaction` 补建）；先调用 `bootstrap_business_demo(database, True)` 补齐演示人员/岗位，并确保用户“吴倩 / `local-reviewer`”及事务所 `reviewer` 成员关系存在。
- 政策：`small_enterprise` / `small_scale` / `local` / 软件和信息技术服务业，`effective_from=YYYY-01`、`effective_to=YYYY-12`，`is_synthetic=True`；创建人张丽敏，批准人吴倩（不同账号，`approve_policy` 独立性校验生效）。若已有覆盖该年度的 active 政策则不新建。
- 科目：以 `OpeningService.list_accounts` 存在性去重后 `create_account`；缺失则抛错。期初包按 `target_period=book.period` 查找或新建；新包仅导入一次（幂等键 `a2-demo-opening:{book_id}:{period}`），12 行全部 `0.00`。版本推进顺序：`draft/rejected` →（复核人）validate →（制单人）submit →（复核人）approve →（复核人）freeze；随后（制单人）`bind_opening`。
- 复核人必须是长期账套管理人才能在 `_drive_version` 中 validate/approve/freeze；缺失时 `grant_manager` 授予（原因“A2 演示种子：独立复核人复核政策与期初”），并产生审计事件。绑定期初由 `PostingService.bind_opening` 写审计 `posting.opening.bind`。

## e2e 账号与岗位矩阵

| 本地账号 | 身份/演示 persona | 账套基础权限 | 凭证岗位 | 在流程中的动作 |
| --- | --- | --- | --- | --- |
| 张丽敏 `local-accountant` | 事务所 owner（auto-manage） | 管理/编辑/复核 | 无需授予（自动拥有制单/复核能力） | 建草稿、上传证据、提交复核；在岗位面板授予周敏 `voucher_maker`、吴倩 `voucher_reviewer` |
| 吴倩 `local-reviewer` | 事务所 reviewer | 复核 | `voucher_reviewer`（第二段授予） | 独立复核批准；复核并入账生成凭证；复核红冲并入账 |
| 周敏 `local-business-finance` | 企业财务（`finance` persona） | 账套 editor | 授予前无 → `voucher_maker` | 授岗前被拦截（动作隐藏+提示）；授岗后申请生成凭证、申请红冲 |

- 制单岗与复核岗始终为不同账号（周敏制单/吴倩复核，张丽敏不参与凭证动作）；后端仍执行原有岗位/独立性校验，e2e 只验证界面按钮显隐与真实请求结果，不绕过任何后端权限。
- 周敏（企业财务）在主导航中没有“单据工作台”入口；e2e 在应用内切换到 `finance` 后以 `history.pushState` + `popstate` 进入 `/workspace/documents`（等价深链进入、不刷新页面、不切换身份），走真实路由守卫与后端 `access` 校验。原因记录在 spec 顶部注释中。

## e2e 步骤与截图（`tmp_test/a2-formal-voucher-e2e/`）

| 截图 | 内容 |
| --- | --- |
| `01-accountant-documents.png` | 张丽敏（`accountant`）打开单据工作台，选中演示账套“宁波澄光精密科技有限公司 · 2026-10”，新建单据表单前/列表基线。 |
| `02-accountant-submitted.png` | 单据 `记-YYYYMM-NNNN` 已建草稿：借 1122 应收账款 ¥100.00 / 贷 6001 主营业务收入 ¥100.00；上传合成 PDF 证据附件（`A2-验收证据-<stamp>.pdf`）；提交复核后详情状态“待复核”，附件区显示“单据已离开草稿阶段，证据附件已封存。” |
| `03-reviewer-approved.png` | 吴倩（`reviewer`）填复核意见“A2 验收：独立复核批准”→ 复核批准 → 详情状态“已批准”；复核人无制单按钮，凭证区显示“尚未生成凭证”（空态）。 |
| `04-finance-role-blocked.png` | 周敏（`finance`，未授凭证岗位）打开同一单据：状态已批准；凭证区提示“当前账号未获得相应单据凭证岗位，相关动作已隐藏”；无“申请生成凭证/申请红冲/复核并入账”按钮。 |
| `05-accountant-granted-roles.png` | 张丽敏在“单据凭证岗位授权”面板：授予周敏 `voucher_maker`（单据凭证制单岗）、吴倩 `voucher_reviewer`（单据凭证复核岗），两者记录“生效中”。 |
| `06-finance-generation-pending.png` | 周敏（制单岗）申请生成凭证：通知“已提交生成凭证申请，等待另一位有复核权限的会计复核并入账。”；生成凭证卡片 `待复核`，制单：周敏，预览 2 行（借 1122 应收账款 ¥100.00、贷 6001 主营业务收入 ¥100.00）；无复核按钮。 |
| `07-reviewer-generation-posted.png` | 吴倩（复核岗）填意见“A2 验收：凭证复核通过”→ 复核并入账：通知含“凭证已复核并入账：记字 1 号”；卡片 `已记账`，制单：周敏、复核：吴倩、意见可见；单据状态仍为已批准。 |
| `08-finance-reversal-pending.png` | 周敏申请红冲：先以 1 字原因 `x` 触发界面拦截“申请红冲需要填写不少于 3 个字的原因。”，再以“A2 验收：更正业务金额红冲”提交；通知“已提交红冲申请，等待另一位有复核权限的会计复核并入账。”；红冲凭证卡片 `待复核`，原凭证：记字 1 号 · 原因可见，分录 贷 1122 应收账款 ¥100.00 / 借 6001 主营业务收入 ¥100.00。 |
| `09-reviewer-reversed.png` | 吴倩复核红冲并入账：通知“红冲凭证已复核并入账，单据状态已更新为已红冲。”；详情与列表状态均为“已红冲”；两张凭证均 `已记账`（生成凭证 记字 1 号 / 红冲凭证 记字 2 号，金额 ¥100.00，制单：周敏，复核：吴倩，意见“A2 验收：红冲复核通过”）；事件区含提交复核、复核批准、`approved → reversed`、`红冲凭证 记字2号：A2 验收：更正业务金额红冲`；附件仍可见并封存。 |
| `10-final-reversed-detail.png` | 详情区域局部截图（`.dw-detail`，417×1597）：单据头“收入确认单 / 记-202610-0001 / 已红冲”、单据行、证据附件、凭证与红冲（生成凭证 记字1号 / 红冲凭证 记字2号）、复核意见、流转记录全部可读。 |

## 可复现命令与真实结果

均在仓库根目录执行；后端测试使用项目 `.venv` Python。Playwright 的 webServer 使用 PATH 上的 `python`，本机系统 Python 为 3.14，需先把 `.venv\Scripts` 放到 PATH 前（否则会起错解释器）。

```powershell
# 1) 真实浏览器 e2e（A2 全链路 + P1 单据工作台旧回归），全新隔离库与独立端口
$env:PATH = "$PWD\.venv\Scripts;$env:PATH"
npx playwright test e2e/a2-formal-voucher-flow.spec.ts e2e/p1-documents-workbench.spec.ts --reporter=line
# 结果：6 passed (48.5s)（A2 全链路 1 + P1 回归 5）
# 单独运行 A2：npx playwright test e2e/a2-formal-voucher-flow.spec.ts --reporter=line → 1 passed (35.3s)

# 2) 后端 A2 种子与 P1 回归
.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_a2_formal_seed.py `
  nexus_backend/tests/test_p1_01_document_chain.py nexus_backend/tests/test_p1_02_document_vouchers.py `
  nexus_backend/tests/test_p1_03_document_evidence_roles.py `
  nexus_backend/tests/test_accounting.py::test_seed_is_repeatable_and_only_synthetic -q
# 结果：28 passed, 1 warning in 61.10s（A2 4 + P1 单据链 12 + P1 凭证 6 + P1 证据/岗位 5 + 旧种子回归 1）

# 3) 演示与部署回归
.venv\Scripts\python.exe -m pytest nexus_backend/tests/test_demo_deployment.py nexus_backend/tests/test_demo_reviewer.py -q
# 结果：45 passed in 8.69s

# 4) ruff
.venv\Scripts\python.exe -m ruff check nexus_backend/app/accounting/formal_seed.py nexus_backend/app/main.py `
  scripts/seed_smoke_demo.py nexus_backend/tests/test_a2_formal_seed.py
# 结果：All checks passed!

# 4b) 冒烟种子脚本实跑（临时库；先按 ACCOUNTING_SEED=1 启动时的等价初始化建演示企业，再执行）
# .venv\Scripts\python.exe -c "...; bootstrap(AccountingService(Database(db)), seed_examples=True); bootstrap_business_demo(db, True)"
.venv\Scripts\python.exe scripts/seed_smoke_demo.py --db tmp_test/a2-smoke-seed.db --period 2026-10 `
  --attachment-root tmp_test/a2-smoke-attachments --skip-events
# 结果：3 家演示企业各建 2026-10 账套并导入 26 条流水；末尾输出“正式账套：3 个演示账套已补齐政策、科目与冻结期初并完成绑定。”

# 5) 前端（未改 src，仍全跑）
npm run typecheck   # 通过（tsc -p tsconfig.app.json --noEmit，退出码 0）
npm run lint        # 通过（eslint src，退出码 0）
npm run build       # 首次因系统 TEMP 下 esbuild 临时文件 "Access is denied" 失败；改 TEMP/TMP 到 tmp_test\esbuild-tmp 后 ✓ built in 3.83s
$t = Join-Path $PWD 'tmp_test\esbuild-tmp'; New-Item -ItemType Directory -Force -Path $t | Out-Null
$env:TEMP = $t; $env:TMP = $t; npm run build
```

说明：`npm run build` 首次失败属于本机系统临时目录清理/权限问题（`[vite:esbuild-transpile] remove C:\Users\Fei\AppData\Local\Temp\esbuild-<hash>: Access is denied`），与源码无关；在仓库内临时目录重跑后成功。未改动任何构建配置。

## 候选指纹（2026-12-15 23:21 重算，未提交工作区）

| 字段 | 值 |
| --- | --- |
| HEAD | `f509f5c3fc612c18c3fb94c75015d1feda962800` |
| source | 2786 文件 / `22e3c0c30d4d1025a98732d1c06c1d132a63d88c352c67508a62095b44bf3f3d` |
| migration | 570 文件（PostgreSQL 326 + SQLite 244）/ `a7a68b7ba02f9b07d99f0c2e9f1ae0e89a621f021fd529d3d1f26c0ae50e0b01` |

计算方式：`python -c "import sys,json; sys.path.insert(0,'scripts'); from release_candidate import candidate_fingerprint; print(json.dumps(candidate_fingerprint()))"`（`scripts/release_candidate.py`，只读）。其他工作包可能在并行修改源码，最终发布候选收敛后需重算；本记录对应上述时刻的工作区字节。

- 迁移复核：本工作包**未新增/修改任何迁移**，migration 指纹（570 文件 / `a7a68b7b…`）与 A1 证据一致；`deploy/release/migration-review.json` 已由 A1 在该迁移指纹上完成 PG16.15/PG17.11 独立实例实跑并标为 `verified`（见 `docs/A1_POSTGRES_MIGRATION_VERIFICATION_20261215.md`）。A2 未改动该回执，也未用旧候选 PG 证据覆盖新迁移。
- `scripts/check_release_candidate.py` 需要 `--pg16` / `--pg17` 报告与发布计划，属于发布门禁/CI 证据流程，未在本工作包运行；本工作包无 PG 相关变更。

## 已知限制与剩余阻塞

- **未提交/未推送/未部署**：依据通用禁止项，本轮不做任何 commit/push/deploy；候选均为未提交工作区。
- **发现但未在 A2 修改的既有产品小缺陷**：`src/DocumentsWorkbench.tsx` 详情加载失败时 `actionError` 仅在 `detail` 存在时渲染，用户看不到加载失败提示（e2e 调试中观察到一次偶发详情未加载，重跑即通过）。此缺陷不属于 A2 范围，建议另立工作项。为避免整链路超过默认 30s 测试超时，e2e 测试体内显式 `test.setTimeout(300_000)`。
- e2e 使用本地演示身份切换（`choosePersona`），不涉及真实登录凭据、真实客户数据、真实外部通道；截图与种子均为合成数据。
- 正式账套种子仅 SQLite 本地演示生效；PostgreSQL 环境跳过，不产生真实账套数据。
