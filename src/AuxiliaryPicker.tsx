import { useState } from 'react';
import { api } from './api';
import { auxiliaryLabels } from './catalog-helpers';
import { scopeOf, type FormalBookScope } from './formal-books-types';
import type { Session } from './types';
import { useScopedQuery } from './useScopedQuery';

type Choice = { kind: string; id: string; code: string; name: string; active: boolean };
export function AuxiliaryPicker({
  session,
  scope,
  select,
}: {
  session: Session;
  scope: FormalBookScope;
  select: (kind: string, id: string, label: string) => void;
}) {
  const [term, search] = useState('');
  const { data, error, reload } = useScopedQuery(
    async (signal) => {
      const raw = await api<{ scope: unknown; choices: Choice[] }>(
        '/books/' + encodeURIComponent(scope.book_id) + '/aux-choices',
        session,
        { signal, force: true },
      );
      scopeOf(raw.scope, {
        firmId: session.firm_id,
        companyId: scope.company_id,
        bookId: scope.book_id,
        period: scope.period,
      });
      if (
        !Array.isArray(raw.choices) ||
        raw.choices.some(
          (row) =>
            !row ||
            !row.id ||
            !row.kind ||
            ![row.id, row.kind, row.code, row.name].every((v) => typeof v === 'string'),
        )
      )
        throw new Error('请重新读取本期档案');
      return raw.choices;
    },
    JSON.stringify([session.scope_key, scope]),
  );
  const labels: Record<string, string> = auxiliaryLabels;
  const choices = data?.filter((c) =>
    [c.code, c.name, labels[c.kind] ?? c.kind]
      .join(' ')
      .toLowerCase()
      .includes(term.trim().toLowerCase()),
  );
  return (
    <div className="aux-picker">
      <label>
        查找辅助档案
        <input
          type="search"
          placeholder="输入名称、编码或类别"
          value={term}
          onChange={(e) => search(e.target.value)}
        />
      </label>
      <label>
        本期有余额或发生额的档案
        <select
          disabled={!choices?.length}
          value=""
          onChange={(event) => {
            const choice = choices?.[Number(event.target.value)];
            if (event.target.value && choice)
              select(choice.kind, choice.id, [choice.code, choice.name].filter(Boolean).join(' '));
          }}
        >
          <option value="">
            {error
              ? '读取失败'
              : !data
                ? '正在读取…'
                : choices?.length
                  ? '选择档案查看辅助账'
                  : '无匹配档案'}
          </option>
          {choices?.map((c, i) => (
            <option key={JSON.stringify([c.kind, c.id])} value={i}>
              {labels[c.kind] ?? c.kind} · {c.code} {c.name}
              {!c.active ? '（历史记录）' : ''}
            </option>
          ))}
        </select>
      </label>
      {error && (
        <p role="alert">
          {error}{' '}
          <button type="button" onClick={reload}>
            重试
          </button>
        </p>
      )}
    </div>
  );
}
