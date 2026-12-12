import { request } from "./request";
import type { ProcurementItem, ProcurementItemCreate, ProcurementItemEdit, ProcurementPlan } from "@/shared/types/procurement";

const base = "/api/v1/maintenance/procurement";

export const procurementApi = {
  plan: (year: number) => request<ProcurementPlan>(`${base}/plans/${year}`, { cache: "no-store" }),
  create: (year: number, body: ProcurementItemCreate) =>
    request<ProcurementItem>(`${base}/plans/${year}/items`, { method: "POST", body: JSON.stringify(body) }),
  update: (itemId: string, body: ProcurementItemEdit) =>
    request<ProcurementItem>(`${base}/items/${encodeURIComponent(itemId)}`, { method: "PATCH", body: JSON.stringify(body) }),
};
