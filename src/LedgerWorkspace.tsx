import { useCallback, useEffect, useRef, useState } from 'react';
import { BookOpen, CalendarDays, Layers3, Plus, RefreshCw, ShieldCheck } from 'lucide-react';
import { api } from './api';
import type { Session } from './types';
import { canReviewAlias, masterNames, nextPeriod } from './ledger-types';
import type { LedgerOverview, MasterKind } from './ledger-types';
import './ledger.css';
import { TransportMasterPanel } from './TransportMasterPanel';
import { SubjectAliasPanel } from './SubjectAliasPanel';

const enc = encodeURIComponent;
const errorText = (failure: unknown) =>
  failure instanceof Error ? failure.message : '操作未完成，请刷新当前权限及版本。';
export function LedgerWorkspace({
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
  onBusyChange?: (busy: boolean) => void;
  onChanged?: () => void;
  embedded?: boolean;
}) {
  const [data, setData] = useState<LedgerOverview | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [notice, setNotice] = useState('');
  const [period, setPeriod] = useState(''),
    [name, setName] = useState(''),
    [users, setUsers] = useState<string[]>([]),
    [rules, setRules] = useState<string[]>([]);
  const [kind, setKind] = useState<MasterKind>('counterparty'),
    [code, setCode] = useState(''),
    [entityName, setEntityName] = useState('');
  const [aliasEntity, setAliasEntity] = useState(''),
    [original, setOriginal] = useState(''),
    [reason, setReason] = useState('');
  const [sampleIds, setSampleIds] = useState(''),
    [negativeIds, setNegativeIds] = useState('');
  const [linkBook, setLinkBook] = useState(''),
    [linkLedger, setLinkLedger] = useState('');
  const lock = useRef(false),
    epoch = useRef(0),
    mounted = useRef(true),
    scopeRef = useRef('');
  const scope = `${session.scope_key}:${bookId}`;
  scopeRef.current = scope;
  const path = `/books/${enc(bookId)}/ledger`;
  const load = useCallback(async () => {
    const current = ++epoch.current,
      savedScope = `${session.scope_key}:${bookId}`;
    const result = await api<LedgerOverview>(`/books/${enc(bookId)}/ledger`, session);
    if (mounted.current && epoch.current === current && scopeRef.current === savedScope) {
      setData(result);
      setError('');
    }
  }, [session, bookId]);
  useEffect(() => {
    mounted.current = true;
    lock.current = false;
    setBusy(false);
    setData(null);
    setError('');
    setNotice('');
    setUsers([]);
    setRules([]);
    setReason('');
    setCode('');
    setEntityName('');
    setAliasEntity('');
    setOriginal('');
    setSampleIds('');
    setNegativeIds('');
    setLinkBook('');
    setLinkLedger('');
    void load().catch((failure) => {
      if (mounted.current && scopeRef.current === scope) setError(errorText(failure));
    });
    return () => {
      mounted.current = false;
      epoch.current++;
    };
  }, [load, scope]);
  useEffect(() => {
    if (data) {
      setPeriod(nextPeriod(data.period));
      setName(data.name);
    }
  }, [data?.book_id]);
  useEffect(() => {
    onBusyChange?.(busy);
    return () => onBusyChange?.(false);
  }, [busy, onBusyChange]);
  async function run(action: () => Promise<string>) {
    if (lock.current) return;
    const savedScope = scope;
    lock.current = true;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const text = await action();
      if (mounted.current && savedScope === scopeRef.current) {
        setNotice(text);
        await load();
        onChanged?.();
      }
    } catch (failure) {
      if (mounted.current && savedScope === scopeRef.current) setError(errorText(failure));
    } finally {
      if (savedScope === scopeRef.current) {
        lock.current = false;
        if (mounted.current) setBusy(false);
      }
    }
  }
  const choose = (value: string[], id: string, checked: boolean) =>
    checked ? [...value, id] : value.filter((item) => item !== id);
  const Wrapper = embedded ? 'div' : 'main';
  return (
    <Wrapper className={'ledger-workspace' + (embedded ? ' embedded' : '')}>
      {embedded ? (
        <section className="book-embedded-heading">
          <div>
            <h2>长期账套与主数据</h2>
            <p>用稳定身份连接跨月凭证、往来方、项目、银行账户与权限。</p>
          </div>
          <button
            className="button secondary small"
            disabled={busy}
            onClick={() => void run(async () => '已读取最新权限与配置。')}
          >
            <RefreshCw size={15} />
            刷新
          </button>
        </section>
      ) : (
        <section className="page-heading">
          <div>
            <p className="eyebrow">期初余额与账簿结转</p>
            <h1>一家企业，一份持续的账务档案。</h1>
            <p className="page-description">
              长期账套连接明确月份。科目与模板可以继承，每月凭证、证据和复核权限独立保存。
            </p>
          </div>
          <div className="ledger-actions">
            <button className="button secondary" disabled={busy} onClick={onBack}>
              返回账套
            </button>
            <button
              className="button secondary"
              disabled={busy}
              onClick={() => void run(async () => '已读取最新权限与配置。')}
            >
              <RefreshCw size={15} />
              刷新
            </button>
          </div>
        </section>
      )}
      {error && (
        <p className="inline-error" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="form-success" role="status">
          {notice}
        </p>
      )}
      {data && (
        <>
          <section className="ledger-identity">
            <Layers3 size={24} />
            <div>
              <strong>{data.name}</strong>
              <small>长期账套 {data.id}</small>
            </div>
            <span className="badge">当前 {data.period}</span>
          </section>
          <TransportMasterPanel
            session={session}
            bookId={bookId}
            entities={data.entities}
            period={data.period}
            canManage={data.can_manage}
          />
          <SubjectAliasPanel
            session={session}
            companyId={data.company_id}
            entities={data.entities}
            canManage={data.can_manage}
          />
          <section className="panel">
            <div className="panel-heading">
              <div>
                <h2>
                  <CalendarDays size={18} />
                  授权月份
                </h2>
                <p>只展示当前账号有权读取的期间。关联月份不会追加历史账套授权。</p>
              </div>
            </div>
            <div className="ledger-periods">
              {data.periods.map((item) => (
                <article key={item.book_id}>
                  <strong>{item.period}</strong>
                  <p>{item.name}</p>
                  <span className={`badge ${item.status === 'closed' ? '' : 'approved'}`}>
                    {item.status === 'closed' ? '已关期' : '开放期间'}
                  </span>
                  <small>物理账套 {item.book_id}</small>
                </article>
              ))}
            </div>
          </section>
          <div className="ledger-columns">
            <section className="panel">
              <div className="panel-heading">
                <div>
                  <h2>开启下一个月</h2>
                  <p>科目与模板复制到新期间。成员和规则由你明确选择。</p>
                </div>
                <BookOpen size={20} />
              </div>
              {!data.can_manage ? (
                <div className="ledger-boundary">
                  <ShieldCheck size={18} />
                  <p>创建期间需要明确的长期账套管理授权和来源月份复核权限。</p>
                  {data.can_grant_manager && (
                    <button
                      className="button secondary"
                      disabled={busy}
                      onClick={() =>
                        void run(async () => {
                          await api(`${path}/managers`, session, {
                            method: 'POST',
                            body: {
                              user_id: session.user_id,
                              reason: '明确承担此企业长期账套管理及跨月配置责任',
                            },
                          });
                          return '已明确授予长期账套管理责任；历史月份权限保持原范围。';
                        })
                      }
                    >
                      承担本账套管理责任
                    </button>
                  )}
                </div>
              ) : (
                <form
                  className="ledger-form"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void run(async () => {
                      await api(`${path}/periods`, session, {
                        method: 'POST',
                        body: {
                          period,
                          name,
                          source_book_id: bookId,
                          inherit_user_ids: users,
                          inherit_rule_ids: rules,
                          idempotency_key: crypto.randomUUID(),
                        },
                      });
                      setUsers([]);
                      setRules([]);
                      return '新期间已创建。继承规则仅为待评估候选，请用新期审核样例验证后显式发布。';
                    });
                  }}
                >
                  <label>
                    新期间
                    <input
                      aria-label="新期间"
                      type="month"
                      required
                      min="2000-01"
                      max="2099-12"
                      value={period}
                      onChange={(event) => setPeriod(event.target.value)}
                    />
                  </label>
                  <label>
                    新期间名称
                    <input
                      required
                      maxLength={120}
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                    />
                  </label>
                  <fieldset>
                    <legend>明确继承这些当前成员</legend>
                    {data.members.map((member) => (
                      <label className="ledger-check" key={member.user_id}>
                        <input
                          type="checkbox"
                          checked={users.includes(member.user_id)}
                          onChange={(event) =>
                            setUsers(choose(users, member.user_id, event.target.checked))
                          }
                        />
                        {member.name} · {member.role}
                      </label>
                    ))}
                    <small>未勾选人员不会获得新期访问；停用、已撤权人员无法继承。</small>
                  </fieldset>
                  <fieldset>
                    <legend>继承已发布规则的公式</legend>
                    {data.published_rules.length ? (
                      data.published_rules.map((rule) => (
                        <label className="ledger-check" key={rule.id}>
                          <input
                            type="checkbox"
                            checked={rules.includes(rule.id)}
                            onChange={(event) =>
                              setRules(choose(rules, rule.id, event.target.checked))
                            }
                          />
                          {rule.name} · v{rule.version}
                        </label>
                      ))
                    ) : (
                      <small>当前月份没有已发布规则。私人样例不会复制到新期间。</small>
                    )}
                  </fieldset>
                  <button className="button primary" disabled={busy}>
                    <Plus size={16} />
                    创建独立的新期间
                  </button>
                </form>
              )}
            </section>
            <section className="panel">
              <div className="panel-heading">
                <div>
                  <h2>企业主数据</h2>
                  <p>编码保持稳定。票据和来源记录继续保存原始名称。</p>
                </div>
              </div>
              <div className="ledger-entities">
                {data.entities.map((entity) => (
                  <article key={entity.id}>
                    <span>{masterNames[entity.kind]}</span>
                    <strong>{entity.name}</strong>
                    <small>
                      {entity.code} · v{entity.version} · {entity.active ? '有效' : '已停用'}
                    </small>
                  </article>
                ))}
              </div>
              {data.can_review && (
                <form
                  className="ledger-form"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void run(async () => {
                      await api(`${path}/entities`, session, {
                        method: 'POST',
                        body: { kind, code, name: entityName },
                      });
                      setCode('');
                      setEntityName('');
                      return '企业主数据已建立，稳定 ID 已记录。';
                    });
                  }}
                >
                  <label>
                    主数据类型
                    <select
                      value={kind}
                      onChange={(event) => setKind(event.target.value as MasterKind)}
                    >
                      {Object.entries(masterNames).map(([key, label]) => (
                        <option key={key} value={key}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    稳定编码
                    <input
                      required
                      maxLength={100}
                      value={code}
                      onChange={(event) => setCode(event.target.value)}
                    />
                  </label>
                  <label>
                    正式名称
                    <input
                      required
                      maxLength={200}
                      value={entityName}
                      onChange={(event) => setEntityName(event.target.value)}
                    />
                  </label>
                  <button className="button secondary" disabled={busy}>
                    建立主数据
                  </button>
                </form>
              )}
            </section>
          </div>
          <section className="panel">
            <div className="panel-heading">
              <div>
                <h2>原始名称与审核别名</h2>
                <p>别名须经另一名会计审核。批准后供匹配使用，原始名称继续留存。</p>
              </div>
            </div>
            {data.can_review && (
              <form
                className="ledger-alias-form"
                onSubmit={(event) => {
                  event.preventDefault();
                  void run(async () => {
                    await api(`${path}/aliases`, session, {
                      method: 'POST',
                      body: { entity_id: aliasEntity, original, reason },
                    });
                    setOriginal('');
                    return '别名映射已提交，等待另一名会计独立审核。';
                  });
                }}
              >
                <label>
                  对应主数据
                  <select
                    aria-label="对应主数据"
                    required
                    value={aliasEntity}
                    onChange={(event) => setAliasEntity(event.target.value)}
                  >
                    <option value="">选择正式名称</option>
                    {data.entities
                      .filter((item) => item.active)
                      .map((item) => (
                        <option key={item.id} value={item.id}>
                          {masterNames[item.kind]} · {item.name}
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  票据 / 来源原始名称
                  <input
                    required
                    maxLength={200}
                    value={original}
                    onChange={(event) => setOriginal(event.target.value)}
                  />
                </label>
                <label>
                  审核依据
                  <input
                    aria-label="主数据审核依据"
                    required
                    minLength={3}
                    maxLength={1000}
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                  />
                </label>
                <button className="button secondary" disabled={busy}>
                  提交别名审核
                </button>
              </form>
            )}
            <div className="ledger-alias-list">
              {data.aliases.map((alias) => (
                <article key={alias.id}>
                  <div>
                    <strong>{alias.original}</strong>
                    <span>
                      →{' '}
                      {data.entities.find((item) => item.id === alias.entity_id)?.name ||
                        alias.entity_id}
                    </span>
                    <small>
                      {alias.status === 'pending'
                        ? '待独立审核'
                        : alias.status === 'approved'
                          ? '已批准'
                          : alias.status === 'retired'
                            ? '已停用'
                            : '已拒绝'}{' '}
                      · v{alias.version}
                    </small>
                  </div>
                  <p>{alias.reason}</p>
                  {canReviewAlias(alias, session.user_id, data.can_review) && (
                    <div className="ledger-actions">
                      {(alias.status === 'pending' ? ['approve', 'reject'] : ['retire']).map(
                        (decision) => (
                          <button
                            key={decision}
                            className="button secondary small"
                            disabled={busy || reason.trim().length < 3}
                            onClick={() =>
                              void run(async () => {
                                await api(`${path}/aliases/${enc(alias.id)}/review`, session, {
                                  method: 'POST',
                                  body: { expected_version: alias.version, decision, reason },
                                });
                                return '别名审核结果及历史已保存。';
                              })
                            }
                          >
                            {decision === 'approve'
                              ? '批准映射'
                              : decision === 'reject'
                                ? '拒绝映射'
                                : '停用映射'}
                          </button>
                        ),
                      )}
                    </div>
                  )}
                </article>
              ))}
            </div>
          </section>
          {!!data.candidates.length && (
            <section className="panel">
              <div className="panel-heading">
                <div>
                  <h2>跨月规则候选</h2>
                  <p>
                    只继承公式和版本依据。使用新期已审核正例及反例评估；通过后还须在规则工作台发布。
                  </p>
                </div>
              </div>
              <div className="ledger-alias-form">
                <label>
                  本期正例 ID（逗号分隔）
                  <input value={sampleIds} onChange={(event) => setSampleIds(event.target.value)} />
                </label>
                <label>
                  本期反例 ID（逗号分隔）
                  <input
                    value={negativeIds}
                    onChange={(event) => setNegativeIds(event.target.value)}
                  />
                </label>
              </div>
              {data.candidates.map((candidate) => (
                <article className="ledger-candidate" key={candidate.id}>
                  <div>
                    <strong>{candidate.definition.name}</strong>
                    <small>
                      来源 v{candidate.source_rule_version} ·{' '}
                      {candidate.status === 'pending' ? '等待本期评估' : '已评估，仍需显式发布'}
                    </small>
                  </div>
                  {candidate.status === 'pending' && data.can_review && (
                    <button
                      className="button secondary"
                      disabled={
                        busy || !sampleIds.trim() || !negativeIds.trim() || reason.trim().length < 3
                      }
                      onClick={() =>
                        void run(async () => {
                          await api(`${path}/candidates/${enc(candidate.id)}/evaluate`, session, {
                            method: 'POST',
                            body: {
                              sample_ids: sampleIds
                                .split(',')
                                .map((item) => item.trim())
                                .filter(Boolean),
                              negative_sample_ids: negativeIds
                                .split(',')
                                .map((item) => item.trim())
                                .filter(Boolean),
                              reason,
                            },
                          });
                          return '本期真实正反例评估已通过，规则已建立为待发布版本。';
                        })
                      }
                    >
                      评估并建立待发布规则
                    </button>
                  )}
                </article>
              ))}
            </section>
          )}
          {data.can_manage && data.can_grant_manager && (
            <details className="panel ledger-link">
              <summary>显式关联已有月份</summary>
              <p>关联前核对企业及账套 ID。同月冲突会阻止关联，不会合并凭证、证据或授权。</p>
              <form
                className="ledger-alias-form"
                onSubmit={(event) => {
                  event.preventDefault();
                  void run(async () => {
                    await api(`${path}/periods/link`, session, {
                      method: 'POST',
                      body: { source_book_id: linkBook, expected_ledger_id: linkLedger, reason },
                    });
                    return '月份关联已记录，物理账套及历史证据保持原 ID。';
                  });
                }}
              >
                <label>
                  已有物理账套 ID
                  <input
                    required
                    value={linkBook}
                    onChange={(event) => setLinkBook(event.target.value)}
                  />
                </label>
                <label>
                  该账套当前长期账套 ID
                  <input
                    required
                    value={linkLedger}
                    onChange={(event) => setLinkLedger(event.target.value)}
                  />
                </label>
                <button className="button secondary" disabled={busy || reason.trim().length < 3}>
                  核对并关联
                </button>
              </form>
            </details>
          )}
        </>
      )}
    </Wrapper>
  );
}
