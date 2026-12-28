/**
 * E1 税务工作台 + E4 税务政策库与确定性问答。
 *
 * 只展示与登记经人工确认的本地事实：不连接电子税局、不自动申报、不代缴款、
 * 不生成或伪造回执；模板行金额来自已复核底稿的确定性汇总；政策问答只引用
 * 本政策库条目并给出处，缺依据明确拒答，模型不选择税率、不编造政策、不计算税额。
 */
import { lazy, Suspense, useEffect, useState } from 'react';
import { VerificationCoverageNotice } from './TaxVerificationCoverage';
import {
  TaxHandlingRows,
  TaxStageAction,
  handlingLabel,
  isCurrentTaxScope,
  type TaxTarget,
  type TaxFactKind,
  type TaxFacts,
  type TaxFactStage,
  type TaxFactReceipt,
  type OpenTax,
} from './TaxHandling';
import { api, errorMessage } from './api';
import {
  basisStatusLabels,
  effectiveAsOfLabels,
  effectiveRangeText,
  filingCycleLabels,
  fundSourceBlockReason,
  linesJsonText,
  newReceiptIdempotencyKey,
  parseTemplateLines,
  policyAsOfText,
  policyEffectiveTone,
  policyKindLabels,
  policyKinds,
  policyRefsToIds,
  policyStatusLabels,
  qaResultLabel,
  qaTone,
  receiptCsvSample,
  receiptTypeLabels,
  returnStatusLabels,
  taxBoundaryNotes,
  taxKindLabels,
  taxKinds,
  taxPolicyBoundaryText,
  taxQaBoundaryText,
  taxQuery,
  taxpayerTypeLabels,
  varianceStatusLabels,
  varianceTone,
  type CatalogData,
  type CatalogTemplate,
  type FundSourceLines,
  type PolicyCitation,
  type PolicyEntry,
  type PolicyEntryListResponse,
  type PolicyKind,
  type PolicyQaResult,
  type PolicyReferences,
  type ReceiptBatch,
  type ReceiptType,
  type TaxBasis,
  type TaxKind,
  type TaxListResponse,
  type TaxOverview,
  type TaxReceipt,
  type TaxReturn,
  type TaxTemplate,
  type TaxVariance,
  type TaxpayerType,
} from './tax-workbench-types';
import type { Book, Session } from './types';
import { BusinessInvestigationPanel } from './BusinessInvestigationPanel';
import './documents-workbench.css';
import './tax-workbench.css';

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

const Workpaper = lazy(() =>
  import('./TaxWorkpaperPanel').then((m) => ({ default: m.TaxWorkpaperPanel })),
);
const Filing = lazy(() =>
  import('./TaxFilingRecords').then((m) => ({ default: m.TaxFilingRecords })),
);
const StampDuty = lazy(() =>
  import('./StampDutyWorkbench').then((m) => ({ default: m.StampDutyWorkbench })),
);
const Accrual = lazy(() =>
  import('./TaxAccrualPanel').then((m) => ({ default: m.TaxAccrualPanel })),
);

type TaxTab =
  | TaxTarget['tab']
  | 'overview'
  | 'templates'
  | 'bases'
  | 'returns'
  | 'receipts'
  | 'facts'
  | 'variance'
  | 'policy'
  | 'qa';

const taxTabs: readonly { id: TaxTab; label: string; hint: string }[] = [
  { id: 'overview', label: '总览', hint: '模板/口径/申报表/回执/差异复算汇总，只读' },
  { id: 'templates', label: '模板', hint: '版本化申报表模板；行金额来源为已复核底稿确定性汇总' },
  { id: 'bases', label: '申报口径', hint: '按税种与期间核定生效口径，绑定模板版本与政策条目引用' },
  { id: 'returns', label: '申报表', hint: '由已复核底稿按生效口径与模板生成并独立确认；不代申报' },
  { id: 'receipts', label: '回执登记', hint: '人工录入或导入申报/缴款回执；系统不生成或伪造回执' },
  {
    id: 'facts',
    label: '税款事实',
    hint: '逐税种展示计算/复核/本地确认/人工申报/外部回执核验/缴款登记/资金核验；未核验不写成已核验',
  },
  { id: 'variance', label: '差异复算', hint: '按当前底稿/口径/模板/政策引用/回执逐项复算差异' },
  {
    id: 'policy',
    label: '政策库',
    hint: '版本化税率/税目/政策依据/生效期/引用查询；不引入未授权政策源',
  },
  { id: 'qa', label: '政策问答', hint: '只取本库条目并给出处；缺依据明确拒答，不计算税额' },
];

function Tag({
  tone,
  children,
}: {
  tone: 'ok' | 'danger' | 'pending' | 'muted';
  children: string;
}) {
  return <span className={`tw-tag tw-tag-${tone}`}>{children}</span>;
}

function useLoad<T>(
  load: (signal: AbortSignal) => Promise<T>,
  deps: unknown[],
): { data: T | null; error: string; loading: boolean; reload: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    setLoading(true);
    load(controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setData(result);
      })
      .catch((failure: unknown) => {
        if (!isAbort(failure)) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [...deps, revision]);
  return { data, error, loading, reload: () => setRevision((value) => value + 1) };
}

interface PanelProps {
  session: Session;
  bookId: string;
  canManage: boolean;
  canEdit: boolean;
  canReview: boolean;
  target?: TaxTarget;
  initialReceipt?: string;
  openTax: OpenTax;
}

function useTaxFacts(session: Session, book: Book, revision = 0) {
  return useLoad(
    async (signal) => {
      const result = await api<TaxFacts>(
        '/tax-workbench/facts?' + taxQuery({ book_id: book.id }),
        session,
        { signal, force: true },
      );
      if (!isCurrentTaxScope(result, book))
        throw new Error('税务资料与当前账套期间不符，请重新读取。');
      return result;
    },
    [session, book.id, book.company_id, book.period, revision],
  );
}

function OverviewPanel({ session, bookId, book, ...access }: PanelProps & { book: Book }) {
  const facts = useTaxFacts(session, book);
  const overview = useLoad(
    (signal) =>
      api<TaxOverview>(`/tax-workbench/overview?${taxQuery({ book_id: bookId })}`, session, {
        signal,
        force: true,
      }),
    [session, bookId],
  );
  const data = overview.data;
  return (
    <div className="tw-body">
      {overview.error ? (
        <div className="dw-notice" role="alert">
          {overview.error}
        </div>
      ) : null}
      <section
        className="lw-section"
        aria-label="本期税务办理"
        data-work-book={book.id}
        data-work-source="tax"
        data-work-busy={overview.loading || facts.loading}
      >
        <div className="lw-section-head">
          <h3>本期税务办理 · {book.period}</h3>
          <button
            type="button"
            className="button secondary"
            disabled={facts.loading}
            onClick={() => {
              facts.reload();
              overview.reload();
            }}
          >
            刷新办理状态
          </button>
        </div>
        {facts.error ? (
          <p role="alert">未检查 · {facts.error}</p>
        ) : facts.loading || !facts.data ? (
          <p role="status">正在核对本期资料…</p>
        ) : (
          <TaxHandlingRows {...access} session={session} facts={facts.data} />
        )}
      </section>
      {!data ? (
        <p className="tw-empty">{overview.loading ? '加载中…' : '暂无总览数据。'}</p>
      ) : (
        <>
          <div className="tw-stats">
            <div className="tw-stat">
              <span>模板数</span>
              <strong>{data.template_count}</strong>
            </div>
            <div className="tw-stat">
              <span>生效口径</span>
              <strong>{data.active_bases.length}</strong>
            </div>
            <div className="tw-stat">
              <span>本期回执</span>
              <strong>{data.receipt_count}</strong>
            </div>
            <div className="tw-stat">
              <span>本期差异复算</span>
              <strong>{data.variance_count}</strong>
            </div>
          </div>
          <div className="lw-section">
            <div className="lw-section-head">
              <h3>生效中的申报口径</h3>
            </div>
            {data.active_bases.length === 0 ? (
              <p className="tw-empty">尚未建立生效中的申报口径。</p>
            ) : (
              <ul className="tw-list">
                {data.active_bases.map((basis) => (
                  <li key={basis.id} className="tw-row">
                    <Tag tone="ok">{`${basis.tax_kind_label} · v${basis.version_no}`}</Tag>
                    <span>{basis.name}</span>
                    <span>
                      适用 {effectiveRangeText(basis.applicable_from, basis.applicable_to)}
                    </span>
                    <span>模板 v{basis.template_version_no}</span>
                    <code title={basis.fingerprint}>{basis.fingerprint.slice(0, 16)}</code>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="lw-section">
            <div className="lw-section-head">
              <h3>最新申报表（本期 {data.period}）</h3>
            </div>
            {data.latest_returns.length === 0 ? (
              <p className="tw-empty">本期尚未生成申报表草稿。</p>
            ) : (
              <ul className="tw-list">
                {data.latest_returns.map((item) => (
                  <li key={item.id} className="tw-row">
                    <Tag tone={item.confirmed ? 'ok' : 'pending'}>
                      {`${item.tax_kind_label} · v${item.version_no} · ${returnStatusLabels[item.status]}`}
                    </Tag>
                    <span>应纳税额 {item.total}</span>
                    <span>底稿 v{item.workpaper_version}</span>
                    <span>口径 v{item.basis_version_no}</span>
                    <span>模板 v{item.template_version_no}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function TemplatesPanel({ session, bookId, canManage }: PanelProps) {
  const catalog = useLoad(
    (signal) =>
      api<CatalogData>(`/tax-workbench/catalog?${taxQuery({ book_id: bookId })}`, session, {
        signal,
        force: true,
      }),
    [session, bookId],
  );
  const [revision, setRevision] = useState(0);
  const templates = useLoad(
    (signal) =>
      api<TaxListResponse<TaxTemplate>>(
        `/tax-workbench/templates?${taxQuery({ book_id: bookId })}`,
        session,
        { signal, force: true },
      ),
    [session, bookId, revision],
  );
  const [templateKey, setTemplateKey] = useState('');
  const [taxKind, setTaxKind] = useState<TaxKind>('vat');
  const [name, setName] = useState('');
  const [effectiveFrom, setEffectiveFrom] = useState('');
  const [totalLineCode, setTotalLineCode] = useState('5');
  const [citation, setCitation] = useState('');
  const [reason, setReason] = useState('');
  const [linesText, setLinesText] = useState('');
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [notice, setNotice] = useState('');

  const applyCatalog = (template: CatalogTemplate) => {
    setTemplateKey(template.suggested_key);
    setTaxKind(template.tax_kind);
    setName(template.name);
    setTotalLineCode(template.total_line_code);
    setCitation(template.citation);
    setLinesText(linesJsonText(template.lines));
    setFormError('');
    setNotice('已填入参考结构，请核对后显式保存为版本化模板；正式表样以主管税务机关当期要求为准。');
  };

  const submit = async () => {
    const parsed = parseTemplateLines(linesText);
    if (parsed.error) {
      setFormError(parsed.error);
      return;
    }
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      const result = await api<{ template: TaxTemplate }>('/tax-workbench/templates', session, {
        method: 'POST',
        body: {
          book_id: bookId,
          template_key: templateKey.trim(),
          tax_kind: taxKind,
          name: name.trim(),
          effective_from: effectiveFrom.trim(),
          lines: parsed.lines,
          total_line_code: totalLineCode.trim(),
          citation: citation.trim(),
          reason: reason.trim(),
        },
      });
      setNotice(
        `模板「${result.template.name}」v${result.template.version_no} 已建立（指纹 ${result.template.fingerprint.slice(0, 16)}…）。旧版本生效区间已自动截止于新版本前一月。`,
      );
      setReason('');
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="tw-body">
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}
      {formError ? (
        <div className="dw-notice tw-danger" role="alert">
          {formError}
        </div>
      ) : null}
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>建立模板版本</h3>
          <span className="dw-sub">
            行金额来源仅为已复核底稿的确定性汇总字段；不填金额、不由模型生成。
          </span>
        </div>
        <div className="tw-actions">
          {(catalog.data?.templates ?? []).map((template) => (
            <button
              key={template.tax_kind}
              type="button"
              className="dw-btn"
              onClick={() => applyCatalog(template)}
            >
              采用{template.tax_kind === 'vat' ? '增值税' : '附加税费'}参考结构
            </button>
          ))}
        </div>
        <div className="tw-form-grid">
          <label className="dw-field">
            <span>模板键（同键版本递增）</span>
            <input
              value={templateKey}
              onChange={(event) => setTemplateKey(event.target.value)}
              placeholder="vat-main"
            />
          </label>
          <label className="dw-field">
            <span>税种</span>
            <select value={taxKind} onChange={(event) => setTaxKind(event.target.value as TaxKind)}>
              {taxKinds.map((kind) => (
                <option key={kind} value={kind}>
                  {taxKindLabels[kind]}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>模板名称</span>
            <input value={name} onChange={(event) => setName(event.target.value)} />
          </label>
          <label className="dw-field">
            <span>生效月份（YYYY-MM）</span>
            <input
              value={effectiveFrom}
              onChange={(event) => setEffectiveFrom(event.target.value)}
              placeholder="2026-01"
            />
          </label>
          <label className="dw-field">
            <span>合计行行次</span>
            <input
              value={totalLineCode}
              onChange={(event) => setTotalLineCode(event.target.value)}
            />
          </label>
        </div>
        <label className="dw-field">
          <span>表样依据（引用说明）</span>
          <textarea value={citation} onChange={(event) => setCitation(event.target.value)} />
        </label>
        <label className="dw-field">
          <span>模板行 JSON（code/label/source/sign；source 只能取下方来源键）</span>
          <textarea
            className="tw-code"
            value={linesText}
            onChange={(event) => setLinesText(event.target.value)}
            rows={8}
          />
        </label>
        <p className="dw-sub">
          可用来源键：
          {(catalog.data?.line_sources ?? [])
            .map((item) => `${item.key}=${item.label}`)
            .join('；') || '加载目录中…'}
        </p>
        <label className="dw-field">
          <span>建立说明（含表样来源，3-500 字）</span>
          <textarea value={reason} onChange={(event) => setReason(event.target.value)} />
        </label>
        <div className="tw-actions">
          <button
            type="button"
            className="dw-btn dw-btn-primary"
            disabled={busy || !canManage}
            onClick={() => void submit()}
          >
            保存模板版本
          </button>
          {!canManage ? (
            <span className="dw-sub">当前账套无管理权限；服务端为最终权限边界。</span>
          ) : null}
        </div>
      </div>
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>模板版本（只增不改）</h3>
        </div>
        {templates.error ? (
          <div className="dw-notice tw-danger" role="alert">
            {templates.error}
          </div>
        ) : null}
        {!templates.data ? (
          <p className="tw-empty">加载中…</p>
        ) : templates.data.items.length === 0 ? (
          <p className="tw-empty">尚未建立模板。</p>
        ) : (
          <ul className="tw-list">
            {templates.data.items.map((item) => (
              <li key={item.id} className="tw-row tw-row-block">
                <div className="tw-row-head">
                  <Tag tone="muted">{`${item.tax_kind_label} · ${item.template_key} · v${item.version_no}`}</Tag>
                  <strong>{item.name}</strong>
                  <span>
                    生效 {effectiveRangeText(item.effective_from, item.effective_to)} · 合计行{' '}
                    {item.total_line_code}
                  </span>
                  <code title={item.fingerprint}>{item.fingerprint.slice(0, 16)}</code>
                </div>
                <div className="tw-lines">
                  {item.lines.map((line) => (
                    <span key={line.code} className="tw-line-chip">
                      {line.code} {line.label}（{line.source} × {line.sign}）
                    </span>
                  ))}
                </div>
                <p className="dw-sub">依据：{item.citation}</p>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function BasesPanel({ session, bookId, canManage }: PanelProps) {
  const templates = useLoad(
    (signal) =>
      api<TaxListResponse<TaxTemplate>>(
        `/tax-workbench/templates?${taxQuery({ book_id: bookId })}`,
        session,
        { signal, force: true },
      ),
    [session, bookId],
  );
  const [revision, setRevision] = useState(0);
  const bases = useLoad(
    (signal) =>
      api<TaxListResponse<TaxBasis>>(
        `/tax-workbench/bases?${taxQuery({ book_id: bookId })}`,
        session,
        {
          signal,
          force: true,
        },
      ),
    [session, bookId, revision],
  );
  const [taxKind, setTaxKind] = useState<TaxKind>('vat');
  const [name, setName] = useState('');
  const [filingCycle, setFilingCycle] = useState('monthly');
  const [templateId, setTemplateId] = useState('');
  const [policyIds, setPolicyIds] = useState('');
  const [applicableFrom, setApplicableFrom] = useState('');
  const [reason, setReason] = useState('');
  const [closeTarget, setCloseTarget] = useState('');
  const [closeTo, setCloseTo] = useState('');
  const [closeReason, setCloseReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [notice, setNotice] = useState('');

  const kindTemplates = (templates.data?.items ?? []).filter((item) => item.tax_kind === taxKind);

  const submit = async () => {
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      const result = await api<{ basis: TaxBasis }>('/tax-workbench/bases', session, {
        method: 'POST',
        body: {
          book_id: bookId,
          tax_kind: taxKind,
          name: name.trim(),
          filing_cycle: filingCycle,
          template_id: templateId,
          policy_entry_ids: policyRefsToIds(policyIds),
          applicable_from: applicableFrom.trim(),
          reason: reason.trim(),
        },
      });
      setNotice(
        `申报口径「${result.basis.name}」v${result.basis.version_no} 已建立并生效，绑定模板 v${result.basis.template_version_no}（指纹 ${result.basis.fingerprint.slice(0, 16)}…）。`,
      );
      setReason('');
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const closeBasis = async () => {
    if (!closeTarget) {
      setFormError('请选择要关闭的生效口径。');
      return;
    }
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      const result = await api<{ basis: TaxBasis }>(
        `/tax-workbench/bases/${closeTarget}/close`,
        session,
        {
          method: 'POST',
          body: { book_id: bookId, effective_to: closeTo.trim(), reason: closeReason.trim() },
        },
      );
      setNotice(
        `口径 v${result.basis.version_no} 已关闭，适用截止至 ${result.basis.applicable_to ?? '—'}；旧口径保留可查，期间不混用。`,
      );
      setCloseTarget('');
      setCloseTo('');
      setCloseReason('');
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="tw-body">
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}
      {formError ? (
        <div className="dw-notice tw-danger" role="alert">
          {formError}
        </div>
      ) : null}
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>核定申报口径版本</h3>
          <span className="dw-sub">
            按税种同一时间仅一个生效口径；绑定模板版本与政策库条目引用指纹。
          </span>
        </div>
        <div className="tw-form-grid">
          <label className="dw-field">
            <span>税种</span>
            <select
              value={taxKind}
              onChange={(event) => {
                const next = event.target.value as TaxKind;
                setTaxKind(next);
                setTemplateId('');
              }}
            >
              {taxKinds.map((kind) => (
                <option key={kind} value={kind}>
                  {taxKindLabels[kind]}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>口径名称</span>
            <input value={name} onChange={(event) => setName(event.target.value)} />
          </label>
          <label className="dw-field">
            <span>申报周期</span>
            <select value={filingCycle} onChange={(event) => setFilingCycle(event.target.value)}>
              {Object.entries(filingCycleLabels).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>绑定模板版本</span>
            <select value={templateId} onChange={(event) => setTemplateId(event.target.value)}>
              <option value="">— 选择模板 —</option>
              {kindTemplates.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} · v{item.version_no}（{item.effective_from} 起）
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>适用起始月份（YYYY-MM）</span>
            <input
              value={applicableFrom}
              onChange={(event) => setApplicableFrom(event.target.value)}
              placeholder="2026-01"
            />
          </label>
        </div>
        <label className="dw-field">
          <span>引用政策库条目编号（可选；换行或逗号分隔）</span>
          <textarea
            value={policyIds}
            onChange={(event) => setPolicyIds(event.target.value)}
            rows={3}
            placeholder="政策库条目 id，可先在政策库分区查看"
          />
        </label>
        <label className="dw-field">
          <span>核定说明（3-500 字，须说明依据）</span>
          <textarea value={reason} onChange={(event) => setReason(event.target.value)} />
        </label>
        <div className="tw-actions">
          <button
            type="button"
            className="dw-btn dw-btn-primary"
            disabled={busy || !canManage}
            onClick={() => void submit()}
          >
            建立口径版本
          </button>
          {!canManage ? (
            <span className="dw-sub">当前账套无管理权限；服务端为最终权限边界。</span>
          ) : null}
        </div>
      </div>
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>关闭生效口径</h3>
        </div>
        <div className="tw-form-grid">
          <label className="dw-field">
            <span>生效口径</span>
            <select value={closeTarget} onChange={(event) => setCloseTarget(event.target.value)}>
              <option value="">— 选择生效口径 —</option>
              {(bases.data?.items ?? [])
                .filter((item) => item.status === 'active')
                .map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.tax_kind_label} · {item.name} · v{item.version_no}
                  </option>
                ))}
            </select>
          </label>
          <label className="dw-field">
            <span>适用截止月份（YYYY-MM）</span>
            <input value={closeTo} onChange={(event) => setCloseTo(event.target.value)} />
          </label>
        </div>
        <label className="dw-field">
          <span>关闭说明（2-500 字）</span>
          <textarea value={closeReason} onChange={(event) => setCloseReason(event.target.value)} />
        </label>
        <div className="tw-actions">
          <button
            type="button"
            className="dw-btn"
            disabled={busy || !canManage}
            onClick={() => void closeBasis()}
          >
            关闭口径
          </button>
        </div>
      </div>
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>口径版本记录</h3>
        </div>
        {bases.error ? (
          <div className="dw-notice tw-danger" role="alert">
            {bases.error}
          </div>
        ) : null}
        {!bases.data ? (
          <p className="tw-empty">加载中…</p>
        ) : bases.data.items.length === 0 ? (
          <p className="tw-empty">尚未建立申报口径。</p>
        ) : (
          <ul className="tw-list">
            {bases.data.items.map((item) => (
              <li key={item.id} className="tw-row tw-row-block">
                <div className="tw-row-head">
                  <Tag tone={item.status === 'active' ? 'ok' : 'muted'}>
                    {`${item.tax_kind_label} · v${item.version_no} · ${basisStatusLabels[item.status]}`}
                  </Tag>
                  <strong>{item.name}</strong>
                  <span>
                    适用 {effectiveRangeText(item.applicable_from, item.applicable_to)} · 模板 v
                    {item.template_version_no}
                  </span>
                  <code title={item.fingerprint}>{item.fingerprint.slice(0, 16)}</code>
                </div>
                <p className="dw-sub">
                  政策引用：
                  {item.policy_refs.length === 0
                    ? '无'
                    : item.policy_refs
                        .map(
                          (ref) =>
                            `${ref.code ?? ref.entry_id ?? '—'} v${ref.version_no ?? '—'}（${
                              ref.rate_text ?? '—'
                            }）`,
                        )
                        .join('；')}
                </p>
                {item.status === 'closed' ? (
                  <p className="dw-sub">关闭原因：{item.close_reason ?? '—'}</p>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function ReturnsPanel({
  session,
  bookId,
  book,
  canEdit,
  canReview,
  target,
}: PanelProps & { book: Book }) {
  const [revision, setRevision] = useState(0);
  const returns = useLoad(
    (signal) =>
      api<TaxListResponse<TaxReturn>>(
        `/tax-workbench/returns?${taxQuery({ book_id: bookId })}`,
        session,
        {
          signal,
          force: true,
        },
      ),
    [session, bookId, revision],
  );
  const [taxKind, setTaxKind] = useState<TaxKind>(target?.kind === 'surtax' ? 'surtax' : 'vat');
  const [period, setPeriod] = useState(book.period);
  const [reason, setReason] = useState('');
  const [selectedId, setSelectedId] = useState(target?.returnId ?? '');
  const [confirmNote, setConfirmNote] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [notice, setNotice] = useState('');

  const items = returns.data?.items ?? [];
  const selected = items.find((item) => item.id === selectedId) ?? null;

  const generate = async () => {
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      const result = await api<{ return: TaxReturn }>('/tax-workbench/returns', session, {
        method: 'POST',
        body: {
          book_id: bookId,
          tax_kind: taxKind,
          period: period.trim() || null,
          reason: reason.trim(),
        },
      });
      setSelectedId(result.return.id);
      setNotice(
        `申报表草稿 v${result.return.version_no} 已生成：合计 ${result.return.total}（底稿 v${result.return.workpaper_version} · 口径 v${result.return.basis_version_no} · 模板 v${result.return.template_version_no}）。请交另一位复核人确认。`,
      );
      setReason('');
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const confirm = async () => {
    if (!selected) {
      setFormError('请先选择一张申报表草稿。');
      return;
    }
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      const result = await api<{ return: TaxReturn }>(
        `/tax-workbench/returns/${selected.id}/confirm`,
        session,
        {
          method: 'POST',
          body: {
            book_id: bookId,
            expected_version: selected.version_no,
            confirmed,
            note: confirmNote.trim(),
          },
        },
      );
      setNotice(
        `申报表 v${result.return.version_no} 已完成本地独立确认（确认人 ${result.return.confirmed_by ?? '—'}）。外部办理进度请查总览。`,
      );
      setConfirmed(false);
      setConfirmNote('');
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="tw-body">
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}
      {formError ? (
        <div className="dw-notice tw-danger" role="alert">
          {formError}
        </div>
      ) : null}
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>生成申报表草稿</h3>
          <span className="dw-sub">
            仅接受已独立复核的当月税务底稿；行金额按模板来源字段确定性映射，模型不计算税额。
          </span>
        </div>
        <div className="tw-form-grid">
          <label className="dw-field">
            <span>税种</span>
            <select value={taxKind} onChange={(event) => setTaxKind(event.target.value as TaxKind)}>
              {taxKinds.map((kind) => (
                <option key={kind} value={kind}>
                  {taxKindLabels[kind]}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>申报期间（默认账套期间）</span>
            <input
              value={period}
              onChange={(event) => setPeriod(event.target.value)}
              placeholder={book.period}
            />
          </label>
        </div>
        <label className="dw-field">
          <span>生成说明（可选）</span>
          <input value={reason} onChange={(event) => setReason(event.target.value)} />
        </label>
        <div className="tw-actions">
          <button
            type="button"
            className="dw-btn dw-btn-primary"
            disabled={busy || !canEdit}
            onClick={() => void generate()}
          >
            生成申报表草稿
          </button>
          {!canEdit ? (
            <span className="dw-sub">当前账套无制单权限；服务端为最终权限边界。</span>
          ) : null}
        </div>
      </div>
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>申报表版本记录</h3>
        </div>
        {returns.error ? (
          <div className="dw-notice tw-danger" role="alert">
            {returns.error}
          </div>
        ) : null}
        {!returns.data ? (
          <p className="tw-empty">加载中…</p>
        ) : items.length === 0 ? (
          <p className="tw-empty">尚未生成申报表。</p>
        ) : (
          <ul className="tw-list">
            {items.map((item) => (
              <li key={item.id} className="tw-row">
                <button
                  type="button"
                  className={item.id === selectedId ? 'dw-chip is-active' : 'dw-chip'}
                  aria-pressed={item.id === selectedId}
                  onClick={() => setSelectedId(item.id)}
                >
                  {item.period} · {item.tax_kind_label} · v{item.version_no}
                </button>
                <Tag tone={item.confirmed ? 'ok' : 'pending'}>
                  {returnStatusLabels[item.status]}
                </Tag>
                <span>合计 {item.total}</span>
                <span>底稿 v{item.workpaper_version}</span>
                <span>口径 v{item.basis_version_no}</span>
                <span>模板 v{item.template_version_no}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      {selected ? (
        <div className="lw-section">
          <div className="lw-section-head">
            <h3>
              申报表 {selected.period} {selected.tax_kind_label} v{selected.version_no}
            </h3>
            <Tag tone={selected.confirmed ? 'ok' : 'pending'}>
              {returnStatusLabels[selected.status]}
            </Tag>
          </div>
          <table className="tw-table">
            <thead>
              <tr>
                <th>行次</th>
                <th>项目</th>
                <th>来源</th>
                <th>符号</th>
                <th>金额</th>
              </tr>
            </thead>
            <tbody>
              {selected.lines.map((line) => (
                <tr key={line.code}>
                  <td>{line.code}</td>
                  <td>{line.label}</td>
                  <td>
                    {line.source_label ?? line.source}
                    {line.source_label ? `（${line.source}）` : ''}
                  </td>
                  <td>{line.sign}</td>
                  <td>{line.amount}</td>
                </tr>
              ))}
              <tr className="tw-total">
                <td colSpan={4}>合计（合计行 {selected.total_line_code}）</td>
                <td>{selected.total}</td>
              </tr>
            </tbody>
          </table>
          <p className="dw-sub">
            绑定：底稿 v{selected.workpaper_version} /{' '}
            {selected.workpaper_source_digest.slice(0, 16)}… · 口径 v{selected.basis_version_no} /{' '}
            {selected.basis_fingerprint.slice(0, 16)}… · 模板 v{selected.template_version_no} /{' '}
            {selected.template_fingerprint.slice(0, 16)}… · 指纹 {selected.fingerprint.slice(0, 16)}
            …
          </p>
          <p className="dw-sub">
            政策引用：
            {selected.policy_refs.length === 0
              ? '无'
              : selected.policy_refs
                  .map((ref) => `${ref.code ?? ref.entry_id ?? '—'} v${ref.version_no ?? '—'}`)
                  .join('；')}
          </p>
          {selected.confirmed ? (
            <p className="dw-sub">
              本地确认：{selected.confirmed_by ?? '—'} 于 {selected.confirmed_at ?? '—'}；说明：
              {selected.confirm_note || '—'}。外部办理进度请查总览。
            </p>
          ) : selected.created_by === session.user_id ? (
            <p className="tw-action-note">本表由你编制，请交另一位复核人确认。</p>
          ) : (
            <>
              <div className="tw-form-grid">
                <label className="dw-field">
                  <span>独立复核确认说明（可选）</span>
                  <input
                    value={confirmNote}
                    onChange={(event) => setConfirmNote(event.target.value)}
                  />
                </label>
              </div>
              <label className="tw-check">
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={(event) => setConfirmed(event.target.checked)}
                />
                <span>我确认已在本地复核该申报表并与底稿一致；理解确认不等于向税务机关报送</span>
              </label>
              <div className="tw-actions">
                <button
                  type="button"
                  className="dw-btn dw-btn-primary"
                  disabled={busy || !canReview || !confirmed}
                  onClick={() => void confirm()}
                >
                  确认申报表 v{selected.version_no}
                </button>
                {!canReview ? (
                  <span className="dw-sub">
                    当前账号无独立复核权限（制单人不能确认自己生成的申报表）。
                  </span>
                ) : null}
              </div>
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}

function ReceiptsPanel({ session, bookId, canEdit, target }: PanelProps) {
  const [revision, setRevision] = useState(0);
  const returns = useLoad(
    (signal) =>
      api<TaxListResponse<TaxReturn>>(
        `/tax-workbench/returns?${taxQuery({ book_id: bookId, status: 'confirmed' })}`,
        session,
        { signal, force: true },
      ),
    [session, bookId, revision],
  );
  const receipts = useLoad(
    (signal) =>
      api<TaxListResponse<TaxReceipt> & { verification_coverage?: unknown }>(
        `/tax-workbench/receipts?${taxQuery({ book_id: bookId })}`,
        session,
        { signal, force: true },
      ),
    [session, bookId, revision],
  );
  const batches = useLoad(
    (signal) =>
      api<{ items: ReceiptBatch[] }>(
        `/tax-workbench/receipt-batches?${taxQuery({ book_id: bookId })}`,
        session,
        { signal, force: true },
      ),
    [session, bookId, revision],
  );
  const [returnId, setReturnId] = useState(target?.returnId ?? '');
  const [receiptType, setReceiptType] = useState<ReceiptType>(target?.receiptType ?? 'filing');
  const [externalRef, setExternalRef] = useState('');
  const [occurredAt, setOccurredAt] = useState('');
  const [amount, setAmount] = useState('');
  const [note, setNote] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [filename, setFilename] = useState('receipts.csv');
  const [content, setContent] = useState('');
  const [idempotencyKey, setIdempotencyKey] = useState(() => newReceiptIdempotencyKey());
  const [importConfirmed, setImportConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [notice, setNotice] = useState('');

  const confirmedReturns = returns.data?.items ?? [];
  const selectedReturn = confirmedReturns.find((item) => item.id === returnId) ?? null;

  const register = async () => {
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      const result = await api<{ receipt: TaxReceipt }>('/tax-workbench/receipts', session, {
        method: 'POST',
        body: {
          book_id: bookId,
          return_id: returnId,
          receipt_type: receiptType,
          external_ref: externalRef.trim(),
          occurred_at: occurredAt.trim(),
          amount: amount.trim(),
          note: note.trim(),
          confirmed,
        },
      });
      setNotice(
        `已登记${result.receipt.receipt_type_label}（编号 ${result.receipt.external_ref}，金额 ${result.receipt.amount}，来源 ${result.receipt.source}），请交另一位复核人核验。`,
      );
      setExternalRef('');
      setAmount('');
      setNote('');
      setConfirmed(false);
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const importCsv = async () => {
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      const result = await api<{ batch: ReceiptBatch }>('/tax-workbench/receipts/import', session, {
        method: 'POST',
        body: {
          book_id: bookId,
          filename: filename.trim(),
          content,
          idempotency_key: idempotencyKey.trim(),
          confirmed: importConfirmed,
        },
      });
      const batch = result.batch;
      setNotice(
        `回执导入批次 ${batch.filename}：读取 ${batch.row_count} 行，登记 ${batch.receipt_count} 条，错误 ${batch.error_count} 条${batch.replayed ? '（幂等重放，未重复登记）' : ''}。`,
      );
      setImportConfirmed(false);
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="tw-body">
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}
      {formError ? (
        <div className="dw-notice tw-danger" role="alert">
          {formError}
        </div>
      ) : null}
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>人工登记回执</h3>
          <span className="dw-sub">
            只登记人工从电子税局等外部渠道取得的回执；系统不连接电子税局、不自动申报、不代缴款。
          </span>
        </div>
        {canEdit ? (
          <VerificationCoverageNotice coverage={receipts.data?.verification_coverage} />
        ) : null}
        <div className="tw-form-grid">
          <label className="dw-field">
            <span>已确认的申报表</span>
            <select value={returnId} onChange={(event) => setReturnId(event.target.value)}>
              <option value="">— 选择已确认申报表 —</option>
              {confirmedReturns.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.period} · {item.tax_kind_label} · v{item.version_no}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>回执类型</span>
            <select
              value={receiptType}
              onChange={(event) => setReceiptType(event.target.value as ReceiptType)}
            >
              {Object.entries(receiptTypeLabels).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>回执编号（外部流水）</span>
            <input value={externalRef} onChange={(event) => setExternalRef(event.target.value)} />
          </label>
          <label className="dw-field">
            <span>回执日期（YYYY-MM-DD）</span>
            <input value={occurredAt} onChange={(event) => setOccurredAt(event.target.value)} />
          </label>
          <label className="dw-field">
            <span>回执金额（元，逐分精确）</span>
            <input value={amount} onChange={(event) => setAmount(event.target.value)} />
          </label>
        </div>
        <label className="dw-field">
          <span>备注（可选）</span>
          <input value={note} onChange={(event) => setNote(event.target.value)} />
        </label>
        <label className="tw-check">
          <input
            type="checkbox"
            checked={confirmed}
            onChange={(event) => setConfirmed(event.target.checked)}
          />
          <span>我确认该回执由人工取得并录入，非系统自动生成或伪造</span>
        </label>
        <div className="tw-actions">
          <button
            type="button"
            className="dw-btn dw-btn-primary"
            disabled={busy || !canEdit || !selectedReturn}
            onClick={() => void register()}
          >
            登记回执
          </button>
          {!canEdit ? (
            <span className="dw-sub">当前账套无制单权限；服务端为最终权限边界。</span>
          ) : null}
        </div>
      </div>
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>CSV 导入回执</h3>
          <span className="dw-sub">
            列头：return_id,receipt_type,external_ref,occurred_at,amount,note；重复回执与错误行进入批次结果，不覆盖既有登记。
          </span>
        </div>
        <div className="tw-form-grid">
          <label className="dw-field">
            <span>文件名</span>
            <input value={filename} onChange={(event) => setFilename(event.target.value)} />
          </label>
          <label className="dw-field">
            <span>幂等键（8-120 字）</span>
            <input
              value={idempotencyKey}
              onChange={(event) => setIdempotencyKey(event.target.value)}
            />
          </label>
        </div>
        <div className="tw-actions">
          <button
            type="button"
            className="dw-btn"
            onClick={() => setIdempotencyKey(newReceiptIdempotencyKey())}
          >
            生成新幂等键
          </button>
          {selectedReturn ? (
            <button
              type="button"
              className="dw-btn"
              onClick={() =>
                setContent(
                  receiptCsvSample(
                    selectedReturn.id,
                    confirmedReturns
                      .find((item) => item.id === returnId)
                      ?.confirmed_at?.slice(0, 10) ?? '2026-11-15',
                  ),
                )
              }
            >
              填入合成示例 CSV
            </button>
          ) : null}
        </div>
        <label className="dw-field">
          <span>CSV 内容（UTF-8）</span>
          <textarea
            className="tw-code"
            value={content}
            onChange={(event) => setContent(event.target.value)}
            rows={5}
            placeholder="return_id,receipt_type,external_ref,occurred_at,amount,note"
          />
        </label>
        <label className="tw-check">
          <input
            type="checkbox"
            checked={importConfirmed}
            onChange={(event) => setImportConfirmed(event.target.checked)}
          />
          <span>我确认导入文件为人工取得的回执清单，内容真实可追溯</span>
        </label>
        <div className="tw-actions">
          <button
            type="button"
            className="dw-btn dw-btn-primary"
            disabled={busy || !canEdit}
            onClick={() => void importCsv()}
          >
            导入回执 CSV
          </button>
        </div>
      </div>
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>回执登记记录</h3>
        </div>
        {receipts.error ? (
          <div className="dw-notice tw-danger" role="alert">
            {receipts.error}
          </div>
        ) : null}
        {!receipts.data ? (
          <p className="tw-empty">加载中…</p>
        ) : receipts.data.items.length === 0 ? (
          <p className="tw-empty">尚未登记回执。</p>
        ) : (
          <ul className="tw-list">
            {receipts.data.items.map((item) => (
              <li key={item.id} className="tw-row">
                <Tag tone={item.receipt_type === 'filing' ? 'ok' : 'pending'}>
                  {item.receipt_type_label}
                </Tag>
                <span>
                  {item.period} · {item.tax_kind_label} · 申报表 v{item.return_version_no}
                </span>
                <span>编号 {item.external_ref}</span>
                <span>日期 {item.occurred_at}</span>
                <span>金额 {item.amount}</span>
                <span>来源 {item.source}</span>
                {item.note ? <span>备注：{item.note}</span> : null}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>导入批次</h3>
        </div>
        {batches.error ? (
          <div className="dw-notice tw-danger" role="alert">
            {batches.error}
          </div>
        ) : null}
        {!batches.data ? (
          <p className="tw-empty">加载中…</p>
        ) : batches.data.items.length === 0 ? (
          <p className="tw-empty">尚无导入批次。</p>
        ) : (
          <ul className="tw-list">
            {batches.data.items.map((batch) => (
              <li key={batch.id} className="tw-row tw-row-block">
                <div className="tw-row-head">
                  <Tag tone={batch.error_count > 0 ? 'danger' : 'ok'}>
                    {`读取 ${batch.row_count} 行 · 登记 ${batch.receipt_count} 条 · 错误 ${batch.error_count} 条`}
                  </Tag>
                  <span>{batch.filename}</span>
                  <code title={batch.file_sha256}>{batch.file_sha256.slice(0, 16)}</code>
                  {batch.replayed ? <Tag tone="muted">幂等重放</Tag> : null}
                </div>
                {(batch.result.errors ?? []).length > 0 ? (
                  <ul className="tw-error-list">
                    {(batch.result.errors ?? []).map((error, index) => (
                      <li key={index}>{JSON.stringify(error)}</li>
                    ))}
                  </ul>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function FundSourcePanel({
  session,
  bookId,
  kind,
  receipt,
  onBack,
  onChoose,
}: {
  session: Session;
  bookId: string;
  kind: TaxFactKind;
  receipt: TaxFactReceipt;
  onBack: () => void;
  onChoose: (lineId: string) => void;
}) {
  const source = useLoad(
    (signal) =>
      api<FundSourceLines>(
        `/tax-workbench/fund-source-lines?${taxQuery({
          book_id: bookId,
          receipt_id: receipt.id,
        })}`,
        session,
        { signal, force: true },
      ),
    [session, bookId, receipt.id],
  );
  const data = source.data;
  return (
    <div
      className="tw-source-panel"
      aria-label="缴款资金原流水核对"
      data-fund-source-receipt={receipt.id}
    >
      <div className="tw-row tw-row-head">
        <button type="button" className="button secondary" onClick={onBack}>
          返回回执清单
        </button>
        <h4>{kind.label} · 缴款回执原流水核对</h4>
        <Tag tone="pending">只读原流水</Tag>
      </div>
      <p className="tw-hint">
        回执 {receipt.external_ref}（{receipt.occurred_at}）金额 {receipt.amount}（
        {receipt.amount_cents}{' '}
        分）。仅支出方向（负数）且金额一致、未排除、未被其他缴款回执占用的本期原流水可用于核验资金；收入方向（正数）不能证明缴款，禁止用绝对值充抵。不自动改流水、不自动核验、不访问银行或税局。
      </p>
      {source.error ? (
        <div className="dw-notice tw-danger" role="alert">
          {source.error}{' '}
          <button type="button" className="button secondary" onClick={source.reload}>
            重新加载原流水
          </button>
        </div>
      ) : null}
      {!data && !source.error ? <p className="tw-empty">加载原流水…</p> : null}
      {data ? (
        <>
          <p className="tw-hint">
            {data.note} 本期共 {data.line_count} 条，可用于本次核验 {data.matched_count} 条。
          </p>
          {data.lines.length === 0 ? (
            <p className="tw-empty">本期没有银行原流水；请先在银行流水导入或写回后核对。</p>
          ) : (
            <ul className="tw-list">
              {data.lines.map((line) => (
                <li key={line.id} className="tw-row tw-row-block" data-bank-line-id={line.id}>
                  <div className="tw-row-head">
                    <Tag tone={line.usable ? 'ok' : line.direction_ok ? 'pending' : 'danger'}>
                      {line.direction_label}
                    </Tag>
                    <span>流水 {line.id}</span>
                    <span>日期 {line.line_date}</span>
                    <span>{line.description}</span>
                    <span>流水金额 {line.amount} 元</span>
                    <span>回执金额 {data.receipt_amount} 元</span>
                    <span>差额 {line.difference} 元</span>
                    <span>流水状态 {line.status}</span>
                    {line.occupied ? (
                      <span>已占用回执 {line.occupied_by_receipt_ids.join('、')}</span>
                    ) : null}
                  </div>
                  <div className="tw-row">
                    <span className="dw-sub" aria-label={`流水 ${line.id} 核对结论`}>
                      {line.usable
                        ? '支出方向、金额一致且未被其他回执占用，可用于本次缴款核验'
                        : fundSourceBlockReason(line)}
                    </span>
                    <button
                      type="button"
                      className="dw-btn"
                      disabled={!line.usable}
                      onClick={() => onChoose(line.id)}
                    >
                      采用该流水并返回清单
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
          <div className="tw-row">
            <button type="button" className="button secondary" onClick={onBack}>
              返回回执清单
            </button>
          </div>
        </>
      ) : null}
    </div>
  );
}

function FactsPanel({
  initialReceipt,
  session,
  bookId,
  canReview,
  canEdit,
  openTax,
  target,
  book,
}: PanelProps & { book: Book }) {
  const [revision, setRevision] = useState(0);
  const [investigatingKind, setInvestigatingKind] = useState('');
  const [note, setNote] = useState('');
  const [bankLines, setBankLines] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [notice, setNotice] = useState('');
  const [sourceView, setSourceView] = useState<{
    kind: TaxFactKind;
    receipt: TaxFactReceipt;
  } | null>(null);
  const facts = useTaxFacts(session, book, revision);
  useEffect(() => {
    if (initialReceipt && facts.data && !facts.loading) {
      const item = document.getElementById('tax-receipt-' + initialReceipt);
      if (item) item.focus();
      else setNotice('这笔回执已变化或不在当前期间，请返回待办刷新。');
      return;
    }
    if (target?.receiptType && facts.data && !facts.loading) {
      document.getElementById('verify-' + target.kind)?.scrollIntoView({ block: 'start' });
    }
  }, [target, facts.loading, facts.data, initialReceipt]);

  const verifyReceipt = async (
    kind: TaxFactKind,
    receipt: TaxFactReceipt,
    decision: 'verified' | 'rejected',
  ) => {
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      await api('/tax-workbench/receipts/verify', session, {
        method: 'POST',
        body: {
          book_id: bookId,
          receipt_id: receipt.id,
          decision,
          confirmed: decision === 'verified',
          note: note.trim(),
        },
      });
      setNotice(
        `已记录 ${kind.label} ${receipt.receipt_type === 'filing' ? '申报' : '缴款'}回执 ${receipt.external_ref} 的人工核验结论（${decision === 'verified' ? '核验通过' : '核验不通过'}）；仅记录人工核对结果，系统不访问税局、不生成回执。`,
      );
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const verifyFund = async (kind: TaxFactKind, receipt: TaxFactReceipt) => {
    const bankLineId = (bankLines[receipt.id] ?? '').trim();
    if (!bankLineId) {
      setFormError('请填写与缴款回执对应的银行流水行编号后再核验资金到账');
      return;
    }
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      await api('/tax-workbench/receipts/verify-fund', session, {
        method: 'POST',
        body: {
          book_id: bookId,
          receipt_id: receipt.id,
          bank_line_id: bankLineId,
          decision: 'verified',
          confirmed: true,
          note: note.trim(),
        },
      });
      setNotice(
        `已记录 ${kind.label} 缴款回执 ${receipt.external_ref} 与银行流水 ${bankLineId} 的资金核验；未核验前不写成已缴款。`,
      );
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const factPeriod = facts.data?.period ?? '';

  const chooseSourceLine = (receiptId: string, lineId: string) => {
    setBankLines((current) => ({ ...current, [receiptId]: lineId }));
    setSourceView(null);
    setNotice(
      `已选择银行流水 ${lineId}；请人工核对应缴回执金额与支出方向，返回回执清单后点击“核验资金到账”。`,
    );
  };

  return (
    <div className="lw-stack">
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>税款事实与外部证据</h3>
        </div>
        <p className="tw-hint">
          区分计算、复核、本地表确认、人工申报登记、外部回执核验、缴款登记与资金核验；仅本地确认或仅登记回执不等同于已申报/已缴款，必须由独立复核人人工核验后，其他页面与本工作台才显示为已核验。
        </p>
        {facts.error ? (
          <div className="dw-notice tw-danger" role="alert">
            {facts.error}
          </div>
        ) : null}
        {formError ? (
          <div className="dw-notice tw-danger" role="alert">
            {formError}
          </div>
        ) : null}
        {notice ? <div className="dw-notice tw-ok">{notice}</div> : null}
        {facts.error ? (
          <button type="button" className="button secondary" onClick={facts.reload}>
            未检查，重新读取
          </button>
        ) : !facts.data || facts.loading ? (
          <p className="tw-empty">加载中…</p>
        ) : sourceView ? (
          <FundSourcePanel
            session={session}
            bookId={bookId}
            kind={sourceView.kind}
            receipt={sourceView.receipt}
            onBack={() => setSourceView(null)}
            onChoose={(lineId) => chooseSourceLine(sourceView.receipt.id, lineId)}
          />
        ) : (
          <>
            <p className="tw-hint">
              期间 {facts.data.period} · 整期外部申报核验：
              {facts.data.summary.external_filing_verified
                ? '增值税与附加税均已核验'
                : '尚未全部核验'}
            </p>
            {Object.values(facts.data.kinds)
              .filter((kind) => !target || target.kind === kind.kind)
              .map((kind) => (
                <div key={kind.kind} className="lw-section" data-tax-fact-kind={kind.kind}>
                  <div className="lw-section-head">
                    <h4>{kind.label}</h4>
                    <Tag
                      tone={
                        kind.external_verified ? 'ok' : kind.local_confirmed ? 'pending' : 'muted'
                      }
                    >
                      {handlingLabel(kind)}
                    </Tag>
                    <Tag tone={kind.supported ? 'ok' : 'pending'}>
                      {kind.supported ? '系统支持部分环节' : '仅支持待人工清单'}
                    </Tag>
                    <Tag
                      tone={
                        kind.paid_state === 'paid_verified' || kind.paid_state === 'not_required'
                          ? 'ok'
                          : kind.paid_state === 'paid_unverified' || kind.paid_state === 'partial'
                            ? 'pending'
                            : 'muted'
                      }
                    >
                      {kind.paid_state_label}
                    </Tag>
                  </div>
                  {kind.external_reason ? <p className="tw-hint">{kind.external_reason}</p> : null}
                  <div className="tw-row tw-investigation-entry">
                    <button
                      type="button"
                      className="button secondary"
                      aria-expanded={investigatingKind === kind.kind}
                      onClick={() =>
                        setInvestigatingKind((current) => (current === kind.kind ? '' : kind.kind))
                      }
                    >
                      {investigatingKind === kind.kind
                        ? `收起${kind.label}缺件调查`
                        : `发起${kind.label}缺件调查`}
                    </button>
                    <span className="tw-hint">查找缺少的资料和办理依据，本次调查只读。</span>
                  </div>
                  {investigatingKind === kind.kind ? (
                    <BusinessInvestigationPanel
                      key={`${session.scope_key}:${bookId}:${factPeriod}:${kind.kind}`}
                      session={session}
                      bookId={bookId}
                      period={factPeriod}
                      initialKind="tax_missing"
                      initialTargetId={kind.kind}
                      allowedKinds={['tax_missing']}
                      targetLabel={`${kind.label}（${factPeriod}）`}
                      autoStart
                      embedded
                      onClose={() => setInvestigatingKind('')}
                      onReturn={() => setInvestigatingKind('')}
                      onConfirmed={() => undefined}
                    />
                  ) : null}
                  <ul className="tw-list">
                    {(kind.stage_order.length > 0
                      ? kind.stage_order
                          .map((key) => kind.stages[key])
                          .filter((stage): stage is TaxFactStage => Boolean(stage))
                      : Object.values(kind.stages)
                    ).map((stage) => (
                      <li key={stage.key} className="tw-row tw-row-block">
                        <div className="tw-row-head">
                          <Tag
                            tone={
                              stage.done ? 'ok' : stage.status === 'blocked' ? 'danger' : 'pending'
                            }
                          >
                            {stage.done
                              ? '已完成'
                              : stage.status === 'not_applicable'
                                ? '不适用'
                                : stage.status === 'blocked'
                                  ? '待核对'
                                  : '待办理'}
                          </Tag>
                          <span>{stage.label}</span>
                          {stage.evidence_source ? (
                            <details>
                              <summary>证据编号</summary>
                              <code>{stage.evidence_source}</code>
                            </details>
                          ) : null}
                        </div>
                        {stage.evidence ? <span>证据：{stage.evidence}</span> : null}
                        {stage.reason ? (
                          <span className="tw-action-note">{stage.reason}</span>
                        ) : null}
                        <TaxStageAction
                          fact={kind}
                          stage={stage}
                          session={session}
                          canEdit={canEdit}
                          canReview={canReview}
                          openTax={openTax}
                        />
                      </li>
                    ))}
                  </ul>
                  <p className="tw-hint">
                    待人工：{kind.pending_manual.length > 0 ? kind.pending_manual.join('；') : '无'}
                  </p>
                  <p className="tw-hint">
                    已登记缴款 {kind.registered_paid_cents} 分 · 已核验缴款{' '}
                    {kind.verified_paid_cents} 分
                  </p>
                  {kind.supported && kind.receipts.length > 0 ? (
                    <div className="lw-section">
                      <div className="lw-section-head" id={'verify-' + kind.kind}>
                        <h5>回执人工核验</h5>
                      </div>
                      <div className="tw-row">
                        <label className="dw-field">
                          <span>核验说明（可选）</span>
                          <input
                            value={note}
                            maxLength={500}
                            onChange={(event) => setNote(event.target.value)}
                            placeholder="记录核对要点"
                          />
                        </label>
                      </div>
                      <ul className="tw-list">
                        {kind.receipts.map((receipt) => (
                          <li
                            key={receipt.id}
                            id={'tax-receipt-' + receipt.id}
                            tabIndex={-1}
                            className="tw-row tw-row-block"
                          >
                            <div className="tw-row-head">
                              <Tag tone={receipt.receipt_type === 'filing' ? 'ok' : 'pending'}>
                                {receiptTypeLabels[receipt.receipt_type]}
                              </Tag>
                              <span>编号 {receipt.external_ref}</span>
                              <span>日期 {receipt.occurred_at}</span>
                              <span>金额 {receipt.amount}</span>
                              <span>来源 {receipt.source}</span>
                            </div>
                            {receipt.receipt_type === 'payment' ? (
                              <div className="tw-row">
                                <button
                                  type="button"
                                  className="button secondary"
                                  onClick={() => setSourceView({ kind, receipt })}
                                >
                                  核对原流水（直达）
                                </button>
                                <span className="tw-hint">
                                  从缴款回执差异直达本期银行原流水，核对方向与金额后返回清单；不自动改流水、不自动核验。
                                </span>
                              </div>
                            ) : null}
                            {receipt.receipt_type === 'payment' && bankLines[receipt.id] ? (
                              <span className="tw-action-note">
                                已选流水：{bankLines[receipt.id]}
                              </span>
                            ) : null}
                            {receipt.superseded ? (
                              <span className="tw-action-note">
                                登记已更正或作废，旧回执仅供查阅。
                              </span>
                            ) : receipt.created_by === session.user_id ||
                              receipt.registered_by === session.user_id ? (
                              <span className="tw-action-note">
                                本回执由你登记，请交另一位复核人核验。
                              </span>
                            ) : receipt.can_verify === false ? (
                              <span className="tw-action-note">
                                请由未参与登记的授权复核人核验。无人符合时暂停办理，请负责人调整分工。
                              </span>
                            ) : canReview ? (
                              <div className="tw-row">
                                <button
                                  type="button"
                                  className="button secondary"
                                  disabled={busy}
                                  onClick={() => void verifyReceipt(kind, receipt, 'verified')}
                                >
                                  核验通过
                                </button>
                                <button
                                  type="button"
                                  className="button secondary"
                                  disabled={busy}
                                  onClick={() => void verifyReceipt(kind, receipt, 'rejected')}
                                >
                                  核验不通过
                                </button>
                                {receipt.receipt_type === 'payment' ? (
                                  <>
                                    <label className="dw-field">
                                      <span>银行流水行编号</span>
                                      <input
                                        value={bankLines[receipt.id] ?? ''}
                                        onChange={(event) =>
                                          setBankLines((current) => ({
                                            ...current,
                                            [receipt.id]: event.target.value,
                                          }))
                                        }
                                        placeholder="支出方向（负数）银行流水行 ID，可先点“核对原流水（直达）”选择"
                                      />
                                    </label>
                                    <button
                                      type="button"
                                      className="button secondary"
                                      disabled={busy}
                                      onClick={() => void verifyFund(kind, receipt)}
                                    >
                                      核验资金到账
                                    </button>
                                    <span className="tw-hint">
                                      仅支出方向（负数）且金额一致、未被其他回执占用的原流水可核验缴款；收入方向（正数）不能证明缴款，系统不自动改流水、不自动核验。
                                    </span>
                                  </>
                                ) : null}
                              </div>
                            ) : (
                              <span className="tw-action-note">
                                当前账号无独立复核权限，仅可查看已核验结果。
                              </span>
                            )}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </div>
              ))}
          </>
        )}
      </div>
    </div>
  );
}

function VariancePanel({ session, bookId, canEdit }: PanelProps) {
  const [revision, setRevision] = useState(0);
  const returns = useLoad(
    (signal) =>
      api<TaxListResponse<TaxReturn>>(
        `/tax-workbench/returns?${taxQuery({ book_id: bookId, status: 'confirmed' })}`,
        session,
        { signal, force: true },
      ),
    [session, bookId, revision],
  );
  const variances = useLoad(
    (signal) =>
      api<TaxListResponse<TaxVariance>>(
        `/tax-workbench/variances?${taxQuery({ book_id: bookId })}`,
        session,
        { signal, force: true },
      ),
    [session, bookId, revision],
  );
  const [returnId, setReturnId] = useState('');
  const [reason, setReason] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [notice, setNotice] = useState('');

  const items = variances.data?.items ?? [];
  const selected = items.find((item) => item.id === selectedId) ?? null;

  const recompute = async () => {
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      const result = await api<{ variance: TaxVariance }>('/tax-workbench/variances', session, {
        method: 'POST',
        body: { book_id: bookId, return_id: returnId, reason: reason.trim() },
      });
      setSelectedId(result.variance.id);
      setNotice(
        `差异复算 v${result.variance.version_no} 完成：状态 ${
          varianceStatusLabels[result.variance.status] ?? result.variance.status
        }，差异 ${result.variance.difference_count} 项；复算只读事实，不改动任何凭证、申报表或账簿。`,
      );
      setReason('');
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="tw-body">
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}
      {formError ? (
        <div className="dw-notice tw-danger" role="alert">
          {formError}
        </div>
      ) : null}
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>按当前事实复算差异</h3>
          <span className="dw-sub">
            逐分核对申报表与当前底稿、口径、模板、政策引用及回执；差异逐项列示，状态以阻断差异为准。
          </span>
        </div>
        <div className="tw-form-grid">
          <label className="dw-field">
            <span>已确认的申报表</span>
            <select value={returnId} onChange={(event) => setReturnId(event.target.value)}>
              <option value="">— 选择已确认申报表 —</option>
              {(returns.data?.items ?? []).map((item) => (
                <option key={item.id} value={item.id}>
                  {item.period} · {item.tax_kind_label} · v{item.version_no} · 合计 {item.total}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>复算说明（可选）</span>
            <input value={reason} onChange={(event) => setReason(event.target.value)} />
          </label>
        </div>
        <div className="tw-actions">
          <button
            type="button"
            className="dw-btn dw-btn-primary"
            disabled={busy || !canEdit || !returnId}
            onClick={() => void recompute()}
          >
            复算差异
          </button>
          {!canEdit ? (
            <span className="dw-sub">当前账套无制单权限；服务端为最终权限边界。</span>
          ) : null}
        </div>
      </div>
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>差异复算记录</h3>
        </div>
        {variances.error ? (
          <div className="dw-notice tw-danger" role="alert">
            {variances.error}
          </div>
        ) : null}
        {!variances.data ? (
          <p className="tw-empty">加载中…</p>
        ) : items.length === 0 ? (
          <p className="tw-empty">尚未进行差异复算。</p>
        ) : (
          <ul className="tw-list">
            {items.map((item) => (
              <li key={item.id} className="tw-row">
                <button
                  type="button"
                  className={item.id === selectedId ? 'dw-chip is-active' : 'dw-chip'}
                  aria-pressed={item.id === selectedId}
                  onClick={() => setSelectedId(item.id)}
                >
                  {item.period} · {item.tax_kind_label} · v{item.version_no}
                </button>
                <Tag tone={varianceTone(item.status)}>
                  {varianceStatusLabels[item.status] ?? item.status}
                </Tag>
                <span>差异 {item.difference_count} 项</span>
                <span>回执 {item.receipts_count} 条</span>
                <span>申报表 v{item.return_version_no}</span>
                <code title={item.content_sha256}>{item.content_sha256.slice(0, 16)}</code>
              </li>
            ))}
          </ul>
        )}
      </div>
      {selected ? (
        <div className="lw-section">
          <div className="lw-section-head">
            <h3>
              复算 v{selected.version_no}（{selected.period} · {selected.tax_kind_label}）
            </h3>
            <Tag tone={varianceTone(selected.status)}>
              {varianceStatusLabels[selected.status] ?? selected.status}
            </Tag>
          </div>
          {selected.differences.length === 0 ? (
            <p className="tw-clean">
              当前复算未发现差异：申报表与底稿、口径、模板、政策引用及回执逐分一致。
            </p>
          ) : (
            <ul className="tw-diff-list">
              {selected.differences.map((diff, index) => (
                <li key={`${diff.code}-${index}`} className="tw-diff">
                  <div className="tw-row-head">
                    <Tag tone="danger">{diff.severity === 'blocking' ? '阻断' : diff.severity}</Tag>
                    <code>{diff.code}</code>
                    <span>{diff.message}</span>
                  </div>
                  {diff.return_value !== undefined && diff.return_value !== null ? (
                    <p className="dw-sub">申报表值：{JSON.stringify(diff.return_value)}</p>
                  ) : null}
                  {diff.current_value !== undefined && diff.current_value !== null ? (
                    <p className="dw-sub">当前值：{JSON.stringify(diff.current_value)}</p>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
          <p className="dw-sub">
            对照依据：底稿 v{selected.current_workpaper_version ?? '—'} · 口径 v
            {selected.current_basis_version_no ?? '—'} · 回执 {selected.receipts_count} 条（指纹{' '}
            {selected.receipts_sha256.slice(0, 16)}…）· 复算摘要{' '}
            {selected.content_sha256.slice(0, 16)}…
          </p>
        </div>
      ) : null}
    </div>
  );
}

function PolicyPanel({ session, bookId, canManage }: PanelProps) {
  const [revision, setRevision] = useState(0);
  const [kindFilter, setKindFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [codeInput, setCodeInput] = useState('');
  const [periodInput, setPeriodInput] = useState('');
  const [filters, setFilters] = useState({ kind: '', status: '', code: '', period: '' });
  const entries = useLoad(
    (signal) =>
      api<PolicyEntryListResponse>(
        `/tax-policy/entries?${taxQuery({
          book_id: bookId,
          kind: filters.kind,
          status: filters.status,
          code: filters.code,
          period: filters.period,
        })}`,
        session,
        { signal, force: true },
      ),
    [session, bookId, revision, filters],
  );
  const [references, setReferences] = useState<PolicyReferences | null>(null);
  const [referenceError, setReferenceError] = useState('');

  const [kind, setKind] = useState<PolicyKind>('vat_output');
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [rateBp, setRateBp] = useState('');
  const [basis, setBasis] = useState('');
  const [authority, setAuthority] = useState('');
  const [sourceRef, setSourceRef] = useState('');
  const [taxpayerType, setTaxpayerType] = useState<TaxpayerType>('all');
  const [effectiveFrom, setEffectiveFrom] = useState('');
  const [note, setNote] = useState('');
  const [reason, setReason] = useState('');
  const [retireTarget, setRetireTarget] = useState('');
  const [retireTo, setRetireTo] = useState('');
  const [retireReason, setRetireReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [notice, setNotice] = useState('');

  const createEntry = async () => {
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      const result = await api<PolicyEntry>('/tax-policy/entries', session, {
        method: 'POST',
        body: {
          book_id: bookId,
          kind,
          code: code.trim(),
          name: name.trim(),
          rate_bp: Number(rateBp),
          basis: basis.trim(),
          authority: authority.trim(),
          source_ref: sourceRef.trim(),
          taxpayer_type: taxpayerType,
          effective_from: effectiveFrom.trim(),
          note: note.trim(),
          reason: reason.trim(),
        },
      });
      setNotice(
        `政策条目 ${result.code} v${result.version_no} 已登记：${result.name}，比率 ${result.rate_text}，生效 ${result.effective_period_text}。新版本不会与旧版本生效期重叠，旧版本保留可查。`,
      );
      setCode('');
      setName('');
      setRateBp('');
      setBasis('');
      setAuthority('');
      setSourceRef('');
      setNote('');
      setReason('');
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const retireEntry = async () => {
    if (!retireTarget) {
      setFormError('请选择要停用的政策条目。');
      return;
    }
    setBusy(true);
    setFormError('');
    setNotice('');
    try {
      const result = await api<PolicyEntry>(`/tax-policy/entries/${retireTarget}/retire`, session, {
        method: 'POST',
        body: { book_id: bookId, effective_to: retireTo.trim(), reason: retireReason.trim() },
      });
      setNotice(
        `政策条目 ${result.code} v${result.version_no} 已停用，适用截止 ${result.effective_to ?? '—'}；过期条目不再按现行政策回答。`,
      );
      setRetireTarget('');
      setRetireTo('');
      setRetireReason('');
      setRevision((value) => value + 1);
    } catch (failure: unknown) {
      setFormError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  const loadReferences = async (entryId: string) => {
    setReferenceError('');
    try {
      const result = await api<PolicyReferences>(
        `/tax-policy/entries/${entryId}/references?${taxQuery({ book_id: bookId })}`,
        session,
        { force: true },
      );
      setReferences(result);
    } catch (failure: unknown) {
      setReferenceError(errorMessage(failure));
    }
  };

  const items = entries.data?.items ?? [];

  return (
    <div className="tw-body">
      {notice ? (
        <div className="dw-notice" role="status">
          {notice}
        </div>
      ) : null}
      {formError ? (
        <div className="dw-notice tw-danger" role="alert">
          {formError}
        </div>
      ) : null}
      <p className="dw-sub">{taxPolicyBoundaryText}</p>
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>政策库条目</h3>
          <span className="dw-sub">{policyAsOfText(filters.period || null)}</span>
        </div>
        <div className="tw-form-grid">
          <label className="dw-field">
            <span>政策类型</span>
            <select value={kindFilter} onChange={(event) => setKindFilter(event.target.value)}>
              <option value="">全部</option>
              {(
                entries.data?.kinds ??
                policyKinds.map((item) => ({ kind: item, label: policyKindLabels[item] }))
              ).map((item) => (
                <option key={item.kind} value={item.kind}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>状态</span>
            <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
              <option value="">全部</option>
              {Object.entries(policyStatusLabels).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>条目代码</span>
            <input value={codeInput} onChange={(event) => setCodeInput(event.target.value)} />
          </label>
          <label className="dw-field">
            <span>按期间判定是否现行（YYYY-MM）</span>
            <input
              value={periodInput}
              onChange={(event) => setPeriodInput(event.target.value)}
              placeholder="2026-11"
            />
          </label>
        </div>
        <div className="tw-actions">
          <button
            type="button"
            className="dw-btn"
            onClick={() =>
              setFilters({
                kind: kindFilter,
                status: statusFilter,
                code: codeInput.trim(),
                period: periodInput.trim(),
              })
            }
          >
            查询
          </button>
          {entries.data ? (
            <span className="dw-sub">
              共 {entries.data.counts.entries} 条，生效分组 {entries.data.counts.active_groups} 组
            </span>
          ) : null}
        </div>
        {entries.error ? (
          <div className="dw-notice tw-danger" role="alert">
            {entries.error}
          </div>
        ) : null}
        {!entries.data ? (
          <p className="tw-empty">加载中…</p>
        ) : items.length === 0 ? (
          <p className="tw-empty">政策库暂无匹配条目；无政策覆盖时问答将明确拒答。</p>
        ) : (
          <ul className="tw-list">
            {items.map((entry) => (
              <li key={entry.id} className="tw-row tw-row-block">
                <div className="tw-row-head">
                  <Tag tone={entry.status === 'active' ? 'ok' : 'muted'}>
                    {`${entry.kind_label} · ${entry.code} · v${entry.version_no} · ${entry.status_label}`}
                  </Tag>
                  <strong>{entry.name}</strong>
                  <span>比率 {entry.rate_text}</span>
                  <span>适用 {entry.taxpayer_label}</span>
                  <span>生效 {entry.effective_period_text}</span>
                  {entry.effective_as_of ? (
                    <Tag tone={policyEffectiveTone(entry.effective_as_of)}>
                      {effectiveAsOfLabels[entry.effective_as_of] ?? entry.effective_as_of}
                    </Tag>
                  ) : null}
                </div>
                <p className="dw-sub">
                  计税依据：{entry.basis}；出处：{entry.authority}
                  {entry.source_ref ? `；来源引用：${entry.source_ref}` : ''}
                </p>
                <p className="dw-sub">
                  指纹 <code title={entry.fingerprint}>{entry.fingerprint.slice(0, 16)}</code>
                  {entry.note ? `；备注：${entry.note}` : ''}
                </p>
                <div className="tw-actions">
                  <button
                    type="button"
                    className="dw-btn"
                    onClick={() => void loadReferences(entry.id)}
                  >
                    引用查询
                  </button>
                  {entry.status === 'active' ? (
                    <button
                      type="button"
                      className="dw-btn"
                      onClick={() => {
                        setRetireTarget(entry.id);
                        setRetireTo('');
                        setRetireReason('');
                      }}
                    >
                      选择停用
                    </button>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
      {retireTarget ? (
        <div className="lw-section">
          <div className="lw-section-head">
            <h3>停用政策条目</h3>
            <span className="dw-sub">
              停用只记录适用截止月份，不删除历史；过期条目不再按现行政策回答。
            </span>
          </div>
          <div className="tw-form-grid">
            <label className="dw-field">
              <span>适用截止月份（YYYY-MM）</span>
              <input value={retireTo} onChange={(event) => setRetireTo(event.target.value)} />
            </label>
          </div>
          <label className="dw-field">
            <span>停用原因（3-500 字）</span>
            <textarea
              value={retireReason}
              onChange={(event) => setRetireReason(event.target.value)}
            />
          </label>
          <div className="tw-actions">
            <button
              type="button"
              className="dw-btn dw-btn-primary"
              disabled={busy || !canManage}
              onClick={() => void retireEntry()}
            >
              确认停用
            </button>
            <button type="button" className="dw-btn" onClick={() => setRetireTarget('')}>
              取消
            </button>
          </div>
        </div>
      ) : null}
      {references || referenceError ? (
        <div className="lw-section">
          <div className="lw-section-head">
            <h3>引用查询</h3>
          </div>
          {referenceError ? (
            <div className="dw-notice tw-danger" role="alert">
              {referenceError}
            </div>
          ) : null}
          {references ? (
            <>
              <p className="dw-sub">
                条目 {references.entry.code} v{references.entry.version_no}（
                {references.entry.authority}） 被以下口径/申报表/问答引用：
              </p>
              <ul className="tw-list">
                {references.basis_versions.map((basis) => (
                  <li key={basis.id} className="tw-row">
                    <Tag tone="muted">申报口径</Tag>
                    <span>
                      {basis.tax_kind_label} · v{basis.version_no} · {basis.name} · {basis.status}
                    </span>
                    <span>
                      适用 {effectiveRangeText(basis.applicable_from, basis.applicable_to)}
                    </span>
                  </li>
                ))}
                {references.return_runs.map((run) => (
                  <li key={run.id} className="tw-row">
                    <Tag tone="muted">申报表</Tag>
                    <span>
                      {run.period} · {run.tax_kind} · v{run.version_no} · {run.status}
                    </span>
                  </li>
                ))}
                <li className="tw-row">
                  <Tag tone="muted">政策问答审计</Tag>
                  <span>{references.qa_event_count} 条问答引用记录</span>
                </li>
              </ul>
              {references.basis_versions.length === 0 && references.return_runs.length === 0 ? (
                <p className="tw-empty">暂无口径或申报表引用该条目。</p>
              ) : null}
            </>
          ) : null}
        </div>
      ) : null}
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>登记政策条目（版本化）</h3>
          <span className="dw-sub">
            只登记经业务/税务确认并带出处的政策条目；不引入未授权政策源，比率以万分之一为单位的整数（如
            1% = 100）。
          </span>
        </div>
        <div className="tw-form-grid">
          <label className="dw-field">
            <span>政策类型</span>
            <select value={kind} onChange={(event) => setKind(event.target.value as PolicyKind)}>
              {policyKinds.map((item) => (
                <option key={item} value={item}>
                  {policyKindLabels[item]}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>条目代码（如 vat_small_2026）</span>
            <input value={code} onChange={(event) => setCode(event.target.value)} />
          </label>
          <label className="dw-field">
            <span>条目名称</span>
            <input value={name} onChange={(event) => setName(event.target.value)} />
          </label>
          <label className="dw-field">
            <span>比率（万分之一整数，rate_bp）</span>
            <input
              value={rateBp}
              onChange={(event) => setRateBp(event.target.value)}
              placeholder="100 = 1%"
            />
          </label>
          <label className="dw-field">
            <span>适用纳税人类型</span>
            <select
              value={taxpayerType}
              onChange={(event) => setTaxpayerType(event.target.value as TaxpayerType)}
            >
              {Object.entries(taxpayerTypeLabels).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="dw-field">
            <span>生效月份（YYYY-MM）</span>
            <input
              value={effectiveFrom}
              onChange={(event) => setEffectiveFrom(event.target.value)}
              placeholder="2026-01"
            />
          </label>
        </div>
        <label className="dw-field">
          <span>计税依据说明（2-200 字）</span>
          <input value={basis} onChange={(event) => setBasis(event.target.value)} />
        </label>
        <label className="dw-field">
          <span>政策出处（文号/发布机关，经确认来源，3-200 字）</span>
          <input value={authority} onChange={(event) => setAuthority(event.target.value)} />
        </label>
        <label className="dw-field">
          <span>来源链接或文件引用（可选）</span>
          <input value={sourceRef} onChange={(event) => setSourceRef(event.target.value)} />
        </label>
        <label className="dw-field">
          <span>备注（可选）</span>
          <input value={note} onChange={(event) => setNote(event.target.value)} />
        </label>
        <label className="dw-field">
          <span>录入依据与确认过程（3-500 字）</span>
          <textarea value={reason} onChange={(event) => setReason(event.target.value)} />
        </label>
        <div className="tw-actions">
          <button
            type="button"
            className="dw-btn dw-btn-primary"
            disabled={busy || !canManage}
            onClick={() => void createEntry()}
          >
            登记政策条目版本
          </button>
          {!canManage ? (
            <span className="dw-sub">当前账套无管理权限；服务端为最终权限边界。</span>
          ) : null}
        </div>
      </div>
    </div>
  );
}

function QaPanel({ session, bookId }: PanelProps) {
  const [question, setQuestion] = useState('');
  const [period, setPeriod] = useState('');
  const [taxpayerType, setTaxpayerType] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<PolicyQaResult | null>(null);

  const ask = async () => {
    setBusy(true);
    setError('');
    try {
      const body: Record<string, unknown> = { book_id: bookId, question: question.trim() };
      if (period.trim()) body.period = period.trim();
      if (taxpayerType) body.taxpayer_type = taxpayerType;
      const answer = await api<PolicyQaResult>('/tax-policy/qa', session, {
        method: 'POST',
        body,
      });
      setResult(answer);
    } catch (failure: unknown) {
      setError(errorMessage(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="tw-body">
      <p className="dw-sub">{taxQaBoundaryText}</p>
      <div className="lw-section">
        <div className="lw-section-head">
          <h3>确定性政策问答</h3>
          <span className="dw-sub">
            只从本政策库与已登记的纳税人档案回答并给出处；无政策覆盖或信息不足时明确拒答。
          </span>
        </div>
        <div className="tw-form-grid">
          <label className="dw-field">
            <span>期间（YYYY-MM，可留空由问题中解析）</span>
            <input
              value={period}
              onChange={(event) => setPeriod(event.target.value)}
              placeholder="2026-11"
            />
          </label>
          <label className="dw-field">
            <span>纳税人类型（可留空由问题或档案解析）</span>
            <select value={taxpayerType} onChange={(event) => setTaxpayerType(event.target.value)}>
              <option value="">自动判断（问题/档案）</option>
              <option value="small_scale">小规模纳税人</option>
              <option value="general">一般纳税人</option>
            </select>
          </label>
        </div>
        <label className="dw-field">
          <span>政策问题（4-500 字，只问口径/政策条目，不含税额计算）</span>
          <textarea
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            rows={3}
            placeholder="例如：2026年11月小规模纳税人增值税征收率是多少？"
          />
        </label>
        <div className="tw-actions">
          <button
            type="button"
            className="dw-btn dw-btn-primary"
            disabled={busy || question.trim().length < 4}
            onClick={() => void ask()}
          >
            查询政策库
          </button>
          <span className="dw-sub">问答不调用模型、不计算税额，模型不选择税率、不编造政策。</span>
        </div>
        {error ? (
          <div className="dw-notice tw-danger" role="alert">
            {error}
          </div>
        ) : null}
      </div>
      {result ? (
        <div className="lw-section">
          <div className="lw-section-head">
            <h3>回答</h3>
            <Tag tone={qaTone(result.status)}>
              {result.status === 'grounded' ? '已按政策库回答' : '明确拒答'}
            </Tag>
          </div>
          <p className="tw-answer">{result.answer}</p>
          <p className="dw-sub">
            结果代码：{qaResultLabel(result.code)}（{result.code}）；期间 {result.period ?? '—'}
            ；纳税人 {result.taxpayer_label ?? '—'}（来源 {result.taxpayer_source ?? '—'}
            ）；政策类型 {result.kind_label ?? '—'}；确定性 {String(result.deterministic)}；使用模型{' '}
            {String(result.model_used)}；执行税额计算 {String(result.calculation_performed)}。
          </p>
          {result.citations.length > 0 ? (
            <ul className="tw-citations">
              {result.citations.map((citation: PolicyCitation) => (
                <li key={citation.entry_id} className="tw-citation">
                  <div className="tw-row-head">
                    <Tag tone="ok">{`${citation.kind_label} · ${citation.code} · v${citation.version_no}`}</Tag>
                    <strong>{citation.name}</strong>
                    <span>比率 {citation.rate_text}</span>
                    <span>适用 {citation.taxpayer_label}</span>
                  </div>
                  <p className="dw-sub">
                    计税依据：{citation.basis}；出处：{citation.authority}
                    {citation.source_ref ? `；来源引用：${citation.source_ref}` : ''}
                  </p>
                  <p className="dw-sub">
                    生效 {effectiveRangeText(citation.effective_from, citation.effective_to)}；状态{' '}
                    {policyStatusLabels[citation.status]}；指纹{' '}
                    <code title={citation.fingerprint}>{citation.fingerprint.slice(0, 16)}</code>
                  </p>
                </li>
              ))}
            </ul>
          ) : (
            <p className="dw-sub">
              本次未引用任何政策条目：政策库无覆盖或信息不足时明确拒答，不以模型猜测税率或政策。
            </p>
          )}
          <p className="dw-sub">{result.disclaimer}</p>
          <p className="dw-sub">{result.boundary}</p>
        </div>
      ) : null}
    </div>
  );
}

export function TaxWorkbench({
  initialReceipt,
  session,
  books,
  bookId,
  onBookChange,
}: {
  session: Session;
  books: Book[];
  initialReceipt?: string;
  bookId: string;
  onBookChange: (bookId: string) => void;
}) {
  const book = books.find((item) => item.id === bookId);
  const scope = JSON.stringify([
    session.scope_key,
    session.user_id,
    bookId,
    book?.company_id,
    book?.period,
  ]);
  const [view, setView] = useState<{ tab: TaxTab; scope: string; target?: TaxTarget }>({
    tab: initialReceipt ? 'facts' : 'overview',
    scope,
  });
  const tab = scope === view.scope ? view.tab : 'overview';
  const target = scope === view.scope ? view.target : undefined;
  const openTax: OpenTax = (next) => {
    setView({ tab: next.tab, scope, target: next });
  };
  const permissions = book?.permissions;
  const panelProps: PanelProps = {
    openTax,
    target,
    session,
    bookId,
    canManage: permissions?.manage === true,
    canEdit: permissions?.edit === true,
    canReview: permissions?.review === true,
  };
  return (
    <div className="tw-panel" data-work-book={book?.id} data-work-source="tax">
      <div className="ep-head" data-work-exclude="">
        <div>
          <h2>税务工作台与政策库</h2>
        </div>
        <label className="dw-field ep-book-select">
          <span>当前账套</span>
          <select
            value={bookId}
            disabled={books.length === 0}
            onChange={(event) => onBookChange(event.target.value)}
          >
            {books.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name} · {item.period}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="tw-boundary" role="note">
        <span>{taxBoundaryNotes[0]}</span>
      </div>
      <div className="dw-mode-tabs" role="group" aria-label="税务工作台分区">
        {taxTabs.map((item) => (
          <button
            key={item.id}
            type="button"
            aria-pressed={tab === item.id}
            className={tab === item.id ? 'dw-chip is-active' : 'dw-chip'}
            title={item.hint}
            onClick={() => setView({ tab: item.id, scope })}
          >
            {item.label}
          </button>
        ))}
      </div>
      <Suspense fallback={<p role="status">正在读取税务资料…</p>} key={scope}>
        {!book ? (
          <div className="dw-notice">请选择账套后使用税务工作台。</div>
        ) : tab === 'filing' ? (
          <div className="tax-workpaper">
            <Filing
              session={session}
              bookId={book.id}
              period={book.period}
              initialKind={target?.kind === 'surtax' ? 'surtax' : 'vat'}
              canRegister={panelProps.canReview}
            />
          </div>
        ) : tab === 'workpaper' && !book.company_id ? (
          <p role="alert">当前账套缺少所属单位，无法打开底稿。</p>
        ) : tab === 'workpaper' && book.company_id ? (
          <Workpaper
            session={session}
            companyId={book.company_id}
            bookId={book.id}
            period={book.period}
          />
        ) : tab === 'stamp_duty' ? (
          <StampDuty
            session={session}
            books={[book]}
            bookId={book.id}
            onBookChange={onBookChange}
          />
        ) : tab === 'accrual' ? (
          <Accrual session={session} bookId={book.id} period={book.period} />
        ) : tab === 'overview' ? (
          <OverviewPanel key={`overview-${book.id}`} {...panelProps} book={book} />
        ) : tab === 'templates' ? (
          <TemplatesPanel key={`templates-${book.id}`} {...panelProps} />
        ) : tab === 'bases' ? (
          <BasesPanel key={`bases-${book.id}`} {...panelProps} />
        ) : tab === 'returns' ? (
          <ReturnsPanel key={`returns-${book.id}`} {...panelProps} book={book} />
        ) : tab === 'receipts' ? (
          <ReceiptsPanel key={`receipts-${book.id}`} {...panelProps} />
        ) : tab === 'facts' ? (
          <FactsPanel
            initialReceipt={initialReceipt}
            book={book}
            key={`facts-${book.id}`}
            {...panelProps}
          />
        ) : tab === 'variance' ? (
          <VariancePanel key={`variance-${book.id}`} {...panelProps} />
        ) : tab === 'policy' ? (
          <PolicyPanel key={`policy-${book.id}`} {...panelProps} />
        ) : (
          <QaPanel key={`qa-${book.id}`} {...panelProps} />
        )}
      </Suspense>
    </div>
  );
}
