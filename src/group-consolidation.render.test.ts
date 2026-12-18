import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { GroupConsolidationWorkpaperView } from './group-consolidation';
import type { GroupWorkpaper } from './group-consolidation';

function baseWorkpaper(overrides: Partial<GroupWorkpaper> = {}): GroupWorkpaper {
  return {
    id: 'wp-1',
    group_id: 'group-1',
    period: '2026-10',
    version: 1,
    status: 'reviewed',
    scope_id: 'scope-1',
    scope_version: 1,
    scope_sha256: 'a'.repeat(64),
    mapping_id: null,
    mapping_version: null,
    content_sha256: 'b'.repeat(64),
    manifest_sha256: 'c'.repeat(64),
    freeze_version: 1,
    frozen_at: '2026-10-31T08:00:00Z',
    frozen: true,
    freshness: {
      applicable: true,
      fresh: true,
      state: 'fresh',
      code: null,
      reasons: [],
      action: {
        kind: 'regenerate_workpaper',
        method: 'POST',
        path: '/api/group-consolidation/groups/group-1/workpapers',
        label: '重新生成底稿',
        steps: [
          '重新生成底稿：按当前合并范围、科目映射、正式报表与已批准调整重新汇总并冻结来源清单',
          '对重新生成的底稿重新执行独立复核',
        ],
      },
      regenerate: { group_id: 'group-1', period: '2026-10', current_scope_version: 1 },
    },
    scope_complete: true,
    full_group: true,
    disclaimer:
      '本底稿覆盖合并范围内全部成员企业，为全集团合并口径（管理口径，不构成法定审计报告）',
    report_label: '2026-10 全集团合并底稿（管理口径）',
    published: true,
    published_by: 'u-manager',
    published_at: '2026-10-31T09:00:00Z',
    publish_note: '已发布',
    created_by: 'u-preparer',
    created_at: '2026-10-31T07:00:00Z',
    reviewed_by: 'u-manager',
    reviewed_at: '2026-10-31T08:30:00Z',
    summary: {
      assets_cents: 123456_78,
      liabilities_cents: 20000_00,
      equity_cents: 100000_00,
      unclosed_profit_cents: 3456_78,
      revenue_cents: 50000_00,
      expense_cents: 30000_00,
      profit_cents: 20000_00,
      minority_net_assets_cents: 5000_00,
      minority_profit_cents: 1000_00,
      checks_passed: true,
    },
    manifest: {
      manifest_version: 1,
      reports: [{ company_id: 'c-parent', company_name: '母公司', report_version: 2 }],
      adjustments: [{ id: 'adj-1', description: '内部往来抵销' }],
      excluded_adjustments: [],
      vouchers: [{ voucher_id: 'v-1', company_id: 'c-parent', adjustment_id: 'adj-1' }],
      ledger_books: [{ company_id: 'c-parent', book_id: 'book-1', digest: 'd'.repeat(64) }],
      completeness: {
        complete: true,
        included: [{ company_id: 'c-parent', company_name: '母公司' }],
        excluded: [],
      },
    },
    ...overrides,
  };
}

describe('GroupConsolidationWorkpaperView', () => {
  it('完整范围的新鲜底稿标注全集团口径并展示冻结摘要与汇总', () => {
    const html = renderToStaticMarkup(
      createElement(GroupConsolidationWorkpaperView, { workpaper: baseWorkpaper() }),
    );
    expect(html).toContain('data-freshness="fresh"');
    expect(html).toContain('data-full-group="true"');
    expect(html).toContain('全集团合并底稿');
    expect(html).not.toContain('不代表全集团');
    expect(html).toContain('冻结清单 v1');
    expect(html).toContain('来源适用（已冻结）');
    expect(html).toContain('123,456.78 元');
    expect(html).toContain('已纳入抵销调整 1 条');
    expect(html).toContain('来源凭证 1 张');
    expect(html).not.toContain('data-reason-code');
  });

  it('失效底稿展示差异原因、责任人与重新生成底稿入口并禁止发布/导出', () => {
    const stale = baseWorkpaper({
      status: 'reviewed',
      full_group: false,
      scope_complete: false,
      report_label: '2026-10 合并底稿（范围不完整，不代表全集团）',
      disclaimer: '本底稿未覆盖全部成员企业，不代表全集团合并结果',
      freshness: {
        applicable: true,
        fresh: false,
        state: 'stale',
        code: 'WORKPAPER_STALE',
        reasons: [
          {
            code: 'scope_changed',
            label: '合并范围已变化（版本 1 → 2）',
            responsible: [{ user_id: 'u-manager', role: '范围版本创建人' }],
            details: { previous_scope_version: 1, current_scope_version: 2 },
          },
          {
            code: 'source_voucher_reversed',
            label: '调整来源凭证已红冲：v-1',
            responsible: [{ user_id: 'u-reviewer', role: '红冲凭证过账人' }],
            details: { voucher_id: 'v-1', reversal_voucher_id: 'v-rev-1' },
          },
        ],
        action: {
          kind: 'regenerate_workpaper',
          method: 'POST',
          path: '/api/group-consolidation/groups/group-1/workpapers',
          label: '重新生成底稿',
          steps: [
            '重新生成底稿：按当前合并范围、科目映射、正式报表与已批准调整重新汇总并冻结来源清单',
          ],
        },
        regenerate: { group_id: 'group-1', period: '2026-10', current_scope_version: 2 },
      },
    });
    let regenerated = 0;
    const html = renderToStaticMarkup(
      createElement(GroupConsolidationWorkpaperView, {
        workpaper: stale,
        onRegenerate: () => {
          regenerated += 1;
        },
        onPublish: () => undefined,
        onExport: () => undefined,
      }),
    );
    expect(html).toContain('data-freshness="stale"');
    expect(html).toContain('来源已失效');
    expect(html).toContain('不代表全集团合并结果');
    expect(html).toContain('data-reason-code="scope_changed"');
    expect(html).toContain('范围版本创建人 u-manager');
    expect(html).toContain('红冲凭证过账人 u-reviewer');
    expect(html).toContain('previous_scope_version=1');
    expect(html).toContain('重新生成底稿');
    expect(html).toContain('不得复核/发布/导出');
    expect(html).toMatch(/<button type="button" disabled=""[^>]*>发布底稿<\/button>/);
    expect(html).toMatch(/<button type="button" disabled=""[^>]*>导出底稿<\/button>/);
    expect(regenerated).toBe(0);
  });

  it('历史未冻结底稿不展示冻结清单、不补造指纹并提示重新生成', () => {
    const legacy = baseWorkpaper({
      frozen: false,
      freeze_version: null,
      frozen_at: null,
      manifest_sha256: null,
      manifest: null,
      full_group: false,
      scope_complete: false,
      report_label: '2026-10 历史底稿（未冻结来源清单，不代表全集团）',
      disclaimer: '历史底稿未冻结来源清单，不代表全集团合并结果，不得补造；请重新生成底稿',
      freshness: {
        applicable: false,
        fresh: false,
        state: 'legacy',
        code: 'WORKPAPER_UNFROZEN',
        reasons: [
          {
            code: 'WORKPAPER_UNFROZEN',
            label: '历史底稿未冻结来源清单（版本升级前生成），不得补造；请重新生成底稿',
            responsible: [],
            details: { workpaper_id: 'wp-1', version: 1 },
          },
        ],
        action: {
          kind: 'regenerate_workpaper',
          method: 'POST',
          path: '/api/group-consolidation/groups/group-1/workpapers',
          label: '重新生成底稿',
          steps: [
            '重新生成底稿：按当前合并范围、科目映射、正式报表与已批准调整重新汇总并冻结来源清单',
          ],
        },
        regenerate: { group_id: 'group-1', period: '2026-10', current_scope_version: 1 },
      },
    });
    const html = renderToStaticMarkup(
      createElement(GroupConsolidationWorkpaperView, { workpaper: legacy }),
    );
    expect(html).toContain('data-freshness="legacy"');
    expect(html).toContain('data-frozen="false"');
    expect(html).toContain('不得补造');
    expect(html).toContain('没有冻结的来源清单');
    expect(html).not.toContain('来源凭证 1 张');
    expect(html).toContain('重新生成底稿');
    expect(html).toMatch(/<button type="button" disabled=""[^>]*>重新生成底稿<\/button>/);
  });

  it('受限成员底稿展示裁剪提示并隐藏被权限屏蔽的汇总数', () => {
    const redacted = baseWorkpaper({
      summary: {
        redacted: true,
        available: false,
        reason: '存在无权查看的成员企业，汇总数已按权限隐藏，避免反推无权成员金额',
      },
      manifest: null,
      redaction: {
        applied: true,
        readable_entity_count: 1,
        restricted_entity_count: 1,
        aggregate_available: false,
        notice:
          '已按当前账号的成员企业账套读取权限裁剪底稿内容与来源清单；无权查看的成员企业信息不会展示',
      },
    });
    const html = renderToStaticMarkup(
      createElement(GroupConsolidationWorkpaperView, { workpaper: redacted }),
    );
    expect(html).toContain('已按当前账号的成员企业账套读取权限裁剪底稿内容与来源清单');
    expect(html).toContain('可读成员 1 家');
    expect(html).toContain('受限成员 1 家');
    expect(html).toContain('汇总数已按权限隐藏');
    expect(html).toContain('冻结来源清单已按当前账号权限裁剪或隐藏');
    expect(html).not.toContain('未通过');
    expect(html).not.toContain('123,456.78 元');
    expect(html).not.toContain('来源凭证 1 张');
  });
});

it('缺项与零值有别，负数按分显示', () => {
  const model = baseWorkpaper();
  model.summary = {
    ...model.summary,
    revenue_cents: -101,
    assets_cents: undefined,
    expense_cents: 0,
  };
  const html = renderToStaticMarkup(
    createElement(GroupConsolidationWorkpaperView, { workpaper: model }),
  );
  expect(html).toContain('— 元');
  expect(html).toContain('-1.01 元');
  expect(html).toContain('0.00 元');
});
