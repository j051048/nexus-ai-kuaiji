import { lazy, useState, Suspense } from 'react';

import { api } from './api';
import type { Insights } from './FirmInsights';
import type { ComparisonRow } from './firm-comparison';

import { FinanceBoard, emptyBoard, type BoardSelection } from './FinanceBoard';
import { readProgress } from './read-progress';
import './firm-insights.css';
import { useScopedQuery } from './useScopedQuery';
import { lastBoard, rememberBoard, useBoardPeriod, type BoardProps } from './board-session';
const ManagementBoard = lazy(() => import('./FirmInsights'));
const GroupBriefing = lazy(() => import('./GroupBriefing'));
type SupervisorProgress = Pick<Insights, 'period' | 'generated_on' | 'close_matrix'> & {
  can_brief?: boolean;
};
export default function BoardRoute(props: BoardProps) {
  return props.restricted ? (
    <ReviewProgress
      key={JSON.stringify([props.session.scope_key, props.initialCompanyId, props.initialPeriod])}
      {...props}
    />
  ) : (
    <Suspense fallback={<p role="status">正在读取数据看板…</p>}>
      <ManagementBoard key={props.session.scope_key} {...props} />
    </Suspense>
  );
}
function ReviewProgress({
  session,
  initialPeriod,
  initialCompanyId,
  onCompanyChange,
  onPeriodChange,
  onOpenBook,
}: BoardProps) {
  const scope = 'review-progress:' + session.scope_key;
  const { period, setPeriod, entry } = useBoardPeriod(scope, initialPeriod);
  const [briefing, showBriefing] = useState(false);
  const [selection, select] = useState<BoardSelection>(
    lastBoard?.scope === scope &&
      lastBoard.period === period &&
      (!initialCompanyId || lastBoard.selection.company === initialCompanyId)
      ? lastBoard.selection
      : { ...emptyBoard, company: initialCompanyId || '' },
  );
  const result = useScopedQuery(
    (outer) =>
      readProgress(period, outer, async (signal) => {
        let month = period;
        if (!month) {
          const work = await api<{
            books: { period: string; permissions?: { review: boolean } }[];
          }>('/workbench?limit=100&offset=0&choices_only=true', session, { signal, force: true });
          month =
            work.books
              .filter((b) => b.permissions?.review)
              .map((x) => x.period)
              .sort()
              .at(-1) ||
            work.books
              .map((x) => x.period)
              .sort()
              .at(-1) ||
            new Date().toISOString().slice(0, 7);
        }
        const progress = await api<SupervisorProgress | (Insights & { rows: ComparisonRow[] })>(
          '/firm/observability/review-progress?period=' +
            encodeURIComponent(month) +
            (briefing ? '&briefing=true' : ''),
          session,
          { signal, force: true },
        );
        if (progress?.period !== month) throw new Error('进度的期间与当前选择不一致，请刷新');
        return progress;
      }),
    scope + ':' + period + ':' + briefing,
  );
  const data = result.data && (!period || result.data.period === period) ? result.data : null;
  const current = period || data?.period || '';
  return (
    <main className="firm-insights" aria-label="数据看板">
      <header className="firm-insights-head">
        <div>
          <h1>数据看板</h1>
          <p>仅显示有审核权限的账套</p>
        </div>
        <div className="firm-insights-controls">
          {(briefing || (data && 'can_brief' in data && data.can_brief && !selection.company)) && (
            <button type="button" onClick={() => showBriefing(!briefing)}>
              {briefing ? '返回分管进度' : '集团汇报'}
            </button>
          )}
          <input
            type="month"
            aria-label="会计期间"
            value={current}
            onChange={(e) => {
              if (e.target.value) {
                showBriefing(false);
                setPeriod(e.target.value);
                select((old) => ({ ...old, row: '' }));
                onPeriodChange?.(e.target.value);
              }
            }}
          />
          <button onClick={result.reload} disabled={result.loading}>
            刷新
          </button>
        </div>
      </header>
      {result.error && <p role="alert">{result.error}</p>}
      {result.loading && (
        <p role="status">{briefing ? '正在读取集团汇报…' : '正在读取结账进度…'}</p>
      )}
      {briefing && data && 'rows' in data && (
        <Suspense fallback={<p role="status">正在读取集团汇报…</p>}>
          <GroupBriefing data={data} rows={data.rows} session={session} onInspect={onOpenBook} />
        </Suspense>
      )}
      {!briefing && data && !('rows' in data) && (
        <FinanceBoard
          key={current}
          data={{ ...data, trends: [] }}
          money={false}
          selection={selection}
          change={(next) => {
            if (selection.company !== next.company) onCompanyChange?.(next.company);
            select(next);
            rememberBoard({ entry, scope, period: current, selection: next, money: false });
          }}
          onDetail={() => {}}
        />
      )}
    </main>
  );
}
