import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { checked, formalFixture } from './formal-books-fixtures';
import { choosePersona } from './ui-navigation';

test.setTimeout(240_000);
const output = 'tmp_test/d4-voucher-archive';

/** Freeze a real monthly delivery package through the local production endpoints. */
async function frozenPackageFixture(request: APIRequestContext) {
  const f = await formalFixture(request, true);
  await checked(
    await request.put(`/api/books/${f.book.id}/service-plan`, {
      headers: f.headers,
      data: {
        expected_version: 0,
        lead_user_id: 'local-accountant',
        reviewer_user_id: 'local-reviewer',
        contact_user_id: 'local-business-finance',
        due_on: '2026-11-08',
        notes: '虚构企业本月无业务，空资料清单必须在交付包明确列示',
        reason: 'D4 归档验收明确负责人、独立复核人与客户接收人',
      },
    }),
    200,
  );
  await checked(
    await request.post('/api/subledger/control-applicability', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        status: 'not_applicable',
        effective_from: '2026-10',
        effective_to: '2026-10',
        reason: '虚构企业本月无往来余额、无历史事项与控制科目配置',
      },
    }),
  );
  const report = await checked(
    await request.post('/api/reports', {
      headers: f.headers,
      data: { book_id: f.book.id, period: '2026-10' },
    }),
  );
  await checked(
    await request.post(`/api/reports/${report.report.id}/validate`, { headers: f.headers }),
    200,
  );
  const command = { expected_version: 1, reason: 'D4 本地虚构无业务月结独立复核' };
  await checked(
    await request.post(`/api/reports/${report.report.id}/review`, {
      headers: f.reviewer,
      data: command,
    }),
    200,
  );
  const close = await checked(
    await request.post('/api/b04-close/preflight', {
      headers: f.headers,
      data: {
        book_id: f.book.id,
        period: '2026-10',
        report_id: report.report.id,
        idempotency_key: `d4-close-${f.tag}`,
        reason: 'D4 归档验收的真实月结预检',
      },
    }),
  );
  expect(close.close.status, JSON.stringify(close.checks)).toBe('preflight_passed');
  await checked(
    await request.post(`/api/b04-close/${close.close.id}/review`, {
      headers: f.reviewer,
      data: command,
    }),
    200,
  );
  await checked(
    await request.post(`/api/b04-close/${close.close.id}/lock`, {
      headers: f.headers,
      data: command,
    }),
    200,
  );
  await checked(
    await request.post(`/api/reports/${report.report.id}/publish`, {
      headers: f.headers,
      data: command,
    }),
    200,
  );
  // 客户接收人保留只读账套授权后才能作为冻结交付包的联系人。
  await checked(
    await request.put(`/api/books/${f.book.id}/members/local-business-finance`, {
      headers: f.headers,
      data: { role: 'viewer' },
    }),
    200,
  );
  const delivery = await checked(
    await request.get(`/api/books/${f.book.id}/delivery/monthly-package`, { headers: f.headers }),
    200,
  );
  const current = delivery.reports.find((row: { current: boolean }) => row.current);
  expect(current, JSON.stringify(delivery.reports)).toBeTruthy();
  const frozen = await checked(
    await request.post(`/api/books/${f.book.id}/delivery/monthly-package`, {
      headers: f.headers,
      data: {
        idempotency_key: `d4-package-${f.tag}`,
        report_id: current.id,
        expected_report_version: current.version,
        reason: 'D4 归档验收：冻结月度交付包作为唯一归档依据',
      },
    }),
  );
  return { ...f, report, currentReport: current, frozen };
}

async function openArchiveCenter(page: Page, bookName: string) {
  await page.goto('/workspace/archive', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await expect(page.getByRole('heading', { name: '电子凭证档案中心', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const books = page.getByLabel('可归档账套');
  await expect(books).toBeVisible({ timeout: 30_000 });
  await books.getByRole('button').filter({ hasText: bookName }).click();
  const region = page.getByRole('region', { name: '电子凭证档案中心', exact: true });
  await expect(region).toContainText('归档条件已满足', { timeout: 30_000 });
  await expect(region).toContainText('最新冻结交付包');
  return region;
}

test('D4 电子凭证档案中心：冻结依据、归档号/版本/指纹、缺件筛选、只读与 ZIP 导出', async ({
  page,
  request,
}, testInfo) => {
  mkdirSync(output, { recursive: true });
  const f = await frozenPackageFixture(request);

  // 服务端权限：财务成员仅可读、不可建立/下载归档；无账套授权账号完全不可见。
  const financeList = await request.get(`/api/books/${f.book.id}/archive`, {
    headers: f.finance,
  });
  expect(financeList.status()).toBe(200);
  const financeBody = await financeList.json();
  expect(financeBody.can_archive).toBe(false);
  expect(
    (
      await request.post(`/api/books/${f.book.id}/archive`, {
        headers: f.finance,
        data: { idempotency_key: 'd4-finance-denied', reason: '无导出权限不得建立归档' },
      })
    ).status(),
  ).toBe(403);
  expect(
    (
      await request.get(`/api/books/${f.book.id}/archive`, {
        headers: f.employee,
      })
    ).status(),
  ).toBe(404);

  await page.setViewportSize({ width: 1366, height: 1000 });
  const region = await openArchiveCenter(page, f.book.name);
  await expect(region).toContainText(f.book.name);
  await expect(region).toContainText('V1 · 未签收');
  await expect(region).toContainText('本期最新归档');
  await expect(region).toContainText('尚无');
  await page.screenshot({ path: `${output}/01-readiness.png`, fullPage: true });

  // 未填写说明与未确认前不能建立归档（按钮禁用，原因可见）。
  const create = region.getByRole('button', { name: '建立归档', exact: true });
  await expect(create).toBeDisabled();
  await region
    .getByLabel(/归档说明（3–1000 字/)
    .fill('D4 归档：2026-10 月结冻结交付包，已核对缺件清单');
  await region.getByRole('checkbox', { name: /我已核对冻结交付包/ }).check();
  await expect(create).toBeEnabled();
  await create.click();
  await expect(region.getByRole('status')).toContainText('已建立归档 ARC-202610-0001（V1）', {
    timeout: 30_000,
  });
  await expect(region.getByRole('status')).toContainText('条已归档');
  await expect(region.getByText('归集清单一致')).toBeVisible();
  await expect(region.getByRole('status')).toContainText('条缺件');
  await expect(region.getByRole('button', { name: /ARC-202610-0001/ })).toContainText(
    'V1 · 当前版本',
  );

  const detail = page.getByRole('region', { name: '归档详情' });
  await expect(detail).toContainText('ARC-202610-0001', { timeout: 30_000 });
  await expect(detail).toContainText('V1 · 当前版本');
  await expect(detail).toContainText('归档指纹（manifest_sha256）');
  await expect(detail).toContainText('依据指纹（basis_fingerprint）');
  await expect(detail).toContainText('条目指纹（items_sha256）');
  await expect(detail).toContainText('来源冻结交付包');
  await expect(detail).toContainText('V1 ·');
  await expect(detail).toContainText('首版归档');
  await expect(region).toContainText('本归档仅冻结数据库内的清单、证据引用与哈希');
  await expect(region).toContainText('不包含 PDF/A、OFD、电子签章或可信时间戳');
  await expect(
    detail
      .locator('code')
      .filter({ hasText: /^[a-f0-9]{64}$/ })
      .first(),
  ).toBeVisible();
  await page.screenshot({ path: `${output}/02-archive-detail.png`, fullPage: true });

  const listing = await checked(
    await request.get(`/api/books/${f.book.id}/archive`, { headers: f.headers }),
    200,
  );
  expect(listing.archives).toHaveLength(1);
  const first = listing.archives[0];
  expect(first.archive_no).toBe('ARC-202610-0001');
  expect(first.status).toBe('current');
  expect(first.source_package_id).toBe(f.frozen.id);
  expect(first.source_manifest_sha256).toBe(f.frozen.manifest_sha256);
  expect(first.missing_count).toBeGreaterThan(0);

  // 归档条目服务端筛选：缺件/已归档/搜索均真实过滤。
  await expect(detail).toContainText(`缺件 ${first.missing_count}`);
  let filtered = await checked(
    await request.get(`/api/books/${f.book.id}/archive/${first.id}?state=missing`, {
      headers: f.headers,
    }),
    200,
  );
  expect(filtered.filtered_count).toBe(first.missing_count);
  expect(filtered.items.every((item: { state: string }) => item.state === 'missing')).toBe(true);
  await detail.getByLabel('条目状态').selectOption('missing');
  await expect(detail.locator('tbody tr.ar-row-missing').first()).toBeVisible({ timeout: 30_000 });
  // 等待服务端筛选结果回填后再计数，避免读到筛选前的全量行。
  await expect(detail.locator('tbody tr:not(.ar-row-missing)')).toHaveCount(0, { timeout: 30_000 });
  const missingRows = await detail.locator('tbody tr').count();
  expect(missingRows).toBe(first.missing_count);
  await page.screenshot({ path: `${output}/03-missing-items.png`, fullPage: true });

  await detail.getByLabel('条目状态').selectOption('captured');
  await expect(detail.locator('tbody tr.ar-row-missing')).toHaveCount(0, { timeout: 30_000 });
  expect(await detail.locator('tbody tr').count()).toBe(first.item_count);

  await detail.locator('#ar-detail-query').fill('不存在的归档条目');
  await detail.getByRole('button', { name: '筛选', exact: true }).click();
  await expect(detail).toContainText('没有匹配的归档条目。', { timeout: 30_000 });
  await detail.locator('#ar-detail-query').fill('');
  await detail.getByRole('button', { name: '筛选', exact: true }).click();
  await expect(detail.locator('tbody tr').first()).toBeVisible({ timeout: 30_000 });

  // 归档记录检索（服务端 q）：命中与不命中都如实回显。
  await region.locator('#ar-query').fill('ARC-202610');
  await region.getByRole('button', { name: '搜索', exact: true }).click();
  await expect(region.getByRole('button', { name: /ARC-202610-0001/ })).toBeVisible();
  await region.locator('#ar-query').fill('不存在的归档号');
  await region.getByRole('button', { name: '搜索', exact: true }).click();
  await expect(region).toContainText('没有匹配的归档记录。', { timeout: 30_000 });
  await region.locator('#ar-query').fill('');
  await region.getByRole('button', { name: '搜索', exact: true }).click();
  await expect(region.getByRole('button', { name: /ARC-202610-0001/ })).toBeVisible();

  // 导出 ZIP：服务端只读下载，浏览器拿到真实归档包。
  const downloading = page.waitForEvent('download');
  await detail.getByRole('button', { name: '下载归档包（ZIP）', exact: true }).click();
  const download = await downloading;
  const destination = testInfo.outputPath('d4-archive-v1.zip');
  await download.saveAs(destination);
  const bytes = await readFile(destination);
  expect(bytes.subarray(0, 2).toString('ascii')).toBe('PK');
  expect(bytes.includes(Buffer.from('manifest.json'))).toBe(true);
  expect(bytes.includes(Buffer.from('README.html'))).toBe(true);
  await expect(region.getByRole('status')).toContainText('已下载归档包 ARC-202610-0001（ZIP）');
  await page.screenshot({ path: `${output}/04-downloaded.png`, fullPage: true });

  // 第二版：只增不改，前者被替代但记录与 ZIP 仍可校验下载。
  await region.getByLabel(/归档说明（3–1000 字/).fill('D4 归档第二版：补充归档说明后只增不改');
  await region.getByRole('checkbox', { name: /我已核对冻结交付包/ }).check();
  await region.getByRole('button', { name: '建立新版本归档', exact: true }).click();
  await expect(region.getByRole('status')).toContainText('已建立归档 ARC-202610-0002（V2）', {
    timeout: 30_000,
  });
  await expect(detail).toContainText('ARC-202610-0002');
  await expect(detail).toContainText('V2 · 当前版本');
  await expect(detail).toContainText('替代 ARC-202610-0001');
  const v1Row = region.getByRole('button', { name: /ARC-202610-0001/ });
  await expect(v1Row).toContainText('V1 · 已被替代');
  await v1Row.click();
  await expect(detail).toContainText('ARC-202610-0001');
  await expect(detail).toContainText('V1 · 已被替代');
  await expect(
    detail.getByRole('button', { name: '下载归档包（ZIP）', exact: true }),
  ).toBeVisible();
  await page.screenshot({ path: `${output}/05-superseded-version.png`, fullPage: true });

  // 归档不可编辑/删除：界面没有修改或删除入口。
  await expect(page.getByRole('button', { name: /删除归档|修改归档|编辑归档/ })).toHaveCount(0);
  await expect(page.getByRole('heading', { name: '建立归档版本', exact: true })).toBeVisible();

  const second = await checked(
    await request.get(`/api/books/${f.book.id}/archive`, { headers: f.headers }),
    200,
  );
  expect(
    second.archives.map((row: { version: number; is_current: boolean }) => [
      row.version,
      row.is_current,
    ]),
  ).toEqual([
    [2, true],
    [1, false],
  ]);

  // 桌面无横向溢出；刷新后归档仍可检索。
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
    true,
  );
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: '电子凭证档案中心', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(
    page.getByLabel('可归档账套').getByRole('button').filter({ hasText: f.book.name }),
  ).toBeVisible({ timeout: 30_000 });
});

test('D4 电子凭证档案中心：无冻结交付包时服务端阻止归档并显示缺件阻断', async ({
  page,
  request,
}) => {
  const f = await formalFixture(request, true);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/workspace/archive', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'accountant');
  await expect(page.getByRole('heading', { name: '电子凭证档案中心', exact: true })).toBeVisible({
    timeout: 30_000,
  });
  const books = page.getByLabel('可归档账套');
  await expect(books).toBeVisible({ timeout: 30_000 });
  await books.getByRole('button').filter({ hasText: f.book.name }).click();
  const region = page.getByRole('region', { name: '电子凭证档案中心', exact: true });
  await expect(region).toContainText('尚无冻结月度交付包，不能建立归档', { timeout: 30_000 });
  await expect(region).toContainText('尚无');
  await expect(region).toContainText('最新冻结交付包');
  await expect(region.getByRole('button', { name: '建立归档', exact: true })).toBeDisabled();
  expect(
    (
      await request.post(`/api/books/${f.book.id}/archive`, {
        headers: f.headers,
        data: { idempotency_key: 'd4-no-package', reason: '没有冻结交付包不得建立归档' },
      })
    ).status(),
  ).toBe(409);
  await page.screenshot({ path: `${output}/06-no-package-mobile.png`, fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
    true,
  );
});
