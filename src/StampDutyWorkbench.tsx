import { useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import {
  isStampDutyDate,
  isStampDutyPeriod,
  stampDutyBoundaryNotice,
  stampDutyDifferenceLabels,
  stampDutyEffectiveLabels,
  stampDutyMoneyText,
  stampDutyQuery,
  stampDutyRateText,
  stampDutyRecordNotice,
  stampDutyRecordTypeLabels,
  stampDutyRequestStatusLabels,
  stampDutyRunStatusLabels,
  stampDutySyntheticReminder,
  stampDutyTabs,
  stampDutyVoucherNotice,
  type StampDutyCatalog,
  type StampDutyContract,
  type StampDutyContractsResponse,
  type StampDutyDifference,
  type StampDutyMapping,
  type StampDutyMappingOptionsResponse,
  type StampDutyMappingsResponse,
  type StampDutyOverview,
  type StampDutyReconciliation,
  type StampDutyReconciliationsResponse,
  type StampDutyRecord,
  type StampDutyRecordsResponse,
  type StampDutyRunDetail,
  type StampDutyRunLine,
  type StampDutyRunsResponse,
  type StampDutyRunSummary,
  type StampDutyTab,
  type StampDutyVoucherLink,
  type StampDutyVoucherLinkResponse,
} from './stamp-duty-types';
import type { Book, Session } from './types';
import './documents-workbench.css';
import './stamp-duty.css';

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function bookTitle(book: Book): string {
  return `${book.company_name ? `${book.company_name} · ` : ''}${book.name} · ${book.period}`;
}

function useLoad<T>(load: (signal: AbortSignal) => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    load(controller.signal)
      .then((value) => {
        if (!controller.signal.aborted) {
          setData(value);
          setLoading(false);
        }
      })
      .catch((failure: unknown) => {
        if (isAbort(failure) || controller.signal.aborted) return;
        setError(errorMessage(failure));
        setLoading(false);
      });
    return () => controller.abort();
  }, [...deps, tick]);
  return {
    data,
    loading,
    error,
    reload: () => setTick((value) => value + 1),
    replace: (value: T) => {
      setData(value);
      setError('');
      setLoading(false);
    },
  };
}

function LoadingNote() {
  return <p className="dw-empty">正在加载…</p>;
}

function ErrorNote({ message }: { message: string }) {
  return (
    <p className="sd-error" role="alert">
      {message}
    </p>
  );
}

function OkNote({ children }: { children: string }) {
  return (
    <p className="sd-ok" role="status">
      {children}
    </p>
  );
}

function Tag({
  tone,
  children,
}: {
  tone: 'ok' | 'danger' | 'pending' | 'muted';
  children: string;
}) {
  return <span className={`sd-tag sd-tag-${tone}`}>{children}</span>;
}

function statusTone(status: string): 'ok' | 'danger' | 'pending' | 'muted' {
  if (
    status === 'reviewed' ||
    status === 'clean' ||
    status === 'active' ||
    status === 'approved' ||
    status === 'posted'
  ) {
    return 'ok';
  }
  if (status === 'draft' || status === 'pending') return 'pending';
  if (status === 'differences' || status === 'rejected') return 'danger';
  return 'muted';
}

function StatusTag({ status, label }: { status: string; label: string }) {
  return <Tag tone={statusTone(status)}>{label}</Tag>;
}

function moneyPattern(value: string): boolean {
  return /^(?:0|[1-9]\d{0,11})(?:\.\d{1,2})?$/.test(value.trim());
}

function formatTime(value: string | null): string {
  if (!value) return '—';
  return value.replace('T', ' ').slice(0, 19);
}

// ---------------------------------------------------------------------------
// 闭环概览
// ---------------------------------------------------------------------------

function OverviewPanel({ session, book }: { session: Session; book: Book }) {
  const state = useLoad(
    (signal) =>
      Promise.all([
        api<StampDutyCatalog>(
          `/stamp-duty/catalog?${stampDutyQuery({ book_id: book.id })}`,
          session,
          { signal },
        ),
        api<StampDutyOverview>(
          `/stamp-duty/overview?${stampDutyQuery({ book_id: book.id })}`,
          session,
          { signal },
        ),
      ]),
    [session, book.id],
  );

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无数据。</p>;
  const [catalog, overview] = state.data;
  const closure = overview.closure;
  const checks: { key: string; ok: boolean; text: string }[] = [
    {
      key: 'mapping',
      ok: closure.mapping_ready,
      text: closure.mapping_ready
        ? '本期有效合同的合同类型均已有生效税目映射'
        : `缺少生效税目映射的合同类型：${closure.missing_contract_types.join('、')}`,
    },
    {
      key: 'run',
      ok: closure.run_reviewed,
      text: closure.run_reviewed
        ? `已复核底稿：v${overview.runs.latest_reviewed?.version_no}（合计 ${overview.runs.latest_reviewed?.total} 元）`
        : '尚无已复核的计提底稿',
    },
    {
      key: 'reconciliation',
      ok: closure.latest_reconciliation_clean,
      text: overview.latest_reconciliation
        ? `最近比对 v${overview.latest_reconciliation.version_no}：${overview.latest_reconciliation.status_label}（差异 ${overview.latest_reconciliation.difference_count} 项，阻断 ${overview.latest_reconciliation.blocking_count} 项）`
        : '尚未生成差异比对',
    },
    {
      key: 'voucher',
      ok: closure.voucher_requested,
      text: closure.voucher_requested
        ? `已生成计提凭证申请：${overview.voucher_link?.request_status_label ?? '—'}`
        : '尚未生成计提凭证申请',
    },
  ];

  return (
    <div className="sd-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <div className="sd-toolbar">
        <h3>闭环概览</h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      <p className="sd-caption">{overview.boundary}</p>
      <dl className="sd-stats">
        <div className="sd-stat">
          <dt>当前期间</dt>
          <dd>{overview.period}</dd>
        </div>
        <div className="sd-stat">
          <dt>当前生效税目映射</dt>
          <dd>{overview.mappings.active_count}</dd>
        </div>
        <div className="sd-stat">
          <dt>有效合同</dt>
          <dd>
            {overview.contracts.active_count} 份 · {overview.contracts.active_amount} 元
          </dd>
        </div>
        <div className="sd-stat">
          <dt>已作废合同</dt>
          <dd>{overview.contracts.void_count} 份</dd>
        </div>
        <div className="sd-stat">
          <dt>计提底稿</dt>
          <dd>
            共 {overview.runs.count} 版（草稿 {overview.runs.draft_count} · 已复核{' '}
            {overview.runs.reviewed_count}）
          </dd>
        </div>
        <div className="sd-stat">
          <dt>申报回执合计</dt>
          <dd>
            {overview.records.filing_count} 笔 · {overview.records.filing_total} 元
          </dd>
        </div>
        <div className="sd-stat">
          <dt>缴款回执合计</dt>
          <dd>
            {overview.records.payment_count} 笔 · {overview.records.payment_total} 元
          </dd>
        </div>
      </dl>

      <section className="sd-block">
        <h4>闭环核对清单</h4>
        <ul className="sd-checks" aria-label="闭环核对清单">
          {checks.map((item) => (
            <li
              key={item.key}
              className={item.ok ? 'sd-check sd-check-ok' : 'sd-check sd-check-fail'}
            >
              <span aria-hidden="true">{item.ok ? '✓' : '!'}</span> {item.text}
            </li>
          ))}
        </ul>
      </section>

      <section className="sd-block">
        <h4>本期已生效税目映射</h4>
        {overview.mappings.contract_types.length === 0 ? (
          <p className="dw-empty">尚无生效的税目映射；请先在“税目映射”中引用政策库印花税条目。</p>
        ) : (
          <div className="sd-table-wrap">
            <table className="sd-table">
              <thead>
                <tr>
                  <th>合同类型</th>
                  <th>映射版本</th>
                  <th>生效期间</th>
                  <th>政策条目</th>
                  <th>税率</th>
                </tr>
              </thead>
              <tbody>
                {overview.mappings.contract_types.map((item) => (
                  <tr key={item.mapping_id}>
                    <td>{item.contract_type}</td>
                    <td>v{item.version_no}</td>
                    <td>
                      {item.effective_from} ~ {item.effective_to ?? '至今'}
                    </td>
                    <td>
                      {item.policy_code} {item.policy_name}（v{item.policy_version_no}）
                    </td>
                    <td>{item.rate_text}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="sd-block">
        <h4>差异码说明（确定性比对口径）</h4>
        <div className="sd-table-wrap">
          <table className="sd-table">
            <thead>
              <tr>
                <th>差异码</th>
                <th>名称</th>
                <th>是否阻断</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              {catalog.difference_codes.map((item) => (
                <tr key={item.code}>
                  <td className="sd-mono">{item.code}</td>
                  <td>{item.label}</td>
                  <td>{item.blocking ? '阻断' : '提示'}</td>
                  <td>{item.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="sd-block">
        <h4>流程链路</h4>
        <ol className="sd-flow">
          {catalog.flows.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ol>
      </section>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 税目映射
// ---------------------------------------------------------------------------

function MappingPolicyCell({ mapping }: { mapping: StampDutyMapping }) {
  const snapshot = mapping.policy_snapshot;
  return (
    <td>
      <div>
        <strong>{snapshot.code}</strong> {snapshot.name}（v{snapshot.version_no} ·{' '}
        {stampDutyRateText(snapshot.rate_text, snapshot.rate_bp)}）
      </div>
      <div className="sd-caption">
        依据：{snapshot.basis} · 发文/出处：{snapshot.authority}
        {snapshot.source_ref ? ` · 引用：${snapshot.source_ref}` : ''}
      </div>
      <div className="sd-caption">
        {mapping.policy_matches_library
          ? '✓ 政策库快照一致'
          : '! 与当前政策库不一致，请核对或重建映射'}
        {mapping.policy_ref.missing_in_library ? ' · 政策库中已找不到原条目' : ''}
      </div>
    </td>
  );
}

function MappingsPanel({ session, book }: { session: Session; book: Book }) {
  const state = useLoad(
    (signal) =>
      Promise.all([
        api<StampDutyMappingsResponse>(
          `/stamp-duty/mappings?${stampDutyQuery({ book_id: book.id })}`,
          session,
          { signal },
        ),
        api<StampDutyMappingOptionsResponse>(
          `/stamp-duty/mappings/options?${stampDutyQuery({ book_id: book.id })}`,
          session,
          { signal },
        ),
      ]),
    [session, book.id],
  );
  const [contractType, setContractType] = useState('');
  const [policyEntryId, setPolicyEntryId] = useState('');
  const [effectiveFrom, setEffectiveFrom] = useState(book.period);
  const [reason, setReason] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    setEffectiveFrom(book.period);
  }, [book.period]);

  const options = state.data?.[1];
  const availableEntries = (options?.entries ?? []).filter((item) => item.usable);

  async function submit(): Promise<void> {
    setActionError('');
    setNotice('');
    if (contractType.trim().length < 2) {
      setActionError('合同类型至少 2 个字符（内部约定的合同分类，不是税目）。');
      return;
    }
    if (!policyEntryId) {
      setActionError('请选择本公司政策库中当前可用的印花税政策条目。');
      return;
    }
    if (!isStampDutyPeriod(effectiveFrom.trim())) {
      setActionError('生效月份格式应为 YYYY-MM（例如 2026-10）。');
      return;
    }
    if (reason.trim().length < 3) {
      setActionError('请填写不少于 3 个字符的映射说明。');
      return;
    }
    setSubmitting(true);
    try {
      const created = await api<StampDutyMapping>('/stamp-duty/mappings', session, {
        method: 'POST',
        body: {
          book_id: book.id,
          contract_type: contractType.trim(),
          policy_entry_id: policyEntryId,
          effective_from: effectiveFrom.trim(),
          reason: reason.trim(),
        },
      });
      setNotice(
        `已建立税目映射 v${created.version_no}：合同类型「${created.contract_type}」→ ${created.policy_snapshot.code} ${created.policy_snapshot.name}（政策 v${created.policy_snapshot.version_no}，税率 ${stampDutyRateText(created.policy_snapshot.rate_text, created.policy_snapshot.rate_bp)}），自 ${created.effective_from} 起生效。`,
      );
      setContractType('');
      setPolicyEntryId('');
      setReason('');
      state.reload();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无数据。</p>;
  const [mappings, optionsData] = state.data;

  return (
    <div className="sd-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <div className="sd-toolbar">
        <h3>税目映射（合同类型 → 政策库印花税条目）</h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      <p className="sd-caption">{mappings.policy_library_note}</p>
      <p className="sd-caption">
        映射只引用本公司政策库中职工人工确认的印花税（stamp_duty）条目及其版本；模型不决定税目或税率。
        新政策版本生效后，需新建映射版本引用新条目，历史映射与底稿保留不变。
      </p>

      {mappings.can_manage ? (
        <section className="sd-block">
          <h4>新建映射版本</h4>
          <div className="sd-form">
            <label className="dw-field">
              <span>合同类型</span>
              <input
                value={contractType}
                maxLength={40}
                placeholder="如 purchase（内部合同分类）"
                onChange={(event) => setContractType(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>政策库印花税条目（仅显示当前可用）</span>
              <select
                value={policyEntryId}
                onChange={(event) => setPolicyEntryId(event.target.value)}
              >
                <option value="">请选择政策条目</option>
                {availableEntries.map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {entry.code} · {entry.name} · v{entry.version_no} ·{' '}
                    {stampDutyRateText(entry.rate_text, entry.rate_bp)} · 自 {entry.effective_from}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>生效月份（YYYY-MM）</span>
              <input
                value={effectiveFrom}
                maxLength={7}
                onChange={(event) => setEffectiveFrom(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>映射说明</span>
              <input
                value={reason}
                maxLength={500}
                placeholder="说明映射依据与适用期间"
                onChange={(event) => setReason(event.target.value)}
              />
            </label>
          </div>
          <p className="sd-caption">{stampDutySyntheticReminder}</p>
          <div className="sd-actions">
            <button
              type="button"
              className="dw-btn dw-btn-primary"
              disabled={submitting}
              onClick={submit}
            >
              {submitting ? '提交中…' : '建立映射版本'}
            </button>
          </div>
          {availableEntries.length === 0 ? (
            <p className="dw-empty">
              政策库中暂无当前可用的印花税条目，请先由管理者在“税务工作台与政策库”中登记并确认政策条目。
            </p>
          ) : null}
          {actionError ? <ErrorNote message={actionError} /> : null}
          {notice ? <OkNote>{notice}</OkNote> : null}
        </section>
      ) : (
        <p className="sd-caption">
          当前账号没有账套管理权限，仅可查看税目映射；新建映射版本需管理者权限。
        </p>
      )}

      <section className="sd-block">
        <h4>映射版本记录（只增不覆盖）</h4>
        {mappings.mappings.length === 0 ? (
          <p className="dw-empty">尚无税目映射记录。</p>
        ) : (
          <div className="sd-table-wrap">
            <table className="sd-table">
              <thead>
                <tr>
                  <th>合同类型</th>
                  <th>版本</th>
                  <th>生效期间</th>
                  <th>状态</th>
                  <th>政策条目（冻结快照）</th>
                  <th>说明</th>
                  <th>创建时间</th>
                </tr>
              </thead>
              <tbody>
                {mappings.mappings.map((item) => (
                  <tr key={item.id}>
                    <td>{item.contract_type}</td>
                    <td>v{item.version_no}</td>
                    <td>
                      {item.effective_from} ~ {item.effective_to ?? '至今'}
                    </td>
                    <td>
                      <Tag tone={item.status === 'active' ? 'ok' : 'muted'}>
                        {item.status_label}
                      </Tag>
                      {item.effective_as_of ? (
                        <div className="sd-caption">
                          期间 {mappings.period}：
                          {stampDutyEffectiveLabels[item.effective_as_of] ?? item.effective_as_of}
                        </div>
                      ) : null}
                    </td>
                    <MappingPolicyCell mapping={item} />
                    <td>{item.reason}</td>
                    <td>{formatTime(item.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="sd-block">
        <h4>政策库印花税条目（只读）</h4>
        {optionsData.entries.length === 0 ? (
          <p className="dw-empty">政策库中暂无印花税条目。</p>
        ) : (
          <div className="sd-table-wrap">
            <table className="sd-table">
              <thead>
                <tr>
                  <th>代码</th>
                  <th>名称</th>
                  <th>版本</th>
                  <th>税率</th>
                  <th>生效期间</th>
                  <th>状态</th>
                  <th>依据 / 出处</th>
                  <th>当前可用</th>
                </tr>
              </thead>
              <tbody>
                {optionsData.entries.map((entry) => (
                  <tr key={entry.id}>
                    <td className="sd-mono">{entry.code}</td>
                    <td>{entry.name}</td>
                    <td>v{entry.version_no}</td>
                    <td>{stampDutyRateText(entry.rate_text, entry.rate_bp)}</td>
                    <td>
                      {entry.effective_from} ~ {entry.effective_to ?? '至今'}
                    </td>
                    <td>{entry.status}</td>
                    <td>
                      {entry.basis} · {entry.authority}
                      {entry.source_ref ? ` · ${entry.source_ref}` : ''}
                    </td>
                    <td>{entry.usable ? '是' : '否'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 合同台账
// ---------------------------------------------------------------------------

function ContractsPanel({ session, book }: { session: Session; book: Book }) {
  const [statusFilter, setStatusFilter] = useState('all');
  const state = useLoad(
    (signal) =>
      api<StampDutyContractsResponse>(
        `/stamp-duty/contracts?${stampDutyQuery({
          book_id: book.id,
          status: statusFilter === 'all' ? undefined : statusFilter,
        })}`,
        session,
        { signal },
      ),
    [session, book.id, statusFilter],
  );
  const [contractNo, setContractNo] = useState('');
  const [contractType, setContractType] = useState('');
  const [counterparty, setCounterparty] = useState('');
  const [amount, setAmount] = useState('');
  const [signedOn, setSignedOn] = useState(`${book.period}-01`);
  const [note, setNote] = useState('');
  const [voidingId, setVoidingId] = useState('');
  const [voidReason, setVoidReason] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    setSignedOn(`${book.period}-01`);
  }, [book.period]);

  async function createContract(): Promise<void> {
    setActionError('');
    setNotice('');
    if (contractNo.trim().length < 2) {
      setActionError('合同编号至少 2 个字符。');
      return;
    }
    if (contractType.trim().length < 2) {
      setActionError('合同类型至少 2 个字符。');
      return;
    }
    if (counterparty.trim().length < 2) {
      setActionError('对方单位至少 2 个字符。');
      return;
    }
    if (!moneyPattern(amount)) {
      setActionError('合同金额格式应为非负金额，最多两位小数（例如 100000.00）。');
      return;
    }
    if (!isStampDutyDate(signedOn.trim())) {
      setActionError('签订日期格式应为 YYYY-MM-DD。');
      return;
    }
    if (!signedOn.trim().startsWith(`${book.period}-`)) {
      setActionError(`合同签订日期必须属于当前账套月份 ${book.period}；跨期合同请交人工核验。`);
      return;
    }
    setSubmitting(true);
    try {
      const created = await api<StampDutyContract>('/stamp-duty/contracts', session, {
        method: 'POST',
        body: {
          book_id: book.id,
          contract_no: contractNo.trim(),
          contract_type: contractType.trim(),
          counterparty: counterparty.trim(),
          amount: amount.trim(),
          signed_on: signedOn.trim(),
          note: note.trim(),
        },
      });
      setNotice(
        `已登记合同 ${created.contract_no}（${created.contract_type}，${created.amount} 元，签订于 ${created.signed_on}）。`,
      );
      setContractNo('');
      setContractType('');
      setCounterparty('');
      setAmount('');
      setNote('');
      state.reload();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  async function voidContract(id: string): Promise<void> {
    setActionError('');
    setNotice('');
    if (voidReason.trim().length < 3) {
      setActionError('作废说明至少 3 个字符。');
      return;
    }
    setSubmitting(true);
    try {
      const result = await api<StampDutyContract>(`/stamp-duty/contracts/${id}/void`, session, {
        method: 'POST',
        body: { book_id: book.id, reason: voidReason.trim() },
      });
      setNotice(`合同 ${result.contract_no} 已作废；记录保留可查，不会参与后续底稿计算。`);
      setVoidingId('');
      setVoidReason('');
      state.reload();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无数据。</p>;
  const data = state.data;

  return (
    <div className="sd-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <div className="sd-toolbar">
        <h3>合同台账（{data.period}）</h3>
        <div className="sd-toolbar-actions">
          <label className="dw-field">
            <span>状态筛选</span>
            <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
              <option value="all">全部</option>
              <option value="active">有效</option>
              <option value="void">已作废</option>
            </select>
          </label>
          <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
            刷新
          </button>
        </div>
      </div>
      <p className="sd-caption">{stampDutySyntheticReminder}</p>
      <dl className="sd-stats">
        <div className="sd-stat">
          <dt>有效合同</dt>
          <dd>
            {data.summary.active_count} 份 · {data.summary.active_amount} 元
          </dd>
        </div>
        <div className="sd-stat">
          <dt>已作废合同</dt>
          <dd>{data.summary.void_count} 份</dd>
        </div>
      </dl>

      {data.can_edit ? (
        <section className="sd-block">
          <h4>登记合同（按当前账套月份）</h4>
          <div className="sd-form">
            <label className="dw-field">
              <span>合同编号</span>
              <input
                value={contractNo}
                maxLength={60}
                placeholder="如 C-PUR-001"
                onChange={(event) => setContractNo(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>合同类型（内部分类）</span>
              <input
                value={contractType}
                maxLength={40}
                placeholder="如 purchase / sale / loan / lease"
                onChange={(event) => setContractType(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>对方单位</span>
              <input
                value={counterparty}
                maxLength={100}
                placeholder="合成或已脱敏对方名称"
                onChange={(event) => setCounterparty(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>合同金额（元）</span>
              <input
                value={amount}
                inputMode="decimal"
                placeholder="如 100000.00"
                onChange={(event) => setAmount(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>签订日期（YYYY-MM-DD）</span>
              <input
                value={signedOn}
                maxLength={10}
                onChange={(event) => setSignedOn(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>备注（可选）</span>
              <input
                value={note}
                maxLength={300}
                onChange={(event) => setNote(event.target.value)}
              />
            </label>
          </div>
          <div className="sd-actions">
            <button
              type="button"
              className="dw-btn dw-btn-primary"
              disabled={submitting}
              onClick={createContract}
            >
              {submitting ? '提交中…' : '登记合同'}
            </button>
          </div>
          <p className="sd-caption">
            合同仅作废不删除；同一账套内合同编号唯一。签订日期必须属于当前账套月份，跨期合同请交人工核验。
          </p>
          {actionError ? <ErrorNote message={actionError} /> : null}
          {notice ? <OkNote>{notice}</OkNote> : null}
        </section>
      ) : (
        <p className="sd-caption">当前账号没有账套编辑权限，仅可查看合同台账。</p>
      )}

      <section className="sd-block">
        <h4>合同记录</h4>
        {data.contracts.length === 0 ? (
          <p className="dw-empty">尚无合同记录。</p>
        ) : (
          <div className="sd-table-wrap">
            <table className="sd-table">
              <thead>
                <tr>
                  <th>合同编号</th>
                  <th>合同类型</th>
                  <th>对方单位</th>
                  <th>合同金额（元）</th>
                  <th>签订日期</th>
                  <th>状态</th>
                  <th>备注 / 作废说明</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {data.contracts.map((item) => (
                  <tr key={item.id}>
                    <td className="sd-mono">{item.contract_no}</td>
                    <td>{item.contract_type}</td>
                    <td>{item.counterparty}</td>
                    <td className="sd-num">{item.amount}</td>
                    <td>{item.signed_on}</td>
                    <td>
                      <Tag tone={item.status === 'active' ? 'ok' : 'muted'}>
                        {item.status_label}
                      </Tag>
                    </td>
                    <td>
                      {item.note}
                      {item.status === 'void' ? (
                        <div className="sd-caption">
                          作废：{item.void_reason}（{formatTime(item.voided_at)}）
                        </div>
                      ) : null}
                    </td>
                    <td>
                      {data.can_edit && item.status === 'active' ? (
                        voidingId === item.id ? (
                          <div className="sd-inline-form">
                            <input
                              value={voidReason}
                              maxLength={500}
                              placeholder="作废说明（至少 3 字）"
                              onChange={(event) => setVoidReason(event.target.value)}
                            />
                            <button
                              type="button"
                              className="dw-btn dw-btn-danger"
                              disabled={submitting}
                              onClick={() => voidContract(item.id)}
                            >
                              确认作废
                            </button>
                            <button
                              type="button"
                              className="dw-btn"
                              onClick={() => {
                                setVoidingId('');
                                setVoidReason('');
                              }}
                            >
                              取消
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            className="dw-btn"
                            onClick={() => {
                              setVoidingId(item.id);
                              setVoidReason('');
                              setActionError('');
                              setNotice('');
                            }}
                          >
                            作废
                          </button>
                        )
                      ) : (
                        '—'
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {!data.can_edit && (actionError || notice) ? (
        <div>
          {actionError ? <ErrorNote message={actionError} /> : null}
          {notice ? <OkNote>{notice}</OkNote> : null}
        </div>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 计提底稿
// ---------------------------------------------------------------------------

function RunLinesTable({ lines }: { lines: StampDutyRunLine[] }) {
  if (lines.length === 0)
    return <p className="dw-empty">本期无可计税的有效合同，底稿合计为 0.00 元。</p>;
  return (
    <div className="sd-table-wrap">
      <table className="sd-table">
        <thead>
          <tr>
            <th>合同编号</th>
            <th>合同类型</th>
            <th>对方单位</th>
            <th>合同金额（元）</th>
            <th>税率</th>
            <th>计提金额（元）</th>
            <th>政策条目</th>
            <th>映射版本</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((line) => (
            <tr key={line.key}>
              <td className="sd-mono">{line.contract_no}</td>
              <td>{line.contract_type}</td>
              <td>{line.counterparty}</td>
              <td className="sd-num">{stampDutyMoneyText(line.contract_amount_cents)}</td>
              <td>{stampDutyRateText('', line.rate_bp)}</td>
              <td className="sd-num">{stampDutyMoneyText(line.amount_cents)}</td>
              <td>
                {line.policy_code} {line.policy_name}（v{line.policy_version_no}）
              </td>
              <td>v{line.mapping_version_no}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RunsPanel({ session, book }: { session: Session; book: Book }) {
  const [selectedId, setSelectedId] = useState('');
  const state = useLoad(
    async (signal) => {
      const runs = await api<StampDutyRunsResponse>(
        `/stamp-duty/runs?${stampDutyQuery({ book_id: book.id })}`,
        session,
        { signal },
      );
      const target = runs.runs.find((item) => item.id === selectedId) ?? runs.runs[0] ?? null;
      const detail = target
        ? await api<StampDutyRunDetail>(
            `/stamp-duty/runs/${target.id}?${stampDutyQuery({ book_id: book.id })}`,
            session,
            { signal },
          )
        : null;
      return { runs, detail };
    },
    [session, book.id, selectedId],
  );
  const [reason, setReason] = useState('');
  const [reviewNote, setReviewNote] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');

  async function generate(): Promise<void> {
    setActionError('');
    setNotice('');
    if (reason.trim().length < 3) {
      setActionError('请填写不少于 3 个字符的生成说明。');
      return;
    }
    setSubmitting(true);
    try {
      const created = await api<StampDutyRunDetail>('/stamp-duty/runs', session, {
        method: 'POST',
        body: { book_id: book.id, reason: reason.trim() },
      });
      setNotice(
        `已生成计提底稿 v${created.version_no}（草稿，待独立复核），${created.contract_count} 份合同，合计 ${created.total} 元。`,
      );
      setReason('');
      setConfirmed(false);
      setReviewNote('');
      setSelectedId(created.id);
      state.reload();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  async function review(detail: StampDutyRunDetail): Promise<void> {
    setActionError('');
    setNotice('');
    if (!confirmed) {
      setActionError('复核底稿必须显式勾选确认已核对合同金额、税目映射与政策版本。');
      return;
    }
    setSubmitting(true);
    try {
      const reviewed = await api<StampDutyRunDetail>(
        `/stamp-duty/runs/${detail.id}/review`,
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            expected_version: detail.version_no,
            confirmed: true,
            note: reviewNote.trim(),
          },
        },
      );
      setNotice(
        `计提底稿 v${reviewed.version_no} 已由独立复核人复核（合计 ${reviewed.total} 元）；复核后不可修改，如需调整请生成新版本。`,
      );
      setConfirmed(false);
      setReviewNote('');
      state.reload();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无数据。</p>;
  const { runs, detail } = state.data;

  return (
    <div className="sd-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <div className="sd-toolbar">
        <h3>印花税计提底稿（{runs.period}）</h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      <p className="sd-caption">{runs.note}</p>

      {runs.can_edit ? (
        <section className="sd-block">
          <h4>生成新版底稿</h4>
          <div className="sd-inline-form">
            <input
              value={reason}
              maxLength={500}
              placeholder="生成说明（至少 3 字），如：按本期合成合同生成"
              onChange={(event) => setReason(event.target.value)}
            />
            <button
              type="button"
              className="dw-btn dw-btn-primary"
              disabled={submitting}
              onClick={generate}
            >
              {submitting ? '生成中…' : '生成计提底稿'}
            </button>
          </div>
          <p className="sd-caption">
            底稿由现有确定性印花税引擎按“合同金额（分）×
            政策库冻结税率（万分比）”逐分计算；版本只增不改。
          </p>
        </section>
      ) : (
        <p className="sd-caption">当前账号没有账套编辑权限，不能生成底稿。</p>
      )}
      {actionError ? <ErrorNote message={actionError} /> : null}
      {notice ? <OkNote>{notice}</OkNote> : null}

      <section className="sd-block">
        <h4>底稿版本</h4>
        {runs.runs.length === 0 ? (
          <p className="dw-empty">尚无计提底稿。</p>
        ) : (
          <div className="sd-table-wrap">
            <table className="sd-table">
              <thead>
                <tr>
                  <th>版本</th>
                  <th>状态</th>
                  <th>合同数</th>
                  <th>合计（元）</th>
                  <th>生成说明</th>
                  <th>生成时间</th>
                  <th>复核时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {runs.runs.map((item) => (
                  <tr
                    key={item.id}
                    className={item.id === detail?.id ? 'sd-row-selected' : undefined}
                  >
                    <td>v{item.version_no}</td>
                    <td>
                      <StatusTag status={item.status} label={item.status_label} />
                    </td>
                    <td className="sd-num">{item.contract_count}</td>
                    <td className="sd-num">{item.total}</td>
                    <td>{item.reason}</td>
                    <td>{formatTime(item.created_at)}</td>
                    <td>{formatTime(item.reviewed_at)}</td>
                    <td>
                      <button
                        type="button"
                        className="dw-btn"
                        onClick={() => {
                          setSelectedId(item.id);
                          setActionError('');
                          setNotice('');
                        }}
                      >
                        {item.id === detail?.id ? '当前查看' : '查看'}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {detail ? (
        <section className="sd-block">
          <h4>
            底稿明细 v{detail.version_no}（
            {stampDutyRunStatusLabels[detail.status] ?? detail.status_label}）
          </h4>
          <dl className="sd-stats">
            <div className="sd-stat">
              <dt>计提合计</dt>
              <dd>{detail.total} 元</dd>
            </div>
            <div className="sd-stat">
              <dt>合同数量</dt>
              <dd>{detail.contract_count} 份</dd>
            </div>
            <div className="sd-stat">
              <dt>制单人</dt>
              <dd>{detail.created_by}</dd>
            </div>
            <div className="sd-stat">
              <dt>复核人</dt>
              <dd>{detail.reviewed_by ?? '—'}</dd>
            </div>
            <div className="sd-stat">
              <dt>来源摘要</dt>
              <dd className="sd-mono sd-digest">{detail.source_digest}</dd>
            </div>
          </dl>
          <RunLinesTable lines={detail.lines} />
          {detail.review_note ? <p className="sd-caption">复核说明：{detail.review_note}</p> : null}
          <details className="sd-details">
            <summary>冻结的政策与映射快照</summary>
            <ul className="sd-list">
              {detail.policy_refs.map((item, index) => (
                <li key={index} className="sd-mono">
                  {String(item.contract_type ?? '')} → {String(item.policy_code ?? '')}{' '}
                  {String(item.policy_name ?? '')}（政策 v{String(item.policy_version_no ?? '')}
                  ，映射 v{String(item.version_no ?? item.mapping_version_no ?? '')}，税率{' '}
                  {String(item.rate_text ?? '') || `${String(item.rate_bp ?? '')}‱`}，自{' '}
                  {String(item.effective_from ?? '')}）
                </li>
              ))}
            </ul>
          </details>

          {detail.status === 'draft' ? (
            detail.can_review ? (
              <div className="sd-review-form">
                <h5>独立复核</h5>
                <label className="dw-field">
                  <span>复核说明（可选）</span>
                  <input
                    value={reviewNote}
                    maxLength={500}
                    onChange={(event) => setReviewNote(event.target.value)}
                  />
                </label>
                <label className="sd-check-line">
                  <input
                    type="checkbox"
                    checked={confirmed}
                    onChange={(event) => setConfirmed(event.target.checked)}
                  />
                  <span>我已核对合同金额、税目映射与所引用政策版本，确认本底稿金额无误</span>
                </label>
                <div className="sd-actions">
                  <button
                    type="button"
                    className="dw-btn dw-btn-primary"
                    disabled={submitting}
                    onClick={() => review(detail)}
                  >
                    {submitting ? '复核中…' : '确认独立复核'}
                  </button>
                </div>
              </div>
            ) : (
              <p className="sd-caption">
                草稿待独立复核：需要具备账套复核权限，且复核人不能是底稿制单人本人（
                {detail.created_by}）。
              </p>
            )
          ) : null}
        </section>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 申报 / 缴款回执登记
// ---------------------------------------------------------------------------

function RecordsPanel({ session, book }: { session: Session; book: Book }) {
  const state = useLoad(
    (signal) =>
      Promise.all([
        api<StampDutyRunsResponse>(
          `/stamp-duty/runs?${stampDutyQuery({ book_id: book.id })}`,
          session,
          { signal },
        ),
        api<StampDutyRecordsResponse>(
          `/stamp-duty/records?${stampDutyQuery({ book_id: book.id })}`,
          session,
          { signal },
        ),
      ]),
    [session, book.id],
  );
  const [targetRunId, setTargetRunId] = useState('');
  const [recordType, setRecordType] = useState<'filing' | 'payment'>('filing');
  const [externalRef, setExternalRef] = useState('');
  const [occurredOn, setOccurredOn] = useState(`${book.period}-01`);
  const [amount, setAmount] = useState('');
  const [note, setNote] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    setOccurredOn(`${book.period}-01`);
  }, [book.period]);

  const runsData = state.data?.[0];
  const recordsData = state.data?.[1];
  const reviewedRuns = (runsData?.runs ?? []).filter((item) => item.status === 'reviewed');
  const effectiveRunId = reviewedRuns.some((item) => item.id === targetRunId)
    ? targetRunId
    : (reviewedRuns[0]?.id ?? '');

  async function register(): Promise<void> {
    setActionError('');
    setNotice('');
    if (!effectiveRunId) {
      setActionError('需先生成并独立复核底稿后，才可登记该底稿的回执。');
      return;
    }
    if (externalRef.trim().length < 3) {
      setActionError('外部回执编号至少 3 个字符。');
      return;
    }
    if (!isStampDutyDate(occurredOn.trim())) {
      setActionError('回执日期格式应为 YYYY-MM-DD。');
      return;
    }
    if (!moneyPattern(amount)) {
      setActionError('回执金额格式应为非负金额，最多两位小数（例如 6051.00）。');
      return;
    }
    if (!confirmed) {
      setActionError(
        '登记回执必须勾选确认：该回执由人工登记，系统不代申报、不代缴，也不校验真伪。',
      );
      return;
    }
    setSubmitting(true);
    try {
      const created = await api<StampDutyRecord>(
        `/stamp-duty/runs/${effectiveRunId}/records`,
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            run_id: effectiveRunId,
            record_type: recordType,
            external_ref: externalRef.trim(),
            occurred_on: occurredOn.trim(),
            amount: amount.trim(),
            note: note.trim(),
            confirmed: true,
          },
        },
      );
      setNotice(
        `已登记${created.record_type_label} ${created.external_ref}（金额 ${created.amount} 元，日期 ${created.occurred_on}）。已登记回执不可修改或删除，如需更正请追加新记录。`,
      );
      setExternalRef('');
      setAmount('');
      setNote('');
      setConfirmed(false);
      state.reload();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data || !runsData || !recordsData) {
    return <p className="dw-empty">暂无数据。</p>;
  }

  return (
    <div className="sd-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <div className="sd-toolbar">
        <h3>申报 / 缴款回执登记（{recordsData.period}）</h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      <p className="sd-caption">{stampDutyRecordNotice}</p>

      {recordsData.can_edit ? (
        reviewedRuns.length === 0 ? (
          <p className="dw-empty">
            尚无已复核的计提底稿；请先在“计提底稿”中生成并由独立复核人复核后，再登记对应底稿的申报/缴款回执。
          </p>
        ) : (
          <section className="sd-block">
            <h4>人工登记回执</h4>
            <div className="sd-form">
              <label className="dw-field">
                <span>对应已复核底稿</span>
                <select
                  value={effectiveRunId}
                  onChange={(event) => setTargetRunId(event.target.value)}
                >
                  {reviewedRuns.map((item) => (
                    <option key={item.id} value={item.id}>
                      底稿 v{item.version_no}（已复核，合计 {item.total} 元）
                    </option>
                  ))}
                </select>
              </label>
              <label className="dw-field">
                <span>回执类型</span>
                <select
                  value={recordType}
                  onChange={(event) => setRecordType(event.target.value as 'filing' | 'payment')}
                >
                  <option value="filing">申报回执</option>
                  <option value="payment">缴款回执</option>
                </select>
              </label>
              <label className="dw-field">
                <span>外部回执编号</span>
                <input
                  value={externalRef}
                  maxLength={100}
                  placeholder="如 WS-202610-001 / PAY-202610-001"
                  onChange={(event) => setExternalRef(event.target.value)}
                />
              </label>
              <label className="dw-field">
                <span>申报 / 缴款日期（YYYY-MM-DD）</span>
                <input
                  value={occurredOn}
                  maxLength={10}
                  onChange={(event) => setOccurredOn(event.target.value)}
                />
              </label>
              <label className="dw-field">
                <span>回执金额（元）</span>
                <input
                  value={amount}
                  inputMode="decimal"
                  placeholder="与底稿合计逐分核对"
                  onChange={(event) => setAmount(event.target.value)}
                />
              </label>
              <label className="dw-field">
                <span>备注（可选）</span>
                <input
                  value={note}
                  maxLength={300}
                  onChange={(event) => setNote(event.target.value)}
                />
              </label>
            </div>
            <label className="sd-check-line">
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(event) => setConfirmed(event.target.checked)}
              />
              <span>
                我确认该回执为人工在电子税局/银行等外部渠道完成申报或缴款后取得，并如实登记；本系统不代申报、不代缴、不校验真伪
              </span>
            </label>
            <div className="sd-actions">
              <button
                type="button"
                className="dw-btn dw-btn-primary"
                disabled={submitting}
                onClick={register}
              >
                {submitting ? '登记中…' : '登记回执'}
              </button>
            </div>
            <p className="sd-caption">
              回执登记只追加到所选已复核底稿；比对时按底稿维度汇总申报回执与缴款回执金额并逐分核对。
            </p>
          </section>
        )
      ) : (
        <p className="sd-caption">当前账号没有账套编辑权限，仅可查看回执登记记录。</p>
      )}
      {actionError ? <ErrorNote message={actionError} /> : null}
      {notice ? <OkNote>{notice}</OkNote> : null}

      <section className="sd-block">
        <h4>已登记回执（只追加）</h4>
        {recordsData.records.length === 0 ? (
          <p className="dw-empty">尚无回执登记记录。</p>
        ) : (
          <div className="sd-table-wrap">
            <table className="sd-table">
              <thead>
                <tr>
                  <th>底稿版本</th>
                  <th>回执类型</th>
                  <th>外部编号</th>
                  <th>日期</th>
                  <th>金额（元）</th>
                  <th>备注</th>
                  <th>登记时间</th>
                </tr>
              </thead>
              <tbody>
                {recordsData.records.map((item) => (
                  <tr key={item.id}>
                    <td>v{item.run_version_no}</td>
                    <td>
                      {item.record_type_label ||
                        stampDutyRecordTypeLabels[item.record_type] ||
                        item.record_type}
                    </td>
                    <td className="sd-mono">{item.external_ref}</td>
                    <td>{item.occurred_on}</td>
                    <td className="sd-num">{item.amount}</td>
                    <td>{item.note}</td>
                    <td>{formatTime(item.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 差异比对
// ---------------------------------------------------------------------------

function DifferenceTable({ differences }: { differences: StampDutyDifference[] }) {
  if (differences.length === 0) return <p className="dw-empty">本次比对无差异。</p>;
  return (
    <div className="sd-table-wrap">
      <table className="sd-table">
        <thead>
          <tr>
            <th>差异码</th>
            <th>名称</th>
            <th>级别</th>
            <th>说明</th>
            <th>底稿应计（元）</th>
            <th>已登记（元）</th>
            <th>差额（元）</th>
          </tr>
        </thead>
        <tbody>
          {differences.map((item, index) => (
            <tr key={`${item.code}-${index}`}>
              <td className="sd-mono">{item.code}</td>
              <td>{stampDutyDifferenceLabels[item.code] ?? item.label}</td>
              <td>
                <Tag tone={item.blocking ? 'danger' : 'pending'}>
                  {item.blocking ? '阻断' : '提示'}
                </Tag>
              </td>
              <td>{item.message}</td>
              <td className="sd-num">{stampDutyMoneyText(item.expected_cents)}</td>
              <td className="sd-num">{stampDutyMoneyText(item.registered_cents)}</td>
              <td className="sd-num">{stampDutyMoneyText(item.difference_cents)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ReconciliationCard({ item }: { item: StampDutyReconciliation }) {
  return (
    <article className="sd-card">
      <header className="sd-card-head">
        <strong>比对 v{item.version_no}</strong>
        <StatusTag status={item.status} label={item.status_label} />
        <span className="sd-caption">
          对应底稿 v{item.run_version_no} · 差异 {item.difference_count} 项（阻断{' '}
          {item.blocking_count} 项）
        </span>
      </header>
      <dl className="sd-stats">
        <div className="sd-stat">
          <dt>申报回执合计</dt>
          <dd>
            {item.filing_count} 笔 · {item.filing_total} 元
          </dd>
        </div>
        <div className="sd-stat">
          <dt>缴款回执合计</dt>
          <dd>
            {item.payment_count} 笔 · {item.payment_total} 元
          </dd>
        </div>
        <div className="sd-stat">
          <dt>比对时间</dt>
          <dd>{formatTime(item.created_at)}</dd>
        </div>
        <div className="sd-stat">
          <dt>内容摘要</dt>
          <dd className="sd-mono sd-digest">{item.content_sha256}</dd>
        </div>
      </dl>
      <DifferenceTable differences={item.differences} />
    </article>
  );
}

function ReconciliationPanel({ session, book }: { session: Session; book: Book }) {
  const state = useLoad(
    (signal) =>
      Promise.all([
        api<StampDutyReconciliationsResponse>(
          `/stamp-duty/reconciliations?${stampDutyQuery({ book_id: book.id })}`,
          session,
          { signal },
        ),
        api<StampDutyRunsResponse>(
          `/stamp-duty/runs?${stampDutyQuery({ book_id: book.id })}`,
          session,
          { signal },
        ),
      ]),
    [session, book.id],
  );
  const [runId, setRunId] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');

  const reconciliationsData = state.data?.[0];
  const runsData = state.data?.[1];
  const reviewedRuns = (runsData?.runs ?? []).filter((item) => item.status === 'reviewed');

  async function createReconciliation(): Promise<void> {
    setActionError('');
    setNotice('');
    setSubmitting(true);
    try {
      const created = await api<StampDutyReconciliation & { note: string }>(
        '/stamp-duty/reconciliations',
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            ...(runId ? { run_id: runId } : {}),
          },
        },
      );
      setNotice(
        `已生成差异比对 v${created.version_no}：${created.status_label}（差异 ${created.difference_count} 项，其中阻断 ${created.blocking_count} 项）。`,
      );
      setRunId('');
      state.reload();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data || !reconciliationsData || !runsData) {
    return <p className="dw-empty">暂无数据。</p>;
  }

  return (
    <div className="sd-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <div className="sd-toolbar">
        <h3>差异比对（底稿 × 回执 × 当前合同台账）</h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      <p className="sd-caption">
        比对只读可复算：以已复核底稿为基准，逐分核对申报回执、缴款回执与当前有效合同台账，差异结果冻结记录、不修改任何上游单据。
        阻断差异归零前不得视为闭环完成。
      </p>

      {reconciliationsData.can_edit ? (
        reviewedRuns.length === 0 ? (
          <p className="dw-empty">尚无已复核的计提底稿；请先生成并独立复核底稿后再进行比对。</p>
        ) : (
          <section className="sd-block">
            <h4>生成比对版本</h4>
            <div className="sd-inline-form">
              <label className="dw-field">
                <span>比对基准底稿</span>
                <select value={runId} onChange={(event) => setRunId(event.target.value)}>
                  <option value="">默认使用最新已复核底稿</option>
                  {reviewedRuns.map((item) => (
                    <option key={item.id} value={item.id}>
                      底稿 v{item.version_no}（已复核，合计 {item.total} 元）
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                className="dw-btn dw-btn-primary"
                disabled={submitting}
                onClick={createReconciliation}
              >
                {submitting ? '比对中…' : '生成差异比对'}
              </button>
            </div>
          </section>
        )
      ) : (
        <p className="sd-caption">当前账号没有账套编辑权限，仅可查看比对记录。</p>
      )}
      {actionError ? <ErrorNote message={actionError} /> : null}
      {notice ? <OkNote>{notice}</OkNote> : null}

      <section className="sd-block">
        <h4>比对版本记录（只追加）</h4>
        {reconciliationsData.reconciliations.length === 0 ? (
          <p className="dw-empty">尚未生成差异比对。</p>
        ) : (
          reconciliationsData.reconciliations.map((item) => (
            <ReconciliationCard key={item.id} item={item} />
          ))
        )}
      </section>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 计提凭证
// ---------------------------------------------------------------------------

function VoucherLinkCard({
  link,
  onReload,
  canReload,
}: {
  link: StampDutyVoucherLink;
  onReload: () => void;
  canReload: boolean;
}) {
  return (
    <article className="sd-card">
      <header className="sd-card-head">
        <strong>计提凭证手工复核申请</strong>
        <Tag tone={link.posted_voucher_id ? 'ok' : 'pending'}>
          {link.request_status_label ||
            stampDutyRequestStatusLabels[link.request_status ?? ''] ||
            '未知状态'}
        </Tag>
      </header>
      <dl className="sd-stats">
        <div className="sd-stat">
          <dt>凭证申请编号</dt>
          <dd className="sd-mono">{link.request_id}</dd>
        </div>
        <div className="sd-stat">
          <dt>幂等键</dt>
          <dd className="sd-mono">{link.command_key}</dd>
        </div>
        <div className="sd-stat">
          <dt>计提金额</dt>
          <dd>{link.total} 元</dd>
        </div>
        <div className="sd-stat">
          <dt>对应底稿</dt>
          <dd>v{link.run_version_no}</dd>
        </div>
        <div className="sd-stat">
          <dt>已过账凭证</dt>
          <dd className="sd-mono">{link.posted_voucher_id ?? '尚未过账'}</dd>
        </div>
      </dl>
      <p className="sd-caption">{stampDutyVoucherNotice}</p>
      {canReload ? (
        <div className="sd-actions">
          <button type="button" className="dw-btn" onClick={onReload}>
            刷新凭证申请状态
          </button>
        </div>
      ) : null}
    </article>
  );
}

function VoucherPanel({ session, book }: { session: Session; book: Book }) {
  const state = useLoad(
    async (signal) => {
      const runs = await api<StampDutyRunsResponse>(
        `/stamp-duty/runs?${stampDutyQuery({ book_id: book.id })}`,
        session,
        { signal },
      );
      const latestReviewed = runs.runs.find((item) => item.status === 'reviewed') ?? null;
      const detail = latestReviewed
        ? await api<StampDutyRunDetail>(
            `/stamp-duty/runs/${latestReviewed.id}?${stampDutyQuery({ book_id: book.id })}`,
            session,
            { signal },
          )
        : null;
      return { runs, detail, latestReviewed };
    },
    [session, book.id],
  );
  const [voucherDate, setVoucherDate] = useState(`${book.period}-01`);
  const [description, setDescription] = useState('计提印花税');
  const [reason, setReason] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    setVoucherDate(`${book.period}-01`);
  }, [book.period]);

  const detail = state.data?.detail ?? null;

  async function createLink(target: StampDutyRunDetail): Promise<void> {
    setActionError('');
    setNotice('');
    if (!isStampDutyDate(voucherDate.trim())) {
      setActionError('凭证日期格式应为 YYYY-MM-DD。');
      return;
    }
    if (!voucherDate.trim().startsWith(`${book.period}-`)) {
      setActionError(`凭证日期必须属于当前账套月份 ${book.period}。`);
      return;
    }
    setSubmitting(true);
    try {
      const result = await api<StampDutyVoucherLinkResponse>(
        `/stamp-duty/runs/${target.id}/voucher-link`,
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            voucher_date: voucherDate.trim(),
            description: description.trim(),
            reason: reason.trim(),
          },
        },
      );
      setNotice(`${result.note}（申请状态：${result.link.request_status_label}）`);
      setReason('');
      state.reload();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无数据。</p>;
  const { runs, latestReviewed } = state.data;

  return (
    <div className="sd-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <div className="sd-toolbar">
        <h3>计提凭证联动（{runs.period}）</h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      <p className="sd-caption">{stampDutyVoucherNotice}</p>

      {!detail || !latestReviewed ? (
        <p className="dw-empty">
          尚无已复核的印花税计提底稿；请先生成并由独立复核人复核底稿，再生成计提凭证申请。
        </p>
      ) : (
        <>
          <section className="sd-block">
            <h4>
              最新已复核底稿 v{detail.version_no} · 合计 {detail.total} 元
            </h4>
            <p className="sd-caption">
              凭证内容：借 税金及附加（6403）{detail.total} 元，贷 应交税费—应交印花税（2221.04）
              {detail.total} 元；由既有确定性引擎与会计科目映射生成，遵循既定手工凭证复核流程。
            </p>
            {detail.reviewed_at ? (
              <p className="sd-caption">
                复核时间：{formatTime(detail.reviewed_at)}
                {detail.review_note ? ` · 复核说明：${detail.review_note}` : ''}
              </p>
            ) : null}
          </section>

          {detail.voucher_link ? (
            <VoucherLinkCard
              link={detail.voucher_link}
              onReload={state.reload}
              canReload={!state.loading}
            />
          ) : null}

          {detail.can_voucher ? (
            <section className="sd-block">
              <h4>生成待复核的手工凭证申请</h4>
              <div className="sd-form">
                <label className="dw-field">
                  <span>凭证日期（YYYY-MM-DD）</span>
                  <input
                    value={voucherDate}
                    maxLength={10}
                    onChange={(event) => setVoucherDate(event.target.value)}
                  />
                </label>
                <label className="dw-field">
                  <span>凭证摘要（可选）</span>
                  <input
                    value={description}
                    maxLength={500}
                    onChange={(event) => setDescription(event.target.value)}
                  />
                </label>
                <label className="dw-field">
                  <span>申请说明（可选）</span>
                  <input
                    value={reason}
                    maxLength={1000}
                    placeholder="如：2026-10 印花税计提，已复核底稿 v1"
                    onChange={(event) => setReason(event.target.value)}
                  />
                </label>
              </div>
              <div className="sd-actions">
                <button
                  type="button"
                  className="dw-btn dw-btn-primary"
                  disabled={submitting}
                  onClick={() => createLink(detail)}
                >
                  {submitting ? '生成中…' : '生成手工凭证申请'}
                </button>
              </div>
              <p className="sd-caption">
                同一已复核底稿重复提交会按幂等键重放，不会新建第二张凭证申请；申请生成后需在手工凭证复核链路中由独立复核人批准并由有权人员过账。
              </p>
            </section>
          ) : (
            <p className="sd-caption">
              当前底稿不满足生成凭证申请条件：需为最新已复核底稿、应纳税额大于
              0、具备账套编辑权限且当前账套期间处于开放状态。
            </p>
          )}
          {actionError ? <ErrorNote message={actionError} /> : null}
          {notice ? <OkNote>{notice}</OkNote> : null}
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 主组件
// ---------------------------------------------------------------------------

export function StampDutyWorkbench({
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
  const [tab, setTab] = useState<StampDutyTab>('overview');

  return (
    <div className="ep sd">
      <div className="ep-head">
        <div>
          <h2>印花税闭环</h2>
          <p className="dw-sub">
            E6 合同台账 → 税目映射（引用政策库印花税条目）→
            计提底稿（确定性引擎逐分计算、独立复核）→ 申报/缴款回执人工登记 → 差异比对 →
            计提凭证（既有手工凭证复核与过账链路）。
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
      <p className="sd-notice" role="note">
        {stampDutyBoundaryNotice}
      </p>
      {!book || !book.company_id ? (
        <p className="dw-empty">请选择账套后使用印花税闭环。</p>
      ) : (
        <>
          <div className="dw-mode-tabs" role="tablist" aria-label="印花税闭环分区">
            {stampDutyTabs.map((item) => (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={tab === item.id}
                className={`dw-chip ${tab === item.id ? 'is-active' : ''}`}
                onClick={() => setTab(item.id)}
              >
                {item.label}
              </button>
            ))}
          </div>
          <p className="sd-caption">
            当前账套期间：{book.period} ·
            税目/税率仅引用政策库版本化条目，模型不决定税目或税率、不计算税额。
          </p>
          {tab === 'overview' ? <OverviewPanel session={session} book={book} /> : null}
          {tab === 'mappings' ? <MappingsPanel session={session} book={book} /> : null}
          {tab === 'contracts' ? <ContractsPanel session={session} book={book} /> : null}
          {tab === 'runs' ? <RunsPanel session={session} book={book} /> : null}
          {tab === 'records' ? <RecordsPanel session={session} book={book} /> : null}
          {tab === 'reconciliation' ? <ReconciliationPanel session={session} book={book} /> : null}
          {tab === 'voucher' ? <VoucherPanel session={session} book={book} /> : null}
        </>
      )}
    </div>
  );
}
