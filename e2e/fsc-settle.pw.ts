import { test, expect, type Page } from '@playwright/test';
import { pinPersona } from './n04-tax-fixtures';
import { checked, formalFixture, reviewedManual } from './formal-fixtures';

for (const width of [1366, 390])
  for (const scenario of ['source', 'existing', 'proxy']) {
    const proxy = scenario === 'proxy';
    const fromSource = scenario === 'source';
    test(
      width +
        (fromSource ? ' T67 出管应收立账' : '') +
        (proxy ? ' 代付补证' : '') +
        ' 同一笔 14400 元从出纳交接、核算确认到独立复核过账',
      async ({ request, browser, baseURL }, info) => {
        test.setTimeout(150000);
        const { book, company, headers, accounts, ledger, reviewer } = await formalFixture(
          request,
          true,
          '核销交接',
        );
        const id = book.id;
        const post = async (path: string, data: Record<string, unknown>) =>
          checked(await request.post('/api/' + path, { headers, data }));
        const ar = await post('opening/accounts', {
          ledger_id: ledger.id,
          code: '1122',
          name: '应收账款',
          category: 'asset',
          normal_balance: 'debit',
          effective_from: '2026-01',
          effective_to: '2026-12',
          reason: '合成应收核销',
        });
        if (!fromSource)
          await reviewedManual(request, headers, reviewer, {
            book_id: id,
            command_key: crypto.randomUUID(),
            voucher_date: '2026-10-01',
            description: '合成应收往来',
            reason: '独立确认虚构往来',
            lines: [
              { account_id: ar.id, account_version: 1, debit: '14400.00' },
              { account_id: accounts[1].id, account_version: 1, credit: '14400.00' },
            ],
          });
        const control = {
          book_id: id,
          kind: 'receivable',
          control_account_id: ar.id,
          control_account_version: 1,
          reason: '合成应收核销',
        };
        await post('subledger/control-accounts', { ...control, effective_from: '2026-10' });
        const customer = await post('books/' + id + '/ledger/entities', {
          kind: 'counterparty',
          code: 'CUST01',
          name: '合成客户甲',
        });
        const bank = await post('subledger/bank-accounts', {
          book_id: id,
          name: '收款户',
          ledger_account_id: accounts[0].id,
          ledger_account_version: 1,
          reason: '合成银行账户',
        });
        let item: { id: string };
        if (!fromSource)
          item = await post('subledger/items', {
            ...control,
            counterparty_id: customer.id,
            original_date: '2026-10-01',
            due_date: '2026-10-28',
            amount: '14400.00',
          });
        const balance = async () =>
          (
            await checked(
              await request.get('/api/subledger/items/' + item.id + '/workspace?book_id=' + id, {
                headers,
              }),
              200,
            )
          ).item.remaining_cents;
        for (const [user, role, duty] of [
          ['desk-cash', 'viewer', 'funds_operator'],
          ['desk-registrar', 'editor', 'accounting_operator'],
        ]) {
          await checked(
            await request.put('/api/books/' + id + '/members/' + user, { headers, data: { role } }),
            200,
          );
          await checked(
            await request.put('/api/books/' + id + '/duty-roles/' + user, {
              headers,
              data: { role: duty, reason: '合成岗位验收' },
            }),
            200,
          );
        }
        const pages: Page[] = [];
        async function enter(persona: string) {
          const page = await browser.newPage({
            baseURL,
            viewport: { width, height: width === 390 ? 844 : 768 },
          });
          pages.push(page);
          await pinPersona(page, persona);
          await page.goto('/');
          await page
            .getByRole('button', { name: '导入资料', exact: true })
            .click({ timeout: 20000 });
          const work = page.getByRole('region', { name: '资料导入中心' });
          await work.getByLabel('办理账套').selectOption(id, { timeout: 8000 });
          return work;
        }
        try {
          if (fromSource) {
            // 只有基础档案和岗位通过授权接口准备。应收单、审核、入账都经实际操作，不预造明细。
            await post('opening/accounts', {
              ledger_id: ledger.id,
              code: '6001',
              name: '主营业务收入',
              category: 'income',
              normal_balance: 'credit',
              effective_from: '2026-01',
              effective_to: '2026-12',
              reason: '合成合同收入',
            });
            for (const [user, role] of [
              ['desk-registrar', 'voucher_maker'],
              ['local-reviewer', 'voucher_reviewer'],
            ]) {
              await checked(
                await request.put('/api/books/' + id + '/document-voucher-roles/' + user, {
                  headers,
                  data: { role, reason: '出管应收独立复核' },
                }),
                200,
              );
            }
            const items = async () =>
              (
                await checked(
                  await request.get('/api/subledger/items?kind=receivable&book_id=' + id, {
                    headers,
                  }),
                  200,
                )
              ).items;
            const input = await enter('desk-registrar');
            const maker = input.page();
            await input.getByRole('button', { name: '出管与已付清单' }).click();
            for (const [kind, csv] of [
              [
                'chuguan_contract',
                '合同编号,客户名称,合同名称,签订日期,开始日期,结束日期,合同金额,合同状态\nHT-01,合成客户甲,车辆合同,2026-10-01,2026-10-01,2026-12-31,14400.00,有效',
              ],
              [
                'chuguan_receivable',
                '应收单号,合同编号,客户名称,应收日期,到期日期,应收金额,收款状态\nYS-01,HT-01,合成客户甲,2026-10-01,2026-10-28,14400.00,未收',
              ],
            ]) {
              await input.getByLabel('资料类别').selectOption(kind);
              await input.getByLabel('粘贴 CSV 数据').fill(csv);
              await input.getByRole('button', { name: '一键检查', exact: true }).click();
              await input.getByRole('button', { name: '确认登记' }).click();
              await expect(input.getByText(/已登记 1 行/)).toBeVisible();
            }
            await input.getByRole('button', { name: '核对应收来源' }).click();
            const source = input.getByRole('group', { name: '应收 YS-01' });
            await source.getByRole('button', { name: '生成待核草稿' }).click();
            await source.getByRole('button', { name: '打开收入确认单' }).click();
            const click = async (page: Page, name: string) =>
              page.getByRole('button', { name, exact: true }).click({ timeout: 10000 });
            await click(maker, '编辑草稿');
            await maker.getByLabel('第 1 行科目代码').fill('1122');
            await click(maker, '添加行');
            await maker.getByLabel('第 2 行摘要').fill('合同收入');
            await maker.getByLabel('第 2 行科目代码').fill('6001');
            await maker.getByLabel('第 2 行方向').selectOption('credit');
            await maker.getByLabel('第 2 行金额').fill('14400.00');
            await click(maker, '保存草稿');
            await expect(maker.getByText(/草稿已保存，版本已更新/)).toBeVisible();
            await click(maker, '提交复核');
            await expect(maker.locator('.dw-detail .dw-panel-head .dw-status')).toHaveText(
              '待复核',
            );
            const review = await browser.newPage({
              baseURL,
              viewport: { width, height: width === 390 ? 844 : 768 },
            });
            pages.push(review);
            await pinPersona(review, 'reviewer');
            async function reopen(page: Page) {
              await page.goto(
                '/workspace/documents?book=' + id + '&company=' + company.id + '&period=2026-10',
              );
              await expect(page.locator('.dw-book select')).toHaveValue(id);
              const row = page.locator('tr').filter({ hasText: 'YS-01' });
              await expect(row).toBeVisible();
              const view = row.getByRole('button', { name: '查看', exact: true });
              if (await view.count()) await view.click();
              await expect(page.locator('.dw-detail')).toContainText('YS-01');
            }
            await reopen(review);
            await review.getByLabel('复核意见或作废原因').fill('确认合同与应收原始金额');
            await click(review, '复核批准');
            await expect(review.locator('.dw-detail .dw-panel-head .dw-status')).toHaveText(
              '已批准',
            );
            await reopen(maker);
            await click(maker, '申请生成凭证');
            await expect(maker.locator('.dw-voucher-card.is-pending')).toBeVisible();
            await expect(
              maker.getByRole('button', { name: '复核并入账', exact: true }),
            ).toHaveCount(0);
            expect(await items()).toHaveLength(0);
            await reopen(review);
            await review.getByLabel('凭证复核意见或红冲原因').fill('复核合同、应收与凭证分录');
            await click(review, '复核并入账');
            await expect(review.locator('.dw-voucher-card.is-posted')).toBeVisible();
            await expect.soft(review.getByText(/当前账号未获得相应单据凭证岗位/)).toHaveCount(0);
            await expect.soft(review.locator('.dw-detail')).toContainText('草稿 → 待复核');
            await review.screenshot({ path: info.outputPath('t67-entry.png') });
            const actual = await items();
            expect(actual).toHaveLength(1);
            expect(actual[0]).toMatchObject({
              source_kind: 'voucher',
              remaining_cents: 1440000,
              due_date: '2026-10-28',
            });
            item = actual[0];
            const reconciled = await checked(
              await request.get('/api/subledger/control-reconciliation?book_id=' + id, { headers }),
              200,
            );
            expect(reconciled.passed).toBeTruthy();
            expect(reconciled.rows[0]).toMatchObject({
              book_cents: 1440000,
              subledger_cents: 1440000,
            });
          }
          if (proxy) {
            const root = 'books/' + id + '/documents';
            const doc = await post(root, {
              document_type: 'income_confirmation',
              document_date: '2026-10-15',
              summary: '十月合同收入确认',
              counterparty: '合成客户甲',
              lines: [{ summary: '规费收入', account_code: '6001', amount: '14400.00' }],
            });
            const base = '/api/' + root + '/' + doc.id;
            const uploaded = await checked(
              await request.post(base + '/attachments?expected_version=1', {
                headers,
                multipart: {
                  file: {
                    name: 'proof.pdf',
                    mimeType: 'application/pdf',
                    buffer: Buffer.from('%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n'),
                  },
                },
              }),
            );
            const submitted = await checked(
              await request.post(base + '/submit', {
                headers,
                data: { expected_version: uploaded.version },
              }),
              200,
            );
            await checked(
              await request.post(base + '/approve', {
                headers: reviewer,
                data: {
                  expected_version: submitted.version,
                  note: '已核验车队提交的代付证明原件',
                },
              }),
              200,
            );
          }
          const cash = await enter('desk-cash');
          for (const [kind, content] of [
            [
              'bank_statement',
              '交易流水号,交易日期,账户名称,账号,对方户名,对方账号,借贷标志,发生额,账户余额,摘要,附言,关联合同号,关联回单号\nLS-01,2026-10-15,' +
                company.name +
                ',622200009999,合成客户甲,622200001111,贷,14400.00,14400.00,规费,规费,HT-01,HX-03',
            ],
            [
              'bank_receipt',
              '回单编号,交易日期,回单类型,付款人名称,付款人账号,收款人名称,收款人账号,金额,用途,摘要,关联合同号\nHX-03,2026-10-15,收款,合成客户甲,622200001111,' +
                company.name +
                ',622200009999,14400.00,规费,规费,HT-01',
            ],
          ]) {
            await cash
              .getByRole('combobox', { name: '资料类型' })
              .selectOption(kind, { timeout: 8000 });
            if (kind === 'bank_statement') await cash.getByLabel('银行账户').selectOption(bank.id);
            await cash.getByLabel('本方账号').fill('622200009999');
            await cash.getByLabel('选择银行文件').setInputFiles({
              name: kind + '.csv',
              mimeType: 'text/csv',
              buffer: Buffer.from(proxy ? content.replace('合成客户甲', '合成代付方') : content),
            });
            await cash.getByRole('button', { name: '一键检查', exact: true }).click();
            await cash.getByText('确认并交接').click({ timeout: 5000 });
            await expect(cash.getByText(/已交接，待/)).toBeVisible();
            if (kind === 'bank_statement') await cash.getByText('继续上传').click();
          }
          const audit = await enter('reviewer');
          const author = await enter('desk-registrar');
          for (const [work, name] of [
            [audit, 'bank_statement.csv'],
            [author, 'bank_receipt.csv'],
          ] as const) {
            await work.getByText(name, { exact: true }).click({ timeout: 5000 });
            await work.getByText('确认登记', { exact: true }).click({ timeout: 5000 });
            await expect(work.getByText(/已登记，尚未核销/)).toBeVisible();
          }
          const importCatalog: string[] = [];
          for (const page of pages) {
            page.on('request', (r) => {
              if (new URL(r.url()).pathname === '/api/writeoff/banks')
                importCatalog.push(r.method());
            });
          }
          const work = author.locator('.writeoff-workbench');
          if (proxy) {
            const tab = audit.getByRole('button', { name: '收款核销', exact: true });
            await tab.click();
            await expect(tab).toHaveAttribute('aria-pressed', 'true');
            await audit.getByText('代付核实与补证').click({ timeout: 10000 });
            expect(importCatalog, '核对代付不能依赖银行导入模板目录').toEqual([]);
            const link = audit.locator('.wo-proof');
            await link.getByLabel('收款回单').selectOption({ index: 1 }, { timeout: 10000 });
            await link.getByLabel('对应应收').selectOption(item.id, { timeout: 8000 });
            await link.getByLabel('已审核的代付依据').selectOption({ index: 1 }, { timeout: 8000 });
            await link.getByLabel('关联依据').fill('原件与应收、回单三方一致');
            await link.getByText('审核关联并交出纳核实').click();
            await expect(link.getByText(/已关联回单、应收与原件/)).toBeVisible();
            await cash.getByRole('button', { name: '收款核销', exact: true }).click();
            await cash.getByText('代付核实与补证').click({ timeout: 10000 });
            const proof = cash.locator('.wo-proof');
            await proof.getByLabel('收款回单').selectOption({ index: 1 }, { timeout: 10000 });
            await expect(proof.getByLabel('对应应收')).toHaveValue(item.id);
            await expect(proof.getByLabel('对应应收')).toBeDisabled();
            await expect(proof.getByLabel('已审核的代付依据')).toBeDisabled();
            await proof.getByLabel('核实说明').fill('依据车队确认原件核实');
            const download = cash.page().waitForEvent('download', { timeout: 10000 });
            await proof.getByText('下载核对原件').click();
            expect((await download).suggestedFilename()).toBe('proof.pdf');
            await proof.getByText('确认代付依据').click();
            await expect(proof.getByText(/已核实，交核算会计办理/)).toBeVisible();
            await cash.page().screenshot({ path: info.outputPath('cashier.png'), fullPage: true });
            expect(importCatalog).toEqual([]);
            await audit
              .getByRole('button', { name: '导入银行文件', exact: true })
              .click({ timeout: 5000 });
            const dialog = audit.page().getByRole('dialog', { name: '导入银行文件' });
            await expect(dialog).toBeVisible();
            const bankList = dialog.getByRole('combobox', { name: '银行', exact: true });
            await expect(bankList).toHaveValue(/^(chengdu_bank|icbc)$/);
            await expect(bankList.locator('option[value="chengdu_bank"]')).toHaveCount(1);
            await expect(bankList.locator('option[value="icbc"]')).toHaveCount(1);
            expect(importCatalog).toEqual(['GET']);
            await dialog.getByRole('button', { name: '关闭' }).click();
          }
          // 出纳核实后核算岗位再打开这笔收款，避免带入交接前的回单版本。
          await author.getByText('去核销收款').first().click();
          await expect(
            author.getByRole('button', { name: '收款核销', exact: true }),
          ).toHaveAttribute('aria-pressed', 'true');
          if (proxy) {
            await work.getByText('代付核实与补证').click({ timeout: 8000 });
            await work
              .locator('.wo-proof')
              .getByLabel('收款回单')
              .selectOption({ index: 1 }, { timeout: 8000 });
            await work.getByText('按核实依据办理核销').click({ timeout: 8000 });
          } else {
            await work.getByText('读取系统匹配建议').click({ timeout: 10000 });
            await work.getByText('按建议建单').first().click({ timeout: 5000 });
          }
          const created = author
            .page()
            .waitForResponse(
              (r) => r.url().endsWith('/writeoff/orders') && r.request().method() === 'POST',
              { timeout: 8000 },
            );
          await author.getByText('创建核销单草稿', { exact: true }).click({ timeout: 5000 });
          const response = await created;
          expect(response.ok(), await response.text()).toBeTruthy();
          const order = (await response.json()).order.id;
          await work.getByText('接受建议', { exact: true }).click({ timeout: 5000 });
          await expect(work.getByText('已接受建议').first()).toBeVisible();
          async function confirm(page: Page, action: string, submit: string) {
            await page.getByRole('button', { name: action, exact: true }).click({ timeout: 8000 });
            const dlg = page.getByRole('dialog', { name: action, exact: true });
            if (action !== '过账并核销')
              await dlg.locator('textarea').fill('核对虚构应收、回单流水、分配与分录');
            await dlg.getByRole('button', { name: submit, exact: true }).click();
            await expect(dlg).toHaveCount(0);
          }
          await confirm(author.page(), '确认核销', '确认核销');
          expect(await balance()).toBe(1440000);
          // Keep the reviewer's authenticated workspace open through the handoff.
          const reviewerPage = audit.page();
          const reloads: string[] = [];
          reviewerPage.on('request', (r) => {
            if (r.isNavigationRequest() && r.frame() === reviewerPage.mainFrame())
              reloads.push(r.url());
          });
          await audit
            .getByRole('button', { name: '我的工作', exact: true })
            .click({ timeout: 8000 });
          const allTasks = reviewerPage.getByRole('button', { name: '全部工作队列', exact: true });
          await expect(allTasks).toBeVisible();
          await allTasks.click({ timeout: 8000 });
          await audit
            .page()
            .getByLabel('筛选待办类型')
            .selectOption('writeoff', { timeout: 10000 });
          await audit
            .page()
            .locator('[data-task-key="writeoff:' + order + '"]')
            .getByRole('button', { name: '办理回单核销' })
            .click({ timeout: 8000 });
          expect(reloads).toEqual([]);
          await confirm(audit.page(), '凭证复核', '通过复核');
          expect(await balance()).toBe(1440000);
          await confirm(audit.page(), '过账并核销', '确认过账并核销');
          expect(await balance()).toBe(0);
          await expect(audit.page().getByText('已过账').first()).toBeVisible();
          await audit.page().screenshot({ path: info.outputPath('posted.png'), fullPage: true });
          expect(
            await audit.page().evaluate(() => document.documentElement.scrollWidth),
          ).toBeLessThanOrEqual(width);
        } finally {
          await Promise.all(pages.map((p) => p.close()));
        }
      },
    );
  }
