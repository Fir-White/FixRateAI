import { expect, it } from "vitest";
import { canOpenSection, canOperate, hasPermission, isChiefEquivalent } from "@/shared/lib/roles";
import { workspaceNavigation } from "@/layouts/navigation";
import type { SessionProfile } from "@/shared/types/domain";

const director = (permissionProfile?: SessionProfile["permissionProfile"], permissions: string[] = []): SessionProfile => ({
  userId: "director", role: "director", name: "Учебная запись", email: "director@example.test",
  siteName: "Учебный объект", timezone: "UTC", permissionProfile, permissions,
});

const chiefPermissions = ["engineering_workspace", "order_table", "review_report", "edit_plan",
  "edit_equipment", "edit_service", "approve_service", "manage_instructions", "prepare_catalog",
  "edit_source_workbook", "confirm_task_instructions", "procurement_read", "confirm_procurement",
  "site_access", "create_system", "configure_ai_model"];

it("pilot director uses server chief-equivalent permissions while legacy and mvp stay read-only", () => {
  const pilot = director("pilot", chiefPermissions);
  expect(isChiefEquivalent(pilot)).toBe(true);
  expect(hasPermission(pilot, "site_access")).toBe(true);
  expect(hasPermission(pilot, "edit_source_workbook")).toBe(true);
  expect(canOperate(pilot)).toBe(true);
  for (const section of ["documents", "quality", "service_settings", "workforce_settings", "planning", "tasks"]) {
    expect(canOpenSection(pilot, section)).toBe(true);
  }
  expect(canOpenSection(pilot, "executor")).toBe(false);
  expect(canOpenSection(pilot, "statistics")).toBe(true);

  for (const readOnly of [director(), director("mvp", ["procurement_read", "confirm_procurement"])]) {
    expect(isChiefEquivalent(readOnly)).toBe(false);
    expect(canOperate(readOnly)).toBe(false);
    expect(hasPermission(readOnly, "edit_source_workbook")).toBe(false);
    expect(canOpenSection(readOnly, "quality")).toBe(false);
    expect(canOpenSection(readOnly, "workforce_settings")).toBe(false);
  }
});

it("pilot director gets the chief operational menu without rewriting the director role", () => {
  const pilot = [...workspaceNavigation("director", false, "pilot").primary,
    ...workspaceNavigation("director", false, "pilot").more].map(item => item.to);
  expect(pilot).toEqual(["/director", "/documents", "/equipment", "/planning", "/tasks",
    "/settings/workforce", "/reports", "/statistics", "/profile"]);
  const legacy = [...workspaceNavigation("director").primary, ...workspaceNavigation("director").more].map(item => item.to);
  expect(legacy).toEqual(["/director", "/equipment", "/tasks", "/calendar", "/reports", "/statistics", "/profile"]);
});
