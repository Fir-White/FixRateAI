import { test, expect } from "@playwright/test";

test("chief engineer keeps an annual procurement list across reloads and years", async ({ page }) => {
  test.skip(!process.env.FIXRATE_BASE_URL, "Use scripts/verify.py --browser");
  test.setTimeout(60000);
  const marker = Date.now().toString();
  const name = `Закупка — позиция ${marker}`;
  const password = process.env.FIXRATE_TEST_PASSWORD!;
  async function login(email: string) {
    await page.goto("/login");
    await page.getByLabel("Email", { exact: true }).fill(email);
    await page.getByLabel("Пароль", { exact: true }).fill(password);
    await page.getByRole("button", { name: "Войти", exact: true }).click();
    await expect(page).not.toHaveURL(/\/login$/);
  }

  await login("fixrate-demo-chief_engineer@example.test");
  await page.getByRole("navigation", { name: "Основная навигация" }).getByRole("link", { name: "Закупки", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Закупки" })).toBeVisible();
  await page.getByLabel("Год", { exact: true }).selectOption("2027");
  await page.getByRole("button", { name: "Добавить позицию" }).click();
  await page.getByLabel("Наименование позиции").fill(name);
  await page.getByLabel("Количество к закупке").fill("2.5");
  await page.getByLabel("Единица").fill("шт");
  await page.getByRole("button", { name: "Добавить в список" }).click();
  await expect(page.getByText("Позиция добавлена в годовой список")).toBeVisible();

  await page.reload();
  const row = page.getByRole("row").filter({ hasText: name });
  await expect(row).toContainText("2,5");
  await expect(page).toHaveURL(/year=2027/);
  await row.getByRole("button", { name: "Изменить" }).click();
  await page.getByLabel("Количество к закупке").fill("3");
  await page.getByRole("button", { name: "Сохранить позицию" }).click();
  await expect(page.getByText("Позиция обновлена")).toBeVisible();
  await page.reload();
  await expect(page.getByRole("row").filter({ hasText: name })).toContainText("3");

  await page.getByLabel("Год", { exact: true }).selectOption("2028");
  await expect(page.getByText("На 2028 год список пока пуст")).toBeVisible();

  await page.goto("/profile");
  await page.getByRole("button", { name: "Выйти из аккаунта", exact: true }).click();
  await login("fixrate-demo-executive@example.test");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/procurement?year=2027");
  await expect(page.getByRole("heading", { name: "Закупки" })).toBeVisible();
  await expect(page.getByText("Список доступен для просмотра")).toBeVisible();
  await expect(page.getByRole("button", { name: "Добавить позицию" })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
});
