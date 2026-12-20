import type { LedgerSection } from './ledgers-types';
import type { WorkPerspectiveId } from './work-perspectives';

export type LedgerAreaId = 'today' | 'documents' | 'treasury' | 'closing' | 'management';

export interface LedgerArea {
  id: LedgerAreaId;
  label: string;
  description: string;
  sections: readonly LedgerSection[];
}

/** 会计日常操作按五个办理区组织；后台配置、评测与连接器集中在集团管理。 */
export const ledgerAreas: readonly LedgerArea[] = [
  {
    id: 'today',
    label: '今日工作',
    description: '待办单据与异常处理',
    sections: ['documents', 'exceptions'],
  },
  {
    id: 'documents',
    label: '单据处理',
    description: '欠费、付款与计提摊销台账',
    sections: ['arrears', 'payment', 'accrual'],
  },
  {
    id: 'treasury',
    label: '资金与对账',
    description: '银行流水自动化与对账分析',
    sections: ['automation', 'analytics'],
  },
  {
    id: 'closing',
    label: '核算与月结',
    description: '结账指标、税务与账务导出',
    sections: ['metrics', 'tplus', 'tax', 'stamp-duty'],
  },
  {
    id: 'management',
    label: '集团管理',
    description: '连接器、工资与 Agent 评测等后台配置',
    sections: ['connectors', 'payroll', 'agent-eval'],
  },
];

/** 每个岗位视角默认保留的业务分区；集团管理区另由管理层权限控制。 */
const perspectiveSections: Record<WorkPerspectiveId, readonly LedgerSection[]> = {
  cashier: ['documents', 'exceptions', 'arrears', 'payment', 'automation', 'analytics'],
  accountant: [
    'documents',
    'exceptions',
    'arrears',
    'payment',
    'accrual',
    'automation',
    'analytics',
    'metrics',
    'tplus',
    'tax',
    'stamp-duty',
  ],
  tax: ['documents', 'exceptions', 'automation', 'analytics', 'metrics', 'tax', 'stamp-duty'],
  reviewer: [
    'documents',
    'exceptions',
    'arrears',
    'metrics',
    'analytics',
    'tplus',
    'tax',
    'stamp-duty',
  ],
  archive: ['documents', 'exceptions', 'analytics', 'tplus'],
  management: [
    'documents',
    'exceptions',
    'arrears',
    'payment',
    'accrual',
    'automation',
    'analytics',
    'metrics',
    'tplus',
    'tax',
    'stamp-duty',
    'connectors',
    'payroll',
    'agent-eval',
  ],
};

const managementSections: readonly LedgerSection[] = ledgerAreas.find(
  (area) => area.id === 'management',
)!.sections;

export function visibleLedgerAreas(options: {
  perspective?: WorkPerspectiveId | null;
  canOpenOperations?: boolean;
}): LedgerArea[] {
  const { perspective, canOpenOperations = false } = options;
  const allowed = new Set<LedgerSection>(
    perspective ? perspectiveSections[perspective] : ledgerAreas.flatMap((area) => area.sections),
  );
  // 集团管理区由事务所管理权限控制，不随岗位视角筛选；否则有权限的管理者
  // 在默认视角下无法进入连接器等后台配置入口。
  if (canOpenOperations) {
    for (const id of managementSections) allowed.add(id);
  }
  return ledgerAreas
    .filter((area) => area.id !== 'management' || canOpenOperations)
    .map((area) => ({
      ...area,
      sections: area.sections.filter(
        (id) => allowed.has(id) && (area.id !== 'management' || canOpenOperations),
      ),
    }))
    .filter((area) => area.sections.length > 0);
}

export function visibleLedgerSectionIds(options: {
  perspective?: WorkPerspectiveId | null;
  canOpenOperations?: boolean;
}): LedgerSection[] {
  return visibleLedgerAreas(options).flatMap((area) => [...area.sections]);
}

/** 旧链接或外部跳转指向当前岗位不可见的分区时，回退到业务单据，避免空白页。 */
export function resolveLedgerSection(
  requested: LedgerSection,
  options: { perspective?: WorkPerspectiveId | null; canOpenOperations?: boolean },
): LedgerSection {
  const visible = visibleLedgerSectionIds(options);
  return visible.includes(requested) ? requested : 'documents';
}

export { managementSections };
