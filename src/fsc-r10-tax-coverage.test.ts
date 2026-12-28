import { describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { VerificationCoverageNotice } from './TaxVerificationCoverage';

describe('independent tax receipt handoff before registration', () => {
  it('warns the sole verifier before filing and distinguishes active receipts from prospective work', () => {
    const view = (coverage: unknown, filing = false) =>
      renderToStaticMarkup(createElement(VerificationCoverageNotice, { coverage, filing }));
    const clear = { would_lack_verifier: false, filings_at_risk: 0, pending_without_verifier: 0 };
    expect(view(clear)).toBe('');
    expect(view({ ...clear, would_lack_verifier: true }, true)).toContain('由你登记申报');
    expect(view({ ...clear, filings_at_risk: 1 })).toContain('1 笔申报');
    expect(view({ ...clear, pending_without_verifier: 2 })).toContain('2 笔回执');
    expect(view({ ...clear, pending_without_verifier: 2 })).toContain('临时复核授权');
    expect(view({ ...clear, pending_without_verifier: -1 })).not.toContain('-1');
  });
});
