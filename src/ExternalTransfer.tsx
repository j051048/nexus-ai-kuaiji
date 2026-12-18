import { useEffect, useState } from 'react';
import type { Session } from './types';
import { api, apiBlob, errorMessage } from './api';
import { currentEpoch, isCurrentScope } from './request-scope';

const actions = {
  archive: '完成归档并授权交接',
  handover: '登记交接',
  unknown: '登记结果待核实',
  receipt: '登记外部回执',
  verify: '确认回执已核实',
};
type Stage = keyof typeof actions;
const stages: Record<Stage, string> = {
  archive: '已归档，待交接',
  unknown: '结果待核实，请先查原系统，勿重送',
  handover: '已对外交接',
  receipt: '回执待复核',
  verify: '外部回执已核实',
};
type Transfer = {
  report_id: string | null;
  report_version: number | null;
  revision: number;
  complete: boolean;
  actions: Stage[];
  stage: Stage | null;
  history: {
    id: string;
    stage: Stage;
    actor_id: string;
    created_at: string;
    note: string;
    authorization: {
      recipient: string;
      source: string;
      reference: string;
      requires_receipt: boolean;
    };
    filename?: string;
    external_number?: string;
    event_time?: string;
  }[];
};

async function encode(file: File) {
  if (!file.size || file.size > 3_000_000) throw new Error('请上传非空原件，最大 3 MB');
  const bytes = new Uint8Array(await file.arrayBuffer());
  let data = '';
  for (let start = 0; start < bytes.length; start += 8192)
    data += String.fromCharCode(...bytes.subarray(start, start + 8192));
  return btoa(data);
}

export function ExternalTransfer({ session, bookId }: { session: Session; bookId: string }) {
  const path = '/books/' + encodeURIComponent(bookId) + '/delivery/external-transfer';
  const [state, set] = useState<Transfer>();
  const [error, fail] = useState('');
  const [busy, lock] = useState(false);
  const [refresh, reload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    fail('');
    set(undefined);
    api<Transfer>(path, session, { signal: controller.signal, force: true })
      .then((x) => {
        if (!controller.signal.aborted) set(x);
      })
      .catch((e) => {
        if (!controller.signal.aborted) fail(errorMessage(e));
      });
    return () => controller.abort();
  }, [session, path, refresh]);

  async function submit(stage: Stage, data: FormData) {
    if (!state || busy || !state.actions.includes(stage)) return;
    const epoch = currentEpoch();
    const body: Record<string, unknown> = {
      stage,
      report_id: state.report_id,
      report_version: state.report_version,
      expected_revision: state.revision,
      note: data.get('note'),
    };
    fail('');
    lock(true);
    try {
      if (stage === 'archive') {
        Object.assign(body, {
          source: data.get('source'),
          recipient: data.get('recipient'),
          reference: data.get('reference'),
          requires_receipt: data.get('policy') === 'required',
        });
      }
      if (stage === 'receipt' || stage === 'handover') {
        const file = data.get('original');
        if (
          !(file instanceof File) ||
          !data.get('time') ||
          !String(data.get('number') || '').trim()
        )
          throw new Error('请填外部流水号、时间并选择原件');
        body.external_number = data.get('number');
        body.event_time = new Date(String(data.get('time'))).toISOString();
        body.filename = file.name;
        body.original = await encode(file);
      }
      if (!isCurrentScope(epoch)) return;
      const value = await api<Transfer>(path, session, { method: 'POST', body });
      if (isCurrentScope(epoch)) set(value);
    } catch (e) {
      if (isCurrentScope(epoch)) fail(errorMessage(e));
    } finally {
      lock(false);
    }
  }

  async function download(suffix: string, name: string) {
    fail('');
    lock(true);
    try {
      const blob = await apiBlob(path + suffix, session);
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = name;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    } catch (e) {
      fail(errorMessage(e));
    } finally {
      lock(false);
    }
  }
  const first = state?.history[0]?.authorization;
  const action = state?.actions.find((x) => x !== 'unknown');
  return (
    <section className="lw-section" aria-label="对外资料交接">
      <div className="lw-section-head">
        <h3>
          {state?.stage ? stages[state.stage] : '资料归档'}
          {state?.complete ? ' · 已办结' : ''}
        </h3>
        <button
          type="button"
          className="button secondary"
          disabled={busy}
          onClick={() => reload((x) => x + 1)}
        >
          刷新
        </button>
      </div>
      {error && (
        <p role="alert" className="dw-alert">
          {error}
        </p>
      )}
      {!state && !error && <p>正在读取交接记录…</p>}
      {state && !state.report_id && <p>暂无已发布报表。请先复核报表并发布。</p>}
      {state?.report_id && (
        <>
          <p>
            已发布报表 第 {state.report_version} 版{' '}
            {first && (
              <>
                {' '}
                · {first.recipient} · {first.source} · {first.reference} ·{' '}
                {first.requires_receipt ? '须核实外部回执' : '按批准规则无需回执'}
              </>
            )}
          </p>
          {state.stage === 'archive' && action === 'handover' && (
            <button
              type="button"
              className="button secondary"
              disabled={busy}
              onClick={() =>
                void download(
                  '/' + encodeURIComponent(state.history[0].id) + '/report',
                  '交接报表.xlsx',
                )
              }
            >
              下载已授权报表
            </button>
          )}
          {state.history.map((item) => (
            <p key={item.id}>
              <strong>{stages[item.stage]}</strong> ·{' '}
              {new Date(item.created_at).toLocaleString('zh-CN')} · {item.note}
              {item.filename && (
                <>
                  {' '}
                  · {item.external_number} ·{' '}
                  {item.event_time && new Date(item.event_time).toLocaleString('zh-CN')}{' '}
                  <button
                    className="button secondary"
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void download('/' + encodeURIComponent(item.id) + '/original', item.filename!)
                    }
                  >
                    查看原件
                  </button>
                </>
              )}
            </p>
          ))}
          {!action && !state.complete && (
            <p>
              {state.stage === 'receipt' || !state.stage
                ? '请由财务主管核对办理。'
                : '请由获授权的档案员核对办理。'}
            </p>
          )}
          {action && (
            <form
              key={state.revision}
              className="lw-form"
              onSubmit={(e) => {
                e.preventDefault();
                const choice = (e.nativeEvent as SubmitEvent).submitter?.getAttribute('value');
                void submit(
                  choice === 'unknown' ? 'unknown' : action,
                  new FormData(e.currentTarget),
                );
              }}
            >
              <fieldset disabled={busy} className="lw-form-grid">
                {action === 'archive' && (
                  <>
                    <label className="dw-field">
                      交接渠道
                      <input name="source" required maxLength={100} placeholder="如 集团 OA" />
                    </label>
                    <label className="dw-field">
                      接收单位
                      <input name="recipient" required maxLength={100} />
                    </label>
                    <label className="dw-field">
                      业务编号
                      <input name="reference" required maxLength={100} />
                    </label>
                    <label className="dw-field">
                      回执要求
                      <select name="policy">
                        <option value="required">必须取得外部回执</option>
                        <option value="optional">已批准无需回执，说明中填写依据</option>
                      </select>
                    </label>
                  </>
                )}
                {(action === 'receipt' || action === 'handover') && (
                  <>
                    <label className="dw-field">
                      外部流水号
                      <input name="number" maxLength={100} />
                    </label>
                    <label className="dw-field">
                      {action === 'receipt' ? '回执' : '交接'}时间
                      <input name="time" type="datetime-local" />
                    </label>
                    <label className="dw-field">
                      凭据原件（最大 3 MB）
                      <input name="original" type="file" accept=".csv,.xlsx,.pdf,.png,.jpg,.jpeg" />
                    </label>
                  </>
                )}
                <label className="dw-field">
                  {action === 'verify' ? '原件核对意见' : '办理说明'}
                  <input required name="note" minLength={3} maxLength={1000} />
                </label>
              </fieldset>
              <button type="submit" value={action} disabled={busy} className="button primary">
                {actions[action]}
              </button>
              {state.actions.includes('unknown') && (
                <button type="submit" value="unknown" disabled={busy} className="button secondary">
                  {actions.unknown}
                </button>
              )}
            </form>
          )}
        </>
      )}
    </section>
  );
}
