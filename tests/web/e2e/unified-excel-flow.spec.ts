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
  await expect(page).toHaveURL(/mode=documents/);

  await page.getByLabel('Выбрать файлы Excel').setInputFiles(process.env.FIXRATE_E2E_DEMO_BOOK!);
  await page.getByRole('button', { name: 'Загрузить и проверить' }).click();
  const works = page.getByRole('region', { name: 'Работы из документа' });
  await works.waitFor({ timeout: 30000 });
  await expect(works.getByText(/В графике · 15/)).toBeVisible();
  await expect(works.getByText(/Вне графика и требуют проверки · 27/)).toBeVisible();
  await expect(works.getByText(/Строка 139/)).toBeVisible();
  await expect(works.getByText(/Строки 75, 114, 115/)).toBeVisible();
  await page.screenshot({ path: join(process.env.FIXRATE_E2E_OUTPUT!, 'unified-demo-works.png'), animations: 'disabled' });

  await page.getByRole('tab', { name: 'Проверка' }).click();
  await expect(page.getByText(/Здесь собраны значения/)).toBeVisible();
  await expect(page.getByRole('combobox')).toHaveValue('review');
  await page.getByRole('tab', { name: 'График' }).click();
  const board = page.getByRole('region', { name: 'План ТО' });
  await expect(board).toBeVisible({ timeout: 30000 });
  await expect(board).toContainText('Учебный объект');
  await board.getByRole('button', { name: 'Сформировать план ТО' }).click({ timeout: 30000 });
  for (const name of ['Согласовать план', 'Сформировать наряды', 'Выдать задания исполнителям']) {
    await board.getByRole('button', { name, exact: true }).click({ timeout: 30000 });
    await board.getByRole('button', { name: 'Подтвердить', exact: true }).click();
  }
  await expect(board.getByText(/Задания выданы исполнителям/)).toBeVisible({ timeout: 30000 });
  await page.screenshot({ path: join(process.env.FIXRATE_E2E_OUTPUT!, 'unified-demo-plan-assigned.png'), animations: 'disabled' });

  const analysisId = new URL(page.url()).searchParams.get('analysis')!;
  const plan = await (await page.request.get(`/api/v1/maintenance/document-analyses/${analysisId}/training-plan`)).json();
  expect(plan.state).toBe('released');
  expect(plan.jobs.length).toBeGreaterThan(100);
  expect(new Set(plan.jobs.map((job: { task_id: string }) => job.task_id)).size).toBe(plan.jobs.length);
  const first = plan.jobs[0];

  // The planning entry point is now a real list, never a silent redirect to the last document.
  await page.goto('/planning');
  await expect(page).toHaveURL(/\/planning$/);
  await expect(page.getByRole('heading', { name: 'Планирование' })).toBeVisible();
  await page.getByRole('link', { name: 'Открыть план ТО' }).first().click();
  await expect(page).toHaveURL(/mode=documents/);
  await expect(page.getByRole('region', { name: 'План ТО' }).getByText(/Задания выданы исполнителям/)).toBeVisible();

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

  // Independent files: another column layout becomes a useful schedule; an undated template stays a work list.
  await page.goto('/planning?mode=documents');
  await page.getByLabel('Выбрать файлы Excel').setInputFiles(process.env.FIXRATE_E2E_INDEPENDENT_BOOK!);
  await page.getByRole('button', { name: 'Загрузить и проверить' }).click();
  await expect(page.getByRole('region', { name: 'Работы из документа' }).getByText(/В графике · 3/)).toBeVisible({ timeout: 30000 });
  await expect(page.getByRole('region', { name: 'Работы из документа' }).getByText(/Нормо-часы/)).toBeVisible();
  await page.screenshot({ path: join(process.env.FIXRATE_E2E_OUTPUT!, 'unified-independent-works.png'), animations: 'disabled' });

  if (process.env.FIXRATE_E2E_UNDATED_BOOK) {
    await page.getByRole('button', { name: '+ Загрузить документы' }).click();
    await page.getByLabel('Выбрать файлы Excel').setInputFiles(process.env.FIXRATE_E2E_UNDATED_BOOK);
    await page.getByRole('button', { name: 'Загрузить и проверить' }).click();
    await expect(page.getByRole('region', { name: 'Работы из документа' }).getByText(/Требуют проверки или не включены в календарь/)).toBeVisible({ timeout: 30000 });
    await expect(page.getByRole('region', { name: 'Работы из документа' }).getByText(/календарь не сформирован/).first()).toBeVisible();
  }
});
