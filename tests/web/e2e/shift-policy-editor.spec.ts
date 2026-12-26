import {expect,test} from '@playwright/test';
import {writeFile} from 'node:fs/promises';
import {expectedPolicyFailure} from './expectedPolicyFailure';

// Browser plugin not available: repository production runner, disposable local PostgreSQL.
// Deliberately separate from the read-only suite and its unchanged SQL oracle.
for(const [index,width] of [1440,768,390,320].entries()){
  test.describe(`shift editor ${width}px`,()=>{
    test.use({viewport:{width,height:900},hasTouch:width<600});
    test('shift policy editor saves exact revisions and new UI portfolios',async({page,context},info)=>{
      const raw=process.env.FIXRATE_SHIFT_POLICY_EDITOR_FIXTURE,password=process.env.FIXRATE_TEST_PASSWORD;
      test.skip(!raw||!password,'Requires verify_web.py --shift-policy-editor and disposable PostgreSQL');
      const f=JSON.parse(raw!),expectedRevision=index+2,planned=870-index*10;
      expect((await context.request.post('/api/v1/auth/login',{data:{email:f.chiefEmail,password}})).ok()).toBe(true);
      const errors:string[]=[],unexpectedResponses:string[]=[],policyBodies:unknown[]=[],creations:unknown[]=[],otherWrites:string[]=[];
      let lostResponse:ReturnType<typeof expectedPolicyFailure>|null=null;
      page.on('pageerror',error=>errors.push(error.message));
      page.on('console',message=>{
        if(message.type()==='error'&&!lostResponse?.console(message.location().url,message.text()))errors.push(message.text());
      });
      page.on('response',response=>{
        if(response.status()<400)return;
        if(lostResponse?.response(response.request(),response.status()))return;
        unexpectedResponses.push(`${response.status()} ${new URL(response.url()).pathname}`);
      });
      page.on('request',request=>{
        const path=new URL(request.url()).pathname;
        if(!path.startsWith('/api/v1/maintenance/')||['GET','HEAD','OPTIONS'].includes(request.method()))return;
        if(request.method()==='POST'&&path===`/api/v1/maintenance/draft-plans/${f.draftId}/policy`){
          policyBodies.push(request.postDataJSON());return;
        }
        if(request.method()==='POST'&&path==='/api/v1/maintenance/portfolio-plans'){
          creations.push(request.postDataJSON());return;
        }
        if(request.method()==='POST'&&(path.endsWith('/load-preview')||[
          '/api/v1/maintenance/planning-requirements/preview','/api/v1/maintenance/portfolio-plans/preview'].includes(path)))return;
        otherWrites.push(`${request.method()} ${path}`);
      });
      const start=Date.now();
      await page.goto(`/planning?mode=requirements&portfolio=${f.draftId}&portfolio_revision=${expectedRevision}&portfolio_view=work`);
      await expect(page.getByRole('heading',{name:'Планирование ТО',exact:true})).toBeVisible();
      expect(await page.title()).toMatch(/FixRate/i);
      const saved=page.getByRole('region',{name:'Сохранённая версия плана',exact:true});
      const policy=saved.getByRole('region',{name:'Параметры расчёта и доступ объекта',exact:true});
      const open=policy.getByRole('button',{name:'Изменить условия расчёта',exact:true});
      if(width<600)await open.tap();else{await open.focus();await page.keyboard.press('Enter');}
      const readyMs=Date.now()-start;
      await expect(policy.getByLabel('Способ учёта ёмкости')).toHaveValue('shift');
      await expect(policy.getByLabel('Учётный фонд на смену, мин')).toHaveValue('1320');
      await expect(policy.getByLabel('Плановый фонд на смену, мин')).toHaveValue(String(index===0?880:planned+10));
      await policy.scrollIntoViewIfNeeded();
      await page.screenshot({path:info.outputPath(`editor-${width}-before.png`),animations:'disabled'});
      await policy.getByLabel('Причина изменения условий').fill(`TESTONLY shift policy ${width}`);
      await policy.getByLabel('Способ учёта ёмкости').selectOption('daily');
      await policy.getByLabel('Полезная ёмкость сотрудника за 24 часа присутствия').fill('8.5');
      await policy.getByLabel('Способ учёта ёмкости').selectOption('shift');
      await expect(policy.getByLabel('Учётный фонд на смену, мин')).toHaveValue('1320');
      const save=policy.getByRole('button',{name:'Сохранить условия новой версией',exact:true});
      const editStart=Date.now();
      for(const value of ['', '1e3', '1321','1.5']){
        await policy.getByLabel('Плановый фонд на смену, мин').fill(value);
        await expect(save).toBeDisabled();
        await expect(policy.getByLabel('Плановый фонд на смену, мин')).toHaveAttribute('aria-invalid','true');
      }
      await expect(policy.getByLabel('Резерв на смену')).toHaveText('Не определён');
      await expect(policy.getByRole('alert',{name:'Ошибки условий расчёта'})).toContainText('Исправьте условия расчёта');
      await expect(policy.getByLabel('Режим доступа к объекту')).toHaveValue('unrestricted');
      await expect(policy.getByLabel('Режим доступа к объекту').locator('option:checked')).toHaveText('Без ограничений');
      await expect(policy.getByLabel('Статус доступа к объекту')).toHaveValue('confirmed');
      expect(policyBodies).toHaveLength(0);
      await policy.getByLabel('Плановый фонд на смену, мин').evaluate(element=>element.scrollIntoView({block:'center'}));
      await page.screenshot({path:info.outputPath(`editor-${width}-invalid.png`),animations:'disabled'});
      await policy.getByRole('alert',{name:'Ошибки условий расчёта'}).scrollIntoViewIfNeeded();
      await page.screenshot({path:info.outputPath(`editor-${width}-error-summary.png`),animations:'disabled'});
      await policy.getByLabel('Плановый фонд на смену, мин').fill(String(planned));
      await expect(policy.getByLabel('Статус полезной ёмкости')).toHaveValue('provisional');
      await expect(policy.getByLabel('Резерв на смену')).toHaveText(`${1320-planned} мин`);
      await policy.getByLabel('Статус полезной ёмкости').selectOption('confirmed');
      const editMs=Date.now()-editStart;
      await expect(save).toBeEnabled();
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
      await save.scrollIntoViewIfNeeded();
      await page.screenshot({path:info.outputPath(`editor-${width}-ready.png`),animations:'disabled'});
      if(index===0){
        await page.route(`**/api/v1/maintenance/draft-plans/${f.draftId}/policy`,async route=>{
          if(route.request().method()!=='POST')return route.continue();
          const response=await route.fetch();
          expect(response.ok()).toBe(true);
          expect((await response.json()).revision).toBe(3);
          lostResponse=expectedPolicyFailure(route.request());
          await route.fulfill({status:408,contentType:'application/json',body:JSON.stringify({detail:'TESTONLY response lost after commit'})});
        },{times:1});
      }
      if(width<600)await save.tap();else{await save.focus();await expect(save).toBeFocused();await page.keyboard.press('Enter');}
      if(index===0){
        await expect(policy.getByRole('alert')).toContainText('TESTONLY response lost after commit');
        await expect(policy.getByLabel('Способ учёта ёмкости')).toBeDisabled();
        await expect(policy.getByLabel('Причина изменения условий')).toHaveValue(`TESTONLY shift policy ${width}`);
        await policy.getByRole('button',{name:'Свернуть параметры',exact:true}).click();
        await policy.getByRole('button',{name:'Изменить условия расчёта',exact:true}).click();
        await expect(policy.getByLabel('Плановый фонд на смену, мин')).toHaveValue(String(planned));
        await policy.getByRole('button',{name:'Повторить ту же попытку сохранения',exact:true}).scrollIntoViewIfNeeded();
        await page.screenshot({path:info.outputPath('editor-1440-uncertain.png'),animations:'disabled'});
        await policy.getByRole('button',{name:'Повторить ту же попытку сохранения',exact:true}).click();
      }
      await expect(page).toHaveURL(new RegExp(`portfolio_revision=${expectedRevision+1}`));
      await expect(policy).toContainText(`плановый — ${planned} мин`);
      expect(policyBodies).toHaveLength(index===0?2:1);
      if(index===0)expect(policyBodies[1]).toEqual(policyBodies[0]);
      await saved.getByRole('navigation',{name:'Этапы работы с планом'}).getByRole('button',{name:'Нагрузка',exact:true}).click();
      const budget=page.getByRole('group',{name:'Сменный фонд всей версии',exact:true});
      const fact=(label:string)=>budget.getByText(label,{exact:true}).locator('..').locator('dd');
      await expect(fact('Доступно до размещения')).toHaveText(`${planned} мин`);
      await expect(fact('Размещённые интервалы')).toHaveText('840 мин');
      await expect(fact('Остаток фонда')).toHaveText(`${planned-840} мин`);
      await budget.scrollIntoViewIfNeeded();
      await page.screenshot({path:info.outputPath(`editor-${width}-saved-load.png`),animations:'disabled'});
      await page.reload();
      await expect(fact('Остаток фонда')).toHaveText(`${planned-840} мин`);

      await page.goto('/planning?mode=requirements');
      async function chooseDate(label:string,value:string){
        const trigger=page.getByRole('button',{name:label,exact:true});
        await trigger.click();
        const picker=page.getByRole('dialog',{name:label,exact:true});
        await picker.getByPlaceholder('ДД.ММ.ГГГГ').fill(value.split('-').reverse().join('.'));
        await picker.getByRole('button',{name:'Применить',exact:true}).click();
        await expect(trigger).toHaveAttribute('data-value',value);
      }
      await chooseDate('Начало периода обязательств',f.firstDay);
      await chooseDate('Конец периода обязательств',f.secondDay);
      await page.getByRole('button',{name:'Рассчитать план обслуживания',exact:true}).click();
      const create=page.getByRole('region',{name:'Сохранение общего состава',exact:true});
      await create.locator('summary').filter({hasText:'Условия расчёта: полезное время и доступ'}).click();
      await expect(create.getByLabel('Способ учёта ёмкости')).toHaveValue('unknown');
      await create.getByLabel('Способ учёта ёмкости').selectOption('shift');
      await expect(create.getByLabel('Учётный фонд на смену, мин')).toHaveValue('');
      await expect(create.getByRole('button',{name:'Проверить общий черновик'})).toBeDisabled();
      await create.getByLabel('Учётный фонд на смену, мин').fill('600');
      await create.getByLabel('Плановый фонд на смену, мин').fill('450');
      await create.getByRole('checkbox',{name:'Учитывать все известные интервалы занятости, включая завершённые'}).check();
      await create.getByLabel('Источник политики ёмкости').fill('TESTONLY explicit UI funds');
      await create.getByLabel('Статус полезной ёмкости').selectOption('confirmed');
      await create.getByLabel('Режим доступа к объекту').selectOption('unrestricted');
      await create.getByLabel('Основание режима доступа').fill('TESTONLY UI access');
      await create.getByLabel('Статус доступа к объекту').selectOption('confirmed');
      const preview=()=>create.getByRole('button',{name:'Проверить общий черновик',exact:true});
      await preview().click();
      await create.getByLabel('Название общего плана').fill(`TESTONLY shift editor${width}`);
      await create.getByLabel('Основание общего плана').fill(`TESTONLY shift create ${width}`);
      await create.getByLabel('Плановый фонд на смену, мин').fill('451');
      await expect(create.getByRole('button',{name:'Сохранить общий план',exact:true})).toHaveCount(0);
      await create.getByLabel('Плановый фонд на смену, мин').fill('450');
      await create.getByLabel('Статус полезной ёмкости').selectOption('confirmed');
      await preview().click();
      await expect(create.getByLabel('Название общего плана')).toHaveValue(`TESTONLY shift editor${width}`);
      await expect(create.getByLabel('Основание общего плана')).toHaveValue(`TESTONLY shift create ${width}`);
      await create.getByRole('button',{name:'Сохранить общий план',exact:true}).scrollIntoViewIfNeeded();
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
      await page.screenshot({path:info.outputPath(`editor-${width}-create-ready.png`),animations:'disabled'});
      const createdResponse=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/v1/maintenance/portfolio-plans'&&r.request().method()==='POST');
      await create.getByRole('button',{name:'Сохранить общий план',exact:true}).click();
      const receipt=await createdResponse;
      expect(receipt.ok()).toBe(true);
      const newPlan=await receipt.json();
      await expect(page).toHaveURL(new RegExp(`portfolio=${newPlan.draft_id}`));
      await expect(page).toHaveURL(/portfolio_revision=1/);
      expect(creations).toHaveLength(1);
      await saved.getByRole('navigation',{name:'Этапы работы с планом'}).getByRole('button',{name:'Нагрузка',exact:true}).click();
      await expect(fact('Доступно до размещения')).toHaveText('450 мин');
      await expect(fact('Размещённые интервалы')).toHaveText('0 мин');
      await expect(fact('Остаток фонда')).toHaveText('450 мин');
      await page.reload();
      await expect(fact('Остаток фонда')).toHaveText('450 мин');
      await budget.scrollIntoViewIfNeeded();
      await page.screenshot({path:info.outputPath(`editor-${width}-created-load.png`),animations:'disabled'});

      expect((await context.request.post('/api/v1/auth/login',{data:{email:f.directorEmail,password}})).ok()).toBe(true);
      await page.goto(`/planning?mode=requirements&portfolio=${newPlan.draft_id}&portfolio_revision=1&portfolio_view=work`);
      await expect(saved).toContainText('У вас нет права изменять планы.');
      await expect(policy.getByRole('button',{name:'Изменить условия расчёта',exact:true})).toHaveCount(0);
      await expect(policy.getByRole('textbox')).toHaveCount(0);
      const csrf=(await context.cookies()).find(cookie=>cookie.name==='fixrate_csrf');
      expect(csrf).toBeDefined();
      const denied=await context.request.post(`/api/v1/maintenance/draft-plans/${newPlan.draft_id}/policy`,{
        headers:{'X-CSRF-Token':csrf!.value},
        data:{expected_revision:1,idempotency_key:crypto.randomUUID(),reason:'TESTONLY director denied',
          policy:(creations[0] as {input:{policy:unknown}}).input.policy}});
      expect(denied.status()).toBe(403);
      await policy.scrollIntoViewIfNeeded();
      await page.screenshot({path:info.outputPath(`editor-${width}-director.png`),animations:'disabled'});
      expect(errors).toEqual([]);expect(unexpectedResponses).toEqual([]);expect(otherWrites).toEqual([]);
      await writeFile(info.outputPath('shift-editor-metrics.json'),JSON.stringify({
        width,height:900,readyMs,rawEditMs:editMs,policyRequests:policyBodies.length,creates:creations.length,
        temporaryPostgreSQL:true,limits:'Synthetic local sample; no live Penpot parity or physical touch UAT',
      },null,2));
    });
  });
}
