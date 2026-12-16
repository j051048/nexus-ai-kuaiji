import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import {
  CloseCockpit,
  cockpitNodeDestination,
  cockpitNodeSummary,
  type CockpitData,
  type CockpitNode,
} from './CloseCockpit';
import { MonthlyClientWorkbench } from './MonthlyClientWorkbench';
import type { Session } from './types';

const monthly = vi.hoisted(() => ({ data: null as CockpitData | null }));
vi.mock('./useMonthlyData', () => ({
  useMonthlyData: () => ({
    data: monthly.data,
    loading: false,
    error: '',
    revoked: false,
    load: () => {},
  }),
}));

const session: Session = {
  mode: 'local',
  token: 'offline',
  user_id: 'u',
  user_name: '虚构财务',
  firm_id: 'f',
  firm_name: '虚构所',
  scope_key: 'offline-scope',
  role: 'owner',
};

function node(key: string, counts: Record<string, unknown> = {}): CockpitNode {
  return {
    key,
    label: `${key}节点`,
    status: 'in_progress',
    counts,
    destination: {
      view: 'accounting',
      companyId: 'company-1',
      bookId: 'book-1',
      period: '2026-10',
    },
  };
}

const data: CockpitData = {
  period: '2026-10',
  today: '2026-11-05',
  status: 'all',
  company_id: null,
  companies: [{ company_id: 'company-1', company_name: '虚构客户' }],
  items: [
    {
      book_id: 'book-1',
      book_name: '虚构账套',
      company_id: 'company-1',
      company_name: '虚构客户',
      period: '2026-10',
      period_status: 'open',
      status: 'in_progress',
      nodes: [
        node('income', { total: 2, draft: 1, submitted: 1 }),
        node('receipt', { total: 1, approved: 1 }),
        node('arrears', { total: 0 }),
        node('payment', { total: 0 }),
        node('accrual', { total: 0 }),
        node('voucher', {
          expected_generation: 2,
          posted_generation: 1,
          expected_reversal: 0,
          posted_reversal: 0,
          pending: 1,
        }),
        node('archive', { packages: 1, latest_version: 2, acknowledged: false }),
        node('report', { total: 3, draft: 2, published: 1 }),
        node('tax', {
          workpaper_status: 'reviewed',
          workpaper_version: 1,
          vat: 'filed',
          surtax: 'not_filed',
        }),
      ],
      overdue: { cases: 1, materials: 2, total: 3 },
      exceptions: { open_pool: 1, document_records: 4 },
    },
  ],
  summary: {
    books: 1,
    complete: 0,
    in_progress: 1,
    not_started: 0,
    blocked: 0,
    overdue: 1,
    exceptions: 1,
    document_exceptions: 4,
  },
  updated_at: '2026-11-05T10:00:00Z',
};

describe('CloseCockpit', () => {
  it('summarizes real node counts without inventing progress', () => {
    expect(cockpitNodeSummary(node('income', { total: 2, draft: 1, submitted: 1 }))).toBe(
      '单据 2 张：草稿 1 / 待复核 1',
    );
    expect(cockpitNodeSummary(node('income', { total: 0 }))).toBe('本月暂无单据');
    expect(
      cockpitNodeSummary(
        node('voucher', {
          expected_generation: 2,
          posted_generation: 1,
          expected_reversal: 0,
          posted_reversal: 0,
          pending: 1,
        }),
      ),
    ).toBe('应生成 2 张 / 已入账 1 张；应红冲 0 张 / 已红冲 0 张；待复核 1 张');
    expect(
      cockpitNodeSummary(node('archive', { packages: 1, latest_version: 2, acknowledged: false })),
    ).toBe('交付包 1 个，最新 v2，待签收');
    expect(cockpitNodeSummary(node('archive', { packages: 0 }))).toBe('尚未生成交付归档包');
    expect(cockpitNodeSummary(node('report', { total: 3, draft: 2, published: 1 }))).toBe(
      '报表 3 次：草稿 2 / 已发布 1',
    );
    expect(
      cockpitNodeSummary(
        node('tax', {
          workpaper_status: 'draft',
          workpaper_version: 3,
          vat: 'filed',
          surtax: 'paid',
        }),
      ),
    ).toBe('底稿 待复核 v3；增值税 已申报；附加税费 已缴款');
  });

  it('maps cockpit destinations to real workspace views and rejects unknown jumps', () => {
    expect(
      cockpitNodeDestination({
        ...node('income'),
        destination: {
          view: 'documents',
          bookId: 'book-1',
          companyId: 'company-1',
          period: '2026-10',
          documentType: 'income_confirmation',
        },
      }),
    ).toEqual({
      view: 'documents',
      bookId: 'book-1',
      companyId: 'company-1',
      period: '2026-10',
      documentType: 'income_confirmation',
    });
    expect(
      cockpitNodeDestination({
        ...node('arrears'),
        destination: {
          view: 'documents',
          bookId: 'book-1',
          companyId: 'company-1',
          period: '2026-10',
          documentType: 'arrears_settlement',
        },
      }),
    ).toMatchObject({ view: 'documents', documentType: 'arrears_settlement' });
    expect(
      cockpitNodeDestination({
        ...node('payment'),
        destination: {
          view: 'documents',
          bookId: 'book-1',
          companyId: 'company-1',
          period: '2026-10',
          documentType: 'payment_ledger',
        },
      }),
    ).toMatchObject({ view: 'documents', documentType: 'payment_ledger' });
    expect(
      cockpitNodeDestination({
        ...node('tax'),
        destination: {
          view: 'delivery',
          bookId: 'book-1',
          companyId: 'company-1',
          period: '2026-10',
          section: 'tax',
        },
      }),
    ).toEqual({
      view: 'delivery',
      bookId: 'book-1',
      companyId: 'company-1',
      period: '2026-10',
      section: 'tax',
    });
    expect(
      cockpitNodeDestination({
        ...node('income'),
        destination: {
          view: 'documents',
          bookId: 'book-1',
          companyId: 'company-1',
          period: '2026-10',
          documentType: 'invented_type',
        },
      }),
    ).toBeNull();
    expect(cockpitNodeDestination({ ...node('income'), destination: null })).toBeNull();
  });

  it('renders the read-only cockpit with filter controls and jump buttons', () => {
    monthly.data = data;
    const view = renderToStaticMarkup(
      createElement(CloseCockpit, {
        session,
        period: '2026-10',
        onPeriodChange: () => {},
        onOpen: () => {},
      }),
    );
    expect(view).toContain('月结驾驶舱');
    expect(view).toContain('2026-10 月结进度 · 全部公司');
    expect(view).toContain('只读汇总');
    expect(view).toContain('驾驶舱公司筛选');
    expect(view).toContain('驾驶舱期间');
    expect(view).toContain('驾驶舱状态筛选');
    expect(view).toContain('虚构客户');
    expect(view).toContain('账套');
    expect(view).toContain('逾期事项 1 项');
    expect(view).toContain('逾期必交资料 2 项');
    expect(view).toContain('未解决异常 1 项');
    expect(view).toContain('本月单据异常登记 4 条');
    expect(view).toContain('单据 2 张：草稿 1 / 待复核 1');
    expect(view).toContain('交付包 1 个，最新 v2，待签收');
    expect(view).toContain('底稿 已复核 v1；增值税 已申报；附加税费 未登记');
    expect(view).toContain('打开对应工作台');
    expect(view).not.toContain('发明进度');
  });

  it('shows an empty state when no book is visible', () => {
    monthly.data = {
      ...data,
      items: [],
      summary: { ...data.summary, books: 0, in_progress: 0 },
    };
    const view = renderToStaticMarkup(
      createElement(CloseCockpit, {
        session,
        period: '2026-10',
        onPeriodChange: () => {},
        onOpen: () => {},
      }),
    );
    expect(view).toContain('当前条件下没有可汇总的账套。');
  });

  it('is reachable as the fourth monthly view and stays read-only', () => {
    monthly.data = data;
    const view = renderToStaticMarkup(
      createElement(
        MemoryRouter,
        null,
        createElement(MonthlyClientWorkbench, {
          session,
          period: '2026-10',
          onPeriodChange: () => {},
          onOpen: () => {},
          view: 'cockpit',
        }),
      ),
    );
    expect(view).toContain('月结驾驶舱');
    expect(view).toContain('aria-pressed="true"');
    expect(view).toContain('2026-10 月结进度');
    expect(view).toContain('打开对应工作台');
  });
});
