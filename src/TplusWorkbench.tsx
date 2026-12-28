import { PoolItemLink, type PoolBook } from './PoolItemLink';
import { useCallback, useEffect, useRef, useState } from 'react';
import { readTplusTarget, type TplusTarget } from './agent-runtime/handoff-target';
import { ExternalTransfer } from './ExternalTransfer';
import { ReviewRelief } from './ReviewRelief';
import { MonthEvidence } from './MonthEvidence';
import { api, apiBlob, errorMessage } from './api';
import { downloadCsv } from './csv';
import { currentEpoch, isCurrentScope } from './request-scope';
import { poolTimeText } from './pool-types';
import {
  authorityBoundaryText,
  handoffMessage,
  pickupNotice,
  authorityLabels,
  authorityNextMode,
  authoritySwitchErrors,
  authoritySwitchNote,
  authorityModes,
  buildReceiptTemplate,
  centsText,
  createBatchErrors,
  newTplusIdempotencyKey,
  newReconIdempotencyKey,
  RECON_REPORT_HEADERS,
  RECON_REPORT_SAMPLE,
  reconBoundaryNote,
  reconDiffTone,
  reconFrequencyLabels,
  reconFrequencies,
  reconRunErrors,
  reconSignIndependenceNote,
  reconSignoffErrors,
  reconSourceTypeLabels,
  reconSourceTypes,
  reconTaskErrors,
  reconTaskTone,
  rebuildErrors,
  receiptSubmitErrors,
  tplusBatchStatusLabels,
  tplusBatchTone,
  tplusDatasetLabels,
  tplusDatasets,
  tplusDiffTone,
  tplusExportBlockedHint,
  tplusQuery,
  tplusReceiptResultLabels,
  type AuthorityEvent,
  type AuthorityEventsResponse,
  type AuthorityMode,
  type AuthorityView,
  type DeactivationGate,
  type ReconDifference,
  type ReconFrequency,
  type ReconOverview,
  type ReconRun,
  type ReconSourceType,
  type ReconTask,
  type ReconTaskCreateResponse,
  type ReconTaskDetail,
  type ReconSignoffResponse,
  type TplusBatchDetail,
  type TplusBatchesResponse,
  type TplusDataset,
  type TplusOverview,
  type TplusReceiptSubmitResponse,
  type TplusReceipt,
  type TplusReceiptItem,
} from './tplus-types';
import type { BookChoice, Session } from './types';
import './documents-workbench.css';
import './ledgers-workbench.css';
import './exception-pool.css';
import './tplus.css';

type TplusTab = 'authority' | 'batches' | 'receipts' | 'recon' | 'transfer';

const tplusTabs: readonly { id: TplusTab; label: string; hint: string }[] = [
  {
    id: 'authority',
    label: '主账设置',
    hint: '请核对本单位使用的主账。如以 T+ 为主账，交付前须取得已记账回执，完成六表核对和独立复核。',
  },
  {
    id: 'batches',
    label: '导出批次',
    hint: '按批次生成凭证或余额表文件。相同内容不重复建批，请在导入 T+ 后核对回执。',
  },
  {
    id: 'receipts',
    label: '回执登记',
    hint: '登记 T+ 逐项回执并逐分核对；格式错误整单拒绝，差异进入异常清单但不自动重推、不自动调账',
  },
  {
    id: 'transfer',
    label: '对外资料交接',
    hint: '通过原 OA 等授权渠道交接报表。这里仅留存凭据，不替接收方在线签收，也不代表 T+ 已记账。',
  },
  {
    id: 'recon',
    label: '双轨对账',
    hint: 'T+ 与衡账日报/月报只读对账：逐分定位差异分类、差异报告可下载并追溯凭证；差异归零后由独立复核人签认，归零且签认前阻断停用 T+ 记账；不自动调平或调账',
  },
];

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function bookTitle(book: BookChoice): string {
  return `${book.company_name ? `${book.company_name} · ` : ''}${book.name} · ${book.period}`;
}

function shortHash(value: string): string {
  return value.length > 16 ? `${value.slice(0, 14)}…` : value;
}

function Tag({
  tone,
  children,
}: {
  tone: 'ok' | 'danger' | 'pending' | 'muted';
  children: string;
}) {
  return <span className={`tp-tag tp-tag-${tone}`}>{children}</span>;
}

export function TplusWorkbench({
  initialTab = 'authority',
  session,
  books,
  bookId,
  onBookChange,
}: {
  session: Session;
  books: BookChoice[];
  bookId: string;
  onBookChange: (bookId: string) => void;
  initialTab?: TplusTab;
}) {
  const book = books.find((item) => item.id === bookId);
  return (
    <div className="ep cn tp" data-work-book={book?.id} data-work-source="tplus">
      <div className="ep-head">
        <div>
          <h2>主账设置与 T+ 交接</h2>
          <p className="dw-sub">{authorityBoundaryText}</p>
        </div>
        <label className="dw-field ep-book-select">
          <span>当前账套</span>
          <select
            value={bookId}
            disabled={books.length === 0}
            onChange={(event) => onBookChange(event.target.value)}
          >
            {!bookId && <option value="">{books.length ? '请选择账套' : '暂无可访问账套'}</option>}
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
      ) : (
        <TplusPanel
          key={JSON.stringify([session.scope_key, session.user_id, book.id])}
          session={session}
          book={book}
          initialTab={initialTab}
        />
      )}
    </div>
  );
}

function TplusPanel({
  session,
  book,
  initialTab,
}: {
  session: Session;
  book: BookChoice;
  initialTab: TplusTab;
}) {
  const companyId = book.company_id ?? '';
  const [target] = useState(() =>
    readTplusTarget(book, typeof window === 'undefined' ? '' : window.location.search),
  );
  const [tab, setTab] = useState<TplusTab>(
    target && target !== 'invalid' ? target.tab : initialTab,
  );
  const [revision, setRevision] = useState(0);
  const [overview, setOverview] = useState<TplusOverview | null>(null);
  const [overviewError, setOverviewError] = useState('');
  const [authority, setAuthority] = useState<AuthorityView | null>(null);
  const [events, setEvents] = useState<AuthorityEvent[]>([]);
  const [authorityError, setAuthorityError] = useState('');
  const [authorityLoading, setAuthorityLoading] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setOverviewError('');
    api<TplusOverview>(`/tplus/overview?${tplusQuery({ book_id: book.id })}`, session, {
      signal: controller.signal,
      force: true,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        if (
          data.book_id !== book.id ||
          data.period !== book.period ||
          data.company_id !== companyId
        )
          throw new Error('账套范围已变化，请重新读取');
        setOverview(data);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted && !isAbort(failure)) {
          setOverview(null);
          setOverviewError(errorMessage(failure));
        }
      });
    return () => controller.abort();
  }, [session, book.id, book.period, companyId, revision]);

  useEffect(() => {
    if (!companyId) return;
    const controller = new AbortController();
    setAuthorityError('');
    setAuthorityLoading(true);
    Promise.all([
      api<AuthorityView>(`/tplus/authority?${tplusQuery({ company_id: companyId })}`, session, {
        signal: controller.signal,
        force: true,
      }),
      api<AuthorityEventsResponse>(
        `/tplus/authority/events?${tplusQuery({ company_id: companyId })}`,
        session,
        { signal: controller.signal, force: true },
      ),
    ])
      .then(([view, history]) => {
        setAuthority(view);
        setEvents(history.events);
      })
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setAuthorityError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setAuthorityLoading(false);
      });
    return () => controller.abort();
  }, [session, companyId, revision]);

  const refresh = () => setRevision((value) => value + 1);
  const canExport = overview?.can_export === true;

  return (
    <div className="tp-panel">
      {book.permissions.review && <ReviewRelief bookId={book.id} session={session} />}
      <div className="dw-mode-tabs" role="group" aria-label="主账设置与 T+ 交接分区">
        {tplusTabs
          .filter(
            (item) => item.id !== 'transfer' || book.permissions.review || book.permissions.export,
          )
          .map((item) => (
            <button
              key={item.id}
              type="button"
              aria-pressed={tab === item.id}
              className={tab === item.id ? 'dw-chip is-active' : 'dw-chip'}
              onClick={() => setTab(item.id)}
            >
              {item.label}
            </button>
          ))}
      </div>
      <p className="dw-sub">{tplusTabs.find((item) => item.id === tab)?.hint}</p>
      {overviewError ? (
        <div className="dw-alert" role="alert">
          {overviewError}
        </div>
      ) : null}
      {target === 'invalid' && (
        <div role="alert" className="dw-alert">
          调查链接与当前账套或版本不符，请返回重新核查。
        </div>
      )}
      {tab === 'authority' && (book.permissions.edit || book.permissions.review) && (
        <MonthEvidence session={session} bookId={book.id} kind="external" />
      )}
      {tab === 'authority' ? (
        <AuthorityPanel
          session={session}
          companyId={companyId}
          authority={authority}
          events={events}
          loading={authorityLoading}
          error={authorityError}
          onRefresh={refresh}
        />
      ) : null}
      {tab === 'batches' ? (
        <BatchesPanel
          overview={overview}
          session={session}
          book={book}
          canExport={canExport}
          exportBlockedReason={overview?.export_blocked_reason ?? null}
          refreshKey={revision}
          onRefresh={refresh}
        />
      ) : null}
      {tab === 'receipts' ? (
        <ReceiptsPanel
          target={target && target !== 'invalid' && target.tab === 'receipts' ? target : null}
          key={JSON.stringify([session.scope_key, session.user_id, book.id])}
          session={session}
          book={book}
          archive={overview?.split_role === 'archive'}
          canExport={canExport}
          exportBlockedReason={overview?.export_blocked_reason ?? null}
          refreshKey={revision}
          onRefresh={refresh}
        />
      ) : null}
      {tab === 'transfer' && (book.permissions.review || book.permissions.export) && (
        <ExternalTransfer session={session} bookId={book.id} />
      )}
      {tab === 'recon' ? (
        <ReconPanel
          target={target && target !== 'invalid' && target.tab === 'recon' ? target : null}
          session={session}
          book={book}
          canReview={book.permissions.review === true}
          refreshKey={revision}
          onRefresh={refresh}
        />
      ) : null}
    </div>
  );
}

function AuthorityPanel({
  session,
  companyId,
  authority,
  events,
  loading,
  error,
  onRefresh,
}: {
  session: Session;
  companyId: string;
  authority: AuthorityView | null;
  events: AuthorityEvent[];
  loading: boolean;
  error: string;
  onRefresh: () => void;
}) {
  const currentAuthority = authority?.authority ?? 'ours';
  const [target, setTarget] = useState<AuthorityMode>(() => authorityNextMode(currentAuthority));
  const [reason, setReason] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    setTarget(authorityNextMode(currentAuthority));
  }, [currentAuthority]);

  if (!authority) {
    return (
      <>
        {error ? (
          <div className="dw-alert" role="alert">
            {error}
          </div>
        ) : (
          <p className="dw-empty">
            {loading ? '正在加载主账设置（默认本系统账簿）…' : '暂无主账设置。'}
          </p>
        )}
      </>
    );
  }

  const submit = async () => {
    const errors = authoritySwitchErrors(authority, target, reason, confirmed);
    if (errors.length > 0) {
      setFormError(errors.join(' '));
      setNotice('');
      return;
    }
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      const result = await api<AuthorityView>('/tplus/authority/switch', session, {
        method: 'POST',
        body: {
          company_id: companyId,
          authority: target,
          expected_version: authority.version,
          reason: reason.trim(),
          confirmed,
        },
      });
      setReason('');
      setConfirmed(false);
      setNotice(
        `主账设置已切换为「${result.authority_label}」（版本 v${result.version}，审计事件 ${result.event_id ?? '—'}）。切换只影响报表/交付/导出展示口径，不绕过独立复核。`,
      );
      onRefresh();
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>当前主账设置</h3>
          <Tag tone={authority.is_default ? 'muted' : 'pending'}>
            {authority.is_default ? '默认（未切换）' : '已受控切换'}
          </Tag>
        </div>
        <div className="tp-summary">
          <div>
            <span>本单位主账</span>
            <strong>{authority.authority_label}</strong>
          </div>
          <div>
            <span>配置版本</span>
            <strong>v{authority.version}</strong>
          </div>
          <div>
            <span>最近切换</span>
            <strong>
              {authority.updated_at
                ? `${authority.updated_by_name ?? authority.updated_by ?? '—'} · ${poolTimeText(authority.updated_at)}`
                : '未切换（默认本系统账簿）'}
            </strong>
          </div>
          <div>
            <span>切换原因</span>
            <strong>{authority.reason || '—'}</strong>
          </div>
        </div>
        <p className="tp-hint">{authority.mode_note}</p>
        <p className="tp-hint">
          {authorityLabels.ours}：本系统负责凭证、复核与入账；{authorityLabels.external}
          ：账务以 T+ 账簿为准，本系统仍按既有流程生成导出文件并凭 T+
          回执核对，不承诺实时双向，不自动调账。
        </p>
      </div>

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>切换前检查</h3>
          <Tag tone={authority.checks.ok ? 'ok' : 'danger'}>
            {authority.checks.ok ? '全部通过' : '存在阻断项'}
          </Tag>
        </div>
        <div className="lw-table-wrap">
          <table className="lw-table">
            <thead>
              <tr>
                <th>检查项</th>
                <th>结果</th>
                <th>数量</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              {authority.checks.items.map((item) => (
                <tr key={item.code}>
                  <td>{item.label}</td>
                  <td>
                    <Tag tone={item.ok ? 'ok' : 'danger'}>{item.ok ? '通过' : '阻断'}</Tag>
                  </td>
                  <td>{item.count}</td>
                  <td>{item.hint}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="tp-hint">
          未解决阻断异常、未解决 T+
          导出差异与尚未回执匹配的导出批次归零前不可切换；差异须在异常清单逐项人工核对处理。
        </p>
      </div>

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>停用 T+ 记账门（D5 双轨对账）</h3>
          <Tag tone={authority.deactivate_gate?.ok ? 'ok' : 'danger'}>
            {authority.deactivate_gate?.ok ? '差异归零且已签认' : '阻断停用 T+'}
          </Tag>
        </div>
        <DeactivationGateView gate={authority.deactivate_gate} />
      </div>

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>受控切换</h3>
          <Tag tone={authority.can_manage ? 'ok' : 'muted'}>
            {authority.can_manage ? '可切换（管理者）' : '只读'}
          </Tag>
        </div>
        <p className="tp-hint">{authoritySwitchNote}</p>
        {!authority.can_manage ? (
          <p className="tp-hint">仅共享中心或本单位管理员可更换主账，当前账号只能查看。</p>
        ) : null}
        {formError ? (
          <div className="dw-alert" role="alert">
            {formError}
          </div>
        ) : null}
        <div className="lw-form">
          <div className="lw-form-grid">
            <label className="dw-field">
              <span>新主账</span>
              <select
                aria-label="新主账"
                value={target}
                disabled={!authority.can_manage || busy}
                onChange={(event) => setTarget(event.target.value as AuthorityMode)}
              >
                {authorityModes.map((mode) => (
                  <option key={mode} value={mode}>
                    {authorityLabels[mode]}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>切换原因（≥2 字，写入审计）</span>
              <input
                aria-label="切换原因"
                value={reason}
                disabled={!authority.can_manage || busy}
                placeholder="例如：2026-12 期起由本系统账簿切至 T+ 账簿"
                onChange={(event) => setReason(event.target.value)}
              />
            </label>
          </div>
          <label className="lw-check">
            <input
              type="checkbox"
              aria-label="显式确认切换"
              checked={confirmed}
              disabled={!authority.can_manage || busy}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            我确认执行本次主账设置切换（禁止静默切换；需管理者权限；仅改变展示与确认口径，不绕过复核）
          </label>
          <div className="lw-actions">
            <button
              type="button"
              disabled={!authority.can_manage || busy}
              onClick={() => void submit()}
            >
              {busy ? '提交中…' : '提交切换（写入审计）'}
            </button>
            <button type="button" disabled={busy} onClick={onRefresh}>
              刷新
            </button>
          </div>
        </div>
      </div>

      <div className="lw-section">
        <div className="lw-section-head">
          <h3>切换审计记录</h3>
        </div>
        {events.length === 0 ? (
          <p className="dw-empty">暂无切换记录（默认本系统账簿，未发生切换）。</p>
        ) : (
          <div className="lw-table-wrap">
            <table className="lw-table">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>动作</th>
                  <th>由 → 至</th>
                  <th>操作人</th>
                  <th>原因</th>
                  <th>检查结果</th>
                </tr>
              </thead>
              <tbody>
                {events.map((event) => (
                  <tr key={event.id}>
                    <td>{poolTimeText(event.created_at)}</td>
                    <td>{event.action_label}</td>
                    <td>
                      {event.from_label} → {event.to_label}
                    </td>
                    <td>{event.actor_name ?? event.actor_id}</td>
                    <td>{event.reason}</td>
                    <td>
                      <Tag tone={event.checks.ok ? 'ok' : 'danger'}>
                        {event.checks.ok ? '通过' : '阻断'}
                      </Tag>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </>
  );
}

function VoucherTrace({ rows }: { rows: NonNullable<TplusBatchDetail['voucher_trace']> }) {
  const [term, search] = useState('');
  const query = term.trim().toLowerCase();
  const matches = rows.filter((r) =>
    [r.voucher, r.external_ref, r.receipt_no].some((v) => v.toLowerCase().includes(query)),
  );
  return (
    <section aria-label="凭证追溯" className="lw-section">
      <h4>凭证追溯</h4>
      <label className="dw-field">
        回单号或凭证号
        <input
          type="search"
          placeholder="查本批次回单、内部凭证或外部编号"
          value={term}
          onChange={(e) => search(e.target.value)}
        />
      </label>
      <p className="tp-hint" role="status">
        {matches.length === 0 ? '本批次没有匹配的凭证' : '找到 ' + matches.length + ' 张凭证'}
        {matches.length > 20 && '，显示前 20 张，请输入更完整的编号'}
      </p>
      {matches.slice(0, 20).map((r) => (
        <details key={r.voucher} className="me-box">
          <summary>
            内部 {r.voucher} · {r.external_ref ? '外部 ' + r.external_ref : '待核对回执'}
            {r.receipt_no && ' · 回单 ' + r.receipt_no}
          </summary>
          {r.allocations.map((a, i) => (
            <p key={i}>
              {a.period} 核销 {centsText(a.amount_cents)} 元
            </p>
          ))}
          {r.lines.map((l) => (
            <p key={l.line_no}>
              {l.code_snapshot} {l.name_snapshot} · {l.debit_cents ? '借方' : '贷方'}{' '}
              {centsText(l.debit_cents || l.credit_cents)} 元
            </p>
          ))}
        </details>
      ))}
    </section>
  );
}

function BatchesPanel({
  overview,
  session,
  book,
  canExport,
  exportBlockedReason,
  refreshKey,
  onRefresh,
}: {
  session: Session;
  book: BookChoice;
  overview: TplusOverview | null;
  canExport: boolean;
  exportBlockedReason?: string | null;
  refreshKey: number;
  onRefresh: () => void;
}) {
  const [data, setData] = useState<TplusBatchesResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [datasetFilter, setDatasetFilter] = useState<'all' | TplusDataset>('all');
  const [createDataset, setCreateDataset] = useState<TplusDataset>('vouchers');
  const [idempotencyKey, setIdempotencyKey] = useState(() => newTplusIdempotencyKey());
  const [note, setNote] = useState('');
  const [createError, setCreateError] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [detail, setDetail] = useState<TplusBatchDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [rebuildReason, setRebuildReason] = useState('');
  const [rebuildError, setRebuildError] = useState('');
  const [rebuildBusy, setRebuildBusy] = useState(false);
  const downloadRef = useRef<AbortController | null>(null);
  useEffect(() => () => downloadRef.current?.abort(), [book.id, session.scope_key]);

  async function downloadVersion(
    batch: TplusBatchDetail,
    version: TplusBatchDetail['versions'][number],
  ) {
    if (
      downloadRef.current ||
      (!canExport && overview?.split_role !== 'archive') ||
      !batch.content_available
    )
      return;
    const epoch = currentEpoch();
    const controller = new AbortController();
    downloadRef.current = controller;
    setDetailLoading(true);
    setDetailError('');
    try {
      const fresh = await api<TplusBatchDetail>(
        `/tplus/export-batches/${encodeURIComponent(batch.batch.id)}?version=${version.version}`,
        session,
        { force: true, signal: controller.signal },
      );
      if (controller.signal.aborted || !isCurrentScope(epoch)) return;
      const file = fresh.content;
      if (
        !fresh.content_available ||
        !file.content ||
        fresh.batch.book_id !== book.id ||
        fresh.batch.company_id !== book.company_id ||
        fresh.batch.id !== version.batch_id ||
        file.version !== version.version ||
        file.content_sha256 !== version.content_sha256 ||
        file.filename !== version.filename
      )
        throw new Error(
          fresh.content_restricted_reason || '批次权限或版本已变化，请重新打开详情。',
        );
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(file.content));
      const sha = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join(
        '',
      );
      if (controller.signal.aborted || !isCurrentScope(epoch)) return;
      if (sha !== version.content_sha256 || !file.content.startsWith('\uFEFF')) {
        throw new Error('导出文件与冻结快照不一致，请重新核对。');
      }
      downloadCsv(file.content, file.filename);
    } catch (failure) {
      if (controller.signal.aborted || !isCurrentScope(epoch)) return;
      setDetail(null);
      setDetailError(errorMessage(failure));
    } finally {
      downloadRef.current = null;
      if (!controller.signal.aborted) setDetailLoading(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    api<TplusBatchesResponse>(
      `/tplus/export-batches?${tplusQuery({
        book_id: book.id,
        dataset: datasetFilter === 'all' ? undefined : datasetFilter,
        limit: 50,
      })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((result) => setData(result))
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, book.id, datasetFilter, refreshKey]);

  const loadDetail = async (id: string) => {
    setDetailLoading(true);
    setDetailError('');
    setRebuildError('');
    try {
      const result = await api<TplusBatchDetail>(
        `/tplus/export-batches/${encodeURIComponent(id)}`,
        session,
        { force: true },
      );
      setDetail(result);
    } catch (failure: unknown) {
      setDetailError(errorMessage(failure));
    } finally {
      setDetailLoading(false);
    }
  };

  const previewKey = JSON.stringify([
    session.scope_key,
    session.user_id,
    book.id,
    book.period,
    createDataset,
    idempotencyKey,
    note,
  ]);
  const [preview, setPreview] = useState<{
    key: string;
    contract?: {
      layout: string;
      encoding: string;
      fields: string[];
      target?: string;
      template_hash?: string;
      mapping_version?: number;
      external_book_id?: string;
      account_pairs?: Record<string, string>;
    };
    rows: number;
    debit: number;
    credit: number;
    digest: string;
  } | null>(null);
  const reviewing = overview?.split_role === 'review';
  const receiving = overview?.split_role === 'archive';
  const balance = createDataset === 'trial_balance';
  const handoffName = balance ? '余额表' : '凭证';
  const signed = balance ? overview?.balance_review_grant : overview?.review_grant;
  const grant =
    overview?.book_id === book.id &&
    overview.company_id === book.company_id &&
    overview.period === book.period &&
    signed?.dataset === createDataset &&
    signed.book_id === book.id
      ? signed
      : null;
  const handoff = grant
    ? balance
      ? overview?.balance_handoff_batch
      : overview?.handoff_batch
    : null;
  function selectHandoff(dataset: TplusDataset) {
    setCreateDataset(dataset);
    setDatasetFilter(dataset);
    setPreview(null);
    setDetail(null);
    setCreateError('');
    setNotice('');
    setIdempotencyKey(newTplusIdempotencyKey());
  }
  const ready = preview?.key === previewKey && (canExport || reviewing) ? preview : null;
  async function receive() {
    if (!receiving || !grant || handoff?.claimed || busy) return;
    setBusy(true);
    setCreateError('');
    setNotice('');
    setDetail(null);
    try {
      const result = await api<TplusBatchDetail>('/tplus/export-batches', session, {
        method: 'POST',
        body: grant,
      });
      if (
        result.batch.book_id !== book.id ||
        result.batch.company_id !== book.company_id ||
        result.batch.period !== book.period ||
        result.batch.dataset !== createDataset ||
        (handoff && handoff.id !== result.batch.id) ||
        (result.batch.idempotency_key !== grant.idempotency_key && !result.idempotent_replay) ||
        !result.content_available
      )
        throw new Error('交接版本已变化，请刷新核对');
      setDetail(result);
      setNotice(pickupNotice(result.batch.status, !!result.idempotent_replay));
      onRefresh();
    } catch (failure) {
      setCreateError(errorMessage(failure));
      onRefresh();
    } finally {
      setBusy(false);
    }
  }
  const createBatch = async () => {
    const errors = createBatchErrors(idempotencyKey);
    if (errors.length > 0) {
      setCreateError(errors.join(' '));
      return;
    }
    setBusy(true);
    setCreateError('');
    setNotice('');
    try {
      if (!ready) {
        const result = await api<{
          book_id: string;
          period: string;
          dataset: string;
          rows: number;
          debit: number;
          credit: number;
          digest: string;
        }>(
          reviewing ? '/tplus/export-batches/review-preview' : '/tplus/export-batches/preview',
          session,
          {
            method: 'POST',
            body: {
              book_id: book.id,
              dataset: createDataset,
              idempotency_key: idempotencyKey.trim(),
              note: note.trim(),
            },
          },
        );
        if (
          result.book_id !== book.id ||
          result.period !== book.period ||
          result.dataset !== createDataset ||
          !/^[a-f0-9]{64}$/.test(result.digest)
        )
          throw new Error('预览范围不一致，请刷新');
        setPreview({ ...result, key: previewKey });
        return;
      }
      setPreview(null);
      if (reviewing) {
        await api('/tplus/export-batches/authorize', session, {
          method: 'POST',
          body: {
            book_id: book.id,
            dataset: createDataset,
            preview_digest: ready.digest,
            idempotency_key: idempotencyKey.trim(),
            note: note.trim(),
          },
        });
        setNotice('已交档案岗领取。请由档案岗下载并登记回执。');
        onRefresh();
        return;
      }
      const result = await api<TplusBatchDetail>('/tplus/export-batches', session, {
        method: 'POST',
        body: {
          book_id: book.id,
          dataset: createDataset,
          preview_digest: ready.digest,
          idempotency_key: idempotencyKey.trim(),
          note: note.trim(),
        },
      });
      setDetail(result);
      setNotice(
        result.idempotent_replay
          ? `已找到相同导出批次（版本 v${result.batch.current_version}，状态「${result.batch.status_label}」），未重复创建批次。`
          : `已创建导出批次（版本 v${result.batch.current_version}，状态「${result.batch.status_label}」）。导出成功不代表 T+ 已入账；请登记 T+ 回执逐项核对。`,
      );
      setIdempotencyKey(newTplusIdempotencyKey());
      setNote('');
      onRefresh();
    } catch (failure: unknown) {
      setCreateError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const rebuildBatch = async () => {
    if (!detail) return;
    const errors = rebuildErrors(rebuildReason);
    if (errors.length > 0) {
      setRebuildError(errors.join(' '));
      return;
    }
    setRebuildBusy(true);
    setRebuildError('');
    setNotice('');
    try {
      const result = await api<TplusBatchDetail>(
        `/tplus/export-batches/${encodeURIComponent(detail.batch.id)}/rebuild`,
        session,
        {
          method: 'POST',
          body: { expected_version: detail.batch.version, reason: rebuildReason.trim() },
        },
      );
      setDetail(result);
      setRebuildReason('');
      setNotice(
        result.unchanged
          ? `内容未变化：未创建新版本，仍为版本 v${result.batch.current_version}。`
          : `已重建导出内容：新版本 v${result.batch.current_version}，批次状态重置为「${result.batch.status_label}」；历史版本保留可追溯，差异不自动重推。`,
      );
      onRefresh();
    } catch (failure: unknown) {
      setRebuildError(errorMessage(failure));
    } finally {
      setRebuildBusy(false);
    }
  };

  const batches = data?.batches ?? [];

  return (
    <>
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>
            {reviewing ? '复核交接文件' : receiving ? '领取复核版本' : '创建 T+ 标准导出批次'}
          </h3>
          <Tag tone={canExport ? 'ok' : 'muted'}>
            {reviewing
              ? '复核岗'
              : receiving
                ? '档案岗'
                : canExport
                  ? '可导出（复核权限）'
                  : '只读'}
          </Tag>
        </div>
        {(receiving || reviewing) && (
          <label className="dw-field">
            <span>交接内容</span>
            <select
              aria-label="交接内容"
              disabled={busy || detailLoading}
              value={createDataset}
              onChange={(event) => selectHandoff(event.target.value as TplusDataset)}
            >
              {tplusDatasets.map((dataset) => (
                <option key={dataset} value={dataset}>
                  {tplusDatasetLabels[dataset]}
                  {receiving &&
                  (dataset === 'vouchers'
                    ? overview?.review_grant && !overview.handoff_batch?.claimed
                    : overview?.balance_review_grant && !overview.balance_handoff_batch?.claimed)
                    ? '（待领取）'
                    : ''}
                </option>
              ))}
            </select>
          </label>
        )}
        {receiving ? (
          <>
            <p>
              {loading || !data || error
                ? error
                  ? '交接记录读取失败，请刷新后核对。'
                  : '正在核对交接记录…'
                : handoffMessage(
                    Boolean(grant),
                    batches,
                    grant?.idempotency_key,
                    handoff,
                    createDataset,
                  )}
            </p>
            <button
              type="button"
              disabled={
                busy ||
                !grant ||
                handoff?.claimed ||
                loading ||
                !data ||
                !!error ||
                batches.some(
                  (b) =>
                    b.book_id === book.id &&
                    b.dataset === createDataset &&
                    b.idempotency_key === grant.idempotency_key,
                )
              }
              onClick={() => void receive()}
            >
              {handoff && !handoff.claimed ? '重新授权查看原批次' : `领取已复核${handoffName}`}
            </button>
            {handoff?.claimed && (
              <button
                type="button"
                disabled={busy || detailLoading}
                onClick={() => void loadDetail(handoff.id)}
              >
                查看原批次和回执
              </button>
            )}
          </>
        ) : reviewing ? (
          <>
            <p>核对本期{handoffName}行数与借贷合计后，交档案岗下载。</p>
            {ready && (
              <p>
                预览核对 · {ready.rows} 行 · 借方 {(ready.debit / 100).toFixed(2)} 元 · 贷方{' '}
                {(ready.credit / 100).toFixed(2)} 元
              </p>
            )}
            <button type="button" disabled={busy} onClick={() => void createBatch()}>
              {ready ? '确认复核并交档案岗' : `核对待交接${handoffName}`}
            </button>
          </>
        ) : !canExport ? (
          <p className="tp-hint">{tplusExportBlockedHint(exportBlockedReason)}</p>
        ) : null}
        {createError ? (
          <div className="dw-alert" role="alert">
            {createError}
          </div>
        ) : null}
        {!receiving && !reviewing && (
          <div className="lw-form">
            <div className="lw-form-grid">
              <label className="dw-field">
                <span>导出内容</span>
                <select
                  aria-label="导出内容"
                  value={createDataset}
                  disabled={!canExport || busy}
                  onChange={(event) => setCreateDataset(event.target.value as TplusDataset)}
                >
                  {tplusDatasets.map((dataset) => (
                    <option key={dataset} value={dataset}>
                      {tplusDatasetLabels[dataset]}（{dataset}）
                    </option>
                  ))}
                </select>
              </label>
              <label className="dw-field">
                <span>申请编号（自动填写，重试时请保留原编号）</span>
                <input
                  aria-label="导出申请编号"
                  value={idempotencyKey}
                  disabled={!canExport || busy}
                  onChange={(event) => setIdempotencyKey(event.target.value)}
                />
              </label>
              <label className="dw-field">
                <span>备注（选填，≤500 字）</span>
                <input
                  aria-label="导出批次备注"
                  value={note}
                  disabled={!canExport || busy}
                  onChange={(event) => setNote(event.target.value)}
                />
              </label>
            </div>
            <p className="tp-hint">
              本地样本 tplus-standard-v1（需与客户模板核对） · 凭证文件按凭证行输出（对象键=凭证
              ID，借贷金额逐分）；余额表按科目输出（对象键= 科目
              ID，含期初/发生额/期末）。导出只读取已入账账簿，不触发审批、不写入凭证，不代表 T+
              已入账。
            </p>
            <div className="lw-actions">
              {ready && (
                <p role="status">
                  预览核对 · {book.period} · {ready.rows} 行 · 借方 {(ready.debit / 100).toFixed(2)}{' '}
                  元 · 贷方 {(ready.credit / 100).toFixed(2)} 元
                </p>
              )}
              <button
                type="button"
                disabled={!canExport || busy}
                onClick={() => void createBatch()}
              >
                {busy ? '核对中…' : ready ? '确认创建 T+ 导出批次' : '预览 T+ 导出'}
              </button>
              <button
                type="button"
                disabled={!canExport || busy}
                onClick={() => setIdempotencyKey(newTplusIdempotencyKey())}
              >
                生成新申请编号
              </button>
            </div>
          </div>
        )}
      </div>

      {ready?.contract && (
        <details open className="lw-section">
          <summary>
            交接文件 · {ready.contract.layout} · {ready.contract.encoding} ·{' '}
            {ready.contract.fields.length} 列
          </summary>
          <p>
            目标版本 {ready.contract.target || '待确认'} · 客户模板摘要{' '}
            {ready.contract.template_hash ? shortHash(ready.contract.template_hash) : '待核对'} ·
            本地样本不代表原生模板已适配
          </p>
          {ready.contract.account_pairs && (
            <p>
              T+ 账套 {ready.contract.external_book_id} · 科目映射第{' '}
              {ready.contract.mapping_version} 版 ·{' '}
              {Object.entries(ready.contract.account_pairs)
                .map(([a, b]) => a + ' → ' + b)
                .join('、')}
            </p>
          )}
          <p className="tp-hint">{ready.contract.fields.join('、')}</p>
        </details>
      )}
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>导出批次列表</h3>
          <div className="lw-filters">
            <label className="dw-field">
              <span>导出内容</span>
              <select
                aria-label="筛选导出内容"
                value={datasetFilter}
                disabled={busy || detailLoading}
                onChange={(event) => {
                  const next = event.target.value as 'all' | TplusDataset;
                  if ((receiving || reviewing) && next !== 'all') selectHandoff(next);
                  else setDatasetFilter(next);
                }}
              >
                <option value="all">全部内容</option>
                {tplusDatasets.map((dataset) => (
                  <option key={dataset} value={dataset}>
                    {tplusDatasetLabels[dataset]}
                  </option>
                ))}
              </select>
            </label>
            <button type="button" onClick={onRefresh}>
              刷新列表
            </button>
          </div>
        </div>
        {data ? (
          <p className="tp-hint">
            当前主账：{data.ledger_authority.authority_label}（版本 v{data.ledger_authority.version}
            ）· 批次共 {data.pagination.total} 个 · 批量文件导入导出，不承诺实时双向
          </p>
        ) : null}
        {error ? (
          <div className="dw-alert" role="alert">
            {error}
          </div>
        ) : null}
        {loading && !data ? <p className="dw-empty">正在加载导出批次…</p> : null}
        {!loading && data && batches.length === 0 ? (
          <p className="dw-empty">尚无导出批次，请先在上方创建。</p>
        ) : null}
        {batches.length > 0 ? (
          <div className="lw-table-wrap">
            <table className="lw-table">
              <thead>
                <tr>
                  <th>期间</th>
                  <th>内容</th>
                  <th>状态</th>
                  <th>当前版本</th>
                  <th>行数</th>
                  <th>借方合计</th>
                  <th>贷方合计</th>
                  <th>内容指纹</th>
                  <th>创建时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {batches.map((batch) => (
                  <tr key={batch.id}>
                    <td>{batch.period}</td>
                    <td>{batch.dataset_label}</td>
                    <td>
                      <Tag tone={tplusBatchTone(batch.status)}>{batch.status_label}</Tag>
                    </td>
                    <td>v{batch.current_version}</td>
                    <td>{batch.row_count}</td>
                    <td>{centsText(batch.total_debit_cents)}</td>
                    <td>{centsText(batch.total_credit_cents)}</td>
                    <td title={batch.content_sha256}>{shortHash(batch.content_sha256)}</td>
                    <td>{poolTimeText(batch.created_at)}</td>
                    <td>
                      <button
                        type="button"
                        disabled={detailLoading}
                        onClick={() => void loadDetail(batch.id)}
                      >
                        查看详情
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      {detailError ? (
        <div className="dw-alert" role="alert">
          {detailError}
        </div>
      ) : null}
      {detailLoading ? <p className="dw-empty">正在加载批次详情…</p> : null}
      {detail ? (
        <>
          <div className="lw-section">
            <div className="lw-section-head">
              <h3>
                批次详情 · {detail.batch.dataset_label} · {detail.batch.period}
              </h3>
              <Tag tone={tplusBatchTone(detail.batch.status)}>{detail.batch.status_label}</Tag>
            </div>
            <div className="tp-summary">
              <div>
                <span>批次编号</span>
                <strong className="tp-mono">{detail.batch.id}</strong>
              </div>
              <div>
                <span>当前版本</span>
                <strong>v{detail.batch.current_version}</strong>
              </div>
              <div>
                <span>内容指纹</span>
                <strong className="tp-mono" title={detail.batch.content_sha256}>
                  {shortHash(detail.batch.content_sha256)}
                </strong>
              </div>
              <div>
                <span>文件</span>
                <strong>{detail.batch.filename}</strong>
              </div>
              <div>
                <span>行数 / 借贷合计</span>
                <strong>
                  {detail.batch.row_count} 行 · 借 {centsText(detail.batch.total_debit_cents)} / 贷{' '}
                  {centsText(detail.batch.total_credit_cents)}
                </strong>
              </div>
              <div>
                <span>申请编号</span>
                <strong className="tp-mono">{detail.batch.idempotency_key}</strong>
              </div>
              <div>
                <span>导出时使用的主账</span>
                <strong>{detail.batch.authority_label}</strong>
              </div>
              <div>
                <span>最近更新</span>
                <strong>
                  {detail.batch.updated_by_name ?? detail.batch.updated_by} ·{' '}
                  {poolTimeText(detail.batch.updated_at)}
                </strong>
              </div>
            </div>
            <p className="tp-hint">{detail.batch.posting_boundary}</p>
            {detail.batch.note ? <p className="tp-hint">备注：{detail.batch.note}</p> : null}
            <h4>版本历史（不可变快照）</h4>
            <div className="lw-table-wrap">
              <table className="lw-table">
                <thead>
                  <tr>
                    <th>版本</th>
                    <th>内容指纹</th>
                    <th>行数</th>
                    <th>借方合计</th>
                    <th>贷方合计</th>
                    <th>原因</th>
                    <th>创建时间</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.versions.map((version) => (
                    <tr key={version.id}>
                      <td>
                        {(canExport || receiving) && detail.content_available ? (
                          <button
                            type="button"
                            disabled={detailLoading || rebuildBusy || busy}
                            onClick={() => void downloadVersion(detail, version)}
                          >
                            下载 CSV v{version.version}
                          </button>
                        ) : (
                          <>v{version.version}</>
                        )}
                      </td>
                      <td title={version.content_sha256}>{shortHash(version.content_sha256)}</td>
                      <td>{version.row_count}</td>
                      <td>{centsText(version.total_debit_cents)}</td>
                      <td>{centsText(version.total_credit_cents)}</td>
                      <td>{version.reason || '—'}</td>
                      <td>{poolTimeText(version.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="lw-section">
            <div className="lw-section-head">
              <h3>
                导出文件 v{detail.content.version}（{detail.content.filename}）
              </h3>
              <span className="tp-hint">静态标准格式快照 · 不代表 T+ 已入账</span>
            </div>
            {detail.content.content !== null && detail.content_available !== false ? (
              <pre className="tp-pre" aria-label="导出文件内容">
                {detail.content.content}
              </pre>
            ) : (
              <p className="tp-hint" role="status">
                {detail.content_restricted_reason ||
                  '当前账号无权读取导出文件正文；仅可查看批次元数据。'}
              </p>
            )}
            {detail.voucher_trace?.length ? (
              <VoucherTrace
                key={detail.batch.id + ':' + detail.items_version}
                rows={detail.voucher_trace}
              />
            ) : null}
            <h4>明细项（v{detail.items_version}，供逐项回执核对）</h4>
            {detail.items.length === 0 && detail.content_available === false ? (
              <p className="tp-hint">逐项明细仅对具备导出权限的成员开放。</p>
            ) : null}
            <div className="lw-table-wrap">
              <table className="lw-table">
                <thead>
                  <tr>
                    <th>对象键</th>
                    <th>类型</th>
                    <th>借方分值</th>
                    <th>贷方分值</th>
                    <th>余额分值</th>
                    <th>内容指纹</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.items.map((item) => (
                    <tr key={item.id}>
                      <td className="tp-mono">{item.item_key}</td>
                      <td>{item.kind}</td>
                      <td>{centsText(item.debit_cents)}</td>
                      <td>{centsText(item.credit_cents)}</td>
                      <td>{centsText(item.amount_cents, true)}</td>
                      <td title={item.content_hash}>{shortHash(item.content_hash)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="lw-section">
            <div className="lw-section-head">
              <h3>重建新版本（同内容重试不重复）</h3>
            </div>
            {detail.batch.status === 'receipt_matched' ? (
              <p className="tp-hint">
                已回执逐项匹配的批次不能重建；如账簿确有变化请新建导出批次。
              </p>
            ) : (
              <>
                <p className="tp-hint">
                  若账簿数据变化，可显式重建生成新版本（历史版本与回执保留）；内容相同则返回原版本、不重复建行；不自动重推差异。
                </p>
                {rebuildError ? (
                  <div className="dw-alert" role="alert">
                    {rebuildError}
                  </div>
                ) : null}
                <div className="lw-form">
                  <label className="dw-field">
                    <span>重建原因（≥2 字，写入新版本）</span>
                    <input
                      aria-label="重建原因"
                      value={rebuildReason}
                      disabled={!canExport || rebuildBusy}
                      onChange={(event) => setRebuildReason(event.target.value)}
                    />
                  </label>
                  <div className="lw-actions">
                    <button
                      type="button"
                      disabled={!canExport || rebuildBusy}
                      onClick={() => void rebuildBatch()}
                    >
                      {rebuildBusy
                        ? '重建中…'
                        : `重建批次（当前 v${detail.batch.current_version}）`}
                    </button>
                  </div>
                </div>
              </>
            )}
            <h4>回执概览</h4>
            {detail.receipts.length === 0 ? (
              <p className="dw-empty">尚未登记 T+ 回执；请到「回执登记」登记并逐分核对。</p>
            ) : (
              <div className="lw-table-wrap">
                <table className="lw-table">
                  <thead>
                    <tr>
                      <th>对应版本</th>
                      <th>回执引用</th>
                      <th>回执结果</th>
                      <th>一致 / 差异</th>
                      <th>登记时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.receipts.map((receipt) => (
                      <tr key={receipt.id}>
                        <td>v{receipt.batch_version}</td>
                        <td>{receipt.receipt_ref}</td>
                        <td>
                          <Tag tone={receipt.result_status === 'matched' ? 'ok' : 'danger'}>
                            {receipt.result_status_label}
                          </Tag>
                        </td>
                        <td>
                          {receipt.matched_count} / {receipt.diff_count}
                        </td>
                        <td>{poolTimeText(receipt.received_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      ) : null}
    </>
  );
}

function ReceiptItemsTable({
  labels,
  items,
  session,
  book,
}: {
  items: TplusReceiptItem[];
  labels: ReadonlyMap<string, string>;
  session: Session;
  book: PoolBook;
}) {
  if (items.length === 0) return <p className="dw-empty">无逐项明细。</p>;
  return (
    <div className="lw-table-wrap">
      <table className="lw-table">
        <thead>
          <tr>
            <th>凭证或科目</th>
            <th>回执结果</th>
            <th>外部引用</th>
            <th>申报借方</th>
            <th>申报贷方</th>
            <th>申报期末余额</th>
            <th>回执状态</th>
            <th>异常清单</th>
            <th>说明</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.id} className={item.result === 'matched' ? undefined : 'tp-row-diff'}>
              <td>
                <details>
                  <summary>
                    {labels.get(item.batch_version + ':' + item.item_key) ||
                      shortHash(item.item_key)}
                  </summary>
                  <code>{item.item_key}</code>
                </details>
              </td>
              <td>
                <Tag tone={tplusDiffTone(item.result)}>
                  {item.result_label || tplusReceiptResultLabels[item.result] || item.result}
                </Tag>
              </td>
              <td>{item.external_ref || '—'}</td>
              <td>{item.reported_debit ?? '—'}</td>
              <td>{item.reported_credit ?? '—'}</td>
              <td>{item.reported_closing ?? '—'}</td>
              <td>{item.receipt_status || '—'}</td>
              <td>
                {item.exception_item_id ? (
                  <>
                    {item.exception_status_label ?? item.exception_status ?? '已入池'}{' '}
                    <PoolItemLink session={session} itemId={item.exception_item_id} book={book} />
                  </>
                ) : (
                  '—'
                )}
              </td>
              <td>{item.note || '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ReceiptSummary({
  labels,
  receipt,
  session,
  book,
}: {
  receipt: TplusReceipt;
  labels: ReadonlyMap<string, string>;
  session: Session;
  book: PoolBook;
}) {
  return (
    <div className="tp-receipt">
      <div className="tp-receipt-head">
        <strong>{receipt.receipt_ref}</strong>
        <span>人工登记 · 未与 T+ 直连验证</span>
        <Tag tone={receipt.result_status === 'matched' ? 'ok' : 'danger'}>
          {receipt.result_status_label}
        </Tag>
        <span className="tp-hint">
          版本 v{receipt.batch_version} · 一致 {receipt.matched_count} / 差异 {receipt.diff_count} /
          共 {receipt.item_count} 项 · {receipt.received_by_name ?? receipt.received_by} ·{' '}
          {poolTimeText(receipt.received_at)} · 回执指纹 {shortHash(receipt.receipt_sha256)}
        </span>
      </div>
      {receipt.note ? <p className="tp-hint">备注：{receipt.note}</p> : null}
      <ReceiptItemsTable
        labels={labels}
        session={session}
        book={book}
        items={receipt.items ?? []}
      />
    </div>
  );
}

function ReceiptsPanel({
  target,
  archive,
  session,
  book,
  canExport: full,
  exportBlockedReason,
  refreshKey,
  onRefresh,
}: {
  session: Session;
  book: BookChoice;
  archive: boolean;
  target: TplusTarget | null;
  canExport: boolean;
  exportBlockedReason?: string | null;
  refreshKey: number;
  onRefresh: () => void;
}) {
  const [data, setData] = useState<TplusBatchesResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [detail, setDetail] = useState<TplusBatchDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [receiptRef, setReceiptRef] = useState('');
  const [content, setContent] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [submitError, setSubmitError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    api<TplusBatchesResponse>(
      `/tplus/export-batches?${tplusQuery({ book_id: book.id, limit: 100 })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((result) => setData(result))
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, book.id, refreshKey]);

  const current = useRef(0);
  useEffect(
    () => () => {
      current.current++;
    },
    [],
  );
  const canExport =
    full ||
    (archive &&
      detail?.batch.id === selectedId &&
      detail.content_available &&
      detail.batch.idempotency_key.startsWith('handoff:'));
  const loadDetail = useCallback(
    async (id: string, expectedVersion?: number) => {
      const ticket = ++current.current;
      setNotice('');
      setNote('');
      setDetail(null);
      setSelectedId(id);
      setDetailLoading(true);
      setDetailError('');
      setSubmitError('');
      try {
        const result = await api<TplusBatchDetail>(
          `/tplus/export-batches/${encodeURIComponent(id)}`,
          session,
          { force: true },
        );
        if (ticket !== current.current) return;
        if (
          result.batch.book_id !== book.id ||
          result.batch.id !== id ||
          result.batch.period !== book.period ||
          result.batch.company_id !== book.company_id ||
          (expectedVersion !== undefined && result.batch.current_version !== expectedVersion)
        ) {
          setDetailError('导出批次或版本已变化，请返回重新核查。');
          setSelectedId('');
          return;
        }
        setDetail(result);
        setContent('');
        setReceiptRef('');
      } catch (failure: unknown) {
        if (ticket === current.current) setDetailError(errorMessage(failure));
      } finally {
        if (ticket === current.current) setDetailLoading(false);
      }
    },
    [session, book.id, book.company_id, book.period],
  );

  useEffect(() => {
    if (target?.id) void loadDetail(target.id, target.version);
  }, [target, loadDetail]);

  async function downloadRejected() {
    if (!detail || busy || !canExport) return;
    const ticket = current.current;
    setBusy(true);
    setSubmitError('');
    try {
      const result = await api<{ content: string; filename: string; version: number }>(
        '/tplus/export-batches/' +
          encodeURIComponent(detail.batch.id) +
          '/rejected?version=' +
          detail.batch.version,
        session,
        { force: true },
      );
      if (ticket === current.current && result.version === detail.batch.version)
        downloadCsv(result.content, result.filename);
    } catch (e) {
      setDetail(null);
      setSelectedId('');
      setDetailError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const submitReceipt = async () => {
    if (!detail || !canExport) return;
    const errors = receiptSubmitErrors(receiptRef, content);
    if (errors.length > 0) {
      setSubmitError(errors.join(' '));
      setNotice('');
      return;
    }
    setBusy(true);
    setSubmitError('');
    setNotice('');
    try {
      const result = await api<TplusReceiptSubmitResponse>(
        `/tplus/export-batches/${encodeURIComponent(detail.batch.id)}/receipts`,
        session,
        {
          method: 'POST',
          body: { receipt_ref: receiptRef.trim(), content, note: note.trim() },
        },
      );
      const receipt = result.receipt;
      setNotice(
        result.idempotent_replay
          ? `该回执已登记，未重复写入（一致 ${receipt.matched_count} 项 / 差异 ${receipt.diff_count} 项）。`
          : receipt.diff_count > 0
            ? `回执已登记：一致 ${receipt.matched_count} 项，差异 ${receipt.diff_count} 项已进入异常清单，不自动重推；请到异常清单人工核对处理。`
            : `回执已登记：全部 ${receipt.item_count} 项逐分一致，批次状态「${result.batch.status_label}」。`,
      );
      setReceiptRef('');
      setContent('');
      setNote('');
      const updated = await api<TplusBatchDetail>(
        `/tplus/export-batches/${encodeURIComponent(detail.batch.id)}`,
        session,
        { force: true },
      );
      setDetail(updated);
      setData(
        (prior) =>
          prior && {
            ...prior,
            batches: prior.batches.map((batch) =>
              batch.id === updated.batch.id ? updated.batch : batch,
            ),
          },
      );
      onRefresh();
    } catch (failure: unknown) {
      setSubmitError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const batches = data?.batches ?? [];
  const labels = new Map(
    detail?.items.map(
      (item) =>
        [
          item.batch_version + ':' + item.item_key,
          item.kind === 'account'
            ? `${String(item.payload.code)} ${String(item.payload.name)}`
            : `${String(item.payload.voucher_type)}-${String(item.payload.voucher_no)}`,
        ] as const,
    ),
  );

  return (
    <>
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>选择导出批次</h3>
          <Tag tone={canExport ? 'ok' : 'muted'}>
            {archive ? '档案岗 · 仅交接批次' : canExport ? '可登记回执（复核权限）' : '只读'}
          </Tag>
        </div>
        {error ? (
          <div className="dw-alert" role="alert">
            {error}
          </div>
        ) : null}
        {loading && !data ? <p className="dw-empty">正在加载导出批次…</p> : null}
        {!loading && data && batches.length === 0 ? (
          <p className="dw-empty">尚无导出批次，请先到「导出批次」创建并导出标准文件。</p>
        ) : null}
        {batches.length > 0 ? (
          <div className="lw-filters">
            <label className="dw-field">
              <span>导出批次</span>
              <select
                aria-label="选择导出批次"
                disabled={busy}
                value={selectedId}
                onChange={(event) => {
                  const id = event.target.value;
                  if (id) void loadDetail(id);
                  else {
                    current.current++;
                    setDetailLoading(false);
                    setSelectedId('');
                    setDetail(null);
                  }
                }}
              >
                <option value="">请选择导出批次</option>
                {detail && !batches.some((item) => item.id === detail.batch.id) && (
                  <option value={detail.batch.id}>
                    调查批次 · {detail.batch.period} · v{detail.batch.current_version}
                  </option>
                )}
                {batches.map((batch) => (
                  <option key={batch.id} value={batch.id}>
                    {batch.dataset_label} · {batch.period} · v{batch.current_version} ·{' '}
                    {tplusBatchStatusLabels[batch.status] ?? batch.status} · {batch.idempotency_key}
                  </option>
                ))}
              </select>
            </label>
          </div>
        ) : null}
      </div>

      {detailError ? (
        <div className="dw-alert" role="alert">
          {detailError}
        </div>
      ) : null}
      {detailLoading ? <p className="dw-empty">正在加载批次详情…</p> : null}
      {detail ? (
        <>
          <div className="lw-section">
            <div className="lw-section-head">
              <h3>
                登记 T+ 回执 · {detail.batch.dataset_label} · v{detail.batch.current_version}
              </h3>
              <Tag tone={tplusBatchTone(detail.batch.status)}>{detail.batch.status_label}</Tag>
            </div>
            <div className="tp-summary">
              <div>
                <span>匹配版本</span>
                <strong>v{detail.batch.current_version}</strong>
              </div>
              <div>
                <span>内容指纹</span>
                <strong className="tp-mono" title={detail.batch.content_sha256}>
                  {shortHash(detail.batch.content_sha256)}
                </strong>
              </div>
              <div>
                <span>导出明细项</span>
                <strong>
                  {detail.content_available ? detail.items.length + ' 项' : '仅可查看批次状态'}
                </strong>
              </div>
              <div>
                <span>主账设置</span>
                <strong>{detail.ledger_authority.authority_label}</strong>
              </div>
            </div>
            {!canExport ? (
              <p className="tp-hint">{tplusExportBlockedHint(exportBlockedReason)}</p>
            ) : null}
            {detail.batch.dataset === 'vouchers' && detail.content_available && (
              <section aria-label="凭证交接进度" className="tp-handoff">
                <div className="lw-section-head">
                  <h4>凭证交接进度</h4>
                  <strong>
                    回执登记已记账 {detail.items.filter((i) => i.stage === 'posted').length} /{' '}
                    {detail.items.length} 张
                  </strong>
                </div>
                <p>成功仅表示已接收。请按 T+ 实际记账结果补交回执。</p>
                <ul>
                  {detail.items.map((item) => (
                    <li key={item.item_key}>
                      <span>
                        {String(item.payload.voucher_type)}-{String(item.payload.voucher_no)}{' '}
                        <small>借贷各 {centsText(item.debit_cents)} 元</small>
                      </span>
                      <span>外部凭证号 {item.external_ref || '待核对'}</span>
                      <strong data-stage={item.stage}>
                        {
                          {
                            exported: '已导出',
                            accepted: '已接收',
                            posted: '已记账',
                            rejected: '被拒收',
                            unknown: '结果待核实',
                          }[item.stage ?? 'unknown']
                        }
                      </strong>
                    </li>
                  ))}
                </ul>
                {canExport && detail.items.some((i) => i.stage === 'rejected') && (
                  <button type="button" disabled={busy} onClick={() => void downloadRejected()}>
                    仅下载拒收凭证
                  </button>
                )}
              </section>
            )}
            <details>
              <summary>查看回执格式与核对说明</summary>
              <p className="tp-hint">
                回执 CSV
                凭证成功行须有唯一外部凭证号。同版已匹配行自动沿用，可仅补交拒收行。结果未知请先人工查证。
                标准表头：批次编号,批次版本,内容指纹,对象键,外部引用,借方金额,贷方金额,期末余额,回执状态,回执说明。
                回执须与所选批次当前版本、内容指纹一致；凭证文件核对借方/贷方金额，余额表核对期末余额，逐分比较；
                格式错误整单拒绝，差异入异常清单但不自动重推、不自动调账，回执只登记 T+
                已处理结果，不代表本系统重新入账。凭证状态可填已接收、已记账或失败。
              </p>
            </details>
            <p className="tp-hint">
              上传或粘贴均按人工登记留痕，未与 T+
              直连验证。请填写实际回执中的外部引用、金额和处理结果。
            </p>
            <label className="dw-field">
              选择回执文件（UTF-8 CSV）
              <input
                aria-label="选择回执文件"
                type="file"
                accept=".csv"
                disabled={!canExport || busy}
                onChange={async (event) => {
                  const f = event.currentTarget.files?.[0];
                  event.currentTarget.value = '';
                  if (!f) return;
                  setBusy(true);
                  setContent('');
                  setSubmitError('');
                  try {
                    if (!f.size || f.size > 2000000)
                      throw new Error('请选择不超过 2 MB 的回执文件');
                    setContent(
                      new TextDecoder('utf-8', { fatal: true }).decode(await f.arrayBuffer()),
                    );
                  } catch {
                    setSubmitError('读取失败，请选择不超过 2 MB 的 UTF-8 CSV 文件。');
                  } finally {
                    setBusy(false);
                  }
                }}
              />
            </label>
            {submitError ? (
              <div className="dw-alert" role="alert">
                {submitError}
              </div>
            ) : null}
            <div className="lw-form">
              <div className="lw-form-grid">
                <label className="dw-field">
                  <span>回执引用（≥2 字，如 T+ 回执单号）</span>
                  <input
                    aria-label="回执引用"
                    value={receiptRef}
                    disabled={!canExport || busy}
                    placeholder="T+ 回执单号或文件名"
                    onChange={(event) => setReceiptRef(event.target.value)}
                  />
                </label>
                <label className="dw-field">
                  <span>回执备注（选填，≤500 字）</span>
                  <input
                    aria-label="回执备注"
                    value={note}
                    disabled={!canExport || busy}
                    onChange={(event) => setNote(event.target.value)}
                  />
                </label>
              </div>
              <label className="dw-field">
                <span>T+ 回执 CSV 内容（含表头行；须按 T+ 实际逐项回执填写）</span>
                <textarea
                  aria-label="回执 CSV 内容"
                  rows={9}
                  value={content}
                  disabled={!canExport || busy}
                  onChange={(event) => setContent(event.target.value)}
                />
              </label>
              <div className="lw-actions">
                <button
                  type="button"
                  disabled={!canExport || busy}
                  onClick={() => setContent(buildReceiptTemplate(detail.batch, detail.items))}
                >
                  填入空白回执模板
                </button>
                <button
                  type="button"
                  disabled={!canExport || busy}
                  onClick={() => void submitReceipt()}
                >
                  {busy ? '提交中…' : '提交回执（逐分核对）'}
                </button>
              </div>
            </div>
          </div>

          <div className="lw-section">
            <div className="lw-section-head">
              <h3>回执与逐项结果</h3>
              <span className="tp-hint">
                差异项进入异常清单后需人工核对；本工作台不自动重试、不自动重推
              </span>
            </div>
            {detail.receipts.length === 0 ? (
              <p className="dw-empty">该批次尚未登记回执。</p>
            ) : (
              detail.receipts.map((receipt) => (
                <ReceiptSummary
                  labels={labels}
                  session={session}
                  book={book}
                  key={receipt.id}
                  receipt={receipt}
                />
              ))
            )}
          </div>
        </>
      ) : null}
    </>
  );
}

function DeactivationGateView({ gate }: { gate?: DeactivationGate }) {
  if (!gate) {
    return <p className="dw-empty">暂无停用 T+ 记账门数据（D5 双轨对账尚未就绪）。</p>;
  }
  return (
    <>
      <div className="lw-table-wrap">
        <table className="lw-table">
          <thead>
            <tr>
              <th>检查项</th>
              <th>结果</th>
              <th>数量</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            {gate.items.map((item) => (
              <tr key={item.code}>
                <td>{item.label}</td>
                <td>
                  <Tag tone={item.ok ? 'ok' : 'danger'}>{item.ok ? '通过' : '阻断'}</Tag>
                </td>
                <td>{item.count}</td>
                <td>{item.hint}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="tp-hint">{gate.note}</p>
      {gate.stale_recon && gate.stale_recon.length > 0 ? (
        <>
          <p className="tp-hint">
            以下月度对账在签认后来源发生变化（我方账簿补记/冲销、期初修订或 T+
            来源版本更新），历史签认保留但不再作为门禁依据，须重新对账并独立签认：
          </p>
          <div className="lw-table-wrap">
            <table className="lw-table">
              <thead>
                <tr>
                  <th>已过期对账任务</th>
                  <th>过期原因</th>
                  <th>可办理动作</th>
                </tr>
              </thead>
              <tbody>
                {gate.stale_recon.map((issue) => (
                  <tr key={`${issue.task_id}-${issue.run_id ?? ''}`}>
                    <td>{issue.scope_key}</td>
                    <td>{(issue.reasons ?? []).map((reason) => reason.label).join('；') || '—'}</td>
                    <td>
                      {issue.action_label ?? '重新对账'}（任务 ID {issue.task_id}）
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : null}
      {gate.books.length > 0 ? (
        <div className="lw-table-wrap">
          <table className="lw-table">
            <thead>
              <tr>
                <th>账套</th>
                <th>门禁</th>
                <th>月度对账任务</th>
                <th>已签认月度</th>
                <th>任务总数</th>
              </tr>
            </thead>
            <tbody>
              {gate.books.map((item) => (
                <tr key={item.book_id}>
                  <td>{item.book_name}</td>
                  <td>
                    <Tag tone={item.ok ? 'ok' : 'danger'}>{item.ok ? '通过' : '阻断'}</Tag>
                  </td>
                  <td>{item.monthly_task_count}</td>
                  <td>{item.signed_monthly_count}</td>
                  <td>{item.task_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </>
  );
}

function ReconDifferenceTable({ differences }: { differences: ReconDifference[] }) {
  if (differences.length === 0) {
    return <p className="dw-empty">本次对账运行差异归零，无差异项。</p>;
  }
  return (
    <div className="lw-table-wrap">
      <table className="lw-table">
        <thead>
          <tr>
            <th>序号</th>
            <th>科目</th>
            <th>差异类别</th>
            <th>差异字段</th>
            <th>我方金额</th>
            <th>对方金额</th>
            <th>差额</th>
            <th>阻断</th>
            <th>说明</th>
            <th>追溯凭证</th>
          </tr>
        </thead>
        <tbody>
          {differences.map((diff) => (
            <tr key={diff.id}>
              <td>{diff.line_no}</td>
              <td>
                {diff.account_code}
                {diff.our_account_name ? ` ${diff.our_account_name}` : ''}
              </td>
              <td>{diff.category_label}</td>
              <td>{diff.field_label}</td>
              <td>{diff.our_cents === null ? '—' : centsText(diff.our_cents, true)}</td>
              <td>{diff.tplus_cents === null ? '—' : centsText(diff.tplus_cents, true)}</td>
              <td>
                <Tag tone={reconDiffTone(diff.blocking)}>{centsText(diff.diff_cents, true)}</Tag>
              </td>
              <td>{diff.blocking ? '是' : '否'}</td>
              <td>{diff.message}</td>
              <td>{diff.trace_summary || '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ReconPanel({
  target,
  session,
  book,
  canReview,
  refreshKey,
  onRefresh,
}: {
  session: Session;
  book: BookChoice;
  canReview: boolean;
  target: TplusTarget | null;
  refreshKey: number;
  onRefresh: () => void;
}) {
  const [overview, setOverview] = useState<ReconOverview | null>(null);
  const [overviewError, setOverviewError] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [detail, setDetail] = useState<ReconTaskDetail | null>(null);
  const [detailError, setDetailError] = useState('');
  const [notice, setNotice] = useState('');
  const [actionError, setActionError] = useState('');
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [frequency, setFrequency] = useState<ReconFrequency>('monthly');
  const [scopeDate, setScopeDate] = useState(`${book.period}-01`);
  const [sourceType, setSourceType] = useState<ReconSourceType>('tplus_report');
  const [taskNote, setTaskNote] = useState('');
  const [runKey, setRunKey] = useState(() => newReconIdempotencyKey());
  const [sourceName, setSourceName] = useState('');
  const [sourceContent, setSourceContent] = useState('');
  const [runNote, setRunNote] = useState('');
  const [signNote, setSignNote] = useState('');
  const [signConfirmed, setSignConfirmed] = useState(false);
  const runFormRef = useRef<HTMLDivElement | null>(null);
  const [pin, setPin] = useState(target);

  useEffect(() => {
    const controller = new AbortController();
    setOverviewError('');
    api<ReconOverview>(`/tplus-recon/overview?${tplusQuery({ book_id: book.id })}`, session, {
      signal: controller.signal,
      force: true,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        if (
          data.book_id !== book.id ||
          data.company_id !== book.company_id ||
          data.period !== book.period
        ) {
          setOverviewError('对账任务与当前单位、账套或期间不符。');
          setOverview(null);
          setSelectedId('');
          return;
        }
        setOverview(data);
        if (pin) {
          const task =
            pin.id &&
            data.tasks.find(
              (item) =>
                item.latest_run_id === pin.id &&
                item.source_type === 'tplus_report' &&
                item.book_id === book.id &&
                item.company_id === book.company_id &&
                item.period === book.period,
            );
          setSelectedId(task ? task.id : '');
          if (pin.id && !task) setOverviewError('原报表对账结果已变化或不可见，请返回重新核查。');
          return;
        }
        setSelectedId((current) => {
          if (current && data.tasks.some((task) => task.id === current)) return current;
          return data.tasks[0]?.id ?? '';
        });
      })
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setOverviewError(errorMessage(failure));
      });
    return () => controller.abort();
  }, [session, book.id, book.company_id, book.period, refreshKey, pin]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    const controller = new AbortController();
    setDetailError('');
    setDetail(null);
    api<ReconTaskDetail>(`/tplus-recon/tasks/${encodeURIComponent(selectedId)}`, session, {
      signal: controller.signal,
      force: true,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        if (
          data.id !== selectedId ||
          data.book_id !== book.id ||
          data.company_id !== book.company_id ||
          data.period !== book.period ||
          (pin &&
            (data.source_type !== 'tplus_report' ||
              !data.latest_run ||
              data.latest_run.id !== pin.id ||
              data.latest_run.version_no !== pin.version))
        ) {
          setDetailError('原报表对账结果已变化，请返回重新核查。');
          return;
        }
        setDetail(data);
      })
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setDetailError(errorMessage(failure));
      });
    return () => controller.abort();
  }, [session, selectedId, refreshKey, book.id, book.company_id, book.period, pin]);

  useEffect(() => {
    setRunKey(newReconIdempotencyKey());
    setSourceName('');
    setSourceContent('');
    setRunNote('');
    setSignNote('');
    setSignConfirmed(false);
    setNotice('');
    setActionError('');
  }, [selectedId]);

  const createTask = async () => {
    const errors = reconTaskErrors(frequency, scopeDate, sourceType);
    if (errors.length > 0) {
      setActionError(errors.join(' '));
      setNotice('');
      return;
    }
    setBusy(true);
    setActionError('');
    setNotice('');
    try {
      const created = await api<ReconTaskCreateResponse>('/tplus-recon/tasks', session, {
        method: 'POST',
        body: {
          book_id: book.id,
          frequency,
          scope_date: frequency === 'daily' ? scopeDate.trim() : null,
          source_type: sourceType,
          note: taskNote.trim(),
        },
      });
      setNotice(
        `已创建对账任务（${created.scope_label} · ${created.frequency_label} · ${created.source_label}），可录入 T+ 报表或读取冻结期初快照生成对账运行。`,
      );
      setTaskNote('');
      setPin(null);
      setSelectedId(created.id);
      onRefresh();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const createRun = async () => {
    if (!detail) return;
    const errors = reconRunErrors(runKey);
    if (detail.source_type === 'tplus_report' && sourceContent.trim().length < 10) {
      errors.push('请粘贴 T+ 报表 CSV 内容（标准表头与至少一行科目数据）。');
    }
    if (errors.length > 0) {
      setActionError(errors.join(' '));
      setNotice('');
      return;
    }
    setBusy(true);
    setActionError('');
    setNotice('');
    try {
      const run = await api<ReconRun>(
        `/tplus-recon/tasks/${encodeURIComponent(detail.id)}/runs`,
        session,
        {
          method: 'POST',
          body: {
            idempotency_key: runKey.trim(),
            expected_version: detail.version,
            source_name: sourceName.trim(),
            source_content: detail.source_type === 'tplus_report' ? sourceContent : null,
            note: runNote.trim(),
          },
        },
      );
      setNotice(
        run.diff_count === 0
          ? `对账运行 v${run.version_no} 已完成：差异归零（${run.matched_count} 个科目逐分一致）${run.idempotent_replay ? '，已沿用原版本' : ''}。差异归零后方可由独立复核人签认。`
          : `对账运行 v${run.version_no} 已完成：发现 ${run.diff_count} 项差异（阻断 ${run.blocking_diff_count} 项），差异不自动抹平、不自动调账，请查看差异清单并下载差异报告追溯凭证。`,
      );
      setRunKey(newReconIdempotencyKey());
      setRunNote('');
      setSourceContent('');
      setPin(null);
      onRefresh();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const submitSignoff = async () => {
    if (!detail || !detail.latest_run) return;
    const errors = reconSignoffErrors(signNote, signConfirmed);
    if (errors.length > 0) {
      setActionError(errors.join(' '));
      setNotice('');
      return;
    }
    setBusy(true);
    setActionError('');
    setNotice('');
    try {
      const result = await api<ReconSignoffResponse>(
        `/tplus-recon/runs/${encodeURIComponent(detail.latest_run.id)}/signoff`,
        session,
        {
          method: 'POST',
          body: {
            expected_version: detail.version,
            note: signNote.trim(),
            confirmed: signConfirmed,
          },
        },
      );
      setNotice(
        `已独立签认对账运行（签认指纹 ${shortHash(result.signoff.signature_sha256)}）。差异归零且独立签认后，方可停用 T+ 记账（切回本系统账簿）。`,
      );
      setSignNote('');
      setSignConfirmed(false);
      onRefresh();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const downloadDifferences = async (run: ReconRun) => {
    setDownloading(true);
    setActionError('');
    try {
      const blob = await apiBlob(
        `/tplus-recon/runs/${encodeURIComponent(run.id)}/differences.csv`,
        session,
      );
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `tplus-recon-differences-${run.scope_key}-v${run.version_no}.csv`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice('已下载差异报告 CSV（UTF-8 BOM，含逐项差异分类与追溯凭证）。');
    } catch (failure: unknown) {
      if (!isAbort(failure)) setActionError(errorMessage(failure));
    } finally {
      setDownloading(false);
    }
  };

  const latestRun = detail?.latest_run ?? null;
  const freshness = detail?.freshness ?? null;
  const staleInfo = freshness && !freshness.fresh ? freshness : null;
  const currentSignoff = latestRun?.signoff ?? null;
  const signedLatest = Boolean(
    detail && latestRun && detail.signed_run_id === latestRun.id && currentSignoff,
  );
  const historicalSignoff =
    detail && detail.signoff && detail.signoff.run_id !== latestRun?.id ? detail.signoff : null;
  const historicalSignoffVersion = historicalSignoff
    ? detail?.runs.find((run) => run.id === historicalSignoff.run_id)?.version_no
    : undefined;
  const focusRerun = () => {
    setRunKey(newReconIdempotencyKey());
    setActionError('');
    setNotice('已定位到重新对账入口：请重新运行对账，差异归零后再由独立复核人重新签认。');
    runFormRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };
  const canSignLatest = Boolean(
    detail &&
    latestRun &&
    canReview &&
    !staleInfo &&
    latestRun.diff_count === 0 &&
    latestRun.status === 'balanced' &&
    !currentSignoff &&
    !signedLatest &&
    latestRun.created_by !== session.user_id,
  );
  const selfCreated = latestRun?.created_by === session.user_id;

  return (
    <>
      <p className="tp-hint">{reconBoundaryNote}</p>
      <p className="tp-hint">{reconSignIndependenceNote}</p>
      {overviewError ? (
        <div className="dw-alert" role="alert">
          {overviewError}
        </div>
      ) : null}
      {actionError ? (
        <div className="dw-alert" role="alert">
          {actionError}
        </div>
      ) : null}
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}
      {!overview ? (
        <p className="dw-empty">{overviewError ? '' : '正在加载双轨对账数据…'}</p>
      ) : (
        <>
          <div className="lw-section">
            <div className="lw-section-head">
              <h3>双轨对账概览</h3>
              <Tag tone={overview.unresolved_diff_tasks === 0 ? 'ok' : 'danger'}>
                {overview.unresolved_diff_tasks === 0 ? '无未归零差异任务' : '存在未归零差异'}
              </Tag>
            </div>
            <div className="tp-summary">
              <div>
                <span>对账任务</span>
                <strong>{overview.counts.total}</strong>
              </div>
              <div>
                <span>待对账</span>
                <strong>{overview.counts.pending}</strong>
              </div>
              <div>
                <span>差异存在</span>
                <strong>{overview.counts.diff}</strong>
              </div>
              <div>
                <span>差异归零待签认</span>
                <strong>{overview.counts.balanced}</strong>
              </div>
              <div>
                <span>已签认</span>
                <strong>{overview.counts.signed}</strong>
              </div>
            </div>
            <p className="tp-hint">
              差异未归零或未独立签认前，停用 T+
              记账（切回本系统账簿）会被服务端拒绝；对账只读，不写凭证、不调整余额。
            </p>
            <div className="lw-section-head">
              <h3>停用 T+ 记账门</h3>
              <Tag tone={overview.deactivation_gate.ok ? 'ok' : 'danger'}>
                {overview.deactivation_gate.ok ? '差异归零且已签认' : '阻断停用 T+'}
              </Tag>
            </div>
            <DeactivationGateView gate={overview.deactivation_gate} />
          </div>

          <div className="lw-section">
            <div className="lw-section-head">
              <h3>创建对账任务</h3>
            </div>
            <div className="lw-form">
              <div className="lw-form-grid">
                <label className="dw-field">
                  <span>对账频率</span>
                  <select
                    aria-label="对账频率"
                    value={frequency}
                    disabled={busy}
                    onChange={(event) => setFrequency(event.target.value as ReconFrequency)}
                  >
                    {reconFrequencies.map((item) => (
                      <option key={item} value={item}>
                        {reconFrequencyLabels[item]}（{item}）
                      </option>
                    ))}
                  </select>
                </label>
                <label className="dw-field">
                  <span>核对日期（日核对必填 YYYY-MM-DD；月度对账按账套期间）</span>
                  <input
                    aria-label="核对日期"
                    value={scopeDate}
                    disabled={frequency !== 'daily' || busy}
                    placeholder="2026-10-31"
                    onChange={(event) => setScopeDate(event.target.value)}
                  />
                </label>
                <label className="dw-field">
                  <span>对账数据来源</span>
                  <select
                    aria-label="对账数据来源"
                    value={sourceType}
                    disabled={busy}
                    onChange={(event) => setSourceType(event.target.value as ReconSourceType)}
                  >
                    {reconSourceTypes.map((item) => (
                      <option key={item} value={item}>
                        {reconSourceTypeLabels[item]}（{item}）
                      </option>
                    ))}
                  </select>
                </label>
                <label className="dw-field">
                  <span>备注</span>
                  <input
                    aria-label="对账任务备注"
                    value={taskNote}
                    disabled={busy}
                    onChange={(event) => setTaskNote(event.target.value)}
                  />
                </label>
              </div>
              <div className="lw-actions">
                <button type="button" disabled={busy} onClick={() => void createTask()}>
                  {busy ? '处理中…' : '创建对账任务'}
                </button>
                <button type="button" disabled={busy} onClick={onRefresh}>
                  刷新
                </button>
              </div>
            </div>
          </div>

          <div className="lw-section">
            <div className="lw-section-head">
              <h3>对账任务列表</h3>
              <span className="tp-hint">差异报告可下载并逐项追溯凭证</span>
            </div>
            {overview.tasks.length === 0 ? (
              <p className="dw-empty">尚未创建对账任务。</p>
            ) : (
              <div className="lw-table-wrap">
                <table className="lw-table">
                  <thead>
                    <tr>
                      <th>核对范围</th>
                      <th>频率</th>
                      <th>来源</th>
                      <th>状态</th>
                      <th>最新差异</th>
                      <th>签认</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {overview.tasks.map((task: ReconTask) => (
                      <tr key={task.id}>
                        <td>{task.scope_label}</td>
                        <td>{task.frequency_label}</td>
                        <td>{task.source_label}</td>
                        <td>
                          <Tag tone={reconTaskTone(task.status)}>{task.status_label}</Tag>
                        </td>
                        <td>{task.latest_run_id ? task.latest_diff_count : '—'}</td>
                        <td>
                          {task.signed_at
                            ? `${task.signed_by_name ?? task.signed_by ?? '—'} · ${poolTimeText(task.signed_at)}`
                            : '未签认'}
                        </td>
                        <td>
                          <button
                            type="button"
                            aria-label={`查看对账任务 ${task.scope_label}`}
                            onClick={() => {
                              setPin(null);
                              setSelectedId(task.id);
                            }}
                          >
                            {selectedId === task.id ? '当前查看' : '查看'}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {detailError ? (
            <div className="dw-alert" role="alert">
              {detailError}
            </div>
          ) : null}
          {!detail ? (
            <p className="dw-empty">请选择或创建一个对账任务。</p>
          ) : (
            <>
              <div className="lw-section">
                <div className="lw-section-head">
                  <h3>对账任务详情</h3>
                  <Tag tone={reconTaskTone(detail.status)}>{detail.status_label}</Tag>
                </div>
                <div className="tp-summary">
                  <div>
                    <span>核对范围</span>
                    <strong>{detail.scope_label}</strong>
                  </div>
                  <div>
                    <span>来源</span>
                    <strong>{detail.source_label}</strong>
                  </div>
                  <div>
                    <span>任务版本</span>
                    <strong>v{detail.version}</strong>
                  </div>
                  <div>
                    <span>创建人</span>
                    <strong>{detail.created_by_name ?? detail.created_by}</strong>
                  </div>
                </div>
                {staleInfo ? (
                  <div className="dw-alert" role="alert">
                    <p>
                      对账结果已过期，不能签认或作为停用 T+ 记账的依据：
                      {staleInfo.reasons.map((reason) => reason.label).join('；')}。{staleInfo.note}
                    </p>
                    <div className="lw-actions">
                      <button type="button" onClick={focusRerun}>
                        {staleInfo.action_label || '重新对账'}（前往重新对账入口）
                      </button>
                    </div>
                  </div>
                ) : null}
              </div>

              <div className="lw-section" ref={runFormRef}>
                <div className="lw-section-head">
                  <h3>
                    {detail.source_type === 'tplus_report'
                      ? '录入 T+ 报表并运行对账'
                      : '读取冻结期初快照并运行对账'}
                  </h3>
                </div>
                <p className="tp-hint">
                  {detail.source_type === 'tplus_report'
                    ? `标准报表表头：${RECON_REPORT_HEADERS.join(',')}；金额最多两位小数，空值按 0，逐分比对。`
                    : '将读取最近冻结的 T+ 期初迁移批次版本（含冻结回执指纹）作为期初对照，无需粘贴报表。'}
                </p>
                {detail.source_type === 'tplus_report' ? (
                  <label className="dw-field">
                    <span>T+ 对账报表 CSV 内容</span>
                    <textarea
                      aria-label="T+ 对账报表内容"
                      rows={6}
                      value={sourceContent}
                      disabled={busy}
                      onChange={(event) => setSourceContent(event.target.value)}
                    />
                  </label>
                ) : null}
                <div className="lw-form">
                  <div className="lw-form-grid">
                    <label className="dw-field">
                      <span>对账申请编号（相同申请不重复生成版本）</span>
                      <input
                        aria-label="对账申请编号"
                        value={runKey}
                        disabled={busy}
                        onChange={(event) => setRunKey(event.target.value)}
                      />
                    </label>
                    <label className="dw-field">
                      <span>来源名称</span>
                      <input
                        aria-label="对账来源名称"
                        value={sourceName}
                        disabled={busy}
                        placeholder="例如：T+ 2026-10 科目余额表"
                        onChange={(event) => setSourceName(event.target.value)}
                      />
                    </label>
                    <label className="dw-field">
                      <span>备注</span>
                      <input
                        aria-label="对账运行备注"
                        value={runNote}
                        disabled={busy}
                        onChange={(event) => setRunNote(event.target.value)}
                      />
                    </label>
                  </div>
                  <div className="lw-actions">
                    {detail.source_type === 'tplus_report' ? (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setSourceContent(RECON_REPORT_SAMPLE)}
                      >
                        填入标准报表示例
                      </button>
                    ) : null}
                    <button type="button" disabled={busy} onClick={() => void createRun()}>
                      {busy ? '处理中…' : '运行对账（逐分比对）'}
                    </button>
                  </div>
                </div>
              </div>

              {latestRun ? (
                <div className="lw-section">
                  <div className="lw-section-head">
                    <h3>最新对账运行 v{latestRun.version_no}</h3>
                    <Tag tone={latestRun.diff_count === 0 ? 'ok' : 'danger'}>
                      {`${latestRun.status_label} · 差异 ${latestRun.diff_count}`}
                    </Tag>
                  </div>
                  <div className="tp-summary">
                    <div>
                      <span>核对科目</span>
                      <strong>
                        {latestRun.matched_count} / {latestRun.account_count}
                      </strong>
                    </div>
                    <div>
                      <span>阻断差异</span>
                      <strong>{latestRun.blocking_diff_count}</strong>
                    </div>
                    <div>
                      <span>我方期末合计</span>
                      <strong>{centsText(latestRun.our_totals.closing_cents, true)}</strong>
                    </div>
                    <div>
                      <span>T+ 期末合计</span>
                      <strong>{centsText(latestRun.tplus_totals.closing_cents, true)}</strong>
                    </div>
                    <div>
                      <span>运行指纹</span>
                      <strong className="tp-mono">{shortHash(latestRun.report_sha256)}</strong>
                    </div>
                    <div>
                      <span>冻结指纹</span>
                      <strong className="tp-mono">
                        {latestRun.freeze?.snapshot_fingerprint
                          ? shortHash(latestRun.freeze.snapshot_fingerprint)
                          : '无（历史记录，不补造）'}
                      </strong>
                    </div>
                  </div>
                  <p className="tp-hint">
                    {latestRun.freeze?.frozen
                      ? `已冻结来源范围 v${latestRun.freeze.freeze_version}（冻结时间 ${
                          latestRun.freeze.frozen_at
                            ? poolTimeText(latestRun.freeze.frozen_at)
                            : '—'
                        }；来源指纹 ${shortHash(latestRun.source_sha256)}）。签认与停用 T+
                        记账切换事务内会重查当前账簿、期初绑定与来源版本，过期将拒绝并给出可办理的重新对账入口；历史签认保留、不补造旧指纹。`
                      : '该运行缺少冻结来源范围指纹（旧记录不补造），不能作为签认或停用 T+ 记账的依据，请重新对账。'}
                  </p>
                  <p className="tp-hint">
                    对账只读：不写凭证、不调整余额、不自动抹平差异；差异项须回源核对凭证或期初原始数据。
                  </p>
                  <div className="lw-actions">
                    <button
                      type="button"
                      disabled={downloading}
                      onClick={() => void downloadDifferences(latestRun)}
                    >
                      {downloading ? '下载中…' : '下载差异报告 CSV（含追溯凭证）'}
                    </button>
                  </div>
                  <h3>差异分类清单</h3>
                  <ReconDifferenceTable differences={latestRun.differences ?? []} />
                </div>
              ) : (
                <div className="lw-section">
                  <p className="dw-empty">该任务尚未运行对账。</p>
                </div>
              )}

              <div className="lw-section">
                <div className="lw-section-head">
                  <h3>独立签认</h3>
                  <Tag tone={signedLatest ? 'ok' : 'pending'}>
                    {signedLatest ? '已签认' : '未签认'}
                  </Tag>
                </div>
                {historicalSignoff ? (
                  <p className="tp-hint">
                    历史签认保留（运行 v{historicalSignoffVersion ?? '?'}，签认人{' '}
                    {historicalSignoff.signed_by_name ?? historicalSignoff.signed_by}，签认指纹{' '}
                    {shortHash(historicalSignoff.signature_sha256)}）；最新对账运行须重新独立签认，
                    历史记录不可删除或补造。
                  </p>
                ) : null}
                {signedLatest && currentSignoff ? (
                  <div className="tp-summary">
                    <div>
                      <span>签认人</span>
                      <strong>{currentSignoff.signed_by_name ?? currentSignoff.signed_by}</strong>
                    </div>
                    <div>
                      <span>签认时间</span>
                      <strong>{poolTimeText(currentSignoff.signed_at)}</strong>
                    </div>
                    <div>
                      <span>签认说明</span>
                      <strong>{currentSignoff.note}</strong>
                    </div>
                    <div>
                      <span>签认指纹</span>
                      <strong className="tp-mono">
                        {shortHash(currentSignoff.signature_sha256)}
                      </strong>
                    </div>
                  </div>
                ) : (
                  <>
                    <p className="tp-hint">{reconSignIndependenceNote}</p>
                    {!latestRun ? (
                      <p className="dw-empty">尚无对账运行，不能签认。</p>
                    ) : latestRun.diff_count > 0 ? (
                      <p className="tp-hint">
                        存在差异的对账结果不能签认，须先完成差异核对并重新运行对账至差异归零。
                      </p>
                    ) : staleInfo ? (
                      <p className="tp-hint">
                        当前对账结果已过期（原因：{staleInfo.reasons[0]?.label ?? '来源变化'}
                        ），不能直接签认；请通过重新对账入口重新运行对账至差异归零后再由独立复核人签认。
                      </p>
                    ) : !canReview ? (
                      <p className="tp-hint">
                        当前账号无账套复核权限，不能签认；请由具备复核权限的独立复核人操作。
                      </p>
                    ) : selfCreated ? (
                      <p className="tp-hint">
                        本次对账运行的创建人即当前账号，须由独立复核人签认（禁止自签与伪造签认）。
                      </p>
                    ) : (
                      <div className="lw-form">
                        <label className="dw-field">
                          <span>签认说明（≥2 字，写入审计）</span>
                          <input
                            aria-label="签认说明"
                            value={signNote}
                            disabled={busy}
                            placeholder="例如：已逐项核对并确认 2026-10 双轨对账差异归零"
                            onChange={(event) => setSignNote(event.target.value)}
                          />
                        </label>
                        <label className="lw-check">
                          <input
                            type="checkbox"
                            aria-label="显式确认签认"
                            checked={signConfirmed}
                            disabled={busy}
                            onChange={(event) => setSignConfirmed(event.target.checked)}
                          />
                          我以独立复核人身份确认本次对账差异归零并签认（禁止伪造签认；签认后新运行须重新签认）
                        </label>
                        <div className="lw-actions">
                          <button
                            type="button"
                            disabled={!canSignLatest || busy}
                            onClick={() => void submitSignoff()}
                          >
                            {busy ? '提交中…' : '提交独立签认（写入审计）'}
                          </button>
                        </div>
                      </div>
                    )}
                  </>
                )}
              </div>

              {detail.runs.length > 0 ? (
                <div className="lw-section">
                  <div className="lw-section-head">
                    <h3>对账运行历史</h3>
                    <span className="tp-hint">运行版本不可篡改，签认绑定运行指纹</span>
                  </div>
                  <div className="lw-table-wrap">
                    <table className="lw-table">
                      <thead>
                        <tr>
                          <th>版本</th>
                          <th>状态</th>
                          <th>差异项</th>
                          <th>创建人</th>
                          <th>时间</th>
                          <th>签认</th>
                        </tr>
                      </thead>
                      <tbody>
                        {detail.runs.map((run) => (
                          <tr key={run.id}>
                            <td>v{run.version_no}</td>
                            <td>{run.status_label}</td>
                            <td>{run.diff_count}</td>
                            <td>{run.created_by_name ?? run.created_by}</td>
                            <td>{poolTimeText(run.created_at)}</td>
                            <td>{run.signoff ? '已签认' : '未签认'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ) : null}
            </>
          )}
        </>
      )}
    </>
  );
}
