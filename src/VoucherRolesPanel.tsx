import { useEffect, useState } from 'react';
import { Ban, ShieldCheck } from 'lucide-react';
import { api, errorMessage } from './api';
import {
  formatDocumentTime,
  type DocumentVoucherRole,
  type DocumentVoucherRoleList,
} from './documents-types';
import type { Member, Session } from './types';
import './documents-workbench.css';

function voucherRoleLabel(value: string): string {
  if (value === 'voucher_maker') return '凭证制单';
  if (value === 'voucher_reviewer') return '凭证复核';
  return value || '—';
}

export function VoucherRolesPanel({
  session,
  bookId,
  scope,
  onChanged,
  onBusyChange,
}: {
  session: Session;
  bookId: string;
  scope?: string;
  onChanged?: () => Promise<void>;
  onBusyChange?: (busy: boolean) => void;
}) {
  const [roles, setRoles] = useState<DocumentVoucherRoleList | null>(null);
  const [members, setMembers] = useState<Member<string>[]>([]);
  const [roleUserId, setRoleUserId] = useState('');
  const [roleValue, setRoleValue] = useState('voucher_maker');
  const [grantReason, setGrantReason] = useState('');
  const [revokeReason, setRevokeReason] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setRoles(null);
    setMembers([]);
    api<DocumentVoucherRoleList>(`/books/${bookId}/document-voucher-roles`, session, {
      signal: controller.signal,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        setRoles(data);
        setError('');
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      });
    return () => controller.abort();
  }, [bookId, revision, session]);

  useEffect(() => {
    if (!roles?.can_grant) {
      setMembers([]);
      setRoleUserId('');
      return;
    }
    const controller = new AbortController();
    api<{ members: Member<string>[] }>(`/books/${bookId}/members`, session, {
      signal: controller.signal,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        setMembers(data.members);
        setRoleUserId((current) =>
          data.members.some((member) => member.user_id === current) ? current : '',
        );
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      });
    return () => controller.abort();
  }, [bookId, roles?.can_grant, session]);

  const supportedRoles = roles?.roles_supported?.length
    ? roles.roles_supported
    : [
        { value: 'voucher_maker', label: '凭证制单' },
        { value: 'voucher_reviewer', label: '凭证复核' },
      ];
  const selectedRole = supportedRoles.some((role) => role.value === roleValue)
    ? roleValue
    : (supportedRoles[0]?.value ?? 'voucher_maker');
  const activeRoles = roles?.roles.filter((role) => role.state === 'active') ?? [];

  async function grant() {
    if (!roleUserId) {
      setError('请选择要授予凭证岗位的账套成员。');
      return;
    }
    if (grantReason.trim().length < 3) {
      setError('岗位授权理由不少于 3 个字。');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const roleLabel =
        supportedRoles.find((role) => role.value === selectedRole)?.label ??
        voucherRoleLabel(selectedRole);
      if (
        scope &&
        !window.confirm(
          scope +
            ' · 确认授予 ' +
            members.find((m) => m.user_id === roleUserId)?.name +
            ' ' +
            roleLabel +
            ' 岗位？',
        )
      )
        return;
      onBusyChange?.(true);
      await api<DocumentVoucherRole>(
        `/books/${bookId}/document-voucher-roles/${encodeURIComponent(roleUserId)}`,
        session,
        { method: 'PUT', body: { role: selectedRole, reason: grantReason.trim() } },
      );
      setGrantReason('');
      setNotice(`已授予${roleLabel}岗位。`);
      setRevision((value) => value + 1);
      await onChanged?.();
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      onBusyChange?.(false);
      setBusy(false);
    }
  }

  async function revoke(role: DocumentVoucherRole) {
    if (revokeReason.trim().length < 3) {
      setError('撤销理由不少于 3 个字。');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      if (
        scope &&
        !window.confirm(
          scope +
            ' · 确认撤销 ' +
            (role.user_name || role.user_id) +
            ' 的' +
            voucherRoleLabel(role.role) +
            '岗位？',
        )
      )
        return;
      onBusyChange?.(true);
      await api<DocumentVoucherRole>(
        `/books/${bookId}/document-voucher-roles/${encodeURIComponent(role.id)}/revoke`,
        session,
        { method: 'POST', body: { reason: revokeReason.trim() } },
      );
      setRevokeReason('');
      setNotice(`已撤销${role.user_name || role.user_id}的${voucherRoleLabel(role.role)}岗位。`);
      setRevision((value) => value + 1);
      await onChanged?.();
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      onBusyChange?.(false);
      setBusy(false);
    }
  }

  return (
    <details className="dw-roles">
      <summary>
        <span className="dw-roles-title">
          <ShieldCheck size={15} aria-hidden="true" /> 单据凭证岗位授权
        </span>
        <span className="dw-count">{activeRoles.length} 项生效</span>
      </summary>
      <div className="dw-roles-body">
        {scope && <strong>{scope}</strong>}
        <p className="dw-hint">
          单据生成凭证和红冲采用独立岗位授权，与账套通用编辑/复核权限同时生效。授权只追加记录，撤销保留历史。
        </p>
        {!roles && !error ? <p className="dw-hint">正在读取凭证岗位…</p> : null}
        {error ? (
          <p className="dw-form-error" role="alert">
            {error}
          </p>
        ) : null}
        {notice ? (
          <p className="dw-note" role="status">
            {notice}
          </p>
        ) : null}
        {roles?.can_grant ? (
          <div className="dw-role-form">
            <label className="dw-field">
              <span>账套成员</span>
              <select
                aria-label="选择凭证岗位成员"
                value={roleUserId}
                disabled={busy || !members.length}
                onChange={(event) => setRoleUserId(event.target.value)}
              >
                {members.length ? (
                  <>
                    <option value="">请选择账套成员</option>
                    {members.map((member) => (
                      <option key={member.user_id} value={member.user_id}>
                        {member.name}（{member.role}）
                      </option>
                    ))}
                  </>
                ) : (
                  <option value="">暂无可授权成员</option>
                )}
              </select>
            </label>
            <label className="dw-field">
              <span>授予岗位</span>
              <select
                aria-label="选择授予的凭证岗位"
                value={selectedRole}
                disabled={busy}
                onChange={(event) => setRoleValue(event.target.value)}
              >
                {supportedRoles.map((role) => (
                  <option key={role.value} value={role.value}>
                    {role.label || voucherRoleLabel(role.value)}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field dw-role-reason">
              <span>授权理由（不少于 3 个字）</span>
              <input
                type="text"
                aria-label="岗位授权理由"
                value={grantReason}
                maxLength={1000}
                placeholder="例如：负责 10 月单据生成凭证"
                disabled={busy}
                onChange={(event) => setGrantReason(event.target.value)}
              />
            </label>
            <button
              type="button"
              className="dw-button dw-primary"
              disabled={busy || !roleUserId}
              onClick={() => void grant()}
            >
              <ShieldCheck size={14} aria-hidden="true" /> 授予岗位
            </button>
          </div>
        ) : roles ? (
          <p className="dw-hint">仅账套管理者可以授予或撤销凭证岗位。</p>
        ) : null}
        {roles?.roles.length ? (
          <ul className="dw-role-list" aria-label="单据凭证岗位列表">
            {roles.roles.map((role) => (
              <li
                key={role.id}
                className={`dw-role${role.state === 'active' ? '' : ' is-revoked'}`}
              >
                <div className="dw-role-main">
                  <strong>{role.user_name || role.user_id}</strong>
                  <span className="dw-role-badge">{voucherRoleLabel(role.role)}</span>
                  <span className={`dw-role-state is-${role.state}`}>
                    {role.state === 'active' ? '生效中' : '已撤销'}
                  </span>
                </div>
                <small>
                  理由：{role.reason || '—'} · 授予 {formatDocumentTime(role.granted_at)}
                  {role.revoked_at ? ` · 撤销 ${formatDocumentTime(role.revoked_at)}` : ''}
                </small>
                {role.state === 'active' && roles.can_grant ? (
                  <button
                    type="button"
                    className="dw-button dw-danger"
                    disabled={busy}
                    aria-label={`撤销 ${role.user_name || role.user_id} 的 ${voucherRoleLabel(role.role)}岗位`}
                    onClick={() => void revoke(role)}
                  >
                    <Ban size={13} aria-hidden="true" /> 撤销
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        ) : roles ? (
          <p className="dw-hint">尚未配置单据凭证岗位。</p>
        ) : null}
        {roles?.can_grant && activeRoles.length ? (
          <label className="dw-field dw-role-reason">
            <span>撤销理由（不少于 3 个字）</span>
            <input
              type="text"
              aria-label="撤销岗位理由"
              value={revokeReason}
              maxLength={1000}
              placeholder="请填写撤销原因，再点击对应成员的撤销按钮"
              disabled={busy}
              onChange={(event) => setRevokeReason(event.target.value)}
            />
          </label>
        ) : null}
      </div>
    </details>
  );
}
