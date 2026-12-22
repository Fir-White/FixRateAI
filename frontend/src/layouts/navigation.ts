import type { Role } from "@/shared/types/domain";
import type { IconName } from "@/shared/ui/Icon";
import { SECTION_ROLES } from "@/shared/lib/roles";

export interface NavigationItem {
  to: string;
  label: string;
  icon: IconName;
  roles: readonly Role[];
  end?: boolean;
  group?: string;
  activePaths?: readonly string[];
}

// One source for the role-based sidebar links.
export const NAVIGATION_ITEMS: readonly NavigationItem[] = [
  { to: "/assistant", label: "ИИ-помощник", icon: "assistant", roles: ["director","chief_engineer","engineer","dispatcher","admin","executor"], group: "Помощник" },
  { to: "/dispatcher", label: "Рабочий день", icon: "dashboard", roles: SECTION_ROLES.dispatcher, group: "Работа" },
  { to: "/executor", label: "Мой день", icon: "dashboard", roles: SECTION_ROLES.executor, group: "Моя работа", end: true, activePaths: ["/calendar", "/my-shifts"] },
  { to: "/executor/tasks", label: "Мои задания", icon: "tasks", roles: SECTION_ROLES.executor, group: "Моя работа" },
  { to: "/planning", label: "Планирование ТО", icon: "calendar", roles: SECTION_ROLES.planning, group: "Работа", activePaths: ["/calendar", "/comparisons"] },
  { to: "/tasks", label: "Задания", icon: "tasks", roles: SECTION_ROLES.tasks, group: "Работа" },
  { to: "/quality", label: "Приёмка работ", icon: "quality", roles: SECTION_ROLES.quality, group: "Работа" },
  { to: "/equipment", label: "Оборудование", icon: "equipment", roles: SECTION_ROLES.equipment, group: "Подготовка", activePaths: ["/settings/equipment"] },
  { to: "/procurement", label: "Закупки", icon: "equipment", roles: SECTION_ROLES.procurement, group: "Подготовка" },
  { to: "/settings/workforce", label: "Команда и смены", icon: "workforce", roles: SECTION_ROLES.workforce_settings, group: "Подготовка" },
  { to: "/executor/reports", label: "Мои отчёты", icon: "report", roles: SECTION_ROLES.executor, group: "Моя работа" },
  { to: "/reports", label: "Отчёты", icon: "report", roles: SECTION_ROLES.reports, group: "Аналитика" },
];

const PHONE_TABS = {
  executor: [["/executor", "День"], ["/executor/tasks", "Задания"], ["/calendar", "Календарь"]],
  chief_engineer: [["/chief-engineer", "День"], ["/tasks", "Наряды"], ["/quality", "Приёмка"], ["/planning", "План"]],
} as const;

export function phoneTabs(role: Role, items: readonly NavigationItem[]) {
  const paths = role === "executor" || role === "chief_engineer" ? PHONE_TABS[role] : [];
  return paths.flatMap(([path, label]) => {
    const item = items.find(candidate => candidate.to === path);
    return item ? [{ ...item, label }] : [];
  });
}

export const MORE_PATH = "/more";
export const PHONE_ROLES = ["executor", "chief_engineer"] as const;

export function isFocusedPhoneRoute(pathname: string): boolean {
  return pathname === "/assistant" || /^\/(?:executor\/tasks|quality|tasks)\/[^/]+/.test(pathname);
}
