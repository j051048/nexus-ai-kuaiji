import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowRight,
  ArrowRightLeft,
  CheckCircle2,
  CircleDot,
  Clock3,
  FilePlus2,
  FileText,
  List,
  LoaderCircle,
  Play,
  RefreshCw,
  Receipt,
  Save,
  Search,
  ShoppingBag,
  Table2,
  TriangleAlert,
  X,
} from 'lucide-react';
import { api, ApiError, errorMessage } from './api';
import { taskOpenErrorMessage, taskStale } from './task-availability';
import type { TaskUnavailableReason } from './TaskUnavailableDialog';
const TaskUnavailableDialog = lazy(() =>
  import('./TaskUnavailableDialog').then((m) => ({ default: m.TaskUnavailableDialog })),
);
import { AgentCompanyPicker } from './AgentCompanyPicker';
import {
  formatTaskAmount,
  savedWorkspaceViews,
  taskLabels,
  viewStorageKey,
  workspaceSortLabels,
} from './workspace-types';
import type {
  SavedWorkspaceView,
  WorkspaceDensity,
  WorkspaceProfile,
  WorkspaceSort,
  WorkspaceTask,
  WorkspaceTasks,
  TaskKind,
} from './workspace-types';
import type { Session } from './types';
import type { BusinessTemplate } from './business-types';
import { workspaceExperience } from './workspace-experience';
import { roleHomeGuide } from './workspace-role-home';
import { RoleQuickStart } from './RoleQuickStart';
import { readRecovery, type ReadRecovery } from './workspace-recovery';
import { taskKindLabel } from './task-language';
import { presentationRole, roleHome } from './workspace-presentation';
import { todayPlan } from './daily-finance';
import { currentHomeTask } from './workspace-home-focus';
import { continueTaskRow, nextTaskKeyAfter } from './task-queue-nav';
import { useTaskQueueKeys } from './useTaskQueueKeys';
import { taskPresentation, taskTitle } from './task-presentation';
import { homeProgress, type HomeProgress } from './workspace-progress';
import { OaMaterialRequestList } from './OaMaterialRequestList';
import {
  classifyTaskLane,
  employeeProgressSteps,
  parseOaRef,
  readTriagePolicy,
  saveTriagePolicy,
  DEFAULT_TRIAGE_POLICY,
  type TriageLane,
} from './fsc-triage';
import './workspace.css';
import './workspace-professional.css';

export function WorkspaceHome({
  session,
  profile,
  profileError,
  onRetryProfile,
  onOpen,
  onNew,
  onCompanyChange,
  onAccounting,
  onViewCompleted,
  onMonthly,
  onMaterials,
  onBusiness,
  onReview,
  onBriefing,
  revision,
  paused = false,
  initialCompanyId = '',
  initialTasks = null,
  onInitialTasksConsumed,
  progress,
  onProgressChange,
}: {
  session: Session;
  profile: WorkspaceProfile | null;
  profileError: string;
  onRetryProfile: () => void;
  onOpen: (task: WorkspaceTask, restoreQueue?: () => void) => void;
  onNew: (template: BusinessTemplate) => void;
  onCompanyChange?: (companyId: string) => void;
  onAccounting: () => void;
  onViewCompleted?: (task: WorkspaceTask) => void;
  onMonthly?: () => void;
  onMaterials?: () => void;
  onBusiness?: () => void;
  onReview: () => void;
  onBriefing?: (target: {
    book_id: string;
    book_name: string;
    period: string;
    company_id: string;
    company_name: string;
  }) => void;
  onRuns?: () => void;
  revision: number;
  paused?: boolean;
  initialCompanyId?: string;
  initialTasks?: WorkspaceTasks | null;
  onInitialTasksConsumed?: () => void;
  progress?: HomeProgress;
  onProgressChange?: (value: HomeProgress) => void;
}) {
  const initialProgress = useRef(homeProgress(progress, initialCompanyId));
  const [bucket, setBucket] = useState(initialProgress.current.bucket);
  const experience = workspaceExperience(profile);
  const [expandedTasks, setExpandedTasks] = useState(!!initialProgress.current.taskKey);
  const [listOptionsOpen, setListOptionsOpen] = useState(initialProgress.current.optionsOpen);
  const showListOptions = !experience.simple || listOptionsOpen;
  const [kind, setKind] = useState<TaskKind | ''>(initialProgress.current.kind);
  const [company, setCompany] = useState(initialCompanyId);
  const initialCompany = useRef(initialCompanyId);
  initialCompany.current = initialCompanyId;
  const [offset, setOffset] = useState(initialProgress.current.offset);
  const [sort, setSort] = useState<WorkspaceSort>(initialProgress.current.sort);
  const [density, setDensity] = useState<WorkspaceDensity>(initialProgress.current.density);
  const [triageFilter, setTriageFilter] = useState<'all' | TriageLane>('all');
  const [preference, setPreference] = useState(() => ({
    scope: session.scope_key,
    policy: readTriagePolicy(session),
  }));
  const policy =
    preference.scope === session.scope_key ? preference.policy : readTriagePolicy(session);
  const [previewKey, setPreviewKey] = useState<string>('');
  const [query, setQuery] = useState(initialProgress.current.query);
  const [search, setSearch] = useState(initialProgress.current.query.trim());
  const scrollRestore = useRef(initialProgress.current.scrollY ?? 0);
  const [nextKey, setNextKey] = useState(initialProgress.current.nextTaskKey ?? '');
  const [continueDismissed, setContinueDismissed] = useState(false);
  const restoredScroll = useRef(false);
  const reviewReturn = useRef<{ filter: string; y: number } | null>(null);
  const appliedCompany = useRef(initialCompanyId);
  const [views, setViews] = useState<SavedWorkspaceView[]>([]);
  const [viewNotice, setViewNotice] = useState('');
  const firstTasks = useRef(initialCompanyId ? null : initialTasks);
  const initialTasksConsumed = useRef(false);
  const consumeInitialTasks = useRef(onInitialTasksConsumed);
  consumeInitialTasks.current = onInitialTasksConsumed;
  const [value, setValue] = useState<WorkspaceTasks | null>(firstTasks.current);
  const [error, setError] = useState('');
  const [readHint, setReadHint] = useState<ReadRecovery | null>(null);
  const [loading, setLoading] = useState(false);
  const [opening, setOpening] = useState('');
  const [openError, setOpenError] = useState('');
  const [unavailable, setUnavailable] = useState<{
    task: WorkspaceTask;
    reason: TaskUnavailableReason;
    detail?: string;
  } | null>(null);
  const [latestBusy, setLatestBusy] = useState(false);
  const [privacyRevision, setPrivacyRevision] = useState(0);
  const epoch = useRef(0);
  const alive = useRef(true);
  const scope = useRef(session.scope_key);
  scope.current = session.scope_key;
  const dataScope = useRef(firstTasks.current ? session.scope_key : '');
  const dataFilter = useRef(
    firstTasks.current
      ? JSON.stringify([session.scope_key, 'action', '', '', 0, 'priority', ''])
      : '',
  );
  const openingLock = useRef(false);
  const openingController = useRef<AbortController | null>(null);
  const failedOpen = useRef<WorkspaceTask | null>(null);
  const filterKey = JSON.stringify([
    session.scope_key,
    bucket,
    kind,
    company,
    offset,
    sort,
    search,
  ]);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      firstTasks.current = null;
      const request = ++epoch.current;
      const started = session.scope_key;
      setLoading(true);
      setError('');
      setReadHint(null);
      try {
        const params = new URLSearchParams({
          bucket,
          sort,
          limit: '20',
          offset: String(offset),
          ...(kind ? { kind } : {}),
          ...(company ? { company_id: company } : {}),
          ...(search ? { q: search } : {}),
        });
        const next = await api<WorkspaceTasks>(`/workspace/tasks?${params}`, session, { signal });
        if (
          alive.current &&
          scope.current === started &&
          !signal?.aborted &&
          request === epoch.current
        ) {
          dataScope.current = started;
          dataFilter.current = JSON.stringify([
            started,
            bucket,
            kind,
            company,
            offset,
            sort,
            search,
          ]);
          // Only the refreshed original queue has the right scroll range. On
          // close the interim list may still show the review's company alone.
          const pending = reviewReturn.current;
          if (pending && pending.filter === dataFilter.current) {
            scrollRestore.current = pending.y;
            restoredScroll.current = false;
            reviewReturn.current = null;
          }
          setValue(next);
        }
      } catch (caught) {
        if (
          alive.current &&
          scope.current === started &&
          !signal?.aborted &&
          request === epoch.current
        ) {
          setValue(null);
          if (caught instanceof ApiError && [401, 403, 404].includes(caught.status))
            setPrivacyRevision((value) => value + 1);
          setError(errorMessage(caught));
          setReadHint(readRecovery(caught));
        }
      } finally {
        if (
          alive.current &&
          scope.current === started &&
          !signal?.aborted &&
          request === epoch.current
        )
          setLoading(false);
      }
    },
    [session, bucket, kind, company, offset, sort, search],
  );

  useEffect(() => {
    alive.current = true;
    setValue(firstTasks.current);
    setOpenError('');
    setViews([]);
    setTriageFilter('all');
    setPreviewKey('');
    setBucket(initialProgress.current.bucket);
    setKind(initialProgress.current.kind);
    setCompany(initialCompany.current);
    setOffset(initialProgress.current.offset);
    setSort(initialProgress.current.sort);
    setDensity(initialProgress.current.density);
    setSearch(initialProgress.current.query.trim());
    setQuery(initialProgress.current.query);
    setViewNotice('');
    try {
      setViews(savedWorkspaceViews(localStorage.getItem(viewStorageKey(session))));
    } catch {
      /* Privacy mode may disable local storage. */
    }
    return () => {
      alive.current = false;
      epoch.current++;
      openingController.current?.abort();
    };
  }, [session.scope_key]);
  useEffect(() => {
    if (appliedCompany.current === initialCompanyId) return;
    appliedCompany.current = initialCompanyId;
    setCompany(initialCompanyId);
    setOffset(0);
  }, [initialCompanyId]);
  useEffect(() => {
    onProgressChange?.({
      bucket,
      kind,
      companyId: company,
      offset,
      sort,
      density,
      query,
      optionsOpen: listOptionsOpen,
      nextTaskKey: nextKey,
    });
  }, [
    bucket,
    kind,
    company,
    offset,
    sort,
    density,
    query,
    listOptionsOpen,
    nextKey,
    onProgressChange,
  ]);
  useEffect(() => {
    if (query.trim() === search) return;
    const timeout = setTimeout(() => {
      setSearch(query.trim());
      setOffset(0);
    }, 220);
    return () => clearTimeout(timeout);
  }, [query, search]);
  useEffect(() => {
    if (!initialTasksConsumed.current) {
      initialTasksConsumed.current = true;
      consumeInitialTasks.current?.();
    }
    // Keep the initial response only inside this mounted view. React's development
    // effect replay must not turn one bootstrap into duplicate authorized reads.
    if (firstTasks.current && revision === 0 && filterKey === dataFilter.current) return;
    const controller = new AbortController();
    setValue(null);
    void load(controller.signal);
    return () => {
      controller.abort();
      epoch.current++;
    };
  }, [load, revision, filterKey]);

  async function open(task: WorkspaceTask) {
    if (paused || openingLock.current) return;
    openingLock.current = true;
    // Capture before the async access check or any change to the queue layout.
    const returnY = window.scrollY;
    setOpening(task.key);
    setOpenError('');
    const started = session.scope_key;
    const controller = new AbortController();
    openingController.current?.abort();
    openingController.current = controller;
    try {
      const current = await api<WorkspaceTask>(
        `/workspace/tasks/${encodeURIComponent(task.kind)}/${encodeURIComponent(task.ref)}`,
        session,
        { signal: controller.signal },
      );
      if (
        current.kind !== task.kind ||
        current.ref !== task.ref ||
        current.company_id !== task.company_id ||
        (task.object_version && current.object_version !== task.object_version)
      )
        throw new Error('待办内容已更新，请刷新列表后重新打开。');
      if (alive.current && scope.current === started && !controller.signal.aborted) {
        failedOpen.current = null;
        const next = nextTaskKeyAfter(rows, task.key);
        setNextKey(next);
        setContinueDismissed(false);
        onProgressChange?.({
          bucket,
          kind,
          companyId: company,
          offset,
          sort,
          density,
          query,
          optionsOpen: listOptionsOpen,
          nextTaskKey: next,
        });
        onOpen(current, () => {
          reviewReturn.current = { filter: filterKey, y: returnY };
        });
      }
    } catch (caught) {
      if (alive.current && scope.current === started && !controller.signal.aborted) {
        if (taskStale(caught)) {
          setUnavailable({ task, reason: 'stale' });
        } else if (caught instanceof ApiError && caught.status === 403) {
          setUnavailable({ task, reason: 'forbidden' });
          setValue(null);
          setPrivacyRevision((value) => value + 1);
          void load();
        } else if (caught instanceof ApiError && caught.status === 410) {
          setUnavailable({ task, reason: 'completed', detail: caught.message });
          setValue(null);
          setPrivacyRevision((value) => value + 1);
          void load();
        } else if (caught instanceof ApiError && caught.status === 404) {
          setUnavailable({ task, reason: 'missing' });
          setValue(null);
          setPrivacyRevision((value) => value + 1);
          void load();
        } else {
          if (caught instanceof ApiError && caught.status === 401) {
            setValue(null);
            setPrivacyRevision((value) => value + 1);
            void load();
          }
          failedOpen.current = task;
          setOpenError(taskOpenErrorMessage(caught));
        }
      }
    } finally {
      if (alive.current && scope.current === started) setOpening('');
      openingLock.current = false;
    }
  }

  async function openLatest() {
    if (!unavailable || latestBusy) return;
    const task = unavailable.task;
    const started = session.scope_key;
    setLatestBusy(true);
    try {
      const current = await api<WorkspaceTask>(
        `/workspace/tasks/${encodeURIComponent(task.kind)}/${encodeURIComponent(task.ref)}`,
        session,
      );
      if (!alive.current || scope.current !== started) return;
      setUnavailable(null);
      onOpen(current);
    } catch (caught) {
      if (!alive.current || scope.current !== started) return;
      if (caught instanceof ApiError && caught.status === 410) {
        // 已办完是终态：继续显示「打开最新内容」只会反复提示已更新，这里改成明确结论并刷新队列。
        setUnavailable({ task, reason: 'completed', detail: caught.message });
        setValue(null);
        setPrivacyRevision((value) => value + 1);
        void load();
      } else if (
        caught instanceof ApiError &&
        (caught.status === 403 || caught.status === 404 || caught.status === 401)
      ) {
        setUnavailable({ task, reason: caught.status === 403 ? 'forbidden' : 'missing' });
        setValue(null);
        setPrivacyRevision((value) => value + 1);
        void load();
      } else {
        setUnavailable({ task, reason: 'stale' });
      }
    } finally {
      setLatestBusy(false);
    }
  }
  function saveView() {
    const next = [...views.slice(-2), { bucket, kind, company_id: company, sort, density }];
    setViews(next);
    try {
      localStorage.setItem(viewStorageKey(session), JSON.stringify(next));
      setViewNotice('已保存筛选。企业权限在每次读取时核验。');
    } catch {
      setViewNotice('当前浏览器无法保存筛选，仍可继续工作。');
    }
  }
  function restoreView(view: SavedWorkspaceView) {
    setBucket(view.bucket);
    setKind(view.kind);
    setCompany(view.company_id);
    onCompanyChange?.(view.company_id);
    setSort(view.sort);
    setDensity(view.density);
    setQuery('');
    setSearch('');
    setOffset(0);
    setViewNotice(
      view.company_id ? '已恢复指定企业筛选；不会切换到其他企业。' : '已恢复常用筛选。',
    );
  }
  function removeView(index: number) {
    const next = views.filter((_, position) => position !== index);
    setViews(next);
    try {
      localStorage.setItem(viewStorageKey(session), JSON.stringify(next));
    } catch {
      /* No private records are stored. */
    }
  }
  const role = presentationRole(profile);
  const employee = role === 'employee';
  const finance = role === 'finance';
  const manager = role === 'manager';
  const professional = finance || role === 'accountant' || role === 'reviewer';
  const copy = roleHome(role);
  const guide = profile ? roleHomeGuide(profile) : null;
  const briefings =
    profile &&
    ['manager', 'finance', 'accountant', 'reviewer', 'firm_owner', 'admin'].includes(role)
      ? (profile.briefings ?? [])
      : [];
  const visibleBriefings = briefings.filter((item) => !company || item.company_id === company);
  const latestBriefing = visibleBriefings[0] ?? null;
  const visibleValue =
    dataScope.current === session.scope_key && dataFilter.current === filterKey ? value : null;
  const rows = visibleValue?.tasks ?? [];
  const compactTasks =
    employee && !expandedTasks && !showListOptions && !query && !kind && offset === 0;
  const shownRows = compactTasks ? rows.slice(0, 3) : rows;
  const continueRow =
    initialProgress.current.taskKey && !continueDismissed
      ? continueTaskRow(rows, nextKey)
      : undefined;
  useEffect(() => {
    if (loading || !visibleValue || restoredScroll.current) return;
    const frame = requestAnimationFrame(() => {
      window.scrollTo({ top: scrollRestore.current, behavior: 'instant' });
      const key = initialProgress.current.taskKey;
      const handled = key
        ? document.querySelector<HTMLElement>(
            `[data-task-key="${CSS.escape(key)}"] .task-open-button`,
          )
        : null;
      const target =
        handled ??
        (continueRow
          ? document.querySelector<HTMLElement>(
              `[data-task-key="${CSS.escape(continueRow.key)}"] .task-open-button`,
            )
          : null);
      target?.focus({ preventScroll: true });
      restoredScroll.current = true;
    });
    return () => cancelAnimationFrame(frame);
  }, [loading, visibleValue, continueRow]);
  const locked = paused || !!opening;
  const filteredShownRows =
    !experience.simple && triageFilter !== 'all'
      ? shownRows.filter((item) => classifyTaskLane(item, policy).lane === triageFilter)
      : shownRows;
  useTaskQueueKeys(filteredShownRows, !locked && !loading);
  const authorizedFirst = currentHomeTask({
    tasks: visibleValue,
    bucket,
    offset,
    company,
    loading,
    error: !!(error || openError || profileError),
    scopeMatches: !onCompanyChange || company === initialCompanyId,
    searchPending: query.trim() !== search,
  });
  // Preserve the queue layout while the action button is disabled.
  const plan = todayPlan(
    filteredShownRows,
    company,
    !!authorizedFirst && !employee && !finance && !!profile,
  );
  const first = plan?.first;
  const financeNext = profile?.can_finance
    ? currentHomeTask(
        {
          tasks: visibleValue,
          bucket,
          offset,
          company,
          loading,
          error: !!(error || openError || profileError),
          scopeMatches: !onCompanyChange || company === initialCompanyId,
          searchPending: query.trim() !== search,
        },
        true,
      )
    : undefined;
  /**
   * 退回件要在首屏自己说话：员工不该先滚过整张清单才知道哪一单要改。
   * 只取真实返回的 state==='returned'，没有退回件时这一块完全不渲染。
   */
  const returnedTasks = employee ? rows.filter((item) => item.state === 'returned') : [];
  const returnedLead = returnedTasks[0];
  /**
   * 财务的首屏只留一条状态：有下一项就能直接办，没有就说清为什么没有，
   * 绝不把「读不到」写成「已办完」。
   */
  const financeStatus = !profile?.can_finance
    ? '财务权限已更新，当前无法核验或移交'
    : loading
      ? '正在读取当前清单…'
      : error || profileError || openError
        ? '资料状态暂时无法确认，请处理下方提示'
        : financeNext
          ? '下一项已就绪，可直接核验'
          : '当前清单没有待核验资料';
  const roleGuide = guide && (
    <section className="workspace-role-guide" aria-label="当前职责与授权范围">
      <details>
        <summary>
          <span>岗位与权限</span>
          <span className="sr-only">{guide.label}</span>
          <span>查看岗位与操作说明</span>
        </summary>
        <div className="workspace-role-guide-content">
          <div className="workspace-role-guide-main">
            <p>{guide.focus}</p>
          </div>
          <RoleQuickStart guide={guide} />
          <div className="workspace-role-guide-actions">
            <span>当前可操作</span>
            <ul>
              {guide.actions.map((action) => (
                <li key={action}>{action}</li>
              ))}
            </ul>
          </div>
          <p className="workspace-role-guide-boundary">{guide.boundary}</p>
        </div>
      </details>
    </section>
  );
  return (
    <main
      className={
        'workspace-home' +
        (experience.simple ? ' workspace-simple' : '') +
        (employee ? ' workspace-employee' : finance ? ' workspace-finance' : '') +
        (professional ? ' workspace-professional' : '') +
        (finance || employee ? ' workspace-dense' : '')
      }
    >
      <header className="workspace-heading">
        <div>
          {/* 财务每天要越过标题才能读到第一笔金额：标题只留一个词，说明收到岗位说明里。 */}
          <h1>{finance ? '待核验' : copy.name}</h1>
          {!employee && !finance && <p>{copy.subtitle}</p>}
        </div>
        <div className="workspace-header-actions">
          {presentationRole(profile) === 'accountant' && profile?.can_accounting && onMonthly && (
            <button className="button secondary" disabled={locked} onClick={onMonthly}>
              办理客户月度任务 <ArrowRight size={15} />
            </button>
          )}
          <button
            className="button secondary workspace-refresh"
            aria-label="刷新工作台"
            title="刷新工作台"
            disabled={loading || locked}
            onClick={() => {
              onRetryProfile();
              void load();
            }}
          >
            <RefreshCw size={15} />
            <span>刷新工作台</span>
          </button>
          {profile?.can_review && !employee && !finance && (
            <button className="button secondary" disabled={locked} onClick={onReview}>
              开始批量复核
              <ArrowRight size={15} />
            </button>
          )}
        </div>
      </header>
      {employee && profile?.can_submit && !profileError && returnedLead && (
        <div className="workspace-returned" role="status" aria-label="被退回的单据">
          <div className="workspace-returned-head">
            <strong>
              {visibleValue?.pagination.has_more
                ? `当前页有 ${returnedTasks.length} 单被退回`
                : returnedTasks.length === 1
                  ? '有 1 单被退回'
                  : `有 ${returnedTasks.length} 单被退回`}
            </strong>
            <span className="workspace-returned-title">{returnedLead.title}</span>
            <div className="workspace-returned-actions">
              <button
                type="button"
                className="button secondary small"
                disabled={locked}
                onClick={() => void open(returnedLead)}
              >
                去补件
                <ArrowRight size={15} />
              </button>
            </div>
          </div>
          {returnedLead.return_reason?.trim() ? (
            <p className="workspace-returned-reason">
              <strong>退回原因：</strong>
              <span>{returnedLead.return_reason.trim()}</span>
            </p>
          ) : (
            <p className="workspace-returned-next">
              {taskPresentation(returnedLead, profileError ? null : profile).next}
            </p>
          )}
        </div>
      )}
      {employee && profile?.can_submit && !profileError && (
        <section
          className="workspace-intake-actions workspace-primary-intake"
          aria-label="提交与进度"
        >
          <div className="workspace-template-grid">
            {(
              [
                ['reimbursement', '提交报销', '员工垫付款项，附上票据和用途', Receipt],
                ['procurement_expense', '采购 / 费用', '记录公司采购或日常开销', ShoppingBag],
                ['daily_cashflow', '日常收支', '说明收到或付出的每一笔款项', ArrowRightLeft],
              ] as const
            ).map(([template, label, hint, Icon]) => (
              <button
                key={template}
                className="workspace-template-button"
                disabled={locked}
                onClick={() => onNew(template)}
              >
                <span className="workspace-template-icon" aria-hidden="true">
                  <Icon size={18} />
                </span>
                <span className="workspace-template-copy">
                  <strong>{label}</strong>
                  <small>{hint}</small>
                </span>
                <ArrowRight size={15} aria-hidden="true" />
              </button>
            ))}
          </div>
        </section>
      )}
      {profileError && (
        <p className="inline-error" role="alert">
          {profileError}
          <button className="text-button" onClick={onRetryProfile}>
            重新读取权限
          </button>
        </p>
      )}
      {!profile && !profileError && (
        <p className="loading-block">
          <LoaderCircle className="spinner" size={16} />
          正在读取我的工作范围…
        </p>
      )}
      {manager && profile && !profileError && (
        <section className="workspace-primary-manager" aria-label="企业经营与交付速览">
          <div className="workspace-manager-head">
            <div>
              <h2>本月经营与财务简报</h2>
              <p>
                {latestBriefing
                  ? `${latestBriefing.company_name} · ${latestBriefing.period} 财务简报已发布，可直接查看收支概览与月度资料包。`
                  : '会计正在核算本期账务；报表经独立复核并发布后，将在这里展示经营收支与待签收资料包。'}
              </p>
            </div>
            <div className="workspace-primary-actions">
              {latestBriefing && onBriefing && (
                <button
                  type="button"
                  className="button primary"
                  disabled={locked}
                  onClick={() => onBriefing(latestBriefing)}
                >
                  查看 {latestBriefing.period} 财务简报
                  <ArrowRight size={15} />
                </button>
              )}
              {onMaterials && (
                <button
                  type="button"
                  className="button secondary"
                  disabled={locked}
                  onClick={onMaterials}
                >
                  查看月度资料清单
                </button>
              )}
            </div>
          </div>
          <dl className="workspace-manager-metrics">
            <div>
              <dt>财务简报</dt>
              <dd>
                {visibleBriefings.length ? `${visibleBriefings.length} 期已发布` : '会计核算中'}
              </dd>
            </div>
            <div>
              <dt>待我确认</dt>
              <dd>
                {visibleValue?.counts.action != null
                  ? `${visibleValue.counts.action} 项`
                  : error
                    ? '暂不可用'
                    : '读取中'}
              </dd>
            </div>
            <div>
              <dt>服务办理中</dt>
              <dd>
                {visibleValue?.counts.waiting != null
                  ? `${visibleValue.counts.waiting} 项`
                  : error
                    ? '暂不可用'
                    : '读取中'}
              </dd>
            </div>
          </dl>
        </section>
      )}
      <section className="workspace-summary" aria-label="我的工作概览">
        <button
          className={bucket === 'action' ? 'active' : ''}
          aria-pressed={bucket === 'action'}
          disabled={locked}
          onClick={() => {
            setBucket('action');
            setOffset(0);
          }}
        >
          <span>
            <TriangleAlert size={16} />
            {employee ? '待我补件' : '需要我处理'}
          </span>
          {visibleValue?.counts.action != null ? (
            <strong>{visibleValue.counts.action}</strong>
          ) : (
            <span className="workspace-count-pending">
              {error
                ? '暂不可用'
                : visibleValue
                  ? employee
                    ? '去补件处理'
                    : '查看清单'
                  : '正在读取'}
            </span>
          )}
          <small>
            {visibleValue?.counts.action == null
              ? '数量暂未汇总，以当前清单为准'
              : experience.actionHint}
          </small>
        </button>
        <button
          className={bucket === 'waiting' ? 'active' : ''}
          aria-pressed={bucket === 'waiting'}
          disabled={locked}
          onClick={() => {
            setBucket('waiting');
            setOffset(0);
          }}
        >
          <span>
            <Clock3 size={16} />
            {employee ? '审批进度' : experience.waitingLabel}
          </span>
          {visibleValue?.counts.waiting != null ? (
            <strong>{visibleValue.counts.waiting}</strong>
          ) : (
            <span className="workspace-count-pending">
              {error
                ? '暂不可用'
                : visibleValue
                  ? employee
                    ? '看审批进度'
                    : '查看清单'
                  : '正在读取'}
            </span>
          )}
          <small>{employee ? '查看已提交单据流转状态' : '保留当前办理进度'}</small>
        </button>
      </section>
      <section
        className="panel workspace-inbox"
        aria-label={employee ? '我的提交与补件' : finance ? '待核验任务清单' : undefined}
      >
        {(() => {
          const backlogItems = !employee
            ? (visibleValue?.backlog_summary ?? []).filter((item) => item.count > 0)
            : [];
          const backlogSummaryText = backlogItems.length
            ? `当前页未完成事项：${backlogItems.map((item) => `${item.label.split('（')[0]} ${item.count}`).join(' · ')}`
            : '';
          return (
            <>
              <div className="workspace-inbox-heading">
                <div>
                  {!employee && !finance && (
                    <p className="workspace-section-eyebrow">当前工作清单</p>
                  )}
                  {finance ? (
                    bucket === 'due_soon' ? (
                      <h2>
                        即将到期
                        {visibleValue && <span>{visibleValue.pagination.total}</span>}
                      </h2>
                    ) : backlogSummaryText ? (
                      <p className="workspace-finance-backlog" aria-label="积压归因汇总">
                        {backlogSummaryText}
                      </p>
                    ) : (
                      <p className="workspace-finance-backlog">{financeStatus}</p>
                    )
                  ) : (
                    <h2>
                      {employee
                        ? '继续办理'
                        : bucket === 'action'
                          ? '需要我处理'
                          : bucket === 'due_soon'
                            ? '即将到期'
                            : '办理进度'}
                      {!employee && visibleValue && <span>{visibleValue.pagination.total}</span>}
                    </h2>
                  )}
                </div>
                {plan && (
                  <div className="workspace-daily-plan" aria-label="本页办理顺序">
                    本页可办理 {plan.total} 项 · 逾期 {plan.overdue} 项
                    {!continueRow && (
                      <>
                        {' '}
                        · {plan.overdue ? '优先办理' : '下一项'}　{plan.first.company_name} ·{' '}
                        {plan.first.action_label}
                      </>
                    )}
                  </div>
                )}
                <div className="workspace-view-tools">
                  {!employee && visibleValue?.queue_lanes && (
                    <button
                      type="button"
                      className={`button ${bucket === 'due_soon' ? 'primary' : 'secondary'} small`}
                      aria-pressed={bucket === 'due_soon'}
                      disabled={locked}
                      onClick={() => {
                        setBucket(bucket === 'due_soon' ? 'action' : 'due_soon');
                        setOffset(0);
                      }}
                    >
                      快到期 {visibleValue.queue_lanes.due_soon_total}
                    </button>
                  )}
                  <span className="task-key-hint" aria-hidden="true">
                    <kbd>J</kbd>
                    <kbd>K</kbd> 切换 · <kbd>Enter</kbd> 打开
                  </span>
                  {(continueRow || (finance && financeNext)) && (
                    <button
                      type="button"
                      className="button primary small"
                      disabled={locked || loading}
                      onClick={() => {
                        const target = continueRow ?? financeNext;
                        if (target) void open(target);
                      }}
                    >
                      {continueRow ? '继续下一条' : '核验下一项'}
                      <ArrowRight size={15} />
                    </button>
                  )}
                  {finance && onBusiness && (
                    <button
                      type="button"
                      className={`button ${financeNext ? 'secondary' : 'primary'} small`}
                      disabled={locked || !profile?.can_finance || !!profileError}
                      onClick={() => {
                        if (profile?.can_finance && !profileError) onBusiness();
                      }}
                    >
                      查看待核验事项
                    </button>
                  )}
                  {finance && onMaterials && (
                    <button
                      type="button"
                      className="button secondary small"
                      disabled={locked}
                      onClick={onMaterials}
                    >
                      资料清单
                    </button>
                  )}
                  {experience.simple && (
                    <button
                      type="button"
                      className="button secondary small"
                      aria-expanded={listOptionsOpen}
                      disabled={locked}
                      onClick={() => setListOptionsOpen((value) => !value)}
                    >
                      {listOptionsOpen ? '收起列表选项' : '显示列表选项'}
                    </button>
                  )}
                  {showListOptions && (
                    <>
                      <div className="workspace-density" role="group" aria-label="待办显示密度">
                        <button
                          className={density === 'list' ? 'active' : ''}
                          aria-label="清单视图"
                          aria-pressed={density === 'list'}
                          disabled={locked}
                          onClick={() => setDensity('list')}
                        >
                          <List size={16} />
                        </button>
                        <button
                          className={density === 'table' ? 'active' : ''}
                          aria-label="紧凑表格视图"
                          aria-pressed={density === 'table'}
                          disabled={locked}
                          onClick={() => setDensity('table')}
                        >
                          <Table2 size={16} />
                        </button>
                      </div>
                      <button
                        className="button secondary small"
                        disabled={locked}
                        onClick={saveView}
                      >
                        <Save size={14} />
                        保存视图
                      </button>
                    </>
                  )}
                  {!continueRow && first && !employee && !finance && (
                    <button
                      className="button primary small"
                      disabled={locked || loading}
                      onClick={() => {
                        const target = continueRow ?? first;
                        if (target) void open(target);
                      }}
                    >
                      <Play size={14} />
                      处理下一项
                    </button>
                  )}
                </div>
              </div>
              {(!employee || showListOptions || !!query || !!kind || !!company) && (
                <div className="workspace-inbox-filters">
                  <label className="agent-search workspace-task-search">
                    <Search size={16} />
                    <input
                      aria-label="搜索工作事项"
                      placeholder="搜索事项或企业"
                      maxLength={200}
                      value={query}
                      disabled={locked}
                      onChange={(event) => setQuery(event.target.value)}
                    />
                    {query && (
                      <button type="button" aria-label="清空事项搜索" onClick={() => setQuery('')}>
                        <X size={14} />
                      </button>
                    )}
                  </label>
                  <label className="workspace-select">
                    <span className="sr-only">事项类型</span>
                    <select
                      aria-label="筛选待办类型"
                      value={kind}
                      disabled={locked}
                      onChange={(event) => {
                        setKind(event.target.value as TaskKind | '');
                        setOffset(0);
                      }}
                    >
                      <option value="">全部事项类型</option>
                      {Object.entries(taskLabels)
                        .filter(
                          ([key]) =>
                            !experience.kinds || experience.kinds.includes(key as TaskKind),
                        )
                        .map(([key]) => (
                          <option key={key} value={key}>
                            {taskKindLabel(key as TaskKind, profileError ? null : profile)}
                          </option>
                        ))}
                    </select>
                  </label>
                  {profile?.companies.length === 1 && experience.simple && !company ? (
                    <span className="workspace-company-identity">{profile.companies[0].name}</span>
                  ) : (
                    <AgentCompanyPicker
                      session={session}
                      value={company}
                      disabled={locked}
                      revision={revision + privacyRevision}
                      onChange={(id) => {
                        setCompany(id);
                        setOffset(0);
                        onCompanyChange?.(id);
                      }}
                    />
                  )}
                  {showListOptions && (
                    <label className="workspace-select">
                      <span className="sr-only">排序</span>
                      <select
                        aria-label="待办排序"
                        value={sort}
                        disabled={locked}
                        onChange={(event) => {
                          setSort(event.target.value as WorkspaceSort);
                          setOffset(0);
                        }}
                      >
                        {Object.entries(workspaceSortLabels).map(([key, label]) => (
                          <option key={key} value={key}>
                            {label}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                </div>
              )}
              {experience.processing && session.firm_id && (
                <details key={session.scope_key} className="personal-task-options">
                  <summary>个人筛选设置</summary>
                  <form
                    onSubmit={(event) => {
                      event.preventDefault();
                      const smallAmountYuan = Number(
                        new FormData(event.currentTarget).get('amount'),
                      );
                      if (!saveTriagePolicy(session, { smallAmountYuan })) {
                        setViewNotice('未能保存。请检查金额及浏览器存储权限。');
                        return;
                      }
                      setPreference({ scope: session.scope_key, policy: { smallAmountYuan } });
                      setViewNotice('个人筛选已保存，仅影响当前浏览器的待办分类。');
                    }}
                  >
                    <label>
                      小额筛选上限（元）
                      <input
                        key={policy.smallAmountYuan}
                        type="number"
                        required
                        min={100}
                        max={DEFAULT_TRIAGE_POLICY.smallAmountYuan}
                        step={1}
                        defaultValue={policy.smallAmountYuan}
                        name="amount"
                      />
                    </label>
                    <button type="submit" className="button secondary small" disabled={locked}>
                      保存筛选
                    </button>
                    <span>
                      100 至 5,000 元，仅本机本人使用。不会改变异常提示、批量勾选或复核条件。
                    </span>
                  </form>
                </details>
              )}
              {showListOptions && !!views.length && (
                <div className="workspace-saved-views" aria-label="常用工作视图">
                  <span>常用视图</span>
                  {views.map((view, index) => (
                    <div key={index}>
                      <button disabled={locked} onClick={() => restoreView(view)}>
                        {index + 1} ·{' '}
                        {view.kind
                          ? taskKindLabel(view.kind, profileError ? null : profile)
                          : view.bucket === 'action'
                            ? '待处理'
                            : view.bucket === 'due_soon'
                              ? '即将到期'
                              : '办理进度'}
                        {view.company_id ? ' · 指定企业' : ''}
                      </button>
                      <button
                        aria-label={`删除常用视图 ${index + 1}`}
                        disabled={locked}
                        onClick={() => removeView(index)}
                      >
                        <X size={12} />
                      </button>
                    </div>
                  ))}
                </div>
              )}
              {!employee && !finance && !!backlogSummaryText && (
                <p className="workspace-view-notice" aria-label="积压归因汇总">
                  {backlogSummaryText}
                </p>
              )}
            </>
          );
        })()}
        {viewNotice && (
          <p className="workspace-view-notice" role="status">
            {viewNotice}
          </p>
        )}
        {(openError || error) && (
          <div className="inline-error workspace-load-error" role="alert">
            <p>{openError || error}</p>
            {openError && !error && (
              <div className="workspace-recovery-actions">
                <button
                  type="button"
                  className="text-button"
                  disabled={loading || locked}
                  onClick={() => {
                    setOpenError('');
                    if (failedOpen.current) void open(failedOpen.current);
                    else void load();
                  }}
                >
                  重新读取待办
                </button>
              </div>
            )}
            {error && readHint && (
              <>
                <p className="workspace-recovery-next">{readHint.next}</p>
                <div className="workspace-recovery-actions">
                  {readHint.action === 'reload' && (
                    <button
                      type="button"
                      className="text-button"
                      disabled={loading || locked}
                      onClick={() => void load()}
                    >
                      重新读取待办
                    </button>
                  )}
                  {readHint.action === 'permissions' && !profileError && (
                    <button
                      type="button"
                      className="text-button"
                      disabled={loading || locked}
                      onClick={onRetryProfile}
                    >
                      重新读取权限
                    </button>
                  )}
                </div>
              </>
            )}
          </div>
        )}
        {!loading && continueRow && (
          <div className="workspace-continue-banner" role="status">
            <div>
              <strong>已返回待办队列</strong>
              <p>
                下一条：
                {taskTitle(
                  continueRow,
                  taskPresentation(continueRow, profileError ? null : profile),
                )}
                。打开前仍会按最新权限与版本重新核验，不会自动确认。
              </p>
            </div>
            <div className="workspace-continue-actions">
              <button
                type="button"
                className="button primary small"
                disabled={locked}
                onClick={() => void open(continueRow)}
              >
                继续下一条
                <ArrowRight size={14} />
              </button>
              <button
                type="button"
                className="text-button"
                disabled={locked}
                onClick={() => {
                  setContinueDismissed(true);
                  setNextKey('');
                  onProgressChange?.({
                    bucket,
                    kind,
                    companyId: company,
                    offset,
                    sort,
                    density,
                    query,
                    optionsOpen: listOptionsOpen,
                    nextTaskKey: '',
                  });
                }}
              >
                暂不继续
              </button>
            </div>
          </div>
        )}
        {!experience.simple &&
          rows.length > 0 &&
          (() => {
            const decisions = rows.map((item) => ({
              task: item,
              decision: classifyTaskLane(item, policy),
            }));
            const greenCount = decisions.filter((d) => d.decision.lane === 'green_pass').length;
            const riskCount = decisions.filter((d) => d.decision.lane === 'high_risk').length;
            const waitCount = decisions.filter((d) => d.decision.lane === 'waiting').length;
            return (
              <div className="fsc-mailbox-tabs">
                <div className="fsc-mailbox-tab-group" role="tablist" aria-label="本页待办分类">
                  {(
                    [
                      ['all', `本页全部 (${rows.length})`],
                      ['green_pass', `小额待核对 (${greenCount})`],
                      ['high_risk', `重点核对 (${riskCount})`],
                      ['waiting', `待子公司补件 (${waitCount})`],
                    ] as const
                  ).map(([lane, label]) => (
                    <button
                      key={lane}
                      type="button"
                      role="tab"
                      aria-selected={triageFilter === lane}
                      className={
                        'fsc-mailbox-tab ' + lane + (triageFilter === lane ? ' active' : '')
                      }
                      onClick={() => setTriageFilter(lane)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                {profile?.can_review && (
                  <button
                    type="button"
                    className="fsc-mailbox-batch-btn"
                    disabled={locked}
                    onClick={onReview}
                  >
                    进入批量复核
                  </button>
                )}
              </div>
            );
          })()}
        {loading ? (
          <p className="loading-block">
            <LoaderCircle className="spinner" size={16} />
            正在读取待办…
          </p>
        ) : rows.length ? (
          (() => {
            const selectedTask = !experience.simple
              ? (filteredShownRows.find((item) => item.key === previewKey) ??
                filteredShownRows[0] ??
                null)
              : null;
            const selectedDecision = selectedTask ? classifyTaskLane(selectedTask, policy) : null;
            const selectedOa = selectedTask ? parseOaRef(selectedTask.title) : null;
            return (
              <div className={!experience.simple && selectedTask ? 'fsc-mailbox-split' : ''}>
                <div
                  className={
                    'workspace-task-list ' + (density === 'table' ? 'workspace-table-view' : '')
                  }
                >
                  {density === 'table' && (
                    <div className="workspace-table-labels" aria-hidden="true">
                      <span>事项 / 子公司</span>
                      <span>状态 / 期限</span>
                      <span>金额</span>
                      <span>下一步</span>
                    </div>
                  )}
                  {!filteredShownRows.length && (
                    <p className="workspace-view-notice" role="status">
                      本页没有此类待办。
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => setTriageFilter('all')}
                      >
                        查看本页全部
                      </button>
                    </p>
                  )}
                  {filteredShownRows.map((task) => {
                    const summary = taskPresentation(task, profileError ? null : profile);
                    const decision = !experience.simple ? classifyTaskLane(task, policy) : null;
                    const oaParsed = parseOaRef(task.title);
                    const steps = employee ? employeeProgressSteps(task.state) : null;
                    const isPreviewActive = selectedTask?.key === task.key;
                    return (
                      <article
                        className={
                          'workspace-task ' +
                          (task.overdue ? 'overdue ' : '') +
                          (isPreviewActive ? 'fsc-mail-active' : '')
                        }
                        key={task.key}
                        data-task-key={task.key}
                        data-summary={summary.key}
                        onClick={() => {
                          if (!experience.simple) setPreviewKey(task.key);
                        }}
                      >
                        <div className="workspace-task-main">
                          <div className="workspace-task-meta">
                            <span className="workspace-task-kind">{summary.kindLabel}</span>
                            <span>{task.company_name}</span>
                            {decision && (
                              <span className={`fsc-triage-pill ${decision.lane}`}>
                                {decision.badge}
                              </span>
                            )}
                            {oaParsed.oaRef && (
                              <span className="fsc-oa-badge">原审批 {oaParsed.oaRef}</span>
                            )}
                            {task.overdue && <span className="case-overdue">已逾期</span>}
                            <span className="workspace-task-mobile-amount">
                              {formatTaskAmount(task.amount)}
                            </span>
                          </div>
                          <h3>{taskTitle(task, summary)}</h3>
                          {task.state === 'returned' && task.return_reason?.trim() && (
                            <p className="workspace-task-return-reason">
                              <strong>退回原因：</strong>
                              {task.return_reason.trim()}
                            </p>
                          )}
                          {(!employee || summary.key !== 'mine') && (
                            <small>负责人：{summary.responsible}</small>
                          )}
                          {steps && (
                            <ol className="fsc-logistics-steps" aria-label="报销与打款进度">
                              {steps.map((step) => (
                                <li key={step.label} className={step.status}>
                                  <span className="fsc-logistics-dot" aria-hidden="true" />
                                  <span>{step.label}</span>
                                </li>
                              ))}
                            </ol>
                          )}
                          {summary.key === 'blocked' ? (
                            <p className="workspace-task-guidance">
                              <span>下一步</span>
                              {summary.next}
                            </p>
                          ) : (
                            <details className="workspace-task-help">
                              <summary>处理说明</summary>
                              <p className="workspace-task-guidance">
                                <span>下一步</span>
                                {summary.next}
                              </p>
                            </details>
                          )}
                        </div>
                        <div className="workspace-task-state">
                          <span data-summary={summary.key} className="workspace-state-pill">
                            {summary.label}
                          </span>
                          <span className="workspace-task-detail" data-state={task.state}>
                            {summary.detail}
                          </span>
                          <small className="workspace-task-next-step">
                            下一步：{summary.actionLabel}
                          </small>
                          {(task.due_on || !employee) && (
                            <small>{task.due_on ? `期限 ${task.due_on}` : '未设置期限'}</small>
                          )}
                        </div>
                        <span className="workspace-task-amount">
                          {formatTaskAmount(task.amount)}
                        </span>
                        <button
                          className="button secondary task-open-button"
                          disabled={locked}
                          onClick={(event) => {
                            event.stopPropagation();
                            void open(task);
                          }}
                        >
                          {opening === task.key ? (
                            <LoaderCircle className="spinner" size={15} />
                          ) : null}
                          {summary.actionLabel}
                          <ArrowRight size={15} />
                        </button>
                      </article>
                    );
                  })}
                </div>
                {!experience.simple && selectedTask && selectedDecision && (
                  <aside className="fsc-mailbox-preview" aria-label="同屏单据速览与审单指引">
                    <header className="fsc-preview-head">
                      <span className={`fsc-triage-pill ${selectedDecision.lane}`}>
                        {selectedDecision.badge}
                      </span>
                      <strong>{selectedTask.company_name}</strong>
                      <small>{selectedTask.period || '当前账期'}</small>
                    </header>
                    <h3 className="fsc-preview-title">
                      {selectedOa?.cleanText || selectedTask.title}
                    </h3>
                    <dl className="fsc-preview-facts">
                      <div>
                        <dt>涉及金额</dt>
                        <dd>{formatTaskAmount(selectedTask.amount)}</dd>
                      </div>
                      <div>
                        <dt>原办公审批单</dt>
                        <dd>{selectedOa?.oaRef || '打开原件后核对截图/单号'}</dd>
                      </div>
                      <div>
                        <dt>当前经办</dt>
                        <dd>{selectedTask.responsible || '待分配'}</dd>
                      </div>
                      <div>
                        <dt>目标期限</dt>
                        <dd>{selectedTask.due_on || '常规办理'}</dd>
                      </div>
                    </dl>
                    <div className={`fsc-preview-box ${selectedDecision.lane}`}>
                      <strong>
                        {selectedDecision.lane === 'high_risk'
                          ? '重点核对原因'
                          : selectedDecision.lane === 'green_pass'
                            ? '小额筛选依据'
                            : selectedDecision.badge === '金额待核对'
                              ? '金额待核对'
                              : '办理指引'}
                      </strong>
                      <ul>
                        {selectedDecision.reasons.map((reason) => (
                          <li key={reason}>{reason}</li>
                        ))}
                      </ul>
                    </div>
                    <div className="fsc-preview-actions">
                      <button
                        type="button"
                        className="button primary"
                        disabled={locked}
                        onClick={() => void open(selectedTask)}
                      >
                        {selectedDecision.badge === '金额待核对'
                          ? '打开原件核对'
                          : '打开原件并同屏办理'}
                        <ArrowRight size={15} />
                      </button>
                      {profile?.can_accounting && (
                        <button
                          type="button"
                          className="button secondary"
                          disabled={locked}
                          onClick={onAccounting}
                        >
                          纯手工改凭证 / 查账套
                        </button>
                      )}
                    </div>
                  </aside>
                )}
              </div>
            );
          })()
        ) : (
          !error &&
          visibleValue && (
            <div className="workspace-clear">
              <CheckCircle2 size={27} />
              <strong>
                {bucket === 'action'
                  ? '当前筛选下没有待处理事项'
                  : bucket === 'due_soon'
                    ? '当前筛选下没有 3 天内到期或已逾期事项'
                    : '当前筛选下暂无等待事项'}
              </strong>
              <p>
                {company
                  ? '保持指定企业范围，可调整事项类型或搜索条件。'
                  : '新审批、补件、会计异常和迁移事项会集中显示在这里。'}
              </p>
              {(query.trim() || kind) && (
                <button
                  type="button"
                  className="text-button"
                  disabled={loading || locked}
                  onClick={() => {
                    setQuery('');
                    setSearch('');
                    setKind('');
                    setOffset(0);
                  }}
                >
                  清除搜索和类型
                </button>
              )}
            </div>
          )
        )}
        {employee && rows.length > 3 && !showListOptions && !query && !kind && offset === 0 && (
          <button
            className="text-button workspace-expand-tasks"
            disabled={locked}
            aria-expanded={!compactTasks}
            onClick={() => setExpandedTasks((value) => !value)}
          >
            {compactTasks ? `展开本页全部 ${rows.length} 项` : '收起清单'}
          </button>
        )}
        {visibleValue && (!employee || visibleValue.pagination.has_more || offset > 0) && (
          <div className="pagination-controls">
            <span>共 {visibleValue.pagination.total} 项 · 每页 20 项</span>
            <button
              className="button secondary small"
              disabled={loading || locked || offset === 0}
              onClick={() => setOffset((n) => Math.max(0, n - 20))}
            >
              上一页待办
            </button>
            <button
              className="button secondary small"
              disabled={loading || locked || !visibleValue.pagination.has_more}
              onClick={() => setOffset((n) => n + 20)}
            >
              下一页待办
            </button>
          </div>
        )}
      </section>
      {roleGuide}
      {!!briefings.length && (
        <section aria-label="本月财税简报入口">
          <details className="workspace-supporting">
            <summary>
              <FileText size={16} />
              <strong>查看已完成期间的财税简报</strong>
            </summary>
            <div className="workspace-briefing-links">
              {briefings
                .filter((item) => !company || item.company_id === company)
                .map((item) => (
                  <button
                    key={item.book_id}
                    type="button"
                    disabled={locked || !onBriefing}
                    onClick={() => onBriefing?.(item)}
                  >
                    <span>
                      <strong>{item.company_name}</strong>
                      <small>
                        {item.book_name} · {item.period}
                      </small>
                    </span>
                    <span>
                      查看简报
                      <ArrowRight size={14} />
                    </span>
                  </button>
                ))}
            </div>
          </details>
        </section>
      )}
      {profile?.can_submit && !employee && (
        <details className="workspace-supporting">
          <summary>
            <FilePlus2 size={16} />
            <strong>记录本人业务</strong>
            <span>报销、采购费用与日常收支</span>
          </summary>
          <div className="workspace-supporting-actions">
            {(
              [
                ['reimbursement', '提交报销'],
                ['procurement_expense', '采购 / 费用'],
                ['daily_cashflow', '日常收支'],
              ] as const
            ).map(([template, label]) => (
              <button
                className="button secondary"
                key={template}
                disabled={locked}
                onClick={() => onNew(template)}
              >
                {label}
                <ArrowRight size={15} />
              </button>
            ))}
          </div>
        </details>
      )}
      {(profile?.can_accounting || (profile?.can_review && (employee || finance))) && (
        <details className="workspace-supporting">
          <summary>
            <FileText size={16} />
            <strong>其他已授权工作</strong>
          </summary>
          <div className="workspace-supporting-actions">
            {profile.can_accounting && (
              <button className="button secondary" disabled={locked} onClick={onAccounting}>
                进入会计账套
                <ArrowRight size={15} />
              </button>
            )}
            {profile.can_review && (employee || finance) && (
              <button className="button secondary" disabled={locked} onClick={onReview}>
                开始批量复核
                <ArrowRight size={15} />
              </button>
            )}
          </div>
        </details>
      )}
      {employee ? <OaMaterialRequestList session={session} /> : null}
      {unavailable && (
        <Suspense fallback={<p role="status">待办状态有变化，正在读取处理说明…</p>}>
          <TaskUnavailableDialog
            task={unavailable.task}
            reason={unavailable.reason}
            handler={unavailable.task.current_handler}
            detail={unavailable.detail}
            busy={latestBusy}
            onClose={() => setUnavailable(null)}
            onOpenLatest={unavailable.reason === 'stale' ? () => void openLatest() : undefined}
            onViewRecord={
              unavailable.reason === 'completed'
                ? () => {
                    const task = unavailable.task;
                    setUnavailable(null);
                    onViewCompleted?.(task);
                  }
                : undefined
            }
          />
        </Suspense>
      )}
      <p className="workspace-boundary">
        <CircleDot size={12} />
        智能辅助在后台验票、识别与起草分录；断网也可纯手工独立做账，所有正式凭证均须复核把关。
      </p>
    </main>
  );
}
