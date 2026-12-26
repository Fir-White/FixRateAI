import { test, expect } from '@playwright/test';
import { join } from 'node:path';

test('unified Excel flow from empty object through accepted work', async ({ page, browser }) => {
  test.skip(!process.env.FIXRATE_E2E_DEMO_BOOK || !process.env.FIXRATE_E2E_INDEPENDENT_BOOK || !process.env.FIXRATE_E2E_OUTPUT, 'Local verification files only');
  test.setTimeout(180000);
  const password = process.env.FIXRATE_TEST_PASSWORD!;
  const login = async (target: typeof page, email: string) => {
    await target.goto('/login');
    await target.getByLabel('Email', { exact: true }).fill(email);
    await target.getByLabel('Пароль', { exact: true }).fill(password);
    await target.getByRole('button', { name: 'Войти', exact: true }).click();
    await expect(target).not.toHaveURL(/\/login$/);
  };

  await login(page, 'school-0@example.test');
  await expect(page).toHaveURL(/\/chief-engineer/);
  await page.getByRole('link', { name: 'Загрузить документы объекта' }).click();
  await expect(page).toHaveURL(/\/documents$/);

  await page.getByLabel('Выбрать файлы Excel').setInputFiles(process.env.FIXRATE_E2E_DEMO_BOOK!);
  await page.getByRole('button', { name: 'Загрузить и проверить' }).click();
  const works = page.getByRole('region', { name: 'Работы из документа' });
  await works.waitFor({ timeout: 30000 });
  await expect(works.getByText(/Готово к планированию · 15/)).toBeVisible();
  await expect(works.getByText(/Не отмечены на выбранный месяц · 25/)).toBeVisible();
  await expect(works.getByText(/Строка 139/)).toBeVisible();
  await expect(works.getByText(/Строки 75, 114, 115/)).toBeVisible();
  await page.screenshot({ path: join(process.env.FIXRATE_E2E_OUTPUT!, 'unified-demo-works.png'), animations: 'disabled' });
  await page.getByRole('tab', {name:'История'}).click();
  await expect(page.getByText('Версии и проверки книги')).toBeVisible();
  await page.reload();
  await expect(page.getByText('Версии и проверки книги')).toBeVisible();

  await page.getByRole('tab', { name: 'Проверка' }).click();
  await expect(page.getByText(/Здесь собраны нерешённые вопросы/)).toBeVisible();
  await expect(page.getByRole('combobox')).toHaveValue('review');
  await page.getByRole('tab', { name: 'График' }).click();
  const board = page.getByRole('region', { name: 'План ТО' });
  await expect(board).toBeVisible({ timeout: 30000 });
  await expect(board).toContainText('Учебный объект');
  await expect(board).not.toContainText('Персонала достаточно');
  await expect(board).toContainText('Вне расчёта: 27');
  await board.getByRole('button', { name: 'Сформировать план ТО' }).click({ timeout: 30000 });
  for (const name of ['Согласовать план', 'Сформировать наряды', 'Выдать задания исполнителям']) {
    await board.getByRole('button', { name, exact: true }).click({ timeout: 30000 });
    await board.getByRole('button', { name: 'Подтвердить', exact: true }).click();
  }
  await expect(board.getByText(/Задания выданы исполнителям/)).toBeVisible({ timeout: 30000 });
  await expect(board).toContainText('Округление до целых минут');
  await page.screenshot({ path: join(process.env.FIXRATE_E2E_OUTPUT!, 'unified-demo-plan-assigned.png'), animations: 'disabled' });

  const analysisId = new URL(page.url()).searchParams.get('analysis')!;
  const plan = await (await page.request.get(`/api/v1/maintenance/document-analyses/${analysisId}/training-plan`)).json();
  expect(plan.state).toBe('released');
  expect(plan.jobs.length).toBeGreaterThan(100);
  expect(new Set(plan.jobs.map((job: { task_id: string }) => job.task_id)).size).toBe(plan.jobs.length);
  const [exportDownload] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', { name: 'Скачать Excel по дням', exact: true }).click(),
  ]);
  expect(exportDownload.suggestedFilename()).toBe(`plan-to-${plan.month}-v${plan.revision}.xlsx`);
  const first = plan.jobs[0];

  await page.goto('/planning');
  await expect(board.getByText(/Задания выданы исполнителям/)).toBeVisible();
  await page.reload();
  await expect(board.getByText(/Задания выданы исполнителям/)).toBeVisible();
  await page.getByRole('link',{name:'Все планы объекта'}).click();
  await expect(page.getByRole('heading', { name: 'Планирование' })).toBeVisible();
  await page.getByRole('link', { name: 'Открыть план ТО' }).first().click();
  await expect(page).toHaveURL(/mode=documents/);
  await expect(page.getByRole('region', { name: 'План ТО' }).getByText(/Задания выданы исполнителям/)).toBeVisible();
  await page.getByRole('link',{name:'Подготовить следующий месяц'}).click();
  const preview=page.waitForResponse(r=>r.url().endsWith('/planning-requirements/preview'));
  await page.getByRole('button',{name:'Рассчитать план обслуживания',exact:true}).click();
  const february=await preview;
  expect(february.ok()).toBeTruthy();
  expect(february.request().postDataJSON()).toMatchObject({starts_on:'2027-02-01',ends_on:'2027-02-28',include_regulations:true,catalog:null});

  const person = await browser.newPage({ baseURL: process.env.FIXRATE_BASE_URL, viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  try {
    await login(person, `school-${first.worker}@example.test`);
    await person.goto(`/executor/tasks/${first.task_id}`);
    await expect(person.getByText(new RegExp(first.order)).first()).toBeVisible({ timeout: 15000 });
    await person.getByRole('button', { name: 'Приступить к работе' }).first().click();
    await person.getByPlaceholder('Введите ответ').fill('Учебная проверка выполнена');
    await person.getByRole('navigation', { name: 'Выполнение задания' }).getByRole('button', { name: 'Отчёт', exact: true }).click();
    await person.getByLabel('Что выполнено и какие замечания остались').fill('Учебная проверка выполнена без замечаний');
    await person.getByRole('button', { name: 'Сдать работу', exact: true }).click();
    await person.getByRole('button', { name: 'Подтвердить сдачу' }).click();
    await expect(person.getByText('На проверке', { exact: true }).first()).toBeVisible({ timeout: 15000 });
  } finally {
    await person.close();
  }

  await page.goto('/chief-engineer');
  await page.getByRole('link', { name: /К приёмке/ }).first().click();
  await expect(page).toHaveURL(/\/quality/);
  await page.locator(`a[href="/quality/${first.task_id}"]`).first().click();
  await page.getByLabel(/Причина решения/).fill('Учебный отчёт проверен');
  await page.getByRole('button', { name: 'Принять работу', exact: true }).click();
  await page.getByRole('button', { name: 'Подтвердить приёмку', exact: true }).click();
  await expect.poll(async () => (await (await page.request.get(`/api/v1/maintenance/ui/tasks/${first.task_id}`)).json()).task.state).toBe('accepted');

  if (process.env.FIXRATE_E2E_ORIGINAL_BOOK) {
    await page.goto('/planning?mode=documents');
    await page.getByLabel('Выбрать файлы Excel').setInputFiles(process.env.FIXRATE_E2E_ORIGINAL_BOOK);
    await page.getByRole('button', { name: 'Загрузить и проверить' }).click();
    const original = page.getByRole('region', { name: 'Работы из документа' });
    await expect(original.getByText(/Готово к планированию · 12/)).toBeVisible({ timeout: 30000 });
    await expect(original.getByText(/Всего операций: 42 · Без длительности: 30/)).toBeVisible();
    await expect(original.getByText(/Не отмечены на выбранный месяц · 25/)).toBeVisible();
    await expect(original.getByText(/Требуется указать длительность · 3/)).toBeVisible();
    await expect(original.getByText(/Требуется уточнить периодичность · 2/)).toBeVisible();
    await expect(original.getByText(/Дни: 10–31 · Q117–AL117/)).toBeVisible();
    await expect(original.getByText(/Дни: 5–15 · L118–V118/)).toBeVisible();
    await expect(original.getByText(/Дни: 10–31 · Q128–AL128/)).toBeVisible();
    const summary=page.getByText('Сводная таблица операций',{exact:true});
    await summary.click();
    await page.getByRole('button',{name:'Уточнения (5)',exact:true}).click({timeout:10000});
    await expect(page.locator('details[open] table tbody tr:visible')).toHaveCount(5);
    await summary.click();
    await expect(original.getByText(/не указан год/).first()).toBeVisible();
    await page.getByRole('tab',{name:'График'}).click();
    await board.getByText(/Параметры сценария/).click();
    await board.getByLabel('Фонд смены, ч').fill('23');
    await page.getByRole('tab',{name:'Работы',exact:true}).click();
    await page.getByRole('tab',{name:'График'}).click();
    await expect(board.getByLabel('Фонд смены, ч')).toHaveValue('23');
    const config=page.waitForResponse(r=>r.url().endsWith('/training-plan')&&r.request().method()==='POST');
    await board.getByRole('button',{name:'Применить и пересчитать'}).click();
    expect((await config).status()).toBe(200);
    await expect(board.getByText(/Параметры сценария.*23 ч/)).toBeVisible({timeout:30000});
    await expect(board).toContainText('15 ч 20 мин');
    await board.getByText('Хватит ли сотрудников?').click();
    await board.getByLabel('Фонд ТО на смену, мин').fill('100');
    await board.getByRole('button',{name:'Сравнить без сохранения'}).click();
    await expect(board.getByText(/Нет размещения в пределах фонда/)).toBeVisible({timeout:15000});
    await page.getByRole('tab',{name:'Работы',exact:true}).click();
    const duration=original.locator('details').filter({hasText:'Требуется указать длительность'});
    await duration.getByLabel(/Выбрать все/).check();
    await duration.getByLabel('Длительность, мин').fill('60');
    await duration.getByText('Предпросмотр изменений').click();
    await expect(duration.getByText(/E118 → 1 ч/)).toBeVisible();
    for(const width of [1440,390]){
      await page.setViewportSize({width,height:900});
      await duration.scrollIntoViewIfNeeded();
      await page.screenshot({path:join(process.env.FIXRATE_E2E_OUTPUT!,`operation-review-${width}.png`)});
      expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    }
    await duration.getByRole('button',{name:'Сохранить и пересчитать'}).click();
    await expect(original.getByText(/Готово к планированию · 15/)).toBeVisible({timeout:20000});
    await page.reload();
    await expect(original.getByText(/Всего операций: 42 · Без длительности: 27/)).toBeVisible();
    const frequency=original.locator('details').filter({hasText:'Требуется уточнить периодичность'});
    await frequency.locator('summary').click();
    await frequency.getByLabel(/Выбрать все/).check();
    await frequency.getByLabel('Длительность, мин').fill('30');
    await frequency.getByRole('combobox',{name:'Периодичность'}).selectOption('1/мес',{timeout:5000});
    await frequency.getByLabel('Число месяца').fill('7');
    await frequency.getByText('Предпросмотр изменений').click();
    await expect(frequency.getByText(/D136 → 1\/мес/)).toBeVisible();
    await expect(frequency.getByText(/D137 → 1\/мес/)).toBeVisible();
    await frequency.getByRole('button',{name:'Сохранить и пересчитать'}).click();
    await expect(original.getByText(/Готово к планированию · 17/)).toBeVisible({timeout:20000});
    await expect(original.getByText(/Всего операций: 42 · Без длительности: 25/)).toBeVisible();
    const analysis=new URL(page.url()).searchParams.get('analysis');
    const changed=await page.request.get(`/api/v1/maintenance/document-analyses/${analysis}/source-calendar`);
    const {calendar}=await changed.json();
    expect(calendar.registered_count).toBe(42);
    expect(calendar.count).toBe(174);
    expect(Number(calendar.minutes)).toBeCloseTo(17260.2);
    expect(calendar.excluded.map((o:{row:number})=>o.row)).toEqual([69,70,71,72,73,74,75,91,92,107,108,109,110,114,115,123,124,125,126,127,141,142,143,144,145]);
    expect(calendar.excluded.slice(0,7).every((o:{section_cell:string})=>o.section_cell==='B4')).toBe(true);
    await page.setViewportSize({width:1440,height:900});
  }
  // Independent files: another column layout becomes a useful schedule; an undated template stays a work list.
  await page.goto('/planning?mode=documents');
  await page.getByLabel('Выбрать файлы Excel').setInputFiles(process.env.FIXRATE_E2E_INDEPENDENT_BOOK!);
  await page.getByRole('button', { name: 'Загрузить и проверить' }).click();
  await expect(page.getByRole('region', { name: 'Работы из документа' }).getByText(/Готово к планированию · 3/)).toBeVisible({ timeout: 30000 });
  await expect(page.getByRole('region', { name: 'Работы из документа' }).getByText(/Нормо-часы/)).toBeVisible();
  await page.screenshot({ path: join(process.env.FIXRATE_E2E_OUTPUT!, 'unified-independent-works.png'), animations: 'disabled' });

  if (process.env.FIXRATE_E2E_UNDATED_BOOK) {
    await page.getByRole('button', { name: '+ Загрузить документы' }).click();
    await page.getByLabel('Выбрать файлы Excel').setInputFiles(process.env.FIXRATE_E2E_UNDATED_BOOK);
    await page.getByRole('button', { name: 'Загрузить и проверить' }).click();
    await expect(page.getByRole('region', { name: 'Работы из документа' }).getByText(/Требуется уточнить календарную привязку/)).toBeVisible({ timeout: 30000 });
    await expect(page.getByRole('region', { name: 'Работы из документа' }).getByText(/календарь не сформирован/).first()).toBeVisible();
    await expect(page.getByText(/Возможный годовой график на 2027/).first()).toBeVisible();
  }
});
