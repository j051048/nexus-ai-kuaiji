import { describe, expect, it } from 'vitest';
import { pendingBatch, previewGroups } from './review-batch';
import { readReviewFilters } from './useReviewFilters';
import { reviewTemplateLabels } from './review-helpers';
import { validSheetEvidence } from './review-sheet-evidence';
import type { ReviewPending, ReviewPreview, ReviewReceipt, ReviewSnapshot } from './review-types';
import { sheetFreezeCommand } from './review-sheet-handoff';

function pending(id: string, changes: Partial<ReviewPending> = {}): ReviewPending {
  return {
    book_id: 'b1',
    book_name: '账套甲',
    company_id: 'c1',
    company_name: '公司甲',
    period: '2026-10',
    template: 'bank',
    draft_id: id,
    expected_version: 3,
    description: '办公用品',
    source_date: '2026-10-08',
    source_amount: '0.10',
    risk: 'low',
    risk_reasons: [],
    risk_rule_version: 'review-risk-v1',
    risk_legacy: 'basic_clear',
    issue_count: 0,
    ...changes,
  };
}

function snapshot(id: string, changes: Partial<ReviewSnapshot> = {}): ReviewSnapshot {
  return {
    ...pending(id),
    fact_version: 2,
    evidence_ref: '虚构原件',
    review_fingerprint: id,
    lines: [
      { account_code: '6602', debit: '1.01', credit: '0.00' },
      { account_code: '1002', debit: '0.00', credit: '1.01' },
    ],
    issues: [],
    ready: true,
    ...changes,
  };
}

describe('批量复核的本页汇总与建议抽查', () => {
  it('仅当前预览中同一账套的原表批复回执可交接，固定幂等键且不带下载权限', () => {
    const item = snapshot('d', {
      template: 'original_sheet',
      original_sheet: { envelope_id: 'a'.repeat(32), group_index: 0 },
    });
    const preview: ReviewPreview = {
      id: 'p',
      ready_count: 1,
      blocked_count: 0,
      expires_at: '',
      items: [item],
    };
    const result = {
      book_id: 'b1',
      company_name: '甲',
      book_name: '甲账',
      status: 'succeeded' as const,
      approved_ids: ['d'],
      error: null,
    };
    const receipt: ReviewReceipt = {
      id: 'receipt',
      preview_id: 'p',
      status: 'completed',
      approved_count: 1,
      failed_book_count: 0,
      results: [result],
      can_freeze: true,
    };
    const command = sheetFreezeCommand(preview, receipt);
    expect(command).toEqual({
      bookId: 'b1',
      body: { draft_ids: ['d'], idempotency_key: 'sheet-review:receipt' },
    });
    expect(sheetFreezeCommand(preview, receipt)).toEqual(command);
    for (const change of [
      { preview_id: 'else' },
      { status: 'partial' as const },
      { can_freeze: undefined },
      { approved_count: 2 },
      { results: [{ ...result, book_id: 'else' }] },
      { results: [{ ...result, approved_ids: ['other'] }] },
      { results: [{ ...result, status: 'failed' as const }] },
      { results: [result, result] },
    ])
      expect(sheetFreezeCommand(preview, { ...receipt, ...change })).toBeNull();
    expect(sheetFreezeCommand({ ...preview, items: [snapshot('d')] }, receipt)).toBeNull();
    expect(
      sheetFreezeCommand({ ...preview, items: [{ ...item, ready: false }] }, receipt),
    ).toBeNull();
  });
  it('原表明细只展示当前凭证对应的分组，金额、账套、期间、行号和指纹须可核对', () => {
    const original_sheet = { envelope_id: 'a'.repeat(32), group_index: 0 };
    const item = pending('凭证', { original_sheet, template: 'original_sheet' });
    const details = [2, 4].map((line) => ({
      line,
      date: '2026-10-06',
      external_id: 'A' + line,
      amount_cents: 5,
    }));
    const value = {
      book_id: 'b1',
      draft_id: '凭证',
      ...original_sheet,
      group: { keys: ['川A12345'], total_cents: 10, lines: [2, 4] },
      details,
      sheet: '原数据',
      sha256: 'c'.repeat(64),
    };
    expect(validSheetEvidence(value, item)).toBe(true);
    const portions = details.map((r) => ({
      ...r,
      contract_cents: 15,
      industry: {
        start: '2026-09',
        end: '2026-11',
        months: 3,
        seq: 2,
        values: { gross: 15, prior: 5, current: 5, remaining: 5 },
      },
    }));
    expect(validSheetEvidence({ ...value, details: portions }, item)).toBe(true);
    for (const change of [
      { contract_cents: 14 },
      { industry: undefined },
      { industry: { ...portions[0].industry, end: '2026-09' } },
      {
        industry: {
          ...portions[0].industry,
          values: { gross: 15, prior: 4, current: 6, remaining: 5 },
        },
      },
    ]) {
      expect(
        validSheetEvidence(
          { ...value, details: [{ ...portions[0], ...change }, portions[1]] },
          item,
        ),
      ).toBe(false);
    }
    for (const change of [
      { book_id: '另一个账套' },
      { draft_id: '另一张凭证' },
      { group_index: 1 },
      { envelope_id: 'b'.repeat(32) },
      { details: [details[0], details[0]] },
      { details: [details[0], { ...details[1], date: '2026-09-30' }] },
      { group: { ...value.group, lines: [2, 5] } },
      { group: { ...value.group, total_cents: 11 } },
      { details: [details[0], { ...details[1], amount_cents: 6 }] },
      { sha256: 'bad' },
    ])
      expect(validSheetEvidence({ ...value, ...change }, item)).toBe(false);
  });
  it('原表汇总可按链接筛选，本页按账套与批次勾选，排除异常、失效和非本批凭证', () => {
    const a = 'a'.repeat(32),
      b = 'b'.repeat(32);
    function row(
      id: string,
      group_index: number,
      envelope_id = a,
      changes: Partial<ReviewPending> = {},
    ) {
      return pending(id, {
        template: 'original_sheet',
        original_sheet: { envelope_id, group_index },
        risk: 'medium',
        ...changes,
      });
    }
    expect(reviewTemplateLabels.original_sheet).toBe('原表汇总');
    expect(readReviewFilters('?review_template=original_sheet').template).toBe('original_sheet');
    const batch = pendingBatch([
      row('甲1', 0),
      row('甲2', 1),
      row('甲3', 2, a, { issue_count: 1 }),
      row('甲4', 3, a, { risk: 'high' }),
      row('甲5', 4, a, { risk_rule_version: '' }),
      row('乙1', 0, b),
      row('丙1', 0, a, { book_id: '另一账套' }),
      row('未标明', 0, a, { original_sheet: undefined }),
      pending('银行'),
    ]);
    expect(batch.quickIds).toEqual(['银行']);
    expect(batch.groups.filter((g) => g.sheetIds.length).map((g) => g.sheetIds)).toEqual([
      ['甲1', '甲2'],
      ['乙1'],
      ['丙1'],
    ]);
    const first = snapshot('a', {
      template: 'original_sheet',
      original_sheet: { envelope_id: a, group_index: 0 },
    });
    expect(
      previewGroups([
        first,
        { ...first, draft_id: 'b', original_sheet: { envelope_id: b, group_index: 0 } },
      ]),
    ).toHaveLength(2);
  });
  it('同名账套不串企业、账套、期间或业务类型，金额按分计算，风险分档保留原始计数', () => {
    const rows = [
      pending('1'),
      pending('2', { risk: 'high', source_amount: '0.20' }),
      pending('3', { company_id: 'c2' }),
      pending('4', { book_id: 'b2' }),
      pending('5', { period: '2026-11' }),
      pending('6', { risk: 'medium', template: 'reimbursement' }),
    ];
    const batch = pendingBatch(rows);
    expect(batch.counts).toEqual({ low: 4, medium: 1, high: 1 });
    expect(batch.groups).toHaveLength(5);
    expect(batch.groups[0]).toMatchObject({ count: 2, amount: 30n });
    expect(batch.groups[4].label).toContain('员工报销');
  });

  it('金额未识别不按零计，负数按实际方向合并', () => {
    expect(
      pendingBatch([pending('1'), pending('2', { source_amount: '-0.15' })]).groups[0].amount,
    ).toBe(-5n);
    for (const source_amount of ['1.234', '', '?', '1,2', '- 10']) {
      const batch = pendingBatch([pending('1'), pending('2', { source_amount }), pending('3')]);
      expect(batch.groups[0].amount).toBeNull();
    }
  });

  it('风险低不等于可快捷勾选，建议抽查与勾选范围一致', () => {
    const batch = pendingBatch([
      pending('合格', { source_amount: '5000.00' }),
      pending('超限', { source_amount: '5000.01' }),
      pending('有异常', { issue_count: 1 }),
      pending('中风险', { risk: 'medium' }),
      pending('高风险', { risk: 'high' }),
      pending('非银行', { template: 'procurement_expense' }),
      pending('过期', { risk_rule_version: '' }),
      pending('描述异常', { description: '首次付款' }),
    ]);
    expect(batch.counts.low).toBe(6);
    expect(batch.quickIds).toEqual(['合格']);
    expect(batch.samples.map((item) => item.draft_id)).toEqual(['合格']);
  });

  it('每组候选取 5% 向上取整，排序变化不重抽、不改原始队列或凭证版本', () => {
    const rows = Array.from({ length: 21 }, (_, i) => pending(String(i)));
    rows.push(pending('21', { book_id: 'b2' }));
    const original = structuredClone(rows);
    const picked = pendingBatch(rows).samples;
    expect(picked).toHaveLength(3);
    expect(picked.filter((row) => row.book_id === 'b2')).toHaveLength(1);
    expect(pendingBatch([...rows].reverse()).samples).toEqual(picked);
    expect(rows).toEqual(original);
    expect(pendingBatch([]).samples).toEqual([]);
  });

  it('预览时从实际分录分别汇总借贷，保留阻断笔数，不用来源金额替代', () => {
    const groups = previewGroups([
      snapshot('a'),
      snapshot('b', { ready: false, issues: ['待处理'] }),
      snapshot('c', { book_id: 'b2' }),
      snapshot('d', {
        template: 'daily_cashflow',
        lines: [{ account_code: '1002', debit: '0', credit: '0.01' }],
      }),
    ]);
    expect(groups).toHaveLength(3);
    expect(groups[0]).toMatchObject({ count: 2, blocked: 1, debit: 202n, credit: 202n });
    expect(groups[1]).toMatchObject({ count: 1, blocked: 0, debit: 101n, credit: 101n });
    expect(groups[2]).toMatchObject({ debit: 0n, credit: 1n });
  });

  it('缺失分录或金额不合法不输出伪合计', () => {
    const groups = previewGroups([
      snapshot('a'),
      snapshot('b', { lines: [], ready: false }),
      snapshot('c', {
        book_id: 'b2',
        lines: [{ account_code: '1002', debit: '待确认', credit: '1.00' }],
      }),
    ]);
    expect(groups[0]).toMatchObject({ debit: null, credit: null });
    expect(groups[1].debit).toBeNull();
  });
});

it('按本账套的具体风险分流，冲突优先，抽查后只接续同组', () => {
  const rows = ['代付', '缺少发票', '金额不一致', '科目不明', '重复代付', '代付'].map((reason, i) =>
    pending('P' + i, {
      risk: 'high',
      risk_reasons: [reason],
      issue_count: 1,
      book_id: i === 5 ? 'b2' : 'b1',
    }),
  );
  const result = pendingBatch([...rows, pending('S')]);
  expect(result.exceptions.map((x) => x.label).sort()).toEqual(
    ['暂停办理', '补齐发票', '核实代付', '核实代付', '核对差额', '确认科目'].sort(),
  );
  expect(
    result.exceptions.find((x) => x.label === '核实代付')?.rows.map((x) => x.draft_id),
  ).toEqual(['P0']);
  expect(result.quickIds).toEqual(['S']);
});
