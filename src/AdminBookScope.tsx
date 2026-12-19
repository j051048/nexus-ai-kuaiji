import type { AdminCompanyDetail } from './admin-types';

export function checkPeriod(value: string | null): string {
  if (value && /^20\d{2}-(0[1-9]|1[0-2])$/.test(value)) return value;
  return new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
  }).format(new Date());
}

export function readAssignmentScope(query: URLSearchParams) {
  return {
    period: checkPeriod(query.get('period')),
    requestedBook: query.get('book_id') ?? query.get('book') ?? '',
  };
}

// The company detail API scopes its book list to this company. Never select
// by list order, or silently replace an invalid explicit selection.
export function bookAssignment(
  detail: AdminCompanyDetail,
  companyId: string,
  period: string,
  requested: string,
) {
  const books =
    detail.company.id === companyId && detail.company.status === 'active'
      ? detail.books.filter(
          (book) =>
            book.period === period &&
            (book.company_id === undefined || book.company_id === companyId),
        )
      : [];
  const selected = requested
    ? books.find((book) => book.id === requested)
    : books.length === 1
      ? books[0]
      : undefined;
  return { books, bookId: selected?.id ?? '' };
}

export function MissingBook({
  period,
  canCreate,
  onCreate,
}: {
  period: string;
  canCreate: boolean;
  onCreate: () => void;
}) {
  return (
    <div className="admin-section-heading">
      <div>
        <h2>{period} 尚未开账</h2>
        <p>
          {canCreate
            ? '先建立本期账套，再分配制单与复核人员。'
            : '当前账号无开账权限，请联系共享中心管理员开账。'}
        </p>
      </div>
      {canCreate && (
        <button className="button primary small" onClick={onCreate}>
          新建账套
        </button>
      )}
    </div>
  );
}
