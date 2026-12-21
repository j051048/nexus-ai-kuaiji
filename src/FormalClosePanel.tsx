import { useCallback, useEffect, useRef, useState } from 'react';
import { MonthEvidence } from './MonthEvidence';
import { api, apiBlob, errorMessage, ApiError } from './api';
import { requestConfirm } from './confirm-dialog';
import type { Session } from './types';
import { CloseCheckAction } from './CloseCheckAction';
import { SubledgerSetupPanel } from './SubledgerSetupPanel';
import { BusinessInvestigationPanel } from './BusinessInvestigationPanel';
import { formatFormalCents } from './formal-books-types';
import { QuickPhraseChips } from './QuickPhraseChips';
import {
  canIndependentlyReview,
  parseCloseRows,
  isHandoffFreeze,
  parseCoverageRows,
  parseReconciliation,
  parseReportRows,
  type CloseRow,
  type CoverageRow,
  type ReportRow,
} from './formal-close-types';
import './formal-close.css';

const FORMAL_CLOSE_PHRASES = [
  '已核对原件、银行流水与科目余额，确认办理',
  '已核对报表勾稽与账实一致性，同意复核通过',
  '已核对全部月结前置项与凭证，确认锁期',
] as const;

interface Props {
  session: Session;
  bookId: string;
  period: string;
  canReview: boolean;
  canExport?: boolean;
  companyId?: string;
  accountLabels?: Record<string, string>;
}
interface Data {
  canPrepare: boolean;
  reports: ReportRow[];
  closes: CloseRow[];
  coverages: CoverageRow[];
  bank: ReturnType<typeof parseReconciliation>;
  control: ReturnType<typeof parseReconciliation>;
}
const labels: Record<string, string> = {
  draft: '待核验',
  validated: '待独立复核',
  reviewed: '已复核',
  published: '已发布',
  locked: '已锁期',
  preflight_failed: '预检有阻断',
  preflight_passed: '预检通过，待独立复核',
  pending_review: '待独立核验',
  verified: '已核验',
  rejected: '已退回',
  legacy_unverified: '历史证据待补齐',
};
const checkLabels: Record<string, string> = {
  unposted_periodic: '期末结转',
  unapproved_drafts: '凭证复核',
  unposted_manual: '手工凭证',
  subledger_control: '子账与控制科目',
  bank_reconciliation: '银行对账',
  month_evidence: '月末付款与底稿',
  trial_balance: '借贷平衡',
  report_checks: '报表勾稽',
};
function summary(value: Record<string, unknown>): string {
  if (Array.isArray(value.pending))
    return [value.periodic, ...value.pending].filter(Boolean).join(' · ');
  if (typeof value.reason === 'string' && value.reason) return value.reason;
  return value.passed === true ? '当前证据已对平。' : '请核对下方账户、科目明细及未完成证据。';
}
function PeriodEvidence({ raw }: { raw: unknown }) {
  if (!raw || typeof raw !== 'object') return null;
  const end = raw as Record<string, unknown>;
  const tax = end.tax as Record<string, unknown> | undefined;
  return (
    <>
      {typeof end.stage === 'string' && <p>损益结转 · {end.stage}</p>}
      {Array.isArray(end.balances) && end.balances.length > 0 && (
        <ul className="formal-close-evidence">
          {end.balances.map((x, i) =>
            typeof x?.name === 'string' &&
            typeof x.code === 'string' &&
            Number.isSafeInteger(x.difference_cents) ? (
              <li key={i}>
                {x.code} {x.name}
                {typeof x.aux_label === 'string' && x.aux_label ? ' · ' + x.aux_label : ''} ·{' '}
                {x.difference_cents < 0 ? '贷方' : '借方'}余额{' '}
                {formatFormalCents(Math.abs(x.difference_cents))}
              </li>
            ) : null,
          )}
        </ul>
      )}
      {tax &&
        typeof tax.version === 'number' &&
        typeof tax.variance_cents === 'number' &&
        Number.isSafeInteger(tax.variance_cents) && (
          <p>
            增值税底稿第 {tax.version} 版 · 税账差额 {formatFormalCents(tax.variance_cents)}
          </p>
        )}
    </>
  );
}
function EvidenceRows({
  value,
  accountLabels = {},
}: {
  value: Record<string, unknown>;
  accountLabels?: Record<string, string>;
}) {
  const rows = Array.isArray(value.rows)
    ? value.rows
    : Array.isArray(value.accounts)
      ? value.accounts
      : [];
  return (
    <>
      {Array.isArray(value.items) && value.items.length > 0 && (
        <ul className="formal-close-evidence">
          {value.items.map((item, i) =>
            item &&
            typeof item.reference === 'string' &&
            Number.isSafeInteger(item.amount_cents) ? (
              <li key={i}>
                {item.reference} · {formatFormalCents(item.amount_cents)} · 待审核
              </li>
            ) : null,
          )}
          {typeof value.total === 'number' && value.total > value.items.length && (
            <li>其他 {value.total - value.items.length} 张请进入复核队列查看。</li>
          )}
        </ul>
      )}
      <PeriodEvidence raw={value.end} />
      {rows.length > 0 && (
        <ul className="formal-close-evidence">
          {rows.map((raw, i) => {
            if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
            const row = raw as Record<string, unknown>;
            const title = String(
              row.name ??
                row.account_name ??
                accountLabels[String(row.control_account_id ?? row.ledger_account_id ?? '')] ??
                row.control_account_id ??
                row.account_id ??
                `核对项 ${i + 1}`,
            );
            return (
              <li key={i}>
                <strong>{title}</strong> · {row.passed === true ? '已对平' : '需处理'}
                {typeof row.difference_cents === 'number' &&
                  Number.isSafeInteger(row.difference_cents) && (
                    <span>
                      {' '}
                      · {row.account_id ? '流水差额' : '子账差额'}{' '}
                      {formatFormalCents(row.difference_cents)}
                    </span>
                  )}
                {(['book_difference_cents', 'opening_book_difference_cents'] as const).map((key) =>
                  typeof row[key] === 'number' && Number.isSafeInteger(row[key]) ? (
                    <span key={key}>
                      {' '}
                      · {key === 'book_difference_cents' ? '账面期末差额' : '期初账面差额'}{' '}
                      {formatFormalCents(row[key])}
                    </span>
                  ) : null,
                )}
                {typeof row.unmatched_count === 'number' &&
                  Number.isSafeInteger(row.unmatched_count) && (
                    <p>未匹配流水：{row.unmatched_count} 条</p>
                  )}
                {typeof row.coverage_state === 'string' && (
                  <p>原件覆盖：{labels[row.coverage_state] ?? '缺少有效覆盖'}</p>
                )}
                {typeof row.reason === 'string' && <p>{row.reason}</p>}
                {row.aux !== null && typeof row.aux === 'object' && (
                  <p>
                    辅助项目：
                    {Object.values(row.aux)
                      .filter((x) => typeof x === 'string')
                      .join(' / ') || '无'}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {value.continuity &&
      typeof value.continuity === 'object' &&
      (value.continuity as Record<string, unknown>).passed === false ? (
        <p>跨期衔接尚未通过，请会计负责人核对上期与本期的账户、期初及桥接证据。</p>
      ) : null}
    </>
  );
}
export const CloseEvidenceRows = EvidenceRows;
export function ReportModeNotice({ report }: { report: ReportRow }) {
  if (report.mode === 'formal') {
    return (
      <div className="formal-report-mode formal">
        <strong>正式</strong>
        <span>已按批准政策与冻结映射生成，可进入后续复核流程。</span>
        {report.formal_book_system === 'external' ? (
          <p>
            正式账以 <strong>{report.formal_book_system_name || '外部系统'}</strong>{' '}
            为准；本报表是本系统按批准政策生成的交付稿，不代表对方已接收或过账。
          </p>
        ) : (
          <p>正式账以本系统为准；外部交付仍需单独核验收货、导入与过账结果。</p>
        )}
      </div>
    );
  }
  return (
    <div className="formal-report-mode trial" role="alert">
      <strong>{report.mode_label}</strong>
      <span>本版只能内部核对，不能复核、发布、交付或对外导出。</span>
      {report.trial_reasons.length > 0 ? (
        <ul>
          {report.trial_reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      ) : (
        <p>服务端未返回试算原因，请重新生成或联系管理员核对政策。</p>
      )}
    </div>
  );
}

export function FrozenCloseReport({
  report,
  statement,
}: {
  report: ReportRow;
  statement?: string | null;
}) {
  const content = report.content;
  const groups = [
    {
      key: 'balance',
      title: '资产负债表',
      check: 'balance_sheet_passed',
      totals: [
        ['资产合计', content.balance_sheet.assets],
        ['负债合计', content.balance_sheet.liabilities],
        ['权益合计', content.balance_sheet.equity],
        ['未结转利润', content.balance_sheet.unclosed_profit],
      ] as const,
      items: content.balance_sheet.items,
    },
    {
      key: 'profit',
      title: '利润表',
      check: 'profit_statement_passed',
      totals: [
        ['收入合计', content.profit_statement.revenue_cents],
        ['费用合计', content.profit_statement.expense_cents],
        ['净利润', content.profit_statement.profit_cents],
      ] as const,
      items: content.profit_statement.items,
    },
    {
      key: 'cash',
      title: '现金流量表',
      check: 'cash_flow_passed',
      totals: [
        ['期初现金', content.cash_flow.opening_cash_cents],
        ['期末现金', content.cash_flow.closing_cash_cents],
        ['净变动', content.cash_flow.net_change_cents],
        ['经营活动', content.cash_flow.operating_cents],
        ['投资活动', content.cash_flow.investing_cents],
        ['筹资活动', content.cash_flow.financing_cents],
        ['未分类', content.cash_flow.unclassified_cents],
      ] as const,
      items: [],
    },
  ];
  return (
    <details className="formal-close-report" open>
      <summary>报表 V{report.version} · 冻结三表与勾稽依据</summary>
      <p>下列数值直接读取该版本冻结内容；后台复核时还会校验当前来源和内容指纹。</p>
      {groups
        .sort((a, b) => Number(b.key === statement) - Number(a.key === statement))
        .map((group) => (
          <section key={group.title} aria-label={group.title}>
            <h4>
              {group.title} · {content.checks[group.check] ? '勾稽通过' : '勾稽未通过'}
            </h4>
            <dl>
              {group.totals.map(([name, cents]) => (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>{formatFormalCents(cents)}</dd>
                </div>
              ))}
            </dl>
            {group.items.length > 0 && (
              <ul>
                {group.items.map((item) => (
                  <li key={item.account_id}>
                    {item.code} {item.name}：{formatFormalCents(item.amount_cents)}
                  </li>
                ))}
              </ul>
            )}
          </section>
        ))}
      <details>
        <summary>本版内容指纹</summary>
        <p>{report.content_hash}</p>
      </details>
    </details>
  );
}
export function FormalClosePanel(props: Props) {
  return (
    <CloseContent
      key={[props.session.scope_key, props.session.user_id, props.bookId, props.period].join(':')}
      {...props}
    />
  );
}
export function ReportExportControl({
  report,
  canExport,
  busy,
  downloading,
  onDownload,
}: {
  report: ReportRow | undefined;
  canExport: boolean;
  busy: boolean;
  downloading: boolean;
  onDownload: (report: ReportRow) => void;
}) {
  if (!report || report.status !== 'published') return null;
  const allowed = canExport && report.can_export;
  return (
    <>
      <button
        className="button secondary"
        type="button"
        disabled={busy || downloading || !allowed}
        title={!allowed ? '当前账号没有导出该报表的权限' : '下载当前已发布版本的 Excel 快照'}
        onClick={() => onDownload(report)}
      >
        {downloading ? '正在下载 Excel…' : '下载 Excel（已发布快照）'}
      </button>
      {!allowed && <p>你可查看已发布报表；下载 Excel 需要本账套的导出权限，请联系会计负责人。</p>}
    </>
  );
}

export type DownloadScope = {
  bookId: string;
  period: string;
  reportId: string;
  version: number;
};

/** The response may arrive after the user switched book/period or a new report version. */
export function downloadStillValid(
  scope: DownloadScope,
  bookId: string,
  period: string,
  reports: ReportRow[],
): boolean {
  if (scope.bookId !== bookId || scope.period !== period) return false;
  const row = reports.find((item) => item.id === scope.reportId);
  return !!row && row.version === scope.version && row.status === 'published' && row.can_export;
}

function CloseContent({
  session,
  bookId,
  period,
  canReview,
  canExport = false,
  companyId,
  accountLabels,
}: Props) {
  const [data, setData] = useState<Data | null>(null);
  const [setupPanel, setSetupPanel] = useState<'subledger' | 'bank' | null>(null);
  const [investigating, setInvestigating] = useState(false);
  const [selectedReport, setSelectedReport] = useState('');
  const [reason, setReason] = useState('');
  const [loading, setLoading] = useState(true),
    [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState(''),
    [notice, setNotice] = useState('');
  const [uncertain, setUncertain] = useState(false);
  const live = useRef(true),
    busyRef = useRef(false),
    epoch = useRef(0),
    dataRef = useRef<Data | null>(null);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
      epoch.current++;
    };
  }, []);
  const load = useCallback(
    async (signal?: AbortSignal) => {
      const request = ++epoch.current;
      setLoading(true);
      setData(null);
      setError('');
      try {
        const query = `?book_id=${encodeURIComponent(bookId)}`;
        const [reports, closes, coverages, bank, control] = await Promise.all([
          api<unknown>(`/reports${query}`, session, { signal }),
          api<unknown>(`/b04-close${query}`, session, { signal }),
          api<unknown>(`/subledger/bank-coverages${query}`, session, { signal }),
          api<unknown>(`/subledger/bank-reconciliation${query}`, session, { signal }),
          api<unknown>(`/subledger/control-reconciliation${query}`, session, { signal }),
        ]);
        const scope = { bookId, period };
        const value = {
          reports: parseReportRows(reports, scope),
          canPrepare:
            typeof closes === 'object' &&
            closes !== null &&
            'can_prepare' in closes &&
            closes.can_prepare === true,
          closes: parseCloseRows(closes, scope),
          coverages: parseCoverageRows(coverages, scope),
          bank: parseReconciliation(bank),
          control: parseReconciliation(control),
        };
        if (live.current && request === epoch.current && !signal?.aborted) {
          dataRef.current = value;
          setData(value);
          if (new URLSearchParams(window.location.search).get('desk') === 'reports') {
            setSelectedReport((prior) =>
              value.reports.some((item) => item.id === prior)
                ? prior
                : (value.reports.reduce<ReportRow | undefined>(
                    (best, row) => (!best || row.version > best.version ? row : best),
                    undefined,
                  )?.id ?? ''),
            );
          }
          setUncertain(false);
        }
      } catch (failure) {
        if (live.current && request === epoch.current && !signal?.aborted) {
          setData(null);
          setError(`${errorMessage(failure)} 请重新读取；权限问题联系本账套管理员。`);
        }
      } finally {
        if (live.current && request === epoch.current && !signal?.aborted) setLoading(false);
      }
    },
    [bookId, period, session],
  );
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);
  useEffect(() => {
    const revoke = () => {
      epoch.current++;
      setLoading(false);
      dataRef.current = null;
      setData(null);
      setSelectedReport('');
      setReason('');
      setNotice('');
      setSetupPanel(null);
      setError('授权已变化，请联系本账套管理员确认后重新读取。');
    };
    window.addEventListener('accounting:forbidden', revoke);
    return () => window.removeEventListener('accounting:forbidden', revoke);
  }, []);
  const filters = new URLSearchParams(typeof window === 'undefined' ? '' : window.location.search);
  const reportView = filters.get('desk') === 'reports';
  const statement = reportView ? filters.get('statement') : null;
  const statementTitle =
    statement === 'balance'
      ? '资产负债表'
      : statement === 'profit'
        ? '利润表'
        : statement === 'cash'
          ? '现金流量表'
          : null;
  const report = data?.reports.find((item) => item.id === selectedReport);
  const close = data?.closes
    .filter((item) => item.report_run_id === selectedReport)
    .sort((a, b) => b.version - a.version)[0];
  const handoff = isHandoffFreeze(close);
  const lockLabel = handoff ? '确认冻结交接记录' : '确认正式锁期';
  const locked = data?.closes.some((item) => ['locked', 'published'].includes(item.status));
  const canPrepare = canReview || data?.canPrepare === true;
  const pause = busy || loading || !data || uncertain;
  const disabled = pause || !canReview;
  const needsReason = disabled || reason.trim().length < 3;
  async function downloadPublished(item: ReportRow) {
    if (
      downloading ||
      busyRef.current ||
      !canExport ||
      !item.can_export ||
      item.status !== 'published'
    )
      return;
    setDownloading(true);
    setError('');
    setNotice('');
    const scope: DownloadScope = {
      bookId,
      period,
      reportId: item.id,
      version: item.version,
    };
    try {
      const blob = await apiBlob(`/reports/${item.id}/export.xlsx`, session);
      if (!live.current) return;
      const current = dataRef.current?.reports ?? [];
      if (!downloadStillValid(scope, bookId, period, current) || !canExport) {
        setNotice('');
        setError('账套、期间或报表版本已变化，已取消本次下载；请在当前页面重新下载。');
        return;
      }
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `report-${period}-v${item.version}.xlsx`;
      anchor.rel = 'noopener';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 0);
      if (live.current) setNotice('已下载当前已发布报表的 Excel 快照。');
    } catch (failure) {
      if (!live.current) return;
      setNotice('');
      setError(
        failure instanceof ApiError && failure.status === 403
          ? '当前账号没有导出该报表的权限。'
          : errorMessage(failure),
      );
    } finally {
      if (live.current) setDownloading(false);
    }
  }

  async function write(
    path: string,
    body: unknown,
    kind: 'report' | 'close' | 'coverage',
    success: string,
  ) {
    const preparing =
      path === '/reports' || path === '/b04-close/preflight' || path.endsWith('/validate');
    if (busyRef.current || pause || !(preparing ? canPrepare : canReview)) return;
    busyRef.current = true;
    const request = epoch.current;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const raw = await api<unknown>(path, session, { method: 'POST', body });
      const scope = { bookId, period };
      if (!raw || typeof raw !== 'object') throw new Error('返回数据不完整，请重新读取确认结果。');
      const object = raw as Record<string, unknown>;
      const item =
        kind === 'report'
          ? parseReportRows({ reports: [object.report] }, scope)[0]
          : kind === 'close'
            ? parseCloseRows({ runs: [object.close] }, scope)[0]
            : parseCoverageRows({ coverages: [raw] }, scope)[0];
      if (!live.current || request !== epoch.current) return;
      if (kind === 'report') setSelectedReport(item.id);
      setNotice(
        kind === 'close' && 'status' in item && item.status === 'preflight_failed'
          ? '预检已保存，但仍有阻断；请处理检查项后重新生成预检，不可锁期。'
          : success,
      );
      await load();
    } catch (failure) {
      if (live.current && request === epoch.current) {
        setData(null);
        setUncertain(!(failure instanceof ApiError) || failure.status >= 500);
        setError(
          `${errorMessage(failure)} 请先重新读取当前版本与结果，再由你决定下一步；不会自动重试或复核。`,
        );
      }
    } finally {
      busyRef.current = false;
      if (live.current) setBusy(false);
    }
  }
  async function downloadOriginal(coverage: CoverageRow) {
    if (busyRef.current || !data) return;
    const request = epoch.current;
    busyRef.current = true;
    setBusy(true);
    setError('');
    try {
      const blob = await apiBlob(
        `/books/${encodeURIComponent(bookId)}/import-wizard/files/${encodeURIComponent(coverage.source_file_id)}`,
        session,
      );
      const hash = Array.from(
        new Uint8Array(await crypto.subtle.digest('SHA-256', await blob.arrayBuffer())),
        (byte) => byte.toString(16).padStart(2, '0'),
      ).join('');
      if (!live.current || request !== epoch.current) return;
      if (hash !== coverage.source_sha256)
        throw new Error('原件内容与覆盖证据指纹不一致，未提供下载。');
      const url = URL.createObjectURL(blob);
      try {
        const link = document.createElement('a');
        link.href = url;
        link.download = `银行原件-${coverage.source_file_id}`;
        document.body.append(link);
        link.click();
        link.remove();
      } finally {
        URL.revokeObjectURL(url);
      }
      setNotice('已下载并校验银行原件，请与覆盖金额核对。');
    } catch (failure) {
      if (live.current && request === epoch.current)
        setError(`${errorMessage(failure)} 未完成原件核对前请勿核验覆盖。`);
    } finally {
      busyRef.current = false;
      if (live.current) setBusy(false);
    }
  }
  const command = (version: number) => ({ expected_version: version, reason: reason.trim() });
  return (
    <section id="formal-close" className="formal-close-panel" aria-label="正式月结与报表发布">
      <header>
        <div>
          <h2>正式月结与报表发布</h2>
          <p>{period} · 当前账套。银行、子账先对平，报表与预检分别独立复核，再锁期和发布。</p>
        </div>
        <button className="button secondary" disabled={busy || loading} onClick={() => void load()}>
          重新读取月结进度
        </button>
      </header>
      {canPrepare && !canReview && (
        <p>生成并核验报表后，交复核岗确认。复核通过后可发起月结预检。</p>
      )}
      {!canPrepare && <p>你可查看进度；核验、复核与发布需本账套复核权限，请联系会计负责人。</p>}
      {loading && <p role="status">正在读取月结证据…</p>}
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
      {data && (
        <>
          <details open={!reportView || !!setupPanel}>
            <summary>
              银行与子账核对 · {data.bank.passed && data.control.passed ? '已对平' : '请检查差异'}
            </summary>
            <div className="formal-close-grid">
              <article aria-label="银行对账检查">
                <h3>1. 银行对账 · {data.bank.passed ? '已对平' : '需处理'}</h3>
                <p>{summary(data.bank)}</p>
                <EvidenceRows value={data.bank} accountLabels={accountLabels} />
                <p>由获授权会计核对账户、已导入流水与原件，再由另一位复核员核验覆盖。</p>
                {data.coverages.map((coverage) => (
                  <div className="formal-close-coverage" key={coverage.id}>
                    <strong>
                      银行覆盖 {coverage.account_id} · {labels[coverage.state]}
                    </strong>
                    <p>
                      期初 {formatFormalCents(coverage.opening_cents)} → 期末{' '}
                      {formatFormalCents(coverage.closing_cents)} · V{coverage.version}
                    </p>
                    <details>
                      <summary>原件证据定位</summary>
                      <p>原件：{coverage.source_file_id || '待补齐'}</p>
                      <p>导入批次：{coverage.source_preview_id || '待补齐'}</p>
                      <p>SHA-256：{coverage.source_sha256 || '待补齐，不能核验或下载'}</p>
                      <button
                        className="button secondary"
                        disabled={
                          busy ||
                          loading ||
                          coverage.state === 'legacy_unverified' ||
                          !coverage.source_file_id ||
                          !coverage.source_sha256
                        }
                        onClick={() => void downloadOriginal(coverage)}
                      >
                        下载银行原件核对
                      </button>
                    </details>
                    {coverage.state === 'pending_review' && (
                      <>
                        <p>
                          {coverage.created_by === session.user_id
                            ? '你是本次声明人，请交给另一位获授权复核员核验。'
                            : '核对原件、账户及期初期末金额后，填写下方办理说明再确认。'}
                        </p>
                        <button
                          className="button secondary"
                          disabled={
                            needsReason ||
                            !!locked ||
                            !canIndependentlyReview(coverage, session.user_id, canReview)
                          }
                          onClick={() =>
                            void write(
                              `/subledger/bank-coverages/${encodeURIComponent(coverage.id)}/review`,
                              { ...command(coverage.version), decision: 'verified' },
                              'coverage',
                              '银行覆盖已独立核验。',
                            )
                          }
                        >
                          核验银行覆盖
                        </button>
                      </>
                    )}
                  </div>
                ))}
              </article>
              <article aria-label="子账控制检查">
                <h3>2. 子账控制 · {data.control.passed ? '已对平' : '需处理'}</h3>
                <p>{summary(data.control)}</p>
                <EvidenceRows value={data.control} accountLabels={accountLabels} />
                {!data.control.passed && (
                  <p>
                    下一步：由会计负责人确认控制科目及辅助项目配置，补齐未结事项或收付核销后重新读取。没有业务不能用空配置跳过。
                  </p>
                )}
              </article>
            </div>
          </details>
          {setupPanel && (
            <SubledgerSetupPanel
              session={session}
              bookId={bookId}
              period={period}
              panel={setupPanel}
              accountLabels={accountLabels}
              onClose={() => setSetupPanel(null)}
              onChanged={() => void load()}
            />
          )}
          <label className="formal-close-reason">
            办理说明（至少 3 字）
            <input
              value={reason}
              disabled={busy || !canPrepare}
              maxLength={1000}
              onChange={(event) => setReason(event.target.value)}
              placeholder="说明已核对的原件、金额与本次处理依据"
            />
          </label>
          {canReview && (
            <QuickPhraseChips
              label="常用月结办理说明"
              phrases={FORMAL_CLOSE_PHRASES}
              value={reason}
              disabled={busy}
              onSelect={setReason}
            />
          )}
          <article id="formal-close-report">
            <h3>{statementTitle ?? '3. 报表独立复核'}</h3>
            {statementTitle && !report && <p>本期暂无选定报表。请先选择报表版本或生成本期报表。</p>}
            <label>
              本次报表版本
              <select
                value={selectedReport}
                disabled={busy}
                onChange={(event) => {
                  setSelectedReport(event.target.value);
                  setNotice('');
                }}
              >
                <option value="">请选择要办理的报表版本</option>
                {data.reports.map((item) => (
                  <option key={item.id} value={item.id}>
                    报表 V{item.version} · {item.mode_label} · {labels[item.status]}
                  </option>
                ))}
              </select>
            </label>
            {report && (
              <>
                <ReportModeNotice report={report} />
                <FrozenCloseReport report={report} statement={statement} />
              </>
            )}
            <div className="formal-close-actions">
              <button
                className="button secondary"
                disabled={pause || !canPrepare || !!locked}
                onClick={() =>
                  void write(
                    '/reports',
                    { book_id: bookId, period },
                    'report',
                    '报表已生成，尚需核验与独立复核。',
                  )
                }
              >
                生成正式报表
              </button>
              {report?.status === 'draft' && (
                <button
                  className="button secondary"
                  disabled={pause || !canPrepare || report.mode === 'trial'}
                  title={report.mode === 'trial' ? report.mode_label : undefined}
                  onClick={() =>
                    void write(
                      `/reports/${report.id}/validate`,
                      undefined,
                      'report',
                      '报表勾稽核验通过，待另一位复核员复核。',
                    )
                  }
                >
                  核验报表勾稽
                </button>
              )}
              {report?.status === 'validated' && (
                <button
                  className="button secondary"
                  disabled={
                    needsReason ||
                    report.mode === 'trial' ||
                    !canIndependentlyReview(report, session.user_id, canReview)
                  }
                  onClick={() =>
                    void write(
                      `/reports/${report.id}/review`,
                      command(report.version),
                      'report',
                      '报表已独立复核，可生成月结预检。',
                    )
                  }
                >
                  独立复核报表
                </button>
              )}
            </div>
            <ReportExportControl
              report={report}
              canExport={canExport}
              busy={busy}
              downloading={downloading}
              onDownload={(item) => void downloadPublished(item)}
            />
            {report?.mode === 'trial' && (
              <p>试算版不能核验或复核；先按上方原因补齐政策、批准或映射后重新生成。</p>
            )}
            {report?.status === 'validated' &&
              report.mode === 'formal' &&
              report.created_by === session.user_id && (
                <p>你是报表编制人，请另一位获授权复核员办理独立复核。</p>
              )}
          </article>
          <article>
            <h3>4. 预检、锁期与发布</h3>
            <p>处理过证据、配置或草稿后须重新预检；预检返回成功并不代表已经通过。</p>
            {report?.mode === 'trial' && (
              <p className="formal-report-blocked">
                当前选择的是「{report.mode_label}」，预检、锁期与发布不可用。
              </p>
            )}
            <button
              className="button secondary"
              disabled={
                pause ||
                !canPrepare ||
                reason.trim().length < 3 ||
                !!locked ||
                !report ||
                report.mode === 'trial' ||
                !['reviewed', 'published'].includes(report.status)
              }
              onClick={() =>
                report &&
                void write(
                  '/b04-close/preflight',
                  {
                    book_id: bookId,
                    period,
                    report_id: report.id,
                    idempotency_key: crypto.randomUUID(),
                    reason: reason.trim(),
                  },
                  'close',
                  '预检已通过，请另一位复核员确认当前版本。',
                )
              }
            >
              生成月结预检
            </button>
            <MonthEvidence session={session} bookId={bookId} kind="adjustment" />
            {close && (
              <>
                <p role="status">
                  月结 V{close.version} ·{' '}
                  {handoff && close.status === 'locked' ? '交接已冻结' : labels[close.status]}
                  {handoff && ' · 衡账仅冻结交接记录，过账与结账结果请在 T+ 核实。'}
                </p>
                <ul className="formal-close-checks">
                  {close.checks.map((check) => (
                    <li key={check.code}>
                      <strong>
                        {checkLabels[check.code] ?? '月结检查'}：
                        {check.status === 'pass' ? '通过' : '需处理'}
                      </strong>
                      {check.status === 'pass' && check.code === 'unposted_periodic' && (
                        <PeriodEvidence raw={check.detail.end} />
                      )}
                      {check.status === 'blocked' && (
                        <>
                          <p>{summary(check.detail)}</p>
                          <p>
                            处理岗位：{check.owner_role ?? '获授权会计'} · 下一步：
                            {check.next_action ?? '核对对应原件及账务记录，完成后重新预检。'}
                          </p>
                          {check.action_target?.kind === 'month_evidence' &&
                          check.action_target?.book_id === bookId &&
                          check.action_target.period === period ? (
                            <>
                              <MonthEvidence bookId={bookId} session={session} kind="workbook" />
                              <MonthEvidence bookId={bookId} session={session} kind="paid" />
                            </>
                          ) : (
                            <CloseCheckAction
                              target={check.action_target}
                              context={{ bookId, period, companyId, canReview }}
                              ownerRole={check.owner_role}
                              onOpenPanel={setSetupPanel}
                            />
                          )}
                          <EvidenceRows value={check.detail} accountLabels={accountLabels} />
                        </>
                      )}
                    </li>
                  ))}
                </ul>
                <div className="formal-close-investigation" aria-label="月结阻断调查入口">
                  <p className="formal-close-help">
                    对阻断项、差异与证据有疑问时，可发起只读业务调查：逐项呈现结论、差异、可点击证据与版本、未检查范围、责任人和下一步；不自动调账、过账或修改报表，任何写入须人工确认。
                  </p>
                  <button
                    type="button"
                    className="button secondary"
                    aria-expanded={investigating}
                    onClick={() => setInvestigating((value) => !value)}
                  >
                    {investigating ? '收起月结阻断调查' : '发起月结阻断调查'}
                  </button>
                  {investigating ? (
                    <BusinessInvestigationPanel
                      key={`${session.scope_key}:${bookId}:${period}:${close.id}:${close.version}`}
                      session={session}
                      bookId={bookId}
                      period={period}
                      initialKind="close_blocker"
                      initialTargetId={close.id}
                      allowedKinds={['close_blocker']}
                      targetLabel={`月结 ${period} V${close.version}`}
                      autoStart
                      embedded
                      onClose={() => setInvestigating(false)}
                      onReturn={() => setInvestigating(false)}
                      onConfirmed={() => undefined}
                    />
                  ) : null}
                </div>
                <div className="formal-close-actions">
                  {close.status === 'preflight_passed' && (
                    <button
                      className="button"
                      disabled={
                        needsReason || !canIndependentlyReview(close, session.user_id, canReview)
                      }
                      onClick={() =>
                        void write(
                          `/b04-close/${close.id}/review`,
                          command(close.version),
                          'close',
                          handoff
                            ? '预检已复核，可以冻结交接记录。'
                            : '月结预检已独立复核，可以确认锁期。',
                        )
                      }
                    >
                      独立复核月结预检
                    </button>
                  )}
                  {close.status === 'reviewed' && (
                    <button
                      className="button"
                      disabled={needsReason}
                      onClick={async () => {
                        if (
                          await requestConfirm({
                            title: lockLabel,
                            description: handoff
                              ? '冻结衡账本月交接记录，不会在 T+ 过账或结账。'
                              : '锁期后本月正式账务冻结。',
                            subject: `${period} 月结`,
                            period,
                            consequence: handoff
                              ? '冻结后不能直接修改本期记录。请在 T+ 核实过账及结账结果。'
                              : '锁期后不能直接更改正式账务，本次不支持重开。',
                            irreversible: true,
                            confirmLabel: lockLabel,
                          })
                        )
                          void write(
                            `/b04-close/${close.id}/lock`,
                            command(close.version),
                            'close',
                            handoff
                              ? '交接记录已冻结，发布前还须核对外部回执。'
                              : '本月已正式锁期，可以发布报表。',
                          );
                      }}
                    >
                      {lockLabel}
                    </button>
                  )}
                  {close.status === 'locked' && (
                    <button
                      className="button"
                      disabled={needsReason || report?.mode === 'trial'}
                      onClick={() =>
                        void write(
                          `/b04-close/${close.id}/publish`,
                          command(close.version),
                          'close',
                          '正式报表已发布；请在月度服务单或交付页面生成资料包并请客户签收。',
                        )
                      }
                    >
                      发布正式报表
                    </button>
                  )}
                </div>
                {close.status === 'preflight_passed' && close.created_by === session.user_id && (
                  <p>你是本次预检生成人，请另一位获授权复核员确认。</p>
                )}
              </>
            )}
          </article>
        </>
      )}
    </section>
  );
}
