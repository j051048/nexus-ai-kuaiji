import { describe, expect, it } from 'vitest';
import { investigationScopeKey, investigationSessionMatches } from './investigation-scope';

const base = {
  sessionToken: 'token-a',
  scopeKey: 'scope-a',
  userId: 'local-accountant',
  firmId: 'firm-1',
  bookId: 'book-a',
  period: '2026-10',
  kind: 'invoice_exception',
  targetId: 'item-1',
  expectedVersion: 'v1',
  allowedKinds: ['invoice_exception', 'bank_writeoff'],
};

describe('investigationScopeKey', () => {
  it('changes for every session, organization, book, period, target and version boundary', () => {
    const keys = new Set([
      investigationScopeKey(base),
      investigationScopeKey({ ...base, sessionToken: 'token-b' }),
      investigationScopeKey({ ...base, scopeKey: 'scope-b' }),
      investigationScopeKey({ ...base, userId: 'local-reviewer' }),
      investigationScopeKey({ ...base, firmId: null }),
      investigationScopeKey({ ...base, bookId: 'book-b' }),
      investigationScopeKey({ ...base, period: '2026-11' }),
      investigationScopeKey({ ...base, kind: 'monthly_close' }),
      investigationScopeKey({ ...base, targetId: 'item-2' }),
      investigationScopeKey({ ...base, expectedVersion: 'v2' }),
      investigationScopeKey({
        ...base,
        allowedKinds: ['bank_writeoff', 'invoice_exception', 'tax_missing'],
      }),
    ]);
    expect(keys.size).toBe(11);
  });

  it('treats allowed kinds as an unordered set', () => {
    expect(investigationScopeKey(base)).toBe(
      investigationScopeKey({ ...base, allowedKinds: ['bank_writeoff', 'invoice_exception'] }),
    );
  });

  it('treats a missing firm and an empty firm as the same local scope', () => {
    expect(investigationScopeKey({ ...base, firmId: null })).toBe(
      investigationScopeKey({ ...base, firmId: '' }),
    );
  });
});

describe('investigationSessionMatches', () => {
  const session = {
    token: 'token-a',
    scope_key: 'scope-a',
    user_id: 'local-accountant',
    firm_id: 'firm-1',
  };

  it('accepts only the exact same session identity', () => {
    expect(investigationSessionMatches(session, { ...session })).toBe(true);
    expect(investigationSessionMatches(session, { ...session, token: 'token-b' })).toBe(false);
    expect(investigationSessionMatches(session, { ...session, scope_key: 'scope-b' })).toBe(false);
    expect(investigationSessionMatches(session, { ...session, user_id: 'local-reviewer' })).toBe(
      false,
    );
    expect(investigationSessionMatches(session, { ...session, firm_id: 'firm-2' })).toBe(false);
    expect(investigationSessionMatches(session, { ...session, firm_id: null })).toBe(false);
  });
});
