import { mkdir, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { expect, test } from '@playwright/test';

const screens = [
  { role: 'director', account: 'executive', pages: [
    { path: '/director', heading: 'Обзор объекта' },
    { path: '/statistics', heading: 'Статистика объекта' },
    { path: '/procurement', heading: 'Закупки' },
  ] },
  { role: 'chief_engineer', account: 'chief_engineer', pages: [
    { path: '/chief-engineer', heading: 'С чего начнём рабочий день?' },
    { path: '/planning/upload', heading: 'Загрузить график' },
    { path: '/calendar', heading: 'Календарь ППР' },
    { path: '/equipment', heading: 'Оборудование' },
    { path: '/quality', heading: 'Приёмка работ' },
  ] },
  { role: 'engineer', account: 'engineer', pages: [
    { path: '/engineer', heading: /^(Рабочий день инженера|С чего начнём рабочий день\?)$/ },
  ] },
  { role: 'dispatcher', account: 'dispatcher', pages: [
    { path: '/dispatcher', heading: 'Рабочий день диспетчера' },
  ] },
  { role: 'admin', account: 'admin', pages: [
    { path: '/admin', heading: 'Рабочее пространство' },
    { path: '/settings/workforce', heading: 'Команда и смены' },
  ] },
  { role: 'executor', account: '1', pages: [
    { path: '/executor', heading: /^(Мой день|С чего начнём рабочий день\?)$/ },
    { path: '/executor/tasks', heading: 'Мои задания' },
  ] },
];

// Desktop zoom is represented by the effective CSS viewport, not the browser zoom UI.
const desktopSizes = [[1280, 720], [1366, 768], [1440, 900], [1920, 1080], [2560, 1440]] as const;
const mobileSizes = [[320, 720], [390, 844], [430, 932]] as const;
const viewports = [
  ...desktopSizes.flatMap(([width, height]) => [100, 125, 150].map(scale => ({ width, height, scale, mobile: false }))),
  ...mobileSizes.map(([width, height]) => ({ width, height, scale: 100, mobile: true })),
];

const reviewFrames = new Set([
  '/director:desktop-2560x1440-100', '/statistics:desktop-1280x720-150',
  '/chief-engineer:desktop-1920x1080-125', '/planning/upload:mobile-320x720-100',
  '/calendar:desktop-1440x900-100', '/equipment:mobile-430x932-100',
  '/admin:desktop-1366x768-125', '/executor/tasks:mobile-390x844-100',
]);

const workdayContent = {
  director: {labels:['Планы закупок','ТО по графику','Просрочено ТО'], starters:['Ближайшие закупки','Сводка по объекту','Риски по срокам']},
  chief_engineer: {labels:['Просрочено ТО','Единиц с просрочкой','Без исполнителя'], starters:['Разобрать просрочки','Проверить загрузку','Проверить график ТО']},
  engineer: {labels:['В работе','К приёмке','На доработке'], starters:['Отчёты к приёмке','Работы на доработке','Найти инструкцию']},
  dispatcher: {labels:['Без исполнителя','Просрочено ТО','Назначено'], starters:['Работы без исполнителя','Назначения на сегодня','Проверить смены']},
  admin: {labels:['Заявки на доступ','Активные сотрудники'], starters:['Проверить доступы','Найти сотрудника','Найти оборудование']},
  executor: {labels:['Сегодня','Просрочено','На доработке'], starters:['Мои задания','Инструкция по ТО','Мои доработки']},
};

const roleNavigation = {
  director: {primary:['/director','/procurement','/statistics','/calendar'], more:['/tasks','/equipment','/comparisons']},
  chief_engineer: {primary:['/chief-engineer','/planning','/tasks','/quality'], more:['/equipment','/settings/workforce','/reports']},
  engineer: {primary:['/engineer','/tasks','/quality','/calendar'], more:['/planning','/equipment','/reports']},
  dispatcher: {primary:['/dispatcher','/tasks','/calendar'], more:['/settings/workforce']},
  admin: {primary:['/admin','/equipment','/settings/workforce'], more:['/settings/equipment','/planning']},
  executor: {primary:['/executor','/executor/tasks','/calendar'], more:['/executor/reports','/my-shifts']},
};

for (const {device, width, height} of [{device:'desktop',width:1440,height:900},{device:'mobile',width:390,height:844}]) {
  test(`UX workday roles: consistent metrics, role prompts and conversation history · ${device}`, async ({browser,baseURL}, info) => {
    const password=process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!baseURL||!password||process.env.FIXRATE_UX_VISUAL!=='1','Requires the isolated UX review build and database');
    test.setTimeout(100_000);
    const output=process.env.FIXRATE_WORKDAY_CAPTURE_DIR;
    if (output) await mkdir(output,{recursive:true});
    const measurements: {role:string;readyMs:number;scrollPx:number}[]=[];
    const styleByTone=new Map<string,string>();
    const layouts=new Set<string>();
    for (const {role,account,pages:[home]} of screens) {
      const content=workdayContent[role as keyof typeof workdayContent];
      const context=await browser.newContext({baseURL,viewport:{width,height},hasTouch:device==='mobile',reducedMotion:'reduce'});
      try {
        expect((await context.request.post('/api/v1/auth/login',{data:{email:`fixrate-demo-${account}@example.test`,password}})).ok()).toBe(true);
        const page=await context.newPage();
        const start=performance.now();
        await page.goto(home.path);
        const metrics=page.getByRole('group',{name:role==='executor'&&device==='mobile'?'Мои задания':role==='executor'?'Задания на день':'Показатели рабочего дня'});
        const prompts=page.getByRole('group',{name:'Подсказки для вашей роли'});
        await expect(prompts.getByRole('button')).toHaveText(content.starters);
        await expect(page.getByText('Чтобы отправить сообщение, выберите доступную модель.',{exact:true})).toHaveCount(0);
        for (const label of content.labels) await expect(metrics.getByText(label,{exact:true})).toBeVisible();
        const readyMs=Math.round(performance.now()-start);
        await page.evaluate(()=>document.fonts.ready.then(()=>null));
        for (const metric of await metrics.locator(':scope > a, :scope > p').evaluateAll(elements=>elements.map(element=>{
          const style=getComputedStyle(element), number=getComputedStyle(element.querySelector('strong')!);
          return {tone:element.getAttribute('data-tone')??'neutral',color:number.color,border:style.borderTopWidth,background:style.backgroundColor,
            layout:[style.fontFamily,style.fontSize,style.fontWeight,style.color,style.minHeight,number.fontSize,number.fontWeight].join('|')};
        }))) {
          layouts.add(metric.layout);
          expect(metric.border).toBe('0px');
          expect(metric.background).toBe('rgba(0, 0, 0, 0)');
          expect(styleByTone.get(metric.tone)??metric.color).toBe(metric.color);
          styleByTone.set(metric.tone,metric.color);
        }
        expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
        if (output) await page.screenshot({path:resolve(output,`home--${role}--${device}.png`),animations:'disabled'});
        const expected = roleNavigation[role as keyof typeof roleNavigation];
        const nav = page.getByRole('navigation',{name:device==='mobile'?'Быстрые разделы':'Основная навигация'});
        await expect(nav.locator('a[aria-current="page"]')).toHaveAttribute('href',home.path);
        expect(await nav.getByRole('link').evaluateAll(links=>links.map(link=>link.getAttribute('href')))).toEqual([...expected.primary,'/more']);
        await nav.getByRole('link',{name:'Ещё',exact:true}).click();
        const more = page.getByRole('navigation',{name:'Разделы FixRate'});
        await expect(more).toBeVisible();
        await expect(nav.locator('a[aria-current="page"]')).toHaveAttribute('href','/more');
        expect((await more.getByRole('link').evaluateAll(links=>links.map(link=>link.getAttribute('href')!))).sort()).toEqual([...expected.more,'/assistant','/profile'].sort());
        if (output) await page.screenshot({path:resolve(output,`more--${role}--${device}.png`),animations:'disabled'});
        await page.goBack();
        await expect(nav.locator('a[aria-current="page"]')).toHaveAttribute('href',home.path);
        if (role==='director') {
          const plans=await context.request.get('/api/v1/maintenance/workbooks/schedules?offset=0&q=&kind=procurement_plan');
          expect(plans.ok()).toBe(true);
          await expect(metrics.getByRole('link',{name:`${(await plans.json()).total} Планы закупок`})).toHaveAttribute('href','/procurement');
        }
        if (role==='executor') {
          await expect(metrics.getByRole('link',{name:/^\d+ Просрочено$/})).toHaveAttribute('href','/executor/tasks?queue=overdue');
        }
        const y=await page.evaluate(()=>scrollY);
        await page.mouse.move(width/2,height/2);
        await page.mouse.wheel(0,340);
        await page.waitForFunction(initial=>scrollY!==initial||document.documentElement.scrollHeight<=innerHeight,y);
        measurements.push({role,readyMs,scrollPx:await page.evaluate(initial=>scrollY-initial,y)});
        await page.getByRole('link',{name:'Диалоги',exact:true}).click();
        const history=device==='mobile'?page.getByRole('dialog',{name:'История диалогов'}):page.getByRole('complementary',{name:'История диалогов'});
        await expect(history.getByRole('heading',{name:'История чатов'})).toBeVisible();
        if (device==='mobile') await page.keyboard.press('Escape');
        await page.goBack();
        await expect(prompts.getByRole('button')).toHaveText(content.starters);
        if (device==='mobile') {
          await page.setViewportSize({width:320,height:720});
          expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
          if (role==='executor') {
            const header=page.getByRole('banner');
            const profile=header.getByRole('link',{name:'Учётная запись'});
            const assistant=header.getByRole('link',{name:'ИИ-помощник'});
            await expect(assistant).toBeInViewport({ratio:1});
            await profile.tap();
            await expect(page.getByRole('heading',{name:'Мой профиль'})).toBeVisible();
            await expect(profile).toHaveAttribute('aria-current','page');
            await page.goBack();
            await assistant.tap();
            await expect(page).toHaveURL(/\/assistant$/);
            await expect(assistant).toHaveAttribute('aria-current','page');
            await expect(profile).toBeInViewport({ratio:1});
            await expect(header.getByRole('link',{name:'Ещё'})).toBeInViewport({ratio:1});
            expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
            await page.goBack();
            await expect(prompts.getByRole('button')).toHaveText(content.starters);
          }
        }
      } finally { await context.close(); }
    }
    expect(layouts.size).toBe(1);
    expect(new Set(styleByTone.values()).size).toBe(3);
    await mkdir(info.outputDir,{recursive:true});
    await writeFile(info.outputPath('workday.json'),JSON.stringify(measurements,null,2));
  });
}

test('UX review: tasks outage leaves the administrator workspace available', async ({ page, baseURL }) => {
  const password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!baseURL||!password||process.env.FIXRATE_UX_VISUAL!=='1','Requires the isolated UX review build and database');
  const session=await page.request.post('/api/v1/auth/login',{data:{email:'fixrate-demo-admin@example.test',password}});
  expect(session.ok()).toBe(true);
  let taskRequests=0;
  await page.route('**/api/v1/maintenance/ui/tasks*',route=>{
    taskRequests++;
    return route.fulfill({status:503,json:{detail:'График заданий временно недоступен'}});
  });
  await page.goto('/admin');
  await expect(page.getByRole('heading',{name:'Рабочее пространство',exact:true})).toBeVisible();
  await expect(page.getByRole('link',{name:/Подготовить оборудование/})).toBeVisible();
  await expect(page.getByRole('button',{name:'Проверить доступы',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'Разобрать просрочки',exact:true})).toHaveCount(0);
  expect(taskRequests).toBe(0);
});

test('UX review: equipment is visible before expanding mobile filters', async ({ browser, baseURL }) => {
  const password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!baseURL||!password||process.env.FIXRATE_UX_VISUAL!=='1','Requires the isolated UX review build and database');
  const context=await browser.newContext({baseURL,viewport:{width:430,height:932},isMobile:true,hasTouch:true});
  try {
    const page=await context.newPage();
    const session=await page.request.post('/api/v1/auth/login',{data:{email:'fixrate-demo-chief_engineer@example.test',password}});
    expect(session.ok()).toBe(true);
    await page.goto('/equipment');
    const equipment=page.getByRole('table').locator('tbody a').first();
    const filters=page.getByText('Здание и системы · Все системы',{exact:true});
    await expect(filters).toBeVisible();
    await expect(equipment).toBeInViewport({ratio:1});
    const box=await equipment.boundingBox();
    const navigation=await page.getByRole('navigation',{name:'Быстрые разделы'}).boundingBox();
    expect(box!.y+box!.height).toBeLessThan(navigation!.y);
    await filters.click();
    await expect(page.getByRole('combobox',{name:'Здание'})).toBeVisible();
    await page.getByRole('tab',{name:/Без группы/}).click();
    await expect(page.getByRole('tab',{name:/Без группы/})).toHaveAttribute('aria-selected','true');
    await page.reload();
    await expect(page.getByText('Здание и системы · Без группы',{exact:true})).toBeVisible();
  } finally {
    await context.close();
  }
});

test('UX review: signing in again restores the selected section and query', async ({ page, baseURL }) => {
  const password=process.env.FIXRATE_TEST_PASSWORD;
  test.skip(!baseURL||!password||process.env.FIXRATE_UX_VISUAL!=='1','Requires the isolated UX review build and database');
  const email='fixrate-demo-chief_engineer@example.test';
  const login=await page.request.post('/api/v1/auth/login',{data:{email,password}});
  expect(login.ok()).toBe(true);
  const url='/calendar?section=resources&date=2026-12-07';
  await page.goto(url);
  await expect(page.getByRole('heading',{name:'Ресурсы',exact:true})).toBeVisible();
  const session='**/api/v1/auth/session';
  await page.route(session,route=>route.fulfill({status:401,json:{detail:'Сессия завершилась'}}));
  await page.reload();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByText('Введите рабочую почту и пароль, чтобы вернуться в выбранный раздел.')).toBeVisible();
  await page.unroute(session);
  await page.context().clearCookies();
  await page.getByLabel('Email',{exact:true}).fill(email);
  await page.getByLabel('Пароль',{exact:true}).fill(password!);
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await expect(page).toHaveURL(new URL(url,baseURL).href);
  await expect(page.getByRole('heading',{name:'Ресурсы',exact:true})).toBeVisible();
});

for (const persona of screens) {
  test(`UX visual matrix: ${persona.role}`, async ({ browser, baseURL }, info) => {
    test.skip(process.env.FIXRATE_UX_VISUAL !== '1', 'Set FIXRATE_UX_VISUAL=1 and run scripts/verify_web.py');
    test.setTimeout(150_000);
    const password = process.env.FIXRATE_TEST_PASSWORD;
    expect(Boolean(baseURL && new URL(baseURL).hostname === '127.0.0.1' && password?.startsWith('Web-Verification-')),
      'Use the isolated scripts/verify_web.py runner with its generated demo credentials').toBe(true);

    const observations = [];
    for (const mobile of [false, true]) {
      const context = await browser.newContext({ baseURL, isMobile: mobile, hasTouch: mobile, reducedMotion: 'reduce' });
      try {
        const login = await context.request.post('/api/v1/auth/login', {
          data: { email: `fixrate-demo-${persona.account}@example.test`, password },
        });
        expect(login.ok(), `fixture login for ${persona.role}`).toBe(true);
        const page = await context.newPage();
        const errors: string[] = [];
        page.on('pageerror', error => errors.push(error.message));

        for (const dimensions of viewports.filter(entry => entry.mobile === mobile)) {
          const { width, height, scale } = dimensions;
          const cssViewport = { width: Math.floor(width * 100 / scale), height: Math.floor(height * 100 / scale) };
          const size = `${mobile ? 'mobile' : 'desktop'}-${width}x${height}-${scale}`;
          await page.setViewportSize(cssViewport);

          for (const { path, heading } of persona.pages) {
            const label = `${persona.role} at ${path} in ${size}`;
            await page.goto(path, { waitUntil: 'domcontentloaded' });
            const surface=path==='/planning/upload'?page:page.getByRole('main');
            await expect(surface.getByRole('heading', { name: heading, exact: true }).first(), label).toBeVisible();
            expect(new URL(page.url()).pathname, label).toBe(path);
            await expect(page.locator('[data-workspace-loading]:visible')).toHaveCount(0);
            await page.evaluate(() => document.fonts.ready);

            const viewport = await page.evaluate(() => ({
              documentWidth: document.documentElement.clientWidth,
              scrollWidth: document.documentElement.scrollWidth,
            }));
            let screenshot: string | undefined;
            if (reviewFrames.has(`${path}:${size}`)) {
              screenshot = `${path.slice(1).replaceAll('/', '-')}-${size}.png`;
              await page.screenshot({ path: info.outputPath(screenshot), animations: 'disabled' });
            }
            observations.push({ path, physicalViewport: { width, height }, scale, mobile, cssViewport, ...viewport, screenshot });
            expect.soft(viewport.scrollWidth, `${label} has horizontal document overflow`).toBeLessThanOrEqual(viewport.documentWidth + 1);
            expect.soft(errors.splice(0), `${label} raised browser errors`).toEqual([]);
          }
        }
      } finally {
        await context.close();
      }
    }

    await writeFile(info.outputPath('viewport.json'), JSON.stringify({ role: persona.role, observations }, null, 2));
  });
}
