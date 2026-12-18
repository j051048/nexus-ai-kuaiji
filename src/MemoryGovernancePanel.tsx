import { useCallback, useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { RefreshCw, ShieldCheck, TriangleAlert } from 'lucide-react';
import { api } from './api';
import type { Session } from './types';
import {
  memoryEvaluationLabels,
  memoryGovernanceSummary,
  memoryPayloadSummary,
  memoryRuleStatusLabels,
  memoryScopeSummary,
  memorySourceLabels,
  memoryStateLabel,
  memoryStateTone,
} from './memory-governance';
import type {
  MemoryCompanyRule,
  MemoryEvaluation,
  MemoryGovernanceOverview,
  MemoryGrant,
} from './memory-governance';
import './memory-governance.css';

const message = (error: unknown) =>
  error instanceof Error ? error.message : '操作未完成，请读取最新状态后重试。';

const emptyRuleForm = {
  scope_type: 'company',
  rule_key: '',
  title: '',
  note: '',
  tags: '',
  keyword: '',
  process_kind: '',
  account_code: '',
  restrict_book: false,
  period_from: '',
  period_to: '',
  expires_at: '',
};

const emptyGrantForm = { policy_id: '', grantee_company_id: '', expires_at: '' };

export function MemoryGovernancePanel({
  session,
  companyId,
  bookId,
  period,
  onChanged,
}: {
  session: Session;
  companyId: string;
  bookId: string;
  period: string;
  onChanged?: () => void;
}) {
  const [storedOverview, setOverview] = useState<MemoryGovernanceOverview | null>(null);
  const [overviewScope, setOverviewScope] = useState('');
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [ruleForm, setRuleForm] = useState(emptyRuleForm);
  const [grantForm, setGrantForm] = useState(emptyGrantForm);
  const [retireId, setRetireId] = useState('');
  const [retireReason, setRetireReason] = useState('');
  const [revokeId, setRevokeId] = useState('');
  const [revokeReason, setRevokeReason] = useState('');
  const [evaluations, setEvaluations] = useState<Record<string, MemoryEvaluation>>({});
  const sequence = useRef(0);
  const active = useRef(true);
  const scopeKey = `${session.scope_key}:${companyId}:${bookId}:${period}`;
  const scopeRef = useRef(scopeKey);
  scopeRef.current = scopeKey;
  const overview = storedOverview && overviewScope === scopeKey ? storedOverview : null;

  const load = useCallback(
    async (signal?: AbortSignal) => {
      if (!companyId) return;
      const currentScope = scopeKey;
      const current = ++sequence.current;
      setLoading(true);
      try {
        const query = new URLSearchParams({ company_id: companyId });
        if (bookId) query.set('book_id', bookId);
        if (period) query.set('period', period);
        const data = await api<MemoryGovernanceOverview>(
          `/assistant/memory/overview?${query.toString()}`,
          session,
          { signal },
        );
        if (
          active.current &&
          !signal?.aborted &&
          current === sequence.current &&
          currentScope === scopeRef.current
        ) {
          setOverview(data);
          setOverviewScope(currentScope);
          setError('');
        }
      } catch (failure) {
        if (
          active.current &&
          !signal?.aborted &&
          current === sequence.current &&
          currentScope === scopeRef.current
        ) {
          setOverview(null);
          setOverviewScope('');
          setError(message(failure));
        }
      } finally {
        if (active.current && current === sequence.current) setLoading(false);
      }
    },
    [bookId, companyId, period, scopeKey, session],
  );

  useEffect(() => {
    active.current = true;
    setOverview(null);
    setOverviewScope('');
    setRuleForm(emptyRuleForm);
    setGrantForm(emptyGrantForm);
    setRetireId('');
    setRetireReason('');
    setRevokeId('');
    setRevokeReason('');
    setEvaluations({});
    setError('');
    setNotice('');
    return () => {
      active.current = false;
      sequence.current += 1;
    };
  }, [scopeKey]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await action();
    } catch (failure) {
      setError(message(failure));
    } finally {
      setBusy(false);
    }
  }

  async function submitRule(event: FormEvent) {
    event.preventDefault();
    const payload: Record<string, unknown> = {};
    if (ruleForm.note.trim()) payload.note = ruleForm.note.trim();
    const tags = ruleForm.tags
      .split(/[，,、]/)
      .map((tag) => tag.trim())
      .filter(Boolean);
    if (tags.length) payload.tags = tags;
    const match: Record<string, string> = {};
    if (ruleForm.keyword.trim()) match.keyword = ruleForm.keyword.trim();
    if (ruleForm.process_kind.trim()) match.process_kind = ruleForm.process_kind.trim();
    if (ruleForm.account_code.trim()) match.account_code = ruleForm.account_code.trim();
    if (Object.keys(match).length) payload.match = match;
    const body = {
      company_id: companyId,
      rule_key: ruleForm.rule_key.trim(),
      title: ruleForm.title.trim(),
      payload,
      scope_type: ruleForm.scope_type,
      ...(ruleForm.scope_type === 'company' && ruleForm.restrict_book && bookId
        ? { book_id: bookId }
        : {}),
      ...(ruleForm.period_from ? { period_from: ruleForm.period_from } : {}),
      ...(ruleForm.period_to ? { period_to: ruleForm.period_to } : {}),
      ...(ruleForm.expires_at.trim() ? { expires_at: ruleForm.expires_at.trim() } : {}),
    };
    await run(async () => {
      await api('/assistant/rules', session, { method: 'POST', body });
      setRuleForm(emptyRuleForm);
      setNotice(
        ruleForm.scope_type === 'group'
          ? '集团政策提议已保存，须由另一名有权者批准后才能授权给其他企业。'
          : '企业规则提议已保存，须由另一名有权者批准后才会生效。',
      );
      await load();
      onChanged?.();
    });
  }

  async function approveRule(rule: MemoryCompanyRule) {
    await run(async () => {
      await api(`/assistant/rules/${encodeURIComponent(rule.id)}/approve`, session, {
        method: 'POST',
        body: { reason: '' },
      });
      setNotice(`规则「${rule.title}」已批准，仍需满足范围、期间与有效期约束。`);
      await load();
      onChanged?.();
    });
  }

  async function evaluateRule(rule: MemoryCompanyRule) {
    await run(async () => {
      const result = await api<{
        evaluation_state?: string;
        passed?: boolean;
        evaluation?: MemoryEvaluation;
        proposal?: { evaluation?: MemoryEvaluation; evaluation_state?: string };
      }>(`/assistant/rules/${encodeURIComponent(rule.id)}/evaluate-offline`, session, {
        method: 'POST',
      });
      const evaluation = result.evaluation ?? result.proposal?.evaluation ?? {};
      const state = result.evaluation_state ?? result.proposal?.evaluation_state ?? '';
      const passed = result.passed ?? evaluation.passed ?? state === 'passed';
      setEvaluations((value) => ({ ...value, [rule.id]: evaluation }));
      setNotice(
        passed
          ? `规则「${rule.title}」离线评测通过；评测仅为离线样例校验，不代表真实业务准确率。`
          : `规则「${rule.title}」离线评测未通过，不能批准，请修订候选。`,
      );
      await load();
    });
  }

  async function retireRule(rule: MemoryCompanyRule) {
    await run(async () => {
      await api(`/assistant/rules/${encodeURIComponent(rule.id)}/retire`, session, {
        method: 'POST',
        body: { reason: retireReason.trim() },
      });
      setRetireId('');
      setRetireReason('');
      setNotice(`规则「${rule.title}」已撤销停用，后续回答立即停止使用该规则。`);
      await load();
      onChanged?.();
    });
  }

  async function grantPolicy(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      await api('/assistant/group-policies/grants', session, {
        method: 'POST',
        body: {
          policy_id: grantForm.policy_id,
          grantee_company_id: grantForm.grantee_company_id.trim(),
          ...(grantForm.expires_at.trim() ? { expires_at: grantForm.expires_at.trim() } : {}),
        },
      });
      setGrantForm(emptyGrantForm);
      setNotice('集团政策已授权给目标企业；授权受有效期约束，可随时撤销。');
      await load();
      onChanged?.();
    });
  }

  async function revokeGrant(grant: MemoryGrant) {
    const grantId = grant.grant_id || grant.id;
    await run(async () => {
      await api(`/assistant/group-policies/grants/${encodeURIComponent(grantId)}/revoke`, session, {
        method: 'POST',
        body: { reason: revokeReason.trim() },
      });
      setRevokeId('');
      setRevokeReason('');
      setNotice('集团政策授权已撤销，目标企业立即停止使用该政策。');
      await load();
      onChanged?.();
    });
  }

  const summary = overview ? memoryGovernanceSummary(overview) : null;
  const groupPolicies = overview?.categories.group_policies;
  const eligiblePolicies = (overview?.categories.company_rules.items ?? []).filter(
    (rule) =>
      (rule.scope_type ?? rule.lifecycle?.scope_type) === 'group' && rule.status === 'approved',
  );

  return (
    <section className="panel memory-governance" aria-label="受控记忆治理">
      <div className="panel-heading memory-heading">
        <div>
          <h2>受控记忆与企业规则治理</h2>
          <p>
            按企业、账套、期间、版本、有效期、审核与撤销治理；规则只承载路由与提示，不替代当前事实。
          </p>
        </div>
        <div className="memory-heading-actions">
          <span className={`badge ${overview?.can_manage ? 'approved' : 'muted'}`}>
            {overview?.can_manage ? '可管理' : '只读查看'}
          </span>
          <button
            className="button secondary small"
            disabled={busy || loading}
            onClick={() => void load()}
          >
            <RefreshCw size={14} />
            读取最新记忆状态
          </button>
        </div>
      </div>
      {error && (
        <p className="inline-error" role="alert">
          <TriangleAlert size={16} />
          {error}
        </p>
      )}
      {notice && (
        <p className="form-success" role="status">
          {notice}
        </p>
      )}
      {!companyId ? (
        <p className="memory-empty">当前账套未归属企业，无法读取企业记忆治理。</p>
      ) : loading && !overview ? (
        <p role="status">正在读取企业、账套与期间范围内的记忆治理状态…</p>
      ) : overview && summary ? (
        <>
          <div className="memory-stats" aria-label="记忆治理摘要">
            <div>
              <strong>{summary.active_company_rules}</strong>
              <span>生效企业规则</span>
            </div>
            <div>
              <strong>{summary.pending_company_rules}</strong>
              <span>待批准提议</span>
            </div>
            <div>
              <strong>{summary.conflicts}</strong>
              <span>定义冲突未采用</span>
            </div>
            <div>
              <strong>{summary.excluded}</strong>
              <span>范围/有效期排除</span>
            </div>
            <div>
              <strong>{summary.active_group_grants}</strong>
              <span>有效集团授权</span>
            </div>
            <div>
              <strong>{summary.historical_cases}</strong>
              <span>历史案例</span>
            </div>
          </div>
          <p className="memory-scope-line">
            <ShieldCheck size={15} />
            当前范围：企业 {overview.company_id}
            {overview.book_id ? ` · 账套 ${overview.book_id}` : ' · 不限账套'}
            {overview.period ? ` · 期间 ${overview.period}` : ' · 不限期间'} · 读取时间{' '}
            {overview.as_of}
          </p>
          {overview.book_scope_notice && (
            <p className="memory-readonly-note" role="note">
              {overview.book_scope_notice}
            </p>
          )}
          {!overview.can_manage && (
            <p className="memory-readonly-note" role="note">
              当前账号仅可查看本企业记忆；提议、批准、授权、撤销与离线评测仅对有权管理者开放。
            </p>
          )}
          <div className="memory-categories">
            <section className="memory-category" aria-label="任务上下文">
              <h3>
                {overview.categories.task_context.label}
                <span className="badge muted">仅本次任务 · 不落库</span>
              </h3>
              <p>{overview.categories.task_context.boundary}</p>
              <p className="memory-empty">没有长期留存项；每次调查重新读取来源事实。</p>
            </section>
            <section className="memory-category" aria-label="个人偏好">
              <h3>
                {overview.categories.personal_preferences.label}
                <span className="badge muted">仅本人 · 仅展示</span>
              </h3>
              <p>{overview.categories.personal_preferences.boundary}</p>
              {overview.categories.personal_preferences.items.length ? (
                <ul className="memory-plain-list">
                  {overview.categories.personal_preferences.items.map((item) => (
                    <li key={item.key}>
                      <code>{item.key}</code> = {item.value}
                      <small>更新于 {item.updated_at} · 不影响金额、结论与权限</small>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="memory-empty">尚未设置个人展示偏好。</p>
              )}
            </section>
            <section className="memory-category memory-wide" aria-label="企业规则">
              <h3>
                {overview.categories.company_rules.label}
                <span className="badge approved">需另一人批准</span>
              </h3>
              <p>{overview.categories.company_rules.boundary}</p>
              {overview.resolution.conflicts.length > 0 && (
                <div className="memory-conflicts" role="alert">
                  <strong>同名规则定义冲突，全部不采用，不按票数或版本自动择优：</strong>
                  <ul>
                    {overview.resolution.conflicts.map((conflict) => (
                      <li key={conflict.rule_key}>
                        <code>{conflict.rule_key}</code>：{conflict.message}
                        <span>
                          候选：
                          {conflict.candidates
                            .map(
                              (candidate) =>
                                `「${candidate.title ?? candidate.id}」v${candidate.version}（${candidate.origin === 'group_grant' ? '授权集团政策' : '本企业规则'}）`,
                            )
                            .join('、')}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {overview.resolution.excluded.length > 0 && (
                <details className="memory-excluded">
                  <summary>未生效与排除依据（{overview.resolution.excluded.length}）</summary>
                  <ul>
                    {overview.resolution.excluded.map((item) => (
                      <li key={`${item.id}:${item.reason}`}>
                        <strong>{item.title ?? item.rule_key}</strong> v{item.version} ·{' '}
                        <code>{item.rule_key}</code>：{memoryStateLabel(item.reason)} —{' '}
                        {item.detail}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
              {overview.categories.company_rules.items.length ? (
                <div className="memory-rule-list">
                  {overview.categories.company_rules.items.map((rule) => {
                    const stateTone = memoryStateTone(rule.resolution_state);
                    const lifecycle = rule.lifecycle;
                    const scopeType = rule.scope_type ?? lifecycle?.scope_type ?? 'company';
                    const evaluation = evaluations[rule.id] ?? rule.evaluation;
                    const evaluationState =
                      rule.evaluation_state ?? lifecycle?.evaluation_state ?? 'not_evaluated';
                    return (
                      <article
                        className={`memory-rule-card state-${stateTone}`}
                        key={rule.id}
                        data-rule-id={rule.id}
                      >
                        <div className="memory-rule-head">
                          <div>
                            <strong>{rule.title}</strong>
                            <code>{rule.rule_key}</code>
                          </div>
                          <div className="memory-badges">
                            <span className="badge muted">v{rule.version}</span>
                            <span
                              className={`badge ${rule.status === 'approved' ? 'approved' : 'muted'}`}
                            >
                              {memoryRuleStatusLabels[rule.status] ?? rule.status}
                            </span>
                            <span className={`badge ${stateTone}`}>
                              {memoryStateLabel(rule.resolution_state)}
                            </span>
                          </div>
                        </div>
                        <p className="memory-rule-scope">
                          {memoryScopeSummary({
                            scope_type: scopeType,
                            book_id: rule.book_id ?? lifecycle?.book_id,
                            period_from: rule.period_from ?? lifecycle?.period_from,
                            period_to: rule.period_to ?? lifecycle?.period_to,
                            effective_from: rule.effective_from ?? lifecycle?.effective_from,
                            expires_at: rule.expires_at ?? lifecycle?.expires_at,
                          })}
                        </p>
                        <p className="memory-rule-payload">{memoryPayloadSummary(rule.payload)}</p>
                        <p className="memory-rule-meta">
                          责任人 {rule.owner_id ?? lifecycle?.owner_id ?? '—'} · 来源{' '}
                          {memorySourceLabels[
                            rule.source_type ?? lifecycle?.source_type ?? 'manual'
                          ] ?? rule.source_type}
                          {(rule.proposed_by ?? lifecycle?.proposed_by)
                            ? ` · 提议人 ${rule.proposed_by ?? lifecycle?.proposed_by}`
                            : ''}
                          {(rule.approved_by ?? lifecycle?.approved_by)
                            ? ` · 批准人 ${rule.approved_by ?? lifecycle?.approved_by}（${rule.approved_at ?? lifecycle?.approved_at ?? ''}）`
                            : ''}
                          {` · ${memoryEvaluationLabels[evaluationState] ?? evaluationState}`}
                        </p>
                        {rule.invalidation_reason && (
                          <p className="memory-rule-revoked">
                            撤销/失效原因：{rule.invalidation_reason}
                          </p>
                        )}
                        {evaluation &&
                          (evaluation.failures?.length || evaluation.passed !== undefined) && (
                            <div
                              className={`memory-evaluation ${evaluation.passed ? 'passed' : 'failed'}`}
                            >
                              离线评测：{evaluation.passed ? '通过' : '未通过'}
                              {evaluation.failures?.map((failure, index) => (
                                <p key={index}>{failure.reason}</p>
                              ))}
                            </div>
                          )}
                        {overview.can_manage && (
                          <div className="memory-rule-actions">
                            {rule.status === 'proposed' && (
                              <>
                                <button
                                  className="button secondary small"
                                  disabled={busy}
                                  onClick={() => void evaluateRule(rule)}
                                >
                                  离线评测
                                </button>
                                <button
                                  className="button primary small"
                                  disabled={busy}
                                  onClick={() => void approveRule(rule)}
                                >
                                  批准
                                </button>
                              </>
                            )}
                            {(rule.status === 'proposed' || rule.status === 'approved') &&
                              (retireId === rule.id ? (
                                <div className="memory-inline-command">
                                  <input
                                    value={retireReason}
                                    onChange={(event) => setRetireReason(event.target.value)}
                                    aria-label={`撤销原因 ${rule.title}`}
                                    placeholder="填写撤销原因（至少 2 个字）"
                                    maxLength={500}
                                  />
                                  <button
                                    className="button danger small"
                                    disabled={busy || retireReason.trim().length < 2}
                                    onClick={() => void retireRule(rule)}
                                  >
                                    确认撤销
                                  </button>
                                  <button
                                    className="button secondary small"
                                    disabled={busy}
                                    onClick={() => {
                                      setRetireId('');
                                      setRetireReason('');
                                    }}
                                  >
                                    取消
                                  </button>
                                </div>
                              ) : (
                                <button
                                  className="button secondary small"
                                  disabled={busy}
                                  onClick={() => {
                                    setRetireId(rule.id);
                                    setRetireReason('');
                                  }}
                                >
                                  撤销
                                </button>
                              ))}
                          </div>
                        )}
                      </article>
                    );
                  })}
                </div>
              ) : (
                <p className="memory-empty">尚未提议企业规则或集团政策。</p>
              )}
              {overview.can_manage && (
                <form
                  className="memory-rule-form"
                  aria-label="提议企业规则或集团政策"
                  onSubmit={submitRule}
                >
                  <h4>提议企业规则 / 集团政策</h4>
                  <p>
                    规则只能承载匹配路由与提示，不能填写金额、阈值或费率；提议后须由另一名有权者批准，撤销后立即停止生效。
                  </p>
                  <div className="memory-form-grid">
                    <label>
                      规则范围
                      <select
                        aria-label="规则范围"
                        value={ruleForm.scope_type}
                        onChange={(event) =>
                          setRuleForm((value) => ({ ...value, scope_type: event.target.value }))
                        }
                      >
                        <option value="company">企业规则（本企业内生效）</option>
                        <option value="group">集团政策（仅显式授权企业可用）</option>
                      </select>
                    </label>
                    <label>
                      记忆标识
                      <input
                        aria-label="记忆标识"
                        value={ruleForm.rule_key}
                        onChange={(event) =>
                          setRuleForm((value) => ({ ...value, rule_key: event.target.value }))
                        }
                        placeholder="如 bank_fee_hint"
                        maxLength={60}
                        required
                      />
                    </label>
                    <label>
                      规则标题
                      <input
                        aria-label="规则标题"
                        value={ruleForm.title}
                        onChange={(event) =>
                          setRuleForm((value) => ({ ...value, title: event.target.value }))
                        }
                        placeholder="如 手续费优先路由到财务费用"
                        maxLength={60}
                        required
                      />
                    </label>
                    <label>
                      路由提示
                      <input
                        aria-label="路由提示"
                        value={ruleForm.note}
                        onChange={(event) =>
                          setRuleForm((value) => ({ ...value, note: event.target.value }))
                        }
                        placeholder="仅提示处理顺序，不替代当前事实"
                        maxLength={120}
                      />
                    </label>
                    <label>
                      标签（逗号分隔）
                      <input
                        aria-label="标签（逗号分隔）"
                        value={ruleForm.tags}
                        onChange={(event) =>
                          setRuleForm((value) => ({ ...value, tags: event.target.value }))
                        }
                        placeholder="银行,手续费"
                      />
                    </label>
                    <label>
                      匹配关键词
                      <input
                        aria-label="匹配关键词"
                        value={ruleForm.keyword}
                        onChange={(event) =>
                          setRuleForm((value) => ({ ...value, keyword: event.target.value }))
                        }
                        placeholder="如 手续费"
                      />
                    </label>
                    <label>
                      匹配流程类型
                      <input
                        aria-label="匹配流程类型"
                        value={ruleForm.process_kind}
                        onChange={(event) =>
                          setRuleForm((value) => ({ ...value, process_kind: event.target.value }))
                        }
                        placeholder="可选"
                      />
                    </label>
                    <label>
                      匹配科目编码
                      <input
                        aria-label="匹配科目编码"
                        value={ruleForm.account_code}
                        onChange={(event) =>
                          setRuleForm((value) => ({ ...value, account_code: event.target.value }))
                        }
                        placeholder="可选"
                      />
                    </label>
                    <label>
                      适用期间起（YYYY-MM）
                      <input
                        aria-label="适用期间起"
                        value={ruleForm.period_from}
                        onChange={(event) =>
                          setRuleForm((value) => ({ ...value, period_from: event.target.value }))
                        }
                        placeholder="可选"
                        pattern="20[0-9]{2}-(0[1-9]|1[0-2])"
                      />
                    </label>
                    <label>
                      适用期间止（YYYY-MM）
                      <input
                        aria-label="适用期间止"
                        value={ruleForm.period_to}
                        onChange={(event) =>
                          setRuleForm((value) => ({ ...value, period_to: event.target.value }))
                        }
                        placeholder="可选"
                        pattern="20[0-9]{2}-(0[1-9]|1[0-2])"
                      />
                    </label>
                    <label>
                      过期时间（可选，ISO 或日期）
                      <input
                        aria-label="规则过期时间"
                        value={ruleForm.expires_at}
                        onChange={(event) =>
                          setRuleForm((value) => ({ ...value, expires_at: event.target.value }))
                        }
                        placeholder="如 2026-12-31"
                      />
                    </label>
                    {ruleForm.scope_type === 'company' && (
                      <label className="memory-check">
                        <input
                          type="checkbox"
                          aria-label="限定当前账套"
                          checked={ruleForm.restrict_book}
                          onChange={(event) =>
                            setRuleForm((value) => ({
                              ...value,
                              restrict_book: event.target.checked,
                            }))
                          }
                        />
                        限定当前账套{bookId ? ` ${bookId}` : ''}
                      </label>
                    )}
                  </div>
                  <button className="button primary small" disabled={busy} type="submit">
                    提交规则提议
                  </button>
                </form>
              )}
            </section>
            <section className="memory-category memory-wide" aria-label="集团政策">
              <h3>
                {groupPolicies?.label ?? '集团政策'}
                <span className="badge muted">显式授权跨企业共享</span>
              </h3>
              <p>{groupPolicies?.boundary}</p>
              {overview.can_manage && eligiblePolicies.length > 0 && (
                <form
                  className="memory-grant-form"
                  aria-label="授权集团政策给目标企业"
                  onSubmit={grantPolicy}
                >
                  <h4>授权集团政策给目标企业</h4>
                  <p>仅已批准的集团政策可授权，且只能授权给本事务所内的其他企业。</p>
                  <div className="memory-form-grid">
                    <label>
                      选择集团政策
                      <select
                        aria-label="选择集团政策"
                        value={grantForm.policy_id}
                        onChange={(event) =>
                          setGrantForm((value) => ({ ...value, policy_id: event.target.value }))
                        }
                        required
                      >
                        <option value="">请选择</option>
                        {eligiblePolicies.map((policy) => (
                          <option key={policy.id} value={policy.id}>
                            {policy.title}（{policy.rule_key} v{policy.version}）
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      被授权企业 ID
                      <input
                        aria-label="被授权企业 ID"
                        value={grantForm.grantee_company_id}
                        onChange={(event) =>
                          setGrantForm((value) => ({
                            ...value,
                            grantee_company_id: event.target.value,
                          }))
                        }
                        placeholder="必须为本事务所其他企业"
                        required
                      />
                    </label>
                    <label>
                      授权到期时间（可选）
                      <input
                        aria-label="授权到期时间"
                        value={grantForm.expires_at}
                        onChange={(event) =>
                          setGrantForm((value) => ({ ...value, expires_at: event.target.value }))
                        }
                        placeholder="如 2026-12-31"
                      />
                    </label>
                  </div>
                  <button className="button primary small" disabled={busy} type="submit">
                    授权给目标企业
                  </button>
                </form>
              )}
              <div className="memory-grant-columns">
                <div>
                  <h4>授出政策记录（{groupPolicies?.outbound.length ?? 0}）</h4>
                  {groupPolicies?.outbound.length ? (
                    groupPolicies.outbound.map((grant) => {
                      const grantId = grant.grant_id || grant.id;
                      return (
                        <article className="memory-grant-card" key={grantId}>
                          <div className="memory-rule-head">
                            <div>
                              <strong>{grant.policy?.title ?? '集团政策'}</strong>
                              <code>{grant.policy?.rule_key}</code>
                            </div>
                            <div className="memory-badges">
                              <span className="badge muted">v{grant.policy?.version}</span>
                              <span
                                className={`badge ${grant.status === 'active' ? 'approved' : 'muted'}`}
                              >
                                {memoryStateLabel(grant.status)}
                              </span>
                              <span className={`badge ${memoryStateTone(grant.resolution_state)}`}>
                                {memoryStateLabel(grant.resolution_state)}
                              </span>
                            </div>
                          </div>
                          <p className="memory-rule-meta">
                            授出至企业 {grant.grantee_company_id} · 授权人 {grant.granted_by ?? '—'}{' '}
                            · 授权时间 {grant.granted_at ?? '—'} · 到期 {grant.expires_at ?? '长期'}
                          </p>
                          {grant.revocation_reason && (
                            <p className="memory-rule-revoked">
                              撤销原因：{grant.revocation_reason}（{grant.revoked_at}）
                            </p>
                          )}
                          {overview.can_manage &&
                            grant.status === 'active' &&
                            (revokeId === grantId ? (
                              <div className="memory-inline-command">
                                <input
                                  value={revokeReason}
                                  onChange={(event) => setRevokeReason(event.target.value)}
                                  aria-label={`撤销授权原因 ${grant.policy?.title ?? grantId}`}
                                  placeholder="填写撤销授权原因（至少 2 个字）"
                                  maxLength={500}
                                />
                                <button
                                  className="button danger small"
                                  disabled={busy || revokeReason.trim().length < 2}
                                  onClick={() => void revokeGrant(grant)}
                                >
                                  确认撤销授权
                                </button>
                                <button
                                  className="button secondary small"
                                  disabled={busy}
                                  onClick={() => {
                                    setRevokeId('');
                                    setRevokeReason('');
                                  }}
                                >
                                  取消
                                </button>
                              </div>
                            ) : (
                              <div className="memory-rule-actions">
                                <button
                                  className="button secondary small"
                                  disabled={busy}
                                  onClick={() => {
                                    setRevokeId(grantId);
                                    setRevokeReason('');
                                  }}
                                >
                                  撤销授权
                                </button>
                              </div>
                            ))}
                        </article>
                      );
                    })
                  ) : (
                    <p className="memory-empty">尚未授出集团政策。</p>
                  )}
                </div>
                <div>
                  <h4>受入政策（{groupPolicies?.inbound.length ?? 0}）</h4>
                  {groupPolicies?.inbound.length ? (
                    groupPolicies.inbound.map((grant) => {
                      const grantId = grant.grant_id || grant.id;
                      return (
                        <article className="memory-grant-card" key={grantId}>
                          <div className="memory-rule-head">
                            <div>
                              <strong>{grant.policy?.title ?? '集团政策'}</strong>
                              <code>{grant.policy?.rule_key}</code>
                            </div>
                            <div className="memory-badges">
                              <span className="badge muted">v{grant.policy?.version}</span>
                              <span
                                className={`badge ${grant.status === 'active' ? 'approved' : 'muted'}`}
                              >
                                {memoryStateLabel(grant.status)}
                              </span>
                              <span className={`badge ${memoryStateTone(grant.resolution_state)}`}>
                                {memoryStateLabel(grant.resolution_state)}
                              </span>
                            </div>
                          </div>
                          <p className="memory-rule-meta">
                            授权方企业{' '}
                            {grant.grantor_company_id ?? grant.authorization?.grantor_company_id} ·
                            到期 {grant.expires_at ?? '长期'} · 授权状态{' '}
                            {memoryStateLabel(grant.status)}
                          </p>
                          {grant.revocation_reason && (
                            <p className="memory-rule-revoked">
                              撤销原因：{grant.revocation_reason}（{grant.revoked_at}）
                            </p>
                          )}
                          {grant.payload ? (
                            <p className="memory-rule-payload">
                              {memoryPayloadSummary(grant.payload)}
                            </p>
                          ) : (
                            <p className="memory-rule-meta">当前未生效，不向本企业展示政策内容。</p>
                          )}
                        </article>
                      );
                    })
                  ) : (
                    <p className="memory-empty">暂无其他企业授权给本企业的集团政策。</p>
                  )}
                </div>
              </div>
            </section>
            <section className="memory-category memory-wide" aria-label="历史案例">
              <h3>
                {overview.categories.historical_cases.label}
                <span className="badge muted">仅建议参考 · 不是事实</span>
              </h3>
              <p>{overview.categories.historical_cases.boundary}</p>
              <p className="memory-rule-meta">
                共 {overview.categories.historical_cases.total} 条已审核案例；最近{' '}
                {overview.categories.historical_cases.items.length}{' '}
                条仅作建议参考，经人工审核后才能转为规则候选并再次审批。
              </p>
              {overview.categories.historical_cases.items.length > 0 && (
                <ul className="memory-plain-list">
                  {overview.categories.historical_cases.items.slice(0, 5).map((item) => (
                    <li key={item.id}>
                      账套 {item.book_id} · 期间 {item.period} · 审核版本 v{item.approved_version}
                      {item.corrected ? ' · 经会计修正' : ''}
                      <small>
                        审核人 {item.reviewed_by} · {item.created_at} · 仅建议参考，不作为当前事实
                      </small>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
          <ul className="memory-boundaries">
            {overview.boundaries.map((boundary) => (
              <li key={boundary}>{boundary}</li>
            ))}
          </ul>
        </>
      ) : (
        <p className="memory-empty">暂无记忆治理数据，请读取最新状态。</p>
      )}
    </section>
  );
}
