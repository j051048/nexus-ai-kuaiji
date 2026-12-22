import { test, expect } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { seedBookId, SEED_BOOK } from './seed-book';

for (const width of [1366, 390]) {
  test(width + ' 合同清单必须先修错再登记', async ({ page, request, browser }, info) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const id = await seedBookId(request);
    await pinPersona(page, 'accountant');
    await page.goto('/');
    await page.getByRole('button', { name: '导入资料', exact: true }).click({ timeout: 20000 });
    const panel = page.getByRole('region', { name: '资料导入中心' });
    await panel.getByLabel('办理账套').selectOption(id);
    await panel.getByRole('button', { name: 'T+ 核对回执' }).click();
    await expect(panel.getByRole('button', { name: '回执登记', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    await panel.getByRole('button', { name: /出管与已付清单/ }).click();
    await panel.getByLabel('资料类别').selectOption('chuguan_contract');
    const csv =
      '合同编号,客户名称,合同名称,签订日期,开始日期,结束日期,合同金额,合同状态\nHT-' +
      width +
      ',张三,车辆合同,2026-10-01,2026-10-01,2026-12-31,800.00,有效';
    const preview = panel.getByRole('button', { name: '一键检查', exact: true });
    const submit = panel.getByRole('button', { name: '确认登记' });
    await panel.getByLabel('粘贴 CSV 数据').fill(csv.replace('800.00', '错'));
    await preview.click();
    await expect(submit).toBeDisabled();
    await panel.getByLabel('粘贴 CSV 数据').fill(csv);
    await preview.click();
    await expect(submit).toBeEnabled();
    await page.screenshot({ path: info.outputPath('contract.png'), fullPage: true });
    await submit.click();
    await expect(panel.getByText(/已登记 1 行/)).toBeVisible();
    await panel.getByLabel('资料类别').selectOption('chuguan_receivable');
    await panel
      .getByLabel('粘贴 CSV 数据')
      .fill(
        '应收单号,合同编号,客户名称,应收日期,到期日期,应收金额,收款状态\nYS-' +
          width +
          ',HT-' +
          width +
          ',张三,2026-10-15,2026-10-31,800.00,未收',
      );
    await preview.click();
    await submit.click();
    await expect(panel.getByText(/已登记 1 行/)).toBeVisible();
    await expect(panel.getByText(/应收已登记，请交核算会计核对收入。/)).toBeVisible();
    await expect(panel.getByRole('button', { name: '核对应收来源' })).toHaveCount(0);
    const registrar = await browser.newPage({
      baseURL: new URL(page.url()).origin,
      viewport: page.viewportSize()!,
    });
    try {
      await pinPersona(registrar, 'desk-registrar');
      await registrar.goto('/workspace/workbench?desk=import&book=' + id);
      const work = registrar.getByRole('region', { name: '资料导入中心' });
      await expect(work.getByLabel('办理账套')).toHaveValue(id);
      await work.getByRole('button', { name: /出管与已付清单/ }).click();
      await work.getByLabel('资料类别').selectOption('chuguan_receivable');
      await work.getByRole('button', { name: '核对应收来源' }).click();
      const source = work.getByRole('group', { name: '应收 YS-' + width });
      await expect(source.getByText(/800.00/)).toBeVisible();
      await source.getByRole('button', { name: '生成待核草稿' }).click();
      await source.getByRole('button', { name: '打开收入确认单' }).click();
      await expect(
        registrar.getByText('应收 YS-' + width + ' · 合同 HT-' + width, { exact: true }).first(),
      ).toBeVisible();
      await registrar.screenshot({ path: info.outputPath('income.png'), fullPage: true });
      expect(
        await registrar.evaluate(() => document.documentElement.scrollWidth),
      ).toBeLessThanOrEqual(width);
    } finally {
      await registrar.context().close();
    }
  });

  test(
    width + ' 出纳放入回单 → 异常复检 → 核算接收 → 核销台',
    async ({ page, request, browser }, info) => {
      const viewport = { width, height: width === 390 ? 844 : 768 };
      await page.setViewportSize(viewport);
      const id = await seedBookId(request);
      const receipt = 'HX-' + width;
      const content =
        '回单编号,交易日期,回单类型,付款人名称,付款人账号,收款人名称,收款人账号,金额,用途,摘要,关联合同号\n' +
        receipt +
        ',2026-10-15,收款,合成客户甲,622200001111,' +
        SEED_BOOK.name +
        ',622200009999,14400.00,规费,十月规费,HT-01';
      await pinPersona(page, 'desk-cash');
      await page.goto('/');
      await page.getByRole('button', { name: '导入资料', exact: true }).click({ timeout: 20000 });
      const panel = page.getByRole('region', { name: '资料导入中心' });
      await expect(panel.getByLabel('办理账套')).toHaveValue(id);
      await panel.getByLabel('本方账号').fill('622200009999');
      await panel.getByLabel('粘贴表格').fill(content.replace('10-15', '11-15'));
      await panel.getByRole('button', { name: '一键检查', exact: true }).click();
      await panel.getByText('查看 1 笔问题').click();
      await expect(panel.getByText(/交易日期.*期间/)).toBeVisible();
      await expect(panel.getByRole('button', { name: '确认并交接' })).toBeDisabled();
      await panel.getByLabel('选择银行文件').setInputFiles({
        name: receipt + '.csv',
        mimeType: 'text/csv',
        buffer: Buffer.from(content),
      });
      await expect(panel.getByLabel('粘贴表格')).toHaveValue(content);
      await panel.getByRole('button', { name: '一键检查', exact: true }).click();
      await expect(panel.getByText(/14,400.00/).first()).toBeVisible();
      await page.screenshot({ path: info.outputPath('preview.png'), fullPage: true });
      await panel.getByRole('button', { name: '确认并交接' }).click();
      await expect(panel.getByText(/已交接，待核算/)).toBeVisible();
      await page.reload();
      await page.getByRole('button', { name: '导入资料', exact: true }).click({ timeout: 20000 });
      await expect(panel.getByText(receipt + '.csv', { exact: true })).toBeVisible();
      await expect(panel.getByRole('heading', { name: '我的任务 · 0 待我登记' })).toBeVisible();
      await expect(panel.getByText(/等待其他岗位登记/)).toBeVisible();
      await expect(panel.getByRole('button', { name: '确认登记' })).toHaveCount(0);
      const author = await browser.newPage({ baseURL: new URL(page.url()).origin, viewport });
      try {
        await pinPersona(author, 'desk-registrar');
        await author.goto('/');
        await author
          .getByRole('button', { name: '导入资料', exact: true })
          .click({ timeout: 20000 });
        const work = author.getByRole('region', { name: '资料导入中心' });
        // The registrar may also manage other entities. Never rely on a default book.
        await work.getByLabel('办理账套').selectOption(id);
        await expect(work.getByLabel('办理账套')).toHaveValue(id);
        await work.getByText(receipt + '.csv', { exact: true }).click();
        await expect(work.getByText(/14,400.00/).first()).toBeVisible();
        await work.getByRole('button', { name: '确认登记' }).click();
        await expect(work.getByText(/已登记，尚未核销/)).toBeVisible();
        const review = work.getByRole('status', { name: '本批自动核对' });
        await expect(review).toContainText('核对完成', { timeout: 15000 });
        await expect(review).toContainText('未自动核销');
        await expect(work.getByText('继续上传')).toBeInViewport();
        await expect(work.getByText(receipt + '.csv', { exact: true }).locator('..')).toContainText(
          '已登记',
        );
        expect(
          await author.evaluate(() => document.documentElement.scrollWidth),
        ).toBeLessThanOrEqual(width);
        await author.screenshot({ path: info.outputPath('handoff.png'), fullPage: true });
        await work.getByRole('button', { name: '去核销收款' }).first().click();
        await expect(
          author.locator('.writeoff-workbench').getByText(receipt, { exact: false }).first(),
        ).toBeVisible({ timeout: 10000 });
      } finally {
        await author.close();
      }
    },
  );
}
