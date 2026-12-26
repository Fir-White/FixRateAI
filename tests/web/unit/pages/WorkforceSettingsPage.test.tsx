import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { WorkforceSettingsPage } from "@/pages/WorkforceSettingsPage";
import { managementApi } from "@/shared/api/management";
import { request } from "@/shared/api/request";
import type { Workforce, ShiftRule } from "@/shared/types/management";

vi.mock("@/shared/api/request", () => ({ DEMO_MODE: false, request: vi.fn() }));
const session = vi.hoisted(() => ({ profile: { role: "engineer", timezone: "Asia/Yekaterinburg", permissionProfile: "mvp", permissions: [] as string[] } }));
vi.mock("@/shared/session/SessionContext", () => ({ useSession: () => session }));

let fixture: Workforce;
beforeEach(() => {
  vi.restoreAllMocks();
  session.profile.role = "engineer";
  session.profile.permissionProfile = "mvp";
  session.profile.permissions = [];
  fixture = { capabilities: {edit_workforce:true,manage_access:false}, timezone: "Asia/Yekaterinburg", crews: [], skills: [], applications: [], staff: [{
    user_id: "worker", full_name: "Тестовый исполнитель", email: "fixture@example.test", role: "executor", is_active: true, revision: 1,
    employed_from: "2026-01-01", employed_until: null, qualifications: [], exceptions: [], shifts: [{
      shift_rule_id: "existing", revision: 7, label: "Сохранённая смена", valid_from: "2026-01-01", valid_until: "2027-01-01",
      starts_local: "22:00", ends_local: "06:00", is_active: true, status: "available",
      pattern: { frequency: "week", anchor_date: "2026-01-01", excluded_dates: ["2026-11-10"] } as ShiftRule["pattern"],
    }],
  }] };
  vi.spyOn(managementApi, "workforce").mockImplementation(async () => structuredClone(fixture));
  vi.spyOn(managementApi, "workerCalendar").mockResolvedValue({ intervals: [], diagnostics: [] });
  vi.mocked(request).mockResolvedValue([]);
});

async function openExisting() {
  const user = userEvent.setup();
  render(<MemoryRouter><WorkforceSettingsPage /></MemoryRouter>);
  await user.click(await screen.findByRole("button", {name:"Открыть сотрудника: Тестовый исполнитель"}));
  await user.click(screen.getByRole("button", { name: "Изменить смену" }));
  return user;
}

it("saves equal local times as a full-day shift without changing the calendar", async () => {
  const save = vi.spyOn(managementApi, "saveShift").mockResolvedValue(undefined);
  const user = await openExisting();
  const original = structuredClone(fixture.staff[0].shifts[0].pattern);
  for (const label of ["Начало смены", "Конец смены"]) {
    await user.click(screen.getByRole("button", {name: label}));
    fireEvent.change(screen.getByLabelText("Часы"), {target: {value: "8"}});
    fireEvent.change(screen.getByLabelText("Минуты"), {target: {value: "0"}});
    await user.click(screen.getByRole("button", {name: "Применить"}));
  }
  await user.click(screen.getByRole("button", {name: "Сохранить смену"}));
  await waitFor(() => expect(save).toHaveBeenCalledWith("worker", expect.objectContaining({
    starts_local: "08:00", ends_local: "08:00", expected_revision: 7,
    pattern: expect.objectContaining(original),
  })));
});

it("opens, edits and reopens a sparse existing shift, preserving ID, revision, exclusions and overnight hours", async () => {
  const save = vi.spyOn(managementApi, "saveShift").mockImplementation(async (_, body) => {
    fixture.staff[0].shifts[0] = { ...body, revision: 8 };
  });
  const user = await openExisting();
  expect(save).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Пн")).not.toBeChecked();
  expect(screen.getByLabelText("Начало смены")).toHaveTextContent("22:00");
  expect(screen.getByLabelText("Роль сотрудника")).toBeDisabled();
  await user.clear(screen.getByLabelText("Название смены"));
  await user.type(screen.getByLabelText("Название смены"), "Обновлённая смена");
  await user.click(screen.getByRole("button", { name: "Сохранить смену" }));
  await waitFor(() => expect(save).toHaveBeenCalledWith("worker", expect.objectContaining({ shift_rule_id: "existing", expected_revision: 7,
    starts_local: "22:00", ends_local: "06:00", valid_until: "2027-01-01", pattern: expect.objectContaining({ weekdays: [], excluded_dates: ["2026-11-10"] }) })));
  await user.click(await screen.findByRole("button", { name: "Изменить смену" }));
  expect(screen.getByLabelText("Название смены")).toHaveValue("Обновлённая смена");
  await user.click(screen.getByText(/Ограничения и исключения · исключённых дат/));
  expect(screen.getByRole("button", { name: "Убрать 2026-11-10" })).toBeInTheDocument();
});

it("preserves an unfinished shift while switching independent workforce sections", async () => {
  const user = await openExisting();
  await user.type(screen.getByLabelText("Название смены"), " черновик");
  await user.click(screen.getByRole("button", { name: "Бригады" }));
  expect(screen.queryByRole("button", { name: "Сохранить смену" })).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Сотрудники" }));
  expect(screen.getByLabelText("Название смены")).toHaveValue("Сохранённая смена черновик");
});

it("keeps malformed saved shifts readable as an error without a destructive Save action", async () => {
  fixture.staff[0].shifts[0].pattern = { frequency: "day", anchor_date: "2026-01-01", version: 99 } as unknown as ShiftRule["pattern"];
  const save = vi.spyOn(managementApi, "saveShift");
  await openExisting();
  expect(screen.getByRole("alert")).toHaveTextContent("Не удалось прочитать сохранённое правило смены");
  expect(screen.queryByRole("button", { name: "Сохранить смену" })).not.toBeInTheDocument();
  expect(save).not.toHaveBeenCalled();
});

it("retains entered values when saving fails", async () => {
  vi.spyOn(managementApi, "saveShift").mockRejectedValue(new Error("Конфликт версии"));
  const user = await openExisting();
  await user.type(screen.getByLabelText("Название смены"), " изменено");
  await user.click(screen.getByRole("button", { name: "Сохранить смену" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Конфликт версии");
  expect(screen.getByLabelText("Название смены")).toHaveValue("Сохранённая смена изменено");
});

it("lets an MVP chief edit operations without enrollment or access management", async () => {
  session.profile.role = "chief_engineer";
  const user = await openExisting();
  expect(screen.getByRole("button", {name:"Сохранить смену"})).toBeEnabled();
  expect(screen.getByLabelText("Роль сотрудника")).toBeDisabled();
  expect(screen.queryByRole("button", {name:"Регистрация и доступ"})).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", {name:"Бригады"}));
  expect(screen.getByRole("button", {name:"Сохранить бригаду"})).toBeEnabled();
});

it("lets a pilot director manage accounts through site_access without a role shortcut for MVP", async () => {
  session.profile.role = "director";
  session.profile.permissionProfile = "pilot";
  session.profile.permissions = ["site_access"];
  fixture.capabilities = { edit_workforce: true, manage_access: true };
  const user = userEvent.setup();
  render(<MemoryRouter><WorkforceSettingsPage /></MemoryRouter>);
  await user.click(await screen.findByRole("tab", { name: "Доступ и заявки" }));
  expect(screen.getByRole("heading", { name: "Код компании для регистрации" })).toBeInTheDocument();
});

it("uses the server denial rather than an administrator role or site_access shortcut", async () => {
  session.profile.role = "admin";
  session.profile.permissions = ["site_access"];
  fixture.capabilities = {edit_workforce:false,manage_access:false};
  const user = userEvent.setup();
  render(<MemoryRouter><WorkforceSettingsPage /></MemoryRouter>);
  await user.click(await screen.findByRole("button", {name:"Открыть сотрудника: Тестовый исполнитель"}));
  expect(screen.queryByRole("button", {name:"Добавить смену"})).not.toBeInTheDocument();
  expect(screen.queryByRole("button", {name:"Изменить смену"})).not.toBeInTheDocument();
  expect(screen.getByLabelText("Роль сотрудника")).toBeDisabled();
  expect(screen.queryByRole("button", {name:"Регистрация и доступ"})).not.toBeInTheDocument();
});

it("lets a chief engineer create an account, edit it, deactivate and reset its password", async () => {
  session.profile.role = "chief_engineer";
  fixture.capabilities = { edit_workforce: true, manage_access: true };
  const create = vi.spyOn(managementApi, "createStaff").mockResolvedValue({ user_id: "created", revision: 1 });
  const saveAccount = vi.spyOn(managementApi, "saveAccount").mockResolvedValue({ revision: 2 });
  const reset = vi.spyOn(managementApi, "resetPassword").mockResolvedValue({ revision: 3 });
  const user = userEvent.setup();
  render(<MemoryRouter><WorkforceSettingsPage /></MemoryRouter>);
  await user.click(await screen.findByRole("button", { name: "Регистрация и доступ" }));
  expect(screen.getByRole("heading", { name: "Регистрация и выдача роли" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Сотрудники" }));
  await user.click(await screen.findByRole("button", { name: "+ Добавить сотрудника" }));
  await user.type(screen.getByLabelText("ФИО нового сотрудника"), "Новый сотрудник");
  await user.type(screen.getByLabelText("Email нового сотрудника"), "new@example.test");
  await user.type(screen.getByLabelText("Начальный пароль"), "Created-password-1234");
  await user.click(screen.getByRole("button", { name: "Создать сотрудника" }));
  await waitFor(() => expect(create).toHaveBeenCalledWith(expect.objectContaining({
    full_name: "Новый сотрудник", email: "new@example.test", password: "Created-password-1234",
    role: "executor", is_active: true,
  })));

  await user.click(await screen.findByRole("button", { name: "Открыть сотрудника: Тестовый исполнитель" }));
  await user.click(screen.getByLabelText("Учётная запись активна (вход разрешён)"));
  await user.click(screen.getByRole("button", { name: "Сохранить учётную запись" }));
  await waitFor(() => expect(saveAccount).toHaveBeenCalledWith("worker", {
    expected_revision: 1, full_name: "Тестовый исполнитель", email: "fixture@example.test", is_active: false,
  }));
  await user.click(screen.getByText("Сбросить пароль сотрудника"));
  await user.type(screen.getByLabelText("Новый пароль сотрудника"), "Changed-password-5678");
  await user.click(screen.getByRole("button", { name: "Сменить пароль сотрудника" }));
  await waitFor(() => expect(reset).toHaveBeenCalledWith("worker", {
    expected_revision: 1, password: "Changed-password-5678",
  }));
});

it("does not submit a read-only crew even through a programmatic form event", async () => {
  fixture.capabilities = {edit_workforce:false,manage_access:false};
  const save = vi.spyOn(managementApi, "saveCrew").mockResolvedValue(undefined);
  const user = userEvent.setup();
  render(<MemoryRouter><WorkforceSettingsPage /></MemoryRouter>);
  await user.click(await screen.findByRole("button", {name:"Бригады"}));
  const form = screen.getByLabelText("Название бригады").closest("form");
  expect(form).not.toBeNull();
  fireEvent.submit(form!);
  expect(save).not.toHaveBeenCalled();
});
