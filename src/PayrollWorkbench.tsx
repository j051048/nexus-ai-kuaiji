import { useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import {
  isPayrollDate,
  isPayrollPeriod,
  payrollAccountKeyLabels,
  payrollBookIsRehearsal,
  payrollBookPurposeLabel,
  payrollBoundaryNotice,
  payrollCalcKindLabels,
  payrollCategoryLabels,
  payrollCentsToInput,
  payrollFormalNotice,
  payrollFormalWriteHint,
  payrollIntegerText,
  payrollMoneyText,
  payrollPolicyNotice,
  payrollQuery,
  payrollRateText,
  payrollRefusalMessages,
  payrollRequestStatusLabels,
  payrollRehearsalNotice,
  payrollRunNotice,
  payrollSideLabels,
  payrollSyntheticReminder,
  payrollTabs,
  payrollVoucherKindLabels,
  payrollVoucherNotice,
  payrollYuanToCents,
  type PayrollInventory,
  type PayrollBracket,
  type PayrollEmployeesResponse,
  type PayrollEventsResponse,
  type PayrollIit,
  type PayrollItem,
  type PayrollItemsResponse,
  type PayrollOverview,
  type PayrollPaymentsResponse,
  type PayrollPoliciesResponse,
  type PayrollPolicy,
  type PayrollRun,
  type PayrollRunResponse,
  type PayrollRunSummary,
  type PayrollRunsResponse,
  type PayrollSocial,
  type PayrollTab,
  type PayrollVoucherLinkResponse,
  type PayrollVoucherLinksResponse,
} from './payroll-types';
import type { Book, Session } from './types';
import './documents-workbench.css';
import './payroll.css';

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function bookTitle(book: Book): string {
  return `${book.company_name ? `${book.company_name} · ` : ''}${book.name} · ${book.period}`;
}

function PurposeBadge({ book }: { book: Book }) {
  const rehearsal = payrollBookIsRehearsal(book);
  return (
    <span className={`py-purpose-badge ${rehearsal ? 'is-rehearsal' : 'is-formal'}`}>
      {payrollBookPurposeLabel(book)}
    </span>
  );
}

const inventoryCountLabels: Record<string, string> = {
  policies: '政策版本',
  items: '工资项目版本',
  employees: '合成员工',
  runs: '工资批次',
  payments: '发放登记',
  voucher_links: '凭证申请关联',
};

const inventoryRequestStatusLabels: Record<string, string> = {
  pending: '待独立复核',
  approved: '已批准待过账',
  rejected: '已驳回',
  posted: '已过账',
  withdrawn: '已撤回',
};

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
    <p className="py-error" role="alert">
      {message}
    </p>
  );
}

function OkNote({ children }: { children: string }) {
  return (
    <p className="py-ok" role="status">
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
  return <span className={`py-tag py-tag-${tone}`}>{children}</span>;
}

function statusTone(status: string): 'ok' | 'danger' | 'pending' | 'muted' {
  if (
    status === 'active' ||
    status === 'reviewed' ||
    status === 'approved' ||
    status === 'posted'
  ) {
    return 'ok';
  }
  if (status === 'draft' || status === 'pending') return 'pending';
  if (status === 'rejected') return 'danger';
  return 'muted';
}

function StatusTag({ status, label }: { status: string; label: string }) {
  return <Tag tone={statusTone(status)}>{label}</Tag>;
}

function formatTime(value: string | null): string {
  if (!value) return '—';
  return value.replace('T', ' ').slice(0, 19);
}

function shortHash(value: string | null): string {
  if (!value) return '—';
  return value.length > 16 ? `${value.slice(0, 16)}…` : value;
}

// ---------------------------------------------------------------------------
// 概览
// ---------------------------------------------------------------------------

function InventoryCard({ book, inventory }: { book: Book; inventory: PayrollInventory }) {
  const rehearsal = Boolean(inventory.is_rehearsal);
  const counts = Object.entries(inventoryCountLabels).map(
    ([key, label]) => [label, inventory.counts[key] ?? 0] as const,
  );
  const hasRecords =
    counts.some(([, value]) => value > 0) ||
    inventory.requests.length > 0 ||
    inventory.vouchers.length > 0 ||
    inventory.other_synthetic_markers.length > 0;
  return (
    <section className={`py-card py-inventory ${rehearsal ? 'is-rehearsal' : 'is-formal'}`}>
      <h4>
        账套用途与合成来源只读盘点 <PurposeBadge book={book} />
      </h4>
      <p className="py-caption" role="note">
        {inventory.boundary}
      </p>
      <ul className="py-inventory-counts">
        {counts.map(([label, value]) => (
          <li key={label}>
            <span>{label}</span>
            <strong>{value}</strong>
          </li>
        ))}
      </ul>
      {rehearsal ? (
        <p className="py-caption">
          本账套为明确隔离的演练账套：演练链路可完整运行，全部输出均标识演练，不进入正式出表、导出、归档或交付。
        </p>
      ) : (
        <p className="py-caption">
          正式账套仅可只读盘点；历史已入账的合成工资记录不自动修改、不删除、不重置。
        </p>
      )}
      {inventory.requests.length > 0 ? (
        <div className="py-table-wrap">
          <table className="py-table">
            <thead>
              <tr>
                <th>工资凭证申请</th>
                <th>状态</th>
                <th>服务端幂等键</th>
                <th>账簿状态</th>
              </tr>
            </thead>
            <tbody>
              {inventory.requests.map((item) => (
                <tr key={item.id}>
                  <td className="py-mono">{shortHash(item.id)}</td>
                  <td>
                    {inventoryRequestStatusLabels[item.status] ?? item.status}
                    {rehearsal && item.status === 'posted' ? '（演练）' : ''}
                  </td>
                  <td className="py-mono">{item.command_key}</td>
                  <td>{item.posted ? '已过账（只读）' : '未过账'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {inventory.vouchers.length > 0 ? (
        <div className="py-table-wrap">
          <table className="py-table">
            <thead>
              <tr>
                <th>凭证号</th>
                <th>日期</th>
                <th>摘要</th>
                <th>状态</th>
                <th>借方 / 贷方（分）</th>
                <th>来源</th>
              </tr>
            </thead>
            <tbody>
              {inventory.vouchers.map((voucher) => (
                <tr key={voucher.id}>
                  <td className="py-mono">{voucher.voucher_no}</td>
                  <td>{voucher.voucher_date}</td>
                  <td>{voucher.description}</td>
                  <td>
                    {voucher.status === 'posted'
                      ? rehearsal
                        ? '已过账（演练）'
                        : '已过账（历史只读）'
                      : voucher.status}
                  </td>
                  <td className="py-num">
                    {voucher.debit_cents} / {voucher.credit_cents}
                  </td>
                  <td>
                    {voucher.voucher_kind
                      ? (payrollVoucherKindLabels[voucher.voucher_kind] ?? voucher.voucher_kind)
                      : '工资来源'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {inventory.other_synthetic_markers.length > 0 ? (
        <ul className="py-list">
          {inventory.other_synthetic_markers.map((marker) => (
            <li key={`${marker.kind}-${marker.version}`}>
              {marker.label}（v{marker.version} · {marker.status}）：{marker.detail}
            </li>
          ))}
        </ul>
      ) : null}
      {!hasRecords ? <p className="dw-empty">账套内暂未发现合成工资或合成演练记录。</p> : null}
      <p className="py-caption">
        <strong>人工纠错路径：</strong>
        {inventory.correction_path}
      </p>
    </section>
  );
}

function OverviewPanel({ session, book }: { session: Session; book: Book }) {
  const state = useLoad(
    (signal) =>
      api<PayrollOverview>(`/payroll/overview?${payrollQuery({ book_id: book.id })}`, session, {
        signal,
      }),
    [session, book.id],
  );

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无数据。</p>;
  const overview = state.data;
  const catalog = overview.catalog;
  const active = overview.active_policy_for_period;

  return (
    <div className="py-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <p className="py-notice" role="note">
        {overview.boundary}
      </p>
      <div className="py-toolbar">
        <h3>
          期间 {overview.period} · {bookTitle(book)} <PurposeBadge book={book} />
        </h3>
        <div className="py-actions">
          <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
            刷新
          </button>
        </div>
      </div>
      <dl className="py-stats">
        <div className="py-stat">
          <dt>当前期间适用政策版本</dt>
          <dd>
            {active
              ? `v${active.version_no} · ${active.title}（生效 ${active.effective_from}）`
              : '无当前期间生效版本'}
          </dd>
        </div>
        <div className="py-stat">
          <dt>政策版本 / 待独立确认</dt>
          <dd>
            {overview.policy_count} 个版本 / {overview.draft_policy ? '有草稿待确认' : '无草稿'}
          </dd>
        </div>
        <div className="py-stat">
          <dt>工资项目规则版本</dt>
          <dd>
            {overview.item_count} 个版本（当前期间适用 {overview.rules_for_period_count} 个）
          </dd>
        </div>
        <div className="py-stat">
          <dt>合成员工档案</dt>
          <dd>{overview.employee_count} 人</dd>
        </div>
        <div className="py-stat">
          <dt>本期间工资批次</dt>
          <dd>
            {overview.runs.length} 个（最新{' '}
            {overview.latest_run
              ? `v${overview.latest_run.version_no} · ${overview.latest_run.status_label}`
              : '—'}
            ）
          </dd>
        </div>
        <div className="py-stat">
          <dt>最新已复核批次</dt>
          <dd>
            {overview.latest_reviewed_run
              ? `v${overview.latest_reviewed_run.version_no} · 实发 ${payrollMoneyText(overview.latest_reviewed_run.net_pay_cents)} 元`
              : '—'}
          </dd>
        </div>
        <div className="py-stat">
          <dt>发放登记 / 凭证申请</dt>
          <dd>
            {overview.payments.length} 笔 / {overview.voucher_links.length} 张
          </dd>
        </div>
      </dl>
      {overview.inventory ? <InventoryCard book={book} inventory={overview.inventory} /> : null}
      <section className="py-card">
        <h4>边界与不变量</h4>
        <ul className="py-list">
          <li>员工档案仅接受合成数据（synthetic_only={String(overview.employees_synthetic)}）。</li>
          <li>
            不内置法定税率或费率（statutory_rates_hardcoded=
            {String(catalog.statutory_rates_hardcoded)}），全部数值来自已确认政策版本。
          </li>
          <li>
            不自动过账（auto_post={String(catalog.auto_post)}），不代发工资（auto_pay=
            {String(catalog.auto_pay)}），不连接个税申报（tax_filing_connected=
            {String(catalog.tax_filing_connected)}）。
          </li>
          <li>当前期间没有生效政策时明确拒绝计算，不会套用历史期间版本或任何缺省值。</li>
        </ul>
      </section>
      <section className="py-card">
        <h4>无覆盖时明确拒绝</h4>
        <ul className="py-list">
          {Object.entries(payrollRefusalMessages).map(([code, text]) => (
            <li key={code}>
              <code>{code}</code>：{text}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 政策版本
// ---------------------------------------------------------------------------

type BracketRow = { lower: string; upper: string; rate: string; quick: string };
type SocialRow = { code: string; name: string; side: 'employee' | 'employer'; rate: string };

const EMPTY_BRACKET: BracketRow = { lower: '', upper: '', rate: '', quick: '' };
const EMPTY_SOCIAL: SocialRow = { code: '', name: '', side: 'employee', rate: '' };

function buildBrackets(rows: BracketRow[]): PayrollBracket[] | string {
  if (rows.length === 0) return '至少需要登记一档个人所得税税率档。';
  const brackets: PayrollBracket[] = [];
  for (const [index, row] of rows.entries()) {
    const lower = payrollYuanToCents(row.lower);
    if (lower === null) return `第 ${index + 1} 档下限必须是以元为单位、最多两位小数的非负金额。`;
    const upper = row.upper.trim() === '' ? null : payrollYuanToCents(row.upper);
    if (row.upper.trim() !== '' && upper === null) {
      return `第 ${index + 1} 档上限必须留空（无上限）或填写非负金额。`;
    }
    const rate = payrollIntegerText(row.rate);
    if (rate === null) return `第 ${index + 1} 档税率必须是非负整数基点（1 基点=0.0001）。`;
    const quick = payrollYuanToCents(row.quick);
    if (quick === null) return `第 ${index + 1} 档速算扣除数必须是非负金额。`;
    brackets.push({
      seq: index + 1,
      lower_cents: lower,
      upper_cents: upper,
      rate_bp: rate,
      quick_deduction_cents: quick,
    });
  }
  return brackets;
}

function buildSocial(
  floorText: string,
  ceilingText: string,
  rows: SocialRow[],
): PayrollSocial | string {
  const floor = floorText.trim() === '' ? null : payrollYuanToCents(floorText);
  if (floorText.trim() !== '' && floor === null) return '社保缴费基数下限必须留空或填写非负金额。';
  const ceiling = ceilingText.trim() === '' ? null : payrollYuanToCents(ceilingText);
  if (ceilingText.trim() !== '' && ceiling === null) {
    return '社保缴费基数上限必须留空或填写非负金额。';
  }
  if (rows.length === 0) return '至少需要登记一条社保/公积金项目。';
  const items = [];
  for (const [index, row] of rows.entries()) {
    const code = row.code.trim();
    const name = row.name.trim();
    if (code.length < 2) return `第 ${index + 1} 条社保项目编码至少 2 个字符。`;
    if (name.length < 2) return `第 ${index + 1} 条社保项目名称至少 2 个字符。`;
    const rate = payrollIntegerText(row.rate);
    if (rate === null) return `第 ${index + 1} 条社保项目费率必须是非负整数基点。`;
    items.push({ code, name, side: row.side, rate_bp: rate });
  }
  return { base_floor_cents: floor, base_ceiling_cents: ceiling, items };
}

function PoliciesPanel({ session, book }: { session: Session; book: Book }) {
  const state = useLoad(
    (signal) =>
      api<PayrollPoliciesResponse>(
        `/payroll/policies?${payrollQuery({ book_id: book.id })}`,
        session,
        { signal },
      ),
    [session, book.id],
  );

  const canManage = Boolean(book.permissions.manage);
  const canReview = Boolean(book.permissions.review);
  const writable = payrollBookIsRehearsal(book);

  const [title, setTitle] = useState('');
  const [effectiveFrom, setEffectiveFrom] = useState(book.period);
  const [authority, setAuthority] = useState('');
  const [sourceRef, setSourceRef] = useState('');
  const [basis, setBasis] = useState('');
  const [note, setNote] = useState('');
  const [reason, setReason] = useState('');
  const [basicDeduction, setBasicDeduction] = useState('');
  const [bracketRows, setBracketRows] = useState<BracketRow[]>([{ ...EMPTY_BRACKET }]);
  const [socialFloor, setSocialFloor] = useState('');
  const [socialCeiling, setSocialCeiling] = useState('');
  const [socialRows, setSocialRows] = useState<SocialRow[]>([{ ...EMPTY_SOCIAL }]);
  const [confirmed, setConfirmed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');

  const [confirmReason, setConfirmReason] = useState('');
  const [confirmChecked, setConfirmChecked] = useState(false);
  const [confirmError, setConfirmError] = useState('');
  const [confirmNotice, setConfirmNotice] = useState('');
  const [confirming, setConfirming] = useState(false);

  async function submitPolicy() {
    setActionError('');
    setNotice('');
    if (!canManage) {
      setActionError('当前账号没有该账套的管理权限，不能新增政策版本。');
      return;
    }
    if (!isPayrollPeriod(effectiveFrom)) {
      setActionError('生效月份须为 YYYY-MM。');
      return;
    }
    if (title.trim().length < 2) {
      setActionError('政策版本标题至少 2 个字符。');
      return;
    }
    if (authority.trim().length < 3 || basis.trim().length < 3) {
      setActionError('授权机关与政策依据均须填写（至少 3 个字符）。');
      return;
    }
    if (reason.trim().length < 3) {
      setActionError('请填写登记原因（至少 3 个字符）。');
      return;
    }
    const basic = payrollYuanToCents(basicDeduction);
    if (basic === null) {
      setActionError('基本减除费用必须是以元为单位、最多两位小数的非负金额。');
      return;
    }
    const brackets = buildBrackets(bracketRows);
    if (typeof brackets === 'string') {
      setActionError(brackets);
      return;
    }
    const social = buildSocial(socialFloor, socialCeiling, socialRows);
    if (typeof social === 'string') {
      setActionError(social);
      return;
    }
    if (!confirmed) {
      setActionError('登记工资政策版本前必须显式确认参数与依据（勾选确认）。');
      return;
    }
    setSubmitting(true);
    try {
      const result = await api<{ policy: PayrollPolicy; note: string }>(
        '/payroll/policies',
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            title: title.trim(),
            effective_from: effectiveFrom.trim(),
            authority: authority.trim(),
            source_ref: sourceRef.trim(),
            basis: basis.trim(),
            note: note.trim(),
            reason: reason.trim(),
            confirmed: true,
            iit: { basic_deduction_cents: basic, brackets } as PayrollIit,
            social_insurance: social,
          },
        },
      );
      setNotice(result.note || '政策版本草稿已登记，需由创建人以外的复核人独立确认后才生效。');
      setConfirmed(false);
      state.reload();
      setTitle('');
      setAuthority('');
      setSourceRef('');
      setBasis('');
      setNote('');
      setReason('');
      setBasicDeduction('');
      setBracketRows([{ ...EMPTY_BRACKET }]);
      setSocialFloor('');
      setSocialCeiling('');
      setSocialRows([{ ...EMPTY_SOCIAL }]);
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  async function confirmPolicy(policy: PayrollPolicy) {
    setConfirmError('');
    setConfirmNotice('');
    if (!confirmChecked) {
      setConfirmError('复核确认前必须显式确认（勾选确认）。');
      return;
    }
    if (confirmReason.trim().length < 2) {
      setConfirmError('请填写复核意见（至少 2 个字符）。');
      return;
    }
    setConfirming(true);
    try {
      const result = await api<{ policy: PayrollPolicy; note: string }>(
        `/payroll/policies/${encodeURIComponent(policy.id)}/confirm`,
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            expected_version: policy.version_no,
            confirmed: true,
            reason: confirmReason.trim(),
          },
        },
      );
      setConfirmNotice(result.note || '政策版本已由独立复核人确认生效。');
      setConfirmChecked(false);
      setConfirmReason('');
      state.reload();
    } catch (failure: unknown) {
      setConfirmError(errorMessage(failure));
    } finally {
      setConfirming(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无政策版本。</p>;
  const data = state.data;
  const draft = data.policies.find((policy) => policy.status === 'draft');

  return (
    <div className="py-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <p className="py-notice" role="note">
        {payrollPolicyNotice}
      </p>
      <div className="py-toolbar">
        <h3>政策版本（{data.policies.length} 个）</h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      {data.policies.length === 0 ? (
        <p className="dw-empty">尚未登记政策版本。</p>
      ) : (
        <div className="py-table-wrap">
          <table className="py-table">
            <thead>
              <tr>
                <th>版本</th>
                <th>标题</th>
                <th>状态</th>
                <th>生效期间</th>
                <th>基本减除费用</th>
                <th>税率档</th>
                <th>社保项目</th>
                <th>依据 / 出处</th>
                <th>指纹</th>
                <th>确认</th>
              </tr>
            </thead>
            <tbody>
              {data.policies.map((policy) => (
                <tr key={policy.id}>
                  <td>v{policy.version_no}</td>
                  <td>{policy.title}</td>
                  <td>
                    <StatusTag status={policy.status} label={policy.status_label} />
                  </td>
                  <td>
                    {policy.effective_from} ~ {policy.effective_to ?? '—'}
                    {policy.effective_as_of ? <div className="py-caption">当前期间生效</div> : null}
                  </td>
                  <td className="py-num">{payrollMoneyText(policy.iit.basic_deduction_cents)}</td>
                  <td>
                    {policy.iit.brackets
                      .map((bracket) => `#${bracket.seq} ${payrollRateText(bracket.rate_bp)}`)
                      .join('；')}
                  </td>
                  <td>
                    {policy.social_insurance.items
                      .map(
                        (item) =>
                          `${item.name}（${payrollSideLabels[item.side] ?? item.side} ${payrollRateText(item.rate_bp)}）`,
                      )
                      .join('；')}
                  </td>
                  <td>
                    {policy.authority}
                    {policy.basis ? ` · ${policy.basis}` : ''}
                    {policy.source_ref ? <div className="py-mono">{policy.source_ref}</div> : null}
                  </td>
                  <td className="py-mono" title={policy.policy_sha256}>
                    {shortHash(policy.policy_sha256)}
                  </td>
                  <td>
                    {policy.confirmed_by
                      ? `${policy.confirmed_by} · ${formatTime(policy.confirmed_at)}`
                      : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {writable && draft ? (
        <section className="py-card">
          <h4>
            独立确认政策版本 v{draft.version_no}：{draft.title}
          </h4>
          <p className="py-caption">
            创建人以外的复核人须核对税率档、速算扣除数、基本减除费用、社保费率与基数上下限，并显式确认；确认后该版本生效，旧生效版本保留为历史。
          </p>
          <div className="py-review-form">
            <label className="dw-field">
              <span>复核意见（至少 2 个字符）</span>
              <input
                value={confirmReason}
                maxLength={500}
                onChange={(event) => setConfirmReason(event.target.value)}
                placeholder="如：已按登记依据逐项核对"
              />
            </label>
            <label className="py-check-line">
              <input
                type="checkbox"
                checked={confirmChecked}
                onChange={(event) => setConfirmChecked(event.target.checked)}
              />
              <span>我确认已核对上述政策版本的参数与依据，并承担复核责任。</span>
            </label>
            <div className="py-actions">
              <button
                type="button"
                className="dw-btn dw-btn-primary"
                disabled={confirming || !canReview}
                onClick={() => confirmPolicy(draft)}
              >
                {confirming ? '确认中…' : '确认政策版本'}
              </button>
              {!canReview ? (
                <span className="py-caption">当前账号没有该账套的复核权限。</span>
              ) : null}
            </div>
          </div>
          {confirmError ? <ErrorNote message={confirmError} /> : null}
          {confirmNotice ? <OkNote>{confirmNotice}</OkNote> : null}
        </section>
      ) : null}
      {writable && canManage ? (
        <section className="py-card">
          <h4>登记政策版本（草稿，需独立确认后生效）</h4>
          <p className="py-caption">
            所有数值均由人工按依据登记，系统不提供亦不推荐任何法定数值或默认档位；参数必须是整数分与基点。
          </p>
          <div className="py-form">
            <label className="dw-field">
              <span>标题（至少 2 个字符）</span>
              <input
                value={title}
                maxLength={200}
                onChange={(event) => setTitle(event.target.value)}
              />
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
              <span>授权机关（至少 3 个字符）</span>
              <input
                value={authority}
                maxLength={300}
                onChange={(event) => setAuthority(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>出处 / 文号（可选）</span>
              <input
                value={sourceRef}
                maxLength={300}
                onChange={(event) => setSourceRef(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>政策依据（至少 3 个字符）</span>
              <input
                value={basis}
                maxLength={300}
                onChange={(event) => setBasis(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>基本减除费用（元/月）</span>
              <input
                value={basicDeduction}
                maxLength={14}
                onChange={(event) => setBasicDeduction(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>社保基数下限（元，可留空）</span>
              <input
                value={socialFloor}
                maxLength={14}
                onChange={(event) => setSocialFloor(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>社保基数上限（元，可留空）</span>
              <input
                value={socialCeiling}
                maxLength={14}
                onChange={(event) => setSocialCeiling(event.target.value)}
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
            <label className="dw-field">
              <span>登记原因（至少 3 个字符）</span>
              <input
                value={reason}
                maxLength={500}
                onChange={(event) => setReason(event.target.value)}
              />
            </label>
          </div>
          <div className="py-block">
            <h4>个人所得税税率档（逐档登记）</h4>
            {bracketRows.map((row, index) => (
              <div className="py-row" key={index}>
                <label className="dw-field">
                  <span>第 {index + 1} 档下限（元）</span>
                  <input
                    value={row.lower}
                    maxLength={14}
                    onChange={(event) =>
                      setBracketRows((rows) =>
                        rows.map((item, i) =>
                          i === index ? { ...item, lower: event.target.value } : item,
                        ),
                      )
                    }
                  />
                </label>
                <label className="dw-field">
                  <span>上限（元，留空=无上限）</span>
                  <input
                    value={row.upper}
                    maxLength={14}
                    onChange={(event) =>
                      setBracketRows((rows) =>
                        rows.map((item, i) =>
                          i === index ? { ...item, upper: event.target.value } : item,
                        ),
                      )
                    }
                  />
                </label>
                <label className="dw-field">
                  <span>税率（基点，1%=100）</span>
                  <input
                    value={row.rate}
                    maxLength={8}
                    onChange={(event) =>
                      setBracketRows((rows) =>
                        rows.map((item, i) =>
                          i === index ? { ...item, rate: event.target.value } : item,
                        ),
                      )
                    }
                  />
                </label>
                <label className="dw-field">
                  <span>速算扣除数（元）</span>
                  <input
                    value={row.quick}
                    maxLength={14}
                    onChange={(event) =>
                      setBracketRows((rows) =>
                        rows.map((item, i) =>
                          i === index ? { ...item, quick: event.target.value } : item,
                        ),
                      )
                    }
                  />
                </label>
                <button
                  type="button"
                  className="dw-btn"
                  disabled={bracketRows.length <= 1}
                  onClick={() => setBracketRows((rows) => rows.filter((_, i) => i !== index))}
                >
                  移除
                </button>
              </div>
            ))}
            <div className="py-actions">
              <button
                type="button"
                className="dw-btn"
                onClick={() => setBracketRows((rows) => [...rows, { ...EMPTY_BRACKET }])}
              >
                添加税率档
              </button>
            </div>
          </div>
          <div className="py-block">
            <h4>社保 / 公积金项目（逐条登记）</h4>
            {socialRows.map((row, index) => (
              <div className="py-row" key={index}>
                <label className="dw-field">
                  <span>编码（至少 2 个字符）</span>
                  <input
                    value={row.code}
                    maxLength={40}
                    onChange={(event) =>
                      setSocialRows((rows) =>
                        rows.map((item, i) =>
                          i === index ? { ...item, code: event.target.value } : item,
                        ),
                      )
                    }
                  />
                </label>
                <label className="dw-field">
                  <span>名称（至少 2 个字符）</span>
                  <input
                    value={row.name}
                    maxLength={100}
                    onChange={(event) =>
                      setSocialRows((rows) =>
                        rows.map((item, i) =>
                          i === index ? { ...item, name: event.target.value } : item,
                        ),
                      )
                    }
                  />
                </label>
                <label className="dw-field">
                  <span>缴纳方</span>
                  <select
                    value={row.side}
                    onChange={(event) =>
                      setSocialRows((rows) =>
                        rows.map((item, i) =>
                          i === index
                            ? { ...item, side: event.target.value as 'employee' | 'employer' }
                            : item,
                        ),
                      )
                    }
                  >
                    <option value="employee">个人部分</option>
                    <option value="employer">单位部分</option>
                  </select>
                </label>
                <label className="dw-field">
                  <span>费率（基点）</span>
                  <input
                    value={row.rate}
                    maxLength={8}
                    onChange={(event) =>
                      setSocialRows((rows) =>
                        rows.map((item, i) =>
                          i === index ? { ...item, rate: event.target.value } : item,
                        ),
                      )
                    }
                  />
                </label>
                <button
                  type="button"
                  className="dw-btn"
                  disabled={socialRows.length <= 1}
                  onClick={() => setSocialRows((rows) => rows.filter((_, i) => i !== index))}
                >
                  移除
                </button>
              </div>
            ))}
            <div className="py-actions">
              <button
                type="button"
                className="dw-btn"
                onClick={() => setSocialRows((rows) => [...rows, { ...EMPTY_SOCIAL }])}
              >
                添加社保项目
              </button>
            </div>
          </div>
          <label className="py-check-line">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            <span>我确认以上参数来自可追溯依据，并非系统默认值；登记后需独立复核人确认。</span>
          </label>
          <div className="py-actions">
            <button
              type="button"
              className="dw-btn dw-btn-primary"
              disabled={submitting}
              onClick={submitPolicy}
            >
              {submitting ? '登记中…' : '登记政策版本草稿'}
            </button>
          </div>
        </section>
      ) : (
        <p className="py-caption">
          {writable
            ? '当前账号没有该账套的管理权限，不能登记政策版本；已有版本可只读查看。'
            : payrollFormalWriteHint}
        </p>
      )}
      {actionError ? <ErrorNote message={actionError} /> : null}
      {notice ? <OkNote>{notice}</OkNote> : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 工资项目规则
// ---------------------------------------------------------------------------

function calcAmountText(item: PayrollItem): string {
  if (item.calc_kind === 'fixed') return `${payrollMoneyText(item.fixed_cents)} 元/期`;
  if (item.calc_kind === 'per_unit') return `${payrollMoneyText(item.unit_price_cents)} 元/单位`;
  return payrollRateText(item.rate_bp);
}

function ItemsPanel({ session, book }: { session: Session; book: Book }) {
  const state = useLoad(
    (signal) =>
      api<PayrollItemsResponse>(`/payroll/items?${payrollQuery({ book_id: book.id })}`, session, {
        signal,
      }),
    [session, book.id],
  );
  const canManage = Boolean(book.permissions.manage);
  const writable = payrollBookIsRehearsal(book);

  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [category, setCategory] = useState('earning');
  const [calcKind, setCalcKind] = useState('fixed');
  const [amount, setAmount] = useState('');
  const [effectiveFrom, setEffectiveFrom] = useState(book.period);
  const [description, setDescription] = useState('');
  const [reason, setReason] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');

  async function submitItem() {
    setActionError('');
    setNotice('');
    if (!canManage) {
      setActionError('当前账号没有该账套的管理权限，不能登记工资项目规则。');
      return;
    }
    if (code.trim().length < 2) {
      setActionError('项目编码至少 2 个字符。');
      return;
    }
    if (name.trim().length < 2) {
      setActionError('项目名称至少 2 个字符。');
      return;
    }
    if (!isPayrollPeriod(effectiveFrom)) {
      setActionError('生效月份须为 YYYY-MM。');
      return;
    }
    if (reason.trim().length < 3) {
      setActionError('请填写登记原因（至少 3 个字符）。');
      return;
    }
    const body: Record<string, unknown> = {
      book_id: book.id,
      code: code.trim(),
      name: name.trim(),
      category,
      calc_kind: calcKind,
      description: description.trim(),
      effective_from: effectiveFrom.trim(),
      reason: reason.trim(),
    };
    if (calcKind === 'fixed' || calcKind === 'per_unit') {
      const cents = payrollYuanToCents(amount);
      if (cents === null) {
        setActionError('金额须是以元为单位、最多两位小数的非负金额。');
        return;
      }
      if (calcKind === 'fixed') body.fixed_cents = cents;
      else body.unit_price_cents = cents;
    } else {
      const rate = payrollIntegerText(amount);
      if (rate === null) {
        setActionError('费率须是非负整数基点（1%=100 基点）。');
        return;
      }
      body.rate_bp = rate;
    }
    setSubmitting(true);
    try {
      const result = await api<{ item: PayrollItem; note: string }>('/payroll/items', session, {
        method: 'POST',
        body,
      });
      setNotice(result.note || '工资项目规则新版本已登记。');
      state.reload();
      setCode('');
      setName('');
      setAmount('');
      setDescription('');
      setReason('');
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无工资项目规则。</p>;
  const data = state.data;

  return (
    <div className="py-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <p className="py-notice" role="note">
        {data.boundary}
      </p>
      <div className="py-toolbar">
        <h3>工资项目规则（{data.items.length} 个版本）</h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      {data.items.length === 0 ? (
        <p className="dw-empty">尚未登记工资项目规则；未登记的规则不会被自动套用缺省值。</p>
      ) : (
        <div className="py-table-wrap">
          <table className="py-table">
            <thead>
              <tr>
                <th>编码</th>
                <th>名称</th>
                <th>类别</th>
                <th>计算方式</th>
                <th>参数</th>
                <th>版本</th>
                <th>生效期间</th>
                <th>状态</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => (
                <tr key={item.id}>
                  <td className="py-mono">{item.code}</td>
                  <td>{item.name}</td>
                  <td>{payrollCategoryLabels[item.category] ?? item.category}</td>
                  <td>{payrollCalcKindLabels[item.calc_kind] ?? item.calc_kind}</td>
                  <td>{calcAmountText(item)}</td>
                  <td>v{item.version_no}</td>
                  <td>
                    {item.effective_from} ~ {item.effective_to ?? '—'}
                  </td>
                  <td>
                    <StatusTag status={item.status} label={item.status_label} />
                  </td>
                  <td>{item.description || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {writable && canManage ? (
        <section className="py-card">
          <h4>登记工资项目规则新版本</h4>
          <p className="py-caption">
            仅登记计算规则（固定金额、单价×数量、基本工资百分比），系统不内置任何默认项目或参数；同编码新版本生效后旧版本保留为历史。
          </p>
          <div className="py-form">
            <label className="dw-field">
              <span>项目编码（至少 2 个字符）</span>
              <input
                value={code}
                maxLength={40}
                onChange={(event) => setCode(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>项目名称（至少 2 个字符）</span>
              <input
                value={name}
                maxLength={100}
                onChange={(event) => setName(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>类别</span>
              <select value={category} onChange={(event) => setCategory(event.target.value)}>
                <option value="earning">收入项</option>
                <option value="deduction">扣减项</option>
              </select>
            </label>
            <label className="dw-field">
              <span>计算方式</span>
              <select value={calcKind} onChange={(event) => setCalcKind(event.target.value)}>
                <option value="fixed">每期固定金额</option>
                <option value="per_unit">按单位数量计算</option>
                <option value="percent">按基本工资百分比</option>
              </select>
            </label>
            <label className="dw-field">
              <span>
                {calcKind === 'percent' ? '费率（基点，1%=100）' : '金额（元/期 或 元/单位）'}
              </span>
              <input
                value={amount}
                maxLength={14}
                onChange={(event) => setAmount(event.target.value)}
              />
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
              <span>说明（可选）</span>
              <input
                value={description}
                maxLength={300}
                onChange={(event) => setDescription(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>登记原因（至少 3 个字符）</span>
              <input
                value={reason}
                maxLength={500}
                onChange={(event) => setReason(event.target.value)}
              />
            </label>
          </div>
          <div className="py-actions">
            <button
              type="button"
              className="dw-btn dw-btn-primary"
              disabled={submitting}
              onClick={submitItem}
            >
              {submitting ? '登记中…' : '登记工资项目规则'}
            </button>
          </div>
        </section>
      ) : (
        <p className="py-caption">
          {writable
            ? '当前账号没有该账套的管理权限，不能登记工资项目规则；已有版本可只读查看。'
            : payrollFormalWriteHint}
        </p>
      )}
      {actionError ? <ErrorNote message={actionError} /> : null}
      {notice ? <OkNote>{notice}</OkNote> : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 合成员工
// ---------------------------------------------------------------------------

function EmployeesPanel({ session, book }: { session: Session; book: Book }) {
  const state = useLoad(
    (signal) =>
      api<PayrollEmployeesResponse>(
        `/payroll/employees?${payrollQuery({ book_id: book.id })}`,
        session,
        { signal },
      ),
    [session, book.id],
  );
  const canManage = Boolean(book.permissions.manage);
  const writable = payrollBookIsRehearsal(book);

  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [department, setDepartment] = useState('');
  const [position, setPosition] = useState('');
  const [hiredOn, setHiredOn] = useState('');
  const [idMasked, setIdMasked] = useState('');
  const [bankMasked, setBankMasked] = useState('');
  const [note, setNote] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');

  async function submitEmployee() {
    setActionError('');
    setNotice('');
    if (!canManage) {
      setActionError('当前账号没有该账套的管理权限，不能登记员工档案。');
      return;
    }
    if (code.trim().length < 2 || name.trim().length < 2) {
      setActionError('员工编码与姓名均至少 2 个字符。');
      return;
    }
    if (!isPayrollDate(hiredOn)) {
      setActionError('入职日期须为 YYYY-MM-DD 且为有效日期。');
      return;
    }
    setSubmitting(true);
    try {
      const result = await api<{ employee: { id: string }; note: string }>(
        '/payroll/employees',
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            code: code.trim(),
            name: name.trim(),
            department: department.trim(),
            position: position.trim(),
            hired_on: hiredOn.trim(),
            id_number_masked: idMasked.trim(),
            bank_account_masked: bankMasked.trim(),
            note: note.trim(),
            data_basis: 'synthetic',
          },
        },
      );
      setNotice(result.note || '合成员工档案已登记。');
      state.reload();
      setCode('');
      setName('');
      setDepartment('');
      setPosition('');
      setHiredOn('');
      setIdMasked('');
      setBankMasked('');
      setNote('');
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无员工档案。</p>;
  const data = state.data;

  return (
    <div className="py-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <p className="py-notice" role="note">
        {data.boundary}
      </p>
      <p className="py-caption" role="note">
        {payrollSyntheticReminder}
      </p>
      <div className="py-toolbar">
        <h3>合成员工档案（{data.employees.length} 人）</h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      {data.employees.length === 0 ? (
        <p className="dw-empty">尚未登记合成员工档案。</p>
      ) : (
        <div className="py-table-wrap">
          <table className="py-table">
            <thead>
              <tr>
                <th>编码</th>
                <th>姓名</th>
                <th>部门</th>
                <th>岗位</th>
                <th>入职日期</th>
                <th>脱敏证件号</th>
                <th>脱敏银行账号</th>
                <th>数据口径</th>
                <th>备注</th>
              </tr>
            </thead>
            <tbody>
              {data.employees.map((employee) => (
                <tr key={employee.id}>
                  <td className="py-mono">{employee.code}</td>
                  <td>{employee.name}</td>
                  <td>{employee.department || '—'}</td>
                  <td>{employee.position || '—'}</td>
                  <td>{employee.hired_on}</td>
                  <td className="py-mono">{employee.id_number_masked || '—'}</td>
                  <td className="py-mono">{employee.bank_account_masked || '—'}</td>
                  <td>
                    <Tag tone={employee.data_basis === 'synthetic' ? 'ok' : 'danger'}>
                      {employee.data_basis === 'synthetic' ? '合成数据' : employee.data_basis}
                    </Tag>
                  </td>
                  <td>{employee.note || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {writable && canManage ? (
        <section className="py-card">
          <h4>登记合成员工档案</h4>
          <p className="py-caption">
            仅接受合成数据（data_basis=synthetic）；系统不连接银行、不做实名核验。
          </p>
          <div className="py-form">
            <label className="dw-field">
              <span>员工编码（至少 2 个字符）</span>
              <input
                value={code}
                maxLength={60}
                onChange={(event) => setCode(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>姓名（合成，至少 2 个字符）</span>
              <input
                value={name}
                maxLength={100}
                onChange={(event) => setName(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>部门（可选）</span>
              <input
                value={department}
                maxLength={100}
                onChange={(event) => setDepartment(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>岗位（可选）</span>
              <input
                value={position}
                maxLength={100}
                onChange={(event) => setPosition(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>入职日期（YYYY-MM-DD）</span>
              <input
                value={hiredOn}
                maxLength={10}
                onChange={(event) => setHiredOn(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>脱敏证件号（可选）</span>
              <input
                value={idMasked}
                maxLength={60}
                onChange={(event) => setIdMasked(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>脱敏银行账号（可选）</span>
              <input
                value={bankMasked}
                maxLength={60}
                onChange={(event) => setBankMasked(event.target.value)}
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
          <div className="py-actions">
            <button
              type="button"
              className="dw-btn dw-btn-primary"
              disabled={submitting}
              onClick={submitEmployee}
            >
              {submitting ? '登记中…' : '登记合成员工'}
            </button>
          </div>
        </section>
      ) : (
        <p className="py-caption">
          {writable
            ? '当前账号没有该账套的管理权限，不能登记员工档案；已有档案可只读查看。'
            : payrollFormalWriteHint}
        </p>
      )}
      {actionError ? <ErrorNote message={actionError} /> : null}
      {notice ? <OkNote>{notice}</OkNote> : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 工资批次
// ---------------------------------------------------------------------------

type LineDraft = {
  employeeId: string;
  baseSalary: string;
  specialDeduction: string;
  siBase: string;
  quantities: string;
};

function parseQuantities(text: string): Record<string, number> | string {
  const trimmed = text.trim();
  if (!trimmed) return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return '数量参数须为 JSON 对象，例如 {"DUTY":2}。';
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return '数量参数须为 JSON 对象，例如 {"DUTY":2}。';
  }
  const quantities: Record<string, number> = {};
  for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
    if (typeof value !== 'number' || !Number.isInteger(value) || value < 0) {
      return `数量参数 ${key} 须为非负整数。`;
    }
    quantities[key] = value;
  }
  return quantities;
}

function RunsPanel({ session, book }: { session: Session; book: Book }) {
  const period = book.period;
  const state = useLoad(
    (signal) =>
      Promise.all([
        api<PayrollRunsResponse>(
          `/payroll/runs?${payrollQuery({ book_id: book.id, period })}`,
          session,
          { signal },
        ),
        api<PayrollEmployeesResponse>(
          `/payroll/employees?${payrollQuery({ book_id: book.id })}`,
          session,
          { signal },
        ),
      ]),
    [session, book.id, period],
  );
  const canEdit = Boolean(book.permissions.edit);
  const canReview = Boolean(book.permissions.review);
  const writable = payrollBookIsRehearsal(book);

  const [selectedRunId, setSelectedRunId] = useState('');
  const detail = useLoad(
    (signal) =>
      selectedRunId
        ? api<PayrollRunResponse>(
            `/payroll/runs/${encodeURIComponent(selectedRunId)}?${payrollQuery({ book_id: book.id })}`,
            session,
            { signal },
          )
        : Promise.resolve(null),
    [session, book.id, selectedRunId],
  );

  const [lineDrafts, setLineDrafts] = useState<LineDraft[]>([
    { employeeId: '', baseSalary: '', specialDeduction: '0.00', siBase: '', quantities: '' },
  ]);
  const [createReason, setCreateReason] = useState('');
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState('');
  const [createNotice, setCreateNotice] = useState('');

  const [reviewReason, setReviewReason] = useState('');
  const [reviewChecked, setReviewChecked] = useState(false);
  const [reviewing, setReviewing] = useState(false);
  const [reviewError, setReviewError] = useState('');
  const [reviewNotice, setReviewNotice] = useState('');

  const employees = state.data ? state.data[1].employees : [];

  function updateLine(index: number, patch: Partial<LineDraft>) {
    setLineDrafts((rows) => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  }

  async function submitRun() {
    setCreateError('');
    setCreateNotice('');
    if (!canEdit) {
      setCreateError('当前账号没有该账套的编辑权限，不能生成工资批次。');
      return;
    }
    if (createReason.trim().length < 3) {
      setCreateError('请填写生成原因（至少 3 个字符）。');
      return;
    }
    const lines = [];
    for (const [index, row] of lineDrafts.entries()) {
      if (!row.employeeId) {
        setCreateError(`第 ${index + 1} 行请选择合成员工。`);
        return;
      }
      const base = payrollYuanToCents(row.baseSalary);
      if (base === null) {
        setCreateError(`第 ${index + 1} 行基本工资须是以元为单位、最多两位小数的非负金额。`);
        return;
      }
      const special =
        row.specialDeduction.trim() === '' ? 0 : payrollYuanToCents(row.specialDeduction);
      if (special === null) {
        setCreateError(`第 ${index + 1} 行专项附加扣除须为非负金额或留空。`);
        return;
      }
      let siBase: number | null = null;
      if (row.siBase.trim() !== '') {
        siBase = payrollYuanToCents(row.siBase);
        if (siBase === null) {
          setCreateError(`第 ${index + 1} 行社保基数须留空或为非负金额。`);
          return;
        }
      }
      const quantities = parseQuantities(row.quantities);
      if (typeof quantities === 'string') {
        setCreateError(`第 ${index + 1} 行：${quantities}`);
        return;
      }
      lines.push({
        employee_id: row.employeeId,
        base_salary_cents: base,
        special_deduction_cents: special,
        si_base_cents: siBase,
        quantities,
      });
    }
    setCreating(true);
    try {
      const result = await api<{ run: PayrollRunSummary; note: string }>('/payroll/runs', session, {
        method: 'POST',
        body: {
          book_id: book.id,
          lines,
          reason: createReason.trim(),
        },
      });
      setCreateNotice(result.note || '工资批次已生成，待独立复核。');
      setSelectedRunId(result.run.id);
      state.reload();
      setCreateReason('');
    } catch (failure: unknown) {
      setCreateError(errorMessage(failure));
    } finally {
      setCreating(false);
    }
  }

  async function submitReview(run: PayrollRun) {
    setReviewError('');
    setReviewNotice('');
    if (!reviewChecked) {
      setReviewError('复核工资批次前必须显式确认（勾选确认）。');
      return;
    }
    if (reviewReason.trim().length < 2) {
      setReviewError('请填写复核意见（至少 2 个字符）。');
      return;
    }
    setReviewing(true);
    try {
      const result = await api<{ run: PayrollRunSummary; note: string }>(
        `/payroll/runs/${encodeURIComponent(run.id)}/review`,
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            expected_version: run.version_no,
            confirmed: true,
            reason: reviewReason.trim(),
          },
        },
      );
      setReviewNotice(result.note || '工资批次已由独立复核人复核。');
      setReviewChecked(false);
      setReviewReason('');
      state.reload();
      detail.reload();
    } catch (failure: unknown) {
      setReviewError(errorMessage(failure));
    } finally {
      setReviewing(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无工资批次。</p>;
  const data = state.data[0];
  const detailRun = detail.data ? detail.data.run : null;

  return (
    <div className="py-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <p className="py-notice" role="note">
        {payrollRunNotice}
      </p>
      <div className="py-toolbar">
        <h3>
          期间 {period} 工资批次（{data.runs.length} 个）
        </h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      {data.runs.length === 0 ? (
        <p className="dw-empty">{data.note || '本期间尚未生成工资批次。'}</p>
      ) : (
        <div className="py-table-wrap">
          <table className="py-table">
            <thead>
              <tr>
                <th>批次</th>
                <th>状态</th>
                <th>政策版本</th>
                <th>人数</th>
                <th>应发合计</th>
                <th>扣减合计</th>
                <th>个人社保</th>
                <th>应纳税所得额</th>
                <th>个税</th>
                <th>实发合计</th>
                <th>单位社保</th>
                <th>用工成本</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {data.runs.map((run) => (
                <tr key={run.id}>
                  <td>v{run.version_no}</td>
                  <td>
                    <StatusTag status={run.status} label={run.status_label} />
                  </td>
                  <td>v{run.policy_version_no}</td>
                  <td className="py-num">{run.employee_count}</td>
                  <td className="py-num">{payrollMoneyText(run.gross_cents)}</td>
                  <td className="py-num">{payrollMoneyText(run.deduction_cents)}</td>
                  <td className="py-num">{payrollMoneyText(run.employee_si_cents)}</td>
                  <td className="py-num">{payrollMoneyText(run.taxable_cents)}</td>
                  <td className="py-num">{payrollMoneyText(run.iit_cents)}</td>
                  <td className="py-num">{payrollMoneyText(run.net_pay_cents)}</td>
                  <td className="py-num">{payrollMoneyText(run.employer_si_cents)}</td>
                  <td className="py-num">{payrollMoneyText(run.employer_cost_cents)}</td>
                  <td>
                    <button
                      type="button"
                      className="dw-btn"
                      onClick={() => setSelectedRunId(run.id)}
                    >
                      查看明细
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {detail.loading && selectedRunId ? <LoadingNote /> : null}
      {detail.error ? <ErrorNote message={detail.error} /> : null}
      {detailRun ? (
        <section className="py-card">
          <h4>
            批次 v{detailRun.version_no} 明细 · {detailRun.status_label}
          </h4>
          <p className="py-caption">
            政策版本 v{detailRun.policy_version_no} · 政策指纹{' '}
            <span className="py-mono" title={detailRun.policy_sha256}>
              {shortHash(detailRun.policy_sha256)}
            </span>{' '}
            · 行指纹{' '}
            <span className="py-mono" title={detailRun.lines_sha256}>
              {shortHash(detailRun.lines_sha256)}
            </span>{' '}
            · 批次指纹{' '}
            <span className="py-mono" title={detailRun.fingerprint}>
              {shortHash(detailRun.fingerprint)}
            </span>
          </p>
          <div className="py-table-wrap">
            <table className="py-table">
              <thead>
                <tr>
                  <th>序</th>
                  <th>员工</th>
                  <th>基本工资</th>
                  <th>收入项</th>
                  <th>应发</th>
                  <th>扣减项</th>
                  <th>社保基数</th>
                  <th>社保明细</th>
                  <th>个税档</th>
                  <th>应纳税所得额</th>
                  <th>个税</th>
                  <th>实发</th>
                  <th>用工成本</th>
                </tr>
              </thead>
              <tbody>
                {(detailRun.lines ?? []).map((line) => (
                  <tr key={line.id}>
                    <td>{line.line_no}</td>
                    <td>
                      {line.employee_name}
                      <div className="py-caption py-mono">{line.employee_code}</div>
                    </td>
                    <td className="py-num">{payrollMoneyText(line.base_salary_cents)}</td>
                    <td>
                      {line.earnings.length === 0
                        ? '—'
                        : line.earnings
                            .map((item) => `${item.name} ${payrollMoneyText(item.amount_cents)}`)
                            .join('；')}
                    </td>
                    <td className="py-num">{payrollMoneyText(line.gross_cents)}</td>
                    <td>
                      {line.deductions.length === 0
                        ? '—'
                        : line.deductions
                            .map((item) => `${item.name} ${payrollMoneyText(item.amount_cents)}`)
                            .join('；')}
                    </td>
                    <td className="py-num">{payrollMoneyText(line.si_base_cents)}</td>
                    <td>
                      {line.si_lines.length === 0
                        ? '—'
                        : line.si_lines
                            .map(
                              (item) =>
                                `${item.name}（${payrollSideLabels[item.side] ?? item.side} ${payrollRateText(item.rate_bp)}）${payrollMoneyText(item.amount_cents)}`,
                            )
                            .join('；')}
                    </td>
                    <td>
                      #{line.bracket_seq} · {payrollRateText(line.iit_rate_bp)} · 速算{' '}
                      {payrollMoneyText(line.iit_quick_deduction_cents)}
                    </td>
                    <td className="py-num">{payrollMoneyText(line.taxable_cents)}</td>
                    <td className="py-num">{payrollMoneyText(line.iit_cents)}</td>
                    <td className="py-num">{payrollMoneyText(line.net_pay_cents)}</td>
                    <td className="py-num">{payrollMoneyText(line.employer_cost_cents)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {writable && detailRun.status === 'draft' ? (
            <div className="py-review-form">
              <h5>独立复核批次 v{detailRun.version_no}</h5>
              <p className="py-caption">
                复核人须核对人数、逐行金额、政策版本与依据；复核须由创建人以外的复核人显式确认，复核后批次不可修改，也不会自动过账。
              </p>
              <label className="dw-field">
                <span>复核意见（至少 2 个字符）</span>
                <input
                  value={reviewReason}
                  maxLength={500}
                  onChange={(event) => setReviewReason(event.target.value)}
                  placeholder="如：已逐行核对工资表与政策依据"
                />
              </label>
              <label className="py-check-line">
                <input
                  type="checkbox"
                  checked={reviewChecked}
                  onChange={(event) => setReviewChecked(event.target.checked)}
                />
                <span>我确认已核对上述批次的计算结果与政策依据，并承担复核责任。</span>
              </label>
              <div className="py-actions">
                <button
                  type="button"
                  className="dw-btn dw-btn-primary"
                  disabled={reviewing || !canReview}
                  onClick={() => submitReview(detailRun)}
                >
                  {reviewing ? '复核中…' : '确认复核工资批次'}
                </button>
                {!canReview ? (
                  <span className="py-caption">当前账号没有该账套的复核权限。</span>
                ) : null}
              </div>
            </div>
          ) : (
            <p className="py-caption">
              已复核：{formatTime(detailRun.reviewed_at)} · 复核意见：{detailRun.review_note || '—'}
            </p>
          )}
          {reviewError ? <ErrorNote message={reviewError} /> : null}
          {reviewNotice ? <OkNote>{reviewNotice}</OkNote> : null}
        </section>
      ) : null}
      {writable && canEdit ? (
        <section className="py-card">
          <h4>生成工资批次</h4>
          <p className="py-caption">
            按当前期间生效的政策版本与工资项目规则逐分确定性计算；不自动套用缺省值，缺少员工规则或税档时明确拒绝；批次生成后不可修改。
          </p>
          {employees.length === 0 ? (
            <p className="py-caption">请先在“合成员工”分区登记合成员工档案。</p>
          ) : null}
          {lineDrafts.map((row, index) => (
            <div className="py-row" key={index}>
              <label className="dw-field">
                <span>合成员工</span>
                <select
                  value={row.employeeId}
                  onChange={(event) => updateLine(index, { employeeId: event.target.value })}
                >
                  <option value="">请选择</option>
                  {employees.map((employee) => (
                    <option key={employee.id} value={employee.id}>
                      {employee.code} · {employee.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="dw-field">
                <span>基本工资（元）</span>
                <input
                  value={row.baseSalary}
                  maxLength={14}
                  onChange={(event) => updateLine(index, { baseSalary: event.target.value })}
                />
              </label>
              <label className="dw-field">
                <span>专项附加扣除（元，可留空）</span>
                <input
                  value={row.specialDeduction}
                  maxLength={14}
                  onChange={(event) => updateLine(index, { specialDeduction: event.target.value })}
                />
              </label>
              <label className="dw-field">
                <span>社保基数（元，可留空按应发）</span>
                <input
                  value={row.siBase}
                  maxLength={14}
                  onChange={(event) => updateLine(index, { siBase: event.target.value })}
                />
              </label>
              <label className="dw-field">
                <span>数量参数（JSON，如 {'{"DUTY":2}'}）</span>
                <input
                  value={row.quantities}
                  maxLength={500}
                  onChange={(event) => updateLine(index, { quantities: event.target.value })}
                />
              </label>
              <button
                type="button"
                className="dw-btn"
                disabled={lineDrafts.length <= 1}
                onClick={() => setLineDrafts((rows) => rows.filter((_, i) => i !== index))}
              >
                移除
              </button>
            </div>
          ))}
          <div className="py-actions">
            <button
              type="button"
              className="dw-btn"
              onClick={() =>
                setLineDrafts((rows) => [
                  ...rows,
                  {
                    employeeId: '',
                    baseSalary: '',
                    specialDeduction: '0.00',
                    siBase: '',
                    quantities: '',
                  },
                ])
              }
            >
              添加员工行
            </button>
          </div>
          <label className="dw-field">
            <span>生成原因（至少 3 个字符）</span>
            <input
              value={createReason}
              maxLength={500}
              onChange={(event) => setCreateReason(event.target.value)}
              placeholder="如：按 2026-10 已确认政策生成工资表"
            />
          </label>
          <div className="py-actions">
            <button
              type="button"
              className="dw-btn dw-btn-primary"
              disabled={creating}
              onClick={submitRun}
            >
              {creating ? '生成中…' : '生成工资批次（待复核）'}
            </button>
            <span className="py-caption">生成后不会自动复核、不会自动生成凭证、不会自动发放。</span>
          </div>
        </section>
      ) : (
        <p className="py-caption">
          {writable
            ? '当前账号没有该账套的编辑权限，不能生成工资批次；已有批次可只读查看。'
            : payrollFormalWriteHint}
        </p>
      )}
      {createError ? <ErrorNote message={createError} /> : null}
      {createNotice ? <OkNote>{createNotice}</OkNote> : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 发放登记
// ---------------------------------------------------------------------------

function reviewedRuns(runs: PayrollRunSummary[]): PayrollRunSummary[] {
  return runs
    .filter((run) => run.status === 'reviewed')
    .sort((left, right) => right.version_no - left.version_no);
}

function PaymentsPanel({ session, book }: { session: Session; book: Book }) {
  const period = book.period;
  const state = useLoad(
    (signal) =>
      Promise.all([
        api<PayrollPaymentsResponse>(
          `/payroll/payments?${payrollQuery({ book_id: book.id, period })}`,
          session,
          { signal },
        ),
        api<PayrollRunsResponse>(
          `/payroll/runs?${payrollQuery({ book_id: book.id, period })}`,
          session,
          { signal },
        ),
      ]),
    [session, book.id, period],
  );
  const canEdit = Boolean(book.permissions.edit);
  const writable = payrollBookIsRehearsal(book);

  const [runId, setRunId] = useState('');
  const [amount, setAmount] = useState('');
  const [paidOn, setPaidOn] = useState('');
  const [externalRef, setExternalRef] = useState('');
  const [note, setNote] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');

  async function submitPayment() {
    setActionError('');
    setNotice('');
    if (!canEdit) {
      setActionError('当前账号没有该账套的编辑权限，不能登记发放事实。');
      return;
    }
    if (!state.data) return;
    const selected = reviewedRuns(state.data[1].runs).find((run) => run.id === runId);
    if (!selected) {
      setActionError('请选择已复核的工资批次。');
      return;
    }
    const cents = payrollYuanToCents(amount);
    if (cents === null) {
      setActionError('发放金额须是以元为单位、最多两位小数的非负金额。');
      return;
    }
    if (!isPayrollDate(paidOn)) {
      setActionError('发放日期须为 YYYY-MM-DD 且为有效日期。');
      return;
    }
    if (externalRef.trim().length < 3) {
      setActionError('发放流水号至少 3 个字符。');
      return;
    }
    if (!confirmed) {
      setActionError('登记发放事实前必须显式确认（勾选确认）。');
      return;
    }
    setSubmitting(true);
    try {
      const result = await api<{ payment: { id: string }; note: string }>(
        '/payroll/payments',
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            run_id: selected.id,
            run_version: selected.version_no,
            run_fingerprint: selected.fingerprint,
            amount_cents: cents,
            paid_on: paidOn.trim(),
            external_ref: externalRef.trim(),
            note: note.trim(),
            confirmed: true,
          },
        },
      );
      setNotice(result.note || '工资发放事实已人工登记（系统未发起或以任何方式代发工资）。');
      state.reload();
      setRunId('');
      setAmount('');
      setPaidOn('');
      setExternalRef('');
      setNote('');
      setConfirmed(false);
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无发放登记。</p>;
  const payments = state.data[0].payments;
  const options = reviewedRuns(state.data[1].runs);

  return (
    <div className="py-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <p className="py-notice" role="note">
        发放登记只是对已发生发放事实的人工登记，用于满足发放凭证申请前提；系统不连接银行、不发起付款、不代发工资。
      </p>
      <div className="py-toolbar">
        <h3>
          期间 {period} 发放登记（{payments.length} 笔）
        </h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      {payments.length === 0 ? (
        <p className="dw-empty">尚未登记发放事实。</p>
      ) : (
        <div className="py-table-wrap">
          <table className="py-table">
            <thead>
              <tr>
                <th>批次版本</th>
                <th>发放金额</th>
                <th>发放日期</th>
                <th>流水号</th>
                <th>确认</th>
                <th>备注</th>
                <th>登记时间</th>
              </tr>
            </thead>
            <tbody>
              {payments.map((payment) => (
                <tr key={payment.id}>
                  <td>v{payment.run_version_no}</td>
                  <td className="py-num">{payrollMoneyText(payment.amount_cents)}</td>
                  <td>{payment.paid_on}</td>
                  <td className="py-mono">{payment.external_ref}</td>
                  <td>{payment.confirmed ? '已显式确认' : '未确认'}</td>
                  <td>{payment.note || '—'}</td>
                  <td>{formatTime(payment.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {writable && canEdit ? (
        <section className="py-card">
          <h4>登记发放事实（仅人工登记）</h4>
          {options.length === 0 ? (
            <p className="py-caption">当前期间没有已复核的工资批次，不能登记发放事实。</p>
          ) : null}
          <div className="py-form">
            <label className="dw-field">
              <span>已复核工资批次</span>
              <select
                value={runId}
                onChange={(event) => {
                  setRunId(event.target.value);
                  const run = options.find((item) => item.id === event.target.value);
                  if (run) {
                    setAmount(payrollCentsToInput(run.net_pay_cents));
                  }
                }}
              >
                <option value="">请选择</option>
                {options.map((run) => (
                  <option key={run.id} value={run.id}>
                    v{run.version_no} · 实发 {payrollMoneyText(run.net_pay_cents)} 元 · 已复核
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>发放金额（元）</span>
              <input
                value={amount}
                maxLength={14}
                onChange={(event) => setAmount(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>发放日期（YYYY-MM-DD）</span>
              <input
                value={paidOn}
                maxLength={10}
                onChange={(event) => setPaidOn(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>发放流水号（至少 3 个字符）</span>
              <input
                value={externalRef}
                maxLength={100}
                onChange={(event) => setExternalRef(event.target.value)}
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
          <label className="py-check-line">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            <span>
              我确认该笔工资已由人工实际发放（系统不代发），发放金额与批次实发一致，并承担登记责任。
            </span>
          </label>
          <div className="py-actions">
            <button
              type="button"
              className="dw-btn dw-btn-primary"
              disabled={submitting}
              onClick={submitPayment}
            >
              {submitting ? '登记中…' : '登记发放事实'}
            </button>
          </div>
        </section>
      ) : (
        <p className="py-caption">
          {writable ? '当前账号没有该账套的编辑权限，不能登记发放事实。' : payrollFormalWriteHint}
        </p>
      )}
      {actionError ? <ErrorNote message={actionError} /> : null}
      {notice ? <OkNote>{notice}</OkNote> : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 凭证申请与事件
// ---------------------------------------------------------------------------

const ACCOUNT_FIELDS: { key: string; label: string }[] = [
  { key: 'expense', label: payrollAccountKeyLabels.expense },
  { key: 'payable_salary', label: payrollAccountKeyLabels.payable_salary },
  { key: 'payable_social', label: payrollAccountKeyLabels.payable_social },
  { key: 'payable_iit', label: payrollAccountKeyLabels.payable_iit },
  { key: 'receivable_social', label: payrollAccountKeyLabels.receivable_social },
  { key: 'other_deductions', label: payrollAccountKeyLabels.other_deductions },
  { key: 'bank', label: payrollAccountKeyLabels.bank },
];

function VouchersPanel({ session, book }: { session: Session; book: Book }) {
  const period = book.period;
  const state = useLoad(
    (signal) =>
      Promise.all([
        api<PayrollVoucherLinksResponse>(
          `/payroll/voucher-links?${payrollQuery({ book_id: book.id, period })}`,
          session,
          { signal },
        ),
        api<PayrollRunsResponse>(
          `/payroll/runs?${payrollQuery({ book_id: book.id, period })}`,
          session,
          { signal },
        ),
        api<PayrollEventsResponse>(
          `/payroll/events?${payrollQuery({ book_id: book.id })}`,
          session,
          { signal },
        ),
      ]),
    [session, book.id, period],
  );
  const canEdit = Boolean(book.permissions.edit);
  const writable = payrollBookIsRehearsal(book);

  const [runId, setRunId] = useState('');
  const [voucherKind, setVoucherKind] = useState('accrual');
  const [accounts, setAccounts] = useState<Record<string, string>>({});
  const [voucherDate, setVoucherDate] = useState('');
  const [description, setDescription] = useState('');
  const [reason, setReason] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');
  const [result, setResult] = useState<PayrollVoucherLinkResponse | null>(null);

  function setAccount(key: string, value: string) {
    setAccounts((current) => ({ ...current, [key]: value }));
  }

  async function submitLink() {
    setActionError('');
    setNotice('');
    setResult(null);
    if (!canEdit) {
      setActionError('当前账号没有该账套的编辑权限，不能生成工资凭证申请。');
      return;
    }
    if (!state.data) return;
    const selected = reviewedRuns(state.data[1].runs).find((run) => run.id === runId);
    if (!selected) {
      setActionError('请选择已复核的工资批次。');
      return;
    }
    if (voucherDate.trim() !== '' && !isPayrollDate(voucherDate)) {
      setActionError('凭证日期须留空或为 YYYY-MM-DD 有效日期。');
      return;
    }
    const cleanedAccounts: Record<string, string> = {};
    for (const field of ACCOUNT_FIELDS) {
      const value = (accounts[field.key] ?? '').trim();
      if (value) {
        if (value.length > 40) {
          setActionError('科目代码不得超过 40 个字符。');
          return;
        }
        cleanedAccounts[field.key] = value;
      }
    }
    setSubmitting(true);
    try {
      const linkResult = await api<PayrollVoucherLinkResponse>(
        `/payroll/runs/${encodeURIComponent(selected.id)}/voucher-links`,
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            run_id: selected.id,
            run_version: selected.version_no,
            run_fingerprint: selected.fingerprint,
            voucher_kind: voucherKind,
            accounts: cleanedAccounts,
            voucher_date: voucherDate.trim() === '' ? null : voucherDate.trim(),
            description: description.trim(),
            reason: reason.trim(),
          },
        },
      );
      setResult(linkResult);
      setNotice(linkResult.note);
      state.reload();
    } catch (failure: unknown) {
      setActionError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  if (state.loading && !state.data) return <LoadingNote />;
  if (!state.data && state.error) return <ErrorNote message={state.error} />;
  if (!state.data) return <p className="dw-empty">暂无凭证申请。</p>;
  const links = state.data[0];
  const options = reviewedRuns(state.data[1].runs);
  const events = state.data[2].events;

  return (
    <div className="py-panel">
      {state.error ? <ErrorNote message={state.error} /> : null}
      <p className="py-notice" role="note">
        {payrollVoucherNotice}
      </p>
      <div className="py-toolbar">
        <h3>
          期间 {period} 凭证申请（{links.links.length} 张）
        </h3>
        <button type="button" className="dw-btn" onClick={state.reload} disabled={state.loading}>
          刷新
        </button>
      </div>
      {links.links.length === 0 ? (
        <p className="dw-empty">尚未生成工资凭证申请。</p>
      ) : (
        <div className="py-table-wrap">
          <table className="py-table">
            <thead>
              <tr>
                <th>批次版本</th>
                <th>凭证类型</th>
                <th>金额</th>
                <th>手工凭证申请</th>
                <th>幂等键</th>
                <th>生成时间</th>
              </tr>
            </thead>
            <tbody>
              {links.links.map((link) => (
                <tr key={link.id}>
                  <td>v{link.run_version_no}</td>
                  <td>{payrollVoucherKindLabels[link.voucher_kind] ?? link.voucher_kind}</td>
                  <td className="py-num">{payrollMoneyText(link.total_cents)}</td>
                  <td className="py-mono">{link.request_id}</td>
                  <td className="py-mono">{shortHash(link.command_key)}</td>
                  <td>{formatTime(link.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {result ? (
        <section className="py-card" role="status">
          <h4>已生成待独立复核的手工凭证申请</h4>
          <p className="py-caption">
            申请编号：<span className="py-mono">{result.request.id}</span> · 状态：
            {payrollRequestStatusLabels[result.request.status] ?? result.request.status}
            {result.posted ? ' · 已过账' : ' · 未过账（posted=false）'} ·{' '}
            {result.replayed ? '按幂等键重放' : '新建'}
          </p>
          <p className="py-caption">{result.note}</p>
        </section>
      ) : null}
      {writable && canEdit ? (
        <section className="py-card">
          <h4>生成工资手工凭证申请</h4>
          {options.length === 0 ? (
            <p className="py-caption">当前期间没有已复核的工资批次，不能生成凭证申请。</p>
          ) : null}
          <div className="py-form">
            <label className="dw-field">
              <span>已复核工资批次</span>
              <select value={runId} onChange={(event) => setRunId(event.target.value)}>
                <option value="">请选择</option>
                {options.map((run) => (
                  <option key={run.id} value={run.id}>
                    v{run.version_no} · 应发 {payrollMoneyText(run.gross_cents)} · 单位社保{' '}
                    {payrollMoneyText(run.employer_si_cents)} · 实发{' '}
                    {payrollMoneyText(run.net_pay_cents)}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>凭证类型</span>
              <select value={voucherKind} onChange={(event) => setVoucherKind(event.target.value)}>
                <option value="accrual">工资计提凭证（借费用 / 贷应付工资与单位社保）</option>
                <option value="payment">
                  工资发放凭证（借应付工资 / 贷个税、个人社保、扣减项与银行）
                </option>
              </select>
            </label>
            <label className="dw-field">
              <span>凭证日期（可留空，默认批次月末）</span>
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
                onChange={(event) => setReason(event.target.value)}
              />
            </label>
          </div>
          <div className="py-block">
            <h4>科目映射（按记账科目代码）</h4>
            <div className="py-form">
              {ACCOUNT_FIELDS.map((field) => (
                <label className="dw-field" key={field.key}>
                  <span>{field.label}</span>
                  <input
                    value={accounts[field.key] ?? ''}
                    maxLength={40}
                    onChange={(event) => setAccount(field.key, event.target.value)}
                  />
                </label>
              ))}
            </div>
            <p className="py-caption">
              科目映射仅用于生成手工凭证申请，须由有权人员按本账套科目表填写；系统不维护默认科目映射，也不自动过账。
            </p>
          </div>
          <div className="py-actions">
            <button
              type="button"
              className="dw-btn dw-btn-primary"
              disabled={submitting}
              onClick={submitLink}
            >
              {submitting ? '生成中…' : '生成手工凭证申请'}
            </button>
            <span className="py-caption">
              同一已复核批次同类型重复提交按幂等键重放，不会新建第二张凭证申请。
            </span>
          </div>
        </section>
      ) : (
        <p className="py-caption">
          {writable
            ? '当前账号没有该账套的编辑权限，不能生成工资凭证申请。'
            : payrollFormalWriteHint}
        </p>
      )}
      {actionError ? <ErrorNote message={actionError} /> : null}
      {notice ? <OkNote>{notice}</OkNote> : null}
      <section className="py-card">
        <h4>操作事件（只追加，{events.length} 条）</h4>
        {events.length === 0 ? (
          <p className="dw-empty">暂无操作事件。</p>
        ) : (
          <div className="py-table-wrap">
            <table className="py-table">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>对象类型</th>
                  <th>对象</th>
                  <th>动作</th>
                  <th>操作人</th>
                </tr>
              </thead>
              <tbody>
                {events.map((event) => (
                  <tr key={event.id}>
                    <td>{formatTime(event.created_at)}</td>
                    <td>{event.object_kind}</td>
                    <td className="py-mono">{shortHash(event.object_id)}</td>
                    <td>{event.action}</td>
                    <td className="py-mono">{event.actor_id}</td>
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
// 主组件
// ---------------------------------------------------------------------------

export function PayrollWorkbench({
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
  const [tab, setTab] = useState<PayrollTab>('overview');

  return (
    <div className="ep py">
      <div className="ep-head">
        <div>
          <h2>工资与社保{book ? <PurposeBadge book={book} /> : null}</h2>
          <p className="dw-sub">
            H1 通用工资/社保引擎：政策版本（人工登记 + 独立确认）→ 工资项目规则 → 合成员工 →
            工资批次（逐分计算、独立复核）→ 发放登记（仅人工事实）→
            计提/发放凭证申请（既有手工凭证复核与过账链路）。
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
      <p className="py-notice" role="note">
        {payrollBoundaryNotice}
      </p>
      {book ? (
        <p
          className={`py-notice py-purpose-banner ${
            payrollBookIsRehearsal(book) ? 'is-rehearsal' : 'is-formal'
          }`}
          role={payrollBookIsRehearsal(book) ? 'note' : 'alert'}
        >
          {payrollBookIsRehearsal(book) ? payrollRehearsalNotice : payrollFormalNotice}
        </p>
      ) : null}
      {!book || !book.company_id ? (
        <p className="dw-empty">请选择账套后使用工资与社保。</p>
      ) : (
        <>
          <div className="dw-mode-tabs" role="tablist" aria-label="工资与社保分区">
            {payrollTabs.map((item) => (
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
          <p className="py-caption">
            当前账套期间：{book.period} · {payrollBookPurposeLabel(book)} · 仅合成员工数据 ·
            不内置法定税率 · 不代发工资 · 不直连个税申报 · 不自动审批或过账。
          </p>
          {tab === 'overview' ? <OverviewPanel session={session} book={book} /> : null}
          {tab === 'policies' ? <PoliciesPanel session={session} book={book} /> : null}
          {tab === 'items' ? <ItemsPanel session={session} book={book} /> : null}
          {tab === 'employees' ? <EmployeesPanel session={session} book={book} /> : null}
          {tab === 'runs' ? <RunsPanel session={session} book={book} /> : null}
          {tab === 'payments' ? <PaymentsPanel session={session} book={book} /> : null}
          {tab === 'vouchers' ? <VouchersPanel session={session} book={book} /> : null}
        </>
      )}
    </div>
  );
}
