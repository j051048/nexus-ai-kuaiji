import { prepare } from './fleet-fee-fixture';
import { expect, test } from '@playwright/test';
import { checked } from './formal-fixtures';
import { openTax, taxFullFixture } from './n04-tax-fixtures';

test.describe.configure({ timeout: 180_000 });



for (const viewport of [
  { width: 1280, height: 1000 },
  { width: 390, height: 844 },
]) {
  test(`TAX06 manager generates balanced fee batch and independent reviewer freezes it ${viewport.width}`, async ({
    page,
    request,
  }) => {
    test.setTimeout(120_000);
    const f = await taxFullFixture(request);
    await prepare(request, f);
    await page.setViewportSize(viewport);
    await openTax(page, f);
    const panel = page.locator('section[aria-labelledby="tax-fee-title"]');
    await panel.scrollIntoViewIfNeeded();
    await panel.getByLabel(/规费\.xlsx/).check();
    await panel.getByRole('button', { name: '生成规费批次草稿' }).click();
    await expect(
      panel.getByText('规费批次草稿已生成；须由另一名有复核权的会计独立复核。'),
    ).toBeVisible();
    await expect(panel.getByText('¥175.00', { exact: true }).first()).toBeVisible();
    await expect(panel.getByText('2 / 0', { exact: true })).toBeVisible();
    await expect(panel.getByText('按驾驶员', { exact: true })).toBeVisible();
    await expect(panel.getByText('张师傅 · 1 行 · ¥90.00')).toBeVisible();
    await expect(panel.getByText('按车辆')).toBeVisible();
    await expect(panel.locator('tbody tr').filter({ hasText: 'L1' })).toBeVisible();
    await expect(panel.locator('tbody tr').filter({ hasText: 'L2' })).toBeVisible();
    await panel.getByRole('button', { name: '独立复核并冻结' }).click();
    await expect(panel.getByRole('alert')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
      true,
    );

    const batches = await checked(
      await request.get(`/api/tax/books/${f.book.id}/fee-batches`, { headers: f.headers }),
      200,
    );
    const draft = batches.items[0];
    await checked(
      await request.post(`/api/tax/books/${f.book.id}/fee-batches/${draft.id}/review`, {
        headers: f.reviewer,
        data: { expected_version: draft.version, reason: '浏览器验收独立复核' },
      }),
      200,
    );
    await panel.getByRole('button', { name: '刷新' }).click();
    await panel.getByText(/历史批次/).click();
    await panel.getByRole('button', { name: /2026-10 · v2 · 已复核/ }).click();
    await expect(panel.getByText('已复核', { exact: true })).toBeVisible();
    await expect(panel.getByText('驾驶员应收与到账核销')).toBeVisible();
    await expect(panel.getByText('张师傅').first()).toBeVisible();
    const zhangRow = panel.locator('tbody tr').filter({ hasText: '张师傅' }).first();
    await zhangRow.getByRole('button', { name: '登记到账核销' }).click();
    const zhangChoices = await panel
      .getByLabel('银行到账')
      .locator('option')
      .evaluateAll((options) =>
        options.map((option) => ({
          value: (option as HTMLOptionElement).value,
          text: option.textContent ?? '',
        })),
      );
    const zhangBank =
      zhangChoices.find((choice) => choice.value && choice.text.includes('张师傅')) ??
      zhangChoices.find((choice) => choice.value);
    expect(zhangBank?.value).toBeTruthy();
    await panel.getByLabel('银行到账').selectOption(zhangBank!.value);
    await panel.getByRole('button', { name: '确认核销' }).click();
    await expect(panel.getByText(/已登记 张师傅 的到账核销/)).toBeVisible();
    await expect(panel.getByText('到账核销记录')).toBeVisible();
    const liRow = panel.locator('tbody tr').filter({ hasText: '李师傅' }).first();
    await liRow.getByRole('button', { name: '登记到账核销' }).click();
    const choices = await panel
      .getByLabel('银行到账')
      .locator('option')
      .evaluateAll((options) =>
        options.map((option) => ({
          value: (option as HTMLOptionElement).value,
          remaining: Number(
            ((option.textContent ?? '').match(/余额 ¥([\d,]+\.\d{2})/)?.[1] ?? '0').replaceAll(
              ',',
              '',
            ),
          ),
        })),
      );
    const best = choices
      .filter((choice) => choice.value)
      .sort((a, b) => b.remaining - a.remaining)[0];
    await panel.getByLabel('银行到账').selectOption(best.value);
    await panel.getByLabel('代收依据').fill('同一银行合并到账，按驾驶员分配表拆分');
    await panel.getByRole('button', { name: '确认核销' }).click();
    await expect(panel.getByText(/已登记 李师傅 的到账核销/)).toBeVisible();
    await liRow.getByRole('button', { name: '登记退款' }).click();
    await panel.getByLabel('退款金额').fill('30.00');
    await panel.getByLabel('退款原因').fill('多收退回驾驶员');
    await panel.getByRole('button', { name: '确认退款' }).click();
    await expect(panel.getByText(/已登记 李师傅 的退款/)).toBeVisible();
    await expect(panel.getByText('退款记录')).toBeVisible();
    await expect(panel.getByText('多收退回驾驶员')).toBeVisible();
    await panel
      .getByRole('row')
      .filter({ hasText: '张师傅' })
      .getByRole('button', { name: '撤销核销' })
      .first()
      .click();
    await panel.getByLabel('撤销原因').fill('银行退回');
    const reverseResponse = page.waitForResponse((response) => response.url().includes('/reverse'));
    await panel.getByRole('button', { name: '确认撤销' }).click();
    const reverseResult = await reverseResponse;
    expect(reverseResult.status()).toBe(200);
    await expect(panel.getByText(/已撤销 张师傅 的到账核销/)).toBeVisible();
    await expect(panel.getByText('已撤销', { exact: true })).toBeVisible();
    await page.screenshot({ path: `tmp_test/tax06-fees-${viewport.width}.png`, fullPage: true });
  });
}
