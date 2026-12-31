import { measuredRate } from './efficiency-helpers';
import { parseEfficiencyPortfolio } from './efficiency-portfolio-contract';
import type { EfficiencyPortfolioPage } from './EfficiencyPortfolio';

export const roles = {
  accounting: ['核算会计', '凭证草稿', '待审核'],
  cashier: ['出纳', '付款台账', '待制单或异常'],
  tax: ['税务会计', '最新底稿', '待复核'],
  supervisor: ['财务主管', '提交单据', '待审批'],
  archive: ['档案员', '最新月包', '待归档'],
} as const;
export const roleKeys = Object.keys(roles) as (keyof typeof roles)[];
const measures = ['automated_handling', 'first_pass', 'manual_change', 'rejection'] as const;

type Stats = {
  roles: Record<keyof typeof roles, { volume: number; pending: number }>;
  automation: Record<(typeof measures)[number] | 'submitted', number>;
  pending: number;
  overdue: number;
};
type Company = EfficiencyPortfolioPage['items'][number];
export type WorkloadCompany = Omit<Company, 'books'> &
  Stats & {
    as_of: string;
    books: (Company['books'][number] & Stats)[];
  };
type RoleSample = {
  operators: number;
  sample_books: number;
  active_ms: number | null;
  wait_ms: number | null;
  credited_seconds: number | null;
  offline_minutes: number | null;
};
type RoleMeasurement = Record<keyof typeof roles | 'unassigned' | 'total', RoleSample>;
export type Page = Omit<EfficiencyPortfolioPage, 'items'> & {
  items: (WorkloadCompany & { role_measurement?: RoleMeasurement })[];
  role_measurement?: RoleMeasurement;
};

const timeKeys = ['active_ms', 'wait_ms', 'credited_seconds', 'offline_minutes'] as const;
const sampleKeys = [...roleKeys, 'unassigned' as const];

// An unmeasured interval stays null. A sampled interval may legitimately be zero.
function sumTimes(values: (number | null)[]) {
  const measured = values.filter((v): v is number => v !== null);
  return measured.length ? measured.reduce((a, b) => a + b, 0) : null;
}

function verifyMeasurements(page: Page, fail: () => never) {
  const all = page.role_measurement;
  if (all === undefined && page.items.every((item) => item.role_measurement === undefined)) return;
  if (!all) return fail();
  function verify(stats: RoleMeasurement, bookCount: number) {
    const valid = (value: number) => Number.isSafeInteger(value) && value >= 0;
    for (const key of [...sampleKeys, 'total' as const]) {
      const sample = stats[key];
      if (
        !sample ||
        !valid(sample.operators) ||
        !valid(sample.sample_books) ||
        sample.sample_books > bookCount ||
        !timeKeys.every((k) => sample[k] === null || valid(sample[k]))
      )
        fail();
      const worked = !!(sample.active_ms || sample.credited_seconds || sample.offline_minutes);
      if (worked !== !!sample.operators || worked !== !!sample.sample_books) fail();
    }
    for (const key of timeKeys) {
      if (stats.total[key] !== sumTimes(sampleKeys.map((role) => stats[role][key]))) fail();
    }
    for (const key of ['operators', 'sample_books'] as const) {
      const parts = sampleKeys.map((role) => stats[role][key]);
      if (
        parts.some((n) => n > stats.total[key]) ||
        stats.total[key] > parts.reduce((a, b) => a + b, 0)
      )
        fail();
    }
  }
  for (const item of page.items) {
    const stats = item.role_measurement;
    if (!stats) return fail();
    verify(stats, item.books.length);
    for (const key of timeKeys) {
      const source =
        key === 'credited_seconds' ? item.credited_seconds : (item.observed?.[key] ?? null);
      if (stats.total[key] !== source) fail();
    }
  }
  verify(
    all,
    page.items.reduce((n, i) => n + i.books.length, 0),
  );
  for (const role of [...sampleKeys, 'total' as const]) {
    const rows = page.items.map((i) => i.role_measurement![role]);
    const total = all[role];
    if (
      total.sample_books !== rows.reduce((n, r) => n + r.sample_books, 0) ||
      rows.some((r) => r.operators > total.operators) ||
      total.operators > rows.reduce((n, r) => n + r.operators, 0) ||
      timeKeys.some((key) => total[key] !== sumTimes(rows.map((r) => r[key])))
    )
      fail();
  }
}

export function parseWorkload(
  raw: unknown,
  period: string,
  company: string,
  offset: number,
  limit = 5,
): Page {
  parseEfficiencyPortfolio(raw, { period, offset, limit });
  const page = raw as Page;
  const fail = () => {
    throw new Error('工作量的范围或统计不一致，请刷新看板。');
  };
  const count = (v: number) => Number.isSafeInteger(v) && v >= 0;
  for (const item of page.items) {
    if ((company && item.company_id !== company) || !Number.isFinite(Date.parse(item.as_of)))
      fail();
    const verify = (get: (s: Stats) => number) => {
      if (
        !item.books.every((b) => count(get(b))) ||
        get(item) !== item.books.reduce((sum, b) => sum + get(b), 0)
      )
        fail();
    };
    verify((s) => s.pending);
    verify((s) => s.overdue);
    verify((s) => s.automation.submitted);
    for (const key of measures) {
      verify((s) => s.automation[key]);
      if (item.books.some((b) => b.automation[key] > b.automation.submitted)) fail();
    }
    for (const role of roleKeys) {
      verify((s) => s.roles[role].volume);
      verify((s) => s.roles[role].pending);
    }
  }
  verifyMeasurements(page, fail);
  return page;
}

export function parseGroupWorkload(
  raw: unknown,
  period: string,
  scope: { company_id: string; book_id?: string | null }[],
) {
  const fail = (): never => {
    throw new Error('工时范围不完整，请刷新核对。');
  };
  const totals = (
    raw as {
      totals?: {
        books: number;
        companies: number;
        submitted: number;
        automated: number;
        measured_books: number;
      };
    }
  )?.totals;
  if (!totals || !Number.isSafeInteger(totals.companies) || totals.companies < 0) return fail();
  const page = parseWorkload(raw, period, '', 0, Math.max(1, totals.companies));
  const units = page.items;
  const allowed = new Map(scope.map((row) => [row.book_id, row.company_id]));
  if (
    page.pagination.has_more ||
    page.pagination.total !== units.length ||
    totals.companies !== units.length ||
    allowed.size !== scope.length ||
    totals.books !== allowed.size ||
    units.reduce((n, u) => n + u.books.length, 0) !== allowed.size ||
    units.some((u) => u.books.some((b) => allowed.get(b.book_id) !== u.company_id)) ||
    (units.length && !page.role_measurement) ||
    totals.measured_books !== (page.role_measurement?.total.sample_books ?? 0) ||
    totals.submitted !== units.reduce((n, u) => n + u.automation.submitted, 0) ||
    totals.automated !== units.reduce((n, u) => n + u.automation.automated_handling, 0)
  )
    return fail();
  return { ...page, totals };
}

export function ratioText(part: number, total: number) {
  return total === 0 ? '无提交样本' : measuredRate(part, total) + ' · ' + part + '/' + total;
}

export function laborCostCents(seconds: number | null, hourly: string, source: string) {
  if (
    !seconds ||
    !Number.isSafeInteger(seconds) ||
    seconds < 0 ||
    !source.trim() ||
    !/^(?:0|[1-9]\d*)(?:\.\d{1,2})?$/.test(hourly)
  )
    return null;
  const [whole, fraction = ''] = hourly.split('.');
  const cents = Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
  const product = cents * seconds;
  return cents > 0 && Number.isSafeInteger(product + 1800)
    ? Math.floor((product + 1800) / 3600)
    : null;
}
