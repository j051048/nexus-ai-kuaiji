import { actionPlan } from './daily-finance';
import { csvCell } from './firm-csv';
import { useMemo, useState } from 'react';
import { ArrowUpRight, CheckCircle2, Download, Filter, TriangleAlert } from 'lucide-react';

export type CloseMatrixStepStatus = 'done' | 'pending' | 'blocked' | 'missing';

export interface CloseMatrixStep {
  status: CloseMatrixStepStatus;
  label: string;
  count?: number;
}

export interface CloseMatrixRow {
  row_key: string;
  review_pending?: number;
  open_cases?: number;
  materials_pending?: number;
  has_risk?: boolean;
  has_report?: boolean;
  internal_locked?: boolean;
  company_id: string;
  company_name: string;
  book_id: string | null;
  book_name: string | null;
  period: string;
  owner_name: string;
  due_on: string | null;
  overdue: boolean;
  stage_label: string;
  has_blocker: boolean;
  top_blocker: string | null;
  steps: {
    book: CloseMatrixStep;
    sources: CloseMatrixStep;
    materials: CloseMatrixStep;
    review: CloseMatrixStep;
    report: CloseMatrixStep;
    close: CloseMatrixStep;
  };
}

const STEP_COLUMNS: { key: keyof CloseMatrixRow['steps']; title: string }[] = [
  { key: 'book', title: '建账' },
  { key: 'sources', title: '流水导入' },
  { key: 'materials', title: '资料补件' },
  { key: 'review', title: '凭证复核' },
  { key: 'report', title: '报表/导出' },
  { key: 'close', title: '关账锁定' },
];

export function buildCloseMatrixCsv(rows: CloseMatrixRow[], period: string): string {
  const header = [
    '子公司',
    '账套',
    '会计期间',
    '分管会计',
    '当前阶段',
    '建账',
    '流水导入',
    '资料补件',
    '凭证复核',
    '报表/导出',
    '关账锁定',
    '主未完成事项',
    '到期日',
  ];
  const lines = [
    header.map(csvCell).join(','),
    ...rows.map((row) =>
      [
        row.company_name,
        row.book_name || '本期未建账',
        row.period || period,
        row.owner_name,
        row.stage_label,
        row.steps.book.label,
        row.steps.sources.label,
        row.steps.materials.label,
        row.steps.review.label,
        row.steps.report.label,
        row.steps.close.label,
        row.top_blocker || '无未完成事项',
        row.due_on || '待安排',
      ]
        .map(csvCell)
        .join(','),
    ),
  ];
  return `\uFEFF${lines.join('\r\n')}`;
}

export function FirmCloseMatrix({
  rows,
  period,
  onOpenBook,
}: {
  rows: CloseMatrixRow[];
  period: string;
  onOpenBook?: (bookId: string, row?: CloseMatrixRow) => void;
}) {
  const [step, chooseStep] = useState('');
  const [onlyBlocked, setOnlyBlocked] = useState(false);
  const [keyword, setKeyword] = useState('');

  const summary = useMemo(() => {
    const total = rows.length;
    const closed = rows.filter((row) => row.steps.close.status === 'done').length;
    const blocked = rows.filter((row) => row.has_blocker || actionPlan(row).remaining).length;
    const unopened = rows.filter((row) => !row.book_id).length;
    return { total, closed, blocked, unopened };
  }, [rows]);

  const companyBookCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const row of rows) {
      counts.set(row.company_id, (counts.get(row.company_id) ?? 0) + 1);
    }
    return counts;
  }, [rows]);

  const filtered = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    return rows.filter((row) => {
      const plan = actionPlan(row);
      if (onlyBlocked && !row.has_blocker && !plan.remaining) return false;
      if (step && plan.key !== step) return false;
      if (!q) return true;
      return (
        row.company_name.toLowerCase().includes(q) ||
        (row.book_name ?? '').toLowerCase().includes(q) ||
        row.owner_name.toLowerCase().includes(q) ||
        (row.top_blocker ?? '').toLowerCase().includes(q)
      );
    });
  }, [rows, onlyBlocked, keyword, step]);

  function handleExport() {
    if (!filtered.length || typeof window === 'undefined') return;
    const content = buildCloseMatrixCsv(filtered, period);
    const blob = new Blob([content], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `结账进度-${period}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  return (
    <section className="firm-close-matrix" aria-label="子公司结账进度">
      <div className="firm-close-matrix-head">
        <div>
          <h2>子公司结账进度</h2>
          <p>
            {period} 共 {summary.total} 行（已关账 {summary.closed} · 有未完成事项 {summary.blocked}
            {summary.unopened > 0 ? ` · 本期未建账 ${summary.unopened}` : ''}
            ），点击行内按钮直达对应账套。
          </p>
        </div>
        <div className="firm-close-matrix-actions">
          <select
            aria-label="下一办理节点"
            value={step}
            className="firm-close-matrix-search"
            onChange={(e) => chooseStep(e.target.value)}
          >
            <option value="">全部节点</option>
            {STEP_COLUMNS.map((item) => (
              <option key={item.key} value={item.key}>
                {item.title}
              </option>
            ))}
          </select>
          <input
            type="search"
            className="firm-close-matrix-search"
            placeholder="筛选子公司、分管会计或未完成事项…"
            value={keyword}
            aria-label="筛选月结矩阵"
            onChange={(event) => setKeyword(event.target.value)}
          />
          <button
            type="button"
            className={`firm-close-matrix-toggle ${onlyBlocked ? 'is-active' : ''}`}
            aria-pressed={onlyBlocked}
            onClick={() => setOnlyBlocked((prev) => !prev)}
          >
            <Filter size={14} aria-hidden="true" />
            只看未完成事项（{summary.blocked}）
          </button>
          <button
            type="button"
            className="firm-close-matrix-export"
            disabled={!filtered.length}
            onClick={handleExport}
          >
            <Download size={14} aria-hidden="true" />
            导出清单
          </button>
        </div>
      </div>

      {filtered.length ? (
        <div className="firm-insights-table-scroll firm-close-matrix-table-wrap">
          <table className="firm-close-matrix-table">
            <thead>
              <tr>
                <th>子公司 / 分管</th>
                {STEP_COLUMNS.map((col) => (
                  <th key={col.key}>{col.title}</th>
                ))}
                <th>未完成原因</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((row) => {
                const plan = actionPlan(row);
                const next = STEP_COLUMNS.find((c) => c.key === plan.key);
                const closed = row.steps.close.status === 'done';
                const multiBook = (companyBookCounts.get(row.company_id) ?? 0) > 1;
                return (
                  <tr
                    key={row.row_key}
                    className={
                      row.overdue ? 'is-overdue' : row.has_blocker ? 'is-blocker' : 'is-clear'
                    }
                  >
                    <td className="firm-close-matrix-company">
                      <strong>{row.company_name}</strong>
                      <small>
                        {multiBook && row.book_name ? `${row.book_name} · ` : ''}
                        {row.owner_name}
                        {row.overdue ? ' · 已逾期' : row.due_on ? ` · 截止 ${row.due_on}` : ''}
                      </small>
                      <small>
                        完成 {plan.done}/6 · 剩余 {plan.remaining} 步
                      </small>
                    </td>
                    {STEP_COLUMNS.map((col) => {
                      const step = row.steps[col.key];
                      return (
                        <td key={col.key}>
                          <span className={`fcm-pill is-${step.status}`}>{step.label}</span>
                        </td>
                      );
                    })}
                    <td className="firm-close-matrix-blocker">
                      {next && (
                        <strong>
                          {closed ? '核查' : '下一步'} · {next.title}
                        </strong>
                      )}
                      {row.top_blocker ? (
                        <span className="fcm-blocker-text">
                          <TriangleAlert size={13} aria-hidden="true" />
                          {row.top_blocker}
                        </span>
                      ) : next ? null : row.has_blocker ? (
                        <span>仍有未完成事项</span>
                      ) : (
                        <span className="fcm-clear-text">
                          <CheckCircle2 size={13} aria-hidden="true" />
                          全部就绪
                        </span>
                      )}
                    </td>
                    <td>
                      {row.book_id && onOpenBook ? (
                        <button
                          type="button"
                          className="fcm-action-btn"
                          onClick={() => onOpenBook(row.book_id!, row)}
                        >
                          {closed ? '查看账套' : '去处理'}
                          <ArrowUpRight size={13} aria-hidden="true" />
                        </button>
                      ) : (
                        <span className="fcm-unopened-hint">
                          {row.book_id ? '仅查看' : '请先新建账套'}
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="firm-insights-empty">
          {step || keyword || onlyBlocked
            ? '当前筛选条件下没有匹配的单位，请调整筛选。'
            : '当前期间暂无子公司记录。'}
        </p>
      )}
    </section>
  );
}
