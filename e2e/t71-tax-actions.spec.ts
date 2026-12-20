import { expect, test } from '@playwright/test';
import { pinPersona, taxFixture } from './n04-tax-fixtures';

for (const [device, width] of [
  ['desktop', 1440],
  ['mobile', 390],
] as const) {
  test(
    'T71 ' + device + ' 四税办理按证据显示，复核岗从附加税直达登记并核对状态',
    async ({ page, request }) => {
      test.setTimeout(120_000);
      await page.setViewportSize({ width, height: 850 });
      const f = await taxFixture(request);
      await pinPersona(page, 'reviewer');
      const openTax = async () => {
        await page.goto(
          '/workspace/documents?book=' + f.book.id + '&company=' + f.company.id + '&period=2026-10',
        );
        const books = page.locator('.dw-book select');
        await expect(books).toBeEnabled({ timeout: 30_000 });
        await books.selectOption(f.book.id);
        await page
          .getByRole('navigation', { name: '台账分区' })
          .getByRole('button', { name: '税务工作台与政策库', exact: true })
          .click();
        await page.locator('.ep-book-select select').selectOption(f.book.id);
      };
      await openTax();
      const list = page.getByRole('region', { name: '本期税务办理' });
      const surtax = list.locator('[data-tax-kind="surtax"]');
      await expect(list.getByText('未检查', { exact: true })).toHaveCount(4, { timeout: 30_000 });
      await expect(page.locator('.tw-panel')).not.toContainText('未报送');
      await expect(page.locator('.tw-panel')).not.toContainText('权限 edit');
      await surtax.getByRole('button', { name: '登记申报结果' }).click();
      const filing = page.getByRole('region', { name: '外部办理记录' });
      await expect(filing.getByLabel('税种')).toHaveValue('surtax');
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
      ).toBe(true);
      const ref = 'T71-' + crypto.randomUUID().slice(0, 8);
      await filing.getByLabel('回执或流水号').fill(ref);
      await filing.getByLabel('办理日期').fill('2026-11-02');
      await filing.getByLabel(/金额（元）/).fill('3.60');
      await filing.getByRole('button', { name: '登记办理结果' }).click();
      await expect(filing).toContainText(ref, { timeout: 20_000 });
      await page
        .getByRole('group', { name: '税务工作台分区' })
        .getByRole('button', { name: '总览', exact: true })
        .click();
      await expect(surtax).toContainText('已登记待核验', { timeout: 20_000 });
      await expect(list.locator('[data-tax-kind="vat"]')).toContainText('未检查');
      await expect(surtax.getByRole('button', { name: '登记申报结果' })).toHaveCount(0);
      await expect(
        list.locator('[data-tax-kind="cit"]').getByText(/预缴申报及回执需人工/),
      ).toBeVisible();
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
      ).toBe(true);
      await page.screenshot({ path: 'tmp_test/t71-tax-' + device + '.png', fullPage: true });
      await surtax.getByRole('button', { name: '查看进度' }).click();
      await expect(page.locator('[data-tax-fact-kind="surtax"]')).toContainText(ref);
      await expect(page.locator('[data-tax-fact-kind="vat"]')).toHaveCount(0);
      await expect(page.locator('.tw-panel')).not.toContainText('入口 filing');
      // Scope downgrade while the same source already has a record.
      const changed = await request.put('/api/books/' + f.book.id + '/members/local-reviewer', {
        headers: f.headers,
        data: { role: 'editor' },
      });
      expect(changed.status()).toBe(200);
      await openTax();
      const vat = list.locator('[data-tax-kind="vat"]');
      await expect(vat.getByText('请交有复核权限的人员登记申报结果')).toBeVisible();
      await expect(vat.getByRole('button', { name: '登记申报结果' })).toHaveCount(0);
      await surtax.getByRole('button', { name: '核对办理记录' }).click();
      await expect(filing.getByText('当前账套仅可查看，请交有复核权限的人员登记。')).toBeVisible();
      await expect(filing.getByRole('button', { name: '登记办理结果' })).toHaveCount(0);
    },
  );
}
