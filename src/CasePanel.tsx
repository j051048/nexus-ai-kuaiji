import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowDownToLine,
  CheckCircle2,
  LoaderCircle,
  Paperclip,
  RefreshCw,
  Send,
  X,
} from 'lucide-react';
import { api, apiBlob, errorMessage } from './api';
import { attachmentForm, prepareDirectUpload } from './upload-client';
import type { Session } from './types';
import { directUploadLimitLabel, directUploadSizeError } from './transport-limits';
import {
  caseQuery,
  caseNextOperation,
  caseAssignee,
  type CaseOperation,
  caseCanClose,
  caseMissingFields,
  caseReasonError,
  caseStateLabels,
} from './case-types';
import type { CaseTask } from './case-types';
import { PoolSourceLink } from './PoolItemLink';
import { QuickPhraseChips } from './QuickPhraseChips';
import './cases.css';

const CASE_QUICK_PHRASES: Partial<Record<CaseOperation, readonly string[]>> = {
  assign: ['请补充驾驶员代付依据', '请补充清晰原件及费用用途', '请核对流水与单据金额差异'],
  respond: ['已补充清晰票据原件及业务说明，请核验', '已按要求补齐缺失字段与佐证材料'],
  accept: ['已核对补充原件与字段，接受本次补件', '补件资料齐全清晰，进入后续账务核对'],
  close: ['异常已核实处理完毕，具备继续复核条件', '已核对补件与账务调整结果，关闭本任务'],
};

const labelDate = (value: string) =>
  new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false });
const actionLabels: Record<string, string> = {
  create: '创建请求',
  assign: '指派责任人',
  comment: '处理记录',
  respond: '提交补件',
  'review-response': '核验补件',
  close: '关闭任务',
  upload: '上传补件原件',
};

export function CasePanel({
  session,
  caseId,
  companyId = '',
  bookId = '',
  period = '',
  onChanged,
  onClose,
  onOpenDraft,
  fromPool = false,
}: {
  session: Session;
  caseId: string;
  companyId?: string;
  bookId?: string;
  period?: string;
  fromPool?: boolean;
  onOpenDraft?: (book: string, draft: string) => void;
  onChanged?: () => void;
  onClose?: () => void;
}) {
  const [task, setTask] = useState<CaseTask | null>(null);
  const draftTarget =
    task?.permissions.manage && task.book_id && task.draft_id
      ? { book_id: task.book_id, draft_id: task.draft_id }
      : task?.draft_target;
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [reason, setReason] = useState('');
  const [operation, setOperation] = useState<CaseOperation>('comment');
  const [audience, setAudience] = useState<'internal' | 'requester'>('internal');
  const [fields, setFields] = useState<Record<string, string>>({});
  const [assignees, setAssignees] = useState<{ user_id: string; name: string }[]>([]);
  const [assignee, setAssignee] = useState('');
  const [due, setDue] = useState('');
  const [priority, setPriority] = useState<'normal' | 'high' | 'urgent'>('normal');
  const [file, setFile] = useState<File | null>(null);
  const [supersedes, setSupersedes] = useState<string[]>([]);
  const epoch = useRef(0);
  const lock = useRef(false);
  const scope = caseQuery(companyId, bookId, period);
  const suffix = scope ? '?' + scope : '';
  const target = `${session.scope_key}:${caseId}:${scope}`;
  const actions = useRef<AbortController | null>(null);
  const currentTarget = useRef(target);
  currentTarget.current = target;
  const keys = useRef(new Map<string, string>());
  const load = useCallback(
    async (signal?: AbortSignal) => {
      const request = ++epoch.current;
      setLoading(true);
      try {
        const value = await api<CaseTask>(
          `/cases/${encodeURIComponent(caseId)}${suffix}`,
          session,
          {
            signal,
          },
        );
        if (signal?.aborted || request !== epoch.current) return;
        if (
          value.id !== caseId ||
          (companyId && value.company_id !== companyId) ||
          (period && value.period !== period) ||
          (bookId &&
            (value.book_id || value.draft_target?.book_id) &&
            (value.book_id || value.draft_target?.book_id) !== bookId)
        ) {
          setTask(null);
          setError('任务与当前单位、账套或月份不符，请重新选择');
          return;
        }
        setTask(value);
        setError('');
        setDue(value.due_on ?? '');
        setPriority(value.priority);
        setOperation(caseNextOperation(value));
        setAssignee('');
        setAudience('internal');
        setReason('');
        setSupersedes([]);
        if (value.permissions.manage) {
          const choices = await api<{ assignees: { user_id: string; name: string }[] }>(
            `/cases/${encodeURIComponent(caseId)}/assignees${suffix}`,
            session,
            { signal },
          );
          if (!signal?.aborted && request === epoch.current) {
            setAssignees(choices.assignees);
            setAssignee(caseAssignee(value.assignee_id, choices.assignees));
          }
        }
      } catch (failure) {
        if (!signal?.aborted && request === epoch.current) {
          setTask(null);
          setAssignees([]);
          setError(errorMessage(failure));
        }
      } finally {
        if (!signal?.aborted && request === epoch.current) setLoading(false);
      }
    },
    [session, caseId, companyId, bookId, period, suffix],
  );
  useEffect(() => {
    const controller = new AbortController();
    currentTarget.current = target;
    actions.current = controller;
    setTask(null);
    setFields({});
    setFile(null);
    setSupersedes([]);
    setReason('');
    setNotice('');
    setAssignees([]);
    setOperation('comment');
    keys.current.clear();
    void load(controller.signal);
    return () => {
      epoch.current += 1;
      currentTarget.current = '';
      controller.abort();
    };
  }, [target, load]);
  function commandKey(signature: string) {
    let key = keys.current.get(signature);
    if (!key) {
      key = crypto.randomUUID();
      keys.current.set(signature, key);
    }
    return key;
  }
  async function execute(operation: CaseOperation) {
    if (!task || lock.current || operation === 'verify') return;
    const problem = caseReasonError(reason);
    if (problem) {
      setError(problem);
      return;
    }
    if (operation === 'respond' && caseMissingFields(task, fields).length) {
      setError(`请补齐：${caseMissingFields(task, fields).join('、')}`);
      return;
    }
    if (operation === 'assign' && !assignee) {
      setError('请选择当前有权限的责任人');
      return;
    }
    const started = target;
    const signature = JSON.stringify({
      target,
      operation,
      version: task.version,
      reason: reason.trim(),
      assignee,
      due,
      priority,
      audience,
      fields,
      supersedes,
    });
    const body = {
      expected_version: task.version,
      idempotency_key: commandKey(signature),
      reason: reason.trim(),
      ...(operation === 'assign' ? { assignee_id: assignee, due_on: due || null, priority } : {}),
      ...(operation === 'comment' ? { audience } : {}),
      ...(operation === 'respond' ? { fields } : {}),
      ...(['accept', 'return'].includes(operation)
        ? {
            decision: operation === 'accept' ? 'accept' : 'return',
            supersedes_attachment_ids: operation === 'accept' ? supersedes : [],
          }
        : {}),
    };
    const route =
      operation === 'comment'
        ? 'comments'
        : ['accept', 'return'].includes(operation)
          ? 'review-response'
          : operation;
    lock.current = true;
    setBusy(true);
    setError('');
    try {
      const result = await api<CaseTask>(
        `/cases/${encodeURIComponent(task.id)}/${route}${suffix}`,
        session,
        { method: 'POST', body, signal: actions.current?.signal },
      );
      if (started !== currentTarget.current) return;
      keys.current.delete(signature);
      setTask(result);
      setReason('');
      setFields({});
      setFile(null);
      setSupersedes([]);
      setOperation(caseNextOperation(result));
      setAudience('internal');
      setAssignee(caseAssignee(result.assignee_id, assignees));
      setNotice(
        operation === 'accept'
          ? '补件已接受，原始审批记录保持不变。请重新识别追加票据并核对异常，处理完毕后关闭任务。'
          : operation === 'close'
            ? '任务已关闭，凭证仍需通过财务校验和会计复核。'
            : operation === 'assign'
              ? '已指派，等待责任人处理。'
              : '处理记录已保存。',
      );
      onChanged?.();
    } catch (failure) {
      if (started === currentTarget.current) setError(errorMessage(failure));
    } finally {
      lock.current = false;
      if (started === currentTarget.current) setBusy(false);
    }
  }
  async function upload() {
    if (!task || !file || lock.current) return;
    const invalidSize = directUploadSizeError(file.size);
    if (invalidSize) {
      setError(invalidSize);
      return;
    }
    const started = target;
    const signature = `${target}:upload:${task.version}:${file.name}:${file.size}:${file.lastModified}`;
    const query = new URLSearchParams({
      expected_version: String(task.version),
      idempotency_key: commandKey(signature),
    });
    lock.current = true;
    setBusy(true);
    setError('');
    try {
      const direct = await prepareDirectUpload(
        session,
        file,
        'case_attachment',
        actions.current?.signal,
      );
      if (started !== currentTarget.current || actions.current?.signal.aborted) return;
      const body = attachmentForm(file, direct);
      const result = await api<CaseTask>(
        `/cases/${encodeURIComponent(task.id)}/attachments?${query}${scope ? '&' + scope : ''}`,
        session,
        { method: 'POST', body, signal: actions.current?.signal },
      );
      if (started !== currentTarget.current) return;
      setTask(result);
      setFile(null);
      keys.current.delete(signature);
      setNotice('原件已上传，请填写补件字段与说明后提交核验。');
      onChanged?.();
    } catch (failure) {
      if (started === currentTarget.current) setError(errorMessage(failure));
    } finally {
      lock.current = false;
      if (started === currentTarget.current) setBusy(false);
    }
  }
  async function download(id: string, filename: string) {
    const started = target;
    setError('');
    try {
      const blob = await apiBlob(`/cases/attachments/${encodeURIComponent(id)}/content`, session);
      if (started !== currentTarget.current) return;
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (failure) {
      if (started === currentTarget.current) setError(errorMessage(failure));
    }
  }
  return (
    <section
      className="panel case-detail"
      aria-label="异常与补件详情"
      data-work-book={task?.book_id || draftTarget?.book_id || undefined}
      data-work-source="exception"
      data-work-complexity="exception"
      data-work-activity="supplement"
      data-work-busy={busy || loading}
    >
      <div className="panel-heading">
        <div>
          <p className="case-kicker">异常处理记录</p>
          <h2>{task?.title ?? '读取任务详情'}</h2>
        </div>
        <div className="case-actions">
          <button
            className="text-button"
            disabled={busy || loading || !!reason || !!file}
            onClick={() => void load()}
          >
            <RefreshCw size={14} />
            刷新详情
          </button>
          {onClose && (
            <button
              className="icon-button"
              aria-label="关闭异常详情"
              disabled={busy}
              onClick={onClose}
            >
              <X size={16} />
            </button>
          )}
        </div>
      </div>
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="form-success" role="status">
          {notice}
        </p>
      )}
      {loading ? (
        <div className="loading-block">
          <LoaderCircle size={16} className="spinner" />
          正在读取当前授权的处理记录…
        </div>
      ) : (
        task && (
          <>
            <div className="case-summary">
              <span className={`badge ${task.state === 'closed' ? 'approved' : 'exception'}`}>
                {caseStateLabels[task.state]}
              </span>
              <strong>{task.company_name}</strong>
              <span>
                期限 {task.due_on ?? '未设定'}
                {task.overdue ? ' · 已逾期' : ''}
              </span>
              <span>版本 {task.version}</span>
              {draftTarget && onOpenDraft && (
                <button
                  type="button"
                  className="text-button"
                  disabled={busy || !!reason.trim()}
                  onClick={() => onOpenDraft(draftTarget.book_id, draftTarget.draft_id)}
                >
                  查看原凭证草稿
                </button>
              )}
              {!fromPool && task.kind === 'exception' && task.permissions.manage && (
                <PoolSourceLink
                  session={session}
                  companyId={task.company_id}
                  kind="case"
                  sourceId={task.id}
                />
              )}
            </div>
            <blockquote className="case-request">{task.request_reason}</blockquote>
            {task.source_summary && (
              <p className="field-help">
                {task.source_summary.date} · {task.source_summary.description} ·{' '}
                {task.source_summary.counterparty} ·{' '}
                {task.source_summary.direction === 'expense' ? '支出' : '收入'}{' '}
                {task.source_summary.amount} 元
              </p>
            )}
            {task.kind === 'supplement' && (
              <p className="field-help">
                补件作为新的证据保留，不替换已批准事项。金额、日期等业务事实如有错误，请由财务确认更正路径。
              </p>
            )}
            {!!task.required_fields.length && (
              <div className="case-requirements">
                <strong>需要补充的字段</strong>
                {task.required_fields.map((field) => (
                  <span key={field}>{field}</span>
                ))}
                {!!task.attachment_required && (
                  <span>
                    <Paperclip size={12} />
                    须上传原件
                  </span>
                )}
              </div>
            )}
            {!!task.responses?.length && (
              <div className="case-responses">
                <h3>补件响应</h3>
                {task.responses.map((response) => (
                  <article key={response.id}>
                    <div>
                      <strong>
                        {
                          {
                            draft: '待提交补件',
                            submitted: '已提交补件',
                            accepted: '已接受补件',
                            returned: '已退回补件',
                          }[response.state]
                        }
                      </strong>
                      <small>{labelDate(response.created_at)}</small>
                    </div>
                    {response.message && <p>{response.message}</p>}
                    {Object.entries(response.fields).map(([field, value]) => (
                      <dl key={field}>
                        <dt>{field}</dt>
                        <dd>{value}</dd>
                      </dl>
                    ))}
                    {response.attachments.map((attachment) => (
                      <button
                        key={attachment.id}
                        className="text-button"
                        onClick={() => void download(attachment.id, attachment.filename)}
                      >
                        <ArrowDownToLine size={13} />
                        {attachment.filename} · {(attachment.size_bytes / 1024).toFixed(0)} KB
                      </button>
                    ))}
                    {response.review_reason && (
                      <p className="field-help">核验依据：{response.review_reason}</p>
                    )}
                  </article>
                ))}
              </div>
            )}
            {task.permissions.upload && (
              <div className="case-upload">
                <label>
                  补件原件
                  <input
                    aria-label="补件原件"
                    type="file"
                    accept=".pdf,.png,.jpg,.jpeg,.webp"
                    disabled={busy}
                    onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                  />
                </label>
                <button
                  className="button secondary small"
                  disabled={busy || !file}
                  onClick={() => void upload()}
                >
                  <Paperclip size={14} />
                  上传补件原件
                </button>
                <small>单个附件最多 {directUploadLimitLabel()}；本次补件最多 10 件。</small>
              </div>
            )}
            {(task.permissions.manage || task.permissions.respond) && (
              <div className="case-command">
                {task.permissions.manage && (
                  <p>
                    原始数据有误，请经办人回原系统更正后重新导入。缺附件或说明时退回补件，写明缺少的材料。例外事项须在原单另行申请审批。
                  </p>
                )}
                <label>
                  处理操作
                  <select
                    aria-label="异常处理操作"
                    value={operation}
                    disabled={busy}
                    onChange={(event) => {
                      setOperation(event.target.value as CaseOperation);
                      // 内部备注、对外说明和复核意见的可见范围不同。
                      setReason('');
                      setSupersedes([]);
                      setAudience('internal');
                    }}
                  >
                    {task.permissions.manage && (
                      <>
                        <option value="comment">记录处理依据</option>
                        {task.state !== 'closed' && (
                          <option value="assign">指派责任人及期限</option>
                        )}
                        {task.state === 'response_submitted' &&
                          (caseNextOperation(task) === 'verify' ? (
                            <option value="verify">核验本次补件</option>
                          ) : (
                            <>
                              <option value="accept">接受补件 · 继续核对</option>
                              <option value="return">退回补件</option>
                            </>
                          ))}
                        {caseCanClose(task) && <option value="close">关闭已处理任务</option>}
                      </>
                    )}
                    {task.permissions.respond && <option value="respond">提交补件核验</option>}
                  </select>
                </label>
                {operation === 'assign' && task.permissions.manage && (
                  <div className="case-assignment">
                    <label>
                      当前有权限的责任人
                      <select
                        aria-label="异常责任人"
                        value={assignee}
                        disabled={busy}
                        onChange={(event) => setAssignee(event.target.value)}
                      >
                        <option value="">请选择责任人</option>
                        {assignees.map((user) => (
                          <option key={user.user_id} value={user.user_id}>
                            {user.name}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      完成期限
                      <input
                        aria-label="异常完成期限"
                        type="date"
                        value={due}
                        disabled={busy}
                        onChange={(event) => setDue(event.target.value)}
                      />
                    </label>
                    <label>
                      优先级
                      <select
                        value={priority}
                        disabled={busy}
                        onChange={(event) => setPriority(event.target.value as typeof priority)}
                      >
                        <option value="normal">普通</option>
                        <option value="high">优先</option>
                        <option value="urgent">紧急</option>
                      </select>
                    </label>
                  </div>
                )}
                {(operation === 'respond' ||
                  (task.permissions.respond && !task.permissions.manage)) &&
                  task.required_fields.map((field) => (
                    <label key={field}>
                      {field}
                      <input
                        aria-label={`补件字段 ${field}`}
                        maxLength={2000}
                        value={fields[field] ?? ''}
                        disabled={busy}
                        onChange={(event) =>
                          setFields((current) => ({ ...current, [field]: event.target.value }))
                        }
                      />
                    </label>
                  ))}
                {operation === 'comment' && task.permissions.manage && (
                  <label>
                    记录可见范围
                    <select
                      aria-label="处理记录可见范围"
                      value={audience}
                      disabled={busy}
                      onChange={(event) => {
                        setAudience(event.target.value as typeof audience);
                        setReason('');
                      }}
                    >
                      <option value="internal">仅财务与授权会计</option>
                      {(task.kind === 'supplement' || !task.event_id) && (
                        <option value="requester">同时对补件申请人或资料收集人可见</option>
                      )}
                    </select>
                  </label>
                )}
                {operation === 'accept' && !!task.replacement_choices?.length && (
                  <div className="case-requirements">
                    <strong>新文件是否替代旧原件</strong>
                    <p className="field-help">
                      仅在同一票据补清晰扫描件时勾选。新增合同或不同票据应保留原件；旧文件始终保留追溯记录。
                    </p>
                    {task.replacement_choices.map((attachment) => (
                      <label className="case-checkbox" key={attachment.id}>
                        <input
                          type="checkbox"
                          disabled={busy}
                          checked={supersedes.includes(attachment.id)}
                          onChange={(event) =>
                            setSupersedes((current) =>
                              event.target.checked
                                ? [...current, attachment.id]
                                : current.filter((id) => id !== attachment.id),
                            )
                          }
                        />
                        替代 {attachment.filename}
                      </label>
                    ))}
                  </div>
                )}
                <label>
                  {operation === 'respond'
                    ? '补件说明'
                    : operation === 'assign' && !task.event_id
                      ? '补件要求（责任人可见，请勿填写内部意见）'
                      : operation === 'verify'
                        ? '核验意见（退回时写明需补内容，责任人可见）'
                        : operation === 'close'
                          ? '关闭依据（关闭任务后仍须独立复核凭证）'
                          : '处理依据'}
                  <textarea
                    aria-label="异常处理依据"
                    value={reason}
                    rows={3}
                    maxLength={2000}
                    disabled={busy}
                    onChange={(event) => setReason(event.target.value)}
                    placeholder="记录已核对的事实、补件说明或处理结果"
                  />
                </label>
                {CASE_QUICK_PHRASES[operation] && (
                  <QuickPhraseChips
                    label="常用处理说明"
                    phrases={CASE_QUICK_PHRASES[operation]}
                    value={reason}
                    disabled={busy}
                    onSelect={setReason}
                  />
                )}
                {operation === 'verify' && (
                  <button
                    type="button"
                    className="button secondary"
                    disabled={busy || !!caseReasonError(reason)}
                    onClick={() => void execute('return')}
                  >
                    退回补件
                  </button>
                )}
                <button
                  type="button"
                  className="button secondary"
                  disabled={
                    busy || !!caseReasonError(reason) || (operation === 'assign' && !assignee)
                  }
                  onClick={() => void execute(operation === 'verify' ? 'accept' : operation)}
                >
                  {busy ? (
                    <LoaderCircle size={14} className="spinner" />
                  ) : operation === 'close' ? (
                    <CheckCircle2 size={14} />
                  ) : (
                    <Send size={14} />
                  )}
                  {
                    {
                      verify: '接受补件并更新证据版本',
                      accept: '接受补件并更新证据版本',
                      respond: '提交补件核验',
                      assign: '确认指派',
                      close: '确认关闭任务',
                      return: '退回补件',
                      comment: '保存处理记录',
                    }[operation]
                  }
                </button>
              </div>
            )}
            <div className="case-history">
              <h3>处理时间线</h3>
              {task.history?.map((item, index) => (
                <article key={`${item.case_version}:${index}`}>
                  <div>
                    <strong>{actionLabels[item.action] ?? '处理记录'}</strong>
                    <small>
                      {labelDate(item.created_at)} · v{item.case_version}
                      {item.audience === 'internal' ? ' · 内部' : ''}
                    </small>
                  </div>
                  <p>{item.reason}</p>
                </article>
              ))}
            </div>
          </>
        )
      )}
    </section>
  );
}
