import { test, expect } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { checked } from './formal-fixtures';

for (const width of [1366, 390]) {
  test('五岗人效跨单位去重和实测工时 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: 844 });
    await pinPersona(page, 'accountant');
    const period = width === 390 ? '2029-07' : '2029-06';
    const auth = async (user: string) => ({
      Authorization:
        'Bearer ' + (await checked(await request.get('/api/session?persona=' + user), 200)).token,
    });
    const headers = await auth('accountant');
    const reviewer = await auth('reviewer');
    const target: string[] = [];
    for (const amount of [8, 4]) {
      const name = '五岗实测' + crypto.randomUUID().slice(0, 8);
      const company = await checked(
        await request.post('/api/companies', { headers, data: { name, tax_id: '' } }),
      );
      target.push(company.id);
      const book = await checked(
        await request.post('/api/books', {
          headers,
          data: { company_id: company.id, name, period },
        }),
      );
      const path = '/api/books/' + book.id;
      await checked(
        await request.put(path + '/members/local-reviewer', { headers, data: { role: 'viewer' } }),
        200,
      );
      await checked(
        await request.put(path + '/duty-roles/local-reviewer', {
          headers,
          data: { role: 'review_supervisor', reason: '合成五岗分工' },
        }),
        200,
      );
      const data = {
        book_id: book.id,
        stream: crypto.randomUUID().replace(/-/g, ''),
        source: 'voucher',
        activity: 'review',
        complexity: 'standard',
        basis: '模拟线下复核登记依据',
        offline_minutes: amount,
      };
      for (let attempt = 0; attempt < 2; attempt++) {
        await checked(
          await request.post('/api/efficiency/observations', { headers: reviewer, data }),
          200,
        );
      }
    }
    expect(
      (
        await request.get('/api/efficiency/workload?period=' + period, { headers: reviewer })
      ).status(),
    ).toBe(403);
    await page.goto('/workspace/insights?period=' + period);
    const main = page.locator('main[aria-label="数据看板"]');
    const response = page.waitForResponse(
      (res) => res.url().includes('/api/efficiency/workload?period=' + period) && res.ok(),
    );
    await main.getByText('五岗工作量、自动化效率与人工成本', { exact: true }).click();
    const data = await (await response).json();
    expect(data.role_measurement.total.operators).toBe(1);
    expect(JSON.stringify(data)).not.toContain('模拟线下复核登记依据');
    const area = main.getByRole('region', { name: '五岗工作量' });
    await area.getByRole('button', { name: '查看五岗人效' }).click();
    const dialog = page.getByRole('dialog', { name: '五岗人效' });
    await expect(dialog).toContainText('1 人有工时记录');
    for (const name of ['核算会计', '税务会计', '出纳', '财务主管', '档案员']) {
      await expect(dialog.getByRole('region', { name })).toBeVisible();
    }
    await expect(dialog).toContainText('暂不计算节省工时');
    const supervisor = dialog.getByRole('region', { name: '财务主管' });
    await expect(supervisor).toContainText('12 分钟');
    await expect(dialog.getByRole('region', { name: '档案员' })).toContainText('未采集工时');
    expect(await dialog.evaluate((e) => e.scrollWidth <= e.clientWidth + 1)).toBe(true);
    const report = dialog.locator('.role-eff-report');
    const coverage = report.locator(':scope > p').first();
    expect(
      await coverage.evaluate(
        (el) => el.clientHeight <= Math.ceil(parseFloat(getComputedStyle(el).lineHeight)),
      ),
    ).toBe(true);
    expect(
      await report.evaluate((e) => parseFloat(getComputedStyle(e).paddingLeft)),
    ).toBeGreaterThanOrEqual(12);
    expect(
      await supervisor
        .locator('dd')
        .first()
        .evaluate((e) => parseFloat(getComputedStyle(e).fontSize)),
    ).toBeGreaterThanOrEqual(13);
    if (width > 1000)
      expect(await report.evaluate((e) => e.clientWidth)).toBeGreaterThanOrEqual(800);
    await page.screenshot({ path: 'tmp_test/soe-p2-eff/roles-' + width + '.png' });
    await dialog.getByLabel('统计单位').selectOption(target[0]);
    await expect(supervisor).toContainText('8 分钟');
    await dialog.getByRole('button', { name: '关闭弹窗' }).click();
    await expect(dialog).not.toBeVisible();
    await main.getByRole('button', { name: '集团汇报', exact: true }).click();
    const briefing = main.getByLabel('集团汇报数据');
    await briefing.getByRole('button', { name: '查看五岗人效' }).click();
    await expect(supervisor).toContainText('12 分钟');
    await dialog.getByRole('button', { name: '关闭弹窗' }).click();
    await main.getByRole('button', { name: '全屏展示', exact: true }).click();
    await expect(main.getByLabel('全屏展示控制')).toBeVisible();
    await expect(briefing.getByRole('button', { name: '查看五岗人效' })).toHaveCount(0);
  });
}
