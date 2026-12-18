import type { Session } from './types';

/** Identity that must change before an investigation response may paint the screen. */
export type InvestigationScopeIdentity = {
  sessionToken: string;
  scopeKey: string;
  userId: string;
  firmId: string | null;
  bookId: string;
  period: string;
  kind: string;
  targetId: string;
  expectedVersion: string;
  allowedKinds?: readonly string[];
};

export function investigationScopeKey(identity: InvestigationScopeIdentity): string {
  return JSON.stringify([
    identity.sessionToken,
    identity.scopeKey,
    identity.userId,
    identity.firmId ?? '',
    identity.bookId,
    identity.period,
    identity.kind,
    identity.targetId,
    identity.expectedVersion,
    [...(identity.allowedKinds ?? [])].sort(),
  ]);
}

/** Session identity comparison used by late-response guards (token/scope/user/firm). */
export function investigationSessionMatches(
  captured: Pick<Session, 'token' | 'scope_key' | 'user_id' | 'firm_id'>,
  current: Pick<Session, 'token' | 'scope_key' | 'user_id' | 'firm_id'>,
): boolean {
  return (
    captured.token === current.token &&
    captured.scope_key === current.scope_key &&
    captured.user_id === current.user_id &&
    captured.firm_id === current.firm_id
  );
}
