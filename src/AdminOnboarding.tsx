import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Check, Circle, LoaderCircle, RefreshCw } from 'lucide-react';
import { api, errorMessage } from './api';
import type { Session } from './types';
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

export default function AdminOnboarding({
  session,
  companyId,
  onOpen,
}: {
  session: Session;
  companyId: string;
  onOpen: (tab: OnboardingStep['tab']) => void;
}) {
  const [period, setPeriod] = useState(() =>
    new Intl.DateTimeFormat('sv-SE', {
      timeZone: 'Asia/Shanghai',
      year: 'numeric',
      month: '2-digit',
    }).format(new Date()),
  );
  const [data, setData] = useState<CompanyOnboarding | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const key = `${session.scope_key}:${companyId}:${period}`;
  const live = useRef(key);
  live.current = key;
  const dataKey = useRef('');
  useEffect(() => {
    const controller = new AbortController();
    const started = key;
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
  }, [session, companyId, period, key, revision]);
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
                  setPeriod(event.target.value);
              }}
            />
          </label>
          <button
            className="button secondary small"
            disabled={loading}
            onClick={() => setRevision((n) => n + 1)}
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
      {loading ? (
        <p className="loading-block admin-onboarding-loading">
          <LoaderCircle size={16} className="spinner" />
          正在检查当前开通条件…
        </p>
      ) : (
        visible && (
          <>
            <div className={`admin-onboarding-progress${progressState}`} role="status">
              <div className="admin-onboarding-progress-copy">
                <strong>
                  {!visible.active
                    ? '企业已暂停或归档'
                    : visible.ready
                      ? '本月基础流程已验证'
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
                  {visible.steps.map((step) => (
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
                        <button
                          className="button secondary small"
                          disabled={!visible.active}
                          onClick={() => onOpen(step.tab)}
                        >
                          {step.complete ? '查看' : '去完成'}
                          <ArrowRight size={13} />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {visible.note && <p className="admin-onboarding-note">{visible.note}</p>}
          </>
        )
      )}
    </section>
  );
}
