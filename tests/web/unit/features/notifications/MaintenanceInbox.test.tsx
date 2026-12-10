import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MaintenanceInbox } from "@/features/notifications/MaintenanceInbox";
import { request } from "@/shared/api/request";

vi.mock("@/shared/api/request", () => ({ DEMO_MODE: false, request: vi.fn() }));
let role = "engineer";
vi.mock("@/shared/session/SessionContext", () => ({ useSession: () => ({ profile: { userId: "u1", role, timezone: "Asia/Yekaterinburg" } }) }));
const messages = [
  { id: "1", message: "Фотоотчёт ожидает приёмки", taskId: "task-1", createdAt: "2026-11-05T12:00:00Z", readAt: null },
  { id: "2", message: "Просрочено ТО", taskId: "task-2", createdAt: "2026-11-05T11:00:00Z", readAt: null },
  { id: "3", message: "Работа принята", taskId: null, createdAt: "2026-11-04T11:00:00Z", readAt: "2026-11-05T12:00:00Z" },
];
const api = vi.mocked(request);
function setup() { return render(<MemoryRouter initialEntries={["/quality"]}><MaintenanceInbox/><Routes><Route path="/tasks/:id" element={<p>Карточка задания</p>}/><Route path="/executor/tasks/:id" element={<p>Задание исполнителя</p>}/></Routes></MemoryRouter>); }
beforeEach(() => { role = "engineer"; api.mockReset(); api.mockResolvedValue(messages); });
afterEach(() => { vi.useRealTimers(); });

describe("notifications", () => {
  it('opens only a scoped internal reminder target, never arbitrary navigation',async()=>{
    role='chief_engineer';
    api.mockResolvedValue([
      {id:'a',message:'Проверьте потребность',createdAt:'2026-11-05T12:00:00Z',readAt:null,navigateTo:'/procurement?section=demand&draft=22222222-2222-4222-8222-222222222222&plan_revision=1'},
      {id:'b',message:'Поддельная ссылка',createdAt:'2026-11-05T12:00:00Z',readAt:null,navigateTo:'https://example.test'},
    ]);
    setup();await userEvent.click(await screen.findByRole('button',{name:'Уведомления, непрочитанных: 2'}));
    expect(screen.getAllByRole('link',{name:/Открыть источник/})).toHaveLength(1);
    expect(screen.getByRole('link',{name:/Открыть источник/})).toHaveAttribute('href',expect.stringContaining('/procurement?section=demand'));
  });
  it("prepares the hidden portal during idle time without exposing its controls", async () => {
    setup();
    await screen.findByRole("button",{name:"Уведомления, непрочитанных: 2"});
    await waitFor(()=>expect(document.querySelector('.inbox-panel')).toHaveAttribute('hidden'));
    const panel=document.querySelector('.inbox-panel')!;
    expect(panel.parentElement).toBe(document.body);
    expect(panel).toHaveAttribute('inert');
    expect(panel).toHaveAttribute('aria-hidden','true');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByRole('link',{name:/Открыть задание/})).not.toBeInTheDocument();
  });
  it("marks one item immediately and restores its unread state if saving fails", async () => {
    const user=userEvent.setup();setup();
    await user.click(await screen.findByRole('button',{name:'Уведомления, непрочитанных: 2'}));
    let reject!: (error:Error)=>void;
    api.mockReturnValueOnce(new Promise((_resolve,fail)=>{reject=fail;}));
    await user.click(screen.getAllByRole('button',{name:'Отметить прочитанным'})[0]);
    expect(screen.getByRole('button',{name:'Уведомления, непрочитанных: 1'})).toBeInTheDocument();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await act(async()=>reject(new Error('network')));
    expect(await screen.findByRole('alert')).toHaveTextContent('Не удалось отметить');
    expect(screen.getByRole('button',{name:'Уведомления, непрочитанных: 2'})).toBeInTheDocument();
  });
  it("reuses the list on reopen while closed controls remain hidden and inert", async () => {
    const user=userEvent.setup();setup();
    const trigger=await screen.findByRole("button",{name:"Уведомления, непрочитанных: 2"});
    await user.click(trigger);
    const panel=screen.getByRole("dialog",{name:"Уведомления"});
    const row=within(panel).getByText("Фотоотчёт ожидает приёмки");
    await user.click(within(panel).getByRole("button",{name:"Закрыть уведомления"}));
    expect(panel).toHaveAttribute("inert");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(()=>expect(panel).toHaveAttribute("hidden"));
    expect(row.isConnected).toBe(true);
    await user.click(trigger);
    expect(screen.getByRole("dialog")).toBe(panel);
    expect(screen.getByText("Фотоотчёт ожидает приёмки")).toBe(row);
    expect(panel).not.toHaveAttribute("inert");
    expect(panel).not.toHaveAttribute("hidden");
    expect(api).toHaveBeenCalledTimes(1);
  });
  it("groups unread and read events, formats time and closes with Escape", async () => {
    const user = userEvent.setup(); setup();
    const trigger = await screen.findByRole("button", { name: "Уведомления, непрочитанных: 2" });
    await user.click(trigger);
    const panel = screen.getByRole("dialog", { name: "Уведомления" });
    expect(within(panel).getByRole("heading", { name: "Новые 2" })).toBeInTheDocument();
    expect(within(panel).getByRole("heading", { name: "Прочитанные 1" })).toBeInTheDocument();
    expect(within(panel).getByText("Фотоотчёт ожидает приёмки")).toBeInTheDocument();
    expect(panel.querySelector("time")).toHaveTextContent("17:00");
    await user.keyboard("{Escape}"); expect(screen.queryByRole("dialog")).not.toBeInTheDocument(); expect(trigger).toHaveFocus();
  });
  it("closes accessibly and remains open after a quick reopen", async () => {
    const user=userEvent.setup();setup();
    const trigger=await screen.findByRole("button",{name:"Уведомления, непрочитанных: 2"});
    await user.click(trigger);expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.click(trigger);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.querySelector('.inbox-panel[data-state="closing"]')).toHaveAttribute("inert");
    fireEvent.click(trigger);
    await new Promise(resolve=>setTimeout(resolve,180));
    expect(screen.getByRole("dialog")).toHaveAttribute("data-state","open");
  });
  it("keeps the bell visible for an empty list and closes on outside click", async () => {
    api.mockResolvedValue([]);const user = userEvent.setup();setup();
    await user.click(await screen.findByRole("button", { name: "Уведомления, непрочитанных: 0" }));
    expect(screen.getByText("Уведомлений нет")).toBeInTheDocument();fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
  it("surfaces loading errors and retries", async () => {
    api.mockRejectedValueOnce(new Error("network"));const user=userEvent.setup();setup();
    await user.click(await screen.findByRole("button",{name:/Уведомления/}));
    expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось загрузить");
    api.mockResolvedValueOnce(messages);await user.click(screen.getByRole("button",{name:"Повторить"}));
    expect(await screen.findByText("Фотоотчёт ожидает приёмки")).toBeInTheDocument();expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
  it("marks all immediately with one request and restores unread status on failure", async () => {
    const user=userEvent.setup(); setup(); await user.click(await screen.findByRole("button",{name:"Уведомления, непрочитанных: 2"}));
    let reject!: (error: Error) => void;
    api.mockReturnValueOnce(new Promise((_resolve, fail) => { reject=fail; }));
    await user.click(screen.getByRole("button",{name:"Отметить все прочитанными"}));
    expect(screen.getByRole("button",{name:"Уведомления, непрочитанных: 0"})).toBeInTheDocument();
    expect(api).toHaveBeenCalledWith("/api/v1/maintenance/notifications/read-all",expect.objectContaining({method:"POST"}));
    expect(api).toHaveBeenCalledTimes(2);
    await act(async () => reject(new Error("network")));
    expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось отметить");
    expect(screen.getByRole("button",{name:"Уведомления, непрочитанных: 2"})).toBeInTheDocument();
  });
  it("keeps all events read after server acknowledgement", async () => {
    const user=userEvent.setup(); setup(); await user.click(await screen.findByRole("button",{name:"Уведомления, непрочитанных: 2"}));
    api.mockResolvedValueOnce({read:true,count:120});
    await user.click(screen.getByRole("button",{name:"Отметить все прочитанными"}));
    await waitFor(() => expect(screen.getByRole("button",{name:"Уведомления, непрочитанных: 0"})).toBeInTheDocument());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
  it("clears all only after confirmation and keeps the list if the request fails", async () => {
    const user=userEvent.setup();setup();await user.click(await screen.findByRole("button",{name:"Уведомления, непрочитанных: 2"}));
    await user.click(screen.getByRole("button",{name:"Удалить все уведомления"}));
    expect(screen.getByText("Удалить все уведомления?")).toBeInTheDocument();
    await user.click(screen.getByRole("button",{name:"Отмена"}));expect(api).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button",{name:"Удалить все уведомления"}));
    api.mockRejectedValueOnce(new Error("network"));await user.click(screen.getByRole("button",{name:"Удалить"}));
    expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось очистить");
    expect(screen.getByRole("button",{name:"Уведомления, непрочитанных: 2"})).toBeInTheDocument();
    await user.click(screen.getByRole("button",{name:"Удалить все уведомления"}));
    api.mockResolvedValueOnce({cleared:true,count:125});await user.click(screen.getByRole("button",{name:"Удалить"}));
    expect(await screen.findByText("Уведомлений нет")).toBeInTheDocument();
    expect(api).toHaveBeenLastCalledWith("/api/v1/maintenance/notifications/clear",expect.objectContaining({method:"POST"}));
  });
  it("deletes only the selected notification after acknowledgement and preserves it on failure", async () => {
    const user=userEvent.setup();setup();await user.click(await screen.findByRole("button",{name:"Уведомления, непрочитанных: 2"}));
    const button=screen.getByRole("button",{name:"Удалить уведомление: Просрочено ТО"});
    api.mockRejectedValueOnce(new Error("network"));await user.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось удалить");
    expect(screen.getByText("Просрочено ТО")).toBeInTheDocument();
    api.mockResolvedValueOnce({deleted:true});await user.click(button);
    await waitFor(()=>expect(screen.queryByText("Просрочено ТО")).not.toBeInTheDocument());
    expect(screen.getByText("Фотоотчёт ожидает приёмки")).toBeInTheDocument();
    expect(screen.getByRole("button",{name:"Уведомления, непрочитанных: 1"})).toBeInTheDocument();
    expect(api).toHaveBeenLastCalledWith("/api/v1/maintenance/notifications/2/delete",expect.objectContaining({method:"POST"}));
  });
  it("does not mark a notification read without a positive server acknowledgement", async () => {
    const user=userEvent.setup();setup();await user.click(await screen.findByRole("button",{name:"Уведомления, непрочитанных: 2"}));
    api.mockResolvedValueOnce({read:false});await user.click(screen.getAllByRole("button",{name:"Отметить прочитанным"})[0]);
    expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось отметить");
    expect(screen.getByRole("button",{name:"Уведомления, непрочитанных: 2"})).toBeInTheDocument();
  });
  it("does not let an older refresh restore an already read notification", async () => {
    vi.useFakeTimers();let resolveOld!: (value: unknown) => void;
    api.mockResolvedValueOnce(messages).mockReturnValueOnce(new Promise(resolve=>{resolveOld=resolve;})).mockResolvedValueOnce({read:true});
    setup();await act(async()=>{await Promise.resolve();});fireEvent.click(screen.getByRole("button",{name:"Уведомления, непрочитанных: 2"}));
    await act(async()=>{await vi.advanceTimersByTimeAsync(30_000);});
    await act(async()=>{fireEvent.click(screen.getAllByRole("button",{name:"Отметить прочитанным"})[0]);await Promise.resolve();});
    await act(async()=>{resolveOld(messages);await Promise.resolve();});
    expect(screen.getByRole("button",{name:"Уведомления, непрочитанных: 1"})).toBeInTheDocument();
  });
  it("opens the assigned task through the executor route and marks it read", async () => {
    role="executor";const user=userEvent.setup();setup();await user.click(await screen.findByRole("button",{name:"Уведомления, непрочитанных: 2"}));
    api.mockResolvedValueOnce({read:true});await user.click(screen.getAllByRole("link",{name:/Открыть задание/})[0]);
    expect(await screen.findByText("Задание исполнителя")).toBeInTheDocument();
    await waitFor(()=>expect(screen.getByRole("button",{name:"Уведомления, непрочитанных: 1"})).toBeInTheDocument());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
