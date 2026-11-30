import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

const M = "/api/v1/maintenance";

for (const width of [1440, 390]) {
  test(`engineer uploads, approves and reopens a real instruction at ${width}px`, async ({ page, context, baseURL }) => {
    const password = process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!password || !baseURL || !["127.0.0.1", "localhost"].includes(new URL(baseURL).hostname),
      "Нужен изолированный локальный стенд verify.py");
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/login");
    await page.getByLabel("Email", { exact: true }).fill("fixrate-demo-chief_engineer@example.test");
    await page.getByLabel("Пароль", { exact: true }).fill(password!);
    await page.getByRole("button", { name: "Войти", exact: true }).click();
    await expect(page).not.toHaveURL(/\/login$/);
    const csrf = (await context.cookies()).find(cookie => cookie.name === "fixrate_csrf");
    expect(csrf).toBeTruthy();
    const headers = { "X-CSRF-Token": csrf!.value };
    const catalog = await page.request.get(`${M}/management/catalog`);
    expect(catalog.ok()).toBeTruthy();
    const { systems, equipment_types } = await catalog.json();
    const marker = randomUUID().slice(0, 8);
    const createdAsset = await page.request.post(`${M}/equipment`, { headers, data: {
      asset_code: `QA-${marker}`, name: `Учебный стенд ${marker}`, system_id: systems[0].id,
      equipment_type_id: equipment_types[0].id,
    } });
    expect(createdAsset.status()).toBe(201);
    const { equipment_id: asset } = await createdAsset.json();
    const day = new Date().toISOString().slice(0, 10);
    const operation = await page.request.post(`${M}/equipment/${asset}/service-configurations`, { headers, data: {
      code: `QA-${marker}`, title: "Контроль маркировки", instructions: "Сверить описание в задании.",
      maintenance_type: "ТО2", pattern: { frequency: "dates", anchor_date: day, dates: [day], weekend_policy: "none" },
      valid_from: day, crew_size: 1, norm_value: "1.000", norm_unit: "person_hour",
      duration_minutes: 60, qualification_ids: [], checklist: [{ text: "Проверить маркировку" }],
      allowed_lead_days: 0, enabled: true, methodology_ref: "TEST ONLY: browser fixture",
    } });
    expect(operation.status()).toBe(201);

    await page.goto(`/settings/equipment?equipment=${asset}`);
    await page.getByRole("button", { name: "Инструкции", exact: true }).click();
    await page.getByRole("button", { name: "Загрузить документ" }).click();
    await page.getByLabel("Файл инструкции").setInputFiles({
      name: "instruction.txt", mimeType: "text/plain", buffer: Buffer.from("# Технологическая карта\n\nЗаписать результат проверки."),
    });
    await page.getByRole("button", { name: "Сохранить черновик" }).click();
    await expect(page.getByText("Записать результат проверки.", { exact: true })).toBeVisible();
    await expect(page).toHaveURL(/instruction_revision=1/);
    const source = await page.getByRole("link", { name: "Скачать оригинал" }).getAttribute("href");
    const original = await page.request.get(source!);
    expect(await original.text()).toBe("# Технологическая карта\n\nЗаписать результат проверки.");
    await page.getByRole("button", { name: "Утвердить редакцию" }).click();
    await page.getByRole("button", { name: "Подтвердить утверждение" }).click();
    await expect(page.getByText(/Утверждена · редакция 1/)).toBeVisible();
    await page.reload();
    await expect(page.getByText("Записать результат проверки.", { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();
  });
}
