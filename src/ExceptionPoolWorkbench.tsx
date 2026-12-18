import { useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import {
  manualPoolCategories,
  metricsQuery,
  newIdempotencyKey,
  poolPriorityLabels,
  poolPriorities,
  poolQuery,
  poolResolutionCodes,
  poolResolutionLabels,
  poolSeverities,
  poolSeverityLabels,
  poolSourceLabels,
  poolSourceTypes,
  poolStatusLabels,
  poolStatuses,
  poolStatusTone,
  poolTimeText,
  poolTraceDocumentId,
  poolTraceSummary,
  type AutomationMetrics,
  type ManualPoolCategory,
  type MetricsGroup,
  type PoolAssignee,
  type PoolItem,
  type PoolItemDetail,
  type PoolListResponse,
  type PoolPriority,
  type PoolResolutionCode,
  type PoolSeverity,
  type PoolSourceType,
  type PoolStatus,
  type PoolSyncResult,
} from './pool-types';
import type { Book, Session } from './types';
import './exception-pool.css';
import { BusinessInvestigationPanel } from './BusinessInvestigationPanel';

const POOL_PAGE_SIZE = 20;

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function bookTitle(book: Book): string {
  return `${book.company_name ? `${book.company_name} · ` : ''}${book.name} · ${book.period}`;
}

/** 单据工作台内的异常池 / 自动化指标分区容器：共享当前账套选择，不新增独立路由。 */
export function ExceptionPoolWorkbench({
  section,
  session,
  books,
  bookId,
  onBookChange,
  onOpenDocument,
}: {
  section: 'exceptions' | 'metrics';
  session: Session;
  books: Book[];
  bookId: string;
  onBookChange: (bookId: string) => void;
  onOpenDocument: (documentId: string, fleet?: boolean) => void;
}) {
  const book = books.find((item) => item.id === bookId);
  return (
    <div className="ep">
      <div className="ep-head">
        <div>
          <h2>{section === 'exceptions' ? '异常池' : '自动化指标'}</h2>
          <p className="dw-sub">
            {section === 'exceptions'
              ? '统一汇聚单据异常、凭证申请撤回、异常工单、智能发现与人工登记；分派、认领、处理、解决与重新打开全程审计，未解决异常不会被静默关闭，原始单据与证据保留在原业务中。'
              : '直通率、异常率、人工分钟、待处理量与超时数按固定口径从单据事件与异常池事实重算；埋点仅用于观测，不参与指标计算。'}
          </p>
        </div>
        <label className="dw-field ep-book-select">
          <span>当前账套</span>
          <select
            value={bookId}
            disabled={books.length === 0}
            onChange={(event) => onBookChange(event.target.value)}
          >
            {books.length === 0 ? <option value="">暂无可访问账套</option> : null}
            {books.map((item) => (
              <option key={item.id} value={item.id}>
                {bookTitle(item)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {!book || !book.company_id ? (
        <p className="dw-empty">尚未选择账套，请先在上方选择可访问的账套。</p>
      ) : section === 'exceptions' ? (
        <ExceptionPoolPanel
          key={book.id}
          session={session}
          book={book}
          onOpenDocument={onOpenDocument}
        />
      ) : (
        <AutomationMetricsPanel key={book.id} session={session} book={book} />
      )}
    </div>
  );
}

function ExceptionPoolPanel({
  session,
  book,
  onOpenDocument,
}: {
  session: Session;
  book: Book;
  onOpenDocument: (documentId: string, fleet?: boolean) => void;
}) {
  const companyId = book.company_id ?? '';
  const [revision, setRevision] = useState(0);
  const [list, setList] = useState<PoolListResponse | null>(null);
  const [listLoading, setListLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | PoolStatus>('all');
  const [sourceFilter, setSourceFilter] = useState<'all' | PoolSourceType>('all');
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [mineOnly, setMineOnly] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [appliedKeyword, setAppliedKeyword] = useState('');
  const [offset, setOffset] = useState(0);
  const [syncing, setSyncing] = useState(false);
  const [assignees, setAssignees] = useState<PoolAssignee[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [detail, setDetail] = useState<PoolItemDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [detailRevision, setDetailRevision] = useState(0);
  const [investigating, setInvestigating] = useState(false);
  const [actionError, setActionError] = useState('');
  const [actionNotice, setActionNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [assigneeId, setAssigneeId] = useState('');
  const [assignPriority, setAssignPriority] = useState<PoolPriority>('normal');
  const [assignDue, setAssignDue] = useState('');
  const [commentNote, setCommentNote] = useState('');
  const [resolveCode, setResolveCode] = useState<PoolResolutionCode>('fixed');
  const [resolveNote, setResolveNote] = useState('');
  const [reopenNote, setReopenNote] = useState('');
  const [manualTitle, setManualTitle] = useState('');
  const [manualCategory, setManualCategory] = useState<ManualPoolCategory>('incomplete');
  const [manualSeverity, setManualSeverity] = useState<PoolSeverity>('warning');
  const [manualPriority, setManualPriority] = useState<PoolPriority>('normal');
  const [manualDue, setManualDue] = useState('');
  const [manualSourceRef, setManualSourceRef] = useState('');
  const [manualDetail, setManualDetail] = useState('');
  const [manualKey, setManualKey] = useState(() => newIdempotencyKey());
  const [manualError, setManualError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setListLoading(true);
    setError('');
    api<PoolListResponse>(
      `/exception-pool${poolQuery({
        company_id: companyId,
        book_id: book.id,
        status: statusFilter === 'all' ? undefined : statusFilter,
        source_type: sourceFilter === 'all' ? undefined : sourceFilter,
        overdue: overdueOnly,
        mine: mineOnly,
        q: appliedKeyword,
        limit: POOL_PAGE_SIZE,
        offset,
      })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => setList(data))
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setListLoading(false);
      });
    return () => controller.abort();
  }, [
    session,
    companyId,
    book.id,
    statusFilter,
    sourceFilter,
    overdueOnly,
    mineOnly,
    appliedKeyword,
    offset,
    revision,
  ]);

  useEffect(() => {
    const controller = new AbortController();
    api<{ assignees: PoolAssignee[] }>(
      `/exception-pool/assignees?company_id=${encodeURIComponent(companyId)}`,
      session,
      { signal: controller.signal },
    )
      .then((data) => setAssignees(data.assignees))
      .catch(() => setAssignees([]));
    return () => controller.abort();
  }, [session, companyId]);

  useEffect(() => {
    if (!selectedId) return;
    const controller = new AbortController();
    setDetailLoading(true);
    setDetailError('');
    api<PoolItemDetail>(`/exception-pool/items/${encodeURIComponent(selectedId)}`, session, {
      signal: controller.signal,
      force: true,
    })
      .then((data) => setDetail(data))
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setDetailError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false);
      });
    return () => controller.abort();
  }, [selectedId, detailRevision, session]);

  function refreshList() {
    setRevision((value) => value + 1);
  }

  function changeFilters() {
    setOffset(0);
  }

  async function syncSources() {
    if (!companyId) return;
    setSyncing(true);
    setError('');
    try {
      const result = await api<PoolSyncResult>(
        `/exception-pool/sync?company_id=${encodeURIComponent(companyId)}&book_id=${encodeURIComponent(book.id)}`,
        session,
        { method: 'POST' },
      );
      setNotice(
        `异常来源已同步：新增 ${result.items_created} 项，合并 ${result.merged} 项，未变化 ${result.unchanged} 项。`,
      );
      if (result.warnings.length) setError(`同步提示：${result.warnings.join('；')}`);
      refreshList();
      if (selectedId) setDetailRevision((value) => value + 1);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setSyncing(false);
    }
  }

  function selectItem(item: PoolItem) {
    setSelectedId(item.id);
    setInvestigating(false);
    setActionError('');
    setActionNotice('');
    setAssigneeId(item.assignee_id ?? '');
    setAssignPriority(
      (poolPriorities as readonly string[]).includes(item.priority)
        ? (item.priority as PoolPriority)
        : 'normal',
    );
    setAssignDue('');
    setCommentNote('');
    setResolveCode('fixed');
    setResolveNote('');
    setReopenNote('');
    setDetailRevision((value) => value + 1);
  }

  function investigateItem(item: PoolItem) {
    selectItem(item);
    setInvestigating(true);
  }

  async function runAction(
    path: string,
    body: Record<string, unknown>,
    success: string,
  ): Promise<boolean> {
    if (!selectedId) return false;
    setBusy(true);
    setActionError('');
    setActionNotice('');
    try {
      const result = await api<PoolItemDetail>(
        `/exception-pool/items/${encodeURIComponent(selectedId)}/${path}`,
        session,
        { method: 'POST', body },
      );
      setDetail(result);
      setActionNotice(success);
      refreshList();
      return true;
    } catch (failure) {
      setActionError(errorMessage(failure));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function claim() {
    if (!detail) return;
    await runAction(
      'claim',
      { expected_version: detail.version, note: '' },
      '已认领异常，状态变为“已认领”。',
    );
  }

  async function start() {
    if (!detail) return;
    await runAction(
      'start',
      { expected_version: detail.version, note: '' },
      '已开始处理异常，状态变为“处理中”。',
    );
  }

  async function assign() {
    if (!detail) return;
    if (!assigneeId) {
      setActionError('请选择分派对象。');
      return;
    }
    await runAction(
      'assign',
      {
        expected_version: detail.version,
        assignee_id: assigneeId,
        priority: assignPriority,
        note: '',
        ...(assignDue.trim() ? { due_at: assignDue.trim() } : {}),
      },
      '已分派异常。',
    );
  }

  async function comment() {
    if (!detail) return;
    const note = commentNote.trim();
    if (!note) {
      setActionError('请填写处理备注。');
      return;
    }
    if (
      await runAction(
        'comments',
        { expected_version: detail.version, note },
        '处理备注已添加，审计记录已追加。',
      )
    ) {
      setCommentNote('');
    }
  }

  async function resolve() {
    if (!detail) return;
    const note = resolveNote.trim();
    if (note.length < 2) {
      setActionError('解决说明至少 2 个字，须写明处理依据。');
      return;
    }
    if (
      await runAction(
        'resolve',
        {
          expected_version: detail.version,
          resolution_code: resolveCode,
          resolution_note: note,
          note: '',
        },
        '异常已解决，已记录解决代码与说明。',
      )
    ) {
      setResolveNote('');
    }
  }

  async function reopen() {
    if (!detail) return;
    const note = reopenNote.trim();
    if (note.length < 2) {
      setActionError('重新打开原因至少 2 个字。');
      return;
    }
    if (
      await runAction(
        'reopen',
        { expected_version: detail.version, note },
        '异常已重新打开，状态恢复为“待处理”。',
      )
    ) {
      setReopenNote('');
    }
  }

  async function createManual() {
    const title = manualTitle.trim();
    if (title.length < 2) {
      setManualError('异常标题至少 2 个字。');
      return;
    }
    setManualError('');
    setBusy(true);
    try {
      const result = await api<PoolItemDetail>('/exception-pool/items', session, {
        method: 'POST',
        body: {
          company_id: companyId,
          book_id: book.id,
          title,
          category: manualCategory,
          severity: manualSeverity,
          priority: manualPriority,
          source_ref: manualSourceRef.trim(),
          detail: manualDetail.trim(),
          idempotency_key: manualKey,
          ...(manualDue.trim() ? { due_at: manualDue.trim() } : {}),
        },
      });
      setDetail(result);
      setSelectedId(result.id);
      setActionError('');
      setActionNotice('异常已人工登记并汇聚入池。');
      setNotice(`异常已登记：${result.title}`);
      setManualTitle('');
      setManualCategory('incomplete');
      setManualSeverity('warning');
      setManualPriority('normal');
      setManualDue('');
      setManualSourceRef('');
      setManualDetail('');
      setManualKey(newIdempotencyKey());
      setOffset(0);
      refreshList();
    } catch (failure) {
      setManualError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  const items = list?.items ?? [];
  const counts = list?.counts;
  const page = Math.floor(offset / POOL_PAGE_SIZE) + 1;
  const pageCount = Math.max(1, Math.ceil((list?.total ?? 0) / POOL_PAGE_SIZE));

  return (
    <div className="ep-panel">
      <div className="ep-toolbar">
        <label className="dw-field">
          <span>异常状态</span>
          <select
            aria-label="异常状态"
            value={statusFilter}
            onChange={(event) => {
              setStatusFilter(event.target.value as 'all' | PoolStatus);
              changeFilters();
            }}
          >
            <option value="all">全部</option>
            {poolStatuses.map((status) => (
              <option key={status} value={status}>
                {poolStatusLabels[status]}
              </option>
            ))}
          </select>
        </label>
        <label className="dw-field">
          <span>异常来源</span>
          <select
            aria-label="异常来源"
            value={sourceFilter}
            onChange={(event) => {
              setSourceFilter(event.target.value as 'all' | PoolSourceType);
              changeFilters();
            }}
          >
            <option value="all">全部</option>
            {poolSourceTypes.map((source) => (
              <option key={source} value={source}>
                {poolSourceLabels[source]}
              </option>
            ))}
          </select>
        </label>
        <label className="dw-field ep-check">
          <input
            type="checkbox"
            checked={overdueOnly}
            onChange={(event) => {
              setOverdueOnly(event.target.checked);
              changeFilters();
            }}
          />
          <span>只看超期</span>
        </label>
        <label className="dw-field ep-check">
          <input
            type="checkbox"
            checked={mineOnly}
            onChange={(event) => {
              setMineOnly(event.target.checked);
              changeFilters();
            }}
          />
          <span>只看我的</span>
        </label>
        <form
          className="ep-search"
          onSubmit={(event) => {
            event.preventDefault();
            setOffset(0);
            setAppliedKeyword(keyword);
          }}
        >
          <label className="dw-field">
            <span>搜索异常</span>
            <input
              aria-label="搜索异常"
              value={keyword}
              onChange={(event) => setKeyword(event.target.value)}
              placeholder="标题或来源"
            />
          </label>
          <button type="submit" className="dw-button">
            搜索
          </button>
        </form>
        <button
          type="button"
          className="dw-button dw-primary"
          disabled={syncing}
          onClick={() => void syncSources()}
        >
          {syncing ? '同步中…' : '同步异常来源'}
        </button>
      </div>

      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}

      <p className="ep-counts" aria-label="异常统计">
        共 {counts?.total ?? 0} 项 · 未解决 {counts?.open ?? 0} · 已超期 {counts?.overdue ?? 0} ·
        分派给我 {counts?.mine ?? 0}
        {list ? ` · 统计时刻 ${poolTimeText(list.as_of)}` : ''}
      </p>

      {listLoading ? <p className="dw-empty">正在加载异常池…</p> : null}
      {!listLoading && items.length === 0 ? (
        <p className="dw-empty">
          当前筛选下没有异常项。可点击“同步异常来源”从单据异常、凭证申请撤回、异常工单与智能发现汇聚，或人工登记异常。
        </p>
      ) : null}

      {items.length > 0 ? (
        <table className="dw-table ep-table" aria-label="异常列表">
          <thead>
            <tr>
              <th>异常</th>
              <th>来源</th>
              <th>分类</th>
              <th>严重 / 优先级</th>
              <th>状态</th>
              <th>分派给</th>
              <th>要求完成</th>
              <th>更新</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.id}>
                <td>
                  <strong>{item.title}</strong>
                  <div className="ep-sub">{item.source_ref}</div>
                </td>
                <td>{item.source_type_label ?? item.source_type}</td>
                <td>{item.category_label ?? item.category}</td>
                <td>
                  {item.severity_label ?? item.severity} / {item.priority_label ?? item.priority}
                </td>
                <td>
                  <span className={`dw-status is-${poolStatusTone(item.status)}`}>
                    {item.status_label ?? item.status}
                  </span>
                </td>
                <td>{item.assignee_name ?? item.assignee_id ?? '未分派'}</td>
                <td>
                  {item.due_at
                    ? `${poolTimeText(item.due_at)}${item.is_overdue ? '（已超期）' : ''}`
                    : '—'}
                </td>
                <td>{poolTimeText(item.updated_at)}</td>
                <td>
                  <div className="ep-row-actions">
                    <button type="button" className="dw-button" onClick={() => selectItem(item)}>
                      {selectedId === item.id ? '查看中' : '查看处理'}
                    </button>
                    <button
                      type="button"
                      className="dw-button"
                      onClick={() => investigateItem(item)}
                    >
                      发起调查（发票异常）
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}

      {list && list.total > POOL_PAGE_SIZE ? (
        <div className="ep-pager">
          <button
            type="button"
            className="dw-button"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - POOL_PAGE_SIZE))}
          >
            上一页
          </button>
          <span>
            第 {page} / {pageCount} 页
          </span>
          <button
            type="button"
            className="dw-button"
            disabled={offset + POOL_PAGE_SIZE >= list.total}
            onClick={() => setOffset(offset + POOL_PAGE_SIZE)}
          >
            下一页
          </button>
        </div>
      ) : null}

      {selectedId ? (
        <section className="ep-detail dw-detail" aria-label="异常详情">
          <header className="ep-detail-head">
            <h3>异常详情</h3>
            <button
              type="button"
              className="dw-button"
              onClick={() => {
                setSelectedId('');
                setDetail(null);
                setActionError('');
                setActionNotice('');
                setInvestigating(false);
              }}
            >
              关闭详情
            </button>
          </header>
          {detailLoading ? <p className="dw-empty">正在加载异常详情…</p> : null}
          {detailError ? (
            <div className="dw-alert" role="alert">
              {detailError}
            </div>
          ) : null}
          {detail && detail.id === selectedId ? (
            <>
              <h4>{detail.title}</h4>
              <p className="ep-sub">
                {detail.source_type_label ?? detail.source_type} ·{' '}
                {detail.category_label ?? detail.category} · 版本 {detail.version}
              </p>
              <dl className="ep-meta">
                <div>
                  <dt>状态</dt>
                  <dd>
                    <span className={`dw-status is-${poolStatusTone(detail.status)}`}>
                      {detail.status_label ?? detail.status}
                    </span>
                  </dd>
                </div>
                <div>
                  <dt>严重程度</dt>
                  <dd>{detail.severity_label ?? detail.severity}</dd>
                </div>
                <div>
                  <dt>优先级</dt>
                  <dd>{detail.priority_label ?? detail.priority}</dd>
                </div>
                <div>
                  <dt>分派给</dt>
                  <dd>{detail.assignee_name ?? detail.assignee_id ?? '未分派'}</dd>
                </div>
                <div>
                  <dt>要求完成</dt>
                  <dd>
                    {detail.due_at
                      ? `${poolTimeText(detail.due_at)}${detail.is_overdue ? '（已超期）' : ''}`
                      : '—'}
                  </dd>
                </div>
                <div>
                  <dt>首次发现</dt>
                  <dd>{poolTimeText(detail.first_seen_at)}</dd>
                </div>
                <div>
                  <dt>最近发现</dt>
                  <dd>{poolTimeText(detail.last_seen_at)}</dd>
                </div>
                <div>
                  <dt>更新时间</dt>
                  <dd>{poolTimeText(detail.updated_at)}</dd>
                </div>
                {detail.resolved_at ? (
                  <div>
                    <dt>解决信息</dt>
                    <dd>
                      {detail.resolution_code_label ?? detail.resolution_code} ·{' '}
                      {detail.resolved_by_name ?? detail.resolved_by ?? '—'} ·{' '}
                      {poolTimeText(detail.resolved_at)}
                      {detail.resolution_note ? ` · ${detail.resolution_note}` : ''}
                    </dd>
                  </div>
                ) : null}
              </dl>

              <h5>来源（{detail.sources.length}）</h5>
              <ul className="ep-sources">
                {detail.sources.map((source) => (
                  <li key={source.id}>
                    <strong>{source.source_type_label ?? source.source_type}</strong> ·{' '}
                    {source.source_ref}
                    {source.detail ? ` · ${source.detail}` : ''} · 关联于{' '}
                    {poolTimeText(source.linked_at)}
                  </li>
                ))}
              </ul>

              <h5>原单据 / 凭证 / 证据追溯</h5>
              <ul className="ep-traces">
                {detail.traces.map((trace, index) => {
                  const documentId = poolTraceDocumentId(trace);
                  return (
                    <li key={`${trace.trace_type}-${index}`}>
                      <strong>{trace.label}</strong> · {poolTraceSummary(trace)}
                      {documentId ? (
                        <button
                          type="button"
                          className="dw-button ep-link"
                          onClick={() =>
                            onOpenDocument(documentId, detail.dedup_key === 'fleet:' + documentId)
                          }
                        >
                          {detail.dedup_key === 'fleet:' + documentId
                            ? '去原单补件复检'
                            : '打开原单据'}
                        </button>
                      ) : null}
                    </li>
                  );
                })}
              </ul>

              <h5>处理记录（{detail.events.length}）</h5>
              <ol className="ep-events">
                {detail.events.map((event) => (
                  <li key={event.id}>
                    <strong>{event.action_label ?? event.action}</strong>
                    <span>
                      {' '}
                      · {event.actor_name ?? event.actor_id} · {poolTimeText(event.created_at)}
                    </span>
                    {event.from_status || event.to_status ? (
                      <span>
                        {' '}
                        · {event.from_status ?? '—'} → {event.to_status ?? '—'}
                      </span>
                    ) : null}
                    {event.note ? <div className="ep-sub">{event.note}</div> : null}
                  </li>
                ))}
              </ol>

              {actionError ? (
                <div className="dw-alert" role="alert">
                  {actionError}
                </div>
              ) : null}
              {actionNotice ? (
                <div className="dw-notice" role="status">
                  {actionNotice}
                </div>
              ) : null}

              <div className="ep-actions">
                <button
                  type="button"
                  className="dw-button"
                  disabled={busy}
                  onClick={() => setInvestigating(true)}
                >
                  {investigating ? '重新发起调查（发票异常）' : '发起调查（发票异常）'}
                </button>
                {detail.permissions.can_claim ? (
                  <button
                    type="button"
                    className="dw-button"
                    disabled={busy}
                    onClick={() => void claim()}
                  >
                    认领异常
                  </button>
                ) : null}
                {detail.permissions.can_start ? (
                  <button
                    type="button"
                    className="dw-button"
                    disabled={busy}
                    onClick={() => void start()}
                  >
                    开始处理
                  </button>
                ) : null}
                {detail.permissions.can_reopen ? (
                  <>
                    <label className="dw-field ep-grow">
                      <span>重新打开原因</span>
                      <input
                        aria-label="重新打开原因"
                        value={reopenNote}
                        onChange={(event) => setReopenNote(event.target.value)}
                        placeholder="至少 2 个字"
                      />
                    </label>
                    <button
                      type="button"
                      className="dw-button"
                      disabled={busy}
                      onClick={() => void reopen()}
                    >
                      重新打开异常
                    </button>
                  </>
                ) : null}
              </div>

              {investigating ? (
                <BusinessInvestigationPanel
                  key={`${session.scope_key}:${book.id}:${book.period}:${detail.id}`}
                  session={session}
                  bookId={book.id}
                  period={book.period}
                  initialKind="invoice_exception"
                  initialTargetId={detail.id}
                  allowedKinds={['invoice_exception']}
                  targetLabel={`异常 ${detail.title}`}
                  autoStart
                  embedded
                  onClose={() => setInvestigating(false)}
                  onReturn={() => setInvestigating(false)}
                  onConfirmed={() => setDetailRevision((value) => value + 1)}
                />
              ) : null}

              {detail.permissions.can_assign ? (
                <div className="ep-actions">
                  <label className="dw-field">
                    <span>分派给</span>
                    <select
                      aria-label="分派给"
                      value={assigneeId}
                      onChange={(event) => setAssigneeId(event.target.value)}
                    >
                      <option value="">请选择</option>
                      {assignees.map((assignee) => (
                        <option key={assignee.user_id} value={assignee.user_id}>
                          {assignee.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="dw-field">
                    <span>分派优先级</span>
                    <select
                      aria-label="分派优先级"
                      value={assignPriority}
                      onChange={(event) => setAssignPriority(event.target.value as PoolPriority)}
                    >
                      {poolPriorities.map((priority) => (
                        <option key={priority} value={priority}>
                          {poolPriorityLabels[priority]}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="dw-field">
                    <span>分派要求完成时间</span>
                    <input
                      aria-label="分派要求完成时间"
                      value={assignDue}
                      onChange={(event) => setAssignDue(event.target.value)}
                      placeholder="YYYY-MM-DD"
                    />
                  </label>
                  <button
                    type="button"
                    className="dw-button"
                    disabled={busy}
                    onClick={() => void assign()}
                  >
                    分派异常
                  </button>
                </div>
              ) : null}

              <div className="ep-actions">
                <label className="dw-field ep-grow">
                  <span>处理备注</span>
                  <input
                    aria-label="处理备注"
                    value={commentNote}
                    onChange={(event) => setCommentNote(event.target.value)}
                    placeholder="填写处理进展"
                  />
                </label>
                <button
                  type="button"
                  className="dw-button"
                  disabled={busy}
                  onClick={() => void comment()}
                >
                  添加备注
                </button>
              </div>

              {detail.permissions.can_resolve ? (
                <div className="ep-actions">
                  <label className="dw-field">
                    <span>解决代码</span>
                    <select
                      aria-label="解决代码"
                      value={resolveCode}
                      onChange={(event) => setResolveCode(event.target.value as PoolResolutionCode)}
                    >
                      {poolResolutionCodes.map((code) => (
                        <option key={code} value={code}>
                          {poolResolutionLabels[code]}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="dw-field ep-grow">
                    <span>解决说明</span>
                    <input
                      aria-label="解决说明"
                      value={resolveNote}
                      onChange={(event) => setResolveNote(event.target.value)}
                      placeholder="至少 2 个字，写明处理依据"
                    />
                  </label>
                  <button
                    type="button"
                    className="dw-button dw-primary"
                    disabled={busy}
                    onClick={() => void resolve()}
                  >
                    解决异常
                  </button>
                </div>
              ) : null}

              {detail.dedup_key.startsWith('fleet:') ? (
                <p className="ep-sub">
                  请在原单补件、复检并登记车队回执。此处只能备注，原单办结或作废后同步关闭。
                </p>
              ) : !detail.permissions.can_manage && !detail.permissions.can_resolve ? (
                <p className="ep-sub">
                  当前账号仅可查看与备注；分派、解决与重新打开需异常池管理权限（企业财务/管理员或账套复核权限）或被分派人。
                </p>
              ) : null}
            </>
          ) : null}
        </section>
      ) : null}

      <section className="ep-manual" aria-label="人工登记异常">
        <h3>人工登记异常</h3>
        <p className="dw-sub">
          人工登记会写入异常池并记录审计事件；不会改动原单据状态，也不会触发审批或过账。
        </p>
        <form
          className="ep-manual-form"
          onSubmit={(event) => {
            event.preventDefault();
            void createManual();
          }}
        >
          <label className="dw-field">
            <span>异常标题</span>
            <input
              aria-label="异常标题"
              value={manualTitle}
              onChange={(event) => setManualTitle(event.target.value)}
              placeholder="至少 2 个字"
            />
          </label>
          <label className="dw-field">
            <span>异常分类</span>
            <select
              aria-label="异常分类"
              value={manualCategory}
              onChange={(event) => setManualCategory(event.target.value as ManualPoolCategory)}
            >
              {manualPoolCategories.map((category) => (
                <option key={category} value={category}>
                  {poolStatusLabels ? categoryLabel(category) : category}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>严重程度</span>
            <select
              aria-label="严重程度"
              value={manualSeverity}
              onChange={(event) => setManualSeverity(event.target.value as PoolSeverity)}
            >
              {poolSeverities.map((severity) => (
                <option key={severity} value={severity}>
                  {poolSeverityLabels[severity]}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>优先级</span>
            <select
              aria-label="优先级"
              value={manualPriority}
              onChange={(event) => setManualPriority(event.target.value as PoolPriority)}
            >
              {poolPriorities.map((priority) => (
                <option key={priority} value={priority}>
                  {poolPriorityLabels[priority]}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>要求完成时间</span>
            <input
              aria-label="要求完成时间"
              value={manualDue}
              onChange={(event) => setManualDue(event.target.value)}
              placeholder="YYYY-MM-DD（可选）"
            />
          </label>
          <label className="dw-field">
            <span>来源说明</span>
            <input
              aria-label="来源说明"
              value={manualSourceRef}
              onChange={(event) => setManualSourceRef(event.target.value)}
              placeholder="例如：银行回单核对（可选）"
            />
          </label>
          <label className="dw-field ep-grow">
            <span>异常说明</span>
            <input
              aria-label="异常说明"
              value={manualDetail}
              onChange={(event) => setManualDetail(event.target.value)}
              placeholder="异常事实与证据位置（可选）"
            />
          </label>
          {manualError ? (
            <div className="dw-alert" role="alert">
              {manualError}
            </div>
          ) : null}
          <button type="submit" className="dw-button dw-primary" disabled={busy}>
            登记异常
          </button>
        </form>
      </section>
    </div>
  );
}

function categoryLabel(category: ManualPoolCategory): string {
  if (category === 'incomplete') return '资料不完整';
  if (category === 'amount_mismatch') return '金额或科目不一致';
  if (category === 'source_missing') return '原始来源缺失';
  if (category === 'approval_missing') return '审批或附件缺失';
  return '其他';
}

function MetricsGroupTable({ title, groups }: { title: string; groups: MetricsGroup[] }) {
  return (
    <div className="ep-group-block">
      <h4>{title}</h4>
      {groups.length === 0 ? (
        <p className="dw-empty">范围内暂无单据分组。</p>
      ) : (
        <table className="dw-table ep-table" aria-label={title}>
          <thead>
            <tr>
              <th>分组</th>
              <th>提交数</th>
              <th>自动处理</th>
              <th>一次通过</th>
              <th>正式完成</th>
              <th>自动直通</th>
              <th>异常</th>
              <th>人工改动</th>
              <th>驳回</th>
            </tr>
          </thead>
          <tbody>
            {groups.map((group) => (
              <tr key={group.key}>
                <td>{group.label}</td>
                <td>{group.submitted_count}</td>
                <td>
                  {group.automated_handling_count ?? 0} · {group.automated_handling_display ?? '—'}
                </td>
                <td>
                  {group.first_pass_count ?? 0} · {group.first_pass_display ?? '—'}
                </td>
                <td>
                  {group.formal_completion_count ?? 0} · {group.formal_completion_display ?? '—'}
                </td>
                <td>
                  {group.straight_through_count} · {group.straight_through_display}
                </td>
                <td>
                  {group.exception_document_count} · {group.exception_display}
                </td>
                <td>
                  {group.manual_change_count ?? 0} · {group.manual_change_display ?? '—'}
                </td>
                <td>
                  {group.rejection_count ?? 0} · {group.rejection_display ?? '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function MetricEvidenceLine({
  period,
  source,
  updatedAt,
}: {
  period?: string;
  source: string;
  updatedAt?: string | null;
}) {
  return (
    <small>
      期间：{period ?? '全部'} · 来源：{source} · 更新时间：{updatedAt ?? '—'}
    </small>
  );
}

function MetricRatioCard({
  metric,
  fallbackPeriod,
}: {
  metric: RatingLike;
  fallbackPeriod: string;
}) {
  return (
    <article className="ep-metric-card">
      <h4>{metric.label}</h4>
      <strong>{metric.display}</strong>
      <p>
        分子 {metric.numerator} / 分母 {metric.denominator}
      </p>
      <MetricEvidenceLine
        period={metric.period ?? fallbackPeriod}
        source={metric.source}
        updatedAt={metric.updated_at}
      />
    </article>
  );
}

type RatingLike = AutomationMetrics['metrics']['straight_through_rate'];

export function AutomationMetricsReport({
  report,
  loading = false,
}: {
  report: AutomationMetrics;
  loading?: boolean;
}) {
  const metrics = report.metrics;
  const scopePeriod = report.period ?? '全部';
  const processElapsed = metrics.process_elapsed_minutes ?? metrics.manual_minutes;
  const effectiveWork = metrics.effective_work_minutes;
  const exclusions = report.exclusions?.straight_through_rate;
  const sampleLedger = report.sample_ledger ?? [];
  return (
    <>
      <p className="ep-metrics-meta">
        统计窗口：{poolTimeText(report.window.from)} 至 {poolTimeText(report.window.to)}（
        {report.window.timezone}；{report.window.basis}）· 计算时刻 {poolTimeText(report.as_of)} ·
        数据来源：单据事件与异常池事实（{report.source}）· 口径版本：
        {report.caliber_version ?? '历史版本'} · 期间：{scopePeriod}
      </p>
      <p className="ep-sub">
        范围内单据 {report.counts.documents_in_scope} 张；窗口内提交{' '}
        {report.counts.submitted_documents} 张、自动处理{' '}
        {report.counts.automated_handling_documents ?? 0} 张、一次通过{' '}
        {report.counts.first_pass_documents ?? 0} 张、正式完成{' '}
        {report.counts.formal_completion_documents ?? 0} 张、自动直通{' '}
        {report.counts.straight_through_documents} 张、存在异常 {report.counts.exception_documents}{' '}
        张、人工改动 {report.counts.manual_change_documents ?? 0} 张、驳回{' '}
        {report.counts.rejection_documents ?? 0} 张。人工全程录入即使零驳回也不计自动直通。
        {report.counts.submitted_documents === 0
          ? ' 窗口内暂无提交单据，比率按口径显示为“—”，不代表 0% 直通。'
          : ''}
      </p>
      {loading ? <p className="ep-sub">正在刷新指标…</p> : null}

      <div className="ep-metrics-grid" aria-label="关键指标">
        <MetricRatioCard metric={metrics.straight_through_rate} fallbackPeriod={scopePeriod} />
        <MetricRatioCard metric={metrics.automated_handling_rate} fallbackPeriod={scopePeriod} />
        <MetricRatioCard metric={metrics.first_pass_rate} fallbackPeriod={scopePeriod} />
        <MetricRatioCard metric={metrics.formal_completion_rate} fallbackPeriod={scopePeriod} />
        <MetricRatioCard metric={metrics.exception_rate} fallbackPeriod={scopePeriod} />
        <MetricRatioCard metric={metrics.manual_change_rate} fallbackPeriod={scopePeriod} />
        <MetricRatioCard metric={metrics.rejection_rate} fallbackPeriod={scopePeriod} />
        <article className="ep-metric-card">
          <h4>{processElapsed.label}</h4>
          <strong>{processElapsed.display}</strong>
          <p>
            覆盖 {processElapsed.document_count}{' '}
            张单据（批准时刻与最近提交时刻之差，含等待与隔夜，不等同人工有效工时）
          </p>
          <MetricEvidenceLine
            period={processElapsed.period ?? scopePeriod}
            source={processElapsed.source}
            updatedAt={processElapsed.updated_at}
          />
        </article>
        <article className="ep-metric-card">
          <h4>{effectiveWork.label}</h4>
          <strong>{effectiveWork.display}</strong>
          <p>
            {effectiveWork.display_reason ??
              `有效工时 ${effectiveWork.value ?? '—'} 分钟，经人工抽样核对样本 ${effectiveWork.denominator} 个`}
          </p>
          <MetricEvidenceLine
            period={effectiveWork.period ?? scopePeriod}
            source={effectiveWork.source}
            updatedAt={effectiveWork.updated_at ?? null}
          />
        </article>
        <article className="ep-metric-card">
          <h4>{metrics.pending_count.label}</h4>
          <strong>{metrics.pending_count.display}</strong>
          <p>
            异常池未解决 {metrics.pending_count.components.pool_open} · 待复核单据{' '}
            {metrics.pending_count.components.documents_awaiting_review} · 待复核凭证申请{' '}
            {metrics.pending_count.components.voucher_requests_pending} · 已批准未记账{' '}
            {metrics.pending_count.components.voucher_requests_approved_unposted}
          </p>
          <small>来源：{metrics.pending_count.source}</small>
        </article>
        <article className="ep-metric-card">
          <h4>{metrics.overdue_count.label}</h4>
          <strong>{metrics.overdue_count.display}</strong>
          <p>异常池中已超期且未解决 {metrics.overdue_count.components.pool_overdue} 项</p>
          <small>来源：{metrics.overdue_count.source}</small>
        </article>
      </div>

      <p className="ep-sub">
        历史指标“{metrics.manual_minutes.label}
        ”保留名称用于对照，其值为流程历时，不是有效工时，不得用于人工降本结论。
      </p>

      {exclusions ? (
        <div className="ep-group-block">
          <h4>自动直通排除原因（未计自动直通 {exclusions.excluded_documents} 张）</h4>
          <p className="ep-sub">
            {Object.entries(exclusions.reasons).map(([reason, count]) => (
              <span key={reason}>
                {exclusions.reason_labels[reason] ?? reason} {count} 张；{' '}
              </span>
            ))}
          </p>
        </div>
      ) : null}

      <MetricsGroupTable title="按法人" groups={report.by_company ?? []} />
      <MetricsGroupTable title="按账套" groups={report.by_book ?? []} />
      <MetricsGroupTable title="按流程版本" groups={report.by_process_version ?? []} />
      <MetricsGroupTable title="按单据类型" groups={report.by_document_type} />
      <MetricsGroupTable title="按期间" groups={report.by_period} />

      <div className="ep-group-block">
        <h4>样本台账（唯一标识去重；集团汇总按基础量重算）</h4>
        {sampleLedger.length === 0 ? (
          <p className="dw-empty">范围内暂无提交样本。</p>
        ) : (
          <table className="dw-table ep-table" aria-label="样本台账">
            <thead>
              <tr>
                <th>样本标识</th>
                <th>单据号</th>
                <th>法人</th>
                <th>账套</th>
                <th>期间</th>
                <th>流程版本</th>
                <th>来源</th>
                <th>自动处理</th>
                <th>一次通过</th>
                <th>正式完成</th>
                <th>异常</th>
                <th>人工改动</th>
                <th>驳回</th>
                <th>排除原因</th>
                <th>提交时间</th>
                <th>流程历时（秒）</th>
              </tr>
            </thead>
            <tbody>
              {sampleLedger.slice(0, 50).map((row) => (
                <tr key={row.sample_id}>
                  <td>{row.sample_id}</td>
                  <td>{row.document_no}</td>
                  <td>{row.company_id}</td>
                  <td>{row.book_id}</td>
                  <td>{row.period}</td>
                  <td>{row.process_version}</td>
                  <td>{row.source_kind}</td>
                  <td>{row.flags.automated_handling ? '是' : '否'}</td>
                  <td>{row.flags.first_pass ? '是' : '否'}</td>
                  <td>{row.flags.formal_completion ? '是' : '否'}</td>
                  <td>{row.flags.exception ? '是' : '否'}</td>
                  <td>{row.flags.manual_change ? '是' : '否'}</td>
                  <td>{row.flags.rejection ? '是' : '否'}</td>
                  <td>{row.exclusion_reasons.length ? row.exclusion_reasons.join('、') : '—'}</td>
                  <td>{poolTimeText(row.submitted_at)}</td>
                  <td>{row.process_elapsed_seconds}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="ep-group-block">
        <h4>指标口径定义</h4>
        <table className="dw-table ep-table" aria-label="指标口径定义">
          <thead>
            <tr>
              <th>指标</th>
              <th>分子</th>
              <th>分母</th>
              <th>时间窗</th>
              <th>数据来源</th>
              <th>口径版本</th>
            </tr>
          </thead>
          <tbody>
            {report.definitions.map((definition) => (
              <tr key={definition.code}>
                <td>{definition.name}</td>
                <td>{definition.numerator}</td>
                <td>{definition.denominator}</td>
                <td>{definition.time_window}</td>
                <td>{definition.source}</td>
                <td>{definition.version ?? report.caliber_version ?? '历史版本'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="ep-telemetry">
        <h4>埋点观测（不参与指标计算）</h4>
        <p>
          窗口内埋点事件数：{report.telemetry.event_count}
          {Object.keys(report.telemetry.by_type).length
            ? `（${Object.entries(report.telemetry.by_type)
                .map(([type, count]) => `${type} ${count}`)
                .join('、')}）`
            : ''}
        </p>
        <p className="ep-sub">{report.telemetry.note}</p>
      </div>
    </>
  );
}

function AutomationMetricsPanel({ session, book }: { session: Session; book: Book }) {
  const companyId = book.company_id ?? '';
  const [report, setReport] = useState<AutomationMetrics | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [periodInput, setPeriodInput] = useState(book.period);
  const [fromInput, setFromInput] = useState('');
  const [toInput, setToInput] = useState('');
  const [applied, setApplied] = useState({ period: book.period, from: '', to: '' });

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    api<AutomationMetrics>(
      `/automation-metrics${metricsQuery({
        company_id: companyId,
        book_id: book.id,
        period: applied.period || undefined,
        from: applied.from || undefined,
        to: applied.to || undefined,
      })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => setReport(data))
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, companyId, book.id, applied.period, applied.from, applied.to, revision]);

  function applyFilters() {
    setApplied({
      period: periodInput.trim(),
      from: fromInput.trim(),
      to: toInput.trim(),
    });
    setRevision((value) => value + 1);
  }

  return (
    <div className="ep-panel">
      <div className="ep-toolbar">
        <label className="dw-field">
          <span>指标期间</span>
          <input
            aria-label="指标期间"
            value={periodInput}
            onChange={(event) => setPeriodInput(event.target.value)}
            placeholder="YYYY-MM（留空=全部期间）"
          />
        </label>
        <label className="dw-field">
          <span>统计开始时间</span>
          <input
            aria-label="统计开始时间"
            value={fromInput}
            onChange={(event) => setFromInput(event.target.value)}
            placeholder="ISO 时间（留空=本月起）"
          />
        </label>
        <label className="dw-field">
          <span>统计结束时间</span>
          <input
            aria-label="统计结束时间"
            value={toInput}
            onChange={(event) => setToInput(event.target.value)}
            placeholder="ISO 时间（留空=当前）"
          />
        </label>
        <button type="button" className="dw-button dw-primary" onClick={applyFilters}>
          查询指标
        </button>
        <button
          type="button"
          className="dw-button"
          onClick={() => setRevision((value) => value + 1)}
        >
          刷新指标
        </button>
      </div>

      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {loading && !report ? <p className="dw-empty">正在计算指标…</p> : null}

      {report ? <AutomationMetricsReport report={report} loading={loading} /> : null}
    </div>
  );
}
