import { expect, it } from 'vitest';
import { financeItems, financeSlotAlias } from './finance-items';
import { initialAssetAction } from './PeriodRegister';

it('T112: every asset and inventory menu keeps one canonical target for old and new links', () => {
  const caps = {
    accounting: true,
    monthly: true,
    review: true,
    operations: true,
    quality: true,
    processing: true,
    business: true,
    admin: true,
    access: true,
  };
  const entries = financeItems(caps).filter(
    (item) => item.slot?.startsWith('asset-') || item.slot?.startsWith('stock-'),
  );
  expect(entries).toHaveLength(18);
  for (const entry of entries) {
    expect(financeSlotAlias(entry.slot)).toBe(entry.slot);
    expect(financeSlotAlias(entry.legacySlot)).toBe(entry.slot);
  }
});

it('T112: a changed action or retired slot is not mapped to a different feature', () => {
  expect(financeSlotAlias('asset-change')).toBe('asset-change');
  expect(financeSlotAlias('4-2')).toBe('asset-change');
  expect(financeSlotAlias('asset-retire')).toBe('asset-retire');
  expect(financeSlotAlias('4-3')).toBe('asset-retire');
  expect(financeSlotAlias('4-2-extra')).toBeNull();
  expect(financeSlotAlias('')).toBeNull();
  expect(financeSlotAlias(null)).toBeNull();
});

it('T112: canonical links select change/dispose instead of silently creating a card', () => {
  expect(initialAssetAction('asset-change')).toBe('move');
  expect(initialAssetAction('asset-retire')).toBe('dispose');
  expect(initialAssetAction('asset-cards')).toBe('new');
  expect(initialAssetAction(null)).toBe('new');
});
