import { describe, it, expect } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { ConnectorCorrectionFields, ConnectorSourceFields } from './ConnectorsWorkbench';
import { poolSourceAction, poolTraceSummary, type PoolTrace } from './pool-types';

describe('异常来源定位', () => {
  it('renders the original import row under Chinese headings instead of raw transport fields', () => {
    const html = renderToStaticMarkup(
      createElement(ConnectorSourceFields, {
        fields: [
          {
            field: 'invoice_number',
            label: '发票号码',
            required: true,
            default_header: '发票号码',
          },
        ],
        raw: { invoice_number: 'T61-test', unmapped: '无关字段内容' },
      }),
    );
    expect(html).toContain('发票号码');
    expect(html).toContain('T61-test');
    expect(html).not.toContain('invoice_number');
    expect(html).not.toContain('无关字段内容');
  });
  it('lets the accountant correct template fields by name, without typing JSON', () => {
    const html = renderToStaticMarkup(
      createElement(ConnectorCorrectionFields, {
        fields: [
          { field: 'amount', label: '金额', required: true, default_header: '金额' },
          {
            field: 'invoice_number',
            label: '发票号码',
            required: true,
            default_header: '发票号码',
          },
        ],
        value: JSON.stringify({ amount: 'abc', extra: '没有映射的隐藏字段' }),
        onChange: () => {},
      }),
    );
    expect(html).toContain('更正金额');
    expect(html).toContain('value="abc"');
    expect(html).toContain('更正发票号码');
    expect(html).not.toContain('隐藏字段');
  });
  const row: PoolTrace = {
    trace_type: 'connector_error',
    label: '导入错误',
    available: true,
    book_id: 'b',
    row_number: 5,
    error_id: 'err',
    import_id: 'i',
    channel: 'bank_statement',
  };
  it('only opens verified source locators in the active book', () => {
    expect(poolSourceAction(row, 'b')).toEqual({ text: '核对导入错误行', owner: '出纳' });
    expect(poolTraceSummary(row)).toContain('第 5 行');
    expect(poolSourceAction({ ...row, available: false }, 'b')).toBeNull();
    expect(poolSourceAction(row, 'other')).toBeNull();
    expect(poolSourceAction({ ...row, error_id: undefined }, 'b')).toBeNull();
    expect(
      poolSourceAction(
        {
          trace_type: 'manual',
          label: '人工',
          available: true,
          source_ref: 'https://other.invalid/',
        },
        'b',
      ),
    ).toEqual({ text: '补充处理依据', owner: '经办人' });
  });
  it('shows exact receipt version and result, including missing rows', () => {
    const t: PoolTrace = {
      trace_type: 'tplus_export',
      available: true,
      label: 'T+',
      book_id: 'b',
      batch_id: 'a',
      receipt_id: 'r',
      batch_version: 2,
      item_key: '记-1',
      result_label: '回执缺失',
    };
    expect(poolTraceSummary(t)).toContain('记-1');
    expect(poolTraceSummary(t)).toContain('第 2 版');
    expect(poolTraceSummary(t)).toContain('回执缺失');
    expect(poolSourceAction(t, 'b')?.owner).toBe('交付归档');
    expect(poolSourceAction({ ...t, receipt_id: undefined }, 'b')).toBeNull();
  });
  it('uses dedicated, scope-bound actions for other high-frequency cases', () => {
    for (const source of [
      { trace_type: 'intelligence', event_id: 'e' },
      { trace_type: 'case', case_id: 'c' },
      { trace_type: 'writeoff', file_id: 'f', exception_id: 'x' },
      { trace_type: 'automation', suggestion_id: 's' },
      { trace_type: 'connector_record', record_id: 'r', import_id: 'i' },
    ] as const) {
      const t = { ...source, label: '', available: true, book_id: 'b' };
      expect(poolSourceAction(t, 'b')?.owner).toBeTruthy();
      expect(poolSourceAction(t, 'other')).toBeNull();
    }
  });
});
