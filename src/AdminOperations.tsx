import { useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { RefreshCw } from 'lucide-react';
import { api, errorMessage } from './api';
import { handoffOriginalHref, type Handoff } from './batch-operations';
import { checkPeriod, formatOperatingCost, formatTokenCount } from './operations-helpers';
import type { Session } from './types';

type Unit = { company_id: string; company_name: string };
type Usage = Unit & {
  runs: number;
  tokens: number | null;
  unknown_cost: number;
  unknown_tokens: number;
  estimated: string | null;
  confirmed: string | null;
  exposure: string;
  carried: string;
  limit: string | null;
};
type Task = Unit & {
  book_id: string | null;
  book_name: string;
  kind: string;
  status: string;
  attention: boolean;
  total: number;
  reason: string;
  last_at: string | null;
  source?: Handoff['source'];
};
type Result = { period: string; company_id: string | null; tasks: Task[]; usage: Usage[] };

const names: Record<string, string> = {
  bank: '银行解析',
  accrual: '计提摊销底稿',
  periodic: '计提摊销凭证',
  voucher: '凭证草稿',
  posted_voucher: '正式凭证',
  tplus: 'T+ 回执',
  bank_match: '银行匹配建议',
  document_classification: '单据分类建议',
  invoice_voucher: '发票转凭证建议',
  exceptions: '异常池',
  batch: '批量任务',
  notification: '交付通知',
};
const labels: Record<string, string> = {
  empty: '暂无记录',
  completed: '已解析',
  partial: '部分拒绝',
  exception: '有异常',
  handoff: '待解析',
  queued: '排队中',
  running: '处理中',
  failed: '失败',
  blocked: '已阻断',
  ready: '待签认',
  signed: '已签认',
  stale: '依据失效',
  generated: '已生成草稿',
  approved: '已审核',
  posted: '已过账',
  draft: '待审核',
  exported: '已导出',
  void: '已作废',
  awaiting: '已导出，待回执',
  receipt_diff: '回执差异',
  receipt_matched: '回执匹配',
  unknown: '结果未知',
  manual_review: '需人工核查',
  confirm_failed: '确认失败',
  suggested: '待确认',
  confirmed: '已确认',
  rejected: '已拒绝',
  evaluated: '已评估',
  open: '待处理',
  acknowledged: '已知悉',
  in_progress: '处理中',
};

function destination(item: Task, period: string) {
  if (item.source) return handoffOriginalHref({ source: item.source, scope: { ...item, period } });
  const q = new URLSearchParams({ company: item.company_id, period, book: item.book_id ?? '' });
  if (item.kind === 'posted_voucher') return '/workspace/formal-books?' + q;
  if (item.kind === 'voucher') return '/workspace/accounting?desk=vouchers&' + q;
  if (item.kind === 'bank' || item.kind === 'accrual')
    return '/workspace/workbench?desk=import&' + q;
  if (item.kind === 'periodic')
    return '/workspace/formal-books?desk=periodic&finance=periodic&' + q;
  q.set('ledger_tab', ['exceptions', 'tplus'].includes(item.kind) ? item.kind : 'automation');
  return '/workspace/documents?' + q;
}
function dateLabel(value: string | null) {
  if (!value || Number.isNaN(Date.parse(value))) return '—';
  return new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false });
}

type Props = { summaryPeriod?: string; session: Session; onNavigate: (path: string) => void };
export default function AdminOperations(props: Props) {
  return <Operations key={props.session.scope_key} {...props} />;
}

function Operations({ session, onNavigate, summaryPeriod }: Props) {
  const location = useLocation();
  const [period, setPeriod] = useState(
    () => summaryPeriod ?? checkPeriod(new URLSearchParams(location.search).get('period')),
  );
  const [company, setCompany] = useState('');
  const [attention, setAttention] = useState(false);
  const [reload, setReload] = useState(0);
  const [units, setUnits] = useState<Unit[]>([]);
  const key = JSON.stringify([session.scope_key, company, period, reload]);
  const valid = period === checkPeriod(period);
  const [snapshot, setSnapshot] = useState<{ key: string; result?: Result; error?: string }>();
  const current = snapshot?.key === key ? snapshot : undefined;
  useEffect(() => {
    if (!valid) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ period });
    if (company) params.set('company_id', company);
    void api<Result>('/admin/operations?' + params, session, { signal: controller.signal })
      .then((result) => {
        if (controller.signal.aborted) return;
        if (
          result.period !== period ||
          result.company_id !== (company || null) ||
          (company && [...result.usage, ...result.tasks].some((row) => row.company_id !== company))
        )
          throw new Error('查询范围已变化，请刷新。');
        if (!company)
          setUnits(
            result.usage.map(({ company_id, company_name }) => ({ company_id, company_name })),
          );
        setSnapshot({ key, result });
      })
      .catch((error) => {
        if (!controller.signal.aborted) {
          setSnapshot({ key, error: errorMessage(error) });
          setUnits([]);
        }
      });
    return () => controller.abort();
  }, [session, period, company, key, valid]);
  const data = current?.result;
  const problems = data?.tasks.filter((row) => row.attention) ?? [];
  const tasks = (attention ? problems : data?.tasks) ?? [];
  const usage = data?.usage ?? [];
  const count = (rows: Task[]) => rows.reduce((n, r) => n + r.total, 0);
  if (summaryPeriod)
    return (
      <button type="button" onClick={() => onNavigate('/admin/operations?period=' + period)}>
        系统运行情况 ·{' '}
        {current?.error
          ? '读取失败，查看详情'
          : !data
            ? '读取中'
            : '需核对 ' + problems.length + ' 组'}
      </button>
    );
  return (
    <>
      <section className="admin-staff" aria-label="自动化任务管理">
        <div className="staff-line">
          <h2>自动化任务与异常</h2>
          <button
            type="button"
            className="button secondary small"
            onClick={() => onNavigate('/admin/audit?category=category.ai')}
          >
            查看 AI 设置记录
          </button>
          <button
            type="button"
            className="button secondary small"
            onClick={() => onNavigate('/workspace/messages')}
          >
            消息通知
          </button>
          <label>
            查询月份
            <input
              type="month"
              min="2000-01"
              max="2099-12"
              value={period}
              onChange={(e) => setPeriod(e.target.value)}
            />
          </label>
          <label>
            查询单位
            <select value={company} onChange={(e) => setCompany(e.target.value)}>
              <option value="">全部在用单位</option>
              {company && !units.some((u) => u.company_id === company) && (
                <option value={company}>所选单位</option>
              )}
              {units.map((u) => (
                <option key={u.company_id} value={u.company_id}>
                  {u.company_name}
                </option>
              ))}
            </select>
          </label>
          <button
            className="button secondary small"
            type="button"
            onClick={() => setReload((n) => n + 1)}
          >
            <RefreshCw size={14} />
            刷新
          </button>
        </div>
        {!valid ? (
          <p role="alert">请填写有效月份。</p>
        ) : current?.error ? (
          <p role="alert">{current.error}</p>
        ) : !data ? (
          <p role="status">正在读取本月任务和用量…</p>
        ) : (
          <>
            <div className="staff-summary">
              <span>
                <b>{usage.length}</b> 家单位
              </span>
              <span>
                <b>{new Set(data.tasks.map((t) => t.book_id).filter(Boolean)).size}</b> 个账套
              </span>
              <span>
                <b>{count(problems)}</b> 条异常记录
              </span>
              <span>
                <b>{usage.reduce((sum, r) => sum + r.unknown_cost, 0)}</b> 笔费用未知
              </span>
              <label>
                <input
                  type="checkbox"
                  checked={attention}
                  onChange={(e) => setAttention(e.target.checked)}
                />
                只看异常
              </label>
            </div>
            <p>按账期和状态分组，异常优先。办理请进入原工作台。导出或回执匹配仍需核实记账结果。</p>
            {!tasks.length ? (
              <p>{attention ? '当前范围暂无异常记录。' : '本月暂无账套或待接手任务。'}</p>
            ) : (
              <div className="staff-scroll">
                <table aria-label="任务状态">
                  <thead>
                    <tr>
                      <th>单位与账套</th>
                      <th>任务</th>
                      <th>状态与数量</th>
                      <th>最近执行或更新</th>
                      <th>原因与处理</th>
                    </tr>
                  </thead>
                  <tbody>
                    {tasks.map((t) => (
                      <tr key={JSON.stringify([t.book_id, t.kind, t.status, t.source?.id])}>
                        <th scope="row">
                          {t.company_name}
                          <small>{t.book_name}</small>
                        </th>
                        <td data-label="任务">{names[t.kind]}</td>
                        <td data-label="当前状态">
                          <strong className={t.attention ? 'staff-gap' : ''}>
                            {labels[t.status] ?? '待核对'}
                          </strong>
                          {t.total > 0 && <small>{t.total} 条</small>}
                        </td>
                        <td data-label="最近更新">{dateLabel(t.last_at)}</td>
                        <td data-label="原因与处理">
                          {t.reason && <small className="staff-gap">{t.reason}</small>}
                          <button
                            className="button secondary small"
                            type="button"
                            onClick={() => onNavigate(destination(t, period))}
                          >
                            {t.source
                              ? '人工接手'
                              : t.kind === 'bank' || t.kind === 'accrual'
                                ? '查看资料导入'
                                : '查看原任务'}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </section>
      {data && (
        <section className="admin-staff" aria-label="AI 用量与费用">
          <div className="staff-line">
            <h2>AI 用量与费用</h2>
            <span>{period} · 人民币</span>
          </div>
          <p>
            已报用量只统计完整返回的输入和输出。已核定与仅估算分列，额度占用含预留和跨月结转，费用未知的记录仍需核对。
          </p>
          {!usage.length ? (
            <p>暂无在用单位。</p>
          ) : (
            <div className="staff-scroll">
              <table aria-label="单位用量与费用">
                <thead>
                  <tr>
                    <th>单位</th>
                    <th>请求与用量</th>
                    <th>已核定 / 仅估算</th>
                    <th>未知记录</th>
                    <th>额度占用 / 月限额</th>
                    <th>管理</th>
                  </tr>
                </thead>
                <tbody>
                  {usage.map((row) => (
                    <tr key={row.company_id}>
                      <th scope="row">{row.company_name}</th>
                      <td data-label="请求与用量">
                        {row.runs} 次
                        <small>
                          {row.tokens === null
                            ? '无完整用量'
                            : formatTokenCount(row.tokens) + ' Token'}
                        </small>
                      </td>
                      <td data-label="费用">
                        已核定 {row.confirmed === null ? '—' : formatOperatingCost(row.confirmed)}
                        <small>
                          仅估算 {row.estimated === null ? '—' : formatOperatingCost(row.estimated)}
                        </small>
                      </td>
                      <td
                        data-label="未知记录"
                        className={row.unknown_cost || row.unknown_tokens ? 'staff-gap' : ''}
                      >
                        <span>用量未知 {row.unknown_tokens} 笔</span>
                        <small className={row.unknown_cost ? 'staff-gap' : ''}>
                          费用未知 {row.unknown_cost} 笔
                        </small>
                      </td>
                      <td data-label="额度占用">
                        {formatOperatingCost(row.exposure)}
                        <small>结转 {formatOperatingCost(row.carried)}</small>
                        <small>
                          月限额 {row.limit === null ? '未启用' : formatOperatingCost(row.limit)}
                        </small>
                      </td>
                      <td data-label="管理">
                        <button
                          className="button secondary small"
                          type="button"
                          onClick={() =>
                            onNavigate(
                              '/admin/organizations/' +
                                encodeURIComponent(row.company_id) +
                                '?tab=ai&period=' +
                                period,
                            )
                          }
                        >
                          查看用量与预算
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </>
  );
}
