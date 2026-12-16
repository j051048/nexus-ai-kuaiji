import { readFileSync } from 'node:fs';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { StampDutyWorkbench } from './StampDutyWorkbench';
import {
  isStampDutyDate,
  isStampDutyPeriod,
  stampDutyBoundaryNotice,
  stampDutyDifferenceLabels,
  stampDutyMappingStatusLabels,
  stampDutyMoneyText,
  stampDutyQuery,
  stampDutyRateText,
  stampDutyRecordNotice,
  stampDutyRecordTypeLabels,
  stampDutyRequestStatusLabels,
  stampDutyRunStatusLabels,
  stampDutySyntheticReminder,
  stampDutyTabs,
  stampDutyVoucherNotice,
} from './stamp-duty-types';
import { ledgerSections } from './ledgers-types';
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
  company_name: '合成客运有限公司',
  permissions: {
    edit: true,
    review: true,
    export: true,
    manage: true,
    pay: false,
  },
};

describe('E6 印花税闭环类型、边界文案与工具', () => {
  it('七个分区与关键边界提示完整', () => {
    expect(stampDutyTabs.map((item) => item.id)).toEqual([
      'overview',
      'mappings',
      'contracts',
      'runs',
      'records',
      'reconciliation',
      'voucher',
    ]);
    expect(stampDutyTabs.map((item) => item.label)).toEqual([
      '闭环概览',
      '税目映射',
      '合同台账',
      '计提底稿',
      '申报缴纳登记',
      '差异比对',
      '计提凭证',
    ]);
    expect(stampDutyBoundaryNotice).toContain('不连接电子税局');
    expect(stampDutyBoundaryNotice).toContain('不代申报');
    expect(stampDutyBoundaryNotice).toContain('不生成或伪造回执');
    expect(stampDutyBoundaryNotice).toContain('模型不决定税目或税率');
    expect(stampDutyBoundaryNotice).toContain('不计算税额');
    expect(stampDutyBoundaryNotice).toContain('确定性印花税引擎');
    expect(stampDutyBoundaryNotice).toContain('独立复核');
    expect(stampDutyBoundaryNotice).toContain('不自动审批、不自动过账');
    expect(stampDutyBoundaryNotice).toContain('只追加、不覆盖');
    expect(stampDutyRecordNotice).toContain('不修改、不删除');
    expect(stampDutyRecordNotice).toContain('不校验回执真伪');
    expect(stampDutyVoucherNotice).toContain('手工凭证复核与过账链路');
    expect(stampDutyVoucherNotice).toContain('不审批、不过账');
    expect(stampDutySyntheticReminder).toContain('合成或已脱敏合同数据');
    expect(stampDutySyntheticReminder).toContain('不要录入真实客户合同');
  });

  it('标签映射完整且无缺失', () => {
    expect(stampDutyRecordTypeLabels.filing).toBe('申报回执');
    expect(stampDutyRecordTypeLabels.payment).toBe('缴款回执');
    expect(stampDutyRunStatusLabels.draft).toContain('待复核');
    expect(stampDutyRunStatusLabels.reviewed).toBe('已复核');
    expect(stampDutyRequestStatusLabels.pending).toBe('待独立复核');
    expect(stampDutyRequestStatusLabels.approved).toBe('已批准待过账');
    expect(stampDutyRequestStatusLabels.rejected).toBe('已驳回');
    expect(stampDutyRequestStatusLabels.posted).toBe('已过账');
    expect(stampDutyMappingStatusLabels.active).toBe('当前版本');
    expect(stampDutyMappingStatusLabels.superseded).toBe('已替代');
    expect(stampDutyDifferenceLabels.filing_missing).toContain('申报回执');
    expect(stampDutyDifferenceLabels.filing_amount_diff).toContain('申报金额');
    expect(stampDutyDifferenceLabels.payment_missing).toContain('缴款回执');
    expect(stampDutyDifferenceLabels.payment_amount_diff).toContain('缴款金额');
    expect(stampDutyDifferenceLabels.run_total_mismatch).toContain('复算');
    expect(stampDutyDifferenceLabels.contract_ledger_changed).toContain('合同台账');
  });

  it('查询参数跳过空值并正确编码', () => {
    expect(
      stampDutyQuery({
        book_id: 'book-1',
        status: '',
        run_id: undefined,
        period: null,
      }),
    ).toBe('book_id=book-1');
    expect(stampDutyQuery({ book_id: 'book 1', contract_type: '采购 合同' })).toBe(
      'book_id=book+1&contract_type=%E9%87%87%E8%B4%AD+%E5%90%88%E5%90%8C',
    );
  });

  it('期间、日期校验与金额税率展示确定', () => {
    expect(isStampDutyPeriod('2026-10')).toBe(true);
    expect(isStampDutyPeriod('2026-13')).toBe(false);
    expect(isStampDutyPeriod('2026-1')).toBe(false);
    expect(isStampDutyDate('2026-10-31')).toBe(true);
    expect(isStampDutyDate('2026-02-29')).toBe(false);
    expect(isStampDutyDate('2024-02-29')).toBe(true);
    expect(isStampDutyDate('2026-10-3')).toBe(false);
    expect(stampDutyMoneyText(0)).toBe('0.00');
    expect(stampDutyMoneyText(605130)).toBe('6,051.30');
    expect(stampDutyMoneyText(30)).toBe('0.30');
    expect(stampDutyMoneyText(-300)).toBe('-3.00');
    expect(stampDutyMoneyText(null)).toBe('—');
    expect(stampDutyRateText('0.03', 30)).toBe('0.03%');
    expect(stampDutyRateText('', 30)).toBe('0.3%');
    expect(stampDutyRateText('', 25)).toBe('0.25%');
  });
});

describe('E6 印花税闭环挂载与渲染', () => {
  it('单据工作台分区包含印花税闭环，且挂载 StampDutyWorkbench', () => {
    const ids = ledgerSections.map((item) => item.id);
    expect(ids).toContain('stamp-duty');
    expect(ledgerSections.find((item) => item.id === 'stamp-duty')?.label).toBe('印花税闭环');
    const hint = ledgerSections.find((item) => item.id === 'stamp-duty')?.hint ?? '';
    expect(hint).toContain('合同台账');
    expect(hint).toContain('不代申报');
    expect(hint).toContain('模型不决定税目/税率');
    const source = readFileSync(new URL('./DocumentsWorkbench.tsx', import.meta.url), 'utf8');
    expect(source).toContain("import { StampDutyWorkbench } from './StampDutyWorkbench'");
    expect(source).toContain("section === 'stamp-duty'");
    expect(source).toContain('<StampDutyWorkbench');
  });

  it('静态渲染包含分区入口、边界提示与账套选择，不出现 undefined', () => {
    const emptyHtml = renderToStaticMarkup(
      createElement(StampDutyWorkbench, {
        session,
        books: [],
        bookId: '',
        onBookChange: () => {},
      }),
    );
    expect(emptyHtml).toContain('印花税闭环');
    expect(emptyHtml).toContain('请选择账套后使用印花税闭环');
    expect(emptyHtml).toContain('不连接电子税局');
    expect(emptyHtml).not.toContain('undefined');

    const html = renderToStaticMarkup(
      createElement(StampDutyWorkbench, {
        session,
        books: [book],
        bookId: book.id,
        onBookChange: () => {},
      }),
    );
    expect(html).toContain('印花税闭环');
    expect(html).toContain('闭环概览');
    expect(html).toContain('税目映射');
    expect(html).toContain('合同台账');
    expect(html).toContain('计提底稿');
    expect(html).toContain('申报缴纳登记');
    expect(html).toContain('差异比对');
    expect(html).toContain('计提凭证');
    expect(html).toContain('合成客运有限公司');
    expect(html).toContain('2026-10');
    expect(html).toContain('不代申报');
    expect(html).toContain('模型不决定税目或税率');
    expect(html).toContain('不自动审批、不自动过账');
    expect(html).not.toContain('undefined');
  });

  it('工作台覆盖全部印花税接口且不含自动申报、直连税局或自动过账调用', () => {
    const source = readFileSync(new URL('./StampDutyWorkbench.tsx', import.meta.url), 'utf8');
    for (const path of [
      '/stamp-duty/catalog?',
      '/stamp-duty/overview?',
      '/stamp-duty/mappings?',
      '/stamp-duty/mappings/options?',
      '/stamp-duty/mappings',
      '/stamp-duty/contracts?',
      '/stamp-duty/contracts',
      '/void',
      '/stamp-duty/runs?',
      '/stamp-duty/runs',
      '/review',
      '/records',
      '/stamp-duty/records?',
      '/stamp-duty/reconciliations?',
      '/stamp-duty/reconciliations',
      '/voucher-link',
    ]) {
      expect(source).toContain(path);
    }
    // 只登记/核对，不包含直连税局、自动申报、自动缴款或自动过账的调用。
    expect(source).not.toContain('etax');
    expect(source).not.toContain('电子税局登录');
    expect(source).not.toContain('auto-declare');
    expect(source).not.toContain('auto-post');
    expect(source).not.toContain('http://');
    expect(source).not.toContain('https://');
    expect(source).toContain('独立复核');
    expect(source).toContain('幂等键');
    expect(source).toContain('不可修改或删除');
  });
});
