import {execFileSync} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {expect,test,type Page} from '@playwright/test';

const api='/api/v1/maintenance';
interface MonthlyExecutionFixture {
  baseUrl:string;chiefEmail:string;executorEmail:string;siteId:string;workerId:string;
  equipmentId:string;bindingId:string;operationId:string;year:number;month:number;startsOn:string;endsOn:string;today:string;timezone:string;
  source:{original:string;name:string;sheet:string;address:string};
  document:{document_id:string;revision:number;title:string;sha256:string};
  photos:Record<'before'|'after',string>;
}

function localMinute(value:Date,timezone:string) {
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone:timezone,year:'numeric',month:'2-digit',day:'2-digit',
    hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(value);
  const part=(name:string)=>parts.find(item=>item.type===name)!.value;
  return `${part('year')}-${part('month')}-${part('day')}T${part('hour')}:${part('minute')}`;
}

async function login(page:Page,email:string,password:string) {
  await page.goto('/login');
  await page.getByLabel('Email',{exact:true}).fill(email);
  await page.getByLabel('Пароль',{exact:true}).fill(password);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
}

async function pickDateTime(page:Page,label:string,local:string) {
  await page.getByRole('button',{name:label,exact:true}).click();
  const dialog=page.getByRole('dialog',{name:label,exact:true});
  await dialog.getByPlaceholder('ДД.ММ.ГГГГ').fill(local.slice(0,10).split('-').reverse().join('.'));
  await dialog.getByLabel('Часы',{exact:true}).fill(local.slice(11,13));
  await dialog.getByLabel('Минуты',{exact:true}).fill(local.slice(14,16));
  await dialog.getByRole('button',{name:'Применить',exact:true}).click();
}

test('current monthly source to the same accepted task',async({page,browser},info)=>{
  const raw=process.env.FIXRATE_MONTHLY_EXECUTION_FIXTURE,password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!raw||!password,'Requires the isolated --monthly-execution fixture');
  test.setTimeout(330_000); // Includes up to 3 minutes of wall-clock wait plus setup, publication and acceptance.
  const scenario:MonthlyExecutionFixture=JSON.parse(raw!);
  expect(scenario.baseUrl).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/);
  await page.setViewportSize({width:1440,height:900});
  page.setDefaultTimeout(12_000);
  const errors:string[]=[];
  page.on('pageerror',error=>errors.push(error.message));
  const checkpoint=(phase:string)=>JSON.parse(execFileSync(process.env.FIXRATE_MONTHLY_EXECUTION_PYTHON!,
    ['-B','-X','utf8','-m','tests.fixtures.monthly_execution_e2e',phase],{cwd:'..',env:process.env,encoding:'utf8'}));
  await login(page,scenario.chiefEmail,password!);
  expect(checkpoint('before')).toMatchObject({orders:0,publications:0});

  await page.goto('/planning?mode=workbooks');
  await page.getByRole('link',{name:'Загрузить график',exact:true}).click();
  const upload=page.getByRole('form',{name:'Загрузить график'});
  const original=Buffer.from(scenario.source.original,'base64');
  await upload.getByLabel('Исходный XLSX').setInputFiles({name:scenario.source.name,
    mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:original});
  await upload.getByLabel('Использовать документ как').selectOption('maintenance_schedule');
  await upload.getByRole('button',{name:'Перейти к проверке',exact:true}).click();
  await expect(page).toHaveURL(/\/planning\/upload\?.*version=1/);
  const bookId=new URL(page.url()).searchParams.get('book')!;
  const editor=page.getByRole('region',{name:'Редактор Excel'});
  await editor.getByTitle('Подготовить ППР',{exact:true}).click();
  const preparation=page.getByRole('dialog',{name:'Подготовить ППР'});
  await preparation.getByRole('button',{name:'Сопоставить столбцы вручную',exact:true}).click();
  await preparation.getByLabel('Строка заголовков',{exact:true}).fill('2');
  await preparation.getByLabel('Столбец с названием работы',{exact:true}).fill('B');
  await preparation.getByLabel('Первая строка данных',{exact:true}).fill('5');
  await preparation.getByLabel('Период графика',{exact:true}).selectOption('days');
  await preparation.getByLabel('Первый столбец календаря',{exact:true}).fill('H');
  await preparation.getByLabel('Последний столбец календаря',{exact:true}).fill('I');
  await preparation.getByLabel('Строка с номерами дней или месяцев',{exact:true}).fill('3');
  await preparation.getByText('Дополнительные столбцы исходника',{exact:true}).click();
  await preparation.getByLabel('Норма',{exact:true}).fill('E');
  await preparation.getByRole('button',{name:'Проверить сопоставление',exact:true}).click();
  await expect(preparation.getByText(/Сопоставление проверено/)).toBeVisible();
  await preparation.getByRole('button',{name:'Связи строк',exact:true}).click();
  await preparation.getByRole('button',{name:'Дата проверки редакции',exact:true}).click();
  const date=page.getByRole('dialog',{name:'Дата проверки редакции',exact:true});
  await date.getByLabel('Дата',{exact:true}).fill(scenario.today.split('-').reverse().join('.'));
  await date.getByRole('button',{name:'Применить',exact:true}).click();
  await preparation.getByLabel('Поиск редакции').fill('TEST-CURRENT-MONTH');
  await preparation.getByRole('button',{name:'Найти редакции',exact:true}).click();
  await preparation.getByLabel('Привязка для выбранных строк').selectOption(scenario.bindingId);
  await preparation.getByRole('checkbox',{name:/B5 · Учебная проверка/}).check();
  await preparation.getByLabel('Основание сопоставления').fill('TEST ONLY approved exact asset and edition');
  await preparation.getByRole('button',{name:'Проверить связи',exact:true}).click();
  await expect(preparation.getByText('E5 · пусто',{exact:true})).toBeVisible();
  await preparation.getByRole('button',{name:'Подтвердить связи без публикации',exact:true}).click();
  await expect(preparation.getByText('Сохранено связей: 1',{exact:true})).toBeVisible();
  await preparation.screenshot({path:info.outputPath('monthly-source-linked.png')});

  await page.goto(`/planning?mode=requirements&requirements_start=${scenario.startsOn}&requirements_end=${scenario.endsOn}`);
  const calculated=page.waitForResponse(response=>response.request().method()==='POST'&&
    new URL(response.url()).pathname===api+'/planning-requirements/preview');
  await page.getByRole('button',{name:'Рассчитать план обслуживания',exact:true}).click();
  const requirements=await calculated;expect(requirements.ok()).toBe(true);
  const items=(await requirements.json()).items;
  expect(items).toHaveLength(1);
  const root=items[0];
  expect(root).toMatchObject({earliest_date:scenario.startsOn,due_date:scenario.endsOn,binding_id:scenario.bindingId});
  await page.getByRole('article').filter({hasText:'TEST-CURRENT-MONTH'})
    .getByRole('button',{name:'Сопоставить отметку Excel',exact:true}).click();
  const form=page.getByRole('region',{name:'Сохранение общего состава'});
  await form.getByLabel('Исходная книга',{exact:true}).selectOption(bookId);
  await form.getByLabel('Версия исходной книги',{exact:true}).selectOption('1');
  await form.getByLabel('Лист отметки',{exact:true}).selectOption(scenario.source.sheet);
  await form.getByLabel('Адрес отметки',{exact:true}).fill(scenario.source.address);
  await form.getByLabel('Основание связи с обязательством',{exact:true}).fill('TEST ONLY observation, not a regulatory deadline');
  await form.getByRole('button',{name:'Добавить для сравнения',exact:true}).click();
  await form.getByText('Условия расчёта: полезное время и доступ',{exact:true}).click();
  await form.getByLabel('Способ учёта ёмкости').selectOption('shift');
  await form.getByLabel('Учётный фонд на смену, мин').fill('1320');
  await form.getByLabel('Плановый фонд на смену, мин').fill('880');
  await form.getByRole('checkbox',{name:/Учитывать все известные интервалы/}).check();
  await form.getByLabel('Источник политики ёмкости').fill('TEST ONLY explicit native shift, not a universal allowance');
  await form.getByLabel('Статус полезной ёмкости').selectOption('confirmed');
  await form.getByLabel('Режим доступа к объекту').selectOption('unrestricted');
  await form.getByLabel('Основание режима доступа').fill('TEST ONLY unrestricted training access');
  await form.getByLabel('Статус доступа к объекту').selectOption('confirmed');
  await form.getByRole('button',{name:'Проверить общий черновик',exact:true}).click();
  await expect(form.getByRole('list',{name:'Проверенные отметки'}).getByRole('listitem')).toHaveCount(1);
  await form.getByLabel('Основание общего плана').fill('TEST ONLY one useful current month');
  await form.getByRole('button',{name:'Сохранить общий план',exact:true}).click();
  await expect(page).toHaveURL(/portfolio_revision=1/);
  const draftId=new URL(page.url()).searchParams.get('portfolio')!;
  const saved=page.getByRole('region',{name:'Сохранённая версия плана'});
  const steps=saved.getByRole('navigation',{name:'Этапы работы с планом'});
  await steps.getByRole('button',{name:'Даты и бригады',exact:true}).click();
  await saved.getByRole('button',{name:'Рассчитать два варианта'}).click();
  const balanced=saved.getByRole('region',{name:'Вариант с балансировкой'});
  await expect(balanced).toContainText('покрытие 1/1',{timeout:35_000});
  await balanced.getByRole('button',{name:'Посмотреть размещения'}).click();
  await expect(balanced.getByRole('list',{name:'Размещения варианта'})).toContainText(scenario.source.name);
  await balanced.getByLabel('Причина применения варианта').fill('TEST ONLY real solver variant, still a draft');
  await balanced.getByRole('button',{name:'Применить в новую версию'}).click();
  await expect(page).toHaveURL(/portfolio_revision=2/);

  await steps.getByRole('button',{name:'Состав работ',exact:true}).click();
  await saved.getByRole('list',{name:'Работы версии плана'}).getByRole('button',{name:/TEST-CURRENT-MONTH/}).click();
  const drawer=page.getByRole('dialog',{name:'Работа и сегменты плана'});
  await drawer.getByRole('button',{name:/^Сегмент 1 ·/}).click();
  const segment=drawer.getByRole('region',{name:'Редактор сегмента'});
  const plannedStart=new Date(Math.ceil((Date.now()+120_000)/60_000)*60_000);
  const plannedEnd=new Date(plannedStart.getTime()+180_000);
  const startLocal=localMinute(plannedStart,scenario.timezone),endLocal=localMinute(plannedEnd,scenario.timezone);
  expect(startLocal.slice(0,7)).toBe(scenario.startsOn.slice(0,7));
  expect(endLocal.slice(0,7)).toBe(scenario.startsOn.slice(0,7));
  await pickDateTime(page,'Начало сегмента по времени объекта',startLocal);
  await pickDateTime(page,'Конец сегмента по времени объекта',endLocal);
  await segment.getByLabel('Причина изменения плана').fill('TEST ONLY next real minute, no clock override');
  await segment.getByRole('button',{name:'Сохранить размещение в новой версии'}).click();
  await expect(page).toHaveURL(/portfolio_revision=3/);
  await expect(drawer).toBeHidden(); // The selected revision remounts the workspace and closes the old drawer.
  expect(checkpoint('approved-input')).toMatchObject({orders:0,publications:0});

  await steps.getByRole('button',{name:'Утверждение и выпуск',exact:true}).click();
  const pane=saved.getByRole('region',{name:'Утверждение и публикация плана'});
  await pane.getByRole('button',{name:'Подготовить предложение к публикации'}).click();
  await pane.getByRole('button',{name:/TEST-CURRENT-MONTH ·/}).click();
  await pane.getByLabel('Меры безопасности для регламента').fill('TEST ONLY identify the training asset before work');
  await pane.getByRole('button',{name:'Подтвердить дополнения к регламенту'}).click();
  await pane.getByLabel('Состав и границы публикации').fill('TEST ONLY one task from this exact current-month revision');
  await pane.getByLabel('Основание предложения').fill('TEST ONLY reviewed source, shift and three-minute placement');
  await pane.getByRole('button',{name:'Сохранить предложение на утверждение'}).click();
  const offer=pane.getByRole('region',{name:'Предложение публикации'});
  await expect(offer.getByRole('status',{name:'Состояние предложения'})).toContainText('Ожидает утверждения');
  await offer.getByLabel('Основание решения главного инженера').fill('TEST ONLY approved exact source and instruction');
  await offer.getByRole('checkbox',{name:/Проверены выбранный состав/}).check();
  await offer.getByRole('button',{name:'Утвердить предложение',exact:true}).click();
  await expect(offer.getByRole('status',{name:'Состояние предложения'})).toContainText('Утверждено');
  expect(checkpoint('approved')).toMatchObject({orders:0,publications:0});
  const publications:string[]=[];
  let publicationId:string|undefined,proposalPath:string|undefined;
  page.on('request',request=>{
    const pathname=new URL(request.url()).pathname;
    if(request.method()==='POST'&&/^\/api\/v1\/maintenance\/publication-proposals\/[^/]+\/publish$/.test(pathname)){
      publications.push(pathname);
    }
  });
  await page.route('**/publication-proposals/*/publish',async route=>{
    proposalPath=new URL(route.request().url()).pathname.replace(/\/publish$/,'');
    const response=await route.fetch();expect(response.ok()).toBe(true);
    publicationId=(await response.json()).publication_id;
    await route.fulfill({status:408,json:{detail:'TEST ONLY monthly publication committed, reply lost'}});
  },{times:1});
  await offer.getByRole('checkbox',{name:/Создать утверждённые задания/}).check();
  await offer.getByRole('button',{name:'Опубликовать утверждённый план'}).click();
  await expect(pane.getByRole('alert')).toContainText('monthly publication committed');
  expect(proposalPath).toMatch(/\/publication-proposals\/[a-f0-9-]{36}$/);
  const receiptRead=page.waitForResponse(response=>response.request().method()==='GET'&&new URL(response.url()).pathname===proposalPath);
  await offer.getByRole('button',{name:'Проверить, состоялся ли выпуск'}).click();
  const receipt=await receiptRead;
  expect(receipt.ok()).toBe(true);
  expect(await receipt.json()).toMatchObject({state:'published',publication_id:publicationId});
  await expect(offer.getByRole('status',{name:'Состояние предложения'})).toContainText('Опубликовано');
  expect(publications).toEqual([`${proposalPath}/publish`]);
  const published=checkpoint('published');
  expect(publicationId).toMatch(/^[a-f0-9-]{36}$/);
  expect(published).toMatchObject({orders:1,publications:1,publication:publicationId,root:root.requirement_id,draft:draftId,revision:3});
  const taskId=published.task as string;
  expect(taskId).toMatch(/^[a-f0-9-]{36}$/);
  await page.screenshot({path:info.outputPath('monthly-published-1440.png'),animations:'disabled'});

  const csrf=(await page.context().cookies(scenario.baseUrl)).find(cookie=>cookie.name==='fixrate_csrf');
  expect(csrf).toBeDefined();
  const headers={'X-CSRF-Token':csrf!.value};
  const documents=`${api}/technical-instructions/${scenario.document.document_id}`;
  const newText='TEST ONLY revised after publication; not the issued procedure.';
  const revised=await page.request.post(`${documents}/revisions`,{headers,data:{
    request_id:randomUUID(),expected_revision:1,operation_ids:[scenario.operationId],equipment_id:scenario.equipmentId,
    document_type:'procedure',effective_from:scenario.startsOn,title:scenario.document.title,content:newText,
  }});
  expect(revised.status(),await revised.text()).toBe(201);
  const approvedV2=await page.request.post(`${documents}/approve`,{headers,data:{expected_revision:2}});
  expect(approvedV2.ok(),await approvedV2.text()).toBe(true);
  expect(await approvedV2.json()).toMatchObject({revision:2,status:'approved'});

  const field=await browser.newContext({baseURL:scenario.baseUrl,viewport:{width:390,height:844},timezoneId:scenario.timezone,
    hasTouch:true,isMobile:true,reducedMotion:'reduce'});
  const executor=await field.newPage();
  executor.setDefaultTimeout(12_000);
  executor.on('pageerror',error=>errors.push(error.message));
  try {
    await login(executor,scenario.executorEmail,password!);
    await executor.goto(`/executor/tasks/${taskId}`);
    await expect(executor.getByText('Инструкция и безопасность',{exact:true})).toBeVisible();
    // The approved document is frozen before publication, not substituted by an operation text.
    await executor.getByText('Утверждённые документы по наряду',{exact:true}).click();
    await executor.getByRole('button',{name:`${scenario.document.title} · ред. 1`,exact:true}).tap();
    await expect(executor.getByText('TEST ONLY identify the training asset and record both views.',{exact:true})).toBeVisible();
    await expect(executor.getByText(newText,{exact:true})).toHaveCount(0);
    await expect(executor.getByText('Редакции, закреплённые за нарядом.',{exact:true})).toBeVisible();
    await executor.screenshot({path:info.outputPath('monthly-instruction-390.png'),animations:'disabled'});
    expect(Date.now(),'Publication and instruction verification must finish before the planned start').toBeLessThan(plannedStart.getTime());
    const early=executor.waitForResponse(response=>response.request().method()==='POST'&&
      new URL(response.url()).pathname===`${api}/tasks/${taskId}/start`);
    await executor.getByRole('button',{name:'Приступить к работе'}).tap();
    const refused=await early;
    expect(refused.status()).toBe(409);
    expect(await refused.json()).toMatchObject({detail:'Назначенное время начала ещё не наступило'});
    await executor.waitForFunction(starts=>Date.now()>=starts,plannedStart.getTime(),{timeout:185_000});
    const started=executor.waitForResponse(response=>response.request().method()==='POST'&&
      new URL(response.url()).pathname===`${api}/tasks/${taskId}/start`);
    await executor.getByRole('button',{name:'Приступить к работе'}).tap();
    expect((await started).ok()).toBe(true);
    await executor.getByRole('checkbox',{name:/TEST ONLY inspected training asset/}).check();
    const step=(name:string)=>executor.getByRole('navigation',{name:'Выполнение задания'}).getByRole('button',{name,exact:true});
    await step('Фото').tap();
    for(const [phase,label] of [['before','до'],['after','после']] as const) {
      const buffer=Buffer.from(scenario.photos[phase],'base64');
      const uploaded=executor.waitForResponse(response=>response.request().method()==='POST'&&response.url().endsWith('/photos'));
      await executor.getByLabel(new RegExp(`^Фото ${label}: `)).setInputFiles({name:`${phase}.png`,mimeType:'image/png',buffer});
      const uploadResponse=await uploaded;
      expect(uploadResponse.ok(),await uploadResponse.text()).toBe(true);
      const execution=(await uploadResponse.json()).execution;
      const photo=execution.photos.find((entry:{phase:string})=>entry.phase===phase);
      expect(photo).toMatchObject({equipmentId:scenario.equipmentId,checklistItemId:execution.checklist[0].id});
      const stored=await field.request.get(photo.url);
      expect(stored.ok()).toBe(true);
      expect(await stored.body()).toEqual(buffer);
    }
    await expect(executor.locator('.evidence-photo img')).toHaveCount(2);
    await step('Отчёт').tap();
    await executor.getByLabel('Что выполнено и какие замечания остались').fill('TEST ONLY monthly task inspected; synthetic evidence');
    // Explicit synthetic actual inputs, not a measured duration derived from the 3-minute norm.
    await pickDateTime(executor,'Фактическое начало',startLocal);
    await pickDateTime(executor,'Фактическое окончание',localMinute(new Date(),scenario.timezone));
    await executor.getByLabel('Фактические человеко-часы').fill('0.001');
    await executor.getByRole('button',{name:'Сдать работу',exact:true}).tap();
    const submitted=executor.waitForResponse(response=>response.request().method()==='POST'&&response.url().endsWith('/submit'));
    await executor.getByRole('dialog',{name:'Передать отчёт инженеру?'}).getByRole('button',{name:'Подтвердить сдачу'}).tap();
    expect((await submitted).ok()).toBe(true);
    await expect(executor.getByText('На проверке',{exact:true}).first()).toBeVisible();
    expect(checkpoint('submitted')).toMatchObject({task:taskId,reports:1,photos:2,reviews:0});
    await page.goto(`/quality/${taskId}`);
    await page.getByLabel(/Причина решения/).fill('TEST ONLY accepted the same monthly task and its two synthetic photos');
    await page.getByRole('button',{name:'Принять работу',exact:true}).click();
    const accepted=page.waitForResponse(response=>response.request().method()==='POST'&&response.url().endsWith('/review'));
    await page.getByRole('dialog').getByRole('button',{name:'Подтвердить приёмку',exact:true}).click();
    expect((await accepted).ok()).toBe(true);
    const final=checkpoint('accepted');
    expect(final).toMatchObject({task:taskId,orders:1,publications:1,reports:1,photos:2,reviews:1,status:'completed',decision:'accepted'});
    await executor.reload();
    await expect(executor.getByText('Принято',{exact:true}).first()).toBeVisible();
    const nextAction=executor.locator('[aria-label="Следующее действие"]');
    await expect(nextAction.getByRole('link',{name:'Мои задания',exact:true})).toHaveAttribute('href','/executor/tasks');
    await expect(nextAction.getByRole('button',{name:/^Далее:/})).toHaveCount(0);
    await executor.screenshot({path:info.outputPath('monthly-accepted-390.png'),animations:'disabled'});
    expect(await executor.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    const source=await page.request.get(`${api}/workbooks/${bookId}/versions/1/xlsx`);
    expect(await source.body()).toEqual(original);
    expect(publications).toEqual([`${proposalPath}/publish`]);
    expect(errors).toEqual([]);
  } finally {await field.close();}
});
