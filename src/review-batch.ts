import { isQuickReviewCandidate } from './fsc-triage';
import { parseYuanToCents } from './money';
import { reviewTemplateLabels } from './review-helpers';
import type { ReviewPending, ReviewSnapshot } from './review-types';

function grouped<T extends ReviewPending | ReviewSnapshot>(items: readonly T[]) {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const key = JSON.stringify([
      item.company_id,
      item.book_id,
      item.period,
      item.template,
      item.original_sheet?.envelope_id,
    ]);
    const group = groups.get(key);
    if (group) group.push(item);
    else groups.set(key, [item]);
  }
  return Array.from(groups, ([key, rows]) => {
    const item = rows[0];
    const type = reviewTemplateLabels[item.template] ?? item.template;
    const label = [
      item.company_name,
      item.book_name,
      item.period,
      type,
      ...(item.original_sheet ? ['批次 ' + item.original_sheet.envelope_id.slice(0, 8)] : []),
    ].join(' · ');
    return { key, label, count: rows.length, rows };
  });
}

function total(values: string[]) {
  if (!values.length) return null;
  let sum = 0n;
  for (const value of values) {
    if (typeof value !== 'string' || /\s/.test(value)) return null;
    const cents = parseYuanToCents(value.replace(/^[+-]/, ''));
    if (cents === null) return null;
    sum += value.startsWith('-') ? -cents : cents;
  }
  return sum;
}

// Draft IDs are server-generated UUIDs. Their order gives repeatable suggestions
// without re-drawing on render or storing financial data in the browser.
function byDraft(a: ReviewPending, b: ReviewPending) {
  return a.draft_id < b.draft_id ? -1 : a.draft_id > b.draft_id ? 1 : 0;
}

function selectableSheet(row: ReviewPending) {
  const source = row.original_sheet;
  return (
    row.template === 'original_sheet' &&
    source &&
    /^[a-f0-9]{32}$/.test(source.envelope_id) &&
    Number.isSafeInteger(source.group_index) &&
    source.group_index >= 0 &&
    row.risk === 'medium' &&
    row.issue_count === 0 &&
    row.risk_legacy === 'basic_clear' &&
    !!row.risk_rule_version?.trim() &&
    !!row.draft_id &&
    !!row.company_id &&
    !!row.book_id &&
    Number.isSafeInteger(row.expected_version) &&
    row.expected_version > 0 &&
    typeof row.source_amount === 'string' &&
    (parseYuanToCents(row.source_amount) ?? 0n) > 0n
  );
}

const priorities = [
  ['conflict', '暂停办理', '复核主管', /重复|冲突|撤权|关闭|锁期|申请人|本人|制单人|复核权/],
  ['invoice', '补齐发票', '核算会计', /发票|补件|附件缺|缺少附件/],
  ['payer', '核实代付', '出纳', /代付|付款人|收款人/],
  ['amount', '核对差额', '核算会计', /金额|差额|不平|借贷/],
  ['account', '确认科目', '核算会计', /科目|辅助核算/],
  ['other', '其他异常', '复核主管', /.*/],
] as const;

function byException(items: readonly ReviewPending[]) {
  const groups = new Map<
    string,
    { key: string; code: string; label: string; owner: string; rank: number; rows: ReviewPending[] }
  >();
  for (const item of items) {
    if (item.risk !== 'high' && !item.issue_count) continue;
    const reasons = item.risk_reasons.join(' ');
    const rank = priorities.findIndex(([, , , pattern]) => pattern.test(reasons));
    const [code, label, owner] = priorities[rank];
    const key = JSON.stringify([item.company_id, item.book_id, item.period, code]);
    const group = groups.get(key) ?? { key, code, label, rank, owner, rows: [] as ReviewPending[] };
    group.rows.push(item);
    groups.set(key, group);
  }
  return [...groups.values()].sort((a, b) => a.rank - b.rank);
}

export function pendingBatch(items: readonly ReviewPending[]) {
  const counts = { high: 0, medium: 0, low: 0 };
  for (const item of items) counts[item.risk] += 1;
  const quickIds: string[] = [];
  const samples: ReviewPending[] = [];
  const groups = grouped(items).map(({ rows, ...group }) => {
    const eligible = rows.filter(isQuickReviewCandidate);
    const selectable = rows.filter(selectableSheet);
    quickIds.push(...eligible.map((row) => row.draft_id));
    const picks = eligible.sort(byDraft).slice(0, Math.ceil(eligible.length / 20));
    samples.push(...picks);
    return {
      ...group,
      amount: total(rows.map((row) => row.source_amount)),
      sheetIds: selectable.map((row) => row.draft_id),
      sheetAmount: total(selectable.map((row) => row.source_amount)),
      isSheet: rows[0].template === 'original_sheet',
      eligible: eligible.length,
      picks,
    };
  });
  return {
    counts,
    groups,
    exceptions: byException(items),
    quickIds,
    samples: samples.sort(byDraft),
  };
}

export function previewGroups(items: readonly ReviewSnapshot[]) {
  return grouped(items).map(({ rows, ...group }) => {
    const lines = rows.every((row) => row.lines.length) ? rows.flatMap((row) => row.lines) : [];
    return {
      ...group,
      blocked: rows.filter((row) => !row.ready).length,
      debit: total(lines.map((line) => line.debit)),
      credit: total(lines.map((line) => line.credit)),
    };
  });
}
