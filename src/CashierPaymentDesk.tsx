import { useCallback, useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import type { Session } from './types';

type DeskSource = {
  id: string;
  source_key: string;
  source_type: string;
  source_ref: string;
  supplier_name: string;
  payee_account_masked: string;
  approval_status: string;
  source_status: string;
  settlement_status: string;
  approved_amount_cents: number;
  paid_amount_cents: number;
  reserved_cents: number;
  available_cents: number;
  review_reason: string;
  blocked_reason: string;
  payable: boolean;
};

type Order = {
  id: string;
  payee: string;
  payee_account: string;
  amount_cents: number;
  status: string;
  maker_user_id: string;
  approver_user_id: string | null;
  escalated: number;
  reason: string;
  created_at: string;
  funding_source_id?: string | null;
  source?: DeskSource | null;
};

export interface PaymentDesk {
  book_id: string;
  period: string;
  roles: string[];
  permissions: { pay: boolean; approve_payment: boolean };
  orders: Order[];
  separation: string;
  funding_mode?: string;
  funding_roles?: string[];
  independent_reviewers?: { user_id: string; name: string }[];
  reviewer_hint?: string | null;
  sources?: DeskSource[];
}

const STATUS: Record<string, string> = {
  draft: '草稿',
  pending_approval: '待审批',
  approved: '已批准',
  queued_for_bank: '已送银行',
  submitted: '银行处理中',
  succeeded: '已成功',
  failed: '失败',
  bounced: '退票',
  bank_unknown: '银行结果未知',
};

const yuan = (cents: number) => (cents / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2 });

export const orderStatus = (order: Order) => STATUS[order.status] ?? order.status;

/** 收银台只能从已核准、未阻断且仍有余额的来源发起付款。 */
export function payableSources(sources: DeskSource[] | undefined): DeskSource[] {
  return (sources ?? []).filter((source) => source.payable && !source.blocked_reason);
}

/** 审批按钮的唯一判据：有放款能力、不是制单人、且当前状态确实等审批。 */
export function canApprove(desk: PaymentDesk | null, order: Order, userId: string): boolean {
  if (!desk || !desk.permissions.approve_payment) return false;
  if (order.status !== 'pending_approval') return false;
  return order.maker_user_id !== userId;
}

/** 制单/提交同理：有付钱能力，且这笔单还是自己的草稿。 */
export function canSubmit(desk: PaymentDesk | null, order: Order, userId: string): boolean {
  if (!desk || !desk.permissions.pay) return false;
  if (order.status !== 'draft') return false;
  return order.maker_user_id === userId;
}

export function CashierPaymentDesk({ session, bookId }: { session: Session; bookId: string }) {
  const [desk, setDesk] = useState<PaymentDesk | null>(null);
  const [failure, setFailure] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [payee, setPayee] = useState('');
  const [account, setAccount] = useState('');
  const [amount, setAmount] = useState('');
  const [sourceId, setSourceId] = useState('');

  const load = useCallback(() => {
    api<PaymentDesk>(`/treasury/payment-desk?book_id=${encodeURIComponent(bookId)}`, session)
      .then((raw) => {
        setDesk(raw);
        setFailure('');
      })
      .catch((error) => {
        setDesk(null);
        setFailure(errorMessage(error));
      });
  }, [session, bookId]);

  useEffect(() => {
    load();
  }, [load]);

  async function act(path: string, body: Record<string, unknown>, ok: string) {
    setBusy(true);
    setFailure('');
    setNotice('');
    try {
      await api(path, session, { method: 'POST', body });
      setNotice(ok);
      load();
    } catch (error) {
      setFailure(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  async function create() {
    const cents = Math.round(Number(amount.replace(/,/g, '')) * 100);
    if (!payee.trim() || !account.trim() || !Number.isFinite(cents) || cents <= 0) {
      setFailure('请填写收款人、账号与大于 0 的金额（元）。');
      return;
    }
    if (desk?.funding_mode === 'explicit' && !sourceId) {
      setFailure('请选择已核准的付款来源后再创建付款指令。');
      return;
    }
    const idempotency = `${bookId}:${payee.trim()}:${account.trim()}:${cents}`;
    setBusy(true);
    setFailure('');
    setNotice('');
    try {
      const created = await api<Order>('/treasury/payment-orders', session, {
        method: 'POST',
        body: {
          book_id: bookId,
          period: desk?.period ?? '',
          payee: payee.trim(),
          payee_account: account.trim(),
          amount_cents: cents,
          idempotency_key: idempotency,
          funding_source_id: sourceId || undefined,
        },
      });
      setNotice(`付款指令已创建（${created.status === 'draft' ? '草稿' : created.status}）。`);
      setPayee('');
      setAccount('');
      setAmount('');
      setSourceId('');
      load();
    } catch (error) {
      setFailure(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  const userId = session.user_id;
  return (
    <section aria-label="出纳付款审批台" aria-busy={busy}>
      <header>
        <h3>出纳付款审批台</h3>
        <button type="button" className="button secondary" onClick={load} disabled={busy}>
          刷新
        </button>
      </header>
      <p>
        <strong>钱账分离内控护栏：</strong>
        共享出纳专管待打款池、网银流水导入与回单核销（不开放修改总账凭证科目入口）；出纳制单与资金放款审批必须由不同岗位人员独立完成，大额打款自动触发升级审批。
      </p>
      {failure ? <p role="alert">{failure}</p> : null}
      {notice ? <p role="status">{notice}</p> : null}
      {desk ? (
        <>
          <p>
            我的岗位：{desk.roles.length ? desk.roles.join('、') : '无（仅按账套权限）'} · 制单
            {desk.permissions.pay ? '可用' : '不可用'} · 放款审批
            {desk.permissions.approve_payment ? '可用' : '不可用'}
          </p>
          {desk.reviewer_hint ? (
            <div role="status" className="lw-warn">
              <p>{desk.reviewer_hint}</p>
              <button type="button" className="button secondary" disabled={busy} onClick={load}>
                重新检查复核员
              </button>
            </div>
          ) : desk.independent_reviewers && desk.independent_reviewers.length > 0 ? (
            <p>
              合格复核员：
              {desk.independent_reviewers.map((item) => item.name).join('、')}
            </p>
          ) : null}
          {desk.sources && desk.sources.length > 0 ? (
            <section aria-label="核准来源（脱敏）">
              <h4>核准来源（收款信息已脱敏）</h4>
              <table>
                <caption>共 {desk.sources.length} 个付款来源</caption>
                <thead>
                  <tr>
                    <th scope="col">来源</th>
                    <th scope="col">收款人 / 脱敏账号</th>
                    <th scope="col">核准金额</th>
                    <th scope="col">已付</th>
                    <th scope="col">在途占用</th>
                    <th scope="col">剩余</th>
                    <th scope="col">状态 / 原因</th>
                  </tr>
                </thead>
                <tbody>
                  {desk.sources.map((source) => (
                    <tr key={source.id}>
                      <td>{source.source_ref || source.source_key}</td>
                      <td>
                        {source.supplier_name || '—'}
                        <br />
                        <small>{source.payee_account_masked || '缺少收款账号'}</small>
                      </td>
                      <td>{yuan(source.approved_amount_cents)}</td>
                      <td>{yuan(source.paid_amount_cents)}</td>
                      <td>{yuan(source.reserved_cents)}</td>
                      <td>{yuan(source.available_cents)}</td>
                      <td>{source.blocked_reason || source.review_reason || '可付款'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          ) : null}
          {desk.permissions.pay ? (
            <div>
              {desk.funding_mode === 'explicit' ? (
                <label>
                  发起来源
                  <select
                    aria-label="发起来源"
                    value={sourceId}
                    disabled={busy}
                    onChange={(event) => setSourceId(event.target.value)}
                  >
                    <option value="">请选择已核准来源</option>
                    {payableSources(desk.sources).map((source) => (
                      <option key={source.id} value={source.id}>
                        {source.source_ref || source.source_key} · {source.supplier_name} · 剩余{' '}
                        {yuan(source.available_cents)}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}
              <label>
                收款人
                <input value={payee} onChange={(event) => setPayee(event.target.value)} />
              </label>
              <label>
                收款账号
                <input value={account} onChange={(event) => setAccount(event.target.value)} />
              </label>
              <label>
                金额（元）
                <input
                  inputMode="decimal"
                  value={amount}
                  onChange={(event) => setAmount(event.target.value)}
                />
              </label>
              <button type="button" className="button secondary" disabled={busy} onClick={create}>
                创建付款指令
              </button>
            </div>
          ) : null}
          {desk.orders.length === 0 ? (
            <p>本期还没有付款指令。</p>
          ) : (
            <table>
              <caption>共 {desk.orders.length} 笔付款指令</caption>
              <thead>
                <tr>
                  <th scope="col">收款人</th>
                  <th scope="col">来源</th>
                  <th scope="col">金额</th>
                  <th scope="col">状态</th>
                  <th scope="col">操作</th>
                </tr>
              </thead>
              <tbody>
                {desk.orders.map((order) => (
                  <tr key={order.id}>
                    <td>{order.payee}</td>
                    <td>
                      {order.source ? (
                        <>
                          {order.source.source_ref || order.source.source_key}
                          <br />
                          <small>{order.source.payee_account_masked}</small>
                        </>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td>{yuan(order.amount_cents)}</td>
                    <td>
                      {orderStatus(order)}
                      {order.escalated ? ' · 需二级审批' : ''}
                    </td>
                    <td>
                      {canSubmit(desk, order, userId) ? (
                        <button
                          type="button"
                          className="button secondary"
                          disabled={busy}
                          onClick={() =>
                            act(
                              `/treasury/payment-orders/${order.id}/submit`,
                              {},
                              '已提交，等待资金审批人放款。',
                            )
                          }
                        >
                          提交审批
                        </button>
                      ) : null}
                      {canApprove(desk, order, userId) ? (
                        <button
                          type="button"
                          className="button secondary"
                          disabled={busy}
                          onClick={() =>
                            act(
                              `/treasury/payment-orders/${order.id}/approve`,
                              {},
                              '已批准放款；制单人与审批人不是同一人。',
                            )
                          }
                        >
                          批准放款
                        </button>
                      ) : null}
                      {order.status === 'pending_approval' &&
                      desk.permissions.approve_payment &&
                      order.maker_user_id === userId ? (
                        <span>本人制单，须由他人审批</span>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      ) : null}
    </section>
  );
}
