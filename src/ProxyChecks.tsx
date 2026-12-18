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
  session,
  prepare,
  busy,
  run,
}: {
  overview: WriteoffOverview;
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
  const [receipt, setReceipt] = useState('');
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
    (r) => r.direction === 'in' && ['unmatched', 'ambiguous'].includes(r.state) && r.contract_no,
  );
  const receivables = overview.open_items.filter((i) => i.kind === 'receivable');
  const row = eligible.find((r) => r.id === receipt);
  const debt = receivables.find((i) => i.id === item);
  const proof = data?.proofs.find((p) => p.attachment_id === attachment);
  const check = data?.confirmed.find((c) => c.receipt_id === receipt);
  const ready = !!row && !!debt && !!proof && reason.trim().length >= 4;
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
      await api(url, session, {
        method: 'POST',
        body: {
          receipt_id: receipt,
          item_id: item,
          attachment_id: attachment,
          document_id: proof.document_id,
          version: proof.version,
          reason: reason.trim(),
        },
      });
      if (mounted.current) {
        clear();
        say('已核实，交核算会计办理。尚未核销。');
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
        付款人和应收客户不同，请车队提供代付证明。出纳核实后由核算会计办理，复核过账后才扣减余额。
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
          {!eligible.length ? (
            <p>暂无带合同号的未匹配收款回单。</p>
          ) : (
            <fieldset disabled={busy || overview.period_locked}>
              <label>
                收款回单
                <select
                  value={receipt}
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
              {row && check?.active ? (
                <>
                  <p>
                    {check.document_no} v{check.version} · 核实人 {check.confirmed_by} ·{' '}
                    {check.reason}
                  </p>
                  {!data.can_confirm && (
                    <button
                      type="button"
                      className="rw-btn"
                      disabled={!receivables.some((i) => i.id === check.item_id)}
                      onClick={() => {
                        const i = receivables.find((v) => v.id === check.item_id);
                        if (i) prepare(row, i);
                      }}
                    >
                      按核实依据办理核销
                    </button>
                  )}
                </>
              ) : row && data.can_confirm ? (
                <>
                  <p>
                    请车队补齐收入确认单的代付原件。将下列内容写入摘要或审核意见，另一人审核通过后再选择。
                  </p>
                  <strong>
                    {row.contract_no} {row.counterparty_name}代付 {row.receipt_no}
                  </strong>
                  <label>
                    对应应收
                    <select
                      value={item}
                      onChange={(e) => {
                        setItem(e.target.value);
                        setAttachment('');
                        setReason('');
                      }}
                    >
                      <option value="">请选择</option>
                      {receivables
                        .filter((i) => i.remaining_cents >= row.amount_cents)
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
                      value={attachment}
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
                    核实说明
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
                    确认代付依据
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
