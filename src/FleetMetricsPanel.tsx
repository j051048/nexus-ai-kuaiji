import { useEffect, useRef, useState } from 'react';
import { Entries } from './VoucherRegister';
import { api, ApiError, apiBlob, errorMessage } from './api';
import { scheduleSubpanel } from './subpanel-scheduler';
import type { Session } from './types';
import './fleet-metrics.css';

type Evidence = {
  kind: string;
  source_id: string;
  row_no?: number;
  day?: string;
  original_ref?: string;
  amount_cents: number;
  outstanding?: number | null;
  draft_id: string | null;
  voucher: null | { id: string; word: string; number: number; status: string };
};
type Traced = { evidence?: Evidence[]; source_count?: number };
type Vehicle = Traced & {
  id: string;
  external_id: string;
  name: string;
  revenue_cents: number;
  assigned_cost_cents: number;
  contribution_cents: number;
  repair_cost_cents?: number;
  insurance_cost_cents?: number;
  oa_cost_cents?: number;
  fee_batch_ids: string[];
  lease_contract_ids: string[];
  cost_batch_ids: string[];
};
type Driver = {
  id: string;
  external_id: string;
  name: string;
  billed_cents: number;
  outstanding_cents: number | null;
  collection_progress: number | null;
  aging_known: boolean;
  aging: { zero_30: number; days_31_60: number; days_61_90: number; over_90: number } | null;
};
type Fleet = {
  evidence_offset?: number;
  evidence_version?: string;
  can_trace?: boolean;
  contracts?: (Traced & {
    contract: string;
    vehicle: string;
    driver: string;
    fee_cents: number;
    cost_cents: number;
    outstanding_cents: number | null;
  })[];
  contract_unassigned_cost_cents: number;
  contract_unassigned_fee_cents: number;
  book_id: string;
  period: string;
  vehicles: Vehicle[];
  drivers: Driver[];
  totals: {
    revenue_cents: number;
    assigned_cost_cents: number;
    contribution_cents: number;
    repair_cost_cents?: number;
    insurance_cost_cents?: number;
    oa_cost_cents?: number;
    unallocated_cost_cents: number;
    net_profit_cents: number | null;
    net_profit_known: boolean;
    net_profit_reason: string;
    driver_billed_cents: number;
    driver_outstanding_cents: number;
  };
  checks: {
    revenue_matches_sources: boolean;
    assigned_cost_not_negative: boolean;
    aging_known_driver_count: number;
  };
};

export const fleetMoney = (cents: number | null) =>
  cents === null
    ? '未知'
    : `¥${(cents / 100).toLocaleString('zh-CN', {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })}`;
const money = fleetMoney;
const kinds: Record<string, string> = {
  fee: '规费收入',
  lease: '租赁收入',
  repair: '维修',
  insurance: '保险',
  oa: 'OA 费用',
};
export function FleetSources({
  session,
  bookId,
  period,
  group,
  version,
}: {
  session: Session;
  bookId: string;
  period: string;
  group: Traced & { id?: string; contract?: string; vehicle?: string; driver?: string };
  version?: string;
}) {
  const [id, pick] = useState('');
  const [error, fail] = useState('');
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController>();
  useEffect(() => () => controller.current?.abort(), []);
  const [page, setPage] = useState<{ offset: number; rows: Evidence[] } | null>(null);
  const offset = page?.offset ?? 0;
  const rows = page?.rows ?? group.evidence;
  async function turn(next: number) {
    if (!version || busy) return;
    const task = new AbortController();
    controller.current = task;
    setBusy(true);
    fail('');
    pick('');
    try {
      const params = new URLSearchParams({
        book_id: bookId,
        period,
        evidence_offset: String(next),
        evidence_version: version,
      });
      const result = await api<Fleet>('/reports/fleet?' + params, session, {
        signal: task.signal,
        force: true,
      });
      if (task.signal.aborted) return;
      const target = group.id
        ? result.vehicles.find((v) => v.id === group.id)
        : result.contracts?.find(
            (c) =>
              c.contract === group.contract &&
              c.vehicle === group.vehicle &&
              c.driver === group.driver,
          );
      if (
        !result.can_trace ||
        result.book_id !== bookId ||
        result.period !== period ||
        result.evidence_offset !== next ||
        result.evidence_version !== version ||
        !target?.evidence?.length ||
        target.source_count !== group.source_count
      )
        throw new Error('来源已变化，请刷新后查看');
      setPage({ offset: next, rows: target.evidence });
    } catch (e) {
      if (!task.signal.aborted) {
        setPage(null);
        fail(errorMessage(e));
      }
    } finally {
      if (!task.signal.aborted) setBusy(false);
    }
  }
  if (!rows?.length) return null;
  async function original(source: string) {
    if (busy) return;
    setBusy(true);
    fail('');
    const task = new AbortController();
    controller.current = task;
    try {
      const blob = await apiBlob(
        '/tax/books/' +
          encodeURIComponent(bookId) +
          '/sources/' +
          encodeURIComponent(source) +
          '/original',
        session,
        { signal: task.signal },
      );
      if (task.signal.aborted) return;
      const a = document.createElement('a');
      const url = URL.createObjectURL(blob);
      a.href = url;
      a.download = '规费来源-' + source + '.bin';
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (e) {
      if (!task.signal.aborted) fail(errorMessage(e));
    } finally {
      if (!task.signal.aborted) setBusy(false);
    }
  }
  return (
    <details className="fleet-trace">
      <summary>
        查看来源 ·{' '}
        {offset ? `第 ${offset + 1}–${offset + rows.length} 条` : '已显示 ' + rows.length} /{' '}
        {group.source_count ?? rows.length}
      </summary>
      {version && (group.source_count ?? 0) > 100 && (
        <div>
          <button
            type="button"
            disabled={busy || offset === 0}
            onClick={() => void turn(offset - 100)}
          >
            上一页来源
          </button>
          <button
            type="button"
            disabled={busy || offset + rows.length >= (group.source_count ?? 0)}
            onClick={() => void turn(offset + 100)}
          >
            下一页来源
          </button>
        </div>
      )}
      {rows.map((e, i) => (
        <div key={i}>
          <strong>
            {kinds[e.kind] ?? '本期发生'} {money(e.amount_cents)}
          </strong>
          <span>
            {e.day}{' '}
            {e.kind === 'fee'
              ? '来源编号 '
              : e.kind === 'lease'
                ? '合同编号 '
                : e.original_ref
                  ? '仅有原件编号 '
                  : '仅有来源编号 '}
            {e.original_ref || e.source_id}
            {e.row_no != null ? ' · 第 ' + e.row_no + ' 行' : ''}
          </span>
          {e.kind === 'fee' && (
            <>
              <span>{e.outstanding == null ? '欠款待核对' : '未收 ' + money(e.outstanding)}</span>
              <button type="button" disabled={busy} onClick={() => void original(e.source_id)}>
                下载来源文件
              </button>
            </>
          )}
          {e.voucher ? (
            <button type="button" onClick={() => pick(id === e.voucher!.id ? '' : e.voucher!.id)}>
              {e.voucher.word}-{e.voucher.number} · 查看分录
            </button>
          ) : (
            <span>未查到记账凭证</span>
          )}
        </div>
      ))}
      {error && <p role="alert">{error}</p>}
      {id && rows.some((e) => e.voucher?.id === id) && (
        <Entries session={session} book={{ id: bookId, period }} id={id} key={id} />
      )}
    </details>
  );
}
const percent = (value: number | null) =>
  value === null ? '未知' : `${(value * 100).toFixed(1)}%`;

export function FleetMetricsPanel({
  session,
  bookId,
  period,
}: {
  session: Session;
  bookId: string;
  period: string;
}) {
  const [snapshot, setData] = useState<{ scope: string; result: Fleet } | null>(null);
  const data =
    snapshot?.scope === session.scope_key &&
    snapshot?.result.book_id === bookId &&
    snapshot.result.period === period
      ? snapshot.result
      : null;
  const [failure, setFailure] = useState('');
  const [loading, setLoading] = useState(false);
  const loadSequence = useRef(0);

  async function load(signal?: AbortSignal) {
    const sequence = ++loadSequence.current;
    setLoading(true);
    setData(null);
    setFailure('');
    try {
      const result = await scheduleSubpanel(
        () =>
          api<Fleet>(
            `/reports/fleet?book_id=${encodeURIComponent(bookId)}&period=${encodeURIComponent(period)}`,
            session,
            { signal },
          ),
        signal,
        'front',
      );
      if (sequence !== loadSequence.current || signal?.aborted) return;
      if (result.book_id !== bookId || result.period !== period) throw new Error('账套已变更');
      setData({ scope: session.scope_key, result });
    } catch (error) {
      if (sequence !== loadSequence.current || signal?.aborted) return;
      setFailure(error instanceof ApiError ? error.message : '单车贡献与驾驶员欠款读取失败。');
    } finally {
      if (sequence === loadSequence.current && !signal?.aborted) setLoading(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => {
      loadSequence.current += 1;
      controller.abort();
    };
  }, [bookId, period, session]);

  return (
    <section className="fleet-metrics" aria-label="单车贡献与驾驶员欠款">
      <header>
        <div>
          <p className="fleet-eyebrow">车队经营 · 单车贡献与收款</p>
          <h4>单车贡献、未分配成本与驾驶员欠款</h4>
          <p>
            收入只取已复核规费/已确认租赁；成本只取已复核车辆费用。共用费用未分配前不计算净利润。
          </p>
        </div>
        <button type="button" onClick={() => void load()} disabled={loading}>
          {loading ? '读取中…' : '刷新'}
        </button>
      </header>
      {failure ? (
        <p className="fleet-error" role="alert">
          {failure}
        </p>
      ) : null}
      {!data ? (
        <p className="fleet-empty">{failure ? '没有可显示的数据。' : '读取单车数据…'}</p>
      ) : (
        <>
          <div className="fleet-summary">
            <div>
              <span>车辆收入</span>
              <strong>{money(data.totals.revenue_cents)}</strong>
            </div>
            <div>
              <span>已归属成本</span>
              <strong>{money(data.totals.assigned_cost_cents)}</strong>
            </div>
            <div>
              <span>车辆贡献</span>
              <strong>{money(data.totals.contribution_cents)}</strong>
            </div>
            <div>
              <span>未分配共用成本</span>
              <strong>{money(data.totals.unallocated_cost_cents)}</strong>
            </div>
            <div>
              <span>净利润</span>
              <strong>{money(data.totals.net_profit_cents)}</strong>
            </div>
          </div>
          <p className="fleet-note">{data.totals.net_profit_reason}</p>
          <div className="fleet-table-wrap">
            <table>
              <caption>车辆贡献（{data.period}）</caption>
              <thead>
                <tr>
                  <th>车辆</th>
                  <th>收入</th>
                  <th>已归属成本</th>
                  <th>贡献</th>
                  <th>来源</th>
                </tr>
              </thead>
              <tbody>
                {data.vehicles.map((vehicle) => (
                  <tr key={vehicle.id}>
                    <th scope="row">
                      {vehicle.name}
                      <small>{vehicle.external_id}</small>
                    </th>
                    <td>{money(vehicle.revenue_cents)}</td>
                    <td>
                      {money(vehicle.assigned_cost_cents)}
                      <small className="fleet-cost-split">
                        维修 {money(vehicle.repair_cost_cents ?? 0)} · 保险{' '}
                        {money(vehicle.insurance_cost_cents ?? 0)} · OA{' '}
                        {money(vehicle.oa_cost_cents ?? 0)}
                      </small>
                    </td>
                    <td>{money(vehicle.contribution_cents)}</td>
                    <td>
                      {data.can_trace === false ? (
                        '无来源明细权限'
                      ) : (
                        <>
                          规费 {vehicle.fee_batch_ids.length} · 租赁{' '}
                          {vehicle.lease_contract_ids.length} · 成本 {vehicle.cost_batch_ids.length}
                        </>
                      )}
                      <FleetSources
                        session={session}
                        bookId={bookId}
                        period={period}
                        group={vehicle}
                        version={data.evidence_version}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.contracts && (
            <details>
              <summary>按承包合同查看规费和成本 · {data.contracts.length} 组</summary>
              <p>
                按作业日排班归集，仅供经营分析。无唯一归属或缺少日期的规费{' '}
                {money(data.contract_unassigned_fee_cents)}、成本{' '}
                {money(data.contract_unassigned_cost_cents)} 单列。欠费按当前核销余额展示。
              </p>
              <div className="fleet-table-wrap">
                <table>
                  <thead>
                    <tr>
                      {['合同号', '车辆', '驾驶员', '规费收入', '归属成本', '规费欠款'].map((x) => (
                        <th key={x}>{x}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {data.contracts.map((r) => (
                      <tr key={JSON.stringify([r.contract, r.vehicle, r.driver])}>
                        <td>
                          {r.contract}
                          <FleetSources
                            session={session}
                            bookId={bookId}
                            period={period}
                            group={r}
                            version={data.evidence_version}
                          />
                        </td>
                        <td>{r.vehicle}</td>
                        <td>{r.driver}</td>
                        <td>{money(r.fee_cents)}</td>
                        <td>{money(r.cost_cents)}</td>
                        <td>
                          {r.outstanding_cents == null ? '待核对' : money(r.outstanding_cents)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
          <div className="fleet-table-wrap">
            <table>
              <caption>驾驶员欠款（{data.period}）</caption>
              <thead>
                <tr>
                  <th>驾驶员</th>
                  <th>应收</th>
                  <th>未收</th>
                  <th>收款进度</th>
                  <th>账龄</th>
                </tr>
              </thead>
              <tbody>
                {data.drivers.map((driver) => (
                  <tr key={driver.id}>
                    <th scope="row">
                      {driver.name}
                      <small>{driver.external_id}</small>
                    </th>
                    <td>{money(driver.billed_cents)}</td>
                    <td>{driver.aging_known ? money(driver.outstanding_cents) : '未知'}</td>
                    <td>{percent(driver.collection_progress)}</td>
                    <td>
                      {driver.aging
                        ? `0–30 ${money(driver.aging.zero_30)} · 31–60 ${money(driver.aging.days_31_60)} · 61–90 ${money(driver.aging.days_61_90)} · 90+ ${money(driver.aging.over_90)}`
                        : '没有已核定欠款明细'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="fleet-note">
            收入与来源合计{data.checks.revenue_matches_sources ? '一致' : '不一致'}； 已归属成本
            {data.checks.assigned_cost_not_negative ? '非负' : '异常'}； 可核账龄驾驶员{' '}
            {data.checks.aging_known_driver_count} 人。未知不写 0。
          </p>
        </>
      )}
    </section>
  );
}
