import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import AdminRoles from './AdminRoles';
import {
  adminDutyPrinciples,
  adminDutyRoles,
  adminRoleScopes,
  adminRoleTotal,
  type AdminMatrixMark,
} from './admin-roles-data';
import type { Session } from './types';

describe('角色与权限说明数据', () => {
  it('覆盖事务所、企业、账套三层内置角色，且每张能力矩阵口径完整', () => {
    expect(adminRoleScopes.map((scope) => scope.id)).toEqual(['firm', 'company', 'book']);
    expect(adminRoleScopes.map((scope) => scope.roles.length)).toEqual([5, 4, 3]);
    expect(adminRoleTotal).toBe(12);

    const validMarks: AdminMatrixMark[] = ['yes', 'scoped', 'rule', 'no'];
    for (const scope of adminRoleScopes) {
      const keys = scope.roles.map((role) => role.key);
      expect(new Set(keys).size).toBe(keys.length);
      expect(scope.capabilities.length).toBeGreaterThanOrEqual(4);
      for (const capability of scope.capabilities) {
        expect(Object.keys(capability.marks).sort()).toEqual([...keys].sort());
        for (const mark of Object.values(capability.marks)) {
          expect(validMarks).toContain(mark);
        }
      }
    }

    expect(adminDutyRoles.map((duty) => duty.name)).toEqual([
      '核算经办',
      '资金经办',
      '税务经办',
      '复核主管',
      '独立复核人',
      '档案管理',
    ]);
    expect(adminDutyPrinciples).toHaveLength(4);
  });

  it('渲染只读角色页，并把账套分工的选择标签统一为“选择账套”', () => {
    const session = { firm_name: '宁波正衡联合会计师事务所' } as unknown as Session;
    const html = renderToStaticMarkup(
      createElement(
        MemoryRouter,
        { initialEntries: ['/admin/roles?scope=book'] },
        createElement(AdminRoles, { session, busy: false, onNavigate: () => undefined }),
      ),
    );

    expect(html).toContain('角色与权限');
    expect(html).toContain('三层授权模型');
    expect(html).toContain('本页是只读说明');
    expect(html).toContain('账套内的基础角色');
    expect(html).toContain('职责分离四道红线');
    expect(html).toContain('查看复核会计角色');
    expect(html).toContain('<dd>12</dd>');
    expect(html).not.toContain('选择账期');
    expect(html).not.toContain('编辑角色');

    const membersSource = readFileSync(resolve(process.cwd(), 'src/AdminMembers.tsx'), 'utf8');
    expect(membersSource).toContain('选择账套');
    expect(membersSource).toContain('admin-book-select-hint');
    expect(membersSource).not.toContain('选择账期');
  });
});
