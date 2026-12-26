import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { ServiceSettingsPage } from "@/pages/ServiceSettingsPage";
import { managementApi } from "@/shared/api/management";
import { maintenanceApi } from "@/shared/api/maintenance";
import { patternDefaults, type CalendarPattern, type EquipmentRecord, type ServiceConfiguration } from "@/shared/types/management";
import type {SessionProfile} from "@/shared/types/domain";

const {session} = vi.hoisted(() => ({session: {profile: {role: "chief_engineer", timezone: "Asia/Yekaterinburg"} as SessionProfile}}));
vi.mock("@/shared/api/request", () => ({ DEMO_MODE: false, request: vi.fn(async () => ({ profiles: [] })) }));
vi.mock("@/shared/session/SessionContext", () => ({ useSession: () => ({ profile: session.profile }) }));
let service: ServiceConfiguration;
beforeEach(() => {
  vi.restoreAllMocks();
  session.profile = {role: "chief_engineer", timezone: "Asia/Yekaterinburg"} as SessionProfile;
  service = { binding_id: "rule", revision: 3, rule_version: 2, code: "1.1", title: "Проверка", instructions: "Сверить показания", maintenance_type: "ТО1",
    pattern: patternDefaults("2026-11-06", "day"), basis: "fixed_calendar", valid_from: "2026-11-06", valid_until: null, crew_size: 2,
    norm_value: "0.5", norm_unit: "person_hour", duration_minutes: 15, qualification_ids: ["skill"], checklist: [{ text: "Показание", answer_kind: "number", unit: "бар", required: true, photo_required: true, visual_verifiability: "partial" }],
    allowed_lead_days: 0, enabled: false, methodology_ref: "Методика 1", measurement_requirements: [], required_acts: ["Протокол"],
  };
  vi.spyOn(managementApi, "catalog").mockResolvedValue({ systems: [], equipment_types: [], skills: [{ id: "skill", name: "Допуск", code: "A" }], operations: [] });
  vi.spyOn(maintenanceApi, "listEquipment").mockResolvedValue([]);
  vi.spyOn(managementApi, "getEquipment").mockResolvedValue({ equipment_id: "eq", system_id: "sys", name: "Насос", asset_code: "N1", status: "active", revision: 1, properties: {} } as EquipmentRecord);
  vi.spyOn(managementApi, "services").mockImplementation(async () => [structuredClone(service)]);
});
async function open() {
  const user = userEvent.setup();
  render(<MemoryRouter initialEntries={["/settings/equipment?equipment=eq"]}><ServiceSettingsPage /></MemoryRouter>);
  await user.click(await screen.findByRole("button", { name: "Настроить" }));
  return user;
}

it("offers explicit service approval to the MVP chief without granting general approval exceptions", async () => {
  session.profile = {...session.profile, permissionProfile: "mvp", permissions: ["edit_service", "approve_service"]};
  await open();
  expect(screen.getByRole("checkbox", {name: "Утвердить и опубликовать (главный инженер)"})).toBeVisible();
});

it.each(["engineer", "admin"] as const)("does not offer service approval to %s in MVP", async role => {
  session.profile = {...session.profile, role, permissionProfile: "mvp", permissions: ["edit_service"]};
  await open();
  expect(screen.queryByRole("checkbox", {name: "Утвердить и опубликовать (главный инженер)"})).toBeNull();
});

it("offers a pilot director the same service editing and approval as the chief engineer", async () => {
  session.profile = {...session.profile, role: "director", permissionProfile: "pilot",
    permissions: ["edit_service", "approve_service", "edit_equipment", "site_access"]};
  await open();
  expect(screen.getByRole("checkbox", {name: "Утвердить и опубликовать (главный инженер)"})).toBeVisible();
});

it("preserves legacy admin access to prepare a draft revision without service approval",async()=>{
  session.profile={...session.profile,role:"admin"};
  service.enabled=true;
  const save=vi.spyOn(managementApi,"saveService").mockResolvedValue({...service,enabled:false});
  const user=await open();
  expect(screen.getByRole("region",{name:"Редактор обслуживания"})).toBeVisible();
  expect(screen.queryByRole("checkbox",{name:"Утвердить и опубликовать (главный инженер)"})).toBeNull();
  expect(screen.getByRole("button",{name:"Сохранить обслуживание"})).toBeDisabled();
  await user.click(screen.getByRole("checkbox",{name:"Сохранить новую редакцию как черновик"}));
  await user.click(screen.getByRole("button",{name:"Сохранить обслуживание"}));
  await waitFor(()=>expect(save).toHaveBeenCalledWith("eq",expect.objectContaining({enabled:false,expected_revision:3}),"rule"));
});

it.each([null, "type-id"])("preserves the optional equipment type %s when editing without touching the select", async equipmentType => {
  vi.spyOn(managementApi, "catalog").mockResolvedValue({
    systems: [{ id: "sys", code: "AIR", name: "Воздух" }],
    equipment_types: equipmentType ? [{ id: equipmentType, code: "UNIT", name: "Установка" }] : [],
    skills: [], operations: [],
  });
  vi.spyOn(managementApi, "getEquipment").mockResolvedValue({
    equipment_id: "eq", system_id: "sys", equipment_type_id: equipmentType,
    parent_equipment_id: null, name: "Установка", asset_code: "UNIT-1", serial_number: null,
    commissioned_on: null, location: null, status: "active", revision: 3, properties: {},
  } as EquipmentRecord);
  const save = vi.spyOn(managementApi, "saveEquipment").mockRejectedValue(new Error("Проверка запроса"));
  const user = userEvent.setup();
  render(<MemoryRouter initialEntries={["/settings/equipment?equipment=eq"]}><ServiceSettingsPage /></MemoryRouter>);
  await user.click(await screen.findByText("Паспорт оборудования", {exact: true}));
  await user.click(screen.getByRole("button", {name: "Сохранить оборудование"}));
  await waitFor(() => expect(save).toHaveBeenCalledWith(
    expect.objectContaining({equipment_type_id: equipmentType, expected_revision: 3}), "eq"));
  expect(screen.getByLabelText("Инвентарный номер")).toHaveValue("UNIT-1");
});

it("creates equipment without a type when the type catalog is empty", async () => {
  vi.spyOn(managementApi, "catalog").mockResolvedValue({
    systems: [{id: "sys", code: "AIR", name: "Воздух"}], equipment_types: [], skills: [], operations: [],
  });
  const save = vi.spyOn(managementApi, "saveEquipment").mockRejectedValue(new Error("Проверка запроса"));
  const user = userEvent.setup();
  render(<MemoryRouter initialEntries={["/settings/equipment"]}><ServiceSettingsPage /></MemoryRouter>);
  await user.type(await screen.findByLabelText("Инвентарный номер"), "UNIT-1");
  await user.type(screen.getByLabelText("Название оборудования"), "Установка");
  await user.click(screen.getByRole("button", {name: "Сохранить оборудование"}));
  await waitFor(() => expect(save).toHaveBeenCalledWith(
    expect.objectContaining({system_id: "sys", equipment_type_id: null, asset_code: "UNIT-1"}), undefined));
  expect(screen.getByLabelText("Название оборудования")).toHaveValue("Установка");
});

it("supports a saved TO3 service without replacing its recurrence", async () => {
  service.maintenance_type = "ТО3";
  service.pattern = patternDefaults("2026-11-06", "quarter");
  const save = vi.spyOn(managementApi, "saveService").mockResolvedValue(service);
  const user = await open();
  expect(screen.getByLabelText("Вид ТО")).toHaveValue("ТО3");
  await user.click(screen.getByRole("button", {name: "Сохранить обслуживание"}));
  await waitFor(() => expect(save).toHaveBeenCalledWith("eq", expect.objectContaining({
    maintenance_type: "ТО3", pattern: expect.objectContaining({frequency: "quarter"}),
  }), "rule"));
});

it.each<CalendarPattern["frequency"]>(["day", "week", "month", "quarter", "year", "yearly_count", "dates"])("preserves the complete %s payload when saving one changed field", async frequency => {
  service.pattern = { ...patternDefaults("2026-11-06", frequency), excluded_dates: ["2026-11-15"], ...(frequency === "dates" ? { dates: ["2026-11-10"] } : {}) };
  const original = structuredClone(service);
  const save = vi.spyOn(managementApi, "saveService").mockResolvedValue(service);
  const user = await open();
  await user.clear(screen.getByLabelText("Название обслуживания"));
  await user.type(screen.getByLabelText("Название обслуживания"), "Изменённое название");
  await user.click(screen.getByRole("button", { name: "Сохранить обслуживание" }));
  await waitFor(() => expect(save).toHaveBeenCalledWith("eq", { ...original, title: "Изменённое название", expected_revision: 3 }, "rule"));
});

it("reveals and focuses a required field in a closed section, preserving other values", async () => {
  service.instructions = "";
  const save = vi.spyOn(managementApi, "saveService");
  const user = await open();
  const field = screen.getByLabelText("Инструкция");
  expect(field.closest("details")).not.toHaveAttribute("open");
  await user.click(screen.getByRole("button", { name: "Сохранить обслуживание" }));
  expect(field.closest("details")).toHaveAttribute("open");
  expect(field).toHaveFocus();
  expect(screen.getByRole("alert")).toHaveTextContent("Инструкция");
  expect(screen.getByLabelText("Исходная норма труда")).toHaveValue(0.5);
  expect(save).not.toHaveBeenCalled();
  await user.type(field, "Уточнённая инструкция");
  expect(field.closest("details")).toHaveAttribute("open");
});

it("keeps after_accepted_completion and the distinct save operation", async () => {
  service.basis = "after_accepted_completion";
  service.pattern = patternDefaults("2026-11-06", "month");
  const save = vi.spyOn(managementApi, "saveService").mockResolvedValue(service);
  const equipment = vi.spyOn(managementApi, "saveEquipment");
  const user = await open();
  expect(screen.getByLabelText("Отсчёт обслуживания")).toHaveValue("after_accepted_completion");
  await user.click(screen.getByRole("button", { name: "Сохранить обслуживание" }));
  await waitFor(() => expect(save).toHaveBeenCalled());
  expect(equipment).not.toHaveBeenCalled();
});

it.each(["none", "minimums", "legacy"])("saves an explicit %s photo setting without guessing a minimum", async mode => {
  if (mode === "legacy") Object.assign(service.checklist[0], { photo_policy: { before: 2, after: 1 } });
  const save = vi.spyOn(managementApi, "saveService").mockResolvedValue(service);
  const user = await open();
  await user.click(screen.getByText("Чек-лист исполнения", { exact: true }));
  await user.selectOptions(screen.getByLabelText("Фотофиксация, пункт 1"), mode);
  const submit = screen.getByRole("button", { name: "Сохранить обслуживание" });
  if (mode === "minimums") {
    await user.click(submit);
    expect(save).not.toHaveBeenCalled();
    const minimum = screen.getByLabelText("Минимум фото до, пункт 1");
    expect(minimum).toHaveFocus();
    await user.type(minimum, "2");
    await user.click(screen.getByText("Ракурс и пояснение", { exact: true }));
    await user.type(screen.getByLabelText("Ракурс, пункт 1"), "side");
  }
  await user.click(submit);
  await waitFor(() => expect(save).toHaveBeenCalledWith("eq", expect.objectContaining({
    checklist: [ expect.objectContaining({ photo_policy: mode === "legacy" ? null : mode === "none"
      ? { before: 0, after: 0 } : { before: 2, after: 0, view_key: "side" } }) ],
  }), "rule"));
});
