import { test, expect } from "@playwright/test";
import { join } from "node:path";

for (const role of ["dispatcher", "executor"] as const) {
  for (const width of [1440, 768, 390, 320]) {
    test(`equipment navigation via more: ${role} ${width}`, async ({ page }, testInfo) => {
      test.skip(!process.env.FIXRATE_BASE_URL, "Requires scripts/verify_web.py and its disposable database");
      await page.setViewportSize({ width, height: 900 });
      const errors: string[] = [];
      const failedResponses: string[] = [];
      let authenticated = false;
      page.on("pageerror", error => errors.push(error.message));
      page.on("response", response => {
        if (authenticated && response.status() >= 400 && new URL(response.url()).origin === new URL(process.env.FIXRATE_BASE_URL!).origin) {
          failedResponses.push(`${response.status()} ${new URL(response.url()).pathname}`);
        }
      });
      const home = role === "executor" ? "/executor" : "/dispatcher";
      await page.goto(home);
      await page.getByLabel("Email", { exact: true }).fill(`fixrate-demo-${role === "executor" ? "1" : role}@example.test`);
      await page.getByLabel("Пароль", { exact: true }).fill(process.env.FIXRATE_TEST_PASSWORD!);
      await page.getByRole("button", { name: "Войти", exact: true }).click();
      await expect(page).toHaveURL(new RegExp(`${home}$`));
      await expect(page.locator("[data-workspace-loading]")).toHaveCount(0);
      authenticated = true;
      const workspace = await page.locator(".workspace-root").elementHandle();
      expect(workspace).not.toBeNull();

      // Tablet uses the existing modal menu; phone and desktop have a More link.
      if (width === 768 && role === "dispatcher") {
        await page.getByRole("button", { name: "Открыть меню" }).click();
        const dialog = page.getByRole("dialog", { name: "Мобильная навигация" });
        await expect(dialog.getByRole("link", { name: "Оборудование", exact: true })).toBeVisible();
        await page.keyboard.press("Escape");
        await expect(dialog).not.toBeVisible();
        await testInfo.attach("focus-after-escape", {
          body: await page.evaluate(() => JSON.stringify({
            activeElement: document.activeElement?.outerHTML,
            triggerInert: !!document.querySelector('[aria-label="Открыть меню"]')?.closest("[inert]"),
          })),
          contentType: "application/json",
        });
        await expect(page.getByRole("button", { name: "Открыть меню" })).toBeFocused();
        await page.getByRole("button", { name: "Открыть меню" }).click();
        await dialog.getByRole("link", { name: "Оборудование", exact: true }).click();
      } else {
        await page.getByRole("link", { name: "Ещё", exact: true }).click();
        await expect(page.getByRole("heading", { name: "Ещё", exact: true })).toBeVisible();
        const equipment = page.getByRole("link", { name: /^Оборудование Реестр/ });
        await expect(equipment).toHaveAttribute("href", "/equipment");
        if (process.env.FIXRATE_E2E_OUTPUT) {
          await page.screenshot({ path: join(process.env.FIXRATE_E2E_OUTPUT, `navigation-${role}-${width}-more.png`) });
        }
        await equipment.focus();
        await expect(equipment).toBeFocused();
        await page.keyboard.press("Enter");
      }
      await expect(page).toHaveURL(/\/equipment$/);
      await expect(page.getByRole("heading", { name: "Оборудование", exact: true })).toBeVisible();
      await expect(page.getByText("DEMO тепловой пункт 02", { exact: true }).first()).toBeVisible();
      expect(await workspace!.evaluate(node => node.isConnected)).toBe(true);
      const profile = page.getByRole("link", { name: "Учётная запись", exact: true });
      await profile.hover();
      const hint = profile.locator(".topbar-hint");
      await expect(hint).toBeVisible();
      const hintBox = await hint.boundingBox();
      expect(hintBox).not.toBeNull();
      expect(hintBox!.x).toBeGreaterThanOrEqual(0);
      expect(hintBox!.x + hintBox!.width).toBeLessThanOrEqual(width);
      await page.mouse.move(0, 400);
      await expect(hint).not.toBeVisible();
      if (process.env.FIXRATE_E2E_OUTPUT) {
        await page.screenshot({ path: join(process.env.FIXRATE_E2E_OUTPUT, `navigation-${role}-${width}-registry.png`) });
      }
      const layout = await page.evaluate(() => ({
        viewportWidth: window.innerWidth,
        documentWidth: document.documentElement.scrollWidth,
        overflowing: [...document.querySelectorAll("body *")].filter(node => {
          const rect = node.getBoundingClientRect();
          return rect.width > 0 && rect.height > 0 && rect.right > window.innerWidth;
        }).slice(0, 20).map(node => ({
          tag: node.tagName, className: node.className,
          width: node.getBoundingClientRect().width, right: node.getBoundingClientRect().right,
        })),
      }));
      await testInfo.attach("layout", { body: JSON.stringify(layout), contentType: "application/json" });
      if (layout.documentWidth > layout.viewportWidth) console.log("Overflow diagnostic:", JSON.stringify(layout));
      expect(layout.documentWidth).toBeLessThanOrEqual(layout.viewportWidth);
      await page.reload();
      await expect(page.getByRole("heading", { name: "Оборудование", exact: true })).toBeVisible();
      await page.getByRole("link", { name: "Учётная запись", exact: true }).click();
      await expect(page.getByRole("heading", { name: "Мой профиль" })).toBeVisible();
      await page.goBack();
      await expect(page).toHaveURL(/\/equipment$/);
      await expect(page.getByRole("heading", { name: "Оборудование", exact: true })).toBeVisible();
      await page.goForward();
      await expect(page.getByRole("heading", { name: "Мой профиль" })).toBeVisible();
      expect(errors).toEqual([]);
      expect(failedResponses).toEqual([]);
      expect(await page.locator("vite-error-overlay").count()).toBe(0);
      await testInfo.attach("navigation-profile", {
        body: JSON.stringify({ role, width, height: 900, database: "disposable synthetic PostgreSQL", errors, failedResponses }),
        contentType: "application/json",
      });
    });
  }
}
