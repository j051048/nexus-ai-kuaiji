import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AgentNavigation } from './AgentNavigation';
import { RoleWorkbench } from './RoleWorkbench';
import { workspaceUsesBook, workspaceViews } from './workspace-route';
import { navigationCurrent, navigationParents } from './workspace-navigation';
import { primaryNav } from './workspace-presentation';
import type { WorkspaceProfile } from './workspace-types';

const profile: WorkspaceProfile = {
  role: 'accountant',
  display_role: 'firm_owner',
  can_submit: true,
  can_approve: false,
  can_finance: false,
  can_review: true,
  can_accounting: true,
  can_manage: true,
  can_firm_operations: true,
  companies: [{ id: 'company-a', name: '虚构甲企业' }],
  book_count: 1,
};

const session = {
  token: 'offline',
  mode: 'local',
  firm_name: '虚构所',
  user_name: '虚构管理员',
  firm_id: 'firm-a',
  user_id: 'user-a',
  role: 'owner',
  scope_key: 'offline-a',
};

function renderWorkbench(overrides: Partial<Parameters<typeof RoleWorkbench>[0]> = {}) {
  return renderToStaticMarkup(
    createElement(RoleWorkbench, {
      session: session as never,
      profile,
      profileError: '',
      onRetryProfile: () => {},
      onOpenTask: () => {},
      onNavigate: () => {},
      revision: 0,
      ...overrides,
    }),
  );
}

describe('P0 我的工作与蓝色外壳入口', () => {
  it('档案岗可按账套查冻结记录，入口不虚报待办或下载结果', () => {
    const props = { initialBook: 'book-a', onOpenFrozen: () => {} };
    const html = renderWorkbench({ ...props, perspective: 'archive' });
    expect(html).toContain('查看冻结凭证');
    expect(html).not.toContain('已下载凭证');
    expect(renderWorkbench({ ...props, perspective: 'cashier' })).not.toContain('查看冻结凭证');
    expect(renderWorkbench({ ...props, perspective: 'archive', initialBook: '' })).toContain(
      '请先选择单位、账套和月份',
    );
  });
  it('T61 五个财务岗从我的工作打开异常池，非账务人员不显示', () => {
    for (const perspective of ['cashier', 'accountant', 'tax', 'reviewer', 'archive'] as const) {
      const html = renderWorkbench({ perspective, onDeskOpen: () => {} });
      expect(html).toContain('data-pool-link="exception-pool"');
    }
    expect(
      renderWorkbench({ onDeskOpen: () => {}, profile: { ...profile, can_accounting: false } }),
    ).not.toContain('data-pool-link="exception-pool"');
  });
  it('工作台路由独立于账套，导航注册表与路由表对应', () => {
    expect(workspaceViews).toContain('workbench');
    expect(workspaceUsesBook('workbench')).toBe(false);
    expect(navigationCurrent('workbench')).toBe('workbench');
    expect(navigationParents.workbench).toBe('workbench');
  });

  it('共享中心负责人看到岗位标题、指标与三个工作视图', () => {
    const html = renderWorkbench();
    expect(html).toContain('我的工作 · 共享中心负责人');
    expect(html).toContain('集团共享中心总览');
    expect(html).toContain('待我处理');
    expect(html).toContain('我的待办');
    expect(html).toContain('自动处理记录');
    expect(html).toContain('流程与职责');
    expect(html).toContain('智能体协作');
    expect(html).toContain('待我处理');
  });

  it('权限读取失败时给出重试，而不是空白或假数据', () => {
    const html = renderWorkbench({ profile: null, profileError: '网络不可用' });
    expect(html).toContain('岗位权限尚未读取');
    expect(html).toContain('网络不可用');
    expect(html).toContain('重试');
  });

  it('工作台以语义化 main 承载，加载、错误与正常分支一致且不嵌套', () => {
    const branches = [
      renderWorkbench(),
      renderWorkbench({ profile: null, profileError: '网络不可用' }),
      renderWorkbench({ profile: null, profileError: '' }),
    ];
    for (const html of branches) {
      expect(html.startsWith('<main class="role-workbench" aria-label="我的工作">')).toBe(true);
      expect(html.endsWith('</main>')).toBe(true);
      // 页面唯一主要地标：外壳与工作台都不再重复包一层 main。
      expect(html.match(/<main\b/g)).toHaveLength(1);
    }
  });

  it('侧栏工作台入口在激活时标记当前页面', () => {
    const html = renderToStaticMarkup(
      createElement(AgentNavigation, {
        session: session as never,
        current: navigationCurrent('workbench'),
        capabilities: {
          accounting: true,
          monthly: true,
          review: true,
          operations: true,
          quality: true,
          processing: true,
          business: true,
          admin: true,
          access: true,
        },
        locked: false,
        firmSelector: null,
        footer: null,
        presentationNav: primaryNav('firm_owner'),
        workbenchActive: true,
        onAdmin: () => {},
        onNavigate: () => {},
        onAccountingFilter: () => {},
      }),
    );
    expect(html).toContain('aria-label="我的工作"');
    expect(html).toContain('aria-current="page"');
  });
});
