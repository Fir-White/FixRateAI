import { useCallback, useEffect, useId, useMemo, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation } from "react-router-dom";
import { DEMO_MODE, request } from "@/shared/api/request";
import { taskPathForRole } from "@/shared/lib/roles";
import { useSession } from "@/shared/session/SessionContext";
import { dateTimeFormatter } from "@/shared/lib/dateTimeFormatter";
import { Icon, type IconName } from "@/shared/ui/Icon";
import "./notifications.css";

interface Notification {
  id: string;
  message: string;
  taskId: string | null;
  instructionProposalId?: string;
  navigateTo?: string;
  createdAt: string;
  readAt: string | null;
}

const endpoint = "/api/v1/maintenance/notifications";

type Tone = "danger" | "warning" | "success" | "neutral";
function presentation(message: string): { label: string; icon: IconName; tone: Tone } {
  const text = message.toLocaleLowerCase("ru-RU");
  if (text.includes("просроч")) return { label: "Сроки", icon: "alert", tone: "danger" };
  if (text.includes("доработ")) return { label: "Доработка", icon: "alert", tone: "warning" };
  if (text.includes("приёмк") || text.includes("приемк")) return { label: "Контроль качества", icon: "quality", tone: "neutral" };
  if (text.includes("принят")) return { label: "Приёмка", icon: "check", tone: "success" };
  if (text.includes("назнач")) return { label: "Новое задание", icon: "tasks", tone: "neutral" };
  return { label: "Событие", icon: "bell", tone: "neutral" };
}

function notificationTime(value: string, timezone: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  try {
    return dateTimeFormatter("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: timezone }).format(date).replace(" г.", "");
  } catch {
    return dateTimeFormatter("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }).format(date).replace(" г.", "");
  }
}

export function MaintenanceInbox() {
  const { profile } = useSession();
  const { pathname } = useLocation();
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const version = useRef(0);
  const mounted = useRef(false);
  const busyRef = useRef(false);
  const [open, setOpen] = useState(false);
  const [present, setPresent] = useState(false);
  const [panelMounted, setPanelMounted] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [items, setItems] = useState<Notification[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [position, setPosition] = useState({ top: 69, right: 28 });
  const place = useCallback(() => {
    const bounds = trigger.current?.getBoundingClientRect();
    if (!bounds) return;
    const top = Math.round(bounds.bottom + 1), right = Math.max(12, Math.round(window.innerWidth - bounds.right));
    setPosition(previous => previous.top === top && previous.right === right ? previous : { top, right });
  }, []);

  const load = useCallback(async (initial = false) => {
    if (!profile || busyRef.current) return;
    const current = ++version.current;
    if (initial) setLoading(true);
    try {
      const data = DEMO_MODE ? [] : await request<Notification[]>(endpoint);
      if (mounted.current && current === version.current) {
        setItems(previous => previous.length === data.length && previous.every((item, index) => {
          const next = data[index];
           return item.id === next.id && item.message === next.message && item.taskId === next.taskId &&
             item.instructionProposalId === next.instructionProposalId && item.navigateTo===next.navigateTo && item.createdAt === next.createdAt && item.readAt === next.readAt;
        }) ? previous : data);
        setError("");
      }
    } catch {
      if (mounted.current && current === version.current) setError("Не удалось загрузить уведомления. Проверьте соединение и попробуйте снова.");
    } finally {
      if (mounted.current && current === version.current) setLoading(false);
    }
  }, [profile?.userId, profile?.siteId]);

  useEffect(() => {
    mounted.current = true; setItems([]); setError(""); setOpen(false); setPresent(false); setPanelMounted(false); setConfirmClear(false); busyRef.current = false; setBusy(null);
    void load(true);
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 30_000);
    const wake = () => { if (!document.hidden) void load(); };
    document.addEventListener("visibilitychange", wake);
    return () => { mounted.current = false; version.current++; window.clearInterval(timer); document.removeEventListener("visibilitychange", wake); };
  }, [load]);
  useEffect(() => {
    if (loading || panelMounted || !profile) return;
    // Lay out the hidden list during idle time, never on the first bell click.
    if (typeof window.requestIdleCallback === "function") {
      const idle = window.requestIdleCallback(() => { place(); setPanelMounted(true); }, { timeout: 1000 });
      return () => window.cancelIdleCallback(idle);
    }
    const timer = window.setTimeout(() => { place(); setPanelMounted(true); }, 150);
    return () => window.clearTimeout(timer);
  }, [loading, panelMounted, profile?.userId, profile?.siteId, place]);
  useEffect(() => {
    if (!open) return;
    window.addEventListener("resize", place, { passive: true });
    window.addEventListener("scroll", place, { passive: true });
    return () => { window.removeEventListener("resize", place); window.removeEventListener("scroll", place); };
  }, [open, place]);
  useEffect(() => {
    if (open) { setPresent(true); return; }
    if (!present) return;
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduced) { setPresent(false); return; }
    const timer = window.setTimeout(() => setPresent(false), 140);
    return () => window.clearTimeout(timer);
  }, [open, present]);
  useEffect(() => { setOpen(false); setConfirmClear(false); }, [pathname]);
  useEffect(() => { if (!open) setConfirmClear(false); }, [open]);
  useEffect(() => {
    if (!open) return;
    // The portal is outside the top bar's DOM order; enter its controls directly.
    panel.current?.querySelector<HTMLButtonElement>(".inbox-close")?.focus({ preventScroll: true });
    function outside(event: PointerEvent) { if (!root.current?.contains(event.target as Node) && !panel.current?.contains(event.target as Node)) setOpen(false); }
    function escape(event: KeyboardEvent) { if (event.key === "Escape") { setOpen(false); trigger.current?.focus(); } }
    document.addEventListener("pointerdown", outside); document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("pointerdown", outside); document.removeEventListener("keydown", escape); };
  }, [open]);

  const markRead = useCallback(async (notifications: Notification[]) => {
    if (busyRef.current || !notifications.length) return;
    busyRef.current = true; const current = ++version.current;
    setBusy(notifications.length === 1 ? notifications[0].id : "all"); setError("");
    for (const item of notifications) {
      const readAt = new Date().toISOString();
      setItems(previous => previous.map(n => n.id === item.id ? { ...n, readAt } : n));
      try {
        const result = await request<{ read: boolean }>(`${endpoint}/${encodeURIComponent(item.id)}/read`, { method: "POST", body: "{}" });
        if (result.read !== true) throw new Error("Read acknowledgement missing");
        if (!mounted.current || current !== version.current) return;
      } catch {
        if (mounted.current && current === version.current) {
          setItems(previous => previous.map(n => n.id === item.id ? { ...n, readAt: item.readAt } : n));
          setError("Не удалось отметить уведомление прочитанным. Попробуйте ещё раз.");
        }
        break;
      }
    }
    if (mounted.current && current === version.current) { busyRef.current = false; setBusy(null); setLoading(false); }
  }, []);

  const markAllRead = async () => {
    if (busyRef.current) return;
    busyRef.current = true; const current = ++version.current;
    const unreadIds = new Set(items.filter(item => !item.readAt).map(item => item.id));
    const readAt = new Date().toISOString();
    setBusy("all"); setError("");
    setItems(previous => previous.map(item => unreadIds.has(item.id) ? { ...item, readAt } : item));
    try {
      const result = await request<{ read: boolean }>(`${endpoint}/read-all`, { method: "POST", body: "{}" });
      if (result.read !== true) throw new Error("Read acknowledgement missing");
    } catch {
      if (mounted.current && current === version.current) {
        setItems(previous => previous.map(item => unreadIds.has(item.id) ? { ...item, readAt: null } : item));
        setError("Не удалось отметить уведомления прочитанными. Попробуйте ещё раз.");
      }
    } finally {
      if (mounted.current && current === version.current) { busyRef.current = false; setBusy(null); setLoading(false); }
    }
  };

  const deleteNotification = useCallback(async (item: Notification) => {
    if (busyRef.current) return;
    busyRef.current = true; const current = ++version.current;
    setBusy(`delete:${item.id}`); setError("");
    try {
      const result = await request<{ deleted: boolean }>(`${endpoint}/${encodeURIComponent(item.id)}/delete`, { method: "POST", body: "{}" });
      if (result.deleted !== true) throw new Error("Delete acknowledgement missing");
      if (mounted.current && current === version.current) setItems(previous => previous.filter(notification => notification.id !== item.id));
    } catch {
      if (mounted.current && current === version.current) setError("Не удалось удалить уведомление. Попробуйте ещё раз.");
    } finally {
      if (mounted.current && current === version.current) { busyRef.current = false; setBusy(null); setLoading(false); }
    }
  }, []);

  const clearNotifications = async () => {
    if (busyRef.current) return;
    busyRef.current = true; const current = ++version.current;
    setBusy("clear"); setError("");
    try {
      const result = await request<{ cleared: boolean }>(`${endpoint}/clear`, { method: "POST", body: "{}" });
      if (result.cleared !== true) throw new Error("Clear acknowledgement missing");
      if (mounted.current && current === version.current) { setItems([]); setConfirmClear(false); }
    } catch {
      if (mounted.current && current === version.current) { setConfirmClear(false); setError("Не удалось очистить уведомления. Попробуйте ещё раз."); }
    } finally {
      if (mounted.current && current === version.current) { busyRef.current = false; setBusy(null); setLoading(false); }
    }
  };

  const unread = useMemo(() => items.filter(n => !n.readAt), [items]);
  const read = useMemo(() => items.filter(n => n.readAt), [items]);
  const role = profile?.role, timezone = profile?.timezone ?? "UTC";
  const groups = useMemo(() => {
    const renderGroup = (title: string, group: Notification[]) => group.length > 0 && <section className="inbox-group" aria-label={title}>
    <h3 className="inbox-group-title">{title}<span>{group.length}</span></h3>
    <ul>{group.map(item => {
      const type = presentation(item.message);
       const reminder = role==='chief_engineer'&&typeof item.navigateTo==='string'
         && /^\/(?:procurement\?|equipment\/[a-f0-9-]{36}\?|planning\?mode=documents&analysis=[a-f0-9-]{36}$)/i.test(item.navigateTo) ? item.navigateTo : null;
       const target = item.taskId ? taskPathForRole(role, item.taskId) : reminder;
       const proposal = role === "executor" && item.instructionProposalId;
       const path = target && proposal ? `${target}?${new URLSearchParams({instruction_proposal: proposal})}` : target;
      const displayTime = notificationTime(item.createdAt, timezone);
      return <li key={item.id} className={`inbox-item ${item.readAt ? "is-read" : "is-unread"}`}>
        <span className={`inbox-item-icon is-${type.tone}`}><Icon name={type.icon} size={17}/></span>
        <div className="inbox-item-body">
          <div className="inbox-item-meta"><span>{type.label}</span>{displayTime && <time dateTime={item.createdAt}>{displayTime}</time>}</div>
          <p className="inbox-item-message">{item.message}</p>
          <div className="inbox-item-actions">
             {path && <Link to={path} onClick={() => { if (!item.readAt) void markRead([item]); setOpen(false); }}>{proposal ? "Открыть предложение" : reminder ? "Открыть источник" : "Открыть задание"} <Icon name="chevron" size={14}/></Link>}
            {!item.readAt && <button type="button" disabled={!!busy} onClick={() => void markRead([item])}>{busy === item.id ? "Сохраняем…" : "Отметить прочитанным"}</button>}
          </div>
        </div>
        <div className="inbox-item-side">
          {!item.readAt && <span className="inbox-unread-dot" aria-label="Непрочитанное"/>}
          <button type="button" className="inbox-item-delete" disabled={!!busy} aria-label={`Удалить уведомление: ${item.message}`} onClick={() => void deleteNotification(item)}><Icon name="close" size={14}/></button>
        </div>
      </li>;
    })}</ul>
  </section>;
    return <>{renderGroup("Новые", unread)}{renderGroup("Прочитанные", read)}</>;
  }, [unread, read, busy, role, timezone, markRead, deleteNotification]);

  if (!profile) return null;

  return <div className="inbox" ref={root}>
    <button ref={trigger} type="button" className={`inbox-trigger${open ? " is-open" : ""}`} aria-label={loading || (error && !items.length) ? "Уведомления" : `Уведомления, непрочитанных: ${unread.length}`} aria-haspopup="dialog" aria-expanded={open} aria-controls={id} onClick={() => { if (!open) { place(); setPanelMounted(true); setPresent(true); } setOpen(value => !value); }}>
      <Icon name="bell" size={23}/>{unread.length > 0 && <span className="inbox-count" aria-hidden="true">{unread.length > 99 ? "99+" : unread.length}</span>}
      {error && !unread.length && <span className="inbox-error-dot" aria-hidden="true"/>}
      <span className="topbar-hint" aria-hidden="true">Уведомления</span>
    </button>
    {panelMounted && createPortal(<div ref={panel} id={id} className="inbox-panel" style={{ "--inbox-top": `${position.top}px`, "--inbox-right": `${position.right}px` } as CSSProperties} hidden={!present} data-state={open ? "open" : present ? "closing" : "closed"} aria-hidden={!open || undefined} inert={!open} role="dialog" aria-label="Уведомления">
      <header className="inbox-header"><div><h2>Уведомления</h2><p>{loading ? "Загрузка…" : error && !items.length ? "Нет связи" : unread.length ? `Непрочитанных: ${unread.length}` : "Всё просмотрено"}</p></div><button type="button" className="inbox-close" aria-label="Закрыть уведомления" onClick={() => { setOpen(false); trigger.current?.focus(); }}><Icon name="close" size={18}/></button></header>
      {error && <div className="inbox-error" role="alert"><span>{error}</span><button type="button" disabled={!!busy} onClick={() => void load(true)}>Повторить</button></div>}
      {loading ? <div className="inbox-empty" role="status"><span className="inbox-empty-icon"><Icon name="bell" size={22}/></span><p>Загружаем уведомления…</p></div> : !items.length && !error ? <div className="inbox-empty"><span className="inbox-empty-icon"><Icon name="check" size={22}/></span><strong>Уведомлений нет</strong><p>{profile.role === "executor" ? "Здесь появятся события по вашим заданиям." : "Здесь появится информация о новых событиях."}</p></div> : <div className="inbox-list">{groups}</div>}
      {items.length > 0 && <footer className="inbox-footer">
        {confirmClear ? <><span>Удалить все уведомления?</span><div className="inbox-footer-actions"><button type="button" disabled={!!busy} onClick={() => setConfirmClear(false)}>Отмена</button><button type="button" className="inbox-clear" disabled={!!busy} onClick={() => void clearNotifications()}>{busy === "clear" ? "Удаляем…" : "Удалить"}</button></div></> : <><button type="button" className="inbox-clear" disabled={!!busy} onClick={() => setConfirmClear(true)}>Удалить все уведомления</button><button type="button" disabled={!!busy} onClick={() => void markAllRead()}>{busy === "all" ? "Сохраняем…" : "Отметить все прочитанными"}</button></>}
      </footer>}
    </div>, document.querySelector(".workspace-root") ?? document.body)}
  </div>;
}
