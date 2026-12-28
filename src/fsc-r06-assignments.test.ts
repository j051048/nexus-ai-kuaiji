import { describe, expect, it } from 'vitest';
import { poolAssigneePath, poolAssigneeAvailable } from './pool-types';

describe('eligible handlers are scoped to one open exception', () => {
  it('requests the selected item and clears stale or unauthorized handlers', () => {
    expect(poolAssigneePath('company 1', 'pool/2')).toBe(
      '/exception-pool/assignees?company_id=company%201&item_id=pool%2F2',
    );
    const result = { item: 'pool/2', people: [{ user_id: 'b', name: '核算会计' }] };
    expect(poolAssigneeAvailable(result, 'pool/2', 'b')).toBe(true);
    expect(poolAssigneeAvailable(result, 'pool/3', 'b')).toBe(false);
    expect(poolAssigneeAvailable(result, 'pool/2', 'employee')).toBe(false);
    expect(poolAssigneeAvailable(null, 'pool/2', 'b')).toBe(false);
  });
});
