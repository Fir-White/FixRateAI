import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { writeFile } from 'node:fs/promises';
import { delimiter, resolve } from 'node:path';
import { expect, test, type Locator, type Page } from '@playwright/test';
import { newWorkbookInspectionSite } from './workbook-inspection-site';

const fixture = `
import base64, io, sys
from zipfile import ZipFile, ZIP_DEFLATED
from app.catalog_excel import NS, write_workbook
from xml.etree import ElementTree as ET
rows = [
  [None, "Обслуживание инженерного оборудования"],
  ["№", "Наименование", "Вид ТО", "Периодичность", "Часы", "Деталь"],
  [None, "Северный квартал"],
  [1, "Электроснабжение"],
  ["1.1", "Контроль индикации оборудования", "ТО2", "2/нед", "0.75", "EL-01-01"],
  ["1.2", "Проверка инвертора", "ТО2", "1/мес", "1.5", "EL-01-02"],
  [2, "Диспетчеризация"],
  ["2.1", "Сверка архива", "ТО2", "1/нед", "0.75", "DC-01-01"],
  ["2.2", "Проверка целостности", "ТО2", "1/мес", "1.5", "DC-01-02"],
]
rows[4] += [None] * 31 + ["Конец календаря"]
if "large" in sys.argv:
    rows += [[i,"Проверка насоса с длинным названием в техническом помещении здания", "ТО2", "1/мес", i]
             + [1 if (i+j)%13==0 else None for j in range(365)] for i in range(2, 332)]
    rows[-1][1]="Последняя контрольная операция"
if "workspace" in sys.argv:
    rows.extend([[i,"Строка для проверки размеров", "ТО2", "1/мес", i] for i in range(10, 90)])
source = io.BytesIO(write_workbook({"Январь": rows, "Февраль": rows[:2] + [rows[4], [None,"Контрольная отметка февраля"]]}))
result = io.BytesIO()
with ZipFile(source) as old, ZipFile(result, "w", ZIP_DEFLATED) as new:
    new.comment = sys.argv[1].encode("ascii")
    for name in old.namelist():
        value = old.read(name)
        if name == 'xl/worksheets/sheet1.xml':
            root = ET.fromstring(value)
            columns = ET.Element('{'+NS+'}cols')
            for index, width in enumerate([23 if "wide" in sys.argv else 9,45,14,18,12,22],start=1):
                ET.SubElement(columns,'{'+NS+'}col',min=str(index),max=str(index),width=str(width),customWidth='1')
            root.insert(0,columns)
            for row in root.findall('.//{'+NS+'}row'):
                index = int(row.get('r'))
                if index in (1,2,4,7):
                    for cell in row:
                        cell.set('s','1' if index==1 else '2')
                    if index!=2:
                        for col in ('A','C','D','E','F'):
                            if row.find("{"+NS+"}c[@r='"+col+str(index)+"']") is None:
                                ET.SubElement(row,'{'+NS+'}c',r=col+str(index),s='1' if index==1 else '2')
                if index==3:
                    row[0].set("s","3")
            merging = ET.SubElement(root, '{'+NS+'}mergeCells', count='1')
            ET.SubElement(merging, '{'+NS+'}mergeCell', ref='B1:F1')
            value = ET.tostring(root, encoding='utf-8')
        new.writestr(name, value)
    new.writestr("xl/styles.xml", f'''<styleSheet xmlns="{NS}">
      <fonts count="3"><font/><font><b/><color rgb="FFCADFE0"/></font><font><color rgb="FF85DAD8"/></font></fonts>
      <fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF173239"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FF172B33"/></patternFill></fill></fills>
      <cellXfs count="4"><xf/><xf fillId="1" fontId="1"/><xf fillId="2" fontId="1"/><xf fontId="2"/></cellXfs>
    </styleSheet>''')
print(base64.b64encode(result.getvalue()).decode())
`;

function gridGeometry(grid:Locator) {
  return grid.evaluate(element=>{
    const bounds=element.getBoundingClientRect();
    const right=bounds.left+element.clientWidth;
    const bottom=bounds.top+element.clientHeight;
    const headerCells=[...element.querySelectorAll('[role="columnheader"]')];
    const firstHeader=headerCells[0]?.getBoundingClientRect();
    const visibleDataRows=[...element.querySelectorAll('[role="row"]')].filter(row=>{
      const rect=row.getBoundingClientRect();
      return row.querySelector('[role="gridcell"]')&&rect.top>=(firstHeader?.bottom??bounds.top)-1&&rect.bottom<=bottom+1;
    });
    const visibleDataColumns=headerCells.slice(1).filter(cell=>{
      const rect=cell.getBoundingClientRect();
      return rect.left>=(firstHeader?.right??bounds.left)-1&&rect.right<=right+1;
    });
    const inFullscreen=element.closest('[data-expanded="true"]');
    const topbar=inFullscreen?null:document.querySelector('.e3-topbar');
    const dock=inFullscreen?null:document.querySelector('.e3-bottom-navigation');
    const unobscuredTop=Math.max(bounds.top,0,topbar?.getBoundingClientRect().bottom??0);
    const unobscuredBottom=Math.min(bottom,innerHeight,dock?.getClientRects().length?dock.getBoundingClientRect().top:innerHeight);
    const exposedWidth=Math.max(0,Math.min(right,innerWidth)-Math.max(bounds.left,0));
    const exposedHeight=Math.max(0,unobscuredBottom-unobscuredTop);
    return {width:element.clientWidth,height:element.clientHeight,area:element.clientWidth*element.clientHeight,
      rows:visibleDataRows.length,columns:visibleDataColumns.length,
      exposed:{width:exposedWidth,height:exposedHeight,area:exposedWidth*exposedHeight,
        rows:visibleDataRows.filter(row=>{
          const rect=row.getBoundingClientRect();
          return rect.top>=unobscuredTop-1&&rect.bottom<=unobscuredBottom+1;
        }).length,
        columns:visibleDataColumns.filter(cell=>cell.getBoundingClientRect().right<=innerWidth+1).length}};
  });
}

for (const width of [1440, 1024, 768, 390]) {
  test(`Визуальная проверка Excel при ${width}px`, async ({page},info) => {
    const python = process.env.FIXRATE_XLSX_PYTHON;
    const password = process.env.FIXRATE_TEST_PASSWORD;
    const capture = process.env.FIXRATE_XLSX_APPEARANCE;
    test.skip(!capture || !password || !python, 'Нужен изолированный стенд и режим снимков Excel');
    await page.setViewportSize({width, height:900});
    const xlsx = Buffer.from(execFileSync(python!, ['-c', fixture, randomUUID()], {
      encoding:'utf8', env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:[resolve('../backend'),resolve('..')].join(delimiter)},
    }).trim(),'base64');
    await openWorkbook(page,password!,{name:'График обслуживания — электрика и телеметрия.xlsx',
      mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:xlsx});
    const editor = page.getByRole('region',{name:'Редактор Excel'});
    const grid = editor.getByRole('grid',{name:'Строки Excel'});
    await expect(grid).toBeVisible();
    await grid.getByRole('gridcell',{name:'Контроль индикации оборудования',exact:true}).click();
    const embedded=await gridGeometry(grid);
    await editor.screenshot({path:info.outputPath(`embedded-${width}x900.png`),animations:'disabled',timeout:15000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    if (capture==='before') return;
    await expect(editor.getByRole('tab',{name:'Январь'})).toHaveAttribute('aria-selected','true');
    await expect(editor.getByLabel('Содержимое ячейки')).toHaveValue('Контроль индикации оборудования');
    if (width===1440) {
      await grid.getByRole('gridcell',{name:'0.75',exact:true}).first().click({modifiers:['Shift']});
      await expect(editor.locator('.workbook-editor__range')).toHaveCount(4);
      await editor.screenshot({path:info.outputPath('range.png'),animations:'disabled'});
      await editor.getByLabel('Содержимое ячейки').fill('0.9');
      await editor.getByLabel('Содержимое ячейки').press('Enter');
      await expect(editor.getByText('Есть несохранённые изменения')).toBeVisible();
      await editor.getByRole('button',{name:'Отменить действие'}).click();
      await expect(grid.getByRole('gridcell',{name:'0.75',exact:true}).first()).toBeVisible();
      await editor.getByRole('button',{name:'Повторить действие'}).click();
      await expect(grid.getByRole('gridcell',{name:'0.9',exact:true})).toBeVisible();
      await editor.getByRole('button',{name:'Отменить правки'}).click();

      const viewMenu=editor.getByLabel('Вид листа',{exact:true});
      const backgrounds=[];
      for(const [view,label] of [['dark','Тёмный'],['light','Светлый'],['original','Как в XLSX']] as const) {
        await viewMenu.click();
        const option=editor.getByRole('button',{name:label,exact:true});
        await option.click();
        await expect(option).toHaveAttribute('aria-pressed','true');
        await viewMenu.press('Escape');
        await expect(viewMenu).toBeFocused();
        backgrounds.push(await grid.evaluate(element=>getComputedStyle(element).backgroundColor));
        await editor.screenshot({path:info.outputPath(`sheet-${view}.png`),animations:'disabled'});
      }
      expect(backgrounds[0]).not.toEqual(backgrounds[1]);
      const regular=await grid.getByRole('row').filter({hasText:'Сверка архива'}).boundingBox();
      await viewMenu.click();
      const compact=editor.getByRole('button',{name:'Компактные строки',exact:true});
      await compact.click();
      await expect(compact).toHaveAttribute('aria-pressed','true');
      await viewMenu.press('Escape');
      const condensed=await grid.getByRole('row').filter({hasText:'Сверка архива'}).boundingBox();
      expect(condensed!.height).toBeLessThan(regular!.height);
      await editor.screenshot({path:info.outputPath('sheet-compact.png'),animations:'disabled'});
      await viewMenu.click();
      await compact.click();
      await editor.getByRole('button',{name:'Тёмный',exact:true}).click();
      await viewMenu.press('Escape');
      const version=new URL(page.url()).searchParams;
      const exported=await page.request.get(`/api/v1/maintenance/workbooks/${version.get('book')}/versions/1/xlsx`);
      expect(await exported.body()).toEqual(xlsx);
    }
    await editor.getByRole('button',{name:'На весь экран'}).click();
    await expect(editor.getByRole('button',{name:'Выйти из полноэкранного режима'})).toBeVisible();
    if(width===1440||width===390) {
      const fullscreen=await gridGeometry(grid);
      await writeFile(info.outputPath('grid-geometry.json'),JSON.stringify({width,height:900,scale:100,embedded,fullscreen},null,2));
      await editor.screenshot({path:info.outputPath(`fullscreen-${width}x900.png`),animations:'disabled'});
    }
    await page.keyboard.press('Escape');
    await expect(editor.getByRole('button',{name:'На весь экран'})).toBeVisible();
    await editor.getByRole('tab',{name:'Февраль'}).click();
    await expect(editor.getByRole('tab',{name:'Февраль'})).toHaveAttribute('aria-selected','true');
    await expect(grid.getByRole('gridcell',{name:'Контроль индикации оборудования',exact:true})).toBeVisible();
  });
}

async function openWorkbook(page:Page,password:string,file:Parameters<ReturnType<Page['getByLabel']>['setInputFiles']>[0],
  kind='other',email='fixrate-demo-chief_engineer@example.test') {
  await page.goto('/login');
  await page.getByLabel('Email',{exact:true}).fill(email);
  await page.getByLabel('Пароль',{exact:true}).fill(password);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
  await page.goto('/planning?mode=workbooks');
  await page.getByRole('link',{name:'Загрузить график',exact:true}).click();
  await page.getByLabel('Исходный XLSX').setInputFiles(file);
  await page.getByRole('combobox',{name:'Использовать документ как',exact:true}).selectOption(kind);
  await page.getByRole('button',{name:'Перейти к проверке',exact:true}).click();
  await expect(page).toHaveURL(/version=1/,{timeout:25000});
}

test('Удаление сохранённой книги Excel из графиков',async({page},info)=>{
  const python=process.env.FIXRATE_XLSX_PYTHON, password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!python||!password,'Нужен изолированный стенд');
  await page.setViewportSize({width:1440,height:900});
  const key=randomUUID();
  const filename='Книга для удаления '+key+'.xlsx';
  const source='import base64, sys; from app.catalog_excel import write_workbook; print(base64.b64encode(write_workbook({"Лист": [[sys.argv[1]]]})).decode())';
  const buffer=Buffer.from(execFileSync(python!,['-c',source,key],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:[resolve('../backend'),resolve('..')].join(delimiter)},
  }).trim(),'base64');
  await openWorkbook(page,password!,{name:filename,
    mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer});
  const book=new URL(page.url()).searchParams.get('book');
  expect(book).toBeTruthy();
  const sourceUrl='/api/v1/maintenance/workbooks/'+book;
  await page.goto('/planning?schedule_q='+key);
  const actions=page.getByLabel('Действия с файлом '+filename);
  const dialog=page.getByRole('dialog',{name:'Удалить книгу Excel?'});
  const openDeletion=async()=>{
    if(await actions.locator('..').getAttribute('open')===null)await actions.click();
    await page.getByRole('button',{name:'Удалить книгу',exact:true}).click();
    await expect(dialog.getByText(filename,{exact:false})).toBeVisible();
    await expect(dialog.getByRole('button',{name:'Отмена'})).toBeFocused();
  };
  await openDeletion();
  await dialog.screenshot({path:info.outputPath('delete-desktop.png')});
  await dialog.getByRole('button',{name:'Отмена'}).click();
  await expect(dialog).toBeHidden();
  expect((await page.request.get(sourceUrl+'/versions/1/xlsx')).status()).toBe(200);
  await expect(actions).toBeVisible();

  await page.setViewportSize({width:390,height:844});
  await openDeletion();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(390);
  await dialog.screenshot({path:info.outputPath('delete-mobile.png')});
  const requests:string[]=[];
  await page.route('**'+sourceUrl+'?*',async route=>{
    if(route.request().method()!=='DELETE')return route.continue();
    requests.push(route.request().url());
    if(requests.length>1)return route.continue();
    const response=await route.fetch();
    expect(response.status()).toBe(204);
    await route.abort();
  });
  const confirm=dialog.getByRole('button',{name:'Удалить книгу',exact:true});
  await confirm.click();
  await expect(dialog.getByRole('alert')).toBeVisible();
  await confirm.click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('status').filter({hasText:'«'+filename+'» удалена.'})).toBeVisible();
  await expect(page.getByText('Графики не найдены',{exact:true})).toBeVisible();
  await expect(page.getByRole('searchbox',{name:'Поиск графика'})).toBeFocused();
  expect(requests).toHaveLength(2);
  expect(requests[0]).toBe(requests[1]);
  expect((await page.request.get(sourceUrl+'/versions/1/xlsx')).status()).toBe(404);
  await page.reload();
  await expect(page.getByRole('searchbox',{name:'Поиск графика'})).toHaveValue(key);
  await expect(page.getByText('Графики не найдены',{exact:true})).toBeVisible();
  await expect(actions).toHaveCount(0);
});

test('Замечания Excel · точный лист и страница после перехода и возврата',async({page,browser},info)=>{
  const python=process.env.FIXRATE_XLSX_PYTHON, password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!python||!password,'Нужен изолированный стенд');
  await page.setViewportSize({width:1440,height:900});
  const source=String.raw`
from base64 import b64encode
from app.catalog_excel import write_workbook
from app.integration.workbook_schedule import SCHEDULE_HEADERS, SCHEDULE_SHEET
known = ["Контроль исходной строки", "Учебное оборудование", "Учебный код", "2027-01-15T10:00", "2027-01-15", "2", ""]
missing = ["Дальняя работа", "Учебное оборудование", "", "2027-01-15T10:00", "2027-01-15", "2", ""]
purchase = ["Наименование", "Количество", "Цена, ₽", "Дата закупки"]
content = write_workbook({
    SCHEDULE_SHEET: [SCHEDULE_HEADERS, known],
    "Дальний лист": [*([[]] * 104), SCHEDULE_HEADERS, *([[]] * 3), missing],
    "Закупки": [*([[]] * 100), purchase, ["Тестовый фильтр", 1, 90, "2027-01-15"]],
    "Оборудование": [["Код системы", "Инвентарный номер", "Название"], *([[]] * 99), purchase],
    "Календарная разметка": [*([[]] * 125), [None, None, "Операция", "Вид ТО", "Периодичность", "Январь"],
                            [None, None, "Сверка разметки", "ТО1", "1/мес", "ТО1"]],
})
print(b64encode(content).decode())
`;
  const bytes=Buffer.from(execFileSync(python!,['-c',source],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:[resolve('../backend'),resolve('..')].join(delimiter)},
  }).trim(),'base64');
  const name='Переход к замечанию '+randomUUID().slice(0,6);
  await openWorkbook(page,password!,{name:name+'.xlsx',
    mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:bytes},'maintenance_schedule');
  const editor=page.getByRole('region',{name:'Редактор Excel'});
  await editor.getByRole('button',{name:'Сохранить график',exact:true}).click();
  await expect(page).toHaveURL(/\/planning\?.*version=1/);
  const book=new URL(page.url()).searchParams.get('book');
  const diagnosis=await (await page.request.get(`/api/v1/maintenance/workbooks/${book}/versions/1/schedule-check`)).json();
  expect(diagnosis.issues).toEqual(expect.arrayContaining([
    expect.objectContaining({sheet:'Дальний лист',row:109,column:'C',offset:100}),
    expect.objectContaining({sheet:'Закупки',row:101,column:'A',offset:100}),
    expect.objectContaining({sheet:'Оборудование',row:101,column:'A',offset:0}),
  ]));
  await page.goto('/planning?'+new URLSearchParams({schedule_q:name}));
  await page.getByRole('button',{name:new RegExp('^'+name)}).click();
  const dirtyCell=editor.getByRole('gridcell',{name:'Контроль исходной строки',exact:true});
  await dirtyCell.click();
  const formula=editor.getByLabel('Содержимое ячейки');
  await formula.fill('Правка должна остаться');
  await formula.press('Enter');
  const address=editor.getByRole('button',{name:/Дальний лист · C109/});
  await address.click();
  await expect(editor.getByText('Сохраните или отмените правки, чтобы открыть другой лист.',{exact:true})).toBeInViewport();
  await expect(editor.getByRole('tab',{name:'График ППР',exact:true})).toHaveAttribute('aria-selected','true');
  await expect(formula).toHaveValue('Правка должна остаться');
  await page.screenshot({path:info.outputPath('blocked-jump.png'),animations:'disabled'});

  await editor.getByRole('button',{name:'Отменить правки',exact:true}).click();
  await address.click();
  const selected=editor.getByLabel('Адрес ячейки');
  await expect(selected).toHaveText('C109');
  const focusedRow=editor.getByRole('row',{name:/Открыть строку 109/});
  await expect(focusedRow.locator('[aria-colindex="4"]')).toBeInViewport();
  await expect.poll(()=>new URL(page.url()).searchParams.get('sheet')).toBe('Дальний лист');
  await page.reload();
  await expect(editor.getByRole('tab',{name:'Дальний лист'})).toHaveAttribute('aria-selected','true');
  await editor.getByRole('button',{name:/Оборудование · A101/}).click();
  await expect(selected).toHaveText('A101');
  await expect(editor.getByRole('gridcell',{name:'Наименование',exact:true})).toBeInViewport();
  await page.screenshot({path:info.outputPath('managed-header-page-1.png'),animations:'disabled',fullPage:true});
  await editor.getByRole('button',{name:/Закупки · A101/}).click();
  await expect(selected).toHaveText('A101');
  await expect(editor.getByRole('gridcell',{name:'Наименование',exact:true})).toBeInViewport();
  await expect.poll(()=>new URL(page.url()).searchParams.get('sheet')).toBe('Закупки');
  await page.screenshot({path:info.outputPath('purchase-header-page-2.png'),animations:'disabled',fullPage:true});
  const purchaseLink=page.url();
  await page.goBack();
  await expect(page.getByRole('searchbox',{name:'Поиск графика'})).toHaveValue(name);
  await page.goForward();
  await expect(editor.getByRole('tab',{name:'Закупки',exact:true})).toHaveAttribute('aria-selected','true');

  const reader=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
  try {
    const mobile=await reader.newPage();
    await mobile.goto('/login');
    await mobile.getByLabel('Email',{exact:true}).fill('fixrate-demo-engineer@example.test');
    await mobile.getByLabel('Пароль',{exact:true}).fill(password!);
    await mobile.getByRole('button',{name:'Войти',exact:true}).tap();
    await expect(mobile).not.toHaveURL(/\/login$/);
    await mobile.goto(purchaseLink);
    const readEditor=mobile.getByRole('region',{name:'Редактор Excel'});
    const purchaseTab=readEditor.getByRole('tab',{name:'Закупки',exact:true});
    await expect(purchaseTab).toHaveAttribute('aria-selected','true');
    await expect.poll(()=>purchaseTab.evaluate(element=>{
      const strip=element.closest('[role="tablist"]')!.getBoundingClientRect();
      const tab=element.getBoundingClientRect();
      return tab.left>=strip.left-1&&tab.right<=strip.right+1;
    })).toBe(true);
    await expect(readEditor.getByRole('button',{name:'Сохранить график'})).toHaveCount(0);
    await readEditor.getByRole('button',{name:/Закупки · A101/}).tap();
    await expect(readEditor.getByLabel('Адрес ячейки')).toHaveText('A101');
    const explanation=readEditor.locator('.workbook-editor__cell-issue');
    await expect(explanation).toHaveText('На листе найдены закупки. Проверьте назначение листа.');
    await expect(explanation).toBeInViewport({ratio:1});
    await mobile.screenshot({path:info.outputPath('reader-issue-mobile.png'),animations:'disabled'});
    const updatedCheck=mobile.waitForResponse(response=>response.url().includes('/schedule-check?')&&response.ok());
    await mobile.clock.setFixedTime(new Date(Date.now()+15_000));
    await mobile.evaluate(()=>window.dispatchEvent(new Event('focus')));
    await (await updatedCheck).finished();
    await mobile.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    await expect(explanation).toHaveText('На листе найдены закупки. Проверьте назначение листа.');
    await readEditor.getByRole('gridcell',{name:'Количество',exact:true}).tap();
    await expect(readEditor.getByLabel('Адрес ячейки')).toHaveText('B101');
    await expect(explanation).toHaveCount(0);
  } finally {await reader.close();}

  const reverseDiagnosis=await (await page.request.get(`/api/v1/maintenance/workbooks/${book}/versions/1/schedule-check`,{
    params:{document_type:'procurement_plan'},
  })).json();
  expect(reverseDiagnosis.issues).toEqual(expect.arrayContaining([
    expect.objectContaining({code:'purpose_mismatch',sheet:'Дальний лист',row:105,column:'A',offset:100}),
    expect.objectContaining({code:'purpose_mismatch',sheet:'Календарная разметка',row:126,column:'C',offset:100}),
  ]));
  await editor.getByRole('combobox',{name:'Тип графика'}).selectOption('procurement_plan');
  await editor.getByRole('button',{name:/Дальний лист · A105.*работы ТО и ППР/}).click();
  await expect(selected).toHaveText('A105');
  await expect(editor.getByRole('gridcell',{name:'Код работы',exact:true})).toBeInViewport();
  await editor.getByRole('button',{name:/Календарная разметка · C126.*работы ТО и ППР/}).click();
  await expect(selected).toHaveText('C126');
  await expect(editor.getByRole('gridcell',{name:'Операция',exact:true})).toBeInViewport();
  await expect(editor.getByRole('combobox',{name:'Тип графика'})).toHaveValue('procurement_plan');
  await page.screenshot({path:info.outputPath('maintenance-header-review.png'),animations:'disabled',fullPage:true});
});

test('Мобильный Excel · свайп по листу и правка строки',async({browser},info)=>{
  const python=process.env.FIXRATE_XLSX_PYTHON, password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(process.env.FIXRATE_XLSX_APPEARANCE!=='after'||!python||!password,'Нужен изолированный стенд и режим снимков');
  test.setTimeout(90_000);
  const contents=Buffer.from(execFileSync(python!,['-c',fixture,randomUUID(),'large','wide'],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:resolve('../backend')},
  }).trim(),'base64');
  const context=await browser.newContext({viewport:{width:360,height:800},isMobile:true,hasTouch:true,reducedMotion:'reduce'});
  try {
    const page=await context.newPage();
    await openWorkbook(page,password!,{name:'График для сенсорной проверки.xlsx',
      mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:contents});
    const editor=page.getByRole('region',{name:'Редактор Excel'});
    await editor.getByRole('button',{name:'Завершить проверку'}).tap();
    const grid=editor.getByRole('grid',{name:'Строки Excel'});
    await grid.scrollIntoViewIfNeeded();
    const pinned=editor.getByRole('button',{name:'Закрепить первые два столбца'});
    await pinned.tap();
    await expect(pinned).toHaveAttribute('aria-pressed','true');
    const remaining=await grid.evaluate(element=>{
      const firstScrolling=element.querySelector('[role="columnheader"][aria-colindex="4"]');
      return firstScrolling?element.getBoundingClientRect().right-firstScrolling.getBoundingClientRect().left:0;
    });
    expect(remaining).toBeGreaterThanOrEqual(90);
    const session=await context.newCDPSession(page);
    const swipe=async(startX:number,startY:number,endX:number,endY:number)=>{
      await session.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:startX,y:startY}]});
      for(let step=1;step<=12;step++) {
        const x=startX+(endX-startX)*step/12, y=startY+(endY-startY)*step/12;
        await session.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x,y}]});
      }
      await session.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    };
    const startPageY=await page.evaluate(()=>scrollY);
    const bounds=(await grid.boundingBox())!;
    const startY=Math.min(680,bounds.y+bounds.height-48);
    await swipe(bounds.x+bounds.width-24,startY,bounds.x+86,startY);
    await expect.poll(()=>grid.evaluate(element=>element.scrollLeft)).toBeGreaterThan(80);
    await swipe(bounds.x+158,startY,bounds.x+158,Math.max(bounds.y+62,startY-190));
    await expect.poll(()=>grid.evaluate(element=>element.scrollTop)).toBeGreaterThan(80);
    const scroll=await grid.evaluate(element=>({x:element.scrollLeft,y:element.scrollTop}));
    expect(Math.abs(await page.evaluate(()=>scrollY)-startPageY)).toBeLessThan(4);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    await session.detach();
    await page.screenshot({path:info.outputPath('after-touch-scroll.png'),animations:'disabled'});

    await pinned.tap();
    await grid.evaluate(element=>element.scrollTo({left:0,top:0,behavior:'instant'}));
    const rowButton=grid.getByRole('button',{name:'Открыть строку 5',exact:true});
    await grid.getByRole('gridcell',{name:'Контроль индикации оборудования',exact:true}).tap();
    await editor.getByRole('button',{name:'Закрепить строку',exact:true}).tap();
    await rowButton.tap();
    const row=page.getByRole('dialog',{name:'Строка 5',exact:true});
    await expect(row).toBeInViewport();
    const column=row.getByRole('combobox',{name:'Колонка'});
    await column.selectOption('B');
    const field=row.getByRole('textbox',{name:'B',exact:true});
    await expect(field).toHaveValue('Контроль индикации оборудования');
    const marker='Проверка после касания '+randomUUID().slice(0,6);
    await field.tap();
    await field.fill(marker);
    await page.setViewportSize({width:360,height:480});
    await expect(field).toBeInViewport();
    const close=row.getByRole('button',{name:'К таблице',exact:true});
    await expect(close).toBeInViewport();
    await page.screenshot({path:info.outputPath('row-visible-area-480.png'),animations:'disabled'});
    await close.tap();
    await expect(row).toHaveCount(0);
    await expect(rowButton).toBeFocused();
    await page.setViewportSize({width:360,height:800});
    await editor.getByRole('button',{name:'Далее',exact:true}).tap();
    await expect(grid.getByRole('button',{name:'Открыть строку 101',exact:true})).toBeVisible();
    await expect(grid.locator('.workbook-editor__pinned-row').filter({hasText:marker})).toBeVisible();
    const saveStarted=performance.now();
    await editor.getByRole('button',{name:'Сохранить график'}).tap();
    await expect(page).toHaveURL(/\/planning\?.*version=2/,{timeout:25000});
    const saveMs=performance.now()-saveStarted;
    const book=new URL(page.url()).searchParams.get('book');
    const path=`/api/v1/maintenance/workbooks/${book}/versions`;
    expect(await (await page.request.get(path+'/1/xlsx')).body()).toEqual(contents);
    const reloadStarted=performance.now();
    await page.reload();
    await expect(grid).toBeVisible({timeout:25000});
    const reloadMs=performance.now()-reloadStarted;
    await writeFile(info.outputPath('touch-scroll.json'),JSON.stringify({width:360,height:800,remaining,scroll,saveMs,reloadMs},null,2));
    await expect(grid.getByRole('gridcell',{name:marker,exact:true})).toBeVisible();
    await page.screenshot({path:info.outputPath('saved-row-after-reload.png'),animations:'disabled'});
  } finally {await context.close();}
});

test('Визуальная проверка Excel · размеры окна и сенсорные экраны',async({page,browser},info)=>{
  const python=process.env.FIXRATE_XLSX_PYTHON, password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(process.env.FIXRATE_XLSX_APPEARANCE!=='after'||!python||!password,'Нужен изолированный стенд');
  test.setTimeout(120000);
  const content=Buffer.from(execFileSync(python!,['-c',fixture,randomUUID(),'workspace'],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:resolve('../backend')},
  }).trim(),'base64');
  await openWorkbook(page,password!,{name:'График для проверки размеров.xlsx',
    mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:content});
  const url=page.url(), savedSession=await page.context().storageState();
  const observations=[];
  const layouts=[
    {mobile:false,sizes:[[1280,720],[1366,768],[1440,900],[1920,1080],[2560,1440]]},
    {mobile:true,sizes:[[320,700],[360,800],[390,844],[412,915],[430,932],[844,390]]},
  ];
  for(const {mobile,sizes} of layouts) {
    const context=await browser.newContext({storageState:savedSession,isMobile:mobile,hasTouch:mobile,reducedMotion:'reduce'});
    try {
      const view=await context.newPage();
      const editor=view.getByRole('region',{name:'Редактор Excel'});
      const grid=editor.getByRole('grid',{name:'Строки Excel'});
      const [initialWidth,initialHeight]=sizes[0];
      await view.setViewportSize({width:initialWidth,height:initialHeight});
      await view.goto(url);
      await expect(grid).toBeVisible({timeout:25000});
      for(const [width,height] of sizes) {
        await view.setViewportSize({width,height});
        await expect(grid).toBeVisible();
        await expect(editor.getByRole('button',{name:'На весь экран'})).toBeVisible();
        await expect(editor.getByRole('tab',{name:'Январь'})).toHaveAttribute('aria-selected','true');
        const bounds=await view.evaluate(()=>({
          viewport:document.documentElement.clientWidth, document:document.documentElement.scrollWidth,
        }));
        const gridHeight=await grid.evaluate(element=>element.clientHeight);
        const toolbarHeight=await editor.getByRole('group',{name:'Инструменты Excel'}).evaluate(element=>element.clientHeight);
        if(mobile&&width<=420)expect(toolbarHeight).toBeLessThan(60);
        expect(bounds.document).toBeLessThanOrEqual(bounds.viewport+1);
        expect(gridHeight).toBeGreaterThan(150);
        const embedded=await gridGeometry(grid);
        if(mobile&&width<=430) expect(embedded.columns).toBeGreaterThanOrEqual(2);
        observations.push({width,height,mobile,gridHeight,toolbarHeight,...bounds,embedded});
        if(mobile||[1366,1440,2560].includes(width)) {
          await view.screenshot({path:info.outputPath(`editor-${width}x${height}.png`),animations:'disabled'});
        }
        if(mobile||width===1440) {
          const enter=editor.getByRole('button',{name:'На весь экран'});
          if(mobile) await enter.tap();
          else await enter.click();
          const leave=editor.getByRole('button',{name:'Выйти из полноэкранного режима'});
          await expect(leave).toBeInViewport();
          await expect(grid).toBeInViewport();
          const fullscreen=await gridGeometry(grid);
          if(mobile&&width<=430) expect(fullscreen.columns).toBeGreaterThanOrEqual(2);
          Object.assign(observations.at(-1)!,{fullscreen});
          await view.screenshot({path:info.outputPath(`fullscreen-${width}x${height}.png`),animations:'disabled'});
          if(!mobile) {
            const scale=editor.getByRole('slider',{name:'Масштаб листа'});
            for(let step=0;step<5;step++)await scale.press('ArrowRight');
            await expect(scale).toHaveValue('125');
            await view.screenshot({path:info.outputPath('fullscreen-sheet-125-percent.png'),animations:'disabled'});
          }
          if(width===390) {
            const selectedCell=grid.getByRole('gridcell',{name:'Контроль индикации оборудования',exact:true});
            await selectedCell.tap();
            const reveal=editor.getByRole('button',{name:'Раскрыть значение ячейки',exact:true});
            await reveal.tap();
            const value=view.getByRole('dialog',{name:'Значение B5',exact:true});
            await expect(value.getByRole('textbox',{name:'Полное значение ячейки'})).toHaveValue('Контроль индикации оборудования');
            await view.screenshot({path:info.outputPath('fullscreen-full-cell-value.png'),animations:'disabled'});
            await view.keyboard.press('Escape');
            await expect(value).toBeHidden();
            await expect(reveal).toBeFocused();
            await expect(leave).toBeVisible();
            const formula=editor.getByRole('textbox',{name:'Содержимое ячейки'});
            await formula.tap();
            await formula.fill('Черновик при уменьшении окна');
            await view.setViewportSize({width,height:480});
            await expect(formula).toBeInViewport();
            await expect(formula).toBeFocused();
            await expect(formula).toHaveValue('Черновик при уменьшении окна');
            await expect(selectedCell).toBeInViewport();
            await expect.poll(()=>selectedCell.evaluate(element=>{
              const rect=element.getBoundingClientRect();
              return element.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2));
            })).toBe(true);
            await view.screenshot({path:info.outputPath('fullscreen-390x480-keyboard-viewport.png'),animations:'disabled'});
            await formula.press('Escape');
            await view.setViewportSize({width,height});
          }
          if(mobile) await leave.tap();
          else await leave.click();
          await expect(enter).toBeInViewport();
        }
      }
    } finally {
      await context.close();
    }
  }
  await writeFile(info.outputPath('editor-viewports.json'),JSON.stringify(observations,null,2));
});

for(const mode of ['native','fallback'] as const) {
  test(`Визуальная проверка Excel · полноэкранный режим ${mode} сохраняет состояние`,async({page,browserName},info)=>{
    const python=process.env.FIXRATE_XLSX_PYTHON, password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(process.env.FIXRATE_XLSX_APPEARANCE!=='after'||!python||!password,'Нужен изолированный стенд');
    test.skip(mode==='native'&&browserName!=='chromium','Нативный fullscreen проверяется в Chromium');
    if(mode==='fallback') await page.addInitScript(()=>{
      Object.defineProperty(Element.prototype,'requestFullscreen',{value:undefined,configurable:true});
      Object.defineProperty(document,'fullscreenEnabled',{value:false,configurable:true});
    });
    await page.setViewportSize({width:1100,height:760});
    const content=Buffer.from(execFileSync(python!,['-c',fixture,randomUUID(),'workspace'],{
      encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:resolve('../backend')},
    }).trim(),'base64');
    await openWorkbook(page,password!,{name:'График для полноэкранного режима.xlsx',
      mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:content});
    const editor=page.getByRole('region',{name:'Редактор Excel'});
    const grid=editor.getByRole('grid',{name:'Строки Excel'});
    await expect(grid).toBeVisible({timeout:25000});
    await editor.getByRole('button',{name:'Завершить проверку'}).click();
    const address=editor.getByLabel('Адрес ячейки');
    const formula=editor.getByLabel('Содержимое ячейки');
    const scale=editor.getByRole('slider',{name:'Масштаб листа'});
    const draft='Черновик полноэкранного режима';
    await grid.getByRole('gridcell',{name:'Контроль индикации оборудования',exact:true}).click();
    await formula.fill(draft);
    await formula.press('Enter');
    await expect(editor.getByText('Есть несохранённые изменения')).toBeVisible();
    await grid.getByRole('gridcell',{name:draft,exact:true}).click();
    await page.keyboard.press('Shift+ArrowRight');
    await expect(address).toHaveText('C5');
    const edited=grid.getByRole('row').filter({has:page.getByRole('button',{name:'Открыть строку 5',exact:true})})
      .getByRole('gridcell',{name:draft,exact:true});
    await expect(edited).toHaveAttribute('aria-colindex','3');
    await expect(edited.locator('..')).toHaveAttribute('aria-rowindex','6');
    await expect(grid.locator('.workbook-editor__range')).toHaveCount(2);
    for(let step=0;step<5;step++) await scale.press('ArrowRight');
    await expect(scale).toHaveValue('125');
    await grid.evaluate(element=>element.scrollTo({top:80,left:80,behavior:'instant'}));

    const readScroll=()=>grid.evaluate(element=>({x:element.scrollLeft,y:element.scrollTop}));
    const scroll=await readScroll();
    expect(scroll.x).toBeGreaterThan(0);
    expect(scroll.y).toBeGreaterThan(0);
    const url=page.url();
    const reads:string[]=[];
    page.on('request',request=>{
      if(request.method()==='GET'&&/\/workbooks\/[^/]+\/versions\/\d+\/cells$/.test(new URL(request.url()).pathname)) {
        reads.push(request.url());
      }
    });

    const enter=editor.getByRole('button',{name:'На весь экран'});
    const leave=editor.getByRole('button',{name:'Выйти из полноэкранного режима'});
    const state=async()=>{
      await expect(page).toHaveURL(url);
      await expect(editor.getByRole('tab',{name:'Январь'})).toHaveAttribute('aria-selected','true');
      await expect(address).toHaveText('C5');
      await expect(grid.locator('.workbook-editor__range')).toHaveCount(2);
      await expect(editor.getByText('Есть несохранённые изменения')).toBeVisible();
      await expect(edited).toBeVisible();
      await expect(scale).toHaveValue('125');
      await expect.poll(readScroll).toEqual(scroll);
    };
    await expect(page.getByRole('banner')).toBeVisible();
    await page.screenshot({path:info.outputPath('embedded-with-draft.png'),animations:'disabled'});
    await enter.click();
    await expect(leave).toBeInViewport();
    await expect.poll(()=>editor.evaluate(element=>document.fullscreenElement?.contains(element)??false))
      .toBe(mode==='native');
    const outsideBanner=page.locator('.e3-topbar');
    await expect.poll(async()=>await outsideBanner.count()===0||await outsideBanner.evaluate(element=>
      Boolean(element.closest('[inert], [aria-hidden="true"]'))||element.getClientRects().length===0)).toBe(true);
    const geometry=await editor.evaluate(element=>{
      const rect=element.getBoundingClientRect();
      return {left:rect.left,top:rect.top,right:innerWidth-rect.right,bottom:innerHeight-rect.bottom};
    });
    for(const distance of Object.values(geometry)) expect(Math.abs(distance)).toBeLessThanOrEqual(1);
    await state();
    await page.screenshot({path:info.outputPath('fullscreen-with-draft.png'),animations:'disabled'});
    const settings=editor.getByRole('button',{name:'Настройки графика',exact:true});
    await settings.click();
    const dialog=editor.getByRole('dialog',{name:'Настройки графика',exact:true});
    await expect(dialog).toBeInViewport();
    if(mode==='native') await expect.poll(()=>dialog.evaluate(element=>document.fullscreenElement?.contains(element)??false)).toBe(true);
    const closeSettings=dialog.getByRole('button',{name:'Закрыть окно',exact:true});
    await closeSettings.press('Control+f');
    await expect(closeSettings).toBeFocused();
    await expect(editor.getByRole('searchbox',{name:'Поиск по книге'})).toHaveCount(0);
    await closeSettings.press('Control+s');
    await expect(closeSettings).toBeFocused();
    await expect(page).toHaveURL(url);
    await page.screenshot({path:info.outputPath('fullscreen-settings-with-draft.png'),animations:'disabled'});
    await closeSettings.click();
    await expect(dialog).toBeHidden();
    await expect(settings).toBeFocused();
    await expect(leave).toBeVisible();
    await state();

    await page.keyboard.press('Escape');
    await expect(enter).toBeVisible();
    await expect.poll(()=>page.evaluate(()=>document.fullscreenElement)).toBeNull();
    await expect(page.getByRole('banner')).toBeVisible();
    await state();

    if(mode==='native') {
      await enter.click();
      await expect.poll(()=>page.evaluate(()=>Boolean(document.fullscreenElement))).toBe(true);
      await page.evaluate(()=>document.exitFullscreen());
      await expect(enter).toBeVisible();
      await state();
    }
    await enter.click();
    await leave.click();
    await expect(enter).toBeVisible();
    await state();
    expect(reads).toEqual([]);
  });
}

test('Визуальная проверка Excel с годовым графиком ППР',async({page})=>{
  test.setTimeout(120000);
  const python=process.env.FIXRATE_XLSX_PYTHON;
  const password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(process.env.FIXRATE_XLSX_APPEARANCE!=='after'||!python||!password,'Нужен изолированный стенд');
  const xlsx=Buffer.from(execFileSync(python!,['-c',fixture,randomUUID(),'large'],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:resolve('../backend')},
  }).trim(),'base64');
  await page.setViewportSize({width:1440,height:900});
  await openWorkbook(page,password!,{name:'Годовой график ППР.xlsx',
    mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:xlsx});
  const editor=page.getByRole('region',{name:'Редактор Excel'});
  const grid=editor.getByRole('grid',{name:'Строки Excel'});
  await expect(grid).toBeVisible({timeout:30000});
  expect(await grid.getByRole('gridcell').count()).toBeLessThan(600);
  await editor.getByRole('button',{name:'Закрепить первые два столбца'}).click();
  await grid.evaluate(element=>{element.scrollLeft=1800;});
  await expect(grid.getByRole('gridcell',{name:'Контроль индикации оборудования',exact:true})).toBeInViewport();
  const frames=await grid.evaluate(async element=>{
    const times:number[]=[];
    for (let index=0;index<40;index++) {
      element.scrollLeft+=45;
      times.push(await new Promise<number>(requestAnimationFrame));
    }
    const intervals=times.slice(1).map((time,index)=>time-times[index]).sort((a,b)=>a-b);
    return Math.round(intervals[Math.floor(intervals.length*.95)]);
  });
  await editor.getByRole('button',{name:'Найти в книге'}).click();
  const search=editor.getByRole('searchbox',{name:'Поиск по книге'});
  await search.fill('Последняя контрольная операция');
  const start=Date.now();
  await search.press('Enter');
  await editor.getByRole('button',{name:'Следующее совпадение'}).click();
  await expect(grid.getByRole('gridcell',{name:'Последняя контрольная операция',exact:true})).toBeInViewport({timeout:30000});
  console.info('Синтетический годовой график, p95 кадров при прокрутке '+frames+' мс, поиск до ячейки '+(Date.now()-start)+' мс.');
  expect(await grid.getByRole('gridcell').count()).toBeLessThan(600);
});

test('Визуальная проверка Excel при конфликте сохранения',async({page},info)=>{
  const python=process.env.FIXRATE_XLSX_PYTHON;
  const password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(process.env.FIXRATE_XLSX_APPEARANCE!=='after'||!python||!password,'Нужен изолированный стенд');
  const xlsx=Buffer.from(execFileSync(python!,['-c',fixture,randomUUID()],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:resolve('../backend')},
  }).trim(),'base64');
  await openWorkbook(page,password!,{name:'Проверка конфликта.xlsx',
    mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:xlsx});
  const editor=page.getByRole('region',{name:'Редактор Excel'});
  const grid=editor.getByRole('grid',{name:'Строки Excel'});
  await grid.getByRole('gridcell',{name:'1.5',exact:true}).first().click();
  await editor.getByLabel('Содержимое ячейки').fill('1.7');
  await editor.getByLabel('Содержимое ячейки').press('Enter');
  const xlsxLink=await editor.locator('a').filter({hasText:/^Скачать XLSX$/}).getAttribute('href');
  const csrf=(await page.context().cookies()).find(cookie=>cookie.name==='fixrate_csrf');
  expect(csrf).toBeDefined();
  const concurrent=await page.request.post(xlsxLink!.replace(/\/xlsx$/,'/cells'),{
    headers:{'X-CSRF-Token':decodeURIComponent(csrf!.value)},
    data:{sheet:'Январь',request_id:randomUUID(),edits:[{row:6,values:{E:'2.75'}}]},
  });
  expect(concurrent.ok()).toBe(true);
  await editor.getByRole('button',{name:'Сохранить график',exact:true}).click();
  await expect(editor.getByText('Доступна более новая версия')).toBeVisible();
  const conflict=editor.getByRole('alert');
  await expect(conflict).toHaveCount(1);
  await expect(conflict.getByRole('button',{name:'Открыть последнюю версию'})).toBeVisible();
  await expect(grid.getByRole('gridcell',{name:'1.7',exact:true})).toBeVisible();
  await expect(editor.getByRole('button',{name:'Сохранить график',exact:true})).toBeDisabled();
  await page.screenshot({path:info.outputPath('save-conflict.png'),animations:'disabled'});
  page.once('dialog',dialog=>dialog.accept());
  await editor.getByRole('button',{name:'Открыть последнюю версию'}).click();
  await expect(page).toHaveURL(/version=2/);
  await expect(grid.getByRole('gridcell',{name:'2.75',exact:true})).toBeVisible();
  await editor.locator('summary').filter({hasText:/^Версия 2$/}).click();
  const history=editor.getByRole('list',{name:'История версий'});
  await expect(history).toBeVisible();
  await page.screenshot({path:info.outputPath('version-history.png'),animations:'disabled'});
  await history.getByRole('button',{name:'Версия 1 · оригинал'}).click();
  await expect(page).toHaveURL(/version=1/);
  await expect(editor.getByRole('status').filter({hasText:'Архивная версия'})).toHaveCount(1);
  await expect(editor.getByText('Книгу уже обновили.',{exact:false})).toHaveCount(0);
  await expect(editor.getByRole('button',{name:'Сохранить график',exact:true})).toHaveCount(0);
  const archivedRow=grid.getByRole('row').filter({has:page.getByRole('button',{name:'Открыть строку 6',exact:true})});
  await expect(archivedRow.getByRole('gridcell',{name:'1.5',exact:true})).toBeVisible();
  await expect(grid.getByRole('gridcell',{name:'2.75',exact:true})).toHaveCount(0);
  await page.screenshot({path:info.outputPath('archived-workbook.png'),animations:'disabled'});
});

test('Визуальная проверка Excel · границы окна и столбцов',async({page},info)=>{
  const python=process.env.FIXRATE_XLSX_PYTHON;
  const password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(process.env.FIXRATE_XLSX_APPEARANCE!=='after'||!python||!password,'Нужен изолированный стенд');
  const xlsx=Buffer.from(execFileSync(python!,['-c',fixture,randomUUID()],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:resolve('../backend')},
  }).trim(),'base64');
  await page.setViewportSize({width:1440,height:1000});
  await openWorkbook(page,password!,{name:'Рабочее окно ППР.xlsx',
    mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:xlsx});
  const editor=page.getByRole('region',{name:'Редактор Excel'});
  const grid=editor.getByRole('grid',{name:'Строки Excel'});
  await expect(grid).toBeVisible();
  const box=async()=>(await editor.boundingBox())!;
  async function drag(label:string,dx:number,dy:number) {
    const handle=editor.getByRole('button',{name:label,exact:true});
    await handle.scrollIntoViewIfNeeded();
    const rect=(await handle.boundingBox())!;
    const [x,y]=[rect.x+rect.width/2,rect.y+rect.height/2];
    await page.mouse.move(x,y);
    await page.mouse.down();
    await page.mouse.move(x+dx,y+dy,{steps:8});
    await page.mouse.up();
  }
  const initial=await box();
  await drag('Изменить ширину окна справа',-84,0);
  await expect.poll(async()=>(await box()).width).toBeLessThan(initial.width-100);
  const right=await box();
  await drag('Изменить ширину окна слева',35,0);
  await expect.poll(async()=>(await box()).width).toBeLessThan(right.width-40);
  const wide=await box();
  await drag('Изменить высоту окна',0,55);
  await expect.poll(async()=>(await box()).height).toBeGreaterThan(wide.height+30);
  const high=await box();
  await drag('Изменить ширину и высоту окна',25,-35);
  await expect.poll(async()=>(await box()).width).toBeGreaterThan(high.width+25);
  await expect.poll(async()=>(await box()).height).toBeLessThan(high.height-20);
  const keyboardHeight=(await box()).height;
  await editor.getByRole('button',{name:'Изменить высоту окна',exact:true}).press('ArrowUp');
  await expect.poll(async()=>(await box()).height).toBeLessThan(keyboardHeight-10);
  const resized=await box();
  const title=editor.getByRole('heading',{name:'Рабочее окно ППР'});
  await title.dblclick();
  await expect(editor.getByRole('button',{name:'Выйти из полноэкранного режима'})).toBeVisible();
  await title.dblclick();
  await expect.poll(async()=>(await box()).width).toBeCloseTo(resized.width,0);
  await page.reload();
  await expect(grid).toBeVisible();
  await expect.poll(async()=>(await box()).height).toBeCloseTo(resized.height,0);
  await expect.poll(async()=>(await box()).width).toBeCloseTo(resized.width,0);
  await editor.screenshot({path:info.outputPath('resized.png'),animations:'disabled'});

  const header=grid.getByRole('columnheader',{name:'B',exact:true});
  await header.scrollIntoViewIfNeeded();
  const h=(await header.boundingBox())!;
  await page.mouse.move(h.x+h.width-4,h.y+h.height/2);
  await page.mouse.down();
  await page.mouse.move(h.x+h.width+82,h.y+h.height/2,{steps:7});
  await page.mouse.up();
  await expect.poll(async()=>(await header.boundingBox())!.width).toBeGreaterThan(h.width+55);
  const resizedColumn=(await header.boundingBox())!.width;
  await header.dblclick({position:{x:resizedColumn-4,y:h.height/2}});
  await expect.poll(async()=>(await header.boundingBox())!.width).toBeLessThan(resizedColumn-45);

  await page.setViewportSize({width:768,height:850});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  expect((await box()).width).toBeLessThan(768);
  await page.setViewportSize({width:1440,height:1000});
  await expect.poll(async()=>(await box()).width).toBeCloseTo(resized.width,0);
  await editor.getByRole('button',{name:'Сбросить размеры окна'}).click();
  await expect.poll(async()=>(await box()).width).toBeCloseTo(initial.width,0);
});

test('Визуальная проверка Excel · проверка файла и переход к графику ППР',async({page},info)=>{
  const python=process.env.FIXRATE_XLSX_PYTHON;
  const password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(process.env.FIXRATE_XLSX_APPEARANCE!=='after'||!python||!password,'Нужен изолированный стенд');
  const source='import base64,sys; from tests.fixtures.catalog_source import catalog_book; print(base64.b64encode(catalog_book(int(sys.argv[1]))).decode())';
  const buffer=Buffer.from(execFileSync(python!,['-c',source,'3'],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:[resolve('../backend'),resolve('..')].join(delimiter)},
  }).trim(),'base64');
  await openWorkbook(page,password!,{name:'Годовой файл для подготовки ППР.xlsx',
    mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer});
  const editor=page.getByRole('region',{name:'Редактор Excel'});
  await expect(editor.getByRole('grid')).toBeVisible();
  const drafts=async()=>(await (await page.request.get('/api/v1/maintenance/catalog-imports')).json()).total;
  const initial=await drafts();
  await editor.getByRole('button',{name:'Завершить проверку'}).click();
  await editor.getByLabel('Тип графика').selectOption('maintenance_schedule');
  await editor.getByRole('button',{name:'Сохранить график',exact:true}).click();
  await expect(editor.getByText('Excel сохранён. Обновление расписания требует внимания')).toBeVisible();
  await editor.locator('summary').filter({hasText:/^Ещё$/}).click();
  await editor.getByRole('link',{name:'Проверить прежний формат графика'}).click();
  const results=page.getByRole('region',{name:'Результаты проверки для ППР'});
  await expect(results).toBeVisible();
  await expect(results.getByText('Распознано операций')).toBeVisible();
  await results.getByText('Распознанные операции',{exact:true}).click();
  await expect(results.locator('.workbook-review__operation')).toHaveCount(3);
  expect(await drafts()).toBe(initial);
  await results.screenshot({path:info.outputPath('validation.png'),animations:'disabled'});
  await results.getByRole('button',{name:'Перейти к подготовке ППР'}).click();
  await expect(page).toHaveURL(/stage=prepare/);
  await expect(page.locator('[aria-label="Подготовка к планированию"]')).toBeVisible();
  expect(await drafts()).toBe(initial+1);
  await page.getByRole('button',{name:'К графику ППР →'}).click();
  await expect(page.getByRole('heading',{name:'Черновики планов'})).toBeVisible();
});

test('Визуальная проверка Excel · закрепление, буфер обмена и поиск между листами',async({page,context})=>{
  const python=process.env.FIXRATE_XLSX_PYTHON;
  const password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(process.env.FIXRATE_XLSX_APPEARANCE!=='after'||!python||!password,'Нужен изолированный стенд');
  const xlsx=Buffer.from(execFileSync(python!,['-c',fixture,randomUUID(),'workspace'],{
    encoding:'utf8',env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:resolve('../backend')},
  }).trim(),'base64');
  await context.grantPermissions(['clipboard-read','clipboard-write'],{origin:new URL(process.env.FIXRATE_BASE_URL!).origin});
  await page.setViewportSize({width:1440,height:900});
  await openWorkbook(page,password!,{name:'Работа с ячейками ППР.xlsx',
    mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:xlsx});
  const editor=page.getByRole('region',{name:'Редактор Excel'});
  const grid=editor.getByRole('grid',{name:'Строки Excel'});
  await grid.getByRole('gridcell',{name:'Контроль индикации оборудования',exact:true}).click();
  await editor.getByRole('button',{name:'Закрепить строку',exact:true}).click();
  await expect(grid.locator('.workbook-editor__pinned-row').filter({hasText:'Контроль индикации оборудования'})).toBeVisible();
  await editor.getByRole('button',{name:'Открепить строку'}).click();
  const anchor=grid.getByRole('gridcell',{name:'Контроль индикации оборудования',exact:true});
  const next=grid.getByRole('gridcell',{name:'2/нед',exact:true});
  const from=(await anchor.boundingBox())!,to=(await next.boundingBox())!;
  await page.mouse.move(from.x+from.width/2,from.y+from.height/2);
  await page.mouse.down();
  await page.mouse.move(to.x+to.width/2,to.y+to.height/2,{steps:12});
  await page.mouse.up();
  await expect(grid.locator('.workbook-editor__range')).toHaveCount(3);
  await editor.getByRole('button',{name:'Копировать',exact:true}).click();
  const contiguous='Контроль индикации оборудования\tТО2\t2/нед';
  await expect.poll(()=>page.evaluate(()=>navigator.clipboard.readText())).toBe(contiguous);
  const copyNotice=editor.getByRole('status').filter({hasText:'Для копирования выберите одну ячейку или один непрерывный диапазон.'});
  for(const modifier of ['Control','Meta'] as const) {
    await anchor.click();
    await next.click({modifiers:[modifier]});
    await expect(anchor).toHaveClass(/workbook-editor__range/);
    await expect(editor.getByLabel('Адрес ячейки')).toHaveText('D5');
    await expect(editor.getByText(/Областей 2/)).toBeVisible();
    await expect(grid.getByRole('row').filter({has:page.getByRole('gridcell',{name:'2/нед',exact:true})})
      .getByRole('gridcell',{name:'ТО2',exact:true}))
      .not.toHaveClass(/workbook-editor__range/);
    if(modifier==='Control') await page.keyboard.press('Control+c');
    else await editor.getByRole('button',{name:'Копировать',exact:true}).click();
    await expect(copyNotice).toHaveCount(1);
    expect(await page.evaluate(()=>navigator.clipboard.readText())).toBe(contiguous);
  }
  await grid.getByRole('gridcell',{name:'Проверка инвертора',exact:true}).click();
  await page.evaluate(()=>navigator.clipboard.writeText('"Первая строка\nВторая ""строка"""\tТО1'));
  await page.keyboard.press('Control+v');
  const pasted=grid.getByRole('gridcell',{name:/Первая строка.*Вторая "строка"/});
  await expect(pasted).toBeVisible();
  await pasted.click();
  await page.keyboard.press('Control+z');
  await expect(grid.getByRole('gridcell',{name:'Проверка инвертора',exact:true})).toBeVisible();
  await page.keyboard.press('Control+y');
  await expect(pasted).toBeVisible();
  await page.keyboard.press('ArrowRight');
  await expect(editor.getByLabel('Адрес ячейки')).toHaveText('C6');
  await page.keyboard.press('Tab');
  await expect(editor.getByLabel('Адрес ячейки')).toHaveText('D6');
  await page.keyboard.press('Shift+ArrowLeft');
  await expect(grid.locator('.workbook-editor__range')).toHaveCount(2);
  await grid.getByRole('row',{name:/Открыть строку 6/}).getByRole('gridcell',{name:'1/мес',exact:true}).click();
  await expect(editor.getByLabel('Адрес ячейки')).toHaveText('D6');
  const formula=editor.getByLabel('Содержимое ячейки');
  await formula.fill('Введено перед Ctrl+S');
  await expect(formula).toBeFocused();
  await page.keyboard.press('Control+s');
  await expect(page).toHaveURL(/version=2/);
  await page.reload();
  await expect(grid.getByRole('gridcell',{name:/Первая строка.*Вторая "строка"/})).toBeVisible();
  await expect(grid.getByRole('gridcell',{name:'ТО1',exact:true})).toBeVisible();
  const savedFormula=grid.getByRole('gridcell',{name:'Введено перед Ctrl+S',exact:true});
  await expect(savedFormula).toBeVisible();
  await savedFormula.dblclick();
  const inline=grid.getByRole('textbox');
  await inline.fill('Введено в ячейке перед Ctrl+S');
  await expect(inline).toBeFocused();
  await inline.press('Control+s');
  await expect(page).toHaveURL(/version=3/);
  await page.reload();
  await expect(grid.getByRole('gridcell',{name:'Введено в ячейке перед Ctrl+S',exact:true})).toBeVisible();
  await grid.getByRole('gridcell',{name:/Первая строка.*Вторая "строка"/}).click();
  await grid.evaluate(element=>element.scrollTo({top:80,left:100,behavior:'instant'}));
  const readScroll=()=>grid.evaluate(element=>({x:element.scrollLeft,y:element.scrollTop}));
  const januaryScroll=await readScroll();
  expect(januaryScroll.x).toBeGreaterThan(0);
  expect(januaryScroll.y).toBeGreaterThan(0);
  const january=editor.getByRole('tab',{name:'Январь',exact:true});
  const february=editor.getByRole('tab',{name:'Февраль',exact:true});
  const februaryCell=grid.getByRole('gridcell',{name:'Контрольная отметка февраля',exact:true});
  await february.click();
  await februaryCell.click();
  await expect(editor.getByLabel('Адрес ячейки')).toHaveText('B4');
  await january.click();
  await expect(january).toHaveAttribute('aria-selected','true');
  await expect(editor.getByLabel('Адрес ячейки')).toHaveText('B6');
  await expect.poll(readScroll).toEqual(januaryScroll);
  await february.click();
  await expect(editor.getByLabel('Адрес ячейки')).toHaveText('B4');
  await january.click();
  await expect(editor.getByLabel('Адрес ячейки')).toHaveText('B6');

  const lateValue='Запоздавшая вставка с другого листа';
  await page.evaluate(value=>{
    Object.defineProperty(navigator.clipboard,'readText',{configurable:true,value:()=>new Promise<string>(resolve=>{
      window.addEventListener('workbook-clipboard-read-ready',()=>resolve(value),{once:true});
      document.documentElement.dataset.workbookClipboardRead='pending';
    })});
  },lateValue);
  await editor.getByRole('button',{name:'Вставить',exact:true}).click();
  await expect(page.locator('html')).toHaveAttribute('data-workbook-clipboard-read','pending');
  await february.click();
  await expect(february).toHaveAttribute('aria-selected','true');
  await page.evaluate(()=>window.dispatchEvent(new Event('workbook-clipboard-read-ready')));
  await expect(editor.getByRole('status').filter({hasText:'Рабочая область изменилась. Выберите ячейку и повторите вставку.'})).toHaveCount(1);
  await expect(editor.getByRole('button',{name:'Сохранить график',exact:true})).toBeDisabled();
  await expect(februaryCell).toBeVisible();
  await expect(grid.getByRole('gridcell',{name:lateValue,exact:true})).toHaveCount(0);
  await page.evaluate(()=>{
    Reflect.deleteProperty(navigator.clipboard,'readText');
    delete document.documentElement.dataset.workbookClipboardRead;
  });
  await january.click();
  await expect(editor.getByLabel('Адрес ячейки')).toHaveText('B6');
  await expect(grid.getByRole('gridcell',{name:lateValue,exact:true})).toHaveCount(0);
  await page.keyboard.press('Control+f');
  const search=editor.getByRole('searchbox',{name:'Поиск по книге'});
  await expect(search).toBeFocused();
  await search.press('Escape');
  await expect(search).toHaveCount(0);
  await expect(editor.getByRole('button',{name:'Найти в книге'})).toBeFocused();
  await page.keyboard.press('Control+f');
  await expect(search).toBeFocused();
  await search.fill('Контрольная отметка февраля');
  await search.press('Enter');
  await editor.getByRole('button',{name:'Следующее совпадение'}).click();
  await expect(editor.getByRole('tab',{name:'Февраль'})).toHaveAttribute('aria-selected','true');
  await expect(grid.getByRole('gridcell',{name:'Контрольная отметка февраля',exact:true})).toBeInViewport();
});

for (const [index, filename] of ['intelligent_planning_2027.xlsx','techical_service_schedule.xlsx'].entries()) {
  test('Визуальная проверка Excel с книгой заказчика '+(index+1),async({page},info)=>{
    const password=process.env.FIXRATE_TEST_PASSWORD;
    const file=resolve('../data/customer',filename);
    test.skip(process.env.FIXRATE_XLSX_APPEARANCE!=='after'||!password||!existsSync(file)||!process.env.FIXRATE_XLSX_PYTHON||
      !process.env.FIXRATE_CUSTOMER_XLSX_TEST_DB,'Нужны приватная книга, Python и изолированная PostgreSQL');
    await openWorkbook(page,password!,file,'maintenance_schedule',newWorkbookInspectionSite());
    const editor=page.getByRole('region',{name:'Редактор Excel'});
    const grid=editor.getByRole('grid',{name:'Строки Excel'});
    await expect(grid).toBeVisible({timeout:25000});
    expect(await grid.getByRole('gridcell').count()).toBeGreaterThan(0);
    await editor.getByRole('button',{name:'На весь экран'}).click();
    await expect(grid).toBeVisible();
    await page.screenshot({path:info.outputPath('customer-fullscreen.png'),animations:'disabled'});
    await grid.evaluate(element=>{element.scrollLeft=500; element.scrollTop=180;});
    await page.keyboard.press('Escape');
    await expect(editor.getByRole('button',{name:'На весь экран'})).toBeVisible();
    await expect(editor.getByRole('region',{name:'Результат проверки графика'})).toContainText('Требуется исправление данных');
    await expect(editor.getByRole('link',{name:'Открыть календарь ППР'})).toHaveCount(0);
    const tabs=editor.getByRole('tab');
    if (await tabs.count()>1) {await tabs.nth(1).click();await expect(tabs.nth(1)).toHaveAttribute('aria-selected','true');}
  });
}
