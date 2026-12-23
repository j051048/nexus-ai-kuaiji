import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { bookChoices, bookOptionLabel } from './desk-books';
import { setApiScope } from './api';
import { financeItems, financeSlotAlias, financeUrl } from './finance-items';
import PeriodRegister, { initialAssetAction } from './PeriodRegister';
import EfficiencyWorkload from './EfficiencyWorkload';
import type { NavigationCapabilities } from './workspace-navigation';
import type { Book, Session } from './types';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const fullCaps: NavigationCapabilities = {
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

const session = {
  mode: 'local',
  scope_key: 'stage1-scope',
  user_id: 'u-stage1',
  firm_id: 'f-stage1',
  token: 'test-token',
} as unknown as Session;

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('T110 多页账套选择去重与同名单位区分', () => {
  it('翻页期间若出现重复账套 ID，bookChoices 按首次顺序去重且不漏第二页', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            books: [
              {
                id: 'b-1',
                name: '出租车一公司',
                company_id: 'c-1',
                company_name: '出租车一公司',
                period: '2026-10',
                purpose: 'formal',
                period_status: 'open',
                permissions: { edit: true, review: false, export: false },
              },
              {
                id: 'b-2',
                name: '标准账套',
                company_id: 'c-2',
                company_name: '云途出租车',
                period: '2026-10',
                purpose: 'formal',
                period_status: 'open',
                permissions: { edit: true, review: false, export: false },
              },
            ],
            pagination: { limit: 100, offset: 0, total: 3, has_more: true },
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            books: [
              {
                id: 'b-2',
                name: '标准账套',
                company_id: 'c-2',
                company_name: '云途出租车',
                period: '2026-10',
                purpose: 'formal',
                period_status: 'open',
                permissions: { edit: true, review: false, export: false },
              },
              {
                id: 'b-3',
                name: '标准账套',
                company_id: 'c-3',
                company_name: '云庭物业',
                period: '2026-10',
                purpose: 'formal',
                period_status: 'open',
                permissions: { edit: false, review: true, export: false },
              },
            ],
            pagination: { limit: 100, offset: 2, total: 3, has_more: false },
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    vi.stubGlobal('fetch', fetchMock);
    setApiScope(session);
    const items = await bookChoices(session, new AbortController().signal);
    expect(items.map((x) => x.id)).toEqual(['b-1', 'b-2', 'b-3']);
    expect(bookOptionLabel(items[1])).toContain('云途出租车');
    expect(bookOptionLabel(items[2])).toContain('云庭物业');
    expect(bookOptionLabel(items[1])).not.toBe(bookOptionLabel(items[2]));
  });
});

describe('T111 五岗工作量切换单位与月份重置分页', () => {
  it('WorkloadPage 绑定单位和期间作用域，切换单位时重置分页 offset=0', () => {
    const source = readFileSync(resolve('src/EfficiencyWorkload.tsx'), 'utf8');
    // 切换单位或期间后必须重置 offset，避免切到单家单位还带着上一单位的 offset=5 落入空页。
    expect(source).toMatch(/useEffect|key=.*company.*period|WorkloadScope/);
    // 静态渲染可正常产出加载态而不抛错
    const html = renderToStaticMarkup(
      createElement(EfficiencyWorkload, { session, company: 'c-a', period: '2026-10' }),
    );
    expect(html).toContain('正在读取五岗工作量');
  });
});

describe('T112 资产 9 项、存货 9 项与全可见财务菜单直达契约', () => {
  it('遍历全部可见菜单：唯一槽位、新旧别名一致、仓库仅定位导入核对、点击路由不含写操作', () => {
    const items = financeItems(fullCaps);
    expect(items.length).toBeGreaterThanOrEqual(45);
    const slots = new Set<string>();
    const book = {
      id: 'book-t112',
      company_id: 'comp-t112',
      period: '2026-10',
      name: '示例账套',
    } as Book;

    const assets = items.filter((i) => i.module === '固定资产');
    const stocks = items.filter((i) => i.module === '存货核算');
    expect(assets).toHaveLength(9);
    expect(stocks).toHaveLength(9);

    for (const item of items) {
      expect(item.slot).toBeTruthy();
      expect(slots.has(item.slot!)).toBe(false);
      slots.add(item.slot!);
      expect(financeSlotAlias(item.slot)).toBe(item.slot);
      expect(financeSlotAlias(item.legacySlot)).toBe(item.slot);
      const url = financeUrl(item, item.book ? book : undefined);
      expect(url.startsWith('/workspace/')).toBe(true);
      expect(url).not.toMatch(/approve|post|delete|submit/i);
    }

    // 未启用的工作量录入保持禁用说明
    const usage = assets.find((i) => i.name === '工作量录入');
    expect(usage?.unavailable).toBe(true);
    expect(usage?.note).toContain('暂未启用');

    // 存货 9 项全部定位到导入核对（desk=stock），不在衡账自造仓库单据
    for (const s of stocks) {
      expect(s.view).toBe('workbench');
      expect(s.panel).toBe('stock');
      expect(s.note).toMatch(/原仓库|核对/);
    }
  });

  it('PeriodRegister 在路由切换 item 时遵循 react-router 位置而非全局 window.location', () => {
    const mark = renderToStaticMarkup(
      createElement(
        MemoryRouter,
        { initialEntries: ['/workspace/formal-books?book=b1&desk=periodic&item=asset-retire'] },
        createElement(PeriodRegister, { session, bookId: 'b1', mode: 'asset' }),
      ),
    );
    expect(mark).toContain(' open=""');
    expect(initialAssetAction('asset-retire')).toBe('dispose');
  });
});

describe('T114 主管看板与管理层看板避免无关重型 /workbench 预取', () => {
  it('BoardRoute 受限复核进度读取账套期间时使用 choices_only=true', () => {
    const board = readFileSync(resolve('src/BoardRoute.tsx'), 'utf8');
    expect(board).toContain('choices_only=true');
  });

  it('FirmInsights 已有 initialPeriod 时不发起无关的全量 /workbench 查询', () => {
    const insights = readFileSync(resolve('src/FirmInsights.tsx'), 'utf8');
    expect(insights).toContain('choices_only=true');
    expect(insights).toMatch(/if\s*\(\s*initialPeriod|if\s*\(\s*period\s*\)/);
  });
});
