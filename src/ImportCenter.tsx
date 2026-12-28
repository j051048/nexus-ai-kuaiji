import { pendingFile } from './bank-batch';
import type { WriteoffOverview } from './writeoff-types';
import { bankFile } from './bank-file';
import { ImportReview } from './ImportReview';
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { useScopedQuery } from './useScopedQuery';
import { RecordOffline } from './ObservedWork';
import { ArrowLeft, UploadCloud } from 'lucide-react';
import { api, ApiError, errorMessage } from './api';
import type { BookChoice, Session } from './types';
import { bookOptionLabel } from './desk-books';
import { useBookChoices } from './useBookChoices';
import type { DocumentsJumpTarget } from './documents-types';
import { groups, progress, yuan, historyPage } from './intake-progress';
import { checkCounts, monthBounds, periodHoles, sourceMenu } from './desk-collection';
import './import-center.css';

const SheetCheck = lazy(() => import('./TplusSheetCheck'));
const OriginalSheet = lazy(() => import('./OriginalSheet'));
const Register = lazy(() => import('./PeriodRegister'));
const MonthEvidence = lazy(() =>
  import('./MonthEvidence').then((m) => ({ default: m.MonthEvidence })),
);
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
  initialBook?: string;
  stockBook?: string;
  receipts?: boolean;
  bankTask?: string;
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
  column?: string;
  status: string;
  reason: string;
  amount?: number;
  number?: string;
  direction?: string;
  party?: string;
  date?: string;
};
type Result = {
  preview_only?: string;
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
  '泛微 OA',
  '计提摊销底稿',
  '资产与仓储记录',
  '本月进度',
  'T+ 已有凭证核对',
  '原表核对',
];
const kindName = (k: string) => (k === 'bank_receipt' ? '银行回单' : '银行流水');
const workSources = [
  'bank',
  'invoice',
  'tax',
  'business',
  'bank',
  'tplus',
  'oa',
  'workbook',
  'assets',
  undefined,
  'tplus',
] as const;
const route = '/writeoff/intake';
export default function ImportCenter(props: Props) {
  const { session, company, period, onClose, onBusyChange, onDeskOpen } = props;
  const query = useBookChoices(session);
  const books = (query.data ?? []).filter(
    (b) =>
      b.permissions.edit &&
      (!company || b.company_id === company) &&
      (!period || b.period === period),
  );
  const [busy, setBusy] = useState(false);
  const { stockBook, initialBook } = props;
  const requested = stockBook || initialBook;
  const [selected, select] = useState<string>();
  const loaded = query.data !== null;
  const target = selected ?? (requested || (books.length === 1 ? books[0].id : ''));
  const book = books.find((b) => b.id === target);
  const active = book?.id ?? '';
  const { selectForImport } = query;
  useEffect(() => {
    if (!selectForImport || !loaded) return;
    selectForImport(active);
    return () => selectForImport(undefined);
  }, [selectForImport, active, loaded]);
  const error =
    query.error || (loaded && target && !book ? '该账套不在当前授权范围，请重新选择' : '');
  const [batch, setBatch] = useState<{ id: string; scope: string; offset: number; kind: string }>();
  const scope = JSON.stringify([session.scope_key, active]);
  const currentBatch = batch?.scope === scope ? batch : undefined;
  const openFile = (id: string, kind: string, offset = 0) => {
    setBatch({ id, kind, scope, offset });
    selectTab(4);
  };
  function setTab(i: number) {
    setBatch(undefined);
    selectTab(i);
  }
  const [tab, selectTab] = useState(stockBook ? 8 : props.receipts ? 4 : 0);
  useEffect(() => {
    setBatch(undefined);
    select(undefined);
  }, [company, period, session, requested]);
  const block = useCallback(
    (next: boolean) => {
      setBusy(next);
      onBusyChange?.(next);
    },
    [onBusyChange],
  );
  return (
    <section aria-label="资料导入中心" className="fic" data-import-selected={!!book}>
      <header>
        <button className="rw-btn" disabled={busy} onClick={onClose}>
          <ArrowLeft size={15} />
          我的工作
        </button>
        <h1>导入资料</h1>
        <select
          aria-label="办理账套"
          disabled={busy || !loaded}
          value={active}
          onChange={(e) => select(e.target.value)}
        >
          <option value="">
            {!loaded
              ? '读取授权范围…'
              : book
                ? '重新选择企业与期间'
                : books.length
                  ? '选择企业与期间'
                  : '当前范围没有可编辑账套'}
          </option>
          {books.map((b) => (
            <option key={b.id} value={b.id}>
              {bookOptionLabel(b)}
            </option>
          ))}
        </select>
      </header>
      {error && (
        <p role="alert">
          {error} {query.error && <button onClick={query.reload}>重新读取账套</button>}
        </p>
      )}
      {book && (
        <>
          <nav aria-label="选择资料类型">
            {sourceMenu
              .filter((s) => s.id !== 'register')
              .map(({ title: v, tab: i, hint }) => (
                <button
                  key={v}
                  aria-label={v + ' · ' + hint}
                  disabled={busy}
                  aria-pressed={i === tab}
                  onClick={() => setTab(i)}
                >
                  <span>{v}</span>
                </button>
              ))}
          </nav>
          <nav aria-label="后续办理">
            {[11, 9, 4, 2, 10, 5, 8]
              .map((i) => tabs[i])
              .map((v) => ({ v, i: tabs.indexOf(v) }))
              .map(({ v, i }) => (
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
            <div
              key={[session.scope_key, active, tab].join(':')}
              data-work-book={book.id}
              data-work-source={workSources[tab]}
              data-work-busy={busy}
            >
              {tab === 11 && <OriginalSheet session={session} book={book} onBusy={block} />}
              {tab === 10 && <SheetCheck session={session} book={book} onBusy={block} />}
              {tab === 9 && (
                <History
                  onFile={openFile}
                  resume={currentBatch}
                  book={book}
                  session={session}
                  onOpen={onDeskOpen}
                  onSource={setTab}
                />
              )}
              {(tab === 7 || tab === 8) && (
                <section className="fic-form">
                  <h2>{tabs[tab]}</h2>
                  {tab === 7 ? (
                    <MonthEvidence
                      session={session}
                      bookId={book.id}
                      kind="workbook"
                      onBusyChange={block}
                    />
                  ) : (
                    <>
                      <p>在衡账登记资产卡片。库存请从仓库系统导出后按模板导入。</p>
                      <button className="rw-btn" onClick={() => setTab(1)}>
                        核对购置发票
                      </button>
                      <Register session={session} bookId={book.id} mode="stock" onBusy={block} />
                      <Register session={session} bookId={book.id} mode="asset" onBusy={block} />
                    </>
                  )}
                  {onDeskOpen && tab === 7 && (
                    <button
                      className="rw-btn"
                      onClick={() =>
                        onDeskOpen({
                          section: 'accrual',
                          companyId: book.company_id,
                          period: book.period,
                          bookId: book.id,
                        })
                      }
                    >
                      办理计提摊销
                    </button>
                  )}
                </section>
              )}
              {(tab === 0 || tab === 1) && (
                <FormatChoice
                  book={book}
                  session={session}
                  onBusy={block}
                  busy={busy}
                  bank={tab === 0}
                  bankTask={tab === 0 && book.id === initialBook ? props.bankTask : undefined}
                  onFile={openFile}
                  onNext={() => setTab(4)}
                />
              )}
              {tab === 2 && <Tax session={session} bookId={active} />}
              {(tab === 3 || tab === 6) && (
                <>
                  <FileChannels
                    source={tab === 6 ? 'oa' : 'business'}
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
                      onBookChange={select}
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
                  onBookChange={select}
                />
              )}
              {tab === 4 && (
                <Writeoff
                  embedded
                  session={session}
                  bookId={active}
                  onBusyChange={block}
                  batch={currentBatch}
                  onBack={() => (currentBatch ? selectTab(9) : setTab(0))}
                />
              )}
            </div>
          </Suspense>
          {workSources[tab] && (
            <RecordOffline
              key={JSON.stringify([session.scope_key, book.id, tab])}
              bookId={book.id}
              source={workSources[tab]}
              session={session}
              disabled={busy}
            />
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
  ['weaver_oa_approval', '审批结果'],
  ['bank_statement', '银行流水'],
  ['bank_receipt', '银行回单'],
  ['tax_invoice_list', '发票清单'],
];
type IncomeSource = {
  id: string;
  number: string;
  party: string;
  amount: number;
  contract: string;
  contract_change: string;
  vehicle: string;
  driver: string;
  date: string;
  problem: string;
  document_id: string | null;
  fingerprint: string;
};
type FileTemplate = {
  preview_only?: string;
  channel: string;
  operator: 'B' | 'C' | 'D';
  version: number;
  headers: string[];
};
type OpenFile = (id: string, kind: string, offset?: number) => void;
type ChannelProps = {
  onFile?: OpenFile;
  bankTask?: string;
  session: Session;
  book: BookChoice;
  onBusy: (busy: boolean) => void;
  onOpen?: Props['onDeskOpen'];
};
function FormatChoice({
  busy,
  bank,
  onNext,
  ...props
}: ChannelProps & { busy: boolean; bank: boolean; onNext: () => void }) {
  const [mapped, choose] = useState(false);
  return (
    <>
      <div className="fic-actions">
        <button
          type="button"
          className="rw-btn"
          aria-pressed={!mapped}
          disabled={busy}
          onClick={() => choose(false)}
        >
          {bank ? '银行专用格式' : '发票专用格式'}
        </button>
        <button
          type="button"
          className="rw-btn"
          aria-pressed={mapped}
          disabled={busy}
          onClick={() => choose(true)}
        >
          按单位模板导入
        </button>
      </div>
      {mapped ? (
        <FileChannels {...props} source={bank ? 'bank' : 'invoice'} />
      ) : bank ? (
        <BankPanel {...props} onNext={onNext} />
      ) : (
        <Invoices session={props.session} bookId={props.book.id} onBusyChange={props.onBusy} />
      )}
    </>
  );
}

function FileChannels({
  source,
  ...props
}: ChannelProps & { source: 'business' | 'oa' | 'bank' | 'invoice' }) {
  const { session, book } = props;
  const query = useScopedQuery(async (signal) => {
    const result = await api<{
      company_id: string;
      book_id: string;
      period: string;
      can_check_income?: boolean;
      templates: FileTemplate[];
    }>('/connectors/import-options?book_id=' + encodeURIComponent(book.id), session, {
      force: true,
      signal,
    });
    if (
      result.book_id !== book.id ||
      result.company_id !== book.company_id ||
      result.period !== book.period
    )
      throw new Error('单位或账套已变，请重新选择');
    const prefix = {
      business: 'chuguan_',
      oa: 'weaver_oa_',
      bank: 'bank_',
      invoice: 'tax_invoice_',
    }[source];
    return {
      templates: result.templates.filter((t) => t.channel.startsWith(prefix)),
      canCheckIncome: result.can_check_income === true,
    };
  }, [session.scope_key, book.id, source].join(':'));
  if (query.loading) return <p role="status">正在核对文件经办权限…</p>;
  if (query.error)
    return (
      <p role="alert">
        {query.error}{' '}
        <button className="rw-btn" onClick={query.reload}>
          重新读取
        </button>
      </p>
    );
  if (!query.data?.templates.length)
    return (
      <p role="status">
        当前账号没有此类文件的导入权限，请交由
        {source === 'invoice' ? '税务会计' : source === 'business' ? '核算会计或出纳' : '出纳'}
        办理。
      </p>
    );
  return (
    <>
      {source === 'oa' && (
        <>
          <MonthEvidence
            session={session}
            bookId={book.id}
            kind="paid"
            onBusyChange={props.onBusy}
          />
          <p>付款申请、购置和处置审批待提供样表，审批单不能作为实付依据。</p>
        </>
      )}
      {source === 'bank' && (
        <p>通用 CSV 使用单位配置的表头。银行原件交接请选择银行专用格式，同一笔业务请勿重复导入。</p>
      )}
      {source === 'invoice' && <p>通用 CSV 仅登记来源。进销项核对请选择发票专用格式。</p>}
      <BusinessImport {...props} {...query.data} />
    </>
  );
}

function BusinessImport({
  templates,
  canCheckIncome,
  onOpen,
  session,
  book,
  onBusy,
}: ChannelProps & { templates: FileTemplate[]; canCheckIncome: boolean }) {
  const [channel, choose] = useState(templates.length === 1 ? templates[0].channel : '');
  const current = templates.find((t) => t.channel === channel);
  const oa = channel.startsWith('weaver_oa_');
  const handler = current ? { B: '核算会计', C: '税务会计', D: '出纳' }[current.operator] : '';
  const [dates, setDates] = useState(() => monthBounds(book.period));
  const [content, change] = useState('');
  const [filename, setName] = useState('');
  const [preview, show] = useState<Result>();
  const [busy, block] = useState(false);
  const [note, report] = useState('');
  const [checkedBatch, setCheckedBatch] = useState<string>();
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
    ...dates,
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
        change(bankFile(new Uint8Array(await file.arrayBuffer())).text);
        setName(file.name);
      } else if (confirm && preview) {
        const saved = await api<{
          id: string;
          accepted_rows: number;
          duplicate_rows: number;
          rows: { code: string }[];
        }>('/connectors/imports', session, {
          method: 'POST',
          body: {
            ...payload,
            idempotency_key: 'desk-' + preview.fingerprint,
            preview_fingerprint: preview.fingerprint,
          },
        });
        if (channel === 'chuguan_receivable' && canCheckIncome) {
          try {
            rows(
              await api<IncomeSource[]>(
                '/connectors/income?book_id=' + encodeURIComponent(book.id),
                session,
                { force: true },
              ),
            );
          } catch {
            rows(undefined);
            report('应收资料已登记，暂时无法读取核对结果。请点“核对应收来源”，无需重传。');
            show(undefined);
            change('');
            setName('');
            return;
          }
        }
        setCheckedBatch(channel.startsWith('bank_') && saved.accepted_rows ? saved.id : undefined);
        report(
          '已登记 ' +
            saved.accepted_rows +
            ' 行，重复 ' +
            saved.duplicate_rows +
            ' 行，待核对异常 ' +
            saved.rows.filter((r) => r.code === 'exception').length +
            ' 行。请在本月进度核对，尚未记账。' +
            (channel === 'chuguan_receivable' && saved.accepted_rows > 0 && !canCheckIncome
              ? '应收已登记，请交核算会计核对收入。'
              : ''),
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
        <Range
          dates={dates}
          period={book.period}
          change={(d) => {
            setDates(d);
            show(undefined);
            report('');
          }}
        />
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
            {templates.length > 1 && <option value="">请选择资料类别</option>}
            {channels
              .filter(([k]) => templates.some((t) => t.channel === k))
              .map(([code, label]) => (
                <option key={code} value={code}>
                  {label}
                </option>
              ))}
          </select>
        </label>
        {current && (
          <>
            {' '}
            <details>
              <summary>
                {handler}办理 · {current.version ? '单位模板 v' + current.version : '标准表头'} ·
                查看 CSV 列名
              </summary>
              <p>{current.headers.join('、')}</p>
            </details>
            {current.preview_only && !preview && <p>{current.preview_only}</p>}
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
            {channel === 'chuguan_contract' && (
              <details>
                <summary>续签、换车、换司机和终止</summary>
                <p>
                  保留原合同编号，按生效日期依次登记整份新合同。在文件中补充“变更类型”“变更生效日期”“车牌号”“驾驶员”列。合同金额填变更后的累计合同总额，终止时合同状态填写“终止”。
                </p>
              </details>
            )}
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
              <button
                className="rw-action"
                disabled={!content}
                onClick={() => void run()}
                title={oa ? '合并并检查重复' : '核对并预览单据'}
              >
                <span>一键检查</span>
              </button>
            </div>
          </>
        )}
      </fieldset>
      {busy && <Elapsed stage="正在核对业务资料" />}
      {channel === 'chuguan_receivable' && canCheckIncome && !preview && !content && (
        <>
          <p>
            应收金额含税。填写“其中税额”且账套已授权时，系统核对后可生成草稿。未填税额请交核算会计核实。
          </p>
          <button className="rw-btn" disabled={busy} onClick={() => void checkSources()}>
            核对应收来源
          </button>
          {sources && (
            <>
              <p>
                本期 {sources.length} 笔 ·
                根据合同核对应收清单。请核实分录和税额，交独立复核。不会自动入账。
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
                    {[r.party, r.contract, r.date, r.contract_change, r.vehicle, r.driver]
                      .filter(Boolean)
                      .join(' · ')}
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
      {note && checkedBatch && (
        <ImportReview session={session} bookId={book.id} sourceId={checkedBatch} group="bank" />
      )}
      {preview && (
        <Results
          result={preview}
          key={preview.fingerprint}
          business={handler}
          disabled={busy || unknown}
          confirm={() => void run(true)}
        />
      )}
      {canCheckIncome && onOpen && templates.some((t) => t.channel === 'chuguan_receivable') && (
        <button
          className="rw-btn"
          disabled={busy || unknown}
          onClick={() =>
            onOpen({
              section: 'documents',
              bookId: book.id,
              companyId: book.company_id,
              period: book.period,
            })
          }
        >
          到核算岗核对收入确认单
        </button>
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
  onFile,
  bankTask,
  book,
  session,
  onBusy,
  onNext,
}: {
  book: BookChoice;
  session: Session;
  onBusy: (b: boolean) => void;
  onNext: () => void;
  onFile?: OpenFile;
  bankTask?: string;
}) {
  const [queue, setQueue] = useState<Queue>();
  const reached = useRef('');
  const [kind, setKind] = useState('bank_receipt');
  const [bank, setBank] = useState('chengdu_bank');
  const [account, setAccount] = useState('');
  const [binding, setBinding] = useState('');
  const [previewText, setPreviewText] = useState('');
  const [content, setContent] = useState('');
  const [filename, setName] = useState('');
  const [result, setResult] = useState<Result>();
  const [task, setTask] = useState<Task>();
  const [stage, setStage] = useState('');
  const [note, setNote] = useState('');
  const [registered, setRegistered] = useState<string>();
  const [error, setError] = useState('');
  const [unknown, setUnknown] = useState(false);
  const lock = useRef(false);
  const endpoint = route + '?book_id=' + encodeURIComponent(book.id);
  const [dates, setDates] = useState(() => monthBounds(book.period));
  const upload = {
    ...dates,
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
        setPreviewText('');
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
    setPreviewText('');
    setContent('');
    setName('');
    void run('正在读取文件', async () => {
      if (!/\.csv$/i.test(file.name) || file.size > 2000000)
        throw new Error('请选择不超过 2 MB 的 CSV 文件');
      const value = bankFile(new Uint8Array(await file.arrayBuffer()));
      setContent(value.content);
      setPreviewText(value.text);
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
  useEffect(() => {
    if (!bankTask || !queue || reached.current === bankTask) return;
    reached.current = bankTask;
    const current = queue.items.find((i) => i.id === bankTask);
    if (!current?.can_register) {
      setError(
        current?.registered
          ? '这份资料已登记，请返回待办。'
          : '交接资料已变化或无权办理，请刷新待办。',
      );
      return;
    }
    inspect(current);
  }, [bankTask, queue]);
  function confirm() {
    if (!result || unknown || lock.current) return;
    void run(
      task ? '正在登记' : '正在交接',
      async () => {
        const saved = await api<{ file?: { id: string } }>(
          task ? route + '/' + task.id + '/register' : route,
          session,
          {
            method: 'POST',
            body: {
              fingerprint: result.fingerprint,
              ...(task ? { book_id: book.id } : { upload }),
            },
          },
        );
        setRegistered(task ? saved.file?.id : undefined);
        setPreviewText('');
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
  const pending = queue?.items.filter((i) => !i.registered && i.can_register) ?? [];
  const waiting = queue?.items.filter((i) => !i.registered && !i.can_register).length ?? 0;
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
                  {registered && onFile && (
                    <BatchAction session={session} book={book} id={registered} open={onFile} />
                  )}
                  {registered && (
                    <ImportReview
                      bookId={book.id}
                      sourceId={registered}
                      session={session}
                      group="bank"
                    />
                  )}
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
                  <Range
                    dates={dates}
                    period={book.period}
                    change={(d) => {
                      setDates(d);
                      reset();
                    }}
                  />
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
                    <span>UTF-8 或 GB18030 CSV · 2 MB 以内 · 本地样表格式</span>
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
                      value={filename ? previewText : content}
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
                      title="核对回单、流水和匹配建议"
                    >
                      <span>一键检查</span>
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
                <h2>我的任务 · {pending.length} 待我登记</h2>
                {waiting > 0 && <span>等待其他岗位登记 {waiting} 项</span>}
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
  business?: string;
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
  const stats = checkCounts(result.rows);
  const pct = progress(count - stats.pending, count);
  return (
    <section className="fic-results" aria-label="核对结果">
      <h2>
        已核对 {count - stats.pending} 笔 ·{' '}
        {business
          ? (result.preview_only ? '试导入有效 ' : '可登记 ') +
            result.rows.filter((r) => r.status === 'ready').length
          : '建议匹配 ' + result.rows.filter((r) => r.status === 'suggested').length}{' '}
        笔
      </h2>
      <p>
        通过 {stats.passed} · 异常 {stats.problem} · 重复 {stats.duplicate} · 未处理 {stats.pending}
      </p>
      <p>
        币种　人民币（元） · {business || '出纳'}核对{' '}
        {'template_version' in result ? ' · 模板 v' + String(result.template_version) : ''}
      </p>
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
          <span>
            {r.column ? '【' + r.column + '】' : ''}
            {r.reason}
          </span>
        </div>
      ))}
      {rows.length > limit && (
        <button className="rw-btn" onClick={() => more(limit + 20)}>
          再看 20 行
        </button>
      )}
      {result.preview_only && <p role="status">{result.preview_only}</p>}
      {!result.preview_only && (!task || task.can_register) && (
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

function Range({
  dates,
  period,
  change,
}: {
  dates: ReturnType<typeof monthBounds>;
  period: string;
  change: (v: ReturnType<typeof monthBounds>) => void;
}) {
  const bounds = monthBounds(period);
  return (
    <div className="fic-actions">
      {(['date_from', 'date_to'] as const).map((k) => (
        <label key={k}>
          {k === 'date_from' ? '起始日期' : '截止日期'}
          <input
            type="date"
            required
            min={bounds.date_from}
            max={bounds.date_to}
            value={dates[k]}
            onChange={(e) => change({ ...dates, [k]: e.target.value })}
          />
        </label>
      ))}
    </div>
  );
}
const channelNames: Record<string, string> = {
  ...Object.fromEntries(channels),
  invoice: '发票清单',
  tax_invoice_list: '税务发票',
  asset: '固定资产',
  stock: '存货',
  workbook: '计提摊销',
  bank_statement: '银行流水',
  bank_receipt: '银行回单',
};
type IntakeCounts = {
  exceptions: number;
  batches: number;
  rejected: number;
  duplicates: number;
  accepted: number;
  pending: number;
};
type Batch = {
  origin: string;
  exception_rows: number;
  source: string;
  id: string;
  filename: string;
  channel: string;
  date_from?: string;
  date_to?: string;
  template_version?: number;
  created_at: string;
  created_by_name?: string;
  finished_at?: string;
  state: string;
  total_rows: number;
  accepted_rows: number;
  duplicate_rows: number;
  rejected_rows: number;
  rows: {
    row_number: number;
    code?: string;
    record_id?: string;
    document_id?: string;
    date?: string;
    external_key?: string;
    state: string;
    message?: string;
  }[];
};
function BatchAction({
  session,
  book,
  id,
  open,
  counts,
}: {
  session: Session;
  book: BookChoice;
  id: string;
  open: OpenFile;
  counts?: Batch;
}) {
  const { data, error, reload } = useScopedQuery(
    async (signal) => {
      const result = await api<WriteoffOverview>(
        '/writeoff/overview?book_id=' + encodeURIComponent(book.id),
        session,
        { force: true, signal },
      );
      if (result.book_id !== book.id || result.period !== book.period)
        throw new Error('账套或期间已变更，请重读本批资料');
      return result;
    },
    JSON.stringify([session.scope_key, book.id, id]),
  );
  if (error)
    return (
      <p role="alert">
        {error} <button onClick={reload}>重试</button>
      </p>
    );
  if (!data) return <p role="status">正在核对本批资料…</p>;
  const file = data.files.find((f) => f.id === id);
  const batch = pendingFile(data, book.id, id);
  if (!file && !counts) return <p>请在本月进度按文件核对登记结果</p>;
  return (
    <div className="fic-actions">
      <span>
        已登记 {file?.imported_rows ?? counts?.accepted_rows} · 重复{' '}
        {file?.duplicate_rows ?? counts?.duplicate_rows} · 异常{' '}
        {file?.exception_count ?? counts?.exception_rows} · 待人工核对 {batch.count}
      </span>
      {batch.count > 0 ? (
        <button
          className="rw-action"
          onClick={() => open(id, batch.lines.length ? 'bank_statement' : 'bank_receipt')}
        >
          处理本批 {batch.count} 笔待核对
        </button>
      ) : (
        <span>本批暂无待核对记录</span>
      )}
      <small>仅统计本文件，配对不代表整月齐全或已记账。</small>
    </div>
  );
}
function History({
  onFile,
  resume,
  book,
  session,
  onOpen,
  onSource,
}: {
  book: BookChoice;
  session: Session;
  onOpen?: Props['onDeskOpen'];
  onFile: OpenFile;
  resume?: { id: string; offset: number };
  onSource: (tab: number) => void;
}) {
  const [offset, setOffset] = useState(resume?.offset ?? 0);
  const [expanded, expand] = useState(resume?.id);
  const focusFile = useRef(resume?.id);
  const { data, error, reload } = useScopedQuery(
    async (signal) => {
      const r = await api<{
        period: string;
        book_id: string;
        items: Batch[];
        limit: number;
        offset: number;
        total: number;
        sources: Record<string, IntakeCounts | null>;
      }>(
        route + '/history?book_id=' + encodeURIComponent(book.id) + '&limit=50&offset=' + offset,
        session,
        { force: true, signal },
      );
      if (
        r.period !== book.period ||
        r.book_id !== book.id ||
        r.offset !== offset ||
        r.limit !== 50 ||
        sourceMenu.some(({ id }) => r.sources[id] === undefined) ||
        sourceMenu.reduce((sum, { id }) => sum + (r.sources[id]?.batches ?? 0), 0) !== r.total
      )
        throw new Error('范围已变');
      return { ...r, page: historyPage(offset, r.limit, r.total, r.items.length) };
    },
    session.scope_key + ':' + book.id + ':' + book.period + ':' + offset,
  );
  const reset = () => (offset === 0 ? reload() : setOffset(0));
  if (error)
    return (
      <p role="alert">
        无法读取采集记录，请核对权限后重试。{' '}
        <button type="button" className="rw-btn" onClick={reset}>
          重新读取
        </button>
      </p>
    );
  if (!data || data.offset !== offset) return <p role="status">正在读取本月进度…</p>;
  const { page, items, sources, total } = data;
  return (
    <section className="fic-form">
      <h2>{book.period} · 采集进度</h2>
      <p>本月权限范围内共 {total} 批。按上传或登记批次统计，已接收仍需核对、制单和复核。</p>
      <table className="fic-sources" aria-label="本月资料汇总">
        <thead>
          <tr>
            <th scope="col">资料来源</th>
            <th scope="col">登记批数</th>
            <th scope="col">待登记批数</th>
            <th scope="col">有误或待核行数</th>
            <th scope="col">重复行数</th>
          </tr>
        </thead>
        <tbody>
          {sourceMenu.map(({ id, title, tab }) => {
            const counts = sources[id];
            const hasRows = id !== 'workbook' && id !== 'register';
            return (
              <tr key={id}>
                <th scope="row">
                  {counts ? (
                    <button type="button" onClick={() => onSource(tab)}>
                      {title}
                    </button>
                  ) : (
                    title
                  )}
                </th>
                {counts ? (
                  <>
                    <td>{counts.batches}</td>
                    <td>{counts.pending}</td>
                    <td>{hasRows ? counts.rejected + counts.exceptions : '—'}</td>
                    <td>{hasRows ? counts.duplicates : '—'}</td>
                  </>
                ) : (
                  <td colSpan={4}>不在当前权限范围</td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="fic-actions">
        <strong>批次记录</strong>
        {page.first > 0 && (
          <span>
            第 {page.first}–{page.last} 批，共 {total} 批
          </span>
        )}
        {total > 50 || offset > 0 ? (
          <>
            <button
              type="button"
              className="rw-btn"
              disabled={page.previous === null}
              onClick={() => setOffset(page.previous ?? 0)}
            >
              上一页
            </button>
            <button
              type="button"
              className="rw-btn"
              disabled={page.next === null}
              onClick={() => setOffset(page.next ?? 0)}
            >
              下一页
            </button>
          </>
        ) : null}
        <button type="button" className="rw-btn" onClick={reset}>
          刷新
        </button>
      </div>
      {items.some((b) => b.state === 'completed' && b.finished_at && b.accepted_rows > 0) && (
        <details open>
          <summary>最近成功登记（本页）</summary>
          {[...new Set(items.map((b) => b.channel))].map((channel) => {
            const latest = items
              .filter(
                (b) =>
                  b.channel === channel &&
                  b.state === 'completed' &&
                  b.finished_at &&
                  b.accepted_rows > 0,
              )
              .sort((a, b) => Date.parse(b.finished_at!) - Date.parse(a.finished_at!))[0];
            return (
              latest && (
                <p key={channel}>
                  {channelNames[channel] || '其他资料'} ·{' '}
                  {latest.finished_at!.slice(0, 16).replace('T', ' ')} · {latest.accepted_rows} 行
                </p>
              )
            );
          })}
        </details>
      )}
      {!items.length && (
        <p>{offset ? '本页已无记录，请刷新。' : '当前范围暂无登记记录，请选择上方资料来源。'}</p>
      )}
      {items.map((b) => {
        const name = channelNames[b.channel] || '其他资料';
        const gaps =
          b.date_from && b.date_to && b.rows.length === b.total_rows
            ? periodHoles(
                b.date_from,
                b.date_to,
                b.rows.filter((r) => r.state === 'accepted').map((r) => r.date || ''),
              )
            : [];
        return (
          <details
            key={b.id}
            open={b.id === expanded}
            ref={(el) => {
              if (el && focusFile.current === b.id) {
                focusFile.current = undefined;
                el.querySelector('summary')?.focus();
              }
            }}
            onToggle={(e) => {
              const show = e.currentTarget.open;
              expand((id) => (show ? b.id : id === b.id ? undefined : id));
            }}
          >
            <summary>
              {name} · {b.filename} ·{' '}
              {b.origin === 'handoff' ? (
                '待登记'
              ) : b.state === 'recorded' ? (
                '已登记'
              ) : (
                <>
                  已接收 {b.accepted_rows} 行（其中待核 {b.exception_rows}） · 未通过{' '}
                  {b.rejected_rows} · 重复 {b.duplicate_rows} · 未处理{' '}
                  {Math.max(0, b.total_rows - b.accepted_rows - b.rejected_rows - b.duplicate_rows)}
                </>
              )}
            </summary>
            {b.origin === 'file' && b.id === expanded && (
              <BatchAction
                key={b.id}
                id={b.id}
                counts={b}
                session={session}
                book={book}
                open={(id, kind) => onFile(id, kind, offset)}
              />
            )}
            <p>
              {sourceMenu.find((s) => s.id === b.source)?.title} · 经办{' '}
              {b.created_by_name || '暂无姓名'} ·{' '}
              {(b.finished_at || b.created_at).slice(0, 16).replace('T', ' ')} ·{' '}
              {b.state === 'completed' || b.state === 'recorded'
                ? '已登记'
                : b.state === 'queued' || b.state === 'running'
                  ? '处理中'
                  : '待核对'}{' '}
              {b.template_version ? ' · 模板 v' + b.template_version : ''}
            </p>
            {b.date_from && (
              <p>
                {b.date_from} 至 {b.date_to}
              </p>
            )}
            {gaps.length > 0 && (
              <p>本批未见记录（请核对是否有业务）　{gaps.map((d) => d.slice(5)).join('、')}</p>
            )}
            {b.rows.map((r) => (
              <p key={r.row_number}>
                {r.document_id && onOpen && (
                  <button
                    type="button"
                    className="rw-btn"
                    onClick={() =>
                      onOpen({
                        section: 'documents',
                        companyId: book.company_id,
                        bookId: book.id,
                        period: book.period,
                        documentId: r.document_id,
                        documentType: 'income_confirmation',
                      })
                    }
                  >
                    打开收入确认单
                  </button>
                )}
                {r.record_id && <span title={r.record_id}>记录 {r.record_id.slice(-8)} · </span>}第{' '}
                {r.row_number} 行　{r.external_key} {r.date} ·{' '}
                {r.state === 'accepted'
                  ? r.code === 'exception'
                    ? '已接收，待核对'
                    : '已接收'
                  : r.state === 'duplicate'
                    ? '重复'
                    : '异常'}{' '}
                {r.message}
              </p>
            ))}
            {b.rows.length < b.total_rows && <p>这里只展示部分明细，请打开原任务核实。</p>}
          </details>
        );
      })}
    </section>
  );
}
