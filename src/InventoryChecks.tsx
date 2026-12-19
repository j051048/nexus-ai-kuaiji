import { useState } from 'react';
import type { RegisterView } from './PeriodRegister';
import { formatCents } from './money';
const money = (value: number | bigint) => formatCents(BigInt(value));

// These specific reconciliation notices are expressed in integer cents by the API.
function stockNotice(message: string) {
  return message.replace(
    /与总账相差 (-?\d+) 分/g,
    (_, cents: string) => '与总账相差 ' + money(BigInt(cents)) + ' 元',
  );
}

const statusNames = {
  unseen: '未盘点',
  pending: '待复核',
  returned: '已退回',
  counted: '实盘相符',
  loss: '已确认盘亏',
};
export type CountRow = {
  number: string;
  name: string;
  department: string;
  plate: string;
  revision: number;
  status: keyof typeof statusNames;
  evidence: string;
  reason: string;
  blocked: boolean;
};
type Answer = { action: 'count' | 'loss'; reason: string };
export function AssetCount({
  view,
  submit,
}: {
  view: RegisterView;
  submit: (body: unknown) => void;
}) {
  const [answers, fill] = useState(new Map<string, Answer>());
  const [basis, setBasis] = useState('');
  const [search, find] = useState('');
  const [filter, select] = useState('');
  const counts = view.counts;
  if (!counts?.length) return <p>暂无已审核的在册资产可供盘点。</p>;
  const rows = counts.filter(
    (r) =>
      (!filter || filter === r.status) &&
      [r.name, r.number, r.plate, r.department].some((s) => s.includes(search.trim())),
  );
  const selected = counts.filter((r) => answers.has(r.number));
  const confirmed = counts.filter((r) => ['counted', 'loss'].includes(r.status)).length;
  const canEdit = view.can_edit && !view.locked;
  return (
    <section className="ic-box" aria-label="资产盘点">
      <h3>
        资产盘点{' '}
        <small>
          已复核 {confirmed} / {counts.length} 项
        </small>
      </h3>
      <p>先盘点，后计提折旧。仅提交已选择的卡片，盘亏需注明原因并由另一人复核。</p>
      <div className="ic-filter">
        <input
          aria-label="查找资产"
          placeholder="资产编号、名称、车牌或部门"
          value={search}
          onChange={(e) => find(e.target.value)}
        />
        <select value={filter} onChange={(e) => select(e.target.value)} aria-label="盘点状态">
          <option value="">全部状态</option>
          {Object.entries(statusNames).map(([id, label]) => (
            <option key={id} value={id}>
              {label}（{counts.filter((r) => r.status === id).length}）
            </option>
          ))}
        </select>
      </div>
      {rows.length ? (
        <ul>
          {rows.map((r) => {
            const a = answers.get(r.number);
            return (
              <li key={r.number}>
                <div>
                  <b>
                    {r.number} · {r.name}
                  </b>
                  <small>{[r.department, r.plate].filter(Boolean).join(' · ')}</small>
                </div>
                <div>
                  <span>{statusNames[r.status]}</span>
                  <small>{[r.evidence, r.reason].filter(Boolean).join(' · ')}</small>
                </div>
                {canEdit && !r.blocked && ['unseen', 'returned'].includes(r.status) && (
                  <div>
                    <select
                      value={a?.action ?? ''}
                      aria-label={r.number + ' 盘点结果'}
                      onChange={(e) => {
                        const next = new Map(answers);
                        if (!e.target.value) next.delete(r.number);
                        else
                          next.set(r.number, {
                            action: e.target.value as Answer['action'],
                            reason: '',
                          });
                        fill(next);
                      }}
                    >
                      <option value="">选择实盘结果</option>
                      <option value="count">相符</option>
                      <option value="loss">盘亏</option>
                    </select>
                    {a?.action === 'loss' && (
                      <input
                        maxLength={200}
                        value={a.reason}
                        aria-label={r.number + ' 盘亏原因'}
                        placeholder="盘亏原因（至少3字）"
                        onChange={(e) =>
                          fill(new Map(answers).set(r.number, { ...a, reason: e.target.value }))
                        }
                      />
                    )}
                  </div>
                )}
                {r.blocked && (
                  <button
                    type="button"
                    className="text-button"
                    onClick={() => {
                      const node = document.getElementById('card-' + r.number);
                      if (node instanceof HTMLDetailsElement) {
                        node.open = true;
                        node.scrollIntoView({ block: 'center' });
                        node.querySelector('summary')?.focus();
                      }
                    }}
                  >
                    查看待复核记录
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      ) : (
        <p>没有匹配的资产</p>
      )}
      {canEdit && (
        <>
          <div className="ic-filter">
            <input
              aria-label="盘点表编号"
              value={basis}
              maxLength={200}
              placeholder="盘点表编号（至少3字）"
              onChange={(e) => setBasis(e.target.value)}
            />
            <span>
              已选 {selected.length} 项，含盘亏{' '}
              {selected.filter((r) => answers.get(r.number)?.action === 'loss').length} 项
            </span>
            <button
              type="button"
              className="button primary"
              disabled={
                !selected.length ||
                selected.length > 100 ||
                basis.trim().length < 3 ||
                selected.some((r) => {
                  const a = answers.get(r.number)!;
                  return a.action === 'loss' && a.reason.trim().length < 3;
                })
              }
              onClick={() =>
                submit({
                  evidence: basis.trim(),
                  items: selected.map(({ number, revision }) => ({
                    number,
                    revision,
                    ...answers.get(number),
                  })),
                })
              }
            >
              提交盘点
            </button>
          </div>
          {selected.length > 100 && <p role="alert">一次最多提交 100 张卡片。</p>}
          {selected.some((r) => !rows.includes(r)) && (
            <p role="status">含筛选外的卡片，提交前请核对全部已选编号。</p>
          )}
          {selected.length > 0 && (
            <p>
              本次提交　
              {selected
                .map((r) => r.number + (answers.get(r.number)?.action === 'loss' ? '（盘亏）' : ''))
                .join('、')}
            </p>
          )}
        </>
      )}
    </section>
  );
}

export function DepreciationTable({ view }: { view: RegisterView }) {
  const [dept, filter] = useState('');
  const all = view.cards.flatMap((row) => {
    const card = row.history.find((e) => e.step === 'approve' && e.data.action === 'new')?.data
      .card;
    if (!card || row.inactive || !row.active) return [];
    return [
      {
        number: row.latest.data.number,
        dept: row.active.department,
        name: card.name,
        monthly: row.monthly,
        waiting: row.latest.step === 'submit',
      },
    ];
  });
  if (!all.length) return null;
  const rows = all.filter((r) => !dept || r.dept === dept);
  return (
    <section className="ic-box" aria-label="折旧统计表">
      <h3>
        折旧统计表 <small>按已确认卡片计算，金额为本期应提数（元）</small>
      </h3>
      <div className="ic-filter">
        <label>
          责任部门　
          <select aria-label="按责任部门筛选" value={dept} onChange={(e) => filter(e.target.value)}>
            <option value="">全部部门</option>
            {Array.from(new Set(all.map((r) => r.dept)))
              .filter(Boolean)
              .sort()
              .map((d) => (
                <option key={d}>{d}</option>
              ))}
          </select>
        </label>
      </div>
      <div className="pr-grid" tabIndex={0} role="region" aria-label="折旧明细">
        <table>
          <thead>
            <tr>
              <th>卡片编号</th>
              <th>资产名称</th>
              <th>责任部门</th>
              <th>本期应提</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.number}>
                <th>{r.number}</th>
                <td>
                  {r.name}
                  {r.waiting ? '（有待复核事项）' : ''}
                </td>
                <td>{r.dept || '未登记'}</td>
                <td>{money(r.monthly)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th colSpan={3}>合计 {rows.length} 张</th>
              <td>{money(rows.reduce((sum, r) => sum + BigInt(r.monthly), 0n))}</td>
            </tr>
          </tfoot>
        </table>
      </div>
    </section>
  );
}
const steps = { submit: '待复核', reject: '已退回', approve: '已确认' };
const headings = ['期初', '收入', '发出', '结存'];
const keys = ['opening', 'incoming', 'outgoing', 'closing'] as const;
export function StockTotals({
  view,
  title,
}: {
  view: RegisterView;
  title: (id: string) => string;
}) {
  const [account, choose] = useState('');
  const [search, find] = useState('');
  const [selected, pick] = useState('');
  const entries = view.stock_accounts ?? [];
  const byRevision = new Map(view.versions.map((r) => [r.revision, r]));
  const rows = entries.flatMap((e) => {
    const version = byRevision.get(e.revision);
    if (
      !version ||
      version.data.file.account_id !== e.account_id ||
      (account && account !== e.account_id)
    )
      return [];
    return (version.data.result.summary ?? [])
      .filter((x) => x.store.includes(search.trim()) || x.part.includes(search.trim()))
      .map((x) => ({
        ...x,
        id: JSON.stringify([e.revision, x.store, x.part, x.unit]),
        entry: e,
        version,
      }));
  });
  const eligible = rows.filter((r) => r.entry.eligible);
  const active = rows.find((r) => r.id === selected);
  return (
    <section className="ic-box" aria-label="收发存汇总表">
      <h3>
        收发存汇总表 <small>{view.period} · 数量 / 金额（元）</small>
      </h3>
      <div className="ic-filter">
        <select
          aria-label="汇总科目"
          value={account}
          onChange={(e) => {
            choose(e.target.value);
            pick('');
          }}
        >
          <option value="">全部存货科目</option>
          {entries.map((e) => (
            <option key={e.account_id} value={e.account_id}>
              {title(e.account_id)}
            </option>
          ))}
        </select>
        <input
          aria-label="查仓库或物料"
          placeholder="查仓库或物料"
          value={search}
          onChange={(e) => {
            find(e.target.value);
            pick('');
          }}
        />
      </div>
      {entries.length > 0 && (
        <div className="pr-grid" tabIndex={0} role="region" aria-label="各科目与总账差额">
          <table>
            <caption>库存减总账（元） · 按科目全月核对，不受仓库或物料筛选影响</caption>
            <thead>
              <tr>
                <th>科目</th>
                {headings.map((h) => (
                  <th key={h}>{h}差额</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {entries
                .filter((e) => !account || account === e.account_id)
                .map((e) => (
                  <tr key={e.account_id}>
                    <th>{title(e.account_id)}</th>
                    {headings.map((h) => {
                      const value = e.gaps?.[h];
                      return (
                        <td key={h} data-gap={!!value}>
                          {value == null ? '待核对' : money(value)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      )}
      {view.stock_issues?.length > 0 && (
        <details>
          <summary>核对差异（{view.stock_issues.length}）</summary>
          {view.stock_issues.map((issue, i) => (
            <p key={i}>{stockNotice(issue)}</p>
          ))}
        </details>
      )}
      {rows.length ? (
        <>
          <div className="pr-grid" role="region" aria-label="按仓库和物料核算" tabIndex={0}>
            <table>
              <thead>
                <tr>
                  <th>仓库 · 物料</th>
                  <th>科目 / 状态</th>
                  {headings.map((t) => (
                    <th key={t}>{t}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} aria-selected={selected === r.id}>
                    <th>
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => pick(selected === r.id ? '' : r.id)}
                      >
                        {r.store} · {r.part}
                      </button>
                    </th>
                    <td>
                      {title(r.entry.account_id)}
                      <small>
                        {steps[r.entry.step]}
                        {r.entry.step === 'approve' && !r.entry.eligible ? ' · 待重核' : ''}
                      </small>
                    </td>
                    {keys.map((k) => (
                      <td key={k}>
                        {
                          r[
                            (k + '_qty') as
                              'opening_qty' | 'incoming_qty' | 'outgoing_qty' | 'closing_qty'
                          ]
                        }{' '}
                        {r.unit}
                        <small>{money(r[k])}</small>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <th>已核对金额</th>
                  <td>
                    {eligible.length} / {rows.length} 项
                  </td>
                  {keys.map((k) => (
                    <td key={k}>
                      {eligible.length
                        ? money(eligible.reduce((sum, r) => sum + BigInt(r[k]), 0n))
                        : '—'}
                    </td>
                  ))}
                </tr>
              </tfoot>
            </table>
          </div>
          <small>
            按筛选结果、每个科目当前版本统计。<span>核定前不计入合计</span>
            ，不同计量单位不合计数量。
          </small>
        </>
      ) : (
        <p>{entries.length ? '没有匹配的物料' : '本期尚未导入仓库明细。'}</p>
      )}
      {active && (
        <div className="ic-lines">
          <b>
            {active.store} · {active.part}　{active.version.data.file.basis}
          </b>
          {active.entry.issues.map((i) => (
            <p key={i}>{stockNotice(i)}</p>
          ))}
          {active.version.data.result.lines
            .filter(
              (x) => x.store === active.store && x.part === active.part && x.unit === active.unit,
            )
            .map((x, i) => (
              <p key={i}>
                {x.day}　{x.kind} {x.doc}　{x.n} {x.unit}　{money(x.cost)} 元　
                {[x.vehicle, x.order, x.ref].filter(Boolean).join(' · ')}
              </p>
            ))}
          <button type="button" className="text-button" onClick={() => pick('')}>
            收起明细
          </button>
        </div>
      )}
    </section>
  );
}
