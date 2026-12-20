import { test, expect } from '@playwright/test';
import { openNavigation } from './ui-navigation';
import { pinPersona } from './n04-tax-fixtures';
import { seedBookId } from './seed-book';
for (const width of [1366, 390, 1440, 360, 768]) {
  test('正式导航与账套直达 ' + width, async ({ page, request }) => {
    await page.setViewportSize({
      width,
      height: width === 390 ? 844 : width === 360 ? 800 : width === 1440 ? 900 : 768,
    });
    test.setTimeout(75000);
    const book = await seedBookId(request);
    await pinPersona(page, 'accountant');
    await page.goto('/');
    await expect(page.getByRole('main', { name: '我的工作' })).toBeVisible();
    await openNavigation(page);
    const nav = page.getByRole('navigation', { name: '财务模块' });
    await expect(nav.getByRole('button')).toHaveCount(7);
    await nav.getByText('基础设置', { exact: true }).click();
    await page.getByLabel('基础设置菜单').getByText('会计科目', { exact: true }).click();
    if (!page.url().includes('/catalog'))
      await page.getByLabel('选择单位、账套和月份').selectOption(book);
    await expect(page).toHaveURL(/workspace\/catalog/);
    await expect(page).toHaveURL(new RegExp('book=' + book));
    await expect(page.getByLabel('核算设置栏目')).toBeVisible();
    const sections = page.getByLabel('核算设置栏目').getByRole('button');
    const rows = await sections.evaluateAll((links) =>
      links.map((node) => Math.round(node.getBoundingClientRect().top)),
    );
    expect(rows).toHaveLength(5);
    expect.soft(new Set(rows).size, '科目栏目在窄屏也只占一行').toBe(1);
    await expect.soft(page.locator('.agent-topbar-assistant small:visible')).toHaveCount(0);
    const tree = page.locator('.fd-tree');
    const heading = page.getByRole('heading', { name: '会计科目与辅助核算', exact: true });
    const reload = page.getByRole('button', { name: '读取最新配置' });
    await expect(heading).toBeVisible();
    await expect(reload).toBeVisible();
    const headingBox = (await heading.boundingBox())!;
    const reloadBox = (await reload.boundingBox())!;
    expect
      .soft(
        Math.abs(headingBox.y + headingBox.height / 2 - reloadBox.y - reloadBox.height / 2),
        '刷新操作与科目标题同行',
      )
      .toBeLessThan(4);
    await expect(tree.getByLabel('查找正式科目')).toBeVisible();
    await expect(tree.locator('.fd-list button').first()).toBeVisible();
    const usable = await tree
      .locator('.fd-list')
      .evaluate((el) =>
        Math.min(
          parseFloat(getComputedStyle(el).maxHeight),
          innerHeight - el.getBoundingClientRect().top,
        ),
      );
    expect
      .soft(usable, '首屏科目列表应有连续操作空间')
      .toBeGreaterThanOrEqual(width > 1000 ? 340 : 235);
    await expect
      .soft(page.locator('.selected-book-title:visible, .catalog-scope:visible'))
      .toHaveCount(0);
    await expect(page.locator('.book-focus-selector summary')).toHaveAttribute(
      'aria-description',
      /2026-10/,
    );
    if (width > 740) {
      await expect(page.getByLabel('选择单位、账套和月份')).toHaveValue(book);
      await expect(page.locator('.workspace-context-company:visible')).toHaveCount(0);
    } else {
      await expect(page.locator('.workspace-context-company')).toBeVisible();
      await expect(page.getByLabel('当前会计期间')).toBeVisible();
    }
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBeTruthy();
    await page.screenshot({ path: 'tmp_test/t19-tree-' + width + '.png' });
    await expect(page.locator('.catalog-book-label:visible')).toHaveCount(0);
    console.log('catalog first-screen width', width, 'available px', Math.floor(usable));
    await page.getByText('科目说明', { exact: true }).click();
    await expect(page.getByText(/制单科目用于填凭证/)).toBeVisible();
    await page.getByText('科目说明', { exact: true }).click();
    await expect(page.getByText(/制单科目用于填凭证/)).not.toBeVisible();
    const tools = page.locator('.voucher-tools');
    await expect(tools).not.toHaveAttribute('open');
    await tools.locator(':scope > summary').click();
    await expect(tools.getByRole('navigation', { name: '做账五步流水线' })).toBeVisible();
    await tools.locator(':scope > summary').click();
    await expect(tools).not.toHaveAttribute('open');
    await openNavigation(page);
    await page.getByLabel('基础设置菜单').getByText('辅助核算档案', { exact: true }).click();
    await expect(page).toHaveURL(/desk=aux/);
    await page.reload();
    await expect(page.getByLabel('核算设置栏目')).toBeVisible();
    await expect(page).toHaveURL(/desk=aux/);
    await openNavigation(page);
    await page
      .getByRole('navigation', { name: '常用功能' })
      .getByText('资料导入', { exact: true })
      .click();
    await expect(page.getByLabel('办理账套')).toHaveValue(book);
    await page.screenshot({ path: 'tmp_test/t19-import-' + width + '.png' });
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBeTruthy();
  });
  test('数据看板正式入口 ' + width, async ({ page }) => {
    await page.setViewportSize({
      width,
      height: width === 390 ? 844 : width === 360 ? 800 : width === 1440 ? 900 : 768,
    });
    await page.goto('/workspace/insights');
    await expect(page.getByRole('heading', { name: '数据看板', exact: true })).toBeVisible();
    // 演示账套的草稿在 2026-10；入口默认是当前月份（2026-12），先切到有草稿的期间。
    await page.getByLabel('选择会计期间').fill('2026-10');
    await expect(page.getByLabel('选择会计期间')).toHaveValue('2026-10');
    const main = page.locator('main[aria-label="数据看板"]');
    await expect(main.getByRole('button', { name: /未审核草稿/ })).toBeVisible();
    const tabs = page.getByRole('navigation', { name: '数据看板视图' });
    if (width <= 740) {
      await expect
        .soft(page.getByText('数据看板', { exact: true }).filter({ visible: true }))
        .toHaveCount(1);
      const positions = await tabs
        .getByRole('button')
        .evaluateAll((buttons) => buttons.map((b) => Math.round(b.getBoundingClientRect().top)));
      expect(positions).toHaveLength(6);
      expect
        .soft(
          await tabs.evaluate((el) => el.scrollWidth - el.clientWidth),
          '手机六个入口均可直接点击',
        )
        .toBeLessThanOrEqual(1);
      expect.soft(new Set(positions).size, '六个看板入口应在同一行').toBe(1);
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
      ).toBeTruthy();
    }
    await page.screenshot({ path: 'tmp_test/t19-board-' + width + '.png' });
    if (width <= 740) {
      const records = tabs.getByRole('button', { name: '结账记录' });
      await records.focus();
      await page.keyboard.press('Enter');
      await expect(records).toHaveAttribute('aria-current', 'page');
      await expect(records).toBeInViewport({ ratio: 0.95 });
      await tabs.getByRole('button', { name: '单位明细' }).click();
      await expect(main.getByLabel('选择账套', { exact: false }).first()).toBeInViewport({
        ratio: 0.95,
      });
      await tabs.getByRole('button', { name: '结账进度' }).click();
      await expect(main.getByRole('button', { name: /未审核草稿/ })).toBeVisible();
    }
    await main.getByRole('button', { name: /未审核草稿/ }).focus();
    await page.keyboard.press('Enter');
    await main.getByRole('button', { name: '核对草稿' }).first().click();
    await expect(page).toHaveURL(/filter=pending/);
    await expect(page.getByRole('tab', { name: /凭证草稿/ })).toBeVisible();
    await page.getByRole('tab', { name: '已记账凭证' }).click();
    await expect(page.getByLabel('已记账凭证查询')).toContainText(/当前条件下暂无|借方合计/);
    await page.screenshot({ path: 'tmp_test/t22-vouchers-' + width + '.png' });
    const strip = page.locator('.desk-strip');
    await expect(strip.locator('.account-identity-role')).toBeVisible();
    await expect(strip.locator('.workspace-context-role:visible')).toHaveCount(0);
    await expect(
      page.locator('.book-focus-selector:not([open]) .book-focus-current:visible'),
    ).toHaveCount(0);
    if (width > 1000) {
      const bookSelector = page.getByLabel('选择单位、账套和月份');
      await expect(bookSelector).toBeVisible();
      await expect(bookSelector.locator('option:checked')).toHaveText(/^2026-10/);
      await expect(bookSelector).toHaveAttribute('title', /^2026-10/);
      await expect(strip.locator('.workspace-context-company:visible')).toHaveCount(0);
      await expect(page.locator('.agent-topbar-assistant small:visible')).toHaveCount(0);
      await expect(strip.locator('.workspace-context-period:visible')).toHaveCount(0);
      expect(await strip.evaluate((e) => e.getBoundingClientRect().height)).toBeGreaterThan(20);
      expect(await strip.evaluate((e) => e.getBoundingClientRect().height)).toBeLessThan(55);
    } else {
      await expect(strip.locator('.workspace-context-company')).toBeVisible();
      await expect(strip.getByLabel('当前会计期间')).toBeVisible();
    }
    await expect(page.getByRole('button', { name: '生成记账建议', exact: true })).toHaveCount(0);
    expect(
      await page.locator('.vr-list').evaluate((el) => el.getBoundingClientRect().top + scrollY),
    ).toBeLessThan(width > 1000 ? 390 : 700);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBeTruthy();
    await expect(page.getByRole('button', { name: '返回数据看板' })).toBeVisible();
    await page.getByRole('button', { name: '返回数据看板' }).click();
    await expect(main.getByRole('button', { name: /未审核草稿/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(main.locator('tr.fb-selected')).toHaveCount(1);
    await main.getByRole('button', { name: '财务汇总', exact: true }).click();
    await expect(main.getByLabel('财务汇总清单')).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
    ).toBeTruthy();
  });
}
