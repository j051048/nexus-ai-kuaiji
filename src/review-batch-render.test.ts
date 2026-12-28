import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { StaticRouter } from 'react-router-dom';
import { expect, it } from 'vitest';
import { ReviewWorkbench } from './ReviewWorkbench';
import { PendingBatchPanel } from './review-batch-panels';
import { pendingBatch } from './review-batch';
import type { ReviewPending } from './review-types';

it('原表批次选择显示本页可核对金额，不把异常金额算进选择', () => {
  const pending: ReviewPending = {
    company_id: 'c',
    company_name: '示例公司',
    book_id: 'b',
    book_name: '本期',
    period: '2026-10',
    draft_id: 'd',
    expected_version: 1,
    template: 'original_sheet',
    original_sheet: { envelope_id: 'd'.repeat(32), group_index: 0 },
    risk: 'medium',
    risk_reasons: ['原表汇总'],
    risk_rule_version: 'review-risk-v1',
    risk_legacy: 'basic_clear',
    issue_count: 0,
    description: '租金',
    source_date: '2026-10-08',
    source_amount: '7.80',
  };
  const batch = pendingBatch([
    pending,
    {
      ...pending,
      draft_id: 'd2',
      original_sheet: { envelope_id: 'd'.repeat(32), group_index: 1 },
      source_amount: '0.01',
      issue_count: 1,
      risk: 'high',
    },
  ]);
  const html = renderToStaticMarkup(
    createElement(PendingBatchPanel, {
      batch,
      risk: 'all',
      loaded: true,
      disabled: false,
      onFilter: () => {},
      onSelect: () => {},
      onOpen: () => {},
    }),
  );
  expect(html).toContain('勾选本页同批可复核凭证（1 张）');
  expect(html).toContain('本页可选金额 ¥7.80');
  expect(html).toContain('来源金额 ¥7.81');
  expect(html).not.toContain('可快捷勾选 0 张');
});

it('待复核列表沿用风险筛选，三档可点且加载中禁用，未取数不展示虚假合计', () => {
  const html = renderToStaticMarkup(
    createElement(
      StaticRouter,
      { location: '/workspace/review?book=book-a&review_risk=high' },
      createElement(ReviewWorkbench, {
        session: {
          token: 'offline',
          mode: 'local',
          firm_name: '虚构所',
          user_name: '虚构会计',
          firm_id: 'f1',
          user_id: 'u1',
          role: 'reviewer',
          scope_key: 'review-batch-test',
        },
        onOpenDraft: () => {},
      }),
    ),
  );
  const buttons =
    html.match(/<button[^>]*aria-pressed="(?:true|false)"[^>]*>[^<]*<\/button>/g) ?? [];
  expect(buttons).toHaveLength(4);
  expect(buttons.every((button) => button.includes('disabled'))).toBe(true);
  expect(buttons.find((button) => button.includes('高风险需核对'))).toContain(
    'aria-pressed="true"',
  );
  expect(html).not.toContain('低风险凭证 0');
  expect(html).not.toContain('勾选本页低风险凭证（0 张');
  expect(html).not.toContain('0 张待办');
  expect(html).not.toContain('本页账套与业务汇总');
  expect(html).toContain('value="original_sheet"');
});
