import { expect, test } from '@playwright/test';
import { choosePersona } from './ui-navigation';

test('事务所驾驶舱、客户开通与客户极简门户可用', async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto('/workspace/firm', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: '各单位工作安排', exact: true })).toBeVisible({
    timeout: 60_000,
  });
  await expect(page.getByLabel('全所运营概览')).toBeVisible();

  await page.goto('/workspace/onboarding', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: '客户标准化开通', exact: true })).toBeVisible({
    timeout: 60_000,
  });
  await expect(page.getByLabel('目标企业')).toBeVisible({ timeout: 30_000 });

  await page.goto('/workspace/inbox', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: '待处理与人员分工', exact: true })).toBeVisible({
    timeout: 60_000,
  });

  await page.goto('/workspace/observability', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: '运行可观测性', exact: true })).toBeVisible({
    timeout: 60_000,
  });

  await page.goto('/workspace/ingestion', { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: '集成与数据接入中心', exact: true })).toBeVisible({
    timeout: 60_000,
  });

  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'employee');
  const portal = page.getByRole('navigation', { name: '子公司财税服务', exact: true });
  await expect(portal).toBeVisible({ timeout: 60_000 });
  const tabLabels = await portal.getByRole('button').allTextContents();
  expect(tabLabels.map((value) => value.trim())).toEqual([
    '我的进度',
    '我要报销',
    '资料清单',
    '消息通知',
  ]);
  await portal.getByRole('button', { name: '消息通知', exact: true }).click();
  await expect(page.getByRole('heading', { name: '消息与补件提醒', exact: true })).toBeVisible();
  await expect(page.getByRole('navigation', { name: '主导航' })).toHaveCount(0);
});
