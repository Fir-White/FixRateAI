import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

const M = "/api/v1/maintenance";
const point = "Проверить маркировку";

function csrf(cookies: { name: string; value: string }[]) {
  const token = cookies.find(cookie => cookie.name === "fixrate_csrf");
  if (!token) throw new Error("Missing test session CSRF");
  return { "X-CSRF-Token": token.value };
}

async function syntheticPng(page: Page, seed: number) {
  const data = await page.evaluate(initial => {
    let state = initial;
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 384;
    const ctx = canvas.getContext("2d")!;
    const image = ctx.createImageData(384, 384);
    for (let offset = 0; offset < image.data.length; offset += 4) {
      state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
      const lightness = 20 + (state >>> 24) % 216;
      image.data.set([lightness, lightness, lightness, 255], offset);
    }
    ctx.putImageData(image, 0, 0);
    return canvas.toDataURL("image/png").split(",")[1];
  }, seed);
  return Buffer.from(data, "base64");
}

for (const width of [1440, 390]) {
  test(`правило, уникальные фото и сдача на ${width}px`, async ({ page, browser, baseURL }) => {
    const liveVision = process.env.FIXRATE_E2E_DRAFT_VISION === "1";
    const cpuRate = process.env.FIXRATE_E2E_PHOTO_CPU4 === "1" ? 4 : 1;
    if (liveVision || cpuRate > 1) test.setTimeout(120_000);
    const throttle = async (tab: Page) => {
      if (cpuRate === 1) return;
      const session = await tab.context().newCDPSession(tab);
      await session.send("Emulation.setCPUThrottlingRate", {rate:cpuRate});
    };
    const password = process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!password || !baseURL || !["127.0.0.1", "localhost"].includes(new URL(baseURL).hostname),
      "Нужен локальный стенд verify.py");
    await page.setViewportSize({width, height: 900});
    await throttle(page);
    const chief = await page.request.post("/api/v1/auth/login", {data: {email: "fixrate-demo-chief_engineer@example.test", password}});
    expect(chief.status()).toBe(200);
    const headers = csrf(await page.context().cookies());
    const post = (path: string, data?: object) => page.request.post(`${M}${path}`, {headers, data});
    const marker = randomUUID().slice(0, 8);
    const assetName = `Учебный насос ${marker}`;
    const workerEmail = `photo-${marker}@example.test`;
    const worker = await browser.newContext({baseURL, viewport: {width, height:900}, reducedMotion:"reduce"});
    try {
      const enrollment = await post("/management/enrollment");
      expect(enrollment.status()).toBe(200);
      const registration = await worker.request.post("/api/v1/auth/register", {data: {
        email: workerEmail, password, company_code: (await enrollment.json()).code, full_name: "Учебный исполнитель",
      }});
      expect(registration.status()).toBe(201);
      const roster = await page.request.get(`${M}/management/workforce`);
      const application = (await roster.json()).applications.find((row: {email:string}) => row.email === workerEmail);
      expect(application).toBeTruthy();
      expect((await post(`/management/applications/${application.application_id}/decision`, {
        expected_revision: 1, role: "executor", is_active: true,
      })).status()).toBe(200);
      const today = new Intl.DateTimeFormat("en-CA", {timeZone:"Asia/Yekaterinburg",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
      const next = new Date(`${today}T12:00:00Z`);
      next.setUTCDate(next.getUTCDate() + 1);
      // The two profiles share a disposable site; one approved plan is allowed per month.
      if (width === 390) next.setUTCMonth(next.getUTCMonth()+1,1);
      const day = next.toISOString().slice(0, 10);
      const lead = Math.round((next.getTime()-Date.parse(`${today}T12:00:00Z`))/86_400_000);
      expect((await post(`/management/staff/${application.user_id}/shifts`, {
        label:"Учебная смена",pattern:{frequency:"day",anchor_date:day},valid_from:day,starts_local:"09:00",ends_local:"17:00",
      })).status()).toBe(201);
      const {systems,equipment_types} = await (await page.request.get(`${M}/management/catalog`)).json();
      const asset = await post("/equipment", {asset_code:`PHOTO-${marker}`,name:assetName,system_id:systems[0].id,equipment_type_id:equipment_types[0].id});
      expect(asset.status()).toBe(201);
      const {equipment_id:id} = await asset.json();
      const configurations = `/equipment/${id}/service-configurations`;
      const configuration = {
        code:`PHOTO-${marker}`,title:"Осмотр маркировки",instructions:"Осмотреть маркировку.",maintenance_type:"ТО2",
        pattern:{frequency:"dates",anchor_date:today,dates:[day],weekend_policy:"none"},valid_from:today,
        crew_size:1,norm_value:"1.000",norm_unit:"person_hour",duration_minutes:60,checklist:[{text:point,photo_required:true,visual_verifiability:"visible"}],
        allowed_lead_days:lead,enabled:true,methodology_ref:"TEST ONLY: photo policy",
      };
      const initial = await post(configurations, configuration);
      expect(initial.status(), await initial.text()).toBe(201);

      await page.goto(`/settings/equipment?equipment=${id}`);
      await page.getByRole("button",{name:"Настроить",exact:true}).click();
      await page.getByText("Чек-лист исполнения",{exact:true}).click();
      await page.getByLabel("Фотофиксация, пункт 1").selectOption("minimums");
      await page.getByRole("button",{name:"Сохранить обслуживание",exact:true}).click();
      const minimum = page.getByLabel("Минимум фото до, пункт 1");
      await expect(minimum).toBeFocused();
      await minimum.evaluate(input => input.addEventListener("input", () => {
        const at = performance.now();
        requestAnimationFrame(() => { input.dataset.inputFrame = (performance.now()-at).toFixed(1); });
      }, {once:true}));
      await minimum.fill("2");
      await expect(minimum).toHaveAttribute("data-input-frame", /^\d+\.\d$/);
      const inputMs = await minimum.getAttribute("data-input-frame");
      await page.getByText("Ракурс и пояснение",{exact:true}).click();
      await page.getByLabel("Ракурс, пункт 1").fill("side");
      await page.getByLabel("Что должно быть видно, пункт 1").fill("Виден шильдик");
      const saving = page.waitForResponse(r=>r.request().method()==="PUT"&&new URL(r.url()).pathname.includes(configurations));
      await page.getByRole("button",{name:"Сохранить обслуживание",exact:true}).click();
      const saved = await saving;
      expect(saved.status(), await saved.text()).toBe(200);
      const policy = {before:2,after:0,view_key:"side",view_note:"Виден шильдик"};
      expect((await saved.json()).checklist[0].photo_policy).toEqual(policy);
      const snapshot = page.getByRole("region",{name:"Сохранённая версия регламента"});
      await expect(snapshot).toContainText("Виден шильдик");
      await expect(page).toHaveURL(/operation_binding=/);
      await page.reload();
      await expect(snapshot).toContainText("Ракурс: side");
      await page.goBack();
      await expect(page).not.toHaveURL(/operation_binding=/);
      await page.goForward();
      await expect(snapshot).toContainText("до — 2, после — 0");
      const scrollbar = await page.evaluate(() => { window.scrollTo(0,0); return document.documentElement.scrollHeight > innerHeight; });
      expect(scrollbar).toBe(true);
      await page.mouse.move(width / 2, 540);
      await page.mouse.wheel(0, 360);
      await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(0);
      expect(await page.evaluate(()=>document.documentElement.scrollWidth > innerWidth)).toBe(false);

      const period = {year:next.getUTCFullYear(),month:next.getUTCMonth()+1};
      const calendar = await page.request.get(`${M}/ui/calendar/preview`, {params:period});
      expect(calendar.status()).toBe(200);
      const generated = await post("/calendar/generate", {...period,preview_token:(await calendar.json()).generationToken,idempotency_key:randomUUID()});
      expect(generated.status(), await generated.text()).toBe(200);
      const taskId: string = (await generated.json()).items.find((row:{equipmentName:string})=>row.equipmentName===assetName)?.taskId;
      expect(taskId).toBeTruthy();
      const listing = await page.request.get(`${M}/plans`, {params:period});
      const plan = (await listing.json()).filter((row:{status:string})=>row.status==="draft").sort((a:{revision:number},b:{revision:number})=>b.revision-a.revision)[0];
      expect(plan).toBeTruthy();
      const approved = await post(`/plans/${plan.id}/approve`, {expected_revision:plan.revision,reason:"TEST ONLY: photo policy"});
      expect(approved.status(), await approved.text()).toBe(200);
      const schedule = await post(`/tasks/${taskId}/assignment-preview`, {
        expected_revision:1,start_local:`${day}T09:00`,end_local:`${day}T17:00`,executor_ids:[application.user_id],individual_only:true,
      });
      expect(schedule.status(), await schedule.text()).toBe(200);
      const assignment = await schedule.json();
      expect(assignment.status, JSON.stringify(assignment)).toBe("ok");
      expect((await post(`/tasks/${taskId}/assign`,assignment.command)).status()).toBe(200);
      expect((await worker.request.post("/api/v1/auth/login",{data:{email:workerEmail,password}})).status()).toBe(200);
      const workerHeaders = csrf(await worker.cookies());
      expect((await worker.request.post(`${M}${configurations}`, {headers:workerHeaders,data:{
        ...configuration, code:`FORBIDDEN-${marker}`,
      }})).status()).toBe(403);
      const executor = await worker.newPage();
      await throttle(executor);
      const advicePath = `${M}/tasks/${taskId}/draft-photo-advice`;
      const adviceUrl = (url: URL) => url.pathname === advicePath;
      let adviceCalls = 0;
      executor.on("request", request => { if (adviceUrl(new URL(request.url()))) adviceCalls++; });
      await executor.goto(`/executor/tasks/${taskId}`);
      const started = executor.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith(`/tasks/${taskId}/start`));
      await executor.getByRole("button",{name:"Приступить к работе"}).click();
      const start = await started;
      expect(start.status(), await start.text()).toBe(200);
      const bundle = await start.json();
      expect(bundle.execution.checklist[0].photoPolicy).toEqual(policy);
      const actual = await worker.request.put(`${M}/tasks/${taskId}/report`, {headers:workerHeaders,data:{
        expected_revision:bundle.task.revision,narrative:"",answers:{[bundle.execution.checklist[0].id]:"done"},
        actual:{started_at:new Date(Date.now()-120_000).toISOString(),performed_at:new Date(Date.now()-60_000).toISOString(),person_hours:"0.100"},readings:[],
      }});
      expect(actual.status(), await actual.text()).toBe(200);
      await executor.reload();
      const photoStep = executor.getByRole("button",{name:width===390?"Фото":"Добавить фотографии",exact:true});
      const at = performance.now();
      await photoStep.click();
      await expect(executor.getByText("До: 0 из 2 засчитано")).toBeVisible();
      await expect(executor.getByRole("button",{name:/Проверить кадр/})).toHaveCount(0);
      const transitionMs = Math.round(performance.now()-at);
      const file = executor.getByLabel(/^Фото до: Проверить маркировку/);
      const first = await syntheticPng(executor, 1);
      const second = await syntheticPng(executor, 2);
      const upload = async (name:string,buffer:Buffer,expected:number) => {
        const request = executor.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith(`/tasks/${taskId}/photos`));
        const checked = executor.waitForResponse(r=>r.request().method()==="GET"&&new URL(r.url()).pathname.endsWith(`/tasks/${taskId}/acceptance-evidence`));
        await file.setInputFiles({name,mimeType:"image/png",buffer});
        const response = await request;
        expect(response.status(), await response.text()).toBe(200);
        const result = await checked;
        expect(result.status(), await result.text()).toBe(200);
        const receipt = await result.json();
        const updated = await response.json();
        expect(receipt.revision).toBe(updated.task.revision);
        expect(receipt.photo_requirements[0].counts).toEqual({before:expected,after:0});
        return {updated, receipt};
      };
      const initialFrame = await upload("before-a.png",first,1);
      const counted = executor.getByText("До: 1 из 2 засчитано");
      await expect(counted).toBeVisible();
      const command = {expected_revision:initialFrame.updated.task.revision,
        execution_id:initialFrame.updated.execution.id, photo_id:initialFrame.updated.execution.photos[0].id};
      const adviceButton = executor.getByRole("button",{name:/^Проверить кадр:/});
      const waitForAdvice = () => executor.waitForResponse(r=>adviceUrl(new URL(r.url()))&&r.request().method()==="POST", {timeout:65_000});
      expect(adviceCalls).toBe(0);
      await executor.route(adviceUrl, route=>route.fulfill({status:503,json:{
        detail:"LOCAL_VISION_CONFIGURATION_INVALID",error:{code:"LOCAL_VISION_CONFIGURATION_INVALID"},
      }}),{times:1});
      const failed = waitForAdvice();
      await adviceButton.click();
      expect((await failed).status()).toBe(503);
      await expect(executor.getByText("Локальная модель не настроена. Можно продолжить отчёт без подсказки.")).toBeVisible();

      // The default path is deterministic; the release check exercises the same
      // requests against an installed, pinned Ollama without changing DB fixtures.
      let release!: () => void;
      const releaseResponse = new Promise<void>(resolve => { release = resolve; });
      let showPending!: () => void;
      const pendingObserved = new Promise<void>(resolve => { showPending = resolve; });
      let signalHeld!: (status: number) => void;
      const heldResponse = new Promise<number>(resolve => { signalHeld = resolve; });
      let hold = false;
      await executor.route(adviceUrl, async route => {
        const waiting = hold;
        const upstream = liveVision ? await route.fetch({timeout:60_000}) : undefined;
        if (waiting) {
          signalHeld(upstream?.status() ?? 200);
          await releaseResponse;
        } else {
          await pendingObserved;
        }
        if (upstream) return route.fulfill({response:upstream});
        return route.fulfill({json:{
          scope:"draft_advice",taskId,taskRevision:command.expected_revision,executionId:command.execution_id,
          photoId:command.photo_id,status:"uncertain",observation:"Видны детали корпуса.",errorCode:null,
          modelRef:"ollama:fixture",limitations:["Не подтверждает выполнение."],
        }});
      });
      const insight = waitForAdvice();
      const clickAt = performance.now();
      await executor.getByRole("button",{name:/^Повторить проверку кадра:/}).click();
      try {
        await expect(executor.getByText("Проверяем кадр локальной моделью…")).toBeVisible();
      } finally {
        showPending();
      }
      const pendingMs = Math.round(performance.now()-clickAt);
      const result = await insight;
      expect(result.status()).toBe(200);
      expect(result.request().postDataJSON()).toEqual(command);
      const observation = await result.json();
      expect(observation.status, observation.errorCode).toBe("uncertain");
      expect(observation.modelRef).toMatch(/^ollama:/);
      expect(observation.observation.trim().length).toBeGreaterThan(0);
      await expect(executor.getByText(observation.observation,{exact:true})).toBeVisible();
      await expect(counted).toBeVisible();
      const afterAdvice = await worker.request.get(`/api/v1/assistant/workspace/tasks/${taskId}/acceptance-evidence`, {
        params:{expected_revision:command.expected_revision,execution_id:command.execution_id},
      });
      expect(afterAdvice.status()).toBe(200);
      expect(await afterAdvice.json()).toEqual(initialFrame.receipt);

      const insightMs = Math.round(performance.now()-clickAt);
      hold = true;
      const obsolete = waitForAdvice();
      try {
        await adviceButton.click();
        expect(await heldResponse).toBe(200);
        const duplicate = await upload("before-copy.png",first,1);
        expect(duplicate.updated.task.revision).toBeGreaterThan(command.expected_revision);
        await expect(counted).toBeVisible();
        await expect(executor.getByText("Проверяем кадр локальной моделью…")).toHaveCount(0);
      } finally {
        release();
      }
      const late = await obsolete;
      expect(late.status()).toBe(200);
      const lateBody = await late.json();
      expect(lateBody.taskRevision).toBe(command.expected_revision);
      expect(lateBody.status).toBe("uncertain");
      await executor.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
      await expect(executor.getByText("ИИ-подсказка по кадру",{exact:true})).toHaveCount(0);
      await expect(counted).toBeVisible();
      expect(adviceCalls).toBe(3);
      await executor.evaluate(() => window.scrollTo(0,0));
      await executor.mouse.move(width/2,540);
      await executor.mouse.wheel(0,360);
      await expect.poll(() => executor.evaluate(() => scrollY)).toBeGreaterThan(0);
      await expect(executor.locator(".evidence-photo img")).toHaveCount(2);
      await expect(executor.getByText("До: 1 из 2 засчитано")).toBeVisible();
      await executor.getByRole("button",{name:width===390?"Отчёт":"Итоговый отчёт",exact:true}).click();
      await expect(executor.getByRole("button",{name:"Сдать работу",exact:true})).toBeDisabled();
      const narrative = executor.getByLabel("Что выполнено и какие замечания остались");
      await narrative.fill("Маркировка сверена");
      await photoStep.click();
      await upload("before-b.png",second,2);
      await expect(executor.getByText("До: 2 из 2 засчитано")).toBeVisible();
      expect(await executor.evaluate(()=>document.documentElement.scrollWidth > innerWidth)).toBe(false);
      await executor.getByRole("button",{name:width===390?"Отчёт":"Итоговый отчёт",exact:true}).click();
      await expect(narrative).toHaveValue("Маркировка сверена");
      await executor.getByRole("button",{name:"Сдать работу",exact:true}).click();
      const submitting = executor.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith(`/tasks/${taskId}/submit`));
      await executor.getByRole("button",{name:"Подтвердить сдачу"}).click();
      const submitted = await submitting;
      expect(submitted.status(), await submitted.text()).toBe(200);
      expect((await submitted.json()).execution.photos).toHaveLength(3);
      await expect(executor.getByText("На проверке",{exact:true}).first()).toBeVisible();
      await photoStep.click();
      await expect(executor.getByRole("button",{name:/Проверить кадр/})).toHaveCount(0);
      expect(adviceCalls).toBe(3);
      console.log(`photo policy ${width}px: settings input→rAF ${inputMs} ms, photo step→server counts ${transitionMs} ms, native wheel true`);
      console.log(`draft photo ${width}px CPU×${cpuRate}: ${liveVision?"real Ollama":"controlled response"}, click→pending ${pendingMs} ms, insight ${insightMs} ms, obsolete ignored, native wheel true`);
    } finally {
      await worker.close();
    }
  });
}
