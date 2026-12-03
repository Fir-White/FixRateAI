import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { readQueries } from "@/shared/api/readQueries";
import { DEMO_MODE } from "@/shared/api/request";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { dateLabel, DEMO_DATE, isDateKey, shiftDay, taskWorkDate, weekFor } from "@/shared/lib/operations";
import { todayAt } from "@/shared/lib/format";
import { IconButton } from "@/shared/ui/Button";
import { Icon } from "@/shared/ui/Icon";
import { EmptyState, LoadingState } from "@/shared/ui/States";
import { FieldHeading, FieldLoadError, FieldTaskCard } from "./FieldWork";

export function FieldCalendar({ timezone }: { timezone: string }) {
  const [params, setParams] = useSearchParams();
  const [retry, setRetry] = useState(0);
  const today = DEMO_MODE ? DEMO_DATE : todayAt(timezone);
  const requested = params.get("date");
  const selected = isDateKey(requested) ? requested : today;
  const week = weekFor(selected);
  const query = useApiQuery(readQueries.tasks.load, [retry], undefined, readQueries.tasks.key);
  const items = (query.data ?? []).filter(task => task.state !== "draft" && task.state !== "cancelled" && taskWorkDate(task,timezone) === selected)
    .sort((a,b) => (a.scheduledStart ?? "z").localeCompare(b.scheduledStart ?? "z"));
  const [limit,setLimit] = useState({ day:selected, count:25 });
  const count = limit.day === selected ? limit.count : 25;
  const date = (value: string) => {
    if (!isDateKey(value)) return;
    setParams(previous => { const next = new URLSearchParams(previous); next.set("date",value);return next; });
  };

  return <div className="field-page">
    <FieldHeading title="Мой календарь" caption="Работы по времени вашего объекта" />
    <div className="field-week-controls">
      <IconButton label="Предыдущая неделя" variant="secondary" onClick={() => date(shiftDay(selected,-7))}><Icon name="back" size={18} /></IconButton>
      <strong>{dateLabel(week[0],{day:"numeric",month:"short"})} — {dateLabel(week[6],{day:"numeric",month:"short"})}</strong>
      <IconButton label="Следующая неделя" variant="secondary" onClick={() => date(shiftDay(selected,7))}><Icon name="chevron" size={19} /></IconButton>
    </div>
    <div className="field-week-days" aria-label="Дни недели">
      {week.map(day => <button key={day} type="button" aria-current={day===today ? "date" : undefined}
        aria-pressed={day===selected} aria-label={dateLabel(day,{weekday:"long",day:"numeric",month:"long"})} onClick={() => date(day)}>
        <span>{dateLabel(day,{weekday:"short"})}</span><strong>{Number(day.slice(-2))}</strong>
      </button>)}
    </div>
    <section className="field-section">
      <div className="field-section-heading"><h2>{selected === today ? "Сегодня" : dateLabel(selected,{weekday:"long",day:"numeric",month:"long"})}</h2>
        {selected !== today && <button type="button" onClick={() => date(today)}>К сегодня</button>}
      </div>
      {query.status === "loading" && <LoadingState label="Загружаем расписание…" />}
      {query.status === "error" && <FieldLoadError retry={() => setRetry(value => value+1)} />}
      {query.status === "success" && (items.length ? <>
        {items.slice(0,count).map(task => <FieldTaskCard key={task.id} task={task} />)}
        {count < items.length && <button type="button" className="field-link" onClick={() => setLimit({day:selected,count:count+25})}>Показать ещё работы</button>}
      </> : <EmptyState title="Нет работ на этот день" description="Выберите другой день или проверьте список заданий." />)}
    </section>
    <Link to="/my-shifts" className="field-link"><Icon name="clock" size={18} />Мои смены</Link>
  </div>;
}
