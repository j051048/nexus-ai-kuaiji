import { lazy, Suspense, useState } from 'react';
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
import { useDeskQueue, type DeskTask } from './use-desk-queue';
import type { DocumentsJumpTarget } from './documents-types';
import { formatTaskAmount } from './workspace-types';
import './desk-density.css';
import type { AgentNavigationView } from './AgentNavigation';
import type { Session } from './types';
import type { TaskKind, WorkspaceProfile, WorkspaceTask } from './workspace-types';
import {
  presentationRole,
  primaryNav,
  roleHome,
  type PresentationNavItem,
} from './workspace-presentation';
import { reviewGroup } from './desk-continuity';
import { taskKindLabel } from './task-language';
import { taskStateLabel } from './workspace-types';
import {
  perspectiveById,
  perspectiveNav,
  allowedPerspectives,
  type WorkPerspectiveId,
} from './work-perspectives';
import { projectNavigationCapabilities } from './navigation-capabilities';
import './role-workbench.css';

const ImportCenter = lazy(() => import('./ImportCenter'));

const FinanceModuleBar = lazy(() => import('./FinanceModuleBar'));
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
  initialBook,
  bankTask,
  onCloseImport,
  session,
  profile,
  profileError,
  onRetryProfile,
  onOpenTask,
  onNavigate,
  onModuleOpen,
  onTeam,
  currentBook,
  revision,
  paused = false,
  perspective = null,
  onPerspectiveChange,
  companyId = '',
  period = '',
  onDeskOpen,
  onOpenFrozen,
  onPhoto,
  onBusyChange,
}: {
  onBusyChange?: (busy: boolean) => void;
  onPhoto?: (companyId: string, period: string) => void;
  companyId?: string;
  period?: string;
  onDeskOpen?: (target: DocumentsJumpTarget) => void;
  onOpenFrozen?: (bookId: string) => void;
  session: Session;
  profile: WorkspaceProfile | null;
  profileError: string;
  onRetryProfile: () => void;
  onOpenTask: (task: WorkspaceTask) => void;
  initialBook?: string;
  bankTask?: string;
  onCloseImport?: () => void;
  onModuleOpen?: (
    view: import('./workspace-route').WorkspaceView,
    book?: import('./types').Book,
    panel?: 'statements' | 'periodic',
  ) => void;
  onTeam?: () => void;
  currentBook?: import('./types').Book;
  onNavigate: (view: AgentNavigationView) => void;
  revision: number;
  paused?: boolean;
  perspective?: WorkPerspectiveId | null;
  onPerspectiveChange?: (id: WorkPerspectiveId) => void;
}) {
  const [importing, setImporting] = useState<boolean | string | { receipts: true }>(() => {
    if (bankTask && initialBook) return true;
    const dest = new URLSearchParams(
      typeof window === 'undefined' ? '' : window.location.search,
    ).get('desk');
    return dest === 'stock' && initialBook ? initialBook : dest === 'import';
  });
  const [tab, setTab] = useState<WorkbenchTab>('queue');
  const role = presentationRole(profile);
  const roles = allowedPerspectives(role, profile?.work_perspectives);
  const showImports =
    profile?.can_accounting &&
    !!perspective &&
    ['cashier', 'accountant', 'reviewer', 'tax', 'archive'].includes(perspective);
  const importVisible = !!importing && showImports;
  const desk = useDeskQueue(
    session,
    perspective,
    companyId,
    period,
    revision,
    !!profile && !profileError && !importVisible,
    initialBook,
  );
  const { tasks, counts, loading, error } = desk;
  const grouped = perspective === 'reviewer' && desk.queue === 'action';
  function groupOf(task: DeskTask) {
    return reviewGroup(task.kind, task.state);
  }
  const categories = ['凭证', '单据', '银行', '税务'];
  const category = grouped ? desk.category : '';
  const visibleTasks = category ? tasks.filter((t) => groupOf(t) === category) : tasks;
  const visibleDocs = !category || category === '单据' ? desk.docs : [];
  const home = roleHome(role, profile);
  const roleName = roleNames[role] ?? home.name;
  const activePerspective = perspective;
  const currentPerspective = activePerspective ? perspectiveById(activePerspective) : null;
  const capabilities = projectNavigationCapabilities(profile, {
    accounting:
      !!profile &&
      !!(profile.can_accounting || profile.can_manage || profile.can_review || profile.can_finance),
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

  const actionCount =
    counts && (!desk.docsEnabled || desk.docsCount != null)
      ? (counts.action ?? 0) + (desk.docsCount ?? 0)
      : null;
  const waitingCount = counts ? (counts.waiting ?? 0) : null;
  const companyCount = profile?.companies.length ?? 0;
  const agentCount = (kind: TaskKind) => tasks.filter((task) => task.kind === kind).length;
  const entry = activePerspective
    ? {
        cashier: ['payment', '付款台账', '核对付款'],
        tax: ['tax', '税务工作台与政策库', '核对税费'],
        accountant: ['documents', '业务单据', '处理单据'],
        reviewer: ['documents', '业务单据', '查看业务单据'],
        archive: ['tplus', '主账设置与 T+ 交接', '核对交接批次'],
        management: ['analytics', '对账与经营分析', '查看经营分析'],
      }[activePerspective]
    : null;
  function openTask(task: DeskTask) {
    desk.remember(task.key);
    if (task.kind !== 'inspection') return onOpenTask(task);
    if (task.state === 'tax_receipt' && task.book_id) {
      onDeskOpen?.({
        section: 'tax',
        bookId: task.book_id,
        companyId: task.company_id,
        period: task.period ?? undefined,
        taxReceipt: task.ref,
      });
      return;
    }
    if (task.book_id)
      onDeskOpen?.({
        section: 'exceptions',
        companyId: task.company_id,
        period: task.period ?? undefined,
        bookId: task.book_id,
        poolItemId: task.state === 'watch' ? undefined : task.ref,
      });
  }
  function openDocument(item: (typeof desk.docs)[number]) {
    desk.remember(item.id);
    onDeskOpen?.({
      section: 'documents',
      bookId: item.book_id,
      companyId: item.company_id,
      period: item.period,
      documentId: item.id,
      version: String(item.version),
    });
  }
  // Keep the first visible row and the main action on the same object.
  const first =
    desk.queue === 'action' && !(activePerspective === 'accountant' && desk.docs.length)
      ? visibleTasks[0]
      : undefined;
  const doc = !first ? visibleDocs[0] : undefined;
  const primaryLabel =
    first?.kind === 'review'
      ? desk.reviewCount
        ? '复核凭证 ' + desk.reviewCount + ' 项'
        : '复核凭证'
      : (first?.action_label ??
        (doc ? (doc.can_review ? '复核业务单据' : '完善业务单据') : entry?.[2]));
  const documentRows = visibleDocs.map((item) => (
    <article key={item.id} className="rw-task">
      <div className="rw-task-main">
        <div className="rw-task-tags">
          <span className="rw-tag">{item.todo_kind_label}</span>
          {item.document_no} · {item.period}
        </div>
        <h3>{item.summary}</h3>
        <p>
          {item.company_name} ·{' '}
          {item.status === 'rejected'
            ? '已退回，修改后交复核'
            : item.can_review
              ? '待独立复核，核对后交制单岗'
              : '完善草稿后交复核'}
        </p>
      </div>
      <div className="rw-task-side">
        <b>{formatTaskAmount(item.total_amount)}</b>
        <button
          type="button"
          className="rw-action"
          data-desk-key={item.id}
          disabled={paused || !item.book_id || !onDeskOpen}
          aria-label={'办理 ' + item.summary}
          onClick={() => openDocument(item)}
        >
          {item.can_review ? '去复核' : '去完善'}
          <ArrowRight size={14} />
        </button>
      </div>
    </article>
  ));
  const kpis = [
    ['action', '待我处理', actionCount],
    ...(desk.docsEnabled ? [['documents', '业务单据', desk.docsCount]] : []),
    ['waiting', '等待他人 / 系统', waitingCount],
    ['due_soon', '临近或已过期', desk.due],
  ] as const;

  if (profileError) {
    return (
      <main className="role-workbench" aria-label="我的工作">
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
      </main>
    );
  }

  if (!profile) {
    return (
      <main className="role-workbench" aria-label="我的工作">
        <div className="rw-state">
          <RefreshCw size={18} className="rw-spin" />
          <span>正在读取岗位与授权范围…</span>
        </div>
      </main>
    );
  }

  if (importVisible && profile)
    return (
      <main className="role-workbench" aria-label="我的工作">
        <Suspense fallback={<p role="status">正在读取导入中心…</p>}>
          <ImportCenter
            initialBook={initialBook}
            bankTask={bankTask}
            receipts={typeof importing === 'object'}
            stockBook={typeof importing === 'string' ? importing : undefined}
            key={JSON.stringify([companyId, period, perspective])}
            session={session}
            company={companyId}
            period={period}
            onPhoto={profile.can_submit ? onPhoto : undefined}
            onClose={() => {
              // Route changes remount the desk. Only reopen the queue locally for inline imports.
              if (onCloseImport) onCloseImport();
              else setImporting(false);
            }}
            onBusyChange={onBusyChange}
            onDeskOpen={onDeskOpen}
          />
        </Suspense>
      </main>
    );
  return (
    <main className="role-workbench" aria-label="我的工作">
      {profile.can_accounting && onModuleOpen && (
        <details className="finance-paths">
          <summary>按流程办理</summary>
          <Suspense fallback={null}>
            <FinanceModuleBar
              onStock={showImports ? setImporting : undefined}
              key={[session.scope_key, companyId, period, perspective, currentBook?.id].join(':')}
              session={session}
              caps={capabilities}
              paused={paused}
              team={onTeam}
              book={currentBook}
              company={companyId}
              period={period}
              open={onModuleOpen}
              desk={onDeskOpen}
              counts={{ action: actionCount, waiting: waitingCount }}
            />
          </Suspense>
        </details>
      )}
      <header className="rw-head">
        <div>
          <p className="rw-kicker">我的工作 · {perspectiveRole}</p>
          <h1>{headerTitle}</h1>
          <p className="rw-subtitle">{headerFocus}</p>
        </div>
        <div className="rw-head-actions">
          {showImports && (
            <button
              type="button"
              className="rw-btn"
              disabled={paused}
              onClick={() => setImporting(true)}
            >
              导入资料
            </button>
          )}
          {onDeskOpen && profile.can_accounting && (
            <button
              type="button"
              className="rw-btn"
              data-pool-link="exception-pool"
              disabled={paused}
              onClick={() => {
                desk.remember('exception-pool');
                onDeskOpen({ section: 'exceptions', companyId, period, bookId: initialBook });
              }}
            >
              异常池
            </button>
          )}
          <button
            type="button"
            className="rw-btn"
            disabled={loading}
            aria-label="刷新岗位数据"
            onClick={desk.refresh}
          >
            <RefreshCw size={15} />
            刷新
          </button>
          {activePerspective === 'archive' && onOpenFrozen && profile.can_accounting && (
            <button
              type="button"
              className="rw-btn"
              disabled={paused || !initialBook}
              title={
                initialBook ? '到凭证管理查看导出记录，按授权下载' : '请先选择单位、账套和月份'
              }
              onClick={() => initialBook && onOpenFrozen(initialBook)}
            >
              查看冻结凭证
            </button>
          )}
          {activePerspective === 'cashier' && showImports && (
            <button
              className="rw-btn"
              type="button"
              disabled={paused}
              onClick={() => setImporting({ receipts: true })}
            >
              核对收款
            </button>
          )}
          {entry && onDeskOpen && profile.can_accounting && (first || doc) && (
            <button
              type="button"
              className="rw-btn"
              aria-label={'进入' + entry[1]}
              disabled={paused}
              onClick={() =>
                onDeskOpen({
                  section: entry[0],
                  companyId,
                  period,
                  bookId: initialBook,
                  tplusTab: activePerspective === 'archive' ? 'batches' : undefined,
                })
              }
            >
              {entry[2]}
            </button>
          )}
          {entry && onDeskOpen && profile.can_accounting && (
            <button
              className="rw-action desk-primary"
              type="button"
              aria-label={first || doc ? primaryLabel : '进入' + entry[1]}
              disabled={paused || loading || !!error}
              onClick={() => {
                if (first) return openTask(first);
                if (doc) return openDocument(doc);
                onDeskOpen({
                  section: entry[0],
                  companyId,
                  period,
                  bookId: initialBook,
                  tplusTab: activePerspective === 'archive' ? 'batches' : undefined,
                });
              }}
            >
              {primaryLabel} <ArrowRight size={15} />
            </button>
          )}
        </div>
      </header>

      {onPerspectiveChange && roles.length > 1 ? (
        <div className="rw-perspectives" role="group" aria-label="切换岗位视角">
          <span className="rw-perspectives-label">岗位视角</span>
          {roles.map((item) => (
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
          <details className="rw-perspective-note">
            <summary>视角说明</summary>
            <span>只筛选已授权的工作，切换岗位不会增加权限。</span>
          </details>
        </div>
      ) : null}

      <div className="rw-kpis" aria-label="岗位指标">
        {kpis.map(([id, label, value]) => (
          <button
            type="button"
            key={String(id)}
            aria-pressed={desk.queue === id}
            className="rw-kpi"
            onClick={() => {
              setTab('queue');
              desk.change({ queue: id as typeof desk.queue });
            }}
          >
            <span>{label}</span>
            <strong>{value ?? '—'}</strong>
          </button>
        ))}
      </div>

      {error ? (
        <div className="rw-state rw-state-error" role="alert">
          <TriangleAlert size={18} />
          <div>
            <strong>工作队列暂时无法读取</strong>
            <p>{error}</p>
          </div>
          <button type="button" className="rw-btn" onClick={desk.refresh}>
            重试
          </button>
        </div>
      ) : null}

      <div className="rw-grid">
        <div className="rw-card rw-main">
          <div className="rw-tabs" role="tablist" aria-label="我的工作视图">
            {(
              [
                ['queue', '我的待办', ListChecks],
                ['agent', '自动处理记录', Bot],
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
              <form
                className="desk-search"
                role="search"
                onSubmit={(event) => {
                  event.preventDefault();
                  desk.change({ query: desk.search.trim() });
                }}
              >
                {grouped && (
                  <select
                    aria-label="本页待审类别"
                    value={category}
                    onChange={(e) => desk.filterCategory(e.target.value)}
                  >
                    <option value="">本页全部</option>
                    {categories.map((c) => (
                      <option key={c} value={c}>
                        {c}（
                        {tasks.filter((t) => groupOf(t) === c).length +
                          (c === '单据' ? desk.docs.length : 0)}
                        ）
                      </option>
                    ))}
                  </select>
                )}
                <input
                  type="search"
                  aria-label="搜索本岗事项"
                  placeholder="输入事项、单号或企业"
                  value={desk.search}
                  maxLength={200}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && e.nativeEvent.isComposing) e.preventDefault();
                  }}
                  onChange={(e) => desk.setSearch(e.target.value)}
                />
                <button type="submit" className="rw-btn">
                  查询
                </button>
                <button
                  type="button"
                  className="rw-link"
                  onClick={() => {
                    desk.setSearch('');
                    desk.change({ query: '' });
                  }}
                >
                  重置
                </button>
              </form>
              {desk.queue === 'action' && (desk.docsCount ?? 0) > desk.docs.length && (
                <button
                  type="button"
                  className="rw-link"
                  onClick={() => desk.change({ queue: 'documents' })}
                >
                  查看全部 {desk.docsCount} 张待办单据
                </button>
              )}
              {!first && documentRows}
              {error ? null : loading ? (
                <div className="rw-state">
                  <RefreshCw size={18} className="rw-spin" />
                  <span>正在读取岗位任务…</span>
                </div>
              ) : category && !visibleTasks.length && !visibleDocs.length ? (
                <div className="rw-empty">
                  本页没有该类待办{' '}
                  <button className="rw-link" onClick={() => desk.filterCategory('')}>
                    查看本页全部
                  </button>
                </div>
              ) : !tasks.length && !desk.docs.length ? (
                <div className="rw-empty">
                  <CheckCircle2 size={22} />
                  <strong>
                    {desk.search
                      ? '没有匹配的事项'
                      : desk.queue === 'waiting'
                        ? '没有等待中的事项'
                        : desk.queue === 'due_soon'
                          ? '近期没有到期事项'
                          : '当前没有待处理事项'}
                  </strong>
                  <p>
                    {entry
                      ? '可从上方“' + entry[2] + '”继续，也可以打开全部工作队列。'
                      : '请到全部工作队列查看其他授权事项。'}
                  </p>
                </div>
              ) : (
                <>
                  {visibleTasks.map((task) => (
                    <article key={task.key} className="rw-task">
                      <div className="rw-task-main">
                        <div className="rw-task-tags">
                          <span className="rw-tag">
                            {grouped
                              ? groupOf(task)
                              : task.kind === 'inspection'
                                ? '巡检异常'
                                : taskKindLabel(task.kind, profile)}
                          </span>
                          {task.overdue ? <span className="rw-tag rw-tag-danger">超期</span> : null}
                        </div>
                        <h3>
                          {task.kind === 'inspection'
                            ? task.title.replace(
                                /批次 (?:[a-z]+_)?[0-9a-f]{16,}([0-9a-f]{8})\b/gi,
                                '批次尾号 $1',
                              )
                            : task.title}
                        </h3>
                        <p>
                          {task.company_name}
                          <span className="rw-dot">·</span>
                          {task.kind === 'inspection'
                            ? task.state === 'watch'
                              ? '待复查'
                              : '待核对'
                            : taskStateLabel(task)}
                          <span className="rw-dot">·</span>
                          {task.period} ·{' '}
                          {task.current_handler || task.responsible || perspectiveRole}
                          {task.return_reason && (
                            <strong className="rw-return"> · 退回原因 {task.return_reason}</strong>
                          )}
                        </p>
                      </div>
                      <div className="rw-task-side">
                        {task.amount && <b>{formatTaskAmount(task.amount)}</b>}
                        <span className="rw-due">
                          <Clock3 size={13} />
                          {shortDate(task.due_on)}
                        </span>
                        <button
                          type="button"
                          className="rw-action"
                          disabled={paused}
                          data-desk-key={task.key}
                          onClick={() => openTask(task)}
                        >
                          {task.action_label}
                          <ArrowRight size={14} />
                        </button>
                      </div>
                    </article>
                  ))}
                </>
              )}
              {first && documentRows}
              {!loading && !error && (
                <div className="rw-queue-foot">
                  <button type="button" className="rw-link" onClick={() => onNavigate('home')}>
                    打开我的待办
                  </button>
                  {!!desk.total && (
                    <span>
                      {desk.offset + 1}–{Math.min(desk.offset + desk.pageSize, desk.total)} /{' '}
                      {desk.total}
                    </span>
                  )}
                  {(desk.total ?? 0) > desk.pageSize && (
                    <>
                      <button
                        className="rw-btn"
                        type="button"
                        disabled={!desk.offset}
                        onClick={() => desk.change({ offset: desk.offset - desk.pageSize })}
                      >
                        上一页
                      </button>
                      <button
                        type="button"
                        className="rw-btn"
                        disabled={desk.offset + desk.pageSize >= (desk.total ?? 0)}
                        onClick={() => desk.change({ offset: desk.offset + desk.pageSize })}
                      >
                        下一页
                      </button>
                    </>
                  )}
                </div>
              )}
            </div>
          ) : null}

          {tab === 'agent' ? (
            <div className="rw-agent-list">
              <p className="rw-note">
                以下数量仅统计当前页。智能体负责识别、校验与生成草稿；会计确认、复核与对外交付仍由授权岗位完成，每一步保留痕迹。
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
            <h2>常用业务</h2>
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

          <details className="rw-card rw-agent-card">
            <summary>智能体协作</summary>
            <p>可辅助识别、查重与生成草稿。记账、复核、对外发送与归档由授权人员确认。</p>
          </details>
        </aside>
      </div>
    </main>
  );
}
