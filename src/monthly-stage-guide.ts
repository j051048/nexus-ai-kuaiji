import {
  monthlyClosingLabel,
  monthlyCount,
  monthlyRowDestination,
  type MonthlyClientRow,
  type MonthlyDestination,
  type MonthlyStageSummaryKey,
} from './monthly-workbench-types';

export type MonthlyStageKey =
  'intake' | 'reconcile' | 'prepare' | 'review' | 'delivery' | 'archive';

export type MonthlyMatrixStageKey = MonthlyStageSummaryKey;

export interface MonthlyStage {
  key: MonthlyStageKey;
  label: string;
  primary: string;
  secondary: string;
  attention: boolean;
  done: boolean;
  current: boolean;
  onOpen?: () => void;
}

export interface MonthlyMatrixStage {
  key: MonthlyMatrixStageKey;
  label: string;
  primary: string;
  secondary: string;
  attention: boolean;
  done: boolean;
  current: boolean;
  onOpen?: () => void;
}

function zero(value: number | null | undefined): boolean {
  return value != null && Number.isSafeInteger(value) && value === 0;
}

function positive(value: number | null | undefined): boolean {
  return value != null && Number.isSafeInteger(value) && value > 0;
}

/**
 * Projects the six monthly stages from the same server-owned counts the
 * workbench already uses. This is a navigation projection only: it does not
 * create a second business state machine or grant any permission.
 */
export function monthlyStages(
  row: MonthlyClientRow,
  open: (destination: MonthlyDestination) => void,
): MonthlyStage[] {
  const sources = row.materials.sources;
  const pending = row.drafts.pending;
  const approved = row.drafts.approved;
  const exported = row.drafts.exported;
  const delivery = row.delivery;
  const reqPending = row.material_requests?.required_pending;
  const reqSubmitted = row.material_requests?.submitted;
  const intakePending = row.materials.intake_pending;
  const summary = row.stage_summary;
  const hasVoucherEvidence = positive(approved) || positive(exported);
  const noVoucherEvidenceYet =
    positive(sources) &&
    zero(row.materials.business_pending) &&
    zero(pending) &&
    zero(approved) &&
    zero(exported);
  const deliveryVerifiedClean =
    zero(delivery.unverified) &&
    zero(delivery.unknown) &&
    zero(delivery.differences) &&
    positive(delivery.verified);
  const closedWithoutArchiveEvidence = summary?.archive
    ? summary.archive.status === 'attention' && row.closing.state === 'closed'
    : row.closing.state === 'closed' && !deliveryVerifiedClean;
  const intakeDone = summary?.materials
    ? summary.materials.status === 'done'
    : positive(sources) &&
      zero(row.materials.missing) &&
      zero(intakePending) &&
      !positive(reqPending) &&
      !positive(reqSubmitted);
  const intakeAttention = summary?.materials
    ? summary.materials.status === 'attention'
    : positive(row.materials.missing) ||
      positive(reqPending) ||
      positive(reqSubmitted) ||
      positive(intakePending);
  const archiveDone = summary?.archive
    ? summary.archive.status === 'done'
    : row.closing.state === 'closed' && zero(row.closing.blockers) && deliveryVerifiedClean;
  const archiveAttention = summary?.archive
    ? summary.archive.status === 'attention' || summary.archive.status === 'restricted'
    : row.closing.state === 'recheck' ||
      row.closing.state === 'restricted' ||
      closedWithoutArchiveEvidence;
  const stages: Omit<MonthlyStage, 'current' | 'onOpen'>[] = [
    {
      key: 'intake',
      label: '资料收集',
      primary: `${monthlyCount(sources)} 份来源`,
      secondary: summary?.materials?.detail
        ? summary.materials.detail
        : `待补资料 ${monthlyCount(row.materials.missing)} · 必交未齐 ${monthlyCount(reqPending)} · 待验收 ${monthlyCount(reqSubmitted)}`,
      attention: intakeAttention,
      done: intakeDone,
    },
    {
      key: 'reconcile',
      label: '差异核对',
      primary: `${monthlyCount(row.exceptions.open)} 未结`,
      secondary: `差异 ${monthlyCount(delivery.differences)} · 待补件 ${monthlyCount(row.exceptions.awaiting_info)}`,
      attention: positive(row.exceptions.open) || positive(delivery.differences),
      done: zero(row.exceptions.open) && zero(delivery.differences),
    },
    {
      key: 'prepare',
      label: '凭证准备',
      primary: noVoucherEvidenceYet
        ? '尚无制单依据'
        : `${monthlyCount(row.materials.business_pending)} 待移交`,
      secondary: noVoucherEvidenceYet
        ? '已收来源但尚未生成凭证草稿或已审凭证'
        : `待审凭证 ${monthlyCount(pending)}`,
      attention: positive(row.materials.business_pending) || noVoucherEvidenceYet,
      done:
        positive(sources) &&
        zero(row.materials.business_pending) &&
        zero(pending) &&
        hasVoucherEvidence,
    },
    {
      key: 'review',
      label: '会计复核',
      primary: `${monthlyCount(pending)} 待审`,
      secondary: `已审待导出 ${monthlyCount(approved)} · 已导出 ${monthlyCount(exported)}`,
      attention: positive(pending),
      done: zero(pending) && hasVoucherEvidence,
    },
    {
      key: 'delivery',
      label: '交付核验',
      primary: `${monthlyCount(delivery.unverified)} 待核验`,
      secondary: `未知 ${monthlyCount(delivery.unknown)} · 差异 ${monthlyCount(delivery.differences)}`,
      attention:
        positive(delivery.unverified) ||
        positive(delivery.unknown) ||
        positive(delivery.differences),
      done: deliveryVerifiedClean,
    },
    {
      key: 'archive',
      label: '确认归档',
      primary: closedWithoutArchiveEvidence
        ? `${monthlyClosingLabel(row.closing.state)}（待补归档依据）`
        : monthlyClosingLabel(row.closing.state),
      secondary: summary?.archive?.detail
        ? summary.archive.detail
        : closedWithoutArchiveEvidence
          ? `已关账，但交付核验未齐（未知 ${monthlyCount(delivery.unknown)} · 待核验 ${monthlyCount(delivery.unverified)}）`
          : `未结阻断 ${monthlyCount(row.closing.blockers)}`,
      attention: archiveAttention,
      done: archiveDone,
    },
  ];
  const preferred =
    row.work?.target === 'service'
      ? 'intake'
      : row.work?.target === 'review'
        ? 'review'
        : row.work?.target === 'delivery'
          ? 'delivery'
          : undefined;
  const current =
    preferred ??
    stages.find((stage) => stage.attention)?.key ??
    stages.find((stage) => !stage.done)?.key ??
    'archive';
  const destinations: Record<
    MonthlyStageKey,
    [MonthlyDestination['view'], MonthlyDestination['filter']?]
  > = {
    intake: ['business'],
    reconcile: ['cases'],
    prepare: ['business'],
    review: ['review', 'pending'],
    delivery: ['delivery'],
    archive: ['closing'],
  };
  return stages.map((stage) => {
    const [view, filter] = destinations[stage.key];
    const destination = monthlyRowDestination(row, view, filter);
    return {
      ...stage,
      current: stage.key === current,
      ...(destination ? { onOpen: () => open(destination) } : {}),
    };
  });
}

const MATRIX_COLUMN_META: ReadonlyArray<{
  key: MonthlyMatrixStageKey;
  label: string;
  view: MonthlyDestination['view'];
  filter?: MonthlyDestination['filter'];
  section?: MonthlyDestination['section'];
}> = [
  { key: 'materials', label: '资料收集', view: 'business' },
  { key: 'reconcile', label: '银行核销', view: 'cases' },
  { key: 'review', label: '凭证复核', view: 'review', filter: 'pending' },
  { key: 'tax', label: '税务核对', view: 'delivery', section: 'tax' },
  { key: 'delivery', label: 'T+交接', view: 'delivery' },
  { key: 'archive', label: '归档', view: 'closing' },
];

export function monthlyMatrixStages(
  row: MonthlyClientRow,
  open: (destination: MonthlyDestination) => void,
): MonthlyMatrixStage[] {
  const fallback = new Map(monthlyStages(row, open).map((stage) => [stage.key, stage]));
  const items = MATRIX_COLUMN_META.map((meta) => {
    const srv = row.stage_summary?.[meta.key];
    const view = srv?.target ?? meta.view;
    const section = srv?.section ?? meta.section;
    let destination: MonthlyDestination | null = null;
    if (srv?.status !== 'restricted' && srv?.target !== null) {
      destination = monthlyRowDestination(row, view, meta.filter, section);
      if (
        !destination &&
        meta.key === 'materials' &&
        row.book_id &&
        (row.permissions.edit || row.permissions.review || row.permissions.manage)
      ) {
        destination = monthlyRowDestination(row, 'accounting');
      }
    }
    if (srv) {
      return {
        key: meta.key,
        label: meta.label,
        primary: srv.label,
        secondary: srv.detail,
        attention: srv.status === 'attention',
        done: srv.status === 'done',
        ...(destination ? { onOpen: () => open(destination!) } : {}),
      };
    }
    const fbKey: MonthlyStageKey =
      meta.key === 'materials'
        ? 'intake'
        : meta.key === 'tax'
          ? 'delivery'
          : (meta.key as MonthlyStageKey);
    const fb = fallback.get(fbKey);
    return {
      key: meta.key,
      label: meta.label,
      primary: meta.key === 'tax' ? '待核对' : (fb?.primary ?? '状态待核实'),
      secondary: fb?.secondary ?? '',
      attention: fb?.attention ?? false,
      done: meta.key === 'tax' ? false : (fb?.done ?? false),
      ...(destination ? { onOpen: () => open(destination) } : {}),
    };
  });
  const currentKey =
    items.find((item) => item.attention)?.key ?? items.find((item) => !item.done)?.key ?? 'archive';
  return items.map((item) => ({ ...item, current: item.key === currentKey }));
}
