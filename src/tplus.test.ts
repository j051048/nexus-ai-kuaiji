import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { TplusWorkbench } from './TplusWorkbench';
import { ledgerSections, ledgerSections as sections } from './ledgers-types';
import { poolSourceLabels, poolSourceTypes } from './pool-types';
import {
  authorityBoundaryText,
  authorityLabels,
  authorityModes,
  authorityNextMode,
  authoritySwitchErrors,
  authoritySwitchNote,
  BALANCE_HEADERS,
  buildReceiptTemplate,
  centsText,
  handoffMessage,
  createBatchErrors,
  newTplusIdempotencyKey,
  newReconIdempotencyKey,
  rebuildErrors,
  RECON_DIFF_REPORT_HEADERS,
  RECON_REPORT_HEADERS,
  RECON_REPORT_SAMPLE,
  RECEIPT_HEADERS,
  receiptHeaderLine,
  receiptSubmitErrors,
  reconBoundaryNote,
  reconDiffCategoryLabels,
  reconDiffTone,
  reconFrequencies,
  reconFrequencyLabels,
  reconModeText,
  reconRunErrors,
  reconSignIndependenceNote,
  reconSignoffErrors,
  reconSourceTypeLabels,
  reconSourceTypes,
  reconTaskErrors,
  reconTaskStatusLabels,
  reconTaskTone,
  tplusBatchStatusLabels,
  tplusBatchTone,
  tplusDatasetLabels,
  tplusDatasets,
  tplusDiffTone,
  tplusExportBlockedHint,
  tplusQuery,
  tplusReceiptResultLabels,
  VOUCHER_HEADERS,
  type AuthorityView,
  type TplusBatch,
  type TplusItem,
} from './tplus-types';
import type { Book, Session } from './types';

const session: Session = {
  token: 'offline-test',
  mode: 'local',
  firm_name: '虚构共享财务中心',
  user_name: '测试用户',
  firm_id: 'firm-1',
  user_id: 'user-1',
  role: 'reviewer',
  scope_key: 'firm-1:user-1',
};

const book: Book = {
  id: 'book-1',
  name: '2026年10月账套',
  period: '2026-10',
  pending_count: 0,
  exception_count: 0,
  approved_count: 0,
  company_id: 'company-1',
  company_name: '合成租赁有限公司',
  permissions: {
    edit: true,
    review: true,
    export: true,
    manage: true,
    pay: false,
    approve_payment: false,
    voucher_prepare: false,
    voucher_review: false,
  },
};

const baseBatch: TplusBatch = {
  id: 'batch-1',
  firm_id: 'firm-1',
  company_id: 'company-1',
  book_id: 'book-1',
  period: '2026-10',
  dataset: 'vouchers',
  dataset_label: '凭证文件',
  format_version: 'tplus-standard-v1',
  idempotency_key: 'key-1',
  request_fingerprint: 'a'.repeat(64),
  current_version: 1,
  status: 'exported',
  status_label: '已导出待回执',
  content_sha256: 'b'.repeat(64),
  filename: 'tplus-vouchers-2026-10-v1.csv',
  row_count: 3,
  total_debit_cents: 12000,
  total_credit_cents: 12000,
  total_debit: '120.00',
  total_credit: '120.00',
  authority_mode: 'ours',
  authority_label: '本系统账簿',
  note: '',
  created_by: 'user-1',
  created_by_name: '测试用户',
  created_at: '2026-12-16T00:00:00+08:00',
  updated_by: 'user-1',
  updated_by_name: '测试用户',
  updated_at: '2026-12-16T00:00:00+08:00',
  version: 1,
  external_posted: false,
  posting_boundary: '导出成功不代表 T+ 已入账',
};

const voucherItems: TplusItem[] = [
  {
    id: 'item-1',
    batch_id: 'batch-1',
    batch_version: 1,
    item_key: 'voucher-1',
    row_no: 1,
    kind: 'voucher',
    reference_id: 'voucher-1',
    payload: {},
    debit_cents: 10000,
    credit_cents: 10000,
    amount_cents: 0,
    content_hash: 'c'.repeat(64),
  },
  {
    id: 'item-2',
    batch_id: 'batch-1',
    batch_version: 1,
    item_key: 'voucher-2',
    row_no: 2,
    kind: 'voucher',
    reference_id: 'voucher-2',
    payload: {},
    debit_cents: 2000,
    credit_cents: 2000,
    amount_cents: 0,
    content_hash: 'd'.repeat(64),
  },
];

const balanceItems: TplusItem[] = [
  {
    ...voucherItems[0],
    kind: 'account',
    item_key: 'account-1002',
    reference_id: 'account-1002',
    debit_cents: 5000,
    credit_cents: 0,
    amount_cents: 5000,
  },
];

const managerView: Pick<AuthorityView, 'authority' | 'can_manage'> = {
  authority: 'ours',
  can_manage: true,
};

describe('D1/D3 主账设置与 T+ 交接类型与校验', () => {
  it('分区与异常池来源包含主账设置/T+ 导出差异', () => {
    const ids = sections.map((item) => item.id);
    expect(ids).toContain('tplus');
    expect(ledgerSections.find((item) => item.id === 'tplus')?.label).toBe('主账设置与 T+ 交接');
    expect(poolSourceTypes).toContain('tplus_export');
    expect(poolSourceLabels.tplus_export).toBe('T+ 导出差异');
  });

  it('默认权威为 ours，模式与文案完整且不承诺实时双向', () => {
    expect(authorityModes).toEqual(['ours', 'external']);
    expect(authorityLabels.ours).toBe('本系统账簿');
    expect(authorityLabels.external).toBe('外部 T+ 账簿');
    expect(authorityNextMode('ours')).toBe('external');
    expect(authorityNextMode('external')).toBe('ours');
    expect(authorityBoundaryText).toContain('不承诺实时双向');
    expect(authorityBoundaryText).toContain('导出成功不等于 T+ 已入账');
    expect(authorityBoundaryText).toContain('不自动重推');
    expect(authoritySwitchNote).toContain('管理者权限');
    expect(authoritySwitchNote).toContain('不绕过独立复核');
  });

  it('切换校验：需管理者、显式确认、原因与目标不同', () => {
    expect(authoritySwitchErrors(managerView, 'external', '期初切换', true)).toEqual([]);
    expect(
      authoritySwitchErrors({ authority: 'ours', can_manage: false }, 'external', '原因', true),
    ).toHaveLength(1);
    expect(authoritySwitchErrors(managerView, 'ours', '原因', true).join('')).toContain('相同');
    expect(authoritySwitchErrors(managerView, 'external', ' ', true).join('')).toContain('原因');
    expect(authoritySwitchErrors(managerView, 'external', '原因', false).join('')).toContain(
      '禁止静默切换',
    );
  });

  it('查询串与分值格式化（不重新计算金额）', () => {
    expect(tplusQuery({ book_id: 'book-1', dataset: '', limit: 50 })).toBe(
      'book_id=book-1&limit=50',
    );
    expect(tplusQuery({ company_id: 'company-1' })).toBe('company_id=company-1');
    expect(centsText(12000)).toBe('120.00');
    expect(centsText(5)).toBe('0.05');
    expect(centsText(-2550, true)).toBe('-25.50');
    expect(centsText(0, true)).toBe('0.00');
  });

  it('导出格式表头与回执模板字段映射', () => {
    expect(VOUCHER_HEADERS).toContain('对象键');
    expect(VOUCHER_HEADERS).toContain('借方金额');
    expect(VOUCHER_HEADERS).toContain('贷方金额');
    expect(BALANCE_HEADERS).toContain('期末余额');
    expect(RECEIPT_HEADERS).toEqual([
      '批次编号',
      '批次版本',
      '内容指纹',
      '对象键',
      '外部引用',
      '借方金额',
      '贷方金额',
      '期末余额',
      '回执状态',
      '回执说明',
    ]);
    expect(receiptHeaderLine()).toBe(RECEIPT_HEADERS.join(','));

    const voucherCsv = buildReceiptTemplate(baseBatch, voucherItems);
    const voucherLines = voucherCsv.split('\n');
    expect(voucherLines[0]).toBe(RECEIPT_HEADERS.join(','));
    expect(voucherLines).toHaveLength(3);
    expect(voucherLines[1]).toContain('batch-1,1,' + 'b'.repeat(64) + ',voucher-1');
    expect(voucherLines[1].split(',').slice(4)).toEqual(Array(6).fill(''));
    expect(voucherLines[2]).toContain('voucher-2');
    expect(voucherLines[2].split(',').slice(4)).toEqual(Array(6).fill(''));

    const balanceCsv = buildReceiptTemplate(
      { ...baseBatch, dataset: 'trial_balance' },
      balanceItems,
    );
    const balanceLines = balanceCsv.split('\n');
    expect(balanceLines).toHaveLength(2);
    expect(balanceLines[1].split(',').slice(4)).toEqual(Array(6).fill(''));
    expect(receiptSubmitErrors('TP-2026', balanceCsv)).toHaveLength(1);
  });

  it('余额表交接独立于凭证批次，空模板不能当回执', () => {
    expect(handoffMessage(true, [baseBatch], 'signed-balance', null, 'trial_balance')).toContain(
      '余额表',
    );
    expect(
      receiptSubmitErrors('TP-2026', buildReceiptTemplate(baseBatch, voucherItems)),
    ).toHaveLength(1);
  });

  it('提交校验与状态映射', () => {
    expect(
      receiptSubmitErrors(
        'T+ 回执 001',
        '批次编号,批次版本,内容指纹,对象键,外部引用,借方金额,贷方金额,期末余额,回执状态,回执说明',
      ),
    ).toHaveLength(1);
    expect(
      receiptSubmitErrors('TP-2026', receiptHeaderLine() + '\nb,1,h,k,T-0038,,,10.10,成功,'),
    ).toEqual([]);
    expect(receiptSubmitErrors('', 'x')).toHaveLength(2);
    expect(rebuildErrors(' ')).toHaveLength(1);
    expect(rebuildErrors('账簿数据变化')).toEqual([]);
    expect(createBatchErrors('')).toHaveLength(1);
    expect(createBatchErrors('key-1')).toEqual([]);
    expect(newTplusIdempotencyKey()).toMatch(/^tplus-/);
    expect(tplusDatasets).toEqual(['vouchers', 'trial_balance']);
    expect(tplusDatasetLabels.vouchers).toBe('凭证文件');
    expect(tplusDatasetLabels.trial_balance).toBe('余额表');
    expect(tplusBatchStatusLabels.receipt_matched).toBe('回执逐项匹配');
    expect(tplusBatchTone('receipt_matched')).toBe('ok');
    expect(tplusBatchTone('receipt_diff')).toBe('danger');
    expect(tplusBatchTone('exported')).toBe('pending');
    expect(tplusDiffTone('matched')).toBe('ok');
    expect(tplusDiffTone('amount_diff')).toBe('danger');
    expect(tplusReceiptResultLabels.missing).toBe('回执缺失');
    expect(tplusExportBlockedHint('当前账号缺少导出权限')).toContain('当前账号缺少导出权限');
    expect(tplusExportBlockedHint('')).toContain('复核');
  });

  it('静态渲染：无账套空态与账套内工作台文案', () => {
    const emptyHtml = renderToStaticMarkup(
      createElement(TplusWorkbench, {
        session,
        books: [],
        bookId: '',
        onBookChange: () => {},
      }),
    );
    expect(emptyHtml).toContain('尚未选择账套');
    expect(emptyHtml).toContain('主账设置与 T+ 交接');

    const html = renderToStaticMarkup(
      createElement(TplusWorkbench, {
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => {},
      }),
    );
    expect(html).toContain('主账设置与 T+ 交接');
    expect(html).toContain('不承诺实时双向');
    expect(html).toContain('主账设置');
    expect(html).toContain('导出批次');
    expect(html).toContain('回执登记');
    expect(html).toContain('对外资料交接');
    expect(html).not.toMatch(/幂等|账务权威|owner\/admin/);
    expect(html).toContain('暂无主账设置');
    expect(html).toContain('合成租赁有限公司');
    expect(html).not.toContain('undefined');
  });
});

describe('D5 双轨并跑对账类型与校验', () => {
  it('对账频率/来源/状态/差异分类常量完整', () => {
    expect(reconFrequencies).toEqual(['daily', 'monthly']);
    expect(reconFrequencyLabels.daily).toBe('日核对');
    expect(reconFrequencyLabels.monthly).toBe('月度核对');
    expect(reconSourceTypes).toEqual(['tplus_report', 'opening_migration']);
    expect(reconSourceTypeLabels.tplus_report).toBe('T+ 报表导入');
    expect(reconSourceTypeLabels.opening_migration).toBe('期初迁移冻结快照');
    expect(reconTaskStatusLabels.pending).toBe('待对账');
    expect(reconTaskStatusLabels.diff).toBe('存在差异');
    expect(reconTaskStatusLabels.balanced).toContain('待独立签认');
    expect(reconTaskStatusLabels.signed).toBe('已签认');
    expect(Object.keys(reconDiffCategoryLabels)).toEqual(
      expect.arrayContaining([
        'missing_in_tplus',
        'extra_in_tplus',
        'opening_diff',
        'debit_diff',
        'credit_diff',
        'closing_diff',
      ]),
    );
    expect(reconBoundaryNote).toContain('只读');
    expect(reconBoundaryNote).toContain('不写凭证');
    expect(reconBoundaryNote).toContain('不自动抹平差异');
    expect(reconBoundaryNote).toContain('不伪造 T+ 回执或签认');
    expect(reconBoundaryNote).toContain('停用 T+ 记账');
    expect(reconSignIndependenceNote).toContain('独立复核人');
  });

  it('报表表头与差异报告表头、示例数据', () => {
    expect(RECON_REPORT_HEADERS).toEqual([
      '科目编码',
      '科目名称',
      '期初余额',
      '借方发生额',
      '贷方发生额',
      '期末余额',
    ]);
    expect(RECON_DIFF_REPORT_HEADERS).toContain('差异类别');
    expect(RECON_DIFF_REPORT_HEADERS).toContain('追溯凭证');
    expect(RECON_REPORT_SAMPLE.split(/\r?\n/)[0]).toBe(RECON_REPORT_HEADERS.join(','));
    expect(RECON_REPORT_SAMPLE).toContain('1002');
  });

  it('任务/运行/签认校验与状态色调', () => {
    expect(reconTaskErrors('monthly', '', 'tplus_report')).toEqual([]);
    expect(reconTaskErrors('daily', '2026-10-31', 'opening_migration')).toEqual([]);
    expect(reconTaskErrors('daily', '2026/10/31', 'tplus_report').join('')).toContain('YYYY-MM-DD');
    expect(reconTaskErrors('weekly' as never, '', 'tplus_report')).toHaveLength(1);
    expect(reconRunErrors(' ')).toHaveLength(1);
    expect(reconRunErrors('run-1')).toEqual([]);
    expect(reconSignoffErrors('已核对', true)).toEqual([]);
    expect(reconSignoffErrors('', false)).toHaveLength(2);
    expect(reconSignoffErrors('已核对', false).join('')).toContain('禁止静默签认');
    expect(reconSignoffErrors('已核对', false).join('')).toContain('伪造签认');
    expect(newReconIdempotencyKey()).toMatch(/^recon-/);
    expect(reconTaskTone('signed')).toBe('ok');
    expect(reconTaskTone('balanced')).toBe('ok');
    expect(reconTaskTone('diff')).toBe('danger');
    expect(reconTaskTone('pending')).toBe('pending');
    expect(reconTaskTone('unknown')).toBe('muted');
    expect(reconModeText('signed')).toBe('已签认');
    expect(reconDiffTone(true)).toBe('danger');
    expect(reconDiffTone(false)).toBe('pending');
  });

  it('静态渲染包含双轨对账分区入口与边界文案', () => {
    const html = renderToStaticMarkup(
      createElement(TplusWorkbench, {
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => {},
      }),
    );
    expect(html).toContain('双轨对账');
    expect(html).toContain('导出批次');
    expect(html).toContain('回执登记');
    expect(html).toContain('对外资料交接');
    expect(html).not.toMatch(/幂等|账务权威|owner\/admin/);
    expect(html).toContain('不承诺实时双向');
  });
});
