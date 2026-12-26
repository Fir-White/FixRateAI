import {expect,test} from '@playwright/test';
import {writeFile} from 'node:fs/promises';

// Browser plugin not available: use the repository's production Playwright runner.
// API-created versions exercise reading/preservation, not the future shift editor.
for(const width of [1440,768,390,320])for(const role of ['chief','director'] as const){
  test.describe(`${role} ${width}px`,()=>{
    test.use({viewport:{width,height:900},hasTouch:width<600});
    test('shift budget read preserves exact versions and whole-shift scope',async({page,context},info)=>{
      const raw=process.env.FIXRATE_SHIFT_BUDGET_FIXTURE,password=process.env.FIXRATE_TEST_PASSWORD;
      test.skip(!raw||!password,'Requires verify_web.py --shift-budget-ui and disposable PostgreSQL');
      const fixture=JSON.parse(raw!);
      const login=await context.request.post('/api/v1/auth/login',{data:{
        email:role==='chief'?fixture.chiefEmail:fixture.directorEmail,password}});
      expect(login.ok()).toBe(true);
      const errors:string[]=[],badResponses:string[]=[],writes:string[]=[],loads:string[]=[];
      page.on('pageerror',error=>errors.push(error.message));
      page.on('console',message=>{if(message.type()==='error')errors.push(message.text());});
      page.on('response',response=>{
        if(response.status()>=400)badResponses.push(`${response.status()} ${new URL(response.url()).pathname}`);
      });
      page.on('request',request=>{
        const path=new URL(request.url()).pathname;
        if(!path.startsWith('/api/v1/maintenance/')||['GET','HEAD','OPTIONS'].includes(request.method()))return;
        if(request.method()==='POST'&&/^\/api\/v1\/maintenance\/draft-plans\/[a-f0-9-]+\/load-preview$/.test(path)){
          loads.push(request.url());return;
        }
        writes.push(`${request.method()} ${path}`);
      });
      const route=(identity=fixture.draftId,revision=2)=>
        `/planning?mode=requirements&portfolio=${identity}&portfolio_revision=${revision}&portfolio_view=load`;
      const start=Date.now();
      await page.goto(route());
      await expect(page.getByRole('heading',{name:'Планирование ТО',exact:true})).toBeVisible();
      expect(await page.title()).toMatch(/FixRate/i);
      const saved=page.getByRole('region',{name:'Сохранённая версия плана'});
      if(role==='director')await expect(saved).toContainText('У вас нет права изменять планы.');
      const steps=saved.getByRole('navigation',{name:'Этапы работы с планом'});
      const load=page.getByRole('region',{name:'Нагрузка выбранной версии плана'});
      const summary=load.getByRole('group',{name:'Сменный фонд всей версии'});
      const fact=(label:string)=>summary.getByText(label,{exact:true}).locator('..').locator('dd');
      await expect(fact('Доступно до размещения')).toHaveText('880 мин');
      const coldReadyMs=Date.now()-start;
      await expect(fact('Размещённые интервалы')).toHaveText('840 мин');
      await expect(fact('Остаток фонда')).toHaveText('40 мин');
      await expect(fact('Превышение фонда')).toHaveText('0 мин');
      await expect(summary).toContainText('учётный — 1 320 мин; плановый — 880 мин; резерв — 440 мин');
      await expect(summary).toContainText('Смен: 1.');
      await expect(load.getByRole('list',{name:'Подневная нагрузка'}).getByRole('listitem')).toHaveCount(2);
      await expect(load).toContainText('Фонд учитывается по сменам, а не по отдельным дням.');
      await summary.scrollIntoViewIfNeeded();
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
      await page.screenshot({path:info.outputPath(`shift-${role}-${width}-whole.png`),animations:'disabled'});
      const beforeFilter=loads.length,filterStart=Date.now();
      const january=load.getByRole('button',{name:new RegExp(`${fixture.year}-01 · размещено`)});
      if(width<600)await january.tap();
      else {await january.focus();await expect(january).toBeFocused();await page.keyboard.press('Enter');}
      await expect(page).toHaveURL(new RegExp(`portfolio_month=${fixture.year}-01`));
      await expect(load.getByRole('list',{name:'Подневная нагрузка'}).getByRole('listitem')).toHaveCount(1);
      const filterMs=Date.now()-filterStart;
      await expect(fact('Остаток фонда')).toHaveText('40 мин');
      expect(loads.length).toBe(beforeFilter);
      await page.reload();
      await expect(fact('Остаток фонда')).toHaveText('40 мин');
      await expect(load.getByRole('list',{name:'Подневная нагрузка'}).getByRole('listitem')).toHaveCount(1);
      await load.getByRole('button',{name:new RegExp(`${fixture.year}-02 · размещено`)}).click();
      await expect(load.getByRole('list',{name:'Подневная нагрузка'}).getByRole('listitem')).toHaveCount(1);
      await expect(fact('Размещённые интервалы')).toHaveText('840 мин');
      await page.goBack();
      await expect(page).toHaveURL(new RegExp(`portfolio_month=${fixture.year}-01`));
      await page.goForward();
      await expect(page).toHaveURL(new RegExp(`portfolio_month=${fixture.year}-02`));
      await expect(fact('Остаток фонда')).toHaveText('40 мин');
      const refresh=load.getByRole('button',{name:'Обновить сводку нагрузки',exact:true});
      const freshResponse=page.waitForResponse(response=>response.url().includes('/load-preview')&&response.request().method()==='POST');
      await refresh.focus();await page.keyboard.press('Enter');
      expect((await freshResponse).status()).toBe(200);
      await expect(fact('Остаток фонда')).toHaveText('40 мин');
      await saved.getByRole('button',{name:'История версий плана',exact:true}).click();
      await saved.getByRole('button',{name:/Версия 1 ·/}).click();
      await expect(page).toHaveURL(/portfolio_revision=1/);
      await expect(fact('Размещённые интервалы')).toHaveText('0 мин');
      await expect(fact('Остаток фонда')).toHaveText('880 мин');
      await expect(saved).toContainText('Открыта версия для просмотра');
      await expect(saved).toContainText(role==='chief'?'Это историческая версия.':'У вас нет права изменять планы.');
      await saved.locator('header').scrollIntoViewIfNeeded();
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
      await page.screenshot({path:info.outputPath(`shift-${role}-${width}-history-v1.png`),animations:'disabled'});
      await page.goBack();
      await expect(page).toHaveURL(/portfolio_revision=2/);
      await expect(fact('Остаток фонда')).toHaveText('40 мин');
      await steps.getByRole('button',{name:'Состав работ',exact:true}).click();
      const policy=saved.getByRole('region',{name:'Параметры расчёта и доступ объекта'});
      await expect(policy).toContainText('880');
      if(role==='chief'){
        await policy.getByRole('button',{name:'Изменить условия расчёта',exact:true}).click();
        await expect(policy.getByLabel('Способ учёта ёмкости')).toHaveValue('shift');
        await expect(policy.getByLabel('Учётный фонд на смену, мин')).toHaveValue('1320');
        await expect(policy.getByLabel('Плановый фонд на смену, мин')).toHaveValue('880');
        await expect(policy.getByRole('spinbutton',{name:'Полезная ёмкость сотрудника за 24 часа присутствия'})).toHaveCount(0);
        await policy.getByRole('button',{name:'Свернуть параметры',exact:true}).click();
      }else{
        await expect(policy.getByRole('button',{name:'Изменить условия расчёта',exact:true})).toHaveCount(0);
      }
      await expect(policy.getByRole('textbox')).toHaveCount(0);
      await policy.scrollIntoViewIfNeeded();
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
      await page.screenshot({path:info.outputPath(`shift-${role}-${width}-policy.png`),animations:'disabled'});
      await page.goto(route(fixture.unknownDraftId,1));
      await expect(fact('Доступно до размещения')).toHaveText('Неизвестно');
      await expect(fact('Остаток фонда')).toHaveText('Неизвестно');
      // The budget adapter deliberately withholds every fund aggregate until
      // capacity is confirmed; the separately known placement total stays zero.
      await expect(fact('Размещённые интервалы')).toHaveText('Неизвестно');
      await expect(load.getByText('Распределено по датам',{exact:true}).locator('..')).toContainText('0 чел.-ч');
      await expect(summary).toContainText('Фонд не подтверждён.');
      await summary.scrollIntoViewIfNeeded();
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
      await page.screenshot({path:info.outputPath(`shift-${role}-${width}-unknown.png`),animations:'disabled'});
      const beforeScroll=await page.evaluate(()=>scrollY);
      const framesPromise=page.evaluate(()=>new Promise<number[]>(resolve=>{
        const times:number[]=[];let previous=performance.now();
        function frame(now:number){times.push(now-previous);previous=now;
          if(times.length<60)requestAnimationFrame(frame);else resolve(times.slice(1));}
        requestAnimationFrame(frame);
      }));
      await page.mouse.wheel(0,400);
      await expect.poll(()=>page.evaluate(()=>scrollY)).toBeGreaterThan(beforeScroll);
      const frames=await framesPromise;
      const p95=[...frames].sort((a,b)=>a-b)[Math.floor(frames.length*.95)];
      const metrics=JSON.stringify({
        role,width,height:900,coldReadyMs,filterMs,wheelWindowFrameP95Ms:p95,
        backend:'real temporary PostgreSQL',cpuThrottle:1,loads:loads.length,
        reference:{file:'9396b85e-de9a-818c-8009-0ed34bb58964',page:'45677a74-2a58-80ae-8009-0ed66a9ea09f'},
        limits:'Single local sample, not before/after or physical touch; live Penpot not available'
      });
      const metricsPath=info.outputPath('shift-read-metrics.json');
      await writeFile(metricsPath,metrics);
      await info.attach('shift-read-metrics',{contentType:'application/json',path:metricsPath});
      expect(errors).toEqual([]);expect(badResponses).toEqual([]);expect(writes).toEqual([]);
      expect(loads.length).toBeGreaterThanOrEqual(5);
    });
  });
}
