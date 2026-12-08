import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { resolve } from 'node:path';
import { test, expect } from '@playwright/test';

const python = process.env.FIXRATE_XLSX_PYTHON;
const workbook = `
import base64, sys
from app.catalog_excel import write_workbook
print(base64.b64encode(write_workbook({
    "Оборудование": [["Код системы", "Инвентарный номер", "Название"]],
    "Сводка": [["Учебный источник", sys.argv[1]]],
})).decode())
`;

for (const width of [1440, 390]) {
  test(`лёгкий Excel создаёт и обновляет строку реестра без ONLYOFFICE при ${width}px`, async ({page}) => {
    const password = process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!password || !python, 'Нужны изолированный API, PostgreSQL и Python');
    await page.setViewportSize({width, height:900});
    const asset = `XLS-${randomUUID().slice(0,8)}`;
    const input = Buffer.from(execFileSync(python!, ['-c', workbook, asset], {
      env: {...process.env, PYTHONPATH:resolve('../backend'), PYTHONUTF8:'1'}, encoding:'utf8',
    }).trim(), 'base64');
    await page.goto('/login');
    await page.getByLabel('Email',{exact:true}).fill('fixrate-demo-chief_engineer@example.test');
    await page.getByLabel('Пароль',{exact:true}).fill(password!);
    await page.getByRole('button',{name:'Войти',exact:true}).click();
    await expect(page).not.toHaveURL(/\/login$/);
    const registry = async () => {
      const response = await page.request.get('/api/v1/maintenance/registry');
      expect(response.ok()).toBe(true);
      return response.json();
    };
    const system = (await registry()).systems[0].code;
    await page.goto('/planning?mode=workbooks');
    await page.getByRole('link',{name:'Загрузить график',exact:true}).click();
    await page.getByLabel('Исходный XLSX').setInputFiles({name:'registry-grid.xlsx',mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:input});
    await page.getByRole('combobox',{name:'Использовать документ как',exact:true}).selectOption('registry');
    await page.getByRole('button',{name:'Перейти к проверке',exact:true}).click();
    await expect(page).toHaveURL(/version=1/);
    const initial = page.url();
    const original = (await page.locator('a').filter({hasText:/^Скачать XLSX$/}).getAttribute('href'))!;
    const grid = page.getByRole('region',{name:'Редактор Excel'});
    await expect(grid.getByText('На листе пока нет строк.')).toBeVisible();
    await grid.getByRole('button',{name:'Добавить строку'}).click();
    const newRowDialog = grid.getByRole('dialog',{name:'Новая строка',exact:true});
    const draft = (width===390?newRowDialog:grid).getByRole('group',{name:'Новая строка',exact:true});
    await draft.getByLabel('Код системы').fill(system);
    await draft.getByLabel('Инвентарный номер').fill(asset);
    const name = draft.getByLabel('Название',{exact:true});
    await name.fill('Новый насос');
    if(width===390) {
      await expect(name).toBeFocused();
      await expect(name).toHaveValue('Новый насос');
      await newRowDialog.getByRole('button',{name:'К таблице',exact:true}).click();
      await expect(newRowDialog).toBeHidden();
      await expect(grid.getByText('Есть несохранённые изменения',{exact:true})).toBeVisible();
    }
    await grid.getByRole('button',{name:'Сохранить график',exact:true}).click();
    await expect(page.getByRole('status').filter({hasText:'Обновлено записей реестра 1'})).toBeVisible();
    await expect(page).toHaveURL(/version=2/);
    expect((await registry()).items).toEqual(expect.arrayContaining([expect.objectContaining({asset_code:asset,name:'Новый насос'})]));
    await expect(grid.getByRole('grid',{name:'Строки Excel'})).toBeVisible();
    if (width===1440) {
      const cell = grid.getByRole('gridcell',{name:'Новый насос',exact:true});
      await cell.dblclick();
      const editor = grid.getByRole('textbox',{name:'Название',exact:true});
      await editor.fill('Насос после правки');
      await editor.press('Enter');
    } else {
      await grid.getByRole('button',{name:'Открыть строку 2'}).click();
      const rowDialog=grid.getByRole('dialog',{name:'Строка 2',exact:true});
      const name=rowDialog.getByLabel('Название',{exact:true});
      await name.fill('Насос после правки');
      await expect(name).toBeFocused();
      await expect(name).toHaveValue('Насос после правки');
      await rowDialog.getByRole('button',{name:'К таблице',exact:true}).click();
      await expect(rowDialog).toBeHidden();
    }
    await grid.getByRole('button',{name:'Сохранить график',exact:true}).click();
    await expect(page).toHaveURL(/version=3/);
    expect((await registry()).items).toEqual(expect.arrayContaining([expect.objectContaining({asset_code:asset,name:'Насос после правки'})]));
    expect(await (await page.request.get(original)).body()).toEqual(input);
    await grid.locator('summary').filter({hasText:/^Ещё$/}).click();
    const [download]=await Promise.all([
      page.waitForEvent('download'),page.getByRole('link',{name:'Скачать XLSX'}).click(),
    ]);
    expect(download.suggestedFilename()).toBe('registry-grid-v3.xlsx');
    await page.reload();
    await expect(grid.getByRole('grid',{name:'Строки Excel'})).toBeVisible();
    await page.goto(initial);
    await grid.locator('summary').filter({hasText:/^Версия 1$/}).click();
    await expect(grid.getByRole('list',{name:'История версий'})).toContainText('Версия 1 · оригинал');
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    expect(await page.locator('iframe').count()).toBe(0);
  });
}

test('лёгкий Excel добавляет и снимает деталь на мобильном экране',async({page})=>{
  const password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!password||!python,'Нужен изолированный проверочный стенд');
  await page.setViewportSize({width:390,height:900});
  const marker=randomUUID().slice(0,8);
  const script=`
import base64, sys
from app.catalog_excel import write_workbook
from app.integration.registry_excel import PART
print(base64.b64encode(write_workbook({"Детали": [PART], "Сводка": [[sys.argv[1]]]})).decode())
`;
  const input=Buffer.from(execFileSync(python!,['-c',script,marker],{
    env:{...process.env,PYTHONPATH:resolve('../backend'),PYTHONUTF8:'1'},encoding:'utf8',
  }).trim(),'base64');
  await page.goto('/login');
  await page.getByLabel('Email',{exact:true}).fill('fixrate-demo-chief_engineer@example.test');
  await page.getByLabel('Пароль',{exact:true}).fill(password!);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
  const registry=async()=> (await (await page.request.get('/api/v1/maintenance/registry')).json()).items;
  const businessDay=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Yekaterinburg'}).format(new Date());
  const pump=(await registry()).find((item:{status:string;commissioned_on:string|null})=>
    item.status==='active'&&(!item.commissioned_on||item.commissioned_on<=businessDay));
  expect(pump).toBeTruthy();
  await page.goto('/planning?mode=workbooks');
  await page.getByRole('link',{name:'Загрузить график',exact:true}).click();
  await page.getByLabel('Исходный XLSX').setInputFiles({name:'parts-grid.xlsx',
    mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:input});
  await page.getByRole('combobox',{name:'Использовать документ как',exact:true}).selectOption('parts');
  await page.getByRole('button',{name:'Перейти к проверке',exact:true}).click();
  await expect(page).toHaveURL(/version=1/);
  const grid=page.getByRole('region',{name:'Редактор Excel'});
  await expect(grid.getByRole('tab',{name:'Детали'})).toHaveAttribute('aria-selected','true');
  await grid.getByRole('button',{name:'Добавить строку'}).click();
  const newPartDialog=grid.getByRole('dialog',{name:'Новая строка',exact:true});
  const newRow=newPartDialog.getByRole('group',{name:'Новая строка',exact:true});
  await newRow.getByLabel('Инвентарный номер').fill(pump.asset_code);
  await newRow.getByLabel('Позиция').fill(`TEST-${marker}`);
  await newRow.getByLabel('Деталь',{exact:true}).fill('Фильтр');
  await newRow.getByLabel('Дата установки').fill(businessDay);
  await newRow.getByLabel('Единица наработки').fill('hour');
  const initialReading=newRow.getByLabel('Начальная наработка');
  await initialReading.fill('0');
  await expect(initialReading).toBeFocused();
  await expect(initialReading).toHaveValue('0');
  await newPartDialog.getByRole('button',{name:'К таблице',exact:true}).click();
  await expect(newPartDialog).toBeHidden();
  await expect(grid.getByText('Есть несохранённые изменения',{exact:true})).toBeVisible();
  await grid.getByRole('button',{name:'Сохранить график',exact:true}).click();
  await expect(page).toHaveURL(/version=2/);
  await grid.getByRole('button',{name:'Открыть строку 2'}).click();
  const partDialog=grid.getByRole('dialog',{name:'Строка 2',exact:true});
  await partDialog.getByRole('button',{name:'Удалить строку',exact:true}).click();
  await expect(partDialog).toBeHidden();
  await expect(grid.getByRole('button',{name:'Сохранить график',exact:true})).toBeDisabled();
  await grid.getByLabel(/Причина удаления/).fill('Снято при осмотре');
  await grid.getByRole('button',{name:'Сохранить график',exact:true}).click();
  await expect(page).toHaveURL(/version=3/);
  await expect(grid.getByText('На листе пока нет строк.')).toBeVisible();
  const history=(await registry()).find((item:{equipment_id:string})=>item.equipment_id===pump.equipment_id).components;
  expect(history).toEqual(expect.arrayContaining([expect.objectContaining({
    position_code:`TEST-${marker}`,removed_on:businessDay,removal_reason:'Снято при осмотре',
  })]));
});
