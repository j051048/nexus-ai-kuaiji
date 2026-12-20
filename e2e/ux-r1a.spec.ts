import { expect, test } from '@playwright/test';
import { choosePersona } from './ui-navigation';

test.setTimeout(90_000);

test('R1A 导航唯一高亮、菜单目标与能力过滤', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  const nav = page.getByRole('navigation', { name: '主导航' });
  const primary = nav.locator(':scope > button');
  expect(await primary.count()).toBeLessThanOrEqual(6);
  await nav
    .locator('summary')
    .filter({ hasText: /^总账与凭证快捷入口/ })
    .click();
  const review = nav.getByRole('button', { name: '批量复核', exact: true });
  await expect(review).toBeVisible();
  await review.click();
  await expect(page).toHaveURL(/\/workspace\/review/);
  await expect(page.getByRole('heading', { name: '集中复核，把时间留给判断。' })).toBeVisible({
    timeout: 30_000,
  });
  await expect(nav.locator('[aria-current="page"]')).toHaveCount(1);

  await page.goto('/workspace/cases', { waitUntil: 'domcontentloaded' });
  await expect(nav.locator('[aria-current="page"]')).toHaveCount(1);
  await expect(nav.locator('[aria-current="page"]')).toHaveAccessibleName('高风险与补件');
});

test('R1A 负责人根入口落到我的工作，显式深链接不被吞掉', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  // 根入口默认落点：专业岗位按 OPT09/10 设计进入匹配视角的我的工作。
  await expect(page).toHaveURL(/\/workspace\/workbench/);
  await expect(page.getByRole('main', { name: '我的工作' })).toBeVisible();
  // 本地 accountant 验证身份为共享中心负责人，默认岗位视角是财务主管工作台。
  await expect(page.getByRole('heading', { name: '财务主管工作台', level: 1 })).toBeVisible({
    timeout: 30_000,
  });

  // 显式深链接直达全所概览：即便默认落点是工作台，也不吞掉用户要求的具体视图。
  await page.goto('/workspace/firm', { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(/\/workspace\/firm/);
  await expect(page.getByRole('heading', { name: '各单位工作安排' })).toBeVisible({
    timeout: 30_000,
  });

  await page.goto('/workspace/home', { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(/\/workspace\/home/);
  await expect(page.getByRole('heading', { name: '集团共享中心总览' })).toBeVisible({
    timeout: 30_000,
  });

  await page.goto('/workspace/cases', { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(/\/workspace\/cases/);
  await expect(page.getByRole('heading', { name: '异常与补件' })).toBeVisible({
    timeout: 30_000,
  });
});

test('R1A 客户角色默认首页和主导航不出现会计入口', async ({ page }) => {
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'employee');
  await expect(page.locator('.client-portal')).toBeVisible();
  await expect(page.getByRole('navigation', { name: '子公司财税服务' })).toBeVisible();
  await expect(page.getByRole('button', { name: '我要报销', exact: true })).toBeVisible();
  await expect(page.getByRole('navigation', { name: '主导航' })).toHaveCount(0);
});
