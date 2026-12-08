import { Link } from "react-router-dom";
import { Icon } from "@/shared/ui/Icon";
import { activeNavigationItem, MORE_PATH, type NavigationItem } from "./navigation";

export function MobileBottomNavigation({ items, pathname, warm }: {
  items: readonly NavigationItem[];
  pathname: string;
  warm: (path: string) => void;
}) {
  const active = activeNavigationItem(items, pathname);
  const moreActive = !active;
  return <nav aria-label="Быстрые разделы" className="e3-bottom-navigation">
    {items.map(item => <Link
      key={item.to}
      to={item.to}
      state={{ restoreWorkspaceView: true }}
      aria-current={active === item ? "page" : undefined}
      onClick={event => {
        if (pathname === item.to && event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) event.preventDefault();
      }}
      onFocus={() => warm(item.to)}
      onPointerDown={() => warm(item.to)}
    >
      <span className="e3-bottom-icon"><Icon name={item.icon} size={22}/></span>
      <span>{item.phoneLabel ?? item.label}</span>
    </Link>)}
    <Link to={MORE_PATH} state={{ restoreWorkspaceView: true }} aria-current={pathname === MORE_PATH ? "page" : undefined} data-current={moreActive || undefined}
      onClick={event => {
        if (pathname === MORE_PATH && event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) event.preventDefault();
      }}>
      <span className="e3-bottom-icon"><Icon name="more" size={22}/></span>
      <span>Ещё</span>
    </Link>
  </nav>;
}
