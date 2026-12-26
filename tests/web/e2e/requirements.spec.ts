import {test,expect} from '@playwright/test';

for(const width of [1440,390,320])test.describe(`Requirements at ${width}px`,()=>{
  test.use({isMobile:width<640,hasTouch:width<640});
  test(`real common requirements, retained inputs and bounded rows at ${width}px`,async({page,context},info)=>{
    const fixture=process.env.FIXRATE_COMMON_PLANNING_FIXTURE, password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!fixture||!password,'Requires verify_web.py --common-planning');
    const scenario=JSON.parse(fixture!);
    expect(process.env.FIXRATE_BASE_URL).toBe(scenario.baseUrl);
    expect(scenario.baseUrl).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/);
    const writes:string[]=[],errors:string[]=[];page.on('pageerror',error=>errors.push(error.message));
    page.on('request',request=>{const url=new URL(request.url());if(url.pathname.startsWith('/api/v1/maintenance/')&&!['GET','HEAD'].includes(request.method())&&url.pathname!=='/api/v1/maintenance/planning-requirements/preview')writes.push(url.pathname);});
    const login=await context.request.post('/api/v1/auth/login',{data:{email:scenario.chiefEmail,password}});expect(login.ok()).toBe(true);
    const auth=await login.json();
    try{
      await page.setViewportSize({width,height:900});
      const path=`/planning?mode=requirements&requirements_catalog=${scenario.catalog}&requirements_start=${scenario.year}-01-01&requirements_end=${scenario.year}-12-31`;
      await page.goto(path);
      const panel=page.getByRole('region',{name:'Обязательные работы из регламентов и Excel'});
      await expect(panel.getByRole('heading',{name:'Что нужно обслужить в выбранном периоде'})).toBeVisible();
      await expect(page.getByRole('region',{name:'Состав обязательств',exact:true})).toHaveCount(0);
      await panel.getByLabel('Даты из Excel',{exact:true}).selectOption('source_january');
      await panel.getByRole('button',{name:'Выбрать все подготовленные строки Excel',exact:true}).click();
      await expect(panel).toContainText('Выбрано строк: 1');
      await panel.getByRole('button',{name:'Рассчитать план обслуживания',exact:true}).click();
      const result=page.getByRole('region',{name:'Состав обязательств',exact:true});
      await expect(result.getByRole('list',{name:'Работы общего состава'}).getByRole('listitem')).toHaveCount(2);
      await expect(result.getByText('Известная трудоёмкость',{exact:true}).locator('..')).toContainText('5 чел.-ч');
      await expect(result).toContainText('вне выбранного состава: 216');
      await expect(result.getByRole('region',{name:'Что нужно уточнить для расчёта'})).toHaveCount(0);
      const sourceMonth=result.getByRole('combobox',{name:'Месяц исходной даты'});
      await sourceMonth.selectOption(scenario.ruleDay.slice(0,7));
      await expect(result.getByRole('list',{name:'Работы общего состава'}).getByRole('listitem')).toHaveCount(1);
      await expect(result.getByText('Обязательных работ',{exact:true}).locator('..')).toContainText('2');
      await sourceMonth.selectOption('');
      await expect(result.getByRole('list',{name:'Работы общего состава'}).getByRole('listitem')).toHaveCount(2);
      const search=result.getByLabel('Поиск обязательных работ');
      await search.pressSequentially('TEST approved',{delay:15});
      await expect(result.getByRole('list',{name:'Работы общего состава'}).getByRole('listitem')).toHaveCount(1);
      await expect(search).toBeFocused();
      const card=result.getByRole('article');
      await card.getByText('Источник, сроки и объяснение',{exact:true}).click();
      await expect(card).toContainText('Действующий регламент · версия 1');
      await expect(card).toContainText(scenario.sourceRef);
      const sourceDate=new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'short',year:'numeric',timeZone:'UTC'})
        .format(new Date(scenario.ruleDay));
      await expect(card).toContainText(sourceDate);
      await search.fill('');
      await expect(result.getByRole('list',{name:'Работы общего состава'}).getByRole('listitem')).toHaveCount(2);
      if(width<=390){
        const status=result.getByRole('combobox',{name:'Статус работ'});
        await status.press('Enter');
        await expect(page.getByRole('listbox')).toBeVisible();
        await page.screenshot({path:info.outputPath(`requirements-status-${width}.png`),animations:'disabled'});
        await page.getByRole('listbox').getByRole('option',{name:'Задание уже создано: 0'}).click();
        await expect(result).toContainText('Работы в этом представлении не найдены');
        await expect(status).toBeFocused();
        await status.press('Enter');
        await page.getByRole('listbox').getByRole('option',{name:'Все работы',exact:true}).click();
      } else {
        const status=result.getByRole('button',{name:/Задание уже создано: 0/});
        await status.press('Enter');
        await expect(result).toContainText('Работы в этом представлении не найдены');
        await expect(status).toBeFocused();
        await expect(status).toHaveAttribute('aria-pressed','true');
        await result.getByRole('button',{name:'Все работы',exact:true}).press('Enter');
      }
      await expect(result.getByRole('list',{name:'Работы общего состава'}).getByRole('listitem')).toHaveCount(2);
      const views=page.getByRole('navigation',{name:'Навигация планирования'});
      await views.locator('summary').click();
      await views.getByRole('link',{name:'Подготовка из регламентов Excel',exact:true}).click();
      await expect(page.getByRole('button',{name:`${scenario.filename} · 217 операций`})).toBeVisible();
      if (await views.locator('details').getAttribute('open')===null) await views.locator('summary').click();
      await views.getByRole('link',{name:'Состав работ по регламентам',exact:true}).click();
      await expect(panel.getByLabel('Даты из Excel',{exact:true})).toHaveValue('source_january');
      await expect(panel).toContainText('Выбрано строк: 1');
      await expect(result.getByRole('list',{name:'Работы общего состава'}).getByRole('listitem')).toHaveCount(2);
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
      await result.scrollIntoViewIfNeeded();await page.screenshot({path:info.outputPath(`requirements-${width}.png`)});
      await page.reload();await expect(panel.getByRole('button',{name:scenario.filename,exact:true})).toBeVisible();
      expect(writes).toEqual([]);expect(errors).toEqual([]);
    }finally{await context.request.post('/api/v1/auth/logout',{data:{},headers:{'X-CSRF-Token':auth.csrfToken}});}
  });
});
