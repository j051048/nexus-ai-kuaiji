<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# R01–R06 独立复审修补验收（2026-12-04）

## 候选

| 项 | 值 |
|---|---|
| HEAD | `0d9eb59b38b3d3d90dc7e604df2d1a641c5ccdc5` |
| 工作区 | 未提交改动（本轮 R01–R05 修补；`git status --porcelain` 73 项） |
| source_files | 2746 |
| source_sha256 | `bab39dc9bc563783de0732171c1aed216ee575ae163a5b68de2316f5a143cc29` |
| migration_files | 557 |
| migration_sha256 | `e93fa22fffa91dd2add707686daebcf46af0eae16a5c4f1784cd3a54a401d482` |
| 工具 | `scripts/release_candidate.py`（`release-candidate-v1`） |

工作区不干净是预期状态：本轮修补尚未提交。按现有发布门禁，该候选**不会被放行**，见“剩余阻塞”。

## R01 确定性税率回答

**反例（修复前）**

1. 只给合成企业登记印花税政策，问“2026-09 增值税税率是多少”。旧实现按期间取回所有税目，把印花税看作唯一依据，返回 `tax_rate_grounded` 和印花税率；会计会看到错误的“增值税税率”。
2. 问 `2026-13`，旧正则把月份截成 `1`，按 2026-01 选政策；`2026-1x` 同样被截取。
3. 1000/2000 个基点被 `rstrip("0")` 成 `1%`/`2%`（10%/20% 丢失一个数量级）。

**修复**

- `nexus_backend/app/assistant/tax_rates.py`：`_items` 按 `kind` 过滤，缺失本税种依据时点名税种；`period_of` 增加右边界 `(?![0-9A-Za-z])` 并校验 1–12；`_rate` 仅在有小数点时去尾零。
- 其他税种不再造成虚假冲突；同一税种多档仍按既有语义转人工。

**证据**：`nexus_backend/tests/test_r01_tax_rate_matching.py`（15 用例，含实际助手入口、零模型调用、政策引用与结果码）。临时还原旧实现复跑时 5 例失败（`test_other_tax_kind_is_not_quoted_as_vat`、`invalid_month[13]`、`invalid_month[1x]`、`basis_points[1000-10%]`、`basis_points[2000-20%]`），恢复后全绿。

## R02 发票状态缺失进入人工核查

**反例（修复前）**：一张金额、日期、证据都正确、但没有 `invoice_status` 的旧 OCR 发票，`extraction_checks` 只在显式 red/void/unknown 时阻断，`None` 直接按正常蓝票放行；同日制单建议可被采纳。

**修复**：`checks.py` 对 `state != "normal"` 统一生成 blocking（含提示“需要核对原票状态”）；`service.py` 对历史 OCR 结果按已存文档重算该状态问题（不把历史回填为 normal），`propose` 对未关闭的 `*_invoice_status` blocking 返回 409；会计 `resolve` 后放行。结构化正常蓝票与收据对照不受影响。

**证据**：`nexus_backend/tests/test_r02_invoice_status_review.py`（6 用例）。旧结果用“追加更新的 `ai_runs` 历史行”模拟（终态不可变，不 UPDATE 历史）；覆盖省略字段、`null`、`unknown`、`red`、`void`、有依据的 `normal`、普通收据，以及“打开旧结果→核对→尝试采纳→员工 403→会计 resolve→采纳成功”。

## R03 发布候选传递与恢复门禁

**反例（修复前）**：`deploy-web.yml` 的 `deploy` 只声明 `needs: build`，却读取 `needs.gate.outputs.commit`；按工作流依赖图解析时该输出不可达。仅搜索 YAML 中是否出现变量名会漏掉这种间接依赖误用。

**修复**

- Web `deploy` 改为 `needs: [gate, build]`；检出版本、构建产物、发布回执与运行版本核验使用同一 `needs.gate.outputs.commit`。
- `scripts/release_gate.py` 新增 `p01-recovery-evidence-v1` 校验：要求同一提交的 P01 run 成功、PG16/17 均有非零用例且 failures/errors/skipped 全 0；resolve 阶段要求存在同提交 P01 run，否则拒绝。
- 新增 `scripts/recovery_evidence.py` 从 P01 的 6 个 JUnit 生成证据；两份部署工作流在 gate 中下载该 artifact、校验后再执行 `release_gate verify --recovery`。
- 迁移复核仍为 `pending_postgres_apply` 时保持拒绝。

**证据**：`test_release_gate.py`、`test_release_deploy_contract.py`、`test_recovery_evidence.py` 合计 90 passed。测试覆盖：A 候选证据不能批准 B、缺 P01 run、P01 失败/取消/跳过、PG17 缺失、构建产物与回执换提交、迁移 pending。**远端工作流未实跑**，本地只验证放行逻辑与部署前拒绝。

## R04 历史 AI 端点归属

**反例（修复前）**：330 迁移把历史 `firm_id IS NULL` 一律视为平台共享；升级前事务所管理员可登记端点，因此 A 登记的端点升级后对 B 可见、可被 B 的企业策略选用并外发。

**修复**

- 新增迁移 `sqlite/239_ai_endpoint_ownership.sql`、`postgres/332_ai_endpoint_ownership.sql`：`ownership`（firm/shared/pending）+ 原因；只有创建人恰为单一事务所 owner/admin 的旧端点归入该所；无创建人、跨所创建人、非管理员保持 pending；共享只认显式声明表。
- 服务层：列表/按 ID 读取/企业策略选择/worker 实际解析统一按 `shared OR 本所 firm` 过滤；pending 不可见，引用 pending 的策略在供应商调用前受控 409；新建端点写 firm。
- `scripts/ai_endpoint_ownership.py audit/declare`：只读盘点可归属/共享/待确认数量与原因（不含凭据）；显式共享声明幂等。

**证据**：`nexus_backend/tests/test_r04_endpoint_ownership.py` 8 passed（SQLite，升级前状态手工回放后走正常迁移入口；覆盖目录、按 ID、策略、check_send、声明不改属、新端点归属、盘点计数）。`test_p0_02a_tenant_egress.py` 的“平台共享端点”用例改为显式声明，组合 32 passed。

**未验证**：PG16/17 上的 330/332 实际应用、两所 RLS 正反路径、worker 角色；本机没有可用实例，需授权后执行。

## R05 已发布报表 Excel 下载权与页面入口

**反例（修复前）**：同一已发布报表，同企业只读人员可以调用 `GET /api/reports/{id}/export.xlsx` 拿到 XLSX；接口只检查账套 `read`，没有要求 `export`。

**修复**：`reports/service.py` 的 `export_xlsx` 显式要求账套 `export` 能力（403 换成“当前账号没有导出该报表的权限”），继续校验 published、内容摘要与输入指纹；列表返回 `can_export`；前端只在有权限且已发布时显示“下载 Excel（已发布快照）”，无权时禁用并说明，撤权后点击返回 403。客户签收人仍只走冻结包。

**证据**：`test_r05_report_export_permissions.py` 7 passed（viewer 可看不可导、会计可导、异企业拒绝、撤权后旧会话 403、未发布 409、`can_export` 列表）；`test_p0_03_report_export.py` 3 passed（与冻结包逐科目逐分一致、字节确定）。前端 `formal-close-render.test.ts` 增加有权/无权/未发布渲染；`npm test` 180 文件 1585 passed。

**未验证**：真实浏览器桌面/手机 e2e（无低成本已发布报表夹具）；本轮未新增首页模块。

## R06 同候选综合验收

同一候选（source `bab39dc9…`、migration `e93fa22…`、2746/557 文件、HEAD `0d9eb59b`）下：

- 后端综合回归（R01/R02/P0-02B/R04/P0-02A/b05/R05/报表导出/出租车双账期/发布门禁/恢复证据/Coolify/构建身份/迁移结构/SQL 卫生/部署契约/月包/通知回执/unknown 防重发/智能工作流/HTTP/税率政策/MFA/遥测）：**432 passed，0 failed，0 skipped，781.55s**。日志 `tmp_test/r06_backend_full.log`。
- 前端：**180 文件 / 1585 tests passed**（4.45s），日志 `tmp_test/r06_frontend.log`。
- typecheck + lint：通过，日志 `tmp_test/r06_typecheck_lint.log`。
- Ruff：R01–R05 改动文件 All checks passed。
- 运行结束后复核候选指纹未变化（见“候选”表）。
- 未运行：PG16/17、远端 CI、真实通道、浏览器 e2e（原因见“剩余阻塞”）。发布门禁仍拒绝，未手改任何回执。

## 剩余阻塞

| 阻塞 | 影响 | 解除条件 |
|---|---|---|
| PG16/17 不可用/未授权 | R04 迁移 332 与 RLS、330/331/238/239 的真实应用、恢复门禁无法在本机证明；`migration-review.json` 保持 `pending_postgres_apply` | 获授权的独立 PG16/17 实例，按受限角色跑升级/双所正反/撤权/恢复，记录版本与用例数 |
| 远端 CI 未授权 | R03 工作流行为、P01 artifact 生产、部署前最后校验未实跑 | 授权后在候选上触发 Accounting foundation 与 P01，下载证据 |
| 真实通道/客户未授权 | 真实邮件/IM 送达、银行/税务连接、客户双轨与人工工时均未验证 | 客户提供资料与签收授权后执行 |
| 浏览器 e2e 未跑 | R05 页面下载按钮仅静态/组件级验证 | 在已有 e2e 环境补已发布报表夹具 |
| 工作区未提交 | 候选不是可发布提交；发布门禁按设计拒绝 | 经授权提交并重跑同候选门禁（本轮禁止提交） |

## 运行记录

- 后端同候选回归：`tmp_test/r06_backend_full.log`（432 passed / 781.55s）。
- 前端：`tmp_test/r06_frontend.log`（180 files / 1585 tests passed）。
- 类型检查与 lint：`tmp_test/r06_typecheck_lint.log`。
- Ruff：R01–R05 改动文件 All checks passed。
- 候选指纹：见本文件“候选”表；运行结束后复核未变化。
- 单独复现：`75 passed`（R01–R05 八文件组合，210.37s）；`21 passed`（R01+R02）；`90 passed`（R03 门禁三文件）；`8 passed`（R04 单文件，分离模板后）。
