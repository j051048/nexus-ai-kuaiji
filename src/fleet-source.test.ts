import { createElement } from 'react';
import { it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import type { Session } from './types';
import { FleetSources, fleetMoney } from './FleetMetricsPanel';
it('保留亏损负号，按权限展示来源，未记账不能显示已记账', () => {
  expect(fleetMoney(-1001)).toBe('¥-10.01');
  const page = renderToStaticMarkup(
    createElement(FleetSources, {
      session: {} as Session,
      bookId: 'one',
      period: '2026-10',
      group: {
        source_count: 102,
        evidence: [
          {
            kind: 'fee',
            source_id: 's',
            amount_cents: 2356,
            row_no: 5,
            outstanding: null,
            draft_id: 'd',
            voucher: null,
          },
        ],
      },
    }),
  );
  expect(page).toContain('已显示 1 / 102');
  expect(page).toContain('第 5 行');
  expect(page).toContain('23.56');
  expect(page).toContain('未查到记账凭证');
  expect(page).toContain('欠款待核对');
});
