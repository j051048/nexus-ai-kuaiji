import { useState } from 'react';
import { Modal } from './AppPrimitives';
import { durationLabel } from './efficiency-helpers';
import { roles, roleKeys, type Page } from './efficiency-workload';
import './role-efficiency.css';

function duration(ms: number | null) {
  if (ms === null) return '未采集';
  if (ms > 0 && ms < 1000) return '不足 1 秒';
  return durationLabel(ms / 1000);
}

export function RoleReport({ page }: { page: Page }) {
  const [company, select] = useState('');
  const item = page.items.find((i) => i.company_id === company);
  const stats = item ? item.role_measurement : page.role_measurement;
  if (!stats || (company && !item)) return <p role="alert">工时范围已变更，请关闭后刷新。</p>;
  const entries = item ? [item] : page.items;
  const books = entries.reduce((n, i) => n + i.books.length, 0);
  const partial = page.pagination.offset > 0 || page.pagination.has_more;
  const { total } = stats;
  return (
    <div className="role-eff-report">
      <label>
        统计单位
        <select value={company} onChange={(e) => select(e.target.value)}>
          <option value="">
            {partial ? '本页' : '全部'} {page.items.length} 家单位
          </option>
          {page.items.map((i, index) => (
            <option key={i.company_id} value={i.company_id}>
              {index + 1}. {i.company_name}
            </option>
          ))}
        </select>
      </label>
      <p>
        <strong>{total.operators ? total.operators + ' 人有工时记录' : '尚无有效工时'}</strong> ·
        覆盖 {total.sample_books}/{books} 套账 · 账号已去重
      </p>
      <div className="role-eff-list">
        {[...roleKeys, 'unassigned' as const].map((key) => {
          const sample = stats[key];
          const label = key === 'unassigned' ? '岗位待核对' : roles[key][0];
          const work =
            key === 'unassigned'
              ? null
              : entries.reduce(
                  (sum, i) => ({
                    volume: sum.volume + i.roles[key].volume,
                    pending: sum.pending + i.roles[key].pending,
                  }),
                  { volume: 0, pending: 0 },
                );
          return (
            <section aria-label={label} key={key}>
              <header>
                <strong>{label}</strong>
                <span className={sample.operators ? 'role-time-recorded' : undefined}>
                  {sample.operators ? sample.operators + ' 人有工时' : '未采集工时'}
                </span>
              </header>
              {work && key !== 'unassigned' ? (
                <p>
                  {roles[key][1]} {work.volume} · {roles[key][2]} {work.pending}
                </p>
              ) : (
                <p>无明确岗位或兼岗，工时单列。</p>
              )}
              <dl>
                <div>
                  <dt>在线操作</dt>
                  <dd>{duration(sample.active_ms)}</dd>
                </div>
                <div>
                  <dt>手动计时</dt>
                  <dd>
                    {sample.credited_seconds === null
                      ? '未采集'
                      : durationLabel(sample.credited_seconds)}
                  </dd>
                </div>
                <div>
                  <dt>系统等待</dt>
                  <dd>{duration(sample.wait_ms)}</dd>
                </div>
                <div>
                  <dt>线下补记</dt>
                  <dd>
                    {sample.offline_minutes === null ? '未补记' : sample.offline_minutes + ' 分钟'}
                  </dd>
                </div>
              </dl>
            </section>
          );
        })}
      </div>
      <p>
        按账套期间统计。业务量按环节计数，不等于个人办结量。没有配对的人工基线，暂不计算节省工时。
      </p>
      <details>
        <summary>人数与工时如何计算</summary>
        <p>
          按办理时的账套岗位授权归类，不能唯一确认的记录单列。在线操作、手动计时、线下补记分开列示。只有系统等待或首次点击不计人数。同一账号跨账套、跨岗位只计一人。未覆盖页面、未计时业务不推算。
        </p>
      </details>
    </div>
  );
}

export default function RoleEfficiency({ page }: { page: Page }) {
  const [open, toggle] = useState(false);
  if (!page.role_measurement) return null;
  return (
    <>
      <button type="button" onClick={() => toggle(true)}>
        查看五岗人效
      </button>
      {open && (
        <Modal
          title="五岗人效"
          subtitle={page.period + ' · 正式账套'}
          onClose={() => toggle(false)}
        >
          <RoleReport key={page.period + page.pagination.offset} page={page} />
        </Modal>
      )}
    </>
  );
}
