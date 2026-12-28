import { lazy, Suspense, useState } from 'react';
import { api } from './api';
import type { Session } from './types';
import { useScopedQuery } from './useScopedQuery';
import { durationLabel } from './efficiency-helpers';
import {
  laborCostCents,
  parseWorkload,
  ratioText,
  roleKeys,
  roles,
  type WorkloadCompany,
} from './efficiency-workload';
import './efficiency-workload.css';
import { observedTime } from './ObservedWork';

const RoleEfficiency = lazy(() => import('./RoleEfficiency'));

type Props = { session: Session; company: string; period: string };

function Unit({ item }: { item: WorkloadCompany }) {
  const [bookId, setBookId] = useState('');
  const [hourly, setHourly] = useState('');
  const [source, setSource] = useState('');
  const row = item.books.find((b) => b.book_id === bookId) ?? item;
  const a = row.automation;
  const cost = laborCostCents(row.credited_seconds, hourly, source);
  return (
    <article className="workload-unit" aria-label={item.company_name}>
      <header>
        <h3>{item.company_name}</h3>
        <select
          aria-label={item.company_name + '工作量账套'}
          value={bookId}
          onChange={(e) => setBookId(e.target.value)}
        >
          <option value="">本单位合计 · {item.books.length} 套</option>
          {item.books.map((b) => (
            <option key={b.book_id} value={b.book_id}>
              {b.name} · {b.book_id.slice(-6)}
            </option>
          ))}
        </select>
      </header>
      <dl>
        {roleKeys.map((key) => (
          <div key={key}>
            <dt>{roles[key][0]}</dt>
            <dd>
              {roles[key][1]} <strong>{row.roles[key].volume}</strong>
            </dd>
            <dd>
              {roles[key][2]} {row.roles[key].pending}
            </dd>
          </div>
        ))}
      </dl>
      <dl>
        <div>
          <dt>自动处理率</dt>
          <dd>{ratioText(a.automated_handling, a.submitted)}</dd>
        </div>
        <div>
          <dt>首次通过率</dt>
          <dd>{ratioText(a.first_pass, a.submitted)}</dd>
        </div>
        <div>
          <dt>人工修改率</dt>
          <dd>{ratioText(a.manual_change, a.submitted)}</dd>
        </div>
        <div>
          <dt>返工信号</dt>
          <dd>曾驳回 {a.rejection} 张</dd>
        </div>
        <div>
          <dt>当前积压</dt>
          <dd>
            待办 {row.pending} 项 · 超时 {row.overdue} 项
          </dd>
        </div>
      </dl>
      {item.observed && (
        <p className="workload-observed">
          本单位自动记录 {observedTime(item.observed.active_ms)} · 系统等待{' '}
          {observedTime(item.observed.wait_ms)} · 线下补记{' '}
          {item.observed.offline_minutes === null
            ? '未补记'
            : item.observed.offline_minutes + ' 分钟'}
          （单列，不计入成本）
        </p>
      )}
      <div className="workload-cost">
        <div>
          手动计时（已确认）
          <br />
          <strong>
            {row.credited_seconds
              ? durationLabel(row.credited_seconds) + ' · ' + row.session_count + ' 次计时'
              : '未采集'}
          </strong>
        </div>
        <label>
          时薪（元/小时）
          <input
            inputMode="decimal"
            placeholder="待填写"
            value={hourly}
            maxLength={12}
            onChange={(e) => setHourly(e.target.value)}
          />
        </label>
        <label>
          费率来源
          <input
            placeholder="如核准表编号"
            maxLength={100}
            value={source}
            onChange={(e) => setSource(e.target.value)}
          />
        </label>
        <div>
          预计人工成本
          <br />
          <output>
            {cost !== null
              ? '¥' + (cost / 100).toFixed(2)
              : !row.credited_seconds
                ? '未采集工时'
                : !source.trim()
                  ? '缺费率依据'
                  : '请填有效时薪'}
          </output>
        </div>
      </div>
    </article>
  );
}

function WorkloadPage({
  session,
  company,
  period,
  offset,
  move,
}: Props & { offset: number; move: (v: number) => void }) {
  const params = new URLSearchParams({ period, limit: '5', offset: String(offset) });
  if (company) params.set('company_id', company);
  const { data, loading, error, reload } = useScopedQuery(
    async (signal) => {
      const response = await api<unknown>('/efficiency/workload?' + params, session, {
        signal,
        force: true,
      });
      return parseWorkload(response, period, company, offset);
    },
    JSON.stringify([session.scope_key, params.toString()]),
  );
  if (loading) return <p role="status">正在读取五岗工作量…</p>;
  if (error || !data)
    return (
      <p role="alert">
        {error || '工作量不可用'} <button onClick={reload}>重试</button>
      </p>
    );
  const page = data.pagination;
  return (
    <section className="workload-report" aria-label="五岗工作量">
      <p>
        {period} · {page.total}{' '}
        家有正式账套的单位。按业务环节统计，同一事项可涉及多个岗位，各岗数量不相加。
      </p>
      {!data.items.length && <p>本期没有可统计的正式账套。</p>}
      {data.items.length > 0 && (
        <>
          <Suspense fallback={<p role="status">正在读取岗位汇总…</p>}>
            <RoleEfficiency page={data} />
          </Suspense>
          <details>
            <summary>
              统计口径与来源 · 更新于 {new Date(data.items[0].as_of).toLocaleString('zh-CN')}
            </summary>
            <p>
              按账套会计期间归集，含后续办理。核算取凭证草稿，出纳取付款台账，税务和档案分别取各账套最新税务底稿和冻结月包。财务主管按提交单据计数。
            </p>
            <p>
              三项比率共用已提交单据数，按单据去重，保留待审、异常、驳回和手工单。自动处理指付款、计提或欠费台账生成且无修改、异常、撤回和驳回的单据。首次通过指已批准且无上述记录。人工修改只统计系统生成后有修改记录的单据。
            </p>
            <p>
              曾驳回按单据去重，未采集实际返工时长。积压统计未解决异常、待审批单据及待审核或待记账凭证申请，超时仅计逾期未解决异常。
            </p>
            <p>{data.notice}</p>
          </details>
          <p>
            人工成本仅按已确认秒数 × 本单位时薪 ÷ 3600
            试算。时薪和来源仅本页使用，未采集的工时及节省额不推算。
          </p>
          {data.items.map((item) => (
            <Unit item={item} key={item.company_id} />
          ))}
        </>
      )}
      {(offset > 0 || page.has_more) && (
        <footer>
          <button disabled={!offset} onClick={() => move(offset - 5)}>
            上一页
          </button>{' '}
          第 {offset / 5 + 1} 页{' '}
          <button disabled={!page.has_more} onClick={() => move(offset + 5)}>
            下一页
          </button>
        </footer>
      )}
    </section>
  );
}

function WorkloadScope(props: Props) {
  const [offset, move] = useState(0);
  return <WorkloadPage {...props} key={offset} offset={offset} move={move} />;
}

export default function EfficiencyWorkload(props: Props) {
  return (
    <WorkloadScope
      {...props}
      key={JSON.stringify([props.session.scope_key, props.company, props.period])}
    />
  );
}
