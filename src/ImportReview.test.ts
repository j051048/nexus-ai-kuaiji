import { createElement } from 'react';
import { expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { FollowupSummary } from './ImportReview';
it('显示未处理与结果未知，不能让导入等同已制单', () => {
  const show = (state: 'queued' | 'done' | 'attention') =>
    renderToStaticMarkup(
      createElement(FollowupSummary, {
        item: {
          state,
          kind: 'invoice',
          id: 'a',
          source_id: 'i',
          summary: { total: 3, duplicates: 1, skipped: 1, suggested: 1, manual: 1 },
        },
      }),
    );
  expect(show('queued')).toContain('等待核对');
  expect(show('queued')).not.toContain('100%');
  expect(show('attention')).toContain('需人工核查');
  expect(show('attention')).not.toContain('核对完成');
  expect(show('done')).toContain('重复 1');
  expect(show('done')).toContain('未自动制单');
});
it('银行匹配和实际核销分开展示', () => {
  const s = renderToStaticMarkup(
    createElement(FollowupSummary, {
      item: {
        state: 'done',
        kind: 'bank_intake',
        id: 'x',
        source_id: 'r',
        summary: { total: 3, matched: 1, waiting: 1, manual: 1 },
      },
    }),
  );
  for (const label of ['匹配 1', '待补齐 1', '待核对 1', '未自动核销']) expect(s).toContain(label);
});
