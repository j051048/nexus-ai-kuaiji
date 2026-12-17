import { useCallback, useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import {
  automationDocumentTypeLabels,
  automationDocumentTypes,
  automationLevelLabels,
  automationRateText,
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

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

function bookTitle(book: Book): string {
  return `${book.company_name ? `${book.company_name} · ` : ''}${book.name} · ${book.period}`;
}

/** 单据工作台内的 C7/C8 自动化建议分区：只出建议/草稿，金额税额由确定性引擎计算，人工负责确认。 */
export function AutomationWorkbench({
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
  return (
    <div className="ep au">
      <div className="ep-head">
        <div>
          <h2>自动化建议</h2>
          <p className="dw-sub">
            C7/C8 L2
            自动化任务：单据分类与字段补全（收入确认/计提模板匹配）、银行流水精确匹配与核销建议、
            发票转凭证建议。模型与规则只输出建议和草稿，金额、税额与科目映射由确定性引擎计算；低置信、缺字段、
            歧义或多候选一律转人工并入异常池；不自动审批、不自动核销、不自动过账。L2 为默认级别，L3
            白名单 默认关闭，仅对白名单单据类型自动生成草稿（不提交、不审批、不过账）。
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
        <AutomationPanel key={book.id} session={session} book={book} />
      )}
    </div>
  );
}

function AutomationPanel({ session, book }: { session: Session; book: Book }) {
  const bookId = book.id;
  const [revision, setRevision] = useState(0);
  const [settings, setSettings] = useState<AutomationSettings | null>(null);
  const [suggestions, setSuggestions] = useState<AutomationSuggestion[]>([]);
  const [evaluation, setEvaluation] = useState<AutomationEvaluation | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [sourceText, setSourceText] = useState('');
  const [documentType, setDocumentType] = useState('');
  const [documentDate, setDocumentDate] = useState('');
  const [counterparty, setCounterparty] = useState('');
  const [amount, setAmount] = useState('');
  const [taxAmount, setTaxAmount] = useState('');
  const [batchId, setBatchId] = useState('');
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
          `/automation/tasks/${taskType}/runs`,
          session,
          {
            method: 'POST',
            body: { book_id: bookId, idempotency_key: newIdempotencyKey(), ...body },
          },
        );
        const summary = result.summary ?? result.run?.summary ?? {};
        setNotice(
          `已执行「${automationTaskTypeLabels[taskType]}」：生成建议 ${
            Array.isArray(result.suggestions) ? result.suggestions.length : 0
          } 条${result.idempotent_replay ? '（幂等重放，未重复写入）' : ''}。摘要：${JSON.stringify(
            summary,
          )}`,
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
      setError('请填写发票导入批次 ID。');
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
        `已确认建议 ${result.id}：${result.status_label ?? result.status}（只生成草稿/建议，不提交、不审批、不过账、不核销）。`,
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
      setNotice(`已驳回建议 ${result.id}：${result.status_label ?? result.status}。`);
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

      <section className="au-section" aria-label="自动化任务运行">
        <h3>运行任务</h3>
        <div className="au-form">
          <label className="dw-field">
            <span>单据分类与字段补全</span>
            <textarea
              value={sourceText}
              rows={3}
              placeholder="粘贴业务说明/单据文本（合成数据）；金额与税额由确定性引擎复核"
              onChange={(event) => setSourceText(event.target.value)}
            />
          </label>
          <div className="au-row">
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
            运行单据分类（L2）
          </button>
        </div>
        <div className="au-form">
          <div className="au-row">
            <label className="dw-field">
              <span>发票导入批次 ID</span>
              <input value={batchId} onChange={(event) => setBatchId(event.target.value)} />
            </label>
          </div>
          <div className="au-row">
            <button type="button" className="dw-button" disabled={busy} onClick={runBankMatch}>
              运行银行流水精确匹配建议（L2）
            </button>
            <button type="button" className="dw-button" disabled={busy} onClick={runInvoiceVoucher}>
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
                  <strong>{item.title}</strong>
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
                    {item.exception_item_id ? `，异常池编号 ${item.exception_item_id}` : ''}；
                    不提供自动确认。
                  </p>
                ) : null}
                <pre className="au-payload">{JSON.stringify(item.payload, null, 2)}</pre>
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
          默认级别：{settings?.default_level ?? 'L2'} · L3 白名单：
          {settings?.l3_enabled
            ? (settings.l3_whitelist ?? []).join('、') || '已启用但未配置'
            : '关闭（默认）'}
          {' · '}模型参与评估：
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
