import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { WorkspaceContextBar } from './WorkspaceContextBar';
import type { Session } from './types';

const session = {
  firm_name: '测试共享中心',
  role: 'operator',
  scope_key: 'scope',
} as unknown as Session;

const base = {
  session,
  companyName: '云庭物业',
  companies: [
    { id: 'company-a', name: '云途出租车' },
    { id: 'company-b', name: '云庭物业' },
  ],
  companyId: 'company-b',
  period: '2026-10',
  onPeriodChange: () => undefined,
  onCompanyChange: () => undefined,
  onOpenBooks: () => undefined,
};

describe('T113 当前单位作用域', () => {
  it('财务导航接管单位选择时，常驻条只读展示，不再重复提供第二个单位下拉', () => {
    const mark = renderToStaticMarkup(
      createElement(WorkspaceContextBar, { ...base, scopeManaged: true }),
    );
    expect(mark).not.toContain('<select aria-label="当前办理子公司"');
    expect(mark).toMatch(/<input[^>]*aria-label="当前办理子公司"[^>]*readonly=""/);
    expect(mark).toContain('value="云庭物业"');
    expect(mark).toContain('筛选期间');
  });

  it('非财务导航仍保留原单位切换，不影响客户门户和普通工作区', () => {
    const mark = renderToStaticMarkup(createElement(WorkspaceContextBar, base));
    expect(mark).toContain('<select aria-label="当前办理子公司"');
    expect(mark).toMatch(/<option value="company-b" selected="">云庭物业<\/option>/);
    expect(mark).not.toContain('筛选期间');
  });

  it('已固定账套时与原来一样隐藏单位选择，只保留事实展示', () => {
    const mark = renderToStaticMarkup(
      createElement(WorkspaceContextBar, { ...base, scopeManaged: true, fixedBook: true }),
    );
    expect(mark).not.toContain('aria-label="当前办理子公司"');
    expect(mark).toContain('<strong>云庭物业</strong>');
  });
});
