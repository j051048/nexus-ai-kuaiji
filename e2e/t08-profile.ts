import type { APIRequestContext } from '@playwright/test';
import { checked, type formalFixture } from './formal-books-fixtures';
const deps = [
  'income_336_335',
  'prior_period_residue',
  'imbalance_832_19',
  'rent_3550',
  'insurance_formula',
  'tax_base_5990',
  'tax_rounding',
  'tplus_template',
  'source_files',
  'payroll_scope',
];
export async function setClosing(
  request: APIRequestContext,
  f: Awaited<ReturnType<typeof formalFixture>>,
  version: number,
  mode: 'internal' | 'tplus_voucher' | 'hybrid',
) {
  const base = '/api/tax/pilot/companies/' + f.company.id;
  await checked(
    await request.post(base + '/draft', {
      headers: f.headers,
      data: {
        expected_version: version,
        config:
          mode === 'internal'
            ? { authority_mode: mode }
            : {
                authority_mode: mode,
                tplus_version: 'T+演练',
                template_sha256: 'a'.repeat(64),
                voucher_word: '记',
              },
        dependencies: deps.map((code) => ({
          code,
          status: 'not_applicable',
          evidence_ref: '本机演练核定',
        })),
      },
    }),
  );
  await checked(
    await request.post(base + '/confirm', {
      headers: f.headers,
      data: { expected_version: version + 1 },
    }),
    200,
  );
}
