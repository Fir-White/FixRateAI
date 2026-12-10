import {randomUUID} from 'node:crypto';
import {expect,test,type Request} from '@playwright/test';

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
  await page.goto(`/procurement?draft=${record.draft_id}&plan_revision=1`);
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
  await expect(panel.getByRole('row').filter({hasText:'A · TESTONLY material A'}).filter({hasText:'Без модификации'})).toContainText('5 шт');
  await expect(panel.getByRole('row').filter({hasText:'A · TESTONLY material A'}).filter({hasText:'M2'})).toContainText('1 шт');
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
  await summary.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`demand-${width}-director.png`),animations:'disabled'});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  expect(errors).toEqual([]);expect(badResponses).toEqual([]);
});
