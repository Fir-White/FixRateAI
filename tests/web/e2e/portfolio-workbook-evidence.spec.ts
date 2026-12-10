import {execFileSync} from 'node:child_process';
import {createHash,randomUUID} from 'node:crypto';
import {resolve} from 'node:path';
import {expect,test} from '@playwright/test';

const api='/api/v1/maintenance';
const mimeType='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
const fixture=`
from base64 import b64encode
from sys import argv
from app.catalog_excel import write_workbook
rows=[["Код","Операция","Вид ТО","Периодичность","Норма","Февраль"],
      ["","","","","",argv[1]],["1","Осмотр "+argv[2],"ТО2","1/мес",""," ТО2 "]]
print(b64encode(write_workbook({"Февраль":rows})).decode())
`;

for(const width of [1440,390])test(`real common portfolio · две книги, одно обязательство · ${width}px`,async({page,context},info)=>{
  const raw=process.env.FIXRATE_COMMON_PLANNING_FIXTURE, password=process.env.FIXRATE_TEST_PASSWORD;
  const python=process.env.FIXRATE_XLSX_PYTHON;
  const publish=process.env.FIXRATE_TEST_PUBLISH==='1';
  test.skip(!raw||!password||(!publish&&!python),'Требуется изолированный стенд общего планирования.');
  test.skip(publish&&width!==1440,'Проверка выпуска использует отдельный одноразовый стенд.');
  test.setTimeout(publish?120_000:75_000);
  const scenario=JSON.parse(raw!);
  expect(scenario.baseUrl).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/);
  await page.setViewportSize({width,height:900});
  page.setDefaultTimeout(12_000);
  const pageErrors:string[]=[];
  page.on('pageerror',error=>pageErrors.push(error.message));
  let csrf:string|undefined;
  if(publish) {
    await page.goto('/login');
    await page.getByLabel('Email',{exact:true}).fill(scenario.chiefEmail);
    await page.getByLabel('Пароль',{exact:true}).fill(password!);
    await page.getByRole('button',{name:'Войти',exact:true}).click();
    await expect(page).not.toHaveURL(/\/login$/);
  } else {
    const login=await context.request.post('/api/v1/auth/login',{data:{email:scenario.chiefEmail,password}});
    expect(login.ok()).toBe(true);
    csrf=(await login.json()).csrfToken;
  }
  const scope={starts_on:`${scenario.year}-01-01`,ends_on:`${scenario.year}-12-31`};
  const calendar=`${api}/ui/calendar?year=${scenario.year}&month=2`;
  const readCalendar=async()=>{
    const response=await page.request.get(calendar);
    expect(response.ok()).toBe(true);
    return response.json();
  };
  const readRelease=()=>JSON.parse(execFileSync(process.env.FIXRATE_COMMON_PLANNING_TEST_PYTHON!,
    ['-B','-m','tests.fixtures.common_planning_e2e'],{encoding:'utf8'}));
  const emptyRelease={schedules:0,entries:0,orders:0,workers:[],obligations:[],receipts:[],events:[]};
  const before=await readCalendar();
  const books:{book_id:string;name:string;bytes:Buffer;version:number;address:string}[]=[];
  if(publish) {
    expect(before).toEqual([]);
    expect(readRelease()).toEqual(emptyRelease);
    for (const [index,source] of scenario.publishSources.entries()) {
      const {name,version,address}=source;
      const bytes=Buffer.from(source.original,'base64');
      await page.goto('/planning?mode=workbooks');
      await page.getByRole('link',{name:'Загрузить график',exact:true}).click();
      const upload=page.getByRole('form',{name:'Загрузить график'});
      await upload.getByLabel('Исходный XLSX').setInputFiles({name,mimeType,buffer:bytes});
      await upload.getByLabel('Использовать документ как').selectOption('maintenance_schedule');
      await upload.getByRole('button',{name:'Перейти к проверке',exact:true}).click();
      await expect(page).toHaveURL(/\/planning\/upload\?.*version=1/);
      await expect(page.getByRole('heading',{name:'Шаг 2 из 2 · Проверка данных'})).toBeVisible();
      const book_id=new URL(page.url()).searchParams.get('book')!;
      expect(book_id).toMatch(/^[a-f0-9-]{36}$/);
      const editor=page.getByRole('region',{name:'Редактор Excel'});
      const grid=editor.getByRole('grid',{name:'Строки Excel'});
      await expect(editor.getByRole('region',{name:'Результат проверки графика'})).toBeVisible();
      if(version===2) {
        await grid.getByRole('gridcell',{name:'?',exact:true}).click();
        await expect(editor.getByLabel('Адрес ячейки')).toHaveText(address);
        const cell=editor.getByLabel('Содержимое ячейки');
        await expect(cell).toHaveValue('?');
        await cell.fill('ТО2');
        await cell.press('Enter');
        await editor.getByRole('button',{name:'Сохранить без публикации',exact:true}).click();
        await expect(page).toHaveURL(/\/planning\?.*version=2/);
        await page.reload();
        await expect(grid.getByRole('row').filter({hasText:'Проверка насоса'}).getByRole('gridcell',{name:'ТО2',exact:true})).toHaveCount(2);
        await expect(grid.getByRole('gridcell',{name:'?',exact:true})).toHaveCount(0);
      }
      const preparation=page.getByRole('dialog',{name:'Подготовить ППР'});
      await editor.getByTitle('Подготовить ППР',{exact:true}).click();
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
      await date.getByLabel('Дата',{exact:true}).fill(`15.02.${scenario.year}`);
      await date.getByRole('button',{name:'Применить',exact:true}).click();
      await preparation.getByLabel('Поиск редакции').fill('TEST-REG-01');
      await preparation.getByRole('button',{name:'Найти редакции',exact:true}).click();
      await preparation.getByLabel('Привязка для выбранных строк').selectOption(scenario.bindingId);
      await preparation.getByRole('checkbox',{name:/B5 · Проверка насоса/}).check();
      await preparation.getByLabel('Основание сопоставления').fill('TEST: сверены актив и утверждённая редакция');
      await preparation.getByRole('button',{name:'Проверить связи',exact:true}).click();
      await expect(preparation.getByText('E5 · пусто',{exact:true})).toBeVisible();
      await preparation.getByRole('button',{name:'Подтвердить связи без публикации',exact:true}).click();
      await expect(preparation.getByText('Сохранено связей: 1',{exact:true})).toBeVisible();
      await preparation.screenshot({path:info.outputPath(`source-link-${index+1}.png`)});
      books.push({book_id,name,bytes,version,address});
      expect(await readCalendar()).toEqual(before);
    }
  } else {
    const headers={'X-CSRF-Token':csrf!};
    for(const date of ['09','11']) {
      const marker=randomUUID().slice(0,8);
      const bytes=Buffer.from(execFileSync(python!,['-c',fixture,`${scenario.year}-02-${date}`,marker],{encoding:'utf8',
        env:{...process.env,PYTHONPATH:resolve('../backend'),PYTHONUTF8:'1'}}).trim(),'base64');
      const name=`Учебный февраль ${date} ${marker}.xlsx`;
      const saved=await page.request.post(`${api}/workbooks`,{headers,multipart:{document_type:'maintenance_schedule',
        file:{name,mimeType,buffer:bytes}}});
      expect(saved.status()).toBe(201);
      const {book_id}=await saved.json(), workbook=`${api}/workbooks/${book_id}/versions/1`;
      const choices=await (await page.request.get(`${workbook}/preparation/row-links?checked_on=${scenario.ruleDay}`)).json();
      const choice=choices.items.find((row:{binding_id:string})=>row.binding_id===scenario.bindingId);
      const target=Object.fromEntries(['binding_id','binding_revision','equipment_id','operation_template_id','maintenance_rule_id','regulation_edition_id']
        .map(key=>[key,choice[key]]));
      const linked=await page.request.post(`${workbook}/preparation/row-links`,{headers,data:{
        sheet:'Февраль',checked_on:scenario.ruleDay,request_id:randomUUID(),expected_revision:0,
        source_sha256:createHash('sha256').update(bytes).digest('hex'),reason:'TEST: сверка редакции',
        manual:{axis:'days',header_row:1,title_column:'B',period_row:2,calendar_start_column:'F',calendar_end_column:'F'},
        rows:[{row:3,header_row:1,address:'B3',target}],
      }});
      expect(linked.status(),await linked.text()).toBe(200);
      books.push({book_id,name,bytes,version:1,address:'F3'});
    }
  }
  await page.goto(`/planning?mode=requirements&requirements_start=${scope.starts_on}&requirements_end=${scope.ends_on}`);
  const normative=page.waitForResponse(response=>response.request().method()==='POST'&&
    new URL(response.url()).pathname===`${api}/planning-requirements/preview`);
  await page.getByRole('button',{name:'Рассчитать план обслуживания',exact:true}).click();
  const preview=await normative;
  expect(preview.ok()).toBe(true);
  const item=(await preview.json()).items.find((row:{operation_code:string})=>row.operation_code==='TEST-REG-01');
  expect(item).toMatchObject({earliest_date:`${scenario.year}-02-10`,due_date:`${scenario.year}-02-15`});
  const card=page.getByRole('article').filter({hasText:'TEST-REG-01'});
  await card.getByRole('button',{name:'Сопоставить отметку Excel',exact:true}).click();
  const form=page.getByRole('region',{name:'Сохранение общего состава'});
  for(const book of books) {
    await form.getByLabel('Исходная книга',{exact:true}).selectOption(book.book_id);
    await form.getByLabel('Версия исходной книги',{exact:true}).selectOption(String(book.version));
    await form.getByLabel('Лист отметки',{exact:true}).selectOption('Февраль');
    await form.getByLabel('Адрес отметки',{exact:true}).fill(book.address);
    await form.getByLabel('Основание связи с обязательством',{exact:true}).fill('TEST: сверена исходная отметка');
    await form.getByRole('button',{name:'Добавить для сравнения',exact:true}).click();
    await expect(form.getByRole('list',{name:'Выбранные отметки'})).toContainText(book.name);
  }
  await form.getByText('Условия расчёта: полезное время и доступ',{exact:true}).click();
  await form.getByLabel('Способ учёта ёмкости').selectOption('daily');
  await form.getByLabel('Полезная ёмкость сотрудника за 24 часа присутствия').fill('24');
  await form.getByLabel('Источник политики ёмкости').fill('TEST: учебная подтверждённая ёмкость');
  await form.getByLabel('Статус полезной ёмкости').selectOption('confirmed');
  await form.getByLabel('Режим доступа к объекту').selectOption('unrestricted');
  await form.getByLabel('Основание режима доступа').fill('TEST: учебный открытый доступ');
  await form.getByLabel('Статус доступа к объекту').selectOption('confirmed');
  const portfolioPreview=page.waitForResponse(response=>response.request().method()==='POST'&&
    new URL(response.url()).pathname===`${api}/portfolio-plans/preview`);
  await form.getByRole('button',{name:'Проверить общий черновик',exact:true}).click();
  const previewResponse=await portfolioPreview;
  expect(previewResponse.ok(),await previewResponse.text()).toBe(true);
  const evidence=form.getByRole('list',{name:'Проверенные отметки'});
  await expect(evidence.getByRole('listitem')).toHaveCount(2);
  await expect(form.getByText(/^1 новых работ/)).toBeVisible();
  await form.getByLabel('Основание общего плана').fill('TEST: проверены два исходника');
  await form.getByRole('button',{name:'Сохранить общий план',exact:true}).click();
  await expect(page).toHaveURL(/portfolio_revision=1/);
  await page.reload();
  await page.getByText('Исходные отметки Excel · версия 1',{exact:true}).click();
  const frozen=page.getByRole('list',{name:'Проверенные отметки'}).last();
  for(const book of books) {
    await expect(frozen).toContainText(book.name);
    const original=await page.request.get(`${api}/workbooks/${book.book_id}/versions/1/xlsx`);
    expect(original.ok()).toBe(true);
    expect(await original.body()).toEqual(book.bytes);
  }
  expect(await (await page.request.get(calendar)).json()).toEqual(before);
  await frozen.screenshot({path:info.outputPath(`source-evidence-${width}.png`)});

  const saved=page.getByRole('region',{name:'Сохранённая версия плана'});
  const steps=saved.getByRole('navigation',{name:'Этапы работы с планом'});
  await steps.getByRole('button',{name:'Даты и бригады',exact:true}).click();
  await saved.getByRole('button',{name:'Рассчитать два варианта'}).click();
  const balanced=saved.getByRole('region',{name:'Вариант с балансировкой'});
  await expect(balanced).toContainText('покрытие 1/1',{timeout:35000});
  await balanced.getByRole('button',{name:'Посмотреть размещения'}).click();
  const placement=balanced.getByRole('list',{name:'Размещения варианта'});
  await placement.getByText('Исходное расписание Excel · 2',{exact:true}).click();
  await expect(placement).toContainText('Норматив:');
  await expect(placement).toContainText('Есть исходная отметка вне допустимых дат.');
  await expect(placement).toContainText('Календарь: не опубликовано из этого плана');
  for(const book of books)await expect(placement).toContainText(book.name);
  const identity=new URL(page.url()).searchParams.get('portfolio');
  const runs=await page.request.get(`${api}/draft-plans/${identity}/optimization-runs`);
  expect(runs.ok()).toBe(true);
  const run=(await runs.json()).items[0];
  const placements=await page.request.get(`${api}/optimization-runs/${run.run_id}/placements?kind=optimized&compare=true`);
  expect(placements.ok()).toBe(true);
  const version=await placements.json();
  expect(version.comparison[item.requirement_id]).toMatchObject({
    earliest_date:`${scenario.year}-02-10`,due_date:`${scenario.year}-02-15`,published:[],
  });
  expect(version.items).toHaveLength(1);
  expect(version.items[0]).toMatchObject({occurrence_id:item.requirement_id,start_at:expect.stringMatching(`${scenario.year}-02-15`)});
  await placement.screenshot({path:info.outputPath(`compare-four-states-${width}.png`)});
  await balanced.getByLabel('Причина применения варианта').fill('TEST: приняты дата и бригада варианта');
  await balanced.getByRole('button',{name:'Применить в новую версию'}).click();
  await expect(page).toHaveURL(/portfolio_revision=2/);
  expect(await (await page.request.get(calendar)).json()).toEqual(before);

  if(publish) {
    await steps.getByRole('button',{name:'Утверждение и выпуск',exact:true}).click();
    const pane=saved.getByRole('region',{name:'Утверждение и публикация плана'});
    await pane.getByRole('button',{name:'Подготовить предложение к публикации'}).click();
    await pane.getByRole('button',{name:/TEST-REG-01 ·/}).click();
    await pane.getByLabel('Меры безопасности для регламента').fill('TEST: процедура безопасности учебной работы');
    await pane.getByRole('button',{name:'Подтвердить дополнения к регламенту'}).click();
    await pane.getByLabel('Состав и границы публикации').fill('TEST: одно подтверждённое обязательство февраля');
    await pane.getByLabel('Основание предложения').fill('TEST: сверены источники, норма и вариант');
    const prepareResponse=page.waitForResponse(response=>response.request().method()==='POST'&&
      new URL(response.url()).pathname===`${api}/draft-plans/${identity}/publication-proposals`);
    await pane.getByRole('button',{name:'Сохранить предложение на утверждение'}).click();
    const prepared=await prepareResponse;
    expect(prepared.status()).toBe(201);
    const {proposal_id}=await prepared.json();
    const proposalPath=`${api}/publication-proposals/${proposal_id}`;
    const offer=pane.getByRole('region',{name:'Предложение публикации'});
    await expect(offer.getByRole('status',{name:'Состояние предложения'})).toContainText('Ожидает утверждения');
    await offer.getByLabel('Основание решения главного инженера').fill('TEST: подтверждён состав и назначение');
    await offer.getByRole('checkbox',{name:/Проверены выбранный состав/}).check();
    const approveResponse=page.waitForResponse(response=>response.request().method()==='POST'&&
      new URL(response.url()).pathname===`${proposalPath}/approve`);
    await offer.getByRole('button',{name:'Утвердить предложение',exact:true}).click();
    const approved=await approveResponse;
    expect(approved.ok()).toBe(true);
    expect(await approved.json()).toMatchObject({proposal_id,state:'approved'});
    await expect(offer.getByRole('status',{name:'Состояние предложения'})).toContainText('Утверждено');
    expect(await (await page.request.get(calendar)).json()).toEqual(before);
    expect(readRelease()).toEqual(emptyRelease);
    const sent:{idempotency_key:string}[]=[],receipts:string[]=[];
    await page.route(url=>url.pathname===`${proposalPath}/publish`,async route=>{
      sent.push(route.request().postDataJSON());
      const upstream=await route.fetch();
      expect(upstream.ok()).toBe(true);
      const body=await upstream.json();
      expect(body).toMatchObject({proposal_id,state:'published'});
      receipts.push(body.publication_id);
      if(sent.length===1)return route.fulfill({status:408,json:{detail:'TEST: квитанция потеряна после записи'}});
      return route.fulfill({response:upstream});
    });
    await offer.getByRole('checkbox',{name:/Создать утверждённые задания/}).check();
    await offer.getByRole('button',{name:'Опубликовать утверждённый план'}).click();
    await expect(pane.getByRole('alert')).toContainText('квитанция потеряна');
    const firstCalendar=await readCalendar();
    expect(firstCalendar).toHaveLength(1);
    const firstRelease=readRelease();
    expect(firstRelease).toEqual({schedules:1,entries:1,orders:1,workers:scenario.workerIds,obligations:[item.requirement_id],
      receipts:[{proposal_id,publication_id:receipts[0],key:sent[0].idempotency_key,actor:scenario.chiefId}],
      events:[{entity_id:receipts[0],actor:scenario.chiefId}]});
    await expect(offer.getByRole('button',{name:'Опубликовать утверждённый план'})).toBeDisabled();
    await offer.getByRole('button',{name:'Проверить, состоялся ли выпуск'}).click();
    await expect(offer.getByRole('status',{name:'Состояние предложения'})).toContainText('Опубликовано');
    expect(sent[0]).toHaveProperty('idempotency_key',expect.any(String));
    expect(sent).toEqual([sent[0]]);
    expect(receipts[0]).toMatch(/^[a-f0-9-]{36}$/);
    expect(receipts).toEqual([receipts[0]]);
    expect(await readCalendar()).toEqual(firstCalendar);
    expect(readRelease()).toEqual(firstRelease);
    const after=await page.request.get(`${api}/optimization-runs/${run.run_id}/placements?kind=optimized&compare=true`);
    const comparison=(await after.json()).comparison[item.requirement_id];
    expect(comparison.workbook_evidence).toEqual(version.comparison[item.requirement_id].workbook_evidence);
    expect(comparison.published).toHaveLength(1);
    expect(comparison.published[0]).toMatchObject({revision:2,status:'assigned'});
    await offer.getByRole('link',{name:'Открыть календарь',exact:true}).click();
    await expect(page).toHaveURL(/\/calendar\?date=.*-02-01/);
    await expect(page.getByRole('heading',{name:'Календарь ППР',exact:true})).toBeVisible();
    await page.getByRole('button',{name:'Список',exact:true}).click();
    await page.getByText('TEST approved pump inspection',{exact:true}).click();
    const order=page.getByRole('link',{name:'Открыть наряд',exact:true});
    await expect(order).toHaveAttribute('href',new RegExp(`/${comparison.published[0].task_id}$`));
    await page.screenshot({path:info.outputPath('calendar-order-1440.png'),animations:'disabled'});
    await order.click();
    await expect(page).toHaveURL(new RegExp(`/${comparison.published[0].task_id}$`));
  }
  expect(pageErrors).toEqual([]);
});
