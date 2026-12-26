import {expect, test} from '@playwright/test';

for (const width of [1440,390]) {
  test(`catalog composition by source date (${width}px)`, async ({page}) => {
    const raw=process.env.FIXRATE_MONTHLY_CHECK_FIXTURE, password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!raw||!password||!process.env.FIXRATE_TEST_SOURCE_MONTHS,'Требуется verify_web.py --catalog-source-months');
    const {catalog,chiefEmail,year}=JSON.parse(raw!);
    await page.setViewportSize({width,height:900});
    const errors:string[]=[];
    page.on('pageerror',error=>errors.push(error.message));
    await page.goto('/login');
    await page.getByLabel('Email',{exact:true}).fill(chiefEmail);
    await page.getByLabel('Пароль',{exact:true}).fill(password!);
    await page.getByRole('button',{name:'Войти',exact:true}).click();
    await expect(page).not.toHaveURL(/\/login$/);

    await page.goto(`/planning?mode=catalog&catalog=${catalog}&stage=plan`);
    await page.getByRole('button',{name:'Подготовить новый черновик'}).click();
    const form=page.getByRole('region',{name:'Подготовка черновика плана'});
    for (const [label,value] of [['Начало горизонта',`01.01.${year}`],['Конец горизонта',`31.01.${year}`]]) {
      await form.getByRole('button',{name:label,exact:true}).click();
      const picker=page.getByRole('dialog',{name:label,exact:true});
      await picker.getByPlaceholder('ДД.ММ.ГГГГ').fill(value);
      await picker.getByRole('button',{name:'Применить',exact:true}).click();
    }
    await form.getByLabel('Основание дат').selectOption('confirmed_rule');
    await form.getByLabel('Поиск подготовленных операций').fill('0190');
    await form.getByRole('checkbox',{name:/0190/}).check();
    const preview=form.getByRole('button',{name:'Предпросмотр работ',exact:true});
    const result=form.getByLabel('Предпросмотр работ',{exact:true});
    await preview.click();
    await expect(result).toContainText('2 корневых работ');

    const axis=form.getByLabel('Отбор каталожных работ');
    await axis.selectOption('source',{timeout:10_000});
    await expect(result).toHaveCount(0);
    const response=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/draft-plans/preview'));
    await preview.click();
    await expect(result).toContainText('1 корневых работ');
    const body=await (await response).json();
    expect(body.items).toMatchObject([{source_date:`${year}-01-31`,earliest_date:`${year}-01-30`,
      latest_date:`${year}-01-31`}]);
    await axis.scrollIntoViewIfNeeded();
    await page.screenshot({path:test.info().outputPath(`source-month-${width}.png`)});

    await page.goto(`/planning?mode=requirements&requirements_catalog=${catalog}&requirements_start=${year}-02-01&requirements_end=${year}-02-15`);
    const ledger=page.getByRole('region',{name:'Обязательные работы из регламентов и Excel'});
    await ledger.getByRole('checkbox',{name:'Действующие регламенты объекта'}).uncheck();
    await ledger.getByLabel('Поиск подготовленных строк для состава').fill('0190');
    await ledger.getByRole('checkbox',{name:/0190/}).check();
    await ledger.getByLabel('Отбор каталожных работ').selectOption('source');
    const month=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/planning-requirements/preview'));
    await ledger.getByRole('button',{name:'Рассчитать план обслуживания'}).click();
    const feb=await (await month).json();
    expect(feb.summary.total).toBe(1);
    expect(feb.items).toMatchObject([{source_date:`${year}-02-01`,earliest_date:`${year}-01-31`,
      due_date:`${year}-02-01`}]);
    await expect(ledger.getByRole('list',{name:'Работы общего состава'}).getByRole('listitem')).toHaveCount(1);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    expect(errors).toEqual([]);
  });
}
