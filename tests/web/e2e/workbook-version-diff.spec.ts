import {execFileSync} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {resolve} from 'node:path';
import {expect, test} from '@playwright/test';

const root='/api/v1/maintenance/workbooks';
const mimeType='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
const python=process.env.FIXRATE_XLSX_PYTHON;
const fixture=`
import base64, sys
from app.catalog_excel import write_workbook
rows = [["Работа",sys.argv[1]],["Объём",sys.argv[2]]]
rows.extend([[f"Строка {n}",f"{sys.argv[2]} {n}"] for n in range(1,28)])
print(base64.b64encode(write_workbook({"Январь":rows})).decode())
`;

function workbook(marker:string, amount:string) {
  return Buffer.from(execFileSync(python!,['-c',fixture,marker,amount],{
    env:{...process.env,PYTHONPATH:resolve('../backend'),PYTHONUTF8:'1'},encoding:'utf8',
  }).trim(),'base64');
}

for(const width of [1440,768,390]) {
  test(`Excel · сравнение и предпросмотр замены ${width}px`,async({page,context},info)=>{
    const password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!password||!python,'Нужны временные PostgreSQL, production SPA и Python.');
    await page.setViewportSize({width,height:900});
    const marker=`Сверка ${randomUUID()}`;
    const name='Месяц для сверки.xlsx';
    const first=workbook(marker,'До');
    const replacement=workbook(marker,'После');
    await page.goto('/login');
    await page.getByLabel('Email',{exact:true}).fill('fixrate-demo-chief_engineer@example.test');
    await page.getByLabel('Пароль',{exact:true}).fill(password!);
    await page.getByRole('button',{name:'Войти',exact:true}).click();
    await expect(page).not.toHaveURL(/\/login$/);
    await page.goto('/planning/upload');
    await page.getByLabel('Исходный XLSX').setInputFiles({name,mimeType,buffer:first});
    await page.getByRole('combobox',{name:'Использовать документ как',exact:true}).selectOption('other');
    await page.getByRole('button',{name:'Перейти к проверке',exact:true}).click();
    await page.getByRole('button',{name:'Завершить проверку',exact:true}).click();
    await expect(page).toHaveURL(/\/planning\?.*version=1/);
    const bookId=new URL(page.url()).searchParams.get('book');
    expect(bookId).toBeTruthy();
    const versions=`${root}/${bookId}/versions`;
    const calendar='/api/v1/maintenance/ui/calendar?year=2027&month=1';
    const calendarBefore=await (await page.request.get(calendar)).json();
    const editor=page.getByRole('region',{name:'Редактор Excel'});
    const more=editor.locator('summary').filter({hasText:/^Ещё$/});
    const replacementDialog=page.getByRole('dialog',{name:'Загрузить новую версию Excel'});
    async function preview() {
      await more.click();
      await editor.getByRole('button',{name:'Загрузить новую версию',exact:true}).click();
      await replacementDialog.getByLabel('Файл новой версии').setInputFiles({name,mimeType,buffer:replacement});
      await replacementDialog.getByRole('button',{name:'Проверить отличия',exact:true}).click();
      await expect(replacementDialog.getByText('Январь · B2',{exact:true})).toBeVisible();
      await expect(replacementDialog.getByText('После',{exact:true})).toBeVisible();
    }
    await preview();
    expect((await (await page.request.get(versions)).json()).items.map((item:{version:number})=>item.version)).toEqual([1]);
    await replacementDialog.getByRole('button',{name:'Отмена',exact:true}).click();
    await expect(replacementDialog).toBeHidden();
    await preview();
    await replacementDialog.screenshot({path:info.outputPath(`preview-${width}x900.png`)});
    const saveUrl=`${versions}/from-file`;
    const saveStatuses:number[]=[];
    if(width===390) {
      await page.route(saveUrl,async route=>{
        const upstream=await route.fetch();
        saveStatuses.push(upstream.status());
        if(saveStatuses.length===1)await route.fulfill({status:408,json:{detail:'Ответ потерян после записи.'}});
        else await route.fulfill({response:upstream});
      });
    }
    await replacementDialog.getByRole('button',{name:'Сохранить новой версией без публикации',exact:true}).click();
    if(width===390) {
      await expect(replacementDialog.getByRole('alert')).toHaveText(/Ответ о сохранении не получен/);
      expect((await (await page.request.get(versions)).json()).items.map((item:{version:number})=>item.version)).toEqual([2,1]);
      await page.goBack({waitUntil:'commit',timeout:1500}).catch(()=>null);
      await expect(replacementDialog).toBeVisible();
      await context.clearCookies({name:'fixrate_session'});
      const expired=page.waitForResponse(response=>response.status()===401&&response.url().endsWith('/auth/session'));
      await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
      await expired;
      const login=page.getByRole('dialog',{name:'Войдите снова'});
      await expect(login).toBeVisible({timeout:5000});
      await login.getByLabel('Пароль').fill(password!);
      await login.getByRole('button',{name:'Войти',exact:true}).click();
      await expect(login).toHaveCount(0);
      await replacementDialog.getByRole('button',{name:'Повторить сохранение',exact:true}).click();
    }
    await expect(page).toHaveURL(/version=2/);
    if(width===390)expect(saveStatuses).toEqual([201,200]);
    expect(await (await page.request.get(versions+'/1/xlsx')).body()).toEqual(first);
    expect(await (await page.request.get(versions+'/2/xlsx')).body()).toEqual(replacement);
    expect(await (await page.request.get(calendar)).json()).toEqual(calendarBefore);
    if(width===1440) {
      await editor.getByRole('button',{name:'На весь экран',exact:true}).click();
      await expect(editor).toHaveAttribute('data-expanded','true');
    }
    await editor.locator('summary').filter({hasText:/^Версия 2$/}).click();
    await editor.getByRole('button',{name:'Сравнить с версией 1'}).click();
    const diff=page.getByRole('dialog',{name:'Сравнение версий Excel'});
    await expect(diff.getByText('После',{exact:true})).toBeVisible();
    if(width===1440) {
      await expect(editor.getByRole('dialog',{name:'Сравнение версий Excel'})).toBeVisible();
      await diff.getByRole('button',{name:'Следующая страница'}).click();
      await expect(diff.getByText('После 27',{exact:true})).toBeVisible();
      await expect(diff.getByRole('button',{name:'К таблице',exact:true})).toBeFocused();
      await page.keyboard.press('Tab');
      expect(await diff.evaluate(node=>node.contains(document.activeElement))).toBe(true);
    }
    await expect(page).toHaveURL(/compare=1/);
    await page.reload();
    await expect(diff.getByText('До',{exact:true})).toBeVisible();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    await diff.screenshot({path:info.outputPath(`saved-diff-${width}x900.png`)});
    await page.keyboard.press('Escape');
    await expect(diff).toBeHidden();
    const history=editor.locator('summary').filter({hasText:/^Версия 2$/});
    await history.click();
    await editor.getByRole('button',{name:'Сравнить с версией 1'}).click();
    await expect(diff).toBeVisible();
    await diff.getByRole('button',{name:'К таблице',exact:true}).click();
    await expect(history).toBeFocused();
    expect((await (await page.request.get(versions)).json()).items.map((item:{version:number})=>item.version)).toEqual([2,1]);
  });
}
