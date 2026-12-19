export type TaxIdAction = 'keep' | 'replace' | 'clear';

export function taxIdCommand(action: TaxIdAction, value: string, confirmed: boolean) {
  if (action === 'keep') return {};
  if (!confirmed) return null;
  if (action === 'clear') return { tax_id_action: action, confirm_tax_id: true };
  const taxId = value.trim();
  if (!taxId || /[*＊•●✱⋆]/u.test(taxId)) return null;
  return { tax_id_action: action, tax_id: taxId, confirm_tax_id: true };
}
