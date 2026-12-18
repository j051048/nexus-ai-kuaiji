export interface PickerAccount {
  code: string;
  name: string;
  is_leaf?: boolean;
  mapping_valid?: boolean;
}
export interface AccountChoice {
  code: string;
  name: string;
  selectable: boolean;
  mappingIssue?: boolean;
}

// Only infer the legacy directory when no formal leaf flag is available.
// Look for actual intermediate codes instead of assuming a fixed child width.
function hierarchy<T extends Omit<PickerAccount, 'name'>>(accounts: T[]) {
  const index = new Map(accounts.map((a) => [a.code, a]));
  const parents = new Map<string, string[]>();
  const groups = new Set<string>();
  for (const { code } of accounts) {
    const ancestors: string[] = [];
    for (let i = 1; i < code.length; i++) {
      const key = code.slice(0, i);
      const parent = index.get(key);
      if (!parent || parent.is_leaf === true) continue;
      const suffix = code.slice(i);
      if (
        suffix.startsWith('.') ||
        (suffix.length === 2 && !suffix.includes('.')) ||
        (i >= 4 && /^\d+$/.test(key) && /^\d{3}$/.test(suffix))
      ) {
        ancestors.push(key);
        groups.add(key);
      }
    }
    parents.set(code, ancestors);
  }
  return { index, parents, leaf: (code: string) => index.get(code)?.is_leaf ?? !groups.has(code) };
}

export function isLeafAccount(code: string, accounts: Omit<PickerAccount, 'name'>[]): boolean {
  return hierarchy(accounts).leaf(code);
}

export function accountChoices(accounts: PickerAccount[], query: string): AccountChoice[] {
  const normalized = query.trim().toLocaleLowerCase();
  const { index, parents, leaf } = hierarchy(accounts);
  const visible = new Set<string>();
  const children = new Map<string, string[]>();
  for (const [child, keys] of parents) {
    for (const key of keys) {
      const rows = children.get(key) ?? [];
      rows.push(child);
      children.set(key, rows);
    }
  }
  function include(seeds: string[], links: Map<string, string[]>) {
    const pending = [...seeds],
      seen = new Set<string>();
    while (pending.length) {
      const code = pending.pop()!;
      if (seen.has(code)) continue;
      seen.add(code);
      visible.add(code);
      for (const next of links.get(code) ?? []) pending.push(next);
    }
  }
  const matched = accounts
    .filter(
      (a) =>
        !normalized ||
        a.code.toLocaleLowerCase().includes(normalized) ||
        a.name.toLocaleLowerCase().includes(normalized),
    )
    .map((a) => a.code);
  include(matched, parents);
  include(matched, children);
  const collator = new Intl.Collator('zh-CN', { numeric: true });
  return [...visible]
    .sort((a, b) =>
      a === b ? 0 : a.startsWith(b) ? 1 : b.startsWith(a) ? -1 : collator.compare(a, b),
    )
    .map((code) => {
      const a = index.get(code)!;
      return {
        code,
        name: a.name,
        selectable: leaf(code) && a.mapping_valid !== false,
        ...(a.mapping_valid === false ? { mappingIssue: true } : {}),
      };
    });
}

export function nearestChoiceIndex(choices: AccountChoice[], from: number, step: 1 | -1): number {
  const selectable = choices
    .map((choice, index) => (choice.selectable ? index : -1))
    .filter((index) => index >= 0);
  if (!selectable.length) return -1;
  if (from < 0) return step === 1 ? selectable[0] : selectable[selectable.length - 1];
  const position = selectable.indexOf(from);
  const next = position < 0 ? 0 : (position + step + selectable.length) % selectable.length;
  return selectable[next];
}
