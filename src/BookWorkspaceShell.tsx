import {
  lazy,
  Suspense,
  useEffect,
  useRef,
  useState,
  type MutableRefObject,
  type ReactNode,
} from 'react';
import {
  ArrowDownLeft,
  ArrowRight,
  ArrowUpRight,
  Building2,
  CheckCheck,
  ChevronRight,
  ClipboardCheck,
  Download,
  FileCheck2,
  FileText,
  Plus,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
} from 'lucide-react';
import { AccountingBookList } from './AccountingBookList';
import { api } from './api';
import { bookOptionLabel } from './desk-books';
import { EmptyState, PageControls, Spinner, StatCard } from './AppPrimitives';
import { AccountingBookToolbar, bookPipelineStep } from './AccountingBookToolbar';
import { AnalysisEvidencePanel } from './AnalysisEvidencePanel';
import { IndustryPanel } from './IndustryPanel';
import { downloadCsv, formatMoney } from './csv';
import type { Book, BookDetail, Draft, JournalLine, Me, Session, Workbench } from './types';
import type { StatementImport } from './useBookWorkspace';
import type { WorkspaceView } from './workspace-route';
import { currentReviewError, type ReviewFeedbackNotice } from './review-operation-feedback';
import './book-focused-shell.css';

const VoucherRegister = lazy(() => import('./VoucherRegister'));
const ProposalTasksPanel = lazy(() =>
  import('./ProposalTasksPanel').then((module) => ({ default: module.ProposalTasksPanel })),
);
const Reviewer = lazy(() =>
  import('./VoucherReviewer').then((module) => ({ default: module.Reviewer })),
);

const statusLabels: Record<Draft['status'], string> = {
  draft: '待审核',
  approved: '已审核',
  exported: '已导出',
};

const focusedViewHeadings: Partial<Record<WorkspaceView, { title: string; subtitle: string }>> = {
  delivery: {
    title: '月度交付与回执',
    subtitle: '先确认本月交付版本，再分别记录客户签收与财务软件导入结果。',
  },
  reconciliation: {
    title: '银企流水对账',
    subtitle: '先核对当前账户与未匹配流水，再逐笔勾对或转凭证。',
  },
  closing: {
    title: '月末关账预检',
    subtitle: '先清零阻断项与未审核凭证，确认无误后再执行锁期。',
  },
  settlement: {
    title: '收付款核销',
    subtitle: '核对收付款流水与往来单据，完成核销并复核余额。',
  },
  writeoff: {
    title: '回单与往来核销',
    subtitle:
      '导入银行回单与流水，按候选分摊核销应收应付；接受建议、确认核销、凭证复核与过账分别留痕。',
  },
  balances: {
    title: '期初余额与差异核对',
    subtitle: '比对账面余额与外部参考余额，定位并核清差异项。',
  },
  recurring: {
    title: '常用凭证',
    subtitle: '核对月度重复发生的固定凭证模板并按期生成草稿。',
  },
  briefing: {
    title: '月度经营简报',
    subtitle: '复核本期财务摘要与经营提示，确认后向子公司发布。',
  },
  integration: {
    title: '财务软件外部导出',
    subtitle: '按目标财务软件模板导出凭证包并跟踪导入回执。',
  },
  learning: {
    title: '审核样例与规则',
    subtitle: '沉淀复核修正样例与记账规则，提升制单一致性。',
  },
  ledger: {
    title: '账套主数据档案',
    subtitle: '维护当前账套往来单位、账户与基础主数据。',
  },
  migration: {
    title: '旧账迁移向导',
    subtitle: '核对历史账套余额与科目映射，平稳衔接新账期。',
  },
};

type Filter = 'all' | 'pending' | 'exception' | 'approved';
type Notice = ReviewFeedbackNotice;

export interface BookWorkspaceShellProps {
  session: Session;
  me: Me | null;
  routeView: WorkspaceView;
  bookView?: ReactNode;
  bookViewBusy?: boolean;
  bookViewDirty?: boolean;
  filter: Filter;
  navItems: { id: Filter; label: string }[];
  stats: Workbench['stats'] | undefined;
  workbench: Workbench | null;
  filteredBooks: Book[];
  detail: BookDetail | null;
  bookId: string;
  drafts: Draft[];
  activeDraft: Draft | undefined;
  approvedDraftIds: string[];
  selectedIds: string[];
  search: string;
  listTab: 'drafts' | 'sources' | 'exports';
  busy: string;
  operationBusy: string;
  bootLoading: boolean;
  bootError: string;
  bookLoading: boolean;
  bookError: string;
  draftLoading: boolean;
  draftError: string;
  reviewNavigationLoading: boolean;
  reviewDirty: boolean;
  historyLoading: boolean;
  historyError: string;
  exportHistory: { id: string; count: number; filename: string; created_at: string }[];
  focusBookRef: MutableRefObject<string>;
  pendingReview: MutableRefObject<{ bookId: string; draftId: string } | null>;
  initialize: (signal?: AbortSignal, focusId?: string) => unknown;
  refresh: (id: string) => Promise<void>;
  runAction: (name: string, action: () => Promise<void>) => Promise<void>;
  chooseBook: (id: string) => void;
  generateSuggestions: () => unknown;
  statementImport?: StatementImport | null;
  saveDraft: (
    draft: Draft,
    description: string,
    lines: JournalLine[],
    correctionReason?: string,
  ) => Promise<void>;
  approveDraft: (draft: Draft, reviewReason?: string) => Promise<void>;
  exportDrafts: () => unknown;
  setSearch: (value: string) => void;
  setBookOffset: (value: number) => void;
  setDraftOffset: (value: number) => void;
  setSourceOffset: (value: number) => void;
  setListTab: (value: 'drafts' | 'sources' | 'exports') => void;
  setDraftId: (value: string) => void;
  setSelectedIds: (value: string[] | ((current: string[]) => string[])) => void;
  setRouteView: (view: WorkspaceView) => void;
  setQueueTarget: (value: string) => void;
  setInlineTarget: (value: { bookId: string; draftId: string } | null) => void;
  setAssistantTarget: (value: { bookId: string; draftId: string; version: number } | null) => void;
  setCaseTarget: (
    value: { eventId?: string; bookId?: string; draftId?: string; title?: string } | undefined,
  ) => void;
  setNotice: (value: Notice) => void;
  reviewNotice?: Notice;
  changeBusinessBusy: (value: boolean) => void;
  changeReviewDirty: (value: boolean) => void;
  changeIntelligenceBusy: (value: boolean) => void;
  onOpenBookModal: () => void;
  onOpenImport: () => void;
}

export function BookWorkspaceShell({
  session,
  me,
  routeView,
  bookView,
  bookViewBusy = false,
  bookViewDirty = false,
  filter,
  navItems,
  stats,
  workbench,
  filteredBooks,
  detail,
  bookId,
  drafts,
  activeDraft,
  approvedDraftIds,
  selectedIds,
  search,
  listTab,
  busy,
  operationBusy,
  bootLoading,
  bootError,
  bookLoading,
  bookError,
  draftLoading,
  draftError,
  reviewNavigationLoading,
  reviewDirty,
  historyLoading,
  historyError,
  exportHistory,
  focusBookRef,
  pendingReview,
  initialize,
  refresh,
  runAction,
  chooseBook,
  generateSuggestions,
  statementImport,
  saveDraft,
  approveDraft,
  exportDrafts,
  setSearch,
  setBookOffset,
  setDraftOffset,
  setSourceOffset,
  setListTab,
  setDraftId,
  setSelectedIds,
  setRouteView,
  setQueueTarget,
  setInlineTarget,
  setAssistantTarget,
  setCaseTarget,
  setNotice,
  reviewNotice,
  changeBusinessBusy,
  changeReviewDirty,
  changeIntelligenceBusy,
  onOpenBookModal,
  onOpenImport,
}: BookWorkspaceShellProps) {
  const embeddedBusy = !!bookView && bookViewBusy;
  const canPrepareExport =
    !!detail?.book.permissions.review && detail.book.period_status !== 'closed';
  const embeddedDirty = !!bookView && bookViewDirty;
  const focused = !!bookView && routeView !== 'accounting';
  const [register, setRegister] = useState(false);
  const reviewPane = useRef<HTMLElement>(null);
  const [origin, setOrigin] = useState<HTMLButtonElement | null>(null);
  useEffect(() => setOrigin(null), [bookId, routeView]);
  function reviewFrom(button: HTMLButtonElement, id: string) {
    pendingReview.current = null;
    setDraftId(id);
    if (!window.matchMedia('(max-width: 900px)').matches) return;
    setOrigin(button);
    requestAnimationFrame(() => {
      reviewPane.current?.focus({ preventScroll: true });
      reviewPane.current?.scrollIntoView({ block: 'start', behavior: 'instant' });
    });
  }
  const [toolsOpen, setToolsOpen] = useState(
    () => typeof window === 'undefined' || window.innerWidth > 740,
  );
  useEffect(() => {
    const wide = window.matchMedia('(min-width:741px)');
    const sync = () => setToolsOpen(wide.matches);
    wide.addEventListener('change', sync);
    return () => wide.removeEventListener('change', sync);
  }, []);
  const posted = register && !focused && listTab === 'drafts';
  useEffect(() => setRegister(false), [bookId, routeView, filter]);
  const [selectorOpen, setSelectorOpen] = useState(() => false);
  useEffect(() => {
    if (typeof window === 'undefined') return;
    const onResize = () => {
      if (window.innerWidth <= 960) setSelectorOpen(false);
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  const configuring = focused && routeView === 'catalog';
  const focusedHeading = focused ? focusedViewHeadings[routeView] : undefined;
  const activeBookMeta = detail?.book ?? workbench?.books.find((book) => book.id === bookId);
  const accountLabel = configuring && activeBookMeta ? bookOptionLabel(activeBookMeta) : '';
  const scopeDescription = activeBookMeta
    ? [activeBookMeta.company_name, activeBookMeta.name, activeBookMeta.period]
        .filter((v, i, all) => v && all.indexOf(v) === i)
        .join(' · ')
    : undefined;
  const bookSelector = (
    <AccountingBookList
      books={filteredBooks}
      bookId={bookId}
      search={search}
      filtered={filter !== 'all'}
      busy={!!busy || reviewDirty || embeddedBusy || embeddedDirty}
      loading={bootLoading}
      pagination={workbench?.pagination}
      onChoose={chooseBook}
      onSearch={(value) => {
        focusBookRef.current = '';
        pendingReview.current = null;
        setSearch(value);
      }}
      onPage={(value) => {
        focusBookRef.current = '';
        pendingReview.current = null;
        setBookOffset(value);
      }}
    />
  );
  const selector =
    activeBookMeta || focused ? (
      <details
        className="book-focus-selector"
        open={selectorOpen}
        onToggle={(event) => setSelectorOpen(event.currentTarget.open)}
      >
        <summary aria-description={scopeDescription} title={scopeDescription}>
          <span>切换账套</span>
          {configuring && !selectorOpen && activeBookMeta && (
            <small
              className="catalog-book-label"
              data-standard={
                accountLabel ===
                activeBookMeta.period + ' · ' + (activeBookMeta.company_name || activeBookMeta.name)
              }
            >
              {accountLabel}
            </small>
          )}
          {selectorOpen && activeBookMeta && (
            <small className="book-focus-current">
              {activeBookMeta.company_name || activeBookMeta.name}
              {activeBookMeta.period ? ` · ${activeBookMeta.period}` : ''}
            </small>
          )}
        </summary>
        {bookSelector}
      </details>
    ) : (
      bookSelector
    );
  return (
    <main className="voucher-workspace">
      {!focused && (
        <section className="page-heading">
          <div>
            <h1>凭证管理</h1>
            {!posted && filter !== 'all' && (
              <small>{navItems.find((item) => item.id === filter)?.label}</small>
            )}
          </div>
          <button
            className="button secondary small"
            type="button"
            disabled={!!busy || reviewDirty || !me?.permissions.create_book}
            title={!me?.permissions.create_book ? '当前账号没有新建账套权限' : undefined}
            onClick={() => {
              setNotice(null);
              onOpenBookModal();
            }}
          >
            <Plus size={16} />
            新建账套
          </button>
        </section>
      )}
      {focused && focusedHeading && (
        <header className="book-focused-title">
          <h1>{focusedHeading.title}</h1>
          <p>{focusedHeading.subtitle}</p>
        </header>
      )}
      {bootLoading ? (
        <div className="loading-block">
          <Spinner />
          正在载入会计工作空间…
        </div>
      ) : bootError ? (
        <div className="connection-error" role="alert">
          <TriangleAlert size={25} />
          <div>
            <h2>工作空间暂时无法连接</h2>
            <p>{bootError}</p>
            {session.mode === 'local' && <code>后端默认地址：127.0.0.1:8000</code>}
          </div>
          <button className="button secondary" onClick={() => void initialize()}>
            重新连接
          </button>
        </div>
      ) : (
        <>
          {!focused && (
            <>
              <details className="voucher-extra">
                <summary>账套概况与记账流程</summary>
                <section className="stats-grid" aria-label="事务所账务概览">
                  <StatCard
                    label="管理账套"
                    value={stats?.book_count ?? 0}
                    unit="家"
                    icon={<Building2 size={19} />}
                    hint="当前事务所客户企业"
                  />
                  <StatCard
                    label="待审核凭证"
                    value={stats?.pending_count ?? 0}
                    unit="张"
                    icon={<ClipboardCheck size={19} />}
                    hint="等待会计核对与确认"
                  />
                  <StatCard
                    label="待处理异常"
                    value={stats?.exception_count ?? 0}
                    unit="项"
                    icon={<TriangleAlert size={19} />}
                    hint="优先处理缺证及校验问题"
                    warning
                  />
                  <StatCard
                    label="已审核凭证"
                    value={stats?.approved_count ?? 0}
                    unit="张"
                    icon={<CheckCheck size={19} />}
                    hint="含已导出，交付后请核对回执"
                  />
                </section>
                <section className="process-strip" aria-label="记账流程">
                  <span>
                    <span className="step-number">01</span>导入网银流水 / 传票
                  </span>
                  <ArrowRight size={15} />
                  <span>
                    <span className="step-number">02</span>智能起草或纯手工填制凭证
                  </span>
                  <ArrowRight size={15} />
                  <span>
                    <span className="step-number">03</span>总账复核与四步月结锁期
                  </span>
                  <p>
                    <ShieldCheck size={14} />
                    支持断网纯手工 · 按 = 键自动配平
                  </p>
                </section>
              </details>
            </>
          )}
          {!focused && detail?.book && (
            <details className="voucher-extra">
              <summary>行业核算</summary>
              <IndustryPanel
                session={session}
                companyId={detail.book.company_id}
                companyName={detail.book.company_name || detail.book.name}
                period={detail.book.period}
              />
            </details>
          )}
          <div
            className={
              'workspace-grid' + (posted ? ' posted-only' : '') + (bookView ? ' book-focus' : '')
            }
          >
            <div className="work-column">
              {!configuring && selector}
              <section
                className={
                  configuring ? 'panel transaction-panel catalog-panel' : 'panel transaction-panel'
                }
              >
                {configuring && selector}
                {!posted && (
                  <details
                    key={configuring ? 'catalog' : 'pipeline'}
                    className="voucher-tools"
                    open={configuring ? undefined : toolsOpen || focused}
                    onToggle={(event) => {
                      if (!focused) setToolsOpen(event.currentTarget.open);
                    }}
                  >
                    <summary>{configuring ? '记账流程' : '账套操作与记账流程'}</summary>
                    <AccountingBookToolbar
                      book={detail?.book}
                      fallbackName={workbench?.books.find((book) => book.id === bookId)?.name}
                      busy={!!busy || embeddedBusy}
                      loading={bookLoading}
                      dirty={reviewDirty || embeddedDirty}
                      activeStep={bookPipelineStep(routeView, listTab)}
                      onImport={() => {
                        setNotice(null);
                        onOpenImport();
                      }}
                      onWorkspace={(view, step) => {
                        // 第①步回到“原始流水”，第③步回到“凭证列表”，避免同名视图停留旧标签。
                        if (step === 'intake') setListTab('sources');
                        else if (step === 'queue') {
                          setRegister(false);
                          setListTab('drafts');
                        }
                        setRouteView(view);
                      }}
                    />
                  </details>
                )}
                {focused &&
                  listTab === 'sources' &&
                  statementImport?.scopeKey === session.scope_key &&
                  statementImport?.book_id === bookId &&
                  statementImport.imported > 0 &&
                  !statementImport.replayed &&
                  detail?.book.id === bookId &&
                  detail.book.permissions.edit &&
                  detail.book.period_status === 'open' && (
                    <div className="statement-handoff" role="group" aria-label="流水导入后续办理">
                      <span>
                        已新增 {statementImport.imported}{' '}
                        条流水。按规则处理本账套全部未制单流水，仅生成草稿，仍须独立审核。
                      </span>
                      <button
                        type="button"
                        className="button primary small"
                        disabled={
                          !!busy || bookLoading || reviewDirty || embeddedBusy || embeddedDirty
                        }
                        onClick={() => {
                          pendingReview.current = null;
                          setDraftId('');
                          setSelectedIds([]);
                          setRegister(false);
                          setRouteView('accounting');
                          void generateSuggestions();
                        }}
                      >
                        生成记账建议并核对
                      </button>
                    </div>
                  )}
                {detail?.book.period && (
                  <details className="voucher-extra">
                    <summary>{configuring ? '核对依据' : '查看核对依据'}</summary>
                    <AnalysisEvidencePanel
                      session={session}
                      bookId={bookId}
                      period={detail.book.period}
                      companyId={
                        detail.book.company_id ??
                        workbench?.books.find((book) => book.id === bookId)?.company_id ??
                        ''
                      }
                    />
                  </details>
                )}
                {bookView ? (
                  <div className="book-embedded-view">{bookView}</div>
                ) : (
                  <>
                    {detail?.book.permissions.edit && (
                      <details className="voucher-extra">
                        <summary>后台制单任务</summary>
                        <Suspense
                          fallback={
                            <div className="loading-block">
                              <Spinner />
                              正在读取后台任务…
                            </div>
                          }
                        >
                          <ProposalTasksPanel
                            key={session.scope_key + ':' + bookId}
                            session={session}
                            bookId={bookId}
                            companyId={detail.book.company_id}
                            paused={reviewDirty || !!busy}
                            onBusyChange={changeBusinessBusy}
                            onChanged={() => refresh(bookId)}
                          />
                        </Suspense>
                      </details>
                    )}
                    <div className="list-tabs">
                      <div role="tablist" aria-label="账套数据">
                        <button
                          type="button"
                          role="tab"
                          aria-selected={listTab === 'drafts' && !posted}
                          className={listTab === 'drafts' && !posted ? 'active' : ''}
                          onClick={() => {
                            setRegister(false);
                            setListTab('drafts');
                          }}
                        >
                          凭证草稿<span>{detail?.pagination?.total ?? drafts.length}</span>
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={posted}
                          className={posted ? 'active' : ''}
                          disabled={!!busy || reviewDirty || !detail?.book}
                          onClick={() => {
                            setRegister(true);
                            setListTab('drafts');
                          }}
                        >
                          已记账凭证
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={listTab === 'sources'}
                          className={listTab === 'sources' ? 'active' : ''}
                          onClick={() => setListTab('sources')}
                        >
                          原始流水
                          <span>
                            {detail?.source_pagination?.total ?? detail?.sources.length ?? 0}
                          </span>
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={listTab === 'exports'}
                          className={listTab === 'exports' ? 'active' : ''}
                          onClick={() => setListTab('exports')}
                        >
                          导出记录
                        </button>
                      </div>
                      {!posted && (
                        <button
                          type="button"
                          className="text-button"
                          disabled={
                            !detail?.book.permissions.edit ||
                            detail.book.period_status !== 'open' ||
                            !detail?.sources.length ||
                            !!busy ||
                            bookLoading ||
                            reviewDirty
                          }
                          onClick={() => void generateSuggestions()}
                        >
                          {busy === 'suggest' ? <Spinner /> : <Sparkles size={14} />}生成记账建议
                        </button>
                      )}
                    </div>
                    {bookLoading ? (
                      <div className="loading-block">
                        <Spinner />
                        正在载入账套…
                      </div>
                    ) : bookError ? (
                      <div className="inline-error" role="alert">
                        {bookError}
                        <button
                          className="text-button"
                          disabled={!!busy}
                          onClick={() => void runAction('refresh', () => refresh(bookId))}
                        >
                          重新加载
                        </button>
                      </div>
                    ) : !detail ? (
                      <EmptyState title="选择一个账套开始处理">
                        每家企业的流水、凭证和审核记录独立保存。
                      </EmptyState>
                    ) : posted ? (
                      <Suspense fallback={<p role="status">正在读取凭证…</p>}>
                        <VoucherRegister
                          key={session.scope_key + bookId}
                          session={session}
                          book={detail.book}
                        />
                      </Suspense>
                    ) : listTab === 'drafts' ? (
                      <>
                        {drafts.length ? (
                          <div className="transaction-table-wrap">
                            <table className="transaction-table">
                              <thead>
                                <tr>
                                  <th className="checkbox-cell">
                                    <input
                                      type="checkbox"
                                      aria-label="选择全部可导出凭证"
                                      disabled={
                                        !canPrepareExport || !approvedDraftIds.length || !!busy
                                      }
                                      checked={
                                        approvedDraftIds.length > 0 &&
                                        approvedDraftIds.every((id) => selectedIds.includes(id))
                                      }
                                      onChange={(event) =>
                                        setSelectedIds(event.target.checked ? approvedDraftIds : [])
                                      }
                                    />
                                  </th>
                                  <th>摘要 / 交易日期</th>
                                  <th className="number-cell">金额（元）</th>
                                  <th>审核状态</th>
                                  <th />
                                </tr>
                              </thead>
                              <tbody>
                                {drafts.map((draft) => {
                                  const source = detail.sources.find(
                                    (item) => item.id === draft.source_id,
                                  );
                                  return (
                                    <tr
                                      key={draft.id}
                                      className={draft.id === activeDraft?.id ? 'active' : ''}
                                    >
                                      <td className="checkbox-cell">
                                        <input
                                          type="checkbox"
                                          aria-label={`选择凭证 ${draft.description}`}
                                          disabled={
                                            !canPrepareExport ||
                                            draft.status !== 'approved' ||
                                            !!busy
                                          }
                                          checked={selectedIds.includes(draft.id)}
                                          onChange={(event) =>
                                            setSelectedIds((ids) =>
                                              event.target.checked
                                                ? [...ids, draft.id]
                                                : ids.filter((id) => id !== draft.id),
                                            )
                                          }
                                        />
                                      </td>
                                      <td>
                                        <button
                                          type="button"
                                          className="draft-title"
                                          disabled={!!busy || reviewDirty}
                                          onClick={(event) =>
                                            reviewFrom(event.currentTarget, draft.id)
                                          }
                                        >
                                          <strong>
                                            {draft.description ||
                                              source?.description ||
                                              '未命名凭证'}
                                          </strong>
                                          <span>
                                            {source?.date ?? '—'}
                                            <span className="inline-dot">·</span>
                                            {source?.counterparty || '未填写交易对方'}
                                          </span>
                                        </button>
                                      </td>
                                      <td className="number-cell">
                                        <span className="amount">
                                          {source ? formatMoney(source.amount) : '—'}
                                        </span>
                                        <span className="direction-label">
                                          {source?.direction === 'income' ? '收入' : '支出'}
                                        </span>
                                      </td>
                                      <td>
                                        <span
                                          className={`badge ${draft.status === 'draft' && draft.issues.length ? 'exception' : draft.status}`}
                                        >
                                          {draft.source_inactive
                                            ? '已替代 / 隔离'
                                            : draft.status === 'draft' && draft.issues.length
                                              ? '需处理'
                                              : draft.status === 'exported' &&
                                                  detail.book.permissions.review !==
                                                    detail.book.permissions.export
                                                ? '已冻结'
                                                : statusLabels[draft.status]}
                                        </span>
                                      </td>
                                      <td>
                                        <button
                                          type="button"
                                          className="icon-button review-arrow"
                                          aria-label={`复核 ${draft.description}`}
                                          disabled={!!busy || reviewDirty}
                                          onClick={(event) =>
                                            reviewFrom(event.currentTarget, draft.id)
                                          }
                                        >
                                          <ChevronRight size={16} />
                                        </button>
                                      </td>
                                    </tr>
                                  );
                                })}
                              </tbody>
                            </table>
                          </div>
                        ) : (
                          <EmptyState
                            title={
                              filter === 'all' ? '还没有凭证草稿' : '当前账套没有符合条件的凭证'
                            }
                            icon={<FileText size={28} />}
                          >
                            {detail.sources.length
                              ? '点击“生成记账建议”，将原始流水转换为可审核草稿。'
                              : '先导入企业流水，再生成记账建议。'}
                          </EmptyState>
                        )}
                        <div className="export-bar">
                          {!detail.book.permissions.review && detail.book.permissions.export ? (
                            <button
                              type="button"
                              className="text-button"
                              disabled={!!busy || reviewDirty}
                              onClick={() => setListTab('exports')}
                            >
                              查看已冻结的导出记录
                            </button>
                          ) : canPrepareExport ? (
                            <span>
                              已选 <strong>{selectedIds.length}</strong> 张已审核凭证
                            </span>
                          ) : (
                            <span>
                              {detail.book.period_status === 'closed'
                                ? '期间已关闭，不能新导出。'
                                : '当前岗位不能发起导出。'}
                            </span>
                          )}
                          {(!detail.book.permissions.export || detail.book.permissions.review) && (
                            <button
                              className="button secondary small"
                              disabled={
                                !canPrepareExport || !selectedIds.length || !!busy || reviewDirty
                              }
                              onClick={() => void exportDrafts()}
                            >
                              {busy === 'export' ? <Spinner /> : <Download size={14} />}
                              {detail.book.permissions.review && !detail.book.permissions.export
                                ? '冻结交档案岗'
                                : '导出凭证 CSV'}
                            </button>
                          )}
                        </div>
                      </>
                    ) : listTab === 'exports' ? (
                      historyLoading ? (
                        <div className="loading-block">
                          <Spinner />
                          正在读取导出记录…
                        </div>
                      ) : historyError ? (
                        <div className="inline-error" role="alert">
                          {historyError}
                          <button
                            type="button"
                            className="text-button"
                            onClick={() => {
                              setListTab('drafts');
                            }}
                          >
                            返回凭证列表
                          </button>
                        </div>
                      ) : exportHistory.length ? (
                        <div className="source-list">
                          {exportHistory.map((record) => (
                            <div className="source-row export-history-row" key={record.id}>
                              <span className="source-direction income">
                                <FileCheck2 size={18} />
                              </span>
                              <div>
                                <strong>{record.filename}</strong>
                                <span>
                                  {record.count} 张凭证 ·{' '}
                                  {new Date(record.created_at).toLocaleString('zh-CN', {
                                    timeZone: 'Asia/Shanghai',
                                    hour12: false,
                                  })}
                                </span>
                              </div>
                              <button
                                type="button"
                                className="button secondary small"
                                disabled={!detail.book.permissions.export || !!busy}
                                title={
                                  detail.book.permissions.export
                                    ? undefined
                                    : '需由档案岗按授权下载'
                                }
                                aria-label={`${detail.book.permissions.review ? '重新下载' : '下载'} ${record.filename}`}
                                onClick={() =>
                                  void runAction('download', async () => {
                                    if (!session) return;
                                    const receipt = await api<{
                                      csv: string;
                                      filename: string;
                                    }>(
                                      `/books/${encodeURIComponent(bookId)}/exports/${encodeURIComponent(record.id)}`,
                                      session,
                                    );
                                    downloadCsv(receipt.csv, receipt.filename);
                                  })
                                }
                              >
                                {busy === 'download' ? <Spinner /> : <Download size={14} />}
                                {detail.book.permissions.review
                                  ? detail.book.permissions.export
                                    ? '重新下载'
                                    : '由档案岗下载'
                                  : '下载凭证'}
                              </button>
                            </div>
                          ))}
                        </div>
                      ) : (
                        <EmptyState title="还没有导出记录" icon={<Download size={26} />}>
                          {!detail.book.permissions.review && detail.book.permissions.export
                            ? '等待复核岗冻结交接后，在这里下载凭证。'
                            : '审核并导出凭证后，可在这里重新下载历史文件。'}
                        </EmptyState>
                      )
                    ) : detail.sources.length ? (
                      <div className="source-list">
                        {detail.sources
                          .filter(
                            (source) =>
                              !detail.source_page_ids || detail.source_page_ids.includes(source.id),
                          )
                          .map((source) => (
                            <div className="source-row" key={source.id}>
                              <span className={`source-direction ${source.direction}`}>
                                {source.direction === 'income' ? (
                                  <ArrowDownLeft size={18} />
                                ) : (
                                  <ArrowUpRight size={18} />
                                )}
                              </span>
                              <div>
                                <strong>{source.description}</strong>
                                <span>
                                  {source.date} · {source.external_id}
                                </span>
                                <small>
                                  {source.evidence_ref
                                    ? `凭据引用：${source.evidence_ref}`
                                    : '尚未补充凭据引用'}
                                </small>
                              </div>
                              <div className="source-amount">
                                <strong>{formatMoney(source.amount)}</strong>
                                <span>{source.direction === 'income' ? '收入' : '支出'}</span>
                              </div>
                            </div>
                          ))}
                      </div>
                    ) : (
                      <EmptyState title="还没有原始流水">
                        支持带表头的 UTF-8 CSV，点击“导入流水”开始。
                      </EmptyState>
                    )}
                    {detail && !posted && listTab !== 'exports' && (
                      <PageControls
                        label={listTab === 'sources' ? '原始流水' : '凭证待办'}
                        page={listTab === 'sources' ? detail.source_pagination : detail.pagination}
                        busy={!!busy || bookLoading || draftLoading || reviewDirty}
                        onPage={(value) => {
                          pendingReview.current = null;
                          setSelectedIds([]);
                          setDraftId('');
                          if (listTab === 'sources') setSourceOffset(value);
                          else setDraftOffset(value);
                        }}
                      />
                    )}
                  </>
                )}
              </section>
            </div>

            {!bookView && !posted && (
              <aside
                ref={reviewPane}
                tabIndex={-1}
                style={{ scrollMarginTop: 100 }}
                className="panel review-panel"
                aria-label="凭证复核"
              >
                {origin?.isConnected && (
                  <button
                    type="button"
                    className="text-button"
                    onClick={() => {
                      origin.focus({ preventScroll: true });
                      origin.scrollIntoView({ block: 'center', behavior: 'instant' });
                      setOrigin(null);
                    }}
                  >
                    返回凭证列表
                  </button>
                )}
                <div className="review-panel-header">
                  <div className="review-heading">
                    <span className="review-icon">
                      <ClipboardCheck size={18} />
                    </span>
                    <div>
                      <h2>凭证复核</h2>
                      <p>核对来源，再确认入账建议</p>
                    </div>
                  </div>
                  <span className="review-step">核对分录</span>
                </div>
                {draftError ? (
                  <div className="inline-error" role="alert">
                    {draftError}
                    <button className="text-button" onClick={() => void refresh(bookId)}>
                      重新加载
                    </button>
                  </div>
                ) : reviewNavigationLoading ||
                  draftLoading ||
                  activeDraft?.detail_loaded === false ? (
                  <div className="loading-block">
                    <Spinner />
                    正在核对当前凭证…
                  </div>
                ) : !bookLoading && detail && activeDraft ? (
                  <Suspense
                    fallback={
                      <div className="loading-block">
                        <Spinner />
                        正在打开凭证复核…
                      </div>
                    }
                  >
                    <Reviewer
                      key={`${session.scope_key}:${bookId}:${activeDraft.id}`}
                      session={session}
                      draft={activeDraft}
                      detail={detail}
                      busy={busy}
                      externalBusy={!!operationBusy}
                      operationError={currentReviewError(reviewNotice ?? null, {
                        scopeKey: session.scope_key,
                        bookId,
                        draftId: activeDraft.id,
                      })}
                      onAssistant={() =>
                        setAssistantTarget({
                          bookId,
                          draftId: activeDraft.id,
                          version: activeDraft.version,
                        })
                      }
                      onDirtyChange={changeReviewDirty}
                      onIntelligenceBusyChange={changeIntelligenceBusy}
                      onIntelligenceChanged={() => refresh(bookId)}
                      onOpenBatch={(id) => {
                        setQueueTarget(id);
                        setRouteView('queue');
                      }}
                      onOpenCase={(target) => {
                        setCaseTarget(target);
                        setRouteView('cases');
                      }}
                      onSave={saveDraft}
                      onApprove={approveDraft}
                      onBusinessEvidence={() => {
                        if (!reviewDirty) setInlineTarget({ bookId, draftId: activeDraft.id });
                      }}
                      onEvidence={async (evidenceRef) => {
                        if (!session) return;
                        const id = bookId;
                        await runAction('evidence', async () => {
                          await api(
                            `/books/${encodeURIComponent(id)}/sources/${encodeURIComponent(activeDraft.source_id)}/evidence`,
                            session,
                            { method: 'POST', body: { evidence_ref: evidenceRef } },
                          );
                          await refresh(id);
                          setNotice({
                            kind: 'success',
                            text: '凭据引用已补充，请人工核对对应文件的真实性与完整性。',
                          });
                        });
                      }}
                    />
                  </Suspense>
                ) : (
                  <EmptyState
                    title={bookLoading ? '正在载入凭证' : '选择一张凭证开始复核'}
                    icon={<ClipboardCheck size={30} />}
                  >
                    这里将展示原始流水、建议分录和需要处理的问题。
                  </EmptyState>
                )}
              </aside>
            )}
          </div>
          {focused && detail?.book && (
            <IndustryPanel
              session={session}
              companyId={detail.book.company_id}
              companyName={detail.book.company_name || detail.book.name}
              period={detail.book.period}
            />
          )}
          <footer className="workspace-footer">
            <span>衡账 · AI 辅助记账工作台</span>
            <span>中国大陆企业 / 人民币 / 会计审核后导出</span>
          </footer>
        </>
      )}
    </main>
  );
}
