import { formatTaskAmount } from './workspace-types';
import './desk-density.css';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Ban,
  CheckCheck,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  Download,
  FilePlus2,
  FileText,
  Paperclip,
  Pencil,
  Plus,
  RefreshCw,
  Send,
  ShieldCheck,
  Trash2,
  Upload,
  Undo2,
  X,
} from 'lucide-react';
import { api, apiBlob, errorMessage } from './api';
import { resolveLedgerSection, visibleLedgerAreas } from './ledgers-navigation';
import type { WorkPerspectiveId } from './work-perspectives';
import type { AgentNavigationView } from './AgentNavigation';
import {
  availableDocumentActions,
  centsToMoney,
  createDocumentPayload,
  defaultDocumentDate,
  demoBusinessStateLabels,
  batchItemsForTodos,
  batchResultLine,
  batchResultSummary,
  canWithdrawVoucherRequest,
  documentActionLabel,
  documentDirectionLabels,
  documentDirectionLabel,
  documentDirections,
  documentExceptionCategories,
  documentExceptionCategoryLabel,
  documentFormError,
  documentStatusLabel,
  documentStatusTone,
  documentTypeHint,
  documentTypeLabel,
  documentTypes,
  draftTotals,
  emptyDocumentDraft,
  formatDocumentTime,
  isBatchReviewable,
  isDocumentExceptionCategory,
  isDocumentDirection,
  isDocumentStatus,
  isDocumentType,
  ledgerSectionLabel,
  safeSourceUrl,
  shortActorLabel,
  sourceLedgerSection,
  todoQueryString,
  updateDocumentPayload,
  voucherActionsAvailable,
  voucherBatchResultLine,
  voucherBatchSummary,
  voucherRetryItem,
  formatAttachmentSize,
  type DocumentAttachment,
  type DocumentAttachmentUpload,
  type DocumentAttachmentWithdrawResult,
  type DocumentBatchItem,
  type DocumentBatchResponse,
  type DocumentDetail,
  type DocumentExceptionCategory,
  type DocumentFormDraft,
  type DocumentLineDraft,
  type DocumentListResponse,
  type DocumentStatus,
  type DocumentSummary,
  type DocumentTodoItem,
  type DocumentTodoListResponse,
  type DocumentType,
  type DocumentVoucherRole,
  type DocumentVoucherRoleList,
  type DocumentVoucherView,
  type DocumentsJumpTarget,
  type DocumentVoucherBatchKind,
  type DocumentVoucherBatchResponse,
  type DocumentVoucherBatchResult,
  type DocumentVoucherReconciliationItem,
  type DocumentVoucherRetryItem,
  type DemoBusinessMenu,
  type DemoBusinessState,
  visibleDemoBusinessMenus,
} from './documents-types';
import { LedgersWorkbench } from './LedgersWorkbench';
import { ExceptionPoolWorkbench } from './ExceptionPoolWorkbench';
import { ConnectorsWorkbench } from './ConnectorsWorkbench';
import { AutomationWorkbench } from './AutomationWorkbench';
import { TplusWorkbench } from './TplusWorkbench';
import { TaxWorkbench } from './TaxWorkbench';
import { AnalyticsWorkbench } from './AnalyticsWorkbench';
import { StampDutyWorkbench } from './StampDutyWorkbench';
import { PayrollWorkbench } from './PayrollWorkbench';
import { AgentEvaluationWorkbench } from './AgentEvaluationWorkbench';
import { MonthEvidence } from './MonthEvidence';
import { VoucherReconciliationPanel } from './VoucherReconciliationPanel';
import { ledgerSections, type LedgerSection } from './ledgers-types';
import type { Book, Member, Session, Workbench } from './types';
import { attachmentForm, prepareDirectUpload } from './upload-client';
import './documents-workbench.css';

type EditorState = { mode: 'create' } | { mode: 'edit'; version: number };

const PAGE_SIZE = 20;
const MAX_ATTACHMENT_FILE_BYTES = 10 * 1024 * 1024;
const EMPTY_VOUCHER_PERMISSIONS = { voucher_prepare: false, voucher_review: false };

function voucherRoleLabel(value: string): string {
  if (value === 'voucher_maker') return '凭证制单';
  if (value === 'voucher_reviewer') return '凭证复核';
  return value || '—';
}

function bookLabel(book: Book): string {
  const company = book.company_name?.trim() || book.name;
  return `${company} · ${book.period}`;
}

function text(value: string | null | undefined): string {
  return (value ?? '').trim();
}

function voucherSide(line: { debit?: string; credit?: string }): { label: string; amount: string } {
  if (line.debit && Number(line.debit) !== 0) return { label: '借', amount: line.debit };
  return { label: '贷', amount: line.credit ?? '0.00' };
}

function voucherStatusLabel(view: DocumentVoucherView): string {
  const labels: Record<string, string> = {
    pending: '待复核',
    approved: '已复核待记账',
    posted: '已记账',
    withdrawn: '已撤回',
  };
  return view.status_label || labels[view.status] || view.status;
}

function VoucherCard({
  view,
  originalVoucherLabel,
  onOpenAccounting,
}: {
  view: DocumentVoucherView;
  originalVoucherLabel?: string;
  onOpenAccounting?: () => void;
}) {
  const voucher = view.voucher;
  const preview = view.preview;
  const lines = preview?.lines ?? [];
  return (
    <div className={`dw-voucher-card is-${view.status}`}>
      <div className="dw-voucher-head">
        <strong>{view.kind_label || (view.kind === 'reversal' ? '红冲凭证' : '生成凭证')}</strong>
        <span className={`dw-voucher-status is-${view.status}`}>{voucherStatusLabel(view)}</span>
      </div>
      {voucher ? (
        <p className="dw-voucher-no">
          {voucher.voucher_no_label || `${voucher.voucher_type}字${voucher.voucher_no}号`}
          <span>¥{voucher.amount}</span>
        </p>
      ) : null}
      {preview ? (
        <div className="dw-voucher-preview">
          <p>
            {preview.description || '—'}
            {preview.voucher_date ? ` · ${preview.voucher_date}` : ''}
          </p>
          {preview.relation_kind === 'reversal' ? (
            <p className="dw-voucher-origin">
              原凭证：{originalVoucherLabel || preview.original_voucher_id || '—'}
              {preview.reason ? ` · 原因：${preview.reason}` : ''}
            </p>
          ) : null}
          {lines.length ? (
            <ul className="dw-voucher-lines" aria-label="凭证分录预览">
              {lines.map((line, index) => {
                const side = voucherSide(line);
                return (
                  <li key={index}>
                    <span
                      className={`dw-voucher-side is-${side.label === '借' ? 'debit' : 'credit'}`}
                    >
                      {side.label}
                    </span>
                    <span>
                      {line.account_code || '—'} {line.account_name || ''}
                    </span>
                    <span>¥{side.amount}</span>
                  </li>
                );
              })}
            </ul>
          ) : null}
        </div>
      ) : null}
      <p className="dw-voucher-meta">
        {view.attempt && view.attempt > 1 ? `第 ${view.attempt} 次申请 · ` : ''}
        {view.prepared_name ? `制单：${view.prepared_name}` : '制单：—'}
        {view.prepared_at ? ` · ${formatDocumentTime(view.prepared_at)}` : ''}
        {view.reviewed_name ? ` · 复核：${view.reviewed_name}` : ''}
        {view.review_reason ? ` · 意见：${view.review_reason}` : ''}
      </p>
      {view.withdrawal_reason ? (
        <p className="dw-voucher-meta">撤回原因：{view.withdrawal_reason}</p>
      ) : null}
      {voucher && onOpenAccounting ? (
        <button type="button" className="dw-link-button" onClick={onOpenAccounting}>
          在总账与凭证中查看凭证
        </button>
      ) : null}
    </div>
  );
}

function EvidenceAttachments({
  session,
  bookId,
  detail,
  canEdit,
  onChanged,
}: {
  session: Session;
  bookId: string;
  detail: DocumentDetail;
  canEdit: boolean;
  onChanged: () => void;
}) {
  const attachments = detail.attachments ?? [];
  const withdrawn = detail.withdrawn_attachments ?? [];
  const [files, setFiles] = useState<File[]>([]);
  const [receipts, setReceipts] = useState<
    { name: string; status: 'success' | 'duplicate' | 'failed'; message: string }[]
  >([]);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [withdrawingId, setWithdrawingId] = useState<string | null>(null);
  const [withdrawReason, setWithdrawReason] = useState('');
  const [withdrawError, setWithdrawError] = useState('');
  const [withdrawBusy, setWithdrawBusy] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const canUpload = detail.status === 'draft' && canEdit;
  const canWithdraw = canUpload;

  function chooseFiles(next: File[]) {
    setNotice('');
    if (!next.length) {
      setFiles([]);
      setError('');
      return;
    }
    setError('');
    setFiles(next);
  }

  async function upload() {
    if (!files.length) {
      setError('请先选择要上传的证据附件。');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    setReceipts([]);
    const results: { name: string; status: 'success' | 'duplicate' | 'failed'; message: string }[] =
      [];
    let version = detail.version;
    let succeeded = 0;
    let duplicated = 0;
    let failed = 0;
    try {
      for (const next of files) {
        if (next.size > MAX_ATTACHMENT_FILE_BYTES) {
          failed += 1;
          results.push({
            name: next.name,
            status: 'failed',
            message: '单个证据附件不能超过 10 MB，未上传。',
          });
          if (files.length === 1) {
            setError('单个证据附件不能超过 10 MB。');
            setFiles([]);
            if (inputRef.current) inputRef.current.value = '';
            return;
          }
          setReceipts([...results]);
          continue;
        }
        try {
          const directUploadId = await prepareDirectUpload(session, next, 'document_attachment');
          const result = await api<DocumentAttachmentUpload>(
            `/books/${bookId}/documents/${detail.id}/attachments?expected_version=${version}`,
            session,
            { method: 'POST', body: attachmentForm(next, directUploadId) },
          );
          version = result.version;
          if (result.duplicate) {
            duplicated += 1;
            results.push({
              name: next.name,
              status: 'duplicate',
              message: '同一证据附件已存在，未重复上传。',
            });
          } else {
            succeeded += 1;
            results.push({
              name: next.name,
              status: 'success',
              message: `已上传，单据版本更新为 v${result.version}。`,
            });
          }
        } catch (failure) {
          failed += 1;
          results.push({ name: next.name, status: 'failed', message: errorMessage(failure) });
        }
        setReceipts([...results]);
      }
      setFiles([]);
      if (inputRef.current) inputRef.current.value = '';
      if (files.length === 1) {
        const only = results[0];
        if (only?.status === 'success') {
          setNotice(`证据附件已上传：${only.name}。单据新增版本 v${version}。`);
        } else if (only?.status === 'duplicate') {
          setNotice('同一证据附件已存在，未重复上传。');
        } else if (only) {
          setError(only.message);
        }
      } else {
        setNotice(
          `本批上传完成：成功 ${succeeded} 个，重复 ${duplicated} 个，失败 ${failed} 个。` +
            (failed ? '失败明细见下方回执，可修正后重新选择文件上传。' : ''),
        );
      }
      if (succeeded || duplicated) onChanged();
    } finally {
      setBusy(false);
    }
  }

  async function withdraw(attachment: DocumentAttachment) {
    const reason = withdrawReason.trim();
    if (reason.length < 2) {
      setWithdrawError('撤回原因须为 2–500 个字符。');
      return;
    }
    setWithdrawBusy(true);
    setWithdrawError('');
    setNotice('');
    setError('');
    try {
      await api<DocumentAttachmentWithdrawResult>(
        `/books/${bookId}/documents/${detail.id}/attachments/${encodeURIComponent(attachment.id)}/withdraw`,
        session,
        { method: 'POST', body: { expected_version: detail.version, reason } },
      );
      setWithdrawingId(null);
      setWithdrawReason('');
      setNotice(`证据附件已撤回：${attachment.filename}。撤回记录已写入流转记录，原件保留备查。`);
      onChanged();
    } catch (failure) {
      setWithdrawError(errorMessage(failure));
    } finally {
      setWithdrawBusy(false);
    }
  }

  async function download(attachment: DocumentAttachment) {
    setError('');
    setNotice('');
    try {
      const blob = await apiBlob(
        `/books/${bookId}/documents/${detail.id}/attachments/${encodeURIComponent(attachment.id)}/content`,
        session,
      );
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = attachment.filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (failure) {
      setError(errorMessage(failure));
    }
  }

  return (
    <div className="dw-attachments" id="dw-attachments">
      <div className="dw-attachments-head">
        <h3>
          <Paperclip size={14} aria-hidden="true" /> 证据附件
        </h3>
        <span className="dw-count">{attachments.length} / 10</span>
      </div>
      <p className="dw-attachment-hint">
        证据附件只允许在草稿阶段新增或填写原因撤回；撤回仅追加审计记录并保留原件，不做物理删除。
        单据离开草稿后证据封存，不再允许新增或撤回。
      </p>
      {attachments.length ? (
        <ul className="dw-attachment-list" aria-label="证据附件列表">
          {attachments.map((attachment) => (
            <li key={attachment.id} className="dw-attachment-row">
              <div className="dw-attachment-main">
                <strong title={attachment.filename}>{attachment.filename}</strong>
                <small>
                  {formatAttachmentSize(attachment.size_bytes)} ·{' '}
                  {shortActorLabel(attachment.created_by)} ·{' '}
                  {formatDocumentTime(attachment.created_at)}
                </small>
              </div>
              <button
                type="button"
                className="dw-icon-button"
                aria-label={`下载附件 ${attachment.filename}`}
                title="下载证据附件"
                onClick={() => void download(attachment)}
              >
                <Download size={15} aria-hidden="true" />
              </button>
              {canWithdraw ? (
                <button
                  type="button"
                  className="dw-icon-button"
                  aria-label={`撤回附件 ${attachment.filename}`}
                  title="填写原因撤回附件"
                  disabled={busy || withdrawBusy}
                  onClick={() => {
                    setWithdrawingId(attachment.id);
                    setWithdrawReason('');
                    setWithdrawError('');
                    setNotice('');
                    setError('');
                  }}
                >
                  <Ban size={15} aria-hidden="true" />
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className="dw-attachment-empty">尚未上传证据附件。</p>
      )}
      {withdrawn.length ? (
        <div className="dw-withdrawn">
          <p className="dw-withdrawn-title">
            已撤回附件（{withdrawn.length}）· 原件保留备查，不在当前证据列表内
          </p>
          <ul className="dw-attachment-list" aria-label="已撤回证据附件">
            {withdrawn.map((item) => (
              <li key={item.id} className="dw-attachment-row dw-withdrawal-row">
                <div className="dw-attachment-main">
                  <strong title={item.filename}>{item.filename}</strong>
                  <small>撤回原因：{item.withdrawal.reason}</small>
                  <small>
                    {shortActorLabel(item.withdrawal.withdrawn_by)} ·{' '}
                    {formatDocumentTime(item.withdrawal.withdrawn_at)}
                  </small>
                </div>
                <span className="dw-status is-muted">已撤回</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {withdrawingId ? (
        <div className="dw-withdraw-panel" role="group" aria-label="撤回证据附件">
          <p className="dw-withdraw-title">
            撤回附件：
            {attachments.find((item) => item.id === withdrawingId)?.filename ?? withdrawingId}
          </p>
          <label className="dw-field">
            <span>撤回原因（必填，2–500 字符）</span>
            <textarea
              aria-label="撤回原因"
              rows={2}
              maxLength={500}
              value={withdrawReason}
              disabled={withdrawBusy}
              onChange={(event) => setWithdrawReason(event.target.value)}
              placeholder="说明为何撤回该证据附件（将写入单据流转记录）"
            />
          </label>
          <div className="dw-withdraw-actions">
            <button
              type="button"
              className="dw-button dw-primary"
              disabled={withdrawBusy}
              onClick={() => {
                const target = attachments.find((item) => item.id === withdrawingId);
                if (target) void withdraw(target);
              }}
            >
              {withdrawBusy ? '正在撤回…' : '确认撤回'}
            </button>
            <button
              type="button"
              className="dw-button"
              disabled={withdrawBusy}
              onClick={() => {
                setWithdrawingId(null);
                setWithdrawReason('');
                setWithdrawError('');
              }}
            >
              取消
            </button>
          </div>
          {withdrawError ? (
            <p className="dw-form-error" role="alert">
              {withdrawError}
            </p>
          ) : null}
        </div>
      ) : null}
      {detail.status === 'draft' && !canEdit ? (
        <p className="dw-attachment-hint">当前账号没有编辑权限，不能上传证据附件。</p>
      ) : null}
      {detail.status !== 'draft' ? (
        <p className="dw-attachment-hint">单据已离开草稿阶段，证据附件已封存。</p>
      ) : null}
      {canUpload ? (
        <div className="dw-attachment-upload">
          <div className="dw-field dw-attachment-picker">
            <span>选择证据文件</span>
            <input
              ref={inputRef}
              type="file"
              multiple
              aria-label="选择证据附件"
              accept=".pdf,.png,.jpg,.jpeg,.webp,.xml,application/pdf,image/png,image/jpeg,image/webp,application/xml,text/xml"
              disabled={busy}
              onChange={(event) => chooseFiles(Array.from(event.target.files ?? []))}
            />
            <small>
              {files.length === 1
                ? `已选择：${files[0].name}（${formatAttachmentSize(files[0].size)}）`
                : files.length
                  ? `已选择 ${files.length} 个文件：${files
                      .map((item) => `${item.name}（${formatAttachmentSize(item.size)}）`)
                      .join('、')}`
                  : '支持 PDF、PNG、JPEG、WebP、XML；单文件不超过 10 MB，可多选批量上传。'}
            </small>
          </div>
          <button
            type="button"
            className="dw-button dw-primary"
            disabled={busy || !files.length}
            onClick={() => void upload()}
          >
            <Upload size={14} aria-hidden="true" /> {busy ? '正在上传…' : '上传证据'}
          </button>
        </div>
      ) : null}
      <p className="dw-attachment-hint">
        每张单据最多 10 个有效附件、合计不超过 50
        MB（已撤回附件不占有效额度，但原件与审计记录保留）。
        批量上传逐项校验权限与单据版本并逐项回执；上传或撤回会更新单据版本并写入流转记录。
      </p>
      {receipts.length ? (
        <ul className="dw-upload-receipts" aria-label="批量上传回执">
          {receipts.map((receipt, index) => (
            <li
              key={`${receipt.name}-${index}`}
              className={`dw-upload-receipt is-${receipt.status}`}
              data-status={receipt.status}
            >
              <strong>{receipt.name}</strong>
              <span>
                {receipt.status === 'success'
                  ? '成功'
                  : receipt.status === 'duplicate'
                    ? '重复'
                    : '失败'}
                ：{receipt.message}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {notice ? (
        <p className="dw-note" role="status">
          {notice}
        </p>
      ) : null}
      {error ? (
        <p className="dw-form-error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

function VoucherRolesPanel({ session, bookId }: { session: Session; bookId: string }) {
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
          data.members.some((member) => member.user_id === current)
            ? current
            : (data.members[0]?.user_id ?? ''),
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
      await api<DocumentVoucherRole>(
        `/books/${bookId}/document-voucher-roles/${encodeURIComponent(roleUserId)}`,
        session,
        { method: 'PUT', body: { role: selectedRole, reason: grantReason.trim() } },
      );
      setGrantReason('');
      setNotice(`已授予${roleLabel}岗位。`);
      setRevision((value) => value + 1);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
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
      await api<DocumentVoucherRole>(
        `/books/${bookId}/document-voucher-roles/${encodeURIComponent(role.id)}/revoke`,
        session,
        { method: 'POST', body: { reason: revokeReason.trim() } },
      );
      setRevokeReason('');
      setNotice(`已撤销${role.user_name || role.user_id}的${voucherRoleLabel(role.role)}岗位。`);
      setRevision((value) => value + 1);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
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
                  members.map((member) => (
                    <option key={member.user_id} value={member.user_id}>
                      {member.name}（{member.role}）
                    </option>
                  ))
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

export function DocumentsWorkbench({
  session,
  onNavigate,
  canOpenAccounting = false,
  canOpenOperations = false,
  workPerspective = null,
  onOpenFormalBooks,
  initialTarget,
  onDocumentScope,
  onReturnDesk,
}: {
  onDocumentScope?: (
    book: Book | undefined,
    section: string,
    documentId?: string,
    version?: string,
  ) => void;
  onReturnDesk?: () => void;
  session: Session;
  onNavigate?: (view: AgentNavigationView) => void;
  canOpenAccounting?: boolean;
  canOpenOperations?: boolean;
  workPerspective?: WorkPerspectiveId | null;
  onOpenFormalBooks?: (
    target: { bookId: string; companyId?: string; period?: string },
    panel: 'statements' | 'trial-balance',
  ) => void;
  /** One-shot navigation target from a monthly workflow entry. */
  initialTarget?: DocumentsJumpTarget;
}) {
  const entry = useRef(initialTarget).current;
  const opener = useRef<HTMLButtonElement | null>(null);
  const [scopeReady, setScopeReady] = useState(false);
  const [entryError, setEntryError] = useState('');
  const expected = useRef(entry?.version);
  const [bookSearch, setBookSearch] = useState('');
  const [books, setBooks] = useState<Book[]>([]);
  const [bookId, setBookId] = useState('');
  const [fleetJump, setFleetJump] = useState<{ book: string; id: string } | null>(null);
  const [requestedSection, setRequestedSection] = useState<LedgerSection>(() => {
    if (initialTarget?.section && ledgerSections.some((s) => s.id === initialTarget.section))
      return initialTarget.section as LedgerSection;
    if (initialTarget?.documentType === 'arrears_settlement') return 'arrears';
    if (initialTarget?.documentType === 'payment_ledger') return 'payment';
    return 'documents';
  });
  const section = resolveLedgerSection(requestedSection, {
    perspective: workPerspective,
    canOpenOperations,
  });
  const visibleAreas = visibleLedgerAreas({
    perspective: workPerspective,
    canOpenOperations,
  });
  const [demoNotice, setDemoNotice] = useState<{
    label: string;
    state: DemoBusinessState;
    note: string;
    fallbackView?: AgentNavigationView;
  } | null>(null);
  const [typeFilter, setTypeFilter] = useState<'all' | DocumentType>(() => {
    const targetType = initialTarget?.documentType;
    if (
      targetType === 'income_confirmation' ||
      targetType === 'receipt_settlement' ||
      targetType === 'accrual_amortization'
    ) {
      return targetType;
    }
    return 'all';
  });
  const [statusFilter, setStatusFilter] = useState<'all' | DocumentStatus>('all');
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [list, setList] = useState<DocumentListResponse | null>(null);
  const [listLoading, setListLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const detailPanel = useRef<HTMLDivElement>(null);
  const selectedTab = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const tab = selectedTab.current;
    const strip = tab?.closest('.dw-tabs');
    if (!tab || !strip) return;
    const bounds = strip.getBoundingClientRect();
    const item = tab.getBoundingClientRect();
    if (item.right > bounds.right || item.left < bounds.left)
      strip.scrollLeft += item.left - bounds.left - 10;
  }, [section]);
  useEffect(() => {
    if (!detail?.id || section !== 'documents') return;
    const frame = requestAnimationFrame(() => {
      const panel = detailPanel.current;
      if (!panel) return;
      panel.focus({ preventScroll: true });
      if (panel.getBoundingClientRect().top > window.innerHeight - 160)
        panel.scrollIntoView({ block: 'start' });
    });
    return () => cancelAnimationFrame(frame);
  }, [detail?.id, section]);
  const [detailRevision, setDetailRevision] = useState(0);
  const [detailLoading, setDetailLoading] = useState(false);
  const [editor, setEditor] = useState<EditorState | null>(null);
  const [draft, setDraft] = useState<DocumentFormDraft>(() => emptyDocumentDraft(''));
  const [formError, setFormError] = useState('');
  const [actionNote, setActionNote] = useState('');
  const [voucherNote, setVoucherNote] = useState('');
  const [voucherError, setVoucherError] = useState('');
  const [actionError, setActionError] = useState('');
  const [busy, setBusy] = useState(false);
  const [listMode, setListMode] = useState<'all' | 'todos' | 'reconcile'>('all');
  const [todos, setTodos] = useState<DocumentTodoListResponse | null>(null);
  const [todoLoading, setTodoLoading] = useState(false);
  const [todoError, setTodoError] = useState('');
  const [todoCompany, setTodoCompany] = useState('');
  const [todoPeriod, setTodoPeriod] = useState('');
  const [todoStatus, setTodoStatus] = useState<'all' | DocumentStatus>('all');
  const [todoKind, setTodoKind] = useState<'all' | 'review' | 'author'>('all');
  const [todoOffset, setTodoOffset] = useState(0);
  const [batchBookId, setBatchBookId] = useState('');
  const [batchIds, setBatchIds] = useState<string[]>([]);
  const [batchNote, setBatchNote] = useState('');
  const [batchBusy, setBatchBusy] = useState(false);
  const [batchResult, setBatchResult] = useState<DocumentBatchResponse | null>(null);
  const [voucherBatchKind, setVoucherBatchKind] = useState<DocumentVoucherBatchKind>('generation');
  const [voucherBatchIds, setVoucherBatchIds] = useState<string[]>([]);
  const [voucherBatchReason, setVoucherBatchReason] = useState('');
  const [voucherBatchBusy, setVoucherBatchBusy] = useState(false);
  const [voucherBatchResult, setVoucherBatchResult] = useState<DocumentVoucherBatchResponse | null>(
    null,
  );
  const [voucherBatchError, setVoucherBatchError] = useState('');
  const [voucherWithdrawKind, setVoucherWithdrawKind] = useState<'generation' | 'reversal' | null>(
    null,
  );
  const [voucherWithdrawReason, setVoucherWithdrawReason] = useState('');
  const [voucherWithdrawError, setVoucherWithdrawError] = useState('');
  const [exceptionCategory, setExceptionCategory] =
    useState<DocumentExceptionCategory>('incomplete');
  const [exceptionReason, setExceptionReason] = useState('');
  const [exceptionError, setExceptionError] = useState('');
  const [exceptionNotice, setExceptionNotice] = useState('');
  const [exceptionBusy, setExceptionBusy] = useState(false);

  const selectedBook = useMemo(() => books.find((book) => book.id === bookId), [books, bookId]);
  const demoMenus = visibleDemoBusinessMenus({ canOpenAccounting, canOpenOperations }).filter(
    ({ section: target }) => !target || visibleAreas.some((area) => area.sections.includes(target)),
  );
  const actions = availableDocumentActions(detail?.status ?? '');
  const stateVoucherActions = voucherActionsAvailable(detail ?? { status: '' });
  const voucherActions = voucherActionsAvailable(
    detail ?? { status: '' },
    selectedBook?.permissions ?? EMPTY_VOUCHER_PERMISSIONS,
  );
  const totals = useMemo(() => draftTotals(draft), [draft]);
  const generationVoucherLabel =
    detail?.vouchers?.generation?.voucher?.voucher_no_label ||
    (detail?.vouchers?.generation?.voucher
      ? `${detail.vouchers.generation.voucher.voucher_type}字${detail.vouchers.generation.voucher.voucher_no}号`
      : undefined);
  const generationPreparedByMe = detail?.vouchers?.generation?.prepared_by === session.user_id;
  const reversalPreparedByMe = detail?.vouchers?.reversal?.prepared_by === session.user_id;
  const canReviewGeneration = voucherActions.reviewGeneration && !generationPreparedByMe;
  const canReviewReversal = voucherActions.reviewReversal && !reversalPreparedByMe;
  const voucherPermissionBlocked =
    detail?.status === 'approved' &&
    ((stateVoucherActions.generate && !voucherActions.generate) ||
      (stateVoucherActions.reviewGeneration && !voucherActions.reviewGeneration) ||
      (stateVoucherActions.reverse && !voucherActions.reverse) ||
      (stateVoucherActions.reviewReversal && !voucherActions.reviewReversal));
  const todoPeriodValid = todoPeriod === '' || /^20\d{2}-(0[1-9]|1[0-2])$/.test(todoPeriod);
  const companyOptions = useMemo(() => {
    const seen = new Map<string, string>();
    for (const book of books) {
      if (book.company_id) seen.set(book.company_id, book.company_name || book.name);
    }
    return Array.from(seen.entries()).map(([id, name]) => ({ id, name }));
  }, [books]);
  const selectedTodoItems = useMemo(
    () => (todos?.items ?? []).filter((item) => batchIds.includes(item.id)),
    [todos, batchIds],
  );
  const detailSource = detail?.source ?? null;
  const detailSourceSection = sourceLedgerSection(detailSource?.ledger_section);
  const detailSourceUrl = safeSourceUrl(detailSource?.source_url);
  const canRegisterException =
    !!detail &&
    (selectedBook?.permissions.edit === true || selectedBook?.permissions.review === true);
  const canEditBook = selectedBook?.permissions.edit === true;
  const canWithdrawGeneration = detail
    ? canWithdrawVoucherRequest(detail, 'generation', session.user_id, canEditBook)
    : false;
  const canWithdrawReversal = detail
    ? canWithdrawVoucherRequest(detail, 'reversal', session.user_id, canEditBook)
    : false;
  const selectedVoucherBatchItems = useMemo(
    () => (list?.items ?? []).filter((document) => voucherBatchIds.includes(document.id)),
    [list, voucherBatchIds],
  );

  const currentBookId = useRef('');
  currentBookId.current = bookId;
  useEffect(() => {
    const controller = new AbortController();
    async function loadBooks() {
      const result: Book[] = [];
      try {
        for (;;) {
          const data = await api<Workbench>(
            '/workbench?limit=100&offset=' + result.length + '&filter=all',
            session,
            { signal: controller.signal, force: true },
          );
          if (controller.signal.aborted) return;
          if (data.books.some((b) => result.some((existing) => existing.id === b.id)))
            throw new Error('账套清单发生变化，请刷新');
          result.push(...data.books);
          if (!data.pagination?.has_more || !data.books.length) break;
        }
        const wanted = currentBookId.current;
        const found = wanted
          ? result.find((b) => b.id === wanted)
          : result.find(
              (b) =>
                (!entry?.bookId || entry.bookId === b.id) &&
                (!entry?.companyId || entry.companyId === b.company_id) &&
                (!entry?.period || entry.period === b.period),
            );
        setEntryError('');
        setBooks(result);
        setBookId(found?.id ?? '');
        if (!found && (wanted || entry?.bookId || entry?.companyId || entry?.period)) {
          setEntryError('指定账套或期间已不可用，请核对授权后重新选择。');
          setSelectedId('');
          setDetail(null);
          setEditor(null);
          setBatchIds([]);
          setVoucherBatchIds([]);
        } else if (!wanted && found && entry?.documentId && entry.bookId === found.id) {
          setSelectedId(entry.documentId);
        }
        setScopeReady(true);
      } catch (failure) {
        if (controller.signal.aborted) return;
        setBooks([]);
        setBookId('');
        setDetail(null);
        setSelectedId('');
        setList(null);
        setScopeReady(false);
        setEditor(null);
        setBatchIds([]);
        setVoucherBatchIds([]);
        setVoucherBatchResult(null);
        setBatchResult(null);
        setEntryError(errorMessage(failure));
      }
    }
    void loadBooks();
    return () => controller.abort();
  }, [entry, session, revision]);

  useEffect(() => {
    if (scopeReady && (selectedBook || !entryError))
      onDocumentScope?.(
        selectedBook,
        section,
        selectedId || undefined,
        selectedId ? String(detail?.version ?? expected.current ?? '') : undefined,
      );
  }, [scopeReady, selectedBook, section, selectedId, detail?.version, onDocumentScope, entryError]);
  useEffect(() => {
    if (!selectedId || editor) return;
    function dismiss(event: KeyboardEvent) {
      if (
        event.key !== 'Escape' ||
        event.defaultPrevented ||
        event.isComposing ||
        document.querySelector('[role="dialog"]') ||
        event.target instanceof HTMLInputElement ||
        event.target instanceof HTMLTextAreaElement
      )
        return;
      setSelectedId('');
      setDetail(null);
      setActionError('');
      expected.current = undefined;
      opener.current?.focus();
    }
    document.addEventListener('keydown', dismiss);
    return () => document.removeEventListener('keydown', dismiss);
  }, [selectedId, editor]);

  useEffect(() => {
    if (!bookId) {
      setList(null);
      return;
    }
    const controller = new AbortController();
    const query = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
    if (typeFilter !== 'all') query.set('document_type', typeFilter);
    if (statusFilter !== 'all') query.set('status', statusFilter);
    setListLoading(true);
    api<DocumentListResponse>(`/books/${bookId}/documents?${query.toString()}`, session, {
      signal: controller.signal,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        setList(data);
        setError('');
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setListLoading(false);
      });
    return () => controller.abort();
  }, [bookId, typeFilter, statusFilter, offset, revision, session]);

  useEffect(() => {
    if (!bookId || !selectedId) {
      setDetail(null);
      return;
    }
    const controller = new AbortController();
    setDetailLoading(true);
    setActionError('');
    api<DocumentDetail>(`/books/${bookId}/documents/${selectedId}`, session, {
      signal: controller.signal,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        if (
          data.id !== selectedId ||
          data.book_id !== bookId ||
          (expected.current && String(data.version) !== expected.current)
        ) {
          setDetail(null);
          setActionError('单据版本或账套已变化，请返回待办重新核对。');
          return;
        }
        expected.current = undefined;
        setDetail(data);
        setActionError('');
        setVoucherError('');
      })
      .catch((failure) => {
        if (!controller.signal.aborted) {
          setDetail(null);
          setActionError(errorMessage(failure));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false);
      });
    return () => controller.abort();
  }, [bookId, selectedId, detailRevision, session]);

  useEffect(() => {
    if (listMode !== 'todos') return;
    if (!todoPeriodValid) {
      setTodos(null);
      setTodoError('期间格式应为 YYYY-MM（例如 2026-12）。');
      return;
    }
    const controller = new AbortController();
    setTodoLoading(true);
    const query = todoQueryString({
      companyId: todoCompany,
      period: todoPeriod,
      status: todoStatus,
      kind: todoKind,
      limit: PAGE_SIZE,
      offset: todoOffset,
    });
    api<DocumentTodoListResponse>(`/documents/todos?${query}`, session, {
      signal: controller.signal,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        setTodos(data);
        setTodoError('');
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setTodoError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setTodoLoading(false);
      });
    return () => controller.abort();
  }, [
    listMode,
    todoPeriodValid,
    todoCompany,
    todoPeriod,
    todoStatus,
    todoKind,
    todoOffset,
    revision,
    session,
  ]);

  const changeBook = useCallback((next: string) => {
    setFleetJump(null);
    expected.current = undefined;
    setEntryError('');
    setList(null);
    setBatchIds([]);
    setBatchResult(null);
    setBatchBookId('');
    setBookSearch('');
    setBookId(next);
    setOffset(0);
    setSelectedId('');
    setDetail(null);
    setEditor(null);
    setActionNote('');
    setVoucherNote('');
    setVoucherError('');
    setActionError('');
    setFormError('');
    setNotice('');
    setError('');
    setVoucherBatchIds([]);
    setVoucherBatchResult(null);
    setVoucherBatchError('');
    setVoucherWithdrawKind(null);
    setVoucherWithdrawReason('');
    setVoucherWithdrawError('');
  }, []);

  function selectDocument(document: Pick<DocumentSummary, 'id'>) {
    expected.current = undefined;
    if (selectedId === document.id && !detail) setDetailRevision((value) => value + 1);
    setSelectedId(document.id);
    setEditor(null);
    setActionNote('');
    setVoucherNote('');
    setVoucherError('');
    setActionError('');
    setFormError('');
    setNotice('');
    setVoucherWithdrawKind(null);
    setVoucherWithdrawReason('');
    setVoucherWithdrawError('');
  }

  function switchListMode(mode: 'all' | 'todos' | 'reconcile') {
    setListMode(mode);
    setOffset(0);
    setTodoOffset(0);
    setTodoError('');
    setBatchIds([]);
    setBatchBookId('');
    setBatchResult(null);
    setBatchNote('');
    setVoucherBatchIds([]);
    setVoucherBatchResult(null);
    setVoucherBatchError('');
  }

  function clearBatchSelection() {
    setBatchIds([]);
    setBatchBookId('');
    setBatchResult(null);
    setBatchNote('');
  }

  function clearVoucherBatchSelection() {
    setVoucherBatchIds([]);
    setVoucherBatchResult(null);
    setVoucherBatchError('');
  }

  function toggleVoucherBatchItem(documentId: string, checked: boolean) {
    setVoucherBatchError('');
    setVoucherBatchIds((previous) =>
      checked
        ? [...new Set([...previous, documentId])]
        : previous.filter((id) => id !== documentId),
    );
  }

  function changeListOffset(next: number) {
    setOffset(Math.max(0, next));
    setVoucherBatchIds([]);
    setVoucherBatchError('');
  }

  function selectTodo(item: DocumentTodoItem) {
    if (item.book_id && item.book_id !== bookId) {
      setBookId(item.book_id);
      setDetail(null);
    }
    setRequestedSection('documents');
    setSelectedId(item.id);
    setEditor(null);
    setActionNote('');
    setVoucherNote('');
    setVoucherError('');
    setActionError('');
    setFormError('');
    setNotice('');
    setExceptionError('');
    setExceptionNotice('');
    setExceptionReason('');
    setVoucherWithdrawKind(null);
    setVoucherWithdrawReason('');
    setVoucherWithdrawError('');
  }

  function toggleBatchItem(item: DocumentTodoItem, checked: boolean) {
    const itemBook = item.book_id ?? '';
    setBatchResult(null);
    if (!checked) {
      setBatchIds((previous) => {
        const next = previous.filter((id) => id !== item.id);
        if (!next.length) setBatchBookId('');
        return next;
      });
      return;
    }
    if (batchBookId && itemBook !== batchBookId) {
      setTodoError('批量复核只能在同一个账套内选择单据，请先取消已选单据或清空选择。');
      return;
    }
    setTodoError('');
    setBatchBookId(itemBook);
    setBatchIds((previous) => (previous.includes(item.id) ? previous : [...previous, item.id]));
  }

  async function runBatch(approve: boolean) {
    if (!batchBookId || !selectedTodoItems.length) return;
    const note = batchNote.trim();
    if (!approve && note.length < 2) {
      setTodoError('批量退回需要填写不少于 2 个字的退回意见。');
      return;
    }
    setBatchBusy(true);
    setTodoError('');
    setBatchResult(null);
    try {
      const result = await api<DocumentBatchResponse>(
        `/books/${batchBookId}/documents/batch/${approve ? 'approve' : 'reject'}`,
        session,
        {
          method: 'POST',
          body: {
            items: batchItemsForTodos(selectedTodoItems),
            note,
          },
        },
      );
      setBatchResult(result);
      clearBatchSelection();
      setBatchResult(result);
      setRevision((value) => value + 1);
      setDetailRevision((value) => value + 1);
    } catch (failure) {
      setTodoError(errorMessage(failure));
    } finally {
      setBatchBusy(false);
    }
  }

  async function submitException() {
    if (!detail || !bookId) return;
    const reason = exceptionReason.trim();
    if (reason.length < 2) {
      setExceptionError('异常原因不能少于 2 个字。');
      return;
    }
    setExceptionBusy(true);
    setExceptionError('');
    setExceptionNotice('');
    try {
      const updated = await api<DocumentDetail>(
        `/books/${bookId}/documents/${detail.id}/exceptions`,
        session,
        { method: 'POST', body: { category: exceptionCategory, reason } },
      );
      setDetail(updated);
      setExceptionReason('');
      setExceptionNotice('异常原因已登记，并写入单据流转记录。');
      setRevision((value) => value + 1);
    } catch (failure) {
      setExceptionError(errorMessage(failure));
    } finally {
      setExceptionBusy(false);
    }
  }

  function startCreate() {
    if (!bookId) return;
    setDraft(emptyDocumentDraft(selectedBook?.period ?? ''));
    setEditor({ mode: 'create' });
    setFormError('');
    setSelectedId('');
    setDetail(null);
    setActionNote('');
    setVoucherNote('');
    setVoucherError('');
    setActionError('');
    setNotice('');
  }

  function startEdit() {
    if (!detail) return;
    setDraft({
      document_type: isDocumentType(detail.document_type)
        ? detail.document_type
        : 'income_confirmation',
      document_date: detail.document_date,
      summary: detail.summary,
      counterparty: detail.counterparty ?? '',
      lines: detail.lines.length
        ? detail.lines.map((line) => ({
            summary: line.summary,
            direction: isDocumentDirection(line.direction) ? line.direction : 'debit',
            account_code: line.account_code,
            amount: line.amount,
          }))
        : [{ summary: '', direction: 'debit', account_code: '', amount: '' }],
    });
    setEditor({ mode: 'edit', version: detail.version });
    setFormError('');
    setActionNote('');
    setVoucherNote('');
    setVoucherError('');
    setActionError('');
    setNotice('');
  }

  function cancelEditor() {
    setEditor(null);
    setFormError('');
  }

  function updateDraft(patch: Partial<DocumentFormDraft>) {
    setDraft((previous) => ({ ...previous, ...patch }));
  }

  function updateLine(index: number, patch: Partial<DocumentLineDraft>) {
    setDraft((previous) => ({
      ...previous,
      lines: previous.lines.map((line, lineIndex) =>
        lineIndex === index ? { ...line, ...patch } : line,
      ),
    }));
  }

  function addLine() {
    setDraft((previous) => ({
      ...previous,
      lines: [...previous.lines, { summary: '', direction: 'debit', account_code: '', amount: '' }],
    }));
  }

  function removeLine(index: number) {
    setDraft((previous) => ({
      ...previous,
      lines:
        previous.lines.length > 1 ? previous.lines.filter((_, i) => i !== index) : previous.lines,
    }));
  }

  async function saveDraft() {
    if (!bookId || !editor) return;
    const problem = documentFormError(draft);
    if (problem) {
      setFormError(problem);
      return;
    }
    setBusy(true);
    setFormError('');
    try {
      const result =
        editor.mode === 'edit'
          ? await api<DocumentDetail>(`/books/${bookId}/documents/${selectedId}`, session, {
              method: 'PATCH',
              body: { expected_version: editor.version, ...updateDocumentPayload(draft) },
            })
          : await api<DocumentDetail>(`/books/${bookId}/documents`, session, {
              method: 'POST',
              body: createDocumentPayload(draft),
            });
      setEditor(null);
      setSelectedId(result.id);
      setDetail(result);
      setDetailRevision((value) => value + 1);
      setRevision((value) => value + 1);
      setNotice(
        editor.mode === 'edit'
          ? '草稿已保存，版本已更新。'
          : `草稿已创建：${result.document_no}。单号在提交前保持不变。`,
      );
      setVoucherError('');
    } catch (failure) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  async function runAction(action: 'submit' | 'approve' | 'reject' | 'cancel') {
    if (!detail || !bookId) return;
    const note = actionNote.trim();
    if (action === 'reject' && note.length < 2) {
      setActionError('复核驳回需要填写不少于 2 个字的意见。');
      return;
    }
    if (action === 'cancel' && note.length < 2) {
      setActionError('作废需要填写不少于 2 个字的原因。');
      return;
    }
    setBusy(true);
    setActionError('');
    try {
      const body =
        action === 'submit'
          ? { expected_version: detail.version }
          : action === 'cancel'
            ? { expected_version: detail.version, reason: note }
            : { expected_version: detail.version, note };
      const result = await api<DocumentDetail>(
        `/books/${bookId}/documents/${detail.id}/${action}`,
        session,
        { method: 'POST', body },
      );
      setDetail(result);
      setActionNote('');
      setVoucherError('');
      setRevision((value) => value + 1);
      setNotice(
        action === 'submit'
          ? '已提交复核。'
          : action === 'approve'
            ? '已复核批准。'
            : action === 'reject'
              ? '已驳回；修改后可重新提交。'
              : '单据已作废，全部记录保留。',
      );
    } catch (failure) {
      setActionError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  async function runVoucherAction(
    action: 'generate' | 'reviewGeneration' | 'reverse' | 'reviewReversal',
  ) {
    if (!detail || !bookId) return;
    const note = voucherNote.trim();
    if (action === 'reverse' && note.length < 3) {
      setVoucherError('申请红冲需要填写不少于 3 个字的原因。');
      return;
    }
    setBusy(true);
    setVoucherError('');
    try {
      const endpoint =
        action === 'generate'
          ? 'voucher'
          : action === 'reviewGeneration'
            ? 'voucher/approve'
            : action === 'reverse'
              ? 'reversal'
              : 'reversal/approve';
      const body =
        action === 'generate'
          ? { expected_version: detail.version }
          : action === 'reverse'
            ? { expected_version: detail.version, reason: note }
            : action === 'reviewGeneration'
              ? {
                  expected_version: detail.version,
                  reason: note || '单据凭证复核通过',
                }
              : {
                  expected_version: detail.version,
                  reason: note || '单据红冲复核通过',
                };
      const result = await api<DocumentDetail>(
        `/books/${bookId}/documents/${detail.id}/${endpoint}`,
        session,
        { method: 'POST', body },
      );
      setDetail(result);
      setVoucherNote('');
      setNotice(
        action === 'generate'
          ? '已提交生成凭证申请，等待另一位有复核权限的会计复核并入账。'
          : action === 'reviewGeneration'
            ? `凭证已复核并入账：${result.vouchers?.generation?.voucher?.voucher_no_label ?? ''}。`
            : action === 'reverse'
              ? '已提交红冲申请，等待另一位有复核权限的会计复核并入账。'
              : '红冲凭证已复核并入账，单据状态已更新为已红冲。',
      );
      setRevision((value) => value + 1);
    } catch (failure) {
      setVoucherError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  async function runVoucherBatch(kind: DocumentVoucherBatchKind) {
    if (!bookId || !selectedVoucherBatchItems.length) return;
    const reason = voucherBatchReason.trim();
    if (kind === 'reversal' && reason.length < 3) {
      setVoucherBatchError('批量申请红冲需要填写不少于 3 个字的红冲原因。');
      return;
    }
    setVoucherBatchBusy(true);
    setVoucherBatchError('');
    setVoucherBatchResult(null);
    try {
      const result = await api<DocumentVoucherBatchResponse>(
        `/books/${bookId}/documents/batch/${kind === 'generation' ? 'voucher' : 'reversal'}`,
        session,
        {
          method: 'POST',
          body: {
            items: selectedVoucherBatchItems.map((document) => ({
              document_id: document.id,
              expected_version: document.version,
            })),
            ...(kind === 'reversal' ? { reason } : {}),
          },
        },
      );
      setVoucherBatchResult(result);
      setVoucherBatchKind(kind);
      setVoucherBatchIds([]);
      if (kind === 'reversal') setVoucherBatchReason('');
      setNotice(
        `批量${kind === 'generation' ? '申请生成凭证' : '申请红冲'}：成功 ${result.succeeded} 张，失败 ${result.failed} 张。批量申请不会自动复核或入账，请在单据详情中由另一位具备复核权限的会计复核。`,
      );
      setRevision((value) => value + 1);
      setDetailRevision((value) => value + 1);
    } catch (failure) {
      setVoucherBatchError(errorMessage(failure));
    } finally {
      setVoucherBatchBusy(false);
    }
  }

  async function retryVoucherBatch(failedItems: DocumentVoucherBatchResult[]) {
    const payload = failedItems
      .map((item) => voucherRetryItem(item, bookId, voucherBatchReason.trim() || undefined))
      .filter((item): item is DocumentVoucherRetryItem => item !== null);
    if (!payload.length) {
      setVoucherBatchError('没有可重试的失败单据。');
      return;
    }
    setVoucherBatchBusy(true);
    setVoucherBatchError('');
    try {
      const result = await api<DocumentVoucherBatchResponse>('/documents/batch/retry', session, {
        method: 'POST',
        body: { items: payload },
      });
      setVoucherBatchResult(result);
      if (result.kind === 'generation' || result.kind === 'reversal') {
        setVoucherBatchKind(result.kind);
      }
      setNotice(`重试批量申请：成功 ${result.succeeded} 张，失败 ${result.failed} 张。`);
      setRevision((value) => value + 1);
      setDetailRevision((value) => value + 1);
    } catch (failure) {
      setVoucherBatchError(errorMessage(failure));
    } finally {
      setVoucherBatchBusy(false);
    }
  }

  async function withdrawVoucherRequest(kind: 'generation' | 'reversal') {
    if (!detail || !bookId) return;
    const view = detail.vouchers?.[kind];
    if (!view) return;
    const reason = voucherWithdrawReason.trim();
    if (reason.length < 3) {
      setVoucherWithdrawError('撤回原因不能少于 3 个字。');
      return;
    }
    setBusy(true);
    setVoucherWithdrawError('');
    try {
      const result = await api<DocumentDetail>(
        `/books/${bookId}/documents/${detail.id}/${kind === 'generation' ? 'voucher' : 'reversal'}/withdraw`,
        session,
        {
          method: 'POST',
          body: {
            request_version: view.request_version ?? 1,
            reason,
          },
        },
      );
      setDetail(result);
      setVoucherWithdrawKind(null);
      setVoucherWithdrawReason('');
      setVoucherError('');
      setNotice(
        kind === 'generation'
          ? '已撤回生成凭证申请；历史申请记录保留，可重新申请生成凭证。'
          : '已撤回红冲申请；历史申请记录保留，可重新申请红冲。',
      );
      setRevision((value) => value + 1);
    } catch (failure) {
      setVoucherWithdrawError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  }

  function changeTypeFilter(next: 'all' | DocumentType) {
    setTypeFilter(next);
    setOffset(0);
    clearVoucherBatchSelection();
  }

  function changeStatusFilter(next: 'all' | DocumentStatus) {
    setStatusFilter(next);
    setOffset(0);
    clearVoucherBatchSelection();
  }

  function pickDemoMenu(item: DemoBusinessMenu) {
    if (item.state === 'planned') {
      setDemoNotice({
        label: item.label,
        state: item.state,
        note: item.note,
        fallbackView: item.fallbackView,
      });
      return;
    }
    setDemoNotice(null);
    if (item.section) {
      setRequestedSection(item.section);
      return;
    }
    if (item.documentType) {
      setEditor(null);
      changeTypeFilter(item.documentType);
      setStatusFilter('all');
      return;
    }
    if (item.formalBooksPanel) {
      if (!selectedBook) {
        setDemoNotice({
          label: item.label,
          state: item.state,
          note: '当前没有可选账套，无法打开正式账簿。',
        });
        return;
      }
      if (!onOpenFormalBooks) {
        setDemoNotice({
          label: item.label,
          state: item.state,
          note: '当前页面未提供正式账簿跳转入口，请从账套工作台进入正式账簿。',
        });
        return;
      }
      onOpenFormalBooks(
        {
          bookId: selectedBook.id,
          companyId: selectedBook.company_id,
          period: selectedBook.period,
        },
        item.formalBooksPanel,
      );
      return;
    }
    if (item.view && onNavigate) {
      onNavigate(item.view);
      return;
    }
    if (item.view) {
      setDemoNotice({
        label: item.label,
        state: item.state,
        note: '当前页面未提供跳转入口，请从对应工作区进入。',
      });
    }
  }

  function refreshAfterEvidence() {
    setDetailRevision((value) => value + 1);
    setRevision((value) => value + 1);
  }

  const total = list?.total ?? 0;
  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <section className="dw" aria-label="业务单据">
      <header className="dw-header">
        <div>
          <p className="dw-eyebrow">单据处理与台账</p>
          <h1>业务单据</h1>
          <p className="dw-sub">
            收入、收款、计提、欠费与付款统一在此登记和流转；所有动作留痕，原始单据不删除。
          </p>
          <details className="dw-audit-note">
            <summary>查看审计依据与流转规则</summary>
            <p>
              收入确认、收款核销、计提摊销三类单据共用单据头/行与状态机：草稿 → 提交复核 → 独立复核
              → 批准或驳回 →
              作废；批准后可申请生成正式凭证，入账后通过红冲凭证冲回。欠费结算单、付款台账与计提摊销台账复用同一状态机、统一编号与审计事件。
            </p>
          </details>
        </div>
        <div className="dw-header-actions">
          {entry?.fromDesk && (
            <button className="dw-button" type="button" onClick={onReturnDesk} disabled={!!editor}>
              返回岗位队列
            </button>
          )}
          <button
            type="button"
            className="dw-button"
            onClick={() => {
              setRevision((value) => value + 1);
              setDetailRevision((value) => value + 1);
            }}
          >
            <RefreshCw size={15} aria-hidden="true" /> 刷新
          </button>
          <button
            type="button"
            className="dw-button dw-primary"
            disabled={!canEditBook || section !== 'documents'}
            onClick={startCreate}
          >
            <FilePlus2 size={15} aria-hidden="true" /> 新建单据
          </button>
        </div>
      </header>

      {entryError && (
        <p role="alert" className="dw-alert">
          {entryError}
        </p>
      )}
      {requestedSection !== section && (
        <p className="dw-alert" role="alert">
          当前岗位无法办理所选业务，请切换到有权岗位。
        </p>
      )}
      <div className="dw-switch">
        <nav className="dw-tabs" aria-label="台账分区">
          {visibleAreas.map((area) => (
            <div
              key={area.id}
              className="dw-tab-group"
              role="group"
              aria-label={area.label}
              data-area={area.id}
            >
              <span className="dw-tab-group-label" title={area.description}>
                {area.label}
              </span>
              {area.sections.map((id) => {
                const item = ledgerSections.find((entry) => entry.id === id);
                if (!item) return null;
                return (
                  <button
                    key={item.id}
                    type="button"
                    ref={section === item.id ? selectedTab : undefined}
                    aria-pressed={section === item.id}
                    className={section === item.id ? 'dw-chip is-active' : 'dw-chip'}
                    title={item.hint}
                    disabled={!!editor}
                    onClick={() => setRequestedSection(item.id)}
                  >
                    {item.label}
                  </button>
                );
              })}
            </div>
          ))}
        </nav>
        <label className="dw-jump">
          全部分区
          <select
            aria-label="全部台账分区"
            value={section}
            disabled={!!editor}
            onChange={(event) => setRequestedSection(event.target.value as LedgerSection)}
          >
            {visibleAreas.map((area) => (
              <optgroup key={area.id} label={area.label}>
                {area.sections.map((id) => (
                  <option key={id} value={id}>
                    {ledgerSections.find((item) => item.id === id)?.label}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
      </div>

      {section === 'documents' ? (
        <>
          {workPerspective === 'reviewer' && selectedBook?.permissions.review && scopeReady && (
            <>
              <MonthEvidence session={session} bookId={selectedBook.id} kind="paid" reviewOnly />
              <MonthEvidence
                session={session}
                bookId={selectedBook.id}
                kind="workbook"
                reviewOnly
              />
            </>
          )}
          {error ? (
            <div className="dw-alert" role="alert">
              <CircleAlert size={16} aria-hidden="true" /> {error}
            </div>
          ) : null}
          {notice ? (
            <div className="dw-notice" role="status">
              {notice}
            </div>
          ) : null}
          <div className="dw-mode-tabs" role="group" aria-label="单据列表范围">
            <button
              type="button"
              aria-pressed={listMode === 'all'}
              className={listMode === 'all' ? 'dw-chip is-active' : 'dw-chip'}
              onClick={() => switchListMode('all')}
            >
              全部单据
            </button>
            <button
              type="button"
              aria-pressed={listMode === 'todos'}
              className={listMode === 'todos' ? 'dw-chip is-active' : 'dw-chip'}
              onClick={() => switchListMode('todos')}
            >
              我的待办
            </button>
            <button
              type="button"
              aria-pressed={listMode === 'reconcile'}
              className={listMode === 'reconcile' ? 'dw-chip is-active' : 'dw-chip'}
              onClick={() => switchListMode('reconcile')}
            >
              凭证对账
            </button>
          </div>

          <div className="dw-toolbar">
            {books.length > 1 && (
              <input
                type="search"
                placeholder="查企业或账套"
                aria-label="查找企业或账套"
                value={bookSearch}
                onChange={(e) => setBookSearch(e.target.value)}
              />
            )}
            <label className="dw-field dw-book">
              <span>当前账套</span>
              <select
                aria-label="当前账套"
                value={bookId}
                onChange={(event) => changeBook(event.target.value)}
                disabled={!books.length || !!editor}
              >
                {books.length ? (
                  <>
                    {!bookId && <option value="">请选择账套</option>}
                    {books
                      .filter(
                        (b) =>
                          b.id === bookId ||
                          (bookLabel(b) + ' ' + b.name).includes(bookSearch.trim()),
                      )
                      .map((book) => (
                        <option key={book.id} value={book.id}>
                          {bookLabel(book)}
                        </option>
                      ))}
                  </>
                ) : (
                  <option value="">暂无可用账套</option>
                )}
              </select>
            </label>
            <div className="dw-types" role="group" aria-label="单据类型">
              <button
                type="button"
                aria-pressed={typeFilter === 'all'}
                className={typeFilter === 'all' ? 'dw-chip is-active' : 'dw-chip'}
                onClick={() => changeTypeFilter('all')}
              >
                全部
              </button>
              {documentTypes.map((type) => (
                <button
                  key={type.id}
                  type="button"
                  aria-pressed={typeFilter === type.id}
                  className={typeFilter === type.id ? 'dw-chip is-active' : 'dw-chip'}
                  title={type.hint}
                  onClick={() => changeTypeFilter(type.id)}
                >
                  {type.label}
                </button>
              ))}
            </div>
            <label className="dw-field dw-status">
              <span>状态</span>
              <select
                aria-label="单据状态"
                value={statusFilter}
                onChange={(event) =>
                  changeStatusFilter(
                    event.target.value === 'all' || !isDocumentStatus(event.target.value)
                      ? 'all'
                      : event.target.value,
                  )
                }
              >
                <option value="all">全部状态</option>
                <option value="draft">草稿</option>
                <option value="submitted">待复核</option>
                <option value="approved">已批准</option>
                <option value="rejected">已驳回</option>
                <option value="cancelled">已作废</option>
                <option value="reversed">已红冲</option>
              </select>
            </label>
          </div>

          {bookId ? <VoucherRolesPanel key={bookId} session={session} bookId={bookId} /> : null}

          <div className="dw-layout">
            <div className="dw-list-panel">
              {listMode === 'todos' ? (
                <>
                  <div className="dw-list-head">
                    <div>
                      <strong>我的待办</strong>
                      <span className="dw-count">
                        {todoLoading
                          ? '正在读取'
                          : !todos
                            ? '未读取'
                            : `共 ${todos.total} 张 · 待我复核 ${todos.counts.review} · 待我完善 ${todos.counts.author}`}
                      </span>
                    </div>
                    <span className="dw-hint">仅展示当前账号有权处理的单据</span>
                  </div>
                  <div className="dw-todo-filters">
                    <label className="dw-field">
                      <span>公司</span>
                      <select
                        aria-label="待办筛选公司"
                        value={todoCompany}
                        onChange={(event) => {
                          setTodoCompany(event.target.value);
                          setTodoOffset(0);
                          clearBatchSelection();
                        }}
                      >
                        <option value="">全部公司</option>
                        {companyOptions.map((company) => (
                          <option key={company.id} value={company.id}>
                            {company.name}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="dw-field">
                      <span>期间</span>
                      <input
                        type="text"
                        aria-label="待办筛选期间"
                        value={todoPeriod}
                        placeholder="YYYY-MM"
                        maxLength={7}
                        onChange={(event) => {
                          setTodoPeriod(event.target.value.trim());
                          setTodoOffset(0);
                          clearBatchSelection();
                        }}
                      />
                      {!todoPeriodValid ? (
                        <small className="dw-form-error">期间格式应为 YYYY-MM</small>
                      ) : null}
                    </label>
                    <label className="dw-field">
                      <span>状态</span>
                      <select
                        aria-label="待办筛选状态"
                        value={todoStatus}
                        onChange={(event) => {
                          setTodoStatus(
                            event.target.value === 'all' || !isDocumentStatus(event.target.value)
                              ? 'all'
                              : event.target.value,
                          );
                          setTodoOffset(0);
                          clearBatchSelection();
                        }}
                      >
                        <option value="all">全部状态</option>
                        <option value="submitted">待复核</option>
                        <option value="draft">草稿</option>
                        <option value="rejected">已驳回</option>
                      </select>
                    </label>
                    <label className="dw-field">
                      <span>待办类型</span>
                      <select
                        aria-label="待办类型"
                        value={todoKind}
                        onChange={(event) => {
                          setTodoKind(
                            event.target.value === 'review' || event.target.value === 'author'
                              ? event.target.value
                              : 'all',
                          );
                          setTodoOffset(0);
                          clearBatchSelection();
                        }}
                      >
                        <option value="all">全部待办</option>
                        <option value="review">待我复核</option>
                        <option value="author">待我完善</option>
                      </select>
                    </label>
                  </div>
                  {todoError ? (
                    <div className="dw-alert" role="alert">
                      <CircleAlert size={16} aria-hidden="true" /> {todoError}
                    </div>
                  ) : null}
                  {(batchIds.length > 0 || batchResult) && (
                    <div className="dw-batch">
                      <div className="dw-batch-head">
                        <strong>批量复核 / 退回</strong>
                        <span>
                          已选 {selectedTodoItems.length} 张
                          {selectedTodoItems.length && batchBookId
                            ? ` · 账套 ${books.find((book) => book.id === batchBookId)?.name ?? batchBookId}`
                            : ''}
                        </span>
                      </div>
                      <p className="dw-hint">
                        仅待我复核且服务端标记可复核的条目可勾选；每张单据逐项校验权限、版本与制单/复核分离，失败项会在结果中回显。
                      </p>
                      <label className="dw-field">
                        <span>退回意见（批量退回必填，不少于 2 个字）</span>
                        <textarea
                          aria-label="批量退回意见"
                          rows={2}
                          maxLength={1000}
                          value={batchNote}
                          onChange={(event) => setBatchNote(event.target.value)}
                        />
                      </label>
                      <div className="dw-batch-actions">
                        <button
                          type="button"
                          className="dw-button dw-primary"
                          disabled={batchBusy || !selectedTodoItems.length || !batchBookId}
                          onClick={() => void runBatch(true)}
                        >
                          批量复核批准
                        </button>
                        <button
                          type="button"
                          className="dw-button"
                          disabled={batchBusy || !selectedTodoItems.length || !batchBookId}
                          onClick={() => void runBatch(false)}
                        >
                          批量退回
                        </button>
                        <button
                          type="button"
                          className="dw-button"
                          disabled={batchBusy || !batchIds.length}
                          onClick={clearBatchSelection}
                        >
                          清空选择
                        </button>
                      </div>
                      {batchResult ? (
                        <div className="dw-batch-result" role="status" aria-label="批量结果">
                          <p>{batchResultSummary(batchResult)}</p>
                          <ul>
                            {batchResult.results.map((result) => (
                              <li
                                key={result.document_id}
                                className={result.success ? 'is-ok' : 'is-fail'}
                              >
                                {batchResultLine(result, result.document_id)}
                              </li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                    </div>
                  )}
                  {todoLoading ? (
                    <div className="dw-empty">正在加载待办…</div>
                  ) : !todos || todos.items.length === 0 ? (
                    <div className="dw-empty">
                      <FileText size={22} aria-hidden="true" />
                      <p>当前筛选条件下没有需要你处理的单据。</p>
                    </div>
                  ) : (
                    <div className="dw-table-wrap">
                      <table className="dw-table">
                        <thead>
                          <tr>
                            <th>选择</th>
                            <th>单号</th>
                            <th>公司 / 账套</th>
                            <th>摘要 / 往来单位</th>
                            <th className="dw-amount">金额</th>
                            <th>状态</th>
                            <th>待办</th>
                            <th>操作</th>
                          </tr>
                        </thead>
                        <tbody>
                          {todos.items.map((item) => {
                            const reviewable = isBatchReviewable(item);
                            const checked = batchIds.includes(item.id);
                            const itemBook = item.book_id ?? '';
                            const lockedByOtherBook =
                              !!batchBookId && itemBook !== batchBookId && !checked;
                            return (
                              <tr
                                key={item.id}
                                className={
                                  selectedId === item.id && bookId === item.book_id
                                    ? 'is-selected'
                                    : undefined
                                }
                              >
                                <td data-label="选择">
                                  <input
                                    type="checkbox"
                                    aria-label={`选择 ${item.document_no}`}
                                    checked={checked}
                                    disabled={!reviewable || lockedByOtherBook}
                                    onChange={(event) =>
                                      toggleBatchItem(item, event.target.checked)
                                    }
                                  />
                                </td>
                                <td data-label="单号" className="dw-no">
                                  {item.document_no}
                                </td>
                                <td data-label="公司 / 账套">
                                  <strong>{item.company_name || '—'}</strong>
                                  <small>
                                    {item.book_name || ''}
                                    {item.period_status === 'closed' ? ' · 已关账' : ''}
                                  </small>
                                </td>
                                <td data-label="摘要">
                                  <strong>{item.summary}</strong>
                                  <small>{item.counterparty || '未填写往来单位'}</small>
                                </td>
                                <td data-label="金额" className="dw-amount">
                                  ¥{item.total_amount}
                                </td>
                                <td data-label="状态">
                                  <span
                                    className={`dw-status is-${documentStatusTone(item.status)}`}
                                  >
                                    {documentStatusLabel(item.status)}
                                  </span>
                                </td>
                                <td data-label="待办">
                                  {item.todo_kind_label ||
                                    (item.todo_kind === 'review' ? '待我复核' : '待我完善')}
                                </td>
                                <td data-label="操作">
                                  <button
                                    type="button"
                                    className="dw-row-button"
                                    onClick={() => selectTodo(item)}
                                  >
                                    {selectedId === item.id && bookId === item.book_id
                                      ? '查看中'
                                      : '查看'}
                                  </button>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                  <div className="dw-pager">
                    <button
                      type="button"
                      className="dw-button"
                      disabled={todoOffset === 0 || todoLoading}
                      onClick={() => {
                        setTodoOffset((value) => Math.max(0, value - PAGE_SIZE));
                        clearBatchSelection();
                      }}
                    >
                      <ChevronLeft size={15} aria-hidden="true" /> 上一页
                    </button>
                    <span>
                      {todoLoading
                        ? '正在读取'
                        : !todos
                          ? '未读取'
                          : todos.total
                            ? `${todoOffset + 1}–${Math.min(todoOffset + PAGE_SIZE, todos.total)} / ${todos.total}`
                            : '0 / 0'}
                    </span>
                    <button
                      type="button"
                      className="dw-button"
                      disabled={!todos?.has_more || todoLoading}
                      onClick={() => {
                        setTodoOffset((value) => value + PAGE_SIZE);
                        clearBatchSelection();
                      }}
                    >
                      下一页 <ChevronRight size={15} aria-hidden="true" />
                    </button>
                  </div>
                </>
              ) : listMode === 'reconcile' ? (
                <VoucherReconciliationPanel
                  session={session}
                  bookId={bookId}
                  documentType={typeFilter === 'all' ? '' : typeFilter}
                  revision={revision}
                  onOpenDocument={(item: DocumentVoucherReconciliationItem) => selectDocument(item)}
                />
              ) : (
                <>
                  {(voucherBatchIds.length > 0 || voucherBatchResult) && (
                    <div className="dw-batch dw-voucher-batch">
                      <div className="dw-batch-head">
                        <strong>批量凭证申请</strong>
                        <span>
                          当前账套已选 {selectedVoucherBatchItems.length} 张 · 仅从当前页“已批准 /
                          已红冲”单据中勾选
                        </span>
                      </div>
                      <p className="dw-hint">
                        批量仅逐张提交凭证申请或红冲申请，不自动复核或入账；服务端逐项校验权限、单据状态、版本与复核分离。失败项会列出原因（含重复行、状态已变化等），可单独或全部重试。
                      </p>
                      <div
                        className="dw-voucher-batch-kinds"
                        role="group"
                        aria-label="批量申请类型"
                      >
                        <button
                          type="button"
                          aria-pressed={voucherBatchKind === 'generation'}
                          className={
                            voucherBatchKind === 'generation' ? 'dw-chip is-active' : 'dw-chip'
                          }
                          onClick={() => {
                            setVoucherBatchKind('generation');
                            setVoucherBatchError('');
                          }}
                        >
                          批量类型：生成凭证
                        </button>
                        <button
                          type="button"
                          aria-pressed={voucherBatchKind === 'reversal'}
                          className={
                            voucherBatchKind === 'reversal' ? 'dw-chip is-active' : 'dw-chip'
                          }
                          onClick={() => {
                            setVoucherBatchKind('reversal');
                            setVoucherBatchError('');
                          }}
                        >
                          批量类型：红冲
                        </button>
                      </div>
                      {voucherBatchKind === 'reversal' ? (
                        <label className="dw-field">
                          <span>批量红冲原因（不少于 3 个字）</span>
                          <textarea
                            aria-label="批量红冲原因"
                            rows={2}
                            maxLength={1000}
                            value={voucherBatchReason}
                            placeholder="请说明整批红冲原因"
                            onChange={(event) => setVoucherBatchReason(event.target.value)}
                          />
                        </label>
                      ) : null}
                      {voucherBatchError ? (
                        <p className="dw-form-error" role="alert">
                          {voucherBatchError}
                        </p>
                      ) : null}
                      <div className="dw-actions">
                        <button
                          type="button"
                          className="dw-button dw-primary"
                          disabled={voucherBatchBusy || !selectedVoucherBatchItems.length}
                          onClick={() => void runVoucherBatch('generation')}
                        >
                          {voucherBatchBusy ? '正在提交…' : '批量申请生成凭证'}
                        </button>
                        <button
                          type="button"
                          className="dw-button"
                          disabled={voucherBatchBusy || !selectedVoucherBatchItems.length}
                          onClick={() => {
                            setVoucherBatchKind('reversal');
                            void runVoucherBatch('reversal');
                          }}
                        >
                          批量申请红冲
                        </button>
                        <button
                          type="button"
                          className="dw-button"
                          disabled={voucherBatchBusy || !voucherBatchIds.length}
                          onClick={clearVoucherBatchSelection}
                        >
                          清空选择
                        </button>
                      </div>
                      {voucherBatchResult ? (
                        <div className="dw-batch-result" role="status" aria-label="批量凭证结果">
                          <p>{voucherBatchSummary(voucherBatchResult)}</p>
                          <ul>
                            {voucherBatchResult.results.map((result, index) => (
                              <li
                                key={`${result.book_id ?? ''}:${result.document_id}:${index}`}
                                className={result.success ? 'is-ok' : 'is-fail'}
                              >
                                <span>{voucherBatchResultLine(result, result.document_id)}</span>
                                {!result.success ? (
                                  <button
                                    type="button"
                                    className="dw-row-button"
                                    disabled={voucherBatchBusy}
                                    onClick={() => void retryVoucherBatch([result])}
                                  >
                                    重试该项
                                  </button>
                                ) : null}
                              </li>
                            ))}
                          </ul>
                          {voucherBatchResult.failed > 0 ? (
                            <button
                              type="button"
                              className="dw-button"
                              disabled={voucherBatchBusy}
                              onClick={() =>
                                void retryVoucherBatch(
                                  voucherBatchResult.results.filter((result) => !result.success),
                                )
                              }
                            >
                              重试全部失败项
                            </button>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  )}
                  <div className="dw-list-head">
                    <div>
                      <strong>
                        {typeFilter === 'all' ? '全部单据' : documentTypeLabel(typeFilter)}
                      </strong>
                      <span className="dw-count">
                        {listLoading
                          ? '正在读取'
                          : !list
                            ? '未读取'
                            : `共 ${total} 张 · 第 ${page} / ${pageCount} 页`}
                      </span>
                    </div>
                    <span className="dw-hint">
                      {typeFilter === 'all' ? '按日期倒序' : documentTypeHint(typeFilter)}
                    </span>
                  </div>

                  {listLoading ? (
                    <div className="dw-empty">正在加载单据…</div>
                  ) : !bookId ? (
                    <div className="dw-empty">
                      <FileText size={22} aria-hidden="true" />
                      <p>当前没有可用账套。请先在“总账与凭证”中创建账套。</p>
                    </div>
                  ) : !list || list.items.length === 0 ? (
                    <div className="dw-empty">
                      <FileText size={22} aria-hidden="true" />
                      <p>这里还没有单据。点击右上角“新建单据”创建第一张草稿，单号会自动生成。</p>
                    </div>
                  ) : (
                    <div className="dw-table-wrap">
                      <table className="dw-table">
                        <thead>
                          <tr>
                            <th>选择</th>
                            <th>单号</th>
                            <th>类型</th>
                            <th>日期</th>
                            <th>摘要 / 往来单位</th>
                            <th className="dw-amount">金额</th>
                            <th>状态</th>
                            <th>操作</th>
                          </tr>
                        </thead>
                        <tbody>
                          {list.items.map((document) => (
                            <tr
                              key={document.id}
                              className={selectedId === document.id ? 'is-selected' : undefined}
                            >
                              <td data-label="选择">
                                <input
                                  type="checkbox"
                                  aria-label={`选择 ${document.document_no} 用于批量凭证申请`}
                                  checked={voucherBatchIds.includes(document.id)}
                                  disabled={
                                    document.status !== 'approved' && document.status !== 'reversed'
                                  }
                                  onChange={(event) =>
                                    toggleVoucherBatchItem(document.id, event.target.checked)
                                  }
                                />
                              </td>
                              <td data-label="单号" className="dw-no">
                                {document.document_no}
                              </td>
                              <td data-label="类型">
                                <span className="dw-type-badge">
                                  {documentTypeLabel(document.document_type)}
                                </span>
                              </td>
                              <td data-label="日期">{document.document_date}</td>
                              <td data-label="摘要">
                                <strong>{document.summary}</strong>
                                <small>{document.counterparty || '未填写往来单位'}</small>
                              </td>
                              <td data-label="金额" className="dw-amount">
                                {formatTaskAmount(document.total_amount)}
                              </td>
                              <td data-label="状态">
                                <span
                                  className={`dw-status is-${documentStatusTone(document.status)}`}
                                >
                                  {documentStatusLabel(document.status)}
                                </span>
                              </td>
                              <td data-label="操作">
                                <button
                                  type="button"
                                  className="dw-row-button"
                                  onClick={(event) => {
                                    opener.current = event.currentTarget;
                                    selectDocument(document);
                                  }}
                                >
                                  {selectedId === document.id ? '查看中' : '查看'}
                                </button>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}

                  <div className="dw-pager">
                    <button
                      type="button"
                      className="dw-button"
                      disabled={offset === 0 || listLoading}
                      onClick={() => changeListOffset(offset - PAGE_SIZE)}
                    >
                      <ChevronLeft size={15} aria-hidden="true" /> 上一页
                    </button>
                    <span>
                      {listLoading
                        ? '正在读取'
                        : !list
                          ? '未读取'
                          : total
                            ? `${offset + 1}–${Math.min(offset + PAGE_SIZE, total)} / ${total}`
                            : '0 / 0'}
                    </span>
                    <button
                      type="button"
                      className="dw-button"
                      disabled={!list?.has_more || listLoading}
                      onClick={() => changeListOffset(offset + PAGE_SIZE)}
                    >
                      下一页 <ChevronRight size={15} aria-hidden="true" />
                    </button>
                  </div>

                  <details className="dw-demo">
                    <summary>
                      <span>更多业务入口</span>
                      <small>共 {demoMenus.length} 项</small>
                    </summary>
                    <ul>
                      {demoMenus.map((item) => (
                        <li key={item.id}>
                          <button
                            type="button"
                            title={item.note}
                            onClick={() => pickDemoMenu(item)}
                          >
                            <span className="dw-demo-label">{item.label}</span>
                            <small>{item.hint}</small>
                            <em className={`dw-demo-state dw-demo-state-${item.state}`}>
                              {demoBusinessStateLabels[item.state]}
                            </em>
                          </button>
                        </li>
                      ))}
                    </ul>
                    {demoNotice ? (
                      <div className="dw-demo-empty" role="status">
                        <strong>
                          {demoNotice.label} · {demoBusinessStateLabels[demoNotice.state]}
                        </strong>
                        <p>{demoNotice.note}</p>
                        <div className="dw-demo-empty-actions">
                          {demoNotice.fallbackView && onNavigate ? (
                            <button
                              type="button"
                              className="dw-button"
                              onClick={() => {
                                const view = demoNotice.fallbackView;
                                setDemoNotice(null);
                                if (view) onNavigate(view);
                              }}
                            >
                              前往账套核对现有凭证
                            </button>
                          ) : null}
                          <button
                            type="button"
                            className="dw-button"
                            onClick={() => setDemoNotice(null)}
                          >
                            知道了
                          </button>
                        </div>
                      </div>
                    ) : null}
                  </details>
                </>
              )}
            </div>

            <aside className="dw-side" aria-label="单据详情与编辑">
              {editor ? (
                <form
                  className="dw-panel dw-editor"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void saveDraft();
                  }}
                >
                  <div className="dw-panel-head">
                    <div>
                      <p className="dw-eyebrow">
                        {editor.mode === 'create' ? '新建草稿' : '编辑草稿'}
                      </p>
                      <h2>
                        {editor.mode === 'create' ? '新建单据' : detail?.document_no || '编辑单据'}
                      </h2>
                    </div>
                    <button
                      type="button"
                      className="dw-icon-button"
                      aria-label="关闭编辑"
                      onClick={cancelEditor}
                    >
                      <X size={16} aria-hidden="true" />
                    </button>
                  </div>

                  <div className="dw-form-grid">
                    <label className="dw-field">
                      <span>单据类型</span>
                      <select
                        aria-label="单据类型"
                        value={draft.document_type}
                        disabled={editor.mode === 'edit'}
                        onChange={(event) => {
                          if (isDocumentType(event.target.value))
                            updateDraft({ document_type: event.target.value });
                        }}
                      >
                        {documentTypes.map((type) => (
                          <option key={type.id} value={type.id}>
                            {type.label}
                          </option>
                        ))}
                      </select>
                      <small>{documentTypeHint(draft.document_type)}</small>
                    </label>
                    <label className="dw-field">
                      <span>单据日期</span>
                      <input
                        aria-label="单据日期"
                        type="date"
                        value={draft.document_date}
                        onChange={(event) => updateDraft({ document_date: event.target.value })}
                      />
                      <small>单号月份按单据日期生成，提交后账期不可变更。</small>
                    </label>
                  </div>

                  <label className="dw-field">
                    <span>摘要</span>
                    <input
                      aria-label="单据摘要"
                      value={draft.summary}
                      maxLength={200}
                      placeholder="例如：2026-10 出租车运营收入确认"
                      onChange={(event) => updateDraft({ summary: event.target.value })}
                    />
                  </label>
                  <label className="dw-field">
                    <span>往来单位（选填）</span>
                    <input
                      aria-label="往来单位"
                      value={draft.counterparty}
                      maxLength={120}
                      placeholder="例如：宁波澄光精密科技有限公司"
                      onChange={(event) => updateDraft({ counterparty: event.target.value })}
                    />
                  </label>

                  <div className="dw-lines-head">
                    <span>单据行</span>
                    <button type="button" className="dw-button" onClick={addLine}>
                      <Plus size={14} aria-hidden="true" /> 添加行
                    </button>
                  </div>
                  <div className="dw-lines">
                    {draft.lines.map((line, index) => (
                      <div className="dw-line-row" key={index}>
                        <span className="dw-line-no">{String(index + 1).padStart(2, '0')}</span>
                        <input
                          aria-label={`第 ${index + 1} 行摘要`}
                          placeholder="行摘要"
                          value={line.summary}
                          maxLength={200}
                          onChange={(event) => updateLine(index, { summary: event.target.value })}
                        />
                        <select
                          aria-label={`第 ${index + 1} 行方向`}
                          value={line.direction}
                          onChange={(event) => {
                            if (isDocumentDirection(event.target.value)) {
                              updateLine(index, { direction: event.target.value });
                            }
                          }}
                        >
                          {documentDirections.map((direction) => (
                            <option key={direction} value={direction}>
                              {documentDirectionLabels[direction]}
                            </option>
                          ))}
                        </select>
                        <input
                          aria-label={`第 ${index + 1} 行科目代码`}
                          placeholder="科目代码"
                          value={line.account_code}
                          maxLength={40}
                          onChange={(event) =>
                            updateLine(index, { account_code: event.target.value })
                          }
                        />
                        <input
                          aria-label={`第 ${index + 1} 行金额`}
                          placeholder="金额"
                          inputMode="decimal"
                          value={line.amount}
                          onChange={(event) => updateLine(index, { amount: event.target.value })}
                        />
                        <button
                          type="button"
                          className="dw-icon-button"
                          aria-label={`删除第 ${index + 1} 行`}
                          disabled={draft.lines.length === 1}
                          onClick={() => removeLine(index)}
                        >
                          <Trash2 size={15} aria-hidden="true" />
                        </button>
                      </div>
                    ))}
                  </div>
                  <p className="dw-line-total">
                    借方：<strong>¥{centsToMoney(totals.debitCents)}</strong> · 贷方：
                    <strong>¥{centsToMoney(totals.creditCents)}</strong>
                    <span className={totals.balanced ? 'dw-balance is-balanced' : 'dw-balance'}>
                      {totals.balanced ? '借贷平衡' : '借贷未平（生成凭证前需配平）'}
                    </span>
                  </p>

                  {formError ? (
                    <p className="dw-form-error" role="alert">
                      {formError}
                    </p>
                  ) : null}

                  <div className="dw-form-actions">
                    <button type="submit" className="dw-button dw-primary" disabled={busy}>
                      {busy ? '正在保存…' : '保存草稿'}
                    </button>
                    <button
                      type="button"
                      className="dw-button"
                      onClick={cancelEditor}
                      disabled={busy}
                    >
                      取消
                    </button>
                  </div>
                </form>
              ) : detail && detail.id === selectedId ? (
                <div
                  className="dw-panel dw-detail"
                  tabIndex={-1}
                  ref={detailPanel}
                  aria-label="单据详情"
                  role="region"
                >
                  <div className="dw-panel-head">
                    <div>
                      <p className="dw-eyebrow">{documentTypeLabel(detail.document_type)}</p>
                      <h2 className="dw-no">{detail.document_no}</h2>
                    </div>
                    <span className={`dw-status is-${documentStatusTone(detail.status)}`}>
                      {documentStatusLabel(detail.status)}
                    </span>
                  </div>

                  <dl className="dw-meta">
                    <div>
                      <dt>单据日期</dt>
                      <dd>{detail.document_date}</dd>
                    </div>
                    <div>
                      <dt>账期</dt>
                      <dd>{detail.period}</dd>
                    </div>
                    <div>
                      <dt>版本</dt>
                      <dd>v{detail.version}</dd>
                    </div>
                    <div>
                      <dt>金额</dt>
                      <dd>¥{detail.total_amount}</dd>
                    </div>
                    <div className="dw-meta-wide">
                      <dt>摘要</dt>
                      <dd>{detail.summary}</dd>
                    </div>
                    <div className="dw-meta-wide">
                      <dt>往来单位</dt>
                      <dd>{detail.counterparty || '未填写'}</dd>
                    </div>
                  </dl>

                  <div className="dw-source" aria-label="原始来源">
                    <h3>原始来源</h3>
                    {detailSource ? (
                      <>
                        <p>
                          <span className="dw-type-badge">{detailSource.kind_label}</span>{' '}
                          {detailSource.source_ref || detailSource.record_id}
                        </p>
                        {detailSource.detail ? (
                          <p className="dw-hint">{detailSource.detail}</p>
                        ) : null}
                        <div className="dw-source-actions">
                          {detailSourceSection ? (
                            <button
                              type="button"
                              className="dw-link-button"
                              onClick={() => setRequestedSection(detailSourceSection)}
                            >
                              跳转到{ledgerSectionLabel(detailSourceSection)}
                            </button>
                          ) : null}
                          {detailSourceUrl ? (
                            <a
                              className="dw-link-button"
                              href={detailSourceUrl}
                              target="_blank"
                              rel="noreferrer"
                            >
                              打开来源系统记录
                            </a>
                          ) : null}
                        </div>
                      </>
                    ) : (
                      <p className="dw-hint">该单据未关联台账或外部来源记录。</p>
                    )}
                    <div className="dw-source-actions">
                      <button
                        type="button"
                        className="dw-link-button"
                        onClick={() =>
                          document
                            .getElementById('dw-attachments')
                            ?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
                        }
                      >
                        跳转到附件证据
                      </button>
                    </div>
                  </div>

                  <div className="dw-detail-lines">
                    <h3>单据行</h3>
                    <table>
                      <thead>
                        <tr>
                          <th>行</th>
                          <th>摘要</th>
                          <th>方向</th>
                          <th>科目</th>
                          <th className="dw-amount">金额</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(detail.lines ?? []).map((line, index) => (
                          <tr key={line.id ?? index}>
                            <td>{line.line_no ?? index + 1}</td>
                            <td>{line.summary}</td>
                            <td>{documentDirectionLabel(line.direction ?? 'debit')}</td>
                            <td>{line.account_code || '—'}</td>
                            <td className="dw-amount">¥{line.amount}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  <EvidenceAttachments
                    key={detail.id}
                    session={session}
                    bookId={bookId}
                    detail={detail}
                    canEdit={selectedBook?.permissions.edit === true}
                    onChanged={refreshAfterEvidence}
                  />

                  <div className="dw-exceptions" id="dw-exceptions">
                    <h3>异常记录</h3>
                    {(detail.exceptions ?? []).length ? (
                      <ul className="dw-exception-list">
                        {(detail.exceptions ?? []).map((record) => (
                          <li key={record.id}>
                            <span className="dw-type-badge">
                              {documentExceptionCategoryLabel(record.category)}
                            </span>{' '}
                            <strong>{record.reason}</strong>
                            <small>
                              {record.registered_by} · {formatDocumentTime(record.registered_at)}
                            </small>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="dw-hint">尚未登记异常原因。</p>
                    )}
                    {canRegisterException ? (
                      <div className="dw-exception-form">
                        <label className="dw-field">
                          <span>异常类别</span>
                          <select
                            aria-label="异常类别"
                            value={exceptionCategory}
                            onChange={(event) => {
                              if (isDocumentExceptionCategory(event.target.value)) {
                                setExceptionCategory(event.target.value);
                              }
                            }}
                          >
                            {documentExceptionCategories.map((category) => (
                              <option key={category.id} value={category.id}>
                                {category.label}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className="dw-field">
                          <span>异常原因（不少于 2 个字）</span>
                          <textarea
                            aria-label="异常原因"
                            rows={2}
                            maxLength={1000}
                            value={exceptionReason}
                            onChange={(event) => setExceptionReason(event.target.value)}
                          />
                        </label>
                        {exceptionError ? (
                          <p className="dw-form-error" role="alert">
                            {exceptionError}
                          </p>
                        ) : null}
                        {exceptionNotice ? (
                          <p className="dw-notice" role="status">
                            {exceptionNotice}
                          </p>
                        ) : null}
                        <button
                          type="button"
                          className="dw-button"
                          disabled={exceptionBusy}
                          onClick={() => void submitException()}
                        >
                          登记异常原因
                        </button>
                      </div>
                    ) : (
                      <p className="dw-hint">当前岗位没有登记异常原因的权限。</p>
                    )}
                  </div>

                  {detail.status === 'approved' ||
                  detail.status === 'reversed' ||
                  detail.vouchers?.generation ||
                  detail.vouchers?.reversal ? (
                    <div className="dw-vouchers">
                      <h3>凭证与红冲</h3>
                      {detail.status === 'approved' ? (
                        <p className="dw-voucher-hint">
                          已批准单据先由具备凭证制单岗位的会计申请正式凭证，再由另一位具备凭证复核岗位的会计复核并入账；已入账凭证只能红冲，不能修改。
                        </p>
                      ) : detail.status === 'reversed' ? (
                        <p className="dw-voucher-hint">单据已红冲，原凭证与红冲凭证均保留。</p>
                      ) : null}
                      {detail.vouchers?.generation ? (
                        <VoucherCard
                          view={detail.vouchers.generation}
                          originalVoucherLabel={generationVoucherLabel}
                          onOpenAccounting={onNavigate ? () => onNavigate('accounting') : undefined}
                        />
                      ) : null}
                      {detail.vouchers?.reversal ? (
                        <VoucherCard
                          view={detail.vouchers.reversal}
                          originalVoucherLabel={generationVoucherLabel}
                          onOpenAccounting={onNavigate ? () => onNavigate('accounting') : undefined}
                        />
                      ) : null}
                      {detail.status === 'approved' &&
                      !detail.vouchers?.generation &&
                      !detail.vouchers?.reversal ? (
                        <p className="dw-voucher-empty">
                          尚未生成凭证。请先由制单侧申请生成凭证，借贷不平衡或科目未配置时会在此提示原因。
                        </p>
                      ) : null}
                      {voucherPermissionBlocked ? (
                        <p className="dw-voucher-wait">
                          当前账号未获得相应单据凭证岗位，相关动作已隐藏；请联系账套管理者在“单据凭证岗位授权”中配置。
                        </p>
                      ) : null}
                      {voucherActions.reverse || canReviewGeneration || canReviewReversal ? (
                        <label className="dw-field">
                          <span>
                            {voucherActions.reverse
                              ? '红冲原因（必填，不少于 3 个字）'
                              : '凭证复核意见（选填，将写入复核留痕）'}
                          </span>
                          <textarea
                            aria-label="凭证复核意见或红冲原因"
                            rows={2}
                            value={voucherNote}
                            maxLength={1000}
                            placeholder={
                              voucherActions.reverse ? '请说明红冲原因' : '不填写时按“复核通过”留痕'
                            }
                            onChange={(event) => setVoucherNote(event.target.value)}
                          />
                        </label>
                      ) : null}
                      <div className="dw-actions">
                        {voucherActions.generate ? (
                          <button
                            type="button"
                            className="dw-button dw-primary"
                            onClick={() => void runVoucherAction('generate')}
                            disabled={busy}
                          >
                            <FileText size={14} aria-hidden="true" /> 申请生成凭证
                          </button>
                        ) : null}
                        {canReviewGeneration ? (
                          <button
                            type="button"
                            className="dw-button dw-approve"
                            onClick={() => void runVoucherAction('reviewGeneration')}
                            disabled={busy}
                          >
                            <CheckCheck size={14} aria-hidden="true" /> 复核并入账
                          </button>
                        ) : null}
                        {voucherActions.reviewGeneration && generationPreparedByMe ? (
                          <p className="dw-voucher-wait">
                            凭证申请由你提交，需由另一位有复核权限的会计复核并入账。
                          </p>
                        ) : null}
                        {voucherActions.reverse ? (
                          <button
                            type="button"
                            className="dw-button dw-danger"
                            onClick={() => void runVoucherAction('reverse')}
                            disabled={busy}
                          >
                            <Ban size={14} aria-hidden="true" /> 申请红冲
                          </button>
                        ) : null}
                        {canReviewReversal ? (
                          <button
                            type="button"
                            className="dw-button dw-approve"
                            onClick={() => void runVoucherAction('reviewReversal')}
                            disabled={busy}
                          >
                            <CheckCheck size={14} aria-hidden="true" /> 复核红冲并入账
                          </button>
                        ) : null}
                        {voucherActions.reviewReversal && reversalPreparedByMe ? (
                          <p className="dw-voucher-wait">
                            红冲申请由你提交，需由另一位有复核权限的会计复核并入账。
                          </p>
                        ) : null}
                      </div>
                      {voucherError ? (
                        <p className="dw-form-error" role="alert">
                          {voucherError}
                        </p>
                      ) : null}
                      {canWithdrawGeneration || canWithdrawReversal ? (
                        <div className="dw-voucher-withdraw" aria-label="撤回凭证申请">
                          <p className="dw-voucher-hint">
                            待复核的凭证申请由你提交，可在复核前撤回；撤回保留历史申请记录（次数递增），之后可重新申请。
                          </p>
                          <div className="dw-actions">
                            {canWithdrawGeneration ? (
                              <button
                                type="button"
                                className="dw-button"
                                disabled={busy}
                                onClick={() => {
                                  setVoucherWithdrawKind('generation');
                                  setVoucherWithdrawError('');
                                }}
                              >
                                <Undo2 size={14} aria-hidden="true" /> 撤回生成凭证申请
                              </button>
                            ) : null}
                            {canWithdrawReversal ? (
                              <button
                                type="button"
                                className="dw-button"
                                disabled={busy}
                                onClick={() => {
                                  setVoucherWithdrawKind('reversal');
                                  setVoucherWithdrawError('');
                                }}
                              >
                                <Undo2 size={14} aria-hidden="true" /> 撤回红冲申请
                              </button>
                            ) : null}
                          </div>
                          {voucherWithdrawKind &&
                          ((voucherWithdrawKind === 'generation' && canWithdrawGeneration) ||
                            (voucherWithdrawKind === 'reversal' && canWithdrawReversal)) ? (
                            <div className="dw-voucher-withdraw-form">
                              <label className="dw-field">
                                <span>
                                  {voucherWithdrawKind === 'generation'
                                    ? '撤回生成凭证申请原因（不少于 3 个字）'
                                    : '撤回红冲申请原因（不少于 3 个字）'}
                                </span>
                                <textarea
                                  aria-label="撤回申请原因"
                                  rows={2}
                                  maxLength={1000}
                                  value={voucherWithdrawReason}
                                  placeholder="请说明撤回原因，将记录在单据事件中"
                                  onChange={(event) => setVoucherWithdrawReason(event.target.value)}
                                />
                              </label>
                              <div className="dw-actions">
                                <button
                                  type="button"
                                  className="dw-button dw-danger"
                                  disabled={busy}
                                  onClick={() => void withdrawVoucherRequest(voucherWithdrawKind)}
                                >
                                  确认撤回
                                </button>
                                <button
                                  type="button"
                                  className="dw-button"
                                  disabled={busy}
                                  onClick={() => {
                                    setVoucherWithdrawKind(null);
                                    setVoucherWithdrawReason('');
                                    setVoucherWithdrawError('');
                                  }}
                                >
                                  取消
                                </button>
                              </div>
                            </div>
                          ) : null}
                          {voucherWithdrawError ? (
                            <p className="dw-form-error" role="alert">
                              {voucherWithdrawError}
                            </p>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  ) : null}

                  <div className="dw-actions">
                    {detail.status === 'draft' ? (
                      <button
                        type="button"
                        className="dw-button"
                        onClick={startEdit}
                        disabled={busy}
                      >
                        <Pencil size={14} aria-hidden="true" /> 编辑草稿
                      </button>
                    ) : null}
                    {actions.submit ? (
                      <button
                        type="button"
                        className="dw-button dw-primary"
                        onClick={() => void runAction('submit')}
                        disabled={busy}
                      >
                        <Send size={14} aria-hidden="true" /> 提交复核
                      </button>
                    ) : null}
                    {actions.approve ? (
                      <button
                        type="button"
                        className="dw-button dw-approve"
                        onClick={() => void runAction('approve')}
                        disabled={busy}
                      >
                        <CheckCheck size={14} aria-hidden="true" /> 复核批准
                      </button>
                    ) : null}
                    {actions.reject ? (
                      <button
                        type="button"
                        className="dw-button"
                        onClick={() => void runAction('reject')}
                        disabled={busy}
                      >
                        <Ban size={14} aria-hidden="true" /> 驳回
                      </button>
                    ) : null}
                    {actions.cancel ? (
                      <button
                        type="button"
                        className="dw-button dw-danger"
                        onClick={() => void runAction('cancel')}
                        disabled={busy}
                      >
                        <Ban size={14} aria-hidden="true" /> 作废
                      </button>
                    ) : null}
                  </div>
                  {actions.approve || actions.reject || actions.cancel ? (
                    <label className="dw-field">
                      <span>
                        {actions.approve
                          ? '复核意见 / 作废原因'
                          : actions.reject
                            ? '驳回意见（必填）'
                            : '作废原因（必填）'}
                      </span>
                      <textarea
                        aria-label="复核意见或作废原因"
                        rows={2}
                        value={actionNote}
                        maxLength={1000}
                        placeholder={
                          actions.approve
                            ? '批准可不填；驳回需填写不少于 2 个字的意见'
                            : '请说明原因，将写入单据事件留痕'
                        }
                        onChange={(event) => setActionNote(event.target.value)}
                      />
                    </label>
                  ) : null}
                  {actionError ? (
                    <p className="dw-form-error" role="alert">
                      {actionError}
                    </p>
                  ) : null}
                  {detail.review_note ? (
                    <p className="dw-note">复核意见：{detail.review_note}</p>
                  ) : null}
                  {detail.cancel_reason ? (
                    <p className="dw-note">作废原因：{detail.cancel_reason}</p>
                  ) : null}

                  <div className="dw-events">
                    <h3>流转记录</h3>
                    <ol>
                      {(detail.events ?? []).map((event) => (
                        <li key={event.id}>
                          <div>
                            <strong>
                              {event.action_label || documentActionLabel(event.action)}
                            </strong>
                            <time>{formatDocumentTime(event.created_at)}</time>
                          </div>
                          <small>
                            {event.from_status || '—'} → {event.to_status || '—'} · 操作人{' '}
                            <span title={event.actor_id}>{shortActorLabel(event.actor_id)}</span>
                            {event.note ? ` · ${event.note}` : ''}
                          </small>
                        </li>
                      ))}
                    </ol>
                  </div>
                </div>
              ) : (
                <div className="dw-panel dw-panel-empty">
                  {detailLoading ? (
                    <p>正在加载单据…</p>
                  ) : selectedId && actionError ? (
                    <>
                      <CircleAlert size={24} aria-hidden="true" />
                      <h2>单据详情加载失败</h2>
                      <p className="dw-form-error" role="alert">
                        {actionError}
                      </p>
                      <p className="dw-hint">
                        请检查网络或权限后重试；若单据不属于当前账套，请切换账套或联系账套管理者。
                      </p>
                      <button
                        type="button"
                        className="dw-button"
                        onClick={() => {
                          setActionError('');
                          setDetailRevision((value) => value + 1);
                        }}
                      >
                        重试加载
                      </button>
                    </>
                  ) : (
                    <>
                      <FileText size={24} aria-hidden="true" />
                      <h2>选择一张单据</h2>
                      <p>
                        在左侧列表选择单据查看行、流转记录，并执行提交复核、批准、驳回、作废、生成凭证或红冲。也可以点击“新建单据”创建草稿。
                      </p>
                      <p className="dw-hint">当前办理人：{text(session.user_name)}</p>
                    </>
                  )}
                </div>
              )}
            </aside>
          </div>
        </>
      ) : section === 'exceptions' || section === 'metrics' ? (
        <ExceptionPoolWorkbench
          section={section}
          session={session}
          books={books}
          bookId={bookId}
          onBookChange={changeBook}
          onOpenDocument={(documentId, fleet) => {
            if (fleet) {
              setFleetJump({ book: bookId, id: documentId });
              setRequestedSection('arrears');
              return;
            }
            setEditor(null);
            setActionNote('');
            setVoucherNote('');
            setVoucherError('');
            setActionError('');
            setFormError('');
            setNotice('');
            setSelectedId(documentId);
            setRequestedSection('documents');
          }}
        />
      ) : section === 'connectors' ? (
        <ConnectorsWorkbench
          session={session}
          books={books}
          bookId={bookId}
          onBookChange={changeBook}
        />
      ) : section === 'automation' ? (
        <AutomationWorkbench
          session={session}
          books={books}
          bookId={bookId}
          onBookChange={changeBook}
        />
      ) : section === 'tplus' ? (
        <TplusWorkbench session={session} books={books} bookId={bookId} onBookChange={changeBook} />
      ) : section === 'tax' ? (
        <TaxWorkbench session={session} books={books} bookId={bookId} onBookChange={changeBook} />
      ) : section === 'analytics' ? (
        <AnalyticsWorkbench
          session={session}
          books={books}
          bookId={bookId}
          onBookChange={changeBook}
        />
      ) : section === 'stamp-duty' ? (
        <StampDutyWorkbench
          session={session}
          books={books}
          bookId={bookId}
          onBookChange={changeBook}
        />
      ) : section === 'payroll' ? (
        <PayrollWorkbench
          session={session}
          books={books}
          bookId={bookId}
          onBookChange={changeBook}
        />
      ) : section === 'agent-eval' ? (
        <AgentEvaluationWorkbench
          session={session}
          books={books}
          bookId={bookId}
          onBookChange={changeBook}
        />
      ) : (
        <LedgersWorkbench
          initialArrearsId={fleetJump?.book === bookId ? fleetJump.id : undefined}
          section={section}
          session={session}
          books={books}
          bookId={bookId}
          onBookChange={changeBook}
          onOpenDocument={(documentId) => {
            setEditor(null);
            setActionNote('');
            setVoucherNote('');
            setVoucherError('');
            setActionError('');
            setFormError('');
            setNotice('');
            setSelectedId(documentId);
            setRequestedSection('documents');
          }}
        />
      )}
    </section>
  );
}
