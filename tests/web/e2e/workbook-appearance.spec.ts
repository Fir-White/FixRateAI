import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { existsSync, mkdirSync } from 'node:fs';
import { delimiter, resolve } from 'node:path';
import { expect, test, type Page } from '@playwright/test';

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
if len(sys.argv)>2 and sys.argv[2]=="large":
    rows += [[i,"Проверка насоса с длинным названием в техническом помещении здания", "ТО2", "1/мес", i]
             + [1 if (i+j)%13==0 else None for j in range(365)] for i in range(2, 332)]
    rows[-1][1]="Последняя контрольная операция"
source = io.BytesIO(write_workbook({"Январь": rows, "Февраль": rows[:2] + [rows[4]]}))
result = io.BytesIO()
with ZipFile(source) as old, ZipFile(result, "w", ZIP_DEFLATED) as new:
    new.comment = sys.argv[1].encode("ascii")
    for name in old.namelist():
        value = old.read(name)
        if name == 'xl/worksheets/sheet1.xml':
            root = ET.fromstring(value)
            columns = ET.Element('{'+NS+'}cols')
            for index, width in enumerate([9,45,14,18,12,22],start=1):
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

for (const width of [1440, 1024, 768, 390]) {
  test(`Визуальная проверка Excel при ${width}px`, async ({page}) => {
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
    const folder = resolve('..','reports','xlsx-appearance');
    mkdirSync(folder,{recursive:true});
    await editor.screenshot({path:resolve(folder,`${capture}-${width}.png`), animations:'disabled', timeout:15000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    if (capture==='before') return;
    await expect(editor.getByRole('tab',{name:'Январь'})).toHaveAttribute('aria-selected','true');
    await expect(editor.getByLabel('Содержимое ячейки')).toHaveValue('Контроль индикации оборудования');
    if (width===1440) {
      await grid.getByRole('gridcell',{name:'0.75',exact:true}).first().click({modifiers:['Shift']});
      await expect(editor.locator('.workbook-editor__range')).toHaveCount(4);
      await editor.screenshot({path:resolve(folder,'after-range.png'),animations:'disabled'});
      await editor.getByLabel('Содержимое ячейки').fill('0.9');
      await editor.getByLabel('Содержимое ячейки').press('Enter');
      await expect(editor.getByText('Есть несохранённые изменения')).toBeVisible();
      await editor.getByRole('button',{name:'Отменить действие'}).click();
      await expect(grid.getByRole('gridcell',{name:'0.75',exact:true}).first()).toBeVisible();
      await editor.getByRole('button',{name:'Повторить действие'}).click();
      await expect(grid.getByRole('gridcell',{name:'0.9',exact:true})).toBeVisible();
      await editor.getByRole('button',{name:'Отменить правки'}).click();
    }
    await editor.getByRole('button',{name:'На весь экран'}).click();
    await expect(editor.getByRole('button',{name:'Выйти из полноэкранного режима'})).toBeVisible();
    if (width===1440||width===390) await editor.screenshot({
      path:resolve(folder,width===1440?'after-fullscreen.png':'after-fullscreen-mobile.png'),animations:'disabled',
    });
    await page.keyboard.press('Escape');
    await expect(editor.getByRole('button',{name:'На весь экран'})).toBeVisible();
    await editor.getByRole('tab',{name:'Февраль'}).click();
    await expect(editor.getByRole('tab',{name:'Февраль'})).toHaveAttribute('aria-selected','true');
    await expect(grid.getByRole('gridcell',{name:'Контроль индикации оборудования',exact:true})).toBeVisible();
  });
}

async function openWorkbook(page:Page,password:string,file:Parameters<ReturnType<Page['getByLabel']>['setInputFiles']>[0]) {
  await page.goto('/login');
  await page.getByLabel('Email',{exact:true}).fill('fixrate-demo-chief_engineer@example.test');
  await page.getByLabel('Пароль',{exact:true}).fill(password);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
  await page.goto('/planning?mode=workbooks');
  await page.getByLabel('Исходный XLSX').setInputFiles(file);
  await page.getByRole('button',{name:'Загрузить книгу'}).click();
  await expect(page).toHaveURL(/version=1/,{timeout:25000});
  await page.getByRole('button',{name:/^(Редактировать книгу|Открыть таблицу)$/}).click();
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
  await editor.getByRole('button',{name:'Найти на листе'}).click();
  const search=editor.getByRole('searchbox',{name:'Поиск по листу'});
  await search.fill('Последняя контрольная операция');
  const start=Date.now();
  await search.press('Enter');
  await editor.getByRole('button',{name:'Следующее совпадение'}).click();
  await expect(grid.getByRole('gridcell',{name:'Последняя контрольная операция',exact:true})).toBeInViewport({timeout:30000});
  console.info('Синтетический годовой график, p95 кадров при прокрутке '+frames+' мс, поиск до ячейки '+(Date.now()-start)+' мс.');
  expect(await grid.getByRole('gridcell').count()).toBeLessThan(600);
});

test('Визуальная проверка Excel при конфликте сохранения',async({page})=>{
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
  const xlsxLink=await editor.getByRole('link',{name:'Скачать XLSX'}).getAttribute('href');
  const csrf=(await page.context().cookies()).find(cookie=>cookie.name==='fixrate_csrf');
  expect(csrf).toBeDefined();
  const concurrent=await page.request.post(xlsxLink!.replace(/\/xlsx$/,'/cells'),{
    headers:{'X-CSRF-Token':decodeURIComponent(csrf!.value)},
    data:{sheet:'Январь',request_id:randomUUID(),edits:[{row:6,values:{E:'2.75'}}]},
  });
  expect(concurrent.ok()).toBe(true);
  await editor.getByRole('button',{name:'Сохранить',exact:true}).click();
  await expect(editor.getByText('Доступна более новая версия')).toBeVisible();
  await expect(grid.getByRole('gridcell',{name:'1.7',exact:true})).toBeVisible();
  await expect(editor.getByRole('button',{name:'Сохранить',exact:true})).toBeDisabled();
  page.once('dialog',dialog=>dialog.accept());
  await editor.getByRole('button',{name:'Открыть последнюю версию'}).click();
  await expect(page).toHaveURL(/version=2/);
  await expect(grid.getByRole('gridcell',{name:'2.75',exact:true})).toBeVisible();
});

for (const [index, filename] of ['intelligent_planning_2027.xlsx','techical_service_schedule.xlsx'].entries()) {
  test('Визуальная проверка Excel с книгой заказчика '+(index+1),async({page})=>{
    const password=process.env.FIXRATE_TEST_PASSWORD;
    const file=resolve('../data/customer',filename);
    test.skip(process.env.FIXRATE_XLSX_APPEARANCE!=='after'||!password||!existsSync(file),'Нужна приватная книга на изолированном стенде');
    await openWorkbook(page,password!,file);
    const editor=page.getByRole('region',{name:'Редактор Excel'});
    const grid=editor.getByRole('grid',{name:'Строки Excel'});
    await expect(grid).toBeVisible();
    expect(await grid.getByRole('gridcell').count()).toBeGreaterThan(0);
    await editor.getByRole('button',{name:'На весь экран'}).click();
    await expect(grid).toBeVisible();
    await grid.evaluate(element=>{element.scrollLeft=500; element.scrollTop=180;});
    await page.keyboard.press('Escape');
    await expect(editor.getByRole('button',{name:'На весь экран'})).toBeVisible();
    const tabs=editor.getByRole('tab');
    if (await tabs.count()>1) {await tabs.nth(1).click();await expect(tabs.nth(1)).toHaveAttribute('aria-selected','true');}
  });
}
