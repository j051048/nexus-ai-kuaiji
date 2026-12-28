import { expect, type APIRequestContext, type Page } from '@playwright/test';
import { checked, formalFixture } from './formal-books-fixtures';
import { choosePersona } from './ui-navigation';

/** Freeze a real monthly delivery package through the local production endpoints. */
export async function frozenPackageFixture(request: APIRequestContext) {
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

export async function openArchiveCenter(page: Page, bookName: string) {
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
