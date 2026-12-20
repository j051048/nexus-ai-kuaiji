import { expect, test } from '@playwright/test';
import { openNavigation } from './ui-navigation';

for (const width of [1366, 390]) {
  test('更换单位后，岗位分工保留原账套，选择对象在授权区上方 ' + width, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/workspace/ledger');
    await openNavigation(page);
    const pick = page.getByLabel('选择单位、账套和月份');
    await expect(pick).toBeEnabled();
    await expect.poll(() => pick.locator('option').count()).toBeGreaterThan(2);
    const last = pick.locator('option').last();
    const target = (await last.getAttribute('value'))!;
    const unit = (await last.textContent())!;
    await pick.selectOption(target);
    if (width < 740) await openNavigation(page);
    await expect(pick).toHaveValue(target);
    await page
      .getByRole('navigation', { name: '财务模块' })
      .getByRole('button', { name: '系统管理', exact: true })
      .click();
    await page.getByRole('button', { name: '用户与权限', exact: true }).click();
    const reads: string[] = [];
    page.on('request', (r) => {
      const path = new URL(r.url()).pathname;
      if (path.startsWith('/api/books/') && path.endsWith('/duty-roles')) reads.push(path);
    });
    const dialog = page.getByRole('dialog', { name: '成员与账套授权' });
    await dialog.getByRole('tab', { name: '账套分工' }).click();
    const scoped = dialog.locator('#access-book');
    await expect(scoped).toHaveValue(target);
    await expect(scoped.locator('option:checked')).toContainText(unit);
    const panel = dialog.getByLabel('岗位职责与权限矩阵');
    await expect(panel).toBeVisible();
    expect(reads.length).toBeGreaterThan(0);
    expect(reads.every((p) => p.includes('/books/' + target + '/'))).toBe(true);
    expect((await scoped.boundingBox())!.y).toBeLessThan((await panel.boundingBox())!.y);
    await page.screenshot({ path: info.outputPath('selected.png') });
    await dialog.getByRole('tab', { name: '账套分工' }).click();
    await expect(panel).toBeVisible();
    // A change event for the current value must not discard an already loaded grant.
    await scoped.selectOption(target);
    await expect.soft(panel).toBeVisible();
    await dialog.getByRole('tab', { name: '客户企业成员', exact: true }).click();
    const company = dialog.locator('#access-company');
    await expect(company).not.toHaveValue('');
    const selectedCompany = await company.inputValue();
    const grant = dialog.locator('form.grant-form');
    await expect(grant).toBeVisible();
    await company.selectOption(selectedCompany);
    await expect.soft(grant).toBeVisible();
    await dialog.getByRole('tab', { name: '账套分工' }).click();
    await expect.soft(scoped).toHaveValue(target);
    await scoped.selectOption('');
    await expect(panel).toHaveCount(0);
    await expect(dialog.getByText('请选择分工账套', { exact: true })).toBeAttached();
    const memberPath = '**/api/books/' + target + '/members';
    await page.route(memberPath, (r) =>
      r.fulfill({ status: 503, json: { detail: '账套权限读取失败' } }),
    );
    await scoped.selectOption(target);
    await expect(dialog.getByRole('alert')).toBeVisible();
    await expect(panel).toHaveCount(0);
    await expect(dialog.getByRole('button', { name: '分配账套', exact: true })).toHaveCount(0);
    await expect(dialog.getByText('还没有为此账套分配具体成员')).toHaveCount(0);
    const retry = dialog.getByRole('button', { name: '重新核对授权范围' });
    await expect(retry).toBeVisible();
    await page.unroute(memberPath);
    await retry.click();
    await expect(scoped).toHaveValue(target);
    await expect(panel).toBeVisible();
    // A 403 invalidates the session scope and dismisses the whole authorization UI.
    await scoped.selectOption('');
    await page.route(memberPath, (r) =>
      r.fulfill({ status: 403, json: { detail: '账套权限已撤销' } }),
    );
    await scoped.selectOption(target);
    await expect(page.getByText('权限不足或授权已变更，请确认权限后刷新。').first()).toBeVisible();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByLabel('岗位职责与权限矩阵')).toHaveCount(0);
  });
}
