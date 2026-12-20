import { useEffect, useState } from 'react';
import { CheckCircle2, LoaderCircle, ShieldCheck, TriangleAlert } from 'lucide-react';
import { api, errorMessage } from './api';
import { useScopedQuery } from './useScopedQuery';
import './duty-roles.css';
import type { Session } from './types';

type RoleEntry = {
  role: string;
  label: string;
  capabilities: string[];
  capability_labels?: string[];
};

export type DutyMatrixUser = {
  user_id: string;
  user_name: string;
  firm_role: string | null;
  company_role: string | null;
  book_role: string | null;
  delegated_reviewer?: boolean;
  duty_roles: RoleEntry[];
  funding_roles?: { role: string; label: string }[];
  payment_roles: { role: string; label: string }[];
  voucher_roles: { role: string; label: string }[];
  capabilities: Record<string, boolean>;
  conflicts: string[];
};

export type DutyMatrix = {
  book_id: string;
  firm_id: string;
  company: { id: string; name: string | null };
  archive: { managed: boolean; note: string };
  capability_labels: Record<string, string>;
  duty_roles: {
    value: string;
    label: string;
    description: string;
    capabilities: string[];
    capability_labels: string[];
    conflicts_with: string[];
  }[];
  document_types: { key: string; label: string; description: string; capabilities: string[] }[];
  separation_rules: string[];
  funding?: {
    mode: string;
    mode_label: string;
    explicit_requires_grant?: boolean;
    note: string;
  };
  users: DutyMatrixUser[];
  can_grant: boolean;
  generated_at: string;
};

export type DutyRoleGrantRow = {
  id: string;
  user_id: string;
  user_name: string;
  role: string;
  role_label: string;
  state: string;
  reason: string;
  granted_by: string;
  granted_at: string;
  revoked_by?: string | null;
  revoked_at?: string | null;
};

export type DutyRolesResponse = {
  book_id: string;
  can_grant: boolean;
  archive_managed: boolean;
  roles: DutyRoleGrantRow[];
  roles_supported: {
    value: string;
    label: string;
    description: string;
    capabilities: string[];
    capability_labels: string[];
  }[];
};

type FundingAuthorizationRow = {
  id: string;
  user_id: string;
  user_name: string;
  auth_role: string;
  role_label: string;
  state: string;
  reason: string;
  granted_by_name?: string | null;
  granted_at: string;
  revoked_by_name?: string | null;
  revoked_at?: string | null;
};

type FundingAuthorizationsResponse = {
  book_id: string;
  mode: string;
  authorizations: FundingAuthorizationRow[];
  roles: { role: string; label: string }[];
};

export type FundingImpact = {
  firm_id: string;
  read_only: boolean;
  generated_at: string;
  history_policy: string;
  books: { book_id: string; company_id: string; name: string; mode: string }[];
  counts: {
    books_total: number;
    books_legacy: number;
    books_explicit: number;
    historical_ledger_entries_without_source: number;
    historical_payment_orders_without_source: number;
    legacy_payment_roles_active: number;
    explicit_authorizations_active: number;
    funding_sources_total: number;
  };
  roles?: { role: string; label: string }[];
  suspected_duplicates: {
    legacy_orders_matching_paid_sources: unknown[];
    ledger_entries_flagged_duplicate: unknown[];
    paid_source_entries_with_payment_order: unknown[];
  };
};

const ROLE_TEXT: Record<string, string> = {
  owner: '负责人',
  admin: '管理员',
  operator: '记账经办员',
  reviewer: '复核员',
  viewer: '只读',
  editor: '经办员',
  finance: '财务成员',
  employee: '企业员工',
  client_employee: '客户企业成员',
  client_member: '客户企业成员',
  cashier: '出纳',
  treasury_approver: '资金审批人',
  voucher_maker: '单据凭证制单岗',
  voucher_reviewer: '单据凭证复核岗',
  payment_maker: '付款制单人（显式资金授权）',
  payment_approver: '付款审批人（显式资金授权）',
};

function roleText(value: string | null | undefined): string {
  if (!value) return '—';
  return ROLE_TEXT[value] ?? value;
}

type ScopeProps = { bookLabel?: string; onBusy?: (busy: boolean) => void };
export function DutyRolePanel({
  session,
  bookId,
  bookLabel,
  onBusy,
}: { session: Session; bookId: string } & ScopeProps) {
  const query = useScopedQuery(
    (signal) =>
      Promise.all([
        api<DutyMatrix>(`/books/${encodeURIComponent(bookId)}/permission-matrix`, session, {
          signal,
        }),
        api<DutyRolesResponse>(`/books/${encodeURIComponent(bookId)}/duty-roles`, session, {
          signal,
        }),
      ]).then(([matrix, roles]) => ({ matrix, roles })),
    `${session.scope_key}:${bookId}`,
  );
  if (query.loading && !query.data) {
    return (
      <div className="loading-block">
        <LoaderCircle className="spinner" size={16} />
        正在载入职责岗位与权限矩阵…
      </div>
    );
  }
  return (
    <DutyRoleMatrix
      key={bookId}
      session={session}
      bookId={bookId}
      matrix={query.data?.matrix ?? null}
      roles={query.data?.roles ?? null}
      error={query.error}
      onChanged={query.reload}
      bookLabel={bookLabel && bookLabel + ' · ' + bookId.slice(-6)}
      onBusy={onBusy}
    />
  );
}

export function DutyRoleMatrix({
  session,
  bookId,
  matrix,
  roles,
  error,
  onChanged,
  bookLabel,
  onBusy,
}: ScopeProps & {
  session: Session;
  bookId: string;
  matrix: DutyMatrix | null;
  roles: DutyRolesResponse | null;
  error?: string;
  onChanged?: () => void;
}) {
  const [userId, setUserId] = useState('');
  const [role, setRole] = useState('');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const [notice, setNotice] = useState('');
  const canGrant = Boolean(matrix?.can_grant);
  const activeRoles = (roles?.roles ?? []).filter((entry) => entry.state === 'active');
  const selectedGrant = activeRoles.find(
    (entry) => entry.user_id === userId && entry.role === role,
  );

  async function change(action: () => Promise<unknown>, message: string) {
    if (busy || reason.trim().length < 3) return;
    setBusy(true);
    onBusy?.(true);
    setFailure('');
    setNotice('');
    try {
      await action();
      setNotice(message);
      setReason('');
      onChanged?.();
    } catch (problem) {
      setFailure(errorMessage(problem));
    } finally {
      setBusy(false);
      onBusy?.(false);
    }
  }

  function grant() {
    if (!userId || !role) return;
    if (
      bookLabel &&
      !window.confirm(
        bookLabel +
          '\n确认授予 ' +
          (matrix?.users.find((u) => u.user_id === userId)?.user_name || userId) +
          ' ' +
          (ROLE_TEXT[role] ?? role) +
          ' 职责？',
      )
    )
      return;
    void change(
      () =>
        api(
          `/books/${encodeURIComponent(bookId)}/duty-roles/${encodeURIComponent(userId)}`,
          session,
          {
            method: 'PUT',
            body: { role, reason: reason.trim() },
          },
        ),
      `已授予岗位职责：${ROLE_TEXT[role] ?? role}。同一账号的变更立即生效。`,
    );
  }

  function revoke() {
    if (!selectedGrant) return;
    if (
      bookLabel &&
      !window.confirm(
        bookLabel +
          '\n确认撤销 ' +
          selectedGrant.user_name +
          ' ' +
          selectedGrant.role_label +
          ' 职责？',
      )
    )
      return;
    void change(
      () =>
        api(
          `/books/${encodeURIComponent(bookId)}/duty-roles/${encodeURIComponent(selectedGrant.id)}/revoke`,
          session,
          { method: 'POST', body: { reason: reason.trim() } },
        ),
      `已撤销岗位职责：${selectedGrant.role_label}。历史授权保留可查。`,
    );
  }

  if (!matrix || !roles) {
    return (
      <section aria-label="岗位职责与权限矩阵" className="panel duty-role-panel">
        <h3>岗位职责与权限矩阵</h3>
        {error ? (
          <p className="form-error" role="alert">
            <TriangleAlert size={16} />
            {error}
          </p>
        ) : (
          <p className="field-help">当前账号无权查看这本账的职责岗位矩阵。</p>
        )}
      </section>
    );
  }

  return (
    <section aria-label="岗位职责与权限矩阵" className="panel duty-role-panel">
      <h3>岗位职责与权限矩阵</h3>
      <p className="field-help">
        <ShieldCheck size={16} />
        {matrix.archive.note}
      </p>
      <ul className="duty-role-rules" aria-label="职责分离规则">
        {matrix.separation_rules.map((rule) => (
          <li key={rule}>{rule}</li>
        ))}
      </ul>
      <details className="duty-role-catalog">
        <summary>岗位目录与职责说明</summary>
        <ul>
          {matrix.duty_roles.map((entry) => (
            <li key={entry.value}>
              <strong>{entry.label}</strong>
              <span>{entry.description}</span>
              <span>赋予能力：{entry.capability_labels.join('、') || '—'}</span>
            </li>
          ))}
        </ul>
      </details>

      {failure && (
        <p className="form-error" role="alert">
          <TriangleAlert size={16} />
          {failure}
        </p>
      )}
      {notice && (
        <p className="form-success" role="status">
          <CheckCircle2 size={16} />
          {notice}
        </p>
      )}

      {canGrant && (
        <form
          className="access-policy-form"
          aria-label="授予或撤销职责岗位"
          onSubmit={(event) => {
            event.preventDefault();
            grant();
          }}
        >
          <label>
            账套成员
            <select
              aria-label="职责岗位成员"
              required
              disabled={busy}
              value={userId}
              onChange={(event) => setUserId(event.target.value)}
            >
              <option value="">选择账套成员</option>
              {matrix.users.map((user) => (
                <option key={user.user_id} value={user.user_id}>
                  {user.user_name}
                </option>
              ))}
            </select>
          </label>
          <label>
            职责岗位
            <select
              aria-label="职责岗位角色"
              required
              disabled={busy}
              value={role}
              onChange={(event) => setRole(event.target.value)}
            >
              <option value="">选择职责岗位</option>
              {roles.roles_supported.map((entry) => (
                <option key={entry.value} value={entry.value}>
                  {entry.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            授予或撤销理由
            <input
              aria-label="职责岗位变更理由"
              required
              minLength={3}
              value={reason}
              disabled={busy}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          <button className="button primary" disabled={busy || !userId || !role} type="submit">
            授予岗位职责
          </button>
          <button
            className="button secondary"
            disabled={busy || !selectedGrant}
            type="button"
            onClick={revoke}
          >
            撤销所选岗位
          </button>
        </form>
      )}

      {canGrant && matrix.funding ? (
        <FundingPolicyAdmin
          session={session}
          bookId={bookId}
          matrix={matrix}
          onChanged={onChanged}
          bookLabel={bookLabel}
          onBusy={onBusy}
        />
      ) : null}

      <div className="duty-role-table-wrap">
        <table className="duty-role-table" aria-label="成员权限与冲突矩阵">
          <thead>
            <tr>
              <th scope="col">成员</th>
              <th scope="col">角色</th>
              <th scope="col">职责岗位</th>
              <th scope="col">资金与凭证岗位</th>
              <th scope="col">生效能力</th>
              <th scope="col">冲突</th>
            </tr>
          </thead>
          <tbody>
            {matrix.users.map((user) => (
              <tr key={user.user_id} data-user={user.user_id}>
                <th scope="row">
                  {user.user_name}
                  {user.delegated_reviewer && <span className="duty-role-chip">临时复核授权</span>}
                </th>
                <td>
                  事务所 {roleText(user.firm_role)} · 企业 {roleText(user.company_role)} · 账套{' '}
                  {roleText(user.book_role)}
                </td>
                <td>
                  {user.duty_roles.length
                    ? user.duty_roles.map((entry) => (
                        <span className="duty-role-chip" key={entry.role}>
                          {entry.label}
                        </span>
                      ))
                    : '—'}
                </td>
                <td>
                  {[...(user.funding_roles ?? []), ...user.payment_roles, ...user.voucher_roles]
                    .length
                    ? [
                        ...(user.funding_roles ?? []),
                        ...user.payment_roles,
                        ...user.voucher_roles,
                      ].map((entry) => (
                        <span className="duty-role-chip" key={entry.role}>
                          {entry.label}
                        </span>
                      ))
                    : '—'}
                </td>
                <td>
                  {Object.entries(user.capabilities)
                    .filter(([, allowed]) => allowed)
                    .map(([key]) => (
                      <span className="duty-role-capability" key={key}>
                        {matrix.capability_labels[key] ?? key}
                      </span>
                    ))}
                </td>
                <td>
                  {user.conflicts.length ? (
                    <ul className="duty-role-conflicts" aria-label="职责冲突">
                      {user.conflicts.map((conflict) => (
                        <li key={conflict}>{conflict}</li>
                      ))}
                    </ul>
                  ) : (
                    '无'
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h4>生效与历史职责岗位</h4>
      {roles.roles.length ? (
        <ul className="access-policy-list duty-role-history" aria-label="职责岗位授权记录">
          {roles.roles.map((entry) => (
            <li key={entry.id} data-state={entry.state}>
              <strong>{entry.user_name}</strong> · {entry.role_label} ·{' '}
              {entry.state === 'active' ? '生效中' : '已撤销'} · 理由：{entry.reason}
              <span>
                {entry.state === 'active'
                  ? `授予于 ${entry.granted_at}`
                  : `撤销于 ${entry.revoked_at ?? '—'}`}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="field-help">尚未授予任何职责岗位。</p>
      )}
    </section>
  );
}

function FundingPolicyAdmin({
  session,
  bookId,
  matrix,
  onChanged,
  bookLabel,
  onBusy,
}: ScopeProps & {
  session: Session;
  bookId: string;
  matrix: DutyMatrix;
  onChanged?: () => void;
}) {
  const funding = matrix.funding;
  const [mode, setMode] = useState(funding?.mode === 'explicit' ? 'explicit' : 'legacy');
  const [policyReason, setPolicyReason] = useState('');
  const [authUserId, setAuthUserId] = useState('');
  const [authRole, setAuthRole] = useState('payment_maker');
  const [authReason, setAuthReason] = useState('');
  const [authorizations, setAuthorizations] = useState<FundingAuthorizationRow[]>([]);
  const [fundingRoles, setFundingRoles] = useState<{ role: string; label: string }[]>([
    { role: 'payment_maker', label: ROLE_TEXT.payment_maker },
    { role: 'payment_approver', label: ROLE_TEXT.payment_approver },
  ]);
  const [impact, setImpact] = useState<FundingImpact | null>(null);
  const [loadNote, setLoadNote] = useState('');
  const [impactNote, setImpactNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const [notice, setNotice] = useState('');
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api<FundingAuthorizationsResponse>(
      `/treasury/funding/authorizations?book_id=${encodeURIComponent(bookId)}`,
      session,
      { signal: controller.signal },
    )
      .then((data) => {
        setAuthorizations(data.authorizations ?? []);
        if (data.roles?.length) setFundingRoles(data.roles);
        setLoadNote('');
      })
      .catch((problem) => {
        if (problem instanceof DOMException && problem.name === 'AbortError') return;
        setLoadNote(`显式资金授权记录载入失败：${errorMessage(problem)}`);
      });
    return () => controller.abort();
  }, [bookId, session, revision]);

  useEffect(() => {
    const controller = new AbortController();
    api<FundingImpact>(`/treasury/funding/impact?book_id=${encodeURIComponent(bookId)}`, session, {
      signal: controller.signal,
    })
      .then((data) => {
        setImpact(data);
        setImpactNote('');
      })
      .catch((problem) => {
        if (problem instanceof DOMException && problem.name === 'AbortError') return;
        setImpactNote(`历史影响盘点不可用：${errorMessage(problem)}`);
      });
    return () => controller.abort();
  }, [bookId, session, revision]);

  async function runFunding(action: () => Promise<unknown>, message: string) {
    if (busy) return;
    setBusy(true);
    onBusy?.(true);
    setFailure('');
    setNotice('');
    try {
      await action();
      setNotice(message);
      setRevision((value) => value + 1);
      onChanged?.();
    } catch (problem) {
      setFailure(errorMessage(problem));
    } finally {
      setBusy(false);
      onBusy?.(false);
    }
  }

  function savePolicy() {
    if (policyReason.trim().length < 3) {
      setFailure('变更资金策略必须写明理由（至少 3 个字）。');
      return;
    }
    if (bookLabel && !window.confirm(bookLabel + '\n确认变更资金授权方式？')) return;
    void runFunding(
      () =>
        api(`/treasury/funding/policy/${encodeURIComponent(bookId)}`, session, {
          method: 'PUT',
          body: { mode, reason: policyReason.trim() },
        }),
      `资金策略已保存为「${mode === 'explicit' ? '显式资金授权' : '历史兼容（legacy）'}」。`,
    ).then(() => setPolicyReason(''));
  }

  function grantFunding() {
    if (!authUserId) {
      setFailure('请选择要授予资金权限的账套成员。');
      return;
    }
    if (authReason.trim().length < 3) {
      setFailure('授予或撤销资金授权必须写明理由（至少 3 个字）。');
      return;
    }
    if (
      bookLabel &&
      !window.confirm(
        bookLabel +
          '\n确认授予 ' +
          (matrix.users.find((u) => u.user_id === authUserId)?.user_name || authUserId) +
          ' ' +
          (ROLE_TEXT[authRole] ?? authRole) +
          ' 权限？',
      )
    )
      return;
    void runFunding(
      () =>
        api(
          `/treasury/funding/authorizations/${encodeURIComponent(authUserId)}?book_id=${encodeURIComponent(bookId)}`,
          session,
          { method: 'PUT', body: { auth_role: authRole, reason: authReason.trim() } },
        ),
      `已授予资金授权：${authRole === 'payment_approver' ? ROLE_TEXT.payment_approver : ROLE_TEXT.payment_maker}。`,
    ).then(() => setAuthReason(''));
  }

  function revokeFunding(row: FundingAuthorizationRow) {
    if (authReason.trim().length < 3) {
      setFailure('授予或撤销资金授权必须写明理由（至少 3 个字）。');
      return;
    }
    if (
      bookLabel &&
      !window.confirm(
        bookLabel + ' · 确认撤销 ' + row.user_name + ' 的' + row.role_label + '权限？',
      )
    )
      return;
    void runFunding(
      () =>
        api(
          `/treasury/funding/authorizations/${encodeURIComponent(row.id)}/revoke?book_id=${encodeURIComponent(bookId)}`,
          session,
          { method: 'POST', body: { reason: authReason.trim() } },
        ),
      `已撤销资金授权：${row.user_name} · ${row.role_label}。`,
    ).then(() => setAuthReason(''));
  }

  const explicit = (funding?.mode ?? 'legacy') === 'explicit';

  return (
    <section className="duty-role-funding" aria-label="资金策略与显式资金授权">
      <h4>资金策略与显式资金授权</h4>
      <p className="field-help">
        <ShieldCheck size={16} />
        当前资金策略：{funding?.mode_label ?? (explicit ? '显式资金授权' : '历史兼容（legacy）')}。
        {funding?.note ?? ''}
      </p>
      {failure ? (
        <p className="form-error" role="alert">
          <TriangleAlert size={16} />
          {failure}
        </p>
      ) : null}
      {notice ? (
        <p className="form-success" role="status">
          <CheckCircle2 size={16} />
          {notice}
        </p>
      ) : null}
      <form
        className="access-policy-form"
        aria-label="设置资金策略"
        onSubmit={(event) => {
          event.preventDefault();
          savePolicy();
        }}
      >
        <label>
          资金策略
          <select
            aria-label="资金策略模式"
            value={mode}
            disabled={busy}
            onChange={(event) => setMode(event.target.value === 'explicit' ? 'explicit' : 'legacy')}
          >
            <option value="legacy">历史兼容（legacy）</option>
            <option value="explicit">显式资金授权（explicit）</option>
          </select>
        </label>
        <label>
          策略变更理由
          <input
            aria-label="资金策略变更理由"
            minLength={3}
            required
            value={policyReason}
            disabled={busy}
            onChange={(event) => setPolicyReason(event.target.value)}
          />
        </label>
        <button
          className="button secondary"
          type="submit"
          disabled={busy || policyReason.trim().length < 3}
        >
          保存资金策略
        </button>
      </form>
      {explicit ? (
        <form
          className="access-policy-form"
          aria-label="授予显式资金授权"
          onSubmit={(event) => {
            event.preventDefault();
            grantFunding();
          }}
        >
          <label>
            账套成员
            <select
              aria-label="资金授权成员"
              value={authUserId}
              disabled={busy}
              onChange={(event) => setAuthUserId(event.target.value)}
            >
              <option value="">选择账套成员</option>
              {matrix.users.map((user) => (
                <option key={user.user_id} value={user.user_id}>
                  {user.user_name}
                </option>
              ))}
            </select>
          </label>
          <label>
            资金授权角色
            <select
              aria-label="资金授权角色"
              value={authRole}
              disabled={busy}
              onChange={(event) =>
                setAuthRole(
                  event.target.value === 'payment_approver' ? 'payment_approver' : 'payment_maker',
                )
              }
            >
              {fundingRoles.map((entry) => (
                <option key={entry.role} value={entry.role}>
                  {entry.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            资金授权理由
            <input
              aria-label="资金授权理由"
              minLength={3}
              required
              value={authReason}
              disabled={busy}
              onChange={(event) => setAuthReason(event.target.value)}
            />
          </label>
          <button
            className="button primary"
            type="submit"
            disabled={busy || !authUserId || authReason.trim().length < 3}
          >
            授予资金授权
          </button>
        </form>
      ) : (
        <p className="field-help">
          当前为历史兼容策略：仅保留既有付款岗位，不自动批量改权；切换为显式资金授权并授予
          payment_maker / payment_approver 前，请先查看下方影响盘点。
        </p>
      )}
      {loadNote ? <p className="field-help">{loadNote}</p> : null}
      <h4>显式资金授权记录</h4>
      {authorizations.length ? (
        <ul className="access-policy-list duty-role-history" aria-label="显式资金授权记录">
          {authorizations.map((row) => (
            <li key={row.id} data-state={row.state}>
              <strong>{row.user_name}</strong> · {row.role_label} ·{' '}
              {row.state === 'active' ? '生效中' : '已撤销'} · 理由：{row.reason}
              <span>
                {row.state === 'active'
                  ? `授予于 ${row.granted_at}${row.granted_by_name ? ` · ${row.granted_by_name}` : ''}`
                  : `撤销于 ${row.revoked_at ?? '—'}${row.revoked_by_name ? ` · ${row.revoked_by_name}` : ''}`}
              </span>
              {explicit && row.state === 'active' ? (
                <button
                  className="button secondary"
                  type="button"
                  disabled={busy || authReason.trim().length < 3}
                  onClick={() => revokeFunding(row)}
                >
                  撤销资金授权
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="field-help">尚未授予任何显式资金授权。</p>
      )}
      <h4>历史兼容影响盘点（只读）</h4>
      {impactNote ? <p className="field-help">{impactNote}</p> : null}
      {impact ? (
        <>
          <p className="field-help">{impact.history_policy}</p>
          <ul className="duty-role-rules" aria-label="历史兼容影响盘点">
            <li>
              账套总数：{impact.counts.books_total}（历史兼容 {impact.counts.books_legacy} /
              显式授权 {impact.counts.books_explicit}）
            </li>
            <li>
              未关联来源的历史台账行：{impact.counts.historical_ledger_entries_without_source}
            </li>
            <li>
              未关联来源的历史付款指令：{impact.counts.historical_payment_orders_without_source}
            </li>
            <li>生效中的历史付款岗位：{impact.counts.legacy_payment_roles_active}</li>
            <li>生效中的显式资金授权：{impact.counts.explicit_authorizations_active}</li>
            <li>付款来源登记总数：{impact.counts.funding_sources_total}</li>
            <li>
              疑似重复（仅列核查清单，不自动撤销或改写）：历史指令匹配已付来源{' '}
              {impact.suspected_duplicates.legacy_orders_matching_paid_sources.length} 条 /
              查重标记台账 {impact.suspected_duplicates.ledger_entries_flagged_duplicate.length} 条
              / 已付来源仍有付款指令{' '}
              {impact.suspected_duplicates.paid_source_entries_with_payment_order.length} 条
            </li>
          </ul>
        </>
      ) : !impactNote ? (
        <p className="field-help">正在载入影响盘点…</p>
      ) : null}
    </section>
  );
}
