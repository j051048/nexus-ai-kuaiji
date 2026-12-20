import { expect, test } from '@playwright/test';

for (const width of [1366, 390]) {
  test(
    'T31 ' + width + ' 企业开通按月开账、分工、调整资料来源和暂停恢复',
    async ({ page, request }) => {
      test.setTimeout(90_000);
      await page.setViewportSize({ width, height: width > 500 ? 800 : 844 });
      const login = await request.get('/api/session?persona=accountant');
      expect(login.ok()).toBeTruthy();
      const headers = { Authorization: 'Bearer ' + (await login.json()).token };
      const name = '开通测试 ' + crypto.randomUUID().slice(0, 8);
      const company = await request.post('/api/companies', { headers, data: { name } });
      expect(company.status()).toBe(201);
      const { id } = await company.json();
      async function addBook(period: string, title: string) {
        const response = await request.post('/api/books', {
          headers,
          data: { name: title, company_id: id, period },
        });
        expect(response.status()).toBe(201);
        return (await response.json()).id as string;
      }
      const oldId = await addBook('2027-01', name + ' 次年');
      await addBook('2026-11', name + ' 甲');
      const second = await addBook('2026-11', name + ' 乙');
      await page.goto('/admin/organizations/' + id);
      const overview = page.getByRole('tab', { name: '概览', exact: true });
      const check = page.locator('section.onboarding-panel');
      const month = page.getByLabel('开通检查月份');
      await month.fill('2026-12');
      const popup = page.getByRole('dialog');
      await expect(check.getByText(/请先完成配置/)).toBeVisible();
      await expect(check.getByText(/可选设置/)).toBeVisible();
      await check.getByRole('button', { name: '去开账' }).click();
      await expect(popup.locator('#book-company')).toHaveValue(id);
      await expect(popup.locator('#book-company')).toBeDisabled();
      await expect(popup.locator('#book-period')).toHaveValue('2026-12');
      await expect(popup.locator('#book-period')).toBeDisabled();
      await popup.locator('#book-name').fill(name + ' 本期');
      await popup.getByRole('button', { name: '创建账套' }).click();
      const selector = page.getByLabel('分工账套');
      await expect(selector.locator('option:checked')).toContainText('本期');
      await expect(selector.locator('option')).toHaveCount(2);
      await overview.click();
      await expect(month).toHaveValue('2026-12');
      await check.getByRole('button', { name: '修改资料来源' }).click();
      const source = popup.getByRole('combobox', { name: '资料来源', exact: true });
      await expect(source).toHaveValue('internal');
      await source.selectOption('file');
      await expect(source).toHaveValue('file');
      const save = popup.getByRole('button', { name: '保存设置' });
      await popup.getByLabel('调整原因').fill('太短');
      await expect(save).toBeDisabled();
      await popup.getByLabel('调整原因').fill('使用原系统导出的业务资料');
      await save.click();
      await expect(popup).toHaveCount(0);
      await expect(check).toContainText('文件导入');
      await expect(check).toContainText('首单待验证');
      await expect(check).not.toContainText('开通资料提交人员');
      await expect(check.getByRole('table')).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width + 1,
      );
      await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
      await page.screenshot({ path: 'tmp_test/t31-' + width + '.png', fullPage: true });
      await month.fill('2026-11');
      await expect(check.getByRole('button', { name: /处理「开通测试 .+」分工/ })).toBeVisible();
      await check.getByRole('button', { name: '去分工' }).click();
      await expect(selector).toHaveValue('');
      await expect(selector.locator('option')).toHaveCount(3);
      await expect(selector.locator('option[value="' + oldId + '"]')).toHaveCount(0);
      await expect(page.getByRole('button', { name: '分配成员' })).toBeDisabled();
      await selector.selectOption(second);
      await expect(selector).toHaveValue(second);
      await overview.click();
      await expect(month).toHaveValue('2026-11');
      await check.getByRole('button', { name: '去分工' }).click();
      await expect(selector).toHaveValue(second);
      await page.reload();
      await expect(selector).toHaveValue(second);
      await expect(page).toHaveURL(new RegExp('book_id=' + second));
      await page.goto('/admin/organizations/' + id + '?tab=books&period=2026-11&book_id=' + oldId);
      await expect(selector).toHaveValue('');
      await expect(page.getByRole('button', { name: '分配成员' })).toBeDisabled();
      await page.goto('/admin/organizations/' + id + '?tab=books&period=2026-11&book_id=' + second);
      await expect(selector).toHaveValue(second);
      await overview.click();
      for (const action of ['暂停服务', '恢复服务']) {
        await page.getByRole('button', { name: action, exact: true }).click();
        await popup.getByLabel('操作原因').fill('开通验收暂停服务再恢复');
        await popup.getByRole('checkbox').check();
        await popup
          .getByRole('button', {
            name: action === '暂停服务' ? '暂停企业服务' : '恢复企业服务',
            exact: true,
          })
          .click();
        await expect(popup).toHaveCount(0);
        if (action === '暂停服务') {
          await expect(check).toContainText('企业已暂停或归档');
          await expect(check.getByRole('button', { name: '去分工' })).toHaveCount(0);
          await expect(check.getByRole('button', { name: '修改资料来源' })).toHaveCount(0);
          await expect(
            page.getByRole('button', { name: '进入工作台', exact: true }),
          ).toBeDisabled();
        } else {
          await expect(check.getByRole('button', { name: '去分工' })).toBeEnabled();
          await expect(check).toContainText('文件导入');
          await expect(month).toHaveValue('2026-11');
        }
      }
    },
  );
}
