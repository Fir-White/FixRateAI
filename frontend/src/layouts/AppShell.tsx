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
  const handleRoleChange = (role: Role) => {
    switchRole(role);
    navigate(homePathForRole(role));
  };
  const warmProfile = () => { void preloadPage("/profile")?.catch(() => {}); };


  return (
    <div className="ops-shell e3-shell min-h-screen text-ink" data-field={field || undefined} data-bottom-navigation={showBottom || undefined}>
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

      <div className="ops-stage" inert={mobileOpen} aria-hidden={mobileOpen || undefined}>
        <header ref={topbarRef} className={engineeringHeader ? "e3-topbar scroll-boundary e3-topbar--engineering" : "e3-topbar scroll-boundary"}>
          <div className="e3-topbar-inner">
            {field && focused
              ? <span className="e3-brand"><AccessBrand /></span>
              : <Link to={home} className="e3-brand" aria-label="FixRate AI" onMouseEnter={()=>warm(home)}><AccessBrand /></Link>}
            {!isMobile && <nav className="e3-navigation" aria-label="Основная навигация">
              {primary.map(item => <Link key={item.to} to={item.to} aria-label={item.label} aria-current={activeTab===item?"page":undefined}
                onClick={event=>{if(pathname===item.to&&event.button===0&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey)event.preventDefault();}}
                onMouseEnter={()=>warm(item.to)} onFocus={()=>warm(item.to)} onPointerDown={()=>warm(item.to)}><span>{item.label}</span></Link>)}
              <Link to={MORE_PATH} aria-current={pathname===MORE_PATH?"page":undefined} data-current={!activeTab||undefined}>
                <span>Ещё</span>
              </Link>
            </nav>}
            <div className="fr-topbar-actions">
              <NavLink to="/assistant" className="e3-assistant-trigger" aria-label={assistantLabel} onMouseEnter={()=>warm("/assistant")} onFocus={()=>warm("/assistant")}>
                <Icon name="assistant" size={22}/>
                <span className="topbar-hint" aria-hidden="true">{assistantLabel}</span>
              </NavLink>
              <MaintenanceInbox/>
              <NavLink to="/profile" className="e3-profile-trigger" aria-label="Учётная запись" onMouseEnter={warmProfile} onFocus={warmProfile} onPointerDown={warmProfile}>
                <span className="e3-profile-initials" aria-hidden="true">{initials}</span>
                <span className="topbar-hint" aria-hidden="true">Учётная запись</span>
              </NavLink>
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
