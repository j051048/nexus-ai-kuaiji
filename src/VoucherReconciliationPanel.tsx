import { useEffect, useState } from 'react';
import { CircleAlert } from 'lucide-react';
import { api, errorMessage } from './api';
import {
  formatDocumentTime,
  reconciliationVoucherLabel,
  voucherAmountCheckLabel,
  voucherReconciliationQuery,
  voucherReportStages,
  voucherReportStageLabel,
  type DocumentVoucherReconciliationItem,
  type DocumentVoucherReconciliationResponse,
  type DocumentVoucherView,
} from './documents-types';
import type { Session } from './types';

const PAGE_SIZE = 20;

function VoucherStageCell({ view }: { view: DocumentVoucherView | null | undefined }) {
  if (!view) return <span className="dw-voucher-cell is-muted">未申请</span>;
  return (
    <span className={`dw-voucher-cell is-${view.status}`}>
      {reconciliationVoucherLabel(view)}
      {view.withdrawal_reason ? (
        <small>撤回原因：{view.withdrawal_reason}</small>
      ) : null}
    </span>
  );
}

/** 纯展示对账表：金额以服务端整数分格式化结果为准，不在前端重算。 */
export function VoucherReconciliationTable({
  report,
  onOpenDocument,
}: {
  report: DocumentVoucherReconciliationResponse;
  onOpenDocument?: (item: DocumentVoucherReconciliationItem) => void;
}) {
  const { summary, items } = report;
  return (
    <div className="dw-reconcile">
      <div className="dw-reconcile-summary" role="status" aria-label="凭证对账汇总">
        <p>
          {report.company_name} · {report.book_name}
          {report.period ? ` · 期间 ${report.period}` : ' · 全部期间'}
          {report.document_type ? ` · 类型 ${report.document_type}` : ''}
        </p>
        <p>
          共 {summary.documents} 张 · 单据金额 ¥{summary.amount} · 需关注{' '}
          {summary.needs_attention} 张 · 金额不一致 {summary.amount_mismatch} 张 · 红冲待复核{' '}
          {summary.reversal_pending} 张 · 撤回红冲 {summary.withdrawn_reversal} 张
        </p>
        <div className="dw-reconcile-stages" aria-label="凭证阶段汇总">
          {voucherReportStages.map((stage) => (
            <span key={stage} className={`dw-reconcile-stage is-${stage}`}>
              {voucherReportStageLabel(stage)}：{summary.by_stage?.[stage] ?? 0} 张
              {summary.by_stage_amount?.[stage] !== undefined
                ? ` / ¥${summary.by_stage_amount[stage]}`
                : ''}
            </span>
          ))}
        </div>
        <small>生成时间：{formatDocumentTime(report.generated_at)}（只读报表，不修改单据与凭证）</small>
      </div>
      {!items.length ? (
        <div className="dw-empty">
          <p>当前筛选条件下没有已批准或已红冲的单据。</p>
        </div>
      ) : (
        <div className="dw-table-wrap">
          <table className="dw-table dw-reconcile-table" aria-label="凭证对账清单">
            <thead>
              <tr>
                <th>单号</th>
                <th>类型 / 期间</th>
                <th>摘要</th>
                <th className="dw-amount">单据金额</th>
                <th>阶段</th>
                <th>生成凭证申请</th>
                <th>红冲凭证申请</th>
                <th>金额校验</th>
                <th>异常项</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr
                  key={item.id}
                  className={item.needs_attention ? 'is-attention' : undefined}
                >
                  <td data-label="单号" className="dw-no">
                    {item.document_no}
                  </td>
                  <td data-label="类型 / 期间">
                    <strong>{item.document_type_label || item.document_type}</strong>
                    <small>{item.period}</small>
                  </td>
                  <td data-label="摘要">
                    <strong>{item.summary}</strong>
                    <small>{item.counterparty || '未填写往来单位'}</small>
                  </td>
                  <td data-label="单据金额" className="dw-amount">
                    ¥{item.total_amount}
                  </td>
                  <td data-label="阶段">
                    <span className={`dw-reconcile-badge is-${item.stage}`}>
                      {item.stage_label || voucherReportStageLabel(item.stage)}
                    </span>
                  </td>
                  <td data-label="生成凭证申请">
                    <VoucherStageCell view={item.generation} />
                  </td>
                  <td data-label="红冲凭证申请">
                    <VoucherStageCell view={item.reversal} />
                  </td>
                  <td data-label="金额校验">
                    <span>
                      生成：{voucherAmountCheckLabel(item.amount_matched)}
                    </span>
                    <small>
                      红冲：{voucherAmountCheckLabel(item.reversal_amount_matched)}
                    </small>
                  </td>
                  <td data-label="异常项">
                    {item.anomalies.length ? (
                      <ul className="dw-reconcile-anomalies">
                        {item.anomalies.map((anomaly) => (
                          <li key={anomaly}>{anomaly}</li>
                        ))}
                      </ul>
                    ) : (
                      <span>—</span>
                    )}
                    {item.reversal_pending && !item.anomalies.length ? (
                      <small>红冲申请待复核</small>
                    ) : null}
                    {item.withdrawn_reversal && !item.anomalies.length ? (
                      <small>红冲申请已撤回</small>
                    ) : null}
                  </td>
                  <td data-label="操作">
                    {onOpenDocument ? (
                      <button
                        type="button"
                        className="dw-row-button"
                        onClick={() => onOpenDocument(item)}
                      >
                        查看单据
                      </button>
                    ) : (
                      <span>—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function VoucherReconciliationPanel({
  session,
  bookId,
  documentType,
  revision,
  onOpenDocument,
}: {
  session: Session;
  bookId: string;
  documentType: string;
  revision: number;
  onOpenDocument?: (item: DocumentVoucherReconciliationItem) => void;
}) {
  const [period, setPeriod] = useState('');
  const [offset, setOffset] = useState(0);
  const [report, setReport] = useState<DocumentVoucherReconciliationResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const periodValid = period === '' || /^20\d{2}-(0[1-9]|1[0-2])$/.test(period);

  useEffect(() => {
    if (!bookId) {
      setReport(null);
      return;
    }
    if (!periodValid) {
      setReport(null);
      setError('期间格式应为 YYYY-MM（例如 2026-12）。');
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    const query = voucherReconciliationQuery({
      period,
      documentType,
      offset,
      limit: PAGE_SIZE,
    });
    api<DocumentVoucherReconciliationResponse>(
      `/books/${bookId}/documents/voucher-reconciliation?${query}`,
      session,
      { signal: controller.signal },
    )
      .then((data) => {
        if (controller.signal.aborted) return;
        setReport(data);
        setError('');
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [bookId, period, periodValid, documentType, offset, revision, session]);

  return (
    <div className="dw-reconcile-panel">
      <div className="dw-list-head">
        <div>
          <strong>凭证对账清单</strong>
          <span className="dw-count">
            共 {report?.total ?? 0} 张 · 已批准 / 已红冲单据与其凭证申请、凭证号、状态、金额及异常项
          </span>
        </div>
        <label className="dw-field dw-status">
          <span>期间</span>
          <input
            type="text"
            aria-label="对账期间"
            value={period}
            placeholder="全部期间"
            maxLength={7}
            onChange={(event) => {
              setPeriod(event.target.value.trim());
              setOffset(0);
            }}
          />
        </label>
      </div>
      {error ? (
        <div className="dw-alert" role="alert">
          <CircleAlert size={16} aria-hidden="true" /> {error}
        </div>
      ) : null}
      {loading && !report ? <div className="dw-empty">正在加载凭证对账…</div> : null}
      {report ? (
        <VoucherReconciliationTable report={report} onOpenDocument={onOpenDocument} />
      ) : null}
      {report && report.total > 0 ? (
        <div className="dw-pager">
          <button
            type="button"
            className="dw-button"
            disabled={offset === 0 || loading}
            onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}
          >
            上一页
          </button>
          <span>
            {offset + 1}–{Math.min(offset + PAGE_SIZE, report.total)} / {report.total}
          </span>
          <button
            type="button"
            className="dw-button"
            disabled={!report.has_more || loading}
            onClick={() => setOffset((value) => value + PAGE_SIZE)}
          >
            下一页
          </button>
        </div>
      ) : null}
    </div>
  );
}
