import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { ArchiveCenter } from './ArchiveCenter';
import {
  ARCHIVE_STATEMENT_FALLBACK,
  archiveCreateBlocker,
  archiveStateLabel,
  archiveStatusLabel,
  bookOptionLabel,
  shortDigest,
} from './archive-types';
import { demoBusinessMenus } from './documents-types';
import { workspaceUsesBook, workspaceViews } from './workspace-route';
import { navigationCurrent, navigationParents } from './workspace-navigation';
import { workspaceViewLabels } from './workspace-labels';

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

describe('D4 电子凭证档案中心接入', () => {
  it('archive 视图登记为独立任务屏并归属单据工作台导航', () => {
    expect(workspaceViews).toContain('archive');
    expect(workspaceUsesBook('archive')).toBe(false);
    expect(navigationParents.archive).toBe('documents');
    expect(navigationCurrent('archive')).toBe('documents');
    expect(workspaceViewLabels.archive).toBe('电子凭证档案中心');
  });

  it('单据工作台的电子凭证归档入口已改为真实实现并指向 archive 视图', () => {
    const item = demoBusinessMenus.find((entry) => entry.id === 'voucher-archive');
    expect(item).toBeDefined();
    expect(item?.state).toBe('implemented');
    expect(item?.view).toBe('archive');
    expect(item?.fallbackView).toBeUndefined();
    expect(item?.note).toContain('只增不改');
    expect(item?.note).toContain('PDF/A、OFD、电子签章与可信时间戳尚未提供');
  });

  it('客户端校验与展示辅助不伪装能力，缺件与完整格式限制如实说明', () => {
    expect(archiveStatusLabel('current')).toBe('当前版本');
    expect(archiveStatusLabel('superseded')).toBe('已被替代');
    expect(archiveStateLabel('captured')).toBe('已归档');
    expect(archiveStateLabel('missing')).toBe('缺件');
    expect(shortDigest(null)).toBe('—');
    expect(shortDigest('a'.repeat(64), 12)).toBe('aaaaaaaaaaaa…');
    expect(bookOptionLabel({ name: '演示账套', period: '2026-11', company_name: '演示公司' })).toBe(
      '演示账套 · 演示公司 · 2026-11',
    );
    expect(ARCHIVE_STATEMENT_FALLBACK).toContain('不包含 PDF/A、OFD');
    expect(
      archiveCreateBlocker({
        canArchive: false,
        hasPackage: true,
        hasBlockers: false,
        reason: '归档说明',
        confirmed: true,
      }),
    ).toContain('没有该账套的归档/导出权限');
    expect(
      archiveCreateBlocker({
        canArchive: true,
        hasPackage: false,
        hasBlockers: false,
        reason: '归档说明',
        confirmed: true,
      }),
    ).toContain('尚无冻结的月度交付包');
    expect(
      archiveCreateBlocker({
        canArchive: true,
        hasPackage: true,
        hasBlockers: true,
        reason: '归档说明',
        confirmed: true,
      }),
    ).toContain('存在阻断项');
    expect(
      archiveCreateBlocker({
        canArchive: true,
        hasPackage: true,
        hasBlockers: false,
        reason: '  ',
        confirmed: true,
      }),
    ).toContain('不少于 3 个字符');
    expect(
      archiveCreateBlocker({
        canArchive: true,
        hasPackage: true,
        hasBlockers: false,
        reason: '归档说明',
        confirmed: false,
      }),
    ).toContain('请确认');
    expect(
      archiveCreateBlocker({
        canArchive: true,
        hasPackage: true,
        hasBlockers: false,
        reason: '归档说明',
        confirmed: true,
      }),
    ).toBe('');
  });

  it('首屏如实声明归档边界与权限提示', () => {
    const html = renderToStaticMarkup(createElement(ArchiveCenter, { session: session as never }));
    expect(html).toContain('D4 · 电子凭证档案中心');
    expect(html).toContain('电子凭证档案中心');
    expect(html).toContain('不包含 PDF/A、OFD、电子签章或可信时间戳');
    expect(html).toContain('正在读取账套');
    expect(html).toContain('请选择账套查看归档');
    expect(html).not.toContain('PDF/A 已生成');
  });
});
