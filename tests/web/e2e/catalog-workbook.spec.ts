import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { delimiter, resolve } from 'node:path';
import { expect, test } from '@playwright/test';

const python = process.env.FIXRATE_XLSX_PYTHON;
const password = process.env.FIXRATE_TEST_PASSWORD;
const build = `
from base64 import b64encode
from io import BytesIO
import sys
from zipfile import ZipFile
from tests.fixtures.catalog_source import catalog_book
output = BytesIO(catalog_book(2))
with ZipFile(output, 'a') as package:
    package.comment = sys.argv[1].encode('ascii')
print(b64encode(output.getvalue()).decode('ascii'))
`;

for (const width of [1440,390]) {
  test(`Лёгкий Excel открывается из каталога при ${width}px`,async({page})=>{
    test.skip(!python||!password,'Нужен локальный проверочный стенд');
    test.setTimeout(110_000);
    await page.setViewportSize({width,height:900});
    const marker = randomUUID().slice(0,8), filename = `catalog-direct-${marker}.xlsx`;
    const data = Buffer.from(execFileSync(python!,['-c',build,marker],{
      env:{...process.env,PYTHONPATH:[resolve('../backend'),resolve('..')].join(delimiter)},encoding:'utf8',
    }).trim(),'base64');
    const button = (name:string)=>page.getByRole('button',{name,exact:true});
    await page.goto('/login');
    await page.getByLabel('Email',{exact:true}).fill('fixrate-demo-chief_engineer@example.test');
    await page.getByLabel('Пароль',{exact:true}).fill(password!);
    await button('Войти').click();
    await expect(page).not.toHaveURL(/\/login$/);
    await page.goto('/planning');
    await button('Загрузить Excel с регламентами').click();
    await page.getByLabel('Excel каталога СВиК').setInputFiles({name:filename,
      mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:data});
    await button('Проверить каталог').click();
    await button('Сохранить каталог-черновик').click();
    await expect(page).toHaveURL(/catalog=/);
    await button('← Все файлы и планы').click();

    const file = page.getByRole('button',{name:new RegExp(filename)});
    const row = page.getByRole('listitem').filter({has:file});
    await expect(row.getByRole('button',{name:'Подготовка и график ППР',exact:true})).toBeVisible();
    let editorWrites=0;
    page.on('request',req=>{
      if(req.method()==='POST'&&new URL(req.url()).pathname.includes('/workbooks/from-catalog/')) editorWrites++;
    });
    await file.focus();
    expect(editorWrites).toBe(0);
    await file.click();
    await expect(page).toHaveURL(/mode=workbooks.*book=/);
    const editor=page.getByRole('region',{name:'Редактор Excel'});
    await expect(editor.getByRole('grid',{name:'Строки Excel'})).toBeVisible();
    expect(editorWrites).toBe(1);
    expect(await page.locator('iframe').count()).toBe(0);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    await page.goBack();
    await expect(file).toBeVisible();
  });
}
