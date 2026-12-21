import { KernelHistory } from './agent-runtime/KernelHistory';
import { useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import { newIdempotencyKey } from './pool-types';
import type { Book, Session } from './types';
import { BusinessInvestigationPanel } from './BusinessInvestigationPanel';
import {
  agentEvalFindingStatusLabels,
  agentEvalGateStatusLabels,
  agentEvalGradeLabels,
  agentEvalQuery,
  agentEvalRatioText,
  agentEvalRateText,
  agentEvalRunStatusLabels,
  agentEvalSourceLabels,
  agentEvalTabs,
  isAgentEvalPeriod,
  parseAgentEvalCases,
  type AgentEvalCaseResult,
  type AgentEvalCheck,
  type AgentEvalGrade,
  type AgentEvalOpsDashboard,
  type AgentEvalRatio,
  type AgentEvalReport,
  type AgentEvalReportCreateResult,
  type AgentEvalReportDetail,
  type AgentEvalReportList,
  type AgentEvalResult,
  type AgentEvalRun,
  type AgentEvalRunCreateResult,
  type AgentEvalRunDetail,
  type AgentEvalRunList,
  type AgentEvalSet,
  type AgentEvalSetCreateResult,
  type AgentEvalSetDetail,
  type AgentEvalSetList,
  type AgentEvalSetVersion,
  type AgentEvalTab,
  type AgentEvalTaskMetrics,
  type AgentEvalVersionCreateResult,
  type AgentQualityBatch,
  type AgentQualityBatchCreateResult,
  type AgentQualityBatchDetail,
  type AgentQualityBatchList,
  type AgentQualityReviewResult,
  type AgentQualitySample,
  type AgentReplayResponse,
  type AgentReplayStep,
  type AgentRunList,
} from './agent-eval-types';
import './agent-eval.css';

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function formatJson(value: unknown): string {
  return JSON.stringify(value ?? null, null, 2);
}

function formatCounts(
  counts: Record<string, number> | undefined,
  labels: Record<string, string> = {},
): string {
  const entries = Object.entries(counts ?? {});
  if (!entries.length) return '无';
  return entries.map(([key, value]) => `${labels[key] ?? key} ${value}`).join(' · ');
}

function parseOptionalUnit(value: string, label: string): number | undefined {
  const trimmed = value.trim();
  if (!trimmed) return undefined;
  const num = Number(trimmed);
  if (!Number.isFinite(num) || num < 0 || num > 1) {
    throw new Error(`${label}须为 0 到 1 之间的数字。`);
  }
  return num;
}

function JsonDetails({ summary, value }: { summary: string; value: unknown }) {
  return (
    <details className="aev-details">
      <summary>{summary}</summary>
      <pre className="aev-pre">{formatJson(value)}</pre>
    </details>
  );
}

function RatioLine({ label, ratio }: { label: string; ratio: AgentEvalRatio | null | undefined }) {
  return (
    <div className="aev-metric">
      <span className="aev-metric-label">{label}</span>
      <strong>{agentEvalRatioText(ratio)}</strong>
    </div>
  );
}

function CheckTable({ checks }: { checks: AgentEvalCheck[] }) {
  if (!checks.length) return <p className="dw-hint">暂无门槛检查。</p>;
  return (
    <div className="aev-table-wrap">
      <table className="aev-table">
        <thead>
          <tr>
            <th>指标</th>
            <th>当前值</th>
            <th>分子/分母</th>
            <th>规则</th>
            <th>状态</th>
          </tr>
        </thead>
        <tbody>
          {checks.map((check) => (
            <tr key={check.metric}>
              <td>{check.label}</td>
              <td>{agentEvalRateText(check.value)}</td>
              <td>
                {check.numerator}/{check.denominator}
              </td>
              <td>
                {check.rule} {check.threshold}
              </td>
              <td>
                <span className={`aev-badge aev-status-${check.status}`}>{check.status_label}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function TaskMetricsTable({ byTask }: { byTask: Record<string, AgentEvalTaskMetrics> }) {
  const entries = Object.values(byTask ?? {});
  if (!entries.length) return <p className="dw-hint">暂无按任务细分。</p>;
  return (
    <div className="aev-table-wrap">
      <table className="aev-table">
        <thead>
          <tr>
            <th>任务</th>
            <th>正例</th>
            <th>反例</th>
            <th>准确率</th>
            <th>召回率</th>
            <th>误拦截率</th>
            <th>误接受率</th>
          </tr>
        </thead>
        <tbody>
          {entries.map((item) => (
            <tr key={item.task_type}>
              <td>{item.task_label}</td>
              <td>{item.positive_count}</td>
              <td>{item.negative_count}</td>
              <td>{agentEvalRatioText(item.accuracy)}</td>
              <td>{agentEvalRatioText(item.recall)}</td>
              <td>{agentEvalRatioText(item.false_block_rate)}</td>
              <td>{agentEvalRatioText(item.false_accept_rate)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CaseTable({ cases }: { cases: AgentEvalCaseResult[] }) {
  if (!cases.length) return <p className="dw-hint">暂无逐用例结果。</p>;
  return (
    <div className="aev-table-wrap">
      <table className="aev-table">
        <thead>
          <tr>
            <th>用例</th>
            <th>任务</th>
            <th>标注</th>
            <th>规则输出</th>
            <th>一致</th>
            <th>说明</th>
          </tr>
        </thead>
        <tbody>
          {cases.map((item) => (
            <tr key={item.id}>
              <td>{item.id}</td>
              <td>{item.task_label}</td>
              <td>{item.expected}</td>
              <td>{item.predicted}</td>
              <td>{item.matched ? '是' : '否'}</td>
              <td>{item.description}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function OperationResult({ result, resultSha }: { result: AgentEvalResult; resultSha?: string }) {
  const confusion = result.confusion_matrix;
  return (
    <div className="aev-result" aria-label="评测结果">
      <div className="aev-section-head">
        <div>
          <h4>
            评测结果{' '}
            <span className={`aev-badge aev-status-${result.status}`}>{result.status_label}</span>
          </h4>
          <p className="dw-hint">
            样本 {result.case_count} 条（正例 {result.positive_count} / 反例 {result.negative_count}
            ）；确定性重算，不调用模型、不使用真实数据
            {resultSha ? `；结果指纹 ${resultSha}` : ''}。
          </p>
        </div>
      </div>
      <div className="aev-metric-grid">
        <RatioLine label="准确率" ratio={result.metrics.accuracy} />
        <RatioLine label="召回率" ratio={result.metrics.recall} />
        <RatioLine label="误拦截率" ratio={result.metrics.false_block_rate} />
        <RatioLine label="误接受率" ratio={result.metrics.false_accept_rate} />
        <RatioLine label="精确率" ratio={result.metrics.precision} />
      </div>
      <p className="dw-hint">
        混淆矩阵：TP {confusion.tp} · FP {confusion.fp} · FN {confusion.fn} · TN {confusion.tn}
        （正类=自动建议/通过；分母为 0 显示 —，不计为 0%）。
      </p>
      <h4>门槛检查</h4>
      <CheckTable checks={result.checks} />
      <h4>按任务细分</h4>
      <TaskMetricsTable byTask={result.by_task} />
      <h4>逐用例结果</h4>
      <details className="aev-details">
        <summary>展开 {result.cases.length} 条用例</summary>
        <CaseTable cases={result.cases} />
      </details>
      <p className="dw-hint">
        治理说明：评测结果只用于门槛判断与人工评审，不自动修改模型治理、权限或 L3
        白名单；门槛未通过或样本不足时拦截自动放权。
      </p>
      <JsonDetails summary="口径说明与定义" value={result.definitions} />
    </div>
  );
}

function OperationsPanel({ session, book }: { session: Session; book: Book }) {
  const [data, setData] = useState<AgentEvalOpsDashboard | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    api<AgentEvalOpsDashboard>(
      `/agent-eval/operations${agentEvalQuery({ book_id: book.id })}`,
      session,
      { signal: controller.signal },
    )
      .then((value) => {
        if (!controller.signal.aborted) setData(value);
      })
      .catch((err: unknown) => {
        if (!isAbort(err)) setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [book.id, revision, session]);

  return (
    <section className="aev-section" aria-label="运营看板">
      <KernelHistory
        key={session.scope_key + book.id}
        session={session}
        company={book.company_id || ''}
        bookId={book.id}
        revision={revision}
        readOnly
      />
      <div className="aev-section-head">
        <div>
          <h3>运营看板</h3>
          <p className="dw-hint">
            只读事实重算：不调用模型、不自动授予权限、不自动扩张
            L3；低质量或超预算时由门槛拦截自动放权。
          </p>
        </div>
        <button type="button" className="dw-secondary" onClick={() => setRevision((v) => v + 1)}>
          刷新
        </button>
      </div>
      {error ? (
        <p className="dw-error" role="alert">
          {error}
        </p>
      ) : null}
      {loading ? <p role="status">正在加载运营看板…</p> : null}
      {data ? (
        <>
          {data.model_used ? (
            <p className="dw-error" role="alert">
              服务端声明使用了模型；运营看板仅允许事实重算，请核查。
            </p>
          ) : null}
          <div className="aev-metric-grid">
            <RatioLine label="运行成功率" ratio={data.runs.success_rate} />
            <RatioLine label="运行降级率" ratio={data.runs.degraded_rate} />
            <RatioLine label="运行失败率" ratio={data.runs.failure_rate} />
            <RatioLine label="人工接管率" ratio={data.runs.takeover_rate} />
            <RatioLine label="发现自动建议占比" ratio={data.findings.auto_share} />
            <RatioLine label="复核准确率" ratio={data.reviews.accuracy} />
            <RatioLine label="复核修正率" ratio={data.reviews.correction_rate} />
            <RatioLine label="动作确认成功率" ratio={data.actions.confirmation_success_rate} />
          </div>
          <div className="aev-columns">
            <div className="aev-card">
              <h4>运行与发现</h4>
              <p className="dw-hint">
                运行 {data.runs.total} 次（
                {formatCounts(data.runs.by_status, agentEvalRunStatusLabels)}
                ）；终态 {data.runs.terminal} 次。
              </p>
              <p className="dw-hint">
                发现 {data.findings.total} 条（
                {formatCounts(data.findings.by_status, agentEvalFindingStatusLabels)}
                ）；待处理 {data.findings.open} 条；带写动作 {data.findings.with_actions}{' '}
                条；仅人工复核 {data.findings.manual_only} 条。
              </p>
              <p className="dw-hint">
                复核 {data.reviews.total} 条（{formatCounts(data.reviews.by_decision)}）；动作{' '}
                {data.actions.total} 个（{formatCounts(data.actions.by_status)}）。
              </p>
            </div>
            <div className="aev-card">
              <h4>成本与预算</h4>
              <p className="dw-hint">
                模型网关 {data.cost_budget.mode} ·{' '}
                {data.cost_budget.enabled ? '已启用' : '默认关闭'}
                {' · '}
                {data.cost_budget.within_budget ? '预算内' : '超预算已拦截'} · 调用{' '}
                {data.cost_budget.usage.calls} 次 · Token {data.cost_budget.usage.tokens} ·
                成本（微） {data.cost_budget.usage.cost_micros}
              </p>
              <JsonDetails summary="预算明细" value={data.cost_budget.budget} />
              <p className="dw-hint">
                治理闸门：质量门槛决定是否允许扩张 · 自动授权=
                {data.gates.auto_permission_grant ? '是' : '否'} · 自动扩张 L3=
                {data.gates.auto_l3_expansion ? '是' : '否'} · 自动权限变更{' '}
                {data.auto_permission_changes.length} 项。
              </p>
            </div>
          </div>
          <div className="aev-columns">
            <div className="aev-card">
              <h4>最新合成评测</h4>
              {data.synthetic_evaluation ? (
                <>
                  <p className="dw-hint">
                    运行 {data.synthetic_evaluation.run_id} · 版本 v
                    {data.synthetic_evaluation.set_version} · 样本{' '}
                    {data.synthetic_evaluation.case_count} 条 · 状态{' '}
                    {agentEvalGateStatusLabels[data.synthetic_evaluation.status] ??
                      data.synthetic_evaluation.status}
                  </p>
                  <div className="aev-metric-grid">
                    <RatioLine label="准确率" ratio={data.synthetic_evaluation.accuracy} />
                    <RatioLine label="召回率" ratio={data.synthetic_evaluation.recall} />
                    <RatioLine
                      label="误拦截率"
                      ratio={data.synthetic_evaluation.false_block_rate}
                    />
                    <RatioLine
                      label="误接受率"
                      ratio={data.synthetic_evaluation.false_accept_rate}
                    />
                  </div>
                </>
              ) : (
                <p className="dw-hint">暂无合成评测运行；合成评测门槛按样本不足处理。</p>
              )}
            </div>
            <div className="aev-card">
              <h4>抽样质检与月报</h4>
              <p className="dw-hint">
                最新批次：
                {data.quality_sampling.latest_batch
                  ? `${data.quality_sampling.latest_batch.period} · ${data.quality_sampling.latest_batch.status_label} · 抽样 ${data.quality_sampling.latest_batch.sampled_count} 条 · 质量合格率 ${agentEvalRatioText(data.quality_sampling.latest_batch.quality_pass_rate)}`
                  : '暂无抽样批次'}
              </p>
              <p className="dw-hint">
                最新月报：
                {data.quality_sampling.latest_report
                  ? `${data.quality_sampling.latest_report.period} · v${data.quality_sampling.latest_report.version} · ${data.quality_sampling.latest_report.status_label}`
                  : '暂无质量报告'}
              </p>
            </div>
          </div>
          <JsonDetails summary="口径说明" value={data.definitions} />
          <p className="dw-hint">生成时间：{data.generated_at}</p>
        </>
      ) : null}
    </section>
  );
}

function EvaluationPanel({ session, book }: { session: Session; book: Book }) {
  const [sets, setSets] = useState<AgentEvalSet[]>([]);
  const [runs, setRuns] = useState<AgentEvalRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [revision, setRevision] = useState(0);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [source, setSource] = useState<'synthetic' | 'redacted_samples'>('synthetic');
  const [authorizationRef, setAuthorizationRef] = useState('');
  const [casesText, setCasesText] = useState('');
  const [versionSetId, setVersionSetId] = useState('');
  const [versionCases, setVersionCases] = useState('');
  const [versionNote, setVersionNote] = useState('');
  const [runSetId, setRunSetId] = useState('');
  const [runVersion, setRunVersion] = useState('');
  const [minAccuracy, setMinAccuracy] = useState('');
  const [minRecall, setMinRecall] = useState('');
  const [maxFalseBlock, setMaxFalseBlock] = useState('');
  const [maxFalseAccept, setMaxFalseAccept] = useState('');
  const [setDetail, setSetDetail] = useState<AgentEvalSetDetail | null>(null);
  const [runDetail, setRunDetail] = useState<AgentEvalRunDetail | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    Promise.all([
      api<AgentEvalSetList>(
        `/agent-eval/sets${agentEvalQuery({ book_id: book.id, limit: 50 })}`,
        session,
        { signal: controller.signal },
      ),
      api<AgentEvalRunList>(
        `/agent-eval/runs${agentEvalQuery({ book_id: book.id, limit: 20 })}`,
        session,
        { signal: controller.signal },
      ),
    ])
      .then(([setList, runList]) => {
        if (controller.signal.aborted) return;
        setSets(setList.eval_sets);
        setRuns(runList.runs);
      })
      .catch((err: unknown) => {
        if (!isAbort(err)) setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [book.id, revision, session]);

  const activeRunSet = runSetId || sets[0]?.id || '';
  const activeVersionSet = versionSetId || sets[0]?.id || '';

  async function createSet() {
    setError('');
    setNotice('');
    if (name.trim().length < 2) {
      setError('评测集名称至少 2 个字符。');
      return;
    }
    let cases: Record<string, unknown>[] = [];
    try {
      cases = parseAgentEvalCases(casesText);
    } catch (err: unknown) {
      setError(errorMessage(err));
      return;
    }
    if (source === 'redacted_samples') {
      if (authorizationRef.trim().length < 4) {
        setError('使用已授权脱敏样本时，授权编号至少 4 个字符。');
        return;
      }
      if (!cases.length) {
        setError('使用已授权脱敏样本时，必须提供用例 JSON。');
        return;
      }
    }
    setBusy(true);
    try {
      const result = await api<AgentEvalSetCreateResult>('/agent-eval/sets', session, {
        method: 'POST',
        body: {
          book_id: book.id,
          name: name.trim(),
          description: description.trim(),
          source,
          authorization_ref: authorizationRef.trim(),
          cases,
          idempotency_key: newIdempotencyKey(),
        },
      });
      setNotice(
        `已保存评测集「${result.eval_set.name}」v${result.version.version}（${result.version.case_count} 条用例）。`,
      );
      setName('');
      setDescription('');
      setAuthorizationRef('');
      setCasesText('');
      setRevision((v) => v + 1);
    } catch (err: unknown) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function createVersion() {
    setError('');
    setNotice('');
    if (!activeVersionSet) {
      setError('请先创建或选择评测集。');
      return;
    }
    let cases: Record<string, unknown>[] = [];
    try {
      cases = parseAgentEvalCases(versionCases);
    } catch (err: unknown) {
      setError(errorMessage(err));
      return;
    }
    if (!cases.length) {
      setError('新版本必须提供至少 1 条用例。');
      return;
    }
    setBusy(true);
    try {
      const result = await api<AgentEvalVersionCreateResult>(
        `/agent-eval/sets/${encodeURIComponent(activeVersionSet)}/versions`,
        session,
        {
          method: 'POST',
          body: {
            cases,
            note: versionNote.trim(),
            idempotency_key: newIdempotencyKey(),
          },
        },
      );
      setNotice(`已保存 v${result.version.version}（${result.version.case_count} 条用例）。`);
      setVersionCases('');
      setVersionNote('');
      setRevision((v) => v + 1);
      setSetDetail(null);
    } catch (err: unknown) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function runEvaluation() {
    setError('');
    setNotice('');
    if (!activeRunSet) {
      setError('请先创建或选择评测集。');
      return;
    }
    let version: number | undefined;
    if (runVersion.trim()) {
      version = Number(runVersion.trim());
      if (!Number.isInteger(version) || version < 1) {
        setError('版本号须为正整数。');
        return;
      }
    }
    let thresholds: Record<string, number> | undefined;
    try {
      const parsed: Record<string, number> = {};
      const accuracy = parseOptionalUnit(minAccuracy, '最低准确率');
      const recall = parseOptionalUnit(minRecall, '最低召回率');
      const falseBlock = parseOptionalUnit(maxFalseBlock, '最高误拦截率');
      const falseAccept = parseOptionalUnit(maxFalseAccept, '最高误接受率');
      if (accuracy !== undefined) parsed.min_accuracy = accuracy;
      if (recall !== undefined) parsed.min_recall = recall;
      if (falseBlock !== undefined) parsed.max_false_block_rate = falseBlock;
      if (falseAccept !== undefined) parsed.max_false_accept_rate = falseAccept;
      if (Object.keys(parsed).length) thresholds = parsed;
    } catch (err: unknown) {
      setError(errorMessage(err));
      return;
    }
    setBusy(true);
    try {
      const result = await api<AgentEvalRunCreateResult>('/agent-eval/runs', session, {
        method: 'POST',
        body: {
          book_id: book.id,
          set_id: activeRunSet,
          version,
          thresholds,
          idempotency_key: newIdempotencyKey(),
        },
      });
      setRunDetail({
        run: result.run,
        result: result.result,
        definitions: result.result.definitions ?? {},
        model_used: result.model_used,
      });
      setNotice(
        `评测运行已完成（${result.run.status_label}），${result.result.case_count} 条用例确定性重算。`,
      );
      setRevision((v) => v + 1);
    } catch (err: unknown) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function showSet(setId: string) {
    setError('');
    try {
      const detail = await api<AgentEvalSetDetail>(
        `/agent-eval/sets/${encodeURIComponent(setId)}`,
        session,
      );
      setSetDetail(detail);
    } catch (err: unknown) {
      setError(errorMessage(err));
    }
  }

  async function showRun(runId: string) {
    setError('');
    try {
      const detail = await api<AgentEvalRunDetail>(
        `/agent-eval/runs/${encodeURIComponent(runId)}`,
        session,
      );
      setRunDetail(detail);
    } catch (err: unknown) {
      setError(errorMessage(err));
    }
  }

  return (
    <section className="aev-section" aria-label="评测集与运行">
      <div className="aev-section-head">
        <div>
          <h3>评测集与运行</h3>
          <p className="dw-hint">
            评测集版本化保存、运行逐条确定性重算：不调用模型、不使用真实数据、不自动修改权限或 L3
            白名单。
          </p>
        </div>
        <button type="button" className="dw-secondary" onClick={() => setRevision((v) => v + 1)}>
          刷新
        </button>
      </div>
      {error ? (
        <p className="dw-error" role="alert">
          {error}
        </p>
      ) : null}
      {notice ? (
        <p className="dw-hint" role="status">
          {notice}
        </p>
      ) : null}
      {loading ? <p role="status">正在加载评测集与运行记录…</p> : null}
      {!loading && !sets.length && !runs.length ? (
        <p className="dw-empty">暂无评测集与运行记录，请先创建评测集。</p>
      ) : null}

      <div className="aev-card">
        <h4>新建评测集</h4>
        <div className="aev-form">
          <div className="aev-row">
            <label className="dw-field">
              <span>名称</span>
              <input
                value={name}
                onChange={(event) => setName(event.target.value)}
                maxLength={120}
                placeholder="例如：F3 合成回归评测集"
              />
            </label>
            <label className="dw-field">
              <span>说明</span>
              <input
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                maxLength={500}
                placeholder="可选"
              />
            </label>
            <label className="dw-field">
              <span>来源</span>
              <select
                value={source}
                onChange={(event) =>
                  setSource(
                    event.target.value === 'redacted_samples' ? 'redacted_samples' : 'synthetic',
                  )
                }
              >
                <option value="synthetic">{agentEvalSourceLabels.synthetic}</option>
                <option value="redacted_samples">{agentEvalSourceLabels.redacted_samples}</option>
              </select>
            </label>
          </div>
          {source === 'redacted_samples' ? (
            <label className="dw-field">
              <span>授权编号（已授权脱敏样本必填，≥4 字符）</span>
              <input
                value={authorizationRef}
                onChange={(event) => setAuthorizationRef(event.target.value)}
                placeholder="例如：AUTH-2026-001"
              />
            </label>
          ) : null}
          <label className="dw-field">
            <span>
              {source === 'synthetic'
                ? '用例 JSON（留空使用内置 42 条合成标注基线 agent-labeled-baseline-v1）'
                : '用例 JSON（必填；仅允许已授权脱敏样本）'}
            </span>
            <textarea
              rows={5}
              value={casesText}
              onChange={(event) => setCasesText(event.target.value)}
              placeholder='[{"id":"case-1","task_type":"document_classification","polarity":"positive","expected":"auto","description":"合成用例","input":{}}]'
            />
          </label>
          <p className="dw-hint">
            合成评测集不允许包含真实客户 PII；不得编造评测结果或将真实客户数据未经授权写入评测集。
          </p>
          <div className="aev-row">
            <button
              type="button"
              className="dw-primary"
              disabled={busy}
              onClick={() => void createSet()}
            >
              保存评测集
            </button>
          </div>
        </div>
      </div>

      <div className="aev-card">
        <h4>评测集列表</h4>
        {sets.length ? (
          <div className="aev-table-wrap">
            <table className="aev-table">
              <thead>
                <tr>
                  <th>名称</th>
                  <th>来源</th>
                  <th>版本</th>
                  <th>创建时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {sets.map((item) => (
                  <tr key={item.id}>
                    <td>
                      {item.name}
                      {item.description ? (
                        <span className="dw-hint"> — {item.description}</span>
                      ) : null}
                    </td>
                    <td>{item.source_label}</td>
                    <td>
                      v{item.latest_version}（共 {item.version_count} 个版本）
                    </td>
                    <td>{item.created_at}</td>
                    <td>
                      <button
                        type="button"
                        className="dw-link"
                        onClick={() => void showSet(item.id)}
                      >
                        查看版本
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="dw-hint">暂无评测集。</p>
        )}
        {setDetail ? (
          <div className="aev-card">
            <div className="aev-section-head">
              <h4>版本：{setDetail.eval_set.name}</h4>
              <button type="button" className="dw-link" onClick={() => setSetDetail(null)}>
                收起
              </button>
            </div>
            <div className="aev-table-wrap">
              <table className="aev-table">
                <thead>
                  <tr>
                    <th>版本</th>
                    <th>用例数</th>
                    <th>说明</th>
                    <th>脱敏</th>
                    <th>创建时间</th>
                    <th>用例指纹</th>
                  </tr>
                </thead>
                <tbody>
                  {setDetail.versions.map((version: AgentEvalSetVersion) => (
                    <tr key={version.id}>
                      <td>v{version.version}</td>
                      <td>{version.case_count}</td>
                      <td>{version.note || '—'}</td>
                      <td>{String(version.redaction?.policy ?? '—')}</td>
                      <td>{version.created_at}</td>
                      <td>{version.cases_sha256.slice(0, 16)}…</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : null}
      </div>

      <div className="aev-card">
        <h4>新增评测集版本</h4>
        <div className="aev-form">
          <div className="aev-row">
            <label className="dw-field">
              <span>评测集</span>
              <select
                value={activeVersionSet}
                onChange={(event) => setVersionSetId(event.target.value)}
              >
                {sets.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}（v{item.latest_version}）
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>版本说明</span>
              <input
                value={versionNote}
                onChange={(event) => setVersionNote(event.target.value)}
                maxLength={500}
                placeholder="可选"
              />
            </label>
          </div>
          <label className="dw-field">
            <span>新版本用例 JSON（至少 1 条）</span>
            <textarea
              rows={4}
              value={versionCases}
              onChange={(event) => setVersionCases(event.target.value)}
              placeholder='[{"id":"case-2","task_type":"bank_match","polarity":"negative","expected":"manual","description":"无唯一匹配转人工","input":{}}]'
            />
          </label>
          <div className="aev-row">
            <button
              type="button"
              className="dw-primary"
              disabled={busy || !sets.length}
              onClick={() => void createVersion()}
            >
              保存新版本
            </button>
          </div>
        </div>
      </div>

      <div className="aev-card">
        <h4>运行确定性评测</h4>
        <div className="aev-form">
          <div className="aev-row">
            <label className="dw-field">
              <span>评测集</span>
              <select value={activeRunSet} onChange={(event) => setRunSetId(event.target.value)}>
                {sets.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}（v{item.latest_version}）
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>版本（留空使用最新）</span>
              <input
                type="number"
                min={1}
                value={runVersion}
                onChange={(event) => setRunVersion(event.target.value)}
                placeholder="最新"
              />
            </label>
          </div>
          <div className="aev-row">
            <label className="dw-field">
              <span>最低准确率（0–1，留空用默认 0.9）</span>
              <input
                value={minAccuracy}
                onChange={(event) => setMinAccuracy(event.target.value)}
                placeholder="0.9"
              />
            </label>
            <label className="dw-field">
              <span>最低召回率（0–1，留空用默认 0.9）</span>
              <input
                value={minRecall}
                onChange={(event) => setMinRecall(event.target.value)}
                placeholder="0.9"
              />
            </label>
            <label className="dw-field">
              <span>最高误拦截率（0–1，留空用默认 0.1）</span>
              <input
                value={maxFalseBlock}
                onChange={(event) => setMaxFalseBlock(event.target.value)}
                placeholder="0.1"
              />
            </label>
            <label className="dw-field">
              <span>最高误接受率（0–1，留空用默认 0.05）</span>
              <input
                value={maxFalseAccept}
                onChange={(event) => setMaxFalseAccept(event.target.value)}
                placeholder="0.05"
              />
            </label>
          </div>
          <div className="aev-row">
            <button
              type="button"
              className="dw-primary"
              disabled={busy || !sets.length}
              onClick={() => void runEvaluation()}
            >
              运行评测
            </button>
          </div>
        </div>
      </div>

      <div className="aev-card">
        <h4>运行记录</h4>
        {runs.length ? (
          <div className="aev-table-wrap">
            <table className="aev-table">
              <thead>
                <tr>
                  <th>运行</th>
                  <th>版本</th>
                  <th>状态</th>
                  <th>样本</th>
                  <th>准确率</th>
                  <th>召回率</th>
                  <th>创建时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((item) => (
                  <tr key={item.id}>
                    <td>{item.id}</td>
                    <td>v{item.set_version}</td>
                    <td>
                      <span className={`aev-badge aev-status-${item.status}`}>
                        {item.status_label}
                      </span>
                    </td>
                    <td>{item.case_count}</td>
                    <td>{agentEvalRateText(item.accuracy)}</td>
                    <td>{agentEvalRateText(item.recall)}</td>
                    <td>{item.created_at}</td>
                    <td>
                      <button
                        type="button"
                        className="dw-link"
                        onClick={() => void showRun(item.id)}
                      >
                        查看结果
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="dw-hint">暂无评测运行。</p>
        )}
      </div>

      {runDetail ? (
        <OperationResult result={runDetail.result} resultSha={runDetail.run.result_sha256} />
      ) : null}
    </section>
  );
}

function QualityPanel({ session, book }: { session: Session; book: Book }) {
  const [batches, setBatches] = useState<AgentQualityBatch[]>([]);
  const [periodFilter, setPeriodFilter] = useState('');
  const [period, setPeriod] = useState(book.period || '');
  const [sampleSize, setSampleSize] = useState('5');
  const [seed, setSeed] = useState('0');
  const [detail, setDetail] = useState<AgentQualityBatchDetail | null>(null);
  const [selectedSample, setSelectedSample] = useState<AgentQualitySample | null>(null);
  const [grade, setGrade] = useState<AgentEvalGrade>('good');
  const [note, setNote] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    const filter = periodFilter.trim();
    if (filter && !isAgentEvalPeriod(filter)) {
      setError('筛选期间格式须为 YYYY-MM（示例 2026-10）。');
      setLoading(false);
      return () => controller.abort();
    }
    api<AgentQualityBatchList>(
      `/agent-eval/quality/batches${agentEvalQuery({
        book_id: book.id,
        period: filter || undefined,
        limit: 30,
      })}`,
      session,
      { signal: controller.signal },
    )
      .then((value) => {
        if (!controller.signal.aborted) setBatches(value.batches);
      })
      .catch((err: unknown) => {
        if (!isAbort(err)) setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [book.id, periodFilter, revision, session]);

  async function createBatch() {
    setError('');
    setNotice('');
    const cleanPeriod = period.trim();
    if (!isAgentEvalPeriod(cleanPeriod)) {
      setError('期间格式须为 YYYY-MM（示例 2026-10）。');
      return;
    }
    const size = Number(sampleSize);
    if (!Number.isInteger(size) || size < 1 || size > 100) {
      setError('抽样数量须为 1 到 100 的整数。');
      return;
    }
    const seedNumber = Number(seed);
    if (!Number.isInteger(seedNumber) || seedNumber < 0 || seedNumber > 999999) {
      setError('随机种子须为 0 到 999999 的整数。');
      return;
    }
    setBusy(true);
    try {
      const result = await api<AgentQualityBatchCreateResult>(
        '/agent-eval/quality/batches',
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            period: cleanPeriod,
            sample_size: size,
            seed: seedNumber,
          },
        },
      );
      setDetail({ batch: result.batch, samples: result.samples, model_used: result.model_used });
      setSelectedSample(null);
      setNotice(
        `已从 ${result.batch.population_count} 条候选中抽取 ${result.batch.sampled_count} 条（种子 ${result.batch.seed}），样本快照已脱敏。`,
      );
      setRevision((v) => v + 1);
    } catch (err: unknown) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function showBatch(batchId: string) {
    setError('');
    try {
      const value = await api<AgentQualityBatchDetail>(
        `/agent-eval/quality/batches/${encodeURIComponent(batchId)}`,
        session,
      );
      setDetail(value);
      setSelectedSample(null);
    } catch (err: unknown) {
      setError(errorMessage(err));
    }
  }

  async function reviewSample() {
    setError('');
    setNotice('');
    if (!selectedSample) return;
    const trimmed = note.trim();
    if (trimmed.length < 2 || trimmed.length > 500) {
      setError('质检说明需为 2–500 个字符。');
      return;
    }
    setBusy(true);
    try {
      const result = await api<AgentQualityReviewResult>(
        `/agent-eval/quality/samples/${encodeURIComponent(selectedSample.id)}/review`,
        session,
        {
          method: 'POST',
          body: {
            expected_version: selectedSample.version,
            grade,
            note: trimmed,
          },
        },
      );
      setDetail((prev) =>
        prev
          ? {
              batch: result.batch,
              samples: prev.samples.map((sample) =>
                sample.id === result.sample.id ? result.sample : sample,
              ),
              model_used: prev.model_used,
            }
          : prev,
      );
      setSelectedSample(null);
      setNote('');
      setNotice(`已保存质检分级（${result.sample.grade_label}）。`);
      setRevision((v) => v + 1);
    } catch (err: unknown) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="aev-section" aria-label="抽样质检">
      <div className="aev-section-head">
        <div>
          <h3>抽样质检</h3>
          <p className="dw-hint">
            按期间确定性抽样并只保存脱敏快照；需独立复核人逐条分级，本人不能质检自己创建的发现，不自动变更权限。
          </p>
        </div>
        <button type="button" className="dw-secondary" onClick={() => setRevision((v) => v + 1)}>
          刷新
        </button>
      </div>
      {error ? (
        <p className="dw-error" role="alert">
          {error}
        </p>
      ) : null}
      {notice ? (
        <p className="dw-hint" role="status">
          {notice}
        </p>
      ) : null}

      <div className="aev-card">
        <h4>新建抽样批次</h4>
        <div className="aev-form">
          <div className="aev-row">
            <label className="dw-field">
              <span>期间（YYYY-MM）</span>
              <input
                value={period}
                onChange={(event) => setPeriod(event.target.value)}
                placeholder="2026-10"
              />
            </label>
            <label className="dw-field">
              <span>抽样数量（1–100）</span>
              <input
                type="number"
                min={1}
                max={100}
                value={sampleSize}
                onChange={(event) => setSampleSize(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>随机种子（0–999999）</span>
              <input
                type="number"
                min={0}
                max={999999}
                value={seed}
                onChange={(event) => setSeed(event.target.value)}
              />
            </label>
          </div>
          <p className="dw-hint">抽样由确定性哈希排序选出；样本快照按 agent-redaction-v1 脱敏。</p>
          <div className="aev-row">
            <button
              type="button"
              className="dw-primary"
              disabled={busy}
              onClick={() => void createBatch()}
            >
              生成抽样批次
            </button>
          </div>
        </div>
      </div>

      <div className="aev-card">
        <h4>质检批次</h4>
        <div className="aev-row">
          <label className="dw-field">
            <span>按期间筛选（YYYY-MM，可留空）</span>
            <input
              value={periodFilter}
              onChange={(event) => setPeriodFilter(event.target.value)}
              placeholder="2026-10"
            />
          </label>
        </div>
        {loading ? <p role="status">正在加载质检批次…</p> : null}
        {!loading && !batches.length ? <p className="dw-hint">暂无质检批次。</p> : null}
        {batches.length ? (
          <div className="aev-table-wrap">
            <table className="aev-table">
              <thead>
                <tr>
                  <th>期间</th>
                  <th>状态</th>
                  <th>抽样/候选</th>
                  <th>已质检/未质检</th>
                  <th>质量合格率</th>
                  <th>低质量率</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {batches.map((batch) => (
                  <tr key={batch.id}>
                    <td>{batch.period}</td>
                    <td>
                      <span className="aev-badge">{batch.status_label}</span>
                    </td>
                    <td>
                      {batch.sampled_count}/{batch.population_count}
                    </td>
                    <td>
                      {batch.graded_count}/{batch.ungraded_count}
                    </td>
                    <td>{agentEvalRatioText(batch.quality_pass_rate)}</td>
                    <td>{agentEvalRatioText(batch.low_quality_rate)}</td>
                    <td>
                      <button
                        type="button"
                        className="dw-link"
                        onClick={() => void showBatch(batch.id)}
                      >
                        查看样本
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      {detail ? (
        <div className="aev-card">
          <div className="aev-section-head">
            <div>
              <h4>
                批次 {detail.batch.period} · {detail.batch.status_label}
              </h4>
              <p className="dw-hint">
                候选 {detail.batch.population_count} 条 · 抽样 {detail.batch.sampled_count} 条 ·
                已质检 {detail.batch.graded_count} 条 · 质量合格率{' '}
                {agentEvalRatioText(detail.batch.quality_pass_rate)} · 低质量率{' '}
                {agentEvalRatioText(detail.batch.low_quality_rate)}
              </p>
            </div>
            <button type="button" className="dw-link" onClick={() => setDetail(null)}>
              收起
            </button>
          </div>
          {detail.samples.length ? (
            <div className="aev-list">
              {detail.samples.map((sample) => (
                <article className="aev-card" key={sample.id}>
                  <div className="aev-section-head">
                    <strong>
                      #{sample.sequence} {String(sample.snapshot.title ?? sample.finding_id)}
                    </strong>
                    <span className={`aev-badge ${sample.grade ? 'aev-status-passed' : ''}`}>
                      {sample.grade ? sample.grade_label : '待质检'}
                    </span>
                  </div>
                  <p className="dw-hint">
                    发现 {sample.finding_id} · 版本 v{sample.version} · 快照指纹{' '}
                    {sample.snapshot_sha256.slice(0, 16)}…
                  </p>
                  <JsonDetails summary="脱敏样本快照" value={sample.snapshot} />
                  {sample.grade ? (
                    <p className="dw-hint">
                      已质检：{sample.grade_label}；说明：{sample.note}；复核人：
                      {sample.reviewer_id}
                    </p>
                  ) : (
                    <div className="aev-row">
                      <button
                        type="button"
                        className="dw-secondary"
                        onClick={() => {
                          setSelectedSample(sample);
                          setGrade('good');
                          setNote('');
                        }}
                      >
                        选择质检
                      </button>
                    </div>
                  )}
                  {selectedSample?.id === sample.id ? (
                    <div className="aev-form">
                      <div className="aev-row">
                        <label className="dw-field">
                          <span>分级</span>
                          <select
                            value={grade}
                            onChange={(event) =>
                              setGrade(
                                event.target.value === 'needs_correction'
                                  ? 'needs_correction'
                                  : event.target.value === 'bad'
                                    ? 'bad'
                                    : 'good',
                              )
                            }
                          >
                            <option value="good">{agentEvalGradeLabels.good}</option>
                            <option value="needs_correction">
                              {agentEvalGradeLabels.needs_correction}
                            </option>
                            <option value="bad">{agentEvalGradeLabels.bad}</option>
                          </select>
                        </label>
                        <label className="dw-field">
                          <span>质检说明（2–500 字）</span>
                          <input
                            value={note}
                            onChange={(event) => setNote(event.target.value)}
                            maxLength={500}
                            placeholder="说明判定依据"
                          />
                        </label>
                      </div>
                      <div className="aev-row">
                        <button
                          type="button"
                          className="dw-primary"
                          disabled={busy}
                          onClick={() => void reviewSample()}
                        >
                          提交独立质检
                        </button>
                        <button
                          type="button"
                          className="dw-secondary"
                          onClick={() => setSelectedSample(null)}
                        >
                          取消
                        </button>
                      </div>
                    </div>
                  ) : null}
                </article>
              ))}
            </div>
          ) : (
            <p className="dw-hint">该批次没有样本。</p>
          )}
        </div>
      ) : null}
    </section>
  );
}

function ReportDetailView({ detail }: { detail: AgentEvalReportDetail }) {
  const report = detail.report;
  const body = detail.report_body;
  return (
    <div className="aev-result" aria-label="质量报告详情">
      <div className="aev-section-head">
        <div>
          <h4>
            质量报告 {report.period} · v{report.version}{' '}
            <span className={`aev-badge aev-status-${body.gate_status}`}>
              {body.gate_status_label}
            </span>
          </h4>
          <p className="dw-hint">
            报告指纹 {report.report_sha256}；只读事实输出，不调用模型、不自动变更权限、不自动扩张
            L3。
          </p>
        </div>
      </div>
      <div className="aev-metric-grid">
        <RatioLine label="质量合格率" ratio={body.metrics.quality.quality_pass_rate} />
        <RatioLine label="低质量率" ratio={body.metrics.quality.low_quality_rate} />
        <RatioLine label="运行成功率" ratio={body.metrics.runs.success_rate} />
        <RatioLine label="复核修正率" ratio={body.metrics.reviews.correction_rate} />
        <RatioLine label="动作确认成功率" ratio={body.metrics.actions.confirmation_success_rate} />
      </div>
      <p className="dw-hint">
        运行 {body.metrics.runs.total} 次（
        {formatCounts(body.metrics.runs.by_status, agentEvalRunStatusLabels)}
        ）；发现 {body.metrics.findings.total} 条（带写动作 {body.metrics.findings.with_actions}
        ，仅人工 {body.metrics.findings.manual_only}）；复核 {body.metrics.reviews.total} 条（
        {formatCounts(body.metrics.reviews.by_decision)}）；动作 {body.metrics.actions.total} 个（
        {formatCounts(body.metrics.actions.by_status)}）。
      </p>
      <p className="dw-hint">
        质检：批次 {body.metrics.quality.batch_count} 个 · 样本 {body.metrics.quality.sample_count}{' '}
        条 · 已质检 {body.metrics.quality.graded_count} 条 · 分级{' '}
        {formatCounts(body.metrics.quality.grade_counts, agentEvalGradeLabels)}。
      </p>
      <p className="dw-hint">
        成本预算：{body.metrics.cost.mode} ·{' '}
        {body.metrics.cost.within_budget ? '预算内' : '超预算已拦截'} · 调用{' '}
        {body.metrics.cost.usage.calls} 次 · Token {body.metrics.cost.usage.tokens} · 成本（微）{' '}
        {body.metrics.cost.usage.cost_micros}。
      </p>
      <h4>门槛检查</h4>
      <CheckTable checks={body.checks} />
      <h4>合成评测与批次</h4>
      {body.metrics.synthetic_eval ? (
        <p className="dw-hint">
          最新合成评测：运行 {body.metrics.synthetic_eval.run_id} · 样本{' '}
          {body.metrics.synthetic_eval.case_count} 条 · 状态{' '}
          {agentEvalGateStatusLabels[body.metrics.synthetic_eval.status] ??
            body.metrics.synthetic_eval.status}
          ；准确率 {agentEvalRatioText(body.metrics.synthetic_eval.accuracy)}；召回率{' '}
          {agentEvalRatioText(body.metrics.synthetic_eval.recall)}；误拦截率{' '}
          {agentEvalRatioText(body.metrics.synthetic_eval.false_block_rate)}。
        </p>
      ) : (
        <p className="dw-hint">暂无合成评测运行；合成评测门槛计入样本不足，不自动放权。</p>
      )}
      {body.batches.length ? (
        <div className="aev-table-wrap">
          <table className="aev-table">
            <thead>
              <tr>
                <th>批次期间</th>
                <th>状态</th>
                <th>抽样</th>
                <th>已质检</th>
                <th>质量合格率</th>
              </tr>
            </thead>
            <tbody>
              {body.batches.map((batch: AgentQualityBatch) => (
                <tr key={batch.id}>
                  <td>{batch.period}</td>
                  <td>{batch.status_label}</td>
                  <td>{batch.sampled_count}</td>
                  <td>{batch.graded_count}</td>
                  <td>{agentEvalRatioText(batch.quality_pass_rate)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="dw-hint">该期间没有抽样批次。</p>
      )}
      <p className="dw-hint">{body.governance_note}</p>
      <p className="dw-hint">
        数据范围：{body.data_scope}；脱敏策略：{body.redaction_policy}。生成时间：
        {report.generated_at}。
      </p>
      <JsonDetails summary="口径说明" value={body.definitions} />
    </div>
  );
}

function ReportsPanel({ session, book }: { session: Session; book: Book }) {
  const [reports, setReports] = useState<AgentEvalReport[]>([]);
  const [period, setPeriod] = useState(book.period || '');
  const [periodFilter, setPeriodFilter] = useState('');
  const [minQualityPass, setMinQualityPass] = useState('');
  const [maxLowQuality, setMaxLowQuality] = useState('');
  const [minSyntheticAccuracy, setMinSyntheticAccuracy] = useState('');
  const [minSyntheticRecall, setMinSyntheticRecall] = useState('');
  const [detail, setDetail] = useState<AgentEvalReportDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    const filter = periodFilter.trim();
    if (filter && !isAgentEvalPeriod(filter)) {
      setError('筛选期间格式须为 YYYY-MM（示例 2026-10）。');
      setLoading(false);
      return () => controller.abort();
    }
    api<AgentEvalReportList>(
      `/agent-eval/quality/reports${agentEvalQuery({
        book_id: book.id,
        period: filter || undefined,
        limit: 30,
      })}`,
      session,
      { signal: controller.signal },
    )
      .then((value) => {
        if (!controller.signal.aborted) setReports(value.reports);
      })
      .catch((err: unknown) => {
        if (!isAbort(err)) setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [book.id, periodFilter, revision, session]);

  async function generateReport() {
    setError('');
    setNotice('');
    const cleanPeriod = period.trim();
    if (!isAgentEvalPeriod(cleanPeriod)) {
      setError('期间格式须为 YYYY-MM（示例 2026-10）。');
      return;
    }
    let thresholds: Record<string, number> | undefined;
    try {
      const parsed: Record<string, number> = {};
      const pass = parseOptionalUnit(minQualityPass, '最低质量合格率');
      const low = parseOptionalUnit(maxLowQuality, '最高低质量率');
      const accuracy = parseOptionalUnit(minSyntheticAccuracy, '最低合成评测准确率');
      const recall = parseOptionalUnit(minSyntheticRecall, '最低合成评测召回率');
      if (pass !== undefined) parsed.min_quality_pass_rate = pass;
      if (low !== undefined) parsed.max_low_quality_rate = low;
      if (accuracy !== undefined) parsed.min_synthetic_accuracy = accuracy;
      if (recall !== undefined) parsed.min_synthetic_recall = recall;
      if (Object.keys(parsed).length) thresholds = parsed;
    } catch (err: unknown) {
      setError(errorMessage(err));
      return;
    }
    setBusy(true);
    try {
      const result = await api<AgentEvalReportCreateResult>(
        '/agent-eval/quality/reports',
        session,
        {
          method: 'POST',
          body: {
            book_id: book.id,
            period: cleanPeriod,
            thresholds,
            idempotency_key: newIdempotencyKey(),
          },
        },
      );
      setDetail({
        report: result.report,
        report_body: result.report_body,
        definitions: result.report_body.definitions ?? {},
        model_used: result.model_used,
      });
      setNotice(
        `已生成 ${result.report.period} 质量月报 v${result.report.version}（${result.report.status_label}）。`,
      );
      setRevision((v) => v + 1);
    } catch (err: unknown) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function showReport(reportId: string) {
    setError('');
    try {
      const value = await api<AgentEvalReportDetail>(
        `/agent-eval/quality/reports/${encodeURIComponent(reportId)}`,
        session,
      );
      setDetail(value);
    } catch (err: unknown) {
      setError(errorMessage(err));
    }
  }

  return (
    <section className="aev-section" aria-label="质量月报">
      <div className="aev-section-head">
        <div>
          <h3>质量月报</h3>
          <p className="dw-hint">
            月度质量报告只读事实输出；门槛未通过或样本不足时拦截自动放权与 L3
            扩张，不自动改变权限或模型治理。
          </p>
        </div>
        <button type="button" className="dw-secondary" onClick={() => setRevision((v) => v + 1)}>
          刷新
        </button>
      </div>
      {error ? (
        <p className="dw-error" role="alert">
          {error}
        </p>
      ) : null}
      {notice ? (
        <p className="dw-hint" role="status">
          {notice}
        </p>
      ) : null}

      <div className="aev-card">
        <h4>生成质量月报</h4>
        <div className="aev-form">
          <div className="aev-row">
            <label className="dw-field">
              <span>期间（YYYY-MM）</span>
              <input
                value={period}
                onChange={(event) => setPeriod(event.target.value)}
                placeholder="2026-10"
              />
            </label>
            <label className="dw-field">
              <span>最低质量合格率（0–1，可空）</span>
              <input
                value={minQualityPass}
                onChange={(event) => setMinQualityPass(event.target.value)}
                placeholder={String(0.9)}
              />
            </label>
            <label className="dw-field">
              <span>最高低质量率（0–1，可空）</span>
              <input
                value={maxLowQuality}
                onChange={(event) => setMaxLowQuality(event.target.value)}
                placeholder={String(0.1)}
              />
            </label>
          </div>
          <div className="aev-row">
            <label className="dw-field">
              <span>最低合成评测准确率（0–1，可空）</span>
              <input
                value={minSyntheticAccuracy}
                onChange={(event) => setMinSyntheticAccuracy(event.target.value)}
                placeholder={String(0.9)}
              />
            </label>
            <label className="dw-field">
              <span>最低合成评测召回率（0–1，可空）</span>
              <input
                value={minSyntheticRecall}
                onChange={(event) => setMinSyntheticRecall(event.target.value)}
                placeholder={String(0.9)}
              />
            </label>
          </div>
          <div className="aev-row">
            <button
              type="button"
              className="dw-primary"
              disabled={busy}
              onClick={() => void generateReport()}
            >
              生成月报
            </button>
          </div>
        </div>
      </div>

      <div className="aev-card">
        <h4>历史月报</h4>
        <div className="aev-row">
          <label className="dw-field">
            <span>按期间筛选（YYYY-MM，可留空）</span>
            <input
              value={periodFilter}
              onChange={(event) => setPeriodFilter(event.target.value)}
              placeholder="2026-10"
            />
          </label>
        </div>
        {loading ? <p role="status">正在加载质量月报…</p> : null}
        {!loading && !reports.length ? <p className="dw-hint">暂无质量报告。</p> : null}
        {reports.length ? (
          <div className="aev-table-wrap">
            <table className="aev-table">
              <thead>
                <tr>
                  <th>期间</th>
                  <th>版本</th>
                  <th>门槛状态</th>
                  <th>报告指纹</th>
                  <th>生成时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {reports.map((item) => (
                  <tr key={item.id}>
                    <td>{item.period}</td>
                    <td>v{item.version}</td>
                    <td>
                      <span className={`aev-badge aev-status-${item.status}`}>
                        {item.status_label}
                      </span>
                    </td>
                    <td>{item.report_sha256.slice(0, 16)}…</td>
                    <td>{item.generated_at}</td>
                    <td>
                      <button
                        type="button"
                        className="dw-link"
                        onClick={() => void showReport(item.id)}
                      >
                        查看报告
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      {detail ? (
        <div className="aev-card">
          <div className="aev-section-head">
            <h4>报告详情</h4>
            <button type="button" className="dw-link" onClick={() => setDetail(null)}>
              收起
            </button>
          </div>
          <ReportDetailView detail={detail} />
        </div>
      ) : null}
    </section>
  );
}

function StepTable({ steps }: { steps: AgentReplayStep[] }) {
  if (!steps.length) return <p className="dw-hint">该运行没有步骤记录。</p>;
  return (
    <div className="aev-table-wrap">
      <table className="aev-table">
        <thead>
          <tr>
            <th>序号</th>
            <th>工具</th>
            <th>动作</th>
            <th>状态</th>
            <th>详情</th>
            <th>时间</th>
          </tr>
        </thead>
        <tbody>
          {steps.map((step) => (
            <tr key={step.id}>
              <td>{step.sequence}</td>
              <td>{step.tool_name}</td>
              <td>{step.action}</td>
              <td>{step.status}</td>
              <td>
                <JsonDetails summary="步骤详情" value={step.detail} />
              </td>
              <td>{step.created_at}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ReplayPanel({ session, book }: { session: Session; book: Book }) {
  const [runs, setRuns] = useState<AgentRunList['runs']>([]);
  const [runId, setRunId] = useState('');
  const [replay, setReplay] = useState<AgentReplayResponse | null>(null);
  const [loadingRuns, setLoadingRuns] = useState(true);
  const [loadingReplay, setLoadingReplay] = useState(false);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoadingRuns(true);
    setError('');
    api<AgentRunList>(`/agent/runs${agentEvalQuery({ book_id: book.id, limit: 20 })}`, session, {
      signal: controller.signal,
    })
      .then((value) => {
        if (!controller.signal.aborted) setRuns(value.runs);
      })
      .catch((err: unknown) => {
        if (!isAbort(err)) setError(errorMessage(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingRuns(false);
      });
    return () => controller.abort();
  }, [book.id, revision, session]);

  const activeRunId = runId || runs[0]?.id || '';

  async function loadReplay() {
    setError('');
    if (!activeRunId) {
      setError('请选择一条 Agent 运行记录。');
      return;
    }
    setLoadingReplay(true);
    try {
      const value = await api<AgentReplayResponse>(
        `/agent-eval/runs/${encodeURIComponent(activeRunId)}/replay`,
        session,
      );
      setReplay(value);
    } catch (err: unknown) {
      setError(errorMessage(err));
    } finally {
      setLoadingReplay(false);
    }
  }

  return (
    <section className="aev-section" aria-label="审计回放">
      <div className="aev-section-head">
        <div>
          <h3>审计回放</h3>
          <p className="dw-hint">
            回放只读：按运行重建工具调用、发现、动作回执、事件与审计，并输出脱敏后的回放快照指纹；不写业务表、不调用模型、不自动变更权限。
          </p>
        </div>
        <button type="button" className="dw-secondary" onClick={() => setRevision((v) => v + 1)}>
          刷新运行
        </button>
      </div>
      {error ? (
        <p className="dw-error" role="alert">
          {error}
        </p>
      ) : null}
      <div className="aev-card">
        <h4>选择 Agent 运行</h4>
        {loadingRuns ? <p role="status">正在加载 Agent 运行记录…</p> : null}
        {!loadingRuns && !runs.length ? <p className="dw-hint">暂无 Agent 运行记录。</p> : null}
        <div className="aev-row">
          <label className="dw-field">
            <span>运行记录</span>
            <select value={activeRunId} onChange={(event) => setRunId(event.target.value)}>
              {runs.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.created_at} · {item.task_type_label ?? item.task_type} ·{' '}
                  {item.status_label ?? agentEvalRunStatusLabels[item.status] ?? item.status} ·{' '}
                  {item.id}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="dw-primary"
            disabled={loadingReplay || !runs.length}
            onClick={() => void loadReplay()}
          >
            {loadingReplay ? '正在加载回放…' : '加载回放'}
          </button>
        </div>
        <p className="dw-hint">
          只读回放：结果显示脱敏后的运行请求/摘要、步骤、发现、动作、回执、事件与审计。
        </p>
      </div>

      {replay ? (
        <div className="aev-result" aria-label="回放结果">
          <div className="aev-section-head">
            <div>
              <h4>
                运行回放 {replay.run.id} <span className="aev-badge">{replay.run.status}</span>
              </h4>
              <p className="dw-hint">
                任务 {replay.run.task_type} · 创建人 {replay.run.created_by} · 创建时间{' '}
                {replay.run.created_at} · 完成时间 {replay.run.finished_at ?? '—'}
                {replay.run.taken_over_by
                  ? ` · 人工接管：${replay.run.taken_over_by}（${replay.run.taken_over_at ?? '—'}，原因：${replay.run.takeover_reason ?? '—'}）`
                  : ''}
              </p>
              <p className="dw-hint">
                回放指纹 {replay.replay_sha256} · 版本 {replay.replay_version} · 只读=
                {replay.read_only ? '是' : '否'} · 模型调用={replay.model_used ? '是' : '否'} ·
                脱敏策略 {replay.redaction.policy}（脱敏字段 {replay.redaction.masked_fields} 个）·
                自动权限变更 {replay.auto_permission_changes.length} 项
              </p>
            </div>
          </div>
          <p className="dw-hint">回放说明：{replay.redaction.scope}。</p>
          <p className="dw-hint">
            模型网关：{replay.model_gateway.mode} ·{' '}
            {replay.model_gateway.enabled ? '已启用' : '默认关闭'} ·{' '}
            {replay.model_gateway.within_budget ? '预算内' : '超预算已拦截'}
          </p>
          {replay.run.degraded_reason ? (
            <p className="dw-hint">降级原因：{replay.run.degraded_reason}</p>
          ) : null}
          <div className="aev-columns">
            <div className="aev-card">
              <h4>运行请求</h4>
              <JsonDetails summary="脱敏请求 JSON" value={replay.run.request} />
            </div>
            <div className="aev-card">
              <h4>运行摘要</h4>
              <JsonDetails summary="脱敏摘要 JSON" value={replay.run.summary} />
            </div>
          </div>
          <h4>步骤（{replay.steps.length}）</h4>
          <StepTable steps={replay.steps} />
          <h4>发现（{replay.findings.length}）</h4>
          {replay.findings.length ? (
            <div className="aev-list">
              {replay.findings.map((finding) => (
                <article className="aev-card" key={finding.id}>
                  <div className="aev-section-head">
                    <strong>
                      {finding.title ?? finding.id}{' '}
                      <span className="aev-badge">
                        {agentEvalFindingStatusLabels[finding.status] ?? finding.status}
                      </span>
                    </strong>
                    <span className="dw-hint">规则 {finding.rule_id ?? '—'}</span>
                  </div>
                  <p className="dw-hint">
                    发现 {finding.id} · 任务 {finding.task_type} · 置信度{' '}
                    {finding.confidence !== undefined ? finding.confidence : '—'}（
                    {finding.confidence_band ?? '—'}） · 来源 {finding.source_type ?? '—'} /{' '}
                    {finding.source_ref ?? '—'}
                  </p>
                  <JsonDetails
                    summary="发现载荷与证据"
                    value={{ payload: finding.payload, evidence: finding.evidence }}
                  />
                  {finding.reviews?.length ? (
                    <JsonDetails
                      summary={`复核记录（${finding.reviews.length}）`}
                      value={finding.reviews}
                    />
                  ) : null}
                  {finding.actions?.length ? (
                    <JsonDetails
                      summary={`动作与回执（${finding.actions.length}）`}
                      value={finding.actions}
                    />
                  ) : null}
                </article>
              ))}
            </div>
          ) : (
            <p className="dw-hint">该运行没有发现记录。</p>
          )}
          <div className="aev-columns">
            <div className="aev-card">
              <h4>事件（{replay.events.length}）</h4>
              {replay.events.length ? (
                <div className="aev-table-wrap">
                  <table className="aev-table">
                    <thead>
                      <tr>
                        <th>事件</th>
                        <th>备注</th>
                        <th>时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {replay.events.map((event) => (
                        <tr key={event.id}>
                          <td>{event.event_type}</td>
                          <td>
                            {event.note || <JsonDetails summary="事件载荷" value={event.payload} />}
                          </td>
                          <td>{event.created_at}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="dw-hint">没有事件记录。</p>
              )}
            </div>
            <div className="aev-card">
              <h4>审计（{replay.audit.length}）</h4>
              {replay.audit.length ? (
                <div className="aev-table-wrap">
                  <table className="aev-table">
                    <thead>
                      <tr>
                        <th>动作</th>
                        <th>对象</th>
                        <th>详情</th>
                        <th>时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {replay.audit.map((item) => (
                        <tr key={item.id}>
                          <td>{item.action}</td>
                          <td>{item.object_id}</td>
                          <td>
                            <JsonDetails summary="审计详情" value={item.details} />
                          </td>
                          <td>{item.created_at}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="dw-hint">没有审计记录。</p>
              )}
            </div>
          </div>
          <h4>关联异常池项（{replay.exception_items.length}）</h4>
          {replay.exception_items.length ? (
            <div className="aev-table-wrap">
              <table className="aev-table">
                <thead>
                  <tr>
                    <th>异常项</th>
                    <th>标题</th>
                    <th>来源</th>
                    <th>严重度</th>
                    <th>状态</th>
                    <th>优先级</th>
                  </tr>
                </thead>
                <tbody>
                  {replay.exception_items.map((item) => (
                    <tr key={item.id}>
                      <td>{item.id}</td>
                      <td>{item.title}</td>
                      <td>
                        {item.source_type} / {item.source_id}
                      </td>
                      <td>{item.severity}</td>
                      <td>{item.status}</td>
                      <td>{item.priority}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="dw-hint">没有关联异常池项。</p>
          )}
        </div>
      ) : null}
    </section>
  );
}

export function AgentEvaluationWorkbench({
  session,
  books,
  bookId,
  onBookChange,
}: {
  session: Session;
  books: Book[];
  bookId: string;
  onBookChange: (bookId: string) => void;
}) {
  const book = books.find((item) => item.id === bookId);
  const [tab, setTab] = useState<AgentEvalTab>('operations');
  const [investigationOpen, setInvestigationOpen] = useState(false);

  return (
    <div className="aev">
      <div className="aev-head">
        <div>
          <h2>Agent 评测、运营与审计回放</h2>
          <p className="dw-hint">
            L2 默认、L3
            白名单默认关闭；模型不计算金额/税额/余额、不臆造匹配，不自动审批/核销/过账，不自动修改权限或扩张
            L3。评测只用合成与已授权脱敏样本，全部确定性重算并给出指标分子/分母与样本数。
          </p>
        </div>
        <label className="dw-field">
          <span>账套</span>
          <select
            value={bookId}
            onChange={(event) => onBookChange(event.target.value)}
            aria-label="选择账套"
          >
            <option value="">请选择账套</option>
            {books.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}（{item.period}）
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className="dw-hint">
        运营看板、运行记录、回放与报告均为只读事实重算；抽样质检需独立复核人；任何权限或模型治理变更都必须人工审批，不由此页面自动授予。
      </p>
      <div className="aev-section-actions" style={{ marginBottom: 12 }}>
        <button
          type="button"
          className="dw-button"
          aria-expanded={investigationOpen}
          onClick={() => setInvestigationOpen((value) => !value)}
        >
          {investigationOpen
            ? '收起业务调查'
            : '发起业务调查（发票异常 / 月结阻断 / 收入异常 / 税务缺件 / 银行事项）'}
        </button>
      </div>
      {investigationOpen && book && book.company_id ? (
        <BusinessInvestigationPanel
          key={`${session.scope_key}:${book.id}:${book.period}`}
          session={session}
          bookId={book.id}
          period={book.period}
          initialKind="invoice_exception"
          embedded
          onClose={() => setInvestigationOpen(false)}
          onConfirmed={() => undefined}
        />
      ) : null}
      {!book ? (
        <p className="dw-empty">尚未选择账套，请先在上方选择可访问的账套。</p>
      ) : !book.company_id ? (
        <p className="dw-empty">当前账套未绑定公司，无法查看 Agent 评测与运营数据。</p>
      ) : (
        <>
          <div className="aev-tabs" role="tablist" aria-label="Agent 评测与运营分区">
            {agentEvalTabs.map((item) => (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={tab === item.id}
                className={tab === item.id ? 'dw-chip is-active' : 'dw-chip'}
                title={item.hint}
                onClick={() => setTab(item.id)}
              >
                {item.label}
              </button>
            ))}
          </div>
          {tab === 'operations' ? (
            <OperationsPanel key={`ops-${book.id}`} session={session} book={book} />
          ) : null}
          {tab === 'evaluation' ? (
            <EvaluationPanel key={`eval-${book.id}`} session={session} book={book} />
          ) : null}
          {tab === 'quality' ? (
            <QualityPanel key={`quality-${book.id}`} session={session} book={book} />
          ) : null}
          {tab === 'reports' ? (
            <ReportsPanel key={`reports-${book.id}`} session={session} book={book} />
          ) : null}
          {tab === 'replay' ? (
            <ReplayPanel key={`replay-${book.id}`} session={session} book={book} />
          ) : null}
        </>
      )}
    </div>
  );
}
