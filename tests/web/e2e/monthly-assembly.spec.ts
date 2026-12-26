import {expect, test} from '@playwright/test';

for (const width of [1440,390]) {
  test(`annual monthly assembly saves one exact draft after a lost reply (${width}px)`, async ({page},info) => {
    const raw=process.env.FIXRATE_MONTHLY_CHECK_FIXTURE, password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!raw||!password||process.env.FIXRATE_TEST_ASSEMBLY!=='1','Требуется verify_web.py --monthly-assembly');
    await page.setViewportSize({width,height:900});
    const fixture=JSON.parse(raw!);
    const errors:string[]=[];
    page.on('pageerror',error=>errors.push(error.message));
    await page.goto('/login');
    await page.getByLabel('Email',{exact:true}).fill(fixture.chiefEmail);
    await page.getByLabel('Пароль',{exact:true}).fill(password!);
    await page.getByRole('button',{name:'Войти',exact:true}).click();
    await expect(page).not.toHaveURL(/\/login$/);
    await page.goto(`/planning?mode=requirements&portfolio=${fixture.annual}&portfolio_revision=1`);
    await page.getByRole('button',{name:'Сверить месячные версии',exact:true}).click();
    const panel=page.getByRole('region',{name:'Годовая сверка'});
    const pick=panel.getByRole('list',{name:'Доступные месячные версии'});
    const run=panel.getByRole('button',{name:'Проверить выбранные версии'});
    const action=panel.getByRole('button',{name:'Сохранить годовой черновик',exact:true});
    await pick.getByRole('button',{name:/январь.*версия 3/i}).click();
    await pick.getByRole('button',{name:/февраль.*версия 2/i}).click();
    await run.click();
    await expect(panel.getByText('В сохранённых версиях есть расхождения')).toBeVisible();
    await expect(action).toHaveCount(0);
    await pick.getByRole('button',{name:/февраль.*версия 3/i}).click();
    await run.click();
    await expect(action).toBeVisible({timeout:10_000});
    const title=`TEST ONLY browser assembly ${width}`;
    await panel.getByLabel('Название годового черновика').fill(title);
    await panel.getByLabel('Основание сборки').fill('TEST ONLY confirmed monthly placement revisions');
    const attempts:unknown[]=[];
    const routePattern='**/portfolio-plans/*/monthly-assembly';
    await page.route(routePattern,async route=>{
      attempts.push(route.request().postDataJSON());
      const saved=await route.fetch();
      expect(saved.status()).toBe(attempts.length===1?201:200);
      if(attempts.length===1)await route.fulfill({status:408,json:{detail:'Ответ не получен. Повторите сохранение.'}});
      else await route.fulfill({response:saved});
    });
    await action.click();
    await expect(panel.getByRole('alert')).toContainText('Ответ не получен');
    await expect(panel.getByLabel('Название годового черновика')).toHaveValue(title);
    await action.click();
    const link=panel.getByRole('link',{name:'Открыть сохранённый годовой черновик'});
    await expect(link).toBeVisible();
    expect(attempts).toHaveLength(2);
    expect(attempts[0]).toEqual(attempts[1]);
    expect(attempts[0]).toMatchObject({annual_revision:1,months:[
      {draft_id:fixture.january,revision:3},{draft_id:fixture.february,revision:3},
    ]});
    const url=await link.getAttribute('href');
    expect(url).toContain('portfolio_revision=1');
    await link.click();
    const version=page.getByRole('region',{name:'Сохранённая версия плана'});
    await expect(version.getByRole('heading',{name:`${title} · версия 1`})).toBeVisible();
    await expect(version).toContainText('Выпуск собранного черновика недоступен');
    await page.reload();
    await expect(version.getByRole('heading',{name:`${title} · версия 1`})).toBeVisible();
    await version.getByText('Источники годовой сборки',{exact:true}).click();
    await expect(version.getByRole('link',{name:/январь.*версия 3/i})).toHaveAttribute('href',/revision=3/);
    await expect(version.getByRole('link',{name:/февраль.*версия 3/i})).toHaveAttribute('href',/portfolio_revision=3/);
    await expect(version.getByRole('button',{name:'Утверждение и выпуск',exact:false})).toHaveCount(0);
    await version.scrollIntoViewIfNeeded();
    await page.screenshot({path:info.outputPath(`annual-assembly-${width}.png`),animations:'disabled'});
    await page.goBack();
    await expect(panel.getByText('Сохранённые версии согласуются')).toBeVisible();
    await page.goForward();
    await expect(version.getByRole('heading',{name:`${title} · версия 1`})).toBeVisible();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    expect(errors).toEqual([]);
  });
}
