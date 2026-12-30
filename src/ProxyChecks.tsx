import { useState, useEffect, useRef } from 'react';
import { api, apiBlob } from './api';
import type { Session } from './types';
import type { WriteoffReceipt, WriteoffOpenItem, WriteoffOverview } from './writeoff-types';
import { useScopedQuery } from './useScopedQuery';
import { yuan } from './intake-progress';

type Proof = {
  document_id: string;
  attachment_id: string;
  version: number;
  document_no: string;
  summary: string;
  counterparty: string;
  total_amount_cents: number;
  filename: string;
};
type Checks = {
  book_id: string;
  can_confirm: boolean;
  can_link: boolean;
  links: {
    receipt_id: string;
    item_id: string;
    document_id: string;
    version: number;
    attachment_id: string;
    summary: string;
  }[];
  proofs: Proof[];
  confirmed: {
    receipt_id: string;
    item_id: string;
    document_no: string;
    version: number;
    confirmed_by: string;
    reason: string;
    created_at: string;
    active: boolean;
  }[];
};
export default function ProxyChecks({
  overview,
  focusReceipt,
  poolOrigin,
  session,
  prepare,
  busy,
  run,
}: {
  overview: WriteoffOverview;
  focusReceipt?: string;
  poolOrigin?: { exception_id: string; version: number };
  session: Session;
  prepare: (r: WriteoffReceipt, i: WriteoffOpenItem) => void;
  busy: boolean;
  run: (work: () => Promise<void>) => Promise<void>;
}) {
  const url = '/writeoff/proxy-checks?book_id=' + encodeURIComponent(overview.book_id);
  const { data, loading, error, reload } = useScopedQuery(
    (signal) => api<Checks>(url, session, { signal, force: true }),
    session.scope_key + url,
  );
  const [receipt, setReceipt] = useState(focusReceipt ?? '');
  const [item, setItem] = useState('');
  const [attachment, setAttachment] = useState('');
  const [reason, setReason] = useState('');
  const [note, say] = useState('');
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const eligible = overview.receipts.filter(
    (r) =>
      (!focusReceipt || r.id === focusReceipt) &&
      r.direction === 'in' &&
      ['unmatched', 'ambiguous'].includes(r.state) &&
      r.contract_no,
  );
  const receivables = overview.open_items.filter((i) => i.kind === 'receivable');
  const row = eligible.find((r) => r.id === receipt);
  const association = data?.links?.find((c) => c.receipt_id === receipt);
  const linked = data?.can_confirm ? association : undefined;
  const selectedItem = linked?.item_id ?? item;
  const selectedAttachment = linked?.attachment_id ?? attachment;
  const check = data?.confirmed.find((c) => c.receipt_id === receipt);
  const bound = (check?.active ? check.item_id : linked?.item_id) ?? '';
  const missingId = bound && !receivables.some((i) => i.id === bound) ? bound : '';
  const pinned = useScopedQuery(
    async (signal) => {
      if (!missingId) return null;
      const params = new URLSearchParams({
        book_id: overview.book_id,
        ids: missingId,
        kind: 'receivable',
      });
      const response = await api<{ items: WriteoffOpenItem[] }>(
        '/writeoff/open-items?' + params.toString(),
        session,
        { signal, force: true },
      );
      return response.items.find((i) => i.id === missingId && i.kind === 'receivable') ?? null;
    },
    session.scope_key + url + ':' + missingId,
  );
  if (missingId && pinned.data?.id === missingId) receivables.push(pinned.data);
  const debt = receivables.find((i) => i.id === (check?.active ? bound : selectedItem));
  const proof = data?.proofs.find((p) => p.attachment_id === selectedAttachment);
  const ready =
    !!row &&
    !!debt &&
    !!proof &&
    reason.trim().length >= 4 &&
    !!(data?.can_link || data?.can_confirm) &&
    debt.remaining_cents >= row.amount_cents &&
    debt.counterparty_name !== row.counterparty_name &&
    proof.counterparty === debt.counterparty_name &&
    proof.total_amount_cents === debt.amount_cents &&
    (!data?.can_confirm ||
      (!!association &&
        selectedItem === association.item_id &&
        selectedAttachment === association.attachment_id &&
        proof.version === association.version &&
        proof.document_id === association.document_id));
  function clear() {
    setReason('');
    say('');
    setAttachment('');
    setItem('');
  }
  async function submit() {
    if (!ready) return;
    say('');
    try {
      const linking = data?.can_link && !data?.can_confirm;
      await api(
        linking
          ? '/writeoff/proxy-checks/link?book_id=' + encodeURIComponent(overview.book_id)
          : url,
        session,
        {
          method: 'POST',
          body: {
            receipt_id: receipt,
            pool_origin: poolOrigin,
            item_id: selectedItem,
            attachment_id: selectedAttachment,
            document_id: proof.document_id,
            version: proof.version,
            reason: reason.trim(),
          },
        },
      );
      if (mounted.current) {
        clear();
        say(
          linking ? '已关联回单、应收与原件，请出纳核实。' : '已核实，交核算会计办理。尚未核销。',
        );
        reload();
      }
    } catch (e) {
      if (mounted.current) {
        say('请刷新核实记录，确认结果后再办理。');
        reload();
      }
      throw e;
    }
  }
  async function download(p: Proof) {
    const blob = await apiBlob(
      '/books/' +
        encodeURIComponent(overview.book_id) +
        '/documents/' +
        encodeURIComponent(p.document_id) +
        '/attachments/' +
        encodeURIComponent(p.attachment_id) +
        '/content',
      session,
    );
    if (!mounted.current) return;
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = p.filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
  return (
    <section className="wo-proof">
      <p>
        付款人和应收客户不同时，复核会计先关联回单、应收与已审核的代付原件。出纳核实后交核算会计办理，记账后扣减余额。
      </p>
      {note && <p role="status">{note}</p>}
      {loading ? (
        <p>正在检查当前权限…</p>
      ) : error || !data || data.book_id !== overview.book_id ? (
        <p role="alert">读取失败，请重新核实权限。</p>
      ) : (
        <>
          <button
            className="rw-btn"
            disabled={busy}
            onClick={() => {
              clear();
              reload();
            }}
          >
            刷新核实记录
          </button>
          {row && debt && (
            <p>
              应收客户 {debt.counterparty_name} · 原应收 {debt.amount} 元 · 未核销 {debt.remaining}{' '}
              元 · 回单 {row.amount} 元。
              {debt.remaining_cents < row.amount_cents
                ? '回单超出余额，请核对分摊。'
                : '本次核销后预计剩余 ' + yuan(debt.remaining_cents - row.amount_cents) + ' 元。'}
            </p>
          )}
          {missingId && !pinned.loading && !pinned.data && (
            <p role="alert">暂时无法核实关联应收，请刷新核实记录。</p>
          )}
          {!eligible.length ? (
            <p>
              {focusReceipt
                ? '这张回单缺少合同号或已处理，请核对原回单和待办状态。'
                : '暂无带合同号的未匹配收款回单。'}
            </p>
          ) : (
            <fieldset disabled={busy || overview.period_locked}>
              <label>
                收款回单
                <select
                  value={receipt}
                  disabled={!!focusReceipt}
                  onChange={(e) => {
                    clear();
                    setReceipt(e.target.value);
                  }}
                >
                  <option value="">请选择</option>
                  {eligible.map((r) => (
                    <option value={r.id} key={r.id}>
                      {r.receipt_no} · {r.counterparty_name} · {r.amount} 元 · {r.contract_no}
                    </option>
                  ))}
                </select>
              </label>
              {linked &&
                !pinned.loading &&
                (!debt || !proof || proof.version !== linked.version) && (
                  <p role="alert">关联应收或原件已变化，请刷新并联系复核会计重新核对。</p>
                )}
              {row && check?.active ? (
                <>
                  <p>
                    {check.document_no} v{check.version} · 核实人 {check.confirmed_by} ·{' '}
                    {check.reason}
                  </p>
                  {!data.can_confirm && overview.permissions.edit && (
                    <button
                      type="button"
                      className="rw-btn"
                      disabled={!debt || debt.remaining_cents < row.amount_cents}
                      onClick={() => {
                        const i = receivables.find((v) => v.id === check.item_id);
                        if (i) prepare(row, i);
                      }}
                    >
                      按核实依据办理核销
                    </button>
                  )}
                </>
              ) : row && (data.can_confirm || data.can_link) ? (
                <>
                  <p>
                    {association?.summary || (
                      <>
                        合同 {row.contract_no} · {row.counterparty_name}代付 · 回单 {row.receipt_no}
                      </>
                    )}
                  </p>
                  {data.can_confirm && !association && (
                    <p>该回单尚未关联有效依据，请联系复核会计核对后再办理。</p>
                  )}
                  <label>
                    对应应收
                    <select
                      value={selectedItem}
                      disabled={data.can_confirm && !!association}
                      onChange={(e) => {
                        setItem(e.target.value);
                        setAttachment('');
                        setReason('');
                      }}
                    >
                      <option value="">请选择</option>
                      {receivables
                        .filter(
                          (i) =>
                            i.remaining_cents >= row.amount_cents &&
                            i.counterparty_name !== row.counterparty_name,
                        )
                        .map((i) => (
                          <option key={i.id} value={i.id}>
                            {i.counterparty_name} · {i.original_date} · 余额 {i.remaining} 元 ·{' '}
                            {i.id.slice(-6)}
                          </option>
                        ))}
                    </select>
                  </label>
                  <label>
                    已审核的代付依据
                    <select
                      value={selectedAttachment}
                      disabled={data.can_confirm && !!association}
                      onChange={(e) => {
                        setAttachment(e.target.value);
                        setReason('');
                      }}
                    >
                      <option value="">请选择收入确认单原件</option>
                      {data.proofs
                        .filter(
                          (p) =>
                            p.counterparty === debt?.counterparty_name &&
                            p.total_amount_cents === debt?.amount_cents,
                        )
                        .map((p) => (
                          <option key={p.attachment_id} value={p.attachment_id}>
                            {p.document_no} v{p.version} · {p.filename} ·{' '}
                            {yuan(p.total_amount_cents)} 元
                          </option>
                        ))}
                    </select>
                  </label>
                  {proof && (
                    <div>
                      {proof.summary}{' '}
                      <button
                        type="button"
                        className="rw-btn"
                        onClick={() => void run(() => download(proof))}
                      >
                        下载核对原件
                      </button>
                    </div>
                  )}
                  <label>
                    {data.can_confirm ? '核实说明' : '关联依据'}
                    <input
                      maxLength={300}
                      value={reason}
                      onChange={(e) => setReason(e.target.value)}
                      placeholder="向谁核实、依据是什么"
                    />
                  </label>
                  <button
                    className="rw-action"
                    type="button"
                    disabled={!ready}
                    onClick={() => void run(submit)}
                  >
                    {data.can_confirm ? '确认代付依据' : '审核关联并交出纳核实'}
                  </button>
                </>
              ) : (
                row && <p>尚无有效依据，请联系出纳核实。</p>
              )}
            </fieldset>
          )}
        </>
      )}
    </section>
  );
}
