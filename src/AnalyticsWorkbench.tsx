import { useEffect, useState } from 'react';
import { api, apiBlob, errorMessage } from './api';
import {
  analyticsAccrualStateLabels,
  analyticsAgingLabels,
  analyticsBookingStateLabels,
  analyticsCheckText,
  analyticsDimensionLabels,
  analyticsDimensions,
  analyticsMonthBounds,
  analyticsMoneyText,
  analyticsQuery,
  analyticsReadOnlyNotice,
  analyticsTabs,
  dailyCheckLabels,
  isAnalyticsDate,
  isAnalyticsPeriod,
  operatingCheckLabels,
  operatingDrilldownCheckLabels,
  operatingItemTypeLabels,
  reimbursementBasisLabels,
  reimbursementCategories,
  reimbursementCategoryLabels,
  reimbursementCheckLabels,
  reimbursementDuplicateSourceLabels,
  reimbursementRecordKindLabels,
  reimbursementTotalLabels,
  reimbursementTypeLabels,
  revenueCategoryLabels,
  revenueCheckLabels,
  revenueMeasureLabels,
  revenuePairKeys,
  revenuePairLabels,
  revenueStatusLabels,
  revenueTypeLabels,
  type AnalyticsDimension,
  type AnalyticsTab,
  type DailyResponse,
  type E2Invoice,
  type E2Record,
  type OperatingDrilldown,
  type OperatingItemBase,
  type OperatingOverview,
  type OperatingRow,
  type ReimbursementReconcile,
  type RevenueReconcile,
} from './analytics-types';
import type { Book, Session } from './types';
import './documents-workbench.css';
import './ledgers-workbench.css';
import './exception-pool.css';
import './analytics.css';
import { BusinessInvestigationPanel } from './BusinessInvestigationPanel';

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function bookTitle(book: Book): string {
  return `${book.company_name ? `${book.company_name} · ` : ''}${book.name} · ${book.period}`;
}

function Tag({
  tone,
  children,
}: {
  tone: 'ok' | 'danger' | 'pending' | 'muted';
  children: string;
}) {
  return <span className={`an-tag an-tag-${tone}`}>{children}</span>;
}

function YesNo({ value }: { value: boolean }) {
  return <span className={value ? 'an-yes' : 'an-no'}>{value ? '是' : '否'}</span>;
}

function CheckList({
  checks,
  labels,
}: {
  checks: Record<string, boolean>;
  labels: Record<string, string>;
}) {
  const entries = Object.entries(checks);
  if (entries.length === 0) return <p className="dw-empty">无核对项。</p>;
  return (
    <ul className="an-checks" aria-label="逐分核对">
      {entries.map(([key, ok]) => (
        <li key={key} className={ok ? 'an-check an-check-ok' : 'an-check an-check-fail'}>
          <span aria-hidden="true">{ok ? '✓' : '!'}</span> {labels[key] ?? key}：
          {analyticsCheckText(ok)}
        </li>
      ))}
    </ul>
  );
}

function PeriodHint({ period, asOf }: { period: string; asOf?: string }) {
  if (!isAnalyticsPeriod(period)) {
    return <p className="dw-empty">期间格式应为 YYYY-MM（例如 2026-10）。</p>;
  }
  if (asOf !== undefined && asOf !== '' && !isAnalyticsDate(asOf)) {
    return <p className="dw-empty">截止日格式应为 YYYY-MM-DD。</p>;
  }
  return null;
}

function ReadOnlyNote({ notice }: { notice: string }) {
  return (
    <p className="an-notice" role="note">
      {notice}
    </p>
  );
}

async function openOriginal(url: string, session: Session): Promise<void> {
  const blob = await apiBlob(url.replace(/^\/api/, ''), session);
  const href = URL.createObjectURL(blob);
  window.open(href, '_blank', 'noopener');
  window.setTimeout(() => URL.revokeObjectURL(href), 60_000);
}

function Methodology({ methodology }: { methodology: Record<string, string> }) {
  const entries = Object.entries(methodology);
  if (entries.length === 0) return null;
  return (
    <details className="an-details">
      <summary>口径说明</summary>
      <ul className="an-list">
        {entries.map(([key, text]) => (
          <li key={key}>
            <span className="an-mono">{key}</span>：{text}
          </li>
        ))}
      </ul>
    </details>
  );
}

export function AnalyticsWorkbench({
  session,
  books,
  bookId,
  onBookChange,
}: {
  session: Session;
  books: Book[];
  bookId: string;
  onBookChange: (bookId: string) => void;
}) {
  const book = books.find((item) => item.id === bookId);
  return (
    <div className="ep an">
      <div className="ep-head">
        <div>
          <h2>对账与经营分析</h2>
          <p className="dw-sub">
            E2 发票-报销-凭证比对、E3 业务/账面/开票/申报收入四方比对、E5
            单车/驾驶员/部门/项目经营分析与经营日报。只读查询，不改动任何单据、凭证、申报或账簿。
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
      <p className="an-notice" role="note">
        {analyticsReadOnlyNotice}
      </p>
      {!book || !book.company_id ? (
        <p className="dw-empty">请选择账套后使用对账与经营分析。</p>
      ) : (
        <AnalyticsPanel key={book.id} session={session} book={book} />
      )}
    </div>
  );
}

function AnalyticsPanel({ session, book }: { session: Session; book: Book }) {
  const [tab, setTab] = useState<AnalyticsTab>('reimbursement');
  const [period, setPeriod] = useState(() => book.period || '');
  const [asOf, setAsOf] = useState('');
  const [dimension, setDimension] = useState<AnalyticsDimension>('vehicle');
  const [revision, setRevision] = useState(0);
  const bounds = analyticsMonthBounds(book.period || '');
  const [dailyFrom, setDailyFrom] = useState(bounds.from);
  const [dailyTo, setDailyTo] = useState(bounds.to);
  const activeTab = analyticsTabs.find((item) => item.id === tab) ?? analyticsTabs[0];
  return (
    <div className="an-panel">
      <div className="dw-mode-tabs" role="group" aria-label="对账与经营分析分区">
        {analyticsTabs.map((item) => (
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
      <p className="dw-sub">{activeTab.hint}</p>
      <div className="an-filters">
        {tab === 'daily' ? (
          <>
            <label className="dw-field">
              <span>起始日期（YYYY-MM-DD）</span>
              <input
                value={dailyFrom}
                placeholder="2026-10-01"
                onChange={(event) => setDailyFrom(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>结束日期（YYYY-MM-DD）</span>
              <input
                value={dailyTo}
                placeholder="2026-10-31"
                onChange={(event) => setDailyTo(event.target.value)}
              />
            </label>
          </>
        ) : (
          <>
            <label className="dw-field">
              <span>期间（YYYY-MM）</span>
              <input
                value={period}
                placeholder="2026-10"
                onChange={(event) => setPeriod(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>截止日 as_of（可选）</span>
              <input
                value={asOf}
                placeholder="2026-10-31"
                onChange={(event) => setAsOf(event.target.value)}
              />
            </label>
            {tab === 'operating' ? (
              <label className="dw-field">
                <span>归集维度</span>
                <select
                  value={dimension}
                  onChange={(event) => setDimension(event.target.value as AnalyticsDimension)}
                >
                  {analyticsDimensions.map((item) => (
                    <option key={item} value={item}>
                      {analyticsDimensionLabels[item]}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
          </>
        )}
        <button
          type="button"
          className="button secondary"
          onClick={() => setRevision((value) => value + 1)}
        >
          重新查询
        </button>
      </div>
      {tab === 'reimbursement' ? (
        <ReimbursementPanel
          session={session}
          book={book}
          period={period}
          asOf={asOf}
          revision={revision}
        />
      ) : null}
      {tab === 'revenue' ? (
        <RevenuePanel
          key={JSON.stringify([session.scope_key, session.user_id, book.id, period, asOf])}
          session={session}
          book={book}
          period={period}
          asOf={asOf}
          revision={revision}
        />
      ) : null}
      {tab === 'operating' ? (
        <OperatingPanel
          session={session}
          book={book}
          period={period}
          asOf={asOf}
          dimension={dimension}
          revision={revision}
        />
      ) : null}
      {tab === 'daily' ? (
        <DailyPanel
          session={session}
          book={book}
          dateFrom={dailyFrom}
          dateTo={dailyTo}
          revision={revision}
        />
      ) : null}
    </div>
  );
}

function ReimbursementPanel({
  session,
  book,
  period,
  asOf,
  revision,
}: {
  session: Session;
  book: Book;
  period: string;
  asOf: string;
  revision: number;
}) {
  const [data, setData] = useState<ReimbursementReconcile | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [originalBusy, setOriginalBusy] = useState('');
  const [originalError, setOriginalError] = useState('');
  const valid = isAnalyticsPeriod(period) && (asOf === '' || isAnalyticsDate(asOf));

  useEffect(() => {
    if (!valid) return;
    const controller = new AbortController();
    setError('');
    setLoading(true);
    api<ReimbursementReconcile>(
      `/analytics/reimbursement?${analyticsQuery({ book_id: book.id, period, as_of: asOf })}`,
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
  }, [session, book.id, period, asOf, revision, valid]);

  async function openInvoice(invoice: E2Invoice) {
    if (originalBusy) return;
    setOriginalError('');
    setOriginalBusy(invoice.id);
    try {
      await openOriginal(invoice.original_url, session);
    } catch (failure: unknown) {
      if (!isAbort(failure)) setOriginalError(errorMessage(failure));
    } finally {
      setOriginalBusy('');
    }
  }

  if (!valid) return <PeriodHint period={period} asOf={asOf} />;
  return (
    <div className="an-section">
      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {originalError ? (
        <div className="dw-alert" role="alert">
          {originalError}
        </div>
      ) : null}
      {loading && !data ? <p className="dw-empty">正在加载发票比对…</p> : null}
      {data ? (
        <>
          <ReadOnlyNote notice={data.notice} />
          <dl className="an-stats">
            {reimbursementTotalLabels.map(([key, label]) => (
              <div key={key} className="an-stat">
                <dt>{label}</dt>
                <dd>{analyticsMoneyText(String(data.totals[key] ?? '—'))}</dd>
              </div>
            ))}
          </dl>
          <section className="an-block">
            <h3>逐分核对</h3>
            <CheckList checks={data.checks} labels={reimbursementCheckLabels} />
          </section>
          <section className="an-block">
            <h3>
              差异（{data.differences.items.length} 条，阻断 {data.differences.blocking_count} 条）
            </h3>
            {data.differences.items.length === 0 ? (
              <p className="dw-empty">本期未发现差异。</p>
            ) : (
              <div className="an-table-wrap">
                <table className="an-table">
                  <thead>
                    <tr>
                      <th>编号</th>
                      <th>类别</th>
                      <th>类型</th>
                      <th>阻断</th>
                      <th>金额</th>
                      <th>说明</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.differences.items.map((item) => (
                      <tr key={item.id}>
                        <td className="an-mono">{item.id}</td>
                        <td>{reimbursementCategoryLabels[item.category] ?? item.category}</td>
                        <td>{reimbursementTypeLabels[item.type] ?? item.type}</td>
                        <td>
                          {item.blocking ? (
                            <Tag tone="danger">阻断</Tag>
                          ) : (
                            <Tag tone="muted">非阻断</Tag>
                          )}
                        </td>
                        <td className="an-num">{analyticsMoneyText(item.amount)}</td>
                        <td>{item.description}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <p className="an-caption">
              待人工判断 {data.risks.length} 条；差异分类：
              {reimbursementCategories
                .map(
                  (key) =>
                    `${reimbursementCategoryLabels[key]} ${data.differences.by_category[key] ?? 0}`,
                )
                .join('，')}
            </p>
          </section>
          <section className="an-block">
            <h3>有效进项发票（{data.invoices.length} 张）</h3>
            {data.invoices.length === 0 ? (
              <p className="dw-empty">本期无期间内有效进项发票。</p>
            ) : (
              <div className="an-table-wrap">
                <table className="an-table">
                  <thead>
                    <tr>
                      <th>发票号</th>
                      <th>日期</th>
                      <th>销售方</th>
                      <th>金额</th>
                      <th>税额</th>
                      <th>合计</th>
                      <th>已匹配</th>
                      <th>已报销</th>
                      <th>已付款</th>
                      <th>挂账状态</th>
                      <th>账龄</th>
                      <th>原件</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.invoices.map((invoice) => (
                      <tr key={invoice.id}>
                        <td>{invoice.number || '—'}</td>
                        <td>{invoice.date ?? '—'}</td>
                        <td>{invoice.seller || '—'}</td>
                        <td className="an-num">{invoice.amount}</td>
                        <td className="an-num">{invoice.tax}</td>
                        <td className="an-num">{invoice.total}</td>
                        <td>
                          <YesNo value={invoice.matched === true} />
                        </td>
                        <td>
                          <YesNo value={invoice.reimbursed === true} />
                        </td>
                        <td>
                          <YesNo value={invoice.paid === true} />
                        </td>
                        <td>
                          {analyticsAccrualStateLabels[invoice.booking?.accrual_state ?? ''] ??
                            invoice.booking?.accrual_state ??
                            '—'}
                        </td>
                        <td>
                          {invoice.age_days === null || invoice.age_days === undefined
                            ? '—'
                            : `${invoice.age_days} 天`}
                          {invoice.aging_bucket
                            ? `（${analyticsAgingLabels[invoice.aging_bucket] ?? invoice.aging_bucket}）`
                            : ''}
                        </td>
                        <td>
                          <button
                            type="button"
                            className="button secondary"
                            disabled={originalBusy === invoice.id}
                            onClick={() => void openInvoice(invoice)}
                          >
                            {originalBusy === invoice.id ? '读取中…' : '打开原件'}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <section className="an-block">
            <h3>排除的进项发票（{data.excluded_invoices.length} 张）</h3>
            {data.excluded_invoices.length === 0 ? (
              <p className="dw-empty">本期无作废或重复的进项发票。</p>
            ) : (
              <div className="an-table-wrap">
                <table className="an-table">
                  <thead>
                    <tr>
                      <th>发票号</th>
                      <th>日期</th>
                      <th>销售方</th>
                      <th>合计</th>
                      <th>作废</th>
                      <th>重复来源</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.excluded_invoices.map((invoice) => (
                      <tr key={invoice.id}>
                        <td>{invoice.number || '—'}</td>
                        <td>{invoice.date ?? '—'}</td>
                        <td>{invoice.seller || '—'}</td>
                        <td className="an-num">{invoice.total}</td>
                        <td>
                          <YesNo value={invoice.void} />
                        </td>
                        <td>
                          {invoice.duplicate
                            ? (reimbursementDuplicateSourceLabels[invoice.duplicate_source ?? ''] ??
                              invoice.duplicate_source ??
                              '重复')
                            : '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <section className="an-block">
            <h3>
              期末未挂账清单（{data.month_end_unbooked.count} 张，合计{' '}
              {data.month_end_unbooked.total}）
            </h3>
            {data.month_end_unbooked.items.length === 0 ? (
              <p className="dw-empty">期末无未挂账发票。</p>
            ) : (
              <div className="an-table-wrap">
                <table className="an-table">
                  <thead>
                    <tr>
                      <th>发票号</th>
                      <th>日期</th>
                      <th>销售方</th>
                      <th>合计</th>
                      <th>已匹配</th>
                      <th>已报销</th>
                      <th>已付款</th>
                      <th>账龄</th>
                      <th>挂账状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.month_end_unbooked.items.map((item) => (
                      <tr key={item.invoice_id}>
                        <td>{item.invoice_number || '—'}</td>
                        <td>{item.date ?? '—'}</td>
                        <td>{item.seller || '—'}</td>
                        <td className="an-num">{item.total}</td>
                        <td>
                          <YesNo value={item.matched} />
                        </td>
                        <td>
                          <YesNo value={item.reimbursed} />
                        </td>
                        <td>
                          <YesNo value={item.paid} />
                        </td>
                        <td>
                          {item.age_days === null ? '—' : `${item.age_days} 天`}
                          {item.aging_bucket
                            ? `（${analyticsAgingLabels[item.aging_bucket] ?? item.aging_bucket}）`
                            : ''}
                        </td>
                        <td>
                          {analyticsAccrualStateLabels[item.accrual_state ?? ''] ??
                            item.accrual_state ??
                            '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <section className="an-block">
            <h3>未挂账账龄</h3>
            <dl className="an-stats">
              {Object.entries(data.aging.buckets).map(([bucket, bucketData]) => (
                <div key={bucket} className="an-stat">
                  <dt>{analyticsAgingLabels[bucket] ?? bucket}</dt>
                  <dd>
                    {bucketData.count} 张 / {bucketData.amount}
                  </dd>
                </div>
              ))}
            </dl>
          </section>
          <section className="an-block">
            <h3>
              报销/付款记录（
              {data.records.oa_events.length +
                data.records.oa_snapshots.length +
                data.records.payment_entries.length}{' '}
              条）
            </h3>
            {data.records.oa_events.length +
              data.records.oa_snapshots.length +
              data.records.payment_entries.length ===
            0 ? (
              <p className="dw-empty">本期无 OA 报销、审批快照或付款台账记录。</p>
            ) : (
              <div className="an-table-wrap">
                <table className="an-table">
                  <thead>
                    <tr>
                      <th>来源</th>
                      <th>标题/对方</th>
                      <th>日期</th>
                      <th>金额</th>
                      <th>已匹配</th>
                      <th>单据/挂账状态</th>
                      <th>差异</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[
                      ...data.records.oa_events,
                      ...data.records.oa_snapshots,
                      ...data.records.payment_entries,
                    ].map((record: E2Record) => (
                      <tr key={`${record.record_kind}:${record.record_id}`}>
                        <td>
                          {reimbursementRecordKindLabels[record.record_kind] ?? record.record_kind}
                        </td>
                        <td>{record.title || record.party || record.record_id}</td>
                        <td>{record.date ?? '—'}</td>
                        <td className="an-num">{record.amount}</td>
                        <td>
                          <YesNo value={record.matched === true} />
                        </td>
                        <td>
                          {analyticsBookingStateLabels[record.booking_state ?? ''] ??
                            record.booking_state ??
                            '—'}
                        </td>
                        <td>{(record.difference_ids ?? []).length}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {data.records.oa_events.some((record) => record.links.length > 0) ? (
              <p className="an-caption">
                匹配依据：
                {data.records.oa_events
                  .flatMap((record) => record.links.map((link) => link.basis))
                  .filter((basis, index, all) => all.indexOf(basis) === index)
                  .map((basis) => reimbursementBasisLabels[basis] ?? basis)
                  .join('、')}
              </p>
            ) : null}
          </section>
        </>
      ) : null}
    </div>
  );
}

function RevenuePanel({
  session,
  book,
  period,
  asOf,
  revision,
}: {
  session: Session;
  book: Book;
  period: string;
  asOf: string;
  revision: number;
}) {
  const [data, setData] = useState<RevenueReconcile | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [investigating, setInvestigating] = useState(false);
  const valid = isAnalyticsPeriod(period) && (asOf === '' || isAnalyticsDate(asOf));

  useEffect(() => {
    if (!valid) return;
    const controller = new AbortController();
    setError('');
    setLoading(true);
    setData(null);
    api<RevenueReconcile>(
      `/analytics/revenue?${analyticsQuery({ book_id: book.id, period, as_of: asOf })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((result) => {
        if (controller.signal.aborted) return;
        if (result.book.id !== book.id || result.period !== period)
          throw new Error('收入比对范围已变化，请刷新');
        setData(result);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted && !isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [session, book.id, period, asOf, revision, valid]);

  if (!valid) return <PeriodHint period={period} asOf={asOf} />;
  return (
    <div className="an-section">
      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {loading && !data ? <p className="dw-empty">正在加载收入四方比对…</p> : null}
      {data ? (
        <>
          <ReadOnlyNote notice={data.notice} />
          <section className="an-block" aria-label="收入异常调查入口">
            <h3>收入异常调查</h3>
            <p className="dw-sub">
              从本期收入四方比对原始差异发起只读业务调查：逐项列出差异、可点击证据与版本、未检查范围、责任人与下一步；不修改发票、凭证或申报，任何写动作须人工预览并确认。
            </p>
            <button
              type="button"
              className="button secondary"
              aria-expanded={investigating}
              onClick={() => setInvestigating((value) => !value)}
            >
              {investigating ? '收起收入异常调查' : '发起收入异常调查'}
            </button>
            {investigating ? (
              <BusinessInvestigationPanel
                key={`${session.scope_key}:${book.id}:${period}`}
                session={session}
                bookId={book.id}
                period={period}
                initialKind="revenue_anomaly"
                initialTargetId="all"
                allowedKinds={['revenue_anomaly']}
                targetLabel={`收入对账 ${period}`}
                autoStart
                embedded
                onClose={() => setInvestigating(false)}
                onReturn={() => setInvestigating(false)}
                onConfirmed={() => undefined}
              />
            ) : null}
          </section>
          <section className="an-block">
            <h3>业务、账簿、开票、申报金额</h3>
            <dl className="an-stats">
              {['business', 'book', 'invoiced', 'declared'].map((key) => {
                const measure = data.measures[key];
                if (!measure) return null;
                return (
                  <div key={key} className="an-stat">
                    <dt>{revenueMeasureLabels[key] ?? measure.label}</dt>
                    <dd>{measure.available ? analyticsMoneyText(measure.amount) : '不可用'}</dd>
                    {!measure.available && measure.reason ? (
                      <dd className="an-caption">{measure.reason}</dd>
                    ) : null}
                  </div>
                );
              })}
            </dl>
            <p className="an-caption">
              申报口径：
              {data.declared.available && data.declared.run
                ? `采用本地确认且外部申报回执经独立核验的申报表 #${data.declared.run.version_no}（外部状态：${data.declared.external_state_label ?? '已核验'}）`
                : (data.declared.reason ??
                  '暂无经独立核验的外部申报回执（本地确认不等同于已申报，不代申报、不生成申报表）')}
              {!data.declared.available &&
              data.declared.latest_any &&
              data.declared.latest_any.status
                ? `；最新版本 #${data.declared.latest_any.version_no} 状态为 ${data.declared.latest_any.status}`
                : ''}
            </p>
          </section>
          <section className="an-block">
            <h3>月结检查清单</h3>
            <p className="an-checklist-head">
              {data.month_end_checklist.ready ? (
                <Tag tone="ok">就绪</Tag>
              ) : (
                <Tag tone="danger">存在未解决差异</Tag>
              )}{' '}
              <span className="an-caption">
                明细差异 {data.month_end_checklist.difference_count} 条，汇总差异{' '}
                {data.month_end_checklist.aggregate_count} 条，开放项{' '}
                {data.month_end_checklist.open_count} 条，阻断{' '}
                {data.month_end_checklist.blocking_count} 条
                {data.month_end_checklist.declared_available
                  ? ''
                  : `；${data.month_end_checklist.declared_unavailable_reason ?? '申报口径不可用'}`}
              </span>
            </p>
            {data.month_end_checklist.items.length === 0 ? (
              <p className="dw-empty">检查清单为空，可由人工继续执行月结复核。</p>
            ) : (
              <ul className="an-list">
                {data.month_end_checklist.items.map((item) => (
                  <li key={item.id}>
                    <Tag
                      tone={
                        item.blocking ? 'danger' : item.kind === 'unavailable' ? 'pending' : 'muted'
                      }
                    >
                      {item.kind === 'difference'
                        ? '差异'
                        : item.kind === 'aggregate'
                          ? '汇总差异'
                          : '不可用'}
                    </Tag>{' '}
                    {item.category_label ? `${item.category_label}：` : ''}
                    {item.description}
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="an-block">
            <h3>各项金额差异</h3>
            <div className="an-table-wrap">
              <table className="an-table">
                <thead>
                  <tr>
                    <th>比对</th>
                    <th>左口径</th>
                    <th>左金额</th>
                    <th>右口径</th>
                    <th>右金额</th>
                    <th>差异（左 − 右）</th>
                    <th>状态</th>
                    <th>差异分类</th>
                  </tr>
                </thead>
                <tbody>
                  {revenuePairKeys.map((pairKey) => {
                    const pair = data.pairs[pairKey];
                    if (!pair) return null;
                    return (
                      <tr key={pairKey}>
                        <td>
                          {revenuePairLabels[pairKey] ?? pair.label}
                          {data.source_rows && (
                            <details
                              style={{
                                whiteSpace: 'normal',
                                overflowWrap: 'anywhere',
                                maxWidth: '22rem',
                              }}
                            >
                              <summary>核对两侧来源</summary>
                              {[pair.left, pair.right].map((key) => {
                                const rows = data.source_rows?.[key];
                                return (
                                  <section key={key}>
                                    <strong>{data.measures[key].label}</strong>
                                    {rows == null ? (
                                      <p>依据未齐，请税务岗补充并核验回执</p>
                                    ) : rows.length === 0 ? (
                                      <p>未找到本期来源行</p>
                                    ) : (
                                      <ol>
                                        {rows.map((row) => (
                                          <li key={row.id}>
                                            {row.label} · {(row.cents / 100).toFixed(2)} 元<br />
                                            {row.id}
                                          </li>
                                        ))}
                                      </ol>
                                    )}
                                  </section>
                                );
                              })}
                            </details>
                          )}
                        </td>
                        <td>{pair.left_label}</td>
                        <td className="an-num">
                          {pair.left_cents === null ? '—' : analyticsMoneyText(pair.left_amount)}
                        </td>
                        <td>{pair.right_label}</td>
                        <td className="an-num">
                          {pair.right_cents === null ? '—' : analyticsMoneyText(pair.right_amount)}
                        </td>
                        <td className="an-num">
                          {pair.diff_cents === null ? '—' : analyticsMoneyText(pair.diff)}
                        </td>
                        <td>
                          <Tag
                            tone={
                              pair.status === 'matched'
                                ? 'ok'
                                : pair.status === 'difference'
                                  ? 'danger'
                                  : 'pending'
                            }
                          >
                            {revenueStatusLabels[pair.status] ?? pair.status}
                          </Tag>
                          {pair.status === 'unavailable' && pair.unavailable_reason ? (
                            <span className="an-caption"> {pair.unavailable_reason}</span>
                          ) : null}
                        </td>
                        <td>
                          {pair.category_labels.length > 0 ? pair.category_labels.join('、') : '—'}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
          <section className="an-block">
            <h3>
              差异（{data.differences.items.length} 条，阻断 {data.differences.blocking_count} 条）
            </h3>
            {data.differences.items.length === 0 ? (
              <p className="dw-empty">未发现业务与账面/开票差异。</p>
            ) : (
              <div className="an-table-wrap">
                <table className="an-table">
                  <thead>
                    <tr>
                      <th>编号</th>
                      <th>类别</th>
                      <th>类型</th>
                      <th>阻断</th>
                      <th>金额</th>
                      <th>说明</th>
                      <th>影响口径</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.differences.items.map((item) => (
                      <tr key={item.id}>
                        <td className="an-mono">{item.id}</td>
                        <td>{revenueCategoryLabels[item.category] ?? item.category_label}</td>
                        <td>{revenueTypeLabels[item.type] ?? item.type}</td>
                        <td>
                          {item.blocking ? (
                            <Tag tone="danger">阻断</Tag>
                          ) : (
                            <Tag tone="muted">非阻断</Tag>
                          )}
                        </td>
                        <td className="an-num">
                          {item.diff_cents !== null && item.diff_cents !== undefined
                            ? analyticsMoneyText(item.diff)
                            : analyticsMoneyText(item.amount)}
                        </td>
                        <td>{item.description}</td>
                        <td>
                          {item.affects.length > 0
                            ? item.affects.map((pair) => revenuePairLabels[pair] ?? pair).join('、')
                            : '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {data.aggregate_differences.length > 0 ? (
              <>
                <h4>口径汇总差异</h4>
                <ul className="an-list">
                  {data.aggregate_differences.map((item) => (
                    <li key={item.id}>
                      <Tag tone="pending">汇总差异</Tag>{' '}
                      {revenuePairLabels[item.pair ?? ''] ?? item.pair ?? '口径'}：
                      {item.description}（差异 {analyticsMoneyText(item.diff)}）
                      {item.explained_by && item.explained_by.length > 0 ? (
                        <span className="an-caption">
                          ；可由 {item.explained_by.length} 条明细差异解释
                        </span>
                      ) : (
                        <span className="an-caption">；暂无明细差异解释</span>
                      )}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </section>
          <section className="an-block">
            <h3>逐分核对</h3>
            <CheckList checks={data.checks} labels={revenueCheckLabels} />
          </section>
          <section className="an-block">
            <h3>构成明细</h3>
            <dl className="an-stats">
              <div className="an-stat">
                <dt>规费应收明细</dt>
                <dd>
                  {data.business.fee_items.length} 条 / {data.business.fee_total}
                </dd>
              </div>
              <div className="an-stat">
                <dt>租赁确认收入</dt>
                <dd>
                  {data.business.lease_items.length} 条 / {data.business.lease_total}
                </dd>
              </div>
              <div className="an-stat">
                <dt>业务收入合计</dt>
                <dd>{data.business.total}</dd>
              </div>
              <div className="an-stat">
                <dt>账面收入凭证行</dt>
                <dd>
                  {data.book_revenue.lines.length} 行 / {data.book_revenue.total}
                </dd>
              </div>
              <div className="an-stat">
                <dt>开票有效张数</dt>
                <dd>
                  {data.invoiced.active_count} 张 / 净额 {data.invoiced.net_amount}
                </dd>
              </div>
              <div className="an-stat">
                <dt>重复销项发票</dt>
                <dd>{data.invoiced.duplicate_invoices.length} 张</dd>
              </div>
              <div className="an-stat">
                <dt>销项未挂账</dt>
                <dd>{data.invoiced.invoices_without_accrual.length} 张</dd>
              </div>
            </dl>
          </section>
        </>
      ) : null}
    </div>
  );
}

function OperatingPanel({
  session,
  book,
  period,
  asOf,
  dimension,
  revision,
}: {
  session: Session;
  book: Book;
  period: string;
  asOf: string;
  dimension: AnalyticsDimension;
  revision: number;
}) {
  const [data, setData] = useState<OperatingOverview | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState('');
  const [drill, setDrill] = useState<OperatingDrilldown | null>(null);
  const [drillError, setDrillError] = useState('');
  const [drillLoading, setDrillLoading] = useState(false);
  const valid = isAnalyticsPeriod(period) && (asOf === '' || isAnalyticsDate(asOf));

  useEffect(() => {
    if (!valid) return;
    const controller = new AbortController();
    setError('');
    setLoading(true);
    setSelected('');
    setDrill(null);
    api<OperatingOverview>(
      `/analytics/operating?${analyticsQuery({
        book_id: book.id,
        period,
        dimension,
        as_of: asOf,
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
  }, [session, book.id, period, asOf, dimension, revision, valid]);

  useEffect(() => {
    if (!valid || !selected) return;
    const controller = new AbortController();
    setDrillError('');
    setDrillLoading(true);
    api<OperatingDrilldown>(
      `/analytics/operating/${dimension}/${encodeURIComponent(selected)}?${analyticsQuery({
        book_id: book.id,
        period,
        as_of: asOf,
      })}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((result) => setDrill(result))
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setDrillError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setDrillLoading(false);
      });
    return () => controller.abort();
  }, [session, book.id, period, asOf, dimension, selected, revision, valid]);

  if (!valid) return <PeriodHint period={period} asOf={asOf} />;
  const rows: OperatingRow[] = data ? [...data.rows, data.unassigned] : [];
  return (
    <div className="an-section">
      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {loading && !data ? <p className="dw-empty">正在加载经营分析…</p> : null}
      {data ? (
        <>
          <ReadOnlyNote notice={data.notice} />
          <dl className="an-stats">
            <div className="an-stat">
              <dt>收入合计</dt>
              <dd>{data.totals.revenue}</dd>
            </div>
            <div className="an-stat">
              <dt>规费收入</dt>
              <dd>{data.totals.fees}</dd>
            </div>
            <div className="an-stat">
              <dt>租赁收入</dt>
              <dd>{data.totals.lease_revenue}</dd>
            </div>
            <div className="an-stat">
              <dt>成本</dt>
              <dd>{data.totals.cost}</dd>
            </div>
            <div className="an-stat">
              <dt>费用</dt>
              <dd>{data.totals.expense}</dd>
            </div>
            <div className="an-stat">
              <dt>毛利</dt>
              <dd>{data.totals.gross_profit}</dd>
            </div>
            <div className="an-stat">
              <dt>毛利率</dt>
              <dd>
                {data.totals.gross_margin === null
                  ? '—'
                  : `${(data.totals.gross_margin * 100).toFixed(2)}%`}
              </dd>
            </div>
            <div className="an-stat">
              <dt>欠费</dt>
              <dd>{analyticsMoneyText(data.totals.arrears)}</dd>
            </div>
            <div className="an-stat">
              <dt>净利润</dt>
              <dd>不计算</dd>
            </div>
          </dl>
          <p className="an-caption">
            {data.totals.reason} 对象 {data.scope.row_count} 行，登记对象{' '}
            {data.scope.subjects_considered} 个，未知辅助核算值 {data.scope.unknown_aux_value_count}{' '}
            个。
          </p>
          <section className="an-block">
            <h3>逐分核对</h3>
            <CheckList checks={data.checks} labels={operatingCheckLabels} />
          </section>
          <section className="an-block">
            <h3>
              {data.dimension_label}经营归集（{rows.length} 行）
            </h3>
            <div className="an-table-wrap">
              <table className="an-table">
                <thead>
                  <tr>
                    <th>对象</th>
                    <th>标识</th>
                    <th>规费收入</th>
                    <th>租赁收入</th>
                    <th>收入合计</th>
                    <th>成本</th>
                    <th>费用</th>
                    <th>毛利</th>
                    <th>欠费</th>
                    <th>下钻</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr
                      key={row.key}
                      className={row.is_unassigned ? 'an-row-unassigned' : undefined}
                    >
                      <td>
                        {row.label} {row.is_unassigned ? <Tag tone="pending">未归集</Tag> : null}
                        {!row.registered && !row.is_unassigned ? (
                          <Tag tone="muted">未登记</Tag>
                        ) : null}
                      </td>
                      <td className="an-mono">{row.key}</td>
                      <td className="an-num">{row.fees}</td>
                      <td className="an-num">{row.lease_revenue}</td>
                      <td className="an-num">{row.revenue}</td>
                      <td className="an-num">{row.cost}</td>
                      <td className="an-num">{row.expense}</td>
                      <td className="an-num">{row.gross_profit}</td>
                      <td className="an-num">
                        {row.arrears_known === false ? '—' : analyticsMoneyText(row.arrears)}
                      </td>
                      <td>
                        <button
                          type="button"
                          className="button secondary"
                          onClick={() => setSelected(row.key)}
                        >
                          下钻
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {data.rows.length === 0 && rows.length === 1 ? (
              <p className="dw-empty">本期该维度下暂无归集数据。</p>
            ) : null}
          </section>
          {data.unknown_aux_values.length > 0 ? (
            <section className="an-block">
              <h3>未匹配的辅助核算值（{data.unknown_aux_values.length} 个）</h3>
              <div className="an-table-wrap">
                <table className="an-table">
                  <thead>
                    <tr>
                      <th>维度</th>
                      <th>原始值</th>
                      <th>凭证行数</th>
                      <th>收入</th>
                      <th>成本</th>
                      <th>费用</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.unknown_aux_values.map((value) => (
                      <tr key={`${value.dimension}:${value.value}`}>
                        <td>{value.dimension}</td>
                        <td className="an-mono">{value.value}</td>
                        <td>{value.line_count ?? 0}</td>
                        <td className="an-num">{analyticsMoneyText(value.revenue)}</td>
                        <td className="an-num">{analyticsMoneyText(value.cost)}</td>
                        <td className="an-num">{analyticsMoneyText(value.expense)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          ) : null}
          {selected ? (
            <section className="an-block">
              <h3>下钻：{drill?.label ?? selected}</h3>
              {drillError ? (
                <div className="dw-alert" role="alert">
                  {drillError}
                </div>
              ) : null}
              {drillLoading && !drill ? <p className="dw-empty">正在加载下钻明细…</p> : null}
              {drill ? (
                <>
                  <dl className="an-stats">
                    <div className="an-stat">
                      <dt>收入合计</dt>
                      <dd>{drill.summary.revenue}</dd>
                    </div>
                    <div className="an-stat">
                      <dt>成本</dt>
                      <dd>{drill.summary.cost}</dd>
                    </div>
                    <div className="an-stat">
                      <dt>费用</dt>
                      <dd>{drill.summary.expense}</dd>
                    </div>
                    <div className="an-stat">
                      <dt>毛利</dt>
                      <dd>{drill.summary.gross_profit}</dd>
                    </div>
                    <div className="an-stat">
                      <dt>欠费</dt>
                      <dd>
                        {drill.summary.arrears_known === false
                          ? '—'
                          : analyticsMoneyText(drill.summary.arrears)}
                      </dd>
                    </div>
                  </dl>
                  <p className="an-caption">
                    明细合计：业务收入 {drill.item_totals.business_revenue}；成本行{' '}
                    {drill.item_totals.cost_rows}；凭证收入 {drill.item_totals.ledger_revenue}
                    ；凭证成本 {drill.item_totals.ledger_cost}；凭证费用{' '}
                    {drill.item_totals.ledger_expense}；欠费 {drill.item_totals.arrears}
                  </p>
                  <CheckList
                    checks={drill.checks.summary_matches_item_totals}
                    labels={operatingDrilldownCheckLabels}
                  />
                  <RevenueItems items={drill.items.business_revenue} />
                  <CostItems items={drill.items.costs} />
                  <LedgerLines items={drill.items.ledger_lines} />
                  <ArrearsItems items={drill.items.arrears} />
                  <Methodology methodology={drill.methodology} />
                </>
              ) : null}
            </section>
          ) : null}
          <Methodology methodology={data.methodology} />
        </>
      ) : null}
    </div>
  );
}

function RevenueItems({ items }: { items: OperatingItemBase[] }) {
  if (items.length === 0) return null;
  return (
    <div className="an-subblock">
      <h4>业务收入明细（{items.length} 条）</h4>
      <div className="an-table-wrap">
        <table className="an-table">
          <thead>
            <tr>
              <th>类型</th>
              <th>对象</th>
              <th>期间/日期</th>
              <th>金额</th>
              <th>状态</th>
              <th>凭证</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, index) => (
              <tr key={`${item.type}:${item.item_id ?? item.contract_id ?? index}:${index}`}>
                <td>{operatingItemTypeLabels[item.type] ?? item.type}</td>
                <td>
                  {item.type === 'fee_item'
                    ? `${item.driver_name ?? '—'} / ${item.vehicle_name ?? '—'}`
                    : `${item.customer_name ?? '—'} / ${item.vehicle_external_id ?? '—'}`}
                </td>
                <td>{item.period ?? item.created_date ?? '—'}</td>
                <td className="an-num">{analyticsMoneyText(item.amount)}</td>
                <td>{item.status ?? '—'}</td>
                <td>
                  {item.voucher ? (
                    <span>
                      {item.voucher.voucher_no}（{item.voucher.voucher_date}）
                    </span>
                  ) : (
                    (analyticsAccrualStateLabels[item.voucher_state ?? ''] ??
                    analyticsBookingStateLabels[item.voucher_state ?? ''] ??
                    item.voucher_state ??
                    '—')
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function CostItems({ items }: { items: OperatingItemBase[] }) {
  if (items.length === 0) return null;
  return (
    <div className="an-subblock">
      <h4>成本明细（{items.length} 条）</h4>
      <div className="an-table-wrap">
        <table className="an-table">
          <thead>
            <tr>
              <th>类型</th>
              <th>期间</th>
              <th>对象/来源</th>
              <th>金额</th>
              <th>凭证</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, index) => (
              <tr key={`${item.type}:${item.row_id ?? item.source_id ?? index}:${index}`}>
                <td>{item.kind ?? operatingItemTypeLabels[item.type] ?? item.type}</td>
                <td>{item.period ?? '—'}</td>
                <td>{item.subject_label ?? item.original_ref ?? '—'}</td>
                <td className="an-num">{analyticsMoneyText(item.amount)}</td>
                <td>
                  {item.voucher
                    ? `${item.voucher.voucher_no}（${item.voucher.voucher_date}）`
                    : (analyticsAccrualStateLabels[item.voucher_state ?? ''] ??
                      analyticsBookingStateLabels[item.voucher_state ?? ''] ??
                      item.voucher_state ??
                      '—')}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function LedgerLines({ items }: { items: OperatingItemBase[] }) {
  if (items.length === 0) return null;
  return (
    <div className="an-subblock">
      <h4>凭证行（{items.length} 行）</h4>
      <div className="an-table-wrap">
        <table className="an-table">
          <thead>
            <tr>
              <th>凭证号</th>
              <th>日期</th>
              <th>行</th>
              <th>科目</th>
              <th>类别</th>
              <th>借方</th>
              <th>贷方</th>
              <th>净额</th>
              <th>归集</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, index) => (
              <tr key={`${item.voucher_id ?? ''}:${item.line_no ?? index}:${index}`}>
                <td>{item.voucher_no ?? '—'}</td>
                <td>{item.voucher_date ?? '—'}</td>
                <td>{item.line_no ?? '—'}</td>
                <td>
                  {item.code ?? ''} {item.name ?? ''}
                </td>
                <td>{item.category ?? '—'}</td>
                <td className="an-num">
                  {item.debit_cents === undefined ? '—' : (item.debit_cents / 100).toFixed(2)}
                </td>
                <td className="an-num">
                  {item.credit_cents === undefined ? '—' : (item.credit_cents / 100).toFixed(2)}
                </td>
                <td className="an-num">{analyticsMoneyText(item.net)}</td>
                <td>{item.effect ?? '—'}</td>
                <td>{item.description ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function ArrearsItems({ items }: { items: OperatingItemBase[] }) {
  if (items.length === 0) return null;
  return (
    <div className="an-subblock">
      <h4>欠费明细（{items.length} 条）</h4>
      <div className="an-table-wrap">
        <table className="an-table">
          <thead>
            <tr>
              <th>类型</th>
              <th>对象</th>
              <th>日期/期间</th>
              <th>应收金额</th>
              <th>未收金额</th>
              <th>账龄</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, index) => (
              <tr key={`${item.type}:${item.item_id ?? index}:${index}`}>
                <td>{operatingItemTypeLabels[item.type] ?? item.type}</td>
                <td>{`${item.driver_name ?? '—'} / ${item.vehicle_name ?? '—'}`}</td>
                <td>{item.period ?? item.created_date ?? '—'}</td>
                <td className="an-num">{analyticsMoneyText(item.amount)}</td>
                <td className="an-num">{analyticsMoneyText(item.outstanding)}</td>
                <td>
                  {item.age_days === null || item.age_days === undefined
                    ? '—'
                    : `${item.age_days} 天`}
                  {item.aging_bucket
                    ? `（${analyticsAgingLabels[item.aging_bucket] ?? item.aging_bucket}）`
                    : ''}
                </td>
                <td>{item.status ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function DailyPanel({
  session,
  book,
  dateFrom,
  dateTo,
  revision,
}: {
  session: Session;
  book: Book;
  dateFrom: string;
  dateTo: string;
  revision: number;
}) {
  const [data, setData] = useState<DailyResponse | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const valid = isAnalyticsDate(dateFrom) && isAnalyticsDate(dateTo) && dateFrom <= dateTo;

  useEffect(() => {
    if (!valid) return;
    const controller = new AbortController();
    setError('');
    setLoading(true);
    api<DailyResponse>(
      `/analytics/daily?${analyticsQuery({
        book_id: book.id,
        date_from: dateFrom,
        date_to: dateTo,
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
  }, [session, book.id, dateFrom, dateTo, revision, valid]);

  if (!valid) {
    return (
      <p className="dw-empty">
        日期格式应为 YYYY-MM-DD，且起始日期不得晚于结束日期（日期范围最多 62 天）。
      </p>
    );
  }
  return (
    <div className="an-section">
      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {loading && !data ? <p className="dw-empty">正在加载经营日报…</p> : null}
      {data ? (
        <>
          <ReadOnlyNote notice={data.notice} />
          <dl className="an-stats">
            <div className="an-stat">
              <dt>区间</dt>
              <dd>
                {data.date_from} 至 {data.date_to}
              </dd>
            </div>
            <div className="an-stat">
              <dt>收入</dt>
              <dd>{data.totals.revenue}</dd>
            </div>
            <div className="an-stat">
              <dt>成本</dt>
              <dd>{data.totals.cost}</dd>
            </div>
            <div className="an-stat">
              <dt>费用</dt>
              <dd>{data.totals.expense}</dd>
            </div>
            <div className="an-stat">
              <dt>毛利</dt>
              <dd>{data.totals.gross_profit}</dd>
            </div>
            <div className="an-stat">
              <dt>毛利率</dt>
              <dd>
                {data.totals.gross_margin === null
                  ? '—'
                  : `${(data.totals.gross_margin * 100).toFixed(2)}%`}
              </dd>
            </div>
            <div className="an-stat">
              <dt>凭证数</dt>
              <dd>{data.totals.voucher_count}</dd>
            </div>
            <div className="an-stat">
              <dt>损益行数</dt>
              <dd>{data.totals.line_count}</dd>
            </div>
            <div className="an-stat">
              <dt>净利润</dt>
              <dd>不计算</dd>
            </div>
          </dl>
          <p className="an-caption">{data.totals.reason}</p>
          <section className="an-block">
            <h3>逐分核对</h3>
            <CheckList checks={data.checks} labels={dailyCheckLabels} />
          </section>
          <section className="an-block">
            <h3>每日明细（{data.days.length} 天）</h3>
            <div className="an-table-wrap">
              <table className="an-table">
                <thead>
                  <tr>
                    <th>日期</th>
                    <th>凭证数</th>
                    <th>损益行数</th>
                    <th>收入</th>
                    <th>成本</th>
                    <th>费用</th>
                    <th>毛利</th>
                    <th>毛利率</th>
                    <th>有活动</th>
                  </tr>
                </thead>
                <tbody>
                  {data.days.map((day) => (
                    <tr key={day.date}>
                      <td>{day.date}</td>
                      <td>{day.voucher_count}</td>
                      <td>{day.line_count}</td>
                      <td className="an-num">{day.revenue}</td>
                      <td className="an-num">{day.cost}</td>
                      <td className="an-num">{day.expense}</td>
                      <td className="an-num">{day.gross_profit}</td>
                      <td>
                        {day.gross_margin === null
                          ? '—'
                          : `${(day.gross_margin * 100).toFixed(2)}%`}
                      </td>
                      <td>
                        <YesNo value={day.has_activity} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <Methodology methodology={data.methodology} />
        </>
      ) : null}
    </div>
  );
}
