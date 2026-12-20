import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { FilingList, TaxFilingRecords } from './TaxFilingRecords';
import { formatYuan, parseFilings, type TaxFiling } from './tax-filings';
import type { Session } from './types';

const session = {} as Session;

const row: TaxFiling = {
  id: 'fil_1',
  period: '2026-10',
  kind: 'vat',
  kind_label: '增值税',
  status: 'paid',
  status_label: '已缴款',
  external_ref: 'SB2026100001',
  occurred_at: '2026-11-10',
  amount_cents: 3000,
  evidence_note: '电子税务局回执已归档',
  entry_kind: 'registration',
  supersedes_id: null,
  correction_reason: '',
  workpaper_version: 2,
  workpaper_status: 'reviewed',
  amount_check: 'match',
  current: true,
  attachment: {
    id: 'att_1',
    filename: '回执.pdf',
    sha256: 'a'.repeat(64),
    size_bytes: 1024,
  },
};

describe('filing records', () => {
  it('rejects an unreadable list rather than reporting no filings', () => {
    expect(parseFilings({ filings: [] })).toEqual([]);
    for (const raw of [
      null,
      {},
      { filings: null },
      { filings: [{ status: 'approved', external_ref: 'x' }] },
      { filings: [row, null] },
      { filings: [{ ...row, current: undefined }] },
      { filings: [{ ...row, id: '' }] },
      { filings: [{ ...row, amount_cents: undefined }] },
      { filings: [{ ...row, attachment: {} }] },
      { filings: [{ ...row, entry_kind: 'unrecognized' }] },
    ])
      expect(() => parseFilings(raw)).toThrow();
    const rows = parseFilings({ filings: [row] });
    expect(rows).toHaveLength(1);
    expect(rows[0].status).toBe('paid');
  });

  it('formats cents as yuan without rounding drift', () => {
    expect(formatYuan(3000)).toBe('30.00');
    expect(formatYuan(0)).toBe('0.00');
  });

  it('rejects responses from another book or period, even if the list is empty', () => {
    const response = { book_id: 'b', period: row.period, filings: [row] };
    expect(parseFilings(response, 'b', row.period)).toEqual([row]);
    expect(() => parseFilings({ ...response, filings: [] }, 'other', row.period)).toThrow();
    expect(() => parseFilings(response, 'b', '2026-11')).toThrow();
    expect(() => parseFilings({ ...response, period: '2026-11' }, 'b', '2026-11')).toThrow();
  });

  it('shows neither empty nor a registration action before a successful read', () => {
    const loading = renderToStaticMarkup(
      createElement(TaxFilingRecords, {
        session,
        bookId: 'b',
        period: row.period,
        canRegister: true,
      }),
    );
    expect(loading).toContain('正在读取办理记录');
    expect(loading).not.toMatch(/未申报|尚未登记|<form/);
  });

  it('reports blocked sources accurately and never offers read-only users a mutation', () => {
    const html = renderToStaticMarkup(
      createElement(FilingList, {
        rows: [{ ...row, attachment: null }],
        session,
        readiness: {
          period: row.period,
          supported: false,
          blocked_reason: '存在未映射科目',
          external_result: 'registered',
          kinds: [
            {
              kind: 'vat',
              label: '增值税',
              readiness: 'blocked',
              reason: '存在未映射科目',
              next_action: '核对科目',
              current: false,
              reviewed: false,
              workpaper_version: null,
            },
          ],
        },
      }),
    );
    expect(html).toContain('当前底稿无法核验');
    expect(html).not.toMatch(/底稿版本已变化|更正此回执|作废此回执|补传原件/);
  });

  it('renders local registration evidence without inferring the external result', () => {
    expect(renderToStaticMarkup(createElement(FilingList, { rows: [], session }))).toContain(
      '本系统尚未登记外部办理结果',
    );
    expect(renderToStaticMarkup(createElement(FilingList, { rows: [], session }))).not.toContain(
      '未申报',
    );
    const html = renderToStaticMarkup(createElement(FilingList, { rows: [row], session }));
    expect(html).toContain('增值税 · 已缴款');
    expect(html).toContain('SB2026100001');
    expect(html).toContain('30.00 元');
  });
});
