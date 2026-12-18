import { useEffect, useState } from 'react';
import type { Session } from './types';
import { api, errorMessage } from './api';
import { formatCents, parseYuanToCents } from './money';
import './cash-allocation.css';

const columns = ['operating', 'investing', 'financing'] as const;
type Category = (typeof columns)[number];
const labels = { operating: '经营活动', investing: '投资活动', financing: '筹资活动' };
const stages = {
  pending: '待复核',
  reviewed: '已复核',
  automatic: '自动分配',
  unclassified: '未分配',
};
type Part = { line: number; category: Category; cents: number };
type Row = {
  voucher_id: string;
  number: string;
  date: string;
  description: string;
  amount_cents: number;
  stage: keyof typeof stages;
  revision: number;
  can_review: boolean;
  reason?: string;
  lines: {
    line: number;
    code: string;
    name: string;
    amount_cents: number;
    category: Category | 'unclassified';
  }[];
  parts: Part[];
};
type Overview = { rows: Row[]; book_id: string; can_prepare: boolean; locked: boolean };

export function partsFor(line: number, amount: number, values: string[]): Part[] | null {
  const parts: Part[] = [];
  if (!Number.isSafeInteger(amount) || values.length !== 3) return null;
  let total = 0n;
  for (let index = 0; index < 3; index++) {
    const n = parseYuanToCents(values[index].trim() || '0');
    if (n === null) return null;
    if (n > 0n) parts.push({ line, category: columns[index], cents: Number(n) });
    total += n;
  }
  return total === BigInt(Math.abs(amount)) ? parts : null;
}

function valuesFor(row: Row) {
  return row.lines.map((l) =>
    columns.map((k) => {
      const n = row.revision
        ? row.parts.find((r) => r.line === l.line && r.category === k)?.cents
        : k === l.category
          ? Math.abs(l.amount_cents)
          : undefined;
      return n ? formatCents(BigInt(n)) : '';
    }),
  );
}

function Edit({
  item,
  locked,
  save,
  busy,
  canPrepare,
}: {
  item: Row;
  locked: boolean;
  save: (item: Row, note: string, parts: Part[] | null) => void;
  busy: boolean;
  canPrepare: boolean;
}) {
  const [values, change] = useState(() => valuesFor(item));
  const [note, explain] = useState('');
  const [editing, setEditing] = useState(!item.can_review);
  const editable = !locked && editing && canPrepare;
  const lines = item.lines.map((l, i) => partsFor(l.line, l.amount_cents, values[i]));
  const valid = lines.every((x) => x !== null);
  return (
    <form
      className="cf-edit"
      onSubmit={(e) => {
        e.preventDefault();
        if (!busy && !locked && valid)
          save(item, note.trim(), editing ? lines.flatMap((v) => v || []) : null);
      }}
    >
      <h3>
        {item.number} · {item.description}
      </h3>
      <p>分配金额按正数填写，流入、流出由原分录决定。每行合计须与原金额相等。</p>
      {item.reason && <p>上次说明　{item.reason}</p>}
      {item.lines.map((line, index) => (
        <fieldset key={line.line} disabled={!editable || busy}>
          <legend>
            第 {line.line} 行　{line.code} {line.name}　{line.amount_cents > 0 ? '流入' : '流出'}{' '}
            {formatCents(BigInt(Math.abs(line.amount_cents)))} 元
          </legend>
          {columns.map((cat, i) => (
            <label key={cat}>
              {labels[cat]}
              <input
                aria-label={'第' + line.line + '行' + labels[cat]}
                inputMode="decimal"
                placeholder="0.00"
                value={values[index][i]}
                onChange={(e) => {
                  const text = e.target.value;
                  change((old) =>
                    old.map((r, n) => (index === n ? r.map((s, j) => (j === i ? text : s)) : r)),
                  );
                }}
              />
            </label>
          ))}
          <span className={lines[index] ? '' : 'cf-error'}>
            {lines[index] ? '合计相符' : '请核对合计或小数位'}
          </span>
        </fieldset>
      ))}
      {!locked && (item.can_review || canPrepare) && (
        <>
          <label>
            {editing ? '分配依据' : '复核意见'}
            <input
              required
              minLength={3}
              maxLength={500}
              placeholder="请填写依据，至少 3 字"
              value={note}
              onChange={(e) => explain(e.target.value)}
            />
          </label>
          <div>
            <button
              type="submit"
              className="button primary"
              disabled={busy || !valid || note.trim().length < 3}
            >
              {editing ? '提交分配，交他人复核' : '确认复核通过'}
            </button>
            {item.can_review && !editing && canPrepare && (
              <button
                className="button secondary"
                type="button"
                disabled={busy}
                onClick={() => {
                  setEditing(true);
                  explain('');
                }}
              >
                修改后另交复核
              </button>
            )}
          </div>
        </>
      )}
    </form>
  );
}

export default function CashAllocation({
  session,
  bookId,
  period,
  onBack,
}: {
  session: Session;
  bookId: string;
  period?: string;
  onBack: () => void;
}) {
  const [state, set] = useState<Overview>();
  const [error, fail] = useState('');
  const [notice, notify] = useState('');
  const [revision, reload] = useState(0);
  const [busy, lock] = useState(false);
  const [selected, choose] = useState('');
  const [only, setOnly] = useState(false);
  const path = '/reports/cash-allocation/' + encodeURIComponent(bookId);
  useEffect(() => {
    const controller = new AbortController();
    set(undefined);
    fail('');
    api<Overview>(path, session, { signal: controller.signal, force: true })
      .then((data) => {
        if (!controller.signal.aborted && data.book_id === bookId) set(data);
      })
      .catch((e) => {
        if (!controller.signal.aborted) fail(errorMessage(e));
      });
    return () => controller.abort();
  }, [bookId, path, revision, session]);

  async function save(item: Row, reason: string, parts: Part[] | null) {
    lock(true);
    fail('');
    notify('');
    try {
      const data = await api<Overview>(path + (parts ? '' : '/review'), session, {
        method: 'POST',
        body: {
          voucher_id: item.voucher_id,
          expected_revision: item.revision,
          reason,
          ...(parts ? { parts } : {}),
        },
      });
      if (data.book_id !== bookId) throw new Error('账套已变化，请重新进入');
      set(data);
      notify(
        parts
          ? '已提交。请由另一名复核人员核对，未复核前不能发布报表。'
          : '已复核。请重新生成本期报表并核验后再结账。',
      );
    } catch (e) {
      fail(errorMessage(e));
      set(undefined);
    } finally {
      lock(false);
    }
  }
  const pending = (r: Row) => r.stage === 'pending' || r.stage === 'unclassified';
  const work = state?.rows.filter(pending) || [];
  const rows = only ? work : state?.rows || [];
  const item = rows.find((r) => r.voucher_id === selected) || work[0] || rows[0];
  return (
    <section className="cf-panel" aria-label="现金流量分配">
      <header>
        <h2>现金流量分配</h2>
        <span>{period}　金额单位 元</span>
        <button type="button" disabled={busy} onClick={() => reload((i) => i + 1)}>
          刷新
        </button>
        <button type="button" disabled={busy} onClick={onBack}>
          返回账簿
        </button>
      </header>
      {error && (
        <p role="alert" className="inline-error">
          {error}
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
      {!state && !error && <p>正在核对已记账凭证…</p>}
      {state && (
        <>
          <header>
            <strong>共 {state.rows.length} 张含现金收支的凭证</strong>
            <label>
              <input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} />{' '}
              仅看待办（{work.length}）
            </label>
            {state.locked && <strong>本期已锁定，仅供查看</strong>}
          </header>
          {item ? (
            <div className="cf-layout">
              <div className="cf-list">
                {rows.map((row) => (
                  <button
                    key={row.voucher_id}
                    disabled={busy}
                    aria-pressed={row === item}
                    onClick={() => {
                      choose(row.voucher_id);
                      notify('');
                    }}
                  >
                    <strong>{row.number}</strong>
                    <span>{row.date}</span>
                    <span>{stages[row.stage]}</span>
                    <span>{row.description}</span>
                    <b>{formatCents(BigInt(row.amount_cents))}</b>
                  </button>
                ))}
              </div>
              <Edit
                key={item.voucher_id + '-' + item.revision}
                item={item}
                locked={state.locked}
                busy={busy}
                canPrepare={state.can_prepare}
                save={(...args) => void save(...args)}
              />
            </div>
          ) : (
            <p>{only ? '暂无待分配或待复核的凭证。' : '本期暂无已记账的现金收支凭证。'}</p>
          )}
        </>
      )}
    </section>
  );
}
