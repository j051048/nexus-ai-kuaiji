import { lazy, Suspense, useState } from 'react';
import { api } from './api';
import GroupSnapshot from './GroupSnapshot';
import { Modal } from './AppPrimitives';
import { durationLabel } from './efficiency-helpers';
import { parseGroupWorkload, ratioText, type WorkloadCompany } from './efficiency-workload';
import { boardAmount, closed } from './finance-board-data';
import { amountFor, type ComparisonRow } from './firm-comparison';
import type { Insights } from './FirmInsights';
import type { CloseMatrixRow } from './FirmCloseMatrix';
import {
  briefingData,
  measures,
  pendingForBriefing,
  pendingLabels,
  type PendingMetric,
} from './group-briefing-data';
import type { Session } from './types';
import { useScopedQuery } from './useScopedQuery';
import './group-briefing.css';

const TraceDialog = lazy(() => import('./GroupBriefingTrace'));
const RoleEfficiency = lazy(() => import('./RoleEfficiency'));
type Measure = (typeof measures)[number][0];

const traceMetric = {
  cash: 'cash_closing_cents',
  revenue: 'revenue_cents',
  expense: 'expenses_cents',
  profit: 'profit_cents',
} as const;
function closeStatus(r: CloseMatrixRow) {
  if (!r.book_id) return '未开账';
  if (typeof r.internal_locked !== 'boolean')
    return closed(r) ? '已结账' : r.overdue ? '逾期' : '未结账';
  const materials = closed(r) ? '资料已关期' : r.overdue ? '资料逾期' : '资料待关期';
  return (r.internal_locked ? '已锁期' : '未锁期') + ' · ' + materials;
}

function hasTrace(row: ComparisonRow | null) {
  return (
    !!row?.company_id &&
    !!row.report_id &&
    Number.isSafeInteger(row.report_version) &&
    (row.report_version ?? 0) > 0 &&
    ['reviewed', 'published'].includes(row.report_status)
  );
}

type Props = {
  data: Insights;
  rows: ComparisonRow[];
  session: Session;
  unavailable?: boolean;
  onInspect?: (bookId: string) => void;
  through?: string;
  onDay?: (value: string) => void;
};

export function WorkSummary({ items }: { items: WorkloadCompany[] }) {
  const submitted = items.reduce((total, item) => total + item.automation.submitted, 0);
  const automated = items.reduce((total, item) => total + item.automation.automated_handling, 0);
  function time(values: (number | null | undefined)[], divisor = 1) {
    const samples = values.filter((n): n is number => n != null);
    if (!samples.length) return '未采集';
    const seconds = samples.reduce((sum, value) => sum + value, 0) / divisor;
    return (
      (seconds > 0 && seconds < 1 ? '不足 1 秒' : durationLabel(seconds)) +
      ' · ' +
      samples.length +
      '/' +
      items.length +
      ' 家有记录'
    );
  }
  return (
    <dl className="gb-rows">
      <div>
        <dt>自动处理单据</dt>
        <dd>{ratioText(automated, submitted)}</dd>
      </div>
      <div>
        <dt>在线操作</dt>
        <dd>
          {time(
            items.map((item) => item.observed?.active_ms),
            1000,
          )}
        </dd>
      </div>
      <div>
        <dt>手动确认</dt>
        <dd>{time(items.map((item) => item.credited_seconds))}</dd>
      </div>
    </dl>
  );
}

function Workload({ session, data, onInspect }: Pick<Props, 'session' | 'data' | 'onInspect'>) {
  const query = useScopedQuery(
    async (signal) => {
      const raw = await api<unknown>(
        '/efficiency/workload?period=' + encodeURIComponent(data.period) + '&summary=true',
        session,
        { signal, force: true },
      );
      return parseGroupWorkload(
        raw,
        data.period,
        (data.close_matrix ?? []).filter((row) => row.period === data.period && row.book_id),
      );
    },
    JSON.stringify([
      session.scope_key,
      data.period,
      data.close_matrix?.map((row) => [row.company_id, row.book_id, row.period]),
    ]),
  );
  if (query.loading) return <p role="status">正在读取工时…</p>;
  if (query.error || !query.data) return <p>工时范围不完整或未获授权，暂不汇总。</p>;
  return query.data.items.length ? (
    <>
      <p>
        授权范围 {query.data.totals.companies} 家 · 已采集工时 {query.data.totals.measured_books}/
        {query.data.totals.books} 套，未采集不计为零。
      </p>
      <WorkSummary items={query.data.items} />
      {onInspect && (
        <Suspense fallback={<p role="status">正在读取岗位汇总…</p>}>
          <RoleEfficiency page={query.data} />
        </Suspense>
      )}
    </>
  ) : (
    <p>本期暂无正式账套。</p>
  );
}

export default function GroupBriefing({
  data,
  rows,
  unavailable,
  onInspect,
  session,
  through,
  onDay,
}: Props) {
  const { financial, kpis, period } = data;
  const { lines, total } = briefingData(data, unavailable ? [] : rows);
  const [trace, setTrace] = useState<{ metric: Measure; book?: string } | null>(null);
  const [pending, show] = useState<PendingMetric | null>(null);
  const records = pending && pendingForBriefing(data, pending);
  const books = pendingForBriefing(data, 'books');
  const locks = books?.every((r) => typeof r.internal_locked === 'boolean')
    ? books.filter((r) => r.internal_locked).length
    : null;
  const reports = lines.flatMap(({ report }) => (report ? [report] : []));
  function drill(key: PendingMetric, text: string) {
    return onInspect && kpis[key] > 0 ? (
      <button
        type="button"
        className="gb-link"
        aria-label={'按单位查看' + pendingLabels[key] + ' ' + text}
        onClick={() => show(key)}
      >
        {text}
      </button>
    ) : (
      text
    );
  }
  return (
    <section className="group-briefing" aria-label="集团汇报数据">
      <header>
        <h2>{period} 集团财务简报</h2>
        <span>
          数据日期 {data.generated_on} · 授权范围内 {kpis.companies} 家 · 单位 元
        </span>
      </header>
      {onInspect && (
        <GroupSnapshot
          key={JSON.stringify([session.scope_key, period])}
          period={period}
          session={session}
          through={through}
          onDay={onDay}
          canTrace={(company, report, metric = 'cash') =>
            reports.some(
              (r) =>
                hasTrace(r) &&
                r.company_id === company &&
                r.book_id === report.book_id &&
                r.report_id === report.report_id &&
                r.report_version === report.version &&
                r.report_status === 'published' &&
                amountFor(r, 'cash_closing_cents') === report.amounts.cash_cents &&
                amountFor(r, traceMetric[metric]) ===
                  (metric === 'expense'
                    ? report.amounts.revenue_cents - report.amounts.profit_cents
                    : report.amounts[
                        metric === 'cash'
                          ? 'cash_cents'
                          : metric === 'revenue'
                            ? 'revenue_cents'
                            : 'profit_cents'
                      ]),
            )
          }
          onReport={(book, metric = 'cash') => setTrace({ metric: traceMetric[metric], book })}
        />
      )}
      <div className="gb-finance">
        <h3>内部复核报表 · 含尚未完成 T+ 核对的版本</h3>
        <dl>
          {measures.map(([key, label]) => {
            const amount = total(key);
            return (
              <div key={key}>
                <dt>{label}</dt>
                <dd className={amount != null && amount < 0 ? 'gb-loss' : ''}>
                  {onInspect && amount != null && reports.length > 0 && reports.every(hasTrace) ? (
                    <button
                      type="button"
                      className="gb-link"
                      aria-label={'按单位核对' + label + ' ' + boardAmount(amount)}
                      onClick={() => setTrace({ metric: key })}
                    >
                      {boardAmount(amount)}
                    </button>
                  ) : (
                    boardAmount(amount)
                  )}
                </dd>
              </div>
            );
          })}
        </dl>
        <p>
          {financial.mixed_standards
            ? '会计准则不同，按账套分列。'
            : !financial.known_books
              ? '本期暂无已复核报表。'
              : financial.complete
                ? '已复核报表汇总。'
                : '仅汇总已复核部分，缺报不按零计。'}
          期末现金取自报表，未抵销内部往来。缺数或汇总与明细不符显示“—”。
        </p>
      </div>
      <div className="gb-operations">
        <section>
          <h3>结账进度</h3>
          {kpis.books ? (
            <>
              <strong>
                {drill(
                  'books',
                  locks === null
                    ? kpis.closed + ' / ' + kpis.books + ' 套已结账'
                    : '正式账已锁期 ' + locks + ' 套',
                )}
              </strong>
              <progress
                aria-label={locks === null ? '已结账账套' : '正式账已锁期'}
                value={locks ?? kpis.closed}
                max={kpis.books}
              />
              <p>
                {locks !== null && '资料关期 ' + kpis.closed + ' / ' + kpis.books + ' 套 · '}
                报表已复核 {financial.known_books} 套 · 逾期 {kpis.overdue} 套
              </p>
            </>
          ) : (
            <p>暂无已开账账套</p>
          )}
        </section>
        <section>
          <h3>风险与待办</h3>
          <dl className="gb-rows">
            {(['review_pending', 'materials_pending', 'exceptions'] as const).map((key) => (
              <div key={key}>
                <dt>{pendingLabels[key]}</dt>
                <dd className={kpis[key] ? 'gb-warning' : ''}>
                  {drill(key, kpis[key] + (key === 'review_pending' ? ' 张' : ' 项'))}
                </dd>
              </div>
            ))}
            {kpis.notification_unknown != null && (
              <div>
                <dt>通知结果待核对（全部期间）</dt>
                <dd className={kpis.notification_unknown ? 'gb-warning' : ''}>
                  {kpis.notification_unknown} 项
                </dd>
              </div>
            )}
          </dl>
        </section>
        <section>
          <h3>单据与工时</h3>
          <Workload data={data} session={session} onInspect={onInspect} />
          <p>以提交单据为分母。两种计时可能重叠，不相加。</p>
        </section>
      </div>
      <section>
        <h3>各单位账套明细</h3>
        {unavailable && <p role="status">账套明细读取失败，请刷新。汇总金额暂不显示。</p>}
        {!lines.length ? (
          <p>本期暂无可核对的账套。</p>
        ) : (
          <div className="gb-scroll" tabIndex={0} role="region" aria-label="按单位和账套核对报表">
            <table>
              <thead>
                <tr>
                  <th>单位 / 账套</th>
                  {measures.map(([key, label]) => (
                    <th key={key}>{label}</th>
                  ))}
                  <th>结账状态</th>
                  {onInspect && <th>报表</th>}
                </tr>
              </thead>
              <tbody>
                {lines.map(({ record: r, report }) => (
                  <tr key={r.row_key}>
                    <th scope="row">
                      {r.company_name}
                      {r.book_name && r.book_name !== r.company_name && (
                        <small>{r.book_name}</small>
                      )}
                    </th>
                    {measures.map(([key, label]) => {
                      const amount = report ? amountFor(report, key) : null;
                      return (
                        <td key={key} className={amount != null && amount < 0 ? 'gb-loss' : ''}>
                          {onInspect && report && hasTrace(report) && amount != null ? (
                            <button
                              type="button"
                              className="gb-link"
                              aria-label={
                                '查看' +
                                label +
                                '明细 ' +
                                r.company_name +
                                ' ' +
                                boardAmount(amount)
                              }
                              onClick={() => setTrace({ metric: key, book: report.book_id })}
                            >
                              {boardAmount(amount)}
                            </button>
                          ) : (
                            boardAmount(amount)
                          )}
                        </td>
                      );
                    })}
                    <td>{closeStatus(r)}</td>
                    {onInspect && (
                      <td>
                        {report ? (
                          <button
                            type="button"
                            aria-label={r.company_name + ' ' + (r.book_name ?? '') + ' 查看依据'}
                            onClick={() => onInspect(report.book_id)}
                          >
                            查看依据
                          </button>
                        ) : !r.book_id ? (
                          '未开账'
                        ) : r.has_report ? (
                          '待核对'
                        ) : (
                          '未复核'
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {onInspect && pending && (
        <Modal
          title={pendingLabels[pending]}
          subtitle={period + ' · 当前环节及经办人'}
          onClose={() => show(null)}
        >
          <div className="gb-trace">
            {!records ? (
              <p role="alert">账套明细与汇总不一致，请刷新数据看板。</p>
            ) : (
              records.map((r) => (
                <div key={r.row_key} className="gb-source">
                  <button
                    type="button"
                    onClick={() => {
                      show(null);
                      onInspect(r.book_id!);
                    }}
                  >
                    <span>
                      {r.company_name}
                      {r.book_name && r.book_name !== r.company_name ? ' · ' + r.book_name : ''}
                      <small>
                        {r.stage_label} · {r.owner_name}{' '}
                        {r.due_on && ' · ' + r.due_on + (r.overdue ? ' 已逾期' : '')}
                      </small>
                      {r.top_blocker && <small>{r.top_blocker}</small>}
                    </span>
                    <span>
                      {pending === 'books'
                        ? closeStatus(r)
                        : pending === 'exceptions'
                          ? r.open_cases + ' 项'
                          : pending === 'materials_pending'
                            ? r.materials_pending + ' 项'
                            : r.review_pending + ' 张'}
                      <small>查看账套</small>
                    </span>
                  </button>
                </div>
              ))
            )}
          </div>
        </Modal>
      )}
      {onInspect && trace && (
        <Suspense fallback={<p role="status">正在打开报表明细…</p>}>
          <TraceDialog
            session={session}
            period={period}
            metric={trace.metric}
            selected={trace.book}
            rows={reports.filter((r) => hasTrace(r) && amountFor(r, trace.metric) != null)}
            onClose={() => setTrace(null)}
          />
        </Suspense>
      )}
    </section>
  );
}
