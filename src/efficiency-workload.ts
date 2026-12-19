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
type Page = Omit<EfficiencyPortfolioPage, 'items'> & { items: WorkloadCompany[] };

export function parseWorkload(raw: unknown, period: string, company: string, offset: number): Page {
  parseEfficiencyPortfolio(raw, { period, offset, limit: 5 });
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
  return page;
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
