import { useState } from 'react';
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
};

function roleText(value: string | null | undefined): string {
  if (!value) return '—';
  return ROLE_TEXT[value] ?? value;
}

export function DutyRolePanel({ session, bookId }: { session: Session; bookId: string }) {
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
}: {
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
    }
  }

  function grant() {
    if (!userId || !role) return;
    void change(
      () =>
        api(`/books/${encodeURIComponent(bookId)}/duty-roles/${encodeURIComponent(userId)}`, session, {
          method: 'PUT',
          body: { role, reason: reason.trim() },
        }),
      `已授予岗位职责：${ROLE_TEXT[role] ?? role}。同一账号的变更立即生效。`,
    );
  }

  function revoke() {
    if (!selectedGrant) return;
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
                  {user.delegated_reviewer && (
                    <span className="duty-role-chip">临时复核授权</span>
                  )}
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
                  {[...user.payment_roles, ...user.voucher_roles].length
                    ? [...user.payment_roles, ...user.voucher_roles].map((entry) => (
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
