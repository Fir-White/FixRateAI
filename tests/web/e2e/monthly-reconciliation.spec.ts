import {expect, test} from '@playwright/test';

const api = '/api/v1/maintenance';
for (const width of [1440,390]) {
  test.describe(`${width}px`, () => {
    test.use({viewport:{width,height:900},hasTouch:width===390});
    test('annual monthly reconciliation uses exact revisions without changing the calendar', async ({page,browser},info) => {
      const raw=process.env.FIXRATE_MONTHLY_CHECK_FIXTURE, password=process.env.FIXRATE_TEST_PASSWORD;
      test.skip(!raw||!password,'Требуется verify_web.py --monthly-check');
      test.setTimeout(60_000);
      const data=JSON.parse(raw!);
      expect(data.baseUrl).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/);
      const errors:string[]=[];
      page.on('pageerror',error=>errors.push(error.message));

      await page.goto('/login');
      await page.getByLabel('Email',{exact:true}).fill(data.chiefEmail);
      await page.getByLabel('Пароль',{exact:true}).fill(password!);
      await page.getByRole('button',{name:'Войти',exact:true}).click();
      await expect(page).not.toHaveURL(/\/login$/);
      const paths=[`${api}/ui/calendar?year=${data.year}&month=1`,`${api}/ui/calendar?year=${data.year}&month=2`,`${api}/ui/tasks`];
      const snapshot=()=>Promise.all(paths.map(async path=>{
        const reply=await page.request.get(path);
        expect(reply.ok()).toBe(true);
        return reply.json();
      }));
      const before=await snapshot();
      expect(before[1]).toEqual(expect.arrayContaining([expect.objectContaining({taskId:data.sentinelOrder})]));
      const writes:string[]=[];
      const checks:string[][]=[];
      page.on('request',req=>{
        const url=new URL(req.url());
        if(url.pathname.startsWith(api+'/')&&req.method()!=='GET')writes.push(`${req.method()} ${url.pathname}`);
        if(url.pathname.endsWith('/monthly-check')) {
          expect(url.searchParams.get('annual_revision')).toBe('1');
          checks.push(url.searchParams.getAll('months'));
        }
      });

      const annual=`/planning?mode=requirements&portfolio=${data.annual}&portfolio_revision=1`;
      if(width===1440) {
        await page.goto('/planning');
        const nav=page.getByRole('navigation',{name:'Навигация планирования'});
        await nav.getByText('Дополнительно',{exact:true}).click();
        await nav.getByRole('link',{name:'Состав работ по регламентам'}).click();
        const plans=page.getByRole('region',{name:'Сохранённые общие планы'});
        await plans.getByRole('button',{name:'TEST ONLY shared portfolio · версия 1 · 4 чел.-ч',exact:true}).click();
        await expect(page).toHaveURL(url=>url.searchParams.get('portfolio')===data.annual&&url.searchParams.get('portfolio_revision')==='1');
      } else await page.goto(annual);
      await expect(page.getByRole('heading',{name:'Планирование ТО',exact:true})).toBeVisible();
      const open=page.getByRole('button',{name:'Сверить месячные версии',exact:true});
      await expect(open).toBeVisible();
      await open.scrollIntoViewIfNeeded();
      await page.screenshot({path:info.outputPath(`monthly-entry-${width}.png`),animations:'disabled'});
      expect(checks).toEqual([]);
      if(width===390)await open.tap();
      else {await open.focus(); await page.keyboard.press('Enter');}
      const panel=page.getByRole('region',{name:'Годовая сверка'});
      const choices=panel.getByRole('list',{name:'Доступные месячные версии'});
      const run=panel.getByRole('button',{name:'Проверить выбранные версии',exact:true});
      await expect(run).toBeDisabled();
      const january=choices.getByRole('button',{name:/январь.*версия 3/i});
      if(width===1440){await january.focus();await expect(january).toBeFocused();await page.keyboard.press('Space');}
      else await january.tap();
      await choices.getByRole('button',{name:/февраль.*версия 2/i}).click();
      await expect(choices.getByRole('button',{name:/февраль.*версия 3/i})).toHaveAttribute('aria-pressed','false');
      if(width===1440) {
        await page.route('**/monthly-check?*',route=>route.fulfill({status:503,json:{detail:'Учебный сетевой сбой'}}),{times:1});
        await run.click();
        await expect(panel.getByRole('alert')).toContainText('Учебный сетевой сбой');
        await expect(choices.getByRole('button',{name:/февраль.*версия 2/i})).toHaveAttribute('aria-pressed','true');
        await panel.getByRole('button',{name:'Повторить сверку',exact:true}).click();
      } else await run.tap();

      const report=panel.getByRole('region',{name:'Отчёт годовой сверки'});
      await expect(report).toContainText('Учтено ровно по одному разу: 3 из 3');
      await expect(report).toContainText('Пересечение по сотруднику');
      await expect(report).toContainText('Пересечение по оборудованию');
      await expect(report).toContainText('60 мин');
      await expect(report).toContainText('00:00');
      await expect(report).toContainText('01:00');
      await expect(report).toContainText('Готовность к выпуску не проверялась');
      await expect(report.getByRole('link',{name:/январь.*версия 3/i}).first()).toHaveAttribute('href',
        new RegExp(`catalog=${data.catalog}.*draft=${data.january}.*revision=3`));
      expect([...checks.at(-1)!].sort()).toEqual([`${data.january}:3`,`${data.february}:2`].sort());
      await report.scrollIntoViewIfNeeded();
      await page.screenshot({path:info.outputPath(`monthly-conflict-${width}.png`),animations:'disabled'});

      await page.reload();
      await expect(report).toContainText('Пересечение по оборудованию');
      await expect(choices.getByRole('button',{name:/февраль.*версия 2/i})).toHaveAttribute('aria-pressed','true');
      if(width===1440) {
        await report.getByRole('link',{name:/январь.*версия 3/i}).first().click();
        await expect(page.getByRole('region',{name:'Сохранённая версия плана'}).getByRole('heading',{name:/версия 3/})).toBeVisible();
        await page.goBack();
        await expect(report).toContainText('Пересечение по оборудованию');
      }
      await choices.getByRole('button',{name:/февраль.*версия 3/i}).click();
      await expect(report).toHaveCount(0);
      await run.click();
      await expect(report).toContainText('Сохранённые версии согласуются');
      await expect(report).toContainText('Учтено ровно по одному разу: 3 из 3');
      await expect(report).toContainText('Готовность к выпуску не проверялась');
      await expect(report).not.toContainText('Пересечение по оборудованию');
      expect([...checks.at(-1)!].sort()).toEqual([`${data.january}:3`,`${data.february}:3`].sort());
      await report.scrollIntoViewIfNeeded();
      await page.screenshot({path:info.outputPath(`monthly-touching-${width}.png`),animations:'disabled'});
      await page.goBack();
      await expect(report).toHaveCount(0);
      await page.goBack();
      await expect(report).toContainText('Пересечение по оборудованию');
      await page.goForward();
      await page.goForward();
      await expect(report).toContainText('Сохранённые версии согласуются');
      expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
      expect(writes).toEqual([]);
      expect(await snapshot()).toEqual(before);
      expect(errors).toEqual([]);
      if(width===1440) {
        const executor=await browser.newContext();
        try {
          const login=await executor.request.post('/api/v1/auth/login',{data:{email:'fixrate-demo-1@example.test',password}});
          expect(login.ok()).toBe(true);
          const member=await executor.newPage();
          await member.goto(annual);
          await expect(member.getByRole('heading',{name:'Раздел недоступен'})).toBeVisible();
          const reply=await executor.request.get(`${api}/portfolio-plans/${data.annual}/monthly-check`,
            {params:new URLSearchParams([['annual_revision','1'],['months',`${data.january}:3`]])});
          expect(reply.status()).toBe(403);
        } finally {await executor.close();}
      }
    });
  });
}
