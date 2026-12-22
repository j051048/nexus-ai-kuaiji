export function returnKey(keys: string[], current: string, following: string[], index: number) {
  const present = new Set(keys);
  return (
    [current, ...following].find((k) => present.has(k)) ?? keys[Math.min(index, keys.length - 1)]
  );
}
export function reviewGroup(kind: string, source?: string | null) {
  if (kind === 'review') return '凭证';
  if (kind === 'writeoff' || kind === 'bank_intake' || source?.startsWith('bank')) return '银行';
  if (kind === 'tax' || source?.startsWith('tax') || source === 'invoice') return '税务';
  return '单据';
}
export function canUseKey(event: { repeat?: boolean; isComposing?: boolean; keyCode?: number }) {
  return !event.repeat && !event.isComposing && event.keyCode !== 229;
}
type Target = { book_id: string; draft_id: string; expected_version?: number };
export function nextAvailable<T extends Target>(queue: T[], allowed: Target[]) {
  return queue.find((item) =>
    allowed.some(
      (x) =>
        x.book_id === item.book_id &&
        x.draft_id === item.draft_id &&
        (item.expected_version === undefined || x.expected_version === item.expected_version),
    ),
  );
}
export function acceptedApproval(
  before: { id: string; version: number },
  after?: { id: string; version: number; status: string } | null,
) {
  return (
    after?.id === before.id &&
    after.status === 'approved' &&
    Number.isSafeInteger(after.version) &&
    after.version === before.version + 1
  );
}
