import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Check, Circle, LoaderCircle, RefreshCw } from 'lucide-react';
import { api, errorMessage } from './api';
import type { Book, Session } from './types';
import { Modal, Spinner } from './AppPrimitives';
import './onboarding.css';

export type OnboardingStep = {
  id: string;
  title: string;
  complete: boolean;
  required: boolean;
  detail: string;
  tab: 'company' | 'members' | 'departments' | 'books' | 'work' | 'ai';
  action_target: { kind: string; book_id: string; period: string };
};
export type CompanyOnboarding = {
  company_id: string;
  period: string;
  active: boolean;
  intake_mode: 'internal' | 'file' | 'interface' | 'mixed';
  intake_version: number;
  intake_advice?: string;
  can_change_intake: boolean;
  can_start: boolean;
  trial_verified: boolean;
  ready: boolean;
  score: {
    completed: number;
    required: number;
    percent: number;
    blocking: number;
  };
  blockers: Array<{
    id: string;
    title: string;
    next_action: string;
    action_target: OnboardingStep['action_target'];
  }>;
  steps: OnboardingStep[];
  updated_at: string;
  note: string;
};

const intakeModes = {
  internal: '企业人员提交',
  file: '文件导入',
  interface: '原系统接口',
  mixed: '企业人员提交与外部资料并用',
} as const;

export function IntakeSettings({
  session,
  checklist,
  onSaved,
  onBusy,
}: {
  session: Session;
  checklist: CompanyOnboarding;
  onSaved: () => void;
  onBusy: (busy: boolean) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [mode, setMode] = useState(checklist.intake_mode);
  const [reason, setReason] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  if (!checklist.active) return null;
  const canEdit = checklist.can_change_intake && Number.isInteger(checklist.intake_version);
  const valid =
    mode !== checklist.intake_mode && reason.trim().length >= 5 && reason.trim().length <= 200;
  async function save() {
    if (saving || !canEdit || !valid) return;
    setSaving(true);
    onBusy(true);
    setError('');
    try {
      await api<{ mode: string; version: number }>(
        '/admin/companies/' + encodeURIComponent(checklist.company_id) + '/intake-mode',
        session,
        {
          method: 'PUT',
          body: { mode, expected_version: checklist.intake_version, reason: reason.trim() },
        },
      );
      setEditing(false);
      onSaved();
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setSaving(false);
      onBusy(false);
    }
  }
  return (
    <div className="admin-onboarding-intake">
      <span>
        资料来源　<strong>{intakeModes[checklist.intake_mode] ?? '待确认'}</strong>
      </span>
      <span className={'onboarding-step-status' + (checklist.can_start ? ' complete' : '')}>
        {!checklist.can_start
          ? '请先完成配置'
          : checklist.ready && checklist.trial_verified
            ? '可正式办理'
            : '可开工 · 仅可试办'}
      </span>
      <span className={'onboarding-step-status' + (checklist.trial_verified ? ' complete' : '')}>
        {checklist.trial_verified ? '首单已验证' : '首单待验证'}
      </span>
      {checklist.intake_advice && <span role="status">{checklist.intake_advice}</span>}
      {canEdit && (
        <button
          className="text-button"
          onClick={() => {
            setMode(checklist.intake_mode);
            setError('');
            setReason('');
            setEditing(true);
          }}
        >
          修改资料来源
        </button>
      )}
      {canEdit && editing && (
        <Modal title="修改资料来源" onClose={() => setEditing(false)} busy={saving} error={error}>
          <form
            className="admin-form"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <label>
              资料来源
              <select
                disabled={saving}
                value={mode}
                onChange={(event) =>
                  setMode(event.target.value as CompanyOnboarding['intake_mode'])
                }
              >
                {Object.entries(intakeModes).map(([value, title]) => (
                  <option key={value} value={value}>
                    {title}
                  </option>
                ))}
              </select>
            </label>
            <p className="admin-info">
              此设置仅调整企业开通检查，不会自动连接原系统或修改审批权限。使用外部资料仍须独立复核后授权导出。
            </p>
            <label>
              调整原因
              <textarea
                required
                minLength={5}
                maxLength={200}
                disabled={saving}
                value={reason}
                placeholder="请填写 5 至 200 字"
                onChange={(event) => setReason(event.target.value)}
              />
            </label>
            <div className="admin-form-actions">
              <button
                type="button"
                className="button secondary"
                disabled={saving}
                onClick={() => setEditing(false)}
              >
                取消
              </button>
              <button className="button primary" disabled={saving || !valid}>
                {saving && <Spinner />}保存设置
              </button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}

export function BlockedBookLink({
  books,
  period,
  target,
  onPick,
}: {
  books: Book[];
  period: string;
  target?: OnboardingStep['action_target'];
  onPick: (bookId: string) => void;
}) {
  if (books.length < 2 || target?.kind !== 'books' || target.period !== period) return null;
  const book = books.find((item) => item.period === period && item.id === target.book_id);
  if (!book) return null;
  return (
    <button className="text-button" onClick={() => onPick(book.id)}>
      处理「{book.name}」分工
    </button>
  );
}

export default function AdminOnboarding({
  session,
  companyId,
  active,
  period,
  onPeriod,
  books,
  onPick,
  canCreateBook,
  onOpen,
  onBusy,
  onCreate,
  onRefresh,
  onCheck,
}: {
  onCheck?: (value: CompanyOnboarding | null) => void;
  session: Session;
  companyId: string;
  active: boolean;
  period: string;
  onPeriod: (period: string) => void;
  books: Book[];
  onPick: (bookId: string) => void;
  canCreateBook: boolean;
  onOpen: (tab: OnboardingStep['tab']) => void;
  onBusy: (busy: boolean) => void;
  onCreate: () => void;
  onRefresh: () => void;
}) {
  const hasBooks = books.length > 0;
  const [data, setData] = useState<CompanyOnboarding | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const key = `${session.scope_key}:${companyId}:${period}`;
  const live = useRef(key);
  live.current = key;
  const dataKey = useRef('');
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const started = key;
    onCheck?.(null);
    setData(null);
    setError('');
    setLoading(true);
    void api<CompanyOnboarding>(
      `/admin/companies/${encodeURIComponent(companyId)}/onboarding?` +
        new URLSearchParams({ period }),
      session,
      { signal: controller.signal },
    )
      .then((value) => {
        if (!controller.signal.aborted && live.current === started) {
          if (value.company_id !== companyId || value.period !== period)
            throw new Error('开通清单范围不一致，请重新加载。');
          dataKey.current = started;
          setData(value);
          onCheck?.(value);
        }
      })
      .catch((failure) => {
        if (!controller.signal.aborted && live.current === started) {
          setData(null);
          setError(errorMessage(failure));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted && live.current === started) setLoading(false);
      });
    return () => controller.abort();
  }, [session, companyId, active, period, key, revision, onCheck]);
  const visible = dataKey.current === key ? data : null;
  const required = visible?.steps.filter((step) => step.required) ?? [];
  const completed = required.filter((step) => step.complete).length;
  const blockingCount = visible?.score?.blocking ?? Math.max(0, required.length - completed);
  const nextBlockerTitle =
    visible?.blockers?.[0]?.title ?? required.find((step) => !step.complete)?.title ?? '—';
  const progressPercent =
    visible?.active === true
      ? Math.round(Math.min(100, Math.max(0, visible.score?.percent ?? 0)))
      : 0;
  const progressState = visible
    ? visible.active
      ? visible.ready
        ? ' is-ready'
        : ''
      : ' is-inactive'
    : '';
  return (
    <section className="onboarding-panel admin-card" aria-labelledby="onboarding-title">
      <header className="admin-onboarding-head">
        <div className="admin-onboarding-title">
          <p className="eyebrow">客户建档开通</p>
          <h2 id="onboarding-title">把这家企业接入日常工作</h2>
          <p>按实际配置继续完成，刷新或下次登录都可以接着做。</p>
        </div>
        <div className="admin-onboarding-controls">
          <label>
            检查月份
            <input
              type="month"
              aria-label="开通检查月份"
              min="2000-01"
              max="2099-12"
              value={period}
              onChange={(event) => {
                if (/^20\d{2}-(0[1-9]|1[0-2])$/.test(event.target.value))
                  onPeriod(event.target.value);
              }}
            />
          </label>
          <button
            className="button secondary small"
            disabled={active && loading}
            onClick={() => {
              onRefresh();
              setRevision((n) => n + 1);
            }}
          >
            <RefreshCw size={14} />
            重新检查
          </button>
        </div>
      </header>
      {error && (
        <p className="form-error admin-onboarding-error" role="alert">
          {error}
        </p>
      )}
      {!active ? (
        <p className="admin-info" role="status">
          企业已暂停或归档，恢复服务后重新检查。
        </p>
      ) : loading ? (
        <p className="loading-block admin-onboarding-loading">
          <LoaderCircle size={16} className="spinner" />
          正在检查当前开通条件…
        </p>
      ) : (
        visible && (
          <>
            <IntakeSettings
              session={session}
              checklist={visible}
              onBusy={onBusy}
              onSaved={() => setRevision((n) => n + 1)}
            />
            <div className={`admin-onboarding-progress${progressState}`} role="status">
              <div className="admin-onboarding-progress-copy">
                <strong>
                  {!visible.active
                    ? '企业已暂停或归档'
                    : visible.ready
                      ? '本月开通检查已通过'
                      : `已完成 ${completed} / ${required.length} 项必要检查`}
                </strong>
                <span>
                  {!visible.active
                    ? '恢复企业服务后，重新检查开通条件。'
                    : visible.ready
                      ? '仍需逐月确认资料、权限与交付。'
                      : `仍有 ${blockingCount} 项必要检查阻断；下一项：${nextBlockerTitle}。`}
                </span>
              </div>
              <div className="admin-onboarding-meter" aria-hidden="true">
                <div className="admin-onboarding-meter-track">
                  <span
                    className="admin-onboarding-meter-fill"
                    style={{ width: `${progressPercent}%` }}
                  />
                </div>
                <em>{progressPercent}%</em>
              </div>
            </div>
            <div className="admin-onboarding-table-wrap">
              <table className="admin-onboarding-table" aria-label="企业开通清单">
                <thead>
                  <tr>
                    <th scope="col">开通事项</th>
                    <th scope="col">完成状态</th>
                    <th scope="col">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {required.map((step) => (
                    <tr key={step.id} className={step.complete ? 'complete' : ''}>
                      <td>
                        <div className="onboarding-step-title">
                          <span className="onboarding-step-icon" aria-hidden="true">
                            {step.complete ? <Check size={14} /> : <Circle size={12} />}
                          </span>
                          <div>
                            <strong>
                              {step.title}
                              {!step.required && <small>可选</small>}
                            </strong>
                            <p>{step.detail}</p>
                            {visible.active && step.id === 'books' && !step.complete && (
                              <BlockedBookLink
                                period={period}
                                books={books}
                                target={step.action_target}
                                onPick={onPick}
                              />
                            )}
                          </div>
                        </div>
                      </td>
                      <td>
                        <span
                          className={`onboarding-step-status${step.complete ? ' complete' : ''}`}
                        >
                          {step.complete ? '已完成' : '待完成'}
                        </span>
                      </td>
                      <td>
                        {step.id === 'books' && !hasBooks && !canCreateBook ? (
                          <span className="field-help">请联系共享中心管理员开账</span>
                        ) : (
                          <button
                            className="button secondary small"
                            disabled={!visible.active}
                            onClick={() =>
                              step.id === 'books' && !hasBooks ? onCreate() : onOpen(step.tab)
                            }
                          >
                            {step.id === 'books'
                              ? hasBooks
                                ? '去分工'
                                : '去开账'
                              : step.complete
                                ? '查看'
                                : '去完成'}
                            <ArrowRight size={13} />
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {visible.steps.some((step) => !step.required) && (
              <details className="admin-onboarding-options">
                <summary>可选设置（不计入开通进度）</summary>
                {visible.steps
                  .filter((step) => !step.required)
                  .map((step) => (
                    <div key={step.id}>
                      <strong>
                        {step.title} · {step.complete ? '已完成' : '未设置'}
                      </strong>
                      <button
                        className="text-button"
                        disabled={!visible.active}
                        onClick={() => onOpen(step.tab)}
                      >
                        {step.complete ? '查看' : '去设置'}
                      </button>
                      <p>{step.detail}</p>
                    </div>
                  ))}
              </details>
            )}
            {visible.note && <p className="admin-onboarding-note">{visible.note}</p>}
          </>
        )
      )}
    </section>
  );
}
