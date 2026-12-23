import { useEffect, useRef, useState } from 'react';
import {
  ArrowUpRight,
  Building2,
  CalendarDays,
  CalendarPlus,
  LoaderCircle,
  RefreshCw,
  Search,
  ClipboardList,
  FileText,
} from 'lucide-react';
import type { Session } from './types';
import './monthly-matrix.css';
import { durationLabel } from './efficiency-helpers';
import { validMonthlyPeriod } from './monthly-helpers';
import {
  monthlyCount,
  monthlyRowDestination,
  monthlyFocusLabels,
  type MonthlyFocus,
} from './monthly-workbench-types';
import type {
  MonthlyClients,
  MonthlyClientRow,
  MonthlyDestination,
} from './monthly-workbench-types';
import { monthlyMatrixStages, monthlyStages } from './monthly-stage-guide';
import { MonthlyBatchDialog } from './MonthlyBatchDialog';
import { AnnualMatrixPanel } from './AnnualMatrixPanel';
import { CloseCockpit } from './CloseCockpit';
import { BatchOperationsDialog } from './BatchOperationsDialog';
import { HandoffDialog } from './HandoffDialog';
import { HandoffSourcePanel } from './HandoffSourcePanel';
import { handoffOriginalHref } from './batch-operations';
import { useLocation, useNavigate } from 'react-router-dom';
import { useMonthlyData } from './useMonthlyData';
import type { MonthlyProgress } from './workspace-progress';
import './monthly.css';
import './service-plan.css';
import './workbench-focus.css';

export type MonthlyWorkbenchView = 'list' | 'matrix' | 'annual' | 'cockpit';

function ProgressCell({
  label,
  primary,
  secondary,
  attention = false,
  onOpen,
}: {
  label: string;
  primary: string;
  secondary: string;
  attention?: boolean;
  onOpen?: () => void;
}) {
  const content = (
    <>
      <span className="monthly-mobile-label">{label}</span>
      <strong>{primary}</strong>
      <small>{secondary}</small>
      {onOpen && <ArrowUpRight size={13} aria-hidden="true" />}
    </>
  );
  return onOpen ? (
    <button
      type="button"
      aria-label={`${label}：${primary}`}
      className={'monthly-progress-cell ' + (attention ? 'attention' : '')}
      onClick={onOpen}
    >
      {content}
    </button>
  ) : (
    <div className="monthly-progress-cell unavailable">{content}</div>
  );
}

export function MonthlyClientWorkbench({
  session,
  period,
  initialCompanyName,
  onBack,
  onPeriodChange,
  onOpen,
  revision = 0,
  onOpenServicePlan,
  canBatchOpen = false,
  progress,
  onProgressChange,
  view: viewProp,
  onViewChange,
}: {
  session: Session;
  period: string;
  initialCompanyName?: string;
  onBack?: () => void;
  onPeriodChange: (period: string) => void;
  onOpen: (target: MonthlyDestination) => void;
  revision?: number;
  onOpenServicePlan?: (target: {
    bookId: string;
    companyId: string;
    companyName: string;
    period: string;
  }) => void;
  canBatchOpen?: boolean;
  progress?: MonthlyProgress;
  onProgressChange?: (value: MonthlyProgress) => void;
  view?: MonthlyWorkbenchView;
  onViewChange?: (view: MonthlyWorkbenchView) => void;
}) {
  const initial = useRef(progress?.period === period ? progress : undefined);
  const seededSearch = initialCompanyName?.trim() || initial.current?.search || '';
  const [query, setQuery] = useState(initialCompanyName?.trim() || initial.current?.query || ''),
    [search, setSearch] = useState(seededSearch),
    [offset, setOffset] = useState(initialCompanyName?.trim() ? 0 : (initial.current?.offset ?? 0));
  const restoredScroll = useRef(false);
  const [focus, setFocus] = useState<MonthlyFocus>(initial.current?.focus ?? 'all');
  const [expandedRows, setExpandedRows] = useState<string[]>(initial.current?.expandedRows ?? []);
  const [batchOpen, setBatchOpen] = useState(false);
  const [localView, setLocalView] = useState<MonthlyWorkbenchView>('list');
  const view = viewProp ?? localView;
  const changeView = (next: MonthlyWorkbenchView) => {
    setLocalView(next);
    onViewChange?.(next);
  };
  const setView = changeView;
  const [operationsOpen, setOperationsOpen] = useState(false);
  const [initialBatchId, setInitialBatchId] = useState<string | undefined>();
  const [handoffOpen, setHandoffOpen] = useState(false);
  const location = useLocation(),
    navigate = useNavigate();
  const hasHandoffTarget = ['kind', 'id', 'version', 'fingerprint'].some((key) =>
    new URLSearchParams(location.search).has(`handoff_${key}`),
  );
  const selectedPeriod = validMonthlyPeriod(period) ? period : new Date().toISOString().slice(0, 7);
  const path =
    '/monthly/workbench?' +
    new URLSearchParams({
      period: selectedPeriod,
      search,
      focus,
      limit: '20',
      offset: String(offset),
    });
  const { data, loading, error, revoked, load } = useMonthlyData<MonthlyClients>(
    session,
    path,
    revision,
  );
  useEffect(() => {
    onProgressChange?.({ period: selectedPeriod, query, search, offset, focus, expandedRows });
  }, [selectedPeriod, query, search, offset, focus, expandedRows, onProgressChange]);
  useEffect(() => {
    if (!data || loading || revoked || restoredScroll.current) return;
    const frame = requestAnimationFrame(() => {
      window.scrollTo({ top: initial.current?.scrollY ?? 0, behavior: 'instant' });
      restoredScroll.current = true;
    });
    return () => cancelAnimationFrame(frame);
  }, [data, loading, revoked]);
  const matrixColumns = ['资料收集', '银行核销', '凭证复核', '税务核对', 'T+交接', '归档'];
  function open(
    row: MonthlyClientRow,
    view: MonthlyDestination['view'],
    filter?: MonthlyDestination['filter'],
  ) {
    const target = monthlyRowDestination(row, view, filter);
    return !revoked && target ? () => onOpen(target) : undefined;
  }
  function nextAction(row: MonthlyClientRow) {
    if (revoked || !row.book_id || !row.work?.target) return undefined;
    if (row.work.target === 'service') {
      if (
        !onOpenServicePlan ||
        !(row.permissions.edit || row.permissions.review || row.permissions.manage)
      )
        return undefined;
      return () =>
        onOpenServicePlan({
          bookId: row.book_id!,
          companyId: row.company_id,
          companyName: row.company_name,
          period: row.period,
        });
    }
    return open(row, row.work.target, row.work.target === 'review' ? 'pending' : undefined);
  }
  const pageRows = data?.rows ?? [];
  const closedCount = pageRows.filter((row) => row.status === 'closed').length;
  const noBookCount = pageRows.filter((row) => row.status === 'no_book').length;
  const openCount = pageRows.length - closedCount - noBookCount;
  const nextActionableRow = pageRows.find((row) => row.status !== 'closed' && !!nextAction(row));
  const nextActionableHandler = nextActionableRow ? nextAction(nextActionableRow) : undefined;
  const closedPercent = pageRows.length ? Math.round((closedCount / pageRows.length) * 100) : 0;
  return (
    <main className="monthly-workbench">
      <section className="page-heading">
        <div>
          {onBack && (
            <button type="button" className="text-button" onClick={onBack}>
              ← 返回各单位进度
            </button>
          )}
          <h1>客户月度工作</h1>
          <p className="page-description">选出要办理的客户，处理后回到当前清单继续。</p>
        </div>
        <div className="monthly-heading-actions">
          {canBatchOpen && (
            <>
              <button
                className="button secondary"
                disabled={loading || revoked}
                onClick={() => {
                  setInitialBatchId(undefined);
                  setOperationsOpen(true);
                }}
              >
                批量办理
              </button>
            </>
          )}
          {['owner', 'admin', 'operator', 'reviewer', 'viewer'].includes(session.role ?? '') && (
            <button
              className="button secondary"
              disabled={loading || revoked}
              onClick={() => setHandoffOpen(true)}
            >
              人工接手
            </button>
          )}
          {canBatchOpen && (
            <button
              className="button secondary"
              disabled={loading || revoked}
              onClick={() => setBatchOpen(true)}
            >
              <CalendarPlus size={15} />
              批量开期
            </button>
          )}
          <button
            className="button secondary"
            disabled={loading || revoked}
            onClick={() => void load()}
          >
            <RefreshCw size={15} />
            刷新进度
          </button>
        </div>
      </section>
      <nav className="monthly-view-switch" aria-label="月度工作视图">
        <button type="button" aria-pressed={view === 'list'} onClick={() => setView('list')}>
          按月清单
        </button>
        <button type="button" aria-pressed={view === 'matrix'} onClick={() => setView('matrix')}>
          矩阵总览
        </button>
        <button type="button" aria-pressed={view === 'annual'} onClick={() => setView('annual')}>
          年度矩阵
        </button>
        <button type="button" aria-pressed={view === 'cockpit'} onClick={() => setView('cockpit')}>
          结账进度
        </button>
      </nav>
      {view === 'cockpit' ? (
        <CloseCockpit
          session={session}
          period={selectedPeriod}
          revision={revision}
          onPeriodChange={onPeriodChange}
          onOpen={onOpen}
        />
      ) : view === 'annual' ? (
        <AnnualMatrixPanel
          session={session}
          year={Number(selectedPeriod.slice(0, 4))}
          revision={revision}
          onOpenMonth={(next) => {
            onPeriodChange(next);
            setView('list');
            setOffset(0);
            setFocus('all');
            setExpandedRows([]);
          }}
        />
      ) : view === 'matrix' ? (
        <section className="monthly-matrix-table" role="table" aria-label="单位 × 办理环节总览">
          <p className="monthly-matrix-hint">
            行是单位、列是本月亮点环节；数字取自接口权威字段，点格子直接进入对应办理页。窄屏请用「按月清单」。
          </p>
          <div className="monthly-matrix-head" role="row">
            <span role="columnheader">单位 · 期间</span>
            {matrixColumns.map((label) => (
              <span role="columnheader" key={label}>
                {label}
              </span>
            ))}
          </div>
          {(data?.rows ?? []).map((row) => {
            const stages = monthlyMatrixStages(row, (destination) => {
              if (!revoked) onOpen(destination);
            });
            const status =
              row.status === 'closed' ? '已锁期' : row.status === 'no_book' ? '待建账' : '开放期间';
            return (
              <div
                className="monthly-matrix-line"
                role="row"
                key={row.row_key}
                data-company={row.company_id}
                data-book={row.book_id ?? ''}
              >
                <div role="cell" className="monthly-matrix-unit">
                  <strong>{row.company_name}</strong>
                  <small>
                    {row.book_name ? `${row.book_name} · ` : ''}
                    {row.period} · {status}
                  </small>
                  {row.work?.target && (
                    <button
                      type="button"
                      className="text-button"
                      disabled={!nextAction(row)}
                      onClick={nextAction(row)}
                    >
                      {row.work.label}
                    </button>
                  )}
                </div>
                {stages.map((stage) => (
                  <button
                    type="button"
                    role="cell"
                    key={stage.key}
                    className={
                      'monthly-matrix-cell' +
                      (stage.attention ? ' attention' : '') +
                      (stage.current ? ' current' : '') +
                      (stage.done ? ' done' : '')
                    }
                    disabled={!stage.onOpen}
                    onClick={stage.onOpen}
                    title={stage.secondary}
                    aria-label={`${row.company_name} ${stage.label}：${stage.primary}`}
                  >
                    <strong>{stage.primary}</strong>
                    <small>
                      {stage.current
                        ? '当前'
                        : stage.done
                          ? '已完成'
                          : stage.attention
                            ? '待处理'
                            : stage.onOpen
                              ? '待办'
                              : '未授权'}
                    </small>
                  </button>
                ))}
              </div>
            );
          })}
          {!data?.rows.length && (
            <p className="monthly-empty">本月在当前授权范围内没有匹配客户。</p>
          )}
        </section>
      ) : (
        <>
          <form
            className="monthly-toolbar"
            onSubmit={(event) => {
              event.preventDefault();
              setSearch(query.trim());
              setOffset(0);
              setExpandedRows([]);
            }}
          >
            <label className="monthly-period">
              <CalendarDays size={16} />
              <span className="sr-only">客户进度月份</span>
              <input
                aria-label="客户进度月份"
                type="month"
                min="2000-01"
                max="2099-12"
                value={selectedPeriod}
                disabled={revoked}
                onChange={(event) => {
                  if (validMonthlyPeriod(event.target.value)) {
                    onPeriodChange(event.target.value);
                    setOffset(0);
                    setFocus('all');
                    setExpandedRows([]);
                  }
                }}
              />
            </label>
            <label className="monthly-search">
              <Search size={16} />
              <input
                aria-label="搜索月度客户"
                placeholder="搜索企业或账套"
                maxLength={120}
                value={query}
                disabled={revoked}
                onChange={(event) => setQuery(event.target.value)}
              />
            </label>
            <button className="button secondary small" disabled={revoked}>
              查找
            </button>
            <span>
              {data ? `共 ${data.pagination.total} 个授权账套 / 企业` : '正在核对授权范围'}
            </span>
          </form>
          <nav className="monthly-focus" aria-label="月度工作筛选">
            {Object.entries(monthlyFocusLabels).map(([key, label]) => (
              <button
                type="button"
                key={key}
                aria-pressed={focus === key}
                disabled={revoked}
                onClick={() => {
                  setFocus(key as MonthlyFocus);
                  setOffset(0);
                  setExpandedRows([]);
                }}
              >
                {label}
              </button>
            ))}
          </nav>
          {error && (
            <p className="inline-error" role="alert">
              {error}
            </p>
          )}
          {loading ? (
            <div className="monthly-skeleton" role="status" aria-live="polite" aria-busy="true">
              <span className="sr-only">正在读取本月进度…</span>
              {[0, 1, 2].map((index) => (
                <div
                  className="monthly-matrix-row monthly-skeleton-row"
                  aria-hidden="true"
                  key={index}
                >
                  <span className="monthly-skeleton-block" />
                  {[0, 1, 2, 3, 4, 5].map((cell) => (
                    <span className="monthly-skeleton-block" key={cell} />
                  ))}
                </div>
              ))}
            </div>
          ) : data ? (
            <div className="monthly-list-region">
              {pageRows.length > 0 && (
                <section className="monthly-page-progress" aria-label="本页月度推进概览">
                  <div className="monthly-page-progress-info">
                    <strong>
                      本页已锁期 {closedCount} / {pageRows.length} 家
                    </strong>
                    <span>
                      {openCount > 0 ? `办理中 ${openCount} 家` : '无开放中账套'}
                      {noBookCount > 0 ? ` · 待建账 ${noBookCount} 家` : ''}
                    </span>
                    <div
                      className="monthly-page-progress-bar"
                      role="progressbar"
                      aria-label="本页月度锁期进度"
                      aria-valuenow={closedCount}
                      aria-valuemin={0}
                      aria-valuemax={pageRows.length}
                    >
                      <span style={{ width: `${closedPercent}%` }} />
                    </div>
                  </div>
                  {nextActionableHandler && (
                    <button
                      type="button"
                      className="button primary small"
                      disabled={revoked}
                      onClick={nextActionableHandler}
                    >
                      顺次办理下一家
                      <ArrowUpRight size={14} />
                    </button>
                  )}
                </section>
              )}
              <section className="monthly-matrix" aria-label="企业月度进度矩阵">
                {data.rows.map((row) => (
                  <article
                    className="monthly-matrix-row"
                    key={row.row_key}
                    data-company={row.company_id}
                    data-book={row.book_id ?? ''}
                  >
                    <div className="monthly-client">
                      <Building2 size={18} />
                      <div>
                        <h2>{row.company_name}</h2>
                        <small>
                          {row.period} ·{' '}
                          {row.status === 'closed'
                            ? '期间已锁定'
                            : row.status === 'no_book'
                              ? '等待建账'
                              : '开放期间'}
                        </small>
                      </div>
                    </div>
                    <div className="monthly-work-next">
                      <div>
                        <span className="monthly-current-stage">
                          当前：{row.work?.label ?? '进度待核实'}
                        </span>
                        <p>
                          {row.work?.reason ??
                            '当前办理进度待核实，请展开明细核对；不会视为已经完成。'}
                        </p>
                        <span>
                          负责人：{row.work?.owner ?? '待确认'} ·{' '}
                          {row.work?.due_on ? `期限 ${row.work.due_on}` : '期限待安排'}
                        </span>
                      </div>
                      {row.work?.target && (
                        <button
                          type="button"
                          className="button secondary small"
                          disabled={!nextAction(row)}
                          onClick={nextAction(row)}
                        >
                          {row.work.label}
                          <ArrowUpRight size={14} />
                        </button>
                      )}
                    </div>
                    <details
                      className="monthly-row-details"
                      open={expandedRows.includes(row.row_key)}
                      onToggle={(event) => {
                        const expanded = event.currentTarget.open;
                        setExpandedRows((old) =>
                          expanded
                            ? old.includes(row.row_key)
                              ? old
                              : [...old, row.row_key].slice(-20)
                            : old.filter((key) => key !== row.row_key),
                        );
                      }}
                    >
                      <summary>查看各环节明细</summary>
                      <div className="monthly-detail-context">
                        <p>{row.book_name ?? '尚未建立本月账套'}</p>
                        {row.warnings?.length ? (
                          <details className="monthly-warning">
                            <summary>查看资料范围</summary>
                            <p>{row.warnings.join('；')}</p>
                          </details>
                        ) : null}
                        {onOpenServicePlan && row.book_id && (
                          <>
                            <button
                              type="button"
                              className="text-button monthly-service-entry"
                              disabled={
                                revoked ||
                                !(
                                  row.permissions.edit ||
                                  row.permissions.review ||
                                  row.permissions.manage
                                )
                              }
                              onClick={() =>
                                onOpenServicePlan({
                                  bookId: row.book_id!,
                                  companyId: row.company_id,
                                  companyName: row.company_name,
                                  period: row.period,
                                })
                              }
                            >
                              <ClipboardList size={12} /> 本月服务单与资料
                            </button>
                          </>
                        )}

                        {row.service_plan ? (
                          <p className="monthly-service-summary">
                            主办{' '}
                            {row.service_plan.lead_name ??
                              (row.service_plan.lead_user_id ? '已指派' : '尚未指派')}{' '}
                            · 截止 {row.service_plan.due_on}
                          </p>
                        ) : row.permissions.edit ||
                          row.permissions.review ||
                          row.permissions.manage ? (
                          <p className="monthly-service-summary">本月分工待建立</p>
                        ) : null}
                        {row.material_requests && (
                          <p className="monthly-service-summary">
                            必需资料待完成 {monthlyCount(row.material_requests.required_pending)} ·
                            待验收 {monthlyCount(row.material_requests.submitted)}
                          </p>
                        )}
                      </div>
                      <p className="monthly-stage-context">
                        当前对象：{row.company_name} · {row.period} · {row.book_name ?? '未建账套'}{' '}
                        · 服务单 v{row.service_plan?.version ?? '待建立'} ·
                        打开后保留月份、筛选和返回位置
                      </p>
                      <div className="monthly-detail-grid">
                        {monthlyStages(row, (destination) => {
                          if (!revoked) onOpen(destination);
                        }).map((stage) => (
                          <button
                            key={stage.key}
                            type="button"
                            className={
                              'monthly-progress-cell monthly-stage-cell' +
                              (stage.attention ? ' attention' : '') +
                              (stage.current ? ' current' : '') +
                              (stage.done ? ' done' : '')
                            }
                            aria-current={stage.current ? 'step' : undefined}
                            aria-label={`${stage.label}：${stage.primary}`}
                            disabled={!stage.onOpen}
                            onClick={stage.onOpen}
                          >
                            <span className="monthly-mobile-label">{stage.label}</span>
                            <strong>{stage.primary}</strong>
                            <small>{stage.secondary}</small>
                            <span className="monthly-stage-state">
                              {stage.current
                                ? '当前任务'
                                : stage.done
                                  ? '已完成'
                                  : stage.onOpen
                                    ? '待处理'
                                    : '未授权'}
                            </span>
                            {stage.onOpen && <ArrowUpRight size={13} aria-hidden="true" />}
                          </button>
                        ))}
                        <ProgressCell
                          label="人工投入"
                          primary={
                            row.efficiency.handling_seconds == null
                              ? '未采集 / 未授权'
                              : durationLabel(row.efficiency.handling_seconds)
                          }
                          secondary={`${monthlyCount(row.efficiency.reviews)} 审核 · ${monthlyCount(row.efficiency.manual_actions)} 次记录操作`}
                          onOpen={open(row, 'efficiency')}
                        />
                      </div>
                      <div className="monthly-stage-actions">
                        <button
                          className="text-button"
                          disabled={!open(row, 'balances')}
                          onClick={open(row, 'balances')}
                        >
                          参考余额与差异
                          <ArrowUpRight size={12} />
                        </button>
                        {row.closing.state === 'closed' && row.book_id && (
                          <button
                            className="text-button monthly-briefing-entry"
                            disabled={!open(row, 'briefing')}
                            onClick={open(row, 'briefing')}
                          >
                            <FileText size={12} />
                            查看本月财税简报
                          </button>
                        )}
                      </div>
                    </details>
                  </article>
                ))}
                {!data.rows.length && (
                  <div className="monthly-empty">
                    本月在当前授权范围内没有匹配客户。请调整月份或搜索条件。
                  </div>
                )}
              </section>
              <div className="pagination-controls">
                <span>
                  第 {data.rows.length ? data.pagination.offset + 1 : 0}–
                  {data.pagination.offset + data.rows.length} 项 · 每页 {data.pagination.limit} 项
                </span>
                <button
                  className="button secondary small"
                  disabled={loading || offset === 0}
                  onClick={() => {
                    setOffset(Math.max(0, offset - 20));
                    setExpandedRows([]);
                  }}
                >
                  上一页客户
                </button>
                <button
                  className="button secondary small"
                  disabled={loading || !data.pagination.has_more}
                  onClick={() => {
                    setOffset(offset + 20);
                    setExpandedRows([]);
                  }}
                >
                  下一页客户
                </button>
              </div>
              <p className="monthly-boundary">
                同企业的多个账套分别展示；无权限的数据保持未知。月结以当前事实的预检与人工锁期记录为准，交付完成须有回执核验。
              </p>
            </div>
          ) : null}
        </>
      )}
      {batchOpen && (
        <MonthlyBatchDialog
          session={session}
          period={selectedPeriod}
          initialSearch={search}
          onClose={() => setBatchOpen(false)}
          onOpened={() => void load()}
          onManageBatch={(id) => {
            setBatchOpen(false);
            setInitialBatchId(id);
            setOperationsOpen(true);
          }}
        />
      )}
      {operationsOpen && canBatchOpen && !revoked && (
        <BatchOperationsDialog
          key={`${session.scope_key}:${selectedPeriod}`}
          session={session}
          period={selectedPeriod}
          rows={data?.rows ?? []}
          initialBatchId={initialBatchId}
          onClose={() => {
            setOperationsOpen(false);
            void load();
          }}
        />
      )}
      {hasHandoffTarget && !revoked && (
        <HandoffSourcePanel
          key={`${session.scope_key}:${location.search}`}
          session={session}
          search={location.search}
          onClose={() => {
            const query = new URLSearchParams(location.search);
            for (const key of ['kind', 'id', 'version', 'fingerprint'])
              query.delete(`handoff_${key}`);
            void navigate({ pathname: location.pathname, search: query.toString() });
            setHandoffOpen(true);
          }}
        />
      )}
      {handoffOpen && !hasHandoffTarget && !revoked && (
        <HandoffDialog
          key={`${session.scope_key}:${selectedPeriod}`}
          session={session}
          period={selectedPeriod}
          canAssign={canBatchOpen}
          onOpenOriginal={(item) => {
            setHandoffOpen(false);
            void navigate(handoffOriginalHref(item));
          }}
          onClose={() => setHandoffOpen(false)}
        />
      )}
    </main>
  );
}
