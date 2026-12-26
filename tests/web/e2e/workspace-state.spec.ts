import { test, expect, type BrowserContext, type Page } from "@playwright/test";
import type { Equipment, SessionProfile } from "@/shared/types/domain";

async function fixtures(context: BrowserContext) {
  let profile: SessionProfile | null = null;
  let delay = 0;
  const equipment: Equipment = { id: "equipment", siteId: "site", siteName: "QA", equipmentType: "Насос", inventoryCode: "QA-1", name: "Насос QA", location: "Цех", commissionedOn: null, state: "active", revision: 1, dataOrigin: "synthetic_demo", nextDueDate: null, lastServiceAt: null, activeOperation: null };
  await context.route("**/*", async route => {
    const request = route.request(); const path = new URL(request.url()).pathname;
    if (!path.startsWith("/api/")) return route.continue();
    if (path.endsWith("/auth/login")) {
      const email = request.postDataJSON().email as string;
      profile = { userId: email, email, name: "QA", role: "dispatcher", siteName: "QA", timezone: "UTC" };
      return route.fulfill({ json: { profile } });
    }
    if (path.endsWith("/auth/session")) return route.fulfill(profile ? { json: { profile } } : { status: 401, json: { detail: "Нет сессии" } });
    if (path.endsWith("/auth/logout")) { profile = null; return route.fulfill({ status: 204 }); }
    if (path.endsWith("/schedule-matrix")) return route.fulfill({ json: { rows: [] } });
    if (path.endsWith('/auth/sites')) return route.fulfill({json:[{site_id:'site',name:'QA',timezone:'UTC',role:'dispatcher'}]});
    if (path.endsWith('/registry')) return route.fulfill({json:{site_id:'site',site_name:'QA',timezone:'UTC',systems:[{id:'system',name:'QA',code:'QA',system_group:null,revision:1,is_active:true}],items:[{equipment_id:equipment.id,site_id:'site',system_id:'system',asset_code:equipment.inventoryCode,name:equipment.name,location:equipment.location,status:'active',revision:1,services:[],components:[]}]}});
    if (path.endsWith("/ui/tasks") && delay) await new Promise(resolve => setTimeout(resolve, delay));
    return route.fulfill({ json: path.endsWith("/ui/equipment") ? [equipment] : [] });
  });
  return (milliseconds: number) => { delay = milliseconds; };
}

async function login(page: Page, email = "qa@workspace.test") {
  await page.goto("/login");
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Пароль", { exact: true }).fill("workspace-password");
  await page.getByRole("button", { name: "Войти", exact: true }).click();
  await expect(page).not.toHaveURL(/\/login$/);
  if (!page.url().endsWith("/dispatcher")) await page.goto("/dispatcher");
  await page.locator(".fr-overview").waitFor();
  await expect(page.locator(".workspace-root [data-workspace-loading]")).toHaveCount(0);
}

async function scrollWithinFixture(page: Page) {
  const offset = await page.evaluate(() => {
    const available = (document.scrollingElement?.scrollHeight ?? 0) - innerHeight;
    const y = Math.min(200, Math.floor(available / 2));
    scrollTo(0, y);
    return y;
  });
  expect(offset).toBeGreaterThan(0);
  await expect.poll(() => page.evaluate(() => scrollY)).toBe(offset);
  return offset;
}

test.beforeEach(async () => { test.skip(!process.env.FIXRATE_BASE_URL, "Requires the running local application"); });

test("reload retains page scroll, month and filters without leaking to another account", async ({ page, context }) => {
  await fixtures(context);
  await page.setViewportSize({ width: 1440, height: 500 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await login(page);
  const scroll = await scrollWithinFixture(page);
  await page.reload();
  await expect(page.getByRole("navigation",{name:"Основная навигация"})).toBeVisible();
  await expect.poll(() => page.evaluate(() => scrollY)).toBe(scroll);
  await page.goto("/equipment");
  await page.getByRole('textbox',{name:'Поиск по реестру'}).fill("Насос");
  await page.getByRole('tab',{name:/Без группы/}).click();
  await page.reload();
  await expect(page.getByRole('textbox',{name:'Поиск по реестру'})).toHaveValue("Насос");
  await expect(page.getByRole('tab',{name:/Без группы/})).toHaveAttribute('aria-selected','true');
  await page.goto("/calendar");
  await page.getByRole("button", { name: "Следующий месяц" }).click();
  const month = await page.getByRole("button", { name: "Следующий месяц" }).evaluate(element => element.previousElementSibling!.textContent);
  await page.reload();
  await expect.poll(() => page.getByRole("button", { name: "Следующий месяц" }).evaluate(element => element.previousElementSibling!.textContent)).toBe(month);
  await page.goto("/profile");
  await page.getByRole("button", { name: "Выйти из аккаунта", exact: true }).click();
  await expect(page).toHaveURL(/\/login$/);
  await login(page, "other@workspace.test");
  await page.goto("/equipment");
  await expect(page.getByRole('textbox',{name:'Поиск по реестру'})).toHaveValue("");
  await expect(page.getByRole('tab',{name:/Все системы/})).toHaveAttribute('aria-selected','true');
});

test("phone reload retains an open menu and shows equipment without document overflow", async ({ page, context }) => {
  await fixtures(context);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await login(page);
  await page.goto("/equipment");
  await page.getByText(/^Здание и системы ·/).click();
  await page.getByRole('tab',{name:/Без группы/}).click();
  const table = page.locator(".registry-table");
  await table.waitFor();
  await expect(table.getByText("Насос QA", {exact: true})).toBeVisible();
  await page.reload();
  await expect(table.getByText("Насос QA", {exact: true})).toBeVisible();
  await expect(page.getByText('Здание и системы · Без группы', {exact: true})).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  const tabs = page.getByRole('navigation', {name: 'Быстрые разделы'});
  await tabs.getByRole('link', {name: 'Ещё', exact: true}).click();
  await page.reload();
  await expect(page.getByRole('heading', {name: 'Ещё', exact: true})).toBeVisible();
  await expect(tabs.getByRole('link', {name: 'Ещё', exact: true})).toHaveAttribute('aria-current', 'page');
  await page.setViewportSize({width: 800, height: 844});
  await page.goto('/equipment');
  await page.getByRole("button", { name: "Открыть меню", exact: true }).click();
  await page.reload();
  await expect(page.getByRole("dialog", { name: "Мобильная навигация" })).toBeVisible();
  await expect(page.locator(".ops-stage")).toHaveAttribute("inert");
  await page.keyboard.press("Escape");
  await expect(page.locator(".ops-stage")).not.toHaveAttribute("inert");
});

test("delayed API restores scroll after loading and manual scrolling cancels restoration", async ({ page, context }) => {
  const delay = await fixtures(context);
  await page.setViewportSize({ width: 1440, height: 500 });
  await login(page);
  const scroll = await scrollWithinFixture(page);
  delay(1000);
  await page.reload({ waitUntil: "domcontentloaded" });
  const loading = page.locator(".workspace-root [data-workspace-loading]").first();
  await expect(loading).toHaveCSS("animation-delay", "0.14s");
  await expect(loading).toHaveCSS("opacity", "1");
  await expect(page.locator(".workspace-root [data-workspace-loading]")).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => scrollY)).toBe(scroll);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(loading).toHaveCSS("animation-name", "none");
  await page.mouse.move(900, 300); await page.mouse.wheel(0, -1000);
  await expect(page.locator(".workspace-root [data-workspace-loading]")).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => scrollY)).toBe(0);
});
