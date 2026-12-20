import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { AdminMembers } from './AdminMembers';
import * as onboarding from './AdminOnboarding';
import { bookAssignment, MissingBook, readAssignmentScope } from './AdminBookScope';
import type { AdminCompany, AdminCompanyDetail } from './admin-types';
import type { Book, Session } from './types';

const session = { scope_key: 'org:staff', role: 'admin' } as Session;
const company = { id: 'A', status: 'active', name: '出租车公司' } as AdminCompany;
const book = (id: string, period = '2026-12', company_id = 'A') =>
  ({ id, name: id, period, company_id }) as Book;
const books = [book('first'), book('second')];
const checklist = {
  active: true,
  period: '2026-12',
  company_id: 'A',
  intake_mode: 'file',
  intake_version: 3,
  can_change_intake: true,
  can_start: true,
  trial_verified: false,
  ready: false,
} as onboarding.CompanyOnboarding;

describe('T31 企业开通', () => {
  it('同月多本账套不代选第一本，也不预载其复核政策', () => {
    const html = renderToStaticMarkup(
      createElement(AdminMembers, { company, session, kind: 'book', books, onBusy: vi.fn() }),
    );
    expect(html).not.toContain('<option value="first" selected');
    expect(html).toMatch(/<button[^>]*disabled=""[^>]*>[\s\S]*分配成员/);
    expect(html).not.toContain('aria-label="账套复核政策"');
    expect(html).not.toContain('此账套尚未分配成员');
  });

  it('按单位、检查月份筛选，多本手选；无效目标不回退，暂停或跨企业时不选', () => {
    const detail = {
      company,
      books: [...books, book('last', '2026-11'), book('foreign', '2026-12', 'B')],
    } as AdminCompanyDetail;
    const select = bookAssignment;
    expect(select(detail, 'A', '2026-12', '')).toEqual({ books, bookId: '' });
    expect(select(detail, 'A', '2026-12', 'second').bookId).toBe('second');
    expect(select(detail, 'A', '2026-12', 'foreign').bookId).toBe('');
    expect(select(detail, 'A', '2026-11', '').bookId).toBe('last');
    expect(select(detail, 'A', '2026-11', 'first').bookId).toBe('');
    expect(select(detail, 'A', '2027-01', '')).toEqual({ books: [], bookId: '' });
    expect(select(detail, 'B', '2026-12', '')).toEqual({ books: [], bookId: '' });
    expect(
      select({ ...detail, company: { ...company, status: 'suspended' } }, 'A', '2026-12', 'first'),
    ).toEqual({ books: [], bookId: '' });
  });

  it('从分工表直达使用 book_id 与月份，只还原当前单位已授权的账套', () => {
    const detail = { company, books } as AdminCompanyDetail;
    const direct = (search: string) => {
      const { period, requestedBook } = readAssignmentScope(new URLSearchParams(search));
      return { period, ...bookAssignment(detail, 'A', period, requestedBook) };
    };
    expect(direct('?tab=books&period=2026-12&book_id=second&book=first').bookId).toBe('second');
    expect(direct('?tab=books&period=2026-12&book_id=no-access').bookId).toBe('');
    expect(direct('?tab=books&period=2026-11&book_id=second').bookId).toBe('');
    expect(direct('?tab=overview&period=2026-11').period).toBe('2026-11');
    expect(direct('?tab=books&period=2026-12&book=second').bookId).toBe('second');
  });

  it('开通阻断仅在当前月已授权多账套中提供实名直达，旧月份和无权目标不提供入口', () => {
    const render = (book_id: string, period: string) =>
      renderToStaticMarkup(
        createElement(onboarding.BlockedBookLink, {
          books,
          period: '2026-12',
          target: { kind: 'books', book_id, period },
          onPick: vi.fn(),
        }),
      );
    expect(render('second', '2026-12')).toContain('处理「second」分工');
    expect(render('foreign', '2026-12')).toBe('');
    expect(render('second', '2026-11')).toBe('');
  });

  it('未开账时按开账权限显示办理入口或联系提示', () => {
    const render = (canCreate: boolean) =>
      renderToStaticMarkup(
        createElement(MissingBook, { period: '2026-12', canCreate, onCreate: vi.fn() }),
      );
    expect(render(true)).toContain('新建账套');
    expect(render(true)).toContain('2026-12');
    expect(render(false)).toContain('联系共享中心管理员');
    expect(render(false)).not.toContain('<button');
  });

  it('文件导入可开工不代表首单通过，仅授权账号可改资料来源', () => {
    const render = (patch: Partial<onboarding.CompanyOnboarding>) =>
      renderToStaticMarkup(
        createElement(onboarding.IntakeSettings, {
          session,
          checklist: { ...checklist, ...patch },
          onSaved: vi.fn(),
          onBusy: vi.fn(),
        }),
      );
    const html = render({});
    expect(html).toContain('文件导入');
    expect(html).toContain('可开工');
    expect(html).toContain('仅可试办');
    expect(render({ can_start: false })).toContain('请先完成配置');
    expect(render({ trial_verified: true, ready: true })).toContain('可正式办理');
    expect(render({ can_start: false, trial_verified: true })).not.toContain('可正式办理');
    expect(html).toContain('首单待验证');
    expect(html).toContain('修改资料来源');
    expect(render({ trial_verified: true })).toContain('首单已验证');
    expect(render({ can_change_intake: false })).not.toContain('修改资料来源');
    expect(render({ active: false })).not.toContain('可开工');
    expect(render({ active: false })).not.toContain('修改资料来源');
  });
});
