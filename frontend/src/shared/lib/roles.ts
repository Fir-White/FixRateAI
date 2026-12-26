import type { Role, SessionProfile } from "@/shared/types/domain";

export const SECTION_ROLES: Record<string, Role[]> = {
  documents: ["chief_engineer", "engineer"],
  dispatcher: ["director", "chief_engineer", "engineer", "admin", "dispatcher"],
  equipment: ["director", "chief_engineer", "admin", "dispatcher", "engineer", "executor"],
  calendar: ["director", "chief_engineer", "dispatcher", "engineer", "executor"],
  planning: ["director", "chief_engineer", "dispatcher", "engineer", "admin"],
  tasks: ["director", "chief_engineer", "dispatcher", "engineer"],
  comparisons: ["director", "chief_engineer", "dispatcher", "engineer"],
  reports: ["director", "chief_engineer", "dispatcher", "engineer"],
  procurement: ["director","chief_engineer"],
  statistics: ["director"],
  quality: ["chief_engineer", "engineer"],
  executor: ["executor"],
  service_settings: ["chief_engineer", "admin", "dispatcher", "engineer"],
  workforce_settings: ["chief_engineer", "admin", "dispatcher", "engineer"],
};

const legacyPermissions = {
  create_system: ["chief_engineer","admin","dispatcher"],
  engineering_workspace: ["chief_engineer"],
  order_table: ["chief_engineer"],
  review_report: ["chief_engineer"],
  edit_plan: ["chief_engineer","dispatcher","admin"],
  edit_equipment: ["chief_engineer","admin"],
  edit_service: ["chief_engineer","admin"],
  approve_service: ["chief_engineer"],
  manage_instructions: ["chief_engineer"],
  prepare_catalog: ["chief_engineer","admin"],
  edit_source_workbook: ["chief_engineer"],
  confirm_task_instructions: ["chief_engineer"],
  procurement_read: ["chief_engineer","director"],
  confirm_procurement: ["chief_engineer","director"],
  site_access: ["chief_engineer","admin"],
  approve_exception: ["chief_engineer"],
  configure_ai_model: ["chief_engineer"],
} satisfies Record<string, Role[]>;

export type Permission = keyof typeof legacyPermissions;

const SECTION_PERMISSIONS: Partial<Record<string, Permission>> = {
  documents: "edit_source_workbook",
  quality: "review_report",
  service_settings: "edit_service",
  workforce_settings: "site_access",
};

export function isOperationalProfile(profile: SessionProfile | null | undefined): boolean {
  return profile?.permissionProfile === "mvp" || profile?.permissionProfile === "pilot";
}

export function isChiefEquivalent(profile: SessionProfile | null | undefined): boolean {
  return !!profile && (profile.role === "chief_engineer"
    || (profile.permissionProfile === "pilot" && profile.role === "director"));
}

export function canOpenSection(actor: Role | SessionProfile | null | undefined, section: string): boolean {
  const role = typeof actor === "string" ? actor : actor?.role;
  if (!role) return false;
  const permission = SECTION_PERMISSIONS[section];
  if (typeof actor !== "string" && actor && permission && hasPermission(actor, permission)) return true;
  return !!SECTION_ROLES[section]?.includes(role);
}

export function hasPermission(profile: SessionProfile | null | undefined, permission: Permission): boolean {
  if (!profile) return false;
  if (profile.permissionProfile === "mvp" || profile.permissionProfile === "pilot") {
    return profile.permissions?.includes(permission) === true;
  }
  return (legacyPermissions[permission] as readonly Role[]).includes(profile.role);
}

export function taskPathForRole(role: Role | undefined, taskId: string): string | null {
  if (role === "executor") return `/executor/tasks/${taskId}`;
  return canOpenSection(role, "tasks") ? `/tasks/${taskId}` : null;
}

export const canOperate = (actor: Role | SessionProfile | null | undefined) => {
  const role = typeof actor === "string" ? actor : actor?.role;
  if (!role) return false;
  if (["chief_engineer","engineer","dispatcher"].includes(role)) return true;
  return typeof actor !== "string" && isChiefEquivalent(actor) && hasPermission(actor, "edit_plan");
};

export const ROLE_LABELS: Record<Role, string> = {
  director:"Руководитель",chief_engineer:"Главный инженер",
  admin: "Администратор",
  dispatcher: "Диспетчер",
  engineer: "Инженер",
  executor: "Исполнитель",
};

export const ROLE_DESCRIPTIONS: Record<Role, string> = {
  director:"Просмотр графика и показателей доступных объектов.",chief_engineer:"Регламенты, планирование, назначения, приёмка и доступы сотрудников.",
  admin: "Справочники и доступы. Приёмка требует отдельной роли инженера.",
  dispatcher: "Очередь работ, назначения и контроль просрочек.",
  engineer: "Оперативное планирование, назначения, прогнозы и приёмка работ.",
  executor: "Назначенные задания, чек-лист и фотоотчёт.",
};

export function homePathForRole(role: Role): string {
  switch (role) {
    case "director": return "/director";
    case "chief_engineer": return "/chief-engineer";
    case "engineer": return "/engineer";
    case "executor": return "/executor";
    case "admin": return "/admin";
    case "dispatcher": return "/dispatcher";
  }
}
