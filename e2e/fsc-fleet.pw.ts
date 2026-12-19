import { expect, test, type Page } from '@playwright/test';
import { prepare } from './fleet-fee-fixture';
import { checked } from './formal-fixtures';
import { readFile } from 'node:fs/promises';
import { taxFullFixture, pinPersona, openTax } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test(
    width + ' 车队退补后独立复检、领导审批和回执',
    async ({ request, browser, baseURL }, info) => {
      test.setTimeout(160000);
      const f = await taxFullFixture(request);
      await prepare(request, f);
      const id = f.book.id;
      const url = '/api/tax/books/' + id;
      const { headers } = f;
      await checked(
        await request.put('/api/books/' + id + '/members/desk-registrar', {
          headers,
          data: { role: 'editor' },
        }),
        200,
      );
      await checked(
        await request.put('/api/books/' + id + '/duty-roles/desk-registrar', {
          headers,
          data: { role: 'accounting_operator', reason: '核算岗接收车队材料' },
        }),
        200,
      );
      const rules = '/api/fsc/caliber/rules';
      const rule = await checked(
        await request.post(rules + '?company_id=' + f.company.id, {
          headers,
          data: {
            subject: 'arrears_settlement',
            period_from: '2026-10',
            period_to: '2026-10',
            authority_source: 'fleet',
            unique_business_key: ['company_id', 'document_no'],
            evidence_required: ['original'],
            preparer_role: '经办人',
            reviewer_role: '财务复核',
            approval_boundary: '领导批准方可补签',
            pending_allowed: ['review', 'deferred_signature'],
            pending_forbidden: ['handoff'],
          },
        }),
        201,
      );
      await checked(
        await request.post(rules + '/' + rule.id + '/trial', {
          headers,
          data: {
            samples: [
              {
                business_key: { company_id: f.company.id, document_no: '模拟01' },
                authority_source: 'fleet',
                evidence: ['original'],
                preparer: '经办人',
                reviewer: '财务复核',
                pending_action: 'review',
                amount_cents: 9000,
              },
            ],
          },
        }),
        200,
      );
      for (const step of ['confirm', 'activate'])
        await checked(
          await request.post(rules + '/' + rule.id + '/' + step, { headers: f.reviewer }),
          200,
        );
      const sources = await checked(await request.get(url + '/sources', { headers }), 200);
      const batch = await checked(
        await request.post(url + '/fee-batches', {
          headers,
          data: {
            period: '2026-10',
            source_file_ids: [
              sources.items.find((s: { filename: string }) => s.filename === '规费.xlsx').id,
            ],
            policy: {
              version: 'fee-v1',
              driver_receivable_account: '1122',
              vehicle_revenue_account: '6001',
            },
          },
        }),
      );
      await checked(
        await request.post(url + '/fee-batches/' + batch.id + '/review', {
          headers: f.reviewer,
          data: { expected_version: batch.version, reason: '核对虚构规费' },
        }),
        200,
      );
      const pages: Page[] = [];
      async function enter(persona: string) {
        const p = await browser.newPage({
          baseURL,
          viewport: { width, height: width === 390 ? 844 : 768 },
        });
        pages.push(p);
        await pinPersona(p, persona);
        await p.goto('/workspace/documents');
        await p
          .getByRole('navigation', { name: '台账分区' })
          .getByRole('button', { name: '欠费结算', exact: true })
          .click({ timeout: 22000 });
        await p.getByLabel('当前账套').selectOption(id, { timeout: 9000 });
        return p;
      }
      const card = (p: Page) => p.getByRole('region', { name: '车队结算办理' });
      async function open(p: Page) {
        await p.getByRole('button', { name: '查看', exact: true }).first().click({ timeout: 8000 });
        await expect(card(p)).toBeVisible();
      }
      async function act(p: Page, title: string, next: string) {
        const c = card(p);
        await c.getByLabel('办理说明').fill('合成记录 · ' + title, { timeout: 6000 });
        await c.getByRole('button', { name: title, exact: true }).click({ timeout: 6000 });
        await expect(c.getByRole('status')).toHaveText(next, { timeout: 8000 });
      }
      async function upload(p: Page, n: number) {
        const c = card(p);
        await c.getByLabel('上传本单原件').setInputFiles(
          {
            name: '签认材料' + n + '.pdf',
            mimeType: 'application/pdf',
            buffer: Buffer.from(
              '%PDF-1.4\n% test ' + n + '\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF',
            ),
          },
          { timeout: 6000 },
        );
        await expect(c.getByLabel('本次依据').locator('option')).toHaveCount(n + 1);
        await c.getByLabel('本次依据').selectOption({ label: '签认材料' + n + '.pdf' });
      }
      try {
        const maker = await enter('desk-registrar');
        await maker
          .locator('tr')
          .filter({ hasText: '张师傅' })
          .getByRole('checkbox')
          .first()
          .check({ timeout: 8000 });
        await maker.getByLabel('借方科目代码').fill('1122', { timeout: 5000 });
        await maker.getByLabel('贷方科目代码').fill('2202');
        await maker.getByRole('button', { name: '生成欠费结算单草稿' }).click();
        await expect(card(maker)).toBeVisible();
        for (const n of [1, 2]) {
          if (n === 2) {
            await maker
              .getByRole('navigation', { name: '台账分区' })
              .getByRole('button', { name: '异常池', exact: true })
              .click();
            await maker
              .getByRole('button', { name: '查看处理', exact: true })
              .first()
              .click({ timeout: 7000 });
            await maker.getByRole('button', { name: '去原单补件复检' }).click({ timeout: 7000 });
            await expect(card(maker).getByRole('status')).toHaveText('退车队补件');
          }
          await upload(maker, n);
          const c = card(maker);
          await c.getByLabel('业务类型').selectOption('termination');
          await c.getByLabel('生效日期').fill('2026-10-30');
          await c.getByLabel('办理期限').fill('2026-11-05');
          await c.getByLabel('审批依据').fill('合成制度第八条');
          await c.getByLabel('申请减免').fill('10');
          await c.getByLabel('可用保证金').fill('100');
          await c.getByLabel('本次抵扣').fill('80');
          await c.getByLabel('保证金凭据编号').fill('BZ-01');
          await act(maker, '提交财务复核', '待财务复核');
          const r = await enter('reviewer');
          await open(r);
          if (n === 1) await act(r, '退回补件', '退车队补件');
          else await act(r, '财务复核通过', '待领导审批');
        }
        const lead = await enter('accountant');
        await open(lead);
        await card(lead).getByLabel('允许延期补签', { exact: false }).check({ timeout: 5000 });
        await act(lead, '批准本次方案', '待本人补签');
        await open(maker);
        await expect(card(maker).getByText('生成交接清单')).toHaveCount(0);
        await upload(maker, 3);
        await card(maker).getByLabel('本人签字姓名').fill('张师傅');
        await act(maker, '提交补签', '待复检签字');
        const checker = await enter('reviewer');
        await open(checker);
        await act(checker, '复检补签通过', '待交车队');
        await open(maker);
        await act(maker, '生成交接清单', '待车队回执');
        await card(maker).getByLabel('车队回执编号').fill('RC-01');
        await act(maker, '登记车队回执', '车队已回执');
        await expect(card(maker)).toContainText('20.00');
        await card(maker).screenshot({ path: info.outputPath('receipt.png') });
        await openTax(checker, f);
        const group = checker.locator('.fleet-metrics .fleet-trace').first();
        await group.locator('summary').click();
        const download = checker.waitForEvent('download');
        await group.getByRole('button', { name: '下载来源文件' }).first().click();
        expect(await readFile(await (await download).path())).toEqual(
          await readFile('e2e/fixtures/tax06-fee.xlsx'),
        );
        await group.screenshot({ path: info.outputPath('original.png') });
        expect(
          await maker.evaluate(() => document.documentElement.scrollWidth),
        ).toBeLessThanOrEqual(width);
      } finally {
        await Promise.all(pages.map((p) => p.close()));
      }
    },
  );
}
