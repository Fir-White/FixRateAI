import {execFileSync} from 'node:child_process';
import {readFileSync,writeFileSync} from 'node:fs';
import {expect,test} from '@playwright/test';

test('mixed year from twelve XLSX uses UI writes through exact annual assembly',async({page},info)=>{
  const file=process.env.FIXRATE_MIXED_YEAR_FIXTURE,password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!file||!password,'Требуется verify_web.py --mixed-year WIDTH');
  test.setTimeout(900_000);
  const f=JSON.parse(readFileSync(file!,'utf8')),year=f.year,width=f.width;
  await page.setViewportSize({width,height:900});
  page.setDefaultTimeout(15_000);
  const errors:string[]=[];
  page.on('pageerror',error=>errors.push(error.message));
  const consoleErrors:{text:string;beforeLogin:boolean}[]=[];
  let authenticated=false;
  let bootstrap401=false;
  const httpErrors:string[]=[];
  page.on('console',message=>{
    if(message.type()==='error')consoleErrors.push({text:message.text(),beforeLogin:!authenticated});
  });
  page.on('response',response=>{
    const path=new URL(response.url()).pathname,status=response.status();
    if(status<400)return;
    if(!authenticated&&status===401&&path==='/api/v1/auth/session'){bootstrap401=true;return;}
    if(status===408&&path.endsWith('/monthly-assembly')&&response.request().method()==='POST')return;
    httpErrors.push(`${status} ${response.request().method()} ${path}`);
  });
  await page.goto('/login');
  await page.getByLabel('Email',{exact:true}).fill(f.chiefEmail);
  await page.getByLabel('Пароль',{exact:true}).fill(password!);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).not.toHaveURL(/\/login$/);
  authenticated=true;
  const books:{id:string;name:string;sheet:string;month:number}[]=[];
  async function chooseDate(label:string,value:string){
    const trigger=page.getByRole('button',{name:label,exact:true});
    const original=await trigger.getAttribute('data-value');
    await trigger.click();
    const picker=page.getByRole('dialog',{name:label,exact:true});
    await picker.getByPlaceholder('ДД.ММ.ГГГГ').fill(value.split('-').reverse().join('.'));
    if(label==='Не раньше даты'){
      await page.screenshot({path:info.outputPath(`mixed-date-${width}.png`),animations:'disabled'});
      await page.keyboard.press('Escape');
      await expect(picker).toHaveCount(0);
      await expect(trigger).toHaveAttribute('data-value',original!);
      await expect(trigger).toBeFocused();
      await expect(page.getByRole('region',{name:'Решение инженера по строке',exact:true})).toBeVisible();
      await trigger.click();
      await picker.getByPlaceholder('ДД.ММ.ГГГГ').fill(value.split('-').reverse().join('.'));
    }
    await picker.getByRole('button',{name:'Применить',exact:true}).click();
    await expect(trigger).toHaveAttribute('data-value',value);
  }
  for(const source of f.sources)await test.step(`Upload and confirm exact source ${source.month}`,async()=>{
    await page.goto('/planning?mode=workbooks');
    await page.getByRole('link',{name:'Загрузить график',exact:true}).click();
    const upload=page.getByRole('form',{name:'Загрузить график'});
    await upload.getByLabel('Исходный XLSX').setInputFiles(source.path);
    await upload.getByLabel('Использовать документ как').selectOption('maintenance_schedule');
    await upload.getByRole('button',{name:'Перейти к проверке',exact:true}).click();
    await expect(page).toHaveURL(/\/planning\/upload\?.*version=1/);
    const id=new URL(page.url()).searchParams.get('book')!;
    const editor=page.getByRole('region',{name:'Редактор Excel'});
    await editor.getByRole('tab',{name:source.sheet,exact:true}).click();
    await expect(editor.getByRole('tab',{name:source.sheet,exact:true})).toHaveAttribute('aria-selected','true');
    await editor.getByTitle('Подготовить ППР',{exact:true}).click();
    const prep=page.getByRole('dialog',{name:'Подготовить ППР',exact:true});
    await prep.getByRole('button',{name:'Сопоставить столбцы вручную',exact:true}).click();
    for(const [label,value] of [['Строка заголовков','1'],['Столбец с названием работы','B'],
      ['Первая строка данных','3'],['Первый столбец календаря','F'],['Последний столбец календаря','G'],
      ['Строка с номерами дней или месяцев','2']])await prep.getByLabel(label,{exact:true}).fill(value);
    await prep.getByLabel('Период графика',{exact:true}).selectOption('days');
    await prep.getByText('Дополнительные столбцы исходника',{exact:true}).click();
    await prep.getByLabel('Норма',{exact:true}).fill('E');
    await prep.getByRole('button',{name:'Проверить сопоставление',exact:true}).click();
    await expect(prep.getByText(/Сопоставление проверено/)).toBeVisible();
    await prep.getByRole('button',{name:'Связи строк',exact:true}).click();
    await prep.getByRole('button',{name:'Дата проверки редакции',exact:true}).click();
    const picker=page.getByRole('dialog',{name:'Дата проверки редакции',exact:true});
    await picker.getByLabel('Дата',{exact:true}).fill(`10.${String(source.month).padStart(2,'0')}.${year}`);
    await picker.getByRole('button',{name:'Применить',exact:true}).click();
    await prep.getByLabel('Поиск редакции').fill('TEST-MIXED-DAILY');
    await prep.getByRole('button',{name:'Найти редакции',exact:true}).click();
    await prep.getByLabel('Привязка для выбранных строк').selectOption(f.bindingId);
    await prep.getByRole('checkbox',{name:/B3 · TEST ONLY daily maintenance/}).check();
    await prep.getByLabel('Основание сопоставления').fill('TEST ONLY explicit source and approved edition');
    await prep.getByRole('button',{name:'Проверить связи',exact:true}).click();
    await prep.getByRole('button',{name:'Подтвердить связи без публикации',exact:true}).click();
    await expect(prep.getByText('Сохранено связей: 1',{exact:true})).toBeVisible();
    if(source.month===1)await prep.screenshot({path:info.outputPath(`mixed-source-${width}.png`)});
    books.push({id,name:source.name,sheet:source.sheet,month:source.month});
  });
  await test.step('Import and confirm catalog from the saved January V1 using UI',async()=>{
    await page.goto('/planning');
    await page.getByRole('button',{name:/^TEST ONLY mixed 01.xlsx/}).click();
    await page.getByRole('region',{name:'Редактор Excel'}).getByText('Ещё',{exact:true}).click();
    await page.getByRole('link',{name:'Проверить прежний формат графика',exact:true}).click();
    await page.getByRole('button',{name:'Перейти к подготовке ППР',exact:true}).click();
    await expect(page).toHaveURL(/catalog=.*stage=prepare/);
    expect(new URL(page.url()).searchParams.get('catalog')).toMatch(/^[a-f0-9-]{36}$/);
    await page.getByLabel('Поиск операций каталога',{exact:true}).fill('0190');
    await page.getByRole('button',{name:/SYNTHETIC OPERATION 0190/}).click();
    const d=page.getByRole('region',{name:'Решение инженера по строке',exact:true});
    await d.getByLabel('Смысл отметок',{exact:true}).selectOption('ALLOWED_WINDOW');
    await d.getByLabel('Год исходного января',{exact:true}).fill(String(year));
    await d.getByLabel('События внутри отметки',{exact:true}).selectOption('one_per_mark');
    await d.getByLabel('Пояснение смысла отметок',{exact:true}).fill('TEST ONLY confirmed synthetic dates');
    await d.getByLabel('Подтверждённая периодичность',{exact:true}).selectOption('dates');
    await d.getByLabel('Задать календарное правило для других месяцев',{exact:true}).check();
    await chooseDate('Не раньше даты',`${year}-01-31`);
    await d.getByRole('combobox',{name:'Выходные',exact:true}).selectOption('none');
    for(const day of [`${year}-01-31`,`${year}-02-01`]){
      await chooseDate('Даты обслуживания: новая дата',day);
      await d.getByRole('button',{name:'Добавить дату',exact:true}).first().click();
    }
    await d.getByLabel('Допуск выполнения заранее, дней',{exact:true}).fill('1');
    await d.getByRole('button',{name:'Далее: оборудование и часы →',exact:true}).click();
    await d.getByRole('button',{name:'Выбрать оборудование',exact:true}).click();
    await d.getByLabel('Поиск оборудования для привязки',{exact:true}).fill(f.catalogAssetCode);
    await d.getByRole('button',{name:`${f.catalogAssetCode} · ${f.catalogAssetName}`,exact:true}).click();
    await d.getByLabel('Норма времени',{exact:true}).fill('1');
    await d.getByLabel('Единица нормы',{exact:true}).selectOption('person_hour');
    await d.getByLabel('База нормы',{exact:true}).selectOption('per_asset');
    await d.getByLabel('Человек в бригаде',{exact:true}).fill('1');
    await d.getByLabel('Источник и методика нормы',{exact:true}).fill('TEST ONLY approved synthetic one person-hour');
    await d.getByRole('button',{name:'Далее: условия выполнения →',exact:true}).click();
    await d.getByLabel('Можно разделять работу на сегменты',{exact:true}).selectOption('false');
    await d.getByLabel('Правила и ограничения выполнения',{exact:true}).fill('TEST ONLY within confirmed date windows');
    await d.getByLabel('Требования к допускам проверены инженером',{exact:true}).check();
    await d.getByLabel('Основание требований к допускам',{exact:true}).fill('TEST ONLY no extra qualification required');
    await d.getByRole('button',{name:'Далее: проверить и подтвердить →',exact:true}).click();
    await d.getByLabel('Причина новой версии',{exact:true}).fill('TEST ONLY reviewed exact January source');
    await d.getByRole('button',{name:'Подтвердить решение строки',exact:true}).click();
    await expect(d.getByText(/Подготовлено для планировщика/)).toBeVisible();
  });
  const refs:{draft_id:string;revision:number}[]=[];
  let annual:string;
  async function savePeriod(month:number|null){
    const mm=month===null?'01':String(month).padStart(2,'0');
    const end=month===null?`${year}-12-31`:`${year}-${mm}-${new Date(year,month,0).getDate()}`;
    const withCatalog=month===null||month<=2;
    await page.goto('/planning');
    await page.getByText('Дополнительно',{exact:true}).click();
    await page.getByRole('link',{name:'Состав работ по регламентам',exact:true}).click();
    const ledger=page.getByRole('region',{name:'Обязательные работы из регламентов и Excel',exact:true});
    await chooseDate('Начало периода обязательств',`${year}-${mm}-01`);
    await chooseDate('Конец периода обязательств',end);
    if(withCatalog){
      await ledger.getByRole('checkbox',{name:'Добавить подготовленные строки Excel',exact:true}).check();
      await ledger.getByLabel('Выбор Excel для общего состава',{exact:true})
        .getByRole('button',{name:books[0].name,exact:true}).click();
      await ledger.getByLabel('Даты из Excel',{exact:true}).selectOption('confirmed_rule');
      await ledger.getByRole('combobox',{name:'Отбор каталожных работ',exact:true}).selectOption('source');
      await ledger.getByLabel('Поиск подготовленных строк для состава',{exact:true}).fill('0190');
      await ledger.getByRole('checkbox',{name:/0190/}).check();
    }
    await ledger.getByRole('button',{name:'Рассчитать план обслуживания',exact:true}).click();
    const marks=month===null?books:books.filter(book=>book.month===month);
    const form=page.getByRole('region',{name:'Сохранение общего состава',exact:true});
    for(const book of marks){
      const m=String(book.month).padStart(2,'0');
      await ledger.getByLabel('Месяц исходной даты',{exact:true}).selectOption(`${year}-${m}`);
      const day=new Intl.DateTimeFormat('ru-RU',{day:'2-digit',month:'short',year:'numeric',timeZone:'UTC'})
        .format(new Date(`${year}-${m}-10T12:00:00Z`));
      const card=ledger.getByRole('article').filter({hasText:'TEST-MIXED-DAILY'})
        .filter({hasText:`Выполнение № 2 за ${day}`});
      await expect(card).toHaveCount(1);
      await card.getByRole('button',{name:'Сопоставить отметку Excel',exact:true}).click();
      for(const address of (book.month===1?['F3','G3']:['F3'])){
        await form.getByLabel('Исходная книга',{exact:true}).selectOption(book.id);
        await form.getByLabel('Версия исходной книги',{exact:true}).selectOption('1');
        await form.getByLabel('Лист отметки',{exact:true}).selectOption(book.sheet);
        await form.getByLabel('Адрес отметки',{exact:true}).fill(address);
        await form.getByLabel('Основание связи с обязательством',{exact:true}).fill('TEST ONLY checked literal observation');
        await form.getByRole('button',{name:'Добавить для сравнения',exact:true}).click();
      }
    }
    await form.getByText('Условия расчёта: полезное время и доступ',{exact:true}).click();
    await form.getByLabel('Способ учёта ёмкости').selectOption('daily');
    await form.getByLabel('Полезная ёмкость сотрудника за 24 часа присутствия').fill('24');
    await form.getByLabel('Источник политики ёмкости').fill('TEST ONLY capacity');
    await form.getByLabel('Статус полезной ёмкости').selectOption('confirmed');
    await form.getByLabel('Режим доступа к объекту').selectOption('unrestricted');
    await form.getByLabel('Основание режима доступа').fill('TEST ONLY unrestricted synthetic site');
    await form.getByLabel('Статус доступа к объекту').selectOption('confirmed');
    await form.getByRole('button',{name:'Проверить общий черновик',exact:true}).click();
    await expect(form.getByRole('list',{name:'Проверенные отметки'}).getByRole('listitem'))
      .toHaveCount(month===null?13:month===1?2:1);
    const title=month===null?'TEST ONLY mixed year':`TEST ONLY mixed month ${mm}`;
    await form.getByLabel('Название общего плана',{exact:true}).fill(title);
    await form.getByLabel('Основание общего плана',{exact:true}).fill('TEST ONLY confirmed exact source scope');
    await form.getByRole('button',{name:'Сохранить общий план',exact:true}).click();
    await expect(page).toHaveURL(/portfolio_revision=1/);
    return new URL(page.url()).searchParams.get('portfolio')!;
  }
  await test.step('Save 732-root annual reference with 13 exact facts',async()=>{annual=await savePeriod(null);});
  const sizes=[63,57,62,60,62,60,62,62,60,62,60,62];
  for(let month=1;month<=12;month++)await test.step(`Solve and compare month ${month}`,async()=>{
    const id=await savePeriod(month);
    const saved=page.getByRole('region',{name:'Сохранённая версия плана',exact:true});
    await saved.getByRole('button',{name:'Даты и бригады',exact:true}).click();
    await saved.getByRole('button',{name:'Рассчитать два варианта',exact:true}).click();
    const balanced=saved.getByRole('region',{name:'Вариант с балансировкой',exact:true});
    await expect(balanced).toContainText(`покрытие ${sizes[month-1]}/${sizes[month-1]}`,{timeout:60_000});
    await balanced.getByRole('button',{name:'Посмотреть размещения',exact:true}).click();
    const placements=balanced.getByRole('list',{name:'Размещения варианта'});
    await expect(placements).toBeVisible();
    const source=balanced.getByText(`Исходное расписание Excel · ${month===1?2:1}`,{exact:true});
    for(let offset=0;offset<75;offset+=25){
      if(await source.count())break;
      const response=page.waitForResponse(r=>r.url().includes('/placements?')&&r.url().includes(`offset=${offset+25}`));
      await balanced.getByRole('button',{name:'Далее',exact:true}).click();
      await response;
      await expect(placements).toBeVisible();
    }
    await source.click();
    await expect(placements).toContainText(books[month-1].name);
    await expect(placements).toContainText('Календарь: не опубликовано из этого плана');
    if(month===1)await placements.screenshot({path:info.outputPath(`mixed-compare-${width}.png`)});
    await balanced.getByLabel('Причина применения варианта').fill('TEST ONLY accepted validated monthly option');
    await balanced.getByRole('button',{name:'Применить в новую версию',exact:true}).click();
    await expect(page).toHaveURL(/portfolio_revision=2/);
    refs.push({draft_id:id,revision:2});
  });
  // This subprocess only SELECTs the isolated database, never prepares UI results.
  writeFileSync(f.beforeAssembly,execFileSync(process.env.FIXRATE_MIXED_YEAR_PYTHON!,
    ['-B','-m','tests.fixtures.mixed_year_e2e',file!],{encoding:'utf8'}));
  await page.goto(`/planning?mode=requirements&portfolio=${annual!}&portfolio_revision=1`);
  await page.getByRole('button',{name:'Сверить месячные версии',exact:true}).click();
  const panel=page.getByRole('region',{name:'Годовая сверка',exact:true});
  const observations=panel.getByRole('region',{name:'Исходные отметки Excel',exact:true});
  for(let month=1;month<=12;month++){
    const mm=String(month).padStart(2,'0');
    await panel.getByRole('list',{name:'Доступные месячные версии'}).getByRole('button',
      {name:new RegExp(`TEST ONLY mixed month ${mm}.*версия 2`)}).click();
    if(month<=2){
      await panel.getByRole('button',{name:'Проверить выбранные версии',exact:true}).click();
      await expect(observations).toContainText(`${month} из 12 месяцев`);
      await expect(observations).toContainText('Полнота исходников не подтверждена');
      await expect(panel.getByText('В сохранённых версиях есть расхождения',{exact:true})).toBeVisible();
    }
  }
  await panel.getByRole('button',{name:'Проверить выбранные версии',exact:true}).click();
  await expect(panel.getByText('Сохранённые версии согласуются',{exact:true})).toBeVisible();
  await expect(panel).toContainText('732');
  await expect(observations).toContainText('12 из 12 месяцев');
  await observations.screenshot({path:info.outputPath(`source-observations-${width}.png`)});
  await panel.getByLabel('Название годового черновика').fill('TEST ONLY UI mixed annual assembly');
  await panel.getByLabel('Основание сборки').fill('TEST ONLY exact twelve monthly revisions');
  const attempts:unknown[]=[];
  await page.route('**/portfolio-plans/*/monthly-assembly',async route=>{
    attempts.push(route.request().postDataJSON());
    const saved=await route.fetch();
    expect(saved.status()).toBe(attempts.length===1?201:200);
    await route.fulfill(attempts.length===1?{status:408,json:{detail:'TEST ONLY lost reply after commit'}}:{response:saved});
  });
  const action=panel.getByRole('button',{name:'Сохранить годовой черновик',exact:true});
  await action.click();
  await expect(panel.getByRole('alert')).toContainText('lost reply');
  await action.click();
  const link=panel.getByRole('link',{name:'Открыть сохранённый годовой черновик',exact:true});
  await expect(link).toBeVisible();
  expect(attempts).toHaveLength(2);
  expect(attempts[0]).toEqual(attempts[1]);
  expect(attempts[0]).toMatchObject({annual_revision:1,months:refs});
  await link.click();
  const result=page.getByRole('region',{name:'Сохранённая версия плана',exact:true});
  await expect(result).toContainText('Выпуск собранного черновика недоступен');
  await page.reload();
  await expect(result).toContainText('TEST ONLY UI mixed annual assembly');
  await page.getByText('Исходные отметки Excel · версия 1',{exact:true}).click();
  await expect(page.getByRole('list',{name:'Проверенные отметки'}).getByRole('listitem')).toHaveCount(13);
  await result.getByText('Источники годовой сборки',{exact:true}).click();
  for(let month=1;month<=12;month++)
    await expect(result.getByRole('link',{name:new RegExp(`TEST ONLY mixed month ${String(month).padStart(2,'0')}.*версия 2`)}))
      .toHaveAttribute('href',/portfolio_revision=2/);
  await result.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath(`mixed-assembly-${width}.png`),animations:'disabled'});
  await page.goBack();
  await expect(panel.getByText('Сохранённые версии согласуются',{exact:true})).toBeVisible();
  await page.goForward();
  await expect(result).toContainText('TEST ONLY UI mixed annual assembly');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  expect(errors).toEqual([]);
  expect(httpErrors).toEqual([]);
  expect(consoleErrors.filter(error=>{
    // HTTP diagnostics are also checked by URL/status above. Keep every other
    // console.error, including application errors before authentication.
    if(error.beforeLogin&&bootstrap401&&
      /^Failed to load resource: the server responded with a status of 401(?:\s|$)/.test(error.text))return false;
    return !/^Failed to load resource: the server responded with a status of 408(?:\s|$)/.test(error.text);
  })).toEqual([]);
});
