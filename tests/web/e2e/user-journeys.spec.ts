import {test,expect} from '@playwright/test';

const homes:Record<string,string>={director:'/director',chief_engineer:'/chief-engineer',engineer:'/engineer',executor:'/executor',dispatcher:'/dispatcher',admin:'/admin'};
for(const [role,home] of Object.entries(homes)){
  test(`${role}: task-based navigation and permitted sections`,async({page,context})=>{
    test.skip(!process.env.FIXRATE_BASE_URL,'Requires the production SPA');
    const profile={role,userId:role,siteId:'journey-site',siteName:'Объект проверки',timezone:'UTC',name:'Проверяющий',email:'qa@example.test'};
    const errors:string[]=[];page.on('pageerror',error=>errors.push(error.message));
    await context.route('**/api/**',route=>{
      const path=new URL(route.request().url()).pathname;
      if(path==='/api/v1/auth/session')return route.fulfill({json:{profile}});
      if(path==='/api/v1/maintenance/workbooks/schedules')return route.fulfill({json:{items:[],total:0,site:profile.siteName}});
      if(path==='/api/v1/maintenance/catalog-imports')return route.fulfill({json:{items:[],total:0}});
      return route.fulfill({json:[]});
    });
    await page.goto('/');await expect(page).toHaveURL(new RegExp(home+'$'));
    const menu=page.getByRole('navigation',{name:'Основная навигация'});
    if(role==='executor'){
      await expect(page.getByRole('heading',{name:'С чего начнём рабочий день?'})).toBeVisible();
      await expect(page.getByRole('heading',{name:'Мои задания'})).toHaveCount(0);
      await expect(menu.getByRole('link')).toHaveCount(4);
      await expect(menu.getByRole('link',{name:'Планирование ТО'})).toHaveCount(0);
      await menu.getByRole('link',{name:'Ещё'}).click();
      await page.getByRole('navigation',{name:'Разделы FixRate'}).getByRole('link',{name:/^Мои отчёты/}).click();
      await expect(page.getByRole('heading',{name:'Мои отчёты'})).toBeVisible();
      await expect(page.getByText('Сохранённых отчётов пока нет')).toBeVisible();
      await page.getByRole('link',{name:'Открыть задания'}).click();
      await expect(menu.getByRole('link',{name:'Мои задания'})).toHaveAttribute('aria-current','page');
      await menu.getByRole('link',{name:'Мой день'}).click();
      await menu.getByRole('link',{name:'Календарь',exact:true}).click();
      await expect(page.getByRole('navigation',{name:'Мой график'}).getByRole('link',{name:'Мои смены'})).toBeVisible();
      await expect(page.getByRole('navigation',{name:'Навигация планирования'})).toHaveCount(0);
      await page.goto('/planning');await expect(page.getByRole('heading',{name:'Раздел недоступен'})).toBeVisible();
    }else{
      const shortcuts=page.getByRole('navigation',{name:'Основные задачи'});
      if(role==='admin'||role==='director')await expect(shortcuts).toBeVisible();
      else await expect(shortcuts).toHaveCount(0);
      if(role==='director'||role==='dispatcher') {
        await expect(menu.getByRole('link',{name:'Планирование ТО'})).toHaveCount(0);
        await menu.getByRole('link',{name:'Календарь',exact:true}).click();
        await expect(page.getByRole('heading',{name:'Календарь ППР'})).toBeVisible();
        expect(errors).toEqual([]);
        return;
      }
      if(role==='chief_engineer') await menu.getByRole('link',{name:'Планирование ТО'}).click();
      else {
        await menu.getByRole('link',{name:'Ещё'}).click();
        await page.getByRole('navigation',{name:'Разделы FixRate'}).getByRole('link',{name:role==='engineer'?'Графики ТО':'Файлы регламентов'}).click();
      }
      await expect(page.getByRole('heading',{name:'Планирование ТО',exact:true})).toBeVisible();
      const sections=page.getByRole('navigation',{name:'Навигация планирования'});
      if(role==='chief_engineer'||role==='engineer') {
        await expect(sections.getByRole('link',{name:'Графики',exact:true})).toHaveAttribute('aria-current','page');
      }
      if(role==='admin'){
        await expect(sections.getByRole('link',{name:'Календарь ППР'})).toHaveCount(0);
      }else{
        await sections.getByRole('link',{name:'Календарь ППР',exact:true}).click();
        await expect(menu.getByRole('link',{name:role==='chief_engineer'?'Планирование ТО':'Календарь',exact:true})).toHaveAttribute('aria-current','page');
        await expect(sections.getByRole('link',{name:'Календарь ППР',exact:true})).toHaveAttribute('aria-current','page');
      }
    }
    expect(errors).toEqual([]);
  });
}

for (const [width, height] of [[1440, 900], [390, 844]]) {
  test(`executor opens saved reports at ${width}×${height}`, async ({ page }, info) => {
    await page.setViewportSize({ width, height });
    await page.emulateMedia({ reducedMotion: "reduce" });
    const profile = {
      role: "executor", userId: "qa-executor", name: "Мария Волкова", siteId: "qa-site",
      siteName: "Учебный объект", timezone: "Asia/Yekaterinburg",
    };
    const job = {
      id: "11111111-1111-4111-8111-111111111111", title: "Проверка манометров", code: "ТО-017",
      equipmentName: "Тепловой пункт", mandatoryDueDate: "2026-11-21", state: "submitted",
      activeExecutionId: "22222222-2222-4222-8222-222222222222", assignees: [],
    };
    await page.route("**/api/**", route => {
      const { pathname } = new URL(route.request().url());
      if (pathname.endsWith("/auth/session")) return route.fulfill({ json: { profile } });
      if (pathname.endsWith("/ui/tasks")) return route.fulfill({ json: [
        job, { ...job, id: "no-report", title: "Очистка сетчатого фильтра", state: "assigned", activeExecutionId: null },
      ] });
      return route.fulfill({ json: [] });
    });
    await page.goto("/executor");
    await page.getByRole("navigation", { name: width < 900 ? "Быстрые разделы" : "Основная навигация" }).getByRole("link", { name: "Ещё" }).click();
    await page.getByRole("navigation", { name: "Разделы FixRate" }).getByRole("link", { name: /^Мои отчёты/ }).click();
    const report = page.getByRole("link", { name: job.title });
    await expect(report).toHaveAttribute("href", `/executor/tasks/${job.id}`);
    await expect(page.getByText("Очистка сетчатого фильтра")).toHaveCount(0);
    await expect(page.getByText("На проверке", { exact: true })).toBeVisible();
    await page.reload();
    await expect(report).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await page.screenshot({ path: info.outputPath(`executor-reports-${width}.png`) });
    await page.goBack();
    await expect(page.getByRole("heading", { name: "Ещё", exact:true })).toBeVisible();
    await page.goBack();
    await expect(page.getByRole("heading", { name: width < 900 ? "Мой день" : "С чего начнём рабочий день?" })).toBeVisible();
  });
}

for(const width of [1440,390,320]){
  test(`isolated saved Excel → plan → stages → reload, without business mutations at ${width}px`,async({page,context},testInfo)=>{
    test.skip(!process.env.FIXRATE_JOURNEY_LIVE,'Requires the prepared manual QA fixture');
    expect(['http://127.0.0.1:8875','http://127.0.0.1:8890']).toContain(process.env.FIXRATE_BASE_URL);
    await page.setViewportSize({width,height:900});
    const errors:string[]=[],writes:string[]=[];page.on('pageerror',error=>errors.push(error.message));
    page.on('request',request=>{const path=new URL(request.url()).pathname;if(path.startsWith('/api/v1/maintenance/')&&!['GET','HEAD'].includes(request.method()))writes.push(path);});
    const login=await context.request.post('/api/v1/auth/login',{data:{email:'chief@test.local',password:'Test-FixRate-2026!'}});expect(login.ok()).toBe(true);
    const auth=await login.json();
    try{
      await page.goto('/');
      await page.getByRole('navigation',{name:width<768?'Быстрые разделы':'Основная навигация'})
        .getByRole('link',{name:width<768?'План':'Планирование ТО',exact:true}).click();
      const file=page.getByRole('button',{name:/TEST_HVAC.xlsx · 217 операций/});await expect(file).toBeVisible();
      await expect(page.getByLabel('Excel каталога СВиК')).toHaveCount(0);
      await page.screenshot({path:testInfo.outputPath(`planning-files-${width}.png`)});
      await file.click();await expect(page).toHaveURL(/catalog=/);
      await page.getByRole('button',{name:'К графику ППР →'}).click();
      await page.getByRole('button',{name:/ТЕСТ — одно ТО за 1–10 января · версия/}).click();
      await expect(page.getByRole('region',{name:'Сохранённая версия плана'})).toBeVisible();
      await expect(page).toHaveURL(/draft=.*revision=/);
      await page.getByRole('button',{name:'Даты и бригады',exact:true}).click();
      await expect(page.getByRole('button',{name:'Рассчитать два варианта'})).toBeVisible();
      await page.getByRole('button',{name:'Утверждение и выпуск',exact:true}).click();
      await page.getByRole('button',{name:'Подготовить предложение к публикации'}).click();
      await page.getByLabel('Основание предложения').fill('Локальный ввод, без сохранения');
      await page.getByRole('button',{name:'Состав работ',exact:true}).click();
      await expect(page.getByLabel('Основание предложения')).not.toBeVisible();
      await page.getByRole('button',{name:'Утверждение и выпуск',exact:true}).click();
      await expect(page.getByLabel('Основание предложения')).toHaveValue('Локальный ввод, без сохранения');
      await page.getByRole('button',{name:'Даты и бригады',exact:true}).click();
      const address=page.url();await page.reload();await expect(page).toHaveURL(address);
      await expect(page.getByRole('button',{name:'Рассчитать два варианта'})).toBeVisible();
      await page.goBack();await expect(page.getByRole('button',{name:'Подготовить предложение к публикации'})).toBeVisible();
      await page.goForward();await expect(page.getByRole('button',{name:'Рассчитать два варианта'})).toBeVisible();
      await page.screenshot({path:testInfo.outputPath(`planning-stages-${width}.png`)});
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
      expect(writes).toEqual([]);expect(errors).toEqual([]);
    }finally{await context.request.post('/api/v1/auth/logout',{headers:{'X-CSRF-Token':auth.csrfToken}});}
  });
}
