import { DecisionBasis, type Basis } from './DecisionBasis';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { FileSpreadsheet, UploadCloud } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Modal } from './AppPrimitives';
import { useScopedQuery } from './useScopedQuery';
import type { PoolBook } from './PoolItemLink';
import type { PoolTrace } from './pool-types';
import { api, apiBlob, errorMessage } from './api';
import { yuan } from './intake-progress';
import { IndustryPanel, type IndustrySummary, type PeriodDetail } from './industry-period';
import type { BookChoice, Session } from './types';
import './original-sheet.css';

const IndustryLedger = lazy(() => import('./IndustryLedger'));
const ledgerTitles: Record<string, string> = {
  taxi_ledger: '单车经营台账',
  property_prepaid: '合同分摊台账',
  media_schedule: '项目核算台账',
  media_followup: '项目核算台账',
};
const SheetIntakeBatch = lazy(() => import('./SheetIntakeBatch'));
const GroupQuery = lazy(() => import('./GroupQuery'));

const templates = {
  taxi: ['出租车收款', '车牌号（也可从摘要识别）'],
  taxi_ledger: [
    '单车收支与欠费',
    '单号、车牌号、驾驶员编号、合同号、到期日、实收、代付、押金、维修、保险、折旧。金额填应收，实收不含待核代付',
  ],
  property: ['物业收费', '小区、收费项目、收款方式'],
  property_prepaid: [
    '物业预收摊销',
    '单号、小区、收费项目、收款方式、合同号、开始月份、结束月份、退款',
  ],
  utilities: ['代收水电核对', '单号、小区、收费项目、收款方式、退款、已解缴'],
  media: ['传媒项目', '项目编号'],
  media_schedule: [
    '传媒排期与毛利',
    '单号、项目编号、客户、开始月份、结束月份、本期成本、本期开票、本期回款',
  ],
  media_followup: [
    '传媒结项补票与回款',
    '单号、项目编号、客户、补开发票、本期回款。金额填原合同额，每个项目按月汇总一行，仅核对已到期项目',
  ],
  management: ['管理费用', '部门、关联方'],
  hospital: ['医院科室汇总', '科室、就诊类型、结算类型。只核对脱敏汇总，不收患者明细，暂不登记'],
  hospital_check: [
    '医保回款核对',
    '科室、就诊类型、结算类型、自费到账、医保申报、医保拨付、医保拒付。金额填日结额，仅预览脱敏汇总',
  ],
  hospital_stock: [
    '药耗收发核对',
    '科室、类别（药品或耗材）、期初、入库、期末。金额填耗用额，仅预览脱敏汇总',
  ],
};
function scheduled(recipe: string) {
  return recipe === 'property_prepaid' || recipe === 'media_schedule';
}
type Recipe = keyof typeof templates;
type Detail = PeriodDetail;
export function postingCandidates<
  T extends { status: string; posted_id?: string | null; reversal_id?: string | null },
>(rows: T[]) {
  return rows.filter(
    (v) => ['approved', 'exported'].includes(v.status) && v.posted_id === null && !v.reversal_id,
  );
}
type Result = {
  decision_basis?: Basis;
  industry?: IndustrySummary;
  book_id: string;
  company_id: string;
  period: string;
  recipe: Recipe;
  version: string;
  sha256: string;
  sheet: string;
  encoding: string;
  header_line: number;
  verified: boolean;
  can_register: boolean;
  voucher_blocker?: string;
  registration_blocker?: string;
  company_column: boolean;
  fingerprint: string;
  total_cents: number;
  detail_count: number;
  dimensions: string[];
  details: Detail[];
  groups: { keys: string[]; count: number; total_cents: number; lines: number[] }[];
  checks: { line: number; label: string; total_cents: number }[];
  registration?: {
    id: string;
    replayed: boolean;
    status: string;
    filename: string;
    source_version: number;
    fingerprint: string;
  };
  can_confirm?: boolean;
  can_prepare?: boolean;
  can_review?: boolean;
  has_original?: boolean;
  accounts?: {
    code: string;
    name: string;
    side?: 'debit' | 'credit';
    auxiliary_sources?: Record<string, string[]>;
  }[];
  can_post?: boolean;
  can_correct?: boolean;
  batches?: {
    id: string;
    source_version: number;
    row_count: number;
    total_cents: number;
    status: string;
  }[];
  revisions?: { version: number; reason: string; previous_id: string }[];
  needs_opening?: boolean;
  vouchers?: {
    draft_id: string;
    can_recheck_aux?: boolean;
    status: string;
    group_index: number;
    version: number;
    posted_id: string | null;
    voucher_no: number | null;
    voucher_type: string | null;
    reversal_id: string | null;
    voucher_date: string;
    amount_cents: number;
  }[];
  reopened?: boolean;
};

type Side = 'debit' | 'credit';
const auxNames: Record<string, string> = {
  department: '部门',
  project: '项目',
  counterparty: '往来单位',
  employee: '员工',
};
const sideNames = { debit: '借方', credit: '贷方' };
const sides: Side[] = ['debit', 'credit'];
type Archive = { id: string; field: string; raw: string; name: string; code?: string };
type AuxCheck = {
  draft_id: string;
  envelope_id: string;
  book_id: string;
  version: number;
  confirmed?: boolean;
  fingerprint?: string;
  changes: {
    side: Side;
    kind: string;
    previous: Archive & { version?: number; account_version: number };
    current: Archive & { version?: number; account_version: number };
  }[];
};
type Plan = {
  book_id: string;
  envelope_id: string;
  state: string;
  fingerprint: string;
  total_cents: number;
  items: {
    date: string;
    description: string;
    total_cents: number;
    debit_aux: Record<string, Archive>;
    credit_aux: Record<string, Archive>;
  }[];
};

export default function OriginalSheet({
  session,
  book,
  onBusy,
}: {
  session: Session;
  book: BookChoice;
  onBusy: (busy: boolean) => void;
}) {
  const [recipe, choose] = useState<Recipe | ''>('');
  const [mode, setMode] = useState<'new' | 'append' | 'correct'>('new');
  const [replacing, setReplacing] = useState('');
  const [reason, setReason] = useState('');
  function resetBatch() {
    setMode('new');
    setReason('');
    setReplacing('');
  }
  const [intake, setIntake] = useState(false);
  const [searching, setSearching] = useState(false);
  const canSearch =
    !!session.role &&
    ['owner', 'admin', 'operator', 'reviewer'].includes(session.role) &&
    (book.permissions.edit || book.permissions.review);
  const queryOpen = searching && canSearch;
  const [ledger, setLedger] = useState('');
  const title = ledgerTitles[recipe];
  const showLedger =
    title && (book.permissions.edit || book.permissions.review) && !queryOpen && !intake;
  const ledgerKey = JSON.stringify([session.scope_key, book.id, book.period, recipe]);
  const file = useRef<File | undefined>(undefined);
  const active = useRef<AbortController | undefined>(undefined);
  const [result, show] = useState<Result>();
  const [busy, progress] = useState('');
  const [error, fail] = useState('');
  useEffect(
    () => () => {
      active.current?.abort();
      onBusy(false);
    },
    [onBusy],
  );
  function reset() {
    file.current = undefined;
    show(undefined);
    fail('');
  }
  async function run(
    original: File | 'history' | undefined,
    confirm?: string,
    selected = '',
    chosen = recipe,
  ) {
    if (!original || chosen === '' || active.current) return;
    if (original === 'history') resetBatch();
    if (!confirm) reset();
    if (original !== 'history' && (!original.size || original.size > 10 * 1024 * 1024)) {
      fail('请选择非空原表，文件最大 10 MB。');
      return;
    }
    const c = new AbortController();
    active.current = c;
    onBusy(true);
    fail('');
    progress(
      original === 'history'
        ? '正在读取已登记明细…'
        : confirm
          ? '正在登记草稿，请等待登记结果，暂勿刷新…'
          : '正在核对明细与合计…',
    );
    const path = '/fsc/books/' + encodeURIComponent(book.id) + '/original-sheet';
    const body = new FormData();
    if (original !== 'history') body.set('file', original);
    if (mode === 'append') body.set('append', 'true');
    if (mode === 'correct') {
      body.set('replace_id', replacing);
      body.set('reason', reason.trim());
    }
    body.set('recipe', chosen);
    if (confirm) body.set('confirm_fingerprint', confirm);
    try {
      const next =
        original === 'history'
          ? await api<Result>(
              path +
                '?recipe=' +
                encodeURIComponent(chosen) +
                (selected ? '&envelope_id=' + encodeURIComponent(selected) : ''),
              session,
              {
                force: true,
                signal: c.signal,
              },
            )
          : await api<Result>(path, session, { method: 'POST', body, signal: c.signal });
      if (
        next.book_id !== book.id ||
        next.period !== book.period ||
        next.company_id !== book.company_id ||
        next.recipe !== chosen ||
        (selected && next.registration?.id !== selected) ||
        (confirm && (next.fingerprint !== confirm || !next.registration))
      )
        throw new Error('账套或核对结果不一致，请重新选择原表');
      if (!c.signal.aborted) {
        file.current =
          original !== 'history' && next.can_register && !next.registration ? original : undefined;
        if (next.registration) resetBatch();
        show(next);
      }
    } catch (e) {
      if (!c.signal.aborted) {
        reset();
        fail(errorMessage(e) + (confirm ? ' 请先查看本月已登记原表，核实本批结果后再操作。' : ''));
      }
    } finally {
      if (!c.signal.aborted) {
        active.current = undefined;
        onBusy(false);
        progress('');
      }
    }
  }
  return (
    <section className="fic-form original-sheet" aria-label="行业原表核对">
      <header>
        <h2>
          <FileSpreadsheet size={18} aria-hidden="true" />
          行业原表核对
        </h2>
        {!queryOpen && <span>核对明细 → 独立确认 → 汇总制单 → 凭证审核</span>}
        {!queryOpen && (book.permissions.edit || book.permissions.review) && (
          <button
            className="rw-btn"
            type="button"
            aria-expanded={intake}
            disabled={!!busy}
            onClick={() => setIntake(!intake)}
          >
            {intake ? '收起多表接收' : '多表接收与接续'}
          </button>
        )}
        {canSearch && (
          <button
            type="button"
            className="rw-btn"
            aria-expanded={queryOpen}
            disabled={!!busy}
            onClick={() => setSearching(!queryOpen)}
          >
            {queryOpen ? '收起查数' : '跨单位查数'}
          </button>
        )}
        {!queryOpen && recipe && !recipe.startsWith('hospital') && (
          <button className="rw-btn" disabled={!!busy} onClick={() => void run('history')}>
            {busy && !result?.registration ? '本月登记记录' : '查看本月已登记原表'}
          </button>
        )}
        {showLedger && (
          <button
            type="button"
            disabled={!!busy}
            className="rw-btn"
            aria-expanded={ledger === ledgerKey}
            onClick={() => setLedger(ledger === ledgerKey ? '' : ledgerKey)}
          >
            {ledger === ledgerKey ? '收起' : '查看'}
            {title}
          </button>
        )}
      </header>
      {showLedger && ledger === ledgerKey && (
        <Suspense fallback={<p role="status">正在读取台账…</p>}>
          <IndustryLedger
            key={
              ledgerKey + JSON.stringify([result?.registration?.id, result?.registration?.status])
            }
            session={session}
            book={book}
            recipe={recipe === 'media_followup' ? 'media_schedule' : recipe}
            title={title}
            busy={!!busy}
            openBatch={(id, followup) => {
              resetBatch();
              setLedger('');
              const kind = followup
                ? 'media_followup'
                : recipe === 'media_followup'
                  ? 'media_schedule'
                  : recipe;
              choose(kind);
              void run('history', undefined, id, kind);
            }}
          />
        </Suspense>
      )}
      {queryOpen && (
        <Suspense fallback={<p role="status">正在打开跨单位查数…</p>}>
          <p>查询范围为已授权单位。收起后继续核对当前原表，不切换账套。</p>
          <GroupQuery session={session} period={book.period} />
        </Suspense>
      )}
      <div hidden={queryOpen}>
        {intake && (
          <Suspense fallback={<p>正在读取批次…</p>}>
            <SheetIntakeBatch
              key={JSON.stringify([session.scope_key, book.id, book.period, book.company_id])}
              session={session}
              book={book}
              labels={templates}
              disabled={!!busy}
              onBusy={(v) => {
                progress(v ? '正在办理批次…' : '');
                onBusy(v);
              }}
              onOpen={(kind, id) => {
                if (!Object.prototype.hasOwnProperty.call(templates, kind)) return;
                const type = kind as Recipe;
                choose(type);
                resetBatch();
                setIntake(false);
                void run('history', undefined, id, type);
              }}
            />
          </Suspense>
        )}
        <fieldset
          disabled={!!busy && intake}
          style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}
          hidden={intake}
        >
          <div className="os-input">
            <div>
              <label>
                表格类型
                <select
                  value={recipe}
                  disabled={!!busy}
                  onChange={(e) => {
                    reset();
                    resetBatch();
                    choose(e.target.value as Recipe);
                  }}
                >
                  <option value="">选择原系统导出的表</option>
                  {Object.entries(templates).map(([key, [label]]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <p>
                {recipe === ''
                  ? '先选表格类型，再上传未经改动的明细表。'
                  : '需要日期、金额（元）、' + templates[recipe][1] + '。'}
              </p>
              {recipe === 'taxi_ledger' && (
                <small>可加“配件”列。维修费请剔除单列配件，押金填合同余额。无配件消耗填 0。</small>
              )}
              {scheduled(recipe) && (
                <p>
                  日期填本期台账日期，金额填不含税合同总额。月份按年-月填写。每月上传当月有效合同，确认未重复入账。
                  变更时加“期初已确认”和“变更依据”列，已确认金额须与历史入账一致。
                  {recipe === 'property_prepaid'
                    ? '退款填截至本期累计退款，已变更合同后续月份继续填写依据。'
                    : '可加“补开发票”列，金额与本期开票分开填写。改期后继续填写依据。'}
                </p>
              )}
              <small>
                小计按段核对，合计核对全表金额列。
                {recipe.startsWith('hospital')
                  ? '禁止上传患者信息。'
                  : '保留原表，发现差额请回原系统检查。'}
              </small>
              {recipe && !recipe.startsWith('hospital') && book.permissions.edit && (
                <div>
                  {mode === 'correct' ? (
                    <>
                      <label>
                        更正批次 {replacing.slice(0, 8)} 的原因
                        <input
                          value={reason}
                          disabled={!!busy}
                          maxLength={200}
                          onChange={(e) => {
                            reset();
                            setReason(e.target.value);
                          }}
                        />
                      </label>
                      <button
                        type="button"
                        className="rw-btn"
                        disabled={!!busy}
                        onClick={() => {
                          resetBatch();
                          reset();
                        }}
                      >
                        取消更正
                      </button>
                      <small>上传完整更正表。原件保留，须重新确认后才能制单。</small>
                    </>
                  ) : (
                    <label>
                      <input
                        type="checkbox"
                        disabled={!!busy}
                        checked={mode === 'append'}
                        onChange={(e) => {
                          reset();
                          setMode(e.target.checked ? 'append' : 'new');
                        }}
                      />
                      同月追加不同批次（分别制单）
                    </label>
                  )}
                </div>
              )}
            </div>
            <label
              className="os-drop"
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                if (recipe === '' || busy) return;
                if (e.dataTransfer.files.length !== 1) {
                  reset();
                  fail('一次只能上传一份原表。');
                  return;
                }
                void run(e.dataTransfer.files[0]);
              }}
            >
              <UploadCloud aria-hidden="true" size={22} />
              {busy || '点击上传或拖入原表'}
              <small>CSV 或单页 XLSX · 最大 10 MB</small>
              <input
                disabled={!!busy || recipe === ''}
                aria-label="上传原表"
                type="file"
                accept=".csv,.xlsx"
                onChange={(e) => {
                  void run(e.target.files?.[0]);
                  e.target.value = '';
                }}
              />
            </label>
          </div>
          {busy && <p role="status">{busy}</p>}
          {error && <p role="alert">{error}</p>}
          {result && (
            <SheetResults
              key={result.fingerprint}
              result={result}
              book={book}
              busy={!!busy}
              onSave={() => void run(file.current, result.fingerprint)}
            />
          )}
          {result?.registration && result.reopened && (
            <div className="os-summary">
              {result.batches && result.batches.length > 1 && (
                <label>
                  本月登记批次
                  <select
                    value={result.registration.id}
                    disabled={!!busy}
                    onChange={(e) => void run('history', undefined, e.target.value)}
                  >
                    {result.batches.map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.id.slice(0, 8)} · 第{b.source_version}版 · {b.row_count}行 ·{' '}
                        {yuan(b.total_cents)}元 · {b.status === 'confirmed' ? '已确认' : '待确认'}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {result.revisions?.map((v) => (
                <span key={v.version}>
                  第{v.version}版更正自 {v.previous_id.slice(0, 8)} · {v.reason}
                </span>
              ))}
              {result.can_correct && (
                <button
                  className="rw-btn"
                  type="button"
                  disabled={!!busy}
                  onClick={() => {
                    setReplacing(result.registration!.id);
                    setMode('correct');
                    reset();
                  }}
                >
                  更正本批原表
                </button>
              )}
            </div>
          )}
          {result?.registration && (
            <SheetHandover
              key={result.registration.id + result.registration.status}
              data={result}
              session={session}
              onRefresh={() => void run('history', undefined, result.registration?.id)}
              onProgress={(label) => {
                progress(label);
                onBusy(!!label);
              }}
            />
          )}
        </fieldset>
      </div>
    </section>
  );
}

type InspectionReference = NonNullable<PoolTrace['sheet']>;
export function matchesInspectionSheet(
  result: {
    book_id: string;
    period: string;
    company_id: string;
    recipe: string;
    verified: boolean;
    registration?: { id: string; fingerprint: string };
  },
  book: PoolBook,
  sheet: InspectionReference,
) {
  return (
    !!book.company_id &&
    result.company_id === book.company_id &&
    result.book_id === book.id &&
    result.period === book.period &&
    result.verified === true &&
    result.recipe === sheet.recipe &&
    !!sheet.id &&
    !!sheet.fingerprint &&
    result.registration?.id === sheet.id &&
    result.registration.fingerprint === sheet.fingerprint
  );
}

export function InspectionSheet({
  book,
  session,
  sheet,
  onClose,
}: {
  book: PoolBook;
  session: Session;
  sheet: InspectionReference;
  onClose: () => void;
}) {
  const { data, error } = useScopedQuery(
    async (signal) => {
      const result = await api<Result>(
        '/fsc/books/' +
          encodeURIComponent(book.id) +
          '/original-sheet?recipe=' +
          encodeURIComponent(sheet.recipe) +
          '&envelope_id=' +
          encodeURIComponent(sheet.id),
        session,
        { signal, force: true },
      );
      if (!matchesInspectionSheet(result, book, sheet))
        throw Error('原表范围或版本已变化，请重新核查');
      return result;
    },
    JSON.stringify([session.scope_key, book.id, book.company_id, book.period, sheet]),
  );
  return (
    <Modal title="原表明细" onClose={onClose}>
      {error ? (
        <p role="alert">{error}</p>
      ) : data ? (
        <div className="original-sheet">
          <SheetResults result={data} book={book} busy={false} />
        </div>
      ) : (
        <p role="status">正在核对已登记原表…</p>
      )}
      <button type="button" className="dw-button" onClick={onClose}>
        返回异常详情
      </button>
    </Modal>
  );
}

function SheetResults({
  result: r,
  book,
  busy,
  onSave,
}: {
  result: Result;
  book: PoolBook & Partial<Pick<BookChoice, 'name' | 'company_name'>>;
  busy: boolean;
  onSave?: () => void;
}) {
  const [limit, expand] = useState(20);
  const [query, setQuery] = useState('');
  const rows = new Map(r.details.map((item) => [item.line, item]));
  const term = query.trim().toLowerCase();
  const matches = r.groups.filter(
    (g) =>
      !term ||
      g.keys.some((k) => k.toLowerCase().includes(term)) ||
      g.lines.some((n) => {
        const row = rows.get(n);
        return [row?.external_id, row?.industry?.contract, row?.industry?.driver].some((k) =>
          k?.toLowerCase().includes(term),
        );
      }),
  );
  return (
    <div className="os-output">
      <div className="os-summary" role="status">
        <strong data-valid={r.verified}>
          {r.verified ? '原表合计相符' : '缺少全表合计，仅供查阅'}
        </strong>
        <span>
          明细 {r.detail_count} 行 · 汇总 {r.groups.length} 组
        </span>
        <strong>合计 {yuan(r.total_cents)} 元</strong>
      </div>
      {r.decision_basis && (
        <DecisionBasis basis={r.decision_basis} period={book.period} bookId={book.id} />
      )}
      {r.voucher_blocker && (
        <p role="alert">
          {r.voucher_blocker}，不可汇总制单。
          {r.registration_blocker ? '请按提示拆分后重新上传。' : '登记只保留核对结果和原表。'}
        </p>
      )}
      <details>
        <summary>
          核对依据 · 表头第 {r.header_line} 行 · 小计及合计 {r.checks.length} 行
        </summary>
        <p>
          来源 {r.sheet} · {r.encoding} · {r.version}
        </p>
        <p>
          文件指纹 SHA-256 <code>{r.sha256}</code>
        </p>
        {r.checks.map((check) => (
          <p key={check.line}>
            第 {check.line} 行 · {check.label} {yuan(check.total_cents)} 元
          </p>
        ))}
      </details>
      <label className="os-search">
        查找分组或单号
        <input
          type="search"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            expand(20);
          }}
          placeholder={'如' + r.dimensions[0] + '、单据号'}
        />
      </label>
      {term && (
        <p role="status">
          {matches.length
            ? '匹配 ' + matches.length + ' 组，保留组内全部明细，合计仍为全表金额'
            : '未找到对应明细'}
        </p>
      )}
      {r.industry ? (
        <IndustryPanel
          industry={r.industry}
          recipe={r.recipe}
          groups={r.groups}
          shown={matches}
          rows={rows}
        />
      ) : (
        <>
          <div className="os-row os-head">
            <span>{r.dimensions.join(' / ')}</span>
            <span>明细</span>
            <span>金额（元）</span>
          </div>
          {matches.slice(0, limit).map((group) => (
            <details key={group.lines[0]}>
              <summary>
                <span className="os-row">
                  <b>{group.keys.join(' / ')}</b>
                  <span>{group.count} 行</span>
                  <strong>{yuan(group.total_cents)}</strong>
                </span>
              </summary>
              {r.vouchers
                ?.filter((v) => r.groups[v.group_index] === group)
                .map((v) => (
                  <p key={v.draft_id}>
                    对应凭证　
                    {v.voucher_no
                      ? `${v.voucher_type}-${v.voucher_no}`
                      : '草稿 ' + v.draft_id.slice(-8)}{' '}
                    · 第 {v.version} 版 {v.reversal_id ? '已冲销' : ''}
                  </p>
                ))}
              <OriginalLines lines={group.lines} rows={rows} />
            </details>
          ))}
          {matches.length > limit && (
            <button className="rw-btn" onClick={() => expand(limit + 20)}>
              更多汇总（还有 {matches.length - limit} 组）
            </button>
          )}
        </>
      )}
      <footer>
        <span>
          {book.company_name || book.name || templates[r.recipe][0]} · {book.period}{' '}
          {r.company_column ? '· 已核对单位列' : '· 无单位列，请核实归属'}
        </span>
        {r.registration ? (
          <strong role="status">
            {r.reopened
              ? '本月登记记录'
              : r.registration.replayed
                ? '该原表已登记过，未重复写入'
                : '已登记核对草稿'}{' '}
            · {r.registration.status === 'confirmed' ? '核对已确认' : '待核对'}
          </strong>
        ) : r.can_register && onSave ? (
          <button className="rw-action" disabled={busy} onClick={onSave}>
            登记核对草稿
          </button>
        ) : (
          <span>
            {r.verified && !r.registration_blocker && !r.recipe.startsWith('hospital')
              ? '仅供核对，登记须账期开放并由授权出纳、核算会计或有复核权限的管理员办理'
              : '仅供核对，未登记'}
          </span>
        )}
      </footer>
      {!r.registration && !r.recipe.startsWith('hospital') && !r.voucher_blocker && (
        <small>登记时保留原文件与核对明细。原表确认后才能制单。</small>
      )}
    </div>
  );
}

function SheetHandover({
  data: r,
  session,
  onRefresh,
  onProgress,
}: {
  data: Result;
  session: Session;
  onRefresh: () => void;
  onProgress: (label: string) => void;
}) {
  const receipt = r.registration!;
  const base =
    '/fsc/books/' +
    encodeURIComponent(r.book_id) +
    '/original-sheet/' +
    encodeURIComponent(receipt.id);
  const [debit, setDebit] = useState('');
  const [credit, setCredit] = useState('');
  const [sources, selectSources] = useState<Record<Side, Record<string, string>>>({
    debit: {},
    credit: {},
  });
  const required = (side: Side) =>
    Object.entries(
      r.accounts?.find((a) => a.code === (side === 'debit' ? debit : credit))?.auxiliary_sources ??
        {},
    );
  const incomplete = sides.some((side) =>
    required(side).some(([kind, fields]) => !fields.includes(sources[side][kind])),
  );
  function changeSources(side: Side, next: Record<string, string>) {
    selectSources((old) => ({ ...old, [side]: next }));
    setPlan(undefined);
    check(false);
  }
  const [plan, setPlan] = useState<Plan>();
  const [checked, check] = useState(false);
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController>();
  useEffect(() => () => controller.current?.abort(), []);
  const rows = r.vouchers ?? [];
  const [selectedDraft, selectDraft] = useState('');
  const [auxCheck, setAuxCheck] = useState<AuxCheck>();
  const eligible = rows.filter((v) => v.can_recheck_aux);
  const target = eligible.find((v) => v.draft_id === selectedDraft) ?? eligible[0];
  const waiting = rows.filter((d) => d.status === 'draft').length;
  const frozen = rows.filter((d) => d.status === 'exported').length;
  const pending = postingCandidates(rows);
  const posted = rows.filter((v) => v.posted_id);
  const formal = new URLSearchParams({ book: r.book_id, company: r.company_id, period: r.period });
  const query = new URLSearchParams({
    review_company: r.company_id,
    book: r.book_id,
    company: r.company_id,
    period: r.period,
    review_period: r.period,
    review_template: 'original_sheet',
  });
  async function act(
    task: 'file' | 'confirm' | 'preview' | 'make' | 'post' | 'inspect' | 'recheck',
  ) {
    if (controller.current) return;
    const c = new AbortController();
    controller.current = c;
    setBusy(true);
    setProblem('');
    onProgress(
      {
        file: '正在核对原件…',
        confirm: '正在确认原表…',
        preview: '正在生成预览…',
        make: '正在生成凭证草稿…',
        post: '正在记账…',
        inspect: '正在核对辅助档案…',
        recheck: '正在更新核对依据…',
      }[task],
    );
    let refresh = false;
    try {
      const signal = c.signal;
      if (task === 'file') {
        const blob = await apiBlob(base + '/file', session, { signal });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = receipt.filename;
        a.click();
        window.setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      } else if (task === 'inspect' || task === 'recheck') {
        if (
          !target ||
          (task === 'recheck' && (!auxCheck?.fingerprint || auxCheck.draft_id !== target.draft_id))
        )
          return;
        const reply = await api<AuxCheck>(
          base + '/drafts/' + encodeURIComponent(target.draft_id) + '/recheck-aux',
          session,
          {
            method: 'POST',
            signal,
            body: { confirm_fingerprint: task === 'recheck' ? auxCheck?.fingerprint : '' },
          },
        );
        if (
          reply.book_id !== r.book_id ||
          reply.envelope_id !== receipt.id ||
          reply.draft_id !== target.draft_id ||
          (task === 'inspect'
            ? reply.version !== target.version ||
              !!reply.confirmed ||
              (reply.changes.length && !reply.fingerprint)
            : !reply.confirmed ||
              reply.fingerprint !== auxCheck?.fingerprint ||
              reply.version < target.version)
        )
          throw new Error('档案核对结果与当前凭证不符，请刷新后核实');
        setAuxCheck(task === 'inspect' ? reply : undefined);
        check(false);
        refresh = task === 'recheck';
      } else if (task === 'post') {
        if (!checked || !r.can_post || !pending.length) return;
        for (const [index, v] of pending.entries()) {
          if (signal.aborted) return;
          onProgress('正在记账 ' + (index + 1) + ' / ' + pending.length + ' 张');
          const reply = await api<{
            voucher: { book_id: string; source_id: string; id: string };
            posting: string;
          }>(
            '/books/' +
              encodeURIComponent(r.book_id) +
              '/drafts/' +
              encodeURIComponent(v.draft_id) +
              '/post',
            session,
            {
              method: 'POST',
              signal,
              body: {
                expected_version: v.version,
                command_key: 'industry-post-' + v.draft_id + '-' + v.version,
                voucher_date: v.voucher_date,
              },
            },
          );
          if (
            reply.posting !== 'posted' ||
            reply.voucher.book_id !== r.book_id ||
            reply.voucher.source_id !== v.draft_id ||
            !reply.voucher.id
          )
            throw new Error('记账结果与原表不符');
        }
        refresh = true;
      } else if (task === 'confirm') {
        await api('/fsc/imports/' + encodeURIComponent(receipt.id) + '/confirm', session, {
          method: 'POST',
          signal,
          body: {
            expected_version: receipt.source_version,
            expected_fingerprint: receipt.fingerprint,
          },
        });
        refresh = true;
      } else {
        const result = await api<Plan>(base + '/drafts', session, {
          method: 'POST',
          signal,
          body: {
            accounts: {
              debit,
              credit,
              debit_sources: sources.debit,
              credit_sources: sources.credit,
            },
            confirm_fingerprint: task === 'make' ? plan?.fingerprint : '',
          },
        });
        if (
          result.book_id !== r.book_id ||
          result.envelope_id !== receipt.id ||
          result.total_cents !==
            (scheduled(r.recipe) ? r.industry?.totals.current : r.total_cents) ||
          result.items.length !== r.groups.length
        )
          throw new Error('原表和汇总结果不符，请重新核对');
        if (task === 'preview') {
          if (
            result.state !== 'preview' ||
            !result.fingerprint ||
            result.items.some(
              (g, i) =>
                g.total_cents !==
                (scheduled(r.recipe)
                  ? r.industry?.groups[i]?.values.current
                  : r.groups[i].total_cents),
            )
          )
            throw new Error('凭证预览与分组金额不符');
          for (const [index, item] of result.items.entries()) {
            for (const side of sides) {
              const entries = item[side === 'debit' ? 'debit_aux' : 'credit_aux'] ?? {};
              if (
                Object.keys(entries).length !== required(side).length ||
                required(side).some(([kind]) => {
                  const entry = entries[kind];
                  const column = sources[side][kind];
                  return (
                    !entry?.id ||
                    !entry.name ||
                    entry.field !== column ||
                    entry.raw !== r.groups[index].keys[r.dimensions.indexOf(column)]
                  );
                })
              )
                throw new Error('辅助档案与原表分组不符，请重新核对');
            }
          }
          setPlan(result);
          check(false);
        } else {
          if (
            !['created', 'replayed'].includes(result.state) ||
            result.fingerprint !== plan?.fingerprint
          )
            throw new Error('请刷新本月登记记录，核对草稿状态');
          refresh = true;
        }
      }
    } catch (e) {
      if (!c.signal.aborted) {
        setProblem(
          errorMessage(e) +
            (task === 'post'
              ? ' 已停止后续记账。请先刷新办理进度，核实已记账凭证后续办。'
              : task === 'make' || task === 'confirm' || task === 'recheck'
                ? ' 请先刷新核实结果。'
                : ''),
        );
        setPlan(undefined);
        setAuxCheck(undefined);
        check(false);
      }
    } finally {
      if (!c.signal.aborted) {
        controller.current = undefined;
        setBusy(false);
        onProgress('');
        if (refresh) onRefresh();
      }
    }
  }
  const choices = (side: 'debit' | 'credit') =>
    r.accounts?.filter((a) => !scheduled(r.recipe) || a.side === side) ?? [];
  const picker = (
    side: 'debit' | 'credit',
    name: string,
    code: string,
    set: (value: string) => void,
  ) => (
    <label>
      {name}
      <select
        aria-label={name}
        value={code}
        disabled={busy}
        onChange={(event) => {
          set(event.target.value);
          changeSources(side, {});
        }}
      >
        <option value="">请选择科目</option>
        {choices(side).map((a) => (
          <option key={a.code} value={a.code}>
            {a.code} {a.name}
          </option>
        ))}
      </select>
    </label>
  );
  return (
    <section className="os-handover" aria-label="汇总制单与交接">
      <div className="os-summary">
        <strong>办理进度</strong>
        <button className="rw-btn" disabled={busy} onClick={onRefresh}>
          刷新办理进度
        </button>
        {(r.has_original || !r.reopened) && (
          <button className="rw-btn" disabled={busy} onClick={() => void act('file')}>
            下载登记原表
          </button>
        )}
      </div>
      {problem && <p role="alert">{problem}</p>}
      {r.reopened && !r.has_original ? (
        <p>历史登记未留存原文件，请核对档案，暂不能汇总制单。</p>
      ) : receipt.status === 'draft' && r.recipe === 'property_prepaid' && r.voucher_blocker ? (
        <p>请先核定合同退款金额，在“更正本批原表”中上传完整原表，重新核对后再确认。</p>
      ) : receipt.status === 'draft' ? (
        r.can_confirm ? (
          <>
            <p>请核对所属单位、期间、原表合计和各组明细。确认后交核算会计制单。</p>
            <label>
              <input
                type="checkbox"
                checked={checked}
                disabled={busy}
                onChange={(e) => check(e.target.checked)}
              />
              已核对原表归属和金额
            </label>
            <button
              disabled={!checked || busy}
              className="rw-action"
              onClick={() => void act('confirm')}
            >
              确认原表核对结果
            </button>
          </>
        ) : (
          <p>
            请另一位有复核权限的会计确认。打开同一账套，选择“{templates[r.recipe][0]}
            ”，点击“查看本月已登记原表”。
          </p>
        )
      ) : rows.length ? (
        <>
          <p role="status">
            已生成 {rows.length} 张凭证 · 待审核 {waiting} 张 · 已审核待交接{' '}
            {rows.length - waiting - frozen} 张 · 已冻结 {frozen} 张
          </p>
          <p>
            内部已记账 {posted.length} 张 · 审核后待记账 {pending.length} 张。冻结用于交接，T+
            入账以回执为准。
          </p>
          {target && (
            <div className="os-plan">
              {eligible.length > 1 && (
                <label>
                  凭证分组
                  <select
                    disabled={busy}
                    value={target.draft_id}
                    onChange={(e) => {
                      selectDraft(e.target.value);
                      setAuxCheck(undefined);
                    }}
                  >
                    {eligible.map((v) => (
                      <option key={v.draft_id} value={v.draft_id}>
                        第 {v.group_index + 1} 组 · {r.groups[v.group_index]?.keys.join(' / ')} ·{' '}
                        {yuan(v.amount_cents)} 元
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <button disabled={busy} onClick={() => void act('inspect')}>
                核对第 {target.group_index + 1} 组辅助档案
              </button>
              {auxCheck &&
                auxCheck.draft_id === target.draft_id &&
                (auxCheck.changes.length === 0 ? (
                  <p role="status">辅助档案与当前依据一致</p>
                ) : (
                  <>
                    {auxCheck.changes.map(({ kind, side, previous, current }) => (
                      <p key={side + kind}>
                        {sideNames[side]}
                        {auxNames[kind]} · {current.field} {current.raw} · {previous.name} →{' '}
                        {current.name}（档案版本 {previous.version ?? '—'} →{' '}
                        {current.version ?? '—'}，科目版本 {previous.account_version} →{' '}
                        {current.account_version}）
                      </p>
                    ))}
                    <p>只更新核对依据，保留原档案编号、金额和科目。请交另一位会计复核。</p>
                    <button disabled={busy} onClick={() => void act('recheck')}>
                      确认档案变更，交独立复核
                    </button>
                  </>
                ))}
            </div>
          )}
          {posted.length > 0 && (
            <details>
              <summary>已记账凭证号</summary>
              {posted.map((v) => (
                <p key={v.draft_id}>
                  {v.voucher_type}-{v.voucher_no}　{yuan(v.amount_cents)} 元
                  {v.reversal_id ? '（已冲销，请核对调整凭证）' : ''}
                </p>
              ))}
            </details>
          )}
          {r.needs_opening && <p>内部记账前须绑定已冻结期初，请联系账套负责人。</p>}
          {r.can_post && pending.length > 0 && (
            <>
              <details>
                <summary>待记账明细</summary>
                {pending.map((v) => (
                  <p key={v.draft_id}>
                    {v.voucher_date}　{yuan(v.amount_cents)} 元 · 版本 {v.version}
                  </p>
                ))}
              </details>
              <label>
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={busy}
                  onChange={(e) => check(e.target.checked)}
                />
                已核对记账日期和金额，共 {pending.length} 张，
                {yuan(pending.reduce((n, v) => n + v.amount_cents, 0))} 元
              </label>
              <button
                className="rw-action"
                disabled={busy || !checked || !!problem}
                onClick={() => void act('post')}
              >
                确认内部记账
              </button>
            </>
          )}
          {posted.length > 0 && (
            <Link to={'/workspace/formal-books?' + formal.toString()}>查看正式账簿和月结进度</Link>
          )}
          {waiting > 0 ? (
            r.can_review ? (
              <Link to={'/workspace/review?' + query.toString()}>去批量审核原表凭证</Link>
            ) : (
              <p>请财务主管进入“凭证审核”，选择“原表汇总”核对。</p>
            )
          ) : (
            <p>
              {frozen === rows.length
                ? '请档案员在“我的工作”打开“查看冻结凭证”，按授权下载。'
                : '请复核人员在凭证管理中勾选已审核凭证，冻结交档案岗。'}
            </p>
          )}
        </>
      ) : r.voucher_blocker ? (
        <p>核对已完成，请按原业务分别制单。</p>
      ) : r.can_prepare ? (
        <>
          <p>
            {scheduled(r.recipe)
              ? '每组只按本期确认额生成一张月末草稿。借记预收账款或合同负债，传媒可借记应收账款。贷记业务收入。'
              : '每组生成一张草稿，凭证日期取该组最后业务日。'}
            仅适用同一借贷科目且无需拆税的业务。使用辅助核算时，请核对每组对应的档案。
          </p>
          {scheduled(r.recipe) && (!choices('debit').length || !choices('credit').length) && (
            <p role="alert">
              本账套没有可用的{!choices('debit').length ? '借方' : '贷方'}科目，请在“基础设置 →
              会计科目”核对科目及辅助核算设置。
            </p>
          )}
          <div className="os-pick">
            {picker('debit', '借方科目', debit, setDebit)}
            {picker('credit', '贷方科目', credit, setCredit)}
            {sides.flatMap((side) =>
              required(side).map(([kind, fields]) => {
                const name = sideNames[side] + (auxNames[kind] ?? kind);
                return fields.length ? (
                  <label key={name}>
                    {name}来源
                    <select
                      aria-label={name + '来源'}
                      disabled={busy}
                      value={sources[side][kind] ?? ''}
                      onChange={(event) =>
                        changeSources(side, { ...sources[side], [kind]: event.target.value })
                      }
                    >
                      <option value="">选择原表列</option>
                      {fields.map((field) => (
                        <option key={field} value={field}>
                          {field}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : (
                  <p key={name} role="alert">
                    原表缺少{name}对应列，请分开制单。
                  </p>
                );
              }),
            )}
            <button
              className="rw-btn"
              disabled={busy || !debit || !credit || debit === credit || incomplete}
              onClick={() => void act('preview')}
            >
              预览汇总凭证
            </button>
          </div>
          {debit && debit === credit && <p role="alert">借贷科目不能相同。</p>}
          {plan && (
            <div className="os-plan">
              <strong>
                待制单 {plan.items.length} 张 · 借贷各 {yuan(plan.total_cents)} 元
              </strong>
              <ol>
                {plan.items.map((g, i) => (
                  <li key={i}>
                    <span>
                      {g.date} · {g.description}
                      {sides.flatMap((side) =>
                        Object.entries(g[side === 'debit' ? 'debit_aux' : 'credit_aux'] ?? {}).map(
                          ([kind, archive]) => (
                            <span key={side + kind}>
                              <br />
                              {sideNames[side]}
                              {auxNames[kind]} · {archive.code} {archive.name}
                            </span>
                          ),
                        ),
                      )}
                    </span>
                    <b>{yuan(g.total_cents)}</b>
                  </li>
                ))}
              </ol>
              <label>
                <input
                  type="checkbox"
                  disabled={busy}
                  checked={checked}
                  onChange={(e) => check(e.target.checked)}
                />
                已核对各组科目、日期和金额，无重复制单
              </label>
              <button
                className="rw-action"
                disabled={!checked || busy}
                onClick={() => void act('make')}
              >
                生成汇总凭证草稿
              </button>
            </div>
          )}
        </>
      ) : (
        <p>请由另一位具有制单权限的核算会计打开本月原表，在开放账期内生成草稿。</p>
      )}
    </section>
  );
}

function OriginalLines({ lines, rows }: { lines: number[]; rows: Map<number, Detail> }) {
  const [limit, expand] = useState(30);
  return (
    <div className="os-lines">
      {lines.slice(0, limit).map((n) => {
        const item = rows.get(n)!;
        return (
          <div key={n}>
            <span>第 {n} 行</span>
            <span>
              {item.date}
              {item.external_id === 'row-' + n ? '' : ' · ' + item.external_id}
            </span>
            <b>{yuan(item.amount_cents)}</b>
          </div>
        );
      })}
      {limit < lines.length && (
        <button className="rw-btn" onClick={() => expand(limit + 30)}>
          更多明细（还有 {lines.length - limit} 行）
        </button>
      )}
    </div>
  );
}
