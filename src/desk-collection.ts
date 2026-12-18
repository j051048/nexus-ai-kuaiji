export const sourceMenu = [
  { title: '出管系统', id: 'business', tab: 3, hint: '出管与已付清单' },
  { title: '泛微 OA', id: 'oa', tab: 6, hint: '已付清单' },
  { title: '银行网银', id: 'bank', tab: 0, hint: '银行回单与流水' },
  { title: '税务数字账户', id: 'invoice', tab: 1, hint: '发票清单' },
  { title: '计提摊销底稿', id: 'workbook', tab: 7, hint: '摊销、保单、计提、收入' },
  { title: '资产与仓储记录', id: 'register', tab: 8, hint: '固定资产、入库、出库' },
];
export const modules = [
  { label: '基础设置', links: ['catalog', 'balances'] },
  { label: '总账', links: ['documents', 'accounting', 'review', 'formal-books', 'closing'] },
  { label: '往来现金', links: ['writeoff', 'reconciliation', 'settlement'] },
  { label: '固定资产', links: ['formal-books'] },
  { label: '存货核算', links: ['payroll'] },
  { label: '财务报表', links: ['formal-books', 'monthly', 'briefing'] },
  { label: '系统管理', links: ['access', 'operations', 'messages'] },
] as const;
export function monthBounds(period: string) {
  const [y, m] = period.split('-').map(Number);
  return {
    date_from: period + '-01',
    date_to: period + '-' + new Date(Date.UTC(y, m, 0)).getUTCDate(),
  };
}
export function periodHoles(start: string, end: string, days: string[]) {
  const missing: string[] = [];
  const known = new Set(days);
  for (let t = Date.parse(start), n = 0; t <= Date.parse(end) && n < 31; t += 86400000, n++) {
    const d = new Date(t).toISOString().slice(0, 10);
    if (!known.has(d)) missing.push(d);
  }
  return missing;
}
export function checkCounts(rows: { status: string }[]) {
  const result = { passed: 0, duplicate: 0, problem: 0, pending: 0 };
  for (const { status } of rows) {
    if (status === 'ready' || status === 'suggested') result.passed++;
    else if (status === 'duplicate') result.duplicate++;
    else if (status === 'error' || status === 'review' || status === 'rejected') result.problem++;
    else result.pending++;
  }
  return result;
}
