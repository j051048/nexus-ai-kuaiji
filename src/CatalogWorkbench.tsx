import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import {
  BookOpen,
  CheckCircle2,
  FileJson,
  LoaderCircle,
  Plus,
  RefreshCw,
  ShieldCheck,
  TriangleAlert,
  X,
} from 'lucide-react';
import { api } from './api';
import {
  auxiliaryLabels,
  categoryLabels,
  chartImportText,
  parseAccountImport,
  parseTemplate,
  templateText,
} from './catalog-helpers';
import type {
  Catalog,
  CatalogImportPreview,
  CatalogAccountInput,
  AuxiliaryDimension,
  CatalogTemplate,
  CatalogTemplatePreview,
} from './catalog-types';
import type { Session } from './types';
import CatalogSheetEditor from './CatalogSheetEditor';
import { CopyReview, ruleLabel } from './TemplateReuse';
import './catalog.css';

const FoundationPanel = lazy(() => import('./FoundationPanel'));
const areas = ['制单科目与模板', '正式科目树', '辅助核算档案', '科目映射', '凭证字与账套启用'];
const compactArea: Record<string, string> = {
  制单科目与模板: '制单科目',
  正式科目树: '正式科目',
  辅助核算档案: '辅助档案',
  科目映射: '映射',
  凭证字与账套启用: '凭证字/启用',
};
const encoded = encodeURIComponent;
const failureMessage = (failure: unknown) =>
  failure instanceof Error ? failure.message : '操作未完成，请读取最新状态后重试。';

export function CatalogWorkbench({
  session,
  bookId,
  onBack,
  onBusyChange,
  onChanged,
  embedded = false,
}: {
  session: Session;
  bookId: string;
  onBack: () => void;
  onBusyChange?: (value: boolean) => void;
  onChanged?: () => void;
  embedded?: boolean;
}) {
  const panel =
    typeof window === 'undefined' ? '' : new URLSearchParams(window.location.search).get('desk');
  const startArea =
    areas[({ tree: 1, aux: 2, map: 3, word: 4 } as Record<string, number>)[panel ?? ''] ?? 0];
  const [area, switchArea] = useState(startArea);
  const [showGuide, setShowGuide] = useState(false);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [editor, setEditor] = useState<
    { kind: 'accounts' } | { kind: 'template'; template?: CatalogTemplate } | null
  >(null);
  const [text, setText] = useState('');
  const [search, setSearch] = useState('');
  const [single, setSingle] = useState(false);
  const visibleAccounts =
    catalog?.accounts.filter((a) =>
      [a.code, a.name, ...a.auxiliary_requirements.map((key) => auxiliaryLabels[key])].some((v) =>
        v.toLowerCase().includes(search.trim().toLowerCase()),
      ),
    ) ?? [];
  function editOne(row?: CatalogAccountInput) {
    openEditor(
      { kind: 'accounts' },
      JSON.stringify([
        row ?? {
          code: '',
          name: '',
          category: 'asset',
          normal_balance: 'debit',
          active: true,
          auxiliary_requirements: [],
        },
      ]),
    );
    setSingle(true);
  }
  const [importPreview, setImportPreview] = useState<CatalogImportPreview | null>(null);
  const [templatePreview, setTemplatePreview] = useState<CatalogTemplatePreview | null>(null);
  const active = useRef(true);
  const generation = useRef(0);
  const locked = useRef(false);
  const target = `${session.scope_key}:${bookId}`;
  const targetRef = useRef(target);
  targetRef.current = target;
  const path = `/books/${encoded(bookId)}/catalog`;
  useEffect(() => {
    active.current = true;
    const invalidate = (event: Event) => {
      if ((event as CustomEvent<string>).detail !== session.scope_key) return;
      generation.current += 1;
      setCatalog(null);
      setLoading(false);
      setEditor(null);
      setNotice('');
      setError('当前授权可能已变更，请读取最新配置。');
    };
    window.addEventListener('accounting:forbidden', invalidate);
    return () => {
      window.removeEventListener('accounting:forbidden', invalidate);
      active.current = false;
      generation.current += 1;
    };
  }, [session.scope_key]);
  useEffect(() => {
    onBusyChange?.(busy);
    return () => onBusyChange?.(false);
  }, [busy, onBusyChange]);
  const load = useCallback(
    async (signal?: AbortSignal) => {
      if (!bookId) {
        setLoading(false);
        return;
      }
      const epoch = ++generation.current;
      setLoading(true);
      try {
        const value = await api<Catalog>(`/books/${encoded(bookId)}/catalog`, session, { signal });
        if (!signal?.aborted && active.current && generation.current === epoch) {
          setCatalog(value);
          setError('');
        }
      } catch (failure) {
        if (!signal?.aborted && active.current && generation.current === epoch) {
          setCatalog(null);
          setError(failureMessage(failure));
        }
      } finally {
        if (!signal?.aborted && active.current && generation.current === epoch) setLoading(false);
      }
    },
    [bookId, session],
  );
  useEffect(() => {
    const controller = new AbortController();
    setCatalog(null);
    switchArea(startArea);
    setSearch('');
    setEditor(null);
    setImportPreview(null);
    setTemplatePreview(null);
    setError('');
    setNotice('');
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  function openEditor(value: typeof editor, nextText: string) {
    setSingle(false);
    setEditor(value);
    setText(nextText);
    setError('');
    setNotice('');
    setImportPreview(null);
    setTemplatePreview(null);
  }
  async function perform(save: boolean) {
    if (locked.current || !editor || !catalog?.can_manage) return;
    locked.current = true;
    setBusy(true);
    setError('');
    const commandTarget = target;
    const current = () => active.current && commandTarget === targetRef.current;
    try {
      if (editor.kind === 'accounts') {
        const rows = parseAccountImport(text);
        if (save) {
          if (!importPreview) throw new Error('请先预览整批科目。');
          await api(`${path}/accounts/import`, session, { method: 'POST', body: { rows } });
        } else {
          const result = await api<CatalogImportPreview>(
            `${path}/accounts/import/preview`,
            session,
            { method: 'POST', body: { rows } },
          );
          if (current()) setImportPreview(result);
        }
      } else {
        const definition = parseTemplate(text);
        if (save && !templatePreview) throw new Error('请先演算当前模板。');
        if (save)
          await api(
            `${path}/templates${editor.template ? `/${encoded(editor.template.id)}` : ''}`,
            session,
            {
              method: editor.template ? 'PUT' : 'POST',
              body: {
                ...definition,
                ...(editor.template ? { expected_version: editor.template.version } : {}),
              },
            },
          );
        else {
          const example = {
            occurred_on: `${catalog.period}-01`,
            description: '模板演算示例',
            counterparty: '示例交易对方',
            amount: '113.00',
            direction: definition.direction,
            payment_status: definition.payment_status ?? 'paid',
            category: definition.category ?? 'office',
            project: '示例项目',
          };
          const result = await api<CatalogTemplatePreview>(`${path}/templates/preview`, session, {
            method: 'POST',
            body: {
              template: definition,
              payload: example,
              recognized_net: definition.lines.some((line) => line.amount_field !== 'gross')
                ? '100.00'
                : null,
              recognized_tax: definition.lines.some((line) => line.amount_field !== 'gross')
                ? '13.00'
                : null,
            },
          });
          if (current()) setTemplatePreview(result);
        }
      }
      if (save && current()) {
        setEditor(null);
        setImportPreview(null);
        setTemplatePreview(null);
        await load();
        if (current()) {
          setNotice('客户配置已保存，后续草稿使用最新版本；已有凭证仍由会计复核。');
          onChanged?.();
        }
      }
    } catch (failure) {
      if (current()) setError(failureMessage(failure));
    } finally {
      locked.current = false;
      if (current()) setBusy(false);
    }
  }
  async function review(template: CatalogTemplate, approve: boolean, reason: string) {
    if (locked.current || !catalog?.can_manage || !template.copy_review?.can_review) return;
    const current = () => active.current && target === targetRef.current;
    locked.current = true;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api(path + '/templates/' + encoded(template.id) + '/review', session, {
        method: 'POST',
        body: { approve, reason, expected_version: template.version },
      });
      if (current()) {
        await load();
        if (current()) {
          setNotice(
            approve ? '已审核并启用。仅后续制单使用，既有凭证不变。' : '已退回，模板保持停用。',
          );
          onChanged?.();
        }
      }
    } catch (failure) {
      if (current()) {
        setCatalog(null);
        setError(failureMessage(failure));
      }
    } finally {
      locked.current = false;
      if (current()) setBusy(false);
    }
  }
  const Wrapper = embedded ? 'div' : 'main';
  return (
    <Wrapper className={'catalog-workbench' + (embedded ? ' embedded' : '')}>
      {embedded ? (
        <section className="catalog-heading">
          <h1>会计科目与辅助核算</h1>
          <button
            type="button"
            className="text-button"
            aria-expanded={showGuide}
            onClick={() => setShowGuide((open) => !open)}
          >
            科目说明
          </button>
          <button
            className="button secondary small"
            aria-label="读取最新配置"
            title="读取最新配置"
            disabled={busy || loading || !bookId}
            onClick={() => void load()}
          >
            <RefreshCw size={15} />
            <span>读取最新配置</span>
          </button>
          {showGuide && (
            <p>
              制单科目用于填凭证，正式科目用于记账，两者通过科目映射关联。科目由授权会计配置，系统不会自动认定行业准则或税务处理。
            </p>
          )}
        </section>
      ) : (
        <section className="page-heading">
          <div>
            <p className="eyebrow">贴合企业业务的科目体系</p>
            <h1>会计科目与辅助核算</h1>
            <p className="page-description">
              客户科目、辅助核算与固定记账模板，由授权会计维护并保留版本。
            </p>
          </div>
          <div className="catalog-heading-actions">
            <button className="button secondary" disabled={busy} onClick={onBack}>
              返回账套
            </button>
            <button
              className="button secondary"
              disabled={busy || loading || !bookId}
              onClick={() => void load()}
            >
              <RefreshCw size={15} />
              读取最新配置
            </button>
          </div>
        </section>
      )}
      {!embedded && (
        <section className="catalog-scope">
          <label>
            <span>客户账套</span>
            <input
              aria-label="科目配置账套"
              readOnly
              value={catalog ? `${catalog.book_name} · ${catalog.period}` : '正在读取账套授权…'}
            />
          </label>
          <p>
            <ShieldCheck size={15} />
            科目由客户会计配置，系统不会自动认定行业准则或税务处理。
          </p>
        </section>
      )}
      {catalog && catalog.book_id === bookId && (
        <nav className="catalog-areas" aria-label="核算设置栏目">
          {areas.map((v) => (
            <button
              type="button"
              key={v}
              aria-pressed={v === area}
              aria-label={v}
              disabled={busy || loading}
              onClick={() => {
                switchArea(v);
                setNotice('');
                setError('');
              }}
            >
              <span className="catalog-full-label">{v}</span>
              <span className="catalog-short-label">{compactArea[v] ?? v}</span>
            </button>
          ))}
        </nav>
      )}
      {error && !editor && (
        <p className="inline-error" role="alert">
          <TriangleAlert size={16} />
          {error}
        </p>
      )}
      {notice && (
        <p className="form-success" role="status">
          {notice}
        </p>
      )}
      {!bookId ? (
        <section className="panel empty-state">
          <BookOpen size={28} />
          <strong>当前没有获授权的账套</strong>
        </section>
      ) : loading ? (
        <div className="loading-block">
          <LoaderCircle size={17} className="spinner" />
          正在读取客户配置…
        </div>
      ) : (
        catalog &&
        catalog.book_id === bookId &&
        (area !== areas[0] ? (
          <Suspense fallback={<p>正在打开核算设置…</p>}>
            <FoundationPanel
              key={target + area}
              session={session}
              catalog={catalog}
              section={area}
              setBusy={setBusy}
              onChanged={onChanged}
            />
          </Suspense>
        ) : (
          <>
            <section className="panel catalog-chart">
              <div className="panel-heading">
                <div>
                  <h2>
                    企业科目<span className="count-label">{catalog.accounts.length}</span>
                  </h2>
                  <p>使用中的科目保留代码，可停用；新增辅助要求请建立明细科目。</p>
                </div>
                {catalog.can_manage && (
                  <button
                    className="button secondary small"
                    onClick={() =>
                      openEditor({ kind: 'accounts' }, chartImportText(catalog.accounts))
                    }
                  >
                    <FileJson size={14} />
                    导入 / 维护科目
                  </button>
                )}
              </div>
              <div className="catalog-search">
                <label>
                  查找会计科目
                  <input
                    type="search"
                    value={search}
                    placeholder="编码、名称或辅助项"
                    onChange={(e) => setSearch(e.target.value)}
                  />
                </label>
                {catalog.can_manage && (
                  <button className="button primary small" onClick={() => editOne()}>
                    <Plus size={15} />
                    新增会计科目
                  </button>
                )}
              </div>
              <div className="catalog-table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>科目代码</th>
                      <th>名称</th>
                      <th>类型 / 余额方向</th>
                      <th>必须填入的辅助项</th>
                      <th>状态 / 版本</th>
                      {catalog.can_manage && <th>操作</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {!visibleAccounts.length && (
                      <tr>
                        <td colSpan={catalog.can_manage ? 6 : 5}>
                          没有找到科目，请核对编码或名称。
                        </td>
                      </tr>
                    )}
                    {visibleAccounts.map((account) => (
                      <tr key={account.code}>
                        <td className="catalog-code">{account.code}</td>
                        <td>{account.name}</td>
                        <td>
                          {categoryLabels[account.category]} ·{' '}
                          {account.normal_balance === 'debit' ? '借方' : '贷方'}
                        </td>
                        <td>
                          {account.auxiliary_requirements
                            .map((key) => auxiliaryLabels[key])
                            .join('、') || '无'}
                        </td>
                        <td>
                          <span className={`badge ${account.active ? 'approved' : 'exception'}`}>
                            {account.active ? '启用' : '停用'}
                          </span>
                          <small>v{account.version}</small>
                        </td>
                        {catalog.can_manage && (
                          <td>
                            <button
                              className="button secondary small"
                              onClick={() => {
                                const { version, ...row } = account;
                                editOne({ ...row, expected_version: version });
                              }}
                            >
                              修改
                            </button>
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
            <section className="panel catalog-templates">
              <div className="panel-heading">
                <div>
                  <h2>
                    记账模板<span className="count-label">{catalog.templates.length}</span>
                  </h2>
                  <p>匹配已审批事项，按固定金额字段生成分录；会计复核后才能导出。</p>
                </div>
                {catalog.can_manage && (
                  <button
                    className="button primary small"
                    onClick={() => openEditor({ kind: 'template' }, templateText())}
                  >
                    <Plus size={14} />
                    配置模板
                  </button>
                )}
              </div>
              {catalog.templates.length ? (
                <div className="catalog-template-list">
                  {catalog.templates.map((template) => (
                    <article key={template.id}>
                      <div>
                        <strong>
                          {template.copy_review
                            ? '复用候选 · ' + template.lines[0].account_code
                            : template.name}
                        </strong>
                        <span className={`badge ${template.active ? 'approved' : 'exception'}`}>
                          {template.active ? '启用' : '停用'} · v{template.version}
                        </span>
                      </div>
                      <p>{ruleLabel(template)}</p>
                      <div className="catalog-formula">
                        {template.lines.map((line, index) => (
                          <span key={index}>
                            {line.side === 'debit' ? '借' : '贷'} {line.account_code}{' '}
                            <em>
                              {line.amount_field === 'gross'
                                ? '总额'
                                : line.amount_field === 'net'
                                  ? '不含税额'
                                  : '税额'}
                            </em>
                          </span>
                        ))}
                      </div>
                      {template.copy_review ? (
                        <CopyReview
                          review={template.copy_review}
                          busy={busy || loading}
                          onDecide={(approve, reason) => void review(template, approve, reason)}
                        />
                      ) : (
                        catalog.can_manage && (
                          <button
                            className="text-button"
                            onClick={() =>
                              openEditor({ kind: 'template', template }, templateText(template))
                            }
                          >
                            查看并修订模板
                          </button>
                        )
                      )}
                    </article>
                  ))}
                </div>
              ) : (
                <div className="catalog-empty">
                  <FileJson size={23} />
                  <p>还没有客户记账模板</p>
                  <small>
                    先维护客户真实科目，再配置报销、采购 /
                    费用、日常收支模板。未匹配时保留现有人工流程。
                  </small>
                </div>
              )}
            </section>
          </>
        ))
      )}
      {editor && (
        <CatalogEditor
          kind={editor.kind}
          single={single}
          text={text}
          busy={busy}
          error={error}
          importPreview={importPreview}
          templatePreview={templatePreview}
          onChange={(value) => {
            setText(value);
            setImportPreview(null);
            setTemplatePreview(null);
            setError('');
          }}
          onClose={() => {
            if (!busy) {
              setEditor(null);
              setError('');
            }
          }}
          onPreview={() => perform(false)}
          onSave={() => perform(true)}
        />
      )}
    </Wrapper>
  );
}

function SingleAccountForm({
  row,
  disabled,
  onChange,
}: {
  row: CatalogAccountInput;
  disabled: boolean;
  onChange: (row: CatalogAccountInput) => void;
}) {
  const patch = (delta: Partial<CatalogAccountInput>) => onChange({ ...row, ...delta });
  return (
    <fieldset className="catalog-fields" disabled={disabled}>
      <label>
        科目编码
        <input
          disabled={row.expected_version != null}
          value={row.code}
          maxLength={30}
          onChange={(e) => patch({ code: e.target.value })}
        />
      </label>
      <label>
        科目名称
        <input value={row.name} maxLength={120} onChange={(e) => patch({ name: e.target.value })} />
      </label>
      <label>
        科目类型
        <select
          value={row.category}
          onChange={(e) => patch({ category: e.target.value as CatalogAccountInput['category'] })}
        >
          {Object.entries(categoryLabels).map(([key, label]) => (
            <option key={key} value={key}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label>
        余额方向
        <select
          value={row.normal_balance}
          onChange={(e) => patch({ normal_balance: e.target.value as 'debit' | 'credit' })}
        >
          <option value="debit">借方</option>
          <option value="credit">贷方</option>
        </select>
      </label>
      <fieldset>
        <legend>辅助核算 · 制单必填</legend>
        {(Object.keys(auxiliaryLabels) as AuxiliaryDimension[]).map((key) => (
          <label key={key}>
            <input
              type="checkbox"
              checked={row.auxiliary_requirements.includes(key)}
              onChange={(e) =>
                patch({
                  auxiliary_requirements: e.target.checked
                    ? [...row.auxiliary_requirements, key]
                    : row.auxiliary_requirements.filter((k) => k !== key),
                })
              }
            />
            {auxiliaryLabels[key]}
          </label>
        ))}
      </fieldset>
      <label>
        <input
          type="checkbox"
          checked={row.active}
          onChange={(e) => patch({ active: e.target.checked })}
        />
        启用科目
      </label>
      <p className="field-help">
        这里只设置本账套科目。具体往来和项目请在“长期账套与主数据”维护，正式记账前需核对科目映射。
      </p>
    </fieldset>
  );
}

function CatalogEditor({
  single,
  kind,
  text,
  busy,
  error,
  importPreview,
  templatePreview,
  onChange,
  onClose,
  onPreview,
  onSave,
}: {
  single: boolean;
  kind: 'accounts' | 'template';
  text: string;
  busy: boolean;
  error: string;
  importPreview: CatalogImportPreview | null;
  templatePreview: CatalogTemplatePreview | null;
  onChange: (value: string) => void;
  onClose: () => void;
  onPreview: () => Promise<void>;
  onSave: () => Promise<void>;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  return (
    <dialog
      className="modal catalog-modal"
      ref={dialog}
      aria-labelledby="catalog-editor-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <div className="modal-header">
        <div>
          <h2 id="catalog-editor-title">
            {single
              ? '会计科目与辅助核算'
              : kind === 'accounts'
                ? '维护客户科目'
                : '配置固定记账模板'}
          </h2>
          <p>
            {single
              ? '先设置科目，再勾选制单时必须填写的核算项目。'
              : kind === 'accounts'
                ? '整批预览确认后保存，未列出的科目保持现状。'
                : '填写适用条件与分录，先演算再保存。'}
          </p>
        </div>
        <button className="icon-button" aria-label="关闭客户配置" disabled={busy} onClick={onClose}>
          <X size={20} />
        </button>
      </div>
      <div className="form-content catalog-editor-content">
        {single ? (
          <SingleAccountForm
            row={JSON.parse(text)[0]}
            disabled={busy}
            onChange={(row) => onChange(JSON.stringify([row]))}
          />
        ) : (
          <CatalogSheetEditor kind={kind} text={text} busy={busy} onChange={onChange} />
        )}
        {error && (
          <p className="form-error" role="alert">
            <TriangleAlert size={15} />
            {error}
          </p>
        )}
        {importPreview && (
          <p className="catalog-preview-note">
            <CheckCircle2 size={16} />
            {single ? '校验通过，新增' : '整批有效：新增'} {importPreview.create_count} 项，更新{' '}
            {importPreview.update_count} 项。保存时再次核对权限、期间与版本。
          </p>
        )}
        {templatePreview && (
          <div className="catalog-preview">
            <strong>固定金额演算</strong>
            {templatePreview.lines.map((line, index) => (
              <p key={index}>
                <span>{line.account_code}</span>
                <span>
                  借 {line.debit} / 贷 {line.credit}
                </span>
              </p>
            ))}
            {templatePreview.issues.map((issue, index) => (
              <p className="field-help" key={index}>
                {issue}
              </p>
            ))}
          </div>
        )}
      </div>
      <div className="modal-footer">
        <button className="button secondary" disabled={busy} onClick={onClose}>
          取消
        </button>
        <button
          className="button secondary"
          disabled={busy || !text.trim()}
          onClick={() => void onPreview()}
        >
          {busy ? <LoaderCircle size={15} className="spinner" /> : <FileJson size={15} />}
          {single ? '预览科目' : kind === 'accounts' ? '预览整批科目' : '演算示例'}
        </button>
        <button
          className="button primary"
          disabled={
            busy || !text.trim() || (kind === 'accounts' ? !importPreview?.valid : !templatePreview)
          }
          onClick={() => void onSave()}
        >
          <CheckCircle2 size={15} />
          保存配置
        </button>
      </div>
    </dialog>
  );
}
