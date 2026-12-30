import { describe, it, expect } from 'vitest';
import { receiptFocus, matchedLines, verifiedReceipt } from './writeoff-helpers';
import type { WriteoffReceipt } from './writeoff-types';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { ConnectorCorrectionFields, ConnectorSourceFields } from './ConnectorsWorkbench';
import { poolSourceAction, poolTraceSummary, type PoolTrace } from './pool-types';

describe('异常来源定位', () => {
  it('代付同时有流水和回单时按异常回单核对，不能跳错单位', () => {
    const issue = {
      trace_type: 'writeoff',
      issue_kind: 'proxy_review',
      file_id: 'f',
      exception_id: 'x',
      receipt_id: 'r',
      line_id: 'l',
      label: '',
      available: true,
      book_id: 'b',
    } as const;
    expect(receiptFocus(issue, 'b')).toEqual({ tab: 'receipts', proof: 'r' });
    expect(receiptFocus(issue, 'other')).toBeNull();
    expect(poolSourceAction(issue, 'b')?.text).toBe('查看代付依据');
    expect(poolSourceAction(issue, 'other')).toBeNull();
    expect(poolSourceAction({ ...issue, issue_kind: 'ambiguous_receipt' }, 'b')?.text).toBe(
      '核对候选流水',
    );
  });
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

it('只展开前三项，资料冲突时停办，不能隐藏其余候选或自动选中', () => {
  const candidates = [1, 2, 3, 4].map((n) => ({ line_id: String(n) }));
  const receipt = { candidates, candidate_count: 4 } as WriteoffReceipt;
  expect(matchedLines(receipt, false)).toEqual(candidates.slice(0, 3));
  expect(matchedLines(receipt, true)).toEqual(candidates);
  expect(matchedLines({ ...receipt, candidate_count: 5 }, true)).toBeNull();
  expect(
    matchedLines(
      { ...receipt, candidates: [...receipt.candidates.slice(1), receipt.candidates[1]] },
      true,
    ),
  ).toBeNull();
  expect(matchedLines({ ...receipt, candidate_count: 0, candidates: [] }, false)).toEqual([]);
});

it('待办核对必须匹配服务端最新回单、异常类型及原始文件，已办理时停止', () => {
  const source = {
    trace_type: 'writeoff',
    label: '',
    available: true,
    book_id: 'b',
    exception_id: 'x',
    receipt_id: 'r',
    issue_kind: 'ambiguous_receipt',
    pool_version: 2,
    file_id: 'f',
  } as const;
  const row = { id: 'r', book_id: 'b', state: 'ambiguous' } as WriteoffReceipt;
  const issue = {
    id: 'x',
    book_id: 'b',
    source_id: 'f',
    pool_version: 2,
    pool_status: 'open',
    kind: 'ambiguous_receipt',
    detail: { receipt_id: 'r' },
  };
  expect(verifiedReceipt(source, 'b', [row], [issue])).toBe(row);
  expect(verifiedReceipt(source, 'b', [{ ...row, state: 'matched' }], [issue])).toBeNull();
  expect(
    verifiedReceipt(source, 'b', [row], [{ ...issue, detail: { receipt_id: 'r2' } }]),
  ).toBeNull();
  expect(verifiedReceipt(source, 'b', [row], [{ ...issue, kind: 'proxy_review' }])).toBeNull();
  expect(verifiedReceipt(source, 'b', [row], [{ ...issue, source_id: 'other' }])).toBeNull();
  expect(verifiedReceipt(source, 'b', [row], [{ ...issue, pool_version: 3 }])).toBeNull();
  expect(verifiedReceipt(source, 'b', [row], [{ ...issue, pool_status: 'resolved' }])).toBeNull();
  expect(verifiedReceipt(source, 'other', [row], [issue])).toBeNull();
});
