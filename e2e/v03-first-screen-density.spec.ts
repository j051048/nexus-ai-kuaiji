import { expect, test, type Page } from '@playwright/test';
import { choosePersona } from './ui-navigation';

test.setTimeout(60_000);
const output = 'tmp_test/v03';
const companyName = '虚构华东先进制造与综合技术服务有限公司第一分公司';

async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(
    true,
  );
}

type Row = {
  key: string;
  kind: string;
  ref: string;
  title: string;
  state: string;
  bucket: string;
  action_label: string;
  responsible: string;
  due_on: string | null;
  amount?: string;
  overdue?: boolean;
  return_reason?: string | null;
};

function row(index: number, overrides: Partial<Row> = {}): Row {
  return {
    key: `business:v03-${index}`,
    kind: 'business',
    ref: `v03-${index}`,
    title: `虚构单据 ${index}：等待补件`,
    state: 'submitted',
    bucket: 'action',
    action_label: '查看详情',
    responsible: '企业财务',
    due_on: '2026-10-1' + (index % 9),
    amount: '1234.5' + index,
    overdue: false,
    ...overrides,
  };
}

/**
 * 只替换首页清单的展示数据，身份、权限和接口仍走真实服务端。
 */
async function stubTasks(
  page: Page,
  role: 'employee' | 'finance',
  rows: Row[],
  backlogSummary: {
    code: string;
    label: string;
    count: number;
    eta_minutes: number | null;
    eta_label: string;
  }[] = [],
) {
  let companyId = '';
  const payload = (search: URLSearchParams) => {
    const bucket = search.get('bucket') ?? 'action';
    const picked = rows.filter((item) => item.bucket === bucket);
    return {
      tasks: picked.map((item) => ({
        ...item,
        company_id: companyId,
        company_name: companyName,
        book_id: null,
        event_id: null,
        draft_id: null,
        batch_id: null,
        priority: 60,
        updated_at: '2026-10-01T00:00:00Z',
      })),
      counts: {
        action: rows.filter((item) => item.bucket === 'action').length,
        waiting: rows.filter((item) => item.bucket === 'waiting').length,
      },
      backlog_summary: backlogSummary,
      pagination: { limit: 20, offset: 0, total: picked.length, has_more: false },
    };
  };
  await page.route(/\/api\/workspace\/(bootstrap|profile)(\?|$)/, async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    const profile = data.profile ?? data;
    if (profile.role !== role) {
      await route.fulfill({ response, json: data });
      return;
    }
    companyId = profile.companies[0]?.id ?? '';
    if (profile.companies[0]) profile.companies[0].name = companyName;
    await route.fulfill({
      response,
      json: data.profile ? { ...data, profile, tasks: payload(new URLSearchParams()) } : profile,
    });
  });
  await page.route(/\/api\/workspace\/tasks\?/, async (route) => {
    const response = await route.fetch();
    if (!companyId || !response.ok()) {
      await route.fulfill({ response });
      return;
    }
    await route.fulfill({
      response,
      json: payload(new URL(route.request().url()).searchParams),
    });
  });
  return () => companyId;
}

test('375×812 员工：提交入口与退回件都在首屏，退回原因可直接读', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await stubTasks(page, 'employee', [
    row(1, {
      state: 'returned',
      title: '十一月车辆维修费用报销',
      return_reason: '请补充本次差旅用途和行程原件',
      action_label: '去补件',
      overdue: true,
    }),
    row(2, { title: '虚构采购单：等待部门审批', bucket: 'waiting', state: 'waiting_approval' }),
  ]);
  await page.goto('/workspace/home', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'employee');

  const intake = page.locator('.workspace-primary-intake');
  await expect(intake).toBeVisible();
  const submit = intake.getByRole('button', { name: /提交报销/ });
  const submitBox = (await submit.boundingBox())!;
  // 首屏即可点主操作：按钮底边必须在 812 之内，不需要滚动。
  expect(submitBox.y + submitBox.height).toBeLessThanOrEqual(812);

  const returned = page.locator('.workspace-returned');
  await expect(returned).toBeVisible();
  await expect(returned).toContainText('有 1 单被退回');
  await expect(returned).toContainText('十一月车辆维修费用报销');
  await expect(returned).toContainText('请补充本次差旅用途和行程原件');
  const titleBox = (await returned.locator('.workspace-returned-title').boundingBox())!;
  expect(titleBox.width).toBeGreaterThanOrEqual(120);
  const go = returned.getByRole('button', { name: /去补件/ });
  const goBox = (await go.boundingBox())!;
  expect(goBox.width).toBeGreaterThanOrEqual(80);
  expect(goBox.height).toBeGreaterThanOrEqual(44);
  expect(goBox.y + goBox.height).toBeLessThanOrEqual(812);
  await noOverflow(page);
  await page.screenshot({ path: `${output}/employee-first-screen-375.png`, fullPage: false });
});

test('1366×768 企业财务：首屏完整露出三条待核验单，金额与入口同屏', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  // 真实带非空未完成事项汇总的待核验队列：四条全部是财务本人待核验记录。
  await stubTasks(
    page,
    'finance',
    [1, 2, 3, 4].map((index) =>
      row(index, {
        kind: 'finance',
        title: `出租车维修报销-${index}`,
        state: 'department_approved',
        action_label: '核验资料',
      }),
    ),
    [
      {
        code: 'shared_center',
        label: '共享中心（待处理）',
        count: 4,
        eta_minutes: 20,
        eta_label: '约 20 分钟',
      },
    ],
  );
  await page.goto('/workspace/home', { waitUntil: 'domcontentloaded' });
  await choosePersona(page, 'finance');

  await expect(page.locator('.workspace-heading h1')).toHaveText('待核验');
  await expect(page.locator('.workspace-primary-finance')).toHaveCount(0);
  await expect(page.getByText('需要我处理')).toHaveCount(1);
  await expect(page.locator('.workspace-finance-backlog')).toContainText('当前页未完成事项：共享中心 4');
  const next = page.locator('.workspace-inbox').getByRole('button', { name: '核验下一项' });
  await expect(next).toBeVisible();

  const tasks = page.locator('.workspace-task');
  await expect(tasks).toHaveCount(4);
  for (const index of [0, 1, 2]) {
    const box = (await tasks.nth(index).boundingBox())!;
    // 第三条完整落在 768 以内：企业、金额、状态和入口都在首屏。
    expect(box.y + box.height).toBeLessThanOrEqual(768);
    await expect(tasks.nth(index).locator('.workspace-task-amount')).toHaveText(
      /^¥\d{1,3}(,\d{3})*\.\d{2}$/,
    );
    await expect(tasks.nth(index).getByRole('button')).toBeVisible();
  }
  await noOverflow(page);
  await page.screenshot({ path: `${output}/finance-first-screen-1366.png`, fullPage: false });
});

test('1366×768 集团负责人：首屏直接读到第一家需协调企业、原因与责任人', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.route(/\/api\/firm\/cockpit(\?|$)/, async (route) => {
    const response = await route.fetch();
    const data = await response.json();
    for (const rows of [data.companies, data.coordination]) {
      if (!rows?.length) continue;
      rows[0] = {
        ...rows[0],
        company_name: companyName,
        lead_name: '林会计',
        stage: 'review',
        tasks: { ...rows[0].tasks, overdue: 2, exception: 1 },
      };
    }
    await route.fulfill({ response, json: data });
  });
  await page.goto('/workspace/firm', { waitUntil: 'domcontentloaded' });

  const summary = page.getByRole('region', { name: '全所运营概览', exact: true });
  await expect(summary).toBeVisible();
  // 覆盖数字压成一行，不再占三张统计卡。
  expect((await summary.boundingBox())!.height).toBeLessThanOrEqual(110);
  await expect(summary.locator('.cockpit-coverage')).toBeVisible();

  const lead = page.locator('.cockpit-coordination .cockpit-client').first();
  await expect(lead).toContainText(companyName);
  await expect(lead).toContainText('需协调：');
  await expect(lead).toContainText('主办：林会计');
  // 未开账客户的主操作是「安排客户开通」，已开账才是「查看本月工作」；两种都算首屏可达。
  const open = lead.getByRole('button').first();
  await expect(open).toHaveText(/查看本月工作|安排客户开通|选择本月账套/);
  const openBox = (await open.boundingBox())!;
  expect(openBox.y + openBox.height).toBeLessThanOrEqual(768);
  await noOverflow(page);
  await page.screenshot({ path: `${output}/firm-first-screen-1366.png`, fullPage: false });
});
