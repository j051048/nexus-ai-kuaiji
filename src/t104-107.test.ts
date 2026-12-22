import { expect, it } from 'vitest';
import { financeItems, financeUrl } from './finance-items';
import { workspaceRouteUrl, readWorkspaceRoute } from './workspace-route';
import { uniqueProfile } from './import-wizard-helpers';
import type { ImportProfile } from './import-wizard-types';
import { pendingFile } from './bank-batch';
import type { WriteoffOverview } from './writeoff-types';
import {
  returnKey,
  reviewGroup,
  acceptedApproval,
  canUseKey,
  nextAvailable,
} from './desk-continuity';

it('T104 菜单持久标识不依赖位置，旧链接仍能定位资产盘点', () => {
  const items = financeItems({
    accounting: true,
    monthly: true,
    review: true,
    operations: true,
    quality: true,
    processing: true,
    business: true,
    admin: true,
    access: true,
  });
  expect(new Set(items.map((i) => i.slot)).size).toBe(items.length);
  const entry = items.find((i) => i.name === '资产盘点')!;
  expect(entry.slot).toBe('asset-inventory');
  expect(entry.legacySlot).toBe('4-4');
  for (const item of ['4-4', 'asset-inventory']) {
    const q = '?desk=periodic&book=b&item=' + item;
    expect(workspaceRouteUrl(readWorkspaceRoute('/workspace/formal-books', q), {}, q)).toContain(
      'item=' + item,
    );
  }
  expect(financeUrl(entry)).toContain('item=asset-inventory');
});
it('T105 只有唯一同表头模板可预填', () => {
  const p = { headers: ['日期', '金额'], id: 'p' } as ImportProfile;
  expect(uniqueProfile([p], p.headers)).toBe(p);
  expect(uniqueProfile([p, { ...p, id: 'q' }], p.headers)).toBeUndefined();
  expect(uniqueProfile([p], ['金额', '日期'])).toBeUndefined();
});
it('T105 同月两批仅本文件三条，已匹配不再待处理', () => {
  const data = {
    book_id: 'A',
    receipts: [],
    statement_lines: ['x', 'x', 'y', 'x', 'x', 'y'].map((s, i) => ({
      id: i,
      source_file_id: s,
      status: i === 3 ? 'matched' : 'unmatched',
    })),
  } as unknown as WriteoffOverview;
  expect(pendingFile(data, 'A', 'x').lines.map((l) => l.id)).toEqual([0, 1, 4]);
  expect(pendingFile(data, 'B', 'x').lines).toEqual([]);
  expect(pendingFile(data, 'A', '').lines).toEqual([]);
});
it('T106 原项消失按原顺序定位已授权后继，不能从头开始或打开旧详情', () => {
  expect(returnKey(['a', 'd', 'c'], 'b', ['c', 'd'], 1)).toBe('c');
  expect(returnKey(['a', 'e'], 'b', ['c', 'd'], 1)).toBe('e');
  expect(returnKey([], 'b', ['c', 'd'], 1)).toBeUndefined();
});
it('T107 20笔混合任务按业务分类，输入法和长按不推进', () => {
  const kinds = ['review', 'business', 'bank_intake', 'tax'];
  const rows = Array.from({ length: 20 }, (_, i) => ({ kind: kinds[i % 4], key: String(i) }));
  expect(rows.map((t) => reviewGroup(t.kind)).slice(0, 4)).toEqual([
    '凭证',
    '单据',
    '银行',
    '税务',
  ]);
  expect(canUseKey({ repeat: true })).toBe(false);
  expect(canUseKey({ isComposing: true })).toBe(false);
  expect(canUseKey({ keyCode: 229 })).toBe(false);
  const before = { id: 'a', version: 3 };
  for (const after of [
    undefined,
    { id: 'a', status: 'draft', version: 4 },
    { id: 'b', status: 'approved', version: 4 },
    { id: 'a', status: 'approved', version: 3 },
  ])
    expect(acceptedApproval(before, after)).toBe(false);
  expect(acceptedApproval(before, { id: 'a', status: 'approved', version: 4 })).toBe(true);
  const queue = rows.map((t) => ({ book_id: 'b', draft_id: t.key, expected_version: 1 }));
  expect(
    nextAvailable(queue.slice(1), [
      { ...queue[1], expected_version: 2 },
      { ...queue[2], book_id: 'other' },
      queue[3],
    ]),
  ).toEqual(queue[3]);
  expect(nextAvailable(queue.slice(1), [])).toBeUndefined();
});
