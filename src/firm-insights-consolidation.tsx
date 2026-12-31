import { useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import type { Session } from './types';
import './intercompany-checks.css';
import IntercompanyActions, { type CheckSheet } from './IntercompanyActions';

/**
 * 集团管理合并试算底稿（管理口径）。
 *
 * 试算只读。关联及抵销申请、复核走独立管理接口，不会改动单体账簿或凭证。
 * 页面固定标注「非经审计法定合并报表」，并且区分「同口径可比合计」与
 * 「异准则未合并往来」——界面上从不把两套准则的金额加成一个数。
 */

export interface WorksheetPair {
  kind: string;
  counterpart_kind: string;
  kind_label?: string;
  counterpart_kind_label?: string;
  left?: string;
  right?: string;
  left_cents?: number;
  right_cents?: number;
  reason?: string;
  company_id?: string;
  counterparty_company_id?: string;
  left_company_name?: string;
  right_company_name?: string;
  matched_cents: number;
  matched: string;
  difference_cents: number;
  difference: string;
  status: string;
}

export interface WorksheetStandardTotal {
  standard: string;
  standard_label: string;
  pairs: number;
  matched_cents: number;
  matched: string;
  difference_cents: number;
  difference: string;
  open_pairs: number;
}

export interface WorksheetTotals {
  pairs: number;
  matched_cents: number | null;
  matched: string | null;
  difference_cents: number | null;
  difference: string | null;
  open_pairs: number;
  comparable: boolean;
  scope: string;
}

export type WorksheetCompanyRef =
  string | { company_id: string; company_name?: string; name?: string; reason?: string };

export interface WorksheetScopeSummary {
  requested_companies: number;
  accessible_companies: number;
  denied_companies: number;
  opened_companies: number;
  reported_companies: number;
  partial_companies: number;
  unopened_companies: { company_id: string; name: string }[];
  unreported_companies: {
    company_id: string;
    name: string;
    reporting_status: string;
    book_count: number;
    reviewed_book_count: number;
  }[];
}

export interface WorksheetSheet extends CheckSheet {
  period: string;
  statement: string;
  statement_note?: string;
  included_companies: {
    company_id: string;
    name?: string;
    company_name?: string;
    standard_kind?: string;
    opened?: boolean;
    book_count?: number;
    reviewed_book_count?: number;
    reporting_status?: string;
    reporting_label?: string;
  }[];
  missing_companies: WorksheetCompanyRef[];
  denied_companies?: WorksheetCompanyRef[];
  scope_summary?: WorksheetScopeSummary;
  totals: WorksheetTotals;
  totals_by_standard: WorksheetStandardTotal[];
  not_merged_totals?: {
    pairs: number;
    matched_cents: number;
    matched: string;
    difference_cents: number;
    difference: string;
    label: string;
  };
  pairs?: WorksheetPair[];
  not_merged_pairs?: WorksheetPair[];
  unmapped_lines?: { reason: string }[];
  open_differences?: WorksheetPair[];
  pending_eliminations?: { label?: string; count?: number } | unknown[];
  elimination_totals?: { approved: string; approved_count: number; pending_count: number };
}

function companyDisplayName(entry: WorksheetCompanyRef, names?: Record<string, string>): string {
  if (typeof entry === 'string') return names?.[entry] || entry;
  return entry.company_name || entry.name || names?.[entry.company_id] || entry.company_id;
}

/** 试算口径需要显式列出法人：已报与缺报的法人都在分母里。 */
export function worksheetCompanyIds(financial: {
  included_companies?: { company_id: string }[];
  missing_companies?: { company_id: string }[];
}): string[] {
  const ids = new Set<string>();
  for (const company of financial.included_companies ?? []) {
    if (company.company_id) ids.add(company.company_id);
  }
  for (const company of financial.missing_companies ?? []) {
    if (company.company_id) ids.add(company.company_id);
  }
  return [...ids];
}

export function worksheetCompanyNames(financial: {
  included_companies?: { company_id: string; company_name?: string }[];
  missing_companies?: { company_id: string; company_name?: string }[];
}): Record<string, string> {
  const map: Record<string, string> = {};
  for (const company of financial.included_companies ?? []) {
    if (company.company_id && company.company_name) map[company.company_id] = company.company_name;
  }
  for (const company of financial.missing_companies ?? []) {
    if (company.company_id && company.company_name) map[company.company_id] = company.company_name;
  }
  return map;
}

/** 用纯文本描述试算结论，便于单测断言与阅读。 */
export function consolidationHighlights(
  sheet: WorksheetSheet,
  companyNames?: Record<string, string>,
): string[] {
  const scope = sheet.scope_summary;
  const headerLine = scope
    ? `${sheet.statement} · ${sheet.period} · 应报 ${scope.requested_companies} 家 / 可见 ${scope.accessible_companies} 家 / 已开账 ${scope.opened_companies} 家 / 已报齐 ${scope.reported_companies} 家`
    : `${sheet.statement} · ${sheet.period} · 纳入 ${sheet.included_companies.length} 家法人`;
  const lines: string[] = [
    headerLine,
    !sheet.totals.pairs
      ? '本期暂无同口径可比往来。'
      : sheet.totals.comparable && sheet.totals.matched !== null && sheet.totals.difference !== null
        ? `${sheet.totals.scope}：匹配 ${sheet.totals.matched} 元，未达差额 ${sheet.totals.difference} 元（${sheet.totals.open_pairs} 对未平）`
        : `${sheet.totals.scope}（${sheet.totals.pairs} 对同口径往来，${sheet.totals.open_pairs} 对未平）`,
  ];
  for (const row of sheet.totals_by_standard ?? []) {
    lines.push(
      `${row.standard_label}：匹配 ${row.matched} 元，未达差额 ${row.difference} 元（${row.pairs} 对）`,
    );
  }
  if (sheet.not_merged_totals?.pairs) {
    lines.push(
      `${sheet.not_merged_totals.label}：匹配 ${sheet.not_merged_totals.matched} 元（${sheet.not_merged_totals.pairs} 对）`,
    );
  }
  if (scope?.unopened_companies?.length) {
    const names = scope.unopened_companies.map((c) => c.name).join('、');
    lines.push(`本期未开账法人 ${scope.unopened_companies.length} 家：${names}`);
  }
  if (scope?.unreported_companies?.length) {
    const names = scope.unreported_companies
      .map((c) => `${c.name}（已复核 ${c.reviewed_book_count}/${c.book_count} 套）`)
      .join('、');
    lines.push(`已开账未报齐法人 ${scope.unreported_companies.length} 家：${names}`);
  }
  const denied = new Set(
    sheet.denied_companies?.map((c) => (typeof c === 'string' ? c : c.company_id)),
  );
  const missing = sheet.missing_companies.filter(
    (c) => !denied.has(typeof c === 'string' ? c : c.company_id),
  );
  if (missing.length) {
    const names = missing.map((company) => companyDisplayName(company, companyNames)).join('、');
    lines.push(`缺报法人 ${missing.length} 家：${names}`);
  }
  if (sheet.denied_companies?.length) {
    lines.push(`无权访问法人 ${sheet.denied_companies.length} 家，未计入任何合计`);
  }
  return lines;
}

function IntercompanyChecks({ sheet }: { sheet: WorksheetSheet }) {
  const [company, setCompany] = useState('');
  const [status, setStatus] = useState('');
  const companies = sheet.included_companies;
  const names = new Map(companies.map((row) => [row.company_id, companyDisplayName(row)]));
  const comparable = sheet.pairs ?? sheet.open_differences ?? [];
  const rows = [
    ...comparable.filter((r) => r.status !== 'balanced'),
    ...(sheet.not_merged_pairs ?? []),
    ...comparable.filter((r) => r.status === 'balanced'),
  ].filter(
    (r) =>
      (!r.company_id || names.has(r.company_id)) &&
      (!r.counterparty_company_id || names.has(r.counterparty_company_id)),
  );
  const filtered = rows.filter(
    (row) =>
      (!company || row.company_id === company || row.counterparty_company_id === company) &&
      (!status || (row.reason ? 'excluded' : row.status) === status),
  );
  const skipped = sheet.unmapped_lines ?? [];
  const unmatched = skipped.filter((row) => row.reason === 'unmapped_party').length;
  const direction = skipped.filter((row) => row.reason === 'direction').length;
  return (
    <section className="ic-checks" aria-label="内部往来核对">
      <h3>内部往来核对 · {sheet.period}</h3>
      <p>
        按双方已记账凭证和已启用的关联方对应关系核对本期发生额。金额相同仍需核对单据，未自动抵销。
      </p>
      {skipped.length > 0 && (
        <p className="ic-checks-note">
          未参与核对：未匹配关联方 {unmatched} 行（含非集团交易），方向待核 {direction}{' '}
          行。请检查往来单位设置及冲销记录。
        </p>
      )}
      {companies.length < 2 ? (
        <p>至少需要两家有权查看的单位。</p>
      ) : !rows.length ? (
        <p>暂无可核对的内部往来，请检查双方本期凭证和关联方设置。</p>
      ) : (
        <>
          <div className="ic-checks-filters">
            <select
              aria-label="筛选往来单位"
              value={company}
              onChange={(e) => setCompany(e.target.value)}
            >
              <option value="">全部往来单位</option>
              {companies.map((row) => (
                <option key={row.company_id} value={row.company_id}>
                  {names.get(row.company_id)}
                </option>
              ))}
            </select>
            <select
              aria-label="筛选核对结果"
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              <option value="">全部核对结果</option>
              <option value="difference">双方金额不一致</option>
              <option value="one_sided">仅一方有记录</option>
              <option value="pending_detail">合计相同，逐笔待核查</option>
              <option value="excluded">准则待核</option>
              <option value="balanced">双方金额一致</option>
            </select>
            <span role="status">
              显示 {filtered.length} / {rows.length} 对
            </span>
          </div>
          {!filtered.length && <p>没有符合筛选条件的往来。</p>}
          {filtered.map((row, index) => {
            const left = names.get(row.company_id ?? '') || row.left_company_name;
            const right = names.get(row.counterparty_company_id ?? '') || row.right_company_name;
            const single = row.status === 'one_sided';
            const matched = row.status === 'balanced';
            const absent = row.left_cents === 0 ? left : row.right_cents === 0 ? right : '';
            return (
              <div className="ic-checks-line" key={index}>
                <div>
                  <strong>{left}</strong>
                  {row.kind_label} {row.left && `${row.left} 元`}
                </div>
                <div>
                  <strong>{right}</strong>
                  {row.counterpart_kind_label} {row.right && `${row.right} 元`}
                </div>
                <div>
                  <strong className={matched && !row.reason ? undefined : 'ic-checks-note'}>
                    {single
                      ? '仅一方有记录'
                      : matched
                        ? '双方金额一致'
                        : row.status === 'pending_detail'
                          ? '合计相同，逐笔待核查'
                          : '双方金额不一致'}{' '}
                    · 差额 {row.difference} 元
                  </strong>
                  {row.reason && (
                    <span>
                      {row.reason === 'standard_unknown' ? '准则未确认' : '准则不同或存在多套准则'}
                      ，未合并。{' '}
                    </span>
                  )}
                  {single
                    ? `请${absent}核对入账期间及往来单位。`
                    : !matched && '请核对双方单据、入账期间及冲销记录。'}
                </div>
              </div>
            );
          })}
        </>
      )}
    </section>
  );
}

export function ConsolidationWorksheetView({
  sheet,
  error,
  loading,
  companyNames,
}: {
  sheet: WorksheetSheet | null;
  error: string;
  loading: boolean;
  companyNames?: Record<string, string>;
}) {
  if (loading) return <p className="text-button">正在读取合并试算底稿…</p>;
  if (error) return <p className="form-error">{error}</p>;
  if (!sheet) return null;
  const knownNames: Record<string, string> = { ...(companyNames ?? {}) };
  for (const row of sheet.included_companies) {
    const label = row.company_name || row.name;
    if (label) knownNames[row.company_id] = label;
  }
  return (
    <div className="consolidation-worksheet" data-period={sheet.period}>
      <p className="consolidation-statement">{sheet.statement}</p>
      {sheet.statement_note ? <p className="text-button">{sheet.statement_note}</p> : null}
      <ul className="consolidation-lines">
        {consolidationHighlights(sheet, knownNames).map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      <IntercompanyChecks sheet={sheet} />
      {sheet.totals.pairs > 0 && (
        <div className="ic-checks-totals">
          <table className="consolidation-table">
            <caption>{sheet.totals.scope}</caption>
            <thead>
              <tr>
                <th scope="col">会计准则口径</th>
                <th scope="col">对平对数</th>
                <th scope="col">匹配金额</th>
                <th scope="col">未达差额</th>
                <th scope="col">未平对数</th>
              </tr>
            </thead>
            <tbody>
              {(sheet.totals_by_standard ?? []).map((row) => (
                <tr key={row.standard}>
                  <td>{row.standard_label}</td>
                  <td>{row.pairs}</td>
                  <td>{row.matched} 元</td>
                  <td>{row.difference} 元</td>
                  <td>{row.open_pairs}</td>
                </tr>
              ))}
            </tbody>
            {sheet.totals.comparable &&
            sheet.totals.matched !== null &&
            sheet.totals.difference !== null ? (
              <tfoot>
                <tr>
                  <td>同口径可比合计</td>
                  <td>{sheet.totals.pairs}</td>
                  <td>{sheet.totals.matched} 元</td>
                  <td>{sheet.totals.difference} 元</td>
                  <td>{sheet.totals.open_pairs}</td>
                </tr>
              </tfoot>
            ) : null}
          </table>
        </div>
      )}
      {sheet.not_merged_totals?.pairs ? (
        <p className="consolidation-cross-standard" data-cross-standard="true">
          {sheet.not_merged_totals.label}：匹配 {sheet.not_merged_totals.matched} 元（
          {sheet.not_merged_totals.pairs} 对），不进入上面的可比合计。
        </p>
      ) : null}
      {(sheet.open_differences ?? []).length ? (
        <p className="consolidation-differences">
          同口径未达差额明细 {sheet.open_differences?.length} 对
        </p>
      ) : null}
      {sheet.elimination_totals ? (
        <p className="text-button">
          已独立复核的抵消分录 {sheet.elimination_totals.approved_count} 条（
          {sheet.elimination_totals.approved} 元）；待复核 {sheet.elimination_totals.pending_count}{' '}
          条未进入试算。
        </p>
      ) : null}
    </div>
  );
}

type WorksheetProps = {
  session: Session;
  period: string;
  companyIds: string[];
  companyNames?: Record<string, string>;
};

function CurrentWorksheet({ session, period, companyIds, companyNames }: WorksheetProps) {
  const [sheet, setSheet] = useState<WorksheetSheet | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const key = companyIds.join(',');
  const [revision, setRevision] = useState(0);
  const [message, setMessage] = useState('');
  function refresh(msg: string) {
    setSheet(null);
    setLoading(true);
    setMessage(msg);
    setRevision((v) => v + 1);
  }

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    void api<WorksheetSheet>(
      `/consolidation/worksheet?period=${encodeURIComponent(period)}&company_ids=${encodeURIComponent(key)}`,
      session,
      { signal: controller.signal, force: true },
    )
      .then((data) => {
        if (controller.signal.aborted) return;
        if (data.period !== period) throw new Error('核对期间不一致，请重新读取。');
        setSheet(data);
      })
      .catch((failure: unknown) => {
        if (controller.signal.aborted) return;
        setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [period, key, session, revision]);

  return (
    <>
      {message && <p role="status">{message}</p>}
      {!loading && (
        <button className="button secondary" type="button" onClick={() => refresh('')}>
          重新核对往来
        </button>
      )}
      {!loading && !error && sheet?.reconciliation && (
        <IntercompanyActions session={session} sheet={sheet} refresh={refresh} />
      )}
      <ConsolidationWorksheetView
        sheet={sheet}
        error={error}
        loading={loading}
        companyNames={companyNames}
      />
    </>
  );
}

export default function ConsolidationWorksheetPanel(props: WorksheetProps) {
  const [open, setOpen] = useState(false);
  const { session, period, companyIds } = props;

  return (
    <details
      className="consolidation-panel"
      onToggle={(event) => setOpen((event.currentTarget as HTMLDetailsElement).open)}
    >
      <summary>内部往来核对与集团合并试算底稿（管理口径，非经审计法定合并报表）</summary>
      {open ? (
        !period ? (
          <p className="text-button">请先选择核对期间。</p>
        ) : companyIds.length ? (
          <CurrentWorksheet
            key={JSON.stringify([session.scope_key, period, companyIds])}
            {...props}
          />
        ) : (
          <p className="text-button">还没有已纳管法人，暂时无法生成合并试算底稿。</p>
        )
      ) : null}
    </details>
  );
}
