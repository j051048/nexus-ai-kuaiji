import type { AgentNavigationView } from './AgentNavigation';
import {
  navigationAllowed,
  navigationItem,
  type NavigationCapabilities,
  type NavigationId,
  type PresentationNavItem,
} from './workspace-navigation';
import type { PresentationRole } from './workspace-types';

/**
 * Demo-aligned job perspectives. They only project existing navigation entries
 * and never grant API permissions: every action is still authorized by the
 * signed-in capability role on the server.
 */
export type WorkPerspectiveId =
  'cashier' | 'accountant' | 'tax' | 'reviewer' | 'archive' | 'management';

export type WorkPerspective = {
  id: WorkPerspectiveId;
  label: string;
  title: string;
  focus: string;
  duty: string;
  nav: AgentNavigationView[];
};

export const workPerspectives: readonly WorkPerspective[] = [
  {
    id: 'cashier',
    label: '出纳',
    title: '出纳工作台',
    focus: '收款到账、付款执行与银行对账，资金动作留痕。',
    duty: '按已批准单据办理收付款并登记银行流水，不修改业务单据与会计科目。',
    nav: ['documents', 'business', 'monthly', 'cases'],
  },
  {
    id: 'accountant',
    label: '核算会计',
    title: '核算会计工作台',
    focus: '审核单据、生成凭证、月结与对账，异常集中处理。',
    duty: '审核收入确认、收款核销与计提摊销单据，复核通过后生成凭证并完成对账。',
    nav: ['home', 'documents', 'accounting', 'business', 'cases', 'monthly'],
  },
  {
    id: 'tax',
    label: '税务会计',
    title: '税务会计工作台',
    focus: '报税底稿、税金计提与发票核对。',
    duty: '依据已复核凭证和票据计算当期税费、准备申报底稿，并登记申报与缴纳结果。',
    nav: ['documents', 'monthly', 'accounting', 'cases'],
  },
  {
    id: 'reviewer',
    label: '财务主管',
    title: '财务主管工作台',
    focus: '独立复核、关账与交付把关。',
    duty: '对单据与高风险事项独立复核；同一人不得复核自己提交的单据。',
    nav: ['review', 'documents', 'cases', 'monthly', 'accounting'],
  },
  {
    id: 'archive',
    label: '档案员',
    title: '档案工作台',
    focus: '凭证归档、报表冻结与交付留痕。',
    duty: '核对归档完整性与版本，管理交付包的签收、下载与归档记录。',
    nav: ['documents', 'accounting', 'monthly', 'cases'],
  },
  {
    id: 'management',
    label: '管理层',
    title: '管理层工作台',
    focus: '集团经营、月结进度与风险。',
    duty: '查看集团经营、月结进度与风险清单，不直接制单或变更账务。',
    nav: ['insights', 'firm', 'documents', 'accounting', 'monthly', 'cases'],
  },
];

export function isWorkPerspectiveId(value: unknown): value is WorkPerspectiveId {
  return workPerspectives.some((item) => item.id === value);
}

export function perspectiveById(id: WorkPerspectiveId): WorkPerspective {
  const found = workPerspectives.find((item) => item.id === id);
  if (!found) throw new Error(`未知岗位视角：${id}`);
  return found;
}

/** Professional capability roles start in a matching demo perspective. */
export function defaultWorkPerspective(role: PresentationRole): WorkPerspectiveId | null {
  if (role === 'accountant') return 'accountant';
  if (role === 'reviewer') return 'reviewer';
  if (role === 'firm_owner' || role === 'admin') return 'reviewer';
  return null;
}

export function allowedPerspectives(role: PresentationRole, grants?: string[]) {
  const fallback = defaultWorkPerspective(role);
  const enabled =
    grants ??
    (role === 'firm_owner' || role === 'admin' ? workPerspectives.map((p) => p.id) : [fallback]);
  return workPerspectives.filter((item) => item.id !== 'management' && enabled.includes(item.id));
}

export function activePerspectiveFor(
  role: PresentationRole,
  grants?: string[],
  selected?: string | null,
): WorkPerspectiveId | null {
  const allowed = allowedPerspectives(role, grants);
  return (
    allowed.find((p) => p.id === selected)?.id ??
    allowed.find((p) => p.id === defaultWorkPerspective(role))?.id ??
    allowed[0]?.id ??
    null
  );
}

export function perspectiveNav(
  id: WorkPerspectiveId,
  capabilities: NavigationCapabilities,
  role?: PresentationRole,
): PresentationNavItem[] {
  return perspectiveById(id)
    .nav.map((view) => navigationItem(view as NavigationId, role))
    .filter((item) => navigationAllowed(item, capabilities));
}
