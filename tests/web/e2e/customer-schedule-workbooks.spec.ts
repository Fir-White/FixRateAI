import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { delimiter, join, resolve } from 'node:path';
import { expect, test, type Page, type Request } from '@playwright/test';
import { newWorkbookInspectionSite } from './workbook-inspection-site';
import type { ScheduleCheck } from '../../../frontend/src/shared/api/workbooks';

const api='/api/v1/maintenance';
const files=[
  {name:'График обслуживания — электрика и телеметрия-v3.xlsx', axes:['days'], operations:4, width:1440},
  {name:'для гигачата    5(1).xlsx', axes:['months','days'], operations:231, width:390},
  {name:'для гигачата   4(1).xlsx', axes:['months'], operations:14, width:1440},
  {name:'для гигачата     6 от 04.12.26(1).xlsx', axes:['days'], operations:20, width:1440},
  {name:'График для ии(1).xlsx', axes:['days'], operations:6, width:1440,
    alias:{name:'График для ии.xlsx',sha256:'8608662fe5d66519e990f65d1377f3fad32c1e6d29d6524dc4aeed24cd079957'}},
];

function sourceFile(dir:string, file:typeof files[number]) {
  const normalizeSpacing=(name:string)=>name.replace(/\s+\(1\)(?=\.xlsx$)/,'(1)').replace(/\s+/g,' ');
  const names=readdirSync(dir);
  const originalName=names.find(name=>name===file.name)
    ??names.find(name=>normalizeSpacing(name)===normalizeSpacing(file.name));
  const actualName=originalName??file.alias?.name??file.name;
  const path=join(dir,actualName);
  expect(existsSync(path)).toBe(true);
  const sourceSha256=createHash('sha256').update(readFileSync(path)).digest('hex');
  if(!originalName) expect(sourceSha256).toBe(file.alias?.sha256);
  return {path,originalName,actualName,sourceSha256};
}

const inspect=String.raw`
import json, re, sys
from openpyxl import load_workbook

def editable(book):
    for sheet in book:
        cells = [row[1] for row in sheet.iter_rows(min_col=1, max_col=3)
                 if isinstance(row[1].value,str) and isinstance(row[2].value,str)
                 and re.fullmatch(r'ТО\s*[123]\*?',row[2].value,re.I)]
        if len(cells) >= 2:
            return sheet.title, [(cell.coordinate,cell.value) for cell in cells[:2]]
    raise AssertionError("No two editable source labels")

def structure(book):
    return {
        sheet.title: (
            sorted(map(str,sheet.merged_cells.ranges)),
            [(cell.coordinate,cell.value,cell.style_id) for cell in sheet._cells.values() if cell.data_type=='f'],
            sorted((cell.coordinate,cell.style_id) for cell in sheet._cells.values() if cell.has_style),
            [(k,v.height,v.hidden) for k,v in sheet.row_dimensions.items()],
            [(k,v.min,v.max,v.width,v.hidden) for k,v in sheet.column_dimensions.items()],
        )
        for sheet in book
    }

original=load_workbook(sys.argv[1])
sheet, cells = editable(original)
if len(sys.argv)>2:
    export=load_workbook(sys.argv[2])
    assert original.sheetnames==export.sheetnames
    assert structure(original)==structure(export), "Formulas, merges or cell appearance changed"
    changes={(sheet, address): value + (" (QA 2)" if index==0 else " (QA 1)")
             for index,(address,value) in enumerate(cells)}
    for title in original.sheetnames:
        for key, cell in original[title]._cells.items():
            assert export[title].cell(*key).value == changes.get((title,cell.coordinate), cell.value)
print(json.dumps(dict(sheets=original.sheetnames,sheet=sheet,cells=cells),ensure_ascii=False))
`;
const verifyDatabase=String.raw`
from hashlib import sha256
import os, sys
from pathlib import Path
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

url=make_url(os.environ['FIXRATE_CUSTOMER_XLSX_TEST_DB'])
assert url.host=='127.0.0.1' and url.database=='fixrate_test_browser'
book, original, export=sys.argv[1:]
digest=lambda path:sha256(Path(path).read_bytes()).hexdigest()
with create_engine(url).connect() as conn:
    versions=conn.execute(text("""
        SELECT version,sha256 FROM source_workbook_versions WHERE book_id=:book ORDER BY version
    """), {'book':book}).all()
    assert len(versions)==3 and versions[0]==(1,digest(original)) and versions[-1]==(3,digest(export))
    checked,applied,state=conn.execute(text("""
        SELECT schedule_checked_version,schedule_applied_version,schedule_result->>'state'
        FROM source_workbooks WHERE book_id=:book
    """), {'book':book}).one()
    assert (checked,applied,state)==(3,None,'needs_data')
    assert conn.scalar(text("SELECT count(*) FROM source_workbook_schedule_rows WHERE book_id=:book"), {'book':book})==0
`;
const verifyPublished=String.raw`
import os, sys
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

url=make_url(os.environ['FIXRATE_CUSTOMER_XLSX_TEST_DB'])
assert url.host=='127.0.0.1' and url.database=='fixrate_test_browser'
book, task, day=sys.argv[1:]
with create_engine(url).connect() as conn:
    row=conn.execute(text("""
        SELECT r.work_order_id,e.planned_date,b.schedule_applied_version,
               o.operation_snapshot->'workbook_schedule'->>'sheet'
        FROM source_workbook_schedule_rows r JOIN source_workbooks b USING(site_id,book_id)
        JOIN work_orders o USING(site_id,work_order_id)
        JOIN schedule_entries e USING(site_id,schedule_entry_id) WHERE r.book_id=:book
    """), {'book':book}).one()
    assert (str(row[0]),str(row[1]),row[2],row[3])==(task,day,5,'График ППР')
`;

function runPython(source:string,...args:string[]) {
  return execFileSync(process.env.FIXRATE_XLSX_PYTHON!,['-c',source,...args],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:[resolve('../backend'),resolve('..')].join(delimiter)},
  });
}

async function profileWorkbook(page:Page) {
  const grid=page.getByRole('grid',{name:'Строки Excel'});
  const editor=page.getByRole('region',{name:'Редактор Excel'});
  const session=await page.context().newCDPSession(page);
  const samples=[];
  try {
    for(const rate of [1,4]) {
      await session.send('Emulation.setCPUThrottlingRate',{rate});
      await grid.evaluate(element=>{element.scrollTop=0;});
      await grid.hover();
      const frames=page.evaluate(()=>new Promise<number[]>(resolve=>{
        const values:number[]=[];
        let last=0;
        const read=(now:number)=>{
          if(last)values.push(now-last);
          last=now;
          if(values.length<60)requestAnimationFrame(read);
          else resolve(values);
        };
        requestAnimationFrame(read);
      }));
      await page.mouse.wheel(0,450);
      await expect.poll(()=>grid.evaluate(element=>element.scrollTop)).toBeGreaterThan(0);
      const intervals=(await frames).sort((left,right)=>left-right);
      await grid.evaluate(async element=>{
        element.scrollTop=0;
        await new Promise<void>(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve())));
      });
      const toggle=editor.getByRole('button',{name:'Найти в книге'});
      await toggle.evaluate(button=>{
        delete button.dataset.searchFocusMs;
        delete button.dataset.searchPaintMs;
        button.addEventListener('click',()=>{
          const clicked=performance.now();
          const recordFocus=(event:FocusEvent)=>{
            if(event.target instanceof HTMLInputElement&&event.target.type==='search') {
              button.dataset.searchFocusMs=String(performance.now()-clicked);
            }
          };
          document.addEventListener('focusin',recordFocus,true);
          requestAnimationFrame(()=>requestAnimationFrame(()=>{
            button.dataset.searchPaintMs=String(performance.now()-clicked);
            document.removeEventListener('focusin',recordFocus,true);
          }));
        },{capture:true,once:true});
      });
      const start=performance.now();
      await toggle.click();
      const field=editor.getByRole('searchbox',{name:'Поиск по книге'});
      await expect(field).toBeVisible();
      const toggleMs=performance.now()-start;
      await expect(toggle).toHaveAttribute('data-search-paint-ms',/\d/);
      const response=await toggle.evaluate(button=>({
        clickToFocusMs:button.dataset.searchFocusMs===undefined?null:Number(button.dataset.searchFocusMs),
        clickToPaintMs:Number(button.dataset.searchPaintMs),
      }));
      const input=await field.evaluate(async element=>{
        const input=element as HTMLInputElement;
        const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')?.set;
        const elapsed=[];
        for(let index=0;index<10;index++) {
          const start=performance.now();
          setter?.call(input,'Р'+index);
          input.dispatchEvent(new Event('input',{bubbles:true}));
          elapsed.push(await new Promise<number>(resolve=>requestAnimationFrame(()=>resolve(performance.now()-start))));
        }
        return elapsed.sort((left,right)=>left-right);
      });
      await toggle.click();
      samples.push({rate,inputP95Ms:input[9],toolbarMs:toggleMs,scrollFrameP95Ms:intervals[56],...response});
    }
  } finally {
    await session.send('Emulation.setCPUThrottlingRate',{rate:1});
    await session.detach();
  }
  return samples;
}

async function profileOpening(page:Page, book:string, sheet:string, otherSheet:string) {
  const workbookUrl=new URL(page.url());
  workbookUrl.searchParams.set('sheet',sheet);
  const session=await page.context().newCDPSession(page);
  const requests:Record<string,number>={};
  const count=(request:Request)=>{
    const url=new URL(request.url());
    if(!url.pathname.startsWith(api+'/workbooks')||request.method()!=='GET') return;
    const key=url.pathname.replace(book,':book')+(url.searchParams.has('sheet')?'?sheet='+url.searchParams.get('sheet'):'');
    requests[key]=(requests[key]??0)+1;
  };
  await session.send('Performance.enable');
  await session.send('Network.setCacheDisabled',{cacheDisabled:true});
  page.on('request',count);
  try {
    const registryStart=performance.now();
    await page.goto('/planning',{waitUntil:'domcontentloaded'});
    await expect(page.getByRole('button',{name:/Листов: 2/}).first()).toBeVisible();
    const registryMs=performance.now()-registryStart;
    const openStart=performance.now();
    await page.goto(workbookUrl.toString(),{waitUntil:'domcontentloaded'});
    const grid=page.getByRole('grid',{name:'Строки Excel'});
    await expect(grid).toBeVisible();
    await expect(page.getByRole('tab',{name:sheet,exact:true})).toHaveAttribute('aria-selected','true');
    const editorMs=performance.now()-openStart;
    await session.send('Network.setCacheDisabled',{cacheDisabled:false});
    const switchSheet=async(name:string)=>{
      const start=performance.now();
      const tab=page.getByRole('tab',{name,exact:true});
      await tab.click();
      await expect(tab).toHaveAttribute('aria-selected','true');
      await expect(grid).toBeVisible();
      return performance.now()-start;
    };
    const firstSheetSwitchMs=await switchSheet(otherSheet);
    const returnToSheetMs=await switchSheet(sheet);
    const {metrics}=await session.send('Performance.getMetrics');
    const heapBytes=metrics.find(metric=>metric.name==='JSHeapUsedSize')?.value??null;
    const gridRows={mounted:await grid.locator('[role="row"][aria-rowindex]').count(),declared:await grid.getAttribute('aria-rowcount')};
    return {registryMs,editorMs,firstSheetSwitchMs,returnToSheetMs,requests,heapBytes,gridRows};
  } finally {
    page.off('request',count);
    await session.send('Network.setCacheDisabled',{cacheDisabled:false});
    await session.detach();
  }
}

async function open(page:Page, password:string, path:string, email='fixrate-demo-chief_engineer@example.test') {
  await page.goto('/login');
  await page.getByLabel('Email',{exact:true}).fill(email);
  await page.getByLabel('Пароль',{exact:true}).fill(password);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
  await page.goto('/planning');
  expect((await page.request.get(api+'/workbooks/schedules')).status()).toBe(200);
  await page.getByRole('link',{name:'Загрузить график',exact:true}).click();
  await page.getByLabel('Исходный XLSX').setInputFiles(path);
  const purpose=page.getByLabel('Использовать документ как');
  await purpose.selectOption('procurement_plan');
  await purpose.selectOption('maintenance_schedule');
  await expect(purpose).toHaveValue('maintenance_schedule');
  await page.getByRole('button',{name:'Перейти к проверке',exact:true}).click();
  await expect(page).toHaveURL(/version=1/);
}

for(const [index, file] of files.entries()) {
  test('Книги приёмки · '+(index+1),async({page,context}, info)=>{
    const dir=process.env.FIXRATE_CUSTOMER_XLSX_DIR;
    const password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!dir||!password||!process.env.FIXRATE_XLSX_PYTHON||!process.env.FIXRATE_CUSTOMER_XLSX_TEST_DB,
      'Нужны локальные книги, Python и изолированная PostgreSQL');
    const requestedRepeats=index===1?process.env.FIXRATE_XLSX_PROFILE_REPEAT??'1':'1';
    if(!/^[1-3]$/.test(requestedRepeats)) throw new Error('FIXRATE_XLSX_PROFILE_REPEAT принимает значения от 1 до 3.');
    const profileRepeats=Number(requestedRepeats);
    test.setTimeout(150_000+60_000*(profileRepeats-1));
    page.setDefaultTimeout(15_000);
    const {path,originalName,actualName,sourceSha256}=sourceFile(dir!,file);
    const runtimeErrors:string[]=[];
    page.on('pageerror',error=>runtimeErrors.push(error.message));
    const fixture=JSON.parse(runPython(inspect,path)) as {sheets:string[]; sheet:string; cells:[string,string][]};
    await page.setViewportSize({width:file.width,height:960});
    await open(page,password!,path);
    const book=new URL(page.url()).searchParams.get('book')!;
    const editor=page.getByRole('region',{name:'Редактор Excel'});
    const report=editor.getByRole('region',{name:'Результат проверки графика'});
    const calendar=async()=> {
      const response=await page.request.get(api+'/ui/calendar?year=2027&month=1');
      expect(response.status()).toBe(200);
      return response.json();
    };
    const initialCalendar=await calendar();
    await expect(page.getByRole('heading',{name:/Шаг 2 из 2/})).toBeVisible();
    if(file.width===390) {
      const sheets=editor.locator('.schedule-sheets');
      const summary=sheets.locator('summary');
      await page.setViewportSize({width:1440,height:900});
      await page.reload();
      await expect(summary).toContainText('2 из 2');
      await expect(sheets).not.toHaveAttribute('open');
      await expect(editor.getByRole('grid',{name:'Строки Excel'})).toBeVisible();
      await page.screenshot({path:info.outputPath('desktop-sheet-summary.png'),animations:'disabled'});
      await page.setViewportSize({width:file.width,height:960});
      await expect(sheets).not.toHaveAttribute('open');
      await summary.click();
      await expect(editor.getByRole('checkbox',{name:'Обрабатывать Лист2'})).toBeChecked();
      await expect(editor.getByRole('checkbox',{name:'Обрабатывать Лист1'})).toBeChecked();
      await page.screenshot({path:info.outputPath('mobile-sheet-settings.png'),animations:'disabled'});
      await summary.click();
      await expect(sheets).not.toHaveAttribute('open');
      await page.setViewportSize({width:320,height:844});
      const actions=editor.locator('.workbook-editor__actions');
      const versions=actions.getByText('Версия 1',{exact:true});
      await versions.click();
      await expect(actions.getByRole('list',{name:'История версий'})).toBeInViewport({ratio:1});
      await actions.getByText('Ещё',{exact:true}).click();
      await expect(actions.getByRole('list',{name:'История версий'})).toBeHidden();
      await expect(actions.getByRole('link',{name:'Скачать XLSX'})).toBeInViewport({ratio:1});
      await page.keyboard.press('Escape');
      await expect(actions.getByRole('link',{name:'Скачать XLSX'})).toBeHidden();
      await page.setViewportSize({width:file.width,height:960});
    }
    await expect(report).toContainText('Найдено строк работ '+file.operations);
    await expect(report).toContainText('Для записи в календарь укажите подтверждённые коды');
    const check=await page.request.get(api+`/workbooks/${book}/versions/1/schedule-check?document_type=maintenance_schedule`);
    expect(check.status()).toBe(200);
    const diagnostics=await check.json();
    expect(diagnostics.sources.map((item:{axis:string})=>item.axis)).toEqual(file.axes);
    expect(diagnostics.state).toBe('needs_data');
    for(const title of fixture.sheets) {
      await editor.getByRole('tab',{name:title,exact:true}).click();
      await expect(editor.getByRole('tab',{name:title,exact:true})).toHaveAttribute('aria-selected','true');
      await expect(editor.getByRole('grid',{name:'Строки Excel'})).toBeVisible();
    }
    await page.screenshot({path:info.outputPath('review.png'),animations:'disabled'});
    await editor.getByRole('button',{name:'На весь экран',exact:true}).click();
    await expect(editor.getByRole('button',{name:'Выйти из полноэкранного режима'})).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(editor.getByRole('button',{name:'На весь экран',exact:true})).toBeVisible();
    await editor.getByRole('tab',{name:fixture.sheet,exact:true}).click();
    if(index===1) {
      const long=diagnostics.sources.reduce((largest:{sheet:string;rows:number},source:{sheet:string;rows:number})=>
        source.rows>largest.rows?source:largest);
      const other=fixture.sheets.find(sheet=>sheet!==long.sheet)!;
      const repetitions=[];
      for(let run=0;run<profileRepeats;run++) {
        await page.setViewportSize({width:390,height:960});
        const mobileOpening=await profileOpening(page,book,long.sheet,other);
        const mobile390=await profileWorkbook(page);
        await page.setViewportSize({width:1440,height:900});
        const desktopOpening=await profileOpening(page,book,long.sheet,other);
        const desktop1440=await profileWorkbook(page);
        repetitions.push({mobile390,desktop1440,mobileOpening,desktopOpening});
        if(run===0) writeFileSync(info.outputPath('performance.json'),JSON.stringify(repetitions[0],null,2));
        writeFileSync(info.outputPath('performance-repetitions.json'),JSON.stringify(repetitions,null,2));
      }
      await page.setViewportSize({width:file.width,height:960});
      await editor.getByRole('tab',{name:fixture.sheet,exact:true}).click();
    }
    const [address,title]=fixture.cells[0];
    const grid=editor.getByRole('grid',{name:'Строки Excel'});
    const focal=grid.getByRole('gridcell',{name:title,exact:true}).first();
    await focal.click();
    await expect(editor.getByLabel('Адрес ячейки')).toHaveText(address);
    await editor.getByRole('button',{name:'Закрепить строку',exact:true}).click();
    await expect(editor.getByRole('button',{name:'Открепить строку'})).toBeVisible();
    await editor.getByRole('button',{name:'Открепить строку'}).click();
    await editor.getByRole('button',{name:'Закрепить первые два столбца'}).click();
    await focal.scrollIntoViewIfNeeded();
    const pinnedLeft=(await focal.boundingBox())!.x;
    await grid.evaluate(element=>{element.scrollLeft=360;});
    await expect.poll(async()=>Math.abs((await focal.boundingBox())!.x-pinnedLeft)).toBeLessThan(2);
    await editor.getByRole('button',{name:'Закрепить первые два столбца'}).click();
    await grid.evaluate(element=>{element.scrollLeft=0;});
    if(file.width>640) {
      const edge=editor.getByRole('button',{name:'Изменить ширину окна справа'});
      await edge.scrollIntoViewIfNeeded();
      const before=(await editor.boundingBox())!.width;
      const box=(await edge.boundingBox())!;
      await page.mouse.move(box.x+box.width/2,box.y+box.height/2);
      await page.mouse.down();
      await page.mouse.move(box.x+box.width/2-60,box.y+box.height/2,{steps:5});
      await page.mouse.up();
      await expect.poll(async()=>(await editor.boundingBox())!.width).toBeLessThan(before-50);
      await editor.getByRole('button',{name:'Сбросить размеры окна'}).click();
      await expect.poll(async()=>(await editor.boundingBox())!.width).toBeCloseTo(before,0);
      await focal.scrollIntoViewIfNeeded();
      await grid.evaluate(()=>new Promise<void>(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
      await focal.click({button:'right'});
      const menu=editor.getByRole('group',{name:'Действия с ячейкой'});
      await expect(menu).toBeVisible();
      await menu.getByRole('button',{name:'Подобрать высоту строки',exact:true}).click();
      await expect(menu).toHaveCount(0);
      await expect(editor.getByLabel('Адрес ячейки')).toHaveText(address);
      await expect(focal).toBeVisible();
    }
    await context.grantPermissions(['clipboard-read','clipboard-write'],{origin:new URL(page.url()).origin});
    await focal.click();
    await page.keyboard.press('Control+c');
    await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(title.trim());
    await editor.getByRole('button',{name:'Найти в книге'}).click();
    const search=editor.getByRole('searchbox',{name:'Поиск по книге'});
    await search.fill(title.trim());
    await search.press('Enter');
    await editor.getByRole('button',{name:'Следующее совпадение'}).click();
    await expect(editor.getByLabel('Адрес ячейки')).toHaveText(address);
    await editor.getByRole('button',{name:'Найти в книге',exact:true}).click();
    const edit=async (entry:[string,string], from:string, suffix:string)=>{
      const cell=editor.getByRole('gridcell',{name:from,exact:true}).first();
      await cell.click();
      await expect(editor.getByLabel('Адрес ячейки')).toHaveText(entry[0]);
      await editor.getByLabel('Содержимое ячейки').fill(entry[1]+suffix);
      await editor.getByLabel('Содержимое ячейки').press('Enter');
    };
    for(const entry of fixture.cells) await edit(entry,entry[1],' (QA 1)');
    const firstSave=performance.now();
    await editor.getByRole('button',{name:'Сохранить график',exact:true}).click();
    await expect(page).toHaveURL(/version=2/);
    await expect(report).toContainText('Excel сохранён. Обновление расписания требует внимания');
    const secondVersionReadyMs=performance.now()-firstSave;
    await expect(editor.getByRole('link',{name:'Открыть календарь ППР'})).toHaveCount(0);
    expect(await calendar()).toEqual(initialCalendar);
    await page.reload();
    await expect(report).toContainText('Найдено строк работ '+file.operations);
    await page.screenshot({path:info.outputPath('reopened.png'),animations:'disabled'});
    await editor.getByRole('tab',{name:fixture.sheet,exact:true}).click();
    await edit(fixture.cells[0],fixture.cells[0][1]+' (QA 1)',' (QA 2)');
    const secondSave=performance.now();
    await editor.getByRole('button',{name:'Сохранить график',exact:true}).click();
    await expect(page).toHaveURL(/version=3/);
    await expect(report).toContainText('Excel сохранён. Обновление расписания требует внимания');
    writeFileSync(info.outputPath('save-latency.json'),JSON.stringify({
      width:file.width,height:960,secondVersionReadyMs,thirdVersionReadyMs:performance.now()-secondSave,
      measurement:'От нажатия «Сохранить график» до появления результата в открытой версии',
    },null,2));
    expect(await calendar()).toEqual(initialCalendar);
    await editor.locator('summary').filter({hasText:/^Ещё$/}).click();
    const [download]=await Promise.all([page.waitForEvent('download'),editor.getByRole('link',{name:'Скачать XLSX',exact:true}).click()]);
    const exportPath=info.outputPath('workbook-private-test-copy.xlsx');
    await download.saveAs(exportPath);
    runPython(inspect,path,exportPath);
    runPython(verifyDatabase,book,path,exportPath);
    const original=await page.request.get(api+`/workbooks/${book}/versions/1/xlsx`);
    expect(await original.body()).toEqual(readFileSync(path));
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);

    let confirmedTestRow=false;
    if(process.env.FIXRATE_ORDER_TABLE_E2E) {
      const bindings=await page.request.get(api+'/planning/order-table/bindings?q=DEMO-ALG03');
      expect(bindings.status()).toBe(200);
      const binding=(await bindings.json()).items.find((item:{code:string})=>item.code==='DEMO-ALG03');
      expect(binding).toBeTruthy();
      const day=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Yekaterinburg'})
        .format(new Date(Date.now()+(index+8)*86400000));
      const code='QA-CUSTOMER-'+index;
      await editor.locator('summary').filter({hasText:/^Ещё$/}).click();
      await editor.getByRole('button',{name:'Добавить лист',exact:true}).click();
      const newSheet=editor.getByLabel('Название нового листа');
      await expect(newSheet).toHaveValue('График ППР');
      if(file.width<=640) await newSheet.press('Enter');
      else await editor.getByRole('button',{name:'Создать лист',exact:true}).click();
      await expect(page).toHaveURL(/version=4/);
      await expect(editor.getByRole('tab',{name:'График ППР',exact:true})).toHaveAttribute('aria-selected','true');
      await editor.getByRole('button',{name:'Добавить строку',exact:true}).click();
      const dialog=page.getByRole('dialog',{name:'Новая строка',exact:true});
      const rowScope=file.width<=640?dialog:editor;
      const row=rowScope.getByRole('group',{name:'Новая строка',exact:true});
      const confirmed=[code,binding.asset_code,binding.code,day+'T10:00',day,'2',code];
      for(const [i, value] of confirmed.entries()) await row.getByLabel('ABCDEFG'[i],{exact:true}).fill(value);
      if(file.width<=640) {
        await dialog.getByRole('button',{name:'К таблице'}).click();
        await expect(dialog).toHaveCount(0);
      }
      await editor.getByRole('button',{name:'Сохранить график',exact:true}).click();
      await expect(page).toHaveURL(/version=5/);
      await expect(report).toContainText('График сохранён без публикации');
      expect(await calendar()).toEqual(initialCalendar);
      await editor.getByRole('button',{name:'Применить к календарю ППР',exact:true}).click();
      const application=page.getByRole('dialog',{name:'Применить к календарю ППР',exact:true});
      await expect(application).toContainText('Версия 5');
      await application.getByRole('button',{name:'Подтвердить применение',exact:true}).click();
      await expect(report).toContainText('Расписание ТО и ППР обновлено');
      await expect(report).toContainText('Добавлено 1 · Изменено 0');
      await editor.getByRole('link',{name:'Открыть календарь ППР',exact:true}).click();
      await expect.poll(()=>new URL(page.url()).searchParams.get('date')).toBe(day);
      await expect(page.getByRole('heading',{name:'Календарь ППР',exact:true})).toBeVisible();
      const [year,month]=day.split('-').map(Number);
      const reply=await page.request.get(api+`/ui/calendar?year=${year}&month=${month}`);
      expect(reply.status()).toBe(200);
      const orders=(await reply.json()).filter((item:{occurrenceDate:string;operationCode:string})=>
        item.occurrenceDate===day&&item.operationCode===binding.code);
      expect(orders).toHaveLength(1);
      runPython(verifyPublished,book,orders[0].taskId,day);
      const load=await page.request.get(api+`/planning/workload?year=${year}&month=${month}`);
      expect(load.status()).toBe(200);
      const demand=(await load.json()).days.find((item:{date:string})=>item.date===day);
      const counted=demand.occurrences.filter((item:{occurrence_id:string})=>item.occurrence_id===orders[0].id);
      expect(counted).toHaveLength(1);
      expect(Number(counted[0].person_hours)).toBe(2);
      expect(demand.required_workers_lower_bound).toBeGreaterThanOrEqual(2);
      confirmedTestRow=true;
    }
    writeFileSync(info.outputPath('compatibility.json'),JSON.stringify({
      requested:file.name, tested:actualName, originalNameMatched:!!originalName, sourceSha256, sheets:diagnostics.sources,
      sourceRevisions:3, originalPreserved:true, exportVerified:true,
      originalCalendar:'unchanged_missing_business_data', confirmedTestRow,
    },null,2));
    expect(runtimeErrors).toEqual([]);
  });

  test('Настройки и замечание исходной книги · '+(index+1),async({page},info)=>{
    const dir=process.env.FIXRATE_CUSTOMER_XLSX_DIR;
    const password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!dir||!password||!process.env.FIXRATE_XLSX_PYTHON||!process.env.FIXRATE_CUSTOMER_XLSX_TEST_DB,
      'Нужны локальные книги, Python и изолированная PostgreSQL');
    const {path,actualName,originalName,sourceSha256}=sourceFile(dir!,file);
    const original=readFileSync(path);
    const fixture=JSON.parse(runPython(inspect,path)) as {sheets:string[]};
    const email=newWorkbookInspectionSite();
    await page.setViewportSize({width:file.width,height:file.width<640?844:900});
    await open(page,password!,path,email);
    const editor=page.getByRole('region',{name:'Редактор Excel'});
    await expect(editor.getByRole('combobox',{name:'Назначение',exact:true})).toHaveValue('maintenance_schedule');
    const book=new URL(page.url()).searchParams.get('book');
    const version=(number:number)=>api+`/workbooks/${book}/versions/${number}`;
    const getCheck=async(number:number):Promise<ScheduleCheck>=>{
      const response=await page.request.get(version(number)+'/schedule-check');
      expect(response.status()).toBe(200);
      return response.json();
    };
    const diagnosis=await getCheck(1);
    expect(diagnosis.sheets?.map(sheet=>sheet.sheet)).toEqual(fixture.sheets);
    const source=diagnosis.sources?.[0];
    const issue=diagnosis.issues.find(item=>item.sheet===source?.sheet&&item.row===source?.sections?.[0]?.header_row&&item.column);
    if(!issue?.column||issue.row===null) throw new Error(`У исходника ${actualName} нет адресованного замечания к заголовку`);
    const address=`${issue.column}${issue.row}`;
    const originalHeader=JSON.parse(runPython(String.raw`
import json, sys
from openpyxl import load_workbook
book = load_workbook(sys.argv[1], read_only=True)
print(json.dumps(str(book[sys.argv[2]][sys.argv[3]].value).strip(), ensure_ascii=False))
`,path,issue.sheet,address)) as string;
    const report=editor.getByRole('region',{name:'Результат проверки графика'});
    if(diagnosis.issues.indexOf(issue)>=3) await report.getByText(/^Ещё замечания \(/).click();
    await report.getByRole('button',{name:`${issue.sheet} · ${address} ${issue.message}`,exact:true}).click();
    await expect(editor.getByRole('tab',{name:issue.sheet,exact:true})).toHaveAttribute('aria-selected','true');
    await expect(editor.getByLabel('Адрес ячейки')).toHaveText(address);
    await expect(editor.getByLabel('Содержимое ячейки')).toHaveValue(originalHeader);
    const selectedCell=editor.getByRole('gridcell',{name:originalHeader,exact:true,selected:true});
    await expect(selectedCell).toBeInViewport();
    await expect.poll(()=>selectedCell.evaluate(element=>{
      const bounds=element.getBoundingClientRect();
      const x=(Math.max(0,bounds.left)+Math.min(innerWidth,bounds.right))/2;
      const y=bounds.top+bounds.height/2;
      return element.contains(document.elementFromPoint(x,y));
    })).toBe(true);
    if(file.width<640) {
      const explanation=editor.locator('.workbook-editor__cell-issue');
      await expect(explanation).toHaveAttribute('role','status');
      await expect(explanation).toHaveText(issue.message);
      await expect(explanation).toBeInViewport({ratio:1});
      await expect.poll(()=>editor.getByLabel('Содержимое ячейки').evaluate(element=>{
        const bounds=element.getBoundingClientRect();
        return document.elementFromPoint(bounds.left+bounds.width/2,bounds.top+bounds.height/2)===element;
      })).toBe(true);
    }
    await page.screenshot({path:info.outputPath('real-issue.png'),animations:'disabled'});

    const sheetSettings=editor.locator('.schedule-sheets');
    const include=sheetSettings.getByRole('checkbox',{name:`Обрабатывать ${issue.sheet}`,exact:true});
    await sheetSettings.locator('summary').click();
    await expect(include).toBeChecked();
    await include.uncheck();
    await editor.getByRole('button',{name:'Сохранить график',exact:true}).click();
    await expect(page).toHaveURL(/\/planning\?.*version=2/);
    await page.reload();
    await sheetSettings.locator('summary').click();
    await expect(include).not.toBeChecked();
    const saved=await getCheck(2);
    expect(saved.options?.sheets?.[issue.sheet]?.included).toBe(false);
    const stored=await page.request.get(version(2)+'/xlsx');
    expect(stored.status()).toBe(200);
    expect(await stored.body()).toEqual(original);
    writeFileSync(info.outputPath('inspection.json'),JSON.stringify({
      requested:file.name,tested:actualName,originalNameMatched:!!originalName,sourceSha256,
      sheets:fixture.sheets,issue,originalHeader,excludedSheetAfterReload:issue.sheet,contentUnchanged:true,
    },null,2));
  });
}
