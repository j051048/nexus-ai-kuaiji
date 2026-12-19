import { expect, test } from '@playwright/test';
import { independentReviewer, pinReviewer } from './independent-review';

for (const [width, height] of [
  [1366, 820],
  [390, 844],
]) {
  test(
    'T33 ' + width + ' 正式规则只读、筛选分人保留，低风险勾选须预览核对',
    async ({ page, request }) => {
      test.setTimeout(90000);
      await page.setViewportSize({ width, height });
      const login = await request.get('/api/session?persona=accountant');
      expect(login.ok()).toBeTruthy();
      const headers = { Authorization: 'Bearer ' + (await login.json()).token };
      const marker = crypto.randomUUID().slice(0, 8);
      const period = '2026-11';
      const created = await request.post('/api/books', {
        headers,
        data: { name: 'T33 合成单位 ' + marker, period },
      });
      expect(created.status()).toBe(201);
      const book = await created.json();
      const subject = '收款核算 ' + marker;
      const draft = await request.post('/api/fsc/caliber/rules', {
        headers,
        params: { company_id: book.company_id },
        data: {
          subject,
          period_from: period,
          period_to: period,
          authority_source: '银行收款清单',
          authority_ref: '合成样本',
          unique_business_key: ['company_id', 'document_no'],
          evidence_required: ['银行回单'],
          preparer_role: '核算会计',
          reviewer_role: '复核人',
          approval_boundary: '凭证由其他授权人员独立复核',
          pending_allowed: ['review'],
          pending_forbidden: ['payment'],
        },
      });
      expect(draft.status(), await draft.text()).toBe(201);
      const imported = await request.post('/api/books/' + book.id + '/imports', {
        headers,
        data: {
          source_name: 'T33 合成流水',
          rows: ['1200.00', '5100.00'].map((amount, i) => ({
            external_id: 't33-' + marker + '-' + i,
            date: period + '-0' + (i + 1),
            description: '办公用品 ' + marker + '-' + i,
            counterparty: '合成供应商',
            amount,
            direction: 'expense',
            evidence_ref: '虚构归档 T33 ' + i,
          })),
        },
      });
      expect(imported.ok(), await imported.text()).toBeTruthy();
      expect(
        (await request.post('/api/books/' + book.id + '/suggestions', { headers })).ok(),
      ).toBeTruthy();
      await independentReviewer(request, headers, book.id);
      await page.goto('/admin/fsc-rules');
      const panel = page.getByRole('region', { name: '核算规则版本', exact: true });
      await expect(panel).toBeVisible({ timeout: 30000 });
      await expect(panel).toContainText('只读');
      await expect(panel.getByRole('checkbox')).toHaveCount(0);
      const companies = panel.getByLabel('适用单位');
      await companies.selectOption(book.company_id);
      await expect(panel).toContainText(subject);
      await expect(panel).toContainText('草稿');
      await panel.getByText(subject, { exact: true }).click();
      await expect(panel.getByText(/凭证由其他授权人员独立复核/)).toBeVisible();
      await expect(panel).toContainText('银行收款清单');
      await expect(panel.getByRole('button')).toHaveCount(1);
      await expect(panel.getByRole('button', { name: '刷新规则' })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width + 1,
      );
      const list = panel.getByRole('region', { name: '核算规则清单' });
      expect(await list.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
      await expect(list.getByRole('cell').filter({ hasText: '银行收款清单' })).toBeVisible();
      await page.screenshot({ path: 'tmp_test/t33-rules-' + width + '.png', fullPage: true });
      const another = await companies
        .locator('option')
        .evaluateAll(
          (options, companyId) =>
            options
              .map((option) => (option as HTMLOptionElement).value)
              .find((id) => id !== companyId),
          book.company_id,
        );
      expect(another).toBeTruthy();
      await companies.selectOption(another!);
      await expect(panel).not.toContainText(subject);
      await page.goto('/workspace/home');
      const openSettings = page.getByText('个人筛选设置', { exact: true });
      const threshold = page.getByLabel('小额筛选上限（元）');
      await openSettings.click();
      await threshold.fill('1500');
      await page.getByRole('button', { name: '保存筛选', exact: true }).click();
      await expect(page.getByText(/个人筛选已保存/)).toBeVisible();
      await page.reload();
      await openSettings.click();
      await expect(threshold).toHaveValue('1500');
      await pinReviewer(page);
      await page.goto('/workspace/home');
      await openSettings.click();
      await expect(threshold).toHaveValue('5000');
      await threshold.fill('1000');
      await page.getByRole('button', { name: '保存筛选', exact: true }).click();
      await expect(page.getByText(/个人筛选已保存/)).toBeVisible();
      await page.evaluate(() =>
        localStorage.setItem(
          'hengzhang:fsc:triage-policy:v1',
          JSON.stringify({ greenMaxYuan: 500000 }),
        ),
      );
      await page.goto('/workspace/review');
      await page.getByLabel('复核期间', { exact: true }).fill(period);
      await page.getByLabel('复核企业', { exact: true }).selectOption(book.company_id);
      await expect(page.getByLabel('本页风险摘要', { exact: true })).toContainText('低风险凭证 2');
      await page.getByRole('button', { name: /勾选本页低风险凭证（1 张/ }).click();
      await expect(
        page.getByLabel('选择凭证 办公用品 ' + marker + '-0', { exact: true }),
      ).toBeChecked();
      await expect(
        page.getByLabel('选择凭证 办公用品 ' + marker + '-1', { exact: true }),
      ).not.toBeChecked();
      await expect(page.getByRole('button', { name: '确认批量复核' })).toHaveCount(0);
      await page.getByRole('button', { name: '预览所选凭证' }).click();
      const preview = page.getByLabel('批量复核预览', { exact: true });
      await expect(preview).toContainText('可确认 1');
      await expect(preview.getByRole('button', { name: '确认批量复核' })).toBeDisabled();
      await expect(preview.getByLabel('确认已核对批量凭证证据与分录')).not.toBeChecked();
      await page.screenshot({ path: 'tmp_test/t33-review-' + width + '.png', fullPage: true });
    },
  );
}
