import { describe, it, expect } from 'vitest';
import { partsFor } from './CashAllocation';

describe('现金流量分配', () => {
  it('金额逐分核对，空值不能遮盖差一分或非法精度', () => {
    expect(partsFor(2, -102, ['1.01', '0.01', ''])).toEqual([
      { line: 2, category: 'operating', cents: 101 },
      { line: 2, category: 'investing', cents: 1 },
    ]);
    expect(partsFor(2, -102, ['1.01', '', ''])).toBeNull();
    expect(partsFor(2, -102, ['1.02', '0.001', ''])).toBeNull();
    expect(partsFor(2, 102, ['', '-1', '2.02'])).toBeNull();
    expect(partsFor(2, 102, ['', '0', '1.02'])).toEqual([
      { line: 2, category: 'financing', cents: 102 },
    ]);
  });
});
