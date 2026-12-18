import { useCallback, useEffect, useState } from 'react';
import './closing-evidence.css';
import { api, ApiError } from './api';
import { scheduleSubpanel } from './subpanel-scheduler';
import type { Session } from './types';

type Authority = {
  confirmed: boolean;
  mode: 'internal' | 'tplus_voucher' | 'hybrid' | string;
  profile_id: string | null;
  profile_version: number | null;
  profile_fingerprint: string | null;
  source_of_truth: string;
};

type Evidence = {
  id: string;
  period: string;
  authority_mode: string;
  current_basis: boolean;
  source_system: string;
  source_object: string;
  source_id: string;
  source_version: string;
  content_fingerprint: string;
  amount_cents: number;
  status: string;
  created_at: string;
};

type Summary = {
  authority: Authority;
  period: string;
  book_id: string;
  can_bind: boolean;
  locked: boolean;
  closing_basis: string;
  closing_mode: string;
  closing_stage: string;
  closing_problem: string;
  evidence: Evidence[];
  status_counts: Record<string, number>;
  double_count_blocked: boolean;
  next_action: string;
};

const MODE_LABEL: Record<string, string> = {
  internal: '内部账簿',
  tplus_voucher: '外部 T+ 凭证',
  hybrid: '混合核对',
};

const STATUS_LABEL: Record<string, string> = {
  matched: '已登记，待核实过账',
  conflict: '冲突（内部已记账）',
  evidence_only: '仅核对（内部权威）',
  needs_review: '待人工确认',
};

function money(cents: number) {
  return (cents / 100).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

export function ClosingAuthorityPanel({
  session,
  bookId,
  period,
  expectedBasis,
  readOnly = false,
}: {
  session: Session;
  bookId: string;
  period: string;
  expectedBasis?: string | null;
  readOnly?: boolean;
}) {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [sourceSystem, setSourceSystem] = useState('tplus');
  const [sourceObject, setSourceObject] = useState('closing_voucher');
  const [sourceId, setSourceId] = useState('');
  const [sourceVersion, setSourceVersion] = useState('1');
  const [amount, setAmount] = useState('');
  const [details, setDetails] = useState('');
  const [reason, setReason] = useState('客户外部结转回执核对');

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setError('');
      try {
        const data = await scheduleSubpanel(
          () =>
            api<Summary>(
              `/periodic/closing/summary?book_id=${encodeURIComponent(bookId)}`,
              session,
              {
                signal,
              },
            ),
          signal,
        );
        if (signal?.aborted) return;
        if (
          data.book_id !== bookId ||
          data.period !== period ||
          !/^[a-f0-9]{64}$/.test(data.closing_basis) ||
          (expectedBasis !== undefined && data.closing_basis !== expectedBasis)
        ) {
          setSummary(null);
          setError('本期结转依据已变化，请重新读取办理结果。');
          return;
        }
        setSummary(data);
      } catch (caught) {
        if (signal?.aborted) return;
        setSummary(null);
        setError(caught instanceof ApiError ? caught.message : '结转权威信息读取失败');
      }
    },
    [bookId, session, period, expectedBasis],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  async function bind() {
    if (
      !summary?.can_bind ||
      readOnly ||
      summary.locked ||
      summary.book_id !== bookId ||
      summary.period !== period
    )
      return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      let parsed: unknown = {};
      try {
        parsed = JSON.parse(details || '{}');
      } catch {
        throw new Error('外部证据详情必须是合法 JSON');
      }
      const result = await api<Evidence & { replayed?: boolean }>(
        '/periodic/closing/evidence',
        session,
        {
          method: 'POST',
          body: {
            book_id: bookId,
            period,
            expected_basis: summary.closing_basis,
            source_system: sourceSystem,
            source_object: sourceObject,
            source_id: sourceId,
            source_version: sourceVersion,
            amount,
            reason,
            details: parsed,
          },
        },
      );
      setNotice(
        `${STATUS_LABEL[result.status] || result.status}：外部证据 ${result.source_id} / ${result.source_version}` +
          (result.replayed ? '（相同内容已登记，未重复）' : ''),
      );
      setSourceId('');
      setAmount('');
      setDetails('');
      setSourceVersion('1');
      setReason('客户外部结转回执核对');
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '登记失败');
    } finally {
      setBusy(false);
    }
  }

  const localSetup = summary?.closing_mode === 'internal' && !summary.authority.confirmed;
  return (
    <section className="closing-authority" aria-label="结转权威与外部证据">
      <header>
        <div>
          <h3>结转权威与外部证据</h3>
          <p>外部凭证只作核对，不生成第二张结转凭证；权威模式变化会使旧草稿复核失效。</p>
        </div>
        <button
          type="button"
          className="button secondary"
          onClick={() => void load()}
          disabled={busy}
        >
          刷新
        </button>
      </header>
      {error ? (
        <div className="inline-error" role="alert">
          {error}
        </div>
      ) : null}
      {notice ? <div className="inline-notice">{notice}</div> : null}
      {!summary ? (
        <p className="muted">{error ? '无法读取结转权威。' : '正在读取结转权威…'}</p>
      ) : (
        <>
          <div
            className={`closing-authority-banner ${summary.authority.confirmed || localSetup ? '' : 'warn'}`}
          >
            <strong>
              办理方式 ·
              {localSetup
                ? '内部账簿'
                : summary.authority.confirmed
                  ? MODE_LABEL[summary.authority.mode] || summary.authority.mode
                  : '未确认'}
            </strong>
            <span>
              {localSetup ? '依据已核准的账套启用设置' : summary.authority.source_of_truth}
            </span>
            {summary.authority.profile_version ? (
              <span>政策第 {summary.authority.profile_version} 版</span>
            ) : null}
          </div>

          <p role="status">
            <strong>
              {period} · {summary.closing_stage}
            </strong>
            　
            {summary.locked
              ? '本期已锁定，请从原记录发起更正。'
              : localSetup
                ? summary.next_action
                : readOnly || !summary.can_bind
                  ? '当前只读，请由获授权的复核会计办理。'
                  : summary.double_count_blocked
                    ? '回执只证明已登记，请另行核实 T+ 过账与结账。'
                    : summary.next_action}
          </p>
          {summary.closing_problem && <p>{summary.closing_problem}</p>}
          <div className="closing-evidence-list">
            <h4>已登记外部证据（{summary.evidence.length}）</h4>
            {summary.evidence.length === 0 ? (
              <p className="muted">尚无外部结转证据。未确认权威前，登记会被拒绝。</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>来源</th>
                    <th>编号/版本</th>
                    <th>金额</th>
                    <th>状态</th>
                    <th>登记时间</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.evidence.map((item) => (
                    <tr key={item.id}>
                      <td data-label="来源">
                        <span className="closing-evidence-value">
                          {item.source_system === 'tplus' ? 'T+' : item.source_system} /{' '}
                          {item.source_object === 'closing_voucher'
                            ? '结转凭证'
                            : item.source_object}
                        </span>
                      </td>
                      <td data-label="编号/版本">
                        <span className="closing-evidence-value">
                          {item.source_id} · v{item.source_version}
                        </span>
                      </td>
                      <td data-label="金额">
                        <span className="closing-evidence-value amount">
                          ¥{money(item.amount_cents)}
                        </span>
                      </td>
                      <td data-label="状态">
                        <span className={`evidence-status ${item.status}`}>
                          {item.current_basis
                            ? STATUS_LABEL[item.status] || item.status
                            : '历史依据'}
                        </span>
                      </td>
                      <td data-label="登记时间">
                        <span className="closing-evidence-value">
                          {item.created_at.slice(0, 16).replace('T', ' ')}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <fieldset
            className="closing-evidence-form"
            disabled={
              readOnly ||
              busy ||
              summary.can_bind !== true ||
              summary.locked ||
              !summary.authority.confirmed
            }
          >
            <legend>登记外部结转回执</legend>
            <label>
              外部编号
              <input
                value={sourceId}
                onChange={(event) => setSourceId(event.target.value)}
                maxLength={160}
                placeholder="如 CLOSE-2026-10-001"
              />
            </label>
            <label>
              版本
              <input
                value={sourceVersion}
                onChange={(event) => setSourceVersion(event.target.value)}
                maxLength={80}
              />
            </label>
            <label>
              金额（元）
              <input
                inputMode="decimal"
                value={amount}
                onChange={(event) => setAmount(event.target.value)}
                placeholder="0.00"
              />
            </label>
            <details>
              <summary>来源与附加信息（选填）</summary>{' '}
              <label>
                来源系统
                <input
                  value={sourceSystem}
                  onChange={(event) => setSourceSystem(event.target.value)}
                  maxLength={80}
                />
              </label>
              <label>
                来源对象
                <input
                  value={sourceObject}
                  onChange={(event) => setSourceObject(event.target.value)}
                  maxLength={120}
                />
              </label>
              <label className="wide">
                回执详情 JSON（选填）
                <textarea
                  placeholder={'示例：{"voucher":"记-001"}'}
                  value={details}
                  onChange={(event) => setDetails(event.target.value)}
                  rows={2}
                />
              </label>
            </details>
            <label className="wide">
              登记原因
              <input
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                maxLength={1000}
              />
            </label>
            <button
              type="button"
              className="button"
              onClick={() => void bind()}
              disabled={busy || !sourceId || !amount}
            >
              {busy ? '登记中…' : '登记外部证据'}
            </button>
          </fieldset>
          <p className="muted small">登记只记录回执与指纹；不会复核、记账、申报或向客户发送。</p>
        </>
      )}
    </section>
  );
}
