import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { SetupStepList } from './OnboardingSetupWizard';
it.each(['needs_confirmation', 'conflict', 'aligned'] as const)(
  'does not turn seven setup checks into posting authority %s',
  (status) => {
    const body = {
      company_id: 'c',
      book_id: 'b',
      period: '2026-11',
      ready: true,
      steps: [],
      updated_at: '',
      note: '',
      accounting_basis: {
        ledger_source: 'external' as const,
        ledger_selected: true,
        closing_mode:
          status === 'aligned'
            ? ('tplus_voucher' as const)
            : status === 'conflict'
              ? ('internal' as const)
              : ('unconfirmed' as const),
        status,
      },
    };
    const html = renderToStaticMarkup(createElement(SetupStepList, { body }));
    expect(html).toContain('外部 T+');
    expect(html).not.toContain('可以开始本月记账');
    expect(html).toContain(
      { needs_confirmation: '待核定', conflict: '口径冲突', aligned: '在 T+ 办理' }[status],
    );
  },
);
