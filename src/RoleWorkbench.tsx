import { useCallback, useEffect, useState } from 'react';
import {
  ArrowRight,
  ArrowUpRight,
  Bot,
  CheckCircle2,
  ClipboardList,
  Clock3,
  FileCheck2,
  ListChecks,
  RefreshCw,
  ScanLine,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
  Workflow,
} from 'lucide-react';
import { api, errorMessage } from './api';
import type { AgentNavigationView } from './AgentNavigation';
import type { Session } from './types';
import type { TaskKind, WorkspaceProfile, WorkspaceTask, WorkspaceTasks } from './workspace-types';
import {
  presentationRole,
  primaryNav,
  roleHome,
  type PresentationNavItem,
} from './workspace-presentation';
import { taskKindLabel } from './task-language';
import { taskStateLabel } from './workspace-types';
import {
  perspectiveById,
  perspectiveNav,
  workPerspectives,
  type WorkPerspectiveId,
} from './work-perspectives';
import { projectNavigationCapabilities } from './navigation-capabilities';
import './role-workbench.css';

type WorkbenchTab = 'queue' | 'agent' | 'flow';

const agentLanes: {
  kind: TaskKind;
  title: string;
  note: string;
  target: AgentNavigationView;
  icon: typeof Bot;
}[] = [
  { kind: 'ocr', title: '票据识别', note: '识别、查重与异常提示', target: 'queue', icon: ScanLine },
  {
    kind: 'proposal',
    title: 'AI 制单',
    note: '依据政策生成分录草稿',
    target: 'accounting',
    icon: Sparkles,
  },
  {
    kind: 'alert',
    title: '异常拦截',
    note: '交人工核查，不自动入账',
    target: 'cases',
    icon: TriangleAlert,
  },
  {
    kind: 'case',
    title: '人工核查',
    note: '补齐资料并确认责任',
    target: 'cases',
    icon: ClipboardList,
  },
  {
    kind: 'review',
    title: '会计复核',
    note: '复核确认后进入下一步',
    target: 'review',
    icon: ShieldCheck,
  },
  {
    kind: 'export',
    title: '报表与导出',
    note: '复核完成后按权限导出',
    target: 'accounting',
    icon: FileCheck2,
  },
  {
    kind: 'delivery',
    title: '交付归档',
    note: '冻结交付包与签收留痕',
    target: 'accounting',
    icon: CheckCircle2,
  },
  {
    kind: 'migration',
    title: '旧账迁移',
    note: '导入、核对与切换',
    target: 'accounting',
    icon: Workflow,
  },
];

const flowSteps: { title: string; owner: string; detail: string }[] = [
  {
    title: '资料收取',
    owner: '客户 / 共享中心助理',
    detail: '客户门户与外部通道归集资料，自动检查清单完整性',
  },
  { title: '票据识别', owner: '智能体', detail: '识别票面、查重与合规校验，异常交人工核查' },
  { title: 'AI 制单', owner: '智能体', detail: '依据会计政策与历史处理生成分录草稿并说明依据' },
  { title: '会计确认', owner: '核算会计', detail: '核对原件、科目、税额与业务事项后确认' },
  { title: '复核', owner: '复核主管', detail: '复核高风险事项与关账凭证，保留职责分离' },
  {
    title: '税务与报表',
    owner: '税务管理 / 核算会计',
    detail: '政策、计提、申报表工作底稿与财务报表',
  },
  { title: '交付归档', owner: '交付归档', detail: '冻结交付包、客户签收与归档检索' },
];

const roleNames: Record<string, string> = {
  accountant: '核算会计',
  reviewer: '复核主管',
  firm_owner: '共享中心负责人',
  admin: '团队管理',
};

function shortDate(value: string | null | undefined) {
  if (!value) return '—';
  return value.length >= 10 ? value.slice(0, 10) : value;
}

export function RoleWorkbench({
  session,
  profile,
  profileError,
  onRetryProfile,
  onOpenTask,
  onNavigate,
  revision,
  paused = false,
  perspective = null,
  onPerspectiveChange,
}: {
  session: Session;
  profile: WorkspaceProfile | null;
  profileError: string;
  onRetryProfile: () => void;
  onOpenTask: (task: WorkspaceTask) => void;
  onNavigate: (view: AgentNavigationView) => void;
  revision: number;
  paused?: boolean;
  perspective?: WorkPerspectiveId | null;
  onPerspectiveChange?: (id: WorkPerspectiveId) => void;
}) {
  const [tasks, setTasks] = useState<WorkspaceTask[]>([]);
  const [counts, setCounts] = useState<Partial<Record<'action' | 'waiting', number>>>({});
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);
  const [tab, setTab] = useState<WorkbenchTab>('queue');

  const load = useCallback(
    async (signal?: AbortSignal, manual = false) => {
      if (manual) setRefreshing(true);
      else setLoading(true);
      setError('');
      try {
        const next = await api<WorkspaceTasks>(
          '/workspace/tasks?bucket=action&sort=priority&limit=50',
          session,
          { signal },
        );
        if (signal?.aborted) return;
        setTasks(next.tasks);
        setCounts(next.counts);
      } catch (cause) {
        if (signal?.aborted || (cause instanceof DOMException && cause.name === 'AbortError'))
          return;
        setError(errorMessage(cause));
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [session],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load, revision, tick]);

  const role = presentationRole(profile);
  const home = roleHome(role, profile);
  const roleName = roleNames[role] ?? home.name;
  const activePerspective = perspective;
  const currentPerspective = activePerspective ? perspectiveById(activePerspective) : null;
  const capabilities = projectNavigationCapabilities(profile, {
    accounting: !!profile && !!(
      profile.can_accounting ||
      profile.can_manage ||
      profile.can_review ||
      profile.can_finance
    ),
    processing: !!profile?.can_operations || !!profile?.can_firm_operations,
    operations: !!profile?.can_operations || !!profile?.can_firm_operations,
    hasBook: false,
    manageAdmin: false,
    manageFirm: false,
  });
  const quickLinks: PresentationNavItem[] = profile
    ? currentPerspective
      ? perspectiveNav(currentPerspective.id, capabilities)
      : primaryNav(role)
    : [];
  const headerTitle = currentPerspective?.title ?? home.name;
  const headerFocus = currentPerspective?.focus ?? home.focus;
  const perspectiveRole = currentPerspective?.label ?? roleName;
  const mineOwners: Record<WorkPerspectiveId, string[]> = {
    cashier: ['出纳'],
    accountant: ['核算会计'],
    tax: ['税务', '税务管理'],
    reviewer: ['复核主管'],
    archive: ['交付归档', '归档'],
    management: [],
  };

  const actionCount = counts.action ?? (loading ? null : tasks.length);
  const waitingCount = counts.waiting ?? (loading ? null : 0);
  const overdueCount = tasks.filter((task) => task.overdue).length;
  const companyCount = profile?.companies.length ?? 0;
  const agentCount = (kind: TaskKind) => tasks.filter((task) => task.kind === kind).length;

  const kpis: { label: string; value: string; note: string; tone: string }[] = [
    {
      label: '待我处理',
      value: actionCount == null ? '—' : String(actionCount),
      note: '按风险与期限优先',
      tone: 'primary',
    },
    {
      label: '等待他人 / 系统',
      value: waitingCount == null ? '—' : String(waitingCount),
      note: '等待补件、审批或后台处理',
      tone: 'plain',
    },
    {
      label: '已超期',
      value: loading ? '—' : String(overdueCount),
      note: '按优先级前 50 项统计',
      tone: overdueCount > 0 ? 'danger' : 'plain',
    },
    {
      label: '服务企业',
      value: loading && !profile ? '—' : String(companyCount),
      note: '当前授权范围',
      tone: 'plain',
    },
  ];

  if (profileError && !profile) {
    return (
      <section className="role-workbench" aria-label="岗位工作台">
        <div className="rw-state rw-state-error">
          <TriangleAlert size={20} />
          <div>
            <strong>岗位权限尚未读取</strong>
            <p>{profileError}</p>
          </div>
          <button type="button" className="rw-btn" onClick={onRetryProfile}>
            重试
          </button>
        </div>
      </section>
    );
  }

  if (!profile) {
    return (
      <section className="role-workbench" aria-label="岗位工作台">
        <div className="rw-state">
          <RefreshCw size={18} className="rw-spin" />
          <span>正在读取岗位与授权范围…</span>
        </div>
      </section>
    );
  }

  return (
    <section className="role-workbench" aria-label="岗位工作台">
      <header className="rw-head">
        <div>
          <p className="rw-kicker">岗位工作台 · {perspectiveRole}</p>
          <h1>{headerTitle}</h1>
          <p className="rw-subtitle">{headerFocus}</p>
        </div>
        <div className="rw-head-actions">
          <span className="rw-role-chip">
            <ShieldCheck size={14} />
            {perspectiveRole}
          </span>
          <button
            type="button"
            className="rw-btn"
            disabled={refreshing}
            onClick={() => setTick((value) => value + 1)}
          >
            <RefreshCw size={15} className={refreshing ? 'rw-spin' : undefined} />
            刷新岗位数据
          </button>
        </div>
      </header>

      {onPerspectiveChange ? (
        <div className="rw-perspectives" role="group" aria-label="切换岗位视角">
          <span className="rw-perspectives-label">岗位视角</span>
          {workPerspectives.map((item) => (
            <button
              key={item.id}
              type="button"
              className={'rw-perspective' + (activePerspective === item.id ? ' active' : '')}
              aria-pressed={activePerspective === item.id}
              disabled={paused}
              title={item.duty}
              onClick={() => onPerspectiveChange(item.id)}
            >
              {item.label}
            </button>
          ))}
          <small>视角只切换导航与说明，不改变服务端权限。</small>
        </div>
      ) : null}

      <div className="rw-kpis" aria-label="岗位指标">
        {kpis.map((kpi) => (
          <article key={kpi.label} className={`rw-kpi rw-kpi-${kpi.tone}`}>
            <span>{kpi.label}</span>
            <strong>{kpi.value}</strong>
            <small>{kpi.note}</small>
          </article>
        ))}
      </div>

      {error ? (
        <div className="rw-state rw-state-error" role="alert">
          <TriangleAlert size={18} />
          <div>
            <strong>工作队列暂时无法读取</strong>
            <p>{error}</p>
          </div>
          <button type="button" className="rw-btn" onClick={() => setTick((value) => value + 1)}>
            重试
          </button>
        </div>
      ) : null}

      <div className="rw-grid">
        <div className="rw-card rw-main">
          <div className="rw-tabs" role="tablist" aria-label="岗位工作台视图">
            {(
              [
                ['queue', '我的工作队列', ListChecks],
                ['agent', '智能体作业', Bot],
                ['flow', '流程与职责', Workflow],
              ] as const
            ).map(([id, label, Icon]) => (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={tab === id}
                className={'rw-tab' + (tab === id ? ' active' : '')}
                onClick={() => setTab(id)}
              >
                <Icon size={15} />
                {label}
              </button>
            ))}
            <button type="button" className="rw-link" onClick={() => onNavigate('home')}>
              全部工作队列
              <ArrowUpRight size={14} />
            </button>
          </div>

          {tab === 'queue' ? (
            <div className="rw-queue">
              {loading ? (
                <div className="rw-state">
                  <RefreshCw size={18} className="rw-spin" />
                  <span>正在读取岗位任务…</span>
                </div>
              ) : tasks.length === 0 ? (
                <div className="rw-empty">
                  <CheckCircle2 size={22} />
                  <strong>当前没有待处理事项</strong>
                  <p>新的资料、票据与复核任务到达后会出现在这里。</p>
                </div>
              ) : (
                <>
                  {tasks.slice(0, 7).map((task) => (
                    <article key={task.key} className="rw-task">
                      <div className="rw-task-main">
                        <div className="rw-task-tags">
                          <span className="rw-tag">{taskKindLabel(task.kind, profile)}</span>
                          {task.overdue ? <span className="rw-tag rw-tag-danger">超期</span> : null}
                        </div>
                        <h3>{task.title}</h3>
                        <p>
                          {task.company_name}
                          <span className="rw-dot">·</span>
                          {taskStateLabel(task)}
                          <span className="rw-dot">·</span>
                          {roleName}
                        </p>
                      </div>
                      <div className="rw-task-side">
                        <span className="rw-due">
                          <Clock3 size={13} />
                          {shortDate(task.due_on)}
                        </span>
                        <button
                          type="button"
                          className="rw-action"
                          disabled={paused}
                          onClick={() => onOpenTask(task)}
                        >
                          {task.action_label}
                          <ArrowRight size={14} />
                        </button>
                      </div>
                    </article>
                  ))}
                  <div className="rw-queue-foot">
                    <span>
                      按风险与期限排序，显示前 {Math.min(tasks.length, 7)} 项
                      {actionCount != null && actionCount > tasks.length
                        ? ` · 共 ${actionCount} 项`
                        : ''}
                    </span>
                    <button type="button" className="rw-link" onClick={() => onNavigate('home')}>
                      打开待办收件箱
                      <ArrowUpRight size={14} />
                    </button>
                  </div>
                </>
              )}
            </div>
          ) : null}

          {tab === 'agent' ? (
            <div className="rw-agent-list">
              <p className="rw-note">
                智能体负责识别、校验与生成草稿；会计确认、复核与对外交付仍由授权岗位完成，每一步保留痕迹。
              </p>
              <div className="rw-agent-grid">
                {agentLanes.map((lane) => {
                  const Icon = lane.icon;
                  const count = agentCount(lane.kind);
                  return (
                    <article key={lane.kind} className="rw-agent-item">
                      <span className="rw-agent-icon">
                        <Icon size={17} />
                      </span>
                      <div>
                        <strong>{lane.title}</strong>
                        <p>{lane.note}</p>
                      </div>
                      <div className="rw-agent-side">
                        <b>{loading ? '…' : count}</b>
                        <button
                          type="button"
                          className="rw-link"
                          disabled={count === 0 || paused}
                          onClick={() => onNavigate(lane.target)}
                        >
                          查看
                          <ArrowUpRight size={13} />
                        </button>
                      </div>
                    </article>
                  );
                })}
              </div>
            </div>
          ) : null}

          {tab === 'flow' ? (
            <ol className="rw-flow">
              {flowSteps.map((step, index) => {
                const mine = currentPerspective
                  ? mineOwners[currentPerspective.id].some((name) => step.owner.includes(name))
                  : step.owner.includes(roleName);
                return (
                  <li key={step.title} className={mine ? 'mine' : undefined}>
                    <span className="rw-flow-index">{String(index + 1).padStart(2, '0')}</span>
                    <div>
                      <h3>
                        {step.title}
                        {mine ? <span className="rw-tag rw-tag-brand">本岗位</span> : null}
                      </h3>
                      <p>{step.detail}</p>
                    </div>
                    <span className="rw-flow-owner">{step.owner}</span>
                  </li>
                );
              })}
            </ol>
          ) : null}
        </div>

        <aside className="rw-side">
          <div className="rw-card rw-role-card">
            <p className="rw-card-kicker">
              <ShieldCheck size={14} />
              岗位职责
            </p>
            <h2>{currentPerspective?.title ?? roleName}</h2>
            <p>{currentPerspective?.duty ?? home.focus}</p>
            <dl>
              <div>
                <dt>待我处理</dt>
                <dd>{actionCount == null ? '—' : actionCount}</dd>
              </div>
              <div>
                <dt>等待中</dt>
                <dd>{waitingCount == null ? '—' : waitingCount}</dd>
              </div>
              <div>
                <dt>授权企业</dt>
                <dd>{companyCount}</dd>
              </div>
            </dl>
            <div className="rw-quick">
              {quickLinks.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className="rw-quick-item"
                  disabled={paused}
                  onClick={() => onNavigate(item.id as AgentNavigationView)}
                >
                  <span>
                    <strong>{item.label}</strong>
                    <small>{item.hint}</small>
                  </span>
                  <ArrowUpRight size={14} />
                </button>
              ))}
            </div>
          </div>

          <div className="rw-card rw-agent-card">
            <p className="rw-card-kicker">
              <Bot size={14} />
              智能体协作
            </p>
            <h2>{roleName === '复核主管' ? '让我先筛出需要你判断的事' : '把重复核对交给智能体'}</h2>
            <p>
              识别、查重、政策匹配与草稿生成由智能体完成；涉及确认、复核、对外发送与归档的关键动作，必须由有权限的人完成并留痕。
            </p>
            <ul>
              <li>
                <CheckCircle2 size={14} />
                票据、发票与附件先由智能体识别并提示异常
              </li>
              <li>
                <CheckCircle2 size={14} />
                分录建议附带政策依据，可逐条追溯
              </li>
              <li>
                <CheckCircle2 size={14} />
                高风险事项不会自动入账或跳过复核
              </li>
            </ul>
          </div>
        </aside>
      </div>
    </section>
  );
}
