import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import {
  CloseEvidenceRows,
  FrozenCloseReport,
  ReportExportControl,
  downloadStillValid,
} from './FormalClosePanel';
import { parseReportRows } from './formal-close-types';
import type { ReportRow } from './formal-close-types';
describe('formal close evidence display', () => {
  it('distinguishes statement balance, ledger balance and unmatched evidence instead of suggesting zero difference passed', () => {
    const html = renderToStaticMarkup(
      createElement(CloseEvidenceRows, {
        value: {
          rows: [
            {
              account_id: 'bank-a',
              name: '银行一',
              passed: false,
              difference_cents: 0,
              book_difference_cents: 500,
              opening_book_difference_cents: -300,
              unmatched_count: 1,
              coverage_state: 'pending_review',
            },
          ],
        },
      }),
    );
    expect(html).toContain('流水差额');
    expect(html).toContain('账面期末差额');
    expect(html).toContain('期初账面差额');
    expect(html).toContain('未匹配流水');
    expect(html).toContain('待独立核验');
  });
  it('renders the frozen three statements and checks for the selected version before independent review', () => {
    const content = {
      balance_sheet: {
        assets: 973190,
        liabilities: 1000000,
        equity: -26810,
        unclosed_profit: 0,
        items: [{ account_id: 'bank', code: '1002', name: '银行存款', amount_cents: 973190 }],
      },
      profit_statement: { revenue_cents: 0, expense_cents: 26810, profit_cents: -26810, items: [] },
      cash_flow: {
        opening_cash_cents: 1000000,
        closing_cash_cents: 973190,
        net_change_cents: -26810,
        operating_cents: -26810,
        investing_cents: 0,
        financing_cents: 0,
        unclassified_cents: 0,
      },
      checks: { balance_sheet_passed: true, profit_statement_passed: true, cash_flow_passed: true },
    };
    const [report] = parseReportRows(
      {
        reports: [
          {
            id: 'r',
            book_id: 'b',
            period: '2026-09',
            version: 3,
            created_by: 'maker',
            status: 'validated',
            content_hash: 'a'.repeat(64),
            content_json: JSON.stringify(content),
          },
        ],
      },
      { bookId: 'b', period: '2026-09' },
    );
    const html = renderToStaticMarkup(createElement(FrozenCloseReport, { report }));
    for (const [statement, title] of Object.entries({
      balance: '资产负债表',
      profit: '利润表',
      cash: '现金流量表',
    })) {
      const focused = renderToStaticMarkup(createElement(FrozenCloseReport, { report, statement }));
      expect(focused.match(/<section aria-label="([^"]+)"/)?.[1]).toBe(title);
      for (const other of ['资产负债表', '利润表', '现金流量表']) expect(focused).toContain(other);
    }
    for (const text of [
      '报表 V3',
      '资产负债表',
      '利润表',
      '现金流量表',
      '银行存款',
      '9,731.90',
      '10,000.00',
      '268.10',
      '勾稽通过',
    ])
      expect(html).toContain(text);
  });
});

describe('published report excel entry', () => {
  const content = {
    balance_sheet: { assets: 100, liabilities: 0, equity: 100, unclosed_profit: 0, items: [] },
    profit_statement: { revenue_cents: 0, expense_cents: 0, profit_cents: 0, items: [] },
    cash_flow: {
      opening_cash_cents: 0,
      closing_cash_cents: 100,
      net_change_cents: 100,
      operating_cents: 100,
      investing_cents: 0,
      financing_cents: 0,
      unclassified_cents: 0,
    },
    checks: { balance_sheet_passed: true, profit_statement_passed: true, cash_flow_passed: true },
  };
  function row(canExport: boolean) {
    const [report] = parseReportRows(
      {
        reports: [
          {
            id: 'r1',
            book_id: 'b1',
            period: '2026-10',
            version: 2,
            created_by: 'maker',
            status: 'published',
            can_export: canExport,
            content_hash: 'b'.repeat(64),
            content_json: JSON.stringify(content),
          },
        ],
      },
      { bookId: 'b1', period: '2026-10' },
    );
    return report;
  }
  it('offers a clearly labelled download only when the server grants export', () => {
    const html = renderToStaticMarkup(
      createElement(ReportExportControl, {
        report: row(true),
        canExport: true,
        busy: false,
        downloading: false,
        onDownload() {},
      }),
    );
    expect(html).toContain('下载 Excel（已发布快照）');
    expect(html).not.toContain('disabled');
  });
  it('keeps the report readable but refuses a fake download for a viewer', () => {
    const html = renderToStaticMarkup(
      createElement(ReportExportControl, {
        report: row(false),
        canExport: false,
        busy: false,
        downloading: false,
        onDownload() {},
      }),
    );
    expect(html).toContain('下载 Excel（已发布快照）');
    expect(html).toMatch(/disabled=""/);
    expect(html).toContain('下载 Excel 需要本账套的导出权限');
  });
  it('renders nothing before publication', () => {
    const draft = { ...row(true), status: 'validated' } as ReturnType<typeof row>;
    const html = renderToStaticMarkup(
      createElement(ReportExportControl, {
        report: draft,
        canExport: true,
        busy: false,
        downloading: false,
        onDownload() {},
      }),
    );
    expect(html).toBe('');
  });
});

describe('published report download scope', () => {
  function currentReport(overrides: Partial<ReportRow> = {}): ReportRow {
    return {
      id: 'r1',
      version: 2,
      status: 'published',
      can_export: true,
      ...overrides,
    } as ReportRow;
  }
  const reports = [currentReport()];
  const scope = { bookId: 'b1', period: '2026-10', reportId: 'r1', version: 2 };
  it('allows the download while the same book, period and version are still current', () => {
    expect(downloadStillValid(scope, 'b1', '2026-10', reports)).toBe(true);
  });
  it('cancels the download after switching to another book', () => {
    expect(downloadStillValid(scope, 'b2', '2026-10', reports)).toBe(false);
  });
  it('cancels the download after switching to another period', () => {
    expect(downloadStillValid(scope, 'b1', '2026-11', reports)).toBe(false);
  });
  it('cancels the download when the report was regenerated meanwhile', () => {
    const replaced = [currentReport({ version: 3 })];
    expect(downloadStillValid(scope, 'b1', '2026-10', replaced)).toBe(false);
  });
  it('cancels the download when the report is no longer published', () => {
    const draft = [currentReport({ status: 'validated' })];
    expect(downloadStillValid(scope, 'b1', '2026-10', draft)).toBe(false);
  });
  it('cancels the download when export permission was revoked meanwhile', () => {
    const revoked = [currentReport({ can_export: false })];
    expect(downloadStillValid(scope, 'b1', '2026-10', revoked)).toBe(false);
  });
  it('cancels the download when the report disappeared', () => {
    expect(downloadStillValid(scope, 'b1', '2026-10', [])).toBe(false);
  });
});
