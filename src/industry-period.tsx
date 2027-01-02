import { useState } from 'react';
import { yuan } from './intake-progress';

type Metrics = Record<string, number>;
export type PeriodDetail = {
  line: number;
  external_id: string;
  date: string;
  amount_cents: number;
  industry?: {
    values: Metrics;
    issue?: string;
    change?: string;
    contract?: string;
    driver?: string;
    due_date?: string;
    start?: string;
    end?: string;
    seq?: number;
    months?: number;
    monthly?: number;
    last?: number;
  };
};
export type IndustrySummary = {
  totals: Metrics;
  exceptions: number;
  groups: { values: Metrics }[];
};
type Group = { keys: string[]; lines: number[]; total_cents: number };
const names: Record<string, string> = {
  current: '本期确认',
  profit: '本期毛利',
  prior: '前期按计划确认',
  remaining: '期末待确认',
  cost: '本期成本',
  parts: '配件',
  operating_profit: '单车经营盈亏',
  supplement: '其中补开',
  invoiced: '本期开票',
  received: '本期实收',
  refund: '退款',
  remitted: '已解缴',
  unremitted: '待解缴差额',
  due: '未收金额',
  overpaid: '多收',
  third_party: '代付待核',
  deposit: '押金',
  repair: '维修',
  insurance: '保险',
  depreciation: '折旧',
  not_due: '未逾期',
  within30: '逾期 1–30 天',
  within60: '31–60 天',
  within90: '61–90 天',
  over90: '超过 90 天',
  gap: '核对差额',
  self_paid: '自费到账',
  claimed: '医保申报',
  settled: '医保拨付',
  denied: '医保拒付',
  pending: '待拨付核实',
  opening: '期初',
  purchased: '入库',
  closing: '期末',
};
const notes: Record<string, string> = {
  media_followup: '只跟踪结项后的补票和回款，原表独立确认后计入累计，不再生成收入凭证。',
  media_schedule:
    '按不含税合同额直线分月确认，末月补尾差。毛利按本期确认额减成本计算，开票和回款单列。',
  property_prepaid:
    '按合同月份平均分摊，末月补尾差。有退款时整表暂停摊销，核定后重新上传。已核定变更按剩余月份分摊。',
  utilities: '实收减退款、已解缴即待解缴差额。代收款单独核对。',
  taxi_ledger:
    '以月末为准。应收只减实收，押金与代付另列。维修不含单列配件。经营盈亏按应收扣减维修、配件、保险和折旧，未提供配件列时不推算盈亏。',
  hospital_check: '日结差额按原额减自费到账和医保申报计算。拒付与待拨付分开核实。',
  hospital_stock: '期初加入库，减耗用和期末。请逐科室检查差额。',
};
function MetricsList({ values }: { values: Metrics }) {
  return (
    <dl className="ip-metrics">
      {Object.entries(names).map(
        ([key, label]) =>
          Number.isSafeInteger(values[key]) && (
            <div key={key}>
              <dt>{label}</dt>
              <dd>{yuan(values[key])}</dd>
            </div>
          ),
      )}
    </dl>
  );
}
function PeriodGroup({
  group,
  singleGroup,
  rows,
  values,
  label,
  blocked,
}: {
  group: Group;
  singleGroup: boolean;
  rows: Map<number, PeriodDetail>;
  values: Metrics;
  label: string;
  blocked: boolean;
}) {
  const [open, toggle] = useState(false);
  const [limit, expand] = useState(20);
  const issues = group.lines.filter((n) => rows.get(n)?.industry?.issue).length;
  const order = open
    ? [...group.lines].sort(
        (a, b) => Number(!!rows.get(b)?.industry?.issue) - Number(!!rows.get(a)?.industry?.issue),
      )
    : [];
  const highlight = ['current', 'due', 'unremitted', 'gap'].find((k) =>
    Number.isSafeInteger(values[k]),
  );
  return (
    <div className="ip-group">
      <button type="button" aria-expanded={open} onClick={() => toggle(!open)}>
        <b>
          {open ? '▾' : '▸'} {group.keys.join(' / ')}
        </b>
        <span>
          {group.lines.length} 行 {issues > 0 && <em>待核 {issues}</em>}
        </span>
        <span>
          {label} {yuan(group.total_cents)}
        </span>
        {highlight && (
          <strong>
            {names[highlight]} {yuan(values[highlight])}
          </strong>
        )}
      </button>
      {open && (
        <>
          {!singleGroup && group.lines.length > 1 && <MetricsList values={values} />}
          {order.slice(0, limit).map((n) => {
            const row = rows.get(n)!;
            const info = row.industry!;
            return (
              <div className="ip-line" key={n}>
                <b>
                  第 {n} 行 · {row.date} · {row.external_id} · {label} {yuan(row.amount_cents)}
                </b>
                {info.contract && <span> 合同 {info.contract}</span>}
                {info.driver && (
                  <span>
                    {' '}
                    驾驶员 {info.driver} · 到期日 {info.due_date}
                  </span>
                )}
                {info.change && <p>变更依据 {info.change} · 仅重算剩余月份</p>}
                {info.issue && (
                  <p>
                    <em>{info.issue}</em>
                  </p>
                )}
                {info.start && !blocked && (
                  <p>
                    {info.start} 至 {info.end} · 第 {info.seq}/{info.months} 期 · 每月{' '}
                    {yuan(info.monthly!)} 元，末月 {yuan(info.last!)} 元
                  </p>
                )}
                {singleGroup && group.lines.length === 1 ? null : !blocked ? (
                  <MetricsList values={info.values} />
                ) : (
                  <p>退款 {yuan(info.values.refund)} 元 · 暂停摊销</p>
                )}
              </div>
            );
          })}
          {order.length > limit && (
            <button type="button" className="rw-btn" onClick={() => expand(limit + 20)}>
              再看 20 行
            </button>
          )}
        </>
      )}
    </div>
  );
}
export function IndustryPanel({
  industry,
  recipe,
  groups,
  shown,
  rows,
}: {
  industry: IndustrySummary;
  recipe: string;
  groups: Group[];
  shown: Group[];
  rows: Map<number, PeriodDetail>;
}) {
  const [onlyIssues, filter] = useState(false);
  const [limit, expand] = useState(20);
  const label = (
    {
      media_schedule: '合同额',
      media_followup: '合同额',
      property_prepaid: '预收',
      taxi_ledger: '应收',
      hospital_stock: '耗用',
      hospital_check: '日结',
      utilities: '代收',
    } as Record<string, string>
  )[recipe];
  const index = new Map(groups.map((g, i) => [g, industry.groups[i].values]));
  const issues = shown.filter((g) => g.lines.some((n) => rows.get(n)?.industry?.issue));
  const visible = onlyIssues ? issues : shown;
  return (
    <section aria-label="行业核算明细" className="ip-panel">
      <div className="ip-heading">
        <strong>本月核对 · 全表金额（元）</strong>
        {industry.exceptions > 0 && (
          <label>
            <input
              type="checkbox"
              checked={onlyIssues}
              onChange={(e) => filter(e.target.checked)}
            />
            只看待核分组（全表 {industry.exceptions} 行待核）
          </label>
        )}
      </div>
      <MetricsList values={industry.totals} />
      <p>{notes[recipe]}</p>
      {onlyIssues && !issues.length && <p>当前结果无待核分组。</p>}
      {visible.slice(0, limit).map((g) => (
        <PeriodGroup
          key={g.lines[0]}
          group={g}
          singleGroup={groups.length === 1}
          rows={rows}
          values={index.get(g)!}
          label={label}
          blocked={recipe === 'property_prepaid' && industry.totals.current === undefined}
        />
      ))}
      {visible.length > limit && (
        <button type="button" className="rw-btn" onClick={() => expand(limit + 20)}>
          更多分组（还有 {visible.length - limit} 组）
        </button>
      )}
    </section>
  );
}
