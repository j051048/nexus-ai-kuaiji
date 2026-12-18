import { useCallback, useEffect, useState } from 'react';
import {
  ArrowUpRight,
  CheckCircle2,
  CirclePause,
  Play,
  RefreshCw,
  ShieldCheck,
  TriangleAlert,
} from 'lucide-react';
import { api, ApiError, errorMessage } from './api';
import { Modal } from './AppPrimitives';
import { formatOperatingCost } from './operations-helpers';
import type { Session } from './types';
import './operations-ai-portfolio.css';

export interface OperationsPortfolioItem {
  company_id: string;
  company_name: string;
  company_version: number;
  ai_enabled: boolean;
  ai_updated_at: string | null;
  endpoint_policy_configured: boolean;
  local_only: boolean;
  quota_enabled: boolean;
  monthly_limit: string;
  estimated_cost: string;
  confirmed_cost: string;
  exposure: string;
  usage_pct: number | null;
  run_count: number;
  unknown_count: number;
  overrun_count: number;
  open_alerts: number;
}

export interface OperationsPortfolioResponse {
  period: string;
  currency: string;
  summary: {
    total_companies: number;
    ai_enabled_count: number;
    ai_paused_count: number;
    policy_configured_count: number;
    quota_enabled_count: number;
    open_alerts_total: number;
    total_exposure: string;
  };
  companies: OperationsPortfolioItem[];
}

export function OperationsAIPortfolio({
  session,
  period,
  activeCompanyId,
  onSelectCompany,
  onControlChanged,
}: {
  session: Session;
  period: string;
  activeCompanyId: string;
  onSelectCompany: (companyId: string) => void;
  onControlChanged?: (companyId: string, notice: string) => void;
}) {
  const [data, setData] = useState<OperationsPortfolioResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [forbidden, setForbidden] = useState(false);
  const [error, setError] = useState('');
  const [pending, setPending] = useState<{
    item: OperationsPortfolioItem;
    nextEnabled: boolean;
  } | null>(null);
  const [reason, setReason] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [modalError, setModalError] = useState('');

  const loadPortfolio = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError('');
      try {
        const result = await api<OperationsPortfolioResponse>(
          `/operations/portfolio?period=${encodeURIComponent(period)}`,
          session,
          { signal },
        );
        if (signal?.aborted) return;
        setForbidden(false);
        setData(result);
      } catch (failure) {
        if (signal?.aborted) return;
        if (failure instanceof ApiError && failure.status === 403) {
          setForbidden(true);
          setData(null);
          return;
        }
        setError(errorMessage(failure));
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [period, session],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadPortfolio(controller.signal);
    return () => controller.abort();
  }, [loadPortfolio]);

  async function submitControl() {
    if (!pending || saving || !confirmed || reason.trim().length < 2) return;
    setSaving(true);
    setModalError('');
    try {
      const { item, nextEnabled } = pending;
      await api(`/admin/companies/${encodeURIComponent(item.company_id)}/ai-control`, session, {
        method: 'PATCH',
        body: {
          enabled: nextEnabled,
          reason: reason.trim(),
          expected_enabled: item.ai_enabled,
          expected_updated_at: item.ai_updated_at,
          expected_company_version: item.company_version,
        },
      });
      const text = nextEnabled
        ? `已恢复「${item.company_name}」的智能处理开关，变更原因已记入审计日志。`
        : `已暂停「${item.company_name}」后续模型外发，变更原因已记入审计日志；人工记账与复核不受影响。`;
      setPending(null);
      setReason('');
      setConfirmed(false);
      await loadPortfolio();
      onControlChanged?.(item.company_id, text);
    } catch (failure) {
      setModalError(errorMessage(failure));
      if (failure instanceof ApiError && failure.status === 409) {
        void loadPortfolio();
      }
    } finally {
      setSaving(false);
    }
  }

  if (forbidden) return null;

  return (
    <section className="panel ops-portfolio-panel" aria-label="全所子公司智能开关与用量总控">
      <div className="ops-portfolio-head">
        <div>
          <h2>
            <ShieldCheck size={18} aria-hidden="true" />
            全所子公司智能总控 · {period}
          </h2>
          {data && (
            <p>
              共 {data.summary.total_companies} 家活跃子公司：已开启 {data.summary.ai_enabled_count}{' '}
              家、已暂停 {data.summary.ai_paused_count} 家 · 独立外发策略{' '}
              {data.summary.policy_configured_count} 家 · 本期合计占用{' '}
              <strong>{formatOperatingCost(data.summary.total_exposure)}</strong>
              {data.summary.open_alerts_total > 0
                ? ` · 待处理提醒 ${data.summary.open_alerts_total} 条`
                : ''}
            </p>
          )}
        </div>
        <button
          type="button"
          className="text-button ops-portfolio-refresh"
          disabled={loading}
          onClick={() => void loadPortfolio()}
        >
          <RefreshCw size={14} aria-hidden="true" />
          刷新总控
        </button>
      </div>

      {error && (
        <p className="inline-error" role="alert">
          <TriangleAlert size={15} aria-hidden="true" />
          {error}
        </p>
      )}

      {data && data.companies.length > 0 ? (
        <div className="ops-portfolio-table-wrap">
          <table className="ops-portfolio-table">
            <thead>
              <tr>
                <th>子公司</th>
                <th>智能开关</th>
                <th>外发策略</th>
                <th>当期调用 / 费用占用</th>
                <th>月度额度</th>
                <th>运行提醒</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {data.companies.map((item) => {
                const isSelected = item.company_id === activeCompanyId;
                return (
                  <tr key={item.company_id} className={isSelected ? 'is-selected' : undefined}>
                    <td className="ops-portfolio-name">
                      <strong>{item.company_name}</strong>
                      {isSelected && <span className="ops-portfolio-current">当前查看</span>}
                    </td>
                    <td>
                      <span className={`ops-tag ${item.ai_enabled ? 'is-on' : 'is-paused'}`}>
                        {item.ai_enabled ? '已开启' : '已暂停'}
                      </span>
                    </td>
                    <td>
                      <span
                        className={`ops-tag ${
                          item.local_only
                            ? 'is-warn'
                            : item.endpoint_policy_configured
                              ? 'is-on'
                              : 'is-muted'
                        }`}
                      >
                        {item.local_only
                          ? '仅本地处理'
                          : item.endpoint_policy_configured
                            ? '已配独立策略'
                            : '沿用默认策略'}
                      </span>
                    </td>
                    <td className="ops-portfolio-num">
                      <strong>{formatOperatingCost(item.exposure)}</strong>
                      <small>
                        {item.run_count} 次调用
                        {item.unknown_count > 0 ? ` · ${item.unknown_count} 笔待核` : ''}
                      </small>
                    </td>
                    <td className="ops-portfolio-num">
                      {item.quota_enabled ? (
                        <>
                          <span>{formatOperatingCost(item.monthly_limit)}</span>
                          {item.usage_pct !== null && (
                            <small className={item.usage_pct >= 80 ? 'is-warn-text' : undefined}>
                              已占 {item.usage_pct}%
                            </small>
                          )}
                        </>
                      ) : (
                        <small>未设上限</small>
                      )}
                    </td>
                    <td>
                      {item.open_alerts > 0 ? (
                        <span className="ops-tag is-danger">
                          <TriangleAlert size={12} aria-hidden="true" />
                          {item.open_alerts} 条待处理
                        </span>
                      ) : (
                        <span className="ops-tag is-clear">
                          <CheckCircle2 size={12} aria-hidden="true" />
                          正常
                        </span>
                      )}
                    </td>
                    <td className="ops-portfolio-ops">
                      <button
                        type="button"
                        className={`ops-switch-btn ${item.ai_enabled ? 'is-pause' : 'is-resume'}`}
                        onClick={() => {
                          setPending({ item, nextEnabled: !item.ai_enabled });
                          setReason('');
                          setConfirmed(false);
                          setModalError('');
                        }}
                      >
                        {item.ai_enabled ? (
                          <>
                            <CirclePause size={13} aria-hidden="true" />
                            暂停
                          </>
                        ) : (
                          <>
                            <Play size={13} aria-hidden="true" />
                            开启
                          </>
                        )}
                      </button>
                      <button
                        type="button"
                        className="ops-detail-btn"
                        onClick={() => onSelectCompany(item.company_id)}
                      >
                        明细
                        <ArrowUpRight size={13} aria-hidden="true" />
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : !loading && !error ? (
        <p className="field-help">当前暂无活跃子公司记录。</p>
      ) : null}

      {pending && (
        <Modal
          title={
            pending.nextEnabled
              ? `确认恢复「${pending.item.company_name}」智能处理`
              : `确认暂停「${pending.item.company_name}」智能外发`
          }
          onClose={() => {
            if (!saving) setPending(null);
          }}
        >
          <div className="ops-portfolio-confirm">
            <p>
              {pending.nextEnabled
                ? '恢复后，该企业可继续调用授权模型处理票据，并使用智能财税助手；所有生成结果仍须会计独立复核后导出。'
                : '暂停后，系统将立即拦截该企业后续所有模型外发请求；正在执行的任务不可撤回，手工录入与人工复核不受影响。'}
            </p>
            <label className="ops-confirm-field">
              <span>操作理由（将记入审计日志，至少 2 个字）</span>
              <textarea
                rows={3}
                value={reason}
                maxLength={200}
                placeholder={
                  pending.nextEnabled
                    ? '例如：核对月度预算与外发授权完成，恢复正常辅助处理'
                    : '例如：核对本期模型用量异常，临时暂停外发待复盘'
                }
                onChange={(event) => setReason(event.target.value)}
              />
            </label>
            <label className="ops-confirm-check">
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(event) => setConfirmed(event.target.checked)}
              />
              <span>我已核对企业名称与影响范围，确认执行本次开关变更</span>
            </label>
            {modalError && (
              <p className="inline-error" role="alert">
                {modalError}
              </p>
            )}
            <div className="ops-confirm-actions">
              <button
                type="button"
                className="secondary-button"
                disabled={saving}
                onClick={() => setPending(null)}
              >
                取消
              </button>
              <button
                type="button"
                className="primary-button"
                disabled={saving || !confirmed || reason.trim().length < 2}
                onClick={() => void submitControl()}
              >
                {saving ? '正在提交…' : pending.nextEnabled ? '确认恢复开启' : '确认暂停外发'}
              </button>
            </div>
          </div>
        </Modal>
      )}
    </section>
  );
}
