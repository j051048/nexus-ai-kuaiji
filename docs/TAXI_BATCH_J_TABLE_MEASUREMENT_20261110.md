<!-- doc-status: historical -->
> **文档状态：历史快照（非现行口径）。** 本文是阶段工作记录或历史快照，其中的时间、测试数字、候选、旧角色/旧术语、功能与发布判断仅作沿革证据，不代表当前实现。当前口径：[当前状态索引](CURRENT_STATUS.md) · [术语与核心概念](TERMINOLOGY_AND_CONCEPTS.md) · [共享中心使用说明书](SHARED_CENTER_USER_MANUAL.md)。

# 批次 J 表格与原件对照测量

## 固定任务与数据

- 浏览器：Playwright Chromium（项目默认），桌面 1280×720、手机 390×844。
- 数据：合成 516 行（258 个借贷对），金额合计 25,800.00；每对 2202 借 100 / 1002 贷 100。
- 入口：`/workspace/review?review_book=…&review_draft=…`，独立复核身份。
- 测量动作：首屏打开、翻页、定位第 516 行、打开原件面板、独立复核。

## 结果

| 指标 | 结果 |
|---|---|
| 首屏渲染行数 | 50 行（`第 1–50 行 / 共 516 行`） |
| 总页数 | 11 页 |
| 定位第 516 行 | 跳至第 11 页，显示 `第 501–516 行 / 共 516 行`，最后一行含 516 |
| 桌面抽屉宽度 | 1280 视口下约 1200px，原件与分录左右并排 |
| 手机布局 | 390 视口下原件与分录上下堆叠，无横向溢出 |
| 浏览器用例耗时 | 1280 4.0s、390 3.7s（含登录、导入、生成 258 对、复核） |
| 独立复核 | 复核后显示“已审核，待导出”，未出现自动导出或自动过账 |

## 解释与边界

- 本测量证明“分页 + 绝对行号 + 宽屏并排 + 手机堆叠”在 516 行合成数据上可用，不证明 500 家企业或生产容量。
- 未测量 575/1001 行在浏览器中的内存/输入延迟；服务层 1001 行对由 `test_large_voucher.py` 覆盖。
- 未测量真实原件图片/PDF 大文件下载；本夹具原件仅为合成文字引用。
- 未做列宽拖拽、个人密度保存的全链路测量；`InlineReviewDrawer` 目前仅自动宽屏/窄屏切换。

## 证据路径

- 断言：`e2e/tax05-large-voucher.spec.ts`
- 截图：`tmp_test/tax05-large-voucher-1280.png`、`-390.png`、`tmp_test/tax05-pager-1280.png`、`tax05-pager-390.png`
- 命令：`npx playwright test --config playwright.tax05.config.ts`
- 最近结果：2 passed/19.0s。

## 行距偏好（2026-11-12）

- `JournalEntryGrid` 提供“紧凑行距/舒适行距”切换，值写入 `localStorage['journal-grid-density']`。
- 516 行用例在 1280/390 断言 `density-compact`、`density-comfortable` 与存储值，2 passed/19.3s。

## 列宽偏好（2026-11-12）

- 三档：标准 / 宽科目 / 宽金额，写入 `localStorage['journal-grid-width']`。
- 516 行用例在 1280/390 断言 `width-account` 与存储值，2 passed/15.7s。
- 未实现自由拖拽。
