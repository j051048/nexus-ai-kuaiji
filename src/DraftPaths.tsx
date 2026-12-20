import { useState, useEffect } from 'react';
import { api, errorMessage } from './api';
import type { Book, Session } from './types';
import type { AutomationSettings } from './automation-types';
import './draft-paths.css';

const labels = { income_confirmation: '收入确认单', accrual_amortization: '计提摊销单' };
const states = {
  observing: '待对照',
  matched: '已对照，待批准',
  enabled: '已启用',
  stopped: '已暂停',
  disabled: '已停用',
};
const differences: Record<string, string> = {
  source: '来源、日期或往来单位待核对',
  rule: '模板、科目或对照版本变化',
  duplicate: '来源单号重复或已有同日同户同额单据',
  amount: '金额差异',
  account: '科目或方向差异',
  aux: '辅助核算差异',
  rejected: '复核未通过',
};
export type DraftPath = {
  state: keyof typeof states;
  can_enable: boolean;
  sample: string | null;
  source: string | null;
  differences: string[];
  control_id: string | null;
};

export function DraftLines({ document }: { document: unknown }) {
  if (
    !document ||
    typeof document !== 'object' ||
    !('lines' in document) ||
    !Array.isArray(document.lines)
  )
    return null;
  const rows = document.lines.map((line, index) => {
    if (
      !line ||
      !['debit', 'credit'].includes(line.direction) ||
      typeof line.amount !== 'string' ||
      typeof line.account_code !== 'string'
    )
      return null;
    return (
      <div key={index}>
        <span>
          {(line.direction === 'debit' ? '借方 ' : '贷方 ') + line.account_code}
          {typeof line.summary === 'string' ? ' · ' + line.summary : ''}
        </span>
        <strong>¥{line.amount}</strong>
      </div>
    );
  });
  return rows.some(Boolean) ? (
    <div className="draft-lines" role="group" aria-label="建议分录">
      {rows}
    </div>
  ) : null;
}

export function DraftPaths({
  book,
  settings,
  session,
  onChange,
}: {
  book: Book;
  settings: AutomationSettings;
  session: Session;
  onChange: (updated: AutomationSettings) => void;
}) {
  const [editing, setEditing] = useState('');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const paths = settings.draft_paths;
  if (!paths || settings.book_id !== book.id) return null;
  async function save(kind: string, path: DraftPath) {
    const enable = path.state === 'matched';
    const selected = settings.l3_whitelist.filter((value) => value !== kind);
    if (enable) selected.push(kind);
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const updated = await api<AutomationSettings>('/automation/settings', session, {
        method: 'PUT',
        body: {
          book_id: book.id,
          expected_version: settings.version,
          l3_enabled: selected.length > 0,
          l3_whitelist: selected,
          trial_ids: enable ? { [kind]: path.control_id } : {},
          reason: reason.trim(),
        },
      });
      onChange(updated);
      setEditing('');
      setReason('');
      setNotice(enable ? '已批准，仅生成待核对的草稿。' : '已停用，后续单据改由人工确认。');
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="draft-paths" aria-label="自动草稿核对">
      <h3>自动草稿核对</h3>
      <p>
        先填来源单号，人工确认建议并送独立复核。金额、科目、辅助核算和来源对照一致后，由非制单、非提交的管理人员批准。只对本账套生效。
      </p>
      {(Object.keys(labels) as (keyof typeof labels)[]).map((kind) => {
        const path = paths[kind];
        if (!path) return null;
        const allowed = book.permissions?.manage && (path.can_enable || path.state === 'enabled');
        const action = path.state === 'enabled' ? '停用' : '批准启用';
        return (
          <div className="draft-path" key={kind}>
            <strong>{labels[kind]}</strong>
            <span data-state={path.state}>{states[path.state]}</span>
            <span>
              {path.sample
                ? '对照单 ' + path.sample + ' · 来源 ' + path.source
                : path.differences.map((k) => differences[k] ?? '需重新核对').join('、') ||
                  '暂无可用的复核样本'}
            </span>
            {allowed && editing !== kind && (
              <button
                className="dw-button"
                disabled={busy}
                onClick={() => {
                  setEditing(kind);
                  setReason('');
                  setNotice('');
                  setError('');
                }}
              >
                {action}
                {labels[kind]}
              </button>
            )}
            {allowed && editing === kind && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!busy && reason.trim().length >= 2) void save(kind, path);
                }}
              >
                <label className="dw-field">
                  办理理由
                  <input
                    maxLength={500}
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                  />
                </label>
                <button className="dw-button" disabled={busy || reason.trim().length < 2}>
                  确认{action}
                </button>
                <button
                  className="dw-button"
                  type="button"
                  disabled={busy}
                  onClick={() => setEditing('')}
                >
                  取消
                </button>
              </form>
            )}
          </div>
        );
      })}
      {error && (
        <p role="alert" className="dw-form-error">
          {error}
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
    </section>
  );
}

export function ReviewDraftPaths({ book, session }: { book: Book; session: Session }) {
  const [data, setData] = useState<AutomationSettings | null>(null);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setFailed(false);
    api<AutomationSettings>(
      '/automation/settings?book_id=' + encodeURIComponent(book.id),
      session,
      { signal: controller.signal, force: true },
    )
      .then((r) => {
        if (!controller.signal.aborted) setData(r);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [book.id, session, revision]);
  return failed ? (
    <button className="dw-button" onClick={() => setRevision((v) => v + 1)}>
      自动草稿设置读取失败，重新加载
    </button>
  ) : data ? (
    <DraftPaths book={book} session={session} settings={data} onChange={setData} />
  ) : null;
}
