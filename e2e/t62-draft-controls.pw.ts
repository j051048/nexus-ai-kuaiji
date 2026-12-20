import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test('T62 按单据类型查看对照与启用限制 ' + width, async ({ page, request }, info) => {
    await page.setViewportSize({ width, height: 844 });
    await pinPersona(page, 'desk-author');
    await page.goto('/workspace/documents');
    await page
      .getByRole('navigation', { name: '台账分区' })
      .getByRole('button', { name: '自动化建议', exact: true })
      .click({ timeout: 20000 });
    await expect(page.locator('.ep-book-select select')).toBeEnabled();
    const controls = page.getByRole('region', { name: '自动草稿核对' });
    await expect(controls).toContainText('收入确认单');
    await expect(controls).toContainText('计提摊销单');
    await expect(controls).toContainText('待对照');
    await expect(controls.getByRole('button', { name: /批准启用/ })).toHaveCount(0);
    await expect(page.getByLabel('来源单号', { exact: true })).toBeVisible();
    await controls.scrollIntoViewIfNeeded();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
    ).toBeLessThanOrEqual(1);
    await page.screenshot({ path: info.outputPath('controls.png') });
    const form = page.getByRole('region', { name: '自动化任务运行' });
    const gross = 'T66-' + width + '-' + Date.now();
    await form
      .getByLabel('单据分类与字段补全')
      .fill('收入确认，客户：合成甲，2026-10-15 验收合格，价税合计：1130.00，税额：130.00');
    const current = await page.locator('.ep-book-select select').inputValue();
    const admin = await (await request.get('/api/session?persona=accountant')).json();
    const headers = { Authorization: 'Bearer ' + admin.token };
    const catalog = '/api/books/' + current + '/catalog';
    const catalogResponse = await request.get(catalog, { headers });
    expect(catalogResponse.ok()).toBeTruthy();
    if (!(await catalogResponse.json()).accounts.some((a: { code: string }) => a.code === '2221')) {
      const missing = 'unmapped-' + width + '-' + Date.now();
      await form.getByLabel('来源单号').fill(missing);
      await form.getByRole('button', { name: '核对单据并生成建议' }).click();
      const held = page.locator('.au-card').filter({ hasText: missing });
      await expect(held).toContainText('科目缺失或已停用：2221');
      await expect(held.getByRole('button', { name: /确认建议/ })).toHaveCount(0);
      const added = await request.post(catalog + '/accounts', {
        headers,
        data: {
          code: '2221',
          name: '应交税费',
          category: 'liability',
          normal_balance: 'credit',
          active: true,
          auxiliary_requirements: [],
        },
      });
      expect(added.status(), await added.text()).toBe(201);
    }
    await form.getByLabel('来源单号').fill(gross);
    await form.getByRole('button', { name: '核对单据并生成建议' }).click();
    const proposal = page.locator('.au-card').filter({ hasText: gross });
    await expect(proposal.locator('.au-card-head')).toContainText(
      '价税合计 ¥1130.00（不含税 ¥1000.00，税额 ¥130.00）',
    );
    const lines = proposal.getByRole('group', { name: '建议分录' });
    await expect(lines.locator('strong')).toHaveText(['¥1130.00', '¥1000.00', '¥130.00']);
    await expect(proposal.getByRole('button', { name: /打开单据 / })).toHaveCount(0);
    await lines.scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('t66-amounts.png') });
    const reference = 'T62-' + width + '-' + Date.now();
    await form.getByLabel('单据分类与字段补全').fill('合成收入确认 服务验收 ' + reference);
    await form.getByLabel('来源单号').fill(reference);
    await form.getByLabel('单据类型').selectOption('income_confirmation');
    await form.getByLabel('业务日期').fill('2026-10-15');
    await form.getByLabel('对方户名').fill('测试核对户' + width);
    await form.getByLabel('不含税金额').fill('100.00');
    await form.getByLabel('税额').fill('0.00');
    await form.getByRole('button', { name: '核对单据并生成建议' }).click();
    const card = page.locator('.au-card').filter({ hasText: reference });
    await expect(card.getByRole('group', { name: '建议分录' })).toContainText('借方 1122');
    await expect(card.getByRole('group', { name: '建议分录' })).toContainText('贷方 6001');
    await card.getByRole('button', { name: /确认建议（仅生成/ }).click({ timeout: 7000 });
    const open = card.getByRole('button', { name: /打开单据 / });
    await expect(open).toBeVisible();
    const no = (await open.innerText()).replace('打开单据 ', '').trim();
    await open.click();
    const detail = page.locator('[aria-label="单据详情"]');
    await expect(detail).toContainText(no);
    await expect(detail).toContainText('测试核对户' + width);
    await expect(detail.getByRole('button', { name: '提交复核' })).toBeVisible();
    await detail.scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('confirmed.png') });
    const submission = page.waitForResponse(
      (r) => r.url().endsWith('/submit') && r.request().method() === 'POST',
    );
    await detail.getByRole('button', { name: '提交复核' }).click();
    const sent = await submission;
    expect(sent.ok()).toBeTruthy();
    const doc = await sent.json();
    const supervisor = (await (await request.get('/api/session?persona=accountant')).json()).token;
    const reviewed = await request.post(sent.url().replace(/submit$/, 'approve'), {
      headers: { Authorization: 'Bearer ' + supervisor },
      data: { expected_version: doc.version },
    });
    expect(reviewed.status()).toBe(200);
    const manager = await page.context().newPage();
    await manager.setViewportSize({ width, height: 844 });
    await pinPersona(manager, 'accountant');
    await manager.goto('/workspace/documents');
    await manager
      .getByRole('navigation', { name: '台账分区' })
      .getByRole('button', { name: '自动化指标', exact: true })
      .click();
    await manager.locator('.ep-book-select select').selectOption(doc.book_id);
    const paths = manager.getByRole('region', { name: '自动草稿核对' });
    await expect(paths).toContainText(no);
    await paths.getByRole('button', { name: '批准启用收入确认单' }).click();
    await paths.getByLabel('办理理由').fill('本账套独立复核一致');
    await paths.getByRole('button', { name: '确认批准启用' }).click();
    await expect(paths).toContainText('已启用');
    await paths.scrollIntoViewIfNeeded();
    await manager.screenshot({ path: info.outputPath('enabled.png') });
    await page.reload();
    await page
      .getByRole('navigation', { name: '台账分区' })
      .getByRole('button', { name: '自动化建议', exact: true })
      .click();
    await expect(controls).toContainText('已启用');
    const second = reference + '-2';
    await form.getByLabel('来源单号').fill(second);
    await form.getByLabel('单据分类与字段补全').fill('合成收入确认 服务验收 ' + second);
    await form.getByLabel('单据类型').selectOption('income_confirmation');
    await form.getByLabel('业务日期').fill('2026-10-16');
    await form.getByLabel('对方户名').fill('测试复验户' + width);
    await form.getByLabel('不含税金额').fill('101.00');
    await form.getByLabel('税额').fill('0.00');
    await form.getByRole('button', { name: /核对单据（符合条件/ }).click();
    const auto = page.locator('.au-card').filter({ hasText: second });
    await auto.getByRole('button', { name: /打开单据 / }).click({ timeout: 8000 });
    await expect(detail).toContainText('测试复验户' + width);
    await expect(detail.getByRole('button', { name: '提交复核' })).toBeVisible();
    await paths.getByRole('button', { name: '停用收入确认单' }).click();
    await paths.getByLabel('办理理由').fill('本轮试用结束');
    await paths.getByRole('button', { name: '确认停用' }).click();
    await expect(paths).toContainText('已停用');
    await manager.close();
  });
}
