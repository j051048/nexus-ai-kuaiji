import { describe, expect, it } from 'vitest';
import { monthlyStages } from './monthly-stage-guide';
import type { MonthlyClientRow } from './monthly-workbench-types';

const base: MonthlyClientRow = {
  row_key: 'book-1',
  company_id: 'company-1',
  company_name: '合成企业',
  book_id: 'book-1',
  book_name: '合成账套',
  ledger_id: null,
  period: '2026-10',
  status: 'open',
  materials: { sources: 2, business_pending: 1, intake_pending: 0, missing: 0 },
  drafts: { pending: 1, approved: 0, exported: 0 },
  exceptions: { open: 0, awaiting_info: 0, overdue: 0 },
  delivery: { unverified: 0, unknown: 0, differences: 0, verified: 0 },
  closing: { state: 'recheck', blockers: 1, snapshot_id: null },
  efficiency: { reviews: 0, manual_actions: 0, handling_seconds: null },
  permissions: { edit: true, review: true, export: true, manage: true },
  service_plan: {
    version: 3,
    lead_user_id: 'u1',
    reviewer_user_id: 'u2',
    backup_user_id: null,
    contact_user_id: null,
    due_on: '2026-11-10',
  },
  material_requests: null,
  warnings: [],
  work: { owner: '会计', due_on: null, reason: '待复核', target: 'review', label: '会计复核' },
};

describe('monthlyStages', () => {
  it('projects six stages without inventing a second business state', () => {
    const opened: string[] = [];
    const stages = monthlyStages(base, (destination) => opened.push(destination.view));
    expect(stages.map((stage) => stage.key)).toEqual([
      'intake',
      'reconcile',
      'prepare',
      'review',
      'delivery',
      'archive',
    ]);
    expect(stages.filter((stage) => stage.current).map((stage) => stage.key)).toEqual(['review']);
    expect(stages.find((stage) => stage.key === 'review')?.primary).toBe('1 待审');
    stages.find((stage) => stage.key === 'review')?.onOpen?.();
    expect(opened).toEqual(['review']);
  });

  it('uses attention order when the server has no next target', () => {
    const stages = monthlyStages(
      { ...base, work: undefined, exceptions: { ...base.exceptions, open: 2 } },
      () => {},
    );
    expect(stages.find((stage) => stage.current)?.key).toBe('reconcile');
    expect(stages.find((stage) => stage.key === 'reconcile')?.attention).toBe(true);
  });

  it('does not provide a destination when the server withholds that scope', () => {
    const stages = monthlyStages(
      {
        ...base,
        permissions: { ...base.permissions, review: false },
        work: undefined,
      },
      () => {},
    );
    expect(stages.find((stage) => stage.key === 'review')?.onOpen).toBeUndefined();
    expect(stages.find((stage) => stage.key === 'archive')?.onOpen).toBeUndefined();
  });

  it('反例 E1：一份来源、缺失数 0 但 required_pending=1 或待验收时，资料收集不得报完成', () => {
    const opened: string[] = [];
    const stages = monthlyStages(
      {
        ...base,
        work: undefined,
        materials: { sources: 1, business_pending: 0, intake_pending: 0, missing: 0 },
        material_requests: { total: 2, pending: 0, submitted: 1, accepted: 1, required_pending: 1 },
      },
      (destination) => opened.push(destination.view),
    );
    const intake = stages.find((stage) => stage.key === 'intake')!;
    expect(intake.done).toBe(false);
    expect(intake.attention).toBe(true);
    expect(intake.onOpen).toBeTypeOf('function');
    intake.onOpen?.();
    expect(opened.length).toBe(1);
  });

  it('反例 E2：有来源但待移交/待审/已审/已导出均为 0（无制单依据）时，凭证准备不得报完成', () => {
    const stages = monthlyStages(
      {
        ...base,
        work: undefined,
        materials: { sources: 1, business_pending: 0, intake_pending: 0, missing: 0 },
        drafts: { pending: 0, approved: 0, exported: 0 },
      },
      () => {},
    );
    const prepare = stages.find((stage) => stage.key === 'prepare')!;
    expect(prepare.done).toBe(false);
    expect(prepare.attention).toBe(true);
  });

  it('反例 E3：期间已关但交付结果未知或缺核验归档依据时，确认归档不得报完成', () => {
    const unknownDelivery = monthlyStages(
      {
        ...base,
        work: undefined,
        status: 'closed',
        closing: { state: 'closed', blockers: 0, snapshot_id: 'snap-1' },
        delivery: { unverified: 0, unknown: 1, differences: 0, verified: 0 },
      },
      () => {},
    );
    const archive1 = unknownDelivery.find((stage) => stage.key === 'archive')!;
    expect(archive1.done).toBe(false);
    expect(archive1.attention).toBe(true);

    const noEvidence = monthlyStages(
      {
        ...base,
        work: undefined,
        status: 'closed',
        closing: { state: 'closed', blockers: 0, snapshot_id: 'snap-1' },
        delivery: { unverified: 0, unknown: 0, differences: 0, verified: 0 },
      },
      () => {},
    );
    const archive2 = noEvidence.find((stage) => stage.key === 'archive')!;
    expect(archive2.done).toBe(false);
  });

  it('反例 E4：仅汇总权或未知分母时不得算 0 或完成，且不附送原件/操作入口权限', () => {
    const stages = monthlyStages(
      {
        ...base,
        work: undefined,
        materials: { sources: null, business_pending: null, intake_pending: null, missing: null },
        drafts: { pending: null, approved: null, exported: null },
        exceptions: { open: null, awaiting_info: null, overdue: null },
        delivery: { unverified: null, unknown: null, differences: null, verified: null },
        closing: { state: 'restricted', blockers: null, snapshot_id: null },
        permissions: { edit: false, review: false, export: false, manage: false },
      },
      () => {},
    );
    for (const stage of stages) {
      expect(stage.done).toBe(false);
      expect(stage.onOpen).toBeUndefined();
    }
  });
});
