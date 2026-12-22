import { useEffect, useRef, useState } from 'react';
import { api, apiBlob, ApiError, errorMessage } from './api';
import { attachmentForm, prepareDirectUpload } from './upload-client';
import type { ArrearsDocumentDetail, FleetState } from './ledgers-types';
import type { Session } from './types';
import './fleet-settlement.css';

const labels: Record<string, string> = {
  cancel: '作废原单',
  request: '提交财务复核',
  review: '财务复核通过',
  return: '退回补件',
  authorize: '批准本次方案',
  sign: '提交补签',
  recheck: '复检补签通过',
  handoff: '生成交接清单',
  receive: '登记车队回执',
};
const instructions: Record<string, string> = {
  cancelled: '原单已作废，保留历次依据。需继续办理时，请核对来源后新建结算单。',
  new: '经办人上传业务说明或签字原件，并核对调整金额。',
  returned: '经办人按退回原因上传新材料，重新提交财务复核。',
  review: '财务复核人核对排班、金额和原件。资料不全请说明原因并退回。',
  leader: '请独立审批人核对例外依据及金额。制度不允许延期时，请退回补签。',
  pending_signature: '经办人上传新的本人签字原件。签字复检前不可交接。',
  recheck: '请财务复核人打开补签原件，核对本人签字。',
  ready: '由经办人生成交接清单，线下交给车队。',
  handed: '请把清单交给车队，取得书面确认后登记回执。',
  received: '已登记人工回执。收退款、车辆操作与凭证记账仍须另行办理。',
};

function yuan(n = 0) {
  return (n / 100).toFixed(2);
}

export function FleetSettlement({
  detail,
  state: s,
  session,
  bookId,
  onUpdate,
}: {
  detail: ArrearsDocumentDetail;
  state: FleetState;
  session: Session;
  bookId: string;
  onUpdate: (value: ArrearsDocumentDetail | null, error?: string) => void;
}) {
  const [kind, setKind] = useState(s.kind ?? 'regular');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [stale, setStale] = useState(false);
  const focus = useRef<HTMLElement>(null);
  useEffect(() => {
    focus.current?.scrollIntoView({ block: 'nearest' });
  }, []);
  const request = s.actions.includes('request');
  const sign = s.actions.includes('sign');
  const path = '/books/' + bookId + '/arrears/documents/' + detail.id;
  const files = '/books/' + bookId + '/documents/' + detail.id + '/attachments';
  async function run(operation: () => Promise<void>, readOnly = false) {
    if (busy) return;
    setBusy(true);
    setError('');
    let saved = false;
    try {
      await operation();
      if (!readOnly) {
        saved = true;
        const fresh = await api<ArrearsDocumentDetail>(path, session);
        onUpdate(fresh);
      }
    } catch (err) {
      if (err instanceof ApiError && [403, 404].includes(err.status)) {
        onUpdate(null, errorMessage(err));
      } else {
        const uncertain = saved || !(err instanceof ApiError) || err.status >= 500;
        setStale(!readOnly && (uncertain || err.status === 409));
        setError(
          uncertain && !readOnly
            ? '办理结果待确认，请重新查看原单，勿重复操作。'
            : errorMessage(err),
        );
      }
    } finally {
      setBusy(false);
    }
  }

  function submit(form: HTMLFormElement, action: string) {
    const data = new FormData(form);
    const field = (k: string) => String(data.get(k) ?? '').trim();
    const body = {
      action,
      expected_revision: s.revision,
      expected_version: detail.version,
      note: field('note'),
      ...((request || sign) && { evidence: field('evidence'), signer: field('signer') }),
      ...(request && {
        kind,
        effective: field('effective') || null,
        due: field('due') || null,
        policy_ref: field('policy_ref'),
        waiver: field('waiver') || '0',
        deposit: field('deposit') || '0',
        offset: field('offset') || '0',
        deposit_ref: field('deposit_ref'),
        replacement: field('replacement'),
      }),
      ...(action === 'authorize' && { allow_deferred: data.has('deferred') }),
      ...(action === 'receive' && { receipt: field('receipt') }),
    };
    void run(async () => {
      await api(path + '/fleet', session, { method: 'POST', body });
    });
  }

  function download(file: { id: string; filename: string }) {
    void run(async () => {
      const blob = await apiBlob(files + '/' + encodeURIComponent(file.id) + '/content', session);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = file.filename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    }, true);
  }

  return (
    <section aria-label="车队结算办理" className="fleet-settle" ref={focus}>
      <header>
        <h4>{s.handoff_id ? '车队交接清单' : '车队结算办理'}</h4>
        <span role="status">{s.label}</span>
      </header>
      <p>
        {detail.arrears?.customer_name} · {detail.document_no} · {detail.period}
      </p>
      <p>
        {instructions[s.state]}{' '}
        {s.due && !['received', 'cancelled'].includes(s.state) && (
          <strong>
            {s.overdue ? '已逾期 · ' : '期限 '}
            {s.due}
          </strong>
        )}
      </p>
      <details>
        <summary>规费来源与余额（{detail.arrears?.aging_snapshot?.fee_items?.length} 笔）</summary>
        {detail.arrears?.aging_snapshot?.fee_items?.map((item) => (
          <p key={item.receivable_id}>
            {item.period} · {item.vehicle_name} · {item.driver_name}　原应收{' '}
            {item.original_cents == null ? '待核' : yuan(item.original_cents)}　已收{' '}
            {item.paid_cents == null ? '待核' : yuan(item.paid_cents)}　余欠{' '}
            {item.amount_cents == null ? '待核' : yuan(item.amount_cents)}
          </p>
        ))}
      </details>
      {s.revision > 0 && (
        <>
          <p>
            {s.kind_name} · {s.effective} · {s.vehicle} / {s.contract}{' '}
            {s.replacement && ' → ' + s.replacement}
          </p>
          <dl>
            {(
              [
                ['应收', s.gross],
                ['已收', s.paid],
                [
                  ['pending_signature', 'recheck', 'ready', 'handed', 'received'].includes(s.state)
                    ? '批准减免'
                    : '申请减免',
                  s.waiver,
                ],
                ['可用保证金', s.deposit],
                ['抵扣', s.offset],
                ['应退', s.refund],
                ['应补', s.due_amount],
              ] as const
            ).map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{yuan(value)}</dd>
              </div>
            ))}
          </dl>
          <p>
            方案试算（元） ·
            应补按应收扣除已收、减免、抵扣计算，应退为抵扣后剩余保证金。涉及调整须另行核算。
          </p>
          <p>
            本人签字　{s.signer || '未签'}　审批依据　{s.policy_ref || '无'}　保证金凭据　
            {s.deposit_ref || '无'}
          </p>
          <p>业务说明　{s.request_note}</p>
          {s.rule && <p>延期补签口径 · 第 {s.rule.version} 版</p>}
          {s.note !== s.request_note && (
            <p>
              <b>最近意见　</b>
              {s.note}
            </p>
          )}
          {s.handoff_id && (
            <p>
              清单编号　{s.handoff_id}　回执　{s.receipt || '待登记'}
            </p>
          )}
        </>
      )}
      {!!detail.attachments?.length && (
        <div className="lw-actions">
          {detail.attachments.map((f) => (
            <button key={f.id} type="button" disabled={busy} onClick={() => download(f)}>
              {f.id === s.signed_id ? '补签' : f.id === s.evidence ? '依据' : '原件'} · {f.filename}
            </button>
          ))}
        </div>
      )}

      {s.actions.length > 0 && (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            const trigger = (event.nativeEvent as SubmitEvent).submitter;
            if (trigger instanceof HTMLButtonElement) submit(event.currentTarget, trigger.value);
          }}
        >
          <fieldset disabled={busy || stale}>
            {(request || sign) && (
              <>
                <label>
                  上传本单原件
                  <input
                    type="file"
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      e.target.value = '';
                      if (file)
                        void run(async () => {
                          const direct = await prepareDirectUpload(
                            session,
                            file,
                            'document_attachment',
                          );
                          const result = await api<{ duplicate: boolean }>(
                            files + '?expected_version=' + detail.version,
                            session,
                            { method: 'POST', body: attachmentForm(file, direct) },
                          );
                          if (result.duplicate) setError('原件已存在，请核对本次依据。');
                        });
                    }}
                  />
                </label>
                <label>
                  本次依据
                  <select name="evidence" required defaultValue="">
                    <option value="">请选择原件</option>
                    {detail.attachments?.map((f) => (
                      <option value={f.id} key={f.id}>
                        {f.filename}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  本人签字姓名
                  <input
                    name="signer"
                    required={sign}
                    placeholder={sign ? '与原件一致' : '未签留空，须审批补签'}
                  />
                </label>
              </>
            )}
            {request && (
              <>
                <label>
                  业务类型
                  <select value={kind} onChange={(e) => setKind(e.target.value)}>
                    <option value="regular">常规结算</option>
                    <option value="swap">换车</option>
                    <option value="renew">续签</option>
                    <option value="termination">合同终止</option>
                    <option value="departure">离职</option>
                  </select>
                </label>
                <label>
                  生效日期
                  <input
                    type="date"
                    name="effective"
                    required
                    defaultValue={s.effective ?? detail.arrears?.as_of_date}
                  />
                </label>
                <label>
                  办理期限
                  <input type="date" name="due" required defaultValue={s.due} />
                </label>
                {['swap', 'renew'].includes(kind) && (
                  <label>
                    {kind === 'swap' ? '接续车辆编号' : '续签合同编号'}
                    <input name="replacement" required defaultValue={s.replacement} />
                  </label>
                )}
                <label>
                  申请减免（元）
                  <input inputMode="decimal" name="waiver" defaultValue={yuan(s.waiver)} />
                </label>
                <label>
                  可用保证金（元）
                  <input inputMode="decimal" name="deposit" defaultValue={yuan(s.deposit)} />
                </label>
                <label>
                  本次抵扣（元）
                  <input inputMode="decimal" name="offset" defaultValue={yuan(s.offset)} />
                </label>
                <label>
                  审批依据
                  <input
                    name="policy_ref"
                    defaultValue={s.policy_ref}
                    placeholder="制度条款或批准文件"
                  />
                </label>
                <label>
                  保证金凭据编号
                  <input name="deposit_ref" defaultValue={s.deposit_ref} />
                </label>
              </>
            )}
            {s.actions.includes('authorize') && !s.signer && (
              <label className="fleet-wide">
                <input type="checkbox" name="deferred" /> 依据上述制度允许延期补签，补签复检前不交接
              </label>
            )}
            {s.actions.includes('receive') && (
              <label>
                车队回执编号
                <input name="receipt" required minLength={3} />
              </label>
            )}
            {s.actions.includes('review') && (
              <p className="fleet-wide">
                金额或合同有误，请退回原系统更正。材料不齐请退回补件。涉及减免或延期时，复核通过后仍需独立审批。
              </p>
            )}
            <label className="fleet-wide">
              办理说明
              <input
                name="note"
                required
                minLength={3}
                maxLength={300}
                placeholder="说明业务原因、核对结果或退回时需补充的材料"
              />
            </label>
            <div className="lw-actions fleet-wide">
              {s.actions.map((action) => (
                <button
                  type="submit"
                  key={action}
                  value={action}
                  className={action === 'return' ? 'dw-button' : 'dw-button primary'}
                >
                  {labels[action]}
                </button>
              ))}
            </div>
          </fieldset>
        </form>
      )}
      {busy && <p>正在核对本单，请稍候…</p>}
      {error && (
        <p role="alert">
          {error}{' '}
          {stale && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void run(async () => setStale(false))}
            >
              重新查看
            </button>
          )}
        </p>
      )}
      {s.revision > 0 && (
        <details>
          <summary>办理记录（{s.revision}）</summary>
          {detail.ledger_events
            ?.filter((e) => e.action === 'fleet_step')
            .map((e) => (
              <p key={String(e.details?.revision)}>
                第 {String(e.details?.revision)} 次 · {labels[String(e.details?.step)]} ·{' '}
                {String(e.details?.note)} · {e.actor_id} · {e.created_at}
              </p>
            ))}
        </details>
      )}
    </section>
  );
}
