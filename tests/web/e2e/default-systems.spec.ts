import {test, expect} from "@playwright/test";

test("default systems and equipment without an optional type work from an empty building", async ({page}) => {
  test.setTimeout(90000);
  test.skip(!process.env.FIXRATE_BASE_URL, "Use scripts/verify_web.py");
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto("/login");
  await page.getByLabel("Email", {exact: true}).fill("fixrate-demo-chief_engineer@example.test");
  await page.getByLabel("Пароль", {exact: true}).fill(process.env.FIXRATE_TEST_PASSWORD!);
  const login = page.waitForResponse(response => response.url().endsWith("/api/v1/auth/login"));
  await page.getByRole("button", {name: "Войти", exact: true}).click();
  let csrf = (await (await login).json()).csrfToken;
  await expect(page).not.toHaveURL(/\/login$/);

  // The runner's shared type catalog is populated; model an installation with no
  // types without deleting that catalog or mocking any equipment write/readback.
  await page.route("**/api/v1/maintenance/management/catalog", async route => {
    const response = await route.fetch();
    const catalog = await response.json();
    await route.fulfill({response, json: {...catalog, equipment_types: []}});
  });

  for (const width of [1440, 390]) {
    await page.setViewportSize({width, height: 900});
    const site = await page.request.post("/api/v1/maintenance/registry/buildings", {
      headers: {"X-CSRF-Token": csrf},
      data: {name: `New building ${width} ${Date.now()}`, timezone: "UTC"},
    });
    expect(site.status()).toBe(201);
    await page.goto("/equipment");
    if (width === 390) await page.locator("summary").filter({hasText: "Здание и системы"}).click();
    const switching = page.waitForResponse(response => response.url().endsWith("/api/v1/auth/site")
      && response.request().method() === "POST");
    await page.getByLabel("Здание", {exact: true}).selectOption((await site.json()).site_id);
    expect((await switching).status()).toBe(200);
    await expect(page.getByLabel("Здание", {exact: true})).toHaveValue((await site.json()).site_id);
    await page.goto("/settings/equipment");
    const systems = page.getByLabel("Инженерная система", {exact: true});
    await expect(systems.locator("option")).toHaveCount(3);
    expect((await systems.locator("option").allTextContents()).sort()).toEqual(["Вода", "Воздух", "Электрика"].sort());
    await systems.selectOption({label: "Воздух"});
    await expect(page.getByLabel("Тип оборудования", {exact: true}).locator("option")).toHaveCount(1);
    await page.getByLabel("Инвентарный номер", {exact: true}).fill(`UNIT-${width}`);
    await page.getByLabel("Название оборудования", {exact: true}).fill("Приточная установка");
    const save = page.waitForResponse(response => response.request().method() === "POST"
      && response.url().endsWith("/api/v1/maintenance/equipment"));
    await page.getByRole("button", {name: "Сохранить оборудование", exact: true}).click();
    const created = await save;
    expect(created.status()).toBe(201);
    expect(created.request().postDataJSON().equipment_type_id).toBeNull();
    const equipment = await created.json();
    expect(equipment.equipment_type_id).toBeNull();
    await expect(page.getByText("Оборудование сохранено", {exact: true})).toBeVisible();
    await page.reload();
    await page.locator("summary").filter({hasText: "Паспорт оборудования"}).click();
    await expect(page.getByLabel("Инвентарный номер", {exact: true})).toHaveValue(`UNIT-${width}`);
    await page.getByLabel("Название оборудования", {exact: true}).fill("Приточная установка после проверки");
    const edit = page.waitForResponse(response => response.request().method() === "PATCH"
      && response.url().endsWith(`/equipment/${equipment.equipment_id}`));
    await page.getByRole("button", {name: "Сохранить оборудование", exact: true}).click();
    const edited = await edit;
    expect(edited.status()).toBe(200);
    expect(edited.request().postDataJSON().equipment_type_id).toBeNull();
    const readback = await page.request.get(`/api/v1/maintenance/equipment/${equipment.equipment_id}`);
    expect(await readback.json()).toMatchObject({
      equipment_id: equipment.equipment_id, equipment_type_id: null, revision: equipment.revision + 1,
      name: "Приточная установка после проверки",
    });
    await page.reload();
    await page.locator("summary").filter({hasText: "Паспорт оборудования"}).click();
    await expect(page.getByLabel("Название оборудования", {exact: true})).toHaveValue("Приточная установка после проверки");
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await page.screenshot({path: test.info().outputPath(`equipment-without-type-${width}.png`), fullPage: true});
    // Site switching rotates the CSRF token. Use the current cookie for the next site.
    const cookie = (await page.context().cookies()).find(cookie => cookie.name === "fixrate_csrf");
    expect(cookie).toBeDefined();
    csrf = cookie!.value;
  }
  expect(errors).toEqual([]);
});
