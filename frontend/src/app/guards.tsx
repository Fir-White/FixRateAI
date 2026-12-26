import { Navigate, Outlet, useLocation } from "react-router-dom";
import type { ReactNode } from "react";
import { useSession } from "@/shared/session/SessionContext";
import { AccessDeniedPage } from "@/pages/AccessDeniedPage";
import { WorkspaceStartup } from "@/shared/ui/WorkspaceStartup";
import { hasPermission, type Permission } from "@/shared/lib/roles";
import type { Role } from "@/shared/types/domain";

export function RequireSession() {
  const { profile, loading } = useSession();
  const location = useLocation();

  if (loading) return <WorkspaceStartup />;

  if (!profile) {
    const returnTo = `${location.pathname}${location.search}${location.hash}`;
    return <Navigate to="/login" replace state={returnTo === "/" ? undefined : { returnTo }} />;
  }

  return <Outlet />;
}

export function RequireRole({
  roles,
  permission,
  children,
}: {
  roles?: readonly Role[];
  permission?: Permission;
  children: ReactNode;
}) {
  const { profile, loading } = useSession();

  if (loading) return <WorkspaceStartup />;

  if (!profile) {
    return <Navigate to="/login" replace />;
  }

  const allowed = (!roles || roles.includes(profile.role))
    || (!!permission && hasPermission(profile, permission));
  if (!allowed) {
    return <AccessDeniedPage />;
  }

  return children;
}
