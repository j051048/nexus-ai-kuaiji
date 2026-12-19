<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# H3 电子签章 / CA / 可信时间戳与 PDF/A、OFD 长期归档合规

日期：2026-12-16。工作包：t31（H3）。状态：本地工程实现与测试通过；**真实 CA/TSA/电子印章/OFD 官方验签/外部档案馆对接与自动销毁策略不在本次范围，明确未接入**；迁移复核 `pending_postgres_apply`。

## 1. 目标、法规边界与合规声明

- **目标**：在 D4 电子凭证档案中心（只读归档包）基础上，补齐：(1) 归档对象的 PDF/A-1b 与 OFD 1.0 转换产物（由归档清单/条目生成的合成摘要页）；(2) 归档清单与转换产物的签章证据接入点及验签；(3) 可信时间戳令牌接入点及验签；(4) 绑定归档/转换产物/签章/时间戳的验证运行记录；(5) 独立可验的恢复包（归档包 + 合规记录 + 转换产物）导出与备份恢复测试；(6) 明确合规边界、外部依赖与长期保存策略。
- **参考依据（工程口径，不构成法律意见）**：《中华人民共和国电子签名法》（可靠电子签名条件、数据电文原件形式）；《会计档案管理办法》（财政部、国家档案局令第 79 号：电子会计档案的真实、完整、可用、安全，只读、备份与移交要求）；GB/T 33190—2016《电子文件存储与交换格式 版式文档》（OFD）；ISO 19005-1（PDF/A-1）；GB/T 18894—2016《电子文件归档与电子档案管理规范》；RFC 3161（可信时间戳协议）。正式适用范围、保管期限与销毁审批须由客户法务/档案管理部门确认，本工作包不作法律结论。
- **明确未实现/外部依赖（不伪造）**：
  - 未接入真实 CA（无证书签发、无 CRL/OCSP 撤销检查）；未接入真实可信时间戳服务（RFC 3161 TSA）；未接入电子印章（无印章图片/签章 SDK）；未用真实客户员工证书或个人身份信息。
  - PDF/A 校验为结构与元数据自检（非 veraPDF 全量合规验证）；OFD 校验为结构自检（非 OFD 官方工具）；字体按名称引用、不内嵌字体（OFD 与 PDF/A 输出为图像页面，PDF/A 不依赖字体）。
  - 长期保存策略仅给出工程措施与配置建议；不实现保留期到期自动销毁或任何物理删除入口。
  - 真实对外签署与时间戳服务须客户授权、供应商合同与测试凭据；当前只提供接入点、可部署的信任锚配置与用测试证书/测试 TSA 令牌验证的测试。

## 2. 数据模型与迁移（SQLite 264 / PostgreSQL 358）

新增 `nexus_backend/migrations/sqlite/264_h3_archive_compliance.sql` 与 `nexus_backend/migrations/postgres/358_h3_archive_compliance.sql`（未修改任何历史迁移/校验和；编号在并行 H4 265/359、H1 266/360 之前即为 H3 预留）。仅新增四张只增事实表并引用既有 `archive_packages`：

- `archive_conversions`：转换产物（归档 id、账套/公司、`format` 仅 `pdfa-1b|ofd-1`、`source_manifest_sha256`、`output_sha256`、`output_size`、`output_bytes BLOB`、`validation_json`、`generated_at`、`idempotency_key`、`request_fingerprint`、`created_by`、`created_at`）；`CHECK length(output_bytes)=output_size`、SHA-256 64 位十六进制、`json_valid(validation_json)`；`UNIQUE(book_id, created_by, idempotency_key)`、`UNIQUE(archive_id, format)`；复合外键回指归档包。
- `archive_signatures`：签章证据（`target_type` 仅 `manifest|conversion`、`target_id`、`target_sha256`、规范 `payload_json`/`payload_sha256`、`algorithm` 仅 `rsa-pss-sha256|ecdsa-p256-sha256`、`signature_value BLOB`、`certificate_chain_pem`、`signer_subject`、`signer_serial`、`cert_not_before`/`cert_not_after`、`verified_at`、`verification_json`、幂等键/请求指纹、创建人/时间）；仅存外部签名值与证书链，不存私钥。
- `archive_timestamps`：时间戳令牌（`target_type/target_id/target_sha256`、`token_format`=`nexus-test-tsa-v1`、`message_imprint`、`tsa_serial`、`gen_time`、`token_json`、`token_sha256`、`algorithm`、`signature_value`、`certificate_chain_pem`、`tsa_certificate_pem`、`tsa_subject`、`verification_json`、幂等键/请求指纹、创建人/时间）。
- `archive_verification_runs`：验证运行记录（`verdict` 仅 `passed|failed`、`checks_json`、转换/签章/时间戳计数、创建人/时间）。
- 只增守卫：SQLite `BEFORE UPDATE`/`BEFORE DELETE` 触发器 `RAISE(ABORT, ...)`；PostgreSQL `archive_compliance_immutable()` 触发器 `ERRCODE='55000'`；插入守卫校验 actor 身份、公司/账套归属与 `export` 权限（沿用 D4 的账套权限判定）、目标（manifest/转换产物）存在且同归档；PostgreSQL 强制 RLS、租户/账套策略、`company_write_table_guard` 公司写入门控与最小授权（`accounting_app` 仅 SELECT/INSERT）；授权函数与触发器仅授予所需角色，未放宽既有表权限。四表均不可改、不可删、无 DELETE 入口。

## 3. 实现与服务

### 3.1 `nexus_backend/app/archive/formats.py`

- 统一布局：A4 页面（PDF 595.276×841.89 pt；OFD 210×297 mm），从归档 manifest/条目生成摘要信息（归档号/版本、公司/账套/期间、指纹、来源交付包、条目与缺件列表、时间、原因、合规声明、页码）。使用 Pillow + Windows 中文字体（微软雅黑/宋体/黑体）渲染，`sRGB` ICC（PIL.ImageCms 生成）用于 PDF 图像色彩。
- `build_pdfa(info) -> bytes`：确定性 PDF/A-1b 风格文件（手写 PDF 1.4：Catalog /OutputIntent `/S /GTS_PDFA1` + ICC 流、Metadata XMP 含 `pdfaid:part=1` / `pdfaid:conformance=B`、文档信息、页面图像 XObject 使用 ICCBased 色彩空间与 Flate 压缩、无字体/无加密/无 JavaScript/无附件、固定时间与 `/ID`）。
- `validate_pdfa(data) -> dict`：结构/元数据自检（头、size、xref/trailer 引用、`/Catalog`、`/Pages`、XMP `pdfaid`、`/OutputIntent`、图像 ICC/8 位/Flate、A4 页尺寸、禁止项 Encrypt/JS/Launch/EmbeddedFile/AcroForm/LZW/字体）；返回 `ok`、`checks`（含说明）、`page_count`；**声明不替代 veraPDF**。
- `build_ofd(info) -> bytes` / `validate_ofd(data) -> dict`：确定性 ZIP（固定 1980 时间、ZIP_STORED），含 `OFD.xml`（DocRoot）、`Doc_0/Document.xml`（CommonData: MaxUnitID/PageArea/PublicRes/DocumentRes/DefaultFontSize/Pages）、`Doc_0/PublicRes.xml`（Fonts 按名称引用）、`Doc_0/DocumentRes.xml`、`Doc_0/Pages/Page_N/Content.xml`（Page/Area/PhysicalBox/Content/Layer/TextObject：Boundary/Font/Size/CTM/TextCode X Y）；校验 ZIP 完整性、OFD.xml/CommonData/页面引用/字体解析/文本非空/ID 唯一/210×297 页面尺寸；已知限制：合成摘要页、不内嵌字体、不包含真实签章集合。

### 3.2 `nexus_backend/app/archive/compliance.py`（`ArchiveComplianceService(db)`）

- 复用 `ArchiveService` 的归档读取、`manifest_sha256`/`items_sha256` 校验与账套权限（`read`/`export`）；所有动作服务端逐请求校验，跨账套/无权 404 或 403。
- `list`/`detail`（`read`）：返回归档合规概览（转换产物、签章、时间戳、验证运行、信任锚配置状态与声明；不返回私钥或信任锚证书内容以外的敏感信息）。
- `convert`（`export`）：生成 `pdfa-1b` 或 `ofd-1` 转换产物；幂等键 `(book_id, created_by, idempotency_key)` + 请求指纹，同键同指纹重放原结果、不同请求 409；**每个归档每种格式只生成一次**：同格式由已有产物复用并返回（有权限的使用者共享该产物），不产生第二份；产物字节与输出哈希入库，写审计 `archive.conversion.create`（含归档号/格式/输出哈希）。
- `attach_signature`（`export`）：对 `manifest`（归档清单摘要）或 `conversion`（转换产物 `output_sha256`）提交外部签名：请求只含 `signature_base64`、`certificate_chain_pem` 与算法（`rsa-pss-sha256`/`ecdsa-p256-sha256`）。服务端构造规范签名载荷 `{"purpose":"nexus-archive-signature-v1", archive_no, archive_id, manifest_sha256, target_type, target_id, target_sha256}`（canonical JSON），验证证书链（到部署配置的信任锚）、有效期、数字签名密钥用途/扩展用途、签名值；**不生成私钥、不签发证书、不充当 CA**。未配置信任锚时拒绝（409）。写审计 `archive.signature.attach`（不记录签名值原文，记录算法/主体/序列号/目标哈希）。
- `attach_timestamp`（`export`）：提交外部时间戳令牌（`version=nexus-test-tsa-v1`、`policy_oid`、`hash_algorithm=sha256`、`message_imprint`、`serial_number`、`gen_time`、`algorithm`、`signature_base64`、`certificate_chain_pem`）；服务端校验令牌签名、TSA 证书链与 `timeStamping` EKU、锚点、`message_imprint` 等于目标哈希、`gen_time` 不晚于当前时间 +300 秒；未配置 TSA 信任锚拒绝。写审计 `archive.timestamp.attach`。**声明**：`nexus-test-tsa-v1` 是测试/集成令牌格式，不是真实 RFC 3161 TSA 签发的 TimeStampToken，未接入真实 TSA。
- `verify`（`export`）：新建验证运行记录 `archive_verification_runs`：重新校验归档 manifest/条目哈希与来源交付包完整性、每个转换产物的字节输出哈希及 `validate_pdfa`/`validate_ofd`、每个签章的证书链/锚点/签名/目标哈希（含已配置锚点检查项 `signer_anchors`/`tsa_anchors`）、每个时间戳的令牌签名/TSA 链/锚点/imprint/gen_time；任何篡改或缺失锚点记 failed 并列出失败检查项；写审计 `archive.verify`。验证只追加记录，不修改归档/转换/签章/时间戳。
- `download_artifact`（`export`）：下载转换产物（`Content-Type: application/pdf` 或 `application/ofd`、`Content-Disposition: attachment; filename="archive-<id>-<format>.<ext>"`、`X-Content-Type-Options: nosniff`、`Cache-Control: no-store`）；写审计 `archive.artifact.download`。
- `export_recovery`（`export`）：只读 ZIP 恢复包，含归档清单/条目、`compliance_manifest.json`（列出全部记录、各文件 SHA-256、目标摘要）、转换产物字节、合规记录 JSON；写审计 `archive.recovery.export`。**`verify_recovery_bundle(zip_bytes, signer_anchors_pem=.../tsa_anchors_pem=... or None)`** 模块级独立函数：不依赖数据库，校验 ZIP/清单哈希、归档 manifest/条目哈希、转换产物哈希与结构、签章/时间戳（使用传入或环境变量锚点，未配置锚点则相关检查失败）。恢复测试用 SQLite 备份 API 复制数据库到新文件，重新打开验证合规证据；篡改归档/产物/签名/令牌/恢复包均能检出失败。
- 信任锚配置（仅环境变量，不入库、不入仓）：`NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_PEM` 或 `NEXUS_ARCHIVE_SIGNER_TRUST_ANCHORS_FILE`；`NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_PEM` 或 `NEXUS_ARCHIVE_TSA_TRUST_ANCHORS_FILE`。PEM 与文件同时设置、文件不可读、非 PEM 证书或证书解析失败 → 409；`detail` 返回每种锚点是否已配置及错误。
- 边界声明常量 `COMPLIANCE_STATEMENT` 随 API 响应返回，明确不包含真实 CA 签发、可信时间戳、印章图片、撤销检查或自动销毁。

### 3.3 前端

未新增前端页面（本工作包范围：档案格式转换、签名/时间戳接入点与验签、恢复/合规；D4 档案中心 UI 不改，原有“不包含真实 PDF/A/OFD/签章/时间戳”说明保持准确；合规能力通过 API 接入，避免将测试 TSA 令牌在 UI 中伪装成“已签章/已认证”）。旧路由与旧菜单未删除。

## 4. API 与装配

`nexus_backend/app/archive/router.py`（前缀 `/api/books/{book_id}/archive`，保留 D4 全部 5 个端点）：

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/{archive_id}/compliance` | `read` | 合规概览：转换产物、签章、时间戳、验证运行、信任锚状态、声明 |
| POST | `/{archive_id}/compliance/convert` | `export` | `format`+`idempotency_key`（202/201；幂等/409） |
| POST | `/{archive_id}/compliance/signatures` | `export` | 提交外部签章证据（201；幂等/409） |
| POST | `/{archive_id}/compliance/timestamps` | `export` | 提交时间戳令牌（201；幂等/409） |
| POST | `/{archive_id}/compliance/verify` | `export` | 运行验证并追加验证记录 |
| GET | `/{archive_id}/compliance/conversions/{conversion_id}/download` | `export` | 下载转换产物（只读、no-store） |
| GET | `/{archive_id}/compliance/recovery` | `export` | 下载恢复包 ZIP（独立可验） |

`nexus_backend/app/archive/models.py` 新增 `ArchiveConvert`、`ArchiveSignatureAttach`、`ArchiveTimestampAttach`、`TimestampToken`（`extra="forbid"`、长度/格式约束、算法与格式枚举）。`nexus_backend/app/main.py` 在应用生命周期中装配 `app.state.archive_compliance = ArchiveComplianceService(database)`，router 通过 `build_archive_router` 依赖读取该服务（与 D4 同模式）。**启动修复说明**：装配过程中同时发现并修复归档合规服务对 `AccessControl` 的构造错误（`nexus_backend/app/archive/compliance.py` 使用无参 `AccessControl()` 并补回 `encoded` 导入），保证应用启动不因 H3 装配失败；H1 的 `test_http_payroll_voucher_flow` 经通知后已复跑通过。

## 5. 长期保存策略（工程措施与未决事项）

- **不可变**：归档包、归档条目、转换产物、签章/时间戳证据、验证记录全部只增、触发器拒绝改删；不提供 DELETE 路由或 UI 入口。
- **完整性**：清单/条目/产物哈希；签章与时间戳绑定目标哈希；恢复包自带清单哈希；验证运行可随时重算；`verify` 失败留痕不覆盖旧记录。
- **可读性/格式**：合成 PDF/A-1b 与 OFD 摘要页作为长期可读格式；转换不修改原始归档（来源归档仍为冻结快照）。真实 PDF/A 全量合规与 OFD 官方验证需外部工具。
- **恢复与备份**：恢复包独立验签；备份恢复测试验证数据库复制后合规证据仍可验证；恢复流程不自动改库。
- **未决/需客户确认**：保管期限表（会计档案最低保管期限及到期鉴定/销毁审批流）；是否接入真实 CA/TSA/电子印章（供应商、合同、授权、证书生命周期与撤销）；真实印章/签章的视觉与法律形式；外部档案馆/移交接口；密钥与信任锚的部署运维（含轮换）；自动销毁策略（当前明确不实现）。

## 6. 测试与验证结果

- 新增 `nexus_backend/tests/archive_pki.py`：测试专用 PKI/TSA 生成器（RSA/ECDSA 根与叶子证书、codeSigning/emailProtection 与 timeStamping EKU、签名与 TSA 令牌构造）；仅用于测试，不进入生产代码，不生成生产证书。
- 新增 `nexus_backend/tests/test_h3_archive_compliance.py`（8 个测试，真实服务 + 临时 SQLite + 合成归档，经 D4 的真实冻结交付包链路建立归档）：
  1. `test_conversion_roundtrip_permissions_and_audit`：PDF/A 与 OFD 转换、结构校验、确定性、幂等与 409、同格式复用、权限（财务只读 403、无授权/跨账套 404）、下载头与审计、审计里的 `archive.conversion.create`；
  2. `test_compliance_records_are_append_only`：转换/签章/时间戳/验证记录 UPDATE/DELETE 被触发器拒绝；
  3. `test_signature_attach_verification_and_rejections`：两种算法合法签名验证通过；篡改签名/错误锚点/未配置锚点/签名合法性被拒；幂等；
  4. `test_timestamp_attach_verification_and_rejections`：合法测试 TSA 令牌、篡改/imprint 不符/错误锚点/未配置锚点被拒；
  5. `test_verification_run_records_pass_and_tamper`：验证运行 passed，篡改转换产物或归档数据后 failed 并留痕；
  6. `test_recovery_bundle_verifies_independently_and_detects_tamper`：恢复包独立验签通过 + 篡改签名/产物/manifest 检测失败；
  7. `test_backup_restore_preserves_compliance_evidence`：SQLite 备份到新库并用 `Database` 重新打开，验证记录仍通过且审计计数正确；
  8. `test_anchor_configuration_file_variants_and_conflicts`：PEM/文件两种锚点配置、冲突 409、不可读与非法 PEM 报错。
- 命令与结果（项目 `.venv` Python；后端 pytest 在 `nexus_backend` 目录运行，带 `scripts` 的测试从仓库根运行）：
  - `pytest tests/test_h3_archive_compliance.py` → **8 passed（66.81s）**（修复初始 4 项失败后；修复内容：`AccessControl` 无参构造与 `encoded` 导入、同格式转换复用语义、锚点检查项、恢复包 manifest 目标摘要、测试断言）；
  - `pytest tests/test_h1_payroll.py -k test_http_payroll_voucher_flow` → **1 passed（26.14s）**（验证启动修复）；
  - 迁移 + 归档回归 `pytest nexus_backend/tests/test_h3_archive_compliance.py nexus_backend/tests/test_d4_voucher_archive.py nexus_backend/tests/test_migration_compatibility.py nexus_backend/tests/test_migration_structure.py nexus_backend/tests/test_qs01_migration_integrity.py nexus_backend/tests/test_release_migration_history.py nexus_backend/tests/test_ag00_migration_idempotency.py`：首次 **40 passed, 1 error**（D4 `test_red_reversal_chain_is_archived_and_v1_stays_unchanged` setup 偶发 `sqlite3.OperationalError: disk I/O error`）；单独重跑 `test_d4_voucher_archive.py` → **5 passed（54.73s）**；随后整套复核重跑 → **41 passed（120.14s）**；未修改该测试或放宽门禁；
  - 发布契约测试 `pytest nexus_backend/tests/test_release_deploy_contract.py nexus_backend/tests/test_b11_document_type_contract.py` → **24 passed（0.43s）**（读取同步后的 migration-review）；
  - `ruff check nexus_backend/app/archive nexus_backend/app/main.py nexus_backend/tests/test_h3_archive_compliance.py nexus_backend/tests/archive_pki.py` → **All checks passed!**（修复未使用 `Field` 导入后）；
  - `python scripts/check_migration_idempotency.py` → **exit 0**（351–360 等动态 DDL 提示需真实 PostgreSQL 重放；含 358_h3_archive_compliance.sql）。
- 未执行：真实 PostgreSQL 16/17 实跑（无独立实例/授权）；真实 CA/TSA；真实 PDF/A 官方验证器/OFD 官方工具；前端构建/浏览器 e2e（未改前端）。

## 7. 候选指纹与迁移复核

- 重新计算（`scripts/release_candidate.py` 的 `candidate_fingerprint()`，2026-12-16 H3 收尾；未手改回执）：HEAD `f509f5c3fc612c18c3fb94c75015d1feda962800`；source **3021 文件 / `88ea0ffc604150e7e7d5dd85b46c3e49fef3e35571110bfd235dea827827421c`**（此前同一 H3 测试结束后快照为 `b99ae391…`，因其他成员并行源码改动而变化；文档不在源清单）；migration **612 文件 / `39ebd12af88d9d77303b7ab6f68d8773ca4a8de9e7482498769ea23d29e15dd4`**（265 SQLite + 347 PostgreSQL）；`worktree_clean=false`（基线未提交，且其他成员并行存在改动）。
- `deploy/release/migration-review.json` 已同步到当前候选指纹，保持 `status: pending_postgres_apply`；新增叙述覆盖 SQLite 264 / PostgreSQL 358（H3 四表）及并行落盘的 265/359（H4 合并报表）与 266/360（H1 工资引擎），A1 旧 570 文件 PG16/17 证据仅作 stale boundary，不覆盖任何新迁移；未手改 verified 状态。
- 发布门禁仍缺：同候选真实 PG16/17 重放及 N02/N03 证据、同候选 CI、release build / recovery 证据、release plan 与人工批准、commit/push/deploy 授权。

## 8. 剩余风险与未覆盖

- 真实 PDF/A-1b 全量合规（veraPDF 等）与 OFD 官方验证/内嵌字体未实现；当前转换产物为**合成摘要页**，不是对原始单据/凭证版式文件的逐页转换，不能对外声称“原始凭证 PDF/A/OFD 正式归档件”。
- 签章/CA 仅验证外部签名与证书链，未接入真实 CA、时间戳权威服务、电子印章 SDK、证书撤销（CRL/OCSP）、可信时间戳验证（RFC 3161 解析）或签名容器（PAdES/CAdES/OFD 签章）。
- 未实现长期保存到期鉴定/销毁审批；任何清理/销毁策略须产品与法务确认，当前系统无删除入口。
- 真实 PostgreSQL 16/17 的 RLS/触发器/函数/授权与 358 动态 DDL 未在真实实例验证。
- 未 commit、未 push、未 deploy；未使用真实客户数据、生产凭据或真实模型。
