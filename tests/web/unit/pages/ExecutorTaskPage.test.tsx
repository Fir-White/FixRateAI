import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { ExecutorTaskPage } from "@/pages/ExecutorTaskPage";
import { maintenanceApi, type TaskBundle } from "@/shared/api/maintenance";
import { request } from "@/shared/api/request";
import { demoTasks } from "@/shared/mocks/data";
import * as workspace from "@/shared/lib/workspaceReport";

vi.mock("@/shared/api/request", async importOriginal => ({
  ...await importOriginal<typeof import("@/shared/api/request")>(),
  DEMO_MODE: false, request: vi.fn().mockResolvedValue([]),
}));
vi.mock("@/shared/api/maintenance", () => ({ maintenanceApi: { getExecutorTask: vi.fn(), saveReport: vi.fn(), upload: vi.fn(), photoReadiness: vi.fn(), draftPhotoAdvice: vi.fn() } }));
vi.mock("@/shared/session/SessionContext", () => ({ useSession: () => ({ profile: { userId: "executor", role: "executor", timezone: "Asia/Yekaterinburg" } }) }));
afterEach(() => { vi.unstubAllGlobals(); });

it("reads the two pinned proposal texts and preserves an unsaved draft on a rejected confirmation", async () => {
  const task = { ...demoTasks[0], id: "task", revision: 2, state: "in_progress" as const,
    assignees: [{ executorId: "executor", name: "Исполнитель", qualifications: [] }] };
  const bundle: TaskBundle = { task, execution: { id: "attempt", taskId: task.id, attemptNumber: 1,
    state: "draft", narrative: "", submittedAt: null, checklist: [], photos: [] },
    review: null, decision: null, allowedActions: ["edit_report"] };
  vi.mocked(maintenanceApi.getExecutorTask).mockResolvedValue(bundle);
  const item = { document_id: "doc", title: "Маркировка", edition_label: null, effective_from: null, equipment_id: null };
  const proposal = { proposal_id: "change", task_id: "task", execution_id: "attempt", expected_revision: 2,
    status: "pending", reason: "Сверить новую запись", before: [{ ...item, revision: 1 }], after: [{ ...item, revision: 2 }] };
  const { ApiError } = await import("@/shared/api/request");
  vi.mocked(request).mockImplementation(async (path, options) => {
    if (options?.method === "POST" && path.endsWith("/proposals/change/confirm")) {
      throw new ApiError(409, "Предложение устарело");
    }
    if (path.includes("proposal_id=change") && path.includes("/instructions/doc")) {
      const before = path.includes("side=before");
      return { document_id: "doc", revision: before ? 1 : 2, warnings: [],
        parts: [{ text: before ? "Точная старая редакция." : "Точная новая редакция.", section: null, page: null }] };
    }
    return path.includes("/proposals") ? { items: [proposal] } : [];
  });
  try {
    render(<MemoryRouter initialEntries={["/executor/tasks/task?instruction_proposal=change"]}><Routes>
      <Route path="/executor/tasks/:taskId" element={<ExecutorTaskPage />} />
    </Routes></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Итоговый отчёт" }));
    const comment = screen.getByLabelText("Что выполнено и какие замечания остались");
    fireEvent.change(comment, { target: { value: "Несохранённая работа" } });
    fireEvent.click(await screen.findByRole("button", { name: "Маркировка · ред. 1" }));
    fireEvent.click(screen.getByRole("button", { name: "Маркировка · ред. 2" }));
    expect(await screen.findByText("Точная старая редакция.")).toBeVisible();
    expect(await screen.findByText("Точная новая редакция.")).toBeVisible();
    const confirm = screen.getByRole("button", { name: "Подтвердить предложение" });
    expect(confirm).toBeDisabled();
    fireEvent.click(screen.getByLabelText("Я сверил действующие и предлагаемые редакции"));
    fireEvent.click(confirm);
    expect(await screen.findByRole("alert")).toHaveTextContent("Предложение устарело");
    expect(comment).toHaveValue("Несохранённая работа");
    expect(confirm).toBeDisabled();
    expect(vi.mocked(request).mock.calls.find(([path]) => path.endsWith("/proposals/change/confirm"))?.[1]?.body)
      .toBe(JSON.stringify({ expected_revision: 2, execution_id: "attempt" }));
  } finally {
    vi.mocked(request).mockReset().mockResolvedValue([]);
  }
});

it("opens native recovery for the exact report when an online revision conflicts", async () => {
  const hasWorkspace = vi.spyOn(workspace,"hasWorkspaceReports").mockReturnValue(true);
  const bridge = vi.spyOn(workspace,"workspaceReportCall");
  const task = { ...demoTasks[0], id:"task", revision:8, state:"in_progress" as const, assignees:[{executorId:"executor",name:"Исполнитель",qualifications:[]}] };
  const execution = { id:"attempt", taskId:"task", attemptNumber:1, state:"draft" as const, narrative:"", submittedAt:null, checklist:[], photos:[] };
  vi.mocked(maintenanceApi.getExecutorTask).mockResolvedValue({task,execution,allowedActions:["edit_report"],review:null,decision:null});
  bridge.mockImplementation(async action=>action==="prepare"
    ? {task:{...task,revision:7},execution,draft:{baseRevision:7,executionId:"attempt",narrative:"Локальная правка"}}
    : null as never);
  try {
    render(<MemoryRouter initialEntries={["/executor/tasks/task"]}><Routes><Route path="/executor/tasks/:taskId" element={<ExecutorTaskPage />} /></Routes></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button",{name:"Открыть локальный черновик"}));
    await waitFor(()=>expect(bridge).toHaveBeenCalledWith("openRecovery",{taskId:"task"}));
    expect(maintenanceApi.saveReport).not.toHaveBeenCalled();
  } finally { hasWorkspace.mockRestore(); bridge.mockRestore(); }
});

it("does not start native capture while an attachment still needs retry", async () => {
  vi.stubGlobal("URL", class extends URL { static createObjectURL = () => "blob:preview"; static revokeObjectURL = () => {}; });
  const hasWorkspace = vi.spyOn(workspace,"hasWorkspaceReports").mockReturnValue(true);
  const bridge = vi.spyOn(workspace,"workspaceReportCall");
  const task = { ...demoTasks[0], id:"task", revision:8, state:"in_progress" as const, assignees:[{executorId:"executor",name:"Исполнитель",qualifications:[]}] };
  const execution = { id:"attempt", taskId:"task", attemptNumber:1, state:"draft" as const, narrative:"", submittedAt:null, photos:[],
    checklist:[{id:"item",text:"Осмотр",answerKind:"text" as const,answer:"Да",unit:null,required:true,photoRequired:true,visualVerifiability:"visible" as const}] };
  vi.mocked(maintenanceApi.getExecutorTask).mockResolvedValue({task,execution,allowedActions:["edit_report","upload_photo"],review:null,decision:null});
  bridge.mockImplementation(async action=>{
    if(action==="photo")throw new Error("Файл не записан на телефон");
    return {task,execution};
  });
  try {
    render(<MemoryRouter initialEntries={["/executor/tasks/task"]}><Routes><Route path="/executor/tasks/:taskId" element={<ExecutorTaskPage />} /></Routes></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button",{name:"Добавить фотографии"}));
    fireEvent.change(screen.getByLabelText("Фото до: Осмотр"),{target:{files:[new File(["photo"],"before.png",{type:"image/png"})]}});
    await screen.findByText("Файл не записан на телефон");
    expect(screen.getByRole("button",{name:"Снять фото до: Осмотр"})).toBeDisabled();
    expect(screen.getByRole("button",{name:/^Повторить$/})).toBeEnabled();
  } finally { hasWorkspace.mockRestore(); bridge.mockRestore(); }
});

it("confirms an instruction on a clean online Android draft and reloads the bridge revision", async () => {
  const hasWorkspace = vi.spyOn(workspace,"hasWorkspaceReports").mockReturnValue(true);
  const bridge = vi.spyOn(workspace,"workspaceReportCall");
  const task = { ...demoTasks[0], id:"task", revision:2, state:"in_progress" as const, assignees:[{executorId:"executor",name:"Исполнитель",qualifications:[]}] };
  const execution = { id:"attempt", taskId:"task", attemptNumber:1, state:"draft" as const, narrative:"", submittedAt:null, checklist:[], photos:[] };
  const bundle = {task,execution,allowedActions:["edit_report"] as TaskBundle["allowedActions"],review:null,decision:null};
  vi.mocked(maintenanceApi.getExecutorTask).mockResolvedValue(bundle);
  bridge.mockResolvedValue({task,execution});
  const proposal = {proposal_id:"change-native",task_id:"task",execution_id:"attempt",expected_revision:2,status:"pending",reason:"Уточнение работ",before:[],after:[]};
  vi.mocked(request).mockImplementation(async (path,options)=>{
    if(options?.method==="POST"&&path.endsWith("/proposals/change-native/confirm")){
      const updated={...task,revision:3};
      vi.mocked(maintenanceApi.getExecutorTask).mockResolvedValue({...bundle,task:updated});
      bridge.mockResolvedValue({task:updated,execution});
      return {...proposal,status:"confirmed",revision:3};
    }
    return path.includes("/proposals")?{items:[proposal]}:[];
  });
  try {
    render(<MemoryRouter initialEntries={["/executor/tasks/task?instruction_proposal=change-native"]}><Routes><Route path="/executor/tasks/:taskId" element={<ExecutorTaskPage />} /></Routes></MemoryRouter>);
    fireEvent.click(await screen.findByLabelText("Я сверил действующие и предлагаемые редакции"));
    fireEvent.click(screen.getByRole("button",{name:"Подтвердить предложение"}));
    await waitFor(()=>expect(bridge.mock.calls.filter(([action])=>action==="prepare")).toHaveLength(2));
    expect(bridge.mock.calls.some(([action])=>action==="save")).toBe(false);
  } finally { hasWorkspace.mockRestore(); bridge.mockRestore(); vi.mocked(request).mockReset().mockResolvedValue([]); }
});

it("keeps local photos in their original pair and opens the saved image without claiming server upload", async () => {
  const hasWorkspace = vi.spyOn(workspace,"hasWorkspaceReports").mockReturnValue(true);
  const bridge = vi.spyOn(workspace,"workspaceReportCall");
  const task = { ...demoTasks[0], id:"task", revision:8, state:"in_progress" as const, assignees:[{executorId:"executor",name:"Исполнитель",qualifications:[]}] };
  const execution = { id:"attempt", taskId:"task", attemptNumber:1, state:"draft" as const, narrative:"", submittedAt:null, photos:[],
    checklist:[{id:"item",text:"Осмотр",answerKind:"text" as const,answer:"Да",unit:null,required:true,photoRequired:true,visualVerifiability:"visible" as const}] };
  const entry = {task,execution,draft:{baseRevision:8,executionId:"attempt",photos:[
    {id:"local-before",itemId:"item",phase:"before",viewKey:"Сбоку"},
    {id:"local-after",itemId:"item",phase:"after",viewKey:"Сбоку"},
  ]}};
  vi.mocked(maintenanceApi.getExecutorTask).mockResolvedValue({task,execution,allowedActions:["edit_report","upload_photo","submit"],review:null,decision:null});
  bridge.mockImplementation(async action=>action==="prepare"?entry:"data:image/jpeg;base64,AQID" as never);
  try {
    render(<MemoryRouter initialEntries={["/executor/tasks/task"]}><Routes><Route path="/executor/tasks/:taskId" element={<ExecutorTaskPage />} /></Routes></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button",{name:"Добавить фотографии"}));
    expect(await screen.findByText("Пара на телефоне")).toBeVisible();
    expect(screen.getByText("0 фото на сервере")).toBeVisible();
    expect(screen.getByLabelText("Фото после: Осмотр · Сбоку")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button",{name:"Открыть фото до на телефоне"}));
    expect(await screen.findByRole("img",{name:"Фото до · Сбоку"})).toHaveAttribute("src","data:image/jpeg;base64,AQID");
    expect(bridge).toHaveBeenCalledWith("previewPhoto",{taskId:"task",photoId:"local-before"});
  } finally { hasWorkspace.mockRestore(); bridge.mockRestore(); }
});

it("keeps the draft and latest photo revision available to document uploads without remounting the editor", async () => {
  vi.stubGlobal("URL", class extends URL { static createObjectURL = () => "blob:preview"; static revokeObjectURL = () => {}; });
  const task = { ...demoTasks[0], id: "task", revision: 2, state: "in_progress" as const, requiredActs: ["Акт проверки"], assignees: [{ executorId: "executor", name: "Исполнитель", qualifications: [] }] };
  const bundle: TaskBundle = { task, execution: { id: "attempt", taskId: "task", attemptNumber: 1, state: "draft", narrative: "", submittedAt: null, checklist: [{ id: "item", text: "Поверхность очищена", answerKind: "boolean", answer: "done", unit: null, required: true, visualVerifiability: "visible", photoRequired: true }], photos: [] }, review: null, decision: null, allowedActions: ["edit_report", "upload_photo", "submit"] };
  vi.mocked(maintenanceApi.getExecutorTask).mockResolvedValue(bundle);
  vi.mocked(maintenanceApi.saveReport).mockResolvedValue({ ...bundle, task: { ...task, revision: 3 } });
  let finish!: (value: TaskBundle) => void;
  vi.mocked(maintenanceApi.upload).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  render(<MemoryRouter initialEntries={["/executor/tasks/task"]}><Routes><Route path="/executor/tasks/:taskId" element={<ExecutorTaskPage />} /></Routes></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button',{name:'Итоговый отчёт'}));
  fireEvent.change(await screen.findByLabelText("Что выполнено и какие замечания остались"), { target: { value: "Сохранённый комментарий" } });
  fireEvent.click(screen.getByRole('button',{name:'Добавить фотографии'}));
  fireEvent.change(screen.getByLabelText("Фото до: Поверхность очищена"), { target: { files: [new File(["photo"], "before.png", { type: "image/png" })] } });
  await waitFor(() => expect(maintenanceApi.upload).toHaveBeenCalled());
  expect(maintenanceApi.saveReport).toHaveBeenCalledWith("task", 2, "Сохранённый комментарий", { item: "done" }, expect.anything());
  expect(maintenanceApi.upload).toHaveBeenCalledWith("task", 3, "item", "before", "front", expect.any(File));
  fireEvent.click(screen.getByRole('button',{name:'Итоговый отчёт'}));
  expect(screen.getByRole("button", { name: "Загрузить скан" })).toBeDisabled();
  finish({ ...bundle, task: { ...task, revision: 4 } });
  await waitFor(() => expect(screen.queryByText("Загружаем…")).not.toBeInTheDocument());
  expect(screen.getByLabelText("Что выполнено и какие замечания остались")).toHaveValue("Сохранённый комментарий");
  fireEvent.change(screen.getByLabelText('Что выполнено и какие замечания остались'),{target:{value:'Комментарий перед актом'}});
  vi.mocked(maintenanceApi.saveReport).mockResolvedValue({...bundle,task:{...task,revision:5}});
  const scan = screen.getByRole("button", { name: "Загрузить скан" }).closest("fieldset")!.querySelector('input[type="file"]')!;
  fireEvent.change(scan, { target: { files: [new File(["scan"], "act.png", { type: "image/png" })] } });
  fireEvent.click(screen.getByRole("button", { name: "Загрузить скан" }));
  await waitFor(() => expect(request).toHaveBeenCalledWith("/api/v1/maintenance/tasks/task/acts", expect.objectContaining({ method: "POST", body: expect.any(FormData) })));
  const call = vi.mocked(request).mock.calls.find(([url]) => url.endsWith("/acts"))!;
  expect(maintenanceApi.saveReport).toHaveBeenLastCalledWith('task',4,'Комментарий перед актом',{item:'done'},expect.anything());
  expect((call[1]!.body as FormData).get("expected_revision")).toBe("5");
});

it("uses current server counts after upload instead of counting thumbnails or requiring a legacy pair", async () => {
  vi.stubGlobal("URL", class extends URL { static createObjectURL = () => "blob:preview"; static revokeObjectURL = () => {}; });
  const task = { ...demoTasks[0], id: "task", revision: 7, state: "in_progress" as const, assignees: [{ executorId: "executor", name: "Исполнитель", qualifications: [] }] };
  const bundle: TaskBundle = { task, execution: { id: "attempt", taskId: "task", attemptNumber: 1, state: "draft", narrative: "", submittedAt: null,
    checklist: [{ id: "item", text: "Проверка", answerKind: "boolean", answer: "done", unit: null, required: true, visualVerifiability: "visible", photoRequired: true,
      photoPolicy: { before: 2, after: 0, view_key: "side", view_note: "Виден шильдик" } }], photos: [] },
    review: null, decision: null, allowedActions: ["edit_report", "upload_photo", "submit"] };
  vi.mocked(maintenanceApi.getExecutorTask).mockResolvedValue(bundle);
  vi.mocked(maintenanceApi.upload).mockResolvedValue({ ...bundle, task: { ...task, revision: 8 } });
  const receipt = (revision: number, count: number) => ({ revision, execution_id: "attempt", photo_issues: count === 2 ? [] : ["Недостаточно уникальных фотографий"],
    photo_requirements: [{ checklist_item_id: "item", mode: "minimums" as const, ready: count === 2,
      counts: { before: count, after: 0 }, minimums: { before: 2, after: 0 }, phase_conflicts: [], view_key: "side" }] });
  const read = vi.mocked(maintenanceApi.photoReadiness).mockReset()
    .mockRejectedValueOnce(new Error("Нет соединения")).mockResolvedValueOnce(receipt(7, 1)).mockResolvedValueOnce(receipt(8, 2));
  render(<MemoryRouter initialEntries={["/executor/tasks/task"]}><Routes><Route path="/executor/tasks/:taskId" element={<ExecutorTaskPage />} /></Routes></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "Итоговый отчёт" }));
  expect(await screen.findByText("Нет соединения")).toBeVisible();
  expect(screen.getByRole("button", {name: "Сдать работу"})).toBeDisabled();
  fireEvent.click(screen.getByRole("button", {name: "Повторить проверку фото"}));
  expect(await screen.findByText("Недостаточно уникальных фотографий")).toBeVisible();
  expect(screen.getByRole("button", {name: "Сдать работу"})).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Добавить фотографии" }));
  expect(screen.getByText("Виден шильдик")).toBeVisible();
  expect(screen.getByText("До: 1 из 2 засчитано")).toBeVisible();
  fireEvent.change(screen.getByLabelText(/^Фото до: Проверка/), { target: { files: [new File(["photo"], "new.png", {type:"image/png"})] } });
  await waitFor(() => expect(maintenanceApi.upload).toHaveBeenLastCalledWith("task", 7, "item", "before", "side", expect.any(File)));
  expect(await screen.findByText("До: 2 из 2 засчитано")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Итоговый отчёт" }));
  expect(screen.getByRole("button", {name: "Сдать работу"})).toBeEnabled();
  expect(read.mock.calls).toEqual([["task", 7, "attempt"], ["task", 7, "attempt"], ["task", 8, "attempt"]]);
});

it("checks only the chosen saved photo and drops a late result after a new revision without changing the counter", async () => {
  vi.stubGlobal("URL", class extends URL { static createObjectURL = () => "blob:preview"; static revokeObjectURL = () => {}; });
  const task = { ...demoTasks[0], id: "task", revision: 7, state: "in_progress" as const,
    assignees: [{ executorId: "executor", name: "Исполнитель", qualifications: [] }] };
  const stored = { id: "frame", checklistItemId: "item", phase: "before" as const, viewKey: "front",
    label: "before-a.png", url: "/photos/frame/content", capturedAt: null, uploadedAt: "2026-11-30T08:00:00Z", status: "uploaded" as const };
  const bundle: TaskBundle = { task, execution: { id: "attempt", taskId: task.id, attemptNumber: 1, state: "draft",
    narrative: "Сохранённый текст", submittedAt: null, photos: [stored],
    checklist: [{ id: "item", text: "Маркировка", answerKind: "boolean", answer: "done", unit: null, required: true,
      visualVerifiability: "visible", photoRequired: true, photoPolicy: { before: 2, after: 0 } }] },
    review: null, decision: null, allowedActions: ["edit_report", "upload_photo", "submit"] };
  vi.mocked(maintenanceApi.getExecutorTask).mockResolvedValue(bundle);
  vi.mocked(maintenanceApi.upload).mockResolvedValue({ ...bundle, task: { ...task, revision: 8 } });
  vi.mocked(maintenanceApi.photoReadiness).mockReset().mockImplementation(async (_task, revision) => ({
    revision, execution_id: "attempt", photo_issues: ["Недостаточно уникальных фотографий"],
    photo_requirements: [{ checklist_item_id: "item", mode: "minimums", ready: false,
      counts: { before: 1, after: 0 }, minimums: { before: 2, after: 0 }, phase_conflicts: [], view_key: null }],
  }));
  const receipt = (taskRevision: number, observation: string) => ({
    scope: "draft_advice" as const, taskId: "task", taskRevision, executionId: "attempt", photoId: stored.id,
    status: "uncertain" as const, observation, errorCode: null, limitations: ["Не меняет комплектность."], modelRef: "ollama:test",
  });
  let oldResult!: (value: ReturnType<typeof receipt>) => void;
  let newResult!: (value: ReturnType<typeof receipt>) => void;
  const advice = vi.mocked(maintenanceApi.draftPhotoAdvice).mockReset()
    .mockImplementationOnce(() => new Promise(resolve => { oldResult = resolve; }))
    .mockImplementationOnce(() => new Promise(resolve => { newResult = resolve; }));

  render(<MemoryRouter initialEntries={["/executor/tasks/task"]}><Routes><Route path="/executor/tasks/:taskId" element={<ExecutorTaskPage />} /></Routes></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "Добавить фотографии" }));
  expect(await screen.findByText("До: 1 из 2 засчитано")).toBeVisible();
  const check = () => screen.getByRole("button", { name: /Проверить кадр/ });
  expect(advice).not.toHaveBeenCalled();
  fireEvent.click(check());
  expect(advice).toHaveBeenCalledWith("task", 7, "attempt", stored.id);
  expect(check()).toBeDisabled();
  fireEvent.change(screen.getByLabelText(/^Фото до: Маркировка/), { target: { files: [new File(["photo"], "duplicate.png", { type: "image/png" })] } });
  await waitFor(() => expect(check()).toBeEnabled());
  fireEvent.click(check());
  expect(advice).toHaveBeenLastCalledWith("task", 8, "attempt", stored.id);
  await act(async () => oldResult(receipt(7, "Устаревшее наблюдение.")));
  expect(screen.queryByText("Устаревшее наблюдение.")).not.toBeInTheDocument();
  expect(check()).toBeDisabled();
  await act(async () => newResult(receipt(8, "Актуальное наблюдение.")));
  expect(await screen.findByText("Актуальное наблюдение.")).toBeVisible();
  expect(screen.getByText("До: 1 из 2 засчитано")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Итоговый отчёт" }));
  expect(screen.getByLabelText("Что выполнено и какие замечания остались")).toHaveValue("Сохранённый текст");
  expect(screen.getByRole("button", { name: "Сдать работу" })).toBeDisabled();
});

it("explains same-phase duplicate photo frames inline alongside server counts", async () => {
  const task = { ...demoTasks[0], id: "task", revision: 9, state: "in_progress" as const,
    assignees: [{ executorId: "executor", name: "Исполнитель", qualifications: [] }] };
  const bundle: TaskBundle = { task, execution: { id: "attempt", taskId: task.id, attemptNumber: 1, state: "draft",
    narrative: "Черновик", submittedAt: null, photos: [],
    checklist: [{ id: "item", text: "Маркировка", answerKind: "boolean", answer: "done", unit: null, required: true,
      visualVerifiability: "visible", photoRequired: true, photoPolicy: { before: 2, after: 1, view_key: "front" } }] },
    review: null, decision: null, allowedActions: ["edit_report", "upload_photo", "submit"] };
  vi.mocked(maintenanceApi.getExecutorTask).mockResolvedValue(bundle);
  vi.mocked(maintenanceApi.photoReadiness).mockReset().mockResolvedValue({
    revision: 9, execution_id: "attempt",
    photo_issues: ["Пункт 1 — не хватает уникальных фото: «до» 1/2, «после» 0/1 (ракурс «front»). Повторяющийся файл засчитан один раз; добавьте отдельный снимок"],
    photo_requirements: [{ checklist_item_id: "item", mode: "minimums", ready: false,
      counts: { before: 1, after: 0 }, minimums: { before: 2, after: 1 },
      phase_conflicts: [], duplicate_phases: ["before"], view_key: "front" }],
  });
  render(<MemoryRouter initialEntries={["/executor/tasks/task"]}><Routes><Route path="/executor/tasks/:taskId" element={<ExecutorTaskPage />} /></Routes></MemoryRouter>);
  expect(await screen.findByText(/Ракурс: front/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Добавить фотографии" }));
  expect(await screen.findByText("До: 1 из 2 засчитано")).toBeVisible();
  expect(screen.getByText("После: 0 из 1 засчитано")).toBeVisible();
  expect(screen.getByText("Повторяющийся файл засчитан один раз; добавьте отдельный снимок.")).toBeVisible();
});
