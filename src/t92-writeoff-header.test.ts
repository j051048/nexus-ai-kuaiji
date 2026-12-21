import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { LegacyMigrationWorkspace } from './LegacyMigrationWorkspace';
import { WriteoffWorkbench } from './WriteoffWorkbench';
import { blankCreateForm } from './writeoff-helpers';
import type { Session } from './types';

// SSR has no effects. Hydrate the workbenches with responses normally read after mount.
const initial = vi.hoisted(() => new Map<unknown, unknown[]>());
vi.mock('react', async (importOriginal) => {
  const react = await importOriginal<typeof import('react')>();
  return {
    ...react,
    useState(value: unknown) {
      const queue = initial.get(Array.isArray(value) ? Array : value);
      return react.useState(queue?.length ? queue.shift() : value);
    },
  };
});
afterEach(() => initial.clear());

const props = { session: { scope_key: 'offline' } as Session, bookId: 'demo' };
const line = { id: 'line', status: 'unmatched', amount_cents: 10000, bank_account_id: 'bank' };
const account = { id: 'bank', ledger_account_id: '1002', ledger_account_version: 1 };
const item = {
  id: 'pending',
  status: 'open',
  remaining_cents: 10000,
  kind: 'receivable',
  control_account_id: '1122',
  control_account_version: 1,
};
function bankPage(
  state: 'unique' | 'none' | 'ambiguous',
  unallocated: number,
  manual = false,
  locked = false,
) {
  const candidates = state === 'none' ? [] : [{ line_id: line.id }];
  const receipt = {
    id: 'r',
    receipt_no: 'TEST',
    trade_date: '2026-11-01',
    counterparty_name: '演练收款',
    direction: 'in',
    amount: '100.00',
    amount_cents: 10000,
    match_state: state,
    state: 'unmatched',
    candidates,
    candidate_count: candidates.length,
  };
  const proposal = {
    ...receipt,
    receipt_id: receipt.id,
    source: { type: 'receipt' },
    unallocated_cents: unallocated,
    unallocated: (unallocated / 100).toFixed(2),
    candidate_allocations:
      unallocated === 10000
        ? []
        : [
            {
              item_id: item.id,
              original_date: '2026-11-01',
              amount_cents: 10000 - unallocated,
              amount: ((10000 - unallocated) / 100).toFixed(2),
            },
          ],
  };
  const overview = {
    book_id: props.bookId,
    period: '2026-11',
    period_locked: locked,
    permissions: { edit: true },
    receipts: [receipt],
    statement_lines: [line],
    open_items: [item],
    orders: [],
    exceptions: [],
    files: [],
    notes: { four_facts: [] },
    counts: { receipts_unmatched: 1, receipts_ambiguous: 0, receipts_total: 1 },
  };
  initial.set(null, [overview]);
  initial.set(Array, [[account], [], [proposal]]);
  if (manual) {
    initial.set(false, [false, false, false, false, false, true]);
    initial.set(null, [
      overview,
      null,
      blankCreateForm({
        bookId: props.bookId,
        period: overview.period,
        accounts: [],
        receipts: [],
        openItems: [],
        statementLines: [],
        proposals: [],
        postedVouchers: [],
      }),
    ]);
  }
  return renderToStaticMarkup(createElement(WriteoffWorkbench, props));
}

describe('收款核销回单与建议卡片', () => {
  it.each([
    ['none', 10000],
    ['none', 0],
    ['ambiguous', 0],
    ['unique', 10000],
    ['unique', 2000],
  ] as const)('%s，未分配 %i 分时提示补证或核对，不给空建议建单入口', (state, amount) => {
    const html = bankPage(state, amount);
    expect(html).toContain('手工新建核销单');
    expect(html).toContain('新建核销单');
    expect(html.includes('按建议建单')).toBe(false);
    expect(html).toMatch(/补充银行流水|核对候选流水|补充未结事项/);
  });
  it('唯一流水且已足额分配时保留两处建单，锁期后禁止操作', () => {
    expect(bankPage('unique', 0).match(/>按建议建单</g)).toHaveLength(2);
    expect(bankPage('unique', 0, false, true).match(/disabled="">按建议建单</g)).toHaveLength(2);
  });
  it('手工建单显示在浏览器原生模态框，避免打开后表单落在屏幕下方', () => {
    const html = bankPage('none', 10000, true);
    expect(html).toContain('创建核销单草稿');
    expect(html.includes('<dialog')).toBe(true);
  });
});

it('历史凭证表少填核对依据时，读表按钮旁有可定位的填写入口', () => {
  const target = { company_name: '本地测试', period: '2026-12' };
  const permissions = { manage: true, read: true };
  const project = {
    id: 'migration',
    state: 'collecting',
    history_start: '2026-11-01',
    history_end: '2026-11-30',
    cutover_date: '2026-12-01',
    source_product: 'chanjet_tplus',
  };
  initial.set(null, [
    { target, permissions, projects: [project] },
    { target, project, permissions, files: [], jobs: [] },
  ]);
  initial.set('package', ['vouchers']);
  initial.set(Array, [[{ name: '本机演练.xlsx', size: 400 }]]);
  const html = renderToStaticMarkup(
    createElement(LegacyMigrationWorkspace, {
      ...props,
      initialProjectId: project.id,
      onBack: vi.fn(),
    }),
  );
  expect(html).toContain('旧账迁移操作依据');
  const index = html.indexOf('读取表头并保留原件');
  expect(index).toBeGreaterThan(0);
  expect(html.slice(index, index + 280)).toContain('去填写核对依据');
});
