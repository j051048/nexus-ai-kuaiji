import './queue-panels.css';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  CheckCircle2,
  ClipboardCheck,
  LoaderCircle,
  RefreshCw,
  ShieldCheck,
  TriangleAlert,
  X,
} from 'lucide-react';
import { useReviewFilters } from './useReviewFilters';
import { useLocation } from 'react-router-dom';
import { api, ApiError, errorMessage } from './api';
import { reviewRiskLabel, reviewSelection, reviewTemplateLabels } from './review-helpers';
import type { ReviewList, ReviewPreview, ReviewReceipt, ReviewSelection } from './review-types';
import { ReviewPackageWorkbench } from './ReviewPackageWorkbench';
import { InlineReviewDrawer, type InlineReviewTarget } from './InlineReviewDrawer';
import { FormalEntries } from './FormalEntries';
import { ReviewResponsibility } from './ReviewResponsibility';
import {
  boundReviewReason,
  canApproveResponsibility,
  parseReviewResponsibility,
} from './review-policy';
import { previewExpired, reviewAuthorization, singleOperatorNote } from './review-authorization';
import { reviewEligibility } from './review-eligibility';
import { clearReviewSession, readReviewWorkspace, saveReviewWorkspace } from './review-session';
import { pendingBatch } from './review-batch';
import { PendingBatchPanel, PreviewBatchPanel } from './review-batch-panels';
import { SheetEvidenceButton } from './review-sheet-evidence';
import { auxiliaryLabels } from './catalog-helpers';
import { SheetHandoff } from './review-sheet-handoff';
import type { Draft, Session } from './types';
import './review.css';
import './workbench-focus.css';

function reviewQuery(
  company: string,
  bookFilter: string | undefined,
  period: string,
  offset: number,
  template: string,
  risk: string,
) {
  const query = new URLSearchParams({ limit: '20', offset: String(offset), template, risk });
  if (company) query.set('company_id', company);
  if (bookFilter) query.set('book_id', bookFilter);
  if (period) query.set('period', period);
  return query.toString();
}
export function ReviewWorkbench({
  session,
  onBusyChange,
  onOpenDraft,
  onChanged,
  onOpenInline,
}: {
  onOpenInline?: (
    target: InlineReviewTarget,
    queue: InlineReviewTarget[],
    onChanged: (bookId: string, draft: Draft) => void,
    onClose: () => void,
  ) => void;
  session: Session;
  onBusyChange?: (value: boolean) => void;
  onOpenDraft: (bookId: string, draftId: string) => void;
  onChanged?: () => void;
}) {
  const bookFilter = (new URLSearchParams(useLocation().search).get('book') ?? '').slice(0, 200);
  const remembered = useRef(bookFilter ? null : readReviewWorkspace(session.scope_key));
  const [list, setList] = useState<ReviewList | null>(null);
  const {
    company,
    setCompany,
    period,
    setPeriod,
    template,
    setTemplate,
    risk,
    setRisk,
    offset,
    setOffset,
  } = useReviewFilters(remembered.current);
  const [selected, setSelected] = useState(new Set<string>(remembered.current?.selected ?? []));
  const [preview, setPreview] = useState<ReviewPreview | null>(null);
  const [packageItems, setPackageItems] = useState<ReviewSelection[] | null>(
    remembered.current?.packageItems ?? null,
  );
  const [receipt, setReceipt] = useState<ReviewReceipt | null>(null);
  const [acknowledged, setAcknowledged] = useState(false);
  const [reviewReason, setReviewReason] = useState(remembered.current?.reviewReason ?? '');
  const [confirmationReason, setConfirmationReason] = useState<string | null>(
    remembered.current?.confirmationReason ?? null,
  );
  const [now, setNow] = useState(() => Date.now());
  const reasonRequired =
    preview?.items.some((item) => item.review_responsibility?.mode === 'single_operator') ?? false;
  const single = singleOperatorNote(preview?.items ?? []);
  const authorization = reviewAuthorization(preview?.items ?? [], session.user_id);
  const expired = preview ? previewExpired(preview.expires_at, now) : false;
  const eligibility = reviewEligibility({
    authorization,
    snapshot: preview
      ? {
          issues: [],
          ready: preview.ready_count > 0,
          expected_version: preview.items[0]?.expected_version ?? 1,
        }
      : null,
    previewExpired: expired,
  });
  const reviewPolicyReady =
    !!preview &&
    preview.items
      .filter((item) => item.ready)
      .every((item) =>
        canApproveResponsibility(
          parseReviewResponsibility(item.review_responsibility, item.expected_version),
          session.user_id,
        ),
      );
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const epoch = useRef(0);
  const commandKey = useRef(remembered.current?.commandKey ?? '');
  const locked = useRef(false);
  const active = useRef(true);
  const [inlineTarget, setInlineTarget] = useState<InlineReviewTarget | null>(null);
  const [inlineBusy, setInlineBusy] = useState(false),
    [restoring, setRestoring] = useState(!!remembered.current?.previewId);
  const lastScope = useRef('');
  const authorized = useRef(false),
    inlineQueue = useRef<InlineReviewTarget[]>([]);
  const scope = `${session.scope_key}:${bookFilter}:${company}:${period}:${template}:${risk}:${offset}`;
  const scopeRef = useRef(scope);
  scopeRef.current = scope;
  useEffect(() => {
    if (!preview) return;
    const ticker = window.setInterval(() => setNow(Date.now()), 15000);
    return () => window.clearInterval(ticker);
  }, [preview]);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
      epoch.current += 1;
    };
  }, [session.scope_key]);
  useEffect(() => {
    onBusyChange?.(!!busy || inlineBusy);
    return () => onBusyChange?.(false);
  }, [busy, inlineBusy, onBusyChange]);
  const clear = useCallback(() => {
    setSelected(new Set());
    setPreview(null);
    setPackageItems(null);
    setReceipt(null);
    setAcknowledged(false);
    setReviewReason('');
    setConfirmationReason(null);
    setError('');
    commandKey.current = '';
  }, []);
  const load = useCallback(
    async (signal?: AbortSignal) => {
      const started = ++epoch.current;
      setLoading(true);
      const query = reviewQuery(company, bookFilter, period, offset, template, risk);
      try {
        const result = await api<ReviewList>(`/review/drafts?${query}`, session, { signal });
        if (!active.current || started !== epoch.current || signal?.aborted) return;
        authorized.current = true;
        setList(result);
        setSelected(
          (old) =>
            new Set(result.items.filter((row) => old.has(row.draft_id)).map((row) => row.draft_id)),
        );
        setError('');
      } catch (failure) {
        if (active.current && started === epoch.current && !signal?.aborted) {
          if (failure instanceof ApiError && [401, 403, 404].includes(failure.status)) {
            authorized.current = false;
            clearReviewSession();
            setList(null);
            clear();
            setInlineTarget(null);
          }
          setError(errorMessage(failure));
        }
      } finally {
        if (active.current && started === epoch.current && !signal?.aborted) setLoading(false);
      }
    },
    [session, bookFilter, company, period, template, risk, offset, clear],
  );
  useEffect(() => {
    const controller = new AbortController();
    if (lastScope.current && lastScope.current !== scope) {
      clear();
      setInlineTarget(null);
    }
    lastScope.current = scope;
    setList(null);
    locked.current = false;
    setBusy('');
    void load(controller.signal);
    return () => {
      controller.abort();
      epoch.current += 1;
    };
  }, [scope, load, clear]);
  useEffect(() => {
    const id = remembered.current?.previewId;
    if (!id) return;
    const controller = new AbortController();
    void api<ReviewPreview>(`/review/previews/${encodeURIComponent(id)}`, session, {
      signal: controller.signal,
    })
      .then((value) => {
        if (!controller.signal.aborted) {
          setPreview(value);
          setAcknowledged(false);
        }
      })
      .catch((failure) => {
        if (!controller.signal.aborted) {
          setError(`原复核预览已失效，请重新准备：${errorMessage(failure)}`);
          commandKey.current = '';
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          remembered.current = null;
          setRestoring(false);
        }
      });
    return () => controller.abort();
  }, [session]);
  useEffect(() => {
    if (loading || restoring || !authorized.current) return;
    saveReviewWorkspace(session.scope_key, {
      company,
      period,
      template,
      risk,
      offset,
      selected: [...selected],
      previewId: preview?.id ?? null,
      commandKey: commandKey.current,
      packageItems,
      reviewReason,
      confirmationReason,
    });
  }, [
    session.scope_key,
    company,
    period,
    template,
    risk,
    offset,
    selected,
    preview,
    packageItems,
    loading,
    restoring,
    reviewReason,
    confirmationReason,
  ]);
  useEffect(() => {
    const revoke = () => {
      authorized.current = false;
      clearReviewSession();
      epoch.current++;
      locked.current = false;
      setBusy('');
      setInlineBusy(false);
      setList(null);
      clear();
      setInlineTarget(null);
      setLoading(false);
      setError('授权已更新，请重新读取当前待办。');
    };
    window.addEventListener('accounting:forbidden', revoke);
    window.addEventListener('accounting:unauthorized', revoke);
    return () => {
      window.removeEventListener('accounting:forbidden', revoke);
      window.removeEventListener('accounting:unauthorized', revoke);
    };
  }, [clear]);
  const batch = useMemo(() => pendingBatch(list?.items ?? []), [list]);
  function select(id: string, checked: boolean) {
    if (busy || preview) return;
    setSelected((value) => {
      const next = new Set(value);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }
  async function makePreview() {
    if (!list || !selected.size || locked.current) return;
    locked.current = true;
    setBusy('preview');
    setError('');
    const started = scope,
      generation = epoch.current;
    try {
      const value = await api<ReviewPreview>('/review/previews', session, {
        method: 'POST',
        body: { items: reviewSelection(list.items, selected) },
      });
      if (!active.current || scopeRef.current !== started || generation !== epoch.current) return;
      setPreview(value);
      setReceipt(null);
      setReviewReason('');
      setConfirmationReason(null);
      setAcknowledged(false);
      commandKey.current = crypto.randomUUID();
    } catch (failure) {
      if (active.current && scopeRef.current === started && generation === epoch.current)
        setError(errorMessage(failure));
    } finally {
      if (active.current && scopeRef.current === started && generation === epoch.current) {
        locked.current = false;
        setBusy('');
      }
    }
  }
  async function confirm() {
    if (!preview || !acknowledged || receipt || locked.current || !commandKey.current) return;
    if (!reviewPolicyReady || !eligibility.canConfirm) return;
    if (reasonRequired && reviewReason.trim().length < 3) return;
    const reason = boundReviewReason(confirmationReason, reviewReason);
    setConfirmationReason(reason);
    locked.current = true;
    setBusy('confirm');
    setError('');
    const started = scope,
      generation = epoch.current;
    try {
      const value = await api<ReviewReceipt>(
        `/review/previews/${encodeURIComponent(preview.id)}/confirm`,
        session,
        {
          method: 'POST',
          body: {
            idempotency_key: commandKey.current,
            review_reason: reason,
          },
        },
      );
      if (!active.current || scopeRef.current !== started || generation !== epoch.current) return;
      setReceipt(value);
      onChanged?.();
    } catch (failure) {
      if (active.current && scopeRef.current === started && generation === epoch.current)
        setError(`${errorMessage(failure)} 再次提交会读取同一批次的回执，请保留当前预览。`);
    } finally {
      if (active.current && scopeRef.current === started && generation === epoch.current) {
        locked.current = false;
        setBusy('');
      }
    }
  }
  function draftChanged(bookId: string, draft: Draft) {
    setPreview(null);
    setReceipt(null);
    setAcknowledged(false);
    commandKey.current = '';
    setReviewReason('');
    setConfirmationReason(null);
    setList((old) =>
      old
        ? {
            ...old,
            items: old.items
              .map((row) =>
                row.book_id === bookId && row.draft_id === draft.id
                  ? {
                      ...row,
                      expected_version: draft.version,
                      description: draft.description,
                      // The old risk result cannot qualify a newly edited version for quick selection.
                      risk_rule_version: '',
                      risk_reasons: ['凭证已修改，请刷新后核对风险'],
                    }
                  : row,
              )
              .filter(
                (row) =>
                  !(
                    row.book_id === bookId &&
                    row.draft_id === draft.id &&
                    draft.status !== 'draft'
                  ),
              ),
          }
        : old,
    );
    setSelected((old) =>
      draft.status === 'draft' ? new Set(old) : new Set([...old].filter((id) => id !== draft.id)),
    );
    setError('凭证已更新；已保留筛选和其他选择，请按当前版本重新准备批量预览。');
    onChanged?.();
  }
  const frozen = !!busy || !!preview || inlineBusy || restoring;
  function openInline(target: InlineReviewTarget, group?: ReviewList['items']) {
    const query = reviewQuery(company, bookFilter, period, offset, template, risk);
    inlineQueue.current = (group ?? preview?.items ?? list?.items ?? []).map((item) => ({
      book_id: item.book_id,
      draft_id: item.draft_id,
      expected_version: item.expected_version,
      query,
    }));
    if (onOpenInline) {
      setInlineBusy(true);
      onOpenInline(target, inlineQueue.current, draftChanged, () => setInlineBusy(false));
    } else setInlineTarget(target);
  }
  if (packageItems)
    return (
      <ReviewPackageWorkbench
        key={scope}
        session={session}
        items={packageItems}
        onBack={() => {
          setPackageItems(null);
          void load();
        }}
        onOpenDraft={onOpenDraft}
        onBusyChange={onBusyChange}
        onChanged={onChanged}
        onOpenInline={onOpenInline}
      />
    );
  return (
    <main className="review-workbench">
      {bookFilter && (
        <p className="field-help">
          当前仅复核链接指定的账套；如需切换其他账套，可返回客户月度进度选择。
        </p>
      )}
      <section className="page-heading">
        <div>
          <h1>集中复核，把时间留给判断。</h1>
          <p className="page-description">
            按企业、期间和业务类型查看待办。先核对预览，再明确确认；每个账套分别保存审核回执。
          </p>
        </div>
        <button
          type="button"
          className="button secondary"
          disabled={loading || frozen}
          onClick={() => {
            clear();
            void load();
          }}
        >
          <RefreshCw size={16} />
          刷新待复核
        </button>
      </section>
      <details className="review-instructions">
        <summary>复核流程与权限说明</summary>
        <section className="queue-intro">
          <ClipboardCheck size={24} />
          <div>
            <strong>跨企业批量复核</strong>
            <p>先核对原表、证据和分录。分岗账套审核通过后由主管冻结交接，档案员按授权下载。</p>
          </div>
          <span>
            <ShieldCheck size={15} />
            仅包含有复核权限的账套
          </span>
        </section>
      </details>
      {error && (
        <p className="inline-error" role="alert">
          <TriangleAlert size={15} />
          {error}
        </p>
      )}
      <div className={'batch-review-grid' + (!preview ? ' review-list-focused' : '')}>
        <section className="panel review-pending-panel">
          <div className="panel-heading">
            <div>
              <h2>
                待复核事项
                {list && !loading && <span className="count-label">{list.pagination.total}</span>}
              </h2>
              <p>风险张数仅统计本页。点击风险等级可筛选全部待办，正式审核时会重新核验每张凭证。</p>
            </div>
          </div>
          <div className="batch-review-filters">
            <label>
              <span>子公司</span>
              <select
                aria-label="复核企业"
                value={company}
                disabled={frozen}
                onChange={(event) => {
                  setCompany(event.target.value);
                  setOffset(0);
                }}
              >
                <option value="">全部获授权子公司</option>
                {list?.companies.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>会计期间</span>
              <input
                aria-label="复核期间"
                type="month"
                min="2000-01"
                max="2099-12"
                value={period}
                disabled={frozen}
                onChange={(event) => {
                  setPeriod(event.target.value);
                  setOffset(0);
                }}
              />
            </label>
            <label>
              <span>业务类型</span>
              <select
                aria-label="复核业务类型"
                value={template}
                disabled={frozen}
                onChange={(event) => {
                  setTemplate(event.target.value);
                  setOffset(0);
                }}
              >
                <option value="all">全部业务类型</option>
                {Object.entries(reviewTemplateLabels).map(([value, name]) => (
                  <option key={value} value={value}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>风险分档</span>
              <select
                aria-label="复核风险分组"
                value={risk}
                disabled={frozen}
                onChange={(event) => {
                  setRisk(event.target.value);
                  setOffset(0);
                }}
              >
                <option value="all">全部风险</option>
                <option value="high">高风险</option>
                <option value="medium">中风险</option>
                <option value="low">低风险</option>
              </select>
            </label>
          </div>
          <PendingBatchPanel
            key={scope}
            session={session}
            batch={batch}
            risk={risk}
            loaded={!!list && !loading}
            disabled={loading || frozen}
            onFilter={(next) => {
              setRisk(next);
              setOffset(0);
            }}
            onSelect={(ids) => setSelected(new Set(ids))}
            onOpen={openInline}
          />
          <div className="batch-selection-bar">
            <label>
              <input
                type="checkbox"
                aria-label="选择本页凭证"
                disabled={loading || frozen || !list?.items.length}
                checked={
                  !!list?.items.length && list.items.every((item) => selected.has(item.draft_id))
                }
                onChange={(event) =>
                  setSelected(
                    new Set(event.target.checked ? list?.items.map((item) => item.draft_id) : []),
                  )
                }
              />
              选择本页
            </label>
            <span>已选 {selected.size} 张</span>
            <button
              type="button"
              className="button primary small"
              disabled={loading || frozen || !selected.size}
              onClick={() => void makePreview()}
            >
              {busy === 'preview' ? (
                <LoaderCircle size={15} className="spinner" />
              ) : (
                <ClipboardCheck size={15} />
              )}
              预览所选凭证
            </button>
            <button
              type="button"
              className="button secondary small"
              disabled={loading || frozen || !selected.size}
              onClick={() => {
                if (list) setPackageItems(reviewSelection(list.items, selected));
              }}
            >
              <ClipboardCheck size={15} />
              准备同类复核包
            </button>
          </div>
          {loading ? (
            <div className="loading-block">
              <LoaderCircle size={16} className="spinner" />
              正在读取待复核事项…
            </div>
          ) : !list ? null : list.items.length ? (
            <div className="review-table" role="table" aria-label="待复核事项">
              <div className="review-table-head" role="row">
                <span role="columnheader" aria-label="选择" />
                <span role="columnheader">企业 / 账套</span>
                <span role="columnheader">风险与原因</span>
                <span role="columnheader">摘要 / 来源</span>
                <span role="columnheader" className="align-right">
                  金额
                </span>
                <span role="columnheader">操作</span>
              </div>
              {list.items.map((item) => (
                <div
                  key={item.draft_id}
                  className={`review-table-row risk-${item.risk}`}
                  data-review-sample={batch.samples.includes(item) || undefined}
                  data-review-sheet={item.original_sheet ? true : undefined}
                  data-work-book={item.book_id}
                  data-work-source="voucher"
                  data-work-activity="review"
                  data-work-complexity={item.risk === 'low' ? 'standard' : 'exception'}
                  role="row"
                >
                  <input
                    type="checkbox"
                    aria-label={`选择凭证 ${item.description}`}
                    checked={selected.has(item.draft_id)}
                    disabled={frozen}
                    onChange={(event) => select(item.draft_id, event.target.checked)}
                  />
                  <div className="review-company-cell" role="cell">
                    <strong>{item.company_name}</strong>
                    <span>
                      {item.book_name} · {item.period} ·{' '}
                      {reviewTemplateLabels[item.template] ?? item.template}
                    </span>
                  </div>
                  <div className="review-risk-cell" role="cell">
                    <span className={`risk-badge risk-${item.risk}`}>
                      {reviewRiskLabel(item.risk)}
                    </span>
                    <span className="review-risk-reason">
                      {batch.samples.includes(item) && '建议抽查 · '}
                      {item.risk_reasons[0] ?? '无硬性异常'}
                    </span>
                  </div>
                  <div className="review-summary-cell" role="cell">
                    <strong>{item.description}</strong>
                    <span>
                      {item.source_date} · 版本 {item.expected_version}
                    </span>
                    {item.original_sheet && (
                      <SheetEvidenceButton item={item} session={session} items={list.items} />
                    )}
                  </div>
                  <span className="review-amount-cell" role="cell">
                    ¥{item.source_amount}
                  </span>
                  <button
                    type="button"
                    className="text-button"
                    disabled={!!busy}
                    onClick={() => openInline(item)}
                  >
                    查看证据
                    <ArrowRight size={13} />
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="empty-state">
              <div className="empty-icon">
                <ClipboardCheck size={27} />
              </div>
              <strong>当前没有可复核事项</strong>
              <p>待办会按当前账套复核权限筛选。后台生成草稿后可在这里集中处理。</p>
            </div>
          )}
          <div className="business-pagination">
            <span>
              {list &&
                !loading &&
                `${list.pagination.total} 张待办 · 第 ${Math.floor(offset / 20) + 1} 页`}
            </span>
            <div>
              <button
                type="button"
                className="text-button"
                disabled={loading || frozen || offset === 0}
                onClick={() => setOffset((value) => Math.max(0, value - 20))}
              >
                上一页
              </button>
              <button
                type="button"
                className="text-button"
                disabled={loading || frozen || !list?.pagination.has_more}
                onClick={() => setOffset((value) => value + 20)}
              >
                下一页
              </button>
            </div>
          </div>
        </section>
        {preview && (
          <aside className="panel batch-review-preview" aria-label="批量复核预览">
            <div className="review-panel-header">
              <div className="review-heading">
                <span className="review-icon">
                  <ClipboardCheck size={18} />
                </span>
                <div>
                  <h2>逐张核对，再集中确认</h2>
                  <p>预览保存当前版本与证据指纹</p>
                </div>
              </div>
              {preview && (
                <button
                  type="button"
                  className="icon-button"
                  aria-label="关闭复核预览"
                  disabled={!!busy}
                  onClick={() => {
                    clear();
                    void load();
                  }}
                >
                  <X size={16} />
                </button>
              )}
            </div>
            <div className="batch-preview-content">
              <div className="batch-preview-summary">
                <strong>{preview.items.length} 张凭证</strong>
                <span>
                  可确认 {preview.ready_count} · 阻断 {preview.blocked_count}
                </span>
                <p>同一账套任何一张未通过，该账套整批不提交；其他账套分别返回结果。</p>
                <PreviewBatchPanel items={preview.items} />
              </div>
              <div
                className="review-check-list"
                role="region"
                aria-label="本批凭证明细"
                tabIndex={0}
              >
                {preview.items.map((item) => (
                  <article
                    className={`batch-preview-draft ${item.ready ? '' : 'has-issues'}`}
                    key={item.draft_id}
                  >
                    <div>
                      <span className={`badge ${item.ready ? 'approved' : 'draft'}`}>
                        {item.ready ? '预览时检查通过' : '需人工处理'}
                      </span>
                      <strong>
                        {item.company_name} · {item.period}
                      </strong>
                    </div>
                    <h3>{item.description}</h3>
                    <FormalEntries value={item.posting_preview} />
                    <ReviewResponsibility
                      value={item.review_responsibility}
                      version={item.expected_version}
                      userId={session.user_id}
                    />
                    <p>
                      {item.book_name} · ¥{item.source_amount} · 草稿版本 {item.expected_version}
                      {item.fact_version !== null && ` · 事实版本 ${item.fact_version}`}
                    </p>
                    <table>
                      <thead>
                        <tr>
                          <th>科目</th>
                          <th>借方</th>
                          <th>贷方</th>
                        </tr>
                      </thead>
                      <tbody>
                        {item.lines.map((line, i) => (
                          <tr key={i}>
                            <td>
                              {line.account_code}
                              {Object.entries(line.auxiliary_values ?? {}).map(([key, value]) => (
                                <small key={key}>
                                  {auxiliaryLabels[key as keyof typeof auxiliaryLabels] ?? key}{' '}
                                  {value}
                                </small>
                              ))}
                            </td>
                            <td>{line.debit}</td>
                            <td>{line.credit}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <p className="batch-evidence-ref">证据：{item.evidence_ref || '尚未补充'}</p>
                    {item.original_sheet && (
                      <SheetEvidenceButton item={item} session={session} items={preview.items} />
                    )}
                    {item.issues.length > 0 && (
                      <ul className="batch-preview-issues">
                        {item.issues.map((issue) => (
                          <li key={issue}>{issue}</li>
                        ))}
                      </ul>
                    )}
                    <button
                      type="button"
                      className="text-button"
                      disabled={!!busy}
                      onClick={() => openInline(item)}
                    >
                      打开原件与凭证
                      <ArrowRight size={13} />
                    </button>
                  </article>
                ))}
              </div>
              {receipt ? (
                <section className="batch-review-receipt" aria-label="批量复核回执" role="status">
                  <h3>
                    {receipt.status === 'completed'
                      ? '所选账套已完成复核'
                      : receipt.status === 'partial'
                        ? '部分账套完成复核'
                        : '本批次未通过复核'}
                  </h3>
                  <p>
                    通过 {receipt.approved_count} 张 · 未通过 {receipt.failed_book_count} 个账套
                  </p>
                  {receipt.results.map((item) => (
                    <div key={item.book_id}>
                      <strong>
                        {item.status === 'succeeded' ? (
                          <CheckCircle2 size={15} />
                        ) : (
                          <TriangleAlert size={15} />
                        )}
                        {item.company_name} · {item.book_name}
                      </strong>
                      <p>
                        {item.status === 'succeeded'
                          ? `${item.approved_ids.length} 张已审核${receipt.can_freeze ? '' : '，等待会计导出'}`
                          : item.error}
                      </p>
                    </div>
                  ))}
                  {receipt.can_freeze && scope === lastScope.current && (
                    <SheetHandoff
                      key={receipt.id}
                      preview={preview}
                      receipt={receipt}
                      session={session}
                      onChanged={onChanged}
                      onBusyChange={(value) => setBusy(value ? 'freeze' : '')}
                    />
                  )}
                  {receipt.failed_book_count > 0 && (
                    <p className="field-help">
                      处理失败账套的原因后，关闭本预览并重新选择。重试本命令保持原回执。
                    </p>
                  )}
                </section>
              ) : (
                <section className="batch-review-confirm">
                  {reasonRequired && (
                    <label>
                      本批单人办理说明（非独立复核）
                      <textarea
                        value={reviewReason}
                        maxLength={1000}
                        disabled={!!busy || confirmationReason !== null}
                        onChange={(event) => setReviewReason(event.target.value)}
                        placeholder="请说明核对依据，至少 3 个字"
                      />
                    </label>
                  )}
                  {confirmationReason !== null && reasonRequired && (
                    <p className="field-help">
                      已保留首次提交的办理说明，重试将使用同一说明；修改说明须重新准备预览。
                    </p>
                  )}
                  {!reviewPolicyReady && (
                    <p role="status">
                      制单责任或复核政策尚未通过，请重新准备预览并按各项提示处理。
                    </p>
                  )}
                  {reviewPolicyReady && !eligibility.canConfirm && (
                    <p role="status">
                      {eligibility.headline}：{eligibility.nextEntry}
                    </p>
                  )}
                  {reviewPolicyReady && eligibility.canConfirm && single.required && (
                    <p className="field-help">{single.note}</p>
                  )}
                  <label>
                    <input
                      type="checkbox"
                      aria-label="确认已核对批量凭证证据与分录"
                      checked={acknowledged}
                      disabled={!!busy}
                      onChange={(event) => setAcknowledged(event.target.checked)}
                    />
                    我已核对所选凭证的证据、金额和会计处理
                  </label>
                  <p className="review-irreversible-note" role="note">
                    确认后本批凭证进入已审核状态，不能在此直接撤销；如后续发现错误，只能按更正或冲销流程处理，原审核记录保留。
                  </p>
                  <p>
                    预览有效至{' '}
                    {new Date(preview.expires_at).toLocaleTimeString('zh-CN', {
                      timeZone: 'Asia/Shanghai',
                      hour12: false,
                    })}
                    。提交时再次检查权限、期间及当前事实。
                  </p>
                  <button
                    type="button"
                    className="button primary"
                    disabled={
                      !!busy ||
                      !acknowledged ||
                      preview.ready_count === 0 ||
                      !reviewPolicyReady ||
                      !eligibility.canConfirm ||
                      (reasonRequired && reviewReason.trim().length < 3)
                    }
                    onClick={() => void confirm()}
                  >
                    {busy === 'confirm' ? (
                      <LoaderCircle className="spinner" size={16} />
                    ) : (
                      <ShieldCheck size={16} />
                    )}
                    确认批量复核
                  </button>
                </section>
              )}
            </div>
          </aside>
        )}
      </div>
      {inlineTarget && (
        <InlineReviewDrawer
          key={`${session.scope_key}:${inlineTarget.book_id}:${inlineTarget.draft_id}`}
          session={session}
          bookId={inlineTarget.book_id}
          draftId={inlineTarget.draft_id}
          queue={inlineQueue.current}
          onClose={() => setInlineTarget(null)}
          onNavigate={(book_id, draft_id) => setInlineTarget({ book_id, draft_id })}
          onChanged={draftChanged}
          onBusyChange={setInlineBusy}
        />
      )}
    </main>
  );
}
