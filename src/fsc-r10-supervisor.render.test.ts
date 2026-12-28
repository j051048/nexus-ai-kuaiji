import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { describe, it, expect, vi } from 'vitest';
import BoardRoute from './BoardRoute';
import type { Session } from './types';

const scope = vi.hoisted(() => ({ period: '2026-10', can_brief: false, close_matrix: [] }));
vi.mock('./board-session', () => ({
  useBoardPeriod: () => ({ period: scope.period }),
  lastBoard: null,
}));
vi.mock('./useScopedQuery', () => ({ useScopedQuery: () => ({ loading: false, data: scope }) }));

describe('主管数据看板', () => {
  it('仅本人获授权查看汇报且在全部分管单位时显示入口', () => {
    const render = (company = '') =>
      renderToStaticMarkup(
        createElement(
          MemoryRouter,
          null,
          createElement(BoardRoute, {
            restricted: true,
            session: { scope_key: 'supervisor' } as Session,
            initialCompanyId: company,
          }),
        ),
      );
    scope.can_brief = false;
    expect(render()).not.toContain('集团汇报');
    scope.can_brief = true;
    expect(render()).toContain('集团汇报');
    expect(render('picked-company')).not.toContain('集团汇报');
  });
});
