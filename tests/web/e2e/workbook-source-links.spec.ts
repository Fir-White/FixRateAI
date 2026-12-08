import {execFileSync} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {resolve} from 'node:path';
import {expect, test} from '@playwright/test';

const api='/api/v1/maintenance';
const fixture=`
from base64 import b64encode
from sys import argv
from app.catalog_excel import write_workbook
rows = [
    [argv[1]],
    ["№", "Наименование операции", "Вид ТО", "Периодичность", "Норма чел.-ч", "Деталь", "Наработка часов", "Январь"],
    ["", "", "", "", "", "", "", *range(1,32)],
    ["1", "Электроснабжение"],
    ["1.1", "Проверка узла", "ТО2", "1/мес", "", "", "", "?"],
    ["1.2", "Сверка узла", "ТО2", "1/мес", "0"],
]
print(b64encode(write_workbook({"Январь": rows})).decode())
`;

for(const [width, lostBeforeWrite] of [[1440,false],[390,false],[390,true]] as const) {
  test(`C1: подтверждение связей строк · ${width}px${lostBeforeWrite?' · C2 без записи':''}`,async({page,context,baseURL},info)=>{
    const python=process.env.FIXRATE_XLSX_PYTHON, password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!python||!password||!baseURL||new URL(baseURL).hostname!=='127.0.0.1','Нужен изолированный браузерный стенд.');
    await page.setViewportSize({width,height:900});
    await page.goto('/login');
    await page.getByLabel('Email',{exact:true}).fill('fixrate-demo-chief_engineer@example.test');
    await page.getByLabel('Пароль',{exact:true}).fill(password!);
    await page.getByRole('button',{name:'Войти',exact:true}).click();
    await expect(page).not.toHaveURL(/\/login$/);
    const headers={'X-CSRF-Token':(await context.cookies()).find(cookie=>cookie.name==='fixrate_csrf')!.value};
    const {systems,equipment_types}=await (await page.request.get(`${api}/management/catalog`)).json();
    const marker=`C1-${randomUUID().slice(0,8)}`;
    const asset=await page.request.post(`${api}/equipment`,{headers,data:{
      asset_code:marker,name:`Учебный узел ${marker}`,system_id:systems[0].id,equipment_type_id:equipment_types[0].id,
    }});
    expect(asset.status()).toBe(201);
    const day='2030-01-03';
    const binding=await page.request.post(`${api}/equipment/${(await asset.json()).equipment_id}/service-configurations`,{headers,data:{
      code:marker,title:'Учебная операция C1',instructions:'Сверка учебного узла.',maintenance_type:'ТО2',
      pattern:{frequency:'dates',anchor_date:day,dates:[day],weekend_policy:'none'},valid_from:day,
      crew_size:1,norm_value:'1.000',norm_unit:'person_hour',duration_minutes:60,qualification_ids:[],
      checklist:[{text:'Только тестовая операция.'}],allowed_lead_days:0,enabled:true,methodology_ref:'TEST ONLY',
    }});
    expect(binding.status()).toBe(201);
    const {binding_id,operation_id}=await binding.json();
    let alternativeId='';
    if(width===1440) {
      const alternative=await page.request.post(`${api}/equipment/${(await asset.json()).equipment_id}/service-configurations`,{headers,data:{
        operation_id,code:marker,title:'Учебная операция C1',instructions:'Сверка второго основания.',maintenance_type:'ТО2',
        pattern:{frequency:'dates',anchor_date:day,dates:[day],weekend_policy:'none'},valid_from:day,
        crew_size:1,norm_value:'3.500',norm_unit:'person_hour',duration_minutes:60,qualification_ids:[],
        checklist:[{text:'Только тестовая операция.'}],allowed_lead_days:0,enabled:true,methodology_ref:'TEST ONLY: 2',
      }});
      expect(alternative.status()).toBe(201);
      alternativeId=(await alternative.json()).binding_id;
    }
    const source=Buffer.from(execFileSync(python!,['-c',fixture,marker],{encoding:'utf8',
      env:{...process.env,PYTHONPATH:resolve('../backend'),PYTHONUTF8:'1'}}).trim(),'base64');
    const filename=`Учебный источник ${marker}.xlsx`;
    const book=await page.request.post(`${api}/workbooks`,{headers,multipart:{document_type:'maintenance_schedule',
      file:{name:filename,mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:source}}});
    expect(book.status()).toBe(201);
    const {book_id}=await book.json();
    const editorUrl=`/planning?book=${book_id}&version=1`;
    const sourceUrl=`${api}/workbooks/${book_id}/versions/1`;
    const rowLinks=`${sourceUrl}/preparation/row-links?sheet=${encodeURIComponent('Январь')}`;
    const calendar=`${api}/ui/calendar?year=2030&month=1`;
    const before=await (await page.request.get(calendar)).json();
    await page.goto('/planning');
    await page.getByRole('button',{name:new RegExp(filename.replace('.xlsx',''))}).click();
    await expect(page).toHaveURL(new RegExp(`${editorUrl.replace('?', '\\?')}$`));
    const preparation=page.getByRole('dialog',{name:'Подготовить ППР'});
    const open=async()=>{
      await page.getByTitle('Подготовить ППР',{exact:true}).click();
      await preparation.getByRole('button',{name:'Связи строк',exact:true}).click();
    };
    await open();
    await preparation.getByRole('button',{name:'Дата проверки редакции',exact:true}).click();
    const calendarControl=page.getByRole('dialog',{name:'Дата проверки редакции',exact:true});
    await calendarControl.getByLabel('Дата',{exact:true}).fill('03.01.2030');
    await calendarControl.getByRole('button',{name:'Применить',exact:true}).click();
    await preparation.getByLabel('Поиск редакции').fill(marker);
    await preparation.getByRole('button',{name:'Найти редакции',exact:true}).click();
    await preparation.getByLabel('Привязка для выбранных строк').selectOption(binding_id);
    await preparation.getByRole('checkbox',{name:/B5 · Проверка узла/}).check();
    await preparation.getByRole('checkbox',{name:/B6 · Сверка узла/}).check();
    await preparation.getByLabel('Основание сопоставления').fill('TEST: сверены две строки.');
    await preparation.getByRole('button',{name:'Проверить связи',exact:true}).click();
    await expect(preparation.getByText('E5 · пусто',{exact:true})).toBeVisible();
    await expect(preparation.getByText('E6 · исходное значение не утверждено',{exact:true})).toBeVisible();
    expect((await (await page.request.get(rowLinks)).json()).items).toEqual([]);
    const sent:string[]=[];
    if(width===390)await page.route(`${sourceUrl}/preparation/row-links`,async route=>{
      if(route.request().method()!=='POST')return route.continue();
      sent.push(route.request().postDataJSON().request_id);
      const upstream=await route.fetch();
      if(sent.length===1){expect(upstream.ok()).toBe(true);await route.fulfill({status:408,json:{detail:'Тест: квитанция потеряна.'}});}
      else await route.fulfill({response:upstream});
    });
    await preparation.getByRole('button',{name:'Подтвердить связи без публикации',exact:true}).click();
    if(width===390) {
      await expect(preparation.getByRole('alert')).toHaveText(/Ответ не получен/);
      await page.goBack({waitUntil:'commit',timeout:1500}).catch(()=>null);
      await expect(preparation).toBeVisible();
      await preparation.getByRole('button',{name:'Повторить подтверждение',exact:true}).click();
    }
    await expect(preparation.getByText('Сохранено связей: 2',{exact:true})).toBeVisible();
    if(width===390)expect(sent).toEqual([sent[0],sent[0]]);
    const items=(await (await page.request.get(rowLinks)).json()).items;
    expect(items.map((item:{address:string;target:{binding_id:string}})=>[item.address,item.target.binding_id]))
      .toEqual([['B5',binding_id],['B6',binding_id]]);
    expect(await (await page.request.get(`${sourceUrl}/xlsx`)).body()).toEqual(source);
    expect(await (await page.request.get(calendar)).json()).toEqual(before);
    await preparation.screenshot({path:info.outputPath(`source-links-${width}.png`)});
    await page.reload();
    await open();
    await expect(preparation.getByRole('list',{name:'Сохранённые связи'}).getByText(/B5.*v1/)).toBeVisible();
    await preparation.getByRole('button',{name:'Сверить норму B5',exact:true}).click({timeout:5000});
    const norm=preparation.getByRole('region',{name:'Сверка нормы'});
    await expect(norm.getByText('E5 · пусто',{exact:true})).toBeVisible();
    await norm.getByLabel('Основание решения').fill('TEST: проверена ссылка в утверждённой учебной редакции.');
    const normSent:string[]=[];
    if(width===390)await page.route(url=>url.pathname.endsWith('/norm-review'),async route=>{
      if(route.request().method()!=='POST')return route.continue();
      normSent.push(route.request().postDataJSON().request_id);
      if(normSent.length===1&&lostBeforeWrite)return route.fulfill({status:408,json:{detail:'Тест: запрос не дошёл.'}});
      const upstream=await route.fetch();
      if(normSent.length===1){expect(upstream.ok()).toBe(true);await route.fulfill({status:408,json:{detail:'Тест: квитанция потеряна.'}});}
      else await route.fulfill({response:upstream});
    });
    await norm.getByRole('button',{name:'Принять предложение',exact:true}).click();
    if(width===390) {
      await expect(norm.getByRole('alert')).toHaveText(/Ответ не получен/);
      const changed=await page.request.patch(`${api}/workbooks/${book_id}/type`,{
        headers,data:{document_type:'other',expected_type:'maintenance_schedule'},
      });
      expect(changed.status()).toBe(200);
      await page.clock.setFixedTime(new Date(Date.now()+11_000));
      const outdated=page.waitForResponse(response=>response.url().endsWith('/preparation')&&response.status()===422);
      await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
      await outdated;
      await expect(norm.getByText(/Подготовка ППР больше недоступна/)).toBeVisible();
      await norm.getByRole('button',{name:'Повторить решение',exact:true}).click();
      if(lostBeforeWrite) {
        await expect(norm.getByRole('alert')).toHaveText(/Решение не записано/);
        await expect(norm.getByRole('button',{name:'Повторить решение',exact:true})).toHaveCount(0);
        await expect(norm.getByRole('list',{name:'История решений'})).toHaveCount(0);
      }
      expect(normSent).toEqual([normSent[0],normSent[0]]);
    }
    if(!lostBeforeWrite) {
      await expect(norm.getByRole('list',{name:'История решений'}).getByText(/Принято/)).toBeVisible();
      await expect(norm.getByRole('list',{name:'История решений'}).getByText(/Автор · /)).toBeVisible();
    }
    if(width===1440) {
      await norm.getByLabel('Основание решения').fill('TEST: вторая проверенная редакция.');
      await norm.getByRole('button',{name:'Выбрать другое основание',exact:true}).click();
      await norm.getByRole('button',{name:'Найти другое основание',exact:true}).click();
      await norm.getByLabel('Альтернативная редакция').selectOption(alternativeId);
      await norm.getByRole('button',{name:'Подтвердить исправление',exact:true}).click();
      await expect(norm.getByRole('list',{name:'История решений'}).getByText(/Исправлено/)).toBeVisible();
      await expect(norm.getByRole('list',{name:'История решений'}).getByText(/После: .*TEST ONLY: 2/)).toBeVisible();
      await norm.getByLabel('Основание решения').fill('TEST: решение отклонено при перепроверке.');
      await norm.getByRole('button',{name:'Отклонить предложение',exact:true}).click();
      await expect(norm.getByRole('list',{name:'История решений'}).getByText(/Отклонено/)).toBeVisible();
      await expect(norm.getByText('Проверяемого предложения нет. Значение остаётся неизвестным.')).toBeVisible();
    }
    await norm.screenshot({path:info.outputPath(`norm-review-${width}.png`)});
    expect(await (await page.request.get(calendar)).json()).toEqual(before);
    await norm.getByRole('button',{name:'К связям строк',exact:true}).click();
    if(width===1440) {
      const {revision}=await (await page.request.get(rowLinks)).json();
      const otherTab=await page.request.post(`${sourceUrl}/preparation`,{headers,data:{
        request_id:randomUUID(),expected_revision:revision,settings:{sheet:'Январь',year:2031},
      }});
      expect(otherTab.status()).toBe(200);
      await preparation.getByRole('button',{name:'Обновить сохранённые связи',exact:true}).click();
      await expect(preparation.getByRole('list',{name:'Сохранённые связи'})).toBeVisible();
      await preparation.getByRole('button',{name:'К настройкам ППР',exact:true}).click();
      await expect(preparation.getByRole('button',{name:'Сохранить настройки',exact:true})).toBeDisabled();
      expect((await (await page.request.get(`${sourceUrl}/preparation`)).json()).settings.year).toBe(2031);
      page.once('dialog',dialog=>dialog.accept());
      await preparation.getByRole('button',{name:'Сверить настройки',exact:true}).click();
      const year=preparation.getByLabel('Год графика',{exact:true});
      await expect(year).toHaveValue('2031');
      await year.fill('2032');
      await preparation.getByRole('button',{name:'Сохранить настройки',exact:true}).click();
      await expect(preparation.getByText('Настройки сохранены.',{exact:true})).toBeVisible();
      await year.fill('2033');
      const savedLinks=await (await page.request.get(rowLinks)).json();
      const first=savedLinks.items[0];
      const linkFromOtherTab=await page.request.post(`${sourceUrl}/preparation/row-links`,{headers,data:{
        request_id:randomUUID(),expected_revision:savedLinks.revision,source_sha256:first.source_sha256,
        sheet:first.sheet,checked_on:first.checked_on,reason:'TEST: правка только связи',
        rows:[{row:first.row,header_row:first.header_row,address:first.address,target:first.target,supersedes_revision:first.revision}],
      }});
      expect(linkFromOtherTab.status()).toBe(200);
      await preparation.getByRole('button',{name:'Сохранить настройки',exact:true}).click();
      await preparation.getByRole('button',{name:'Сверить настройки',exact:true}).click();
      await expect(preparation.getByText('Настройки сверены. Выполните новый предпросмотр.',{exact:true})).toBeVisible();
      await expect(year).toHaveValue('2033');
      expect((await (await page.request.get(`${sourceUrl}/preparation`)).json()).settings.year).toBe(2032);
    }
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  });
}
