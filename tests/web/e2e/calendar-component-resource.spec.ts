import {randomUUID} from 'node:crypto';
import {expect,test,type Request} from '@playwright/test';

// Browser plugin not available; use production Playwright on disposable local PostgreSQL.
for(const width of [1440,390])test(`calendar component resource ${width}px`,async({page,context,baseURL},info)=>{
  const password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!password||!baseURL||new URL(baseURL).hostname!=='127.0.0.1','Requires isolated verify_web.py');
  await page.setViewportSize({width,height:900});
  const auth=await context.request.post('/api/v1/auth/login',{data:{email:'fixrate-demo-chief_engineer@example.test',password}});
  expect(auth.ok()).toBe(true);
  const {csrfToken,profile}=await auth.json(),headers={'X-CSRF-Token':csrfToken};
  const registry=await context.request.get('/api/v1/maintenance/registry');
  expect(registry.ok()).toBe(true);
  const template=(await registry.json()).items.find((row:{equipment_type_id:string|null})=>row.equipment_type_id);
  expect(template).toBeTruthy();
  const today=new Intl.DateTimeFormat('en-CA',{timeZone:profile.timezone,year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  const day=(offset:number)=>new Date(Date.parse(`${today}T12:00:00Z`)+offset*86400000).toISOString().slice(0,10);
  const asset=await context.request.post('/api/v1/maintenance/equipment',{headers,data:{
    name:'TESTONLY calendar equipment',asset_code:`CAL-${randomUUID()}`,system_id:template.system_id,
    equipment_type_id:template.equipment_type_id,commissioned_on:day(-3),
  }});
  expect(asset.status()).toBe(201);
  const equipment=(await asset.json()).equipment_id,components=`/api/v1/maintenance/equipment/${equipment}/components`;
  const installed=await context.request.post(components,{headers,data:{
    position_code:'TESTONLY calendar position',name:'TESTONLY calendar filter',installed_on:day(-2),
    usage_unit:'hour',initial_usage:'1600',resource_limit:'2160',resource_basis:'TESTONLY meter passport',
  }});
  expect(installed.status()).toBe(201);
  const original=await installed.json(),path=`/api/v1/maintenance/registry/components/${original.component_id}`;
  const sibling=await context.request.post(components,{headers,data:{
    position_code:'TESTONLY sibling position',name:'TESTONLY sibling motor',installed_on:day(-2),
    usage_unit:'hour',initial_usage:'100',resource_limit:null,resource_basis:null,
  }});
  expect(sibling.status()).toBe(201);
  const commands:unknown[]=[],replacementCommands:unknown[]=[],errors:string[]=[],badResponses:string[]=[],consoleErrors:{url:string;text:string}[]=[];
  let lost:Request|null=null,allowed408=0;
  page.on('pageerror',error=>errors.push(error.message));
  page.on('console',message=>{if(message.type()==='error')consoleErrors.push({url:message.location().url,text:message.text()});});
  page.on('request',request=>{
    if(new URL(request.url()).pathname===path&&request.method()==='PATCH')commands.push(request.postDataJSON());
    if(new URL(request.url()).pathname===path+'/replace'&&request.method()==='POST')replacementCommands.push(request.postDataJSON());
  });
  page.on('response',response=>{
    if(response.status()<400)return;
    if(response.status()===408&&response.request()===lost&&allowed408===0){allowed408++;return;}
    badResponses.push(`${response.status()} ${new URL(response.url()).pathname}`);
  });
  await page.goto(`/equipment/${equipment}?view=components`);
  const panel=page.getByRole('region',{name:'Детали и наработка',exact:true});
  const card=panel.locator('.ui-card').filter({has:page.getByRole('heading',{name:'TESTONLY calendar filter',exact:true})});
  await expect(card).toContainText('560 ч');
  await expect(card).toContainText('Нужно два показания');
  await expect(card.locator('time')).toHaveCount(0);
  if(width===1440) {
    await card.getByRole('button',{name:'Заменить деталь',exact:true}).click();
    await card.getByLabel('Причина замены',{exact:true}).fill('TESTONLY saved replacement draft before resource');
    await card.getByLabel('Наработка при установке',{exact:true}).fill('0');
    await card.getByRole('button',{name:'Закрыть, сохранив ввод',exact:true}).click();
  }
  await card.getByRole('button',{name:'Параметры ресурса',exact:true}).click();
  await card.getByLabel('Учёт ресурса',{exact:true}).selectOption('calendar');
  await expect(card.getByLabel('Срок календарного ресурса')).toHaveValue('');
  const save=card.getByRole('button',{name:'Сохранить ресурс',exact:true});
  await expect(save).toBeDisabled();
  await card.getByLabel('Срок календарного ресурса').fill('6');
  await card.getByLabel('Единица календарного ресурса').selectOption('month');
  await card.getByLabel('Правило конца месяца').selectOption('clip');
  await card.getByLabel('Источник уточнённого норматива').fill('TESTONLY calendar six months');
  const date=card.getByRole('button',{name:'Опорная дата ресурса',exact:true});
  await expect(date).toHaveAttribute('data-value','');
  await date.click();
  const picker=page.getByRole('dialog',{name:'Опорная дата ресурса',exact:true});
  await picker.getByPlaceholder('ДД.ММ.ГГГГ').fill('15.01.2026');
  await picker.getByRole('button',{name:'Применить',exact:true}).click();
  await expect(date).toHaveAttribute('data-value','2026-01-15');
  await expect(save).toBeEnabled();
  await save.scrollIntoViewIfNeeded();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:info.outputPath(`calendar-resource-${width}-form.png`),animations:'disabled'});
  if(width===1440)await page.route(`**${path}`,async route=>{
    const response=await route.fetch();
    expect(response.ok()).toBe(true);expect((await response.json()).revision).toBe(2);
    lost=route.request();
    await route.fulfill({status:408,contentType:'application/json',body:JSON.stringify({detail:'TESTONLY calendar lost after commit'})});
  },{times:1});
  await save.click();
  if(width===1440){
    await expect(card.getByRole('alert')).toContainText('TESTONLY calendar lost after commit');
    await expect(card.getByLabel('Учёт ресурса',{exact:true})).toBeDisabled();
    await page.reload();
    await expect(card.getByLabel('Учёт ресурса',{exact:true})).toBeDisabled();
    await expect(card.getByRole('button',{name:'Повторить сохранение ресурса',exact:true})).toBeVisible();
    const otherSave=card.getByRole('button',{name:'Сохранить деталь',exact:true,includeHidden:true});
    await expect(otherSave).toBeDisabled();
    await expect(card.getByRole('button',{name:'Перечитать исходную деталь',exact:true,includeHidden:true})).toBeDisabled();
    await otherSave.evaluate(button=>button.closest('form')?.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true})));
    expect(replacementCommands).toEqual([]);
    // Saving B refreshes A to its already committed r2. A must retain its r1
    // uncertain command rather than remount or silently rebase its input.
    const other=panel.locator('.ui-card').filter({has:page.getByRole('heading',{name:'TESTONLY sibling motor',exact:true})});
    await other.getByRole('button',{name:'Внести наработку',exact:true}).click();
    await other.getByLabel('Суммарная наработка',{exact:true}).fill('101');
    await other.getByLabel('Примечание к показанию',{exact:true}).fill('TESTONLY sibling refresh');
    await other.getByRole('button',{name:'Сохранить показание',exact:true}).click();
    const retry=card.getByRole('button',{name:'Повторить сохранение ресурса',exact:true});
    await expect(retry).toBeEnabled();
    await retry.scrollIntoViewIfNeeded();
    await page.screenshot({path:info.outputPath('calendar-resource-1440-retry.png'),animations:'disabled'});
    await retry.click();
  }
  await expect(card.getByText('Календарная дата исчерпания:',{exact:false})).toBeVisible();
  await expect(card.locator('time')).toHaveAttribute('datetime','2026-07-15');
  expect(commands).toHaveLength(width===1440?2:1);
  if(width===1440)expect(commands[1]).toEqual(commands[0]);
   const current=(await (await context.request.get(components)).json()).find((row:{component_id:string})=>row.component_id===original.component_id);
  expect(current.revision).toBe(2);
  expect(current.calendar_resource).toEqual({format_version:1,unit:'month',count:6,anchor_on:'2026-01-15',month_end_rule:'clip'});
  expect(current.resource_limit).toBeNull();expect(current.remaining_usage).toBeNull();
  expect(current.current_usage).toBe('1600.000');expect(current.readings).toEqual(original.readings);
  await page.reload();
  await expect(card.locator('time')).toHaveAttribute('datetime','2026-07-15');
  await card.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`calendar-resource-${width}-saved.png`),animations:'disabled'});
  expect(errors).toEqual([]);expect(badResponses).toEqual([]);expect(replacementCommands).toEqual([]);
  if(width===1440){
    expect(allowed408).toBe(1);expect(consoleErrors).toHaveLength(1);
    expect(consoleErrors[0].url).toBe(new URL(path,baseURL).href);
    expect(consoleErrors[0].text).toMatch(/^Failed to load resource: the server responded with a status of 408 \([^)]+\)$/);
  }else expect(consoleErrors).toEqual([]);
});
