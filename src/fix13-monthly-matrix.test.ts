import { describe, expect, it } from 'vitest';
import { monthlyMatrixStages, monthlyStages } from './monthly-stage-guide';
import type { MonthlyClientRow } from './monthly-workbench-types';

const realApiRow: MonthlyClientRow = {
  row_key: 'book-real-1',
  company_id: 'comp-1',
  company_name: '企业一',
  book_id: 'book-real-1',
  book_name: '企业一-10月',
  ledger_id: 'ledger-1',
  period: '2026-10',
  status: 'closed',
  materials: { sources: 2, business_pending: 0, intake_pending: null, missing: 0 },
  drafts: { pending: 0, approved: 0, exported: 2 },
  exceptions: { open: 0, awaiting_info: 0, overdue: 0 },
  delivery: { unverified: 0, unknown: 0, differences: 0, verified: 1 },
  closing: { state: 'closed', blockers: null, snapshot_id: 'snap-1' },
  efficiency: { reviews: 2, manual_actions: 1, handling_seconds: 120 },
  permissions: { edit: true, review: true, export: true, manage: true },
  material_requests: null,
  warnings: [],
  stage_summary: {
    materials: { status: 'done', label: '已完成', detail: '2 份来源 · 无缺件', target: 'business' },
    reconcile: { status: 'done', label: '已完成', detail: '银行核销与异常已清零', target: 'cases' },
    review: { status: 'done', label: '已完成', detail: '已审/导出 2 笔', target: 'review' },
    tax: {
      status: 'done',
      label: '已完成',
      detail: '底稿已复核并核验申报',
      target: 'delivery',
      section: 'tax',
    },
    delivery: { status: 'done', label: '已完成', detail: '1 批回执已核验', target: 'delivery' },
    archive: {
      status: 'done',
      label: '已完成',
      detail: '已锁期并完成归档交付包',
      target: 'closing',
    },
  },
};

describe('FIX13 P0-04 月结六列矩阵与服务端权威完成信号', () => {
  it('真实后端返回 intake_pending=null 与 closing.blockers=null 时，依据服务端 stage_summary 可正常完成资料收集与归档', () => {
    const stages = monthlyStages(realApiRow, () => {});
    expect(stages.find((s) => s.key === 'intake')?.done).toBe(true);
    expect(stages.find((s) => s.key === 'archive')?.done).toBe(true);
  });

  it('主管总表展示六列（资料收集、银行核销、凭证复核、税务核对、T+交接、归档）且税务列可独立下钻', () => {
    const opened: { view: string; section?: string }[] = [];
    const cols = monthlyMatrixStages(realApiRow, (dest) =>
      opened.push({ view: dest.view, section: dest.section }),
    );
    expect(cols.map((c) => c.label)).toEqual([
      '资料收集',
      '银行核销',
      '凭证复核',
      '税务核对',
      'T+交接',
      '归档',
    ]);
    expect(cols.every((c) => c.done)).toBe(true);
    cols.find((c) => c.label === '税务核对')?.onOpen?.();
    expect(opened).toEqual([{ view: 'delivery', section: 'tax' }]);
  });
});
