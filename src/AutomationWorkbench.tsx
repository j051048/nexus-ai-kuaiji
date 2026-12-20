import { bookTitle } from './ledgers-types';
import { PoolItemLink } from './PoolItemLink';
import { useCallback, useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import {
  automationDocumentTypeLabels,
  automationDocumentTypes,
  automationLevelLabels,
  automationRateText,
  suggestionHeading,
  automationReasonText,
  automationSuggestionStatusLabels,
  automationSuggestionStatusTone,
  automationSuggestionsQuery,
  automationTaskTypeLabels,
  automationTaskTypes,
  type AutomationEvaluation,
  type AutomationRunResult,
  type AutomationSettings,
  type AutomationSuggestion,
  type AutomationSuggestionList,
  type AutomationTaskType,
} from './automation-types';
import { newIdempotencyKey } from './pool-types';
import type { Book, Session } from './types';
import './automation.css';
import { DraftLines, DraftPaths } from './DraftPaths';

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

/** 业务单据内的 C7/C8 自动化建议分区：只出建议/草稿，金额税额由确定性引擎计算，人工负责确认。 */
export function AutomationWorkbench({
  session,
  books,
  bookId,
  onBookChange,
  onOpenDocument,
}: {
  session: Session;
  books: Book[];
  bookId: string;
  onBookChange: (bookId: string) => void;
  onOpenDocument?: (documentId: string) => void;
}) {
  const book = books.find((item) => item.id === bookId);
  return (
    <div className="ep au">
      <div className="ep-head">
        <div>
          <h2>自动化建议</h2>
          <p className="dw-sub">
            默认由人工确认建议。自动草稿（L3
            白名单）须单独批准，不自动审批、不自动核销、不自动过账。
          </p>
        </div>
        <label className="dw-field ep-book-select">
          <span>当前账套</span>
          <select
            value={bookId}
            disabled={books.length === 0}
            onChange={(event) => onBookChange(event.target.value)}
          >
            {books.length === 0 ? <option value="">暂无可访问账套</option> : null}
            {books.map((item) => (
              <option key={item.id} value={item.id}>
                {bookTitle(item)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {!book || !book.company_id ? (
        <p className="dw-empty">尚未选择账套，请先在上方选择可访问的账套。</p>
      ) : (
        <AutomationPanel
          key={session.scope_key + ':' + book.id}
          session={session}
          book={book}
          onOpenDocument={onOpenDocument}
        />
      )}
    </div>
  );
}

function AutomationPanel({
  session,
  book,
  onOpenDocument,
}: {
  session: Session;
  book: Book;
  onOpenDocument?: (documentId: string) => void;
}) {
  const bookId = book.id;
  const [revision, setRevision] = useState(0);
  const [settings, setSettings] = useState<AutomationSettings | null>(null);
  const [suggestions, setSuggestions] = useState<AutomationSuggestion[]>([]);
  const [evaluation, setEvaluation] = useState<AutomationEvaluation | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [sourceRef, setSourceRef] = useState('');
  const [sourceText, setSourceText] = useState('');
  const [documentType, setDocumentType] = useState('');
  const [documentDate, setDocumentDate] = useState('');
  const [counterparty, setCounterparty] = useState('');
  const [amount, setAmount] = useState('');
  const [taxAmount, setTaxAmount] = useState('');
  const [batchId, setBatchId] = useState('');
  const [batchPage, setBatchPage] = useState<number | null>(null);
  const [batches, setBatches] = useState<{
    items: { id: string; filename: string; row_count: number; created_at: string }[];
    total: number;
  } | null>(null);
  const [batchFailure, setBatchFailure] = useState(false);
  useEffect(() => {
    if (batchPage === null) return;
    const controller = new AbortController();
    setBatchFailure(false);
    setBatches(null);
    setBatchId('');
    api<NonNullable<typeof batches>>(
      '/books/' + encodeURIComponent(bookId) + '/invoice-imports?limit=20&offset=' + batchPage,
      session,
      { signal: controller.signal, force: true },
    )
      .then((r) => {
        if (!controller.signal.aborted) setBatches(r);
      })
      .catch(() => {
        if (!controller.signal.aborted) setBatchFailure(true);
      });
    return () => controller.abort();
  }, [bookId, batchPage, session]);
  const [rejectReason, setRejectReason] = useState('人工驳回自动化建议');

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    Promise.all([
      api<AutomationSuggestionList>(
        automationSuggestionsQuery({ book_id: bookId, limit: 20 }),
        session,
        { signal: controller.signal },
      ),
      api<AutomationSettings>(
        `/automation/settings?book_id=${encodeURIComponent(bookId)}`,
        session,
        { signal: controller.signal },
      ),
      api<AutomationEvaluation>(
        `/automation/evaluation?book_id=${encodeURIComponent(bookId)}`,
        session,
        { signal: controller.signal },
      ),
    ])
      .then(([list, nextSettings, nextEvaluation]) => {
        if (controller.signal.aborted) return;
        setSuggestions(list.items);
        setSettings(nextSettings);
        setEvaluation(nextEvaluation);
      })
      .catch((cause: unknown) => {
        if (isAbort(cause) || controller.signal.aborted) return;
        setError(errorMessage(cause));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [bookId, revision, session]);

  const runTask = useCallback(
    async (
      taskType: AutomationTaskType,
      body: Record<string, unknown>,
    ): Promise<AutomationRunResult> => {
      setBusy(true);
      setError('');
      setNotice('');
      try {
        const result = await api<AutomationRunResult>(
          `/automation/tasks/${taskType.replace(/_/g, '-')}/runs`,
          session,
          {
            method: 'POST',
            body: { book_id: bookId, idempotency_key: newIdempotencyKey(), ...body },
          },
        );
        const drafts = result.l3_auto_drafts?.filter((x) => x.status === 'confirmed').length ?? 0;
        setNotice(
          `已执行「${automationTaskTypeLabels[taskType]}」：生成建议 ${
            Array.isArray(result.suggestions) ? result.suggestions.length : 0
          } 条，生成草稿 ${drafts} 份${result.idempotent_replay ? '（已显示上次结果，未重复写入）' : ''}`,
        );
        setRevision((value) => value + 1);
        return result;
      } finally {
        setBusy(false);
      }
    },
    [bookId, session],
  );

  const runDocumentClassification = async () => {
    if (sourceText.trim().length < 2) {
      setError('请填写至少 2 个字符的业务说明/单据文本。');
      return;
    }
    try {
      await runTask('document_classification', {
        source_ref: sourceRef.trim(),
        source_text: sourceText.trim(),
        document_type: documentType || undefined,
        document_date: documentDate || undefined,
        counterparty: counterparty || undefined,
        amount: amount || undefined,
        tax_amount: taxAmount || undefined,
      });
    } catch (cause: unknown) {
      setError(errorMessage(cause));
    }
  };

  const runBankMatch = async () => {
    try {
      await runTask('bank_match', {});
    } catch (cause: unknown) {
      setError(errorMessage(cause));
    }
  };

  const runInvoiceVoucher = async () => {
    if (batchId.trim().length < 2) {
      setError('请先选择要复查的发票批次。');
      return;
    }
    try {
      await runTask('invoice_voucher', { batch_id: batchId.trim() });
    } catch (cause: unknown) {
      setError(errorMessage(cause));
    }
  };

  const confirmSuggestion = async (item: AutomationSuggestion) => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await api<AutomationSuggestion>(
        `/automation/suggestions/${encodeURIComponent(item.id)}/confirm`,
        session,
        { method: 'POST', body: { expected_version: item.version } },
      );
      setNotice(
        result.result?.document_no
          ? `草稿 ${result.result.document_no} 已生成，请核对后提交复核。`
          : '已记录确认结果，未自动审批、过账或核销。',
      );
      setRevision((value) => value + 1);
    } catch (cause: unknown) {
      setError(errorMessage(cause));
    } finally {
      setBusy(false);
    }
  };

  const rejectSuggestion = async (item: AutomationSuggestion) => {
    const reason = rejectReason.trim();
    if (reason.length < 2) {
      setError('驳回原因至少 2 个字符。');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await api<AutomationSuggestion>(
        `/automation/suggestions/${encodeURIComponent(item.id)}/reject`,
        session,
        { method: 'POST', body: { expected_version: item.version, reason } },
      );
      setNotice(`已驳回「${result.title}」。`);
      setRevision((value) => value + 1);
    } catch (cause: unknown) {
      setError(errorMessage(cause));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="au-panel">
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
      {loading ? <p className="dw-empty">正在加载自动化设置与建议…</p> : null}

      {settings && (
        <DraftPaths session={session} book={book} settings={settings} onChange={setSettings} />
      )}
      <section className="au-section" aria-label="自动化任务运行">
        <h3>运行任务</h3>
        <div className="au-form">
          <label className="dw-field">
            <span>单据分类与字段补全</span>
            <textarea
              value={sourceText}
              rows={3}
              placeholder="粘贴业务说明，填写原单金额和税额"
              onChange={(event) => setSourceText(event.target.value)}
            />
          </label>
          <div className="au-row">
            <label className="dw-field">
              <span>来源单号</span>
              <input
                maxLength={200}
                placeholder="自动草稿需填写"
                value={sourceRef}
                onChange={(e) => setSourceRef(e.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>单据类型（可留空由规则识别）</span>
              <select
                value={documentType}
                onChange={(event) => setDocumentType(event.target.value)}
              >
                <option value="">按文本识别</option>
                {automationDocumentTypes.map((type) => (
                  <option key={type} value={type}>
                    {automationDocumentTypeLabels[type]}
                  </option>
                ))}
              </select>
            </label>
            <label className="dw-field">
              <span>业务日期</span>
              <input
                type="date"
                value={documentDate}
                onChange={(event) => setDocumentDate(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>对方户名</span>
              <input
                value={counterparty}
                onChange={(event) => setCounterparty(event.target.value)}
              />
            </label>
            <label className="dw-field">
              <span>不含税金额（元）</span>
              <input value={amount} onChange={(event) => setAmount(event.target.value)} />
            </label>
            <label className="dw-field">
              <span>税额（元）</span>
              <input value={taxAmount} onChange={(event) => setTaxAmount(event.target.value)} />
            </label>
          </div>
          <button
            type="button"
            className="dw-button"
            disabled={busy}
            onClick={runDocumentClassification}
          >
            {settings?.l3_enabled ? '核对单据（符合条件会生成草稿）' : '核对单据并生成建议'}
          </button>
        </div>
        <div className="au-form">
          <div className="au-row">
            <p className="dw-hint">导入成功后后台自动核对。仅在补齐资料或核对失败时手动复查。</p>
            {batchPage === null ? (
              <button type="button" className="dw-button" onClick={() => setBatchPage(0)}>
                选择发票批次
              </button>
            ) : batchFailure ? (
              <button type="button" className="dw-button" onClick={() => setBatchPage(null)}>
                批次读取失败，重新选择
              </button>
            ) : !batches ? (
              <span role="status">正在读取批次…</span>
            ) : (
              <>
                <label className="dw-field">
                  <span>选择发票批次</span>
                  <select
                    value={batchId}
                    disabled={busy}
                    onChange={(event) => setBatchId(event.target.value)}
                  >
                    <option value="">
                      {batches.total ? '请选择批次' : '当前账套暂无发票批次'}
                    </option>
                    {batches.items.map((row) => (
                      <option key={row.id} value={row.id}>
                        {row.created_at.slice(0, 16).replace('T', ' ')} · {row.filename} ·{' '}
                        {row.row_count} 行
                      </option>
                    ))}
                  </select>
                </label>
                {batchPage > 0 && (
                  <button type="button" onClick={() => setBatchPage(batchPage - 20)}>
                    上一页
                  </button>
                )}
                {batchPage + 20 < batches.total && (
                  <button type="button" onClick={() => setBatchPage(batchPage + 20)}>
                    下一页
                  </button>
                )}
              </>
            )}
          </div>
          <div className="au-row">
            <button type="button" className="dw-button" disabled={busy} onClick={runBankMatch}>
              运行银行流水精确匹配建议（L2）
            </button>
            <button
              type="button"
              className="dw-button"
              disabled={busy || !batchId || !batches?.items.some((i) => i.id === batchId)}
              onClick={runInvoiceVoucher}
            >
              运行发票转凭证建议（L2）
            </button>
          </div>
        </div>
        <p className="dw-hint">
          仅唯一且金额、日期、账号/对方户名全部精确匹配的银行流水生成自动建议；模糊、重复、拆分、部分或
          多候选一律转人工。失败不自动重发；幂等键保证重复请求不重复写入。
        </p>
      </section>

      <section className="au-section" aria-label="自动化建议列表">
        <div className="au-row au-row-between">
          <h3>建议列表（{suggestions.length}）</h3>
          <label className="dw-field au-reject">
            <span>驳回原因</span>
            <input value={rejectReason} onChange={(event) => setRejectReason(event.target.value)} />
          </label>
        </div>
        {suggestions.length === 0 ? (
          <p className="dw-empty">
            暂无自动化建议。运行任务后，规则生成的建议或人工转办记录会显示在这里。
          </p>
        ) : (
          <ol className="au-list">
            {suggestions.map((item) => (
              <li key={item.id} className="au-card">
                <div className="au-card-head">
                  <strong>{suggestionHeading(item)}</strong>
                  <span
                    className={`au-badge au-badge-${automationSuggestionStatusTone[item.status]}`}
                  >
                    {item.status_label ?? automationSuggestionStatusLabels[item.status]}
                  </span>
                </div>
                <p className="au-meta">
                  {automationTaskTypeLabels[item.task_type]} · 级别{' '}
                  {automationLevelLabels[item.level] ?? item.level} · 置信度{' '}
                  {automationRateText(item.confidence)} · 规则 {item.rule_id}
                </p>
                {automationReasonText(item.evidence) ? (
                  <p className="au-hint">依据/异常：{automationReasonText(item.evidence)}</p>
                ) : null}
                {item.evidence?.auto_eligible === false ? (
                  <p className="au-hint">
                    低置信或证据不完整，已转人工处理
                    <PoolItemLink session={session} itemId={item.exception_item_id} book={book} />；
                    不提供自动确认。
                  </p>
                ) : null}
                <DraftLines document={item.payload.document} />
                {item.source_ref && <p className="au-meta">来源单号 {item.source_ref}</p>}
                {item.status === 'confirmed' &&
                  onOpenDocument &&
                  typeof item.result?.document_id === 'string' &&
                  typeof item.result.document_no === 'string' && (
                    <button
                      type="button"
                      className="dw-button"
                      onClick={() => onOpenDocument(String(item.result?.document_id))}
                    >
                      打开单据 {item.result.document_no}
                    </button>
                  )}
                <details>
                  <summary>查看原始核对记录</summary>
                  <pre className="au-payload">{JSON.stringify(item.payload, null, 2)}</pre>
                </details>
                {item.last_error ? (
                  <p className="dw-form-error">最近错误：{item.last_error}</p>
                ) : null}
                {item.confirmable || item.rejectable ? (
                  <div className="au-row">
                    {item.confirmable ? (
                      <button
                        type="button"
                        className="dw-button"
                        disabled={busy}
                        onClick={() => confirmSuggestion(item)}
                      >
                        确认建议（仅生成草稿/记录建议）
                      </button>
                    ) : null}
                    {item.rejectable ? (
                      <button
                        type="button"
                        className="dw-button"
                        disabled={busy}
                        onClick={() => rejectSuggestion(item)}
                      >
                        驳回建议
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </li>
            ))}
          </ol>
        )}
      </section>

      <section className="au-section" aria-label="自动化设置与基线">
        <h3>级别设置与评测基线</h3>
        <p className="au-hint">
          模型参与评估：
          {evaluation?.model_used ? '是' : '否（规则基线与合成数据）'}
        </p>
        {evaluation ? (
          <dl className="au-metrics">
            <div>
              <dt>建议总数</dt>
              <dd>{evaluation.suggestions.total}</dd>
            </div>
            <div>
              <dt>自动建议 / 转人工</dt>
              <dd>
                {evaluation.suggestions.auto_suggest} / {evaluation.suggestions.manual_review}
              </dd>
            </div>
            <div>
              <dt>自动建议率 / 转人工率</dt>
              <dd>
                {automationRateText(evaluation.suggestions.auto_suggest_rate)} /{' '}
                {automationRateText(evaluation.suggestions.manual_review_rate)}
              </dd>
            </div>
            <div>
              <dt>异常池关联建议</dt>
              <dd>{evaluation.suggestions.exception_linked}</dd>
            </div>
            <div>
              <dt>确认成功 / 失败</dt>
              <dd>
                {evaluation.confirmations.succeeded} / {evaluation.confirmations.failed}（成功率{' '}
                {automationRateText(evaluation.confirmations.success_rate)}）
              </dd>
            </div>
          </dl>
        ) : (
          <p className="dw-empty">暂无评测基线数据。</p>
        )}
        <p className="dw-hint">
          评测口径：{evaluation?.definitions?.auto_suggest_rate ?? '自动建议率分母为 0 时显示 —'}
          ；数据来源：{evaluation?.definitions?.data_source ?? '自动化任务、建议与确认事实表'}。
        </p>
      </section>
    </div>
  );
}
