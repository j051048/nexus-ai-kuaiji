import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AgentNavigation } from './AgentNavigation';
import {
  roleNavigation,
  type NavigationCapabilities,
  type NavigationId,
} from './workspace-navigation';
import type { FinanceBridge } from './finance-items';
import type { Session } from './types';

const capabilities: NavigationCapabilities = {
  accounting: true,
  monthly: false,
  review: true,
  operations: true,
  quality: false,
  processing: false,
  business: false,
  admin: false,
  access: false,
};

afterEach(() => vi.unstubAllGlobals());

function render(
  finance?: FinanceBridge,
  current: NavigationId | null = 'home',
  presentationNav?: ReturnType<typeof roleNavigation>,
) {
  // FinanceRail 的静态渲染分支只读取宿主的 portal 挂载点，不执行副作用。
  vi.stubGlobal('document', { getElementById: () => null });
  return renderToStaticMarkup(
    createElement(
      MemoryRouter,
      { initialEntries: ['/workspace/home'] },
      createElement(AgentNavigation, {
        session: {
          mode: 'local',
          scope_key: 'scope',
          user_id: 'u1',
          firm_id: 'f1',
        } as unknown as Session,
        current,
        capabilities,
        locked: false,
        finance,
        presentationNav,
        firmSelector: createElement('span', null, '全部授权单位'),
        footer: createElement('span', null, '财务人员'),
        onNavigate: () => undefined,
        onAccountingFilter: () => undefined,
      }),
    ),
  );
}

describe('T113 财务模式更多功能', () => {
  it('默认折叠低频功能，同时仍把入口留在可发现的导航中', () => {
    const mark = render({
      company: '',
      period: '',
      book: '',
      clear: () => undefined,
    });
    const details = mark.match(/<details[^>]*class="finance-more"[^>]*>/)?.[0] ?? '';
    expect(details).not.toBe('');
    expect(details).not.toContain(' open=""');
    expect(mark).toContain('更多功能');
    expect(mark).toContain('数据看板');
  });

  it('非财务模式保持原有分组展开', () => {
    const mark = render(undefined);
    const details = mark.match(/<details[^>]*class="plain-nav"[^>]*>/)?.[0] ?? '';
    expect(details).toContain(' open=""');
  });

  it('财务主管的主导航与财务菜单不重复显示凭证审核', () => {
    const mark = render(
      {
        company: '',
        period: '',
        book: '',
        clear: () => undefined,
      },
      'review',
      roleNavigation('reviewer'),
    );
    // 唯一按钮在标记中出现两次：一次 aria-label、一次按钮内文字；修复前共 3 次。
    expect(mark.match(/凭证审核/g)?.length).toBe(2);
  });
});
