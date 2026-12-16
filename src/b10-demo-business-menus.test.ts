import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DocumentsWorkbench } from './DocumentsWorkbench';
import {
  demoBusinessMenus,
  demoBusinessStateLabels,
  demoBusinessMenuVisible,
  visibleDemoBusinessMenus,
} from './documents-types';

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

describe('B10 Demo 业务菜单状态与权限入口', () => {
  it('按真实实现区分已实现/部分实现/规划中，不把占位标为可用', () => {
    const byId = new Map(demoBusinessMenus.map((item) => [item.id, item]));
    expect(demoBusinessMenus).toHaveLength(11);
    expect(demoBusinessStateLabels).toEqual({
      implemented: '已实现',
      partial: '部分实现',
      planned: '规划中',
    });
    expect(
      demoBusinessMenus.filter((item) => item.state === 'implemented').map((item) => item.label),
    ).toEqual([
      '收入确认单',
      '收款核销单',
      '欠费结算单',
      '付款台账',
      '计提摊销台账',
      '计提摊销字典',
      '电子凭证归档',
      '科目余额表',
    ]);
    expect(
      demoBusinessMenus.filter((item) => item.state === 'partial').map((item) => item.label),
    ).toEqual(['凭证生成', '财务报表', '经营报表']);
    expect(
      demoBusinessMenus.filter((item) => item.state === 'planned').map((item) => item.label),
    ).toEqual([]);
    expect(byId.get('voucher-generation')?.note).toContain('T+ 真实推送与回读未接入');
    expect(byId.get('financial-statements')?.note).toContain('T+ 取数模式未接入');
    expect(byId.get('operating-report')?.note).toContain('尚未上线');
    expect(byId.get('voucher-archive')?.note).toContain('电子凭证档案中心已可用');
    expect(byId.get('voucher-archive')?.note).toContain('PDF/A、OFD、电子签章与可信时间戳尚未提供');
    expect(byId.get('voucher-archive')?.view).toBe('archive');
    expect(byId.get('voucher-archive')?.formalBooksPanel).toBeUndefined();
    expect(byId.get('voucher-archive')?.fallbackView).toBeUndefined();
  });

  it('无权限时不展示越权入口，服务端授权仍是最终边界', () => {
    expect(
      visibleDemoBusinessMenus({ canOpenAccounting: false, canOpenOperations: false }),
    ).toHaveLength(6);
    expect(
      visibleDemoBusinessMenus({ canOpenAccounting: true, canOpenOperations: false }).map(
        (item) => item.label,
      ),
    ).not.toContain('经营报表');
    expect(
      visibleDemoBusinessMenus({ canOpenAccounting: false, canOpenOperations: true }).map(
        (item) => item.label,
      ),
    ).toEqual([
      '收入确认单',
      '收款核销单',
      '欠费结算单',
      '付款台账',
      '计提摊销台账',
      '计提摊销字典',
      '经营报表',
    ]);
    expect(
      visibleDemoBusinessMenus({ canOpenAccounting: true, canOpenOperations: true }),
    ).toHaveLength(11);
    const accountingOnly = demoBusinessMenus.find((item) => item.id === 'voucher-generation');
    expect(accountingOnly).toBeDefined();
    expect(
      demoBusinessMenuVisible(accountingOnly!, {
        canOpenAccounting: false,
        canOpenOperations: true,
      }),
    ).toBe(false);
  });

  it('首屏按权限渲染真实状态标签与可见数量', () => {
    const all = renderToStaticMarkup(
      createElement(DocumentsWorkbench, {
        session: session as never,
        onNavigate: () => {},
        canOpenAccounting: true,
        canOpenOperations: true,
        onOpenFormalBooks: () => {},
      }),
    );
    expect(all).toContain('Demo 业务菜单（11 项）');
    expect(all).toContain('当前岗位可见 11 / 11 项');
    expect(all).toContain('已实现');
    expect(all).toContain('部分实现');
    expect(all).toContain('电子凭证归档');
    expect(all).toContain('经营报表');

    const restricted = renderToStaticMarkup(
      createElement(DocumentsWorkbench, {
        session: session as never,
        onNavigate: () => {},
      }),
    );
    expect(restricted).toContain('当前岗位可见 6 / 11 项');
    expect(restricted).not.toContain('经营报表');
    expect(restricted).not.toContain('科目余额表');
    expect(restricted).not.toContain('电子凭证归档');
  });
});
