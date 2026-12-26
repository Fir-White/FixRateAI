import {randomUUID} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {expect,test,type Request} from '@playwright/test';

test.use({trace:'retain-on-failure'});

// Browser plugin not available. Production Playwright uses disposable local PG.
for(const width of [1440,768,390,320])test(`confirmed demand quantities prices lead time and retry ${width}px`,async({page,context},info)=>{
  const fixture=process.env.FIXRATE_COMMON_PLANNING_FIXTURE,password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!fixture||!password,'Requires isolated verify_web.py --procurement-ui');
  const scenario=JSON.parse(fixture!);
  expect(scenario.baseUrl).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/);
  await page.setViewportSize({width,height:900});
  const login=await context.request.post('/api/v1/auth/login',{data:{email:scenario.chiefEmail,password}});
  expect(login.ok()).toBe(true);
  const auth=await login.json(),headers={'X-CSRF-Token':auth.csrfToken},prefix='/api/v1/maintenance';
  const post=async(path:string,data:unknown)=>{
    const response=await context.request.post(prefix+path,{headers,data});
    expect(response.ok(),await response.text()).toBe(true);return response.json();
  };
  const input={kind:'portfolio',requirements:{starts_on:`${scenario.year}-01-01`,ends_on:`${scenario.year}-12-31`,
    include_regulations:true,binding_ids:[scenario.bindingId]},policy:{format_version:2,capacity_status:'unknown',
    capacity_confirmed:false,capacity_ref:'',access_status:'unknown',access_ref:''}};
  const preview=await post('/portfolio-plans/preview',input);
  expect(preview.can_save).toBe(true);
  const record=await post('/portfolio-plans',{input,preview_sha256:preview.input_sha256,idempotency_key:randomUUID(),
    title:`TESTONLY demand ${width}`,reason:'TESTONLY explicit synthetic demand context'});
  const assetId=preview.items[0].equipment_ids[0];
  const assetResponse=await context.request.get(`${prefix}/equipment/${assetId}`);
  expect(assetResponse.ok()).toBe(true);
  const asset=await assetResponse.json(),dateParts=new Intl.DateTimeFormat('en-CA',{timeZone:auth.profile.timezone,year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());
  const today=['year','month','day'].map(key=>dateParts.find(part=>part.type===key)!.value).join('-');
  const components:{component_id:string}[]=[];
  for(const number of [1,2])components.push(await post(`/equipment/${assetId}/components`,{
    position_code:`TESTONLY-${width}-${number}`,name:`TESTONLY component ${width}-${number}`,installed_on:today,
    usage_unit:'hour',initial_usage:'1600',resource_limit:'2160',resource_basis:'TESTONLY synthetic passport',
  }));
  const base=`${prefix}/procurement/${record.draft_id}/versions/1`,writePath=base+'/lines';
  const commands:unknown[]=[],errors:string[]=[],badResponses:string[]=[],consoleErrors:{url:string;text:string}[]=[];
  let lost:Request|null=null,allowed404=0,allowed408=0;
  page.on('pageerror',error=>errors.push(error.message));
  page.on('console',message=>{if(message.type()==='error')consoleErrors.push({url:message.location().url,text:message.text()});});
  page.on('request',request=>{if(new URL(request.url()).pathname===writePath&&request.method()==='PUT')commands.push(request.postDataJSON());});
  page.on('response',response=>{
    if(response.status()<400)return;
    const path=new URL(response.url()).pathname;
    if(response.status()===404&&path===base&&allowed404===0){allowed404++;return;}
    if(response.status()===408&&response.request()===lost&&allowed408===0){allowed408++;return;}
    badResponses.push(`${response.status()} ${path}`);
  });
  // Prepared synthetic fixture: this is a navigation regression, not clean first-run acceptance.
  await page.goto(`/planning?mode=requirements&portfolio=${record.draft_id}&portfolio_revision=1&portfolio_view=load`);
  const demandLink=page.getByRole('link',{name:'Открыть потребность по этой версии',exact:true});
  await expect(demandLink).toHaveAttribute('href',`/procurement?section=demand&draft=${record.draft_id}&plan_revision=1`);
  await demandLink.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`demand-${width}-navigation.png`),animations:'disabled'});
  await demandLink.click();
  await expect(page.getByRole('heading',{name:`TESTONLY demand ${width} · версия 1`})).toBeVisible();
  await expect(page.getByText('Потребность этой версии ещё не подтверждена',{exact:true})).toBeVisible();
  const panel=page.getByRole('region',{name:'Ведомость выбранной версии'}),sources=panel.getByRole('region',{name:'Источник потребности'});
  await sources.getByLabel('Вид источника').selectOption('component');
  await sources.getByRole('button',{name:`${asset.asset_code} · ${asset.name}`,exact:true}).click();
  const setDate=async(label:string,value:string)=>{
    await panel.getByRole('button',{name:label,exact:true}).click();
    const dialog=page.getByRole('dialog',{name:label,exact:true});
    await dialog.getByPlaceholder('ДД.ММ.ГГГГ').fill(value);
    await dialog.getByRole('button',{name:'Применить',exact:true}).click();
  };
  const fill=async(index:number,code:string,quantity:string,price:boolean,dated:boolean)=>{
    if(code!=='B')await sources.getByRole('button',{name:`Выбрать TESTONLY component ${width}-${index} · TESTONLY-${width}-${index}`,exact:true}).click();
    await panel.getByLabel('Код номенклатуры',{exact:true}).fill(code==='C'?'A':code);
    await panel.getByLabel('Наименование',{exact:true}).fill(`TESTONLY material ${code==='C'?'A':code}`);
    if(code==='C')await panel.getByLabel('Модификация',{exact:true}).fill('M2');
    await panel.getByLabel('Единица количества',{exact:true}).fill('шт');
    await panel.getByLabel('Количество',{exact:true}).fill(quantity);
    await panel.getByLabel('Основание количества',{exact:true}).fill(`TESTONLY reviewed source ${index}`);
    if(dated)await setDate('Дата потребности',`15.04.${scenario.year}`);
    if(price) {
      await panel.getByRole('checkbox',{name:'Цена известна, ввожу ручную оценку в рублях',exact:true}).check();
      await panel.getByLabel('Цена за единицу, ₽',{exact:true}).fill('100');
      await panel.getByLabel('Основание цены',{exact:true}).fill('TESTONLY manual previous purchase');
      await setDate('Дата цены',`01.01.${scenario.year}`);
      await panel.getByLabel('Срок поставки, календарных месяцев',{exact:true}).fill('1');
      await panel.getByLabel('День месяца закупки',{exact:true}).fill('1');
      await panel.getByLabel('Правило конца месяца',{exact:true}).selectOption('clip');
    }
    await panel.getByRole('checkbox',{name:'Подтверждаю источник, количество и сохранение ведомости без изменения ППР',exact:true}).check();
  };
  await fill(1,'A','2',true,true);
  await panel.getByRole('button',{name:'Подтвердить потребность',exact:true}).scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`demand-${width}-explicit.png`),animations:'disabled'});
  if(width===1440)await page.route(`**${writePath}`,async route=>{
    const result=await route.fetch();expect(result.ok()).toBe(true);expect((await result.json()).sheet_revision).toBe(1);
    lost=route.request();
    await route.fulfill({status:408,contentType:'application/json',body:JSON.stringify({detail:'TESTONLY demand lost after commit'})});
  },{times:1});
  await panel.getByRole('button',{name:'Подтвердить потребность',exact:true}).click();
  if(width===1440) {
    await expect(panel.getByRole('alert')).toContainText('TESTONLY demand lost after commit');
    await expect(panel.getByLabel('Количество',{exact:true})).toBeDisabled();
    await page.reload();
    await expect(panel.getByLabel('Количество',{exact:true})).toBeDisabled();
    const retry=panel.getByRole('button',{name:'Повторить ту же потребность',exact:true});
    await retry.scrollIntoViewIfNeeded();
    await page.screenshot({path:info.outputPath('demand-1440-restored-retry.png'),animations:'disabled'});
    await retry.click();
  }
  await expect(panel.getByRole('status',{name:'Результат подтверждения потребности'})).toHaveText('Потребность сохранена. ППР и наряды не изменены.');
  expect(commands).toHaveLength(width===1440?2:1);
  if(width===1440)expect(commands[1]).toEqual(commands[0]);
  const next=async(index:number,code:string,quantity:string,price:boolean,dated:boolean)=>{
    await panel.getByRole('button',{name:'Новая потребность',exact:true}).click();
    await panel.getByRole('button',{name:'Заменить ввод',exact:true}).click();
    // Existing source identities are locked. A new explicit demand unlocks the picker.
    await sources.getByLabel('Вид источника').selectOption(code==='B'?'occurrence':'component');
    if(code==='B') {
      const root=preview.items[0];
      await sources.getByRole('button',{name:`${root.operation_code} · ${root.title} · ${root.source_date}`,exact:true}).click();
    }
    await sources.getByRole('button',{name:`${asset.asset_code} · ${asset.name}`,exact:true}).click();
    await fill(index,code,quantity,price,dated);
    await panel.getByRole('button',{name:'Подтвердить потребность',exact:true}).click();
    await expect(panel.getByRole('status',{name:'Результат подтверждения потребности'})).toHaveText('Потребность сохранена. ППР и наряды не изменены.');
  };
  await next(2,'A','3',true,true);
  await next(1,'B','1',false,true);
  await next(2,'C','1',false,false);
  const summary=panel.getByRole('region',{name:'Итог всего горизонта'});
  await expect(summary).toContainText('500,00 ₽');
  await expect(summary).toContainText('Полный бюджет неизвестен: позиций без цены — 2.');
  await panel.getByLabel('Представление ведомости').selectOption('groups');
  const groupedA=panel.getByRole('row').filter({hasText:'A · TESTONLY material A'});
  // The old source rows can still be present during navigation/fetch.
  await expect(panel.getByRole('button',{name:'Показать источники',exact:true})).toHaveCount(3);
  const plainA=groupedA.filter({hasText:'Без модификации'});
  const modifiedA=groupedA.filter({hasText:'M2'});
  await expect(plainA).toHaveCount(1);
  await expect(modifiedA).toHaveCount(1);
  await expect(plainA.getByRole('cell',{name:'5 шт',exact:true})).toBeVisible();
  await expect(modifiedA.getByRole('cell',{name:'1 шт',exact:true})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await summary.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`demand-${width}-grouped.png`),animations:'disabled'});
  await panel.getByLabel('Представление ведомости').selectOption('lines');
  const target=panel.getByRole('row').filter({hasText:`TESTONLY component ${width}-1`}).filter({hasText:'A · TESTONLY material A'}).filter({hasText:'Без модификации'});
  await target.getByRole('button',{name:'Изменить A',exact:true}).click();
  await panel.getByRole('button',{name:'Заменить ввод',exact:true}).click();
  await panel.getByLabel('Срок поставки, календарных месяцев',{exact:true}).fill('2');
  await panel.getByRole('checkbox',{name:'Подтверждаю источник, количество и сохранение ведомости без изменения ППР',exact:true}).check();
  await panel.getByRole('button',{name:'Подтвердить потребность',exact:true}).click();
  await expect(panel.getByRole('status',{name:'Результат подтверждения потребности'})).toHaveText('Потребность сохранена. ППР и наряды не изменены.');
  const after=await context.request.get(base);
  expect(after.ok()).toBe(true);
  const sheet=await after.json();
  expect(sheet.sheet.revision).toBe(5);expect(sheet.total).toBe(4);
  expect(sheet.horizon_totals).toMatchObject({known_subtotal:'500.00',total_amount:null,missing_price_count:2,undated_count:1});
  const original=sheet.items.find((row:{source:{component_id?:string};item_code:string})=>row.source.component_id===components[0].component_id&&row.item_code==='A');
  expect(original.purchase_on).toBe(`${scenario.year}-02-01`);
  const history=await context.request.get(`${base}/history?source_key=${original.source_key}`);
  expect((await history.json()).items.map((row:{purchase_on:string})=>row.purchase_on)).toEqual([`${scenario.year}-02-01`,`${scenario.year}-03-01`]);
  await panel.getByLabel('Количество',{exact:true}).fill('2.0001');
  await panel.getByLabel('Представление ведомости').selectOption('groups');
  await page.goBack();
  await expect(panel.getByLabel('Количество',{exact:true})).toHaveValue('2.0001');
  await page.goForward();await page.reload();
  await expect(panel.getByLabel('Количество',{exact:true})).toHaveValue('2.0001');
  const beforeScroll=await page.evaluate(()=>scrollY);await page.mouse.wheel(0,500);
  await expect.poll(()=>page.evaluate(()=>scrollY)).not.toBe(beforeScroll);
  expect(errors).toEqual([]);expect(badResponses).toEqual([]);expect(allowed404).toBe(1);
  if(width===1440)expect(allowed408).toBe(1);
  for(const message of consoleErrors) {
    expect([base,writePath]).toContain(new URL(message.url).pathname);
    expect(message.text).toMatch(/^Failed to load resource: the server responded with a status of (404|408) /);
  }
  expect(consoleErrors).toHaveLength(width===1440?2:1);
  const reminderDetails=panel.locator('details').filter({has:page.locator('summary',{hasText:'Напоминания по ведомости'})});
  const openReminder=async()=>{
    if(!await reminderDetails.evaluate(node=>node.hasAttribute('open')))await reminderDetails.locator('summary').click();
  };
  await openReminder();
  await reminderDetails.getByRole('checkbox',{name:'Включить напоминания',exact:true}).check();
  await reminderDetails.getByLabel('Получатель напоминаний',{exact:true}).selectOption(auth.profile.userId);
  await reminderDetails.getByRole('button',{name:'Выбрать эту ведомость',exact:true}).click();
  await reminderDetails.getByRole('checkbox',{name:'Подтверждаю настройку и получателя напоминаний',exact:true}).check();
  const settingsPath=prefix+'/procurement/reminder-settings',settingsCommands:unknown[]=[];
  page.on('request',request=>{if(new URL(request.url()).pathname===settingsPath&&request.method()==='PUT')settingsCommands.push(request.postDataJSON());});
  let settingsLost:Request|null=null;
  if(width===1440)await page.route(`**${settingsPath}`,async route=>{
    const result=await route.fetch();expect(result.ok()).toBe(true);
    settingsLost=route.request();
    await route.fulfill({status:408,contentType:'application/json',body:JSON.stringify({detail:'TESTONLY reminder lost after commit'})});
  },{times:1});
  await reminderDetails.getByRole('button',{name:'Сохранить настройку напоминаний',exact:true}).click();
  if(width===1440) {
    await expect(reminderDetails.getByRole('alert')).toContainText('TESTONLY reminder lost after commit');
    await page.reload();await openReminder();
    await reminderDetails.getByRole('button',{name:'Повторить ту же настройку',exact:true}).click();
    expect(settingsCommands).toHaveLength(2);expect(settingsCommands[1]).toEqual(settingsCommands[0]);
  }
  await expect(reminderDetails.getByRole('status',{name:'Настройка напоминаний сохранена'})).toBeVisible();
  await expect(reminderDetails).toContainText('Напоминания включены');
  const dispatch=(now:string)=>{
    const python=process.env.FIXRATE_REMINDER_TEST_PYTHON;
    expect(python).toBeTruthy();expect(process.env.FIXRATE_REMINDER_TEST_DB).toBeTruthy();
    return JSON.parse(execFileSync(python!,['-B','-X','utf8','-m','tests.fixtures.configured_reminder_e2e',now],
      {cwd:'..',env:process.env,encoding:'utf8'}));
  };
  expect(dispatch(`${scenario.year}-02-01T08:00:00+00:00`).delivered).toBe(1);
  expect(dispatch(`${scenario.year}-02-01T08:00:00+00:00`).delivered).toBe(0);
  await page.reload();
  const bell=page.getByRole('button',{name:/^Уведомления, непрочитанных: /});
  await bell.click();
  const inbox=page.getByRole('dialog',{name:'Уведомления'});
  const sourceLink=inbox.locator(`a[href="/procurement?section=demand&draft=${record.draft_id}&plan_revision=1"]`);
  await expect(sourceLink).toHaveCount(1);
  await expect(sourceLink).toHaveAttribute('href',`/procurement?section=demand&draft=${record.draft_id}&plan_revision=1`);
  await sourceLink.click();
  await expect(page).toHaveURL(new RegExp(`draft=${record.draft_id}.*plan_revision=1`));
  await expect(summary).toContainText('500,00 ₽');
  await openReminder();
  await reminderDetails.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`demand-${width}-reminders.png`),animations:'disabled'});
  // Reminder settings do not mutate this sheet or create any orders.
  const settingsSaved=await context.request.get(settingsPath);
  expect((await settingsSaved.json()).settings.revision).toBe((settingsCommands[0] as {expected_revision:number}).expected_revision+1);
  // The injected settings 408 is the only extra permitted browser error.
  if(width===1440) {
    const injected=badResponses.findIndex(value=>value===`408 ${settingsPath}`);
    expect(injected).toBeGreaterThanOrEqual(0);badResponses.splice(injected,1);
    const consoleIndex=consoleErrors.findIndex(value=>new URL(value.url).pathname===settingsPath&&value.text.includes('408'));
    expect(consoleIndex).toBeGreaterThanOrEqual(0);consoleErrors.splice(consoleIndex,1);
    expect(settingsLost).not.toBeNull();
  }
  const componentPath=`${prefix}/registry/components/${components[0].component_id}`;
  const policy=await context.request.patch(componentPath,{headers,data:{expected_revision:1,
    name:`TESTONLY component ${width}-1`,part_number:null,serial_number:null,resource_limit:null,
    resource_basis:'TESTONLY explicit calendar reminder basis',idempotency_key:randomUUID(),
    calendar_resource:{format_version:1,unit:'month',count:6,anchor_on:`${scenario.year}-08-31`,month_end_rule:'clip'},
  }});
  expect(policy.ok(),await policy.text()).toBe(true);
  await page.goto(`/equipment/${assetId}?view=components`);
  const resource=page.locator('.ui-card').filter({has:page.getByRole('heading',{name:`TESTONLY component ${width}-1`,exact:true})});
  await resource.getByRole('button',{name:'Напоминание о замене',exact:true}).click();
  const componentReminder=resource.locator('details').filter({has:page.locator('summary',{hasText:'Напоминания о календарной замене'})});
  await componentReminder.locator('summary').click();
  await expect(componentReminder).toContainText('Дата напоминания неизвестна');
  await expect(componentReminder.getByLabel('Опережение, календарных месяцев')).toHaveValue('');
  await expect(componentReminder.getByLabel('День месяца напоминания')).toHaveValue('');
  await componentReminder.getByLabel('Включить напоминания',{exact:true}).check();
  await componentReminder.getByLabel('Получатель напоминаний',{exact:true}).selectOption(auth.profile.userId);
  await componentReminder.getByLabel('Опережение, календарных месяцев',{exact:true}).fill('1');
  await componentReminder.getByLabel('День месяца напоминания',{exact:true}).fill('31');
  await componentReminder.getByLabel('Конец месяца для напоминания',{exact:true}).selectOption('clip');
  await componentReminder.getByLabel('Подтверждаю настройку и получателя напоминаний',{exact:true}).check();
  await componentReminder.getByRole('button',{name:'Сохранить настройку напоминаний',exact:true}).click();
  await expect(componentReminder.getByRole('status',{name:'Настройка напоминаний сохранена'})).toBeVisible();
  const componentRead=await context.request.get(componentPath+'/reminder-settings');
  const leapDay=new Date(Date.UTC(scenario.year+1,2,0)).getUTCDate();
  expect((await componentRead.json()).estimate).toEqual({target_on:`${scenario.year+1}-02-${leapDay}`,
    reminder_on:`${scenario.year+1}-01-31`,reason:null});
  expect(dispatch(`${scenario.year+1}-01-31T08:00:00+00:00`).delivered).toBe(1);
  expect(dispatch(`${scenario.year+1}-01-31T08:00:00+00:00`).delivered).toBe(0);
  await page.reload();
  await page.getByRole('button',{name:/^Уведомления, непрочитанных: /}).click();
  // Procurement notice remains scoped to its version; select the component URL.
  const exactComponentLink=page.getByRole('dialog',{name:'Уведомления'}).locator(`a[href="/equipment/${assetId}?view=components&component=${components[0].component_id}"]`);
  await expect(exactComponentLink).toHaveCount(1);
  await exactComponentLink.click();
  await expect(page).toHaveURL(new RegExp(`view=components&component=${components[0].component_id}`));
  await expect(resource.getByRole('heading',{name:`TESTONLY component ${width}-1`,exact:true})).toBeVisible();
  await resource.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`demand-${width}-calendar-reminder.png`),animations:'disabled'});
  await page.goto(`/procurement?section=demand&draft=${record.draft_id}&plan_revision=1&demand_view=groups`);
  await expect(summary).toContainText('500,00 ₽');
  // Reuse existing legacy enrollment rights only in this synthetic fixture.
  // This does not grant director any mutation or add an admin bypass.
  expect(auth.profile.permissionProfile??'legacy').toBe('legacy');
  const enrollment=await post('/management/enrollment',{});
  const directorEmail=`demand-director-${randomUUID()}@example.test`;
  const registered=await context.request.post('/api/v1/auth/register',{data:{
    full_name:'TESTONLY demand director',email:directorEmail,password,company_code:enrollment.code,
  }});
  expect(registered.status()).toBe(201);
  const workforce=await context.request.get(prefix+'/management/workforce');
  expect(workforce.ok()).toBe(true);
  const application=(await workforce.json()).applications.find((row:{email:string})=>row.email===directorEmail);
  expect(application).toBeTruthy();
  await post(`/management/applications/${application.application_id}/decision`,{
    expected_revision:1,decision:'accepted',role:'director',is_active:true,employed_from:today,
  });
  const directorLogin=await context.request.post('/api/v1/auth/login',{data:{email:directorEmail,password}});
  expect(directorLogin.ok()).toBe(true);
  const director=await directorLogin.json();
  await page.reload();
  await expect(summary).toContainText('500,00 ₽');
  await expect(panel.getByRole('button',{name:'Подтвердить потребность',exact:true})).toHaveCount(0);
  await expect(panel.getByRole('region',{name:'Источник потребности'})).toHaveCount(0);
  const forbidden=await context.request.put(writePath,{headers:{'X-CSRF-Token':director.csrfToken},data:commands[0]});
  expect(forbidden.status()).toBe(403);
  const directorRead=await context.request.get(base);
  expect(directorRead.ok()).toBe(true);
  expect((await directorRead.json()).sheet.revision).toBe(5);
  await openReminder();
  await expect(reminderDetails).toContainText('Напоминания включены');
  await expect(reminderDetails.getByRole('button',{name:'Сохранить настройку напоминаний'})).toHaveCount(0);
  const settingsForbidden=await context.request.put(settingsPath,{headers:{'X-CSRF-Token':director.csrfToken},data:settingsCommands[0]});
  expect(settingsForbidden.status()).toBe(403);
  await summary.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`demand-${width}-director.png`),animations:'disabled'});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  expect(errors).toEqual([]);expect(badResponses).toEqual([]);
});
