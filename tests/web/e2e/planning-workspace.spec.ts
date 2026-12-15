import {test,expect} from '@playwright/test';
import {execFileSync} from 'node:child_process';
import {delimiter,resolve} from 'node:path';

for(const width of [1440,390])test(`durable preparation without an invented year ${width}px`,async({page,context},info)=>{
  test.skip(!process.env.FIXRATE_BASE_URL,'Use the isolated production runner');
  await page.setViewportSize({width,height:900});
  const errors:string[]=[];
  page.on('pageerror',error=>errors.push(error.message));
  const title=`Подготовка ${width} ${Date.now()}`;
  await page.goto('/login');
  await page.getByLabel('Email',{exact:true}).fill('fixrate-demo-chief_engineer@example.test');
  await page.getByLabel('Пароль',{exact:true}).fill(process.env.FIXRATE_TEST_PASSWORD!);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
  await page.goto('/planning?mode=workspace');
  await expect(page.getByRole('heading',{name:'Подготовить обслуживание',exact:true})).toBeVisible();
  await expect(page.getByLabel('Подтверждённый год',{exact:true})).toHaveCount(0);
  await page.getByLabel('Название подготовки',{exact:true}).fill(title);
  const creation=page.waitForResponse(response=>response.request().method()==='POST'&&response.url().endsWith('/planning-workspaces'));
  await page.getByRole('button',{name:'Создать подготовку',exact:true}).click();
  const created=await creation;
  expect(created.status()).toBe(201);
  expect(created.request().postDataJSON().period).toBeNull();
  expect(created.request().headers()['x-expected-site-id']).toBe((await created.json()).site_id);
  expect(created.request().postDataJSON().source_refs).toEqual([]);
  await expect(page).toHaveURL(/workspace=[0-9a-f-]{36}/);
  const savedUrl=page.url();
  await expect(page.getByRole('heading',{name:title,exact:true})).toBeVisible();
  const unknown=page.waitForResponse(response=>response.url().endsWith('/composition-preview'));
  await page.getByRole('button',{name:'Проверить выбранный состав',exact:true}).click();
  expect((await unknown).status()).toBe(422);
  await expect(page.getByRole('alert')).toContainText('год и месяц');
  await page.reload();
  await expect(page.getByRole('heading',{name:title,exact:true})).toBeVisible();
  await expect(page.getByLabel('Период подготовки',{exact:true})).toHaveValue('unknown');
  await page.getByLabel('Период подготовки',{exact:true}).selectOption('month');
  await page.getByLabel('Подтверждённый год',{exact:true}).fill('2028');
  await page.getByLabel('Месяц подготовки',{exact:true}).selectOption('2');
  const update=page.waitForResponse(response=>response.request().method()==='PATCH'&&response.url().includes('/planning-workspaces/'));
  await page.getByRole('button',{name:'Сохранить подготовку',exact:true}).click();
  expect((await update).status()).toBe(200);
  await expect(page.getByRole('status').filter({hasText:'Подготовка сохранена на сервере'})).toBeVisible();
  await page.reload();
  await expect(page.getByLabel('Подтверждённый год',{exact:true})).toHaveValue('2028');
  await expect(page.getByLabel('Месяц подготовки',{exact:true})).toHaveValue('2');
  await expect(page.getByRole('button',{name:'Сохранить подготовку',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:'Все подготовки',exact:true}).click();
  await page.getByRole('button').filter({hasText:title}).click();
  await expect(page).toHaveURL(savedUrl);
  await expect(page.getByText('Нормативный состав ещё не сформирован.',{exact:false})).toBeVisible();
  const navigation=page.getByRole('navigation',{name:'Навигация планирования'});
  await navigation.locator('summary').click();
  await navigation.getByRole('link',{name:'Состав работ по регламентам',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Что нужно обслужить в выбранном периоде',exact:true})).toBeVisible();
  await page.goto(savedUrl);
  await navigation.locator('summary').click();
  await navigation.getByRole('link',{name:'Подготовка из регламентов Excel',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Файлы для графика ППР',exact:true})).toBeVisible();
  await page.goto(savedUrl);
  await expect(page.getByRole('heading',{name:title,exact:true})).toBeVisible();
  const other=await context.newPage();
  await other.goto(savedUrl);
  await other.getByLabel('Название подготовки',{exact:true}).fill(title+' другая вкладка');
  await other.getByRole('button',{name:'Сохранить подготовку',exact:true}).click();
  await expect(other.getByRole('heading',{name:title+' другая вкладка',exact:true})).toBeVisible();
  await other.close();
  await page.getByLabel('Название подготовки',{exact:true}).fill(title+' мой ввод');
  await page.getByRole('button',{name:'Сохранить подготовку',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('из-за конфликта');
  await page.screenshot({path:info.outputPath(`conflict-before-reload-${width}.png`),fullPage:true});
  await page.getByRole('button',{name:'Сверить сохранённую версию',exact:true}).click({timeout:8000});
  await expect(page.getByRole('heading',{name:title+' другая вкладка',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Вернуть мой ввод для сверки',exact:true}).click();
  await expect(page.getByLabel('Название подготовки',{exact:true})).toHaveValue(title+' мой ввод');
  await page.getByRole('button',{name:'Сохранить подготовку',exact:true}).click();
  await expect(page.getByRole('heading',{name:title+' мой ввод',exact:true})).toBeVisible();
  await page.getByRole('link',{name:'Загрузить исходный Excel',exact:true}).click();
  await expect(page).toHaveURL(/\/planning\/upload\?workspace=/);
  const buffer=Buffer.from(execFileSync(process.env.PYTHON_EXECUTABLE??'python',['-c',
    'from app.catalog_excel import write_workbook;from base64 import b64encode;import sys;print(b64encode(write_workbook({"Лист":[["Источник",sys.argv[1]]]})).decode())',title],{
      env:{...process.env,PYTHONPATH:[resolve('..','backend'),process.env.PYTHONPATH].filter(Boolean).join(delimiter)},
    }).toString().trim(),'base64');
  const uploadFile={name:`Источник ${width}.xlsx`,mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer};
  await page.getByLabel('Исходный XLSX',{exact:true}).setInputFiles(uploadFile);
  await page.getByLabel('Использовать документ как',{exact:true}).selectOption('other');
  let uploads=0;
  page.on('request',request=>{if(request.method()==='POST'&&request.url().endsWith('/workbooks'))uploads++;});
  const uploadResponse=page.waitForResponse(response=>response.request().method()==='POST'&&response.url().endsWith('/workbooks'));
  await page.getByRole('button',{name:'Перейти к проверке',exact:true}).click();
  const book=await (await uploadResponse).json();
  await expect(page.getByRole('button',{name:`Прикрепить V${book.version} к подготовке`,exact:true})).toBeVisible();
  const attempts:unknown[]=[];
  await page.route('**/planning-workspaces/*',async route=>{
    if(route.request().method()!=='PATCH')return route.continue();
    attempts.push(route.request().postDataJSON());
    if(attempts.length===1){const response=await route.fetch();expect(response.status()).toBe(200);return route.abort('failed');}
    return route.continue();
  });
  await page.getByRole('button',{name:`Прикрепить V${book.version} к подготовке`,exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('Файл сохранён, прикрепление не подтверждено.');
  await page.getByRole('button',{name:'Повторить только прикрепление',exact:true}).click();
  await expect(page.getByText(`Версия V${book.version} прикреплена к подготовке.`,{exact:true})).toBeVisible();
  expect(attempts).toHaveLength(2);expect(attempts[1]).toEqual(attempts[0]);
  expect(uploads).toBe(1);
  await page.reload();
  await expect(page.getByText(`Версия V${book.version} прикреплена к подготовке.`,{exact:true})).toBeVisible();
  await page.getByRole('link',{name:'Вернуться к подготовке обслуживания',exact:true}).click();
  await expect(page).toHaveURL(savedUrl);
  await expect(page.getByRole('heading',{name:'Исходные документы · 1',exact:true})).toBeVisible();
  const unselected=page.waitForResponse(response=>response.url().endsWith('/composition-preview'));
  await page.getByRole('button',{name:'Проверить выбранный состав',exact:true}).click();
  expect((await unselected).status()).toBe(422);
  await expect(page.getByRole('alert')).toContainText('Выберите точный лист');
  await page.getByRole('link',{name:'Загрузить исходный Excel',exact:true}).click();
  await page.getByLabel('Исходный XLSX',{exact:true}).setInputFiles(uploadFile);
  await page.getByRole('button',{name:'Перейти к проверке',exact:true}).click();
  await page.getByRole('button',{name:'Открыть сохранённую книгу',exact:true}).click();
  await expect(page.getByText(`Версия V${book.version} прикреплена к подготовке.`,{exact:true})).toBeVisible();
  expect(attempts).toHaveLength(2);
  await page.getByRole('link',{name:'Вернуться к подготовке обслуживания',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Исходные документы · 1',exact:true})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  expect(errors).toEqual([]);
  await page.screenshot({path:info.outputPath(`preparation-${width}.png`),fullPage:true});
});

for(const width of [1440,390])test(`exact workspace month to durable plan and load ${width}px`,async({page,context},info)=>{
  test.skip(!process.env.FIXRATE_BASE_URL,'Use the isolated production runner');
  await page.setViewportSize({width,height:900});
  const signed=await context.request.post('/api/v1/auth/login',{data:{
    email:'fixrate-demo-chief_engineer@example.test',password:process.env.FIXRATE_TEST_PASSWORD}});
  expect(signed.ok()).toBe(true);
  const headers={'X-CSRF-Token':(await signed.json()).csrfToken},prefix='/api/v1/maintenance',marker=`TEST-SCOPE-${width}-${Date.now()}`;
  const catalog=await (await context.request.get(prefix+'/management/catalog')).json();
  const assetResponse=await context.request.post(prefix+'/equipment',{headers,data:{
    system_id:catalog.systems[0].id,equipment_type_id:null,asset_code:marker,name:marker,commissioned_on:'2026-01-01'}});
  expect(assetResponse.status()).toBe(201);
  const asset=await assetResponse.json();
  const service=await context.request.post(`${prefix}/equipment/${asset.equipment_id}/service-configurations`,{headers,data:{
    code:marker,title:'TEST нормативная операция',instructions:'TEST ONLY synthetic scope',maintenance_type:'ТО2',
    pattern:{frequency:'dates',anchor_date:'2030-01-15',dates:['2030-01-15'],weekend_policy:'none'},valid_from:'2030-01-15',
    crew_size:2,norm_value:'2.000',norm_unit:'person_hour',duration_minutes:60,qualification_ids:[],
    checklist:[{text:'TEST ONLY check'}],allowed_lead_days:0,enabled:true,methodology_ref:'TEST ONLY fixture methodology',
  }});
  expect(service.status()).toBe(201);
  const buffer=Buffer.from(execFileSync(process.env.PYTHON_EXECUTABLE??'python',['-c',
    'from tests.backend.test_workbook_source_links import _source;from base64 import b64encode;from io import BytesIO;from zipfile import ZipFile;import sys;p=BytesIO(_source(extra=74));z=ZipFile(p,"a");z.comment=sys.argv[1].encode();z.close();print(b64encode(p.getvalue()).decode())',marker],{
      env:{...process.env,PYTHONPATH:[resolve('..','backend'),resolve('..'),process.env.PYTHONPATH].filter(Boolean).join(delimiter)},
    }).toString().trim(),'base64');
  const filename=marker+'.xlsx';
  const uploaded=await context.request.post(prefix+'/workbooks',{headers,multipart:{
    document_type:'maintenance_schedule',file:{name:filename,mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer}}});
  expect(uploaded.status()).toBe(201);
  const book=await uploaded.json(),links=`${prefix}/workbooks/${book.book_id}/versions/${book.version}/preparation/row-links`;
  const choices=await (await context.request.get(links+'?'+new URLSearchParams({checked_on:'2030-01-15',q:marker}))).json();
  expect(choices.items).toHaveLength(1);
  const choice=choices.items[0],target=Object.fromEntries(['binding_id','binding_revision','equipment_id','maintenance_rule_id','operation_template_id','regulation_edition_id'].map(key=>[key,choice[key]]));
  const linked=await context.request.post(links,{headers,data:{
    expected_revision:0,source_sha256:book.sha256,sheet:'Январь',checked_on:'2030-01-15',reason:'TEST ONLY explicit source scope',
    request_id:crypto.randomUUID(),manual:{axis:'operations',header_row:1,title_column:'B',columns:{norm:'E'}},
    rows:Array.from({length:77},(_,index)=>index+3).map(row=>({row,header_row:1,address:`B${row}`,target})),
  }});
  expect(linked.status()).toBe(200);
  const errors:string[]=[],liveWrites:string[]=[];
  page.on('pageerror',error=>errors.push(error.message));
  page.on('request',request=>{if(request.method()==='POST'&&/\/(publication-proposals|schedule-plans|assignments|work-orders)(\/|$)/.test(new URL(request.url()).pathname))liveWrites.push(request.url());});
  // Only test setup above uses API fixtures; the complete preparation/save flow below uses the UI.
  await page.goto('/planning?mode=workspace');
  await page.getByLabel('Название подготовки',{exact:true}).fill(marker);
  await page.getByLabel('Период подготовки',{exact:true}).selectOption('month');
  await page.getByLabel('Подтверждённый год',{exact:true}).fill('2030');
  await page.getByLabel('Месяц подготовки',{exact:true}).selectOption('1');
  await page.getByRole('button',{name:'Создать подготовку',exact:true}).click();
  await expect(page.getByRole('heading',{name:marker,exact:true})).toBeVisible();
  const workspaceUrl=page.url();
  await page.getByRole('button',{name:'Выбрать сохранённую книгу',exact:true}).click();
  await page.getByRole('listitem').filter({hasText:filename}).getByRole('button',{name:`Прикрепить V${book.version}`,exact:true}).click();
  await page.getByRole('button',{name:'Выбрать строки для расчёта',exact:true}).click();
  await page.getByLabel('Лист источника',{exact:true}).selectOption('Январь');
  await page.getByRole('checkbox',{name:/Строка 3 · B3/}).check();
  await page.getByRole('button',{name:'Выбрать строки для расчёта',exact:true}).click();
  await page.getByRole('button',{name:'Выбрать строки для расчёта',exact:true}).click();
  await expect(page.getByRole('checkbox',{name:/Строка 3 · B3/})).toBeChecked();
  await page.getByRole('button',{name:'Следующие строки источника',exact:true}).click();
  await page.getByRole('checkbox',{name:/Строка 79 · B79/}).check();
  await page.getByRole('button',{name:'Сохранить выбранные строки',exact:true}).click();
  await expect(page.getByText('Сохранено строк: 2.',{exact:false})).toBeVisible();
  await page.reload();
  await expect(page.getByText('Сохранено строк: 2.',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:'Проверить выбранный состав',exact:true}).click();
  await expect(page.getByRole('list',{name:'Работы выбранного месяца'}).getByRole('listitem')).toHaveCount(1);
  await expect(page.getByText('Выбрано строк: 2. Уникальных привязок: 1.',{exact:true})).toBeVisible();
  const save=page.getByRole('region',{name:'Сохранение общего состава'});
  await save.getByRole('button',{name:'Проверить общий черновик',exact:true}).click();
  await save.getByLabel('Название общего плана',{exact:true}).fill(marker+' план');
  await save.getByLabel('Основание общего плана',{exact:true}).fill('TEST ONLY checked scope');
  await save.getByRole('button',{name:'Сохранить месячный черновик',exact:true}).click();
  const open=page.getByRole('link',{name:'Открыть месячный план, распределение и нагрузку',exact:true});
  await expect(open).toBeVisible();
  const planPath=(await open.getAttribute('href'))!;
  await page.reload();
  await expect(open).toHaveAttribute('href',planPath);
  await page.screenshot({path:info.outputPath(`saved-workspace-${width}.png`),fullPage:true});
  await open.click();
  const saved=page.getByRole('region',{name:'Сохранённая версия плана'});
  await expect(saved).toBeVisible();
  const selected=page.getByRole('region',{name:'Результат выбранной подготовки'});
  await expect(selected.getByText('Для подготовки выбрана версия 1.',{exact:true})).toBeVisible();
  await selected.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`selected-before-${width}.png`)});
  const policy=saved.getByRole('region',{name:'Параметры расчёта и доступ объекта'});
  async function savePolicyVersion(expected:number){
    await saved.getByRole('button',{name:'Состав работ',exact:true}).click();
    await policy.getByRole('button',{name:'Изменить условия расчёта',exact:true}).click();
    // Unknown inputs remain unknown: a policy revision is not a successful placement.
    await policy.getByLabel('Причина изменения условий',{exact:true}).fill('TEST ONLY explicit version '+expected);
    const response=page.waitForResponse(item=>item.request().method()==='POST'&&/\/draft-plans\/[^/]+\/policy$/.test(new URL(item.url()).pathname));
    await policy.getByRole('button',{name:'Сохранить условия новой версией',exact:true}).click();
    const changed=await response;
    expect(changed.status()).toBe(200);
    expect((await changed.json()).revision).toBe(expected);
    await expect(saved.getByRole('heading',{name:marker+` план · версия ${expected}`,exact:true})).toBeVisible();
  }
  await savePolicyVersion(2);
  await expect(selected.getByText('Для подготовки выбрана версия 1.',{exact:true})).toBeVisible();
  const attempts:unknown[]=[];
  await page.route('**/planning-workspaces/*/selected-plan',async route=>{
    if(route.request().method()!=='POST')return route.continue();
    attempts.push(route.request().postDataJSON());
    if(attempts.length===1){const response=await route.fetch();expect(response.status()).toBe(200);return route.abort('failed');}
    return route.continue();
  });
  await selected.getByRole('button',{name:'Выбрать эту версию для подготовки',exact:true}).click();
  await expect(selected.getByRole('alert')).toBeVisible();
  await selected.getByRole('button',{name:'Повторить тот же выбор версии',exact:true}).click();
  await expect(selected.getByText('Для подготовки выбрана версия 2.',{exact:true})).toBeVisible();
  expect(attempts).toHaveLength(2);expect(attempts[1]).toEqual(attempts[0]);
  // A later saved head must not silently replace the explicit workspace result.
  await savePolicyVersion(3);
  await expect(selected.getByText('Для подготовки выбрана версия 2.',{exact:true})).toBeVisible();
  await page.getByRole('link',{name:'Вернуться к подготовке обслуживания',exact:true}).click();
  await expect(page).toHaveURL(workspaceUrl);
  await expect(open).toHaveAttribute('href',/portfolio_revision=2/);
  const chosenPath=(await open.getAttribute('href'))!;
  await page.reload();
  await expect(open).toHaveAttribute('href',chosenPath);
  await open.click();
  await expect(saved.getByRole('heading',{name:marker+' план · версия 2',exact:true})).toBeVisible();
  await expect(selected.getByText('Для подготовки выбрана версия 2.',{exact:true})).toBeVisible();
  await expect(selected.getByText('Есть более новая версия плана. Просмотр истории не меняет выбранный результат.',{exact:true})).toBeVisible();
  await expect(selected.getByRole('button',{name:'Выбрать эту версию для подготовки',exact:true})).toHaveCount(0);
  await selected.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`selected-after-${width}.png`)});
  await saved.getByRole('button',{name:'Нагрузка',exact:true}).click();
  const load=saved.getByRole('region',{name:'Нагрузка выбранной версии плана'});
  const loadHeading=load.getByRole('heading',{name:'Нагрузка и обеспеченность людьми',exact:true});
  await expect(loadHeading).toBeVisible();
  await expect(load.getByText('Подтверждённый объём',{exact:true}).locator('..')).toContainText('2 чел.-ч');
  await expect(load.getByText('Распределено по датам',{exact:true}).locator('..')).toContainText('0 чел.-ч');
  await expect(load.getByText('Осталось распределить',{exact:true}).locator('..')).toContainText('2 чел.-ч');
  await expect(load.getByText(/^Полезная ёмкость, доступная этой версии:/)).toContainText('Неизвестно');
  const demand=page.getByRole('link',{name:'Открыть потребность по этой версии',exact:true});
  await expect(demand).toHaveAttribute('href',/plan_revision=2/);
  expect(new URL((await demand.getAttribute('href'))!,'http://localhost').searchParams.get('workspace'))
    .toBe(new URL(workspaceUrl).searchParams.get('workspace'));
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  await page.screenshot({path:info.outputPath(`workspace-plan-load-${width}.png`),fullPage:true});
  await loadHeading.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`workspace-load-viewport-${width}.png`)});
  await demand.click();
  await expect(page).toHaveURL(/\/procurement\?.*draft=.*plan_revision=2/);
  const sheet=page.getByRole('region',{name:'Ведомость выбранной версии'});
  await expect(sheet.getByRole('heading',{name:marker+' план · версия 2',exact:true})).toBeVisible();
  await expect(sheet.getByText('Потребность этой версии ещё не подтверждена',{exact:true})).toBeVisible();
  await expect(page.getByRole('link',{name:'Вернуться к подготовке обслуживания',exact:true})).toHaveAttribute('href',
    '/planning?'+new URLSearchParams({mode:'workspace',workspace:new URL(workspaceUrl).searchParams.get('workspace')!}));
  await page.goBack();
  await expect(loadHeading).toBeVisible();
  await page.getByRole('link',{name:'Вернуться к подготовке обслуживания',exact:true}).click();
  await expect(page).toHaveURL(workspaceUrl);
  await expect(open).toHaveAttribute('href',chosenPath);
  for(const invalid of ['0','not-a-revision','']) {
    const bad=new URL(chosenPath,workspaceUrl);
    bad.searchParams.set('portfolio_revision',invalid);
    await page.goto(bad.href);
    await expect(page.getByRole('alert')).toContainText('Некорректная версия плана');
    await expect(page.getByRole('button',{name:'Выбрать эту версию для подготовки'})).toHaveCount(0);
  }
  expect(errors).toEqual([]);expect(liveWrites).toEqual([]);
});
