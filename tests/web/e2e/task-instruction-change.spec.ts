import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

const M = "/api/v1/maintenance";

const cpuRates = process.env.FIXRATE_E2E_PROFILE === "1" ? [1, 4] : [1];
for (const { width, cpuRate } of cpuRates.flatMap(cpuRate => [1440, 390].map(width => ({width, cpuRate})))) {
  test(`issued replacement and started-order proposal/consent at ${width}px, CPU ×${cpuRate}`, async ({ page, browser, baseURL }) => {
    test.setTimeout(120_000);
    const password = process.env.FIXRATE_TEST_PASSWORD;
    test.skip(!password || !baseURL || !["127.0.0.1", "localhost"].includes(new URL(baseURL).hostname),
      "Нужен изолированный стенд verify.py");
    await page.setViewportSize({ width, height: 900 });
    const throttle = async (target: typeof page) => {
      if (cpuRate > 1) {
        const session = await target.context().newCDPSession(target);
        await session.send("Emulation.setCPUThrottlingRate", {rate: cpuRate});
      }
    };
    await throttle(page);
    await page.goto("/login");
    await page.getByLabel("Email", { exact: true }).fill("fixrate-demo-chief_engineer@example.test");
    await page.getByLabel("Пароль", { exact: true }).fill(password!);
    await page.getByRole("button", { name: "Войти", exact: true }).click();
    await expect(page).not.toHaveURL(/\/login$/);
    const cookie = (await page.context().cookies()).find(item => item.name === "fixrate_csrf");
    expect(cookie).toBeTruthy();
    const headers = { "X-CSRF-Token": cookie!.value };
    const post = (path: string, data?: object) => page.request.post(`${M}${path}`, { headers, data });
    const marker = randomUUID().slice(0, 8);
    const assetName = `Учебный стенд ${marker}`;
    const workerEmail = `assigned-${marker}@example.test`;
    const workerContext = await browser.newContext({ baseURL, viewport: { width, height: 900 } });
    try {
      const enrollment = await post("/management/enrollment");
      expect(enrollment.ok()).toBeTruthy();
      const { code } = await enrollment.json();
      const registered = await workerContext.request.post("/api/v1/auth/register", { data: {
        email: workerEmail, password, company_code: code, full_name: "Учебный исполнитель",
      } });
      expect(registered.status()).toBe(201);
      const roster = await page.request.get(`${M}/management/workforce`);
      const application = (await roster.json()).applications.find((row: {email: string}) => row.email === workerEmail);
      expect(application).toBeTruthy();
      const decision = await post(`/management/applications/${application.application_id}/decision`, {
        expected_revision: 1, role: "executor", is_active: true,
      });
      expect(decision.status()).toBe(200);
      const today = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Yekaterinburg", year: "numeric", month: "2-digit", day: "2-digit",
      }).format(new Date());
      const due = new Date(`${today}T12:00:00Z`);
      due.setUTCDate(due.getUTCDate() + 1);
      if (width === 390) due.setUTCMonth(due.getUTCMonth() + 1, 1);
      if (cpuRate > 1) due.setUTCMonth(due.getUTCMonth() + 2, 1);
      const day = due.toISOString().slice(0, 10);
      const lead = Math.round((due.getTime() - Date.parse(`${today}T12:00:00Z`)) / 86_400_000);
      const shift = await post(`/management/staff/${application.user_id}/shifts`, {
        label: "Учебная смена", pattern: { frequency: "day", anchor_date: day },
        valid_from: day, starts_local: "09:00", ends_local: "17:00",
      });
      expect(shift.status()).toBe(201);
      const catalog = await page.request.get(`${M}/management/catalog`);
      const { systems, equipment_types } = await catalog.json();
      const asset = await post("/equipment", {
        asset_code: `QA-${marker}`, name: assetName, system_id: systems[0].id, equipment_type_id: equipment_types[0].id,
      });
      expect(asset.status()).toBe(201);
      const { equipment_id } = await asset.json();
      const configuration = await post(`/equipment/${equipment_id}/service-configurations`, {
        code: `QA-${marker}`, title: "Контроль версии", instructions: "Выполнить осмотр.",
        maintenance_type: "ТО2", pattern: { frequency: "dates", anchor_date: day, dates: [day], weekend_policy: "none" },
        valid_from: today, crew_size: 1, norm_value: "1.000", norm_unit: "person_hour",
        duration_minutes: 60, qualification_ids: [], checklist: [{ text: "Проверить маркировку" }],
        allowed_lead_days: lead, enabled: true, methodology_ref: "TEST ONLY: browser fixture",
      });
      expect(configuration.status()).toBe(201);
      const { operation_id } = await configuration.json();
      const draft = { title: "Порядок маркировки", operation_ids: [operation_id], equipment_id,
        document_type: "procedure", content: "Записать код А-47.", request_id: randomUUID() };
      const saved = await post("/technical-instructions", draft);
      expect(saved.status()).toBe(201);
      const doc = `/technical-instructions/${(await saved.json()).document_id}`;
      expect((await post(`${doc}/approve`, { expected_revision: 1 })).status()).toBe(200);
      const month = { year: due.getUTCFullYear(), month: due.getUTCMonth() + 1 };
      const calendar = await page.request.get(`${M}/ui/calendar/preview`, { params: month });
      expect(calendar.status()).toBe(200);
      const generated = await post("/calendar/generate", {
        ...month, preview_token: (await calendar.json()).generationToken, idempotency_key: randomUUID(),
      });
      expect(generated.status()).toBe(200);
      const issued = (await generated.json()).items.find((row: { equipmentName: string }) => row.equipmentName === assetName);
      expect(issued).toBeTruthy();
      const taskId: string = issued.taskId;
      const selected = await post(`/tasks/${taskId}/assignment-preview`, {
        expected_revision: 1, start_local: `${day}T09:00`, end_local: `${day}T17:00`,
        executor_ids: [application.user_id], individual_only: true,
      });
      expect(selected.status()).toBe(200);
      const assignment = await selected.json();
      expect(assignment.status).toBe("ok");
      expect((await post(`/tasks/${taskId}/assign`, assignment.command)).status()).toBe(200);
      expect((await post(`${doc}/revisions`, {
        ...draft, request_id: randomUUID(), expected_revision: 1, content: "Записать код Б-13.",
      })).status()).toBe(201);
      expect((await post(`${doc}/approve`, { expected_revision: 2 })).status()).toBe(200);
      const executorLogin = await workerContext.request.post("/api/v1/auth/login", {data: { email: workerEmail, password }});
      expect(executorLogin.status()).toBe(200);
      const executor = await workerContext.newPage();
      await throttle(executor);
      await executor.goto(`/executor/tasks/${taskId}`);
      const openInstructions = () => executor.getByText("Утверждённые документы по наряду", { exact: true }).click();
      await openInstructions();
      await executor.getByRole("button", { name: "Порядок маркировки · ред. 1" }).click();
      await expect(executor.getByText("Записать код А-47.", {exact: true})).toBeVisible();

      await page.goto(`/tasks/${taskId}`);
      const compare = page.getByRole("button", { name: "Сверить редакции инструкций" });
      await expect(compare).toBeVisible();
      const started = performance.now();
      await compare.click();
      const next = page.getByRole("button", { name: "Порядок маркировки · ред. 2" });
      await expect(next).toBeVisible();
      const previewMs = Math.round(performance.now() - started);
      await next.click();
      await expect(page.getByText("Записать код Б-13.", {exact: true})).toBeVisible();
      const reason = page.getByLabel("Основание замены");
      const apply = page.getByRole("button", { name: "Подтвердить замену инструкций" });
      await expect(apply).toBeDisabled();
      await reason.evaluate(input => input.addEventListener("input", () => {
        const at = performance.now();
        requestAnimationFrame(() => { input.dataset.qaInputFrame = (performance.now() - at).toFixed(1); });
      }, { once: true }));
      await reason.fill("Утверждена актуальная маркировка");
      await expect(reason).toHaveAttribute("data-qa-input-frame", /^\d+\.\d$/);
      const inputMs = await reason.getAttribute("data-qa-input-frame");
      const scrollable = await page.evaluate(() => {
        window.scrollTo(0, 0);
        return document.documentElement.scrollHeight > innerHeight;
      });
      if (scrollable) {
        await page.mouse.move(width / 2, 530);
        await page.mouse.wheel(0, 350);
        await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(0);
      }
      const savedAt = performance.now();
      const confirmation = page.waitForResponse(r => r.request().method() === "POST" &&
        new URL(r.url()).pathname === `${M}/tasks/${taskId}/instruction-change/confirm`);
      await apply.click();
      const recorded = await confirmation;
      expect(recorded.status()).toBe(200);
      expect((await recorded.json()).items.map((row: {revision: number}) => row.revision)).toEqual([2]);
      await expect(page.getByText("Редакции обновлены. Исполнители получили уведомление.")).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();
      console.log(`issued instruction change (${width}px): preview ${previewMs} ms, input→rAF ${inputMs} ms, wheel ${scrollable}, confirm ${Math.round(performance.now() - savedAt)} ms`);

      const issuedRead = executor.waitForResponse(r => r.request().method() === "GET" &&
        new URL(r.url()).pathname === `${M}/tasks/${taskId}/instructions`, {timeout: 9000});
      await executor.reload();
      const issuedView = await issuedRead;
      expect(issuedView.status()).toBe(200);
      expect((await issuedView.json()).items.map((row: {revision: number}) => row.revision)).toEqual([2]);
      const issuedButton = executor.getByRole("button", { name: "Порядок маркировки · ред. 2" });
      const details = executor.getByText("Утверждённые документы по наряду", {exact: true}).locator("..");
      await expect(details).toHaveJSProperty("open", true);
      await expect(issuedButton).toBeVisible();
      await issuedButton.click();
      await expect(executor.getByText("Записать код Б-13.", {exact: true})).toBeVisible();
      const notifications = await executor.request.get(`${M}/notifications`);
      expect((await notifications.json()).filter((item: { taskId: string; message: string }) =>
        item.taskId === taskId && item.message === "Изменены инструкции назначенного ТО")).toHaveLength(1);

      const plans = await page.request.get(`${M}/plans`, {params: month});
      expect(plans.status()).toBe(200);
      const plan = (await plans.json()).filter((row:{status:string}) => row.status === "draft")
        .sort((a:{revision:number},b:{revision:number}) => b.revision - a.revision)[0];
      expect(plan).toBeTruthy();
      const approved = await post(`/plans/${plan.id}/approve`, {expected_revision: plan.revision, reason: "TEST ONLY: consent"});
      expect(approved.status(), await approved.text()).toBe(200);
      const taskPath = `${M}/ui/tasks/${taskId}`;
      const instrPath = `${M}/tasks/${taskId}/instructions`;
      const workerHeaders = { "X-CSRF-Token": (await workerContext.cookies()).find(item => item.name === "fixrate_csrf")!.value };
      const assignedBundle = await (await executor.request.get(taskPath)).json();
      const startedAttempt = await executor.request.post(`${M}/tasks/${taskId}/start`, {headers:workerHeaders,
        data:{expected_revision:assignedBundle.task.revision}});
      expect(startedAttempt.status(), await startedAttempt.text()).toBe(200);
      const bundle = await startedAttempt.json();
      const proposalPath = `/tasks/${taskId}/instruction-change/proposals`;
      const publish = async (revision:number, content:string) => {
        const saved = await post(`${doc}/revisions`, { ...draft, request_id:randomUUID(), expected_revision:revision-1, content });
        expect(saved.status(), await saved.text()).toBe(201);
        expect((await post(`${doc}/approve`, {expected_revision:revision})).status()).toBe(200);
      };
      await page.reload();
      const engineering = page.getByRole("region", { name: "Инструкции начатого наряда" });
      const compareStarted = () => engineering.getByRole("button", { name: /^(Сверить|Перечитать) редакции/ }).click();
      await compareStarted();
      await expect(engineering.getByText("Закреплённые инструкции уже совпадают с актуальными.")).toBeVisible();
      const submitProposal = () => engineering.getByRole("button", { name: "Отправить предложение" });
      await expect(submitProposal()).toHaveCount(0);

      const forbidden = await executor.request.post(`${M}${proposalPath}`, { headers: workerHeaders,
        data: { expected_revision: bundle.task.revision, execution_id: bundle.execution.id,
          reason: "Недопустимое предложение", request_id: randomUUID() } });
      expect(forbidden.status()).toBe(403);
      await expect(executor.getByRole("button", { name: "Отправить предложение" })).toHaveCount(0);
      const reader = await browser.newContext({ baseURL });
      try {
        expect((await reader.request.post("/api/v1/auth/login", { data: {
          email: "fixrate-demo-engineer@example.test", password,
        } })).status()).toBe(200);
        expect((await reader.request.get(`${M}${proposalPath}/preview`)).status()).toBe(403);
        const readOnly = await reader.newPage();
        await readOnly.goto(`/tasks/${taskId}`);
        await expect(readOnly.getByRole("heading", { name: "Параметры задания" })).toBeVisible();
        await expect(readOnly.getByRole("region", { name: "Инструкции начатого наряда" })).toHaveCount(0);
      } finally {
        await reader.close();
      }

      const awaitProposal = () => page.waitForResponse(r => r.request().method() === "POST" &&
        new URL(r.url()).pathname === `${M}${proposalPath}`);
      const propose = async (revision: number, text: string, reason: string, alreadyCompared = false) => {
        if (!alreadyCompared) await compareStarted();
        await engineering.getByRole("button", {name:"Порядок маркировки · ред. 2"}).click();
        await expect(engineering.getByText("Записать код Б-13.", {exact:true})).toBeVisible();
        await engineering.getByRole("button", { name: `Порядок маркировки · ред. ${revision}` }).click();
        await expect(engineering.getByText(text, {exact:true})).toBeVisible();
        const field = engineering.getByLabel("Основание изменения");
        await field.evaluate(input => input.addEventListener("input", () => {
          const at = performance.now();
          requestAnimationFrame(() => { input.dataset.inputFrame = (performance.now()-at).toFixed(1); });
        }, {once:true}));
        await field.fill(reason);
        await expect(field).toHaveAttribute("data-input-frame", /^\d+\.\d$/);
        const inputMs = await field.getAttribute("data-input-frame");
        if (alreadyCompared) {
          const outdated = awaitProposal();
          await publish(revision + 1, "Записать код Д-75.");
          await submitProposal().click();
          expect((await outdated).status()).toBe(409);
          await expect(engineering.getByRole("alert")).toContainText("Сверьте редакции заново");
          await compareStarted();
          await expect(field).toHaveValue(reason);
          revision += 1;
          await engineering.getByRole("button", { name:`Порядок маркировки · ред. ${revision}` }).click();
          await expect(engineering.getByText("Записать код Д-75.", {exact:true})).toBeVisible();
        }
        const at = performance.now();
        const pending = awaitProposal();
        await submitProposal().click();
        const result = await pending;
        expect(result.status(), await result.text()).toBe(201);
        const proposal = await result.json();
        expect(proposal).toMatchObject({ execution_id: bundle.execution.id, expected_revision: bundle.task.revision,
          status: "pending", reason, after: [{ revision }] });
        await expect(engineering.getByRole("status")).toContainText("Предложение отправлено");
        await expect(submitProposal()).toHaveCount(0);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();
        console.log(`engineering proposal (${width}px, CPU ×${cpuRate}): input→rAF ${inputMs} ms, confirm→receipt ${Math.round(performance.now()-at)} ms`);
        return proposal;
      };
      await publish(3, "Записать код В-29.");
      const stale = await propose(3, "Записать код В-29.", "Уточнён код промежуточной редакции");
      expect((await (await executor.request.get(instrPath)).json()).items[0].revision).toBe(2);
      expect((await (await executor.request.get(taskPath)).json()).execution).toEqual(bundle.execution);
      const noticesBeforeConsent = await (await executor.request.get(`${M}/notifications`)).json();
      expect(noticesBeforeConsent.filter((item: {instructionProposalId?: string}) =>
        item.instructionProposalId === stale.proposal_id)).toHaveLength(1);
      await executor.reload();
      await executor.getByRole("button", {name:/^Уведомления/}).click();
      const notice = executor.getByRole("dialog",{name:"Уведомления"}).getByRole("link",{name:"Открыть предложение"});
      const reviewAt = performance.now();
      await notice.click();
      const comparison = executor.getByRole("region",{name:"Сравнение редакций"});
      await expect(comparison.getByText("Основание: Уточнён код промежуточной редакции")).toBeVisible();
      const reviewMs = Math.round(performance.now()-reviewAt);
      const proposalUrl = `${baseURL}/executor/tasks/${taskId}?instruction_proposal=${stale.proposal_id}`;
      await expect(executor).toHaveURL(proposalUrl);
      await executor.goBack();
      await expect(executor).not.toHaveURL(/instruction_proposal/);
      await executor.goForward();
      await expect(comparison).toBeVisible();
      await executor.reload();
      await expect(comparison).toBeVisible();
      await executor.getByRole("button", { name: width <= 899 ? "Отчёт" : "Итоговый отчёт", exact: true }).click();
      const comment = executor.getByLabel("Что выполнено и какие замечания остались");
      await comment.evaluate(input => input.addEventListener("input", () => {
        const at = performance.now();
        requestAnimationFrame(() => { input.dataset.inputFrame = (performance.now()-at).toFixed(1); });
      }, {once:true}));
      await comment.fill("Комментарий сохранён после сверки");
      await expect(comment).toHaveAttribute("data-input-frame", /^\d+\.\d$/);
      const typingMs = await comment.getAttribute("data-input-frame");
      const consent = comparison.getByRole("button",{name:"Подтвердить предложение"});
      const reviewed = comparison.getByLabel("Я сверил действующие и предлагаемые редакции");
      const showTexts = async (proposedRevision:number, proposedText:string) => {
        const at = performance.now();
        await comparison.getByRole("button",{name:"Порядок маркировки · ред. 2"}).click();
        await comparison.getByRole("button",{name:`Порядок маркировки · ред. ${proposedRevision}`}).click();
        await expect(comparison.getByText("Записать код Б-13.", {exact:true})).toBeVisible();
        await expect(comparison.getByText(proposedText, {exact:true})).toBeVisible();
        return Math.round(performance.now()-at);
      };
      const textMs = await showTexts(3,"Записать код В-29.");
      await expect(consent).toBeDisabled();
      await reviewed.check();
      await publish(4,"Записать код Г-64.");
      const awaitConsent = (proposalId:string) => executor.waitForResponse(r=>r.request().method()==="POST" &&
        new URL(r.url()).pathname === `${M}${proposalPath}/${proposalId}/confirm`);
      const rejected = awaitConsent(stale.proposal_id);
      await consent.click();
      expect((await rejected).status()).toBe(409);
      await expect(comparison.getByRole("alert")).toContainText("Предложение устарело");
      await expect(consent).toBeDisabled();
      await expect(comment).toHaveValue("Комментарий сохранён после сверки");
      const pinned = await (await executor.request.get(instrPath)).json();
      expect(pinned.items.map((row:{revision:number})=>row.revision)).toEqual([2]);
      expect((await (await executor.request.get(taskPath)).json()).execution).toEqual(bundle.execution);

      await compareStarted();
      const nextProposal = await propose(4, "Записать код Г-64.", "Окончательная редакция инструкции", true);
      await executor.getByRole("button",{name:"К списку предложений"}).click();
      await executor.getByRole("button",{name:"Сравнить редакции · Ожидает согласия"}).click();
      await expect(executor).toHaveURL(new RegExp(`instruction_proposal=${nextProposal.proposal_id}$`));
      await showTexts(5,"Записать код Д-75.");
      await reviewed.check();
      const accepted = awaitConsent(nextProposal.proposal_id);
      await consent.click();
      const acceptance = await accepted;
      expect(acceptance.status()).toBe(200);
      const receipt = await acceptance.json();
      await expect(comparison.getByRole("status")).toContainText("Новые инструкции подтверждены");
      await expect(comment).toHaveValue("Комментарий сохранён после сверки");
      expect((await (await executor.request.get(taskPath)).json()).execution).toEqual(bundle.execution);
      const savedReport = executor.waitForResponse(r=>r.request().method()==="PUT" &&
        new URL(r.url()).pathname === `${M}/tasks/${taskId}/report`);
      await executor.getByRole("button",{name:"Сохранить",exact:true}).click();
      const savedDraft = await savedReport;
      expect(savedDraft.status()).toBe(200);
      expect(savedDraft.request().postDataJSON().expected_revision).toBe(receipt.revision);
      const finishedBundle = await (await executor.request.get(taskPath)).json();
      expect(finishedBundle.execution.narrative).toBe("Комментарий сохранён после сверки");
      expect(finishedBundle.execution.state).toBe("draft");
      expect((await (await executor.request.get(instrPath)).json()).items[0].revision).toBe(5);
      await executor.evaluate(() => window.scrollTo(0,0));
      await executor.mouse.move(width/2,530);
      await executor.mouse.wheel(0,350);
      await expect.poll(() => executor.evaluate(() => scrollY)).toBeGreaterThan(0);
      expect(await executor.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();
      console.log(`started instruction consent (${width}px): notification→comparison ${reviewMs} ms, texts ${textMs} ms, input→rAF ${typingMs} ms, wheel true`);
    } finally {
      await workerContext.close();
    }
  });
}
