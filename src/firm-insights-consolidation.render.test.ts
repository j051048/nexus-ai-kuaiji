import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import {
  ConsolidationWorksheetView,
  consolidationHighlights,
  worksheetCompanyIds,
} from './firm-insights-consolidation';
import type { WorksheetSheet } from './firm-insights-consolidation';

const sheet: WorksheetSheet = {
  period: '2026-10',
  statement: '集团管理合并试算（非经审计法定合并报表）',
  statement_note: '仅供内部管理参考，不能对外报送。',
  included_companies: [
    { company_id: 'c-a', company_name: '合成甲公司', standard_kind: 'small_enterprise' },
    { company_id: 'c-b', company_name: '合成乙公司', standard_kind: 'small_enterprise' },
    { company_id: 'c-c', company_name: '合成丙公司', standard_kind: 'enterprise' },
  ],
  missing_companies: [{ company_id: 'c-d', company_name: '合成丁公司', reason: 'not_opened' }],
  denied_companies: [],
  totals: {
    pairs: 1,
    matched_cents: 5_000_000,
    matched: '50,000.00',
    difference_cents: 0,
    difference: '0.00',
    open_pairs: 0,
    comparable: true,
    scope: '同口径可比合计（只含会计准则一致的法人对）',
  },
  totals_by_standard: [
    {
      standard: 'small_enterprise',
      standard_label: '小企业会计准则',
      pairs: 1,
      matched_cents: 5_000_000,
      matched: '50,000.00',
      difference_cents: 0,
      difference: '0.00',
      open_pairs: 0,
    },
  ],
  not_merged_totals: {
    pairs: 1,
    matched_cents: 9_000_000,
    matched: '90,000.00',
    difference_cents: 0,
    difference: '0.00',
    label: '异准则未合并往来（未计入同口径可比合计）',
  },
  not_merged_pairs: [],
  open_differences: [
    {
      kind: 'internal_receivable',
      counterpart_kind: 'internal_payable',
      left_company_name: '合成丙公司',
      right_company_name: '合成乙公司',
      matched_cents: 1_000_000,
      matched: '10,000.00',
      difference_cents: 35_000,
      difference: '350.00',
      status: 'difference',
    },
  ],
};

describe('集团合并试算底稿视图', () => {
  it('区分双方差异、单边及准则未确认，列明两边金额和待查动作', () => {
    const pair = {
      ...sheet.open_differences![0],
      company_id: 'c-a',
      counterparty_company_id: 'c-b',
      left_company_name: '合成甲公司',
      right_company_name: '合成乙公司',
      kind_label: '内部应收',
      counterpart_kind_label: '内部应付',
      left: '10,350.00',
      right: '10,000.00',
      left_cents: 1035000,
      right_cents: 1000000,
    };
    const oneSided = {
      ...pair,
      status: 'one_sided',
      left: '0.00',
      left_cents: 0,
      difference: '10,000.00',
      difference_cents: 1000000,
      matched_cents: 0,
      matched: '0.00',
      kind_label: '内部成本',
      counterpart_kind_label: '内部收入',
      kind: 'internal_cost',
      counterpart_kind: 'internal_revenue',
    };
    const html = renderToStaticMarkup(
      createElement(ConsolidationWorksheetView, {
        sheet: {
          ...sheet,
          pairs: [pair],
          open_differences: [pair],
          not_merged_pairs: [{ ...oneSided, reason: 'standard_unknown' }],
          unmapped_lines: [{ reason: 'unmapped_party' }, { reason: 'direction' }],
        },
        error: '',
        loading: false,
      }),
    );
    for (const text of [
      '内部往来核对',
      '双方金额不一致',
      '内部应收',
      '内部应付',
      '10,350.00',
      '10,000.00',
      '差额 350.00 元',
      '仅一方有记录',
      '准则未确认',
      '核对入账期间',
      '未匹配关联方 1 行',
      '方向待核 1 行',
      '筛选往来单位',
      '筛选核对结果',
    ]) {
      expect(html).toContain(text);
    }
  });

  it('无可比数据时不显示已核对成功，也不回显已撤权单位名称', () => {
    const html = renderToStaticMarkup(
      createElement(ConsolidationWorksheetView, {
        sheet: {
          ...sheet,
          included_companies: sheet.included_companies.slice(0, 1),
          pairs: [],
          open_differences: [],
          denied_companies: ['c-d'],
          missing_companies: ['c-d'],
          totals_by_standard: [],
          totals: { ...sheet.totals, pairs: 0, matched: '0.00' },
          not_merged_totals: undefined,
        },
        companyNames: { 'c-d': '已撤权的合成丁公司' },
        error: '',
        loading: false,
      }),
    );
    expect(html).toContain('至少需要两家有权查看的单位');
    expect(html).not.toContain('已撤权的合成丁公司');
    expect(html).not.toContain('匹配 0.00 元');
  });

  it('列出纳入与缺报法人，并固定声明非审计合并报表', () => {
    const html = renderToStaticMarkup(
      createElement(ConsolidationWorksheetView, { sheet, error: '', loading: false }),
    );
    expect(html).toContain('集团管理合并试算（非经审计法定合并报表）');
    expect(html).toContain('纳入 3 家法人');
    expect(html).toContain('缺报法人 1 家：合成丁公司');
    expect(html).toContain('未达差额明细 1 对');
    expect(html).toContain('差额 350.00 元');
  });

  it('同口径可比合计只汇总同准则，跨准则金额单列且写明不进入合计', () => {
    const html = renderToStaticMarkup(
      createElement(ConsolidationWorksheetView, { sheet, error: '', loading: false }),
    );
    expect(html).toContain('同口径可比合计');
    expect(html).toContain('50,000.00 元');
    expect(html).toContain('data-cross-standard="true"');
    expect(html).toContain('90,000.00 元');
    expect(html).toContain('不进入上面的可比合计');
    // 顶层合计绝不能出现两套准则相加后的 140,000.00。
    expect(html).not.toContain('140,000.00');
  });

  it('加载中与失败时给出明确状态，不渲染空表冒充结果', () => {
    const loading = renderToStaticMarkup(
      createElement(ConsolidationWorksheetView, { sheet: null, error: '', loading: true }),
    );
    expect(loading).toContain('正在读取合并试算底稿');
    const failed = renderToStaticMarkup(
      createElement(ConsolidationWorksheetView, {
        sheet: null,
        error: '请至少选择一家法人',
        loading: false,
      }),
    );
    expect(failed).toContain('请至少选择一家法人');
    expect(failed).not.toContain('同口径可比合计');
  });

  it('法人清单由已报与缺报合并去重，缺报法人在分母里', () => {
    expect(
      worksheetCompanyIds({
        included_companies: [{ company_id: 'c-a' }, { company_id: 'c-b' }],
        missing_companies: [{ company_id: 'c-b' }, { company_id: 'c-d' }],
      }),
    ).toEqual(['c-a', 'c-b', 'c-d']);
    expect(worksheetCompanyIds({})).toEqual([]);
  });

  it('摘要行可被纯函数复算', () => {
    const lines = consolidationHighlights(sheet);
    expect(lines[0]).toContain('纳入 3 家法人');
    expect(lines[1]).toContain('匹配 50,000.00 元');
    expect(lines[1]).toContain('未达差额 0.00 元');
    expect(lines.some((line) => line.includes('异准则未合并往来'))).toBe(true);
    expect(lines.some((line) => line.includes('合成丁公司'))).toBe(true);
  });

  it('多准则分组不可比时隐藏顶层混算总计，并把字符串缺报法人映射为中文名', () => {
    const multi: WorksheetSheet = {
      ...sheet,
      included_companies: [
        { company_id: 'c-a', name: '合成甲公司' },
        { company_id: 'c-b', name: '合成乙公司' },
        { company_id: 'c-c', name: '合成丙公司' },
        { company_id: 'c-e', name: '合成戊公司' },
      ],
      missing_companies: ['c-d'],
      totals: {
        pairs: 2,
        matched_cents: null,
        matched: null,
        difference_cents: null,
        difference: null,
        open_pairs: 1,
        comparable: false,
        scope: '存在多种会计准则分组，顶层不混算总计，请按下方分准则小计复算',
      },
      totals_by_standard: [
        sheet.totals_by_standard[0],
        {
          standard: 'enterprise',
          standard_label: '企业会计准则',
          pairs: 1,
          matched_cents: 3_000_000,
          matched: '30,000.00',
          difference_cents: 35_000,
          difference: '350.00',
          open_pairs: 1,
        },
      ],
    };
    const html = renderToStaticMarkup(
      createElement(ConsolidationWorksheetView, {
        sheet: multi,
        error: '',
        loading: false,
        companyNames: { 'c-d': '合成丁公司' },
      }),
    );
    expect(html).toContain('不混算总计');
    expect(html).toContain('缺报法人 1 家：合成丁公司');
    expect(html).not.toContain('<tfoot>');
    expect(html).not.toContain('80,000.00');
  });

  it('明确区分应报、可见、已开账与已报齐法人，不把档案可见误读成已报齐', () => {
    const scoped: WorksheetSheet = {
      ...sheet,
      scope_summary: {
        requested_companies: 5,
        accessible_companies: 5,
        denied_companies: 0,
        opened_companies: 4,
        reported_companies: 2,
        partial_companies: 1,
        unopened_companies: [{ company_id: 'c-e', name: '合并戊公司' }],
        unreported_companies: [
          {
            company_id: 'c-a',
            name: '合并甲公司',
            reporting_status: 'partial',
            book_count: 2,
            reviewed_book_count: 1,
          },
        ],
      },
    };
    const html = renderToStaticMarkup(
      createElement(ConsolidationWorksheetView, { sheet: scoped, error: '', loading: false }),
    );
    expect(html).toContain('应报 5 家 / 可见 5 家 / 已开账 4 家 / 已报齐 2 家');
    expect(html).toContain('本期未开账法人 1 家：合并戊公司');
    expect(html).toContain('已开账未报齐法人 1 家：合并甲公司（已复核 1/2 套）');
  });
});
