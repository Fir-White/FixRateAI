import type { Role } from "@/shared/types/domain";
import type { IconName } from "@/shared/ui/Icon";
import { homePathForRole } from "@/shared/lib/roles";

export interface NavigationItem {
  to: string;
  label: string;
  icon: IconName;
  end?: boolean;
  group?: string;
  activePaths?: readonly string[];
  phoneLabel?: string;
}

const sections = {
  procurement: { to: "/procurement", label: "Закупки", icon: "report", group: "Работа" },
  statistics: { to: "/statistics", label: "Статистика", icon: "forecast", group: "Аналитика" },
  calendar: { to: "/calendar", label: "Календарь", icon: "calendar", group: "График", activePaths: ["/my-shifts", "/comparisons"] },
  planning: { to: "/planning", label: "Планирование ТО", phoneLabel: "План", icon: "calendar", group: "Работа", activePaths: ["/calendar", "/comparisons"] },
  scheduleFiles: { to: "/planning", label: "Графики ТО", icon: "calendar", group: "Работа" },
  catalogFiles: { to: "/planning", label: "Файлы регламентов", icon: "service", group: "Подготовка" },
  tasks: { to: "/tasks", label: "Наряды", icon: "tasks", group: "Работа" },
  myTasks: { to: "/executor/tasks", label: "Мои задания", phoneLabel: "Задания", icon: "tasks", group: "Моя работа" },
  quality: { to: "/quality", label: "Приёмка работ", phoneLabel: "Приёмка", icon: "quality", group: "Работа" },
  equipment: { to: "/equipment", label: "Оборудование", phoneLabel: "Реестр", icon: "equipment", group: "Подготовка", activePaths: ["/settings/equipment"] },
  regulations: { to: "/settings/equipment", label: "Регламенты", icon: "service", group: "Подготовка" },
  workforce: { to: "/settings/workforce", label: "Команда и смены", phoneLabel: "Команда", icon: "workforce", group: "Подготовка" },
  reports: { to: "/reports", label: "Отчёты", icon: "report", group: "Аналитика" },
  forecasts: { to: "/comparisons", label: "Прогнозы", icon: "forecast", group: "Аналитика" },
  myReports: { to: "/executor/reports", label: "Мои отчёты", icon: "report", group: "Моя работа" },
  myShifts: { to: "/my-shifts", label: "Мои смены", icon: "clock", group: "Моя работа" },
  assistant: { to: "/assistant", label: "ИИ-помощник", icon: "assistant", group: "Помощник" },
  profile: { to: "/profile", label: "Профиль", icon: "user", group: "Аккаунт" },
} as const satisfies Record<string, NavigationItem>;

type Section = keyof typeof sections;

const navigationByRole = {
  director: { primary: ["procurement", "statistics", "calendar"], more: ["tasks", "equipment", "forecasts"] },
  chief_engineer: { primary: ["planning", "tasks", "quality"], more: ["procurement", "equipment", "workforce", "reports"] },
  engineer: { primary: ["tasks", "quality", "calendar"], more: ["scheduleFiles", "equipment", "reports"] },
  dispatcher: { primary: ["tasks", "calendar"], more: ["equipment", "workforce"] },
  admin: { primary: ["equipment", "workforce"], more: ["regulations", "catalogFiles"] },
  executor: { primary: ["myTasks", "calendar"], more: ["equipment", "myReports", "myShifts"] },
} as const satisfies Record<Role, { primary: readonly Section[]; more: readonly Section[] }>;

export function workspaceNavigation(role: Role,_training=false) {
  const { primary, more } = navigationByRole[role];
  const home: NavigationItem = {
    to: homePathForRole(role),
    label: role === "director" ? "Обзор объекта" : role === "executor" ? "Мой день" : "Рабочий день",
    phoneLabel: role === "director" ? "Обзор" : "День",
    icon: "dashboard",
    group: role === "executor" ? "Моя работа" : "Работа",
    end: true,
  };
  if(role==='director')return {
    primary:[
      {...home,group:'Управление'},
      {...sections.procurement,group:'Управление'},
      {...sections.tasks,group:'Управление'},
      {...sections.calendar,group:'Управление'},
    ],
    more:[
      {...sections.equipment,group:'Управление'},
      {...sections.statistics,group:'Аналитика'},
      {...sections.forecasts,group:'Аналитика'},
      {...sections.assistant,group:'Сервис'},
      {...sections.profile,group:'Сервис'},
    ],
  };
  if(role==='chief_engineer')return {
    primary:[
      {...home,label:'Главная',phoneLabel:'Главная'},
      {to:'/planning?mode=documents',label:'Документы',phoneLabel:'Документы',icon:'report' as const,group:'Работа'},
      {...sections.equipment,label:'Объект',phoneLabel:'Объект',group:'Работа'},
      {...sections.planning,label:'Планирование',phoneLabel:'План',group:'Работа'},
      {...sections.tasks,label:'Работы',phoneLabel:'Работы',group:'Работа'},
    ],
    more:[
      {...sections.workforce,label:'Сотрудники и смены',group:'Ресурсы и учёт'},
      {...sections.quality,label:'Приёмка работ',group:'Ресурсы и учёт'},
      {...sections.calendar,label:'Календарь ППР',group:'Ресурсы и учёт'},
      {...sections.reports,label:'Аналитика и отчёты',group:'Ресурсы и учёт'},
      {...sections.assistant,group:'Ресурсы и учёт'},
      sections.profile,
    ],
  };
  return {
    primary: [home, ...primary.map(key => sections[key])],
    more: [...more.map(key => sections[key]), sections.assistant, sections.profile],
  };
}

export function activeNavigationItem(items: readonly NavigationItem[], pathname: string) {
  return items.find(item => item.to === pathname)
    ?? items.find(item => !item.end && pathname.startsWith(item.to + "/"))
    ?? items.find(item => item.activePaths?.some(path => pathname === path || pathname.startsWith(path + "/")));
}

export const MORE_PATH = "/more";

export function isFocusedPhoneRoute(pathname: string): boolean {
  return pathname === "/assistant" || /^\/(?:executor\/tasks|quality|tasks)\/[^/]+/.test(pathname);
}
