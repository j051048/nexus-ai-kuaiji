import { expect, test } from '@playwright/test';
import { checked } from './formal-fixtures';
import { openTax, taxFullFixture } from './n04-tax-fixtures';

const DEPS = [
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

for (const viewport of [
  { width: 1280, height: 1000 },
  { width: 390, height: 844 },
]) {
  test(`FSC13 closing authority blocks unconfirmed and records external evidence ${viewport.width}`, async ({
    page,
    request,
  }) => {
    test.setTimeout(120_000);
    const f = await taxFullFixture(request);
    await page.setViewportSize(viewport);
    await openTax(page, f);

    const panel = page.locator('section[aria-label="结转权威与外部证据"]');
    await panel.scrollIntoViewIfNeeded();
    await expect(panel.getByRole('heading', { name: '结转权威与外部证据' })).toBeVisible();
    await expect(panel).toContainText('未确认', { timeout: 25_000 });

    await expect(panel.getByLabel('外部编号')).toBeDisabled();
    await expect(panel.getByRole('button', { name: '登记外部证据' })).toBeDisabled();
    const blocked = await request.post('/api/periodic/closing/evidence', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        source_system: 'tplus',
        source_object: 'closing_voucher',
        source_id: 'CLOSE-UI-1',
        source_version: '1',
        amount: '100.00',
        reason: '核对客户回执',
      },
    });
    expect(blocked.status()).toBe(409);
    expect(await blocked.text()).toContain('试点配置中的结转权威模式尚未确认');
    await expect(panel.getByLabel('详情 JSON')).toHaveValue('');
    const pilot = page.getByLabel('试点边界与客户资料', { exact: true });
    await pilot.locator('summary').click();
    await pilot.getByLabel('业务权威边界').selectOption('tplus_voucher');
    await expect(pilot.getByLabel('T+ 产品版本')).toBeVisible();
    await expect(pilot.getByLabel('凭证模板文件')).toBeVisible();
    await pilot.getByLabel('业务权威边界').selectOption('internal');
    await pilot.locator('summary').click();

    await checked(
      await request.post(`/api/tax/pilot/companies/${f.company.id}/draft`, {
        headers: f.headers,
        data: {
          expected_version: 0,
          config: {
            authority_mode: 'internal',
            source_of_truth: '客户确认的月度资料',
            notes: 'FSC13 浏览器',
          },
          dependencies: DEPS.map((code) => ({
            code,
            status: 'not_applicable',
            evidence_ref: 'FSC13 合成浏览器资料',
          })),
        },
      }),
      201,
    );
    await checked(
      await request.post(`/api/tax/pilot/companies/${f.company.id}/confirm`, {
        headers: f.headers,
        data: { expected_version: 1 },
      }),
      200,
    );

    await panel.getByRole('button', { name: '刷新' }).click();
    await expect(panel).toContainText('内部账簿');
    await panel.getByLabel('外部编号').fill('CLOSE-UI-1');
    await panel.getByLabel('金额（元）').fill('100.00');
    await panel.getByRole('button', { name: '登记外部证据' }).click();
    await expect(panel).toContainText('仅核对（内部权威）');
    await expect(panel.getByLabel('金额（元）')).toHaveValue('');
    await expect(panel.getByRole('table')).toContainText('CLOSE-UI-1');
    await panel.scrollIntoViewIfNeeded();
    const metrics = await panel.evaluate((el) => ({
      width: el.getBoundingClientRect().width,
      parentWidth: el.parentElement!.getBoundingClientRect().width,
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
      thead: getComputedStyle(el.querySelector('thead')!).display,
    }));
    expect(metrics.width).toBeLessThanOrEqual(metrics.parentWidth + 1);
    expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.clientWidth + 1);
    if (viewport.width < 640) expect(metrics.thead).toBe('none');
    await page.screenshot({
      path: `tmp_test/fsc13-closing-${viewport.width}.png`,
      fullPage: false,
    });

    const summary = await checked(
      await request.get(`/api/periodic/closing/summary?book_id=${f.book.id}`, {
        headers: f.headers,
      }),
      200,
    );
    expect(summary.authority.mode).toBe('internal');
    expect(summary.evidence).toHaveLength(1);
    expect(summary.double_count_blocked).toBe(false);
  });
}
