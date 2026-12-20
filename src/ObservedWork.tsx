import { useRef, useState } from 'react';
import { api } from './api';
import type { Session } from './types';
import './efficiency.css';
import { durationLabel } from './efficiency-helpers';
import {
  observedSources,
  observedActivities,
  type ObservedSummary,
  type OfflineWork,
} from './work-observations';

export { partitionObservation } from './work-observations';

export const observedTime = (ms: number | null) =>
  ms === null ? '未采集' : ms > 0 && ms < 1000 ? '不足 1 秒' : durationLabel(ms / 1000);

export function ObservedWork({
  observed,
  onSave,
  disabled,
}: {
  observed: ObservedSummary;
  disabled?: boolean;
  onSave: (entry: OfflineWork) => Promise<boolean>;
}) {
  return (
    <section className="observed-work" aria-label="办理时间">
      <div className="efficiency-actions">
        <strong>自动记录 {observedTime(observed.active_ms)}</strong>
        <span>系统等待 {observedTime(observed.wait_ms)}</span>
        <span>
          线下补记{' '}
          {observed.offline_minutes === null ? '未补记' : observed.offline_minutes + ' 分钟'}
        </span>
      </div>
      <p>
        仅记录办理页面有操作且处于前台的活跃时段，闲置 30 秒暂停。手动计时优先，等待和补记单列。
      </p>
      {observed.groups.length > 0 && (
        <details>
          <summary>查看办理明细</summary>
          {observed.groups.map((g) => (
            <p key={[g.book_id, g.source, g.activity, g.complexity].join(':')}>
              {observedSources[g.source]} · {observedActivities[g.activity]} ·{' '}
              {g.complexity === 'exception' ? '异常' : '标准'}
              {' · '}
              {g.touches} 次操作 · 活跃 {observedTime(g.active_ms)} · 等待 {observedTime(g.wait_ms)}
              {g.offline_minutes ? ' · 补记 ' + g.offline_minutes + ' 分钟' : ''}
            </p>
          ))}
        </details>
      )}
      <OfflineEntry disabled={disabled} onSave={onSave} />
    </section>
  );
}

export function RecordOffline({
  session,
  bookId,
  source,
  disabled,
}: {
  session: Session;
  bookId: string;
  source: OfflineWork['source'];
  disabled: boolean;
}) {
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  return (
    <div className="observed-work" data-work-exclude="">
      <OfflineEntry
        source={source}
        disabled={disabled || sending}
        onSave={async (entry) => {
          setSending(true);
          setError('');
          try {
            await api('/efficiency/observations', session, {
              method: 'POST',
              body: { book_id: bookId, ...entry },
            });
            return true;
          } catch {
            setError('补记结果待核对。请保留本次填写内容，核对后再试。');
            return false;
          } finally {
            setSending(false);
          }
        }}
      />
      {error && <small role="alert">{error}</small>}
    </div>
  );
}

export function OfflineEntry({
  source,
  disabled,
  onSave,
}: {
  source?: OfflineWork['source'];
  disabled?: boolean;
  onSave: (entry: OfflineWork) => Promise<boolean>;
}) {
  const last = useRef<OfflineWork | undefined>(undefined);
  const [note, setNote] = useState('');
  return (
    <details>
      <summary>补记线下时间</summary>
      <form
        className="efficiency-controls"
        onSubmit={async (e) => {
          e.preventDefault();
          const form = e.currentTarget;
          const data = new FormData(form);
          const body = {
            source: data.get('source') as OfflineWork['source'],
            activity: data.get('activity') as OfflineWork['activity'],
            complexity: data.get('complexity') as OfflineWork['complexity'],
            offline_minutes: Number(data.get('minutes')),
            basis: String(data.get('basis') ?? '').trim(),
          };
          if (body.basis.length < 2) {
            setNote('请填写补记依据');
            return;
          }
          const entry = {
            ...body,
            stream: last.current?.stream ?? crypto.randomUUID().replace(/-/g, ''),
          };
          if (last.current && JSON.stringify(entry) !== JSON.stringify(last.current)) {
            entry.stream = crypto.randomUUID().replace(/-/g, '');
          }
          last.current = entry;
          setNote('');
          if (await onSave(entry)) {
            last.current = undefined;
            form.reset();
            setNote('线下时间已补记');
          }
        }}
      >
        <label>
          来源
          <select name="source" defaultValue={source}>
            {Object.entries(observedSources).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label>
          工作环节
          <select name="activity">
            {Object.entries(observedActivities).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label>
          事项类别
          <select name="complexity">
            <option value="standard">标准</option>
            <option value="exception">异常</option>
          </select>
        </label>
        <label>
          分钟
          <input name="minutes" type="number" min={1} max={480} required />
        </label>
        <label>
          补记依据
          <input
            name="basis"
            required
            minLength={2}
            maxLength={200}
            placeholder="填登记编号，不填敏感资料"
          />
        </label>
        <button disabled={disabled} className="button secondary">
          保存补记
        </button>
        {note && <small role="status">{note}</small>}
      </form>
    </details>
  );
}
