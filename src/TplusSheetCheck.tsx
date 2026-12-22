import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { api, errorMessage } from './api';
import type { BookChoice, Session } from './types';
import './tplus-sheet-check.css';

const Legacy = lazy(() => import('./LegacyMigrationWorkspace'));

export interface SheetCheck {
  period: string;
  lines: number;
  vouchers: number;
  max_lines: number;
  accounts: number;
  with_auxiliary: number;
  negative: number;
  zero_net: number;
  balanced: number;
  debit: string;
  credit: string;
  footer: boolean;
  missing: string[];
  issues: string[];
  issue_count?: number;
  groups: {
    word: string;
    number: string;
    date?: string;
    start: number;
    end: number;
    lines: number;
    debit: string;
    credit: string;
    balanced: boolean;
  }[];
}
interface Target {
  id: string;
  book_id: string;
  version: number;
  external_book_id: string;
  cutover_date: string;
}
interface Preview {
  check: SheetCheck;
  targets: Target[];
}
type Props = { book: BookChoice; session: Session; onBusy: (b: boolean) => void };

export function missingCsv(check: SheetCheck) {
  const field = (s: string) =>
    '"' + (/^[\s]*[=+@-]/.test(s) ? "'" : '') + s.replace(/"/g, '""') + '"';
  return (
    '\uFEFF' +
    [
      ['期间', '类别', '待核对内容'],
      ...check.missing.map((x) => [check.period, '补充依据', x]),
      ...check.issues.map((x) => [check.period, '核对差异', x]),
    ]
      .map((row) => row.map(field).join(','))
      .join('\r\n')
  );
}

function download(check: SheetCheck) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(
    new Blob([missingCsv(check)], { type: 'text/csv;charset=utf-8' }),
  );
  link.download = 'T+凭证缺项清单.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function SheetResult({ check }: { check: SheetCheck }) {
  const [page, setPage] = useState(0);
  const pages = Math.ceil(check.groups.length / 20);
  const index = Math.min(page, Math.max(0, pages - 1));
  const n = check.issue_count ?? check.issues.length;
  return (
    <section className="tps-result" aria-label="原表核对结果">
      <h3>原表核对结果 · 仅供核对</h3>
      <p role="status">
        {check.period}　{check.vouchers} 张凭证，{check.lines} 条分录，{check.balanced} 张借贷平衡
      </p>
      <p>
        借方 {check.debit} 元　贷方 {check.credit} 元　
        {!check.footer ? '无合计行' : n ? '合计需核对' : '合计相符'}
      </p>
      <p>
        {check.accounts} 个科目 · 含辅助项 {check.with_auxiliary} 行 · 负数 {check.negative} 行 ·
        净额为零 {check.zero_net} 张 · 单张最多 {check.max_lines} 行
      </p>
      {n > 0 && (
        <div role="alert">
          <strong>
            有 {n} 处差异{n > check.issues.length ? '，仅列前 100 处' : ''}
          </strong>
          <ul>
            {check.issues.map((issue, i) => (
              <li key={i}>{issue}</li>
            ))}
          </ul>
        </div>
      )}
      {check.missing.length > 0 && (
        <p className="tps-note">
          待补充或核实：{check.missing.join('、')}。请从 T+
          导出完整资料，不能用审核人或表格行号代替原始记录。
        </p>
      )}
      {(check.missing.length > 0 || n > 0) && (
        <button className="rw-btn" type="button" onClick={() => download(check)}>
          下载缺项清单
        </button>
      )}
      <details>
        <summary>逐张核对凭证及原表行号</summary>
        <div className="tps-scroll">
          <table>
            <thead>
              <tr>
                {['凭证字号', '制单日期', '原表行号', '分录数', '借方', '贷方', '结果'].map((v) => (
                  <th key={v}>{v}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {check.groups.slice(index * 20, index * 20 + 20).map((g) => (
                <tr key={g.start}>
                  <td>
                    {g.word}-{g.number}
                  </td>
                  <td>{g.date}</td>
                  <td>
                    {g.start}–{g.end}
                  </td>
                  <td>{g.lines}</td>
                  <td>{g.debit}</td>
                  <td>{g.credit}</td>
                  <td>{g.balanced ? '借贷平衡' : '借贷不平'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {pages > 1 && (
          <div>
            <button type="button" disabled={!index} onClick={() => setPage(index - 1)}>
              上一页
            </button>{' '}
            {index + 1} / {pages}{' '}
            <button type="button" disabled={index + 1 >= pages} onClick={() => setPage(index + 1)}>
              下一页
            </button>
          </div>
        )}
      </details>
    </section>
  );
}

export function PendingSheet({
  session,
  endpoint,
  files,
  busy,
  onReplace,
  onMap,
}: {
  session: Session;
  endpoint: string;
  files: { id: string; filename: string }[];
  busy: boolean;
  onReplace: (id: string) => void;
  onMap: (id: string) => void;
}) {
  const [selected, select] = useState('');
  const [data, setData] = useState<{ url: string; check?: SheetCheck; error?: string }>();
  const active = files.find((f) => f.id === selected) ?? files[files.length - 1];
  const url = endpoint + '/files/' + encodeURIComponent(active.id) + '/inspection';
  useEffect(() => {
    const ctl = new AbortController();
    void api<{ voucher_check?: SheetCheck }>(url, session, { signal: ctl.signal, force: true })
      .then((result) => {
        if (!ctl.signal.aborted) setData({ url, check: result.voucher_check });
      })
      .catch((e) => {
        if (!ctl.signal.aborted) setData({ url, error: errorMessage(e) });
      });
    return () => ctl.abort();
  }, [session, url]);
  return (
    <div className="tps-pending">
      <strong>补充凭证资料</strong>
      <label>
        待核对原表
        <select disabled={busy} value={active.id} onChange={(e) => select(e.target.value)}>
          {files.map((f) => (
            <option value={f.id} key={f.id}>
              {f.filename}
            </option>
          ))}
        </select>
      </label>
      {data?.url !== url ? (
        <span role="status">正在读取已保留的原表…</span>
      ) : data.error ? (
        <span role="alert">{data.error}</span>
      ) : data.check ? (
        <SheetResult key={url} check={data.check} />
      ) : (
        <span>请核对原表列对应关系。</span>
      )}
      <div>
        <button
          className="rw-btn"
          type="button"
          disabled={busy}
          onClick={() => onReplace(active.id)}
        >
          上传补充后的原表
        </button>
        <button className="rw-btn" type="button" disabled={busy} onClick={() => onMap(active.id)}>
          核对现有列
        </button>
      </div>
    </div>
  );
}

export default function TplusSheetCheck({ book, session, onBusy }: Props) {
  const [file, setFile] = useState<File>();
  const [target, setTarget] = useState('');
  const [preview, setPreview] = useState<Preview>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [reason, setReason] = useState('');
  const [saved, setSaved] = useState('');
  const [open, setOpen] = useState<{ bookId: string; projectId?: string }>();
  const pending = useRef<AbortController | null>(null);
  const requestKey = useRef('');
  const choice = preview?.targets.find((t) => t.id === target);
  useEffect(
    () => () => {
      pending.current?.abort();
    },
    [],
  );
  async function run(original: File, archive?: Target) {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    onBusy(true);
    setError('');
    try {
      const body = new FormData();
      body.append('file', original);
      if (!archive) {
        const next = await api<Preview>(
          '/books/' + encodeURIComponent(book.id) + '/legacy-migrations/tplus-check',
          session,
          { method: 'POST', body, signal: controller.signal },
        );
        if (!controller.signal.aborted) setPreview(next);
      } else {
        body.append('category', 'vouchers');
        body.append('expected_version', String(archive.version));
        body.append('reason', reason.trim());
        body.append('idempotency_key', (requestKey.current ||= crypto.randomUUID()));
        const result = await api<{ duplicate?: boolean }>(
          '/books/' +
            encodeURIComponent(archive.book_id) +
            '/legacy-migrations/' +
            encodeURIComponent(archive.id) +
            '/files',
          session,
          { method: 'POST', body, signal: controller.signal },
        );
        if (!controller.signal.aborted)
          setSaved(result.duplicate ? '相同原件已保留，未重复登记。' : '原件已保留。');
      }
    } catch (e) {
      if (!controller.signal.aborted) setError(errorMessage(e));
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) {
        setBusy(false);
        onBusy(false);
      }
    }
  }
  if (open)
    return (
      <Suspense fallback={<p>正在打开旧账资料…</p>}>
        <Legacy
          embedded
          session={session}
          bookId={open.bookId}
          initialProjectId={open.projectId}
          onBack={() => setOpen(undefined)}
          onBusyChange={onBusy}
        />
      </Suspense>
    );
  return (
    <section className="fic-form tps-panel" aria-label="T+ 已有凭证核对">
      <h2>T+ 已有凭证核对</h2>
      <p>选择 {book.period} 的“填制凭证”原表。选完自动核对，不生成新凭证，不改变原账。</p>
      <label>
        选择凭证表（.xlsx）
        <input
          type="file"
          accept=".xlsx"
          aria-label="选择 T+ 填制凭证原表"
          disabled={busy}
          onChange={(e) => {
            const next = e.target.files?.[0];
            e.target.value = '';
            setFile(next);
            setPreview(undefined);
            setSaved('');
            setReason('');
            setTarget('');
            setError('');
            requestKey.current = '';
            if (next) void run(next);
          }}
        />
      </label>
      {file && <p>{file.name}</p>}
      {busy && (
        <p role="status">{preview ? '正在保留原件…' : '正在核对凭证字号、分录和借贷合计…'}</p>
      )}
      {error && <p role="alert">{error}</p>}
      {preview && <SheetResult check={preview.check} />}
      {saved && choice ? (
        <div role="status">
          {saved} 请在财务主管的“我的工作”中按接管月份 {choice.cutover_date.slice(0, 7)}{' '}
          查看补件待办。
          <button
            className="rw-btn"
            type="button"
            onClick={() => setOpen({ bookId: choice.book_id, projectId: choice.id })}
          >
            打开项目补充资料
          </button>
        </div>
      ) : (
        preview &&
        file &&
        (preview.targets.length ? (
          <div className="tps-archive">
            <label>
              留存到旧账项目
              <select
                disabled={busy}
                value={target}
                onChange={(e) => {
                  setTarget(e.target.value);
                  requestKey.current = '';
                }}
              >
                <option value="">请选择同一账套的接管项目</option>
                {preview.targets.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.external_book_id} · {t.cutover_date} 接管
                  </option>
                ))}
              </select>
            </label>
            {choice && (
              <>
                <label>
                  核对依据
                  <input
                    value={reason}
                    maxLength={1000}
                    disabled={busy}
                    placeholder="说明原表来源及待核实内容"
                    onChange={(e) => setReason(e.target.value)}
                  />
                </label>
                {!reason.trim() && <span role="status">请先填写上方的核对依据，再保留原件。</span>}
                <button
                  type="button"
                  className="rw-btn"
                  disabled={busy || !reason.trim()}
                  onClick={() => void run(file, choice)}
                >
                  保留原件并登记补件待办
                </button>
              </>
            )}
          </div>
        ) : (
          <p>
            本次仅预览，未留存。需要补件待办时，请由获授权的财务主管为同一账套建立覆盖本月的 T+
            旧账项目，再选择原表。
          </p>
        ))
      )}
      {book.permissions.review && (
        <button
          type="button"
          className="rw-btn"
          disabled={busy}
          onClick={() => setOpen({ bookId: book.id })}
        >
          管理所选接管月份的旧账项目
        </button>
      )}
    </section>
  );
}
