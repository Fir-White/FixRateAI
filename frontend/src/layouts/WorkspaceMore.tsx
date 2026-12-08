import { Link } from "react-router-dom";
import { ROLE_LABELS } from "@/shared/lib/roles";
import type { SessionProfile } from "@/shared/types/domain";
import { Icon } from "@/shared/ui/Icon";
import type { NavigationItem } from "./navigation";

const details: Record<string, string> = {
  "/calendar": "Назначенные работы и сроки",
  "/my-shifts": "Ваши смены и график работы",
  "/equipment": "Реестр и паспорта оборудования",
  "/tasks": "Состояние нарядов и результаты выполнения",
  "/settings/equipment": "Операции и правила обслуживания",
  "/settings/workforce": "Сотрудники, бригады и графики",
  "/comparisons": "Загрузка и варианты планирования",
  "/reports": "Показатели, отчёты и выгрузки",
  "/statistics": "Сроки, приёмка, оборудование и загрузка объекта",
  "/procurement": "Планы закупок, позиции и суммы по месяцам",
  "/executor/reports": "Черновики, отправленные отчёты и решения",
  "/assistant": "Вопросы по заданиям и оборудованию",
  "/profile": "Учётная запись и вход",
};
const groupOrder = ["Моя работа", "Работа", "Помощник", "График", "Подготовка", "Аналитика", "Аккаунт"];

export function WorkspaceMore({ items, profile, initials, warm }: {
  items: readonly NavigationItem[]; profile: SessionProfile; initials: string; warm: (path: string) => void;
}) {
  const grouped = new Map<string, NavigationItem[]>();
  for (const item of items) {
    const name = item.group ?? "Работа";
    const rows = grouped.get(name);
    if (rows) rows.push(item);
    else grouped.set(name, [item]);
  }
  const ordered = [...new Set([...groupOrder, ...grouped.keys()])];
  return <div className="e3-more">
    <h1>Ещё</h1>
    <div className="e3-more-profile">
      <span className="e3-more-avatar" aria-hidden="true">{initials || <Icon name="user" size={34}/>}</span>
      <strong>{profile.name}</strong>
      <p>{[ROLE_LABELS[profile.role], profile.siteName].filter(Boolean).join(" · ")}</p>
    </div>
    <nav aria-label="Разделы FixRate" className="e3-more-groups">
      {ordered.map(name => {
        const rows = grouped.get(name);
        return rows && <section key={name} aria-label={name}>
          <h2>{name}</h2>
          <ul>{rows.map(item => <li key={item.to}>
            <Link to={item.to} onFocus={() => warm(item.to)} onPointerDown={() => warm(item.to)}>
              <span className="e3-more-icon"><Icon name={item.icon} size={21}/></span>
              <span className="e3-more-label"><strong>{item.label}</strong>{details[item.to] && <small>{details[item.to]}</small>}</span>
              <span className="e3-more-chevron"><Icon name="chevron" size={17}/></span>
            </Link>
          </li>)}</ul>
        </section>;
      })}
    </nav>
  </div>;
}
