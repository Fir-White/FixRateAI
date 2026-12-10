import { createHash } from "node:crypto";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

const auditOnly = process.env.FIXRATE_FIELD_BASELINE === "1";
const runtimeHash = createHash("md5").update("fixrate-demo-runtime-order").digest("hex");
const runtimeId = `${runtimeHash.slice(0,8)}-${runtimeHash.slice(8,12)}-${runtimeHash.slice(12,16)}-${runtimeHash.slice(16,20)}-${runtimeHash.slice(20)}`;
const taskUrl = `/executor/tasks/${runtimeId}`;

async function fit(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);
}

function registerExecutionTest() {
test("field mobile execution: server acknowledges photos, submission and rework", async ({ browser }, info) => {
  test.skip(auditOnly || !process.env.FIXRATE_TEST_PASSWORD, "Requires a fresh isolated PostgreSQL fixture.");
  test.setTimeout(90_000);
  const options = { baseURL:process.env.FIXRATE_BASE_URL, viewport:{width:390,height:844}, hasTouch:true, isMobile:true, reducedMotion:"reduce" as const };
  const field = await browser.newContext(options), review = await browser.newContext(options);
  const page = await field.newPage(), chief = await review.newPage();
  const photo = path.resolve(info.project.testDir,"../../../data/demo/demo-photo.png");
  async function signIn(target: Page, email: string) {
    await target.goto("/login");
    await target.getByLabel("Email",{exact:true}).fill(email);
    await target.getByLabel("Пароль",{exact:true}).fill(process.env.FIXRATE_TEST_PASSWORD!);
    await target.getByRole("button",{name:"Войти",exact:true}).tap();
    await expect(target).not.toHaveURL(/\/login$/);
  }
  const step = (name: string) => page.getByRole("navigation",{name:"Выполнение задания"}).getByRole("button",{name,exact:true});
  const answer = page.getByRole("checkbox",{name:/Поверхность очищена/});
  const shot = async (name: string) => { await fit(page); await page.screenshot({path:info.outputPath(`${name}.png`)}); };
  const phaseField = (label:string) => page.getByLabel(new RegExp(`^Фото ${label}: `));
  async function upload(label: string) {
    const result = page.waitForResponse(r=>r.url().endsWith("/photos") && r.request().method()==="POST");
    await phaseField(label).setInputFiles(photo);
    expect((await result).ok()).toBe(true);
  }
  async function send() {
    await step("Отчёт").tap();
    const button=page.getByRole("button",{name:"Сдать работу",exact:true});
    await expect(button).toBeEnabled();
    await button.tap();
    const dialog=page.getByRole("dialog",{name:"Передать отчёт инженеру?"});
    await expect(dialog).toBeVisible();
    await shot("confirm");
    const response=page.waitForResponse(r=>r.url().endsWith("/submit")&&r.request().method()==="POST");
    await dialog.getByRole("button",{name:"Подтвердить сдачу"}).tap();
    const acknowledged=await response;
    expect(acknowledged.ok()).toBe(true);
    await expect(page.getByText("На проверке",{exact:true}).first()).toBeVisible();
    return (await acknowledged.json()).execution.id as string;
  }
  try {
    await signIn(page,"fixrate-demo-1@example.test");
    await page.locator(`a[href="${taskUrl}"]`).first().tap();
    await expect(page.getByText("Инструкция и безопасность",{exact:true})).toBeVisible();
    await shot("instruction");
    const start=page.getByRole("button",{name:"Приступить к работе"});
    await expect(start).toBeInViewport();
    await start.tap();
    await answer.tap({timeout:8000});
    await expect(answer).toBeChecked();
    await shot("checklist");

    await page.evaluate(()=>history.back());
    const leave=page.getByRole("dialog",{name:"Есть несохранённые изменения"});
    await expect(leave).toBeVisible();
    await leave.getByRole("button",{name:"Вернуться к отчёту"}).tap();
    await expect(answer).toBeChecked();

    await page.getByRole("button",{name:"Фото до и после",exact:true}).first().tap();
    await expect(step("Фото")).toHaveAttribute("aria-current","step");
    await expect(page.getByRole("button",{name:/^Снять фото до:/})).toBeVisible();
    await expect(page.locator('input[type=file][capture="environment"]').first()).toHaveCount(1);
    await field.setOffline(true);
    await phaseField("до").setInputFiles(photo);
    await expect(page.getByText("Не загружено",{exact:true})).toBeVisible();
    await step("Чек-лист").tap();
    await expect(answer).toBeChecked();
    await step("Фото").tap();
    await expect(page.getByText("Не загружено",{exact:true})).toBeVisible();
    await shot("photo-offline");
    await field.setOffline(false);
    const retried=page.waitForResponse(r=>r.url().endsWith("/photos")&&r.request().method()==="POST");
    await page.getByRole("button",{name:"Повторить",exact:true}).tap();
    expect((await retried).ok()).toBe(true);
    await upload("после");
    await expect(page.locator(".evidence-photo img")).toHaveCount(2);
    await shot("photos");

    const popup=field.waitForEvent("page");
    await page.getByRole("link",{name:/Спросить ИИ о фотографиях/}).tap();
    const assistant=await popup;
    await expect(assistant).toHaveURL(new RegExp(`/assistant\\?task=${runtimeId}`));
    await expect(assistant.getByRole("button",{name:"Что сфотографировать?",exact:true})).toBeVisible();
    await assistant.close();

    await step("Отчёт").tap();
    const comment=page.getByLabel("Что выполнено и какие замечания остались");
    await comment.fill("Учебная приёмка: первый отчёт");
    await step("Чек-лист").tap();
    await step("Отчёт").tap();
    await expect(comment).toHaveValue("Учебная приёмка: первый отчёт");
    await shot("readiness");
    const first=await send();
    await page.reload();
    await expect(page.getByText("На проверке",{exact:true}).first()).toBeVisible();
    const nextAction=page.locator('[aria-label="Следующее действие"]');
    await expect(nextAction.getByRole("link",{name:"Мои задания",exact:true})).toHaveAttribute("href","/executor/tasks");
    await expect(nextAction.getByRole("button",{name:/^Далее:/})).toHaveCount(0);

    await signIn(chief,"fixrate-demo-chief_engineer@example.test");
    await chief.goto(`/quality/${runtimeId}`);
    await chief.getByLabel(/Причина решения/).fill("Повторно зафиксируйте оборудование после проверки.");
    await chief.getByRole("button",{name:"Вернуть на доработку",exact:true}).tap();
    const returned=chief.waitForResponse(r=>r.url().endsWith("/review")&&r.request().method()==="POST");
    await chief.getByRole("dialog").getByRole("button",{name:"Вернуть на доработку",exact:true}).tap();
    expect((await returned).ok()).toBe(true);

    await page.reload();
    await expect(page.getByText("Повторно зафиксируйте оборудование после проверки.",{exact:true})).toBeVisible();
    await shot("rework");
    await page.getByRole("button",{name:"Начать новую попытку"}).tap();
    await expect(page.getByText("Попытка №2",{exact:true})).toBeVisible();
    await answer.tap({timeout:8000});
    await step("Фото").tap();
    await upload("до");
    await upload("после");
    expect(await send()).not.toBe(first);
    await shot("resubmitted");
  } finally {
    await Promise.all([field.close(),review.close()]);
  }
});
}

for (const [width, height] of [[320,568],[360,800],[390,844],[412,915],[430,932],[820,1180]]) {
  test(`field mobile ${width}×${height}: assigned work, navigation, calendar and support screens`, async ({ browser, browserName }, info) => {
    test.skip(!process.env.FIXRATE_TEST_PASSWORD, "Run with scripts/verify_web.py on an isolated fixture.");
    const context = await browser.newContext({
      baseURL: process.env.FIXRATE_BASE_URL, viewport: {width,height}, isMobile: true, hasTouch: true, reducedMotion: "reduce",
    });
    const page = await context.newPage();
    const snap = async (name: string) => {
      if (!auditOnly) {
        await expect(page.locator("main [data-workspace-loading]")).toHaveCount(0);
        await fit(page);
      }
      if (width===390 || width===320) await page.screenshot({ path: info.outputPath(`${browserName}-${width}-${name}.png`) });
    };
    try {
      await page.goto("/login");
      await expect(page.getByRole("button", {name:"Войти",exact:true})).toBeVisible();
      await snap("login");
      await page.getByLabel("Email",{exact:true}).fill("fixrate-demo-1@example.test");
      await page.getByLabel("Пароль",{exact:true}).fill(process.env.FIXRATE_TEST_PASSWORD!);
      await page.getByRole("button", {name:"Войти",exact:true}).tap();
      await expect(page).toHaveURL(/\/executor$/);
      if (auditOnly) {
        await expect(page.locator("main h1")).toBeVisible();
      } else {
        await expect(page.getByRole("heading",{name:"Мой день",exact:true})).toBeVisible();
        await expect(page.getByRole("link",{name:/Продолжить работу|Открыть задание|Открыть замечания/}).first()).toBeInViewport();
      }
      await snap("day");
      if (!auditOnly) {
        const nav = page.getByRole("navigation",{name:"Быстрые разделы"});
        await expect(nav.getByRole("link")).toHaveCount(4);
        await nav.getByRole("link",{name:"Задания",exact:true}).tap();
        await expect(page).toHaveURL(/\/executor\/tasks$/);
        await expect(page.getByRole("searchbox",{name:"Поиск заданий"})).toBeVisible();
        await nav.getByRole("link",{name:"Календарь",exact:true}).tap();
        await expect(page.getByRole("heading",{name:"Мой календарь"})).toBeVisible();
        await page.goBack();
        await expect(nav.getByRole("link",{name:"Задания",exact:true})).toHaveAttribute("aria-current","page");
        await nav.getByRole("link",{name:"Ещё",exact:true}).tap();
        await expect(page.getByRole("link",{name:/^Мои отчёты/})).toBeVisible();
        await snap("more");
      }
      for (const [name,path] of [
        ["tasks","/executor/tasks"], ["calendar","/calendar"], ["reports","/executor/reports"],
        ["shifts","/my-shifts"], ["equipment","/equipment"], ["profile","/profile"],
        ["instruction",taskUrl], ["assistant",`/assistant?task=${runtimeId}`],
      ]) {
        await page.goto(path);
        await expect(page.locator("main")).toBeVisible();
        await expect(page.locator("main h1").first()).toBeVisible();
        if (name==="instruction") {
          await expect(page.getByText("Инструкция и безопасность",{exact:true})).toBeVisible();
          if (!auditOnly) {
            await expect(page.getByRole("navigation",{name:"Быстрые разделы"})).toHaveCount(0);
            await expect(page.getByText("Инструкция и безопасность",{exact:true})).toBeInViewport();
          }
        }
        await snap(name);
      }
      await page.goto("/executor");
      await page.getByRole("button",{name:/Уведомления/}).tap();
      await expect(page.getByRole("heading",{name:"Уведомления"})).toBeVisible();
      await snap("inbox");
    } finally {
      await context.close();
    }
  });
}

test("field mobile queue: recover from API failure and search across 103 tasks", async ({browser},info)=>{
  test.skip(auditOnly || !process.env.FIXRATE_BASE_URL,"Requires the built SPA.");
  const context=await browser.newContext({
    viewport:{width:320,height:568},baseURL:process.env.FIXRATE_BASE_URL,isMobile:true,hasTouch:true,reducedMotion:"reduce",
  });
  const page=await context.newPage();
  const profile={name:"Учебный исполнитель",role:"executor",userId:"qa",siteId:"qa",siteName:"Учебный объект",timezone:"UTC"};
  const tasks=Array.from({length:103},(_,index)=>({
    id:`sample-${index}`, title:index===102?"Диагностика уникального регулирующего клапана":`Учебная работа ${index+1}`,
    equipmentName:"Насосная станция с длинным наименованием и внутренним номером участка",
    code:`ТО-${index+1}`,state:"assigned",assignees:[],scheduledStart:null,mandatoryDueDate:null,isOverdue:false,deadlineBreached:false,
  }));
  let fail=true;
  await page.route("**/api/**",route=>{
    const api=new URL(route.request().url()).pathname;
    if(api.endsWith("/auth/session"))return route.fulfill({json:{profile}});
    if(api.endsWith("/ui/tasks"))return fail?route.fulfill({status:503,json:{error:{message:"Internal test fixture"}}}):route.fulfill({json:tasks});
    return route.fulfill({json:[]});
  });
  try{
    await page.goto("/executor/tasks");
    await expect(page.getByText("Не удалось открыть задания",{exact:true})).toBeVisible();
    await expect(page.getByText("Internal test fixture",{exact:true})).toHaveCount(0);
    await page.screenshot({path:info.outputPath("queue-api-error.png")});
    fail=false;
    await page.getByRole("button",{name:"Повторить",exact:true}).tap();
    await expect(page.getByRole("article")).toHaveCount(25);
    await expect(page.getByRole("link",{name:tasks[102].title})).toHaveCount(0);
    await fit(page);
    await page.getByRole("searchbox",{name:"Поиск заданий"}).fill("регулирующего клапана");
    await expect(page.getByRole("article")).toHaveCount(1);
    await expect(page.getByRole("link",{name:tasks[102].title})).toHaveAttribute("href","/executor/tasks/sample-102");
    await page.reload();
    await expect(page.getByRole("searchbox",{name:"Поиск заданий"})).toHaveValue("регулирующего клапана");
    await fit(page);
  }finally{await context.close();}
});

// The write scenario changes the assigned QA task. Run it after read-only viewport coverage.
registerExecutionTest();
