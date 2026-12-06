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
    await page.getByLabel('Тип документа').selectOption('registry');
    await page.getByLabel('Исходный XLSX').setInputFiles({name:'registry-grid.xlsx',mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:input});
    await page.getByRole('button',{name:'Загрузить книгу'}).click();
    await expect(page).toHaveURL(/version=1/);
    const initial = page.url();
    const original = (await page.getByRole('link',{name:'Скачать XLSX'}).getAttribute('href'))!;
    await page.getByRole('button',{name:/^(Редактировать книгу|Открыть таблицу)$/}).click();
    const grid = page.getByRole('region',{name:'Редактор Excel'});
    await expect(grid.getByText('На листе пока нет строк.')).toBeVisible();
    await grid.getByRole('button',{name:'Добавить строку'}).click();
    const draft = grid.getByRole('group',{name:'Новая строка'});
    await draft.getByLabel('Код системы').fill(system);
    await draft.getByLabel('Инвентарный номер').fill(asset);
    await draft.getByLabel('Название').fill('Новый насос');
    await grid.getByRole('button',{name:'Сохранить',exact:true}).click();
    await expect(page.getByRole('status').filter({hasText:'Обновлено записей в реестре: 1'})).toBeVisible();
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
      await grid.getByRole('group',{name:'Строка 2'}).getByLabel('Название').fill('Насос после правки');
    }
    await grid.getByRole('button',{name:'Сохранить',exact:true}).click();
    await expect(page).toHaveURL(/version=3/);
    expect((await registry()).items).toEqual(expect.arrayContaining([expect.objectContaining({asset_code:asset,name:'Насос после правки'})]));
    expect(await (await page.request.get(original)).body()).toEqual(input);
    const [download]=await Promise.all([
      page.waitForEvent('download'),page.getByRole('link',{name:'Скачать XLSX'}).click(),
    ]);
    expect(download.suggestedFilename()).toBe('registry-grid-v3.xlsx');
    await page.reload();
    await expect(page.getByRole('link',{name:'Скачать XLSX'})).toBeVisible();
    await page.goto(initial);
    await expect(page.getByText('Версия 1 · оригинал',{exact:true}).first()).toBeVisible();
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
  await page.getByLabel('Тип документа').selectOption('parts');
  await page.getByLabel('Исходный XLSX').setInputFiles({name:'parts-grid.xlsx',
    mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:input});
  await page.getByRole('button',{name:'Загрузить книгу'}).click();
  await expect(page).toHaveURL(/version=1/);
  await page.getByRole('button',{name:/^(Редактировать книгу|Открыть таблицу)$/}).click();
  const grid=page.getByRole('region',{name:'Редактор Excel'});
  await expect(grid.getByRole('tab',{name:'Детали'})).toHaveAttribute('aria-selected','true');
  await grid.getByRole('button',{name:'Добавить строку'}).click();
  const newRow=grid.getByRole('group',{name:'Новая строка'});
  await newRow.getByLabel('Инвентарный номер').fill(pump.asset_code);
  await newRow.getByLabel('Позиция').fill(`TEST-${marker}`);
  await newRow.getByLabel('Деталь',{exact:true}).fill('Фильтр');
  await newRow.getByLabel('Дата установки').fill(businessDay);
  await newRow.getByLabel('Единица наработки').fill('hour');
  await newRow.getByLabel('Начальная наработка').fill('0');
  await grid.getByRole('button',{name:'Сохранить',exact:true}).click();
  await expect(page).toHaveURL(/version=2/);
  await grid.getByRole('button',{name:'Открыть строку 2'}).click();
  await grid.getByRole('button',{name:'Удалить строку'}).click();
  await expect(grid.getByRole('button',{name:'Сохранить',exact:true})).toBeDisabled();
  await grid.getByLabel(/Причина удаления/).fill('Снято при осмотре');
  await grid.getByRole('button',{name:'Сохранить',exact:true}).click();
  await expect(page).toHaveURL(/version=3/);
  await expect(grid.getByText('На листе пока нет строк.')).toBeVisible();
  const history=(await registry()).find((item:{equipment_id:string})=>item.equipment_id===pump.equipment_id).components;
  expect(history).toEqual(expect.arrayContaining([expect.objectContaining({
    position_code:`TEST-${marker}`,removed_on:businessDay,removal_reason:'Снято при осмотре',
  })]));
});
