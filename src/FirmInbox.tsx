import { useEffect, useRef, useState } from 'react';
import { DeliveryFollowupPanel } from './DeliveryFollowupPanel';
import type { MonthlyDestination } from './monthly-workbench-types';
import type { InboxProgress } from './workspace-progress';
import { useMonthlyData } from './useMonthlyData';
import {
  firmTaskTarget,
  parseFirmInbox,
  updateFirmSelection,
  type FirmItem as Item,
  type Bucket,
} from './firm-inbox-contract';
import type { WorkspaceProfile, WorkspaceTask } from './workspace-types';
import { formatTaskAmount } from './workspace-types';
import { taskPresentation, taskTitle } from './task-presentation';
import { continueTaskRow, nextTaskKeyAfter } from './task-queue-nav';
import { useTaskQueueKeys } from './useTaskQueueKeys';
import { ArrowRight, Bell, CheckCircle2, RefreshCw, UserRoundCheck } from 'lucide-react';
import { api, ApiError, errorMessage } from './api';
import { taskOpenErrorMessage, taskStale } from './task-availability';
import {
  TaskUnavailableDialog,
  type TaskUnavailableReason,
  type TaskUnavailableTask,
} from './TaskUnavailableDialog';
import {
  followupRows,
  followupSummary,
  validateFollowupFeed,
  acceptFollowup,
  type DeliveryFollowup,
  type FollowupState,
  type DeliveryFollowupFeed,
} from './delivery-followups';
import { Spinner } from './AppPrimitives';
import type { Session } from './types';
import './firm-inbox.css';

const labels: Record<Bucket, string> = {
  all: '全部',
  today: '今天',
  overdue: '逾期',
  blocked: '阻塞',
  review: '待复核',
  failed: '后台失败',
};

export function FirmInbox({
  session,
  profile = null,
  onOpen,
  onOpenMonthly,
  locked = false,
  initialProgress,
  onProgress,
  revision: externalRevision = 0,
  onBusyChange,
  onDirtyChange,
}: {
  session: Session;
  profile?: WorkspaceProfile | null;
  onOpen?: (task: WorkspaceTask) => void;
  onOpenMonthly?: (target: MonthlyDestination) => void;
  locked?: boolean;
  initialProgress?: InboxProgress;
  onProgress?: (value: InboxProgress) => void;
  revision?: number;
  onBusyChange?: (busy: boolean) => void;
  onDirtyChange?: (dirty: boolean) => void;
}) {
  const [bucket, setBucket] = useState<Bucket>(initialProgress?.bucket ?? 'all');
  const [offset, setOffset] = useState(initialProgress?.offset ?? 0);
  const [deliveryPages, setDeliveryPages] = useState(initialProgress?.deliveryPages ?? [0]);
  const deliveryOffset = deliveryPages[deliveryPages.length - 1];
  const [followup, setFollowup] = useState<FollowupState | null>(null);
  const [panelBusy, setPanelBusy] = useState(false);
  const opening = useRef(false),
    epoch = useRef(0);
  useEffect(() => {
    onBusyChange?.(panelBusy);
    return () => onBusyChange?.(false);
  }, [panelBusy, onBusyChange]);
  const [selected, setSelected] = useState<
    { key: string; kind: string; ref: string; title: string }[]
  >([]);
  const [assignee, setAssignee] = useState('');
  const [dueOn, setDueOn] = useState('');
  const [note, setNote] = useState('');
  const [message, setMessage] = useState('请在今天完成当前待办，如缺少资料请直接反馈。');
  const [busy, setBusy] = useState('');
  const [actionError, setError] = useState('');
  const [unavailable, setUnavailable] = useState<{
    task: TaskUnavailableTask;
    reason: TaskUnavailableReason;
    detail?: string;
  } | null>(null);
  const [latestBusy, setLatestBusy] = useState(false);
  const [nextKey, setNextKey] = useState(initialProgress?.nextTaskKey ?? '');
  const [continueDismissed, setContinueDismissed] = useState(false);
  const [notice, setNotice] = useState('');
  const assignRef = useRef<HTMLSelectElement | null>(null);
  const [revision, setRevision] = useState(0);
  const inbox = useMonthlyData<unknown>(
    session,
    `/firm/inbox?bucket=${bucket}&limit=20&offset=${offset}`,
    revision + externalRevision,
  );
  const data =
    inbox.data === null
      ? null
      : parseFirmInbox(inbox.data, session.firm_id, session.user_id, bucket, offset);
  const feed = useMonthlyData<DeliveryFollowupFeed>(
    session,
    `/delivery/followups?limit=8&offset=${deliveryOffset}`,
    revision + externalRevision,
  );
  const followups =
    feed.data && validateFollowupFeed(feed.data, session, { offset: deliveryOffset, limit: 8 })
      ? feed.data
      : null;
  const followupError =
    feed.error || (feed.data && !followups ? '交付待办返回格式不符，暂不展示。' : '');
  const error =
    inbox.error ||
    (inbox.data !== null && !data ? '待办范围或格式不符，请重新读取。' : '') ||
    actionError;

  const key = (item: Item) => `${item.kind}:${item.ref}`;
  const selectedKeys = new Set(selected.map((item) => item.key));
  const rows = data?.items ?? [];
  const queueRows = rows.map((item) => ({ key: key(item), item }));
  const continueRow =
    initialProgress?.taskKey && !continueDismissed
      ? continueTaskRow(queueRows, nextKey)?.item
      : undefined;
  useTaskQueueKeys(queueRows, !locked && !busy && !panelBusy);
  useEffect(() => {
    onProgress?.({ bucket, offset, deliveryPages, nextTaskKey: nextKey });
  }, [bucket, offset, deliveryPages, nextKey, onProgress]);
  useEffect(() => {
    if (data && offset > 0 && offset >= data.pagination.total)
      setOffset(Math.max(0, Math.floor((data.pagination.total - 1) / 20) * 20));
  }, [data, offset]);
  useEffect(
    () => () => {
      epoch.current++;
    },
    [],
  );
  useEffect(() => {
    if (inbox.revoked || feed.revoked) {
      epoch.current++;
      setFollowup(null);
      setBusy('');
      setSelected([]);
    }
  }, [inbox.revoked, feed.revoked]);
  const restored = useRef(false);
  useEffect(() => {
    if (inbox.loading || feed.loading || restored.current) return;
    restored.current = true;
    const frame = requestAnimationFrame(() => {
      window.scrollTo(0, initialProgress?.scrollY ?? 0);
      const handled = initialProgress?.taskKey
        ? document.querySelector<HTMLElement>(
            `[data-task-key="${CSS.escape(initialProgress.taskKey)}"] .task-open-button`,
          )
        : null;
      const target =
        handled ??
        (continueRow
          ? document.querySelector<HTMLElement>(
              `[data-task-key="${CSS.escape(key(continueRow))}"] .task-open-button`,
            )
          : null);
      target?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [
    inbox.loading,
    feed.loading,
    initialProgress?.scrollY,
    initialProgress?.taskKey,
    continueRow,
  ]);
  function back() {
    setFollowup(null);
    setRevision((n) => n + 1);
  }
  async function openDelivery(source: DeliveryFollowup) {
    if (opening.current || locked || panelBusy) return;
    opening.current = true;
    const stamp = ++epoch.current;
    setBusy('open');
    setError('');
    setFollowup(null);
    try {
      const result = await api<unknown>(
        `/books/${encodeURIComponent(source.book_id)}/delivery/monthly-followup?period=${encodeURIComponent(source.period)}`,
        session,
      );
      if (stamp !== epoch.current) return;
      const current = acceptFollowup(result, source, session);
      if (!current) throw new Error('待办范围或来源已变化，请刷新列表后重新打开。');
      setFollowup(current);
    } catch (caught) {
      if (stamp === epoch.current) {
        setError(errorMessage(caught));
        setRevision((n) => n + 1);
      }
    } finally {
      opening.current = false;
      if (stamp === epoch.current) setBusy('');
    }
  }
  async function openTask(item: Item) {
    if (opening.current || locked || panelBusy) return;
    opening.current = true;
    const stamp = ++epoch.current;
    setBusy('open');
    setError('');
    try {
      const current = await api<WorkspaceTask>(
        `/workspace/tasks/${encodeURIComponent(item.kind)}/${encodeURIComponent(item.ref)}`,
        session,
      );
      if (stamp !== epoch.current) return;
      if (
        current.kind !== item.kind ||
        current.ref !== item.ref ||
        current.company_id !== item.company_id ||
        current.book_id !== item.book_id ||
        (item.object_version && current.object_version !== item.object_version)
      )
        throw new Error('待办内容已更新，请刷新列表后重新打开。');
      const next = nextTaskKeyAfter(queueRows, key(item));
      setNextKey(next);
      setContinueDismissed(false);
      onProgress?.({ bucket, offset, deliveryPages, nextTaskKey: next });
      onOpen?.(current);
    } catch (caught) {
      if (stamp === epoch.current) {
        const task = item;
        if (taskStale(caught)) {
          setUnavailable({ task, reason: 'stale' });
        } else if (caught instanceof ApiError && caught.status === 410) {
          setUnavailable({ task, reason: 'completed', detail: caught.message });
          setRevision((n) => n + 1);
        } else if (caught instanceof ApiError && [403, 404].includes(caught.status)) {
          setUnavailable({ task, reason: caught.status === 403 ? 'forbidden' : 'missing' });
          setRevision((n) => n + 1);
        } else {
          setError(taskOpenErrorMessage(caught));
          setRevision((n) => n + 1);
        }
      }
    } finally {
      opening.current = false;
      if (stamp === epoch.current) setBusy('');
    }
  }

  async function openLatest() {
    if (!unavailable || latestBusy || !onOpen) return;
    setLatestBusy(true);
    try {
      const current = await api<WorkspaceTask>(
        `/workspace/tasks/${encodeURIComponent(unavailable.task.kind)}/${encodeURIComponent(
          unavailable.task.ref,
        )}`,
        session,
      );
      setUnavailable(null);
      onOpen(current);
    } catch (caught) {
      setUnavailable({
        task: unavailable.task,
        reason:
          caught instanceof ApiError && caught.status === 403
            ? 'forbidden'
            : caught instanceof ApiError && caught.status === 404
              ? 'missing'
              : 'stale',
      });
    } finally {
      setLatestBusy(false);
    }
  }
  const selectedTasks = selected;

  async function assign() {
    if (!assignee || !selectedTasks.length) return;
    setBusy('assign');
    setError('');
    try {
      await api('/firm/tasks/assign', session, {
        method: 'POST',
        body: {
          tasks: selectedTasks.map((item) => ({ kind: item.kind, ref: item.ref })),
          assignee_id: assignee,
          due_on: dueOn || null,
          note,
        },
      });
      setSelected([]);
      setNote('');
      setRevision((value) => value + 1);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy('');
    }
  }

  async function claim(item: Item) {
    setBusy(`claim:${key(item)}`);
    try {
      await api('/firm/tasks/claim', session, {
        method: 'POST',
        body: { kind: item.kind, ref: item.ref, note: '从异常处理领取' },
      });
      setRevision((value) => value + 1);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy('');
    }
  }

  async function remind() {
    if (!selectedTasks.length || message.trim().length < 3) return;
    setBusy('remind');
    try {
      await api('/firm/tasks/remind', session, {
        method: 'POST',
        body: {
          tasks: selectedTasks.map((item) => ({ kind: item.kind, ref: item.ref })),
          message: message.trim(),
        },
      });
      setSelected([]);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy('');
    }
  }

  async function remindOne(item: Item) {
    setBusy(`remind:${key(item)}`);
    setError('');
    setNotice('');
    try {
      await api('/firm/tasks/remind', session, {
        method: 'POST',
        body: {
          tasks: [{ kind: item.kind, ref: item.ref }],
          message: '请在今天完成当前待办，如缺少资料请直接反馈。',
        },
      });
      setNotice(`已向 ${item.assignee_name || '当前经办人'} 发送催办。`);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setBusy('');
    }
  }

  function dismissContinue() {
    setContinueDismissed(true);
    setNextKey('');
    onProgress?.({ bucket, offset, deliveryPages, nextTaskKey: '' });
  }

  const deliveryRows = followupRows(followups, 8);
  const delivery = followupSummary(deliveryRows);

  return (
    <main className="firm-inbox">
      <header className="firm-inbox-heading">
        <div>
          <p className="eyebrow">事务所待办</p>
          <h1>待处理与人员分工</h1>
          <p>先处理逾期、阻塞和后台失败，再进入正常复核。</p>
        </div>
        <button
          className="button secondary"
          type="button"
          disabled={!!busy}
          onClick={() => setRevision((value) => value + 1)}
        >
          <RefreshCw size={15} />
          刷新
        </button>
      </header>
      <div className="firm-inbox-tabs" role="tablist" aria-label="异常处理分类">
        {(Object.keys(labels) as Bucket[]).map((id) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={bucket === id}
            disabled={!!busy || locked || panelBusy}
            className={bucket === id ? 'active' : ''}
            onClick={() => {
              setBucket(id);
              setOffset(0);
              setSelected([]);
              setNextKey('');
              setContinueDismissed(false);
            }}
          >
            {labels[id]}
            {id !== 'all' && <span>{data?.counts[id] ?? '—'}</span>}
          </button>
        ))}
      </div>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="form-success" role="status">
          {notice}
        </p>
      )}
      {followup && (
        <DeliveryFollowupPanel
          key={followup.source_fingerprint}
          session={session}
          value={followup}
          onBack={back}
          onChanged={back}
          onOpen={onOpenMonthly}
          onBusyChange={setPanelBusy}
          onDirtyChange={onDirtyChange}
        />
      )}
      {selectedTasks.length > 0 && (
        <section className="firm-inbox-bulk">
          <strong>已选 {selected.length} 项（跨页保留）</strong>
          <p>提交时由服务端逐项重核资格，失效项会明确失败。</p>
          <label>
            指派给
            <select
              ref={assignRef}
              value={assignee}
              onChange={(event) => setAssignee(event.target.value)}
            >
              <option value="">请选择接单人</option>
              {data?.assignees.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                  {item.source === 'client' ? '（客户成员）' : ''}
                </option>
              ))}
            </select>
          </label>
          <label>
            截止日期
            <input type="date" value={dueOn} onChange={(event) => setDueOn(event.target.value)} />
          </label>
          <label className="firm-inbox-note">
            备注
            <input value={note} onChange={(event) => setNote(event.target.value)} />
          </label>
          <button
            className="button secondary"
            type="button"
            disabled={!!busy || !assignee}
            onClick={() => void assign()}
          >
            <UserRoundCheck size={15} />
            批量分派
          </button>
          <label className="firm-inbox-note">
            催办消息
            <input value={message} onChange={(event) => setMessage(event.target.value)} />
          </label>
          <button
            className="button primary"
            type="button"
            disabled={!!busy || message.trim().length < 3}
            onClick={() => void remind()}
          >
            <Bell size={15} />
            发送催办
          </button>
        </section>
      )}
      <section className="firm-inbox-delivery" aria-labelledby="delivery-followup-title">
        <div className="firm-inbox-delivery-heading">
          <div>
            <h2 id="delivery-followup-title">月度交付待办</h2>
            <p>按「关账 → 生成包 → 配置签收人 → 客户签收」的顺序推进，下一步只由服务端判定。</p>
          </div>
          <span className="firm-inbox-delivery-count" aria-live="polite">
            {feed.loading
              ? '正在读取交付待办…'
              : followupError
                ? '暂时无法读取'
                : delivery.total
                  ? `当前列出 ${delivery.total} 个月份 · 其中 ${delivery.waiting} 个等待客户`
                  : '暂无待处理月份'}
          </span>
        </div>
        {feed.loading ? (
          <p role="status">正在读取交付待办…</p>
        ) : followupError ? (
          <p className="firm-inbox-delivery-error" role="status">
            交付待办读取失败：{followupError}。任务列表不受影响。
          </p>
        ) : deliveryRows.length ? (
          <ul className="firm-inbox-delivery-list">
            {deliveryRows.map((row) => (
              <li key={row.key} className={'firm-inbox-delivery-row ' + row.tone}>
                <strong>{row.bookName}</strong>
                <span className="firm-inbox-delivery-period">{row.period}</span>
                <span className="firm-inbox-delivery-reason">{row.reasonText}</span>
                <span className="firm-inbox-delivery-step">
                  下一步：{row.nextStepText} · {row.ownerText}
                </span>
                <button
                  type="button"
                  className="button secondary"
                  disabled={!!busy || locked || panelBusy}
                  onClick={() => void openDelivery(row.source)}
                >
                  {row.source.action?.label ?? '查看办理说明'}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="firm-inbox-delivery-empty">本页暂无可见交付待办。</p>
        )}
        {followups?.pagination && (
          <nav className="pagination-controls" aria-label="交付待办分页">
            <button
              type="button"
              className="button secondary"
              disabled={feed.loading || locked || !!busy || panelBusy || deliveryPages.length < 2}
              onClick={() => setDeliveryPages((pages) => pages.slice(0, -1))}
            >
              上一页交付待办
            </button>
            <span>第 {deliveryPages.length} 页</span>
            <button
              type="button"
              className="button secondary"
              disabled={
                feed.loading ||
                locked ||
                !!busy ||
                panelBusy ||
                followups.pagination.next_offset === null
              }
              onClick={() => {
                const next = followups.pagination?.next_offset;
                if (next != null) setDeliveryPages((pages) => [...pages, next]);
              }}
            >
              下一页交付待办
            </button>
          </nav>
        )}
      </section>

      {continueRow && (
        <div className="firm-inbox-continue" role="status">
          <div>
            <strong>已返回事务所待办</strong>
            <p>
              下一条：
              {taskTitle(
                firmTaskTarget(continueRow),
                taskPresentation(firmTaskTarget(continueRow), profile),
              )}
              。打开时仍会按最新授权读取原事项，不会自动确认。
            </p>
          </div>
          <div className="workspace-continue-actions">
            <button
              className="button primary small"
              type="button"
              disabled={!!busy || locked || panelBusy}
              onClick={() => void openTask(continueRow)}
            >
              继续下一条
              <ArrowRight size={14} />
            </button>
            <button
              className="text-button"
              type="button"
              disabled={!!busy || locked || panelBusy}
              onClick={dismissContinue}
            >
              暂不继续
            </button>
          </div>
        </div>
      )}
      <section className="firm-inbox-list" aria-busy={inbox.loading}>
        <span className="task-key-hint" aria-hidden="true">
          <kbd>J</kbd>
          <kbd>K</kbd> 切换 · <kbd>Enter</kbd> 打开
        </span>
        {inbox.loading ? (
          <div className="loading-block">
            <Spinner />
            正在汇总全所待办…
          </div>
        ) : !inbox.error && data?.items.length ? (
          data.items.map((item) => {
            const task = firmTaskTarget(item);
            const summary = taskPresentation(task, profile);
            const amount = formatTaskAmount(item.amount);
            const assignedToOther = !!item.assignee_id && item.assignee_id !== session.user_id;
            return (
              <article
                key={key(item)}
                className={'firm-inbox-row ' + item.bucket}
                data-task-key={key(item)}
              >
                <label className="checkbox-cell">
                  <input
                    type="checkbox"
                    disabled={!item.permissions.assign || !!busy}
                    aria-label={`选择 ${item.title}`}
                    checked={selectedKeys.has(key(item))}
                    onChange={(event) =>
                      setSelected((current) =>
                        updateFirmSelection(
                          current,
                          { key: key(item), kind: item.kind, ref: item.ref, title: item.title },
                          event.target.checked,
                        ),
                      )
                    }
                  />
                </label>
                <div>
                  <span className={'firm-inbox-badge ' + item.bucket}>{labels[item.bucket]}</span>
                  <h2>{taskTitle(task, summary)}</h2>
                  <p className="firm-inbox-facts">
                    {item.company_name} · {summary.kindLabel}
                    {amount !== '—' ? ` · 金额 ${amount}` : ' · 金额待核对'} · 负责人{' '}
                    {summary.responsible || item.responsible}
                  </p>
                  <p className="firm-inbox-next-step">
                    <span>
                      <strong>未完成事项</strong> {summary.label}：{summary.detail}
                    </span>
                    <span>
                      <strong>下一步</strong> {summary.next}
                    </span>
                  </p>
                  {onOpen && (
                    <button
                      className="text-button task-open-button"
                      type="button"
                      disabled={!!busy || locked || panelBusy}
                      onClick={() => void openTask(item)}
                    >
                      {item.action_label || summary.actionLabel}
                    </button>
                  )}
                </div>
                <div className="firm-inbox-meta">
                  <strong>{item.assignee_name ? `${item.assignee_name} 处理中` : '未分派'}</strong>
                  <span>{item.due_on ? `截止 ${item.due_on}` : '未设置截止日期'}</span>
                  {item.permissions.claim && (
                    <button
                      className="text-button"
                      type="button"
                      disabled={!!busy}
                      onClick={() => void claim(item)}
                    >
                      <CheckCircle2 size={14} />
                      由我领取
                    </button>
                  )}
                  {item.permissions.assign && (
                    <button
                      className="text-button"
                      type="button"
                      disabled={!!busy}
                      onClick={() => {
                        setSelected([
                          { key: key(item), kind: item.kind, ref: item.ref, title: item.title },
                        ]);
                        requestAnimationFrame(() => {
                          assignRef.current?.scrollIntoView({ block: 'center' });
                          assignRef.current?.focus();
                        });
                      }}
                    >
                      转交他人
                    </button>
                  )}
                  {item.permissions.remind && assignedToOther && (
                    <button
                      className="text-button"
                      type="button"
                      disabled={!!busy}
                      onClick={() => void remindOne(item)}
                    >
                      <Bell size={14} />
                      催办
                    </button>
                  )}
                </div>
              </article>
            );
          })
        ) : (
          <div className="empty-state">
            <CheckCircle2 size={28} />
            <strong>{error ? '待办暂时不可读取，请刷新或联系负责人' : '当前分类没有待办'}</strong>
            <p>{data?.note}</p>
          </div>
        )}
      </section>
      {unavailable && (
        <TaskUnavailableDialog
          task={unavailable.task}
          reason={unavailable.reason}
          handler={unavailable.task.current_handler}
          detail={unavailable.detail}
          busy={latestBusy}
          onClose={() => setUnavailable(null)}
          onOpenLatest={
            unavailable.reason === 'stale' && onOpen ? () => void openLatest() : undefined
          }
        />
      )}
      {data && (
        <nav className="cockpit-pages" aria-label="待办分页">
          <span>共 {data.pagination.total} 项</span>
          <button
            className="button secondary"
            disabled={offset === 0 || !!busy}
            onClick={() => {
              setOffset(Math.max(0, offset - 20));
            }}
          >
            上一页
          </button>
          <button
            className="button secondary"
            disabled={!data.pagination.has_more || !!busy}
            onClick={() => {
              setOffset(offset + 20);
            }}
          >
            下一页
          </button>
        </nav>
      )}
    </main>
  );
}
