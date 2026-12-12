import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { ProcurementPage } from "@/pages/ProcurementPage";
import { procurementApi } from "@/shared/api/procurement";
import { registryApi } from "@/shared/api/registry";
import type { ProcurementItem, ProcurementPlan } from "@/shared/types/procurement";

vi.mock("@/shared/api/request", () => ({ DEMO_MODE: false, request: vi.fn() }));
const switchSite = vi.hoisted(() => vi.fn());
vi.mock("@/shared/session/SessionContext", () => ({
  useSession: () => ({ profile: { role: "chief_engineer", siteId: "site", timezone: "Asia/Yekaterinburg" }, switchSite }),
}));

const item: ProcurementItem = {
  item_id: "item-1", site_id: "site", plan_id: "plan", equipment_id: "eq-1",
  equipment_asset_code: "N1", equipment_name: "Насос", name: "Насос", quantity: 2, unit: "шт",
  note: "Резерв", revision: 1, created_at: "2026-12-11T10:00:00+00:00", updated_at: "2026-12-11T10:00:00+00:00",
};
const plan = (year: number, items: ProcurementItem[] = []): ProcurementPlan => ({
  site_id: "site", year, plan_id: "plan", created_at: null, updated_at: null, items, total: items.length,
});

beforeEach(() => {
  vi.restoreAllMocks();
  switchSite.mockReset();
  vi.spyOn(registryApi, "sites").mockResolvedValue([{ site_id: "site", name: "Корпус 1", address: null, timezone: "UTC", role: "chief_engineer" }]);
  vi.spyOn(registryApi, "load").mockResolvedValue({
    site_id: "site", systems: [], sites: [],
    items: [{ equipment_id: "eq-1", asset_code: "N1", name: "Насос", site_id: "site", system_id: "s1", status: "active" }],
  } as never);
});

function open(year: number) {
  return render(<MemoryRouter initialEntries={[`/procurement?site=site&year=${year}`]}><ProcurementPage /></MemoryRouter>);
}

it("keeps the site and year in the link and reopens the saved list", async () => {
  const load = vi.spyOn(procurementApi, "plan").mockResolvedValue(plan(2027, [item]));
  open(2027);
  expect(await screen.findByRole("heading", { name: "Закупки" })).toBeInTheDocument();
  expect(await screen.findByText("Насос")).toBeInTheDocument();
  expect(load).toHaveBeenCalledWith(2027);
  expect(screen.getByLabelText("Год")).toHaveValue("2027");
  expect(screen.getByLabelText("Объект")).toHaveValue("site");
});

it("saves an edited position with its current revision and keeps entered values on failure", async () => {
  vi.spyOn(procurementApi, "plan").mockResolvedValue(plan(2028, [item]));
  const update = vi.spyOn(procurementApi, "update").mockRejectedValueOnce(new Error("REVISION_CONFLICT: данные изменились"));
  const user = userEvent.setup();
  open(2028);
  await user.click(await screen.findByRole("button", { name: "Изменить" }));
  const quantity = screen.getByLabelText("Количество к закупке");
  await user.clear(quantity);
  await user.type(quantity, "3.5");
  await user.click(screen.getByRole("button", { name: "Сохранить позицию" }));
  await waitFor(() => expect(update).toHaveBeenCalledWith("item-1", expect.objectContaining({ quantity: "3.5", expected_revision: 1 })));
  expect(await screen.findByRole("alert")).toHaveTextContent("REVISION_CONFLICT");
  expect(quantity).toHaveValue(3.5);
});

it("requires a name, sends an idempotency key and creates an unlinked purchase position", async () => {
  vi.spyOn(procurementApi, "plan").mockResolvedValue(plan(2029));
  const create = vi.spyOn(procurementApi, "create").mockResolvedValue({ ...item, item_id: "item-2", equipment_id: null, equipment_asset_code: null, equipment_name: null, name: "Фильтр", quantity: 4, unit: "шт" });
  const user = userEvent.setup();
  open(2029);
  await user.click(await screen.findByRole("button", { name: "Добавить позицию" }));
  await user.click(screen.getByRole("button", { name: "Добавить в список" }));
  expect(screen.getByRole("alert")).toHaveTextContent("Наименование");
  expect(create).not.toHaveBeenCalled();
  await user.type(screen.getByLabelText("Наименование позиции"), "Фильтр");
  await user.clear(screen.getByLabelText("Количество к закупке"));
  await user.type(screen.getByLabelText("Количество к закупке"), "4");
  await user.click(screen.getByRole("button", { name: "Добавить в список" }));
  await waitFor(() => expect(create).toHaveBeenCalledWith(2029, expect.objectContaining({ name: "Фильтр", unit: "шт", quantity: "4", equipment_id: null })));
  expect(create.mock.calls[0][1].idempotency_key).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
  expect(await screen.findByText("Позиция добавлена в годовой список")).toBeInTheDocument();
});

it("reopens a saved year outside the default selector range", async () => {
  const load = vi.spyOn(procurementApi, "plan").mockResolvedValue(plan(2035));
  open(2035);
  expect(await screen.findByRole("heading", { name: "Закупки" })).toBeInTheDocument();
  expect(load).toHaveBeenCalledWith(2035);
  expect(screen.getByLabelText("Год")).toHaveValue("2035");
});
