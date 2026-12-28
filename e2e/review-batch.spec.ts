import { expect, test } from '@playwright/test';
import { independentReviewer, pinReviewer } from './independent-review';

for (const width of [1366, 390]) {
  test(`批量复核 ${width}：分组直达原件、稳定抽查、核对分录，始终保留人工确认`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    const session = await request.get('/api/session?persona=accountant');
    expect(session.ok()).toBeTruthy();
    const headers = { Authorization: `Bearer ${(await session.json()).token}` };
    const marker = crypto.randomUUID().slice(0, 8);
    const period = '2026-11';
    const created = await request.post('/api/books', {
      headers,
      data: { name: `虚构复核汇总 ${marker}`, period },
    });
    expect(created.status()).toBe(201);
    const book = await created.json();
    const imported = await request.post(`/api/books/${book.id}/imports`, {
      headers,
      data: {
        source_name: '虚构办公用品流水',
        rows: ['100.10', '101.20', '5000.01'].map((amount, i) => ({
          external_id: `sample-${marker}-${i}`,
          date: `${period}-0${i + 1}`,
          description: `办公用品 ${marker}-${i}`,
          counterparty: '虚构供应商',
          amount,
          direction: 'expense',
          evidence_ref: `虚构凭据 ${marker}-${i}`,
        })),
      },
    });
    expect(imported.status()).toBe(200);
    expect(
      (await request.post(`/api/books/${book.id}/suggestions`, { headers })).ok(),
    ).toBeTruthy();
    await independentReviewer(request, headers, book.id);
    await pinReviewer(page);
    await page.goto('/workspace/review');
    await page.getByLabel('复核期间', { exact: true }).fill(period);
    await page.getByLabel('复核企业', { exact: true }).selectOption(book.company_id);
    const panel = page.getByLabel('本页风险摘要', { exact: true });
    await panel.getByRole('button', { name: '低风险凭证 3', exact: true }).click();
    await expect(page.getByLabel('复核风险分组')).toHaveValue('low');
    await expect(page).toHaveURL(/review_risk=low/);
    const summary = panel.getByText(/本页账套与业务汇总 · 1 组 · 建议抽查 1 张/);
    await summary.click();
    await expect(panel.getByText(/3 张 · 来源金额 ¥5,201.31 · 可快捷勾选 2 张/)).toBeVisible();
    const sample = panel.getByRole('button', { name: /查看建议抽查凭证/ });
    const sampledText = await sample.innerText();
    expect(sampledText).not.toContain(marker + '-2');
    await expect(page.locator('[data-review-sample]')).toHaveCount(1);
    await sample.click();
    const drawer = page.getByRole('dialog', { name: '原件与凭证，一起核对', exact: true });
    await expect(drawer).toBeVisible();
    await drawer.getByRole('button', { name: '返回列表', exact: true }).click();
    await expect(page.getByText('已选 0 张', { exact: true })).toBeVisible();
    await page.reload();
    await summary.click();
    await expect(sample).toHaveText(sampledText);
    await panel.getByRole('button', { name: /勾选本页低风险凭证（2 张/ }).click();
    await expect(page.getByLabel(`选择凭证 办公用品 ${marker}-2`)).not.toBeChecked();
    await panel.getByRole('button', { name: '全部风险', exact: true }).click();
    await expect(page.getByText('已选 0 张', { exact: true })).toBeVisible();
    await panel.getByRole('button', { name: /勾选本页低风险凭证（2 张/ }).click();
    await page.getByRole('button', { name: '预览所选凭证', exact: true }).click();
    const preview = page.getByLabel('批量复核预览', { exact: true });
    await preview.getByText('本批分录借贷合计 · 1 组').click();
    await expect(preview.getByText('借方 ¥201.30 · 贷方 ¥201.30')).toBeVisible();
    await expect(preview.getByLabel('确认已核对批量凭证证据与分录')).not.toBeChecked();
    await expect(preview.getByRole('button', { name: '确认批量复核' })).toBeDisabled();
    await expect(panel.getByRole('button', { name: '低风险凭证 3', exact: true })).toBeDisabled();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    );
  });
}
