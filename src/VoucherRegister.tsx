import { useState } from 'react';
import { VoucherOriginals } from './VoucherOriginals';
import { api } from './api';
import { parseFormalVoucher } from './formal-books-types';
import { boardAmount } from './finance-board-data';
import { useScopedQuery } from './useScopedQuery';
import type { Book, Session } from './types';
import { PageControls } from './AppPrimitives';
type Posted = {
  id: string;
  voucher_no: number;
  voucher_type: string;
  voucher_date: string;
  description: string;
  debit_cents: number;
  credit_cents: number;
  maker_name: string | null;
  reviewer_name: string | null;
  source_kind: string;
};
type Page = {
  period: string;
  book_id: string;
  rows: Posted[];
  total: number;
  debit_cents: number;
  credit_cents: number;
};
type Props = { book: Book; session: Session };
const sourceNames: Record<string, string> = {
  draft: '凭证草稿',
  manual: '手工凭证',
  reversal: '冲销',
  adjustment: '调整',
  periodic: '期末处理',
  document: '业务单据',
  closing: '结账',
};
export function Entries({
  book,
  session,
  id,
}: {
  id: string;
  book: Pick<Book, 'id' | 'company_id' | 'period'>;
  session: Session;
}) {
  const { data, error, reload } = useScopedQuery(
    async (signal) =>
      parseFormalVoucher(
        await api('/posting/vouchers/' + encodeURIComponent(id), session, { signal, force: true }),
        {
          bookId: book.id,
          firmId: session.firm_id,
          period: book.period,
          companyId: book.company_id,
        },
        id,
      ),
    id,
  );
  if (error)
    return (
      <p role="alert">
        {error}
        <button onClick={reload}>重试</button>
      </p>
    );
  if (!data) return <p role="status">正在读取正式分录…</p>;
  return (
    <aside className="vr-entries" aria-label="已记账凭证">
      <h3>
        {data.voucher.voucher_type}-{data.voucher.voucher_no}　{data.voucher.voucher_date}
      </h3>
      <p>{data.voucher.description}</p>
      <VoucherOriginals key={data.voucher.id} session={session} detail={data} />
      {data.lines.map((l) => (
        <p key={l.line_no}>
          {l.code_snapshot}　{l.name_snapshot}
          <b>
            {l.debit_cents ? '借' : '贷'}　{boardAmount(l.debit_cents || l.credit_cents)}
          </b>
        </p>
      ))}
      <small>已在衡账记账。外部入账结果以 T+ 回执核对为准。</small>
    </aside>
  );
}
export default function VoucherRegister(props: Props) {
  const [q, query] = useState('');
  const [filter, search] = useState('');
  const [offset, page] = useState(0);
  const [id, pick] = useState('');
  const { book, session } = props;
  const params = new URLSearchParams({ q: filter, offset: String(offset), limit: '30' });
  const { data, error, reload, loading } = useScopedQuery(async (signal) => {
    const res = await api<Page>(
      '/books/' + encodeURIComponent(book.id) + '/voucher-register?' + params,
      session,
      { signal, force: true },
    );
    if (res.book_id !== book.id || res.period !== book.period)
      throw new Error('账套或期间已变更，请重新查询');
    return res;
  }, params.toString());
  function reset(s: string) {
    if (filter === s && offset === 0) reload();
    search(s);
    page(0);
    pick('');
  }
  return (
    <section className="vr-list" aria-label="已记账凭证查询">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          reset(q.trim());
        }}
      >
        <input
          aria-label="按凭证号或摘要查询"
          placeholder="凭证号或摘要"
          maxLength={100}
          value={q}
          onChange={(e) => query(e.target.value)}
        />
        <button className="button primary small">查询</button>
        <button
          type="button"
          className="button secondary small"
          onClick={() => {
            query('');
            reset('');
          }}
        >
          重置
        </button>
      </form>
      {error ? (
        <p role="alert">
          {error}
          <button onClick={reload}>重试</button>
        </p>
      ) : loading || !data ? (
        <p role="status">正在读取凭证…</p>
      ) : (
        <>
          <div className="vr-scroll">
            <table>
              <thead>
                <tr>
                  {['日期', '凭证号', '摘要', '金额（元）', '来源', '制单人', '审核人'].map((h) => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.rows.map((r) => (
                  <tr key={r.id} aria-selected={id === r.id}>
                    <td>{r.voucher_date.slice(5)}</td>
                    <td>
                      <button onClick={() => pick(r.id)}>
                        {r.voucher_type}-{r.voucher_no}
                      </button>
                    </td>
                    <td>{r.description}</td>
                    <td>{boardAmount(r.debit_cents)}</td>
                    <td>{sourceNames[r.source_kind] ?? '其他凭证'}</td>
                    <td>{r.maker_name || '—'}</td>
                    <td>{r.reviewer_name || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.total === 0 ? (
            <p>当前条件下暂无已记账凭证。</p>
          ) : (
            <p>
              共 {data.total} 张　借方合计 {boardAmount(data.debit_cents)} 元　贷方合计{' '}
              {boardAmount(data.credit_cents)} 元
            </p>
          )}
          <PageControls
            label="已记账凭证"
            page={{ total: data.total, limit: 30, offset, has_more: offset + 30 < data.total }}
            busy={loading}
            onPage={(next) => {
              pick('');
              page(next);
            }}
          />
          {id && data.rows.some((v) => v.id === id) && <Entries key={id} {...props} id={id} />}
        </>
      )}
    </section>
  );
}
