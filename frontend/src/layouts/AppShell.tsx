import { MaintenanceInbox } from "@/features/notifications/MaintenanceInbox";
import { DEMO_MODE } from "@/shared/api/request";
import { useEffect, useRef, useState } from "react";
import {
  Outlet,
  NavLink,
  Link,
  useLocation,
  useNavigationType,
  useNavigate,
} from "react-router-dom";
import { IconButton } from "@/shared/ui/Button";
import { Select } from "@/shared/ui/Form";
import { Icon } from "@/shared/ui/Icon";
import { useSession } from "@/shared/session/SessionContext";
import { ROLE_LABELS, canOpenSection, homePathForRole, hasPermission } from "@/shared/lib/roles";
import type { Role } from "@/shared/types/domain";
import { usePageEntry } from "@/shared/motion/usePageEntry";
import { useScrollBoundary } from "@/shared/lib/useScrollBoundary";
import { isBoolean, useWorkspaceState } from "@/shared/lib/workspaceState";
import { isAuthEntryNavigation } from "@/shared/motion/authEntry";
import { Sidebar } from "./Sidebar";
import { activeNavigationItem, isFocusedPhoneRoute, MORE_PATH, workspaceNavigation } from "./navigation";
import { MobileBottomNavigation } from "./MobileBottomNavigation";
import { WorkspaceMore } from "./WorkspaceMore";
import { WorkspaceSite } from "./WorkspaceSite";
import "./operations.css";
import { ContentTheme } from "@/shared/ui/ContentTheme";
import { preloadPage } from "@/app/pageModules";
import { SectionNavigation } from "./SectionNavigation";
import { AccessBrand } from "@/shared/ui/Brand";
import { useApiQueryCache } from "@/shared/lib/ApiQueryProvider";
import { warmWorkspacePath } from "@/features/navigation/warmWorkspacePath";
import { WorkspaceSearch } from "./WorkspaceSearch";
import "./e3-shell.css";
import { FIELD_MEDIA } from "@/features/executor/fieldViewport";
import { useMediaQuery } from "@/shared/lib/useMediaQuery";
import "./field-mobile.css";

const ROLES: Role[] = ["director","chief_engineer","dispatcher", "engineer", "executor", "admin"];
const PHONE_MEDIA = "(max-width: 767px)";

export function AppShell({ executor = false }: { executor?: boolean }) {
  const { profile, switchRole } = useSession();
  const navigate = useNavigate();
  const location = useLocation();
  const navigationType = useNavigationType();
  const cache = useApiQueryCache();
  const contentRef = useRef<HTMLElement>(null);
  const topbarRef = useRef<HTMLElement>(null);
  useScrollBoundary(topbarRef);
  usePageEntry(contentRef, location.key, isAuthEntryNavigation(location.state, navigationType));
  const [menuOpen, setMenuOpen] = useWorkspaceState("sidebar.mobile-open", false, isBoolean);
  const [sidebarCollapsed, setSidebarCollapsed] = useWorkspaceState("sidebar.desktop-collapsed", false, isBoolean);
  const previousPath = useRef(location.pathname);
  const [isMobile, setIsMobile] = useState(() => window.matchMedia?.("(max-width: 1099px)")?.matches ?? false);
  const [isPhone, setIsPhone] = useState(() => window.matchMedia?.(PHONE_MEDIA)?.matches ?? false);
  const fieldViewport = useMediaQuery(FIELD_MEDIA);
  const pathname = location.pathname.replace(/\/+$/, "");
  const field = fieldViewport && profile?.role === "executor";
  const tabsPossible = field || isPhone;
  const mobileOpen = isMobile && menuOpen && !field && !(tabsPossible && !isFocusedPhoneRoute(pathname));

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(max-width: 1099px)");
    const phone = window.matchMedia(PHONE_MEDIA);
    const synchronize = () => {
      setIsMobile(media.matches);
      setIsPhone(phone.matches);
      if (!media.matches) setMenuOpen(false);
    };
    synchronize();
    media.addEventListener("change", synchronize);
    phone.addEventListener("change", synchronize);
    return () => { media.removeEventListener("change", synchronize); phone.removeEventListener("change", synchronize); };
  }, []);

  useEffect(() => {
    if (previousPath.current !== location.pathname) {
      previousPath.current = location.pathname;
      setMenuOpen(false);
    }
  }, [location.pathname]);

  if (!profile) {
    return null;
  }

  const { primary, more } = workspaceNavigation(profile.role,profile.trainingSite);
  const items = [...primary, ...more];
  const searchItems: {to: string; label: string}[] = [...items];
  if (!items.some(item => item.to === "/calendar") && canOpenSection(profile.role, "calendar")) {
    searchItems.push({to: "/calendar", label: "Действующий календарь"});
  }
  if (!items.some(item => item.to === "/settings/equipment") && canOpenSection(profile.role, "service_settings")) {
    searchItems.push({to: "/settings/equipment", label: "Настройка обслуживания"});
  }
  const activeTab = activeNavigationItem(primary, pathname);
  const home = homePathForRole(profile.role);
  const focused = isFocusedPhoneRoute(pathname);
  const engineeringHeader = hasPermission(profile,"engineering_workspace");
  const assistantLabel = "ИИ-помощник";
  const showBottom = tabsPossible && !focused;
  const warm = (path: string) => warmWorkspacePath(cache,path,profile.timezone,profile.role);
  const initials = profile.name.trim().split(/\s+/).slice(0,2).map(part => [...part][0]).join("").toLocaleUpperCase("ru-RU");
  const todayLabel = new Intl.DateTimeFormat("ru-RU", {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: profile.timezone || "Asia/Yekaterinburg",
  }).format(new Date());
  const formattedToday = todayLabel.charAt(0).toUpperCase() + todayLabel.slice(1);
  const desktopSidebar = !isMobile && !field;
  const sectionForPath = (to: string): string | null => {
    const clean = to.split("?")[0];
    if (clean === "/procurement") return "procurement";
    if (clean === "/statistics") return "statistics";
    if (clean === "/calendar") return "calendar";
    if (clean === "/planning") return "planning";
    if (clean === "/tasks") return "tasks";
    if (clean === "/quality") return "quality";
    if (clean === "/equipment") return "equipment";
    if (clean === "/settings/equipment") return "service_settings";
    if (clean === "/settings/workforce") return "workforce_settings";
    if (clean === "/reports") return "reports";
    if (clean === "/comparisons") return "comparisons";
    if (clean.startsWith("/executor")) return "executor";
    return null;
  };
  const allowNav = (to: string) => {
    const sec = sectionForPath(to);
    return !sec || canOpenSection(profile.role, sec);
  };
  const visiblePrimary = primary.filter(item => allowNav(item.to));
  const secondaryNav = pathname===MORE_PATH?[]:more.filter(item => item.to !== "/profile" && item.to !== "/assistant" && allowNav(item.to));
  const handleRoleChange = (role: Role) => {
    switchRole(role);
    navigate(homePathForRole(role));
  };
  const warmProfile = () => { void preloadPage("/profile")?.catch(() => {}); };


  return (
    <div
      className={`ops-shell e3-shell min-h-screen text-ink ${desktopSidebar ? "st-shell-desktop" : ""} ${desktopSidebar && sidebarCollapsed ? "st-shell-collapsed" : ""}`}
      data-field={field || undefined}
      data-bottom-navigation={showBottom || undefined}
    >
      <a
        href={executor ? "#executor-content" : "#main-content"}
        className="sr-only z-[60] rounded-lg bg-ink px-4 py-2 text-sm font-semibold text-canvas focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Перейти к содержимому
      </a>

      {isMobile && !showBottom && !field && <Sidebar
        role={profile.role}
        timezone={profile.timezone}
        items={items}
        open={mobileOpen}
        onClose={() => setMenuOpen(false)}
      />}

      {desktopSidebar && (
        <aside className="st-sidebar" aria-label="Навигация по системе">
          <div className="st-sidebar-head">
            <Link to={home} className="st-sidebar-brand" aria-label="FixRate AI" onMouseEnter={() => warm(home)}>
              <AccessBrand />
            </Link>
            <button
              type="button"
              className="st-collapse-btn"
              onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
              aria-label={sidebarCollapsed ? "Развернуть меню" : "Свернуть меню"}
              title={sidebarCollapsed ? "Развернуть меню" : "Свернуть меню"}
            >
              <Icon name="chevron" size={14} />
            </button>
          </div>

          {!sidebarCollapsed && (
            <div className="st-site-box">
              <span className="st-site-label">Текущий объект</span>
              <WorkspaceSite name={profile.siteName} selected={profile.siteId} />
            </div>
          )}

          <div className="st-nav scroll-boundary">
            <nav className="st-nav-group" aria-label="Основная навигация">
              {visiblePrimary.map(item => {
                const isDocumentsItem = item.to === "/documents" || item.to === "/planning?mode=documents";
                const sp = new URLSearchParams(location.search);
                const isPlanMatrix =
                  (pathname === "/planning" && sp.get("mode") !== "documents") ||
                  ((pathname === "/planning" || pathname === "/documents") &&
                    (sp.get("tab") === "plan" || (!!sp.get("trainingVersion") && !sp.has("tab"))));
                const isDocumentsRoute = (pathname === "/planning" || pathname === "/documents") && !isPlanMatrix;
                const isActive = isDocumentsItem
                  ? isDocumentsRoute
                  : item.to === "/planning"
                  ? isPlanMatrix
                  : activeTab === item;
                return (
                  <Link
                    key={item.to}
                    to={item.to}
                    aria-label={item.label}
                    title={sidebarCollapsed ? item.label : undefined}
                    aria-current={isActive ? "page" : undefined}
                    className={`st-nav-item ${isActive ? "is-active" : ""}`}
                    onMouseEnter={() => warm(item.to)}
                    onFocus={() => warm(item.to)}
                    onPointerDown={() => warm(item.to)}
                  >
                    <span className="st-nav-icon"><Icon name={item.icon} size={18} /></span>
                    {!sidebarCollapsed && <span className="st-nav-label">{item.label}</span>}
                  </Link>
                );
              })}
              <Link to={MORE_PATH} aria-label="Ещё" className="st-nav-item" aria-current={pathname===MORE_PATH?'page':undefined}>
                <span className="st-nav-icon">•••</span>{!sidebarCollapsed&&<span>Ещё</span>}
              </Link>
            </nav>

            {secondaryNav.length > 0 && (
              <div className="st-nav-group st-nav-group--secondary">
                {!sidebarCollapsed && <div className="st-nav-heading">Ресурсы и учёт</div>}
                {secondaryNav.map(item => {
                  const isActive = activeNavigationItem([item], pathname) === item;
                  return (
                    <Link
                      key={item.to}
                      to={item.to}
                      title={sidebarCollapsed ? item.label : undefined}
                      aria-current={isActive ? "page" : undefined}
                      className={`st-nav-item ${isActive ? "is-active" : ""}`}
                      onMouseEnter={() => warm(item.to)}
                      onFocus={() => warm(item.to)}
                      onPointerDown={() => warm(item.to)}
                    >
                      <span className="st-nav-icon"><Icon name={item.icon} size={18} /></span>
                      {!sidebarCollapsed && <span className="st-nav-label">{item.label}</span>}
                    </Link>
                  );
                })}
              </div>
            )}
          </div>

          <div className="st-sidebar-foot">
            <NavLink
              to="/profile"
              aria-label="Учётная запись"
              className="st-user-card"
              title={sidebarCollapsed ? `${profile.name} · ${ROLE_LABELS[profile.role]}` : undefined}
              onMouseEnter={warmProfile}
              onFocus={warmProfile}
              onPointerDown={warmProfile}
            >
              <span className="st-user-avatar" aria-hidden="true">{initials}</span>
              {!sidebarCollapsed && (
                <span className="st-user-meta">
                  <strong>{profile.name}</strong>
                  <small>{ROLE_LABELS[profile.role]}</small>
                </span>
              )}
            </NavLink>
          </div>
        </aside>
      )}

      <div className="ops-stage st-stage" inert={mobileOpen} aria-hidden={mobileOpen || undefined}>
        <header ref={topbarRef} className={desktopSidebar ? "st-topbar scroll-boundary" : (engineeringHeader ? "e3-topbar scroll-boundary e3-topbar--engineering" : "e3-topbar scroll-boundary")}>
          <div className={desktopSidebar ? "st-topbar-inner" : "e3-topbar-inner"}>
            {desktopSidebar ? (
              <div className="st-topbar-context">
                <span className="st-context-pill">
                  <span className="st-context-live-dot" aria-hidden="true" />
                  <span className="st-context-site">{profile.siteName}</span>
                </span>
                <span className="st-context-date">{formattedToday}</span>
              </div>
            ) : (
              field && focused
                ? <span className="e3-brand"><AccessBrand /></span>
                : <Link to={home} className="e3-brand" aria-label="FixRate AI" onMouseEnter={()=>warm(home)}><AccessBrand /></Link>
            )}
            <div className="fr-topbar-actions">
              <NavLink
                to="/assistant"
                className={desktopSidebar ? "st-ai-pill" : "e3-assistant-trigger"}
                aria-label={assistantLabel}
                onMouseEnter={()=>warm("/assistant")}
                onFocus={()=>warm("/assistant")}
              >
                <Icon name="assistant" size={desktopSidebar ? 16 : 22}/>
                {desktopSidebar ? <span>Диалоги</span> : <span className="topbar-hint" aria-hidden="true">{assistantLabel}</span>}
              </NavLink>
              <MaintenanceInbox/>
              {!desktopSidebar && (
                <NavLink to="/profile" className="e3-profile-trigger" aria-label="Учётная запись" onMouseEnter={warmProfile} onFocus={warmProfile} onPointerDown={warmProfile}>
                  <span className="e3-profile-initials" aria-hidden="true">{initials}</span>
                  <span className="topbar-hint" aria-hidden="true">Учётная запись</span>
                </NavLink>
              )}
              {DEMO_MODE && (
                <div className="fr-topbar-actions">
                  <span className="fr-demo-badge">DEMO</span>
                  <Select
                    aria-label="Демонстрационная роль"
                    value={profile.role}
                    onChange={(event) =>
                      handleRoleChange(event.target.value as Role)
                    }
                    className="fr-role-switch h-9 w-auto max-w-36 text-xs"
                  >
                    {ROLES.map((role) => (
                      <option key={role} value={role}>
                        {ROLE_LABELS[role]}
                      </option>
                    ))}
                  </Select>
                </div>
              )}
              {field && pathname === "/assistant" && <Link to={MORE_PATH} className="field-chat-more">Ещё</Link>}
              {isMobile && !showBottom && !field && <IconButton label="Открыть меню" variant="ghost" aria-expanded={mobileOpen} aria-controls="application-sidebar" onClick={() => setMenuOpen(true)}><Icon name="menu" size={20}/></IconButton>}
            </div>
          </div>
        </header>
        <WorkspaceSearch items={searchItems}/>

        <main
          ref={contentRef}
          id={executor ? "executor-content" : "main-content"}
          tabIndex={-1}
          className={`ops-main mx-auto px-4 py-6 sm:px-6 lg:px-8 lg:py-10 ${profile.role === "executor" ? "workspace-executor-main" : ""} ${location.pathname.replace(/\/+$/, "") === "/assistant" ? "ops-main--assistant" : ""}`}
        >
          <ContentTheme>{pathname === MORE_PATH
            ? <WorkspaceMore profile={profile} initials={initials} warm={warm} items={more}/>
            : <>{!(field && pathname === "/calendar") && <SectionNavigation/>}<Outlet /></>}</ContentTheme>
        </main>
        {showBottom && <MobileBottomNavigation items={primary} pathname={pathname} warm={warm}/>}
      </div>
    </div>
  );
}
