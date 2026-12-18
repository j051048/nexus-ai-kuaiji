const collator = new Intl.Collator('zh-CN-u-co-pinyin');
const cuts = [...'阿八擦搭蛾发噶哈击喀垃妈拿哦啪期然撒塌挖昔压匝'];
const initials = 'ABCDEFGHJKLMNOPQRSTWXYZ';
function letter(ch: string) {
  if (!/[\u4e00-\u9fff]/.test(ch)) return ch;
  let i = cuts.length - 1;
  while (i > 0 && collator.compare(ch, cuts[i]) < 0) i--;
  return initials[i];
}
export function searchable(text: string, keyword: string) {
  const q = keyword.trim().toUpperCase();
  return (
    text.toUpperCase().includes(q) ||
    (/^[A-Z]+$/.test(q) && [...text.replace(/银行/g, '银H')].map(letter).join('').includes(q))
  );
}
export function codeIssue(code: string, parent: string, level: number, levels: string) {
  const width = Number(levels.split('-')[level - 1]);
  if (!width || !code.startsWith(parent)) return '请核对上级编码与科目级次';
  const suffix = code.slice(parent.length);
  if (!new RegExp((parent ? '^\\.?' : '^') + '[0-9]{' + width + '}$').test(suffix))
    return '本级应填写 ' + width + ' 位数字';
  return '';
}
type Node = { id: string; code: string; name: string; parent_account_id: string | null };
export function chartRows<T extends Node>(items: T[], query: string) {
  const children = new Map<string | null, T[]>();
  for (const row of [...items].sort((a, b) => a.code.localeCompare(b.code))) {
    const sub = children.get(row.parent_account_id) ?? [];
    sub.push(row);
    children.set(row.parent_account_id, sub);
  }
  const seen = new Set<string>();
  function visit(id: string | null, level: number): Array<T & { depth: number; matched: boolean }> {
    if (level > 7) throw Error('科目层级异常');
    return (children.get(id) ?? []).flatMap((row) => {
      if (seen.has(row.id)) throw Error('科目重复或循环');
      seen.add(row.id);
      const sub = visit(row.id, level + 1);
      const matched = searchable(row.name, query) || row.code.includes(query.trim());
      return sub.length || matched ? [{ ...row, depth: level, matched }, ...sub] : [];
    });
  }
  const rows = visit(null, 1);
  if (seen.size !== items.length) throw Error('科目缺少上级或存在循环，请联系账套管理员');
  return rows;
}
