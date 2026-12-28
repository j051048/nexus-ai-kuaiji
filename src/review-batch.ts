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
  return { counts, groups, quickIds, samples: samples.sort(byDraft) };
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
