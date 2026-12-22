import { expect, test } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';

for (const width of [1366, 390]) {
  test('T58 出纳开始办理即采样，不上传原文，切换来源单独记录 ' + width, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 844 });
    await pinPersona(page, 'desk-cash');
    await page.goto('/');
    await page.getByRole('button', { name: '导入资料', exact: true }).click({ timeout: 20000 });
    const area = page.getByRole('region', { name: '资料导入中心' });
    const scope = area.getByLabel('办理账套');
    await scope.selectOption({ label: '2026-10 · 宁波澄光精密科技有限公司' });
    const book = await scope.inputValue();
    const capture = (source: string) =>
      page.waitForResponse(
        (r) =>
          r.url().endsWith('/efficiency/observations') &&
          r.request().method() === 'POST' &&
          r.request().postDataJSON().source === source,
      );
    await area.getByRole('button', { name: /银行网银/ }).click();
    const first = capture('bank');
    await area.getByRole('button', { name: '按单位模板导入' }).click();
    const started = await first;
    expect(started.status()).toBe(200);
    expect(started.request().postDataJSON()).toMatchObject({ book_id: book, sequence: 0 });
    await area.getByLabel('资料类别').selectOption('bank_statement');
    const secret = '不应进入工时内容';
    const flush = capture('bank');
    await area.getByLabel('粘贴 CSV 数据').fill(secret);
    await area.getByRole('button', { name: /泛微 OA/ }).click();
    const last = await flush;
    expect(last.status()).toBe(200);
    expect(last.request().postData()).not.toContain(secret);
    const oa = capture('oa');
    await area.getByLabel('资料类别').selectOption({ label: '审批结果' });
    expect((await oa).status()).toBe(200);
    await expect(area.getByText(/待提供样表，审批单不能作为实付依据/)).toBeVisible();
    await area.getByText('补记线下时间', { exact: true }).click();
    await area.getByLabel('分钟', { exact: true }).fill('3');
    await area.getByLabel('补记依据', { exact: true }).fill('合成补件登记簿');
    const supplement = page.waitForResponse(
      (r) =>
        r.url().endsWith('/efficiency/observations') &&
        r.request().method() === 'POST' &&
        r.request().postDataJSON().offline_minutes === 3,
    );
    await area.getByRole('button', { name: '保存补记' }).click();
    const response = await supplement;
    expect(response.status()).toBe(200);
    expect(response.request().postDataJSON()).toMatchObject({ book_id: book, offline_minutes: 3 });
    await expect(area.getByText('线下时间已补记')).toBeVisible();
    await page.screenshot({ path: info.outputPath('t58-' + width + '.png'), fullPage: true });
  });
}
