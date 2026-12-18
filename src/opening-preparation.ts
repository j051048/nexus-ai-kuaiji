export type OpeningAccount = {
  id: string;
  code: string;
  current_version: number;
  status: string;
  name?: string;
};
export type OpeningAux = { kind: string; id: string; active: number; code: string };
const dimensions: Record<string, string> = {
  部门: 'department',
  交易对方: 'counterparty',
  人员: 'employee',
  项目: 'project',
};
export function parseOpeningLines(
  text: string,
  accounts: OpeningAccount[],
  archives: OpeningAux[] = [],
) {
  const seen = new Set<string>();
  const lines = text.trim().split(/\r?\n/).filter(Boolean);
  if (!lines.length || lines.length > 5000) throw new Error('请粘贴 1–5000 行期初数据。');
  return lines.map((line, index) => {
    const [code, ...amounts] = line.split(/[\t,，]/).map((value) => value.trim());
    const auxiliary: Record<string, string> = {};
    for (const field of amounts.splice(4)) {
      const [label, ref, ...extra] = field.split('=').map((v) => v.trim());
      const kind = dimensions[label];
      const selected = archives.filter((a) => a.kind === kind && a.active && a.code === ref);
      if (extra.length || !kind || !ref || selected.length !== 1 || auxiliary[kind])
        throw Error('第 ' + (index + 1) + ' 行辅助档案无效，请核对类别和编码');
      auxiliary[kind] = selected[0].id;
    }
    const key = JSON.stringify([code, Object.entries(auxiliary).sort()]);
    const matches = accounts.filter(
      (account) => account.code === code && account.status === 'active',
    );
    if (
      matches.length !== 1 ||
      seen.has(key) ||
      amounts.length !== 4 ||
      amounts.some((value) => !/^-?(0|[1-9]\d{0,12})(\.\d{1,2})?$/.test(value))
    )
      throw new Error(`第 ${index + 1} 行请核对科目与四列金额；同科目与辅助组合不可重复。`);
    seen.add(key);
    return {
      ...(Object.keys(auxiliary).length ? { auxiliary_values: auxiliary } : {}),
      account_id: matches[0].id,
      account_version: matches[0].current_version,
      year_opening: amounts[0],
      ytd_debit: amounts[1],
      ytd_credit: amounts[2],
      opening: amounts[3],
    };
  });
}
