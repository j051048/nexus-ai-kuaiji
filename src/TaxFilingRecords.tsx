import { useEffect, useRef, useState } from 'react';
import { useScopedQuery } from './useScopedQuery';
import './tax-workpapers.css';
import type { FilingReadiness } from './tax-readiness';
import { api, apiBlob, errorMessage } from './api';
import { scheduleSubpanel } from './subpanel-scheduler';
import { prepareUploadIntent } from './upload-client';
import type { Session } from './types';
import { parseYuanToCents } from './money';
import { formatYuan, parseFilings, type TaxFiling } from './tax-filings';
import { VerificationCoverageNotice } from './TaxVerificationCoverage';

const KINDS = [
  { value: 'vat', label: '增值税' },
  { value: 'surtax', label: '附加税费' },
];

const ENTRY_LABELS = { registration: '首次登记', correction: '更正', void: '作废' } as const;

type Supplement = (row: TaxFiling, file: File) => Promise<void>;

function SupplementForm({
  row,
  submit,
  busy,
}: {
  row: TaxFiling;
  submit: Supplement;
  busy: boolean;
}) {
  const [file, setFile] = useState<File | null>(null);
  return (
    <div className="tax-filing-supplement">
      <label>
        待补原件
        <input
          type="file"
          aria-label={'补传回执原件 ' + row.external_ref}
          accept="application/pdf,image/png,image/jpeg"
          disabled={busy}
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
      </label>
      <button
        type="button"
        className="button secondary"
        disabled={busy || !file}
        onClick={() => file && void submit(row, file)}
      >
        补传原件
      </button>
    </div>
  );
}

function filingWarning(row: TaxFiling, readiness?: FilingReadiness | null) {
  if (!row.current || !row.workpaper_version) return '';
  const current = readiness?.kinds.find((item) => item.kind === row.kind);
  if (!current) return '当前底稿状态待核实';
  if (current.readiness === 'stale') return '底稿来源已变化，请重新生成并核对回执';
  if (current.readiness === 'blocked' || current.workpaper_version === null)
    return '当前底稿无法核验，请检查申报前清单';
  if (current.workpaper_version !== row.workpaper_version) return '底稿版本已变化，请核对原回执';
  if (current.readiness !== 'ready') return '当前底稿待核对';
  return '';
}

export function FilingList({
  rows,
  session,
  onCorrect,
  onSupplement,
  busy,
  readiness,
}: {
  rows: TaxFiling[];
  session: Session;
  onCorrect?: (row: TaxFiling, kind: 'correction' | 'void') => void;
  onSupplement?: Supplement;
  busy?: boolean;
  readiness?: FilingReadiness | null;
}) {
  const [failure, setFailure] = useState('');
  if (!rows.length) {
    return <p className="tax-filing-empty">本系统尚未登记外部办理结果，请核对实际回执。</p>;
  }
  async function download(row: TaxFiling) {
    if (!row.attachment) return;
    setFailure('');
    try {
      const blob = await apiBlob(
        `/tax/filings/${encodeURIComponent(row.id)}/attachments/${encodeURIComponent(row.attachment.id)}`,
        session,
      );
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = row.attachment.filename;
      link.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      setFailure(errorMessage(error));
    }
  }
  return (
    <>
      <ul className="tax-filing-list">
        {rows.map((row) => {
          const warning = filingWarning(row, readiness);
          return (
            <li key={row.id || `${row.kind}-${row.external_ref}`} data-status={row.status}>
              <div className="tax-filing-head">
                <strong>
                  {row.kind_label} · {row.status_label} · {ENTRY_LABELS[row.entry_kind]}
                  {row.current ? ' · 当前' : ' · 历史'}
                </strong>
                <span>{row.occurred_at}</span>
              </div>
              <p className="tax-filing-meta">
                回执/流水号 {row.external_ref} · 金额 {formatYuan(row.amount_cents)} 元
              </p>
              <p className="tax-filing-meta">
                底稿版本 {row.workpaper_version ? `v${row.workpaper_version}` : '无'} · 金额核对{' '}
                {row.amount_check === 'match'
                  ? '一致'
                  : row.amount_check === 'mismatch'
                    ? '不一致'
                    : '无底稿'}
              </p>
              {warning && <p className="tax-alert">{warning}</p>}
              {row.correction_reason && (
                <p className="tax-filing-meta">原因：{row.correction_reason}</p>
              )}
              {row.evidence_note && <p className="tax-filing-meta">{row.evidence_note}</p>}
              {row.attachment ? (
                <p className="tax-filing-meta">
                  <button type="button" className="link-button" onClick={() => void download(row)}>
                    下载原件 {row.attachment.filename}
                  </button>{' '}
                  <span title={`校验码 SHA-256 ${row.attachment.sha256}`}>原件已防篡改存证</span>
                </p>
              ) : row.current && onSupplement ? (
                <SupplementForm row={row} submit={onSupplement} busy={!!busy} />
              ) : (
                <p className="tax-filing-meta">未绑定回执原件</p>
              )}
              {row.current && onCorrect && (
                <p className="tax-filing-meta">
                  <button
                    type="button"
                    className="link-button"
                    disabled={busy}
                    onClick={() => onCorrect(row, 'correction')}
                  >
                    更正此回执
                  </button>{' '}
                  <button
                    type="button"
                    className="link-button"
                    disabled={busy}
                    onClick={() => onCorrect(row, 'void')}
                  >
                    作废此回执
                  </button>
                </p>
              )}
            </li>
          );
        })}
      </ul>
      {failure && (
        <p role="alert" className="tax-alert">
          {failure}
        </p>
      )}
    </>
  );
}

type FilingProps = {
  session: Session;
  bookId: string;
  period: string;
  canRegister: boolean;
  initialKind?: 'vat' | 'surtax';
  readiness?: FilingReadiness | null;
  onRecorded?: () => void;
};

export function TaxFilingRecords(props: FilingProps) {
  // Never carry a receipt number, pending file or editable draft across scopes.
  const scope = JSON.stringify([
    props.session.scope_key,
    props.bookId,
    props.period,
    props.canRegister,
  ]);
  return <ScopedFilingRecords key={scope} scope={scope} {...props} />;
}

function ScopedFilingRecords({
  session,
  bookId,
  period,
  canRegister,
  initialKind = 'vat',
  readiness,
  onRecorded,
  scope,
}: FilingProps & { scope: string }) {
  const interactiveRead = useRef(false);
  const list = useScopedQuery(async (signal) => {
    const deadline = AbortSignal.timeout(20000);
    const readSignal = AbortSignal.any([signal, deadline]);
    const raw = await scheduleSubpanel(
      () =>
        api<unknown>(
          `/tax/filings?book_id=${encodeURIComponent(bookId)}&period=${encodeURIComponent(period)}`,
          session,
          { signal: readSignal, force: true },
        ),
      readSignal,
      interactiveRead.current ? 'high' : 'front',
    );
    return {
      rows: parseFilings(raw, bookId, period),
      coverage: (raw as { verification_coverage?: unknown }).verification_coverage,
    };
  }, scope);
  const rows = list.data?.rows;
  function refreshRecords() {
    interactiveRead.current = true;
    list.reload();
  }
  const locked = useRef(false);
  const [message, setMessage] = useState('');
  const [kind, setKind] = useState<string>(initialKind);
  const [status, setStatus] = useState<'filed' | 'paid'>('filed');
  const [reference, setReference] = useState('');
  const [occurredAt, setOccurredAt] = useState('');
  const [amount, setAmount] = useState('0.00');
  const [note, setNote] = useState('');
  const [entryKind, setEntryKind] = useState<'registration' | 'correction' | 'void'>(
    'registration',
  );
  const [supersedes, setSupersedes] = useState<TaxFiling | null>(null);
  const [reason, setReason] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [failure, setFailure] = useState('');
  const [busy, setBusy] = useState(false);
  const live = useRef(true);
  const formRef = useRef<HTMLFormElement | null>(null);

  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  function clearForm() {
    setEntryKind('registration');
    setSupersedes(null);
    setReason('');
    setReference('');
    setNote('');
    setFile(null);
    setOccurredAt('');
    setAmount('0.00');
  }

  function startCorrection(row: TaxFiling, next: 'correction' | 'void') {
    clearForm();
    setEntryKind(next);
    setSupersedes(row);
    setKind(row.kind);
    setStatus(row.status);
    setAmount(formatYuan(row.amount_cents));
    setFailure('');
    setMessage('');
    formRef.current?.scrollIntoView({ block: 'start' });
  }

  async function upload(id: string, original: File) {
    const uploadId = await prepareUploadIntent(session, original, 'tax_filing_attachment');
    if (!live.current) return;
    await api(`/tax/filings/${encodeURIComponent(id)}/attachments`, session, {
      method: 'POST',
      body: { upload_id: uploadId, book_id: bookId, period },
    });
  }

  const duplicate = rows?.some(
    (row) => row.kind === kind && row.status === status && row.external_ref === reference.trim(),
  );
  const outdated = supersedes && !rows?.some((row) => row.id === supersedes.id && row.current);
  async function save(extra?: { row: TaxFiling; file: File }) {
    if (locked.current || !canRegister || !rows || (!extra && (duplicate || outdated))) return;
    const cents = parseYuanToCents(amount);
    if (!extra && cents === null) {
      setFailure('金额须为非负数，最多两位小数。');
      return;
    }
    locked.current = true;
    setBusy(true);
    setFailure('');
    setMessage('');
    let number = extra?.row.external_ref;
    try {
      if (extra) {
        await upload(extra.row.id, extra.file);
      } else {
        const created = await api<TaxFiling>('/tax/filings', session, {
          method: 'POST',
          body: {
            book_id: bookId,
            period,
            kind,
            status,
            external_ref: reference.trim(),
            occurred_at: occurredAt,
            amount_cents: Number(cents),
            evidence_note: note.trim(),
            entry_kind: entryKind,
            supersedes_id: supersedes?.id ?? null,
            correction_reason: reason.trim(),
          },
        });
        if (!live.current) return;
        if (
          !created?.id ||
          created.period !== period ||
          created.kind !== kind ||
          created.status !== status ||
          created.external_ref !== reference.trim()
        ) {
          throw new Error('登记结果待核实，请先核对办理记录，勿重复提交。');
        }
        number = created.external_ref;
        clearForm();
        if (entryKind !== 'void' && file) await upload(created.id, file);
      }
      if (live.current)
        setMessage(
          extra
            ? '原件已补传，回执号 ' + number
            : ENTRY_LABELS[entryKind] + '已保存，回执号 ' + number,
        );
    } catch (error) {
      if (live.current)
        setFailure(
          number
            ? '回执 ' +
                number +
                ' 已登记，原件绑定结果待核实。请查看该记录，缺件时仅补传原件。' +
                errorMessage(error)
            : errorMessage(error),
        );
    } finally {
      if (live.current) {
        locked.current = false;
        setBusy(false);
        // The list reload unmounts the file picker. Don't retain an invisible selection.
        setFile(null);
        refreshRecords();
        onRecorded?.();
      }
    }
  }

  return (
    <section className="tax-filings" aria-label="外部办理记录">
      <header>
        <h3>外部办理记录 · {period}</h3>
        <p className="tax-filing-hint">
          系统不会代客户申报或缴款。请人工登记回执，登记不改变账务与底稿复核状态。
        </p>
      </header>
      {/* A confirmed write is separate from the fresh list and its available actions. */}
      {(list.loading || rows) && failure && (
        <p className="tax-alert" role="alert">
          {failure}
        </p>
      )}
      {(list.loading || rows) && message && (
        <p className="tax-notice" role="status">
          {message}
        </p>
      )}
      {list.loading ? (
        <p role="status">正在读取办理记录…</p>
      ) : !rows ? (
        <div className="tax-alert" role="alert">
          暂时无法核实办理记录，请勿重复登记。{list.error}
          <button
            className="button secondary"
            onClick={() => {
              setMessage('');
              setFailure('');
              refreshRecords();
            }}
          >
            重新读取办理记录
          </button>
        </div>
      ) : (
        <>
          <FilingList
            rows={rows}
            session={session}
            onCorrect={canRegister ? startCorrection : undefined}
            onSupplement={canRegister ? (row, file) => save({ row, file }) : undefined}
            busy={busy}
            readiness={readiness}
          />
          {canRegister ? (
            <form
              key={entryKind + (supersedes?.id ?? '')}
              onSubmit={(event) => {
                event.preventDefault();
                void save();
              }}
              ref={formRef}
            >
              <fieldset className="tax-filing-form" disabled={busy}>
                {status === 'filed' && entryKind !== 'void' ? (
                  <VerificationCoverageNotice coverage={list.data?.coverage} filing />
                ) : null}
                {entryKind !== 'registration' && (
                  <p className="tax-filing-hint">
                    正在{ENTRY_LABELS[entryKind]}回执 {supersedes?.external_ref}
                    ；原记录仍保留，不会被覆盖。
                    <button type="button" className="link-button" onClick={clearForm}>
                      取消
                    </button>
                  </p>
                )}
                <label>
                  税种
                  <select
                    value={kind}
                    onChange={(event) => setKind(event.target.value)}
                    disabled={entryKind !== 'registration'}
                  >
                    {KINDS.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  办理结果
                  <select
                    value={status}
                    onChange={(event) => setStatus(event.target.value as 'filed' | 'paid')}
                    disabled={entryKind === 'void'}
                  >
                    <option value="filed">已申报</option>
                    <option value="paid">已缴款</option>
                  </select>
                </label>
                <label>
                  回执或流水号
                  <input
                    value={reference}
                    maxLength={100}
                    onChange={(event) => setReference(event.target.value)}
                    required
                  />
                </label>
                <label>
                  办理日期
                  <input
                    type="date"
                    value={occurredAt}
                    onChange={(event) => setOccurredAt(event.target.value)}
                    required
                  />
                </label>
                <label>
                  缴款金额（元）
                  <input
                    value={amount}
                    inputMode="decimal"
                    onChange={(event) => setAmount(event.target.value)}
                  />
                </label>
                <label>
                  证据说明
                  <input
                    value={note}
                    maxLength={500}
                    onChange={(event) => setNote(event.target.value)}
                  />
                </label>
                {entryKind !== 'void' && (
                  <label>
                    回执原件（PDF/图片，可选）
                    <input
                      type="file"
                      accept="application/pdf,image/png,image/jpeg"
                      onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                    />
                  </label>
                )}
                {entryKind !== 'registration' && (
                  <label>
                    {ENTRY_LABELS[entryKind]}原因（必填，3–1000 字）
                    <textarea
                      value={reason}
                      minLength={3}
                      maxLength={1000}
                      onChange={(event) => setReason(event.target.value)}
                      required
                    />
                  </label>
                )}
                {duplicate && (
                  <p className="tax-filing-hint">同一回执已登记，请在原记录补传或更正。</p>
                )}
                {outdated && (
                  <p className="tax-filing-hint">当前回执已更正或作废，请取消后核对最新记录。</p>
                )}
                <button className="button" disabled={busy || !!duplicate || !!outdated}>
                  {busy
                    ? '提交中…'
                    : entryKind === 'registration'
                      ? '登记办理结果'
                      : `登记${ENTRY_LABELS[entryKind]}结果`}
                </button>
              </fieldset>
            </form>
          ) : (
            <p className="tax-filing-hint">当前账套仅可查看，请交有复核权限的人员登记。</p>
          )}
        </>
      )}
    </section>
  );
}
