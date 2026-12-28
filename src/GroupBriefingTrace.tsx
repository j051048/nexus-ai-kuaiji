import { useState } from 'react';
import { api } from './api';
import { Modal } from './AppPrimitives';
import { Entries } from './VoucherRegister';
import { amountFor, type ComparisonRow } from './firm-comparison';
import { boardAmount } from './finance-board-data';
import { measures } from './group-briefing-data';
import type { Session } from './types';
import { useScopedQuery } from './useScopedQuery';

type Metric = (typeof measures)[number][0];
type Dimension = 'account' | 'project' | 'original';
type Props = {
  metric: Metric;
  period: string;
  rows: ComparisonRow[];
  selected?: string;
  session: Session;
  onClose: () => void;
};
type Result = {
  company_id: string;
  book_id: string;
  period: string;
  report_id: string;
  version: number;
  metric: Metric;
  opening_cents: number;
  total_cents: number;
  count: number;
  group_by: Dimension;
  can_group_original: boolean;
  group_key: string;
  groups: { key: string; label: string; count: number; amount_cents: number }[];
  offset: number;
  lines: {
    group_key: string;
    voucher_id: string;
    voucher_type: string;
    voucher_no: number;
    voucher_date: string;
    line_no: number;
    description: string;
    code_snapshot: string;
    name_snapshot: string;
    amount_cents: number;
  }[];
};

function Detail({
  session,
  period,
  metric,
  row,
}: Pick<Props, 'session' | 'period' | 'metric'> & { row: ComparisonRow }) {
  const [offset, page] = useState(0);
  const [entry, select] = useState('');
  const [by, setBy] = useState<Dimension>('account');
  const [group, setGroup] = useState('');
  function change(dimension: Dimension, key = '') {
    select('');
    page(0);
    setBy(dimension);
    setGroup(key);
  }
  const params = new URLSearchParams({
    company_id: row.company_id!,
    book_id: row.book_id,
    period,
    report_id: row.report_id!,
    version: String(row.report_version),
    metric,
    group_by: by,
    group_key: group,
    offset: String(offset),
  });
  const { data, error, loading, reload } = useScopedQuery(async (signal) => {
    const result = await api<Result>('/reports/briefing?' + params, session, {
      signal,
      force: true,
    });
    const groups = new Map(result.groups?.map((g) => [g.key, g]));
    const lineCount = result.groups?.reduce((n, g) => n + g.count, 0);
    if (
      !Array.isArray(result.groups) ||
      result.group_by !== by ||
      result.group_key !== group ||
      groups.size !== result.groups.length ||
      result.groups.some(
        (g) =>
          !g.key ||
          !g.label ||
          !Number.isSafeInteger(g.count) ||
          g.count < 1 ||
          !Number.isSafeInteger(g.amount_cents),
      ) ||
      result.groups.reduce((n, g) => n + g.amount_cents, result.opening_cents) !==
        result.total_cents ||
      (group ? groups.get(group)?.count : lineCount) !== result.count ||
      result.company_id !== row.company_id ||
      result.book_id !== row.book_id ||
      result.report_id !== row.report_id ||
      result.version !== row.report_version ||
      result.period !== period ||
      result.metric !== metric ||
      result.offset !== offset ||
      result.total_cents !== amountFor(row, metric) ||
      !Array.isArray(result.lines) ||
      result.lines.length !== Math.min(30, Math.max(0, result.count - offset)) ||
      result.lines.some(
        (line) =>
          !groups.has(line.group_key) ||
          (group && line.group_key !== group) ||
          !line.voucher_id ||
          !line.voucher_date.startsWith(period + '-') ||
          !Number.isSafeInteger(line.amount_cents),
      )
    )
      throw new Error('报表金额或账套已变化，请关闭后刷新数据看板。');
    return result;
  }, params.toString());
  if (error)
    return (
      <p role="alert">
        {error}{' '}
        <button type="button" onClick={reload}>
          重试
        </button>
      </p>
    );
  if (
    loading ||
    !data ||
    data.offset !== offset ||
    data.group_by !== by ||
    data.group_key !== group
  )
    return <p role="status">正在核对已复核报表与正式分录…</p>;
  const current = data.groups.find((g) => g.key === group);
  const label = by === 'account' ? '科目' : by === 'project' ? '项目' : '原表分组';
  return (
    <>
      <p>
        报表第 {data.version} 版 · {data.count} 条分录
      </p>
      <strong>
        {metric === 'cash_closing_cents' && '期初 ' + boardAmount(data.opening_cents) + ' · '}
        报表金额 {boardAmount(data.total_cents)} 元
      </strong>
      {metric === 'profit_cents' && <p>按收入减去成本费用列示每笔对利润的影响。</p>}
      {data.count > 0 && (
        <>
          <div className="gb-options">
            <label>
              汇总方式
              <select value={by} onChange={(e) => change(e.target.value as Dimension)}>
                <option value="account">按科目</option>
                <option value="project">按项目</option>
                {data.can_group_original && <option value="original">按原表分组</option>}
              </select>
            </label>
            <label>
              筛选明细分组
              <select value={group} onChange={(e) => change(by, e.target.value)}>
                <option value="">全部{label}</option>
                {data.groups.map((g) => (
                  <option key={g.key} value={g.key}>
                    {g.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {by === 'project' && <small>仅按分录中填写的辅助项目归集，未填的不从摘要推断。</small>}
          {by === 'original' && (
            <small>按已确认原表的制单分组核对本期发生额。未由原表直接制单的分录另列。</small>
          )}
          {current ? (
            <p>
              所选{label} · {current.label} · 本期发生额{' '}
              <b>{boardAmount(current.amount_cents)} 元</b>
            </p>
          ) : (
            <div className="gb-breakdown" role="group" aria-label={'本期发生额按' + label + '汇总'}>
              {data.groups.map((g) => (
                <button type="button" key={g.key} onClick={() => change(by, g.key)}>
                  <span>
                    {g.label} · {g.count} 条
                  </span>
                  <b>{boardAmount(g.amount_cents)}</b>
                </button>
              ))}
            </div>
          )}
        </>
      )}
      {!data.count && <p>本期没有相关发生额。</p>}
      {data.lines.map((line) => {
        const id = line.voucher_id + ':' + line.line_no;
        return (
          <div className="gb-source" key={id}>
            <button
              type="button"
              aria-expanded={entry === id}
              onClick={() => select(entry === id ? '' : id)}
            >
              <span>
                {line.voucher_date} · {line.voucher_type}-{line.voucher_no} · 第 {line.line_no} 行
                <small>
                  {line.code_snapshot} {line.name_snapshot} · {line.description}
                </small>
              </span>
              <span>
                {boardAmount(line.amount_cents)}
                <small>{entry === id ? '收起凭证' : '查看凭证'}</small>
              </span>
            </button>
            {entry === id && (
              <Entries
                key={id}
                session={session}
                book={{ id: row.book_id, company_id: row.company_id!, period }}
                id={line.voucher_id}
              />
            )}
          </div>
        );
      })}
      {data.count > 30 && (
        <div className="gb-pages">
          <button
            type="button"
            disabled={!offset}
            onClick={() => {
              select('');
              page(offset - 30);
            }}
          >
            上一页
          </button>
          {offset / 30 + 1} / {Math.ceil(data.count / 30)}
          <button
            type="button"
            disabled={offset + 30 >= data.count}
            onClick={() => {
              select('');
              page(offset + 30);
            }}
          >
            下一页
          </button>
        </div>
      )}
    </>
  );
}

export default function GroupBriefingTrace({
  session,
  period,
  metric,
  rows,
  selected,
  onClose,
}: Props) {
  const [book, choose] = useState(selected ?? (rows.length === 1 ? rows[0].book_id : ''));
  const row = rows.find((r) => r.book_id === book);
  const label = measures.find(([key]) => key === metric)![1];
  return (
    <Modal title={label + '明细'} subtitle={period + ' · 已复核报表'} onClose={onClose}>
      <div className="gb-trace">
        <label>
          单位及账套
          <select value={book} onChange={(e) => choose(e.target.value)}>
            <option value="" disabled>
              请选择单位及账套
            </option>
            {rows.map((r) => (
              <option key={r.book_id} value={r.book_id}>
                {r.company_name}
                {r.book_name && r.book_name !== r.company_name ? ' · ' + r.book_name : ''} ·{' '}
                {boardAmount(amountFor(r, metric))}
              </option>
            ))}
          </select>
        </label>
        {row && (
          <Detail
            key={JSON.stringify([
              session.scope_key,
              period,
              metric,
              row.book_id,
              row.report_id,
              row.report_version,
            ])}
            row={row}
            period={period}
            session={session}
            metric={metric}
          />
        )}
      </div>
    </Modal>
  );
}
