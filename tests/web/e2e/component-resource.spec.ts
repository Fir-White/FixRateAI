import { randomUUID } from 'node:crypto';
import { expect, test } from '@playwright/test';

const maintenance = '/api/v1/maintenance';
test.use({timezoneId: 'America/Los_Angeles', reducedMotion: 'reduce'});

for (const width of [1440, 390]) {
  test(`инженер видит дату исчерпания или причину её отсутствия на ${width}px`, async ({page, baseURL}) => {
    const password = process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!password || !baseURL || new URL(baseURL).hostname !== '127.0.0.1', 'Нужен изолированный стенд verify.py');
    await page.setViewportSize({width, height: 900});
    const cpuRate = width === 390 ? 4 : 1;
    if (cpuRate > 1) {
      const session = await page.context().newCDPSession(page);
      await session.send('Emulation.setCPUThrottlingRate', {rate: cpuRate});
    }

    const signedIn = await page.request.post('/api/v1/auth/login', {
      data: {email: 'fixrate-demo-chief_engineer@example.test', password},
    });
    expect(signedIn.status()).toBe(200);
    const {csrfToken, profile} = await signedIn.json();
    const headers = {'X-CSRF-Token': csrfToken};
    const inventory = await page.request.get(`${maintenance}/registry`);
    expect(inventory.status()).toBe(200);
    const template = (await inventory.json()).items.find((row: {equipment_type_id: string | null}) => row.equipment_type_id);
    expect(template).toBeTruthy();
    const asset = `RES-${randomUUID().slice(0, 8)}`;
    const name = `Насос ${asset}`;
    const today = new Intl.DateTimeFormat('en-CA', {
      timeZone: profile.timezone, year: 'numeric', month: '2-digit', day: '2-digit',
    }).format(new Date());
    const day = (offset: number) => new Date(Date.parse(`${today}T12:00:00Z`) + offset * 86_400_000).toISOString().slice(0, 10);
    const created = await page.request.post(`${maintenance}/equipment`, {headers, data: {
      name, asset_code: asset, system_id: template.system_id, equipment_type_id: template.equipment_type_id, commissioned_on: day(-15),
    }});
    expect(created.status(), await created.text()).toBe(201);
    const {equipment_id: equipmentId} = await created.json();
    const componentPath = `${maintenance}/equipment/${equipmentId}/components`;
    async function install(position: string, label: string) {
      const result = await page.request.post(componentPath, {headers, data: {
        position_code: position, name: label, installed_on: day(-14), usage_unit: 'hour',
        initial_usage: '10', resource_limit: '160', resource_basis: 'Учебный паспорт, раздел 4',
      }});
      expect(result.status(), await result.text()).toBe(201);
      return result.json();
    }
    async function measure(part: {component_id: string; revision: number}, offset: number, value: string) {
      const result = await page.request.post(`${maintenance}/registry/components/${part.component_id}/readings`, {
        headers, multipart: {payload: JSON.stringify({
          expected_revision: part.revision, measured_at: `${day(offset)}T12:00:00+00:00`,
          usage_value: value, note: 'Учебный журнал наработки',
        })},
      });
      expect(result.status(), await result.text()).toBe(201);
      return result.json();
    }
    const measured = await install('bearing', 'Подшипник с оценкой');
    const oneReading = await install('seal', 'Уплотнение без оценки');
    await measure(await measure(measured, -7, '40'), -1, '100');
    await measure(oneReading, -1, '100');
    // 60 hours used in six days, and another 60 remain: the threshold is day(-1) + 6.
    const dueOn = day(5);
    const dateText = new Intl.DateTimeFormat('ru-RU', {
      day: '2-digit', month: 'short', year: 'numeric', timeZone: 'UTC',
    }).format(new Date(`${dueOn}T00:00:00Z`));
    let componentReads = 0;
    page.on('request', request => {
      if (request.method() === 'GET' && new URL(request.url()).pathname === componentPath) componentReads++;
    });

    await page.goto('/equipment');
    const search = page.getByRole('textbox', {name: 'Поиск по реестру'});
    await search.evaluate(input => input.addEventListener('input', () => {
      const start = performance.now();
      requestAnimationFrame(() => {input.dataset.inputFrame = (performance.now() - start).toFixed(1);});
    }, {once: true}));
    await search.fill(asset);
    await expect(search).toHaveAttribute('data-input-frame', /^\d+\.\d$/);
    const inputMs = await search.getAttribute('data-input-frame');
    const row = page.getByRole('row').filter({has: page.getByRole('link', {name, exact: true})});
    const estimate = row.locator('time').filter({hasText: dateText});
    await expect(estimate).toHaveAttribute('datetime', dueOn);
    await expect(row.locator('time')).toHaveCount(1);
    await expect(row.getByText('Нужно два показания', {exact: false})).toBeVisible();
    expect(componentReads).toBe(0);
    if (width === 390) {
      const scroller = page.locator('.registry-scroll');
      await scroller.hover({position: {x: 80, y: 35}});
      await page.mouse.wheel(560, 0);
      await expect.poll(() => scroller.evaluate(element => element.scrollLeft)).toBeGreaterThan(0);
      await estimate.scrollIntoViewIfNeeded();
      await expect(estimate).toBeInViewport();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    }

    const openedAt = performance.now();
    await row.getByRole('link', {name, exact: true}).click();
    await page.getByRole('button', {name: 'Детали', exact: true}).click();
    const detail = page.getByRole('region', {name: 'Детали и наработка', exact: true});
    const verifyDetail = async () => {
      await expect(detail.locator('time').filter({hasText: dateText})).toHaveAttribute('datetime', dueOn);
      await expect(detail.getByText('Нужно два показания', {exact: false})).toBeVisible();
      await expect(detail.getByText('Учебный паспорт, раздел 4', {exact: false})).toHaveCount(2);
      await expect(detail.getByText(/не прогноз отказа/i)).toBeVisible();
    };
    await verifyDetail();
    const detailMs = Math.round(performance.now() - openedAt);
    await expect(page).toHaveURL(new RegExp(`/equipment/${equipmentId}\\?view=components$`));
    await page.goBack();
    await expect(detail).toHaveCount(0);
    await page.goForward();
    await verifyDetail();
    await page.reload();
    await verifyDetail();

    const part = detail.locator('.ui-card').filter({has: page.getByRole('heading', {name: 'Подшипник с оценкой'})});
    const resource = part.getByRole('button', {name: 'Параметры ресурса'});
    const usage = part.getByRole('button', {name: 'Внести наработку'});
    await resource.click();
    await expect(resource).toHaveAttribute('aria-expanded', 'true');
    await expect(resource).toHaveClass(/border-line-strong/);
    await expect(usage).not.toHaveClass(/border-line-strong/);
    const limit = part.getByRole('spinbutton', {name: 'Уточнённый норматив ресурса'});
    await limit.fill('180');
    await usage.click();
    await expect(limit).toBeHidden();
    await resource.click();
    await expect(limit).toHaveValue('180');
    expect(componentReads).toBeGreaterThan(0);

    await page.evaluate(() => window.scrollTo(0, 0));
    await page.mouse.move(width / 2, 500);
    await page.mouse.wheel(0, 380);
    await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    console.log(`Ресурс детали ${width}×900 CPU×${cpuRate}: реестр → детали ${detailMs} мс, ввод → rAF ${inputMs} мс, нативная прокрутка OK`);
  });
}
