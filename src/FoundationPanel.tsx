import { DecisionBasis, type Basis } from './DecisionBasis';
import { lazy, Suspense, useRef, useState, type FormEvent } from 'react';
import { ChevronRight, Folder, FileText, Plus, Pencil, CheckCircle2 } from 'lucide-react';
import { api, errorMessage } from './api';
import { useScopedQuery } from './useScopedQuery';
import { OpeningPreparationPanel } from './OpeningPreparationPanel';
import { auxiliaryLabels, categoryLabels } from './catalog-helpers';
import type { Catalog, AuxiliaryDimension, AccountCategory } from './catalog-types';
import type { Session } from './types';
import { chartRows, codeIssue } from './foundation-chart';
import { formatCents } from './money';
import './foundation.css';

const TransportMasterPanel = lazy(() =>
  import('./TransportMasterPanel').then((m) => ({ default: m.TransportMasterPanel })),
);
type Account = {
  id: string;
  code: string;
  name: string;
  is_leaf: number;
  parent_account_id: string | null;
  category: AccountCategory;
  normal_balance: string;
  current_version: number;
  status: string;
  effective_from: string;
  effective_to: string | null;
  auxiliary_requirements: AuxiliaryDimension[];
};
type Archive = {
  kind: AuxiliaryDimension;
  id: string;
  name: string;
  code: string;
  version: number;
  active: number;
};
type Snapshot = {
  book: { id: string; ledger_id: string; company_id: string; period: string };
  accounts: Account[];
  mapping_impact: Record<string, { pending: number; templates: number; snapshot: string }>;
  impact: Record<string, { opening_cents: number | null; drafts: number; vouchers: number }>;
  archives: Archive[];
  mappings: { book_account_code: string; account_id: string; account_version: number }[];
  decision_basis?: Basis;
  policy: null | {
    standard_kind: string;
    taxpayer_kind: string;
    approved_by: string | null;
    industry: string;
  };
  opening: null | { package_version_id: string };
  config: {
    source: string;
    external_id?: string;
    levels: string;
    quantity_decimals?: number;
    unit_decimals?: number;
    words?: Record<string, string>;
  };
  version: number;
  status: string;
  can_approve: boolean;
  can_write: boolean;
  blockers: string[];
  history: { version: number; state: string; reason: string; created_at: string }[];
};
type Props = {
  session: Session;
  catalog: Catalog;
  section: string;
  setBusy: (value: boolean) => void;
  onChanged?: () => void;
};
const auxKeys = Object.keys(auxiliaryLabels) as AuxiliaryDimension[];
const auxText = (keys: AuxiliaryDimension[]) =>
  keys.map((k) => auxiliaryLabels[k]).join('、') || '无';
const stateNames: Record<string, string> = {
  not_started: '未申请',
  pending: '待独立核准',
  active: '已启用',
  stale: '需重新核准',
};
const words = ['记', '收', '付', '转'];
function reason() {
  return (
    <label className="fd-wide">
      维护说明
      <input
        name="reason"
        minLength={3}
        maxLength={500}
        required
        placeholder="请填写变更依据，至少 3 个字"
      />
    </label>
  );
}
function text(form: FormData, name: string) {
  return String(form.get(name) ?? '').trim();
}
type Save = (path: string, body: object, done: string, method?: 'POST' | 'PUT') => Promise<boolean>;
type Section = { data: Snapshot; catalog: Catalog; save: Save };
export default function FoundationPanel({ session, catalog, section, setBusy, onChanged }: Props) {
  const scope = session.scope_key + ':' + catalog.book_id;
  const path = '/opening/foundation/' + encodeURIComponent(catalog.book_id);
  const query = useScopedQuery(async (signal) => {
    const s = await api<Snapshot>(path, session, { signal });
    if (
      s.book.id !== catalog.book_id ||
      s.book.company_id !== catalog.company_id ||
      s.book.period !== catalog.period
    )
      throw Error('账套范围已变化，请重新进入');
    return s;
  }, scope);
  const [kind, choose] = useState('counterparty');
  const [showTransport, expandTransport] = useState(false);
  const [notice, setNotice] = useState(''),
    [error, setError] = useState('');
  const locked = useRef(false);
  const save: Save = async (url, body, msg, method = 'POST') => {
    if (locked.current || !query.data?.can_write) return false;
    locked.current = true;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api(url, session, { method, body });
      query.reload();
      setNotice(msg);
      onChanged?.();
      return true;
    } catch (e) {
      setError(errorMessage(e) + ' 请先刷新核对结果，再决定是否重新办理。');
      return false;
    } finally {
      locked.current = false;
      setBusy(false);
    }
  };
  const data = query.data;
  const props = data ? { data, save, catalog } : null;
  return (
    <section className="fd" aria-label="财务基础设置">
      {query.error && <p role="alert">{query.error}</p>}
      {query.loading && <p role="status">正在读取本期设置…</p>}
      {notice && (
        <p role="status" className="fd-success">
          {notice}
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {data && props && (
        <>
          {!data.can_write && <p role="status">当前期间已锁定或账号无维护权限，仅可查看。</p>}
          {section === '正式科目树' && <Chart {...props} />}
          {section === '科目映射' && <Mapping {...props} />}
          {section === '辅助核算档案' && (
            <>
              <details onToggle={(e) => expandTransport(e.currentTarget.open)}>
                <summary>车辆、驾驶员与合同对照</summary>
                {showTransport && (
                  <Suspense fallback={<p role="status">正在读取运输档案…</p>}>
                    <TransportMasterPanel
                      key={scope}
                      session={session}
                      bookId={catalog.book_id}
                      period={catalog.period}
                      canManage={data.can_write}
                      entities={data.archives.flatMap((item) =>
                        item.kind === 'counterparty' || item.kind === 'project'
                          ? [{ ...item, kind: item.kind, active: !!item.active }]
                          : [],
                      )}
                    />
                  </Suspense>
                )}
              </details>
              <Archives {...props} kind={kind} choose={choose} />
            </>
          )}
          {section === '凭证字与账套启用' && (
            <Setup {...props} session={session} setBusy={setBusy} />
          )}
        </>
      )}
    </section>
  );
}
function Chart({ data, save, catalog }: Section) {
  const [query, search] = useState(''),
    [category, filter] = useState(''),
    [id, pick] = useState(''),
    [edit, mode] = useState('');
  const { accounts, book } = data;
  const [code, setCode] = useState('');
  const [problem, warn] = useState('');
  let rows;
  try {
    rows = chartRows(accounts, query);
  } catch (e) {
    return <p role="alert">{errorMessage(e)}</p>;
  }
  const visible = rows.filter((a) => !category || a.category === category);
  const selected = visible.find((a) => a.id === id) ?? visible.find((a) => a.matched);
  const current = edit === 'edit' ? selected : undefined;
  const parent =
    edit === 'child' ? selected : accounts.find((a) => a.id === current?.parent_account_id);
  const base = current ?? parent;
  const impact = selected && data.impact[selected.id];
  const mapped = data.mappings
    .filter((m) => m.account_id === selected?.id)
    .map((m) => m.book_account_code);
  const templates = catalog.templates.filter((t) =>
    t.lines.some((l) => mapped.includes(l.account_code)),
  );
  const start = (v: string) => {
    if (v !== 'root' && !selected) return;
    mode(v);
    warn('');
    setCode(v === 'root' ? '' : (selected?.code ?? ''));
  };
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const issue = codeIssue(
      code,
      parent?.code ?? '',
      parent ? (chartRows(accounts, '').find((a) => a.id === parent.id)?.depth ?? 0) + 1 : 1,
      data.config.levels,
    );
    if (!current && issue) {
      warn(issue);
      return;
    }
    const body = {
      ledger_id: book.ledger_id,
      code,
      name: text(form, 'name'),
      category: text(form, 'category'),
      normal_balance: text(form, 'side'),
      parent_account_id: parent?.id ?? null,
      is_leaf: current ? !!current.is_leaf : true,
      auxiliary_requirements: form.getAll('aux'),
      effective_from: book.period,
      effective_to: text(form, 'end') || null,
      reason: text(form, 'reason'),
      expected_version: current?.current_version,
    };
    void save(
      '/opening/accounts' + (current ? '/' + encodeURIComponent(current.id) + '/versions' : ''),
      body,
      '正式科目已保存，请核对本期映射。',
    );
  }
  return (
    <div className="fd-layout">
      <section className="fd-tree">
        <div className="fd-search">
          <input
            type="search"
            disabled={!!edit}
            aria-label="查找正式科目"
            placeholder="编码、名称或首字母"
            title="按编码、科目名称或拼音首字母查找"
            value={query}
            onChange={(e) => {
              search(e.target.value);
              pick('');
              mode('');
            }}
          />
          <select
            disabled={!!edit}
            aria-label="按类别筛选"
            value={category}
            onChange={(e) => {
              filter(e.target.value);
              mode('');
              pick('');
            }}
          >
            <option value="">全部类别</option>
            {Object.entries(categoryLabels).map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <div className="fd-list">
          {visible.map((a) => (
            <button
              type="button"
              key={a.id}
              disabled={!!edit}
              style={{ paddingInlineStart: 10 + 14 * (a.depth - 1) }}
              aria-pressed={selected?.id === a.id}
              onClick={() => pick(a.id)}
            >
              {a.is_leaf ? <FileText size={15} /> : <Folder size={15} />}
              <b>{a.code}</b> {a.name}
            </button>
          ))}
          {!visible.length && (
            <p>{accounts.length ? '没有匹配科目' : '还没有正式科目，请新增一级。'}</p>
          )}
        </div>
      </section>
      <section className="fd-main">
        {!edit ? (
          <>
            <div className="fd-tools">
              <button
                className="button primary small"
                disabled={!data.can_write}
                onClick={() => start('root')}
              >
                <Plus size={15} />
                新增一级
              </button>
              <button
                className="button secondary small"
                disabled={!selected || !data.can_write}
                onClick={() => start('child')}
              >
                增加下级
              </button>
              <button
                className="button secondary small"
                disabled={!selected || !data.can_write}
                onClick={() => start('edit')}
              >
                <Pencil size={15} />
                修改正式科目
              </button>
            </div>
            {selected && (
              <>
                <h3>
                  {selected.code}　{selected.name}
                </h3>
                <dl className="fd-facts">
                  {[
                    ['类别', categoryLabels[selected.category]],
                    [
                      '上级科目',
                      accounts.find((a) => a.id === selected.parent_account_id)?.name ?? '一级科目',
                    ],
                    ['余额方向', selected.normal_balance === 'debit' ? '借' : '贷'],
                    ['核算层级', selected.is_leaf ? '末级 · 可供映射' : '汇总 · 不可入账'],
                    ['版本', 'V' + selected.current_version],
                    [
                      '有效期间',
                      selected.effective_from + ' 至 ' + (selected.effective_to ?? '长期'),
                    ],
                    ['辅助核算', auxText(selected.auxiliary_requirements)],
                    [
                      '期初余额',
                      impact?.opening_cents == null
                        ? '无关联期初行'
                        : formatCents(BigInt(impact.opening_cents)),
                    ],
                    ['关联草稿', impact ? impact.drafts + ' 张' : '未取得'],
                    ['正式凭证', impact ? impact.vouchers + ' 张' : '未取得'],
                    ['已关联制单科目', mapped.join('、') || '未关联'],
                    ['关联模板', templates.map((t) => t.name).join('、') || '无'],
                  ].map(([k, v]) => (
                    <div key={k}>
                      <dt>{k}</dt>
                      <dd>{v}</dd>
                    </div>
                  ))}
                </dl>
              </>
            )}
            <p>新增下级后，上级自动转为汇总科目。旧凭证保留原版本，映射需重新核对。</p>
          </>
        ) : (
          <form onSubmit={submit} className="fd-form">
            <h3 className="fd-wide">
              {current
                ? '修改正式科目'
                : parent
                  ? '上级　' + parent.code + ' ' + parent.name
                  : '新增一级科目'}{' '}
              · {data.config.levels}
            </h3>
            <label>
              正式科目编码
              <input
                required
                readOnly={!!current}
                value={code}
                onChange={(e) => setCode(e.target.value.trim())}
              />
            </label>
            <label>
              正式科目名称
              <input name="name" required defaultValue={current?.name} maxLength={120} />
            </label>
            <label>
              类别
              <select name="category" defaultValue={base?.category}>
                {Object.entries(categoryLabels).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <label>
              余额方向
              <select name="side" defaultValue={base?.normal_balance}>
                <option value="debit">借</option>
                <option value="credit">贷</option>
              </select>
            </label>
            <label>
              生效期间
              <input readOnly value={book.period} />
            </label>
            <label>
              有效至（含当月）
              <input
                type="month"
                name="end"
                min={book.period}
                defaultValue={base?.effective_to ?? ''}
              />
            </label>
            <div className="fd-tools fd-wide">
              必填辅助
              {auxKeys.map((k) => (
                <label key={k}>
                  <input
                    type="checkbox"
                    name="aux"
                    value={k}
                    defaultChecked={base?.auxiliary_requirements.includes(k)}
                  />
                  {auxiliaryLabels[k]}
                </label>
              ))}
            </div>
            {reason()}
            {problem && (
              <p role="alert" className="fd-wide">
                {problem}
              </p>
            )}
            <div className="fd-tools fd-wide">
              <button className="button primary small">保存正式科目</button>
              <button type="button" className="button secondary small" onClick={() => mode('')}>
                取消
              </button>
            </div>
          </form>
        )}
      </section>
    </div>
  );
}

function Mapping({ data, save, catalog }: Section) {
  const { accounts, book, mappings } = data;
  const [code, setCode] = useState(''),
    [target, select] = useState('');
  const usable = accounts.filter(
    (a) =>
      a.status === 'active' &&
      a.is_leaf &&
      a.effective_from <= book.period &&
      (!a.effective_to || a.effective_to >= book.period),
  );
  const local = catalog.accounts.find((a) => a.code === code);
  const to = usable.find((a) => a.id === target);
  const impact = data.mapping_impact?.[code];
  const prior = mappings.find((m) => m.book_account_code === code);
  const different = !!(
    local &&
    to &&
    [...local.auxiliary_requirements].sort().join() !== [...to.auxiliary_requirements].sort().join()
  );
  return (
    <section className="fd-main">
      <h3>
        制单科目 <ChevronRight size={15} /> 正式科目
      </h3>
      <form
        className="fd-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (!to || !local || different || !impact) return;
          void save(
            '/opening/mappings',
            {
              book_id: book.id,
              book_account_code: code,
              account_id: to.id,
              account_version: to.current_version,
              expected_impact: impact.snapshot,
              expected_mapping: prior ? prior.account_id + ':' + prior.account_version : '',
              reason: text(new FormData(e.currentTarget), 'reason'),
            },
            '科目映射已保存。',
          );
        }}
      >
        <label>
          制单科目
          <select
            required
            value={code}
            onChange={(e) => {
              setCode(e.target.value);
              select('');
            }}
          >
            <option value="">请选择</option>
            {catalog.accounts
              .filter((a) => a.active)
              .map((a) => (
                <option key={a.code} value={a.code}>
                  {a.code} {a.name}
                </option>
              ))}
          </select>
        </label>
        <label>
          正式末级科目
          <select required value={target} onChange={(e) => select(e.target.value)}>
            <option value="">请选择本期有效科目</option>
            {usable.map((a) => (
              <option key={a.id} value={a.id}>
                {a.code} {a.name}
              </option>
            ))}
          </select>
        </label>
        {local && to && (
          <p className="fd-wide">
            辅助要求　{auxText(local.auxiliary_requirements)} → {auxText(to.auxiliary_requirements)}
            {different ? ' · 不一致，请先修正两边的辅助要求' : ''}
          </p>
        )}
        {local && to && (
          <p className="fd-wide" aria-label="科目映射影响范围" aria-live="polite">
            {impact
              ? `本账套 · 未审核凭证 ${impact.pending} 张 · 在用模板 ${impact.templates} 项。已记账凭证不变。`
              : '未取得影响范围，请刷新后重试。'}
          </p>
        )}
        {reason()}
        <button
          disabled={!data.can_write || !local || !to || different || !impact}
          className="button primary small"
        >
          保存映射
        </button>
      </form>
      <div className="fd-lines">
        {catalog.accounts
          .filter((a) => a.active)
          .map((a) => {
            const m = mappings.find((row) => row.book_account_code === a.code);
            const t =
              m &&
              usable.find((r) => r.id === m.account_id && r.current_version === m.account_version);
            return (
              <div key={a.code}>
                <b>
                  {a.code} {a.name}
                </b>
                <span>{t ? t.code + ' ' + t.name + ' · V' + t.current_version : '—'}</span>
                <span>
                  {!m
                    ? '未对应'
                    : t && auxText(t.auxiliary_requirements) === auxText(a.auxiliary_requirements)
                      ? '已对应'
                      : '待重新核对'}
                </span>
              </div>
            );
          })}
      </div>
    </section>
  );
}
function Archives({
  data,
  save,
  kind,
  choose,
}: Section & { kind: string; choose: (v: string) => void }) {
  const [edit, pick] = useState<Archive | null>(null);
  const list = data.archives.filter((a) => a.kind === kind);
  const base = '/books/' + encodeURIComponent(data.book.id) + '/ledger/entities';
  return (
    <section className="fd-main">
      <div className="fd-tools">
        <label>
          档案类别
          <select
            value={kind}
            onChange={(e) => {
              choose(e.target.value);
              pick(null);
            }}
          >
            {auxKeys.map((k) => (
              <option key={k} value={k}>
                {auxiliaryLabels[k]}
              </option>
            ))}
          </select>
        </label>
        <span>本企业 · {list.length} 项</span>
      </div>
      {kind === 'department' || kind === 'employee' ? (
        <p>部门和人员沿用企业组织档案，由管理员在“部门与审批人”和成员管理中维护。</p>
      ) : (
        <form
          key={kind + edit?.id}
          className="fd-form"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const name = text(f, 'name');
            if (edit)
              void save(
                base + '/' + encodeURIComponent(edit.id),
                {
                  expected_version: edit.version,
                  name,
                  active: f.has('active'),
                  reason: text(f, 'reason'),
                },
                '档案已更新。',
                'PUT',
              );
            else void save(base, { kind, code: text(f, 'code'), name }, '档案已新增。');
          }}
        >
          <label>
            档案编码
            <input
              name="code"
              maxLength={100}
              required
              defaultValue={edit?.code}
              readOnly={!!edit}
            />
          </label>
          <label>
            档案名称
            <input name="name" maxLength={200} required defaultValue={edit?.name} />
          </label>
          {edit && (
            <>
              <div className="fd-tools">
                <label>
                  <input type="checkbox" name="active" defaultChecked={!!edit.active} />
                  启用
                </label>
              </div>
              {reason()}
            </>
          )}
          <div className="fd-tools fd-wide">
            <button className="button primary small" disabled={!data.can_write}>
              {edit ? '保存档案' : '新增档案'}
            </button>
            {edit && (
              <button type="button" className="button secondary small" onClick={() => pick(null)}>
                取消
              </button>
            )}
          </div>
        </form>
      )}
      <div className="fd-lines">
        {list.map((a) => (
          <div key={a.id}>
            <b>{a.name}</b>
            <span>{a.code}</span>
            <span>{a.active ? '启用' : '停用'}</span>
            {a.version && data.can_write ? (
              <button className="text-button" onClick={() => pick(a)}>
                修改档案
              </button>
            ) : null}
          </div>
        ))}
      </div>
    </section>
  );
}
function Setup({
  data,
  catalog,
  save,
  session,
  setBusy,
}: Section & Pick<Props, 'session' | 'setBusy'>) {
  const { book, policy, config } = data;
  const [source, setSource] = useState(config.source);
  const [step, show] = useState('');
  const [changed, change] = useState(false);
  const base = '/opening/foundation/' + encodeURIComponent(book.id);
  const [note, setNote] = useState('');
  const disabled = note.trim().length < 3 || !data.can_write;
  return (
    <section className="fd-main">
      <div className="fd-tools">
        <h3>{book.period}　账套启用</h3>
        <strong className="fd-state">{stateNames[data.status]}</strong>
        <span>{data.version ? 'V' + data.version : ''}</span>
      </div>
      <div className="fd-steps">
        {[
          ['template', '核算政策', policy?.approved_by],
          ['opening', '冻结期初', data.opening],
        ].map(([k, title, ok]) => (
          <button
            type="button"
            key={String(k)}
            aria-expanded={step === k}
            onClick={() => show(step === k ? '' : String(k))}
          >
            {!!ok && <CheckCircle2 size={15} />} {String(title)} · {ok ? '查看' : '去办理'}
          </button>
        ))}
      </div>
      {step && (
        <OpeningPreparationPanel
          archives={data.archives}
          key={step}
          session={session}
          bookId={book.id}
          period={book.period}
          companyId={catalog.company_id}
          step={step}
          onBusyChange={setBusy}
        />
      )}
      <DecisionBasis basis={data.decision_basis} bookId={book.id} period={book.period} />
      {policy && (
        <p>
          {policy.standard_kind === 'enterprise' ? '企业会计准则' : '小企业会计准则'}　
          {
            (
              {
                general: '一般纳税人',
                small_scale: '小规模纳税人',
                non_taxpayer: '非纳税人',
              } as Record<string, string>
            )[policy.taxpayer_kind]
          }
          　{policy.industry}
        </p>
      )}
      {data.blockers.length > 0 && (
        <ul className="fd-blocks">
          {data.blockers.map((v, i) => (
            <li key={i}>{v}</li>
          ))}
        </ul>
      )}
      <form
        className="fd-form"
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          void save(
            base + '/draft',
            {
              source,
              external_id: text(f, 'external_id'),
              levels: text(f, 'levels'),
              quantity_decimals: Number(f.get('qty')),
              unit_decimals: Number(f.get('unit')),
              words: Object.fromEntries(words.map((w) => [w, text(f, w)])),
              expected_version: data.version,
              reason: note,
            },
            '启用申请已保存，请交由另一名有权人员核准。',
          );
        }}
      >
        <fieldset
          className="fd-form fd-wide"
          disabled={!data.can_write}
          onChange={() => change(true)}
        >
          <label>
            正式账来源
            <select value={source} onChange={(e) => setSource(e.target.value)}>
              <option value="local">衡账内部核算</option>
              <option value="external">接入已有 T+ 账套</option>
            </select>
          </label>
          {source === 'external' && (
            <label>
              外部账套编号
              <input name="external_id" defaultValue={config.external_id} required />
            </label>
          )}
          <label>
            科目编码级长
            <input name="levels" defaultValue={config.levels} required list="fd-levels" />
            <datalist id="fd-levels">
              <option value="4-2-2-2" />
              <option value="4-3-2" />
            </datalist>
          </label>
          <label>
            数量小数位
            <input
              type="number"
              min="0"
              max="10"
              name="qty"
              required
              defaultValue={config.quantity_decimals ?? 2}
            />
          </label>
          <label>
            单价小数位
            <input
              type="number"
              min="0"
              max="10"
              name="unit"
              required
              defaultValue={config.unit_decimals ?? 2}
            />
          </label>
          <h4 className="fd-wide">凭证字对照 · T+ 标准文件</h4>
          {words.map((w) => (
            <label key={w}>
              {w}字导出为
              <select name={w} defaultValue={config.words?.[w] ?? w}>
                {words.map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
            </label>
          ))}
        </fieldset>
        <p className="fd-wide">
          本位币人民币，金额保留两位。内部凭证按字分别编号，导出重号将暂停核对。保存申请后须独立核准才能继续记账和交接。
        </p>
        <label className="fd-wide">
          启用说明
          <input
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="填写申请或核准依据"
            maxLength={500}
          />
        </label>
        <div className="fd-tools fd-wide">
          <button className="button primary small" disabled={disabled}>
            保存启用申请
          </button>
          <button
            type="button"
            className="button secondary small"
            disabled={disabled || changed || !data.can_approve}
            onClick={() =>
              void save(
                base + '/approve',
                { reason: note, expected_version: data.version },
                '本期核算设置已核准。',
              )
            }
          >
            核准启用
          </button>
        </div>
      </form>
      {data.history.length > 0 && (
        <details>
          <summary>办理记录</summary>
          {data.history.map((r) => (
            <p key={r.version + r.state}>
              V{r.version} · {r.created_at.slice(0, 10)} · {stateNames[r.state]} · {r.reason}
            </p>
          ))}
        </details>
      )}
    </section>
  );
}
