import { useEffect, useState } from 'react';
import { api, errorMessage } from './api';
import type { Session } from './types';
import { formatCents, parseYuanToCents } from './money';

type Props = {
  session: Session;
  companyId: string;
  period: string;
  tab: 'sources' | 'templates';
  onBusy: (b: boolean) => void;
  onMonth: (value: string) => void;
};
type Template = {
  label: string;
  operator: keyof typeof positions;
  channel: string;
  version: number;
  mapping: Record<string, string>;
  options: Record<string, boolean | string>;
  fields: { key: string; label: string; required: boolean }[];
};
type Source = {
  source: string;
  label: string;
  mode: string;
  position: string;
  frequency: string;
  version: number;
  template: string;
  templates: Template[];
};
type Rule = {
  id: string;
  version: number;
  status: 'active' | 'draft' | 'trialed' | 'confirmed' | 'inactive';
  industry: string;
  samples: { number: string; amount_cents: number | null; passed: boolean }[];
  can_review: boolean;
  evidence: string[];
  authority: string;
  passed: number;
  blocked: number;
  reason: string;
  settings: Record<string, string>;
};
type Preview = {
  company_id: string;
  period: string;
  industry: string;
  choices: Record<string, string>;
  latest: Rule | null;
  current: Rule | null;
  diff: { field: string; before: string | null; after: string | null }[];
  settings: Record<string, string>;
  snapshot: string;
  pending: number;
};
const modes = { file: '文件导入', mixed: '文件及接口', interface: '接口接入' };
const positions = { B: '核算会计', C: '税务会计', D: '出纳' };
function options(items: Record<string, string>) {
  return Object.entries(items).map(([k, v]) => (
    <option key={k} value={k}>
      {v}
    </option>
  ));
}

export default function AdminSettings(props: Props) {
  const { session, period, companyId, tab, onBusy } = props;
  const base = '/admin/companies/' + encodeURIComponent(companyId);
  const [data, setData] = useState<{ items: Source[] } | Preview>();
  const [industry, setIndustry] = useState('taxi');
  const [source, setSource] = useState('business');
  const [notice, message] = useState('');
  const [error, fail] = useState('');
  const [revision, refresh] = useState(0);
  const [saving, setSaving] = useState(false);
  const reload = () => {
    setData(undefined);
    fail('');
    refresh((v) => v + 1);
  };
  useEffect(() => {
    const abort = new AbortController();
    const get = async () => {
      if (tab === 'sources') {
        const result = await api<{ items: Source[]; company_id: string }>(
          base + '/sources',
          session,
          { signal: abort.signal },
        );
        if (result.company_id !== companyId) throw new Error('来源与单位不符');
        return result;
      }
      const result = await api<Preview>(
        base + '/presets?period=' + period + '&industry=' + industry,
        session,
        { signal: abort.signal },
      );
      if (
        result.company_id !== companyId ||
        result.period !== period ||
        result.industry !== industry
      )
        throw new Error('单位、模板或期间不符');
      return result;
    };
    void get()
      .then((value) => {
        if (!abort.signal.aborted) setData(value);
      })
      .catch((err) => {
        if (!abort.signal.aborted) fail(errorMessage(err));
      });
    return () => abort.abort();
  }, [base, session, companyId, period, industry, revision, tab]);
  const save = async (url: string, body: Record<string, unknown>, note: string) => {
    if (saving) return;
    message('');
    fail('');
    setSaving(true);
    onBusy(true);
    try {
      await api(url, session, { method: tab === 'sources' ? 'PUT' : 'POST', body });
      message(note);
      if (industry === 'stop' && url.endsWith('/activate')) setIndustry('taxi');
      reload();
    } catch (e) {
      fail(errorMessage(e));
    } finally {
      setSaving(false);
      onBusy(false);
    }
  };
  const active = data && 'items' in data ? data.items.find((s) => s.source === source) : null;
  return (
    <div className="admin-settings">
      <header>
        <h3>{tab === 'sources' ? '数据来源设置' : '核算配置模板'}</h3>
        {tab === 'templates' && (
          <label>
            适用月份
            <input
              type="month"
              disabled={saving}
              value={period}
              onChange={(e) => {
                if (/^20\d\d-(0[1-9]|1[0-2])$/.test(e.target.value)) props.onMonth(e.target.value);
              }}
            />
          </label>
        )}
        <button
          className="button secondary small"
          type="button"
          disabled={saving}
          onClick={() => {
            message('');
            reload();
          }}
        >
          刷新设置
        </button>
      </header>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="admin-saved">
          {notice}
        </p>
      )}
      {!data && !error && <p role="status">正在读取设置…</p>}
      {data && 'items' in data && (
        <>
          <p>
            设置来源及表头后，请在“资料导入”选择本单位账套试导入。点击“一键检查”只预览，不登记。
          </p>
          <div className="source-select">
            {data.items.map((s) => (
              <button
                key={s.source}
                disabled={saving}
                aria-label={s.label}
                type="button"
                aria-pressed={s.source === source}
                onClick={() => {
                  setSource(s.source);
                  fail('');
                  message('');
                }}
              >
                <strong>{s.label}</strong>
                <span>
                  {positions[s.position as keyof typeof positions]} ·{' '}
                  {s.frequency === 'daily' ? '每日' : '每月'} ·{' '}
                  {s.version ? '第 ' + s.version + ' 版' : '建议值'}
                </span>
              </button>
            ))}
          </div>
          {active && (
            <SourceEditor
              key={source + '-' + revision}
              item={active}
              disabled={saving}
              submit={(body) => void save(base + '/sources/' + source, body, '来源设置已保存')}
            />
          )}
        </>
      )}
      {data && 'latest' in data && (
        <PresetEditor
          key={industry + '-' + revision}
          data={data}
          disabled={saving}
          change={(key) => {
            if (key === industry) return;
            setData(undefined);
            setIndustry(key);
            message('');
            fail('');
          }}
          submit={(action, body, note) =>
            void save(
              action ? '/fsc/caliber/rules/' + data.latest?.id + '/' + action : base + '/presets',
              body,
              note,
            )
          }
        />
      )}
    </div>
  );
}

function SourceEditor({
  item,
  disabled,
  submit,
}: {
  item: Source;
  disabled: boolean;
  submit: (body: Record<string, unknown>) => void;
}) {
  const [selected, select] = useState(item.template);
  const [mode, setMode] = useState(item.mode);
  const workbook = item.source === 'workbook';
  const current = item.templates.find((t) => t.channel === selected)!;
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        const mapping: Record<string, string> = {};
        for (const f of current.fields) {
          const value = String(form.get('field-' + f.key) ?? '').trim();
          if (value) mapping[f.key] = value;
        }
        const opts = { ...current.options };
        if (form.has('dates')) opts.date_format = String(form.get('dates'));
        if ('allow_grouping' in opts) opts.allow_grouping = form.has('grouping');
        submit({
          mode,
          frequency: workbook ? 'monthly' : form.get('frequency'),
          position: form.get('position'),
          template: selected,
          expected_version: item.version,
          expected_template_version: current.version,
          mapping,
          options: opts,
          reason: form.get('reason'),
        });
      }}
    >
      <fieldset disabled={disabled}>
        <div className="settings-fields">
          <label>
            接入方式
            <select disabled={workbook} value={mode} onChange={(e) => setMode(e.target.value)}>
              {options(workbook ? { file: modes.file } : modes)}
            </select>
          </label>
          <label>
            导入频率
            <select name="frequency" defaultValue={item.frequency} disabled={workbook}>
              <option value="daily">每日</option>
              <option value="monthly">每月</option>
            </select>
          </label>
          <label>
            来源负责人
            <select name="position" defaultValue={item.position}>
              {options(positions)}
            </select>
          </label>
          <label>
            导入模板
            <select
              value={selected}
              disabled={item.templates.length < 2}
              onChange={(e) => select(e.target.value)}
            >
              {item.templates.map((t) => (
                <option key={t.channel} value={t.channel}>
                  {t.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <p>
          文件经办 · {current.label}由{positions[current.operator]}
          导入。来源负责人只负责协调，不会自动获得导入权限。
        </p>
        {item.source === 'bank' && (
          <p>
            此处配置通用 CSV 表头。请在“银行网银 →
            按单位模板导入”核对。通用流水登记须有账套复核权限。成都银行、工商银行专用格式另走原件交接，表头不通用。
          </p>
        )}
        {item.source === 'invoice' && (
          <p>通用 CSV 请在“税务数字账户 → 按单位模板导入”登记。进销项核对使用发票专用格式。</p>
        )}
        {mode !== 'file' && (
          <p className="admin-caution">仅登记接口需求，未连接外部系统，不会自动取数。</p>
        )}
        {workbook ? (
          <p>底稿沿用标准表头与借贷平衡校验，每月从文件导入。</p>
        ) : (
          <details key={selected} className="admin-field-map">
            <summary>
              字段映射与校验 · {current.label} ·{' '}
              {current.version ? '第 ' + current.version + ' 版' : '标准表头'}
            </summary>
            <p>填写原系统导出的列名。修改后保存为该类单据的新模板，不改变已导入记录。</p>
            <div className="settings-fields">
              {current.fields.map((f) => (
                <label key={f.key}>
                  {f.label}
                  {f.required ? '（必填）' : ''}
                  <input
                    name={'field-' + f.key}
                    required={f.required}
                    maxLength={60}
                    defaultValue={current.mapping[f.key] ?? ''}
                  />
                </label>
              ))}
              {'date_format' in current.options && (
                <label>
                  日期格式
                  <select name="dates" defaultValue={String(current.options.date_format)}>
                    {options({
                      ymd: '年月日',
                      dmy: '日月年',
                      mdy: '月日年',
                      excel_serial: 'Excel 日期序号',
                    })}
                  </select>
                </label>
              )}
              {'allow_grouping' in current.options && (
                <label className="setting-check">
                  <input
                    type="checkbox"
                    name="grouping"
                    defaultChecked={current.options.allow_grouping === true}
                  />
                  允许金额千位分隔
                </label>
              )}
            </div>
          </details>
        )}
        <div className="settings-submit">
          <label>
            修改原因
            <input
              name="reason"
              minLength={5}
              required
              maxLength={200}
              placeholder="请说明原因，至少 5 个字"
            />
          </label>
          <button className="button primary" type="submit">
            保存来源设置
          </button>
        </div>
        <small>岗位仅用于分工提示，不授予账套权限。单位供数方式仍在开通检查中核定。</small>
      </fieldset>
    </form>
  );
}

type Submit = (action: string, body: Record<string, unknown>, note: string) => void;
function PresetEditor({
  data,
  disabled,
  submit,
  change,
}: {
  data: Preview;
  disabled: boolean;
  submit: Submit;
  change: (value: string) => void;
}) {
  const rule = data.latest;
  const stop = data.industry === 'stop';
  const waiting = rule && ['draft', 'trialed', 'confirmed'].includes(rule.status);
  const same = waiting && rule.industry === data.industry;
  const [issue, setIssue] = useState('');
  const preview = Object.entries(stop ? (data.current?.settings ?? {}) : data.settings);
  return (
    <>
      <div className="settings-fields">
        <label>
          行业模板
          <select
            value={data.industry}
            disabled={disabled}
            onChange={(e) => change(e.target.value)}
          >
            {options(data.choices)}
          </select>
        </label>
        <div>
          当前采用
          <p>
            <strong>
              {data.current
                ? data.choices[data.current.industry] + ' · 第 ' + data.current.version + ' 版'
                : '暂无生效模板'}
            </strong>
          </p>
        </div>
        <div>
          本月影响范围<p>1 家单位 · 1 项模板 · 未审核凭证 {data.pending} 张</p>
        </div>
      </div>
      <p>
        仅复制核算口径，科目、辅助档案和报表仍需在账套中核对。已审核凭证保留原版本，不迁移人员、银行账号或财务数据。
      </p>
      <dl className="admin-setting-diff">
        {preview.map(([k, v]) => {
          const before = data.current?.settings[k];
          const diff = data.diff.find((d) => d.field === k);
          return (
            <div key={k}>
              <dt>{k}</dt>
              <dd>
                {diff && before && <>{before} → </>}
                <strong>{stop ? '停用' : v}</strong>
                {diff && !before && <small>新增</small>}
              </dd>
            </div>
          );
        })}
      </dl>
      {waiting && !same && (
        <div className="admin-caution">
          另有第 {rule.version} 版待处理。新建后旧草稿不可再启用。{' '}
          <button
            type="button"
            className="text-button"
            disabled={disabled}
            onClick={() => change(rule.industry)}
          >
            查看待办版本
          </button>
        </div>
      )}
      {!same && data.diff.length > 0 && (
        <form
          className="settings-submit"
          onSubmit={(e) => {
            e.preventDefault();
            submit(
              '',
              {
                industry: data.industry,
                period: data.period,
                snapshot: data.snapshot,
                reason: new FormData(e.currentTarget).get('reason'),
              },
              '草稿已保存，请用样本试算。',
            );
          }}
        >
          <label>
            变更原因
            <input
              required
              disabled={disabled}
              minLength={5}
              maxLength={100}
              name="reason"
              placeholder="说明本月使用或停用的原因"
            />
          </label>
          <button className="button primary" disabled={disabled} type="submit">
            生成规则草稿
          </button>
        </form>
      )}
      {rule && same && (
        <section aria-label="办理模板" className="admin-preset-review">
          <h4>
            第 {rule.version} 版 · {data.choices[rule.industry]}　
            <span>
              {rule.status === 'draft'
                ? '待试算'
                : rule.status === 'confirmed'
                  ? '已确认，待生效'
                  : rule.blocked
                    ? '试算未通过'
                    : '待另一人确认'}
            </span>
          </h4>
          <p>变更原因　{rule.reason}</p>
          <p>
            依据　{rule.authority} · {rule.evidence.join('、')}
          </p>
          {rule.samples?.length > 0 && (
            <ul>
              {rule.samples.map((sample, index) => (
                <li key={index}>
                  {sample.number || '单据号缺失'} ·{' '}
                  {sample.amount_cents !== null && Number.isSafeInteger(sample.amount_cents)
                    ? formatCents(BigInt(sample.amount_cents)) + ' 元'
                    : '金额待核对'}{' '}
                  · {sample.passed ? '通过' : '未通过'}
                </li>
              ))}
            </ul>
          )}
          {rule.status !== 'draft' && (
            <p>
              试算通过 {rule.passed} 条，异常 {rule.blocked}{' '}
              条。请核对单据号、依据、金额和经办与复核分离。
            </p>
          )}
          {rule.status !== 'confirmed' && (!rule.passed || !!rule.blocked) && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                const cents = parseYuanToCents(String(f.get('amount')));
                if (cents === null || cents < 0n || !Number.isSafeInteger(Number(cents))) {
                  setIssue('请填写准确到分的非负金额。');
                  return;
                }
                setIssue('');
                submit(
                  'trial',
                  {
                    samples: [
                      {
                        business_key: { 单据号: f.get('number') },
                        amount_cents: Number(cents),
                        preparer: f.get('maker'),
                        reviewer: f.get('reviewer'),
                        authority_source: rule.authority,
                        evidence: rule.evidence,
                      },
                    ],
                  },
                  '试算完成，请核对结果。',
                );
              }}
            >
              <fieldset disabled={disabled}>
                <div className="settings-fields">
                  <label>
                    样本单据号
                    <input required name="number" maxLength={70} />
                  </label>
                  <label>
                    样本金额（元）
                    <input required name="amount" inputMode="decimal" />
                  </label>
                  <label>
                    样本经办人
                    <input required name="maker" maxLength={40} />
                  </label>
                  <label>
                    样本复核人
                    <input required name="reviewer" maxLength={40} />
                  </label>
                </div>
                {issue && <p role="alert">{issue}</p>}
                <div className="settings-submit">
                  <label className="setting-check">
                    <input required type="checkbox" />
                    已核对所需依据
                  </label>
                  <button className="button primary" type="submit">
                    开始试算
                  </button>
                </div>
              </fieldset>
            </form>
          )}
          {rule.passed > 0 &&
            rule.blocked === 0 &&
            (rule.can_review ? (
              <button
                type="button"
                disabled={disabled}
                className="button primary"
                onClick={() =>
                  rule.status === 'confirmed'
                    ? submit(
                        'activate',
                        { expected_snapshot: data.snapshot },
                        stop ? '模板已停用' : '本月规则已生效',
                      )
                    : submit(
                        'confirm',
                        { expected_snapshot: data.snapshot },
                        '已确认，请再次核对生效月份。',
                      )
                }
              >
                {rule.status === 'confirmed' ? (stop ? '确认停用' : '启用本月规则') : '确认规则'}
              </button>
            ) : (
              <p>请交其他获授权的中心管理员确认，编制人和试算人不能自审。</p>
            ))}
        </section>
      )}
    </>
  );
}
