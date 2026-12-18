import { expect, test } from '@playwright/test';
import { checked, formalFixture } from './formal-fixtures';
import { choosePersona, openAccounting } from './ui-navigation';

for (const width of [1366, 390]) {
  test('独立人员核准正式账套 ' + width, async ({ page, request }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const { headers, tag, book, accounts } = await formalFixture(request, true, '核定测试');
    await checked(
      await request.post('/api/opening/mappings', {
        headers,
        data: {
          book_id: book.id,
          book_account_code: '1002',
          account_id: accounts[0].id,
          account_version: 1,
          reason: '对应本期银行',
        },
      }),
    );
    await checked(
      await request.post('/api/opening/foundation/' + book.id + '/draft', {
        headers,
        data: {
          source: 'local',
          words: { 记: '记', 收: '收', 付: '付', 转: '转' },
          expected_version: 0,
          reason: '经办发起启用',
        },
      }),
    );
    await page.goto('/');
    await choosePersona(page, 'reviewer');
    await openAccounting(page);
    await page.getByLabel('搜索企业名称').fill(tag);
    await page.getByRole('listitem').filter({ hasText: tag }).click();
    await page.getByRole('button', { name: '会计科目与辅助核算', exact: true }).click();
    await page.getByRole('button', { name: '凭证字与账套启用', exact: true }).click();
    await page.getByLabel('启用说明').fill('已核对科目及期初');
    await page.getByRole('button', { name: '核准启用', exact: true }).click();
    await expect(page.locator('.fd-state')).toHaveText('已启用');
    const current = await checked(
      await request.get('/api/opening/foundation/' + book.id, { headers }),
      200,
    );
    expect(current.status).toBe('active');
    expect(current.history[0].approved_by).toBe('local-reviewer');
  });
  test('基础设置：正式科目、辅助、映射和待核准启用 ' + width, async ({ page, request }) => {
    test.setTimeout(75000);
    await page.setViewportSize({ width, height: width === 390 ? 844 : 768 });
    const { token } = await (await request.get('/api/session?persona=accountant')).json();
    const name = '档案联查' + width;
    const res = await request.post('/api/books', {
      headers: { Authorization: 'Bearer ' + token },
      data: { name, period: '2026-10' },
    });
    expect(res.status()).toBe(201);
    await page.goto('/');
    await openAccounting(page);
    await page.getByLabel('搜索企业名称').fill(name);
    await page.getByRole('listitem').filter({ hasText: name }).click();
    const button = (name: string) => page.getByRole('button', { name, exact: true });
    const input = (name: string) => page.getByLabel(name, { exact: true });
    await button('会计科目与辅助核算').click();
    page.setDefaultTimeout(9000);
    await button('凭证字与账套启用').click();
    await input('科目编码级长').fill('4-3-2');
    await input('启用说明').fill('采用三级编码');
    await button('保存启用申请').click();
    await expect(page.getByText('待独立核准', { exact: true })).toBeVisible();
    await button('正式科目树').click();
    await button('新增一级').click();
    await input('正式科目编码').fill('1002');
    await input('正式科目名称').fill('银行存款');
    await input('维护说明').fill('银行科目设置');
    await button('保存正式科目').click();
    await button('1002 银行存款').click();
    await button('增加下级').click();
    await input('正式科目编码').fill('100201');
    await input('正式科目名称').fill('成都银行');
    await input('维护说明').fill('银行科目设置');
    await button('保存正式科目').click();
    await expect(page.getByText('本级应填写 3 位数字')).toBeVisible();
    await input('正式科目编码').fill('1002001');
    await button('保存正式科目').click();
    await button('1002001 成都银行').click();
    await input('查找正式科目').fill('cdyh');
    await expect(button('1002 银行存款')).toBeVisible();
    await expect(button('1002001 成都银行')).toBeVisible();
    await expect(button('1002001 成都银行')).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByText('关联草稿', { exact: true })).toBeVisible();
    await page.locator('.fd-layout').screenshot({ path: 'tmp_test/t123-tree-' + width + '.png' });
    await button('科目映射').click();
    await page.getByRole('combobox', { name: '制单科目', exact: true }).selectOption('1002');
    await page
      .getByRole('combobox', { name: '正式末级科目', exact: true })
      .selectOption({ label: '1002001 成都银行' });
    await input('维护说明').fill('银行对应关系');
    await button('保存映射').click();
    await expect(page.getByText('已对应', { exact: true }).first()).toBeVisible();
    await button('辅助核算档案').click();
    await page.getByRole('combobox', { name: '档案类别', exact: true }).selectOption('project');
    await input('档案编码').fill('P01');
    await input('档案名称').fill('一车队');
    await button('新增档案').click();
    await expect(page.getByText('一车队', { exact: true })).toBeVisible();
    await button('凭证字与账套启用').click();
    await page.getByRole('combobox', { name: '收字导出为', exact: true }).selectOption('记');
    await input('启用说明').fill('内部账套核对');
    await button('保存启用申请').click();
    await expect(page.getByText('待独立核准', { exact: true })).toBeVisible();
    await expect(button('核准启用')).toBeDisabled();
    await expect(page.getByText(/缺少.*核算政策/).first()).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await page.screenshot({ path: 'tmp_test/t123-setup-' + width + '.png', fullPage: true });
  });
}
