import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdirSync } from 'node:fs';
import { delimiter, resolve } from 'node:path';
import { expect, test, type Locator, type Page } from '@playwright/test';

const source = `
from base64 import b64encode
import sys
from app.catalog_excel import write_workbook
from app.integration.workbook_schedule import SCHEDULE_HEADERS, SCHEDULE_SHEET
code, asset, day = sys.argv[1:]
rows = [SCHEDULE_HEADERS, [code, asset, "", day + "T10:00", day, "1.25", code]]
print(b64encode(write_workbook({SCHEDULE_SHEET: rows})).decode())
`;
const api='/api/v1/maintenance';

async function signIn(page:Page, role:string, password:string) {
  await page.goto('/login');
  await page.getByLabel('Email',{exact:true}).fill(`fixrate-demo-${role}@example.test`);
  await page.getByLabel('Пароль',{exact:true}).fill(password);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
}

async function expectSingleChevron(field:Locator) {
  await expect(field).toHaveCSS('background-image', /^url\("data:image\/svg\+xml,[^\"]+"\)$/);
  await expect(field).toHaveCSS('background-repeat', 'no-repeat');
  await expect(field).toHaveCSS('background-size', '15px 15px');
}

for(const width of [1440,1024,768,390,320]) {
  test.describe(`Размер ${width}px`,()=>{
  test.use({isMobile:width<=390,hasTouch:width<=390});
  test(`Загрузка графика · вид формы при ${width}px`,async({page},info)=>{
    const password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!password,'Нужна тестовая сессия главного инженера');
    await page.setViewportSize({width,height:900});
    await signIn(page,'chief_engineer',password!);
    await page.goto('/planning/upload');
    const form=page.getByRole('form',{name:'Загрузить график'});
    const submit=form.getByRole('button',{name:'Перейти к проверке'});
    const file=form.getByLabel('Исходный XLSX');
    const dropzone=form.locator('.fr-file-target');
    const documentType=form.getByRole('combobox',{name:'Использовать документ как'});
    await expect(form).toBeVisible();
    if(width<=390) await expect(dropzone.getByText('Файл XLSX',{exact:true})).toBeVisible();
    await page.evaluate(()=>document.fonts.ready.then(()=>{}));
    await expectSingleChevron(documentType);
    await documentType.hover();
    await expectSingleChevron(documentType);
    await documentType.focus();
    await expectSingleChevron(documentType);
    await documentType.blur();
    await page.mouse.move(0,0);
    await expect(submit).toBeDisabled();
    const formBounds=(await form.boundingBox())!;
    expect(formBounds.width).toBeLessThan(Math.min(width,720));
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    expect((await dropzone.boundingBox())!.height).toBeGreaterThanOrEqual(128);
    const buttonBounds=(await submit.boundingBox())!;
    expect(buttonBounds.x+buttonBounds.width).toBeCloseTo(formBounds.x+formBounds.width,0);
    const disabledFill=await submit.evaluate(button=>getComputedStyle(button).backgroundColor);
    await expect(submit).toHaveCSS('background-image','none');
    await page.screenshot({path:info.outputPath('empty.png'),animations:'disabled'});

    await file.setInputFiles({name:'график.csv',mimeType:'text/csv',buffer:Buffer.from('id;day')});
    await expect(form.getByRole('alert')).toHaveText('Выберите файл в формате XLSX.');
    await expect(submit).toBeDisabled();
    const drop=await page.evaluateHandle(()=>{
      const transfer=new DataTransfer();
      transfer.items.add(new File([new Uint8Array(2048)],'Годовой график обслуживания вентиляции и электроснабжения.xlsx'));
      return transfer;
    });
    await dropzone.dispatchEvent('drop',{dataTransfer:drop});
    await expect(dropzone.getByText(/Годовой график обслуживания/)).toBeVisible();
    await expect(dropzone.getByText('2 КБ',{exact:true})).toBeVisible();
    await expect(dropzone.getByText('Заменить',{exact:true})).toBeInViewport();
    const selectedBounds=(await dropzone.boundingBox())!;
    expect(selectedBounds.width).toBeCloseTo(formBounds.width,0);
    expect(selectedBounds.height).toBeLessThan(72);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await expect(form.getByRole('combobox',{name:'Использовать документ как'})).toHaveValue('maintenance_schedule');
    await expect(submit).toBeEnabled();
    await expect(submit).toHaveCSS('background-image','none');
    expect(await submit.evaluate(button=>getComputedStyle(button).backgroundColor)).not.toBe(disabledFill);
    await page.screenshot({path:info.outputPath('selected.png'),animations:'disabled'});

    const chooser=page.waitForEvent('filechooser');
    await file.click();
    await (await chooser).setFiles({name:'График ППР 2027.xlsx',mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:Buffer.alloc(4096)});
    await expect(dropzone.getByText('График ППР 2027.xlsx',{exact:true})).toBeVisible();
    await expect(dropzone.getByText('4 КБ',{exact:true})).toBeVisible();
    await expect(form.getByRole('combobox',{name:'Использовать документ как'})).toHaveValue('maintenance_schedule');

    let respond!:()=>void;
    const response=new Promise<void>(resolve=>{respond=resolve;});
    await page.route('**/api/v1/maintenance/workbooks',async route=>{
      await response;
      await route.fulfill({status:422,json:{detail:'Не удалось прочитать файл XLSX.'}});
    });
    try {
      await submit.click();
      await expect(form.getByRole('button',{name:'Загружаем…'})).toBeDisabled();
      await expect(file).toBeDisabled();
      if(width===390) await page.screenshot({path:info.outputPath('loading.png'),animations:'disabled'});
    } finally {respond();}
    await expect(form.getByRole('alert')).toBeVisible();
    await expect(dropzone.getByText('График ППР 2027.xlsx',{exact:true})).toBeVisible();
    await expect(submit).toBeDisabled();
    if(width===390||width===1440) await page.screenshot({path:info.outputPath('error.png'),animations:'disabled'});
  });
  });
}

test('Графики · от ошибки в Excel до реального наряда в календаре',async({page,browser},info)=>{
  const python=process.env.FIXRATE_XLSX_PYTHON, password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!python||!password||!process.env.FIXRATE_ORDER_TABLE_E2E,'Нужен изолированный стенд с регламентом');
  test.setTimeout(110_000);
  await page.setViewportSize({width:1440,height:960});
  await signIn(page,'chief_engineer',password!);
  const bindingRequest=await page.request.get(api+'/planning/order-table/bindings?q=ALG03');
  expect(bindingRequest.status()).toBe(200);
  const binding=(await bindingRequest.json()).items.find((item:{code:string})=>item.code==='DEMO-ALG03');
  expect(binding).toBeTruthy();
  const marker='PPR-'+randomUUID().slice(0,8);
  const day=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Yekaterinburg'}).format(new Date(Date.now()+25*86400000));
  const [year,month]=day.split('-').map(Number);
  const calendarApi=api+`/ui/calendar?year=${year}&month=${month}`;
  const readCalendar=async()=>{
    const response=await page.request.get(calendarApi);
    expect(response.ok()).toBe(true);
    return response.json();
  };
  const beforeSave=await readCalendar();
  const input=Buffer.from(execFileSync(python!,['-c',source,marker,binding.asset_code,day],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:[resolve('../backend'),resolve('..')].join(delimiter)},
  }).trim(),'base64');

  await page.goto('/planning');
  await expect(page.getByRole('heading',{name:'Графики',exact:true})).toBeVisible();
  const filter=page.getByRole('combobox',{name:'Тип графика',exact:true});
  await expectSingleChevron(filter);
  await filter.hover();
  await expectSingleChevron(filter);
  await page.getByRole('link',{name:'Загрузить график'}).click();
  await expect(page).toHaveURL(/\/planning\/upload$/);
  const upload=page.getByRole('dialog',{name:'Загрузить график'});
  await expect(upload).toBeVisible();
  await expect(page.getByRole('searchbox',{name:'Поиск графика'})).toHaveCount(0);
  await expect(page.locator('.schedule-files')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/\/planning$/);
  await expect(page.getByRole('link',{name:'Загрузить график'})).toBeFocused();
  await page.getByRole('link',{name:'Загрузить график'}).click();
  await page.getByLabel('Исходный XLSX').setInputFiles({
    name:marker+'.xlsx',mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:input,
  });
  const proceed=page.getByRole('button',{name:'Перейти к проверке',exact:true});
  await expect(proceed).toBeEnabled();
  await proceed.click();
  await expect(page).toHaveURL(/\/planning\/upload\?.*version=1/);
  await page.goBack();
  await expect(upload.getByText(marker+'.xlsx',{exact:true})).toBeVisible();
  await expect(upload.getByRole('combobox',{name:'Использовать документ как'})).toHaveValue('maintenance_schedule');
  await page.goForward();
  await page.reload();
  const url=new URL(page.url()), book=url.searchParams.get('book');
  const editor=page.getByRole('region',{name:'Редактор Excel'});
  await expect(page.getByRole('heading',{name:/Шаг 2 из 2/})).toBeVisible();
  const sheetSummary=page.locator('.schedule-sheets > summary');
  await sheetSummary.click();
  for(const name of ['Инженерная система','Назначение листа']) {
    const field=page.getByRole('combobox',{name,exact:true}).first();
    await expectSingleChevron(field);
    await field.hover();
    await expectSingleChevron(field);
    await field.focus();
    await expectSingleChevron(field);
  }
  await sheetSummary.click();
  const issue=editor.getByRole('button',{name:/График ППР · C2/});
  await expect(issue).toBeVisible();
  await expect(editor.getByRole('region',{name:'Результат проверки графика'})).toContainText('Требуется исправление данных');
  const gallery=resolve('../reports/schedules');
  mkdirSync(gallery,{recursive:true});
  await page.screenshot({path:resolve(gallery,'after-check.png'),animations:'disabled'});
  await issue.click();
  await expect(editor.getByLabel('Адрес ячейки')).toHaveText('C2');
  await editor.getByLabel('Содержимое ячейки').fill(binding.code);
  await editor.getByLabel('Содержимое ячейки').press('Enter');
  await page.evaluate(()=>{
    Object.defineProperty(navigator.clipboard,'readText',{configurable:true,value:()=>new Promise(resolve=>{
      window.addEventListener('test-clipboard-ready',()=>resolve('Код из буфера'),{once:true});
    })});
  });
  await editor.getByRole('button',{name:'Вставить',exact:true}).click();
  const attempts:{request_id:string;publish_schedule?:boolean;edits:{row:number;values:Record<string,string>}[]}[]=[];
  let markCommitted!:()=>void;
  const committed=new Promise<void>(resolve=>{markCommitted=resolve;});
  let sendReply!:()=>void;
  const replyAllowed=new Promise<void>(resolve=>{sendReply=resolve;});
  await page.route(`**/api/v1/maintenance/workbooks/${book}/versions/1/cells`,async route=>{
    if(route.request().method()!=='POST') {
      await route.continue();
      return;
    }
    attempts.push(route.request().postDataJSON());
    if(attempts.length===1) {
      const response=await route.fetch();
      expect(response.status()).toBe(200);
      expect((await response.json()).workbook.version).toBe(2);
      markCommitted();
      await replyAllowed;
      await route.fulfill({status:408,json:{detail:'Посредник не дождался квитанции о сохранении.'}});
    } else if(attempts.length===2) {
      await route.fulfill({status:500,json:{detail:'Ошибка ответа сервера.'}});
    } else if(attempts.length===3) {
      await route.fulfill({status:403,json:{detail:'Сохранение временно недоступно для вашей роли.'}});
    } else {
      await route.continue();
    }
  });
  await editor.getByRole('button',{name:'Сохранить график'}).click();
  try {
    await committed;
    await page.clock.setFixedTime(new Date(Date.now()+11_000));
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
    await expect(editor.getByRole('button',{name:'Открыть последнюю версию',exact:true})).toBeDisabled();
  } finally {sendReply();}
  await expect(editor.getByRole('alert')).toContainText('Ответ о сохранении не получен.');
  expect(attempts).toHaveLength(1);
  expect(attempts[0].request_id).toMatch(/^[a-f\d-]{36}$/i);
  expect(attempts[0].publish_schedule).toBe(false);
  expect(attempts[0].edits).toEqual(expect.arrayContaining([expect.objectContaining({row:2,values:{C:binding.code}})]));
  expect(new URL(page.url()).searchParams.get('version')).toBe('1');
  await page.evaluate(()=>window.dispatchEvent(new Event('test-clipboard-ready')));
  await expect(editor.getByText('Вставка прервана. Повторите после сохранения.',{exact:true})).toBeAttached();
  expect((await (await page.request.get(api+`/workbooks/${book}/versions`)).json()).items[0].version).toBe(2);
  await expect(editor.getByLabel('Содержимое ячейки')).toHaveValue(binding.code);
  await expect(editor.getByRole('button',{name:'Сохранить график',exact:true})).toHaveCount(0);
  await expect(editor.getByRole('button',{name:'Открыть актуальную версию'})).toBeDisabled();
  await expect(editor.getByText('Доступна более новая версия')).toHaveCount(0);
  await page.screenshot({path:info.outputPath('unconfirmed-save.png'),animations:'disabled'});
  const retry=editor.getByRole('button',{name:'Повторить сохранение'});
  const response500=page.waitForResponse(response=>response.status()===500&&response.url().endsWith('/versions/1/cells'));
  await retry.click();
  await response500;
  await expect(retry).toBeEnabled();
  await retry.click();
  await expect(editor.getByRole('alert')).toContainText('Сохранение временно недоступно для вашей роли.');
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await expect(editor.getByRole('button',{name:'Открыть актуальную версию'})).toBeDisabled();
  await retry.click();
  await expect(page).toHaveURL(/\/planning\?.*version=2/);
  expect(attempts).toHaveLength(4);
  expect(attempts).toEqual(Array(4).fill(attempts[0]));
  expect((await (await page.request.get(api+`/workbooks/${book}/versions`)).json()).items.map((item:{version:number})=>item.version)).toEqual([2,1]);
  await expect(page.getByRole('heading',{name:/Шаг 2 из 2/})).toHaveCount(0);
  await expect(editor.getByText('График сохранён без публикации',{exact:true})).toBeVisible();
  const matchingOrders=async()=>(await readCalendar()).filter((item:{occurrenceDate:string;taskId:string;operationTitle:string})=>
    item.occurrenceDate===day && item.taskId && item.operationTitle===binding.title);
  expect(await readCalendar()).toEqual(beforeSave);
  const applyAction='Применить к календарю ППР';
  const calendarDialog=page.getByRole('dialog',{name:applyAction,exact:true});
  const applyCalendar=async(label=applyAction)=>{
    await editor.getByRole('button',{name:label,exact:true}).click();
    await calendarDialog.getByRole('button',{name:'Подтвердить применение',exact:true}).click();
  };
  const cellsPath=api+`/workbooks/${book}/versions/`;
  const cellsRequests: {version:number;request_id:string;publish_schedule:boolean;edits:unknown[]}[]=[];
  page.on('request',request=>{
    const path=new URL(request.url()).pathname;
    if(request.method()==='POST'&&path.startsWith(cellsPath)&&path.endsWith('/cells')){
      cellsRequests.push({...request.postDataJSON(),version:Number(path.slice(cellsPath.length,-'/cells'.length))});
    }
  });
  await editor.getByRole('button',{name:applyAction,exact:true}).click();
  await expect(calendarDialog).toContainText('Версия 2');
  await calendarDialog.getByRole('button',{name:'Отмена',exact:true}).click();
  await expect(calendarDialog).toHaveCount(0);
  expect(cellsRequests).toHaveLength(0);
  expect(await readCalendar()).toEqual(beforeSave);
  await applyCalendar();
  await expect(editor.getByText('График сохранён. Расписание ТО и ППР обновлено')).toBeVisible();
  await expect(editor.getByText('Добавлено 1 · Изменено 0')).toBeVisible();
  expect(cellsRequests).toHaveLength(1);
  expect(cellsRequests[0]).toMatchObject({version:2,publish_schedule:true,edits:[]});
  expect(cellsRequests[0].request_id).not.toBe(attempts[0].request_id);
  expect((await (await page.request.get(api+`/workbooks/${book}/versions`)).json()).items.map((item:{version:number})=>item.version)).toEqual([2,1]);
  await page.screenshot({path:resolve(gallery,'after-save.png'),animations:'disabled'});

  const orders=await matchingOrders();
  expect(orders).toHaveLength(1);
  expect((await (await page.request.get(api+'/ui/tasks/'+orders[0].taskId)).json()).task.planningNote).toBe(marker);
  await editor.getByRole('link',{name:'Открыть календарь ППР'}).click();
  await expect(page).toHaveURL(new RegExp('/calendar\\?date='+day));
  await expect(page.getByRole('heading',{name:'Календарь ППР',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Список',exact:true}).click();
  const dateLabel=new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'long',timeZone:'UTC'}).format(new Date(day+'T12:00:00Z'));
  const dateSection=page.getByRole('heading',{name:new RegExp('^'+dateLabel+' ')}).locator('..');
  await dateSection.getByRole('button',{name:new RegExp(binding.title)}).click();
  await expect(page.getByRole('link',{name:'Открыть наряд',exact:true})).toHaveAttribute('href','/tasks/'+orders[0].taskId);
  await page.keyboard.press('Escape');
  await page.screenshot({path:resolve(gallery,'after-calendar.png'),animations:'disabled'});
  await page.goBack();
  await page.reload();
  await expect(editor.getByText('График актуален',{exact:true})).toBeVisible();
  expect(await (await page.request.get(api+`/workbooks/${book}/versions/1/xlsx`)).body()).toEqual(input);
  const savedUrl=page.url();
  await page.route('**/api/v1/maintenance/workbooks/schedules?**',async route=>{
    const url=new URL(route.request().url());
    if(url.searchParams.get('q')!==marker) {
      await route.continue();
      return;
    }
    url.searchParams.delete('offset');
    const response=await route.fetch({url:url.toString()});
    const data=await response.json();
    const saved=data.items[0];
    data.total=50;
    data.items=Array.from({length:24},(_,index)=>({...saved,book_id:randomUUID(),filename:'Другой график '+(index+1)+'.xlsx'})).concat(saved);
    await route.fulfill({response,json:data});
  });
  await page.goto('/planning');
  await page.getByRole('searchbox',{name:'Поиск графика'}).fill(marker);
  await page.getByRole('combobox',{name:'Тип графика',exact:true}).selectOption('maintenance_schedule');
  await expect(page.getByRole('searchbox',{name:'Поиск графика'})).toHaveValue(marker);
  await expect.poll(()=>new URL(page.url()).searchParams.get('schedule_q')).toBe(marker);
  await page.getByRole('button',{name:'Далее',exact:true}).click();
  await expect(page.getByText('26–50 из 50',{exact:true})).toBeVisible();
  const entry=page.getByRole('button',{name:new RegExp('^'+marker)});
  await expect(entry).toContainText('График актуален');
  await entry.scrollIntoViewIfNeeded();
  const listScroll=await page.evaluate(()=>window.scrollY);
  expect(listScroll).toBeGreaterThan(0);
  await entry.click();
  await expect(editor).toBeVisible();
  await expect(page.getByRole('heading',{name:/Шаг [12] из 2/})).toHaveCount(0);
  const checkListReturn=async()=>{
    await expect(page.getByRole('searchbox',{name:'Поиск графика'})).toHaveValue(marker);
    await expect(page.getByRole('combobox',{name:'Тип графика',exact:true})).toHaveValue('maintenance_schedule');
    await expect(page.getByText('26–50 из 50',{exact:true})).toBeVisible();
    await expect.poll(()=>page.evaluate(()=>window.scrollY)).toBe(listScroll);
  };
  await page.goBack();
  await checkListReturn();
  await page.goForward();
  await expect(editor).toBeVisible();
  await editor.getByRole('button',{name:'Закрыть таблицу',exact:true}).click();
  await checkListReturn();

  for (const role of ['engineer','executive']) {
    const context=await browser.newContext({baseURL:process.env.FIXRATE_BASE_URL,viewport:{width:390,height:900}});
    try {
      const member=await context.newPage();
      await signIn(member,role,password!);
      if(role==='engineer') {
        await member.goto('/planning/upload');
        await expect(member.getByRole('heading',{name:'Раздел недоступен'})).toBeVisible();
        await member.goto(savedUrl);
        const view=member.getByRole('region',{name:'Редактор Excel'});
        await expect(view.getByLabel('Тип графика')).toBeDisabled();
        await expect(view.getByRole('button',{name:'Сохранить график'})).toHaveCount(0);
        await view.getByRole('link',{name:'Открыть календарь ППР'}).click();
      } else {
        expect((await member.request.get(api+'/workbooks/schedules')).status()).toBe(403);
        await member.goto('/calendar?date='+day);
      }
      await expect(member).toHaveURL(new RegExp('/calendar\\?date='+day));
      expect((await member.request.get(calendarApi)).status()).toBe(200);
      expect(await member.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    } finally {await context.close();}
  }

  await page.goto(savedUrl);
  const note=editor.getByRole('gridcell',{name:marker,exact:true}).and(editor.locator('[aria-colindex="8"]'));
  await note.click();
  await expect(editor.getByLabel('Адрес ячейки')).toHaveText('G2');
  const draftNote=marker+' · черновик';
  await editor.getByLabel('Содержимое ячейки').fill(draftNote);
  await editor.getByLabel('Содержимое ячейки').press('Control+s');
  await expect(page).toHaveURL(/\/planning\?.*version=3/);
  await expect(editor.getByText('График сохранён без публикации',{exact:true})).toBeVisible();
  await expect(editor.getByText('Изменения записаны только в Excel',{exact:true})).toBeVisible();
  await expect(editor.getByRole('link',{name:'Открыть календарь ППР'})).toHaveCount(0);
  await page.screenshot({path:info.outputPath('unpublished-save.png'),animations:'disabled',fullPage:true});
  await page.reload();
  await expect(editor.getByRole('gridcell',{name:draftNote,exact:true})).toBeVisible();
  const afterDraft=(await (await page.request.get(calendarApi)).json()).filter((item:{occurrenceDate:string;taskId:string;operationTitle:string})=>
    item.occurrenceDate===day && item.taskId && item.operationTitle===binding.title);
  expect(afterDraft.map((item:{taskId:string})=>item.taskId)).toEqual([orders[0].taskId]);
  expect((await (await page.request.get(api+'/ui/tasks/'+orders[0].taskId)).json()).task.planningNote).toBe(marker);

  const versionPath=`/workbooks/${book}/versions/3`;
  const publishedPath=`**${versionPath}/cells`;
  const checkPath=`**${versionPath}/schedule-check?**`;
  const workbook=await (await page.request.get(api+versionPath)).json();
  const ready=await (await page.request.get(api+versionPath+'/schedule-check')).json();
  const failed={...ready,state:'update_failed',issue_count:1,issues:[{
    sheet:'График ППР',row:null,column:null,offset:0,task_id:null,task_title:null,
    message:'Календарь изменился параллельно. Повторите обновление расписания.',
  }]};
  await page.route(publishedPath,route=>route.request().method()==='POST'
    ?route.fulfill({json:{workbook,schedule:failed,registry_saved:0,last_row:2}})
    :route.continue());
  await page.route(checkPath,route=>route.fulfill({json:failed}));
  await applyCalendar();
  const failure=editor.getByText('Excel сохранён. Ошибка обновления расписания',{exact:true});
  await expect(failure).toBeVisible();
  await expect(editor.getByText(failed.issues[0].message,{exact:true})).toBeVisible();
  const retryPublication=editor.getByRole('button',{name:'Повторить обновление'});
  await expect(retryPublication).toBeEnabled();
  await expect(editor.getByRole('link',{name:'Открыть календарь ППР'})).toHaveCount(0);
  await page.reload();
  await expect(failure).toBeVisible();
  await page.screenshot({path:info.outputPath('calendar-update-failed.png'),animations:'disabled',fullPage:true});
  await page.setViewportSize({width:390,height:900});
  await failure.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath('calendar-update-failed-mobile.png'),animations:'disabled'});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.unroute(publishedPath);
  await page.unroute(checkPath);
  await applyCalendar('Повторить обновление');
  await expect(editor.getByText('График сохранён. Расписание ТО и ППР обновлено')).toBeVisible();
  expect((await (await page.request.get(api+'/ui/tasks/'+orders[0].taskId)).json()).task.planningNote).toBe(draftNote);
  // The attempt on V3 returns a confirmed conflict; a new explicit confirmation
  // retries that same saved version. Watch every request, not just V2.
  expect(cellsRequests.map(({version,publish_schedule})=>[version,publish_schedule]))
    .toEqual([[2,true],[2,false],[3,true],[3,true]]);
  expect(cellsRequests[1].edits).toEqual([expect.objectContaining({row:2,values:{G:draftNote}})]);
  expect(cellsRequests.slice(2).map(({edits})=>edits)).toEqual([[],[]]);
  expect(new Set(cellsRequests.map(({request_id})=>request_id)).size).toBe(4);
  expect((await (await page.request.get(api+`/workbooks/${book}/versions`)).json()).items.map((item:{version:number})=>item.version)).toEqual([3,2,1]);
});

test('Графики · ошибки XLSX и повтор загрузки',async({page},info)=>{
  const python=process.env.FIXRATE_XLSX_PYTHON, password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!python||!password,'Нужен изолированный стенд и Python');
  await page.setViewportSize({width:390,height:900});
  await signIn(page,'chief_engineer',password!);
  const blank=Buffer.from(execFileSync(python!,['-c',
    'from base64 import b64encode; from app.catalog_excel import write_workbook; print(b64encode(write_workbook({"Sheet": [[None]]})).decode())'],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:resolve('../backend')},
  }).trim(),'base64');
  await page.goto('/planning/upload');
  const form=page.getByRole('form',{name:'Загрузить график'});
  const type=form.getByRole('combobox',{name:'Использовать документ как'});
  await type.selectOption('procurement_plan');
  const file=form.getByLabel('Исходный XLSX');
  const submit=form.getByRole('button',{name:'Перейти к проверке'});
  const cases=[
    ['zero.xlsx',Buffer.alloc(0),/Размер книги должен быть/],
    ['corrupt.xlsx',Buffer.from('invalid'),/XLSX|Excel/],
    ['encrypted.xlsx',Buffer.from('D0CF11E0A1B11AE1','hex'),/незашифрованную копию/],
    ['large.xlsx',Buffer.alloc(5*1024*1024+1),/5 МиБ/],
    ['blank.xlsx',blank,/нет заполненных ячеек/],
  ] as const;
  const total=async()=>(await (await page.request.get(api+'/workbooks')).json()).total;
  const before=await total();
  for(const [name,buffer,message] of cases) {
    await file.setInputFiles({name,buffer,mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'});
    if(name==='blank.xlsx') {
      await page.route('**/api/v1/maintenance/workbooks',route=>route.abort('failed'),{times:1});
      await submit.click();
      await expect(form.getByRole('alert')).toContainText('Не удалось связаться с сервером. Повторите загрузку.');
      await expect(form.getByText(name,{exact:true})).toBeVisible();
      await expect(type).toHaveValue('procurement_plan');
    }
    if(await submit.isEnabled()) await submit.click();
    await expect(form.getByRole('alert')).toContainText(message);
    await expect(submit).toBeDisabled();
    await expect(type).toHaveValue('procurement_plan');
    await expect(page).toHaveURL(/\/planning\/upload$/);
  }
  await expect(form.getByText('blank.xlsx',{exact:true})).toBeVisible();
  await page.screenshot({path:info.outputPath('blank-workbook.png'),animations:'disabled'});
  await type.selectOption('other');
  await expect(form.getByRole('alert')).toContainText('нет заполненных ячеек');
  await expect(submit).toBeDisabled();
  expect(await total()).toBe(before);
});

for(const during of ['focus','save','late-save','typing'] as const) {
  test(`Графики · восстановление сессии Excel при ${during}`,async({page,context},info)=>{
    const python=process.env.FIXRATE_XLSX_PYTHON, password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!python||!password,'Нужен изолированный стенд и Python');
    test.setTimeout(60_000);
    await page.setViewportSize(during==='focus'?{width:1440,height:900}:{width:390,height:844});
    await signIn(page,'chief_engineer',password!);
    const me=await (await page.request.get('/api/v1/auth/session')).json();
    const marker='SESSION-'+randomUUID().slice(0,8);
    const content=Buffer.from(execFileSync(python!,['-c',[
      'from base64 import b64encode', 'from app.catalog_excel import write_workbook',
      'print(b64encode(write_workbook({"Лист": [["Показатель", "Значение"], ["Контроль", "Исходное"]]})).decode())',
    ].join('\n')],{encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:resolve('../backend')}}).trim(),'base64');

    let assistantUnavailable=0;
    await page.route('**/api/v1/assistant/**',async route=>{
      assistantUnavailable++;
      await route.fulfill({status:503,json:{detail:'Сервис ИИ временно недоступен.'}});
    });
    expect(await page.evaluate(async()=>(await fetch('/api/v1/assistant/capabilities')).status)).toBe(503);
    const assistantBefore=assistantUnavailable;
    await page.goto('/planning/upload');
    await page.getByRole('combobox',{name:'Использовать документ как'}).selectOption('other');
    await page.getByLabel('Исходный XLSX').setInputFiles({
      name:marker+'.xlsx',buffer:content,mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    });
    await page.getByRole('button',{name:'Перейти к проверке'}).click();
    const editor=page.getByRole('region',{name:'Редактор Excel'});
    await editor.getByRole('button',{name:'Завершить проверку'}).click();
    await expect(page).toHaveURL(/\/planning\?.*version=1/);
    const path=page.url();
    const book=new URL(path).searchParams.get('book');
    const cell=editor.getByLabel('Содержимое ячейки');
    if(during==='focus') await editor.getByRole('button',{name:'На весь экран'}).click();
    await editor.getByRole('gridcell',{name:'Исходное',exact:true}).click();
    await cell.fill(marker);
    if(during!=='typing') await cell.press('Enter');
    const save=editor.getByRole('button',{name:'Сохранить график'});
    const attempts:unknown[]=[];
    let releaseOldResponse!:()=>void;
    let sawOldResponse!:()=>void;
    const delayedResponse=new Promise<void>(resolve=>{releaseOldResponse=resolve;});
    const watchOldResponse=new Promise<void>(resolve=>{sawOldResponse=resolve;});
    const savePath=`**/api/v1/maintenance/workbooks/${book}/versions/1/cells`;
    await page.route(savePath,async route=>{
      if(route.request().method()!=='POST') return route.continue();
      attempts.push(route.request().postDataJSON());
      if(during==='focus'&&attempts.length===1) {
        const result=await route.fetch();
        expect(result.status()).toBe(200);
        expect((await result.json()).workbook.version).toBe(2);
        await route.abort('failed');
      } else if(during==='late-save'&&attempts.length===1) {
        const result=await route.fetch();
        expect(result.status()).toBe(401);
        sawOldResponse();
        await delayedResponse;
        await route.fulfill({response:result});
      } else await route.continue();
    });
    if(during==='focus') {
      await save.click();
      await expect(editor.getByRole('button',{name:'Повторить сохранение'})).toBeVisible();
    }
    // Expire the browser's authentication cookie and let the real API reject the old session.
    await context.clearCookies({name:'fixrate_session'});
    const denied=page.waitForResponse(response=>response.status()===401&&response.url().endsWith(
      during==='save'?'/versions/1/cells':'/auth/session'));
    if(during==='save'||during==='late-save') await save.click();
    if(during==='late-save') await watchOldResponse;
    if(during!=='save') await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
    await denied;
    const dialog=page.getByRole('dialog',{name:'Войдите снова'});
    await expect(dialog).toBeVisible();
    await expect(page).toHaveURL(path);
    await expect(cell).toHaveValue(marker);
    await expect(during==='late-save'?editor.getByRole('button',{name:'Сохраняем график…'}):save).toBeDisabled();
    if(during==='focus') {
      const detailsPath=`**/api/v1/maintenance/workbooks/${book}/versions/1`;
      await page.route(detailsPath,route=>route.fulfill({status:503,json:{detail:'Хранилище книги временно недоступно.'}}));
      const outage=page.waitForResponse(response=>response.status()===503&&response.url().endsWith(`/workbooks/${book}/versions/1`));
      await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
      await outage;
      await expect(dialog).toBeVisible();
      await expect(cell).toHaveValue(marker);
      await dialog.getByLabel('Пароль').focus();
      await page.keyboard.press('Tab');
      await expect(dialog.getByRole('button',{name:'Войти',exact:true})).toBeFocused();
      await page.unroute(detailsPath);
    }
    await page.screenshot({path:info.outputPath('session-expired.png'),animations:'disabled'});
    await dialog.getByLabel('Пароль').fill('synthetic-wrong-password');
    await expect(dialog.getByLabel('Пароль')).toHaveAttribute('type','password');
    await dialog.getByRole('button',{name:'Войти',exact:true}).click();
    await expect(dialog.getByRole('alert')).toContainText('Неверный email или пароль');
    await expect(cell).toHaveValue(marker);
    if(during==='typing') await page.screenshot({path:info.outputPath('session-password-rejected.png'),animations:'disabled'});
    const loginRequest=page.waitForRequest(request=>request.method()==='POST'&&request.url().endsWith('/api/v1/auth/login'));
    await dialog.getByLabel('Пароль').fill(password!);
    await dialog.getByRole('button',{name:'Войти',exact:true}).click();
    expect((await loginRequest).postDataJSON().site_id).toBe(me.profile.siteId);
    await expect(dialog).toHaveCount(0);
    await expect(page).toHaveURL(path);
    await expect(cell).toHaveValue(marker);
    if(during==='late-save') {
      const pastDenial=page.waitForResponse(response=>response.status()===401&&response.url().endsWith('/versions/1/cells'));
      releaseOldResponse();
      await pastDenial;
      await expect(save).toBeEnabled();
      await expect(dialog).toHaveCount(0);
    }
    const retry=during==='focus'?editor.getByRole('button',{name:'Повторить сохранение'}):save;
    await retry.click();
    await expect(page).toHaveURL(/\/planning\?.*version=2/);
    expect(attempts).toHaveLength(during==='typing'?1:2);
    if(during==='focus') expect(attempts[1]).toEqual(attempts[0]);
    expect((await (await page.request.get(api+`/workbooks/${book}/versions`)).json()).items.map((item:{version:number})=>item.version)).toEqual([2,1]);
    await page.reload();
    await expect(editor.getByRole('gridcell',{name:marker,exact:true})).toBeVisible();
    expect(assistantUnavailable).toBe(assistantBefore);
  });
}

test.describe('Мобильная загрузка дубликата с другим назначением',()=>{
  test.use({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
  test('Графики · сохранённое назначение дубликата видно до открытия',async({page},info)=>{
    const python=process.env.FIXRATE_XLSX_PYTHON, password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!python||!password,'Нужен изолированный стенд и Python');
    const program=String.raw`
from base64 import b64encode
from app.catalog_excel import write_workbook
import sys
print(b64encode(write_workbook({"Оборудование": [["Код", "Наименование"], [sys.argv[1], "Учебный насос"]]})).decode())
`;
    const buffer=Buffer.from(execFileSync(python!,['-c',program,randomUUID()],{encoding:'utf8',
      env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:resolve('../backend')}}).trim(),'base64');
    const name='График обслуживания учебного насоса.xlsx';
    await signIn(page,'chief_engineer',password!);
    async function upload(type:'registry'|'maintenance_schedule') {
      await page.goto('/planning/upload');
      await page.getByLabel('Исходный XLSX').setInputFiles({name,buffer,
        mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'});
      await page.getByLabel('Использовать документ как').selectOption(type);
      await page.getByRole('button',{name:'Перейти к проверке'}).tap();
    }
    await upload('registry');
    await page.getByRole('button',{name:'Завершить проверку'}).tap();
    await expect(page).toHaveURL(/\/planning\?.*version=1/);
    const originalId=new URL(page.url()).searchParams.get('book');

    await upload('maintenance_schedule');
    const duplicate=page.locator('#schedule-upload-duplicate');
    await expect(duplicate).toBeFocused();
    await expect(duplicate).toContainText('Сохранённое назначение — Реестр оборудования.');
    await expect(duplicate).toContainText('Чтобы изменить назначение, откройте книгу');
    await expect(page.getByLabel('Использовать документ как')).toHaveValue('maintenance_schedule');
    await expect(page.getByLabel('Использовать документ как')).toBeDisabled();
    await expect(page.getByRole('button',{name:'Перейти к проверке'})).toHaveCount(0);
    await expect(page.getByRole('button',{name:'Открыть сохранённую книгу'})).toBeInViewport();
    await page.screenshot({path:info.outputPath('duplicate-purpose-390.png'),animations:'disabled'});
    await page.getByRole('button',{name:'Открыть сохранённую книгу'}).tap();
    await expect(page).toHaveURL(/\/planning\?.*version=1/);
    expect(new URL(page.url()).searchParams.get('book')).toBe(originalId);
    await expect(page.getByLabel('Тип графика')).toHaveValue('registry');
    await page.reload();
    await expect(page.getByLabel('Тип графика')).toHaveValue('registry');
  });
});

test('Графики · сохранение закупок, дубликат и сводка руководителя',async({page,browser})=>{
  const python=process.env.FIXRATE_XLSX_PYTHON, password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!python||!password,'Нужен изолированный стенд и Python');
  test.setTimeout(90_000);
  const program=String.raw`
from base64 import b64encode
from app.catalog_excel import write_workbook
blob = write_workbook({"Материалы": [
    ["Наименование", "Дата закупки", "Количество", "Ед. изм.", "Цена, ₽"],
    ["Фильтр", "2027-03-21", "4", "шт.", "6000"],
]})
print(b64encode(blob).decode())
`;
  const buffer=Buffer.from(execFileSync(python!,['-c',program],{encoding:'utf8',
    env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:resolve('../backend')}}).trim(),'base64');
  await signIn(page,'chief_engineer',password!);
  async function upload() {
    await page.goto('/planning/upload');
    await page.getByLabel('Исходный XLSX').setInputFiles({
      name:'План закупок 2027.xlsx',mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer,
    });
    await page.getByRole('combobox',{name:'Использовать документ как',exact:true}).selectOption('procurement_plan');
    await page.getByRole('button',{name:'Перейти к проверке'}).click();
  }
  await upload();
  await expect(page.getByRole('region',{name:'Результат проверки графика'})).toContainText(/24\s*000,00/);
  await page.getByRole('button',{name:'Сохранить график',exact:true}).click();
  await expect(page).toHaveURL(/\/planning\?.*version=1/);
  const savedUrl=page.url();
  await upload();
  await expect(page.getByText(/Этот файл уже загружен/)).toBeVisible();
  await expect(page.getByText('Сохранённое назначение — План закупок.')).toBeVisible();
  await page.getByRole('button',{name:'Открыть сохранённую книгу'}).click();
  expect(new URL(page.url()).searchParams.get('book')).toBe(new URL(savedUrl).searchParams.get('book'));

  const context=await browser.newContext({baseURL:process.env.FIXRATE_BASE_URL,viewport:{width:390,height:900}});
  try {
    const leader=await context.newPage();
    await signIn(leader,'executive',password!);
    await leader.goto('/calendar?section=resources');
    const planningNav=leader.getByRole('navigation',{name:'Навигация планирования'});
    await planningNav.getByRole('link',{name:'Закупки',exact:true}).click();
    await expect(leader.getByRole('heading',{name:'Закупки',exact:true})).toBeVisible();
    const tabs=leader.getByRole('navigation',{name:'Быстрые разделы'});
    await expect(tabs.getByRole('link',{name:'Закупки',exact:true})).toHaveAttribute('aria-current','page');
    const kinds=leader.getByRole('navigation',{name:'Виды потребности',exact:true});
    await expect(kinds.getByRole('button',{name:'Потребность по версии плана',exact:true})).toHaveAttribute('aria-pressed','true');
    const xlsx=kinds.getByRole('button',{name:'Сводки из XLSX',exact:true});
    await xlsx.click();
    await expect(xlsx).toHaveAttribute('aria-pressed','true');
    const plan=leader.getByRole('button',{name:/План закупок 2027\.xlsx/});
    await plan.click();
    await expect(plan).toHaveAttribute('aria-pressed','true');
    await expect(leader.getByRole('region',{name:'Сводка плана закупок'})).toContainText(/24\s*000,00/);
    await leader.reload();
    await expect(leader.getByRole('region',{name:'Сводка плана закупок'})).toContainText(/24\s*000,00/);
    const book=new URL(savedUrl).searchParams.get('book');
    expect(book).not.toBeNull();
    const selection=new URL(leader.url()).search;
    await leader.goto('/planning'+selection);
    await expect(leader).toHaveURL(url=>url.pathname==='/procurement'&&url.searchParams.get('book')===book
      &&url.searchParams.get('version')==='1'&&url.searchParams.get('section')==='xlsx');
    await expect(leader.getByRole('region',{name:'Сводка плана закупок'})).toContainText(/24\s*000,00/);
    const denied=await leader.request.get(api+`/workbooks/${book}/versions/1/xlsx`);
    expect(denied.status()).toBe(403);
    const taskResponse=await leader.request.get(api+'/ui/tasks');
    expect(taskResponse.ok()).toBe(true);
    const taskCount=(await taskResponse.json()).length;
    await tabs.getByRole('link',{name:'Статистика',exact:true}).click();
    await expect(leader.getByRole('heading',{name:'Статистика объекта'})).toBeVisible();
    await expect(tabs.getByRole('link',{name:'Статистика',exact:true})).toHaveAttribute('aria-current','page');
    await expect(leader.getByRole('link',{name:`${taskCount} Всего нарядов`})).toBeVisible();
    await expect(leader.getByRole('region',{name:'Состояние оборудования'})).toContainText('В эксплуатации');
    await expect(leader.getByRole('region',{name:'Сроки и трудозатраты'})).toContainText('Фактические трудозатраты');
    await expect(leader.getByRole('link',{name:'Скачать задания XLSX'})).toHaveAttribute('href',/kind=orders/);
    await leader.getByRole('link',{name:`${taskCount} Всего нарядов`}).click();
    await expect(leader).toHaveURL(/\/tasks\?status=all$/);
    await leader.goBack();
    await expect(leader.getByRole('heading',{name:'Статистика объекта'})).toBeVisible();
    await leader.goto('/reports');
    await expect(leader).toHaveURL(/\/statistics$/);
    await expect(leader.getByRole('heading',{name:'Статистика объекта'})).toBeVisible();
    await leader.setViewportSize({width:320,height:720});
    expect(await leader.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
    const target=process.env.FIXRATE_DIRECTOR_CAPTURE_DIR;
    if (target) {
      mkdirSync(target,{recursive:true});
      for (const [device,viewport] of [['desktop',{width:1440,height:900}],['mobile',{width:390,height:844}]] as const) {
        await leader.setViewportSize(viewport);
        for (const [key,path,label] of [
          ['home','/director','Обзор объекта'],['procurement','/procurement'+selection,'Закупки'],['reports','/statistics','Статистика объекта'],
        ]) {
          await leader.goto(path);
          await expect(leader.getByRole('heading',{name:label,exact:true})).toBeVisible();
          await expect(leader.locator('[data-workspace-loading]:visible')).toHaveCount(0);
          await leader.evaluate(()=>document.fonts.ready);
          await leader.screenshot({path:resolve(target,`${key}--director--${device}.png`),animations:'disabled'});
        }
      }
    }
  } finally {
    await context.close();
  }
});
