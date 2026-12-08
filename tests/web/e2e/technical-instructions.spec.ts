import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Locator, Page } from "@playwright/test";

const M = "/api/v1/maintenance";
const EDIT_WORKBOOK = `
import sys
from app.catalog_excel import read_workbook, write_workbook
sheet = "Правка инструкции"
rows = read_workbook(sys.stdin.buffer.read())[sheet]
table = [[cells[key]["value"] for key in "ABCDEF"] for _, cells in rows]
table[1][4] = "## Контроль\\n\\nЗаписать уточнённый результат из XLSX."
sys.stdout.buffer.write(write_workbook({sheet: table}))
`;
const EDIT_OPERATION = `
import sys
from app.catalog_excel import read_workbook, write_workbook
sheet = "Правка операции"
rows = read_workbook(sys.stdin.buffer.read())[sheet]
table = [[cells[key]["value"] for key in "ABCDEF"] for _, cells in rows]
table[1][5] = "Сверить маркировку, затем внести номер в журнал."
sys.stdout.buffer.write(write_workbook({sheet: table}))
`;

async function capture(page: Page, target: Locator, state: string, width: number) {
  const directory = process.env.FIXRATE_INSTRUCTION_PREVIEW_DIR;
  if (!directory) return;
  await mkdir(directory, { recursive: true });
  await target.evaluate(element => element.scrollIntoView({ block: "center", behavior: "instant" }));
  await page.screenshot({ path: resolve(directory, `${state}-${width}.png`), animations: "disabled" });
}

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
    await capture(page, page.getByText(/Утверждена · редакция 1/), "01-instructions", width);
    await page.getByRole("button", { name: "Подготовить проект с ИИ" }).click();
    await expect(page.getByRole("button", { name: "Сгенерировать черновик" })).toBeVisible();
    const approvedUrl = page.url();
    if (process.env.FIXRATE_E2E_LIVE_INSTRUCTIONS === "1") {
      test.setTimeout(160_000);
      const start = performance.now();
      const response = page.waitForResponse(r => r.request().method() === "POST" &&
        new URL(r.url()).pathname === `${M}/technical-instructions/generate`, { timeout: 125_000 });
      await page.getByRole("button", { name: "Сгенерировать черновик" }).click();
      const generated = await response;
      expect(generated.status(), await generated.text()).toBe(201);
      const draft = await generated.json();
      expect(draft.status).toBe("draft");
      expect(draft.equipment_id).toBe(asset);
      await expect(page).toHaveURL(new RegExp(`instruction=${draft.document_id}.*instruction_revision=1`));
      await expect(page.getByText(/Проект подготовлен ИИ/)).toBeVisible();
      console.log(`instruction generation (${width}px): ${Math.round(performance.now() - start)} ms through visible draft`);
      await capture(page, page.getByText(/Проект подготовлен ИИ/), "02-ai-draft", width);
      const draftUrl = page.url();
      await page.goBack();
      await expect(page).toHaveURL(approvedUrl);
      await expect(page.getByText(/Утверждена · редакция 1/)).toBeVisible();
      await page.goForward();
      await expect(page).toHaveURL(draftUrl);
      await page.reload();
      await expect(page.getByText(/Черновик · редакция 1/)).toBeVisible();
      await page.goto(approvedUrl);
    } else {
      await page.getByRole("button", { name: "Закрыть", exact: true }).click();
    }
    const python = process.env.FIXRATE_XLSX_PYTHON;
    if (python) {
      const xlsxUrl = await page.getByRole("link", { name: "Скачать XLSX для правки" }).getAttribute("href");
      const exported = await page.request.get(xlsxUrl!);
      expect(exported.status()).toBe(200);
      const edited = execFileSync(python, ["-X", "utf8", "-c", EDIT_WORKBOOK], {
        input: await exported.body(), env: { ...process.env, PYTHONPATH: resolve("../backend") },
      });
      await page.getByRole("button", { name: "Загрузить правки XLSX" }).click();
      await page.getByLabel("Книга с правками").setInputFiles({
        name: "instruction.xlsx", mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer: edited,
      });
      await expect(page.getByText("instruction.xlsx", { exact: true })).toBeVisible();
      await page.getByLabel("Причина правки").fill("Проверить двустороннюю правку инструкции");
      const previewButton = page.getByRole("button", { name: "Показать изменения" });
      if (width === 390) {
        await previewButton.evaluate(button => {
          const nav = document.querySelector('.e3-bottom-navigation')!;
          const rect = button.getBoundingClientRect();
          const target = nav.getBoundingClientRect().top + 24;
          window.scrollBy({ top: rect.top + rect.height / 2 - target, behavior: 'instant' });
        });
      }
      await previewButton.click();
      const preview = page.getByRole("region", { name: "Предпросмотр правки XLSX" });
      await expect(preview).toContainText("Записать результат проверки.");
      await expect(preview).toContainText("Записать уточнённый результат из XLSX.");
      await expect(page.getByText(/Утверждена · редакция 1/)).toBeVisible();
      await capture(page, preview, "03-excel-diff", width);
      await page.getByRole("button", { name: "Подтвердить и сохранить черновик" }).click();
      await expect(page).toHaveURL(/instruction_revision=2/);
      await expect(page.getByText(/Черновик · редакция 2/)).toBeVisible();
      await page.reload();
      await expect(page.getByText("Записать уточнённый результат из XLSX.", { exact: true })).toBeVisible();

      const previousUrl = page.url();
      const openedAt = performance.now();
      await page.getByRole("button", { name: "Описание из XLSX" }).click();
      const form = page.getByRole("region", { name: "Правка описания операции" });
      const link = form.getByRole("link", { name: "Скачать XLSX операции" });
      await expect(link).toBeVisible();
      const openMs = Math.round(performance.now() - openedAt);
      const operationBook = await page.request.get((await link.getAttribute("href"))!);
      expect(operationBook.status()).toBe(200);
      const editedOperation = execFileSync(python, ["-X", "utf8", "-c", EDIT_OPERATION], {
        input: await operationBook.body(), env: { ...process.env, PYTHONPATH: resolve("../backend") },
      });
      await form.getByLabel("Книга с правками").setInputFiles({
        name: "operation.xlsx", mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer: editedOperation,
      });
      await form.getByLabel("Причина правки").fill("Уточнить запись маркировки");
      const show = form.getByRole("button", { name: "Показать изменения" });
      await expect(show).toBeDisabled();
      await form.getByRole("button", { name: "Дата вступления в силу" }).click();
      await page.getByLabel("Дата", { exact: true }).fill(day.split("-").reverse().join(""));
      await page.getByRole("button", { name: "Применить", exact: true }).click();
      const previewAt = performance.now();
      await show.click();
      const operationDiff = form.getByRole("region", { name: "Предпросмотр правки XLSX" });
      await expect(operationDiff).toContainText("Сверить описание в задании.");
      await expect(operationDiff).toContainText("Сверить маркировку, затем внести номер в журнал.");
      const previewMs = Math.round(performance.now() - previewAt);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();
      const beforeApply = await page.request.get(`${M}/equipment/${asset}/service-configurations`);
      expect((await beforeApply.json())[0].rule_version).toBe(1);
      const savedAt = performance.now();
      await form.getByRole("button", { name: "Подтвердить новую версию" }).click();
      const saved = page.getByRole("region", { name: "Сохранённая версия регламента" });
      await expect(saved).toContainText("версия 2");
      await expect(saved).toContainText("Сверить маркировку, затем внести номер в журнал.");
      console.log(`operation XLSX (${width}px): open ${openMs} ms, preview ${previewMs} ms, apply ${Math.round(performance.now() - savedAt)} ms`);
      const savedUrl = page.url();
      await expect(page).toHaveURL(/operation_binding=/);
      await page.goBack();
      await expect(page).toHaveURL(previousUrl);
      await page.goForward();
      await expect(page).toHaveURL(savedUrl);
      await page.reload();
      await expect(saved).toContainText("Сверить маркировку, затем внести номер в журнал.");
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();
  });
}
