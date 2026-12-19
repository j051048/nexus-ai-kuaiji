import { useEffect, useMemo, useState } from 'react';
import type { FormEvent } from 'react';
import { MonthEvidence } from './MonthEvidence';
import { api, errorMessage } from './api';
import type { DemoBusinessSection } from './documents-types';
import { parseYuanToCents } from './money';
import {
  accrualCategories,
  accrualCategoryLabels,
  accrualMethodLabels,
  accrualMethods,
  agingBucketLabels,
  agingBuckets,
  buildQueryString,
  collectionChannelLabels,
  collectionChannels,
  defaultAsOfDate,
  dictionaryStatusLabels,
  emptyDictionaryDraft,
  emptyPaymentRowDraft,
  emptyTemplateDraft,
  entryStatusTone,
  invoiceStatusLabels,
  invoiceStatuses,
  isInvoiceStatus,
  ledgerSections,
  parseAuxiliaryText,
  paymentEntryActionState,
  paymentEntryStatusLabels,
  paymentSourceTypeLabels,
  paymentSourceTypes,
  planSourceLabels,
  planStatusLabels,
  safeSourceUrl,
  templateStatusLabels,
  type AccrualCategory,
  type AccrualDictionary,
  type AccrualDictionaryDraft,
  type AccrualMappingTemplate,
  type AccrualMethod,
  type AccrualOverview,
  type AccrualPlan,
  type AccrualPlanListResponse,
  type AccrualTemplateDraft,
  type AgingBucket,
  type ArrearsAging,
  type ArrearsAgingItem,
  type ArrearsDocumentDetail,
  type ArrearsListResponse,
  type ArrearsSources,
  type CollectionChannel,
  type InvoiceStatus,
  type PaymentLedgerDetail,
  type PaymentLedgerEntry,
  type PaymentLedgerImportResult,
  type PaymentLedgerListResponse,
  type PaymentLedgerRowDraft,
  type PaymentSourceType,
  type PaymentOrderSummary,
} from './ledgers-types';
import type { Book, Session } from './types';
import './ledgers-workbench.css';

import { FleetSettlement } from './FleetSettlement';

type LedgersWorkbenchProps = {
  initialArrearsId?: string;
  section: DemoBusinessSection;
  session: Session;
  books: Book[];
  bookId: string;
  onBookChange: (bookId: string) => void;
  onOpenDocument: (documentId: string) => void;
};

type PanelProps = {
  initialArrearsId?: string;
  book: Book;
  session: Session;
  onOpenDocument: (documentId: string) => void;
};

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function money(cents: number): string {
  return (cents / 100).toFixed(2);
}

export type FundingPolicyView = {
  book_id: string;
  mode: 'legacy' | 'explicit' | string;
  reason?: string;
  updated_by?: string;
  updated_at?: string;
  explicit?: boolean;
};

export type FundingSourceView = {
  id: string;
  book_id: string;
  source_key: string;
  source_type: string;
  source_ref: string;
  approval_status: string;
  source_status: string;
  settlement_status: string;
  approved_amount_cents: number;
  paid_amount_cents: number;
  reserved_cents: number;
  available_cents: number;
  supplier_name: string;
  payee_account: string;
  oa_event_id?: string | null;
  oa_snapshot_id?: string | null;
  review_reason?: string;
  version: number;
  created_at: string;
  updated_at: string;
  payable: boolean;
};

export type FundingSourceListResponse = {
  book_id: string;
  mode: string;
  items: FundingSourceView[];
  total: number;
};

export const fundingSourceStatusLabels: Record<string, string> = {
  payable: '可付款',
  already_paid: '已付款',
  manual_review: '人工核查',
  closed: '已关闭',
};

export const fundingSettlementLabels: Record<string, string> = {
  unpaid: '未付',
  partial: '部分付款',
  paid: '已付清',
  refunded: '已退款',
  unknown: '结算未知',
};

export type PaymentOrderFundingGate = {
  blockedReason: string;
  sourceBlocked: boolean;
};

export function paymentOrderFundingGate(
  entry: { funding_source_id?: string | null },
  mode: string,
  source: FundingSourceView | null | undefined,
): PaymentOrderFundingGate {
  const sourceId = entry.funding_source_id ?? null;
  if (!sourceId) {
    if (mode === 'explicit') {
      return {
        blockedReason: '显式资金授权账套必须关联可付款来源后才能制单付款。',
        sourceBlocked: false,
      };
    }
    return { blockedReason: '', sourceBlocked: false };
  }
  if (!source) {
    return {
      blockedReason: '未找到关联的付款来源，暂不可制单付款，请刷新或联系管理员核查。',
      sourceBlocked: true,
    };
  }
  if (source.source_status === 'already_paid') {
    return {
      blockedReason: '该来源已付款，不得重新发起第二次付款，只能关联回单、核销或记账。',
      sourceBlocked: true,
    };
  }
  if (source.source_status === 'manual_review') {
    return {
      blockedReason: '关联来源处于人工核查中，须经人工核查处理后再制单付款。',
      sourceBlocked: true,
    };
  }
  if (source.source_status === 'closed') {
    return {
      blockedReason: '关联来源已关闭，不可发起付款。',
      sourceBlocked: true,
    };
  }
  if (source.approval_status !== 'approved') {
    return {
      blockedReason: '关联来源尚未取得有效审批，不得发起付款。',
      sourceBlocked: true,
    };
  }
  if (
    source.settlement_status === 'paid' ||
    source.settlement_status === 'refunded' ||
    source.settlement_status === 'unknown'
  ) {
    return {
      blockedReason: '关联来源的结算状态不允许继续付款。',
      sourceBlocked: true,
    };
  }
  if (!source.payable || source.available_cents <= 0) {
    return {
      blockedReason: '关联来源无可用余额，不可发起付款。',
      sourceBlocked: true,
    };
  }
  return { blockedReason: '', sourceBlocked: false };
}

function bookTitle(book: Book): string {
  return `${book.company_name ? `${book.company_name} · ` : ''}${book.name} · ${book.period}`;
}

function Field({
  label,
  value,
  onChange,
  placeholder,
  type = 'text',
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  type?: string;
}) {
  return (
    <label className="dw-field">
      <span>{label}</span>
      <input
        type={type}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

function NumberField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: number;
  onChange: (value: number) => void;
}) {
  return (
    <label className="dw-field">
      <span>{label}</span>
      <input
        type="number"
        min={1}
        value={String(value)}
        onChange={(event) => {
          const parsed = Number(event.target.value);
          onChange(Number.isFinite(parsed) ? Math.trunc(parsed) : 0);
        }}
      />
    </label>
  );
}

function StatusBadge({ tone, text }: { tone: string; text: string }) {
  return <span className={`dw-status is-${tone}`}>{text}</span>;
}

/** 业务单据内的台账分区容器：共享当前账套选择，不新增独立路由。 */
export function LedgersWorkbench({
  section,
  initialArrearsId,
  session,
  books,
  bookId,
  onBookChange,
  onOpenDocument,
}: LedgersWorkbenchProps) {
  const book = books.find((item) => item.id === bookId);
  const info = ledgerSections.find((item) => item.id === section);
  return (
    <div className="lw">
      <div className="lw-head">
        <div>
          <h2>{info?.label ?? '台账'}</h2>
          <p className="dw-sub">
            {info?.hint ?? ''} ·
            草稿、提交、独立复核、作废、证据附件、凭证生成与红冲统一在“业务单据”处理。
          </p>
        </div>
        <label className="dw-field lw-book-select">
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
      {book && section !== 'arrears' && (book.permissions.edit || book.permissions.review) && (
        <MonthEvidence
          session={session}
          bookId={book.id}
          kind={section === 'payment' ? 'paid' : 'workbook'}
        />
      )}
      {!book ? (
        <p className="dw-empty">尚未选择账套，请先在上方选择可访问的账套。</p>
      ) : section === 'arrears' ? (
        <ArrearsPanel
          initialArrearsId={initialArrearsId}
          key={book.id}
          book={book}
          session={session}
          onOpenDocument={onOpenDocument}
        />
      ) : section === 'payment' ? (
        <PaymentPanel key={book.id} book={book} session={session} onOpenDocument={onOpenDocument} />
      ) : (
        <AccrualPanel key={book.id} book={book} session={session} onOpenDocument={onOpenDocument} />
      )}
    </div>
  );
}

// --------------------------------------------------------------------- B1

function ArrearsPanel({ book, session, onOpenDocument, initialArrearsId }: PanelProps) {
  const [asOf, setAsOf] = useState(() => defaultAsOfDate(book.period));
  const [customer, setCustomer] = useState('');
  const [bucket, setBucket] = useState<'all' | AgingBucket>('all');
  const [aging, setAging] = useState<ArrearsAging | null>(null);
  const [agingError, setAgingError] = useState('');
  const [agingLoading, setAgingLoading] = useState(false);
  const [sources, setSources] = useState<ArrearsSources | null>(null);
  const [sourcesError, setSourcesError] = useState('');
  const [list, setList] = useState<ArrearsListResponse | null>(null);
  const [listCustomer, setListCustomer] = useState('');
  const [listBucket, setListBucket] = useState<'all' | AgingBucket>('all');
  const [listStatus, setListStatus] = useState('');
  const [detail, setDetail] = useState<ArrearsDocumentDetail | null>(null);
  useEffect(() => {
    if (!initialArrearsId) return;
    const controller = new AbortController();
    api<ArrearsDocumentDetail>(`/books/${book.id}/arrears/documents/${initialArrearsId}`, session, {
      signal: controller.signal,
    })
      .then((data) => {
        if (!controller.signal.aborted) setDetail((old) => old ?? data);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(errorMessage(err));
      });
    return () => controller.abort();
  }, [book.id, initialArrearsId, session]);
  const [selectedItems, setSelectedItems] = useState<ArrearsAgingItem[]>([]);
  const [selectedFees, setSelectedFees] = useState<string[]>([]);
  const [contractRef, setContractRef] = useState('');
  const [debitCode, setDebitCode] = useState('');
  const [creditCode, setCreditCode] = useState('');
  const [summary, setSummary] = useState('');
  const [collection, setCollection] = useState({
    record_date: defaultAsOfDate(book.period),
    channel: 'phone' as CollectionChannel,
    contact: '',
    note: '',
    promise_date: '',
    promise_amount: '',
  });
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setAgingLoading(true);
    setAgingError('');
    const query = buildQueryString({
      as_of: asOf,
      customer: customer.trim(),
      bucket: bucket === 'all' ? '' : bucket,
    });
    api<ArrearsAging>(`/books/${book.id}/arrears/aging?${query}`, session, {
      signal: controller.signal,
    })
      .then((data) => setAging(data))
      .catch((err) => {
        if (isAbort(err)) return;
        setAgingError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setAgingLoading(false);
      });
    return () => controller.abort();
  }, [book.id, asOf, customer, bucket, revision, session]);

  useEffect(() => {
    const controller = new AbortController();
    setSourcesError('');
    const query = buildQueryString({ as_of: asOf, customer: customer.trim() });
    api<ArrearsSources>(`/books/${book.id}/arrears/sources?${query}`, session, {
      signal: controller.signal,
    })
      .then((data) => setSources(data))
      .catch((err) => {
        if (isAbort(err)) return;
        setSourcesError(errorMessage(err));
      });
    return () => controller.abort();
  }, [book.id, asOf, customer, revision, session]);

  useEffect(() => {
    const controller = new AbortController();
    const query = buildQueryString({
      customer: listCustomer.trim(),
      aging_bucket: listBucket === 'all' ? '' : listBucket,
      status: listStatus,
      limit: 20,
    });
    api<ArrearsListResponse>(`/books/${book.id}/arrears/documents?${query}`, session, {
      signal: controller.signal,
    })
      .then((data) => setList(data))
      .catch((err) => {
        if (isAbort(err)) return;
        setError(errorMessage(err));
      });
    return () => controller.abort();
  }, [book.id, listCustomer, listBucket, listStatus, revision, session]);

  const selectedFeesItems = useMemo(
    () =>
      (sources?.fee_receivables ?? []).filter((fee) => selectedFees.includes(fee.receivable_id)),
    [sources, selectedFees],
  );
  const customerConflict = selectedItems.some(
    (item) =>
      item.customer_name !== selectedItems[0].customer_name ||
      item.customer_external_id !== selectedItems[0].customer_external_id,
  );
  const selectedSubledgerCents = selectedItems.reduce((sum, item) => sum + item.remaining_cents, 0);
  const selectedFeeCents = selectedFeesItems.reduce((sum, fee) => sum + fee.amount_cents, 0);
  const selectedTotalCents = selectedSubledgerCents + selectedFeeCents;
  const selectedCustomerName =
    selectedItems[0]?.customer_name ?? selectedFeesItems[0]?.driver_name ?? '';

  function toggleItem(item: ArrearsAgingItem) {
    setSelectedItems((prev) =>
      prev.some((existing) => existing.item_id === item.item_id)
        ? prev.filter((existing) => existing.item_id !== item.item_id)
        : [...prev, item],
    );
  }

  function toggleFee(receivableId: string) {
    setSelectedFees((prev) =>
      prev.includes(receivableId)
        ? prev.filter((item) => item !== receivableId)
        : [...prev, receivableId],
    );
  }

  async function run(action: () => Promise<string | void>) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const message = await action();
      if (message) setNotice(message);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function createArrears(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      if (selectedItems.length === 0 && selectedFees.length === 0) {
        throw new Error('请先勾选子账欠费事项或费用应收。');
      }
      if (customerConflict) {
        throw new Error('所选子账事项必须属于同一客户。');
      }
      if (!debitCode.trim() || !creditCode.trim()) {
        throw new Error('请填写借方与贷方科目代码。');
      }
      if (!selectedCustomerName) {
        throw new Error('无法确定客户名称，请先勾选带客户信息的欠费事项。');
      }
      const data = await api<ArrearsDocumentDetail>(
        `/books/${book.id}/arrears/documents`,
        session,
        {
          method: 'POST',
          body: {
            as_of_date: asOf,
            customer_external_id: selectedItems[0]?.customer_external_id ?? '',
            customer_name: selectedCustomerName,
            contract_ref: contractRef.trim(),
            subledger_item_ids: selectedItems.map((item) => item.item_id),
            fee_receivable_ids: selectedFees,
            collection_records: [],
            debit_account_code: debitCode.trim(),
            credit_account_code: creditCode.trim(),
            summary: summary.trim() || undefined,
          },
        },
      );
      setSelectedItems([]);
      setSelectedFees([]);
      setContractRef('');
      setSummary('');
      setDetail(data);
      setRevision((value) => value + 1);
      if (data.fleet) return `已创建 ${data.document_no}，请在车队结算办理区核对原件和结算方案。`;
      return `已创建欠费结算单 ${data.document_no}（${data.total_amount} 元），单据处于草稿状态，请到“业务单据”提交并完成独立复核。`;
    });
  }

  async function openDetail(documentId: string) {
    setDetail(null);
    await run(async () => {
      const data = await api<ArrearsDocumentDetail>(
        `/books/${book.id}/arrears/documents/${documentId}`,
        session,
      );
      setDetail(data);
    });
  }

  async function addCollection(event: FormEvent) {
    event.preventDefault();
    if (!detail) return;
    await run(async () => {
      const data = await api<ArrearsDocumentDetail>(
        `/books/${book.id}/arrears/documents/${detail.id}/collections`,
        session,
        {
          method: 'POST',
          body: {
            record_date: collection.record_date,
            channel: collection.channel,
            contact: collection.contact.trim(),
            note: collection.note.trim(),
            promise_date: collection.promise_date.trim() || null,
            promise_amount: collection.promise_amount.trim() || null,
          },
        },
      );
      setDetail(data);
      setCollection((prev) => ({
        ...prev,
        contact: '',
        note: '',
        promise_date: '',
        promise_amount: '',
      }));
      setRevision((value) => value + 1);
      return '已登记催收记录（草稿阶段可登记，生成凭证前请确认账龄快照与催收证据）。';
    });
  }

  const agingItems = aging?.items ?? [];
  const feeReceivables = sources?.fee_receivables ?? [];
  const collectionRecords = detail?.arrears?.collection_records ?? [];

  return (
    <div className="lw-panel">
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

      <section className="dw-panel lw-section">
        <div className="lw-section-head">
          <h3>账龄与欠费来源</h3>
          <div className="lw-filters">
            <Field label="账龄截止日" value={asOf} onChange={setAsOf} placeholder="YYYY-MM-DD" />
            <Field
              label="客户名称/编码"
              value={customer}
              onChange={setCustomer}
              placeholder="留空查看全部"
            />
            <label className="dw-field">
              <span>账龄区间</span>
              <select
                value={bucket}
                onChange={(event) =>
                  setBucket(
                    event.target.value === 'all' ? 'all' : (event.target.value as AgingBucket),
                  )
                }
              >
                <option value="all">全部区间</option>
                {agingBuckets.map((item) => (
                  <option key={item} value={item}>
                    {agingBucketLabels[item]}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>
        <div className="lw-buckets">
          {agingBuckets.map((item) => (
            <div key={item} className="lw-bucket">
              <span>{agingBucketLabels[item]}</span>
              <strong>{money(aging?.buckets[item] ?? 0)}</strong>
            </div>
          ))}
          <div className="lw-bucket lw-bucket-total">
            <span>合计（{aging?.as_of ?? asOf}）</span>
            <strong>{money(aging?.total_cents ?? 0)}</strong>
          </div>
        </div>
        {agingError ? (
          <div className="dw-alert" role="alert">
            {agingError}
          </div>
        ) : null}
        {agingLoading && !aging ? (
          <p className="dw-empty">正在加载欠费账龄…</p>
        ) : agingItems.length === 0 ? (
          <p className="dw-empty">当前筛选条件下没有未结清的应收欠费事项。</p>
        ) : (
          <div className="lw-table-wrap">
            <table className="dw-table lw-table">
              <thead>
                <tr>
                  <th>选择</th>
                  <th>客户</th>
                  <th>原始日期</th>
                  <th>到期日</th>
                  <th>剩余金额</th>
                  <th>账龄天数</th>
                  <th>区间</th>
                </tr>
              </thead>
              <tbody>
                {agingItems.map((item) => (
                  <tr key={item.item_id}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`选择子账事项 ${item.item_id}`}
                        checked={selectedItems.some(
                          (existing) => existing.item_id === item.item_id,
                        )}
                        onChange={() => toggleItem(item)}
                      />
                    </td>
                    <td>
                      {item.customer_name}
                      {item.customer_external_id ? (
                        <small className="lw-sub">（{item.customer_external_id}）</small>
                      ) : null}
                    </td>
                    <td>{item.original_date}</td>
                    <td>{item.due_date ?? '—'}</td>
                    <td className="lw-num">{item.remaining}</td>
                    <td className="lw-num">{item.age_days}</td>
                    <td>
                      <StatusBadge
                        tone={item.bucket === 'current' ? 'ok' : 'pending'}
                        text={item.bucket_label}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="lw-subsection">
          <h4>费用应收（复用 fees/packages/leases）</h4>
          {sourcesError ? (
            <div className="dw-alert" role="alert">
              {sourcesError}
            </div>
          ) : null}
          {feeReceivables.length === 0 ? (
            <p className="lw-muted">
              当前账套没有未复核的费用应收；费用应收按所属期间列示，不推断账龄区间。
            </p>
          ) : (
            <div className="lw-table-wrap">
              <table className="dw-table lw-table">
                <thead>
                  <tr>
                    <th>选择</th>
                    <th>期间</th>
                    <th>司机</th>
                    <th>车辆</th>
                    <th>应收 / 净收 / 尚欠</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {feeReceivables.map((fee) => (
                    <tr key={fee.receivable_id}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`选择费用应收 ${fee.receivable_id}`}
                          checked={selectedFees.includes(fee.receivable_id)}
                          onChange={() => toggleFee(fee.receivable_id)}
                        />
                      </td>
                      <td>{fee.period}</td>
                      <td>{fee.driver_name}</td>
                      <td>{fee.vehicle_name}</td>
                      <td className="lw-num">
                        {fee.original_cents != null && fee.paid_cents != null
                          ? money(fee.original_cents) + ' / ' + money(fee.paid_cents) + ' / '
                          : ''}
                        {money(fee.amount_cents)}
                      </td>
                      <td>{fee.paid_cents ? '部分收回' : '待收'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>

      <section className="dw-panel lw-section">
        <div className="lw-section-head">
          <h3>生成欠费结算单</h3>
          <span className="lw-muted">
            已选子账 {selectedItems.length} 项（{money(selectedSubledgerCents)}）+ 费用应收{' '}
            {selectedFees.length} 项（{money(selectedFeeCents)}）＝ 合计{' '}
            <strong>{money(selectedTotalCents)}</strong> 元
            {selectedCustomerName ? ` · 客户：${selectedCustomerName}` : ''}
          </span>
        </div>
        {customerConflict ? (
          <div className="dw-alert" role="alert">
            所选子账事项分属不同客户，请只保留同一客户的事项，或分别生成结算单。
          </div>
        ) : null}
        <form className="lw-form" onSubmit={createArrears}>
          <div className="dw-form-grid lw-form-grid">
            <Field label="合同/车位编号（可选）" value={contractRef} onChange={setContractRef} />
            <Field
              label="借方科目代码（应收/结算）"
              value={debitCode}
              onChange={setDebitCode}
              placeholder="例如 1122"
            />
            <Field
              label="贷方科目代码（结算对方）"
              value={creditCode}
              onChange={setCreditCode}
              placeholder="例如 2202"
            />
            <Field label="单据摘要（可选）" value={summary} onChange={setSummary} />
          </div>
          <p className="lw-muted">
            借方按每个账龄区间分别列示，费用应收单独一行；贷方按总额一行，金额由服务端按分逐项汇总，前端不参与计算。
          </p>
          <div className="lw-actions">
            <button
              type="submit"
              className="dw-primary"
              disabled={
                busy ||
                selectedTotalCents <= 0 ||
                customerConflict ||
                !debitCode.trim() ||
                !creditCode.trim()
              }
            >
              生成欠费结算单草稿
            </button>
            <button
              type="button"
              disabled={busy || (selectedItems.length === 0 && selectedFees.length === 0)}
              onClick={() => {
                setSelectedItems([]);
                setSelectedFees([]);
              }}
            >
              清空选择
            </button>
          </div>
        </form>
      </section>

      <section className="dw-panel lw-section">
        <div className="lw-section-head">
          <h3>欠费结算单</h3>
          <div className="lw-filters">
            <Field
              label="客户名称/编码"
              value={listCustomer}
              onChange={setListCustomer}
              placeholder="按客户查询"
            />
            <label className="dw-field">
              <span>账龄区间</span>
              <select
                value={listBucket}
                onChange={(event) =>
                  setListBucket(
                    event.target.value === 'all' ? 'all' : (event.target.value as AgingBucket),
                  )
                }
              >
                <option value="all">全部区间</option>
                {agingBuckets.map((item) => (
                  <option key={item} value={item}>
                    {agingBucketLabels[item]}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>单据状态</span>
              <select value={listStatus} onChange={(event) => setListStatus(event.target.value)}>
                <option value="">全部状态</option>
                <option value="draft">草稿</option>
                <option value="submitted">待复核</option>
                <option value="approved">已批准</option>
                <option value="rejected">已驳回</option>
                <option value="cancelled">已作废</option>
              </select>
            </label>
          </div>
        </div>
        {!list || list.items.length === 0 ? (
          <p className="dw-empty">暂无符合筛选条件的欠费结算单。</p>
        ) : (
          <div className="lw-table-wrap">
            <table className="dw-table lw-table">
              <thead>
                <tr>
                  <th>单号</th>
                  <th>客户</th>
                  <th>账龄截止日</th>
                  <th>账龄区间金额</th>
                  <th>结算总额</th>
                  <th>催收 / 车队进度</th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {list.items.map((row) => (
                  <tr key={row.document_id}>
                    <td>{row.document_no}</td>
                    <td>
                      {row.customer_name}
                      {row.contract_ref ? (
                        <small className="lw-sub">（{row.contract_ref}）</small>
                      ) : null}
                    </td>
                    <td>{row.as_of_date}</td>
                    <td>
                      <div className="lw-bucket-tags">
                        {agingBuckets
                          .filter((item) => (row.buckets[item] ?? 0) > 0)
                          .map((item) => (
                            <span key={item} className="lw-tag">
                              {agingBucketLabels[item]} {money(row.buckets[item])}
                            </span>
                          ))}
                      </div>
                    </td>
                    <td className="lw-num">{row.total_amount}</td>
                    <td className="lw-num">
                      {row.collection_count}
                      {row.followup && (
                        <div className="fleet-follow">
                          {row.followup.label}
                          {!['received', 'cancelled'].includes(row.followup.state) && (
                            <div>
                              {row.followup.overdue && <strong>逾期 </strong>}
                              {row.followup.due}
                            </div>
                          )}
                        </div>
                      )}
                    </td>
                    <td>
                      <StatusBadge
                        tone={entryStatusTone(row.status)}
                        text={row.status_label ?? row.status}
                      />
                    </td>
                    <td>
                      <div className="lw-actions">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void openDetail(row.document_id)}
                        >
                          查看
                        </button>
                        <button type="button" onClick={() => onOpenDocument(row.document_id)}>
                          在业务单据处理
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {list && list.total > list.items.length ? (
          <p className="lw-muted">
            当前显示 {list.items.length} / {list.total} 条，请使用客户或区间筛选缩小范围。
          </p>
        ) : null}
      </section>

      {detail ? (
        <section className="dw-panel lw-section">
          <div className="lw-section-head">
            <h3>
              欠费结算单详情 · {detail.document_no}{' '}
              <StatusBadge
                tone={entryStatusTone(detail.status)}
                text={detail.status_label ?? detail.status}
              />
            </h3>
            <div className="lw-actions">
              <button type="button" onClick={() => onOpenDocument(detail.id)}>
                在业务单据打开
              </button>
              <button type="button" onClick={() => setDetail(null)}>
                关闭详情
              </button>
            </div>
          </div>
          <div className="lw-kv">
            <div>
              <span>客户</span>
              <strong>{detail.arrears?.customer_name ?? detail.counterparts ?? '—'}</strong>
            </div>
            <div>
              <span>账龄截止日</span>
              <strong>{detail.arrears?.as_of_date ?? '—'}</strong>
            </div>
            <div>
              <span>合同/车位</span>
              <strong>{detail.arrears?.contract_ref || '—'}</strong>
            </div>
            <div>
              <span>结算总额</span>
              <strong>{detail.total_amount}</strong>
            </div>
            <div>
              <span>账龄快照合计</span>
              <strong>
                {detail.arrears?.aging_snapshot?.total_outstanding ??
                  (detail.arrears?.aging_snapshot?.total_outstanding_cents != null
                    ? money(detail.arrears.aging_snapshot.total_outstanding_cents)
                    : '—')}
              </strong>
            </div>
            <div>
              <span>版本</span>
              <strong>{detail.version}</strong>
            </div>
          </div>
          {detail.arrears?.aging_snapshot?.buckets ? (
            <div className="lw-bucket-tags">
              {agingBuckets.map((item) => (
                <span key={item} className="lw-tag">
                  {agingBucketLabels[item]}{' '}
                  {money(detail.arrears?.aging_snapshot?.buckets?.[item] ?? 0)}
                </span>
              ))}
            </div>
          ) : null}
          {detail.fleet ? (
            <FleetSettlement
              key={detail.id + ':' + detail.fleet.revision}
              detail={detail}
              state={detail.fleet}
              bookId={book.id}
              session={session}
              onUpdate={(data, message) => {
                setDetail((old) => (old?.id === detail.id ? data : old));
                if (message) setError(message);
                setRevision((v) => v + 1);
              }}
            />
          ) : (
            <p className="lw-muted">到“业务单据”上传原件、提交并交独立复核。</p>
          )}
          <div className="lw-subsection">
            <h4>催收记录（{collectionRecords.length}）</h4>
            {collectionRecords.length === 0 ? (
              <p className="lw-muted">尚无催收记录。</p>
            ) : (
              <ul className="lw-list">
                {collectionRecords.map((record, index) => (
                  <li key={`${record.record_date}-${index}`}>
                    <strong>{record.record_date}</strong> ·{' '}
                    {collectionChannelLabels[record.channel] ?? record.channel}
                    {record.contact ? ` · 联系人 ${record.contact}` : ''}
                    {record.note ? ` · ${record.note}` : ''}
                    {record.promise_date
                      ? ` · 承诺 ${record.promise_date} 回款${record.promise_amount ? ` ${record.promise_amount} 元` : ''}`
                      : ''}
                  </li>
                ))}
              </ul>
            )}
            {detail.status === 'draft' ? (
              <form className="lw-form" onSubmit={addCollection}>
                <div className="dw-form-grid lw-form-grid">
                  <Field
                    label="催收日期"
                    value={collection.record_date}
                    onChange={(value) => setCollection((prev) => ({ ...prev, record_date: value }))}
                    placeholder="YYYY-MM-DD"
                  />
                  <label className="dw-field">
                    <span>催收渠道</span>
                    <select
                      value={collection.channel}
                      onChange={(event) =>
                        setCollection((prev) => ({
                          ...prev,
                          channel: event.target.value as CollectionChannel,
                        }))
                      }
                    >
                      {collectionChannels
                        .filter(
                          (item) =>
                            !detail.fleet || (item !== 'signed' && item !== 'pending_signature'),
                        )
                        .map((item) => (
                          <option key={item} value={item}>
                            {collectionChannelLabels[item]}
                          </option>
                        ))}
                    </select>
                  </label>
                  <Field
                    label="联系人"
                    value={collection.contact}
                    onChange={(value) => setCollection((prev) => ({ ...prev, contact: value }))}
                  />
                  <Field
                    label="催收内容"
                    value={collection.note}
                    onChange={(value) => setCollection((prev) => ({ ...prev, note: value }))}
                  />
                  <Field
                    label="承诺回款日（可选）"
                    value={collection.promise_date}
                    onChange={(value) =>
                      setCollection((prev) => ({ ...prev, promise_date: value }))
                    }
                    placeholder="YYYY-MM-DD"
                  />
                  <Field
                    label="承诺金额（可选）"
                    value={collection.promise_amount}
                    onChange={(value) =>
                      setCollection((prev) => ({ ...prev, promise_amount: value }))
                    }
                    placeholder="0.00"
                  />
                </div>
                <div className="lw-actions">
                  <button type="submit" className="dw-primary" disabled={busy}>
                    登记催收记录
                  </button>
                </div>
              </form>
            ) : (
              <p className="lw-muted">只有草稿状态的欠费结算单可以登记催收记录。</p>
            )}
          </div>
          {detail.ledger_events && detail.ledger_events.length > 0 ? (
            <div className="lw-subsection">
              <h4>台账审计事件</h4>
              <ul className="lw-list">
                {detail.ledger_events
                  .filter((e) => e.action !== 'fleet_step')
                  .map((event, index) => (
                    <li key={`${event.created_at}-${index}`}>
                      {event.action} · {event.actor_id} · {event.created_at}
                    </li>
                  ))}
              </ul>
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}

// --------------------------------------------------------------------- B2

type PaymentEditState = {
  supplier_code: string;
  payee_account: string;
  invoice_status: InvoiceStatus;
  invoice_no: string;
  invoice_amount: string;
  budget_code: string;
  budget_amount: string;
  account_code: string;
  counter_account_code: string;
  auxiliaryText: string;
};

type PaymentMutationResponse = PaymentLedgerDetail & {
  document?: { id: string; document_no: string; status?: string };
  payment_order?: PaymentOrderSummary;
};

function formFromEntry(entry: PaymentLedgerEntry): PaymentEditState {
  return {
    supplier_code: entry.supplier_code ?? '',
    payee_account: entry.payee_account ?? '',
    invoice_status: isInvoiceStatus(entry.invoice_status) ? entry.invoice_status : 'none',
    invoice_no: entry.invoice_no ?? '',
    invoice_amount: entry.invoice_amount ?? '',
    budget_code: entry.budget_code ?? '',
    budget_amount: entry.budget_amount ?? '',
    account_code: entry.account_code ?? '',
    counter_account_code: entry.counter_account_code ?? '',
    auxiliaryText: JSON.stringify(entry.auxiliary ?? {}),
  };
}

function rowPayload(row: PaymentLedgerRowDraft) {
  return {
    source_ref: row.source_ref.trim(),
    oa_snapshot_id: row.oa_snapshot_id.trim() || null,
    oa_event_id: row.oa_event_id.trim(),
    supplier_name: row.supplier_name.trim(),
    supplier_code: row.supplier_code.trim(),
    payee_account: row.payee_account.trim(),
    amount: row.amount.trim(),
    payment_date: row.payment_date.trim(),
    invoice_status: row.invoice_status,
    invoice_no: row.invoice_no.trim(),
    invoice_amount: row.invoice_amount.trim() || null,
    budget_code: row.budget_code.trim(),
    budget_amount: row.budget_amount.trim() || null,
    account_code: row.account_code.trim(),
    counter_account_code: row.counter_account_code.trim(),
    source_url: row.source_url.trim(),
  };
}

function PaymentFundingPanel({
  book,
  session,
  policy,
  sources,
  loaded,
  loadError,
  onRefresh,
}: {
  book: Book;
  session: Session;
  policy: FundingPolicyView | null;
  sources: FundingSourceView[];
  loaded: boolean;
  loadError: string;
  onRefresh: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [reviewAction, setReviewAction] = useState<Record<string, 'payable' | 'closed'>>({});
  const [reviewReason, setReviewReason] = useState<Record<string, string>>({});
  const [settleAmount, setSettleAmount] = useState<Record<string, string>>({});
  const [settleRef, setSettleRef] = useState<Record<string, string>>({});
  const [settleNote, setSettleNote] = useState<Record<string, string>>({});
  const mode = policy?.mode ?? 'legacy';
  const canReview = Boolean(book.permissions.review || book.permissions.manage);
  const canSettle = Boolean(book.permissions.pay || book.permissions.edit);

  async function run(action: () => Promise<string>) {
    if (busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const message = await action();
      setNotice(message);
      onRefresh();
    } catch (problem) {
      setError(errorMessage(problem));
    } finally {
      setBusy(false);
    }
  }

  function submitReview(source: FundingSourceView) {
    const reason = (reviewReason[source.id] ?? '').trim();
    if (reason.length < 3) {
      setError('处理人工核查来源必须写明理由（至少 3 个字）。');
      return;
    }
    const action = reviewAction[source.id] ?? 'payable';
    void run(async () => {
      await api(
        `/treasury/funding/sources/${encodeURIComponent(source.id)}/review?book_id=${encodeURIComponent(book.id)}`,
        session,
        { method: 'POST', body: { action, reason } },
      );
      setReviewReason((prev) => ({ ...prev, [source.id]: '' }));
      return `来源 ${source.source_key} 人工核查已处理为「${action === 'payable' ? '可付款' : '已关闭'}」。`;
    });
  }

  function submitSettlement(source: FundingSourceView, kind: 'paid' | 'refund') {
    const raw = (settleAmount[source.id] ?? '').trim();
    if (!/^\d+(\.\d{1,2})?$/.test(raw) || Number(raw) <= 0) {
      setError('结算金额应为大于 0 的金额，最多两位小数，例如 120.00。');
      return;
    }
    const parsedCents = parseYuanToCents(raw);
    if (parsedCents === null) {
      setError('结算金额应为大于 0 的金额，最多两位小数，例如 120.00。');
      return;
    }
    const amountCents = Number(parsedCents);
    const receipt = (settleRef[source.id] ?? '').trim();
    if (!receipt) {
      setError('请填写实际回单号，重复登记请沿用原号。');
      return;
    }
    const note = (settleNote[source.id] ?? '').trim();
    void run(async () => {
      await api(
        `/treasury/funding/sources/${encodeURIComponent(source.id)}/settlement?book_id=${encodeURIComponent(book.id)}`,
        session,
        {
          method: 'POST',
          body: {
            kind,
            amount_cents: amountCents,
            note,
            receipt_key: receipt,
            request_key: `manual:${kind}:${receipt}`,
          },
        },
      );
      setSettleRef((prev) => ({ ...prev, [source.id]: '' }));
      setSettleAmount((prev) => ({ ...prev, [source.id]: '' }));
      setSettleNote((prev) => ({ ...prev, [source.id]: '' }));
      return `来源 ${source.source_key} 已登记${kind === 'paid' ? '付款' : '退款'} ${money(amountCents)} 元。`;
    });
  }

  return (
    <section className="dw-panel lw-section" aria-label="资金来源与结算">
      <div className="lw-section-head">
        <h3>资金来源与结算</h3>
        <span className="lw-muted">
          当前资金策略：{mode === 'explicit' ? '显式资金授权' : '历史兼容（legacy）'}。
          {mode === 'explicit'
            ? '显式账套制单付款必须关联可付款来源并取得显式资金授权。'
            : '历史兼容账套保留原付款流程；来源已付款时不得重复发起付款。'}
        </span>
      </div>
      {loadError ? (
        <div className="dw-alert" role="alert">
          {loadError}
        </div>
      ) : null}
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
      {!loaded ? (
        <p className="dw-empty">正在加载资金来源…</p>
      ) : sources.length === 0 ? (
        <p className="dw-empty">本账套尚无付款来源登记。</p>
      ) : (
        <div className="lw-table-wrap">
          <table className="dw-table lw-table lw-table-wide">
            <thead>
              <tr>
                <th>来源引用</th>
                <th>供应商 / 收款账号</th>
                <th>核准金额</th>
                <th>已付 / 在途占用 / 可用</th>
                <th>审批</th>
                <th>来源 / 结算状态</th>
                <th>人工核查与结算登记</th>
              </tr>
            </thead>
            <tbody>
              {sources.map((source) => {
                const payableEnabled =
                  source.source_status !== 'already_paid' && source.source_status !== 'closed';
                const refundEnabled = source.paid_amount_cents > 0;
                const reasonValue = reviewReason[source.id] ?? '';
                return (
                  <tr key={source.id}>
                    <td>
                      <div>{source.source_ref || source.source_key}</div>
                      <small className="lw-sub">{source.source_key}</small>
                    </td>
                    <td>
                      <div>{source.supplier_name || '—'}</div>
                      {source.payee_account ? (
                        <small className="lw-sub">{source.payee_account}</small>
                      ) : (
                        <span className="lw-warn">缺少收款账号</span>
                      )}
                    </td>
                    <td className="lw-num">{money(source.approved_amount_cents)}</td>
                    <td className="lw-num">
                      {money(source.paid_amount_cents)} / {money(source.reserved_cents)} /{' '}
                      {money(source.available_cents)}
                    </td>
                    <td>
                      {source.approval_status === 'approved' ? '已批准' : source.approval_status}
                    </td>
                    <td>
                      <StatusBadge
                        tone={
                          source.source_status === 'payable'
                            ? 'ok'
                            : source.source_status === 'already_paid'
                              ? 'info'
                              : source.source_status === 'manual_review'
                                ? 'warn'
                                : 'muted'
                        }
                        text={
                          fundingSourceStatusLabels[source.source_status] ?? source.source_status
                        }
                      />
                      <small className="lw-sub">
                        {fundingSettlementLabels[source.settlement_status] ??
                          source.settlement_status}
                      </small>
                      {source.review_reason ? (
                        <div className="lw-warn lw-reason">{source.review_reason}</div>
                      ) : null}
                    </td>
                    <td>
                      {canReview && source.source_status === 'manual_review' ? (
                        <div className="lw-actions">
                          <select
                            aria-label={`人工核查处理-${source.source_key}`}
                            value={reviewAction[source.id] ?? 'payable'}
                            disabled={busy}
                            onChange={(event) =>
                              setReviewAction((prev) => ({
                                ...prev,
                                [source.id]: event.target.value === 'closed' ? 'closed' : 'payable',
                              }))
                            }
                          >
                            <option value="payable">核准为可付款</option>
                            <option value="closed">关闭来源</option>
                          </select>
                          <input
                            aria-label={`人工核查理由-${source.source_key}`}
                            placeholder="处理理由（至少 3 字）"
                            value={reasonValue}
                            disabled={busy}
                            onChange={(event) =>
                              setReviewReason((prev) => ({
                                ...prev,
                                [source.id]: event.target.value,
                              }))
                            }
                          />
                          <button
                            type="button"
                            disabled={busy || reasonValue.trim().length < 3}
                            onClick={() => submitReview(source)}
                          >
                            处理人工核查
                          </button>
                        </div>
                      ) : null}
                      {canSettle ? (
                        <div className="lw-actions">
                          <input
                            aria-label={`结算金额-${source.source_key}`}
                            placeholder="金额（元）"
                            value={settleAmount[source.id] ?? ''}
                            disabled={busy}
                            onChange={(event) =>
                              setSettleAmount((prev) => ({
                                ...prev,
                                [source.id]: event.target.value,
                              }))
                            }
                          />
                          <input
                            aria-label={`业务回单号-${source.source_key}`}
                            placeholder="业务回单号（必填）"
                            maxLength={120}
                            value={settleRef[source.id] ?? ''}
                            disabled={busy}
                            onChange={(event) => {
                              const value = event.target.value;
                              setSettleRef((prev) => ({ ...prev, [source.id]: value }));
                            }}
                          />
                          <input
                            aria-label={`结算备注-${source.source_key}`}
                            placeholder="备注（可选）"
                            value={settleNote[source.id] ?? ''}
                            disabled={busy}
                            onChange={(event) =>
                              setSettleNote((prev) => ({
                                ...prev,
                                [source.id]: event.target.value,
                              }))
                            }
                          />
                          <button
                            type="button"
                            disabled={
                              busy || !payableEnabled || !(settleAmount[source.id] ?? '').trim()
                            }
                            onClick={() => submitSettlement(source, 'paid')}
                          >
                            登记已付
                          </button>
                          <button
                            type="button"
                            disabled={
                              busy || !refundEnabled || !(settleAmount[source.id] ?? '').trim()
                            }
                            onClick={() => submitSettlement(source, 'refund')}
                          >
                            登记退款
                          </button>
                        </div>
                      ) : null}
                      {!canReview && !canSettle ? (
                        <small className="lw-sub">当前账号只读，无人工核查或结算登记权限。</small>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="lw-muted">
        已付款来源不可重新开放或再次发起付款；退款登记后来源转入人工复核；来源核准、结算与冲突规则由后端最终校验。
      </p>
    </section>
  );
}

function PaymentPanel({ book, session, onOpenDocument }: PanelProps) {
  const [period, setPeriod] = useState(book.period);
  const [supplier, setSupplier] = useState('');
  const [status, setStatus] = useState('');
  const [exceptionOnly, setExceptionOnly] = useState(false);
  const [scope, setScope] = useState<'book' | 'firm'>('book');
  const [list, setList] = useState<PaymentLedgerListResponse | null>(null);
  const [listLoading, setListLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [detail, setDetail] = useState<PaymentLedgerDetail | null>(null);
  const [editForm, setEditForm] = useState<PaymentEditState | null>(null);
  const [fundingPolicy, setFundingPolicy] = useState<FundingPolicyView | null>(null);
  const [fundingSources, setFundingSources] = useState<FundingSourceView[]>([]);
  const [fundingLoaded, setFundingLoaded] = useState(false);
  const [fundingError, setFundingError] = useState('');
  const [fundingRevision, setFundingRevision] = useState(0);
  const [lastDocument, setLastDocument] = useState<{ id: string; document_no: string } | null>(
    null,
  );

  const [importSource, setImportSource] = useState<PaymentSourceType>('oa_paid_list');
  const [draft, setDraft] = useState<PaymentLedgerRowDraft>(() =>
    emptyPaymentRowDraft(book.period),
  );
  const [rows, setRows] = useState<PaymentLedgerRowDraft[]>([]);
  const [checkResult, setCheckResult] = useState<{
    items: {
      row: number;
      supplier_name: string;
      amount_cents: number;
      payment_date: string;
      duplicate: boolean;
      duplicate_of: string | null;
      duplicate_in_batch: boolean;
      reasons: string[];
    }[];
  } | null>(null);
  const [importResult, setImportResult] = useState<PaymentLedgerImportResult | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    if (scope === 'firm' && !book.company_id) {
      setError('当前账套未关联公司，无法按公司查询付款台账。');
      return;
    }
    setListLoading(true);
    const query =
      scope === 'book'
        ? buildQueryString({
            period,
            supplier: supplier.trim(),
            status,
            exception_only: exceptionOnly,
            limit: 50,
          })
        : buildQueryString({
            company_id: book.company_id,
            period,
            supplier: supplier.trim(),
            status,
            limit: 50,
          });
    const path =
      scope === 'book' ? `/books/${book.id}/payment-ledger?${query}` : `/payment-ledger?${query}`;
    api<PaymentLedgerListResponse>(path, session, { signal: controller.signal })
      .then((data) => setList(data))
      .catch((err) => {
        if (isAbort(err)) return;
        setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setListLoading(false);
      });
    return () => controller.abort();
  }, [scope, book.id, book.company_id, period, supplier, status, exceptionOnly, revision, session]);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      api<FundingPolicyView>(
        `/treasury/funding/policy?book_id=${encodeURIComponent(book.id)}`,
        session,
        { signal: controller.signal },
      ),
      api<FundingSourceListResponse>(
        `/treasury/funding/sources?book_id=${encodeURIComponent(book.id)}&limit=100`,
        session,
        { signal: controller.signal },
      ),
    ])
      .then(([policy, sourceList]) => {
        setFundingPolicy(policy);
        setFundingSources(sourceList.items ?? []);
        setFundingError('');
        setFundingLoaded(true);
      })
      .catch((err) => {
        if (isAbort(err)) return;
        setFundingError(errorMessage(err));
        setFundingLoaded(true);
      });
    return () => controller.abort();
  }, [book.id, fundingRevision, session]);

  async function run(action: () => Promise<string | void>) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const message = await action();
      if (message) setNotice(message);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function loadDetail(entryId: string, bookId = book.id) {
    const data = await api<PaymentLedgerDetail>(
      `/books/${bookId}/payment-ledger/${entryId}`,
      session,
    );
    setDetail(data);
    setEditForm(formFromEntry(data.entry));
  }

  function addRow() {
    setError('');
    setNotice('');
    if (!draft.supplier_name.trim()) {
      setError('请填写供应商名称。');
      return;
    }
    if (!draft.amount.trim() || !/^\d+(\.\d{1,2})?$/.test(draft.amount.trim())) {
      setError('金额格式应为非负数字，最多两位小数，例如 120.00。');
      return;
    }
    if (!/^20\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/.test(draft.payment_date.trim())) {
      setError('付款日期格式应为 YYYY-MM-DD。');
      return;
    }
    if (rows.length >= 200) {
      setError('单次最多导入 200 行。');
      return;
    }
    setRows((prev) => [...prev, draft]);
    setDraft(emptyPaymentRowDraft(book.period));
  }

  async function importRows() {
    await run(async () => {
      if (rows.length === 0) throw new Error('请先添加至少一行付款台账数据。');
      const data = await api<PaymentLedgerImportResult>(
        `/books/${book.id}/payment-ledger/import`,
        session,
        { method: 'POST', body: { source_type: importSource, rows: rows.map(rowPayload) } },
      );
      setImportResult(data);
      setRows([]);
      setCheckResult(null);
      setRevision((value) => value + 1);
      return `导入完成：已导入 ${data.imported} 行，异常 ${data.exception} 行，查重命中 ${data.duplicates} 行，合计 ${money(data.total_cents)} 元。异常行与重复行保留可见，补全科目映射并排除重复后才能生成单据。`;
    });
  }

  async function checkDuplicates() {
    await run(async () => {
      if (rows.length === 0) throw new Error('请先添加至少一行付款台账数据。');
      const data = await api<{
        items: {
          row: number;
          supplier_name: string;
          amount_cents: number;
          payment_date: string;
          duplicate: boolean;
          duplicate_of: string | null;
          duplicate_in_batch: boolean;
          reasons: string[];
        }[];
      }>(`/books/${book.id}/payment-ledger/check-duplicates`, session, {
        method: 'POST',
        body: { source_type: importSource, rows: rows.map(rowPayload) },
      });
      setCheckResult(data);
      const hits = data.items.filter((item) => item.duplicate).length;
      return `查重完成：${data.items.length} 行中命中 ${hits} 行重复。`;
    });
  }

  async function saveEntry() {
    if (!detail || !editForm) return;
    const entry = detail.entry;
    await run(async () => {
      const auxiliary = parseAuxiliaryText(editForm.auxiliaryText);
      if (!auxiliary.ok) throw new Error(auxiliary.message);
      const data = await api<PaymentMutationResponse>(
        `/books/${book.id}/payment-ledger/${entry.id}`,
        session,
        {
          method: 'PATCH',
          body: {
            expected_version: entry.version,
            supplier_code: editForm.supplier_code.trim(),
            payee_account: editForm.payee_account.trim(),
            invoice_status: editForm.invoice_status,
            invoice_no: editForm.invoice_no.trim(),
            invoice_amount: editForm.invoice_amount.trim() || '0.00',
            budget_code: editForm.budget_code.trim(),
            budget_amount: editForm.budget_amount.trim() || '0.00',
            account_code: editForm.account_code.trim(),
            counter_account_code: editForm.counter_account_code.trim(),
            auxiliary: auxiliary.value,
          },
        },
      );
      setDetail({ entry: data.entry, events: data.events });
      setEditForm(formFromEntry(data.entry));
      setRevision((value) => value + 1);
      return `台账记录已更新为 ${data.entry.status_label ?? data.entry.status}（版本 ${data.entry.version}）。`;
    });
  }

  async function createDocument() {
    if (!detail) return;
    const entry = detail.entry;
    await run(async () => {
      const data = await api<PaymentMutationResponse>(
        `/books/${book.id}/payment-ledger/${entry.id}/document`,
        session,
        { method: 'POST', body: { expected_version: entry.version } },
      );
      setDetail({ entry: data.entry, events: data.events });
      setEditForm(formFromEntry(data.entry));
      if (data.document)
        setLastDocument({ id: data.document.id, document_no: data.document.document_no });
      setRevision((value) => value + 1);
      if (entry.source_type === 'oa_paid_list') {
        return '已生成已付单据草稿，请在“业务单据”提交独立复核。已付款项不得再次付款。';
      }
      return `已生成付款台账单据${data.document ? ` ${data.document.document_no}` : ''}（草稿），请到“业务单据”提交并完成独立复核；复核批准后才能制单付款。`;
    });
  }

  async function createPaymentOrder() {
    if (!detail) return;
    const entry = detail.entry;
    await run(async () => {
      const data = await api<PaymentMutationResponse>(
        `/books/${book.id}/payment-ledger/${entry.id}/payment-order`,
        session,
        { method: 'POST', body: { expected_version: entry.version } },
      );
      setDetail({ entry: data.entry, events: data.events });
      setEditForm(formFromEntry(data.entry));
      setRevision((value) => value + 1);
      return `已生成付款指令 ${data.payment_order?.id ?? ''}（待独立复核批准），制单人与审批人必须为不同用户。`;
    });
  }

  async function approvePayment() {
    if (!detail?.entry.payment_order) return;
    const order = detail.entry.payment_order;
    await run(async () => {
      await api(`/treasury/payment-orders/${order.id}/approve`, session, {
        method: 'POST',
        body: {},
      });
      await loadDetail(detail.entry.id, detail.entry.book_id || book.id);
      setRevision((value) => value + 1);
      return `付款指令 ${order.id} 已批准。`;
    });
  }

  const entries = list?.items ?? [];
  const permissions = {
    edit: book.permissions.edit,
    pay: book.permissions.pay === true,
    approve_payment: book.permissions.approve_payment === true,
  };
  const detailEntry = detail?.entry;
  const detailBookMatches = detailEntry ? (detailEntry.book_id || book.id) === book.id : false;
  const actionState = detailEntry ? paymentEntryActionState(detailEntry, permissions) : null;
  const order = detailEntry?.payment_order ?? null;
  const fundingMode = fundingPolicy?.mode ?? 'legacy';
  const detailFundingSource =
    detailEntry &&
    (detailEntry as PaymentLedgerEntry & { funding_source_id?: string | null }).funding_source_id
      ? (fundingSources.find(
          (source) =>
            source.id ===
            (detailEntry as PaymentLedgerEntry & { funding_source_id?: string | null })
              .funding_source_id,
        ) ?? null)
      : null;
  const detailFundingId =
    (detailEntry as (PaymentLedgerEntry & { funding_source_id?: string | null }) | undefined)
      ?.funding_source_id ?? null;
  const fundingGate = detailEntry
    ? paymentOrderFundingGate(
        { funding_source_id: detailFundingId },
        fundingMode,
        detailFundingSource,
      )
    : null;
  const orderFundingBlocked = Boolean(
    fundingGate?.blockedReason && (detailFundingId || fundingMode === 'explicit'),
  );

  return (
    <div className="lw-panel">
      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
          {lastDocument ? (
            <>
              {' '}
              <button type="button" onClick={() => onOpenDocument(lastDocument.id)}>
                在业务单据打开 {lastDocument.document_no}
              </button>
            </>
          ) : null}
        </div>
      ) : null}

      <section className="dw-panel lw-section">
        <div className="lw-section-head">
          <h3>查询付款台账</h3>
          <div className="lw-filters">
            <label className="dw-field">
              <span>查询范围</span>
              <select
                value={scope}
                onChange={(event) => setScope(event.target.value === 'firm' ? 'firm' : 'book')}
              >
                <option value="book">当前账套</option>
                <option value="firm">按公司（跨账套只读）</option>
              </select>
            </label>
            <Field label="期间" value={period} onChange={setPeriod} placeholder="YYYY-MM" />
            <Field
              label="供应商"
              value={supplier}
              onChange={setSupplier}
              placeholder="名称关键字"
            />
            <label className="dw-field">
              <span>台账状态</span>
              <select value={status} onChange={(event) => setStatus(event.target.value)}>
                <option value="">全部状态</option>
                {Object.entries(paymentEntryStatusLabels).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-check">
              <input
                type="checkbox"
                checked={exceptionOnly}
                disabled={scope === 'firm'}
                onChange={(event) => setExceptionOnly(event.target.checked)}
              />
              <span>仅看异常行</span>
            </label>
          </div>
        </div>
        {listLoading && !list ? (
          <p className="dw-empty">正在加载付款台账…</p>
        ) : entries.length === 0 ? (
          <p className="dw-empty">当前条件下没有付款台账记录。</p>
        ) : (
          <div className="lw-table-wrap">
            <table className="dw-table lw-table lw-table-wide">
              <thead>
                <tr>
                  <th>付款日期</th>
                  <th>供应商</th>
                  <th>金额</th>
                  <th>来源 / OA 记录</th>
                  <th>发票与预算</th>
                  <th>核算映射</th>
                  <th>状态 / 异常原因</th>
                  <th>单据 / 付款指令</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry) => {
                  const isCurrentBook = (entry.book_id || book.id) === book.id;
                  const sourceUrl = safeSourceUrl(entry.source_url ?? entry.oa_link?.source_url);
                  const rowFundingId =
                    (entry as PaymentLedgerEntry & { funding_source_id?: string | null })
                      .funding_source_id ?? null;
                  const rowFundingSource = rowFundingId
                    ? (fundingSources.find((source) => source.id === rowFundingId) ?? null)
                    : null;
                  return (
                    <tr key={entry.id}>
                      <td>{entry.payment_date}</td>
                      <td>
                        {entry.supplier_name}
                        {entry.supplier_code ? (
                          <small className="lw-sub">（{entry.supplier_code}）</small>
                        ) : null}
                      </td>
                      <td className="lw-num">{entry.amount}</td>
                      <td>
                        <div>
                          {paymentSourceTypeLabels[entry.source_type as PaymentSourceType] ??
                            entry.source_type}
                        </div>
                        {entry.source_ref ? (
                          <small className="lw-sub">{entry.source_ref}</small>
                        ) : null}
                        {entry.oa_event_id || entry.oa_snapshot_id ? (
                          <small className="lw-sub">
                            OA {entry.oa_event_id || entry.oa_snapshot_id}
                            {entry.oa_line_no ? ` · 行 ${entry.oa_line_no}` : ''}
                          </small>
                        ) : null}
                        {rowFundingId ? (
                          <small className="lw-sub">
                            资金来源：
                            {rowFundingSource
                              ? `${rowFundingSource.source_ref || rowFundingSource.source_key} · ${
                                  fundingSourceStatusLabels[rowFundingSource.source_status] ??
                                  rowFundingSource.source_status
                                } / ${
                                  fundingSettlementLabels[rowFundingSource.settlement_status] ??
                                  rowFundingSource.settlement_status
                                }`
                              : rowFundingId}
                          </small>
                        ) : (
                          <small className="lw-sub">未关联资金来源</small>
                        )}
                        {sourceUrl ? (
                          <a className="lw-link" href={sourceUrl} target="_blank" rel="noreferrer">
                            跳转原 OA 记录
                          </a>
                        ) : (
                          <small className="lw-sub">未提供原 OA 链接</small>
                        )}
                      </td>
                      <td>
                        <div>
                          {invoiceStatusLabels[entry.invoice_status as InvoiceStatus] ??
                            entry.invoice_status ??
                            '—'}
                          {entry.invoice_no ? ` · ${entry.invoice_no}` : ''}
                        </div>
                        {entry.invoice_amount ? (
                          <small className="lw-sub">票面 {entry.invoice_amount}</small>
                        ) : null}
                        {entry.budget_code ? (
                          <small className="lw-sub">
                            预算 {entry.budget_code}
                            {entry.budget_amount ? ` / ${entry.budget_amount}` : ''}
                          </small>
                        ) : null}
                      </td>
                      <td>
                        {entry.account_code && entry.counter_account_code ? (
                          <span className="lw-code">
                            {entry.account_code} / {entry.counter_account_code}
                          </span>
                        ) : (
                          <span className="lw-warn">缺少核算科目映射</span>
                        )}
                      </td>
                      <td>
                        <StatusBadge
                          tone={entryStatusTone(entry.status)}
                          text={
                            entry.status_label ??
                            paymentEntryStatusLabels[
                              entry.status as keyof typeof paymentEntryStatusLabels
                            ] ??
                            entry.status
                          }
                        />
                        {entry.exception_reason ? (
                          <div className="lw-warn lw-reason">{entry.exception_reason}</div>
                        ) : null}
                        {entry.duplicate_of ? (
                          <small className="lw-sub">重复于 {entry.duplicate_of}</small>
                        ) : null}
                      </td>
                      <td>
                        {entry.document ? (
                          <div>
                            {entry.document.document_no}{' '}
                            <small className="lw-sub">
                              {entry.document.status_label ?? entry.document.status}
                            </small>
                          </div>
                        ) : (
                          <small className="lw-sub">未生成单据</small>
                        )}
                        {entry.payment_order ? (
                          <small className="lw-sub">付款指令：{entry.payment_order.status}</small>
                        ) : null}
                      </td>
                      <td>
                        <div className="lw-actions">
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() =>
                              void run(async () => loadDetail(entry.id, entry.book_id || book.id))
                            }
                          >
                            查看
                          </button>
                          {isCurrentBook &&
                          entry.document &&
                          entry.document.status === 'approved' ? (
                            <button
                              type="button"
                              onClick={() => onOpenDocument(entry.document!.id)}
                            >
                              在业务单据查看
                            </button>
                          ) : null}
                        </div>
                        {scope === 'firm' && !isCurrentBook ? (
                          <small className="lw-sub">切换账套后可操作</small>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {list && list.total > entries.length ? (
          <p className="lw-muted">
            当前显示 {entries.length} / {list.total} 条，请使用期间、供应商或状态筛选缩小范围。
          </p>
        ) : null}
      </section>

      <section className="dw-panel lw-section">
        <div className="lw-section-head">
          <h3>承接 OA 已付款清单 / 付款申请</h3>
          <span className="lw-muted">
            逐行导入、自动查重、异常行可见；预算、核算科目与发票状态挂接到台账行。
          </span>
        </div>
        <details className="lw-details">
          <summary>新增导入行（{rows.length} 行待导入）</summary>
          <div className="lw-filters">
            <label className="dw-field">
              <span>来源类型</span>
              <select
                value={importSource}
                onChange={(event) =>
                  setImportSource(
                    paymentSourceTypes.includes(event.target.value as PaymentSourceType)
                      ? (event.target.value as PaymentSourceType)
                      : 'manual',
                  )
                }
              >
                {paymentSourceTypes.map((item) => (
                  <option key={item} value={item}>
                    {paymentSourceTypeLabels[item]}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="dw-form-grid lw-form-grid">
            <Field
              label="OA 来源引用（单号/行 ID）"
              value={draft.source_ref}
              onChange={(value) => setDraft((prev) => ({ ...prev, source_ref: value }))}
              placeholder="例如 OA-2026-10-001"
            />
            <Field
              label="OA 事件号"
              value={draft.oa_event_id}
              onChange={(value) => setDraft((prev) => ({ ...prev, oa_event_id: value }))}
            />
            <Field
              label="OA 快照 ID（可选）"
              value={draft.oa_snapshot_id}
              onChange={(value) => setDraft((prev) => ({ ...prev, oa_snapshot_id: value }))}
            />
            <Field
              label="供应商名称"
              value={draft.supplier_name}
              onChange={(value) => setDraft((prev) => ({ ...prev, supplier_name: value }))}
            />
            <Field
              label="供应商编码"
              value={draft.supplier_code}
              onChange={(value) => setDraft((prev) => ({ ...prev, supplier_code: value }))}
            />
            <Field
              label="收款账号"
              value={draft.payee_account}
              onChange={(value) => setDraft((prev) => ({ ...prev, payee_account: value }))}
            />
            <Field
              label="付款金额"
              value={draft.amount}
              onChange={(value) => setDraft((prev) => ({ ...prev, amount: value }))}
              placeholder="0.00"
            />
            <Field
              label="付款日期"
              value={draft.payment_date}
              onChange={(value) => setDraft((prev) => ({ ...prev, payment_date: value }))}
              placeholder="YYYY-MM-DD"
            />
            <label className="dw-field">
              <span>发票状态</span>
              <select
                value={draft.invoice_status}
                onChange={(event) =>
                  setDraft((prev) => ({
                    ...prev,
                    invoice_status: isInvoiceStatus(event.target.value)
                      ? event.target.value
                      : 'none',
                  }))
                }
              >
                {invoiceStatuses.map((item) => (
                  <option key={item} value={item}>
                    {invoiceStatusLabels[item]}
                  </option>
                ))}
              </select>
            </label>
            <Field
              label="发票号"
              value={draft.invoice_no}
              onChange={(value) => setDraft((prev) => ({ ...prev, invoice_no: value }))}
            />
            <Field
              label="发票金额"
              value={draft.invoice_amount}
              onChange={(value) => setDraft((prev) => ({ ...prev, invoice_amount: value }))}
              placeholder="0.00"
            />
            <Field
              label="预算编号"
              value={draft.budget_code}
              onChange={(value) => setDraft((prev) => ({ ...prev, budget_code: value }))}
            />
            <Field
              label="预算金额"
              value={draft.budget_amount}
              onChange={(value) => setDraft((prev) => ({ ...prev, budget_amount: value }))}
              placeholder="0.00"
            />
            <Field
              label="借方核算科目"
              value={draft.account_code}
              onChange={(value) => setDraft((prev) => ({ ...prev, account_code: value }))}
              placeholder="费用/资产科目"
            />
            <Field
              label="贷方核算科目"
              value={draft.counter_account_code}
              onChange={(value) => setDraft((prev) => ({ ...prev, counter_account_code: value }))}
              placeholder="银行存款/应付科目"
            />
            <Field
              label="原 OA 记录链接（http/https）"
              value={draft.source_url}
              onChange={(value) => setDraft((prev) => ({ ...prev, source_url: value }))}
              placeholder="https://oa.example/..."
            />
          </div>
          <div className="lw-actions">
            <button type="button" onClick={addRow} disabled={busy}>
              加入待导入列表
            </button>
          </div>
        </details>
        {rows.length > 0 ? (
          <div className="lw-table-wrap">
            <table className="dw-table lw-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>来源引用</th>
                  <th>供应商</th>
                  <th>金额</th>
                  <th>付款日期</th>
                  <th>发票</th>
                  <th>科目</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row, index) => (
                  <tr key={`${index}-${row.source_ref}-${row.supplier_name}`}>
                    <td>{index + 1}</td>
                    <td>{row.source_ref || '自动生成'}</td>
                    <td>{row.supplier_name}</td>
                    <td className="lw-num">{row.amount}</td>
                    <td>{row.payment_date}</td>
                    <td>{invoiceStatusLabels[row.invoice_status]}</td>
                    <td>
                      {row.account_code && row.counter_account_code
                        ? `${row.account_code} / ${row.counter_account_code}`
                        : '待补全'}
                    </td>
                    <td>
                      <button
                        type="button"
                        onClick={() => setRows((prev) => prev.filter((_, i) => i !== index))}
                        disabled={busy}
                      >
                        移除
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="lw-muted">
            尚未添加待导入行。单次最多 200 行，金额与日期由服务端逐分校验。
          </p>
        )}
        <div className="lw-actions">
          <button
            type="button"
            className="dw-primary"
            disabled={busy || rows.length === 0}
            onClick={() => void importRows()}
          >
            导入并查重
          </button>
          <button
            type="button"
            disabled={busy || rows.length === 0}
            onClick={() => void checkDuplicates()}
          >
            仅查重预览
          </button>
        </div>
        {importResult ? (
          <p className="lw-muted">
            最近一次导入：导入 {importResult.imported} 行、异常 {importResult.exception}{' '}
            行、查重命中 {importResult.duplicates} 行，合计 {money(importResult.total_cents)} 元。
          </p>
        ) : null}
        {checkResult ? (
          <div className="lw-subsection">
            <h4>查重预览</h4>
            <ul className="lw-list">
              {checkResult.items.map((item) => (
                <li key={item.row}>
                  第 {item.row} 行 · {item.supplier_name} · {money(item.amount_cents)} ·{' '}
                  {item.payment_date} ·{' '}
                  {item.duplicate
                    ? `重复${item.duplicate_in_batch ? '（本次批次内）' : ''}${item.duplicate_of ? `（已存在 ${item.duplicate_of}）` : ''}`
                    : '未重复'}
                  {item.reasons.length > 0 ? ` · 提示：${item.reasons.join('；')}` : ''}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </section>

      <PaymentFundingPanel
        book={book}
        session={session}
        policy={fundingPolicy}
        sources={fundingSources}
        loaded={fundingLoaded}
        loadError={fundingError}
        onRefresh={() => {
          setFundingRevision((value) => value + 1);
          setRevision((value) => value + 1);
        }}
      />

      {detail && detailEntry ? (
        <section className="dw-panel lw-section">
          <div className="lw-section-head">
            <h3>
              台账记录详情 · {detailEntry.supplier_name}{' '}
              <StatusBadge
                tone={entryStatusTone(detailEntry.status)}
                text={detailEntry.status_label ?? detailEntry.status}
              />
            </h3>
            <div className="lw-actions">
              {detailBookMatches && detailEntry.document ? (
                <button type="button" onClick={() => onOpenDocument(detailEntry.document!.id)}>
                  在业务单据打开 {detailEntry.document.document_no}
                </button>
              ) : null}
              <button type="button" onClick={() => setDetail(null)}>
                关闭详情
              </button>
            </div>
          </div>
          <div className="lw-kv">
            <div>
              <span>期间 / 付款日期</span>
              <strong>
                {detailEntry.period} / {detailEntry.payment_date}
              </strong>
            </div>
            <div>
              <span>金额</span>
              <strong>{detailEntry.amount}</strong>
            </div>
            <div>
              <span>来源</span>
              <strong>
                {paymentSourceTypeLabels[detailEntry.source_type as PaymentSourceType] ??
                  detailEntry.source_type}
                {detailEntry.source_ref ? ` · ${detailEntry.source_ref}` : ''}
              </strong>
            </div>
            <div>
              <span>OA 记录</span>
              <strong>
                {detailEntry.oa_event_id || detailEntry.oa_snapshot_id || '未挂接'}
                {detailEntry.oa_line_no ? ` · 行 ${detailEntry.oa_line_no}` : ''}
              </strong>
            </div>
            <div>
              <span>异常原因</span>
              <strong>{detailEntry.exception_reason || '无'}</strong>
            </div>
            <div>
              <span>资金来源</span>
              <strong>
                {detailFundingId
                  ? detailFundingSource
                    ? `${detailFundingSource.source_key} · ${
                        fundingSourceStatusLabels[detailFundingSource.source_status] ??
                        detailFundingSource.source_status
                      } / ${
                        fundingSettlementLabels[detailFundingSource.settlement_status] ??
                        detailFundingSource.settlement_status
                      }`
                    : detailFundingId
                  : '未关联来源（历史兼容）'}
              </strong>
            </div>
            <div>
              <span>版本</span>
              <strong>{detailEntry.version}</strong>
            </div>
          </div>
          {safeSourceUrl(detailEntry.source_url ?? detailEntry.oa_link?.source_url) ? (
            <a
              className="lw-link"
              href={safeSourceUrl(detailEntry.source_url ?? detailEntry.oa_link?.source_url)}
              target="_blank"
              rel="noreferrer"
            >
              跳转原 OA 记录
            </a>
          ) : null}
          {detailEntry.exception_reason && detailEntry.status === 'exception' ? (
            <p className="lw-warn lw-reason">{detailEntry.exception_reason}</p>
          ) : null}
          {actionState?.blockedReason ? (
            <p className="lw-muted">{actionState.blockedReason}</p>
          ) : null}
          {fundingGate?.blockedReason && orderFundingBlocked ? (
            <p className="lw-warn lw-reason">{fundingGate.blockedReason}</p>
          ) : null}
          {editForm && detailBookMatches ? (
            <div className="lw-subsection">
              <h4>预算 / 核算科目与发票状态</h4>
              <div className="dw-form-grid lw-form-grid">
                <Field
                  label="供应商编码"
                  value={editForm.supplier_code}
                  onChange={(value) =>
                    setEditForm((prev) => (prev ? { ...prev, supplier_code: value } : prev))
                  }
                />
                <Field
                  label="收款账号"
                  value={editForm.payee_account}
                  onChange={(value) =>
                    setEditForm((prev) => (prev ? { ...prev, payee_account: value } : prev))
                  }
                />
                <label className="dw-field">
                  <span>发票状态</span>
                  <select
                    value={editForm.invoice_status}
                    onChange={(event) =>
                      setEditForm((prev) =>
                        prev
                          ? {
                              ...prev,
                              invoice_status: isInvoiceStatus(event.target.value)
                                ? event.target.value
                                : 'none',
                            }
                          : prev,
                      )
                    }
                  >
                    {invoiceStatuses.map((item) => (
                      <option key={item} value={item}>
                        {invoiceStatusLabels[item]}
                      </option>
                    ))}
                  </select>
                </label>
                <Field
                  label="发票号"
                  value={editForm.invoice_no}
                  onChange={(value) =>
                    setEditForm((prev) => (prev ? { ...prev, invoice_no: value } : prev))
                  }
                />
                <Field
                  label="发票金额"
                  value={editForm.invoice_amount}
                  onChange={(value) =>
                    setEditForm((prev) => (prev ? { ...prev, invoice_amount: value } : prev))
                  }
                  placeholder="0.00"
                />
                <Field
                  label="预算编号"
                  value={editForm.budget_code}
                  onChange={(value) =>
                    setEditForm((prev) => (prev ? { ...prev, budget_code: value } : prev))
                  }
                />
                <Field
                  label="预算金额"
                  value={editForm.budget_amount}
                  onChange={(value) =>
                    setEditForm((prev) => (prev ? { ...prev, budget_amount: value } : prev))
                  }
                  placeholder="0.00"
                />
                <Field
                  label="借方核算科目"
                  value={editForm.account_code}
                  onChange={(value) =>
                    setEditForm((prev) => (prev ? { ...prev, account_code: value } : prev))
                  }
                />
                <Field
                  label="贷方核算科目"
                  value={editForm.counter_account_code}
                  onChange={(value) =>
                    setEditForm((prev) => (prev ? { ...prev, counter_account_code: value } : prev))
                  }
                />
                <Field
                  label="辅助核算（JSON 对象）"
                  value={editForm.auxiliaryText}
                  onChange={(value) =>
                    setEditForm((prev) => (prev ? { ...prev, auxiliaryText: value } : prev))
                  }
                  placeholder='{"dept":"运营"}'
                />
              </div>
              <div className="lw-actions">
                <button
                  type="button"
                  className="dw-primary"
                  disabled={busy || !actionState?.canEdit}
                  onClick={() => void saveEntry()}
                >
                  保存台账行
                </button>
                <button
                  type="button"
                  disabled={busy || !actionState?.canCreateDocument}
                  onClick={() => void createDocument()}
                >
                  生成付款台账单据
                </button>
                <button
                  type="button"
                  disabled={busy || !actionState?.canCreatePaymentOrder || orderFundingBlocked}
                  onClick={() => void createPaymentOrder()}
                >
                  制单付款（生成付款指令）
                </button>
                {order && order.status === 'pending_approval' ? (
                  <button
                    type="button"
                    className="dw-primary"
                    disabled={
                      busy ||
                      !actionState?.canApprovePayment ||
                      Boolean(detailFundingId && fundingGate?.sourceBlocked)
                    }
                    onClick={() => void approvePayment()}
                  >
                    批准付款指令（独立复核）
                  </button>
                ) : null}
              </div>
              {!book.permissions.edit ? (
                <p className="lw-muted">
                  当前账号对账套只有只读权限，可查看但不能修改台账行或生成单据。
                </p>
              ) : !book.permissions.pay ? (
                <p className="lw-muted">
                  当前账号没有付款制单权限，需由管理员授予付款岗位
                  {fundingMode === 'explicit' ? '（显式账套为显式资金授权制单权限）' : ''}。
                </p>
              ) : null}
              {order && order.status === 'pending_approval' ? (
                <p className="lw-muted">
                  付款指令 {order.id} 由 {order.maker_user_id ?? '制单人'}{' '}
                  制单，待具有付款审批岗位的独立用户批准。
                </p>
              ) : null}
              {order && order.status === 'approved' ? (
                <p className="lw-muted">
                  付款指令 {order.id} 已由 {order.approver_user_id ?? '审批人'} 批准。
                </p>
              ) : null}
            </div>
          ) : detailEntry && !detailBookMatches ? (
            <p className="lw-muted">该记录属于其他账套，当前以只读方式查看；请切换账套后操作。</p>
          ) : null}
          {detail.events.length > 0 ? (
            <div className="lw-subsection">
              <h4>台账审计事件</h4>
              <ul className="lw-list">
                {detail.events.map((event, index) => (
                  <li key={`${event.created_at}-${index}`}>
                    {event.action} · {event.actor_id} · {event.created_at}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}

// --------------------------------------------------------------------- B3

type DictionaryVersionDraft = {
  method: AccrualMethod;
  total_amount: string;
  period_count: number;
  effective_from: string;
  effective_to: string;
  debit_account_code: string;
  credit_account_code: string;
  mapping_template_code: string;
  auxiliaryText: string;
  note: string;
};

function emptyDictionaryVersionDraft(): DictionaryVersionDraft {
  return {
    method: 'straight_line',
    total_amount: '',
    period_count: 1,
    effective_from: '',
    effective_to: '',
    debit_account_code: '',
    credit_account_code: '',
    mapping_template_code: '',
    auxiliaryText: '{}',
    note: '',
  };
}

function AccrualPanel({ book, session, onOpenDocument }: PanelProps) {
  const [period, setPeriod] = useState(book.period);
  const [plansPeriod, setPlansPeriod] = useState(book.period);
  const [planStatus, setPlanStatus] = useState('');
  const [planSource, setPlanSource] = useState('');
  const [plansDictionary, setPlansDictionary] = useState('');
  const [overview, setOverview] = useState<AccrualOverview | null>(null);
  const [dictionaries, setDictionaries] = useState<AccrualDictionary[]>([]);
  const [templates, setTemplates] = useState<AccrualMappingTemplate[]>([]);
  const [plans, setPlans] = useState<AccrualPlanListResponse | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [lastDocument, setLastDocument] = useState<{ id: string; document_no: string } | null>(
    null,
  );

  const [dictDraft, setDictDraft] = useState<AccrualDictionaryDraft>(() =>
    emptyDictionaryDraft(book.period),
  );
  const [templateDraft, setTemplateDraft] = useState<AccrualTemplateDraft>(() =>
    emptyTemplateDraft(),
  );
  const [versionFor, setVersionFor] = useState('');
  const [dictVersion, setDictVersion] = useState<DictionaryVersionDraft>(() =>
    emptyDictionaryVersionDraft(),
  );
  const [templateVersionFor, setTemplateVersionFor] = useState('');
  const [templateVersionDraft, setTemplateVersionDraft] = useState({
    debit_account_code: '',
    credit_account_code: '',
    auxiliaryText: '{}',
    note: '',
  });
  const [importSourceKind, setImportSourceKind] = useState<'lease' | 'asset'>('lease');
  const [importSourceId, setImportSourceId] = useState('');
  const [importDictionaryId, setImportDictionaryId] = useState('');
  const [importVersion, setImportVersion] = useState('');
  const [docTemplateVersion, setDocTemplateVersion] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    api<AccrualOverview>(
      `/books/${book.id}/accrual-ledger/overview?${buildQueryString({ period })}`,
      session,
      { signal: controller.signal },
    )
      .then((data) => setOverview(data))
      .catch((err) => {
        if (isAbort(err)) return;
        setError(errorMessage(err));
      });
    api<{ items: AccrualDictionary[]; total: number }>(
      `/books/${book.id}/accrual-ledger/dictionaries`,
      session,
      { signal: controller.signal },
    )
      .then((data) => setDictionaries(data.items))
      .catch((err) => {
        if (isAbort(err)) return;
        setError(errorMessage(err));
      });
    api<{ items: AccrualMappingTemplate[]; total: number }>(
      `/books/${book.id}/accrual-ledger/mapping-templates`,
      session,
      { signal: controller.signal },
    )
      .then((data) => setTemplates(data.items))
      .catch((err) => {
        if (isAbort(err)) return;
        setError(errorMessage(err));
      });
    return () => controller.abort();
  }, [book.id, period, revision, session]);

  useEffect(() => {
    const controller = new AbortController();
    const query = buildQueryString({
      period: plansPeriod,
      status: planStatus,
      source_kind: planSource,
      dictionary_id: plansDictionary,
      limit: 100,
    });
    api<AccrualPlanListResponse>(`/books/${book.id}/accrual-ledger/plans?${query}`, session, {
      signal: controller.signal,
    })
      .then((data) => setPlans(data))
      .catch((err) => {
        if (isAbort(err)) return;
        setError(errorMessage(err));
      });
    return () => controller.abort();
  }, [book.id, plansPeriod, planStatus, planSource, plansDictionary, revision, session]);

  async function run(action: () => Promise<string | void>) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const message = await action();
      if (message) setNotice(message);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  function dictionaryBody(draft: AccrualDictionaryDraft) {
    const auxiliary = parseAuxiliaryText(draft.auxiliaryText);
    if (!auxiliary.ok) throw new Error(auxiliary.message);
    return {
      code: draft.code.trim(),
      name: draft.name.trim(),
      category: draft.category,
      description: draft.description.trim(),
      method: draft.method,
      total_amount: draft.total_amount.trim(),
      period_count: draft.period_count,
      effective_from: draft.effective_from.trim(),
      effective_to: draft.effective_to.trim(),
      debit_account_code: draft.debit_account_code.trim(),
      credit_account_code: draft.credit_account_code.trim(),
      mapping_template_code: draft.mapping_template_code.trim(),
      auxiliary: auxiliary.value,
      note: draft.note.trim(),
    };
  }

  async function createDictionary(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      const body = dictionaryBody(dictDraft);
      if (!body.code || !body.name) throw new Error('请填写字典编码与名称。');
      if (!body.total_amount) throw new Error('请填写计提总额。');
      const data = await api<{ dictionary: AccrualDictionary }>(
        `/books/${book.id}/accrual-ledger/dictionaries`,
        session,
        { method: 'POST', body },
      );
      setDictDraft(emptyDictionaryDraft(book.period));
      setRevision((value) => value + 1);
      return `已创建计提字典 ${data.dictionary.code}（草稿，版本 1）。启用后才能生成计划。`;
    });
  }

  async function addDictionaryVersion(dictionary: AccrualDictionary) {
    await run(async () => {
      const auxiliary = parseAuxiliaryText(dictVersion.auxiliaryText);
      if (!auxiliary.ok) throw new Error(auxiliary.message);
      if (!dictVersion.total_amount.trim()) throw new Error('请填写新版本计提总额。');
      await api(
        `/books/${book.id}/accrual-ledger/dictionaries/${dictionary.id}/versions`,
        session,
        {
          method: 'POST',
          body: {
            method: dictVersion.method,
            total_amount: dictVersion.total_amount.trim(),
            period_count: dictVersion.period_count,
            effective_from: dictVersion.effective_from.trim(),
            effective_to: dictVersion.effective_to.trim(),
            debit_account_code: dictVersion.debit_account_code.trim(),
            credit_account_code: dictVersion.credit_account_code.trim(),
            mapping_template_code: dictVersion.mapping_template_code.trim(),
            auxiliary: auxiliary.value,
            note: dictVersion.note.trim(),
          },
        },
      );
      setDictVersion(emptyDictionaryVersionDraft());
      setVersionFor('');
      setRevision((value) => value + 1);
      return `计提字典 ${dictionary.code} 已新增版本；历史版本与计划保持不变。`;
    });
  }

  async function changeDictionaryStatus(
    dictionary: AccrualDictionary,
    action: 'activate' | 'retire',
  ) {
    await run(async () => {
      await api(
        `/books/${book.id}/accrual-ledger/dictionaries/${dictionary.id}/${action}`,
        session,
        {
          method: 'POST',
        },
      );
      setRevision((value) => value + 1);
      return action === 'activate'
        ? `计提字典 ${dictionary.code} 已启用，可生成计提及摊销计划。`
        : `计提字典 ${dictionary.code} 已停用，历史计划与单据保留。`;
    });
  }

  async function generatePlan(dictionary: AccrualDictionary) {
    await run(async () => {
      const data = await api<{ created: number; skipped: number; total_cents: number }>(
        `/books/${book.id}/accrual-ledger/dictionaries/${dictionary.id}/generate-plan`,
        session,
        {
          method: 'POST',
          body: { start_period: period.trim() || undefined },
        },
      );
      setRevision((value) => value + 1);
      return `字典 ${dictionary.code} 计划生成完成：新建 ${data.created} 期、跳过已存在 ${data.skipped} 期，合计 ${money(data.total_cents)} 元（按分计算，尾差计入最后一期）。`;
    });
  }

  async function createTemplate(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      const auxiliary = parseAuxiliaryText(templateDraft.auxiliaryText);
      if (!auxiliary.ok) throw new Error(auxiliary.message);
      if (!templateDraft.code.trim() || !templateDraft.name.trim()) {
        throw new Error('请填写映射模板编码与名称。');
      }
      if (!templateDraft.debit_account_code.trim() || !templateDraft.credit_account_code.trim()) {
        throw new Error('请填写映射模板的借贷科目代码。');
      }
      const data = await api<{ template: AccrualMappingTemplate }>(
        `/books/{book_id}/accrual-ledger/mapping-templates`.replace('{book_id}', book.id),
        session,
        {
          method: 'POST',
          body: {
            code: templateDraft.code.trim(),
            name: templateDraft.name.trim(),
            source_kind: templateDraft.source_kind,
            description: templateDraft.description.trim(),
            debit_account_code: templateDraft.debit_account_code.trim(),
            credit_account_code: templateDraft.credit_account_code.trim(),
            auxiliary: auxiliary.value,
            note: templateDraft.note.trim(),
          },
        },
      );
      setTemplateDraft(emptyTemplateDraft());
      setRevision((value) => value + 1);
      return `已创建映射模板 ${data.template.code}（版本 1，生效中）。`;
    });
  }

  async function addTemplateVersion(template: AccrualMappingTemplate) {
    await run(async () => {
      const auxiliary = parseAuxiliaryText(templateVersionDraft.auxiliaryText);
      if (!auxiliary.ok) throw new Error(auxiliary.message);
      if (
        !templateVersionDraft.debit_account_code.trim() ||
        !templateVersionDraft.credit_account_code.trim()
      ) {
        throw new Error('请填写新版本借贷科目代码。');
      }
      await api(
        `/books/${book.id}/accrual-ledger/mapping-templates/${template.id}/versions`,
        session,
        {
          method: 'POST',
          body: {
            debit_account_code: templateVersionDraft.debit_account_code.trim(),
            credit_account_code: templateVersionDraft.credit_account_code.trim(),
            auxiliary: auxiliary.value,
            note: templateVersionDraft.note.trim(),
          },
        },
      );
      setTemplateVersionDraft({
        debit_account_code: '',
        credit_account_code: '',
        auxiliaryText: '{}',
        note: '',
      });
      setTemplateVersionFor('');
      setRevision((value) => value + 1);
      return `映射模板 ${template.code} 已新增版本；历史版本不可篡改。`;
    });
  }

  async function retireTemplate(template: AccrualMappingTemplate) {
    await run(async () => {
      await api(
        `/books/${book.id}/accrual-ledger/mapping-templates/${template.id}/retire`,
        session,
        {
          method: 'POST',
        },
      );
      setRevision((value) => value + 1);
      return `映射模板 ${template.code} 已停用。`;
    });
  }

  async function importSourcePlan(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      if (!importSourceId.trim() || !importDictionaryId) {
        throw new Error('请填写来源单据 ID 并选择目标计提字典。');
      }
      const versionNumber = Number(importVersion);
      const data = await api<{ created: number; skipped: number; total_cents: number }>(
        `/books/${book.id}/accrual-ledger/plans/import-source`,
        session,
        {
          method: 'POST',
          body: {
            source_kind: importSourceKind,
            source_id: importSourceId.trim(),
            dictionary_id: importDictionaryId,
            version:
              Number.isFinite(versionNumber) && versionNumber > 0
                ? Math.trunc(versionNumber)
                : undefined,
          },
        },
      );
      setRevision((value) => value + 1);
      return `已从${importSourceKind === 'lease' ? '租赁' : '资产'}引擎对接计划：新建 ${data.created} 期、跳过 ${data.skipped} 期，合计 ${money(data.total_cents)} 元。`;
    });
  }

  async function createDocumentFromPlan(plan: AccrualPlan) {
    await run(async () => {
      const versionNumber = Number(docTemplateVersion);
      const body: Record<string, unknown> = {};
      if (Number.isFinite(versionNumber) && versionNumber > 0) {
        body.mapping_template_version = Math.trunc(versionNumber);
      }
      const data = await api<{ document?: { id: string; document_no: string } }>(
        `/books/${book.id}/accrual-ledger/plans/${plan.id}/document`,
        session,
        { method: 'POST', body },
      );
      if (data.document)
        setLastDocument({ id: data.document.id, document_no: data.document.document_no });
      setRevision((value) => value + 1);
      return `已按计划生成计提摊销单${data.document ? ` ${data.document.document_no}` : ''}（草稿），请到“业务单据”提交并完成独立复核、生成凭证。`;
    });
  }

  const activeDictionaries = dictionaries.filter((item) => item.status === 'active');
  const planItems = plans?.items ?? [];

  return (
    <div className="lw-panel">
      {error ? (
        <div className="dw-alert" role="alert">
          {error}
        </div>
      ) : null}
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
          {lastDocument ? (
            <>
              {' '}
              <button type="button" onClick={() => onOpenDocument(lastDocument.id)}>
                在业务单据打开 {lastDocument.document_no}
              </button>
            </>
          ) : null}
        </div>
      ) : null}

      <section className="dw-panel lw-section">
        <div className="lw-section-head">
          <h3>计提摊销概览</h3>
          <div className="lw-filters">
            <Field label="概览期间" value={period} onChange={setPeriod} placeholder="YYYY-MM" />
          </div>
        </div>
        <div className="lw-buckets">
          <div className="lw-bucket">
            <span>计提字典（启用/草稿/停用）</span>
            <strong>
              {overview?.dictionaries.active ?? 0} / {overview?.dictionaries.draft ?? 0} /{' '}
              {overview?.dictionaries.retired ?? 0}
            </strong>
          </div>
          <div className="lw-bucket">
            <span>映射模板（生效/停用）</span>
            <strong>
              {overview?.templates.active ?? 0} / {overview?.templates.retired ?? 0}
            </strong>
          </div>
          <div className="lw-bucket">
            <span>本期待生成单据计划</span>
            <strong>
              {overview?.plans.planned_count ?? 0} 期 · {money(overview?.plans.planned_cents ?? 0)}
            </strong>
          </div>
          <div className="lw-bucket lw-bucket-total">
            <span>本期已生成单据计划</span>
            <strong>
              {overview?.plans.document_created_count ?? 0} 期 ·{' '}
              {money(overview?.plans.document_created_cents ?? 0)}
            </strong>
          </div>
        </div>
        <p className="lw-muted">
          计划金额按分逐期计算、尾差全部计入最后一期；租赁/资产来源只读取对应引擎已生成的计划或草稿金额，不复制第二套计提逻辑。计提字典、映射模板和计划均按版本留痕。
        </p>
      </section>

      <section className="dw-panel lw-section">
        <div className="lw-section-head">
          <h3>计提摊销字典</h3>
          <span className="lw-muted">
            租赁 / 保险 / 维修 / 充电等通用计提规则，按版本生效，历史版本不可修改。
          </span>
        </div>
        {dictionaries.length === 0 ? (
          <p className="dw-empty">暂无计提字典，请在下方新建。</p>
        ) : (
          <div className="lw-table-wrap">
            <table className="dw-table lw-table lw-table-wide">
              <thead>
                <tr>
                  <th>编码 / 名称</th>
                  <th>类别</th>
                  <th>状态</th>
                  <th>当前版本</th>
                  <th>当前版本规则</th>
                  <th>有效期</th>
                  <th>借贷科目 / 映射模板</th>
                  <th>计划数</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {dictionaries.map((dictionary) => {
                  const current = dictionary.current_version_detail;
                  return (
                    <tr key={dictionary.id}>
                      <td>
                        <strong>{dictionary.code}</strong>
                        <div>{dictionary.name}</div>
                      </td>
                      <td>
                        {accrualCategoryLabels[dictionary.category as AccrualCategory] ??
                          dictionary.category_label ??
                          dictionary.category}
                      </td>
                      <td>
                        <StatusBadge
                          tone={
                            dictionary.status === 'active'
                              ? 'ok'
                              : dictionary.status === 'draft'
                                ? 'pending'
                                : 'muted'
                          }
                          text={
                            dictionary.status_label ??
                            dictionaryStatusLabels[dictionary.status] ??
                            dictionary.status
                          }
                        />
                      </td>
                      <td>v{dictionary.current_version}</td>
                      <td>
                        {current ? (
                          <>
                            {accrualMethodLabels[current.method as AccrualMethod] ??
                              current.method_label ??
                              current.method}{' '}
                            · {current.total_amount} 元 / {current.period_count} 期
                          </>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td>
                        {current ? `${current.effective_from} ~ ${current.effective_to}` : '—'}
                      </td>
                      <td>
                        {current ? (
                          <>
                            <span className="lw-code">
                              {current.debit_account_code} / {current.credit_account_code}
                            </span>
                            {current.mapping_template_code ? (
                              <small className="lw-sub">模板 {current.mapping_template_code}</small>
                            ) : null}
                          </>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td className="lw-num">{dictionary.plan_count ?? 0}</td>
                      <td>
                        <div className="lw-actions">
                          {dictionary.status === 'draft' ? (
                            <button
                              type="button"
                              className="dw-primary"
                              disabled={busy}
                              onClick={() => void changeDictionaryStatus(dictionary, 'activate')}
                            >
                              启用
                            </button>
                          ) : null}
                          {dictionary.status === 'active' ? (
                            <>
                              <button
                                type="button"
                                className="dw-primary"
                                disabled={busy}
                                onClick={() => void generatePlan(dictionary)}
                              >
                                生成计划
                              </button>
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() =>
                                  setVersionFor(versionFor === dictionary.id ? '' : dictionary.id)
                                }
                              >
                                {versionFor === dictionary.id ? '收起版本' : '新增版本'}
                              </button>
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => void changeDictionaryStatus(dictionary, 'retire')}
                              >
                                停用
                              </button>
                            </>
                          ) : null}
                        </div>
                        {versionFor === dictionary.id ? (
                          <div className="lw-inline-form">
                            <div className="dw-form-grid lw-form-grid">
                              <label className="dw-field">
                                <span>计提方法</span>
                                <select
                                  value={dictVersion.method}
                                  onChange={(event) =>
                                    setDictVersion((prev) => ({
                                      ...prev,
                                      method: accrualMethods.includes(
                                        event.target.value as AccrualMethod,
                                      )
                                        ? (event.target.value as AccrualMethod)
                                        : 'straight_line',
                                    }))
                                  }
                                >
                                  {accrualMethods.map((item) => (
                                    <option key={item} value={item}>
                                      {accrualMethodLabels[item]}
                                    </option>
                                  ))}
                                </select>
                              </label>
                              <Field
                                label="新版本总额"
                                value={dictVersion.total_amount}
                                onChange={(value) =>
                                  setDictVersion((prev) => ({ ...prev, total_amount: value }))
                                }
                                placeholder="0.00"
                              />
                              <NumberField
                                label="期数"
                                value={dictVersion.period_count}
                                onChange={(value) =>
                                  setDictVersion((prev) => ({ ...prev, period_count: value }))
                                }
                              />
                              <Field
                                label="生效起期"
                                value={dictVersion.effective_from}
                                onChange={(value) =>
                                  setDictVersion((prev) => ({ ...prev, effective_from: value }))
                                }
                                placeholder="YYYY-MM"
                              />
                              <Field
                                label="生效止期"
                                value={dictVersion.effective_to}
                                onChange={(value) =>
                                  setDictVersion((prev) => ({ ...prev, effective_to: value }))
                                }
                                placeholder="YYYY-MM"
                              />
                              <Field
                                label="借方科目"
                                value={dictVersion.debit_account_code}
                                onChange={(value) =>
                                  setDictVersion((prev) => ({ ...prev, debit_account_code: value }))
                                }
                              />
                              <Field
                                label="贷方科目"
                                value={dictVersion.credit_account_code}
                                onChange={(value) =>
                                  setDictVersion((prev) => ({
                                    ...prev,
                                    credit_account_code: value,
                                  }))
                                }
                              />
                              <Field
                                label="映射模板编码（可选）"
                                value={dictVersion.mapping_template_code}
                                onChange={(value) =>
                                  setDictVersion((prev) => ({
                                    ...prev,
                                    mapping_template_code: value,
                                  }))
                                }
                              />
                              <Field
                                label="辅助核算（JSON）"
                                value={dictVersion.auxiliaryText}
                                onChange={(value) =>
                                  setDictVersion((prev) => ({ ...prev, auxiliaryText: value }))
                                }
                              />
                              <Field
                                label="版本说明"
                                value={dictVersion.note}
                                onChange={(value) =>
                                  setDictVersion((prev) => ({ ...prev, note: value }))
                                }
                              />
                            </div>
                            <p className="lw-muted">
                              新版本开始期间必须晚于上一版本结束期间（当前为{' '}
                              {dictionary.versions[dictionary.versions.length - 1]?.effective_to ??
                                '—'}
                              ），历史版本与已生成计划不受影响。
                            </p>
                            <div className="lw-actions">
                              <button
                                type="button"
                                className="dw-primary"
                                disabled={busy}
                                onClick={() => void addDictionaryVersion(dictionary)}
                              >
                                保存新版本
                              </button>
                            </div>
                          </div>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <details className="lw-details">
          <summary>新建计提字典</summary>
          <form className="lw-form" onSubmit={createDictionary}>
            <div className="dw-form-grid lw-form-grid">
              <Field
                label="字典编码"
                value={dictDraft.code}
                onChange={(value) => setDictDraft((prev) => ({ ...prev, code: value }))}
                placeholder="例如 D-LEASE"
              />
              <Field
                label="字典名称"
                value={dictDraft.name}
                onChange={(value) => setDictDraft((prev) => ({ ...prev, name: value }))}
              />
              <label className="dw-field">
                <span>类别</span>
                <select
                  value={dictDraft.category}
                  onChange={(event) =>
                    setDictDraft((prev) => ({
                      ...prev,
                      category: accrualCategories.includes(event.target.value as AccrualCategory)
                        ? (event.target.value as AccrualCategory)
                        : 'other',
                    }))
                  }
                >
                  {accrualCategories.map((item) => (
                    <option key={item} value={item}>
                      {accrualCategoryLabels[item]}
                    </option>
                  ))}
                </select>
              </label>
              <label className="dw-field">
                <span>计提方法</span>
                <select
                  value={dictDraft.method}
                  onChange={(event) =>
                    setDictDraft((prev) => ({
                      ...prev,
                      method: accrualMethods.includes(event.target.value as AccrualMethod)
                        ? (event.target.value as AccrualMethod)
                        : 'straight_line',
                    }))
                  }
                >
                  {accrualMethods.map((item) => (
                    <option key={item} value={item}>
                      {accrualMethodLabels[item]}
                    </option>
                  ))}
                </select>
              </label>
              <Field
                label="计提总额"
                value={dictDraft.total_amount}
                onChange={(value) => setDictDraft((prev) => ({ ...prev, total_amount: value }))}
                placeholder="0.00"
              />
              <NumberField
                label="期数"
                value={dictDraft.period_count}
                onChange={(value) => setDictDraft((prev) => ({ ...prev, period_count: value }))}
              />
              <Field
                label="生效起期"
                value={dictDraft.effective_from}
                onChange={(value) => setDictDraft((prev) => ({ ...prev, effective_from: value }))}
                placeholder="YYYY-MM"
              />
              <Field
                label="生效止期"
                value={dictDraft.effective_to}
                onChange={(value) => setDictDraft((prev) => ({ ...prev, effective_to: value }))}
                placeholder="YYYY-MM"
              />
              <Field
                label="借方科目"
                value={dictDraft.debit_account_code}
                onChange={(value) =>
                  setDictDraft((prev) => ({ ...prev, debit_account_code: value }))
                }
              />
              <Field
                label="贷方科目"
                value={dictDraft.credit_account_code}
                onChange={(value) =>
                  setDictDraft((prev) => ({ ...prev, credit_account_code: value }))
                }
              />
              <Field
                label="映射模板编码（可选）"
                value={dictDraft.mapping_template_code}
                onChange={(value) =>
                  setDictDraft((prev) => ({ ...prev, mapping_template_code: value }))
                }
              />
              <Field
                label="辅助核算（JSON）"
                value={dictDraft.auxiliaryText}
                onChange={(value) => setDictDraft((prev) => ({ ...prev, auxiliaryText: value }))}
              />
              <Field
                label="说明"
                value={dictDraft.description}
                onChange={(value) => setDictDraft((prev) => ({ ...prev, description: value }))}
              />
              <Field
                label="版本说明"
                value={dictDraft.note}
                onChange={(value) => setDictDraft((prev) => ({ ...prev, note: value }))}
              />
            </div>
            <div className="lw-actions">
              <button type="submit" className="dw-primary" disabled={busy}>
                创建字典（草稿）
              </button>
            </div>
          </form>
        </details>
      </section>

      <section className="dw-panel lw-section">
        <div className="lw-section-head">
          <h3>映射模板（科目 / 辅助核算）</h3>
          <span className="lw-muted">
            版本化模板可被计提字典引用，在生成单据时按模板版本映射借贷科目与辅助核算。
          </span>
        </div>
        {templates.length === 0 ? (
          <p className="dw-empty">暂无映射模板。</p>
        ) : (
          <div className="lw-table-wrap">
            <table className="dw-table lw-table lw-table-wide">
              <thead>
                <tr>
                  <th>编码 / 名称</th>
                  <th>来源类别</th>
                  <th>状态</th>
                  <th>当前版本</th>
                  <th>当前版本映射</th>
                  <th>辅助核算</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {templates.map((template) => {
                  const current = template.current_version_detail;
                  return (
                    <tr key={template.id}>
                      <td>
                        <strong>{template.code}</strong>
                        <div>{template.name}</div>
                      </td>
                      <td>
                        {accrualCategoryLabels[template.source_kind as AccrualCategory] ??
                          template.source_kind_label ??
                          template.source_kind}
                      </td>
                      <td>
                        <StatusBadge
                          tone={template.status === 'active' ? 'ok' : 'muted'}
                          text={
                            template.status_label ??
                            templateStatusLabels[template.status] ??
                            template.status
                          }
                        />
                      </td>
                      <td>v{template.current_version}</td>
                      <td>
                        {current ? (
                          <span className="lw-code">
                            {current.debit_account_code} / {current.credit_account_code}
                          </span>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td>{current ? JSON.stringify(current.auxiliary) : '—'}</td>
                      <td>
                        <div className="lw-actions">
                          {template.status === 'active' ? (
                            <>
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() =>
                                  setTemplateVersionFor(
                                    templateVersionFor === template.id ? '' : template.id,
                                  )
                                }
                              >
                                {templateVersionFor === template.id ? '收起版本' : '新增版本'}
                              </button>
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => void retireTemplate(template)}
                              >
                                停用
                              </button>
                            </>
                          ) : (
                            <small className="lw-muted">已停用</small>
                          )}
                        </div>
                        {templateVersionFor === template.id ? (
                          <div className="lw-inline-form">
                            <div className="dw-form-grid lw-form-grid">
                              <Field
                                label="新版本借方科目"
                                value={templateVersionDraft.debit_account_code}
                                onChange={(value) =>
                                  setTemplateVersionDraft((prev) => ({
                                    ...prev,
                                    debit_account_code: value,
                                  }))
                                }
                              />
                              <Field
                                label="新版本贷方科目"
                                value={templateVersionDraft.credit_account_code}
                                onChange={(value) =>
                                  setTemplateVersionDraft((prev) => ({
                                    ...prev,
                                    credit_account_code: value,
                                  }))
                                }
                              />
                              <Field
                                label="辅助核算（JSON）"
                                value={templateVersionDraft.auxiliaryText}
                                onChange={(value) =>
                                  setTemplateVersionDraft((prev) => ({
                                    ...prev,
                                    auxiliaryText: value,
                                  }))
                                }
                              />
                              <Field
                                label="版本说明"
                                value={templateVersionDraft.note}
                                onChange={(value) =>
                                  setTemplateVersionDraft((prev) => ({ ...prev, note: value }))
                                }
                              />
                            </div>
                            <div className="lw-actions">
                              <button
                                type="button"
                                className="dw-primary"
                                disabled={busy}
                                onClick={() => void addTemplateVersion(template)}
                              >
                                保存模板新版本
                              </button>
                            </div>
                          </div>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <details className="lw-details">
          <summary>新建映射模板</summary>
          <form className="lw-form" onSubmit={createTemplate}>
            <div className="dw-form-grid lw-form-grid">
              <Field
                label="模板编码"
                value={templateDraft.code}
                onChange={(value) => setTemplateDraft((prev) => ({ ...prev, code: value }))}
                placeholder="例如 T-LEASE"
              />
              <Field
                label="模板名称"
                value={templateDraft.name}
                onChange={(value) => setTemplateDraft((prev) => ({ ...prev, name: value }))}
              />
              <label className="dw-field">
                <span>来源类别</span>
                <select
                  value={templateDraft.source_kind}
                  onChange={(event) =>
                    setTemplateDraft((prev) => ({
                      ...prev,
                      source_kind: accrualCategories.includes(event.target.value as AccrualCategory)
                        ? (event.target.value as AccrualCategory)
                        : 'other',
                    }))
                  }
                >
                  {accrualCategories.map((item) => (
                    <option key={item} value={item}>
                      {accrualCategoryLabels[item]}
                    </option>
                  ))}
                </select>
              </label>
              <Field
                label="借方科目"
                value={templateDraft.debit_account_code}
                onChange={(value) =>
                  setTemplateDraft((prev) => ({ ...prev, debit_account_code: value }))
                }
              />
              <Field
                label="贷方科目"
                value={templateDraft.credit_account_code}
                onChange={(value) =>
                  setTemplateDraft((prev) => ({ ...prev, credit_account_code: value }))
                }
              />
              <Field
                label="辅助核算（JSON）"
                value={templateDraft.auxiliaryText}
                onChange={(value) =>
                  setTemplateDraft((prev) => ({ ...prev, auxiliaryText: value }))
                }
              />
              <Field
                label="说明"
                value={templateDraft.description}
                onChange={(value) => setTemplateDraft((prev) => ({ ...prev, description: value }))}
              />
              <Field
                label="版本说明"
                value={templateDraft.note}
                onChange={(value) => setTemplateDraft((prev) => ({ ...prev, note: value }))}
              />
            </div>
            <div className="lw-actions">
              <button type="submit" className="dw-primary" disabled={busy}>
                创建映射模板
              </button>
            </div>
          </form>
        </details>
      </section>

      <section className="dw-panel lw-section">
        <div className="lw-section-head">
          <h3>计提计划与单据生成</h3>
          <div className="lw-filters">
            <Field
              label="计划期间"
              value={plansPeriod}
              onChange={setPlansPeriod}
              placeholder="YYYY-MM（留空全部）"
            />
            <label className="dw-field">
              <span>计划状态</span>
              <select value={planStatus} onChange={(event) => setPlanStatus(event.target.value)}>
                <option value="">全部状态</option>
                {Object.entries(planStatusLabels).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>计划来源</span>
              <select value={planSource} onChange={(event) => setPlanSource(event.target.value)}>
                <option value="">全部来源</option>
                {Object.entries(planSourceLabels).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>所属字典</span>
              <select
                value={plansDictionary}
                onChange={(event) => setPlansDictionary(event.target.value)}
              >
                <option value="">全部字典</option>
                {dictionaries.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.code} · {item.name}
                  </option>
                ))}
              </select>
            </label>
            <Field
              label="生成单据使用的模板版本（可选）"
              value={docTemplateVersion}
              onChange={setDocTemplateVersion}
              placeholder="留空用模板当前版本"
            />
          </div>
        </div>
        {planItems.length === 0 ? (
          <p className="dw-empty">
            当前筛选条件下暂无计提计划；请启用字典后生成计划，或从租赁/资产引擎对接计划。
          </p>
        ) : (
          <div className="lw-table-wrap">
            <table className="dw-table lw-table lw-table-wide">
              <thead>
                <tr>
                  <th>期间</th>
                  <th>字典</th>
                  <th>期次</th>
                  <th>金额</th>
                  <th>来源</th>
                  <th>状态</th>
                  <th>单据</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {planItems.map((plan) => (
                  <tr key={plan.id}>
                    <td>{plan.period}</td>
                    <td>
                      {plan.dictionary_code ? `${plan.dictionary_code} · ` : ''}
                      {plan.dictionary_name ?? plan.dictionary_id}（v{plan.dictionary_version}）
                    </td>
                    <td className="lw-num">{plan.seq}</td>
                    <td className="lw-num">{plan.amount}</td>
                    <td>
                      {plan.source_kind_label ??
                        planSourceLabels[plan.source_kind] ??
                        plan.source_kind}
                      {plan.source_ref ? (
                        <small className="lw-sub"> {plan.source_ref}</small>
                      ) : null}
                    </td>
                    <td>
                      <StatusBadge
                        tone={plan.status === 'document_created' ? 'ok' : 'pending'}
                        text={plan.status_label ?? planStatusLabels[plan.status] ?? plan.status}
                      />
                    </td>
                    <td>
                      {plan.document ? (
                        <>
                          {plan.document.document_no}{' '}
                          <small className="lw-sub">
                            {plan.document.status_label ?? plan.document.status}
                          </small>
                        </>
                      ) : (
                        <small className="lw-sub">—</small>
                      )}
                    </td>
                    <td>
                      <div className="lw-actions">
                        {plan.status === 'planned' ? (
                          <button
                            type="button"
                            className="dw-primary"
                            disabled={busy}
                            onClick={() => void createDocumentFromPlan(plan)}
                          >
                            生成计提摊销单
                          </button>
                        ) : plan.document ? (
                          <button type="button" onClick={() => onOpenDocument(plan.document!.id)}>
                            在业务单据打开
                          </button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {plans && plans.total > planItems.length ? (
          <p className="lw-muted">
            当前显示 {planItems.length} / {plans.total} 条，请使用期间或字典筛选缩小范围。
          </p>
        ) : null}
        <details className="lw-details">
          <summary>从租赁 / 资产引擎对接计划</summary>
          <form className="lw-form" onSubmit={importSourcePlan}>
            <div className="dw-form-grid lw-form-grid">
              <label className="dw-field">
                <span>来源引擎</span>
                <select
                  value={importSourceKind}
                  onChange={(event) =>
                    setImportSourceKind(event.target.value === 'asset' ? 'asset' : 'lease')
                  }
                >
                  <option value="lease">租赁合同（lease）</option>
                  <option value="asset">资产引擎（asset）</option>
                </select>
              </label>
              <Field
                label={importSourceKind === 'lease' ? '租赁合同 ID' : '资产 ID'}
                value={importSourceId}
                onChange={setImportSourceId}
              />
              <label className="dw-field">
                <span>目标计提字典（已启用）</span>
                <select
                  value={importDictionaryId}
                  onChange={(event) => setImportDictionaryId(event.target.value)}
                >
                  <option value="">请选择</option>
                  {activeDictionaries.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.code} · {item.name}
                    </option>
                  ))}
                </select>
              </label>
              <Field
                label="字典版本（可选）"
                value={importVersion}
                onChange={setImportVersion}
                placeholder="留空用当前版本"
              />
            </div>
            <p className="lw-muted">
              这里只读取租赁引擎或资产引擎已生成的计划/草稿金额，并写入对应期间的计划；不会重复计算或改动来源引擎的计划与凭证。
            </p>
            <div className="lw-actions">
              <button
                type="submit"
                className="dw-primary"
                disabled={busy || activeDictionaries.length === 0}
              >
                对接来源计划
              </button>
              {activeDictionaries.length === 0 ? (
                <span className="lw-muted">请先启用至少一个计提字典。</span>
              ) : null}
            </div>
          </form>
        </details>
      </section>
    </div>
  );
}
