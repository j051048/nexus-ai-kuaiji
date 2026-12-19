import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { workspaceRouteUrl, emptyWorkspaceRoute } from './workspace-route';
import type { Insights } from './FirmInsights';
import type { CloseMatrixRow } from './FirmCloseMatrix';
import {
  boardAmount,
  boardTrends,
  selectBooks,
  closed,
  type BoardFilter,
} from './finance-board-data';
import './finance-board.css';

const measures = [
  ['收入', 'revenue_cents'],
  ['成本费用', 'expenses_cents'],
  ['利润', 'profit_cents'],
  ['期末现金', 'cash_closing_cents'],
] as const;
export type BoardSelection = { company: string; row: string; filter: BoardFilter };
export const emptyBoard: BoardSelection = { company: '', row: '', filter: 'all' };
export function FinanceBoard({
  data,
  money,
  selection,
  change,
  onDetail,
}: {
  data: Pick<Insights, 'period' | 'generated_on' | 'close_matrix' | 'trends'> & {
    financial?: Insights['financial'];
  };
  money: boolean;
  selection: BoardSelection;
  change: (s: BoardSelection) => void;
  onDetail: (book: string) => void;
}) {
  const { company, row, filter } = selection;
  const go = useNavigate();
  const [focus, select] = useState(row);
  const all = selectBooks(data, company, 'all');
  const rows = selectBooks(data, company, filter);
  const units = new Map((data.close_matrix ?? []).map((r) => [r.company_id, r.company_name]));
  const names = new Map<string, number>();
  for (const name of units.values()) names.set(name, (names.get(name) ?? 0) + 1);
  const valid = !company || units.has(company);
  const n = all.filter((r) => r.book_id).length;
  const reports = (data.financial?.included_companies ?? []).filter(
    (r) => !company || r.company_id === company,
  );
  const count = money ? reports.length : all.filter((r) => r.has_report).length;
  const mixed = company
    ? new Set(reports.map((r) => r.standard_kind)).size > 1
    : data.financial?.mixed_standards;
  const selected = rows.find((r) => r.row_key === focus);
  const trends = company ? [] : boardTrends(data.trends, money);
  useEffect(() => {
    if (row) document.getElementById('board-' + row)?.focus();
  }, [row]);
  const totals: [BoardFilter, string, number, string][] = [
    ['drafts', '未审核草稿', all.reduce((total, r) => total + (r.review_pending ?? 0), 0), '张'],
    [
      'materials',
      '资料待验收',
      all.reduce((total, r) => total + (r.materials_pending ?? 0), 0),
      '项',
    ],
    ['closed', '已结账', all.filter(closed).length, ' / ' + n + ' 套'],
    ['reported', '报表已复核', count, ' / ' + n + ' 套'],
  ];
  function open(r: CloseMatrixRow, target: 'accounting' | 'materials' | 'closing') {
    if (!r.book_id) return;
    const url = workspaceRouteUrl({
      ...emptyWorkspaceRoute,
      view: target,
      companyId: r.company_id,
      bookId: r.book_id,
      period: r.period,
      filter: target === 'accounting' ? 'pending' : 'all',
    });
    change({ ...selection, row: r.row_key });
    void go(url + '&from=insights');
  }
  function action(r: CloseMatrixRow) {
    if (!r.book_id) return <span>未开账</span>;
    const drafts = !!r.review_pending,
      materials = !!r.materials_pending;
    const [target, label]: ['' | 'accounting' | 'materials' | 'closing', string] =
      money && r.has_report
        ? ['', '查看报表']
        : materials && (filter === 'materials' || !drafts)
          ? ['materials', '验收资料']
          : drafts
            ? ['accounting', '核对草稿']
            : closed(r) && data.financial
              ? ['', '查看明细']
              : ['closing', '检查结账'];
    return (
      <button onClick={() => (target ? open(r, target) : onDetail(r.book_id!))}>{label}</button>
    );
  }
  return (
    <section className="finance-board" aria-label={money ? '财务汇总清单' : '结账进度清单'}>
      <div className="fb-range">
        <select
          aria-label="筛选单位"
          value={company}
          onChange={(e) => {
            select('');
            change({ ...emptyBoard, company: e.target.value });
          }}
        >
          <option value="">全部授权单位（{units.size} 家）</option>
          {!valid && <option value={company}>请重新选择单位</option>}
          {Array.from(units, ([id, name]) => (
            <option key={id} value={id}>
              {names.get(name) === 1 ? name : name + '（单位编号 ' + id + '）'}
            </option>
          ))}
        </select>
        <span>
          {valid && money ? '已纳入 ' + count + ' / ' + n + ' 套账 · 元 · 未抵销' : '按账套统计'}
          　更新于 {data.generated_on}
        </span>
      </div>
      {!valid ? (
        <p role="status">本期无该单位数据，请重新选择单位。</p>
      ) : (
        <>
          {!money ? (
            <div className="fb-metrics">
              {totals.map(([id, name, value, unit]) => (
                <button
                  key={id}
                  aria-pressed={filter === id}
                  onClick={() =>
                    change({ ...selection, filter: filter === id ? 'all' : id, row: '' })
                  }
                >
                  <span>{name}</span>
                  <b>
                    {value}
                    <small>{unit}</small>
                  </b>
                </button>
              ))}
            </div>
          ) : !count ? (
            <p className="fb-note">
              本期暂无已复核报表。
              <button onClick={() => change({ ...selection, filter: 'unreported' })}>
                查看原因
              </button>
            </p>
          ) : mixed ? (
            <p className="fb-note">各账套会计准则不同，按账套分列，未合计。</p>
          ) : (
            <div className="fb-metrics">
              {measures.map(([label, key]) => (
                <div key={key}>
                  {label}
                  <b>
                    {boardAmount(
                      company
                        ? reports.reduce<number | null>(
                            (v, r) => (v == null || r[key] == null ? null : v + r[key]),
                            0,
                          )
                        : data.financial?.[key],
                    )}
                  </b>
                </div>
              ))}
            </div>
          )}
          <div className="fb-sheet">
            <div className="fb-line">
              <strong>{money ? '各单位财务数据' : '各单位进度'}</strong>
              <span>
                {all.length - n > 0 && '未开账 ' + (all.length - n) + ' 家　'}
                {!money && all.some((r) => r.has_risk) && (
                  <button onClick={() => change({ ...selection, filter: 'risk' })}>
                    有异常或逾期 {all.filter((r) => r.has_risk).length} 套
                  </button>
                )}
                {filter !== 'all' && (
                  <button onClick={() => change({ ...selection, filter: 'all' })}>清除筛选</button>
                )}
              </span>
            </div>
            <table>
              <thead>
                <tr>
                  {[
                    '单位 / 账套',
                    ...(money ? measures.map((x) => x[0]) : ['未审草稿', '待验收', '结账', '报表']),
                    '负责人',
                    '操作',
                  ].map((h) => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const f = reports.find((x) => x.book_id === r.book_id);
                  return (
                    <tr key={r.row_key} className={selected === r ? 'fb-selected' : ''}>
                      <td>
                        <button
                          id={'board-' + r.row_key}
                          aria-expanded={r === selected}
                          onClick={() => {
                            const next = selected === r ? '' : r.row_key;
                            select(next);
                            change({ ...selection, row: next });
                          }}
                        >
                          {r.company_name}
                          {r.book_name && r.book_name !== r.company_name && (
                            <small> · {r.book_name}</small>
                          )}
                        </button>
                      </td>
                      {money ? (
                        measures.map(([label, key]) => (
                          <td data-label={label} key={key}>
                            {boardAmount(f?.[key])}
                          </td>
                        ))
                      ) : (
                        <>
                          <td data-label="未审草稿">
                            {r.review_pending != null ? r.review_pending + ' 张' : '—'}
                          </td>
                          <td data-label="待验收">
                            {r.materials_pending != null ? r.materials_pending + ' 项' : '—'}
                          </td>
                          <td
                            data-label="结账"
                            className={closed(r) ? 'fb-done' : r.overdue ? 'fb-late' : ''}
                          >
                            {!r.book_id
                              ? '未开账'
                              : closed(r)
                                ? '已结账'
                                : r.overdue
                                  ? '逾期'
                                  : '未结账'}
                          </td>
                          <td data-label="报表" className={r.has_report ? 'fb-done' : ''}>
                            {f ? '已复核' : r.steps.report.label}
                          </td>
                        </>
                      )}
                      <td data-label="负责人">{r.owner_name || '待安排'}</td>
                      <td>{action(r)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {!rows.length && (
              <p role="status">
                {filter === 'all' ? '本期暂无可查看的单位。' : '当前筛选下没有账套。'}
              </p>
            )}
            {selected && (
              <div className="fb-detail">
                <strong>
                  {selected.company_name} · {selected.book_name || '未开账'}
                </strong>
                　{selected.owner_name || '待安排'}　{selected.top_blocker || selected.stage_label}
                <div>
                  {Object.values(selected.steps).map((s, i) => (
                    <span key={i}>{s.label}</span>
                  ))}
                </div>
                {selected.book_id && data.financial && (
                  <button onClick={() => onDetail(selected.book_id!)}>查看单位明细</button>
                )}
              </div>
            )}
          </div>
          {trends.length > 0 && (
            <section className="fb-history">
              <strong>{money ? '收入与利润（元）' : '报表已复核 / 当月账套'} · 有数据的月份</strong>
              <div>
                {trends.map((t) => (
                  <div key={t.period}>
                    <small>{t.period}</small>
                    {money ? (
                      <span>
                        {boardAmount(t.revenue_cents)} / {boardAmount(t.profit_cents)}
                      </span>
                    ) : (
                      <>
                        <progress value={t.reviewed_reports} max={t.books} />
                        {t.reviewed_reports} / {t.books}
                      </>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </section>
  );
}
