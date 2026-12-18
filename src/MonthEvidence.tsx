import { downloadCsv } from './csv';
import { useEffect, useRef, useState } from 'react';
import { api, apiBlob, errorMessage } from './api';
import type { Session } from './types';
import { money } from './writeoff-helpers';
import './month-evidence.css';

const titles = {
  adjustment: '规费差异与后续调整',
  paid: '月初核对 OA 与出管已付清单',
  workbook: '月末底稿核对',
  external: 'T+ 六表核对',
};
type Kind = keyof typeof titles;
type Result = {
  revision: number;
  kind: Kind;
  actor_id: string;
  step: string;
  owner?: string;
  target?: string;
  reason?: string;
  due?: string;
  status: 'overdue' | 'blocked' | 'ready' | 'pending_report' | 'signed' | 'stale';
  digest: string;
  errors: string[];
  scope?: string;
  report_version?: number;
  report_id?: string;
  split_basis?: string;
  blocks_detail?: {
    template: string;
    group: string;
    vehicle: string;
    debit: number;
    credit: number;
    cell: string;
  }[];
  blocks?: number;
  sheets?: number;
  rows: {
    account_id?: string;
    metric?: string;
    direction?: string;
    issue?: string;
    original_cents?: number;
    part?: string;
    sheet?: string;
    account: string;
    amount: number;
    internal?: number;
    line?: number;
    vehicle?: string;
    side?: string;
    group?: string;
  }[];
};
type Entry = {
  id: string;
  version: number;
  source_ref: string;
  invoice_status?: string;
  payment_date: string;
  supplier_name: string;
  amount_cents: number;
  status: string;
};
type State = Record<Kind, Result | null> & {
  book_id: string;
  period: string;
  company: string;
  advisory: boolean;
  manager: boolean;
  variances: { id: string; account: string; amount: number; internal: number }[];
  can_review: boolean;
  can_export?: boolean;
  can_edit: boolean;
  can_prepare_workbook: boolean;
  resubmit_paid: number[];
  policy: { version: number; required: string[] } | null;
  history: Pick<Result, 'kind' | 'revision' | 'step'>[];
  drafts?: { id: string; status: string; description: string }[];
  entries: Entry[];
  slips: {
    id: string;
    receipt_no: string;
    trade_date: string;
    counterparty_name: string;
    amount_cents: number;
  }[];
};
type Props = {
  session: Session;
  bookId: string;
  kind: Kind;
  reviewOnly?: boolean;
  onBusyChange?: (b: boolean) => void;
};
const labels = {
  overdue: '已到期，请回到规费差异待办处理',
  blocked: '有异常，修正后重传',
  ready: '待另一位复核会计签认',
  pending_report: '待补已发布内部报表',
  signed: '已独立签认',
  stale: '依据或授权变化，请重新核对',
};
type EvidenceProps = { session: Session; bookId: string };
type EntryTrace = {
  voucher_id: string;
  voucher_type: string;
  voucher_no: number;
  line_no: number;
  description: string;
  debit_cents: number;
  credit_cents: number;
  documents: { id: string; number: string }[];
};
type Original = { id: string; filename: string; sha256: string };

function AccountTrace({
  session,
  bookId,
  report,
  account,
}: { report: string; account: string } & EvidenceProps) {
  const [lines, setLines] = useState<EntryTrace[] | null>(null);
  const [docs, setDocs] = useState<Record<string, Original[]>>({});
  const [error, fail] = useState('');
  const [busy, pending] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const path = '/books/' + encodeURIComponent(bookId);
  async function read(doc?: string, file?: Original) {
    if (busy) return;
    const controller = new AbortController();
    request.current = controller;
    const opts = { signal: controller.signal, force: true };
    pending(true);
    fail('');
    try {
      if (!doc) {
        const result = await api<{ entries: EntryTrace[] }>(
          path +
            '/month-evidence/readback-trace/' +
            encodeURIComponent(report) +
            '/' +
            encodeURIComponent(account),
          session,
          opts,
        );
        setLines(result.entries);
      } else {
        const url = path + '/documents/' + encodeURIComponent(doc);
        if (!file) {
          const d = await api<{ attachments: Original[] }>(url, session, opts);
          setDocs((prev) => ({ ...prev, [doc]: d.attachments }));
        } else {
          const blob = await apiBlob(
            url + '/attachments/' + encodeURIComponent(file.id) + '/content',
            session,
            opts,
          );
          const hash = await crypto.subtle.digest('SHA-256', await blob.arrayBuffer());
          if (controller.signal.aborted) return;
          if (
            Array.from(new Uint8Array(hash), (v) => v.toString(16).padStart(2, '0')).join('') !==
            file.sha256
          )
            throw new Error('原件校验失败，未下载');
          const link = document.createElement('a');
          link.href = URL.createObjectURL(blob);
          link.download = file.filename;
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        }
      }
    } catch (e) {
      setLines(null);
      setDocs({});
      fail(errorMessage(e));
    } finally {
      pending(false);
    }
  }
  return (
    <div>
      <button
        type="button"
        disabled={busy}
        onClick={() => {
          if (lines) {
            setLines(null);
            setDocs({});
          } else void read();
        }}
      >
        {busy ? '读取中…' : lines ? '收起凭证' : '查凭证'}
      </button>
      {error && <span role="alert">{error}</span>}
      {lines?.length === 0 && <p>本期无发生额，请查期初。</p>}
      {lines?.map((e) => (
        <div key={e.voucher_id + '-' + e.line_no}>
          <p>
            {e.voucher_type}-{e.voucher_no} · {e.description} · {e.debit_cents ? '借' : '贷'}{' '}
            {money(e.debit_cents || e.credit_cents)}
          </p>
          {!e.documents.length && <small>未关联业务单据</small>}
          {e.documents.map((d) => (
            <div key={d.id}>
              <button type="button" disabled={busy} onClick={() => void read(d.id)}>
                原单 {d.number}
              </button>
              {docs[d.id]?.length === 0 && <small>暂无有效附件</small>}
              {docs[d.id]?.map((file) => (
                <button
                  key={file.id}
                  type="button"
                  disabled={busy}
                  onClick={() => void read(d.id, file)}
                >
                  下载 {file.filename}
                </button>
              ))}
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}
function Comparison({ record: r, session, bookId }: { record: Result } & EvidenceProps) {
  const [limit, more] = useState(50);
  const full = r.scope === 'ledger_v1';
  return (
    <div className="me-result" data-kind={r.kind}>
      {r.kind === 'external' && (
        <p>{full ? '六表逐行核对 · 内部报表 v' + r.report_version : '仅核对三表摘要'}</p>
      )}
      {r.owner && (
        <p>
          负责人 {r.owner} · 拟调整 {r.target} · 到期 {r.due} · 依据 {r.reason}
        </p>
      )}
      <strong>{labels[r.status]}</strong> · 版本 {r.revision} · {r.rows.length} 行
      {r.sheets != null && (
        <>
          {' '}
          · {r.sheets} 张表 · {r.blocks} 个凭证块
        </>
      )}
      {r.split_basis && <p>分次支付依据 · {r.split_basis}</p>}
      {r.blocks_detail?.map((t) => (
        <div key={t.cell}>
          {t.template} / {t.group} · {t.vehicle}　借 {money(t.debit)}　贷 {money(t.credit)}　差额{' '}
          {money(t.debit - t.credit)} 元
        </div>
      ))}
      {r.errors.slice(0, limit).map((e, i) => (
        <div key={i} role="alert">
          {e}
        </div>
      ))}
      {r.rows.length > 0 && (
        <div className="me-scroll">
          <table>
            <thead>
              <tr>
                <th>依据</th>
                <th>项目</th>
                <th>来源（元）</th>
                {(r.kind === 'adjustment' || r.kind === 'external') && (
                  <>
                    <th>{r.kind === 'adjustment' ? '应收' : '内部'}（元）</th>
                    <th>差额</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {r.rows.slice(0, limit).map((row, i) => (
                <tr key={i}>
                  <td>
                    {row.sheet
                      ? row.sheet +
                        ' · ' +
                        (row.line ?? '缺行') +
                        (row.part
                          ? ' · ' + row.part + ' 原额 ' + money(row.original_cents ?? 0)
                          : '')
                      : r.kind === 'adjustment'
                        ? '规费'
                        : '已付'}
                  </td>
                  <td>
                    {[
                      row.group,
                      row.vehicle,
                      row.account,
                      row.side,
                      row.metric,
                      row.direction,
                      row.issue,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                    {row.account_id && r.report_id && (
                      <AccountTrace
                        key={r.report_id + row.account_id}
                        account={row.account_id}
                        report={r.report_id}
                        session={session}
                        bookId={bookId}
                      />
                    )}
                  </td>
                  <td data-label="来源">{row.amount == null ? '—' : money(row.amount)}</td>
                  {(r.kind === 'adjustment' || r.kind === 'external') && (
                    <>
                      <td data-label="内部">
                        {row.internal == null ? '待补' : money(row.internal)}
                      </td>
                      <td data-label="差额">
                        {row.internal == null || row.amount == null
                          ? '待补'
                          : money(row.amount - row.internal)}
                      </td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {Math.max(r.rows.length, r.errors.length) > limit && (
        <button type="button" onClick={() => more(limit + 50)}>
          再看 50 行
        </button>
      )}
    </div>
  );
}

export function MonthEvidence(props: Props) {
  return (
    <Panel
      key={JSON.stringify([
        props.session.scope_key,
        props.session.user_id,
        props.bookId,
        props.kind,
      ])}
      {...props}
    />
  );
}
function Panel({ session, bookId, kind, reviewOnly, onBusyChange }: Props) {
  const [s, set] = useState<State | null>(null);
  const [error, fail] = useState('');
  const [due, setDue] = useState('');
  const [target, setTarget] = useState('');
  const [basis, setBasis] = useState('');
  const [reason, setReason] = useState('');
  const [busy, pending] = useState(false);
  const [old, show] = useState<Result | null>(null);
  const [selected, select] = useState<string[]>([]);
  const file = useRef<HTMLInputElement>(null);
  const download = useRef<AbortController | null>(null);
  useEffect(() => () => download.current?.abort(), []);
  async function getTemplate() {
    if (busy || !s?.can_export) return;
    const controller = new AbortController();
    download.current = controller;
    pending(true);
    fail('');
    try {
      const blank = await api<{ csv: string }>(path + '/readback-template', session, {
        force: true,
        signal: controller.signal,
      });
      if (!controller.signal.aborted) downloadCsv(blank.csv, '六表核对-' + s.period + '.csv');
    } catch (e) {
      if (!controller.signal.aborted) fail(errorMessage(e));
    } finally {
      pending(false);
    }
  }
  const path = '/books/' + encodeURIComponent(bookId) + '/month-evidence';
  const r = s?.[kind],
    revision = r?.revision ?? 0;
  async function run(fn?: () => Promise<unknown>, history?: number) {
    if (busy) return;
    pending(true);
    onBusyChange?.(true);
    fail('');
    show(null);
    try {
      if (history) {
        show(await api<Result>(path + '/' + kind + '/' + history, session));
        return;
      }
      await fn?.();
      const state = await api<State>(path, session);
      if (state.book_id !== bookId) throw new Error('账套已变化');
      set(state);
      select([]);
      setBasis('');
      if (file.current) file.current.value = '';
    } catch (e) {
      set(null);
      fail(errorMessage(e));
    } finally {
      pending(false);
      onBusyChange?.(false);
    }
  }
  const toggle = (id: string) =>
    select((prev) => (prev.includes(id) ? prev.filter((k) => k !== id) : [...prev, id]));
  const post = (suffix: string, body: unknown) =>
    api(path + suffix, session, { method: 'POST', body });
  async function upload() {
    const f = file.current?.files?.[0];
    if (!f || f.size > 2100000 || !f.size) {
      fail('请选择不超过 2.1 MB 的有效文件');
      return;
    }
    await run(async () => {
      const data = await new Promise<string>((ok, reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(new Error('读取文件失败'));
        reader.onload = () => ok(String(reader.result).split(',')[1]);
        reader.readAsDataURL(f);
      });
      await post('', { kind, revision, data });
    });
  }
  return (
    <details
      className="me-box"
      onToggle={(e) => {
        if (e.currentTarget.open) void run();
      }}
    >
      <summary>{titles[kind]}</summary>
      <section aria-label={titles[kind]} aria-busy={busy}>
        <div className="me-actions">
          <strong>
            <span data-testid="entity">{s?.company}</span> {s?.period}
          </strong>
          <button
            type="button"
            className="button secondary"
            disabled={busy}
            onClick={() => void run()}
          >
            {busy ? '核对中…' : '重新读取'}
          </button>
        </div>
        {error && <p role="alert">{error}</p>}
        {s && (
          <>
            {s.policy && (kind === 'paid' || kind === 'workbook') && (
              <p>
                本期审批口径 v{s.policy.version} ·{' '}
                {s.policy.required.includes(kind)
                  ? '应交'
                  : s.policy.required.includes(kind + ':none')
                    ? '已核定无业务'
                    : s.policy.required.includes(kind + ':na')
                      ? '不适用'
                      : '请主管核定'}
              </p>
            )}
            {kind === 'paid' &&
              s.resubmit_paid?.map((v) => (
                <div className="me-actions" key={v}>
                  <strong>第 {v} 版签认人已失去复核权</strong>
                  <button type="button" disabled={busy} onClick={() => void run(undefined, v)}>
                    查看原核对明细
                  </button>
                  {!reviewOnly && s.can_edit && (
                    <button
                      type="button"
                      className="button secondary"
                      disabled={busy}
                      onClick={() => void run(() => post('/paid/' + revision + '/reopen/' + v, {}))}
                    >
                      按原清单重新送审
                    </button>
                  )}
                </div>
              ))}
            {kind === 'workbook' && (
              <>
                <p>签认后按凭证块生成待复核草稿。请在资产与期末草稿中独立复核、记账。</p>
                <p>
                  需辅助核算的分录，请在底稿 G
                  列原依据后填写档案编码，例如“车001|项目=XM01|往来=DW01”。车号不代替项目。
                  需核对运输关系时，另附“|车辆=V001|驾驶员=D001|合同=HT01|日期=2026-10-12”，日期填本期实际发生日。请先在辅助核算档案核定对应关系。
                </p>
                {s.can_review &&
                r &&
                s.drafts?.length &&
                s.drafts.every((d) => d.status !== 'posted') ? (
                  <details>
                    <summary>退回未记账底稿</summary>
                    <p>
                      本次全部未记账草稿将作废，保留原件及审核记录。请制单人修正后重新上传、送审。
                    </p>
                    <label>
                      退回原因
                      <input
                        value={reason}
                        disabled={busy}
                        maxLength={300}
                        onChange={(e) => setReason(e.target.value)}
                      />
                    </label>
                    <button
                      type="button"
                      className="button"
                      disabled={busy || reason.trim().length < 4}
                      onClick={() =>
                        void run(() =>
                          post('/workbook/withdraw', {
                            revision,
                            digest: r.digest,
                            reason: reason.trim(),
                          }),
                        )
                      }
                    >
                      确认退回本版底稿
                    </button>
                  </details>
                ) : null}
                {s.drafts?.map((d) => (
                  <p key={d.id}>
                    {d.description} ·{' '}
                    {d.status === 'posted'
                      ? '已记账'
                      : d.status === 'approved'
                        ? '待记账'
                        : '待复核'}
                  </p>
                ))}
                {!s.drafts?.length &&
                  r?.status === 'signed' &&
                  s.can_edit &&
                  s.can_prepare_workbook &&
                  !reviewOnly &&
                  r.actor_id !== session.user_id && (
                    <button
                      type="button"
                      className="button primary"
                      disabled={busy}
                      onClick={() =>
                        void run(() => post('/workbook/drafts', { revision, digest: r.digest }))
                      }
                    >
                      按底稿生成草稿
                    </button>
                  )}
              </>
            )}
            {old && <Comparison key={old.digest} record={old} session={session} bookId={bookId} />}
            {kind === 'adjustment' ? (
              <>
                <strong>
                  {!s.variances.length
                    ? '本期无待查规费'
                    : s.advisory
                      ? '政策允许跟踪，主管签认后列为后续调整'
                      : '必须处理的异常，请先核实规费差异'}
                </strong>
                {s.variances.map((v) => (
                  <p key={v.id}>
                    {v.account} · 来源 {money(v.amount)} 元 · 应收 {money(v.internal)} 元 · 差额{' '}
                    {money(v.amount - v.internal)} 元
                  </p>
                ))}
                {s.advisory && s.variances.length > 0 && !reviewOnly && s.can_edit && (
                  <div className="me-actions">
                    <label>
                      拟调整期
                      <input
                        type="month"
                        value={target}
                        onChange={(e) => setTarget(e.target.value)}
                      />
                    </label>
                    <label>
                      办理期限
                      <input type="date" value={due} onChange={(e) => setDue(e.target.value)} />
                    </label>
                    <label>
                      核对依据
                      <input
                        value={reason}
                        maxLength={300}
                        onChange={(e) => setReason(e.target.value)}
                      />
                    </label>
                    <button
                      type="button"
                      disabled={busy || !due || !target || reason.trim().length < 4}
                      onClick={() =>
                        void run(() => post('/adjustment', { revision, target, due, reason }))
                      }
                    >
                      由我跟进，提交主管签认
                    </button>
                  </div>
                )}
              </>
            ) : kind === 'paid' ? (
              <>
                <p>
                  月后第 1–2
                  天导入两份已付清单与银行回单。按同一收款方、账号和日期勾选，核对合计后提交。仅从
                  OA 行建单，不再付款。
                </p>
                {(['weaver_oa_paid', 'chuguan_payment'] as const).map((k) => {
                  const items = s.entries.filter((e) => e.source_ref.startsWith(k + ':'));
                  return (
                    <fieldset key={k}>
                      <legend>
                        {k === 'weaver_oa_paid' ? '泛微 OA' : '出管'} · {items.length} 行待核对
                      </legend>
                      {items.map((e) => (
                        <label key={e.id}>
                          <input
                            type="checkbox"
                            checked={selected.includes(e.id)}
                            disabled={busy || reviewOnly || !s.can_edit || e.status !== 'imported'}
                            onChange={() => toggle(e.id)}
                          />
                          {e.payment_date} {e.supplier_name} ·{' '}
                          {e.source_ref.split(':').slice(1).join(':')} · {money(e.amount_cents)} 元{' '}
                          {['none', 'pending'].includes(e.invoice_status ?? '')
                            ? ' · 待补票 '
                            : e.invoice_status === 'exception'
                              ? ' · 票据异常 '
                              : ''}
                          {e.status !== 'imported' ? '请先检查台账状态' : ''}
                        </label>
                      ))}
                    </fieldset>
                  );
                })}
                <fieldset>
                  <legend>银行付款回单</legend>
                  {s.slips.map((e) => (
                    <label key={e.id}>
                      <input
                        type="checkbox"
                        checked={selected.includes(e.id)}
                        disabled={busy || reviewOnly || !s.can_edit}
                        onChange={() => toggle(e.id)}
                      />
                      {e.trade_date} {e.counterparty_name} · {e.receipt_no} ·{' '}
                      {money(e.amount_cents)} 元
                    </label>
                  ))}
                </fieldset>
                <p>
                  已选{' '}
                  {['weaver_oa_paid', 'chuguan_payment'].map((k, i) => (
                    <span key={k}>
                      {i ? '出管' : 'OA'}{' '}
                      {money(
                        s.entries
                          .filter(
                            (e) => selected.includes(e.id) && e.source_ref.startsWith(k + ':'),
                          )
                          .reduce((n, e) => n + e.amount_cents, 0),
                      )}
                      　
                    </span>
                  ))}
                  银行实付{' '}
                  {money(
                    s.slips
                      .filter((e) => selected.includes(e.id))
                      .reduce((n, e) => n + e.amount_cents, 0),
                  )}{' '}
                  元
                </p>
                {!reviewOnly && s.can_edit && (
                  <label>
                    分次支付依据（同月多日填写）
                    <input
                      value={basis}
                      maxLength={300}
                      onChange={(e) => setBasis(e.target.value)}
                    />
                  </label>
                )}
                {!reviewOnly && s.can_edit && (
                  <button
                    type="button"
                    className="button secondary"
                    disabled={busy || selected.length < 3}
                    onClick={() =>
                      void run(() =>
                        post('/paid', {
                          revision,
                          split_basis: basis,
                          entries: Object.fromEntries(
                            s.entries
                              .filter((e) => selected.includes(e.id))
                              .map((e) => [e.id, e.version]),
                          ),
                          slips: s.slips.filter((e) => selected.includes(e.id)).map((e) => e.id),
                        }),
                      )
                    }
                  >
                    提交核对关系
                  </button>
                )}
              </>
            ) : (
              <>
                {kind === 'external' && (
                  <>
                    <p>
                      科目余额表、明细账、辅助账与三大报表 · 按已发布版本核对。请从 T+
                      另行取数，按元填写空白金额列，借方余额为正，贷方为负。保留表头与版本。
                    </p>
                    {s.can_export && (
                      <button
                        type="button"
                        className="button secondary"
                        disabled={busy}
                        onClick={() => void getTemplate()}
                      >
                        下载六表核对模板
                      </button>
                    )}
                  </>
                )}
                <p>
                  {kind === 'external'
                    ? '请上传按模板整理的 CSV 或 XLSX。Excel 可用单页或按六个表名分成六页，公式请粘贴为数值。三表摘要只作参考，不能替代六表核对、T+ 记账或结账凭据。'
                    : '合成 XLSX · A1 摊销、B1 保单、C1 计提、D1 收入。金额单位为元，末期补差。请粘贴为数值上传，核对通过后另行制单。'}
                </p>
                {!reviewOnly && s.can_edit && (kind !== 'workbook' || s.can_prepare_workbook) && (
                  <div className="me-actions">
                    <input
                      type="file"
                      ref={file}
                      aria-label="选择核对文件"
                      accept={kind === 'external' ? '.csv,.xlsx' : '.xlsx'}
                      disabled={busy}
                    />
                    <button
                      type="button"
                      className="button secondary"
                      disabled={busy}
                      onClick={() => void upload()}
                    >
                      上传核对
                    </button>
                  </div>
                )}
              </>
            )}
            {r ? (
              <Comparison key={r.digest} record={r} session={session} bookId={bookId} />
            ) : (
              <p>
                {kind === 'adjustment'
                  ? '尚无调整安排'
                  : kind === 'paid'
                    ? '尚未提交对应关系'
                    : '尚未上传'}
              </p>
            )}
            {s.can_review &&
              (kind !== 'adjustment' || s.manager) &&
              r?.status === 'ready' &&
              r.actor_id !== session.user_id && (
                <button
                  type="button"
                  className="button primary"
                  disabled={busy}
                  onClick={() => void run(() => post('/' + kind + '/' + revision + '/sign', {}))}
                >
                  复核并签认当前版本
                </button>
              )}
            {revision > 1 && (
              <details>
                <summary>查阅历史版本</summary>
                {s.history
                  .filter((h) => h.kind === kind && h.revision < revision)
                  .map((h) => (
                    <button
                      type="button"
                      className="button secondary"
                      disabled={busy}
                      key={h.revision}
                      onClick={() => void run(undefined, h.revision)}
                    >
                      版本 {h.revision} · {h.step === 'sign' ? '签认' : '提交'}
                    </button>
                  ))}
              </details>
            )}
          </>
        )}
      </section>
    </details>
  );
}
