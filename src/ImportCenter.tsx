import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { ArrowLeft, UploadCloud } from 'lucide-react';
import { api, ApiError, errorMessage } from './api';
import type { Book, Session, Workbench } from './types';
import type { DocumentsJumpTarget } from './documents-types';
import { groups, progress, yuan } from './intake-progress';
import './import-center.css';

const Writeoff = lazy(() =>
  import('./WriteoffWorkbench').then((m) => ({ default: m.WriteoffWorkbench })),
);
const Tplus = lazy(() => import('./TplusWorkbench').then((m) => ({ default: m.TplusWorkbench })));
const Invoices = lazy(() =>
  import('./InvoiceImportsPanel').then((m) => ({ default: m.InvoiceImportsPanel })),
);
const Tax = lazy(() => import('./TaxSourcePanel').then((m) => ({ default: m.TaxSourcePanel })));
const Connectors = lazy(() =>
  import('./ConnectorsWorkbench').then((m) => ({ default: m.ConnectorsWorkbench })),
);
type Props = {
  session: Session;
  company: string;
  period: string;
  onClose: () => void;
  onPhoto?: (companyId: string, period: string) => void;
  onBusyChange?: (b: boolean) => void;
  onDeskOpen?: (target: DocumentsJumpTarget) => void;
};
type Task = {
  id: string;
  filename: string;
  time: string;
  bank: string;
  kind: string;
  registered: boolean;
  can_register: boolean;
  own: boolean;
};
type Queue = {
  company: string;
  book_id: string;
  period: string;
  accounts: { id: string; name: string }[];
  items: Task[];
};
type Row = {
  line: number;
  status: string;
  reason: string;
  amount?: number;
  number?: string;
  direction?: string;
  party?: string;
  date?: string;
};
type Result = {
  book_id: string;
  period: string;
  rows: Row[];
  income: number;
  expense: number;
  headers: string[];
  unknown: string[];
  fingerprint: string;
};
const tabs = [
  '银行回单与流水',
  '发票清单',
  '税务底稿',
  '出管与已付清单',
  '收款核销',
  'T+ 核对回执',
];
const kindName = (k: string) => (k === 'bank_receipt' ? '银行回单' : '银行流水');
const route = '/writeoff/intake';
export default function ImportCenter(props: Props) {
  const { session, company, period, onClose, onBusyChange, onDeskOpen } = props;
  const [books, setBooks] = useState<Book[]>([]);
  const [active, setActive] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [tab, setTab] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const book = books.find((b) => b.id === active);
  useEffect(() => {
    const controller = new AbortController();
    setBooks([]);
    setActive('');
    setLoaded(false);
    setError('');
    async function list() {
      const options: Book[] = [];
      for (let offset = 0; ;) {
        const result = await api<Workbench>('/workbench?limit=100&offset=' + offset, session, {
          force: true,
          signal: controller.signal,
        });
        options.push(
          ...result.books.filter(
            (b) =>
              b.permissions.edit &&
              (!company || company === b.company_id) &&
              (!period || period === b.period),
          ),
        );
        if (!result.pagination?.has_more || !result.books.length) break;
        offset += result.books.length;
      }
      if (!controller.signal.aborted) {
        setBooks(options);
        if (options.length === 1) setActive(options[0].id);
        setLoaded(true);
      }
    }
    void list().catch((e) => {
      if (!controller.signal.aborted) setError(errorMessage(e));
    });
    return () => controller.abort();
  }, [company, period, session]);
  const block = useCallback(
    (next: boolean) => {
      setBusy(next);
      onBusyChange?.(next);
    },
    [onBusyChange],
  );
  return (
    <section aria-label="资料导入中心" className="fic">
      <header>
        <button className="rw-btn" disabled={busy} onClick={onClose}>
          <ArrowLeft size={15} />
          岗位工作台
        </button>
        <h1>导入资料</h1>
        <select
          aria-label="办理账套"
          disabled={busy || !loaded}
          value={active}
          onChange={(e) => setActive(e.target.value)}
        >
          <option value="">
            {!loaded ? '读取授权范围…' : books.length ? '选择企业与期间' : '当前范围没有可编辑账套'}
          </option>
          {books.map((b) => (
            <option key={b.id} value={b.id}>
              {b.company_name || b.name} · {b.period}
              {b.purpose === 'rehearsal' ? '（演练）' : ''}
            </option>
          ))}
        </select>
      </header>
      {error && <p role="alert">{error}</p>}
      {book && (
        <>
          <nav aria-label="选择资料类型">
            {tabs.map((v, i) => (
              <button key={v} disabled={busy} aria-pressed={i === tab} onClick={() => setTab(i)}>
                {v}
              </button>
            ))}
            {props.onPhoto && book.company_id && (
              <button
                disabled={busy}
                onClick={() => props.onPhoto?.(book.company_id!, book.period)}
              >
                拍票报销
              </button>
            )}
          </nav>
          <Suspense fallback={<p role="status">正在读取资料…</p>}>
            <div key={active}>
              {tab === 0 && (
                <BankPanel book={book} session={session} onBusy={block} onNext={() => setTab(4)} />
              )}
              {tab === 1 && <Invoices session={session} bookId={active} onBusyChange={block} />}
              {tab === 2 && <Tax session={session} bookId={active} />}
              {tab === 3 && (
                <>
                  <BusinessImport
                    book={book}
                    session={session}
                    onBusy={block}
                    onOpen={onDeskOpen}
                  />
                  <details>
                    <summary>查看原任务、差异与模板管理</summary>
                    <Connectors
                      session={session}
                      bookId={active}
                      books={[book]}
                      onBookChange={setActive}
                    />
                  </details>
                </>
              )}
              {tab === 5 && (
                <Tplus
                  initialTab="receipts"
                  session={session}
                  bookId={active}
                  books={[book]}
                  onBookChange={setActive}
                />
              )}
              {tab === 4 && (
                <Writeoff
                  embedded
                  session={session}
                  bookId={active}
                  onBusyChange={block}
                  onBack={() => setTab(0)}
                />
              )}
            </div>
          </Suspense>
          {onDeskOpen && tab === 3 && (
            <button
              className="rw-btn"
              disabled={busy}
              onClick={() =>
                onDeskOpen({
                  section: 'documents',
                  bookId: active,
                  companyId: book.company_id,
                  period: book.period,
                })
              }
            >
              到核算岗核对收入确认单
            </button>
          )}
        </>
      )}
    </section>
  );
}

const channels = [
  ['chuguan_contract', '出管合同'],
  ['chuguan_receivable', '出管应收'],
  ['chuguan_receipt', '出管实收'],
  ['chuguan_settlement', '出管结算'],
  ['chuguan_payment', '出管付款'],
  ['weaver_oa_paid', '已付清单'],
];
type IncomeSource = {
  id: string;
  number: string;
  party: string;
  amount: number;
  contract: string;
  date: string;
  problem: string;
  document_id: string | null;
  fingerprint: string;
};
function BusinessImport({
  onOpen,
  session,
  book,
  onBusy,
}: {
  session: Session;
  book: Book;
  onBusy: (b: boolean) => void;
  onOpen?: Props['onDeskOpen'];
}) {
  const [channel, choose] = useState(channels[0][0]);
  const [content, change] = useState('');
  const [filename, setName] = useState('');
  const [preview, show] = useState<Result>();
  const [busy, block] = useState(false);
  const [note, report] = useState('');
  const [unknown, hold] = useState(false);
  const lock = useRef(false);
  const [sources, rows] = useState<IncomeSource[]>();
  const [limit, more] = useState(20);
  async function checkSources(source?: IncomeSource) {
    if (lock.current) return;
    lock.current = true;
    block(true);
    onBusy(true);
    report('');
    rows(undefined);
    let wrote = false;
    try {
      if (source) {
        await api('/connectors/income/' + encodeURIComponent(source.id), session, {
          method: 'POST',
          body: { book_id: book.id, fingerprint: source.fingerprint },
        });
        wrote = true;
      }
      const latest = await api<IncomeSource[]>(
        '/connectors/income?book_id=' + encodeURIComponent(book.id),
        session,
        { force: true },
      );
      rows(latest);
      if (wrote) report('已生成待核草稿。请核对科目、税额和来源，再交独立复核。');
    } catch (e) {
      if (source && (wrote || !(e instanceof ApiError) || e.status >= 500 || e.status === 408))
        report('登记结果待查，请重新核对应收来源，勿重复提交。');
      else report(errorMessage(e));
    } finally {
      lock.current = false;
      block(false);
      onBusy(false);
    }
  }
  const payload = {
    company_id: book.company_id,
    book_id: book.id,
    channel,
    content,
    filename: filename || '业务清单.csv',
  };
  async function run(confirm = false, file?: File) {
    if (lock.current || unknown) return;
    lock.current = true;
    block(true);
    onBusy(true);
    report('');
    rows(undefined);
    try {
      if (file) {
        show(undefined);
        change('');
        setName('');
        if (!file.name.toLowerCase().endsWith('.csv') || file.size > 2000000)
          throw new Error('请选择 2 MB 以内的 CSV 文件');
        change(new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()));
        setName(file.name);
      } else if (confirm && preview) {
        const saved = await api<{ accepted_rows: number; duplicate_rows: number }>(
          '/connectors/imports',
          session,
          {
            method: 'POST',
            body: {
              ...payload,
              idempotency_key: 'desk-' + preview.fingerprint,
              preview_fingerprint: preview.fingerprint,
            },
          },
        );
        report(
          '已登记 ' +
            saved.accepted_rows +
            ' 行，重复 ' +
            saved.duplicate_rows +
            ' 行。请查看原任务核对业务联动及异常，尚未记账。',
        );
        show(undefined);
        change('');
        setName('');
      } else {
        const checked = await api<Result>('/connectors/imports/preview', session, {
          method: 'POST',
          body: payload,
        });
        if (checked.book_id !== book.id || checked.period !== book.period)
          throw new Error('资料范围已变，请刷新');
        show(checked);
      }
    } catch (e) {
      show(undefined);
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
        change('');
        setName('');
      }
      if (confirm && (!(e instanceof ApiError) || e.status >= 500 || e.status === 408)) {
        hold(true);
        report('结果未知，请展开下方原任务核对，勿重复提交。');
      } else report(errorMessage(e));
    } finally {
      lock.current = false;
      block(false);
      onBusy(false);
    }
  }
  return (
    <section className="fic-form">
      <fieldset disabled={busy || unknown}>
        <label>
          资料类别
          <select
            value={channel}
            onChange={(e) => {
              choose(e.target.value);
              rows(undefined);
              show(undefined);
              report('');
              change('');
              setName('');
            }}
          >
            {channels.map(([code, label]) => (
              <option key={code} value={code}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          选择业务文件
          <input
            type="file"
            accept=".csv"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) void run(false, file);
              e.target.value = '';
            }}
          />
        </label>
        <label>
          {filename || '粘贴 CSV 数据'}
          <textarea
            rows={4}
            value={content}
            onChange={(e) => {
              change(e.target.value);
              setName('');
              show(undefined);
              report('');
            }}
          />
        </label>
        <div>
          <button className="rw-action" disabled={!content} onClick={() => void run()}>
            {channel === 'weaver_oa_paid' ? '合并并检查重复' : '核对并预览单据'}
          </button>
        </div>
      </fieldset>
      {busy && <Elapsed stage="正在核对业务资料" />}
      {channel === 'chuguan_receivable' && !preview && !content && (
        <>
          <button className="rw-btn" disabled={busy} onClick={() => void checkSources()}>
            核对应收来源
          </button>
          {sources && (
            <>
              <p>
                本期 {sources.length} 笔 · 根据合同核对应收清单。草稿须人工补全分录，不会自动入账。
              </p>
              {sources.slice(0, limit).map((r) => (
                <div
                  key={r.id}
                  role="group"
                  aria-label={'应收 ' + r.number}
                  className="fic-row"
                  data-status={r.problem ? 'error' : 'ready'}
                >
                  <b>{r.number}</b>
                  <span>
                    {r.party} · {r.contract} · {r.date}
                  </span>
                  <strong>{yuan(r.amount)}</strong>
                  {r.problem ? (
                    <span>{r.problem}</span>
                  ) : r.document_id ? (
                    <button
                      className="rw-btn"
                      disabled={busy || !onOpen}
                      onClick={() =>
                        onOpen?.({
                          section: 'documents',
                          bookId: book.id,
                          companyId: book.company_id,
                          period: book.period,
                          documentType: 'income_confirmation',
                          documentId: r.document_id ?? undefined,
                        })
                      }
                    >
                      打开收入确认单
                    </button>
                  ) : (
                    <button
                      className="rw-btn"
                      disabled={busy || unknown}
                      onClick={() => void checkSources(r)}
                    >
                      生成待核草稿
                    </button>
                  )}
                </div>
              ))}
              {sources.length > limit && (
                <button className="rw-btn" onClick={() => more(limit + 20)}>
                  再看 20 行
                </button>
              )}
            </>
          )}
        </>
      )}
      {note && <p role="status">{note}</p>}
      {preview && (
        <Results
          result={preview}
          key={preview.fingerprint}
          business
          disabled={busy || unknown}
          confirm={() => void run(true)}
        />
      )}
    </section>
  );
}

function Elapsed({ stage }: { stage: string }) {
  const [seconds, tick] = useState(0);
  useEffect(() => {
    const start = Date.now();
    const timer = setInterval(() => tick(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => clearInterval(timer);
  }, []);
  return (
    <div role="status" className="fic-busy">
      <progress aria-label={stage} />
      {stage} · 已用 {seconds} 秒
    </div>
  );
}

function BankPanel({
  book,
  session,
  onBusy,
  onNext,
}: {
  book: Book;
  session: Session;
  onBusy: (b: boolean) => void;
  onNext: () => void;
}) {
  const [queue, setQueue] = useState<Queue>();
  const [kind, setKind] = useState('bank_receipt');
  const [bank, setBank] = useState('chengdu_bank');
  const [account, setAccount] = useState('');
  const [binding, setBinding] = useState('');
  const [content, setContent] = useState('');
  const [filename, setName] = useState('');
  const [result, setResult] = useState<Result>();
  const [task, setTask] = useState<Task>();
  const [stage, setStage] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const [unknown, setUnknown] = useState(false);
  const lock = useRef(false);
  const endpoint = route + '?book_id=' + encodeURIComponent(book.id);
  const upload = {
    book_id: book.id,
    kind,
    bank,
    account: account.trim(),
    bank_account_id: binding || null,
    filename: filename || '粘贴表格.csv',
    content,
  };
  function reset() {
    setResult(undefined);
    setTask(undefined);
    setNote('');
    setError('');
  }
  async function refresh(signal?: AbortSignal) {
    const q = await api<Queue>(endpoint, session, { force: true, signal });
    if (q.book_id !== book.id || q.period !== book.period) throw new Error('账套已变，请重新选择');
    if (!signal?.aborted) setQueue(q);
  }
  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal).catch((e) => {
      if (!controller.signal.aborted) {
        setError(errorMessage(e));
        setQueue(undefined);
      }
    });
    return () => controller.abort();
    // The panel is keyed by book and desk session.
  }, [endpoint, session]);
  async function run(label: string, fn: () => Promise<void>, writing = false) {
    if (lock.current) return;
    lock.current = true;
    onBusy(true);
    setStage(label);
    setError('');
    setNote('');
    try {
      await fn();
    } catch (e) {
      setResult(undefined);
      setTask(undefined);
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) {
        setQueue(undefined);
        setContent('');
        setAccount('');
      }
      if (writing && (!(e instanceof ApiError) || e.status >= 500 || e.status === 408)) {
        setUnknown(true);
        setError('结果未知，请刷新我的任务，核对原记录或联系核算岗。请勿重复提交。');
      } else setError(errorMessage(e));
    } finally {
      lock.current = false;
      setStage('');
      onBusy(false);
    }
  }
  function read(file?: File) {
    if (!file || lock.current || unknown) return;
    reset();
    setContent('');
    setName('');
    void run('正在读取文件', async () => {
      if (!/\.csv$/i.test(file.name) || file.size > 2000000)
        throw new Error('请选择不超过 2 MB 的 CSV 文件');
      const value = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
      setContent(value);
      setName(file.name);
    });
  }
  function inspect(item?: Task) {
    if (lock.current) return;
    reset();
    void run(item ? '正在复检交接资料' : '正在上传并核对', async () => {
      const response = await api<Result>(
        item
          ? route + '/' + item.id + '?book_id=' + encodeURIComponent(book.id)
          : route + '/preview',
        session,
        item ? { force: true } : { method: 'POST', body: upload },
      );
      if (response.book_id !== book.id || response.period !== book.period)
        throw new Error('资料范围已变，请刷新');
      setResult(response);
      setTask(item);
    });
  }
  function confirm() {
    if (!result || unknown || lock.current) return;
    void run(
      task ? '正在登记' : '正在交接',
      async () => {
        await api(task ? route + '/' + task.id + '/register' : route, session, {
          method: 'POST',
          body: { fingerprint: result.fingerprint, ...(task ? { book_id: book.id } : { upload }) },
        });
        setContent('');
        setName('');
        setResult(undefined);
        setTask(undefined);
        setQueue(undefined);
        await refresh();
        setNote(
          task
            ? '已登记，尚未核销。请核对回单与流水，再交核算制单。'
            : kind === 'bank_receipt'
              ? '已交接，待核算岗确认回单。'
              : '已交接，待复核岗登记流水。',
        );
      },
      true,
    );
  }
  const busy = !!stage;
  const pending = queue?.items.filter((i) => !i.registered) ?? [];
  return (
    <>
      {error && <p role="alert">{error}</p>}
      {!queue && !error && <p role="status">正在读取交接记录…</p>}
      {!queue && error && (
        <button
          className="rw-btn"
          disabled={busy}
          onClick={() => void run('正在查询原任务', () => refresh())}
        >
          刷新任务
        </button>
      )}
      {queue && (
        <>
          <div className="fic-grid" data-after={!!note}>
            <section className="fic-form">
              <h2>{note ? '办理结果' : task ? '核对交接资料' : '放入银行资料'}</h2>
              {note ? (
                <div className="fic-actions">
                  <p className="fic-ok" role="status">
                    {note}
                  </p>
                  <button className="rw-btn" disabled={busy} onClick={reset}>
                    继续上传
                  </button>
                </div>
              ) : task ? (
                <p>
                  {task.filename} · {kindName(task.kind)}{' '}
                  <button className="rw-btn" disabled={busy} onClick={reset}>
                    返回上传
                  </button>
                </p>
              ) : (
                <fieldset disabled={busy || unknown}>
                  <div className="fic-fields">
                    <label>
                      来源银行
                      <select
                        value={bank}
                        onChange={(e) => {
                          reset();
                          setBank(e.target.value);
                        }}
                      >
                        <option value="chengdu_bank">成都银行</option>
                        <option value="icbc">工商银行</option>
                      </select>
                    </label>
                    <label>
                      资料类型
                      <select
                        value={kind}
                        onChange={(e) => {
                          reset();
                          setBinding('');
                          setKind(e.target.value);
                        }}
                      >
                        <option value="bank_receipt">银行回单</option>
                        <option value="bank_statement">银行流水</option>
                      </select>
                    </label>
                    <label>
                      本方账号
                      <input
                        value={account}
                        autoComplete="off"
                        placeholder="按原件核对完整账号"
                        onChange={(e) => {
                          reset();
                          setAccount(e.target.value);
                        }}
                      />
                    </label>
                    {kind === 'bank_statement' && (
                      <label>
                        银行账户
                        <select
                          value={binding}
                          onChange={(e) => {
                            reset();
                            setBinding(e.target.value);
                          }}
                        >
                          <option value="">选择本期账户</option>
                          {queue.accounts.map((a) => (
                            <option key={a.id} value={a.id}>
                              {a.name}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                  </div>
                  <label
                    className="fic-drop"
                    onDragOver={(e) => e.preventDefault()}
                    onDrop={(e) => {
                      e.preventDefault();
                      read(e.dataTransfer.files[0]);
                    }}
                  >
                    <UploadCloud size={24} />
                    <strong>{filename || '选择或拖入银行文件'}</strong>
                    <span>UTF-8 CSV · 2 MB 以内 · 本地样表格式</span>
                    <input
                      type="file"
                      aria-label="选择银行文件"
                      accept=".csv"
                      onChange={(e) => {
                        read(e.target.files?.[0]);
                        e.target.value = '';
                      }}
                    />
                  </label>
                  <label>
                    粘贴表格
                    <textarea
                      value={content}
                      rows={3}
                      placeholder="也可从表格复制，首行保留列名"
                      onChange={(e) => {
                        reset();
                        setName('');
                        const val = e.target.value;
                        setContent(
                          val.includes('\t')
                            ? val
                                .split(/\r?\n/)
                                .map((r) =>
                                  r
                                    .split('\t')
                                    .map((c) => '"' + c.replace(/"/g, '""') + '"')
                                    .join(','),
                                )
                                .join('\n')
                            : val,
                        );
                      }}
                    />
                  </label>
                  <div className="fic-actions">
                    <button
                      type="button"
                      className="rw-action"
                      disabled={
                        !content || !account.trim() || (kind === 'bank_statement' && !binding)
                      }
                      onClick={() => inspect()}
                    >
                      一键匹配收款
                    </button>
                    <span>规则核对 · 不记账</span>
                  </div>
                </fieldset>
              )}
              {stage && <Elapsed key={stage} stage={stage} />}

              {result && (
                <Results
                  key={result.fingerprint}
                  result={result}
                  disabled={busy || unknown}
                  confirm={confirm}
                  task={task}
                />
              )}
            </section>
            <aside>
              <div className="fic-actions">
                <h2>我的任务 · {pending.length} 待登记</h2>
                <button
                  className="rw-btn"
                  disabled={busy}
                  onClick={() => void run('正在查询原任务', () => refresh())}
                >
                  刷新任务
                </button>
              </div>
              {note && (
                <strong>{note.includes('已登记') ? '下一步 · 核对流水' : '已移交下一岗位'}</strong>
              )}
              <p>
                {['bank_receipt', 'bank_statement']
                  .filter((k) => !queue.items.some((i) => i.kind === k))
                  .map(kindName)
                  .join('、') || '两类资料均有交接'}
                {queue.items.length === 0 ||
                !queue.items.some((i) => i.kind === 'bank_statement') ||
                !queue.items.some((i) => i.kind === 'bank_receipt')
                  ? '暂无交接，可由出纳补充。'
                  : '，请核对完整性。'}
              </p>
              {queue.items.some((i) => i.registered) && (
                <button className="rw-btn" onClick={onNext} disabled={busy}>
                  去核销收款
                </button>
              )}
              {queue.items.map((i) => (
                <button key={i.id} disabled={busy} className="fic-task" onClick={() => inspect(i)}>
                  <strong>{i.filename}</strong>
                  <span>
                    {kindName(i.kind)} ·{' '}
                    {i.registered
                      ? '已登记'
                      : i.can_register
                        ? '待我核对'
                        : i.kind === 'bank_statement'
                          ? '待复核岗登记'
                          : '待核算岗登记'}
                  </span>
                  <small>{new Date(i.time).toLocaleString('zh-CN')}</small>
                </button>
              ))}
            </aside>
          </div>
        </>
      )}
    </>
  );
}

function Results({
  result,
  task,
  disabled,
  confirm,
  business,
}: {
  business?: boolean;
  result: Result;
  task?: Task;
  disabled: boolean;
  confirm: () => void;
}) {
  const [mode, setMode] = useState('all');
  const [limit, more] = useState(20);
  const { problems, duplicates, blocked } = groups(result.rows);
  const rows = mode === 'all' ? result.rows : mode === 'issues' ? problems : duplicates;
  const count = result.rows.length;
  const pct = progress(count, count);
  return (
    <section className="fic-results" aria-label="核对结果">
      <h2>
        已核对 {count} 笔 ·{' '}
        {business
          ? '可登记 ' + result.rows.filter((r) => r.status === 'ready').length
          : '建议匹配 ' + result.rows.filter((r) => r.status === 'suggested').length}{' '}
        笔
      </h2>
      {pct && <progress value={pct.percent} max={100} aria-label="核对进度" />}
      {business ? (
        <div className="fic-totals">
          有效行金额{' '}
          {yuan(result.rows.reduce((n, r) => n + (r.status === 'ready' ? (r.amount ?? 0) : 0), 0))}{' '}
          元
        </div>
      ) : (
        <div className="fic-totals">
          收入 {yuan(result.income)} 元　支出 {yuan(result.expense)} 元
        </div>
      )}
      <details>
        <summary>查看表头与未识别列</summary>
        {result.headers.join('、')}
        <p>未识别列　{result.unknown.join('、') || '无'}</p>
      </details>
      <div className="fic-actions">
        {[
          ['all', '全部'],
          ['issues', '查看 ' + problems.length + ' 笔问题'],
          ['duplicates', '重复 ' + duplicates.length + ' 笔'],
        ].map(([key, text]) => (
          <button
            className="rw-btn"
            key={key}
            aria-pressed={key === mode}
            onClick={() => {
              setMode(key);
              more(20);
            }}
          >
            {text}
          </button>
        ))}
      </div>
      {rows.slice(0, limit).map((r) => (
        <div key={r.line} className="fic-row" data-status={r.status}>
          <b>第 {r.line} 行</b>
          <span>
            {r.number} {r.party} {r.date}
          </span>
          <strong>
            {r.amount != null ? (r.direction === 'out' ? '−' : '') + yuan(r.amount) : ''}
          </strong>
          <span>{r.reason}</span>
        </div>
      ))}
      {rows.length > limit && (
        <button className="rw-btn" onClick={() => more(limit + 20)}>
          再看 20 行
        </button>
      )}
      {(!task || task.can_register) && (
        <div className="fic-actions">
          <button className="rw-action" disabled={disabled || blocked} onClick={confirm}>
            {task || business ? '确认登记' : '确认并交接'}
          </button>
          <span>
            {blocked
              ? '请更正问题或检查重复记录'
              : business
                ? '按当前清单登记，不自动过账'
                : task
                  ? '登记后仍需人工核销'
                  : '仅交接资料，不核销、不制单'}
          </span>
        </div>
      )}
    </section>
  );
}
