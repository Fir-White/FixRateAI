import {execFileSync} from 'node:child_process';
import {createHash,randomUUID} from 'node:crypto';
import {resolve} from 'node:path';
import {expect,test} from '@playwright/test';

const api='/api/v1/maintenance';
const fixture=`
from base64 import b64encode
from sys import argv
from app.catalog_excel import write_workbook
rows=[["Код","Операция","Вид ТО","Периодичность","Норма","Февраль"],
      ["","","","","",argv[1]],["1","Осмотр","ТО2","1/мес",""," ТО2 "]]
print(b64encode(write_workbook({"Февраль":rows})).decode())
`;

for(const width of [1440,390])test(`real common portfolio · две книги, одно обязательство · ${width}px`,async({page,context},info)=>{
  const raw=process.env.FIXRATE_COMMON_PLANNING_FIXTURE, password=process.env.FIXRATE_TEST_PASSWORD;
  const python=process.env.FIXRATE_XLSX_PYTHON;
  const publish=process.env.FIXRATE_TEST_PUBLISH==='1';
  test.skip(!raw||!password||!python,'Требуются --common-planning и локальный Python для XLSX.');
  test.skip(publish&&width!==1440,'Проверка выпуска использует отдельный одноразовый стенд.');
  test.setTimeout(75_000);
  const scenario=JSON.parse(raw!);
  expect(scenario.baseUrl).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/);
  await page.setViewportSize({width,height:900});
  const login=await context.request.post('/api/v1/auth/login',{data:{email:scenario.chiefEmail,password}});
  expect(login.ok()).toBe(true);
  const headers={'X-CSRF-Token':(await login.json()).csrfToken};
  const scope={starts_on:`${scenario.year}-01-01`,ends_on:`${scenario.year}-12-31`};
  const preview=await (await page.request.post(`${api}/planning-requirements/preview`,{headers,data:scope})).json();
  const item=preview.items.find((row:{operation_code:string})=>row.operation_code==='TEST-REG-01');
  expect(item).toMatchObject({earliest_date:`${scenario.year}-02-10`,due_date:`${scenario.year}-02-15`});
  const calendar=`${api}/ui/calendar?year=${scenario.year}&month=2`;
  const before=await (await page.request.get(calendar)).json();
  const books:{book_id:string;name:string;bytes:Buffer;workbook:string}[]=[];
  for(const date of ['09','11']) {
    const bytes=Buffer.from(execFileSync(python!,['-c',fixture,`${scenario.year}-02-${date}`],{encoding:'utf8',
      env:{...process.env,PYTHONPATH:resolve('../backend'),PYTHONUTF8:'1'}}).trim(),'base64');
    const name=`Учебный февраль ${date} ${randomUUID().slice(0,8)}.xlsx`;
    const saved=await page.request.post(`${api}/workbooks`,{headers,multipart:{document_type:'maintenance_schedule',
      file:{name,mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:bytes}}});
    expect(saved.status()).toBe(201);
    const {book_id}=await saved.json(), workbook=`${api}/workbooks/${book_id}/versions/1`;
    const choices=await (await page.request.get(`${workbook}/preparation/row-links?checked_on=${scenario.ruleDay}`)).json();
    const choice=choices.items.find((row:{binding_id:string})=>row.binding_id===item.binding_id);
    const target=Object.fromEntries(['binding_id','binding_revision','equipment_id','operation_template_id','maintenance_rule_id','regulation_edition_id']
      .map(key=>[key,choice[key]]));
    const linked=await page.request.post(`${workbook}/preparation/row-links`,{headers,data:{
      sheet:'Февраль',checked_on:scenario.ruleDay,request_id:randomUUID(),expected_revision:0,
      source_sha256:createHash('sha256').update(bytes).digest('hex'),reason:'TEST: сверка редакции',
      manual:{axis:'days',header_row:1,title_column:'B',period_row:2,calendar_start_column:'F',calendar_end_column:'F'},
      rows:[{row:3,header_row:1,address:'B3',target}],
    }});
    expect(linked.status(),await linked.text()).toBe(200);
    books.push({book_id,name,bytes,workbook});
  }
  await page.goto(`/planning?mode=requirements&requirements_start=${scope.starts_on}&requirements_end=${scope.ends_on}`);
  await page.getByRole('button',{name:'Рассчитать план обслуживания',exact:true}).click();
  const card=page.getByRole('article').filter({hasText:'TEST-REG-01'});
  await card.getByRole('button',{name:'Сопоставить отметку Excel',exact:true}).click();
  const form=page.getByRole('region',{name:'Сохранение общего состава'});
  for(const book of books) {
    await form.getByLabel('Исходная книга',{exact:true}).selectOption(book.book_id);
    await form.getByLabel('Версия исходной книги',{exact:true}).selectOption('1');
    await form.getByLabel('Лист отметки',{exact:true}).selectOption('Февраль');
    await form.getByLabel('Адрес отметки',{exact:true}).fill('F3');
    await form.getByLabel('Основание связи с обязательством',{exact:true}).fill('TEST: сверена исходная отметка');
    await form.getByRole('button',{name:'Добавить для сравнения',exact:true}).click();
    await expect(form.getByRole('list',{name:'Выбранные отметки'})).toContainText(book.name);
  }
  await form.getByText('Условия расчёта: полезное время и доступ',{exact:true}).click();
  await form.getByLabel('Полезная ёмкость сотрудника за 24 часа присутствия').fill('24');
  await form.getByLabel('Источник политики ёмкости').fill('TEST: учебная подтверждённая ёмкость');
  await form.getByLabel('Статус полезной ёмкости').selectOption('confirmed');
  await form.getByLabel('Режим доступа к объекту').selectOption('unrestricted');
  await form.getByLabel('Основание режима доступа').fill('TEST: учебный открытый доступ');
  await form.getByLabel('Статус доступа к объекту').selectOption('confirmed');
  await form.getByRole('button',{name:'Проверить общий черновик',exact:true}).click();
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
    expect(await (await page.request.get(`${book.workbook}/xlsx`)).body()).toEqual(book.bytes);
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
    await pane.getByRole('button',{name:'Сохранить предложение на утверждение'}).click();
    const offer=pane.getByRole('region',{name:'Предложение публикации'});
    await expect(offer.getByRole('status',{name:'Состояние предложения'})).toContainText('Ожидает утверждения');
    await offer.getByLabel('Основание решения главного инженера').fill('TEST: подтверждён состав и назначение');
    await offer.getByRole('checkbox',{name:/Проверены выбранный состав/}).check();
    await offer.getByRole('button',{name:'Утвердить предложение',exact:true}).click();
    await expect(offer.getByRole('status',{name:'Состояние предложения'})).toContainText('Утверждено');
    expect(await (await page.request.get(calendar)).json()).toEqual(before);
    const sent:string[]=[];
    await page.route(url=>url.pathname.endsWith('/publish'),async route=>{
      sent.push(route.request().postDataJSON().idempotency_key);
      const upstream=await route.fetch();
      expect(upstream.ok()).toBe(true);
      if(sent.length===1)return route.fulfill({status:408,json:{detail:'TEST: квитанция потеряна после записи'}});
      return route.fulfill({response:upstream});
    });
    await offer.getByRole('checkbox',{name:/Создать утверждённые задания/}).check();
    await offer.getByRole('button',{name:'Опубликовать утверждённый план'}).click();
    await expect(pane.getByRole('alert')).toContainText('квитанция потеряна');
    await offer.getByRole('button',{name:'Опубликовать утверждённый план'}).click();
    await expect(offer.getByRole('status',{name:'Состояние предложения'})).toContainText('Опубликовано');
    expect(sent).toEqual([sent[0],sent[0]]);
    const current=await (await page.request.get(calendar)).json();
    expect(current.filter((row:{operationCode:string})=>row.operationCode==='TEST-REG-01')).toHaveLength(1);
    const after=await page.request.get(`${api}/optimization-runs/${run.run_id}/placements?kind=optimized&compare=true`);
    const comparison=(await after.json()).comparison[item.requirement_id];
    expect(comparison.workbook_evidence).toEqual(version.comparison[item.requirement_id].workbook_evidence);
    expect(comparison.published).toHaveLength(1);
    expect(comparison.published[0]).toMatchObject({revision:2,status:'assigned'});
    await offer.getByRole('link',{name:'Открыть календарь',exact:true}).click();
    await expect(page).toHaveURL(/\/calendar\?date=.*-02-01/);
  }
});
