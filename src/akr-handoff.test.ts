import { describe, expect, it } from 'vitest';
import { readWorkspaceRoute, workspaceRouteUrl } from './workspace-route';
import { readTplusTarget, readSettlementTarget } from './agent-runtime/handoff-target';

describe('调查返回原业务', () => {
  it('业务核销只定位调查流水和业务，不替操作人确认核销金额', () => {
    const book = { id: 'b', company_id: 'c', period: '2026-10' };
    const scope = 'book=b&company=c&period=2026-10&bank_source=bank-1&settlement_source=st-1';
    expect(readSettlementTarget(book, scope + '&amount=100&approve=true')).toEqual({
      bank: 'bank-1',
      business: 'st-1',
    });
    expect(readSettlementTarget(book, scope + '&bank_source=other')).toBe('invalid');
    expect(readSettlementTarget({ ...book, company_id: 'd' }, scope)).toBe('invalid');
  });
  it('核对来源时不能切换单位、账套、月份或静默选取第一项', () => {
    const book = { id: 'b', company_id: 'c', period: '2026-10' };
    const scope = 'book=b&company=c&period=2026-10&ledger_tab=tplus&tplus_tab=recon';
    expect(readTplusTarget(book, scope)).toEqual({ tab: 'recon' });
    const url = scope + '&tplus_id=report-1&tplus_version=2';
    expect(readTplusTarget(book, url)).toEqual({ tab: 'recon', id: 'report-1', version: 2 });
    for (const link of [
      url + '&tplus_id=x',
      scope + '&tplus_id=y',
      url.replace('version=2', 'version=0'),
      url.replace('=c&', '=d&'),
      url.replace('=b&', '=z&'),
      url.replace('-10&', '-09&'),
      url.replace('report-1', '..'),
      url + '&tplus_tab=receipts',
    ])
      expect(readTplusTarget(book, link)).toBe('invalid');
  });
  for (const [view, params] of [
    ['documents', 'ledger_tab=tplus&tplus_tab=receipts&tplus_id=abc&tplus_version=3'],
    ['documents', 'ledger_tab=tplus&tplus_tab=recon&tplus_id=xyz&tplus_version=2'],
    ['settlement', 'bank_source=b&settlement_source=s'],
  ]) {
    it('只在同一单位、期间及账套保留 ' + params, () => {
      const search = '?book=b1&company=c1&period=2026-10&' + params;
      const route = readWorkspaceRoute('/workspace/' + view, search);
      const url = workspaceRouteUrl(route, undefined, search);
      for (const [key, value] of new URLSearchParams(params)) {
        if (key === 'ledger_tab') continue;
        expect(new URL(url, 'https://example.test').searchParams.get(key)).toBe(value);
        for (const changed of [
          { companyId: 'c2' },
          { period: '2026-11' },
          { bookId: 'b2' },
          { view: 'review' as const },
        ]) {
          expect(workspaceRouteUrl({ ...route, ...changed }, undefined, search)).not.toContain(
            key + '=',
          );
        }
      }
    });
  }
});
