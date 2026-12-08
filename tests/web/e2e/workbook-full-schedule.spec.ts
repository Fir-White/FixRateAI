import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { writeFileSync } from 'node:fs';
import { delimiter, resolve } from 'node:path';
import { expect, test, type Locator, type Page } from '@playwright/test';

const api='/api/v1/maintenance';
const prepareSite=String.raw`
import base64, json, os, sys
from sqlalchemy.engine import make_url
from app.db.session import make_engine
from tests.backend.test_workbook_full_schedule import add_bindings
from tests.fixtures.browser_site import browser_site
from tests.fixtures.workbook_full_schedule import generate

url = make_url(os.environ['FIXRATE_CUSTOMER_XLSX_TEST_DB'])
assert url.host == '127.0.0.1' and url.database == 'fixrate_test_browser'
engine = make_engine(str(url))
fixture = generate(sys.argv[1], year=int(sys.argv[2]))
try:
    with browser_site(engine, os.environ['FIXRATE_BASE_URL'], os.environ['FIXRATE_TEST_PASSWORD'],
                      label='Full workbook schedule QA') as ((_, _, admin, _, ids), email):
        add_bindings(admin, ids, fixture.manifest)
        print(json.dumps({
            'site': str(ids['site']), 'email': email,
            'source': base64.b64encode(fixture.xlsx).decode(), 'manifest': fixture.manifest,
        }, ensure_ascii=False))
finally:
    engine.dispose()
`;
const verifySite=String.raw`
import json, os, sys
from decimal import Decimal
from sqlalchemy import text
from sqlalchemy.engine import make_url
from app.db.session import make_engine
from tests.backend.test_workbook_full_schedule import assert_matches_oracle, read_orders
from tests.fixtures.workbook_full_schedule import generate

profile, raw_year, site, book = sys.argv[1:]
url = make_url(os.environ['FIXRATE_CUSTOMER_XLSX_TEST_DB'])
assert url.host == '127.0.0.1' and url.database == 'fixrate_test_browser'
engine = make_engine(str(url))
try:
    fixture = generate(profile, year=int(raw_year))
    rows = read_orders(engine, site, book)
    expected = fixture.manifest['runs'][0]['expected']
    assert_matches_oracle(rows, expected)
    with engine.connect() as conn:
        args = dict(site=site, book=book)
        assert conn.scalar(text("""
            SELECT sha256 FROM source_workbook_versions
            WHERE site_id=:site AND book_id=:book AND version=1
        """), args) == fixture.manifest['sha256']
        assert conn.scalar(text("""
            SELECT count(*) FROM audit_events
            WHERE site_id=:site AND entity_id=:book AND action='apply_preparation'
        """), args) == 1
    hours = sum(row['person_hours'] for row in rows)
    assert hours == Decimal(fixture.manifest['runs'][0]['person_hours'])
    print(json.dumps(dict(count=len(rows), hours=format(hours, '.2f'),
        dates=[row['day'] for row in rows], task_ids=[str(row['work_order_id']) for row in rows])))
finally:
    engine.dispose()
`;

type Scenario = {
  site:string;
  email:string;
  source:string;
  manifest:{
    sha256:string;
    operations:Record<string,{title:string}>;
    runs:{
      count:number; person_hours:string;
      options:{sheet:string; bindings:{row:number;asset_code:string;operation_code:string}[]};
      expected:{day:string;operation:string;start:string}[];
    }[];
  };
};
type Preview = { total:number; pending:number; added:number; issue_count:number;
  rows:{start:string}[]; confirmation_token:string; };

function python(program:string,...args:string[]) {
  return execFileSync(process.env.FIXRATE_XLSX_PYTHON!,['-c',program,...args],{
    encoding:'utf8',
    env:{...process.env,PYTHONUTF8:'1',PYTHONPATH:[resolve('../backend'),resolve('..')].join(delimiter)},
  }).trim();
}

async function setTime(page:Page, scope:Locator, label:string, value:string) {
  const labelled=scope.getByLabel(label,{exact:true});
  const tag=await labelled.evaluate(element=>element.tagName);
  if(tag==='INPUT') {
    await labelled.fill(value);
    return;
  }
  await labelled.click();
  const picker=page.getByRole('dialog',{name:label,exact:true});
  const [hours,minutes]=value.split(':');
  await picker.getByLabel('Часы',{exact:true}).fill(hours);
  await picker.getByLabel('Минуты',{exact:true}).fill(minutes);
  await picker.getByRole('button',{name:'Применить',exact:true}).click();
  await expect(labelled).toHaveAttribute('data-value',value);
}

async function selectOperation(dialog:Locator,binding:Scenario['manifest']['runs'][number]['options']['bindings'][number]) {
  await dialog.getByRole('checkbox',{name:new RegExp('^Выбрать строку '+binding.row+':')}).check();
  await dialog.getByLabel('Оборудование · строка '+binding.row,{exact:true}).selectOption(binding.asset_code);
  await dialog.getByLabel('Операция · строка '+binding.row,{exact:true}).selectOption(binding.operation_code);
}

for(const testCase of [
  {profile:'six-january',width:1440,expected:62,label:'две смены на 31 день'},
  {profile:'four-months',width:390,expected:30,label:'числа во всех месяцах'},
]) {
  test.describe(testCase.profile,()=>{
  test.use({viewport:{width:testCase.width,height:900},isMobile:testCase.width===390,hasTouch:testCase.width===390});
  test('Полные исходные графики · '+testCase.label,async({page},info)=>{
    test.skip(!process.env.FIXRATE_XLSX_PYTHON||!process.env.FIXRATE_TEST_PASSWORD||
      !process.env.FIXRATE_CUSTOMER_XLSX_TEST_DB,'Запустить verify_web.py с временной PostgreSQL и FIXRATE_CUSTOMER_XLSX_DIR.');
    test.setTimeout(150_000);
    page.setDefaultTimeout(12_000);
    const year=new Date().getFullYear()+1;
    const scenario=JSON.parse(python(prepareSite,testCase.profile,String(year))) as Scenario;
    const bytes=Buffer.from(scenario.source,'base64');
    const expected=scenario.manifest.runs[0];
    const pageErrors:string[]=[];
    page.on('pageerror',error=>pageErrors.push(error.message));
    expect(createHash('sha256').update(bytes).digest('hex')).toBe(scenario.manifest.sha256);
    expect(expected.count).toBe(testCase.expected);
    const signIn=await page.request.post('/api/v1/auth/login',{
      data:{email:scenario.email,password:process.env.FIXRATE_TEST_PASSWORD},
    });
    expect(signIn.status()).toBe(200);
    await page.goto('/planning/upload');
    const upload=page.getByRole('form',{name:'Загрузить график'});
    await upload.getByLabel('Исходный XLSX').setInputFiles({
      name:testCase.profile+'.xlsx',mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:bytes,
    });
    await upload.getByLabel('Использовать документ как').selectOption('maintenance_schedule');
    await upload.getByRole('button',{name:'Перейти к проверке',exact:true}).click();
    await expect(page).toHaveURL(/version=1/);
    const book=new URL(page.url()).searchParams.get('book')!;
    expect(book).toMatch(/^[\da-f-]{36}$/);
    await page.goto('/planning?mode=workbooks&book='+book+'&version=1');
    await page.getByRole('region',{name:'Результат проверки графика'}).getByRole('button',{name:'Подготовить ППР',exact:true}).click();
    const dialog=page.getByRole('dialog',{name:'Подготовить ППР',exact:true});
    await expect(dialog).toBeVisible();
    await dialog.getByLabel('Год графика',{exact:true}).fill(String(year));
    await dialog.getByLabel('Крайний срок через, календарных дней',{exact:true}).fill('1');
    if(testCase.profile==='six-january') {
      await setTime(page,dialog,'Начало дневной смены','08:00');
      await setTime(page,dialog,'Начало ночной смены','23:30');
      await dialog.getByLabel('Отметка «день/ночь»',{exact:true}).selectOption('both');
    } else {
      await setTime(page,dialog,'Начало обычной работы','08:00');
      await dialog.getByRole('button',{name:'Добавить время · Обычная работа',exact:true}).click();
      await setTime(page,dialog,'Обычная работа · время 2','15:00');
      await dialog.getByText('Правила количеств',{exact:true}).click();
      await dialog.getByLabel('Смысл чисел · блок 2',{exact:true}).selectOption('month');
      for(const day of ['Вторник','Четверг','Суббота','Воскресенье']) {
        await dialog.getByRole('checkbox',{name:day,exact:true}).uncheck();
      }
      await dialog.getByRole('checkbox',{name:'Подтверждаю сохранённые результаты формул в этом блоке как количество работ'}).check();
    }
    for(const binding of expected.options.bindings) await selectOperation(dialog,binding);
    const confirmation=dialog.getByRole('checkbox',{name:'Подтверждаю выбранные правила обработки отметок и количеств'});
    await confirmation.check();
    await page.screenshot({path:info.outputPath('full-settings.png'),animations:'disabled'});
    const endpoint=api+'/workbooks/'+book+'/versions/1/preparation';
    const [previewResponse]=await Promise.all([
      page.waitForResponse(reply=>reply.request().method()==='POST'&&reply.url().endsWith(endpoint+'/preview')),
      dialog.getByRole('button',{name:'Предпросмотр',exact:true}).click(),
    ]);
    expect(previewResponse.status()).toBe(200);
    const preview=await previewResponse.json() as Preview;
    expect(preview).toMatchObject({total:expected.count,pending:expected.count,added:expected.count,issue_count:0});
    expect(preview.rows.map(row=>row.start).sort()).toEqual(expected.expected.map(row=>row.start).sort());
    const entries=dialog.getByRole('list',{name:'Работы для календаря'}).getByRole('listitem');
    await expect(entries).toHaveCount(10);
    await page.screenshot({path:info.outputPath('full-preview.png'),animations:'disabled'});
    const firstOnPage=await entries.first().innerText();
    const pager=dialog.getByRole('navigation',{name:'Страницы предпросмотра'});
    const next=pager.getByRole('button',{name:'Дальше',exact:true});
    await next.focus();
    await page.keyboard.press('Enter');
    await expect(pager.getByText(/^Страница 2 из /)).toBeVisible();
    await expect(entries).toHaveCount(10);
    await expect(entries.first()).not.toHaveText(firstOnPage);
    await pager.getByRole('button',{name:'Назад',exact:true}).click();
    if(testCase.profile==='four-months') {
      const month=dialog.getByLabel('Месяц начала работ',{exact:true});
      await month.selectOption(`${year}-02`);
      await expect(entries).toHaveCount(3);
      await page.screenshot({path:info.outputPath('full-preview-month.png'),animations:'disabled'});
    }
    await dialog.getByRole('button',{name:'Применить к ППР',exact:true}).click();
    const [response]=await Promise.all([
      page.waitForResponse(reply=>reply.request().method()==='POST'&&reply.url().endsWith(endpoint)),
      dialog.getByRole('button',{name:'Подтвердить публикацию',exact:true}).click(),
    ]);
    expect(response.status()).toBe(200);
    expect((await response.json()).preview.added).toBe(expected.count);
    await expect(dialog.getByRole('heading',{name:'Календарь ППР обновлён',exact:true})).toBeVisible();
    await page.screenshot({path:info.outputPath('full-publication.png'),animations:'disabled'});

    const persisted=JSON.parse(python(verifySite,testCase.profile,String(year),scenario.site,book));
    expect(persisted).toMatchObject({count:expected.count,hours:expected.person_hours});
    const monthly:string[]=[];
    for(const month of new Set(expected.expected.map(item=>item.day.slice(5,7)))) {
      const calendar=await page.request.get(api+'/ui/calendar?year='+year+'&month='+Number(month));
      expect(calendar.status()).toBe(200);
      const relevant=(await calendar.json() as {taskId:string;occurrenceDate:string}[])
        .filter(item=>persisted.task_ids.includes(item.taskId));
      monthly.push(...relevant.map(item=>item.occurrenceDate));
    }
    expect(monthly.sort()).toEqual(expected.expected.map(row=>row.day).sort());
    expect(await(await page.request.get(api+'/workbooks/'+book+'/versions/1/xlsx')).body()).toEqual(bytes);
    const openCalendar=dialog.getByRole('link',{name:'Открыть календарь ППР',exact:true});
    if(testCase.width===390) await openCalendar.tap();
    else await openCalendar.click();
    await expect(page.getByRole('heading',{name:'Календарь ППР',exact:true})).toBeVisible();
    if(testCase.profile==='six-january') {
      await expect(page.locator('.fr-calendar-counters')).toContainText(/62\s+работы/);
      const night=page.getByRole('button',{name:/^1 января · Ежесуточный осмотр.*23:30/});
      await expect(night).toBeVisible();
      await page.screenshot({path:info.outputPath('full-calendar.png'),animations:'disabled'});
      await night.click();
      const work=page.getByRole('dialog',{name:'Ежесуточный осмотр'});
      await expect(work).toContainText('23:30');
      await expect(work).toContainText('01:00');
      await page.screenshot({path:info.outputPath('full-calendar-work.png'),animations:'disabled'});
    } else {
      await expect(page.locator('.fr-calendar-agenda .fr-agenda-code').filter({hasText:/QA-FOUR-/}).first()).toBeVisible();
      await page.screenshot({path:info.outputPath('full-calendar.png'),animations:'disabled'});
    }
    expect(pageErrors).toEqual([]);
    writeFileSync(info.outputPath('independent-verification.json'),JSON.stringify({
      profile:testCase.profile,year,sha256:scenario.manifest.sha256,expected:expected.count,
      postgres:persisted.count,person_hours:persisted.hours,calendar:monthly.length,
    },null,2));
  });
  });
}
