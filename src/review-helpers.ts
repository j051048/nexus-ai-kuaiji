import type { ReviewPending, ReviewSelection } from './review-types';

export const reviewTemplateLabels: Record<string, string> = {
  bank: '银行流水',
  original_sheet: '原表汇总',
  reimbursement: '员工报销',
  procurement_expense: '采购 / 费用',
  daily_cashflow: '日常收支',
};
export const reviewRiskLabels: Record<ReviewPending['risk'], string> = {
  high: '高风险',
  medium: '中风险',
  low: '低风险',
};

export function reviewRiskLabel(risk: ReviewPending['risk'] | string | undefined) {
  return reviewRiskLabels[risk as ReviewPending['risk']] ?? '风险未知';
}

export function reviewGroups(items: ReviewPending[]) {
  const groups = new Map<string, { key: string; label: string; items: ReviewPending[] }>();
  for (const item of items) {
    const key = JSON.stringify([item.company_id, item.period, item.template, item.risk]);
    let group = groups.get(key);
    if (!group) {
      group = {
        key,
        label: `${item.company_name} · ${item.period} · ${reviewTemplateLabels[item.template] ?? item.template} · ${reviewRiskLabel(item.risk)}`,
        items: [],
      };
      groups.set(key, group);
    }
    group.items.push(item);
  }
  return [...groups.values()];
}
export function reviewSelection(
  items: ReviewPending[],
  selected: ReadonlySet<string>,
): ReviewSelection[] {
  return items
    .filter((item) => selected.has(item.draft_id))
    .map(({ book_id, draft_id, expected_version }) => ({ book_id, draft_id, expected_version }));
}
