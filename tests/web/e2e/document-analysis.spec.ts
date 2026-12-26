import {test,expect} from '@playwright/test';
import {execFileSync} from 'node:child_process';
import {join} from 'node:path';

test('school object from Excel through acceptance',async({page,browser})=>{
  test.skip(!process.env.FIXRATE_DI_CALENDAR_TEST||!process.env.FIXRATE_E2E_OUTPUT,'Temporary school site only');
  test.setTimeout(120000);
  const login=async(p:typeof page,slot:number)=>{
    await p.goto('/login');
    await p.getByLabel('Email',{exact:true}).fill(`school-${slot}@example.test`);
    await p.getByLabel('Пароль',{exact:true}).fill(process.env.FIXRATE_TEST_PASSWORD!);
    await p.getByRole('button',{name:'Войти',exact:true}).click();
    await expect(p).not.toHaveURL(/\/login$/);
  };
  await login(page,0);
  await page.getByRole('link',{name:'Загрузить документы объекта'}).waitFor();
  await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,'school-empty.png'),animations:'disabled'});
  await page.getByRole('link',{name:'Загрузить документы объекта'}).click();
  await page.getByLabel('Выбрать файлы XLSX').setInputFiles(process.env.FIXRATE_DI_CALENDAR_TEST!);
  await page.getByRole('button',{name:'Начать анализ'}).click();
  const board=page.getByRole('region',{name:'План ТО'});
  await page.getByRole('region',{name:'Работы из документа'}).waitFor();
  await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,'school-works.png')});
  await page.getByRole('link',{name:'Объект',exact:true}).first().click();
  await expect(page.getByRole('button',{name:'Вне графика · 27'})).toBeVisible();
  await page.getByRole('link',{name:'Открыть в планировании'}).click();
  await board.getByRole('button',{name:'Сформировать план ТО'}).click();
  for(const name of ['Согласовать план','Сформировать наряды','Выдать задания исполнителям']){
    await board.getByRole('button',{name,exact:true}).click();
    await board.getByRole('button',{name:'Подтвердить',exact:true}).click();
  }
  await expect(board.getByText(/Задания выданы исполнителям/)).toBeVisible({timeout:15000});
  const saved=page.url();
  await page.goto('/planning');
  await expect(page).toHaveURL(saved);
  await expect(board.getByText(/Задания выданы исполнителям/)).toBeVisible();
  await expect(board.getByRole('button',{name:'Выдать задания исполнителям'})).toHaveCount(0);
  const plan=await (await page.request.get(`/api/v1/maintenance/document-analyses/${new URL(page.url()).searchParams.get('analysis')}/training-plan`)).json();
  expect(new Set(plan.jobs.map((j:{task_id:string})=>j.task_id)).size).toBe(173);
  const first=plan.jobs[0];
  const person=await browser.newPage({baseURL:process.env.FIXRATE_BASE_URL,viewport:{width:390,height:844},hasTouch:true,isMobile:true});
  try{
    await login(person,first.worker);
    await person.locator(`a[href="/executor/tasks/${first.task_id}"]`).first().click();
    await expect(person.getByText(new RegExp(first.order)).first()).toBeVisible();
    await person.getByRole('button',{name:'Приступить к работе'}).first().click();
    await person.getByPlaceholder('Введите ответ').fill('Учебная проверка выполнена');
    await expect(person.getByRole('navigation',{name:'Выполнение задания'}).getByRole('button',{name:'Фото'})).toHaveCount(0);
    await person.getByRole('navigation',{name:'Выполнение задания'}).getByRole('button',{name:'Отчёт',exact:true}).click();
    await person.getByLabel('Что выполнено и какие замечания остались').fill('Учебная проверка выполнена без замечаний');
    await person.getByRole('button',{name:'Сдать работу',exact:true}).click();
    await person.getByRole('button',{name:'Подтвердить сдачу'}).click();
    await expect(person.getByText('На проверке',{exact:true}).first()).toBeVisible();
    await page.goto('/chief-engineer');
    await page.getByRole('link',{name:/На приёмке · 1/}).click();
    await page.locator(`a[href="/quality/${first.task_id}"]`).first().click();
    await page.getByLabel(/Причина решения/).fill('Учебный отчёт проверен');
    await page.getByRole('button',{name:'Принять работу',exact:true}).click();
    await page.getByRole('button',{name:'Подтвердить приёмку',exact:true}).click();
    await expect.poll(async()=> (await (await page.request.get(`/api/v1/maintenance/ui/tasks/${first.task_id}`)).json()).task.state).toBe('accepted');
    await person.reload();
    await expect(person.getByText('Принято',{exact:true}).first()).toBeVisible();
    await person.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,'school-accepted.png')});
  }finally{await person.close();}
});

for(const width of [1440,390])test(`document background calendar ${width}px`,async({page})=>{
  test.skip(!process.env.FIXRATE_DI_CALENDAR_TEST||!process.env.FIXRATE_E2E_OUTPUT,'Isolated local calendar only');
  await page.setViewportSize({width,height:960});
  await page.goto('/login');
  await page.getByLabel('Email',{exact:true}).fill('fixrate-demo-chief_engineer@example.test');
  await page.getByLabel('Пароль',{exact:true}).fill(process.env.FIXRATE_TEST_PASSWORD!);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
  // Simulate provider latency only in the status projection. XLSX, calculation and versions are real.
  let running=true;
  await page.route(/\/document-analyses(?:\?|\/[0-9a-f-]{36}$)/,async route=>{
    const response=await route.fetch();
    const data=await response.json();
    if(running)for(const item of data.items??[data]){
      item.state='running';
      item.manifest={progress:{total:5,finished:2,reused:1,mapped:992,skipped:0}};
    }
    await route.fulfill({response,json:data});
  });
  await page.goto('/planning?mode=documents');
  await expect(page.getByText('Конфликты реестра',{exact:true})).toBeVisible();
  await page.getByLabel('Выбрать файлы XLSX').setInputFiles(process.env.FIXRATE_DI_CALENDAR_TEST!);
  await expect(page.getByRole('checkbox',{name:/Разрешаю передать/})).not.toBeChecked();
  await page.getByRole('button',{name:'Начать анализ'}).click();
  const board=page.getByRole('region',{name:'План ТО'});
  const works=page.getByRole('region',{name:'Работы из документа'});
  await works.getByRole('button',{name:'Вне графика · 27'}).click();
  await expect(works.getByText(/Нет отметок/).first()).toBeVisible();
  await works.getByRole('button',{name:'В графике · 15'}).click();
  await expect(works.getByText(/194,4 мин/).first()).toBeVisible();
  await expect(page.getByRole('progressbar',{name:'Проверено блоков'})).toHaveAttribute('value','2');
  await board.getByRole('button',{name:'Сформировать план ТО'}).click();
  await expect(board.getByText(/Черновик · v1/)).toBeVisible({timeout:20000});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.evaluate(()=>window.scrollTo(0,0));
  await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,`background-${width}.png`)});
  await board.locator('summary').first().click();
  await board.getByRole('button',{name:'Перенести'}).first().click();
  await board.locator('input[type=time]').fill('12:00');
  running=false;
  await expect(page.getByText(/Анализ завершён/).first()).toBeVisible({timeout:20000});
  await expect(board.locator('input[type=time]')).toHaveValue('12:00');
  await board.getByRole('button',{name:'Сохранить версию'}).click();
  await expect(board.getByText(/Черновик · v2/)).toBeVisible();
  const url=page.url();
  for(const route of ['/chief-engineer','/planning']){
    await page.goto(route);
    const link=page.getByRole('link',{name:/Открыть план ТО/}).first();
    await expect(link).toBeVisible();
    await expect(page.getByText('Графиков пока нет',{exact:true})).toHaveCount(0);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,`saved-${route.slice(1)}-${width}.png`)});
    await link.click();
    await expect(page).toHaveURL(url);
    await expect(board.getByText(/Черновик · v2/)).toBeVisible();
  }
});

for(const width of [1440,390])test(`document intelligence synthetic package ${width}px`,async({page})=>{
  test.skip(!process.env.FIXRATE_DI_TEST_FILES,'Synthetic DI runner only');
  await page.setViewportSize({width,height:900});
  await page.goto('/login');
  await page.getByLabel('Email',{exact:true}).fill('fixrate-demo-chief_engineer@example.test');
  await page.getByLabel('Пароль',{exact:true}).fill(process.env.FIXRATE_TEST_PASSWORD!);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
  await page.goto('/documents');
  async function submit(paths:string[]){
    if(new URL(page.url()).searchParams.has('analysis'))await page.getByRole('button',{name:/Загрузить документы/}).first().click();
    await page.getByLabel('Выбрать файлы Excel').setInputFiles(paths);
    await page.getByText('Как обработать документ').click();
    await page.getByRole('radio',{name:/С помощью GigaChat/}).check();
    const upload=page.waitForResponse(r=>r.url().endsWith('/document-analyses')&&r.request().method()==='POST');
    await page.getByRole('button',{name:/Загрузить и проверить/}).click();
    const response=await upload;
    expect(response.status()).toBe(202);
    const {items}=await response.json();
    expect(items).toHaveLength(paths.length);
    await expect(page).toHaveURL(new RegExp(items[0].analysis_id));
    await page.getByRole('tab',{name:'Проверка'}).click();
    return items;
  }
  const paths=JSON.parse(process.env.FIXRATE_DI_TEST_FILES!);
  const items=await submit(width===1440?paths.slice(0,1):paths);
  if(width===1440){
    await expect(page.getByText('Цена не установлена')).toBeVisible({timeout:20000});
    await expect(page.getByText(/Ожидается подтверждение реестра/)).toBeVisible();
    items.push(...await submit(paths.slice(1)));
    await expect(page.getByRole('heading',{name:/price.xlsx/})).toBeVisible();
    await expect(page.getByText(/Наблюдаемая цена: 240.50 RUB/)).toBeVisible({timeout:20000});
    await page.goto(`/documents?analysis=${items[0].analysis_id}&tab=review`);
    await page.getByRole('tab',{name:'Проверка'}).click();
  }
  await expect(page.getByText(/Извлечено напрямую: 4/)).toBeVisible({timeout:20000});
  await expect(page.getByText(/Сопоставлено с реестром/)).toBeVisible({timeout:20000});
  await expect(page.getByText(/Наблюдаемая цена: 240.50 RUB/)).toBeVisible();
  await page.getByRole('link',{name:'Источник цены'}).click();
  await expect(page.getByRole('heading',{name:/price.xlsx/})).toBeVisible();
  await page.goBack();
  await page.reload();
  await expect(page.getByText(/Сопоставлено с реестром/)).toBeVisible();
  await page.getByText(/Сопоставлено с реестром/).scrollIntoViewIfNeeded();
  await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,`di-material-${width}.png`)});
  await page.goto(`/documents?analysis=${items[2].analysis_id}`);
  await page.getByRole('tab',{name:'Проверка'}).click();
  await page.getByLabel('Показать',{exact:false}).first().selectOption('all');
  await page.getByRole('button',{name:'Сверить с реестром'}).click();
  await page.getByLabel('Основание связи').fill('Синтетический код проверен');
  await page.getByRole('button',{name:'Подтвердить связь'}).click();
  await expect(page.getByText('Связь подтверждена')).toBeVisible();
  // Reproduce the unknown charge projection without sending another provider request.
  const failed=items[0].analysis_id;
  let phase=1;
  await page.route(`**/document-analyses/${failed}`,async route=>{
    const response=await route.fetch();
    const run=await response.json();
    if(phase===0)return route.fulfill({response,json:{...run,state:'failed',error_code:'EXTERNAL_OUTCOME_UNKNOWN',manifest:{}}});
    await route.fulfill({response,json:{...run,state:'running',updated_at:'2026-12-20T10:02:07Z',manifest:{
      dispatch_pending:phase===1,sent_at:'2026-12-20T10:00:00Z',
      progress:{done:phase,steps:5,cells:1167,checked:phase===1?0:1167,finished:phase===1?0:1,total:1,stage:'match'}}}});
  });
  await page.goto(`/documents?analysis=${failed}`);
  await expect(page.getByText('20%',{exact:true})).toBeVisible();
  await expect(page.getByText('Ожидание: 2:07')).toBeVisible();
  await expect(page.getByRole('button',{name:'Остановить анализ'})).toBeVisible();
  await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,`di-progress-${width}.png`)});
  phase=3;
  await expect(page.getByText('60%',{exact:true})).toBeVisible();
  phase=0;
  const local=page.getByRole('button',{name:'Разобрать локально'});
  await expect(local).toBeVisible();
  await expect(page.getByText(/списан/i)).toHaveCount(1);
  await expect(page.getByRole('button',{name:'Начать повторный анализ'})).toHaveCount(0);
  await local.scrollIntoViewIfNeeded();
  await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,`di-recovery-${width}.png`)});
});

for(const width of [1440,390])test(`document analysis package ${width}px`,async({page})=>{
  test.skip(!process.env.FIXRATE_BASE_URL||!process.env.FIXRATE_E2E_OUTPUT,'Isolated runner only');
  await page.setViewportSize({width,height:900});
  await page.goto('/login');
  await page.getByLabel('Email',{exact:true}).fill('fixrate-demo-chief_engineer@example.test');
  await page.getByLabel('Пароль',{exact:true}).fill(process.env.FIXRATE_TEST_PASSWORD!);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
  await page.goto('/planning');
  await page.getByRole('link',{name:'Добавить документы Excel'}).click();
  const files=['Насос','Фильтр'].map((value,i)=>({
    name:`test-${width}-${i}.xlsx`,mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    buffer:execFileSync(process.env.PYTHON_EXECUTABLE??'python',['-c',
      'import sys,io,openpyxl; w=openpyxl.Workbook(); w.active["A1"]=sys.argv[1]; b=io.BytesIO(); w.save(b); sys.stdout.buffer.write(b.getvalue())',
      `${value} ${width}`]),
  }));
  await page.getByLabel('Выбрать файлы XLSX').setInputFiles(files);
  await page.getByRole('button',{name:'Начать анализ'}).click();
  await expect(page).toHaveURL(/analysis=[0-9a-f-]{36}/);
  await expect(page.getByText('Насос',{exact:true})).toBeVisible({timeout:20000});
  await page.reload();
  await expect(page.getByText(/Sheet!A1/)).toBeVisible();
  await page.getByRole('link',{name:new RegExp(`test-${width}-1.xlsx`)}).click();
  await expect(page.getByText('Фильтр',{exact:true})).toBeVisible({timeout:20000});
  await page.goBack();
  await page.getByRole('button',{name:'Сверить с реестром'}).click();
  await expect(page.getByText('Нет однозначного совпадения по коду')).toBeVisible();
  await page.getByText('Рассчитать месяц по связанному оборудованию').click();
  await page.getByRole('button',{name:'Месяц расчёта'}).click();
  await page.getByLabel('Год календаря').fill('2030');
  await page.getByRole('group',{name:'Выбор месяца'}).getByRole('button',{name:/янв/i}).click();
  await page.getByRole('button',{name:'Применить',exact:true}).click();
  await page.getByRole('button',{name:'Рассчитать обязательства'}).click();
  await expect(page.getByText(/Нет актуального состава оборудования/)).toBeVisible();
  await expect(page.getByRole('button',{name:'Проверить общий черновик'})).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,`documents-${width}.png`)});
  const buffer=execFileSync(process.env.PYTHON_EXECUTABLE??'python',['-X','utf8','-c',
    'import sys,io,openpyxl; w=openpyxl.Workbook(); w.active.append(["Код системы","Система","Инвентарный номер","Название"]); w.active.append([sys.argv[1],"Heating",sys.argv[2],"Test pump"]); b=io.BytesIO(); w.save(b); sys.stdout.buffer.write(b.getvalue())',
    `TEST-SYS-${width}`,`TEST-ASSET-${width}`]);
  await page.getByLabel('Выбрать файлы XLSX').setInputFiles({name:`registry-${width}.xlsx`,buffer,mimeType:files[0].mimeType});
  await page.getByRole('button',{name:'Начать анализ'}).click();
  await expect(page.getByText(/Создано систем: 1. Добавлено оборудования: 1/)).toBeVisible({timeout:20000});
  await page.getByText('Исходные ячейки строки').click();
  await expect(page.getByText(`Sheet!C2 · TEST-ASSET-${width}`)).toBeVisible();
  await page.getByRole('button',{name:'Отменить импорт',exact:true}).click();
  await page.getByRole('button',{name:'Подтвердить отмену импорта'}).click();
  await expect(page.getByText(/Выведено из эксплуатации: 1/)).toBeVisible();
  await page.reload();
  await expect(page.getByText(/Выведено из эксплуатации: 1/)).toBeVisible();
  await expect(page.getByText('Рассчитать месяц по связанному оборудованию')).toHaveCount(0);
  await page.getByText(/Выведено из эксплуатации: 1/).scrollIntoViewIfNeeded();
  await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,`undo-${width}.png`)});
});
